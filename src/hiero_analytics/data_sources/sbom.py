"""Persist a replayable organisation-wide SBOM snapshot using the existing fetcher.

SBOMs are replaceable inventories, not append-only events. Do not use a delta
watermark to merge package rows: removed dependencies must disappear on refresh.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from hiero_analytics.config.paths import dataset_path

from .dataset_store import OfflineDatasetMissingError, load_dataset, offline_mode_enabled, save_dataset
from .github_client import GitHubClient
from .github_ingest import fetch_org_repos_graphql
from .github_rest import fetch_org_sbom_data
from .models import DependencyManifestRecord, SbomCoverageRecord

logger = logging.getLogger(__name__)

SBOM_RESOURCE = "sbom_inventory"


@dataclass(frozen=True)
class RepositorySbomSnapshot:
    """One repository outcome and its raw normalized package rows.

    Nested rows are plain dictionaries so the shared dataclass serializer can
    round-trip the whole snapshot in one atomic dataset file. The input counts
    and status are retained even for empty, unavailable or failed reports.
    """

    repo: str
    status: Literal["ok", "disabled", "error"]
    packages: list[dict[str, str | bool | None]]

    def __post_init__(self) -> None:
        """Reject incompatible persisted records rather than silently losing data."""
        if not isinstance(self.repo, str) or not self.repo.strip():
            raise ValueError("SBOM snapshot requires a repository name")
        if self.status not in ("ok", "disabled", "error"):
            raise ValueError(f"Unexpected SBOM status: {self.status}")
        if not isinstance(self.packages, list) or (self.status != "ok" and self.packages):
            raise ValueError("Only readable SBOMs can contain package rows")
        for package in self.packages:
            if (
                not isinstance(package, dict)
                or set(package) != {"ecosystem", "package_name", "version", "top_level"}
                or not isinstance(package["top_level"], bool)
                or not isinstance(package["ecosystem"], str)
                or not isinstance(package["package_name"], str)
                or (package["version"] is not None and not isinstance(package["version"], str))
            ):
                raise ValueError("Invalid SBOM snapshot package row")

    def coverage_record(self) -> SbomCoverageRecord:
        """Restore the existing coverage record shape."""
        return SbomCoverageRecord(repo=self.repo, status=self.status, package_count=len(self.packages))

    def package_records(self) -> list[DependencyManifestRecord]:
        """Restore the existing normalized dependency records for analysis."""
        return [
            DependencyManifestRecord(
                repo=self.repo,
                ecosystem=package["ecosystem"],
                package_name=package["package_name"],
                version=package["version"],
                top_level=package["top_level"],
            )
            for package in self.packages
        ]


def build_snapshot(
    repo_names: list[str],
    coverage: list[SbomCoverageRecord],
    packages: list[DependencyManifestRecord],
) -> list[RepositorySbomSnapshot]:
    """Join fetch outcomes and packages without dropping failed or empty repositories.

    The existing fetcher promises one coverage row per requested repository.
    Reject contract violations rather than treating a missing outcome as empty.
    """
    by_repo: dict[str, SbomCoverageRecord] = {}
    for row in coverage:
        if row.repo in by_repo:
            raise ValueError(f"Duplicate SBOM coverage for {row.repo}")
        by_repo[row.repo] = row
    if set(by_repo) != set(repo_names):
        raise ValueError("SBOM coverage does not match the requested repository inventory")

    grouped: dict[str, list[dict[str, str | bool | None]]] = defaultdict(list)
    for package in packages:
        if package.repo not in by_repo:
            raise ValueError(f"SBOM package has no coverage row: {package.repo}")
        grouped[package.repo].append(
            {
                "ecosystem": package.ecosystem,
                "package_name": package.package_name,
                "version": package.version,
                "top_level": package.top_level,
            }
        )

    snapshot = []
    for repo, row in sorted(by_repo.items()):
        rows = grouped[repo]
        if row.package_count != len(rows):
            raise ValueError(f"SBOM package count mismatch for {repo}")
        snapshot.append(RepositorySbomSnapshot(repo, row.status, rows))
    return snapshot


def load_sbom_snapshot(client: GitHubClient, org: str) -> list[RepositorySbomSnapshot]:
    """Refresh online with the existing per-repo TTL cache, replay offline without requests.

    A successful online sweep replaces the prior snapshot in full. Partial
    availability is represented by explicit status rows. When every repository
    failed, preserve any previous snapshot and fail rather than publish a
    misleading empty landscape. The dataset stamp is the assembly time, not
    the generation time of cached GitHub SBOMs.
    """
    path = dataset_path(SBOM_RESOURCE, org)
    if offline_mode_enabled():
        state = load_dataset(path, RepositorySbomSnapshot)
        if state is None:
            raise OfflineDatasetMissingError(f"Offline mode requires a cached {SBOM_RESOURCE}/{org} dataset")
        records, _ = state
        if len({row.repo for row in records}) != len(records):
            raise ValueError("Duplicate repositories in persisted SBOM snapshot")
        logger.info("Reusing offline SBOM snapshot for %s (%d repositories)", org, len(records))
        return records

    repos = fetch_org_repos_graphql(client, org)
    names = sorted({repo.name for repo in repos})
    coverage, packages = fetch_org_sbom_data(client, org, names) if names else ([], [])
    snapshot = build_snapshot(names, coverage, packages)
    if snapshot and all(row.status == "error" for row in snapshot):
        raise RuntimeError(f"SBOM fetch failed for all {len(snapshot)} repositories in {org}")
    observed_at = datetime.now(UTC)
    save_dataset(path, snapshot, observed_at, fetched_at=observed_at)
    return snapshot
