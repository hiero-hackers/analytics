"""Publish the SBOM dependency landscape from the shared snapshot loader."""

from __future__ import annotations

import logging

from hiero_analytics.analysis.sbom_landscape import build_dependency_landscape
from hiero_analytics.config.paths import ORG
from hiero_analytics.data_sources.dataset_store import OfflineDatasetMissingError
from hiero_analytics.data_sources.sbom import load_sbom_snapshot
from hiero_analytics.export.save import save_dataframe
from hiero_analytics.pipelines._shared import org_context

logger = logging.getLogger(__name__)


def main(org: str = ORG) -> None:
    """Generate snapshot tables and provenance sidecars for the Dependencies tab."""
    client, data_dir = org_context(org)
    try:
        snapshot = load_sbom_snapshot(client, org)
    except OfflineDatasetMissingError:
        # Older CI seeds predate this resource; don't fail unrelated offline
        # previews. No missing snapshot is reported as an empty inventory.
        logger.warning("No SBOM snapshot for %s; run sbom_landscape online first", org)
        return

    coverage = [row.coverage_record() for row in snapshot]
    packages = [package for row in snapshot for package in row.package_records()]
    landscape = build_dependency_landscape(coverage, packages, org=org)
    for filename, frame in landscape.tables().items():
        save_dataframe(frame, data_dir / filename)
    logger.info(
        "SBOM landscape for %s: %d readable repositories of %d, %d unique packages",
        org,
        len(landscape.repository_profiles),
        len(coverage),
        len(landscape.adoption),
    )
