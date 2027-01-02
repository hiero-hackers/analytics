"""Pure dependency metrics over one observed SBOM snapshot.

A library is (ecosystem, namespace/name), independent of version. GitHub's
reports are evidence of declared packages, not a resolved dependency graph or a
vulnerability scan.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import pandas as pd

from hiero_analytics.data_sources.models import DependencyManifestRecord, SbomCoverageRecord

PackageKey = tuple[str, str]
# Each readable repository's libraries and the exact versions reported for each.
Inventory = dict[str, dict[PackageKey, set[str]]]

# "github" is the repository describing itself; "githubactions" is CI tooling.
NON_CODE_ECOSYSTEMS = frozenset({"github", "githubactions"})

FOUND, EMPTY, UNAVAILABLE = "Dependencies found", "No dependencies found", "Report unavailable"

COVERAGE_COLUMNS = ("result", "repositories", "repository_share")
REPO_COVERAGE_COLUMNS = ("repo", "result")
LIBRARY_COLUMNS = ("library", "ecosystem", "repositories", "version_count", "versions", "repo_names")


@dataclass(frozen=True)
class DependencyLandscape:
    """All outputs derived from the same normalized inventory."""

    coverage: pd.DataFrame
    repository_coverage: pd.DataFrame
    shared_libraries: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        """Map stable CSV artifact names to their corresponding frames."""
        return {
            "sbom_coverage.csv": self.coverage,
            "sbom_repository_coverage.csv": self.repository_coverage,
            "sbom_shared_libraries.csv": self.shared_libraries,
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


def normalize_version(version: str | None) -> str | None:
    """Unify spellings of one version; return None when no exact version is given.

    ``v1.2``, ``=1.2.0`` and ``1.2.0`` are the same version. Ranges such as
    ``^1.2.0`` or ``>= 1, < 2`` are requirements rather than versions.
    """
    text = re.sub(r"^=*\s*(?:v(?=\d))?", "", (version or "").strip())
    if not text or re.search(r"[\^~<>=*,|\s]|\.[xX](?:\.|$)", text):
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        text += ".0" * (2 - text.count("."))
    return text


def _version_order(version: str) -> tuple[list[int], int, list[tuple[int, int, str]], str]:
    """Order by release numbers, then pre-release, final release and post-release."""
    public = version.lower().split("+", 1)[0]
    release = re.match(r"\d+(?:\.\d+)*", public)
    numbers = [int(part) for part in release.group().split(".")] if release else []
    while numbers and numbers[-1] == 0:
        numbers.pop()
    suffix = public[release.end() if release else 0 :].lstrip(".-_")
    stage = 1 if suffix in {"", "final", "release", "ga"} else 2 if suffix.startswith("post") else 0
    # Compare numbers inside a suffix as numbers, so rc.2 comes before rc.10.
    parts = [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.findall(r"\d+|[a-z]+", suffix)]
    return numbers, stage, parts, version


def _version_range(versions: set[str]) -> str:
    """Show the oldest and newest version, which stays short however many there are."""
    ordered = sorted(versions, key=_version_order)
    return " – ".join(dict.fromkeys(ordered[:1] + ordered[-1:]))


def _frame(rows: list[dict], columns: tuple[str, ...]) -> pd.DataFrame:
    """Return schema-correct tables, including empty inventories."""
    return pd.DataFrame(rows, columns=columns)


def _inventory(
    coverage: Sequence[SbomCoverageRecord], packages: Sequence[DependencyManifestRecord]
) -> tuple[dict[str, SbomCoverageRecord], Inventory]:
    """Validate the coverage contract and collect each repository's code libraries."""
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
    for record in packages:
        if record.repo not in inventory:
            raise ValueError(f"SBOM package without readable coverage for {record.repo}")
        raw_counts[record.repo] += 1
        identity = package_identity(record.ecosystem, record.package_name)
        if identity is None or identity[0] in NON_CODE_ECOSYSTEMS or not record.top_level:
            continue
        versions = inventory[record.repo].setdefault(identity, set())
        if version := normalize_version(record.version):
            versions.add(version)

    for repo, row in by_repo.items():
        if raw_counts[repo] != row.package_count:
            raise ValueError(f"SBOM package count mismatch for {repo}")
    return by_repo, inventory


def _coverage_frames(
    by_repo: dict[str, SbomCoverageRecord], inventory: Inventory, org: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """A repository counts as covered only when code libraries were found."""
    results = {
        repo: (FOUND if inventory[repo] else EMPTY) if repo in inventory else UNAVAILABLE for repo in sorted(by_repo)
    }
    counts = Counter(results.values())
    coverage = [
        {"result": result, "repositories": counts[result], "repository_share": 100 * counts[result] / len(by_repo)}
        for result in (FOUND, EMPTY, UNAVAILABLE)
        if by_repo
    ]
    detail = [{"repo": f"{org}/{repo}", "result": result} for repo, result in results.items()]
    return _frame(coverage, COVERAGE_COLUMNS), _frame(detail, REPO_COVERAGE_COLUMNS)


def _shared_libraries(inventory: Inventory) -> pd.DataFrame:
    """Libraries used by at least two repositories, most widely used first."""
    users: dict[PackageKey, set[str]] = defaultdict(set)
    versions: dict[PackageKey, set[str]] = defaultdict(set)
    for repo, entries in inventory.items():
        for identity, seen in entries.items():
            users[identity].add(repo)
            versions[identity] |= seen

    shared = sorted((key for key in users if len(users[key]) > 1), key=lambda key: (-len(users[key]), key))
    # Name the ecosystem only when two libraries would otherwise look identical.
    names = Counter(name for _ecosystem, name in shared)
    rows = [
        {
            "library": name if names[name] == 1 else f"{name} ({ecosystem})",
            "ecosystem": ecosystem,
            "repositories": len(users[ecosystem, name]),
            "version_count": len(versions[ecosystem, name]),
            "versions": _version_range(versions[ecosystem, name]),
            "repo_names": ", ".join(sorted(users[ecosystem, name])),
        }
        for ecosystem, name in shared
    ]
    return _frame(rows, LIBRARY_COLUMNS)


def build_dependency_landscape(
    coverage: Sequence[SbomCoverageRecord],
    packages: Sequence[DependencyManifestRecord],
    *,
    org: str,
) -> DependencyLandscape:
    """Build coverage and shared-library metrics from one snapshot."""
    by_repo, inventory = _inventory(coverage, packages)
    coverage_frame, repo_coverage = _coverage_frames(by_repo, inventory, org)
    return DependencyLandscape(coverage_frame, repo_coverage, _shared_libraries(inventory))
