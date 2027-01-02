"""GitHub REST helpers for CODEOWNERS presence, Actions-runner classification, and dependency-graph SBOM fetching.

CODEOWNERS existence checks, workflow-YAML runner scanning, and per-repo SBOM
package lists, all via the REST API (the GraphQL ingestion lives in
``github_ingest``).
"""

from __future__ import annotations

import base64
import logging
import re
import time
from urllib.parse import unquote

import requests
import yaml

from hiero_analytics.config.github import BASE_URL, SBOM_POLL_INTERVAL_SECONDS, SBOM_POLL_MAX_ATTEMPTS

from .cache import load_records_cache, save_records_cache
from .dataset_store import PartialOrgFetchError
from .github_client import GitHubClient
from .github_ingest._common import fetch_all_with_retry
from .models import DependencyManifestRecord, RunnerRecord, SbomCoverageRecord

logger = logging.getLogger(__name__)


class SbomNotReadyError(RuntimeError):
    """GitHub was still generating a repository's SBOM when polling ran out.

    Raised (rather than returned as an ``"error"`` row) so the org-wide fan-out
    in ``fetch_org_sbom_data`` retries the repository; only if it is still
    pending after that retry does the repository become an ``"error"`` row.
    """


GITHUB_HOSTED_PATTERNS = [
    r"^ubuntu-.*",
    r"^windows-.*",
    r"^macos-.*",
]

# Concurrency for fetching one repo's workflow files (small, file-count-bound).
_WORKFLOW_FETCH_WORKERS = 10

GITHUB_HOSTED_EXACT = {
    "ubuntu-latest",
    "windows-latest",
    "macos-latest",
}


def has_codeowners_file(client: GitHubClient, org: str, repo: str) -> bool:
    """Checks for the existence of a CODEOWNERS file in standard repository locations.

    Only a 404 counts as "not present"; any other error propagates so that a
    network or rate-limit failure is never reported as a missing CODEOWNERS file.
    """
    paths = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"]

    for path in paths:
        logger.info(f"Fetching CODEOWNERS for {repo} at {path}")

        url = f"https://api.github.com/repos/{org}/{repo}/contents/{path}"
        try:
            response = client.get(url)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                continue
            raise

        if response:
            return True

    return False


def _parse_purl(purl: object) -> tuple[str, str, str | None] | None:
    """Parse a package URL (purl) into (ecosystem, name, version).

    Format: ``pkg:type/namespace/name@version`` or ``pkg:type/name@version``
    (namespace optional; npm scopes and Maven groupIds arrive as the
    namespace segment, percent-encoded per the purl spec — e.g. an npm scope
    is ``%40scope``, not ``@scope``). Qualifiers (``?...``) and subpath
    (``#...``) are dropped — irrelevant for repo resolution. Returns
    ``None`` for anything that doesn't parse as ``pkg:...`` rather than
    raising, since a single malformed purl shouldn't fail the whole repo's
    SBOM.
    """
    if not isinstance(purl, str) or not purl.startswith("pkg:"):
        return None
    body = purl[len("pkg:") :].split("?", 1)[0].split("#", 1)[0]
    if "/" not in body:
        return None
    ecosystem, rest = body.split("/", 1)
    name_and_version, _, version = rest.rpartition("@")
    if not name_and_version:
        # No '@version' segment at all -- treat the whole remainder as the name.
        name_and_version, version = rest, None
    name = unquote(name_and_version)
    if not ecosystem.strip() or not name.strip():
        return None
    return ecosystem.lower(), name, unquote(version) if version else None


_SBOM_COVERAGE_CACHE_KIND = "sbom_coverage"
_SBOM_PACKAGES_CACHE_KIND = "sbom_packages_v2"


def _sbom_cache_scope_and_parameters(org: str, repo: str) -> tuple[str, dict[str, object]]:
    """Build the cache scope/parameters that uniquely identify one repo's SBOM."""
    return f"{org}/{repo}", {"org": org, "repo": repo, "endpoint": "dependency-graph/sbom"}


def _load_cached_repo_sbom(
    org: str,
    repo: str,
    *,
    use_cache: bool | None,
    cache_ttl_seconds: int | None,
    refresh: bool,
) -> tuple[SbomCoverageRecord, list[DependencyManifestRecord]] | None:
    """Return a cached ``(coverage, packages)`` pair, or ``None`` on any miss.

    Coverage and packages are cached as separate record lists (the cache stores
    one record type per entry). The coverage entry is the commit marker: both
    entries must be present, fresh, and consistent, otherwise this is a miss.
    """
    scope, parameters = _sbom_cache_scope_and_parameters(org, repo)
    options = {"use_cache": use_cache, "ttl_seconds": cache_ttl_seconds, "refresh": refresh}

    coverage = load_records_cache(_SBOM_COVERAGE_CACHE_KIND, scope, parameters, SbomCoverageRecord, **options)
    if coverage is None or len(coverage) != 1 or coverage[0].status != "ok" or coverage[0].repo != repo:
        return None

    packages = load_records_cache(_SBOM_PACKAGES_CACHE_KIND, scope, parameters, DependencyManifestRecord, **options)
    if packages is None or len(packages) != coverage[0].package_count or any(row.repo != repo for row in packages):
        return None

    return coverage[0], packages


def fetch_repo_sbom(
    client: GitHubClient,
    org: str,
    repo: str,
    *,
    use_cache: bool | None = None,
    cache_ttl_seconds: int | None = None,
    refresh: bool = False,
    max_poll_attempts: int = SBOM_POLL_MAX_ATTEMPTS,
    poll_interval_seconds: float = SBOM_POLL_INTERVAL_SECONDS,
) -> tuple[SbomCoverageRecord, list[DependencyManifestRecord]]:
    """Fetch one repository's SBOM, served from the TTL cache when still fresh.

    Only successful (``"ok"``) results are cached. ``"disabled"`` (404) and
    ``"error"`` (malformed) outcomes, and propagated HTTP/network failures, are
    never written, so they are re-fetched on the next run and a repo that later
    enables the dependency graph is picked up immediately.
    """
    cached = _load_cached_repo_sbom(
        org, repo, use_cache=use_cache, cache_ttl_seconds=cache_ttl_seconds, refresh=refresh
    )
    if cached is not None:
        return cached

    coverage, packages = _fetch_repo_sbom_uncached(
        client, org, repo, max_poll_attempts=max_poll_attempts, poll_interval_seconds=poll_interval_seconds
    )

    if coverage.status == "ok":
        scope, parameters = _sbom_cache_scope_and_parameters(org, repo)
        # Packages first, coverage last: coverage is the marker readers require.
        save_records_cache(
            _SBOM_PACKAGES_CACHE_KIND, scope, parameters, DependencyManifestRecord, packages, use_cache=use_cache
        )
        save_records_cache(
            _SBOM_COVERAGE_CACHE_KIND, scope, parameters, SbomCoverageRecord, [coverage], use_cache=use_cache
        )

    return coverage, packages


def _sbom_error(repo: str) -> tuple[SbomCoverageRecord, list[DependencyManifestRecord]]:
    """Coverage row for an SBOM that could not be retrieved or understood."""
    return SbomCoverageRecord(repo=repo, status="error", package_count=0), []


def _parse_sbom_document(
    org: str, repo: str, payload: object
) -> tuple[SbomCoverageRecord, list[DependencyManifestRecord]]:
    """Parse a downloaded SPDX document into a coverage row and dependency records.

    Accepts the document either enveloped (``{"sbom": {...}}``, the shape the
    synchronous endpoint returned) or raw (the SPDX JSON itself), since the
    asynchronous download is the bare document. Anything that is not an SPDX
    object with a list of packages is reported as ``"error"``, never as an
    available SBOM with zero packages.
    """
    sbom: object = None
    if isinstance(payload, dict):
        if "sbom" in payload:
            sbom = payload["sbom"]
        elif "packages" in payload or "spdxVersion" in payload:
            sbom = payload
    if not isinstance(sbom, dict):
        logger.error("Malformed SBOM response for %s/%s", org, repo)
        return _sbom_error(repo)

    raw_packages = sbom.get("packages")
    if not isinstance(raw_packages, list):
        logger.error("Malformed SBOM package list for %s/%s", org, repo)
        return _sbom_error(repo)
    packages = raw_packages
    described = sbom.get("documentDescribes", [])
    if not isinstance(described, list) or any(not isinstance(identifier, str) for identifier in described):
        return _sbom_error(repo)
    described_ids = set(described)
    relationships = sbom.get("relationships")
    links = [link for link in relationships if isinstance(link, dict)] if isinstance(relationships, list) else []
    # The repository's own entry is named by documentDescribes or a DESCRIBES link.
    described_ids |= {
        str(link.get("relatedSpdxElement")) for link in links if link.get("relationshipType") == "DESCRIBES"
    }
    top_level_ids = {
        str(link.get("relatedSpdxElement"))
        for link in links
        if link.get("relationshipType") == "DEPENDS_ON" and str(link.get("spdxElementId")) in described_ids
    }

    records: list[DependencyManifestRecord] = []
    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        identifier = pkg.get("SPDXID")
        if isinstance(identifier, str) and identifier in described_ids:
            continue
        refs = pkg.get("externalRefs") or []
        if not isinstance(refs, list):
            continue
        purls = [
            ref.get("referenceLocator", "")
            for ref in refs
            if isinstance(ref, dict) and ref.get("referenceType") == "purl"
        ]
        parsed = next((p for purl in purls if (p := _parse_purl(purl)) is not None), None)
        if parsed is None:
            continue
        ecosystem, package_name, version = parsed
        top_level = not top_level_ids or str(identifier) in top_level_ids
        records.append(DependencyManifestRecord(repo, package_name, ecosystem, version, top_level))

    return SbomCoverageRecord(repo=repo, status="ok", package_count=len(records)), records


def _fetch_repo_sbom_uncached(
    client: GitHubClient,
    org: str,
    repo: str,
    *,
    max_poll_attempts: int = SBOM_POLL_MAX_ATTEMPTS,
    poll_interval_seconds: float = SBOM_POLL_INTERVAL_SECONDS,
) -> tuple[SbomCoverageRecord, list[DependencyManifestRecord]]:
    """Generate, poll for, and parse one repository's dependency-graph SBOM.

    Uses GitHub's asynchronous SBOM flow: ``generate-report`` returns the URL of
    a ``fetch-report`` endpoint, which answers ``202`` while the report is still
    being built and redirects to the SPDX download once it is ready (``requests``
    follows the redirect). Polling is bounded by ``max_poll_attempts`` with
    ``poll_interval_seconds`` between attempts; a report that is still pending
    after the last attempt raises :class:`SbomNotReadyError` so the org-wide
    fan-out retries it (and reports ``"error"`` only if it is still pending).

    Only a 404 on generation counts as ``"disabled"`` (dependency graph off for
    this repo) -- the same 404-vs-error contract ``has_codeowners_file``/
    ``fetch_repo_workflows`` use. A 403 is ambiguous (rate limiting, an
    insufficiently-scoped token, a private repo), so it propagates like any
    other HTTP failure, as do timeouts and connection errors, so the org-wide
    fan-out in ``fetch_org_sbom_data`` can retry them instead of a transient or
    permission failure being silently misclassified as "no dependency graph".
    """
    generate_url = f"{BASE_URL}/repos/{org}/{repo}/dependency-graph/sbom/generate-report"
    logger.info("Requesting SBOM generation for %s/%s", org, repo)

    try:
        generated = client.get(generate_url)
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None

        if status_code == 404:
            logger.info("SBOM unavailable for %s/%s (404)", org, repo)
            return SbomCoverageRecord(repo=repo, status="disabled", package_count=0), []

        logger.warning(
            "SBOM generation failed for %s/%s with HTTP %s; propagating for retry",
            org,
            repo,
            status_code,
        )
        raise

    report_url = generated.get("sbom_url") if isinstance(generated, dict) else None
    # The token is attached to this request, so only follow URLs on the API host.
    if not isinstance(report_url, str) or not report_url.startswith(f"{BASE_URL}/"):
        logger.error("Malformed SBOM generation response for %s/%s", org, repo)
        return _sbom_error(repo)

    for attempt in range(1, max_poll_attempts + 1):
        response = client.get_response(report_url)

        if response.status_code == 202:
            logger.info(
                "SBOM for %s/%s still generating (attempt %d/%d)",
                org,
                repo,
                attempt,
                max_poll_attempts,
            )
            if attempt < max_poll_attempts:
                time.sleep(poll_interval_seconds)
            continue

        try:
            payload = response.json()
        except ValueError:
            logger.error("SBOM response for %s/%s is not valid JSON", org, repo)
            return _sbom_error(repo)

        coverage, records = _parse_sbom_document(org, repo, payload)
        if coverage.status == "ok":
            logger.info("SBOM fetched for %s/%s: %d dependency packages", org, repo, len(records))
        return coverage, records

    logger.error("SBOM for %s/%s not ready after %d attempts", org, repo, max_poll_attempts)
    raise SbomNotReadyError(f"SBOM for {org}/{repo} not ready after {max_poll_attempts} polling attempts")


def _is_self_hosted(label: str) -> bool | None:
    """
    Determines if a runner is self-hosted.

    Returns:
        True: Explicitly a custom/self-hosted runner.
        False: Explicitly a standard GitHub-hosted runner.
        None: Indeterminate (complex expressions/matrix variables).
    """
    label_value = str(label).lower().strip()

    if label_value in GITHUB_HOSTED_EXACT or any(re.match(p, label_value) for p in GITHUB_HOSTED_PATTERNS):
        return False

    if "${{" in label_value:
        return None

    return True


def _process_workflow_file(client: GitHubClient, wf: dict, repo: str) -> list[RunnerRecord]:
    """Process a single yml file and extract job/runner records."""
    results: list[RunnerRecord] = []
    try:
        resp = client.get(wf["url"])
        if not (resp and "content" in resp):
            return []

        raw = base64.b64decode(resp["content"]).decode("utf-8")
        data = yaml.safe_load(raw)

        jobs = data.get("jobs", {})
        if not isinstance(jobs, dict):
            return []

        for job_id, job_cfg in jobs.items():
            if not isinstance(job_cfg, dict):
                continue

            job_name = job_cfg.get("name", job_id)
            runs_on = job_cfg.get("runs-on")
            if not runs_on:
                continue

            labels = [runs_on] if isinstance(runs_on, (str, int)) else runs_on

            final_status = False

            for label_value in labels:
                status = _is_self_hosted(str(label_value))

                if status is True:
                    final_status = True
                    break
                if status is None:
                    final_status = None

            results.append(
                RunnerRecord(
                    repo=repo,
                    workflow_file=wf["name"],
                    job_name=job_name,
                    runner=str(runs_on),
                    is_self_hosted=final_status,
                )
            )
    except requests.RequestException:
        raise  # network/API failures must not read as "no runners in this file"
    except Exception as e:
        # A malformed workflow file is data, not an infrastructure failure —
        # skip it loudly rather than failing the whole repo scan.
        logger.error(f"Failed to parse {wf['name']}: {e}")

    return results


def fetch_repo_workflows(client: GitHubClient, org: str, repo: str) -> list[RunnerRecord]:
    """Fetch per-job runner records for a repository's workflow files.

    Only a 404 counts as "no workflow directory"; any other error propagates so
    a transient/network/permission failure is never misreported as a repo with
    no runners.
    """
    url = f"https://api.github.com/repos/{org}/{repo}/contents/.github/workflows"
    try:
        workflows = client.get(url)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            logger.debug("No workflow directory in %s", repo)
            return []
        raise

    if not isinstance(workflows, list):
        return []

    yaml_files = [wf for wf in workflows if wf["name"].endswith((".yml", ".yaml"))]

    # The shared fan-out retries transient failures once and raises
    # PartialOrgFetchError rather than returning a silently partial scan.
    return fetch_all_with_retry(
        yaml_files,
        _WORKFLOW_FETCH_WORKERS,
        lambda wf: _process_workflow_file(client, wf, repo),
        task_desc=f"workflow files ({repo})",
        describe=lambda wf: str(wf.get("name", "?")),
    )


# Concurrency for the org-wide SBOM fan-out (one call per repo).
_SBOM_FETCH_WORKERS = 8


def fetch_org_sbom_data(
    client: GitHubClient,
    org: str,
    repo_names: list[str],
    max_workers: int = _SBOM_FETCH_WORKERS,
    *,
    use_cache: bool | None = None,
    cache_ttl_seconds: int | None = None,
    refresh: bool = False,
) -> tuple[list[SbomCoverageRecord], list[DependencyManifestRecord]]:
    """Fetch and parse dependency-graph SBOMs for every repo in ``repo_names``.

    Fans ``fetch_repo_sbom`` out across the organization with retry handling.
    A 404 is treated as an unavailable dependency graph. Other HTTP and
    network failures propagate through the fan-out so transient failures can
    be retried. Repositories that still fail after the retry are represented
    as ``"error"`` coverage rows rather than being silently dropped.

    Each repository is cached independently (see ``fetch_repo_sbom``), so the
    concurrent fan-out touches one cache file pair per repo and a retry or
    re-run only re-fetches repos that are not already cached.
    """

    def per_repo(repo: str) -> list[SbomCoverageRecord | DependencyManifestRecord]:
        coverage, packages = fetch_repo_sbom(
            client, org, repo, use_cache=use_cache, cache_ttl_seconds=cache_ttl_seconds, refresh=refresh
        )
        return [coverage, *packages]

    try:
        combined = fetch_all_with_retry(
            repo_names,
            max_workers,
            per_repo,
            task_desc="SBOM data",
            describe=str,
        )
    except PartialOrgFetchError as exc:
        combined = list(exc.records)
        combined.extend(SbomCoverageRecord(repo=repo, status="error", package_count=0) for repo in exc.failed_repos)
    coverage = [r for r in combined if isinstance(r, SbomCoverageRecord)]
    packages = [r for r in combined if isinstance(r, DependencyManifestRecord)]
    return coverage, packages
