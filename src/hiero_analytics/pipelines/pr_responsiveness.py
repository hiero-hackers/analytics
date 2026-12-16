"""Publish elapsed PR review and merge waits from persisted contributor activity."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from hiero_analytics.analysis.pr_responsiveness import (
    monthly_responsiveness,
    pr_response_times,
    responsiveness_summary,
)
from hiero_analytics.config.paths import ORG
from hiero_analytics.domain.periods import ACTIVITY_PERIODS
from hiero_analytics.export.save import save_dataframe
from hiero_analytics.pipelines._shared import load_contributor_activity, org_context

logger = logging.getLogger(__name__)

PR_RESPONSIVENESS_FILE = "pr_responsiveness.csv"
PR_RESPONSIVENESS_BY_REPO_FILE = "pr_responsiveness_by_repo.csv"
PR_RESPONSIVENESS_MONTHLY_FILE = "pr_responsiveness_monthly.csv"


def main(org: str = ORG, *, now: datetime | None = None) -> None:
    """Write all-time, rolling-window and monthly summaries with CSV sidecars."""
    client, org_data_dir = org_context(org)
    records = load_contributor_activity(client, org)
    now = now if now is not None else datetime.now(UTC)
    prs = pr_response_times(records, now=now)
    logger.info(
        "PR responsiveness for %s: %d observed merges, %d eligible for timing",
        org,
        len(prs),
        int(prs["eligible"].sum()),
    )

    # Use one end instant and shared activity periods. Select by merge time
    # after joining the all-time lifecycle, not by cutting off creation/reviews.
    for filename, by_repo in ((PR_RESPONSIVENESS_FILE, False), (PR_RESPONSIVENESS_BY_REPO_FILE, True)):
        base = responsiveness_summary(prs, by_repo=by_repo)
        save_dataframe(base.assign(window_end=now.isoformat()), org_data_dir / filename)
        for period in ACTIVITY_PERIODS:
            frame = responsiveness_summary(prs, period.cutoff(now), by_repo=by_repo)
            save_dataframe(
                frame.assign(window_end=now.isoformat()),
                org_data_dir / period.filename(filename.removesuffix(".csv")),
            )
    save_dataframe(
        monthly_responsiveness(prs).assign(window_end=now.isoformat()), org_data_dir / PR_RESPONSIVENESS_MONTHLY_FILE
    )
