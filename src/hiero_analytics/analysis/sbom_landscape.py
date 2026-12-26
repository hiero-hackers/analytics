"""Pure dependency landscape metrics over one observed SBOM snapshot.

An identity is (ecosystem, namespace/name), not a version or SPDX identifier.
The inventory is evidence of packages observed by GitHub's dependency graph;
it is neither a resolved dependency graph nor a vulnerability scanner.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

import pandas as pd

from hiero_analytics.data_sources.models import DependencyManifestRecord, SbomCoverageRecord

PackageKey = tuple[str, str]
# Each repository has a set of distinct versions per canonical package.
Inventory = dict[str, dict[PackageKey, set[str | None]]]

COVERAGE_COLUMNS = ("status", "repositories", "repository_share")
REPO_COVERAGE_COLUMNS = ("repo", "status", "parsed_entries", "ignored_entries")
ADOPTION_COLUMNS = (
    "ecosystem",
    "package_name",
    "package",
    "repositories",
    "readable_repositories",
    "adoption_share",
    "known_versions",
    "unknown_version_repositories",
)
VERSION_COLUMNS = ("ecosystem", "package_name", "version", "version_status", "repositories", "repo_names")
ECOSYSTEM_COLUMNS = ("ecosystem", "distinct_packages", "repositories", "repo_package_occurrences")
REPO_PROFILE_COLUMNS = (
    "repo",
    "distinct_packages",
    "known_package_versions",
    "packages_with_unknown_version",
    "ecosystems",
)
REPO_ECOSYSTEM_COLUMNS = ("repo", "ecosystem", "distinct_packages", "known_package_versions")
SHARING_COLUMNS = ("repo_a", "repo_b", "shared_packages", "union_packages", "similarity_share")


@dataclass(frozen=True)
class DependencyLandscape:
    """All machine-readable outputs derived from the same normalized inventory."""

    coverage: pd.DataFrame
    repository_coverage: pd.DataFrame
    adoption: pd.DataFrame
    versions: pd.DataFrame
    ecosystems: pd.DataFrame
    repository_profiles: pd.DataFrame
    repository_ecosystems: pd.DataFrame
    shared_repositories: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        """Map stable CSV artifact names to their corresponding frames."""
        return {
            "sbom_coverage.csv": self.coverage,
            "sbom_repository_coverage.csv": self.repository_coverage,
            "sbom_dependency_adoption.csv": self.adoption,
            "sbom_version_distribution.csv": self.versions,
            "sbom_ecosystem_distribution.csv": self.ecosystems,
            "sbom_repository_profiles.csv": self.repository_profiles,
            "sbom_repository_ecosystems.csv": self.repository_ecosystems,
            "sbom_shared_repositories.csv": self.shared_repositories,
        }


def package_identity(ecosystem: str, name: str) -> PackageKey | None:
    """Normalize only well-established identity rules; preserve namespaces.

    PyPI uses case-insensitive names with runs of hyphen, dot and underscore
    equivalent (PEP 503). NuGet package IDs are case-insensitive. Other package
    types retain case and punctuation, as universal lowercasing could conflate
    distinct artifacts (e.g. Maven or Go). Unknown ecosystems remain distinct.
    """
    ecosystem, name = ecosystem.strip().lower(), name.strip()
    if not re.fullmatch(r"[a-z][a-z0-9.+-]*", ecosystem) or not name:
        return None
    if ecosystem == "pypi":
        name = re.sub(r"[-_.]+", "-", name).lower()
    elif ecosystem == "nuget":
        name = name.lower()
    return ecosystem, name


def _frame(rows: list[dict], columns: tuple[str, ...], *, by: list[str] | None = None, ascending=True) -> pd.DataFrame:
    """Return deterministic, schema-correct tables, including empty inventories."""
    frame = pd.DataFrame(rows, columns=columns)
    if by:
        frame = frame.sort_values(by, ascending=ascending, ignore_index=True)
    return frame


def _share(numerator: int, denominator: int) -> float | None:
    """A percentage on the dashboard's 0–100 scale; no denominator means unknown."""
    return 100 * numerator / denominator if denominator else None


def _normalize_inventory(
    coverage: Sequence[SbomCoverageRecord],
    packages: Sequence[DependencyManifestRecord],
) -> tuple[dict[str, SbomCoverageRecord], Inventory, Counter]:
    """Validate the coverage contract and form sets of unique package versions."""
    by_repo: dict[str, SbomCoverageRecord] = {}
    for row in coverage:
        if row.repo in by_repo:
            raise ValueError(f"Duplicate SBOM coverage for {row.repo}")
        if row.status not in {"ok", "disabled", "error"} or row.package_count < 0:
            raise ValueError(f"Invalid SBOM coverage for {row.repo}")
        if row.status != "ok" and row.package_count != 0:
            raise ValueError(f"Unavailable SBOM has package entries: {row.repo}")
        by_repo[row.repo] = row

    inventory: Inventory = {repo: {} for repo, row in by_repo.items() if row.status == "ok"}
    raw_counts: Counter = Counter()
    ignored: Counter = Counter()
    for record in packages:
        if record.repo not in inventory:
            raise ValueError(f"SBOM package without readable coverage for {record.repo}")
        raw_counts[record.repo] += 1
        if (identity := package_identity(record.ecosystem, record.package_name)) is None:
            ignored[record.repo] += 1
            continue
        # Version strings are opaque. Do not compare semver or normalize
        # different spellings (e.g. "1.0" and "1.0.0").
        version = record.version.strip() if record.version else None
        inventory[record.repo].setdefault(identity, set()).add(version or None)

    for repo, row in by_repo.items():
        if raw_counts[repo] != row.package_count:
            raise ValueError(f"SBOM package count mismatch for {repo}")
    return by_repo, inventory, ignored


def _coverage_frames(
    by_repo: dict[str, SbomCoverageRecord], ignored: Counter, org: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Preserve non-readable repositories as unknown, never as zero dependencies."""
    counts = Counter(row.status for row in by_repo.values())
    coverage = _frame(
        [
            {"status": status, "repositories": counts[status], "repository_share": _share(counts[status], len(by_repo))}
            for status in ("ok", "disabled", "error")
        ]
        if by_repo
        else [],
        COVERAGE_COLUMNS,
    )
    detail = _frame(
        [
            {
                "repo": f"{org}/{repo}",
                "status": row.status,
                "parsed_entries": row.package_count if row.status == "ok" else None,
                "ignored_entries": ignored[repo] if row.status == "ok" else None,
            }
            for repo, row in sorted(by_repo.items())
        ],
        REPO_COVERAGE_COLUMNS,
    )
    return coverage, detail


def _package_frames(inventory: Inventory, org: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Aggregate unique package adoption and per-version repository memberships."""
    per_package: dict[PackageKey, dict[str | None, set[str]]] = defaultdict(lambda: defaultdict(set))
    for repo, entries in inventory.items():
        for identity, versions in entries.items():
            for version in versions:
                per_package[identity][version].add(repo)

    adoption_rows = []
    version_rows = []
    for (ecosystem, name), version_repos in per_package.items():
        repos = set().union(*version_repos.values())
        adoption_rows.append(
            {
                "ecosystem": ecosystem,
                "package_name": name,
                "package": f"{ecosystem}:{name}",
                "repositories": len(repos),
                "readable_repositories": len(inventory),
                "adoption_share": _share(len(repos), len(inventory)),
                "known_versions": sum(version is not None for version in version_repos),
                "unknown_version_repositories": len(version_repos.get(None, set())),
            }
        )
        for version, observed_repos in version_repos.items():
            version_rows.append(
                {
                    "ecosystem": ecosystem,
                    "package_name": name,
                    "version": version,
                    "version_status": "unknown" if version is None else "known",
                    "repositories": len(observed_repos),
                    "repo_names": ", ".join(f"{org}/{repo}" for repo in sorted(observed_repos)),
                }
            )
    adoption = _frame(
        adoption_rows, ADOPTION_COLUMNS, by=["repositories", "ecosystem", "package_name"], ascending=[False, True, True]
    )
    versions = _frame(version_rows, VERSION_COLUMNS, by=["ecosystem", "package_name", "version_status", "version"])
    return adoption, versions


def _repository_frames(inventory: Inventory, org: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Summarize ecosystem mix and repository inventories without double counting versions."""
    ecosystem_packages: dict[str, set[PackageKey]] = defaultdict(set)
    ecosystem_repos: dict[str, set[str]] = defaultdict(set)
    ecosystem_occurrences: Counter = Counter()
    profile_rows = []
    repo_ecosystem_rows = []
    for repo, entries in inventory.items():
        repo_packages: Counter = Counter()
        repo_versions: Counter = Counter()
        for identity, versions in entries.items():
            ecosystem, _name = identity
            known_count = sum(version is not None for version in versions)
            repo_packages[ecosystem] += 1
            repo_versions[ecosystem] += known_count
            ecosystem_packages[ecosystem].add(identity)
            ecosystem_repos[ecosystem].add(repo)
            ecosystem_occurrences[ecosystem] += 1
        profile_rows.append(
            {
                "repo": f"{org}/{repo}",
                "distinct_packages": len(entries),
                "known_package_versions": sum(repo_versions.values()),
                "packages_with_unknown_version": sum(None in versions for versions in entries.values()),
                "ecosystems": len(repo_packages),
            }
        )
        for ecosystem, count in repo_packages.items():
            repo_ecosystem_rows.append(
                {
                    "repo": f"{org}/{repo}",
                    "ecosystem": ecosystem,
                    "distinct_packages": count,
                    "known_package_versions": repo_versions[ecosystem],
                }
            )

    ecosystems = _frame(
        [
            {
                "ecosystem": ecosystem,
                "distinct_packages": len(identities),
                "repositories": len(ecosystem_repos[ecosystem]),
                "repo_package_occurrences": ecosystem_occurrences[ecosystem],
            }
            for ecosystem, identities in ecosystem_packages.items()
        ],
        ECOSYSTEM_COLUMNS,
        by=["repo_package_occurrences", "ecosystem"],
        ascending=[False, True],
    )
    profiles = _frame(profile_rows, REPO_PROFILE_COLUMNS, by=["distinct_packages", "repo"], ascending=[False, True])
    repo_ecosystems = _frame(
        repo_ecosystem_rows,
        REPO_ECOSYSTEM_COLUMNS,
        by=["repo", "distinct_packages", "ecosystem"],
        ascending=[True, False, True],
    )
    return ecosystems, profiles, repo_ecosystems


def _shared_repositories(inventory: Inventory, org: str) -> pd.DataFrame:
    """Find unordered repository pairs with a positive package-identity overlap.

    Invert the inventory so pairs with no common packages don't require a set
    intersection or a row. For each identity count every pair once regardless
    of the number of versions. Jaccard similarity uses the full union.
    """
    package_repos: dict[PackageKey, list[str]] = defaultdict(list)
    for repo, entries in sorted(inventory.items()):
        for identity in entries:
            package_repos[identity].append(repo)
    intersections: Counter = Counter()
    for repos in package_repos.values():
        intersections.update(combinations(repos, 2))
    rows = []
    for (repo_a, repo_b), shared in intersections.items():
        union = len(inventory[repo_a]) + len(inventory[repo_b]) - shared
        rows.append(
            {
                "repo_a": f"{org}/{repo_a}",
                "repo_b": f"{org}/{repo_b}",
                "shared_packages": shared,
                "union_packages": union,
                "similarity_share": _share(shared, union),
            }
        )
    return _frame(rows, SHARING_COLUMNS, by=["shared_packages", "repo_a", "repo_b"], ascending=[False, True, True])


def build_dependency_landscape(
    coverage: Sequence[SbomCoverageRecord],
    packages: Sequence[DependencyManifestRecord],
    *,
    org: str,
) -> DependencyLandscape:
    """Build coherent adoption, versions, ecosystem, repository and sharing metrics."""
    by_repo, inventory, ignored = _normalize_inventory(coverage, packages)
    coverage_frame, repo_coverage = _coverage_frames(by_repo, ignored, org)
    adoption, versions = _package_frames(inventory, org)
    ecosystems, profiles, repo_ecosystems = _repository_frames(inventory, org)
    return DependencyLandscape(
        coverage_frame,
        repo_coverage,
        adoption,
        versions,
        ecosystems,
        profiles,
        repo_ecosystems,
        _shared_repositories(inventory, org),
    )
