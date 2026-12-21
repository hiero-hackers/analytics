"""Regression tests for PR lifecycle joins, eligibility and latency summaries."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pandas as pd
import pytest

from hiero_analytics.analysis.pr_responsiveness import (
    MONTHLY_COLUMNS,
    PR_RESPONSE_COLUMNS,
    REPO_SUMMARY_COLUMNS,
    SUMMARY_COLUMNS,
    monthly_responsiveness,
    pr_response_times,
    responsiveness_summary,
)
from hiero_analytics.data_sources.models import ContributorActivityRecord

NOW = datetime(2026, 6, 1, tzinfo=UTC)
START = NOW - timedelta(days=10)
REPO = "test-org/sdk"


def _event(
    activity_type: str,
    hours: float,
    *,
    number: int = 1,
    repo: str = REPO,
    actor: str = "alice",
    target_author: str | None = "alice",
    detail: str | None = None,
) -> ContributorActivityRecord:
    return ContributorActivityRecord(
        repo=repo,
        activity_type=activity_type,
        actor=actor,
        occurred_at=START + timedelta(hours=hours),
        target_type="pull_request",
        target_number=number,
        target_author=target_author,
        detail=detail,
    )


def _created(hours=0, **kwargs):
    return _event("authored_pull_request", hours, **kwargs)


def _review(hours=1, **kwargs):
    return _event("reviewed_pull_request", hours, **{"actor": "bob", "detail": "APPROVED", **kwargs})


def _merged(hours=2, **kwargs):
    return _event("merged_pull_request", hours, **{"actor": "bob", **kwargs})


def _observations(records):
    return pr_response_times(records, now=NOW)


def test_earliest_qualifying_review_and_automated_merge():
    """Author, bot, pending and out-of-bounds reviews do not become the first review."""
    records = [
        _created(actor="Alice"),
        _review(-1),
        _review(0, actor="ALICE", target_author="stale-login"),
        _review(0.5, actor="dependabot"),
        _review(0.75, actor="reviewer[bot]"),
        _review(1, actor=""),
        _review(1.5, detail="PENDING"),
        _review(2.25, detail="COMMENTED", target_author=None),
        _review(3, detail="APPROVED"),
        _review(8),
        _merged(6, actor="github-actions"),
    ]
    row = _observations(list(reversed(records))).iloc[0]
    assert row["eligible"]
    assert row["author"] == "alice"
    assert row["first_review_at"] == START + timedelta(hours=3)
    assert row["hours_to_first_review"] == 3
    assert row["hours_to_merge"] == 6


def test_join_uses_repository_and_pr_number_and_ignores_issue_events():
    """Identical PR numbers in distinct repos or an issue are not joinable."""
    other = "test-org/docs"
    wrong_type = replace(_review(1, repo=other), target_type="issue")
    records = [
        _created(),
        _review(1),
        _merged(4),
        _created(2, repo=other),
        wrong_type,
        _merged(8, repo=other),
        _created(number=2),  # unmerged PR
        _review(1, number=3),  # review with no corresponding merge
    ]
    frame = _observations(records).set_index(["repo", "pr_number"])
    assert len(frame) == 4
    assert frame.loc[(REPO, 1), "hours_to_merge"] == 4
    assert frame.loc[(other, 1), "hours_to_merge"] == 6
    assert frame.loc[(REPO, 1), "hours_to_first_review"] == 1
    assert pd.isna(frame.loc[(other, 1), "hours_to_first_review"])
    assert frame.loc[(REPO, 2), "eligible"]
    assert pd.isna(frame.loc[(REPO, 2), "hours_to_merge"])
    assert not frame.loc[(REPO, 3), "eligible"]


def test_unmerged_prs_contribute_to_feedback_latency_and_coverage():
    """Only substantive human reviews qualify; unmerged PRs remain in the population."""
    records = [
        _created(),
        _review(1, detail="COMMENTED"),
        _review(2, detail="CHANGES_REQUESTED"),
        _review(3),
        _created(number=2),
        _review(number=2, detail="COMMENTED"),
        _review(2, number=2, detail="DISMISSED"),
        _review(3, number=2, detail=None),
        _review(4, number=2, actor="alice"),
        _review(5, number=2, actor="dependabot"),
        _created(number=3),
        _created(number=4, actor="dependabot"),
        _created(number=5),
        _review(4, number=5),
        _created(number=6),
        _merged(6, number=6),
        _review(7, number=6),
    ]
    prs = _observations(records)
    assert prs["pr_number"].tolist() == [1, 2, 3, 5, 6]
    row = responsiveness_summary(prs).iloc[0]
    assert row["observed_prs"] == row["eligible_prs"] == 5
    assert row["reviewed_prs"] == 2
    assert row["unreviewed_prs"] == 3
    assert row["reviewed_share"] == 40
    assert row["merged_prs"] == row["timed_merged_prs"] == 1
    assert row["median_hours_to_first_review"] == 3
    assert row["median_hours_to_merge"] == 6


def test_no_merge_evidence_is_not_required_for_review_wait():
    """An entirely unmerged cohort can still have measured feedback."""
    row = responsiveness_summary(_observations([_created(), _review(), _created(number=2)])).iloc[0]
    assert row["observed_prs"] == row["eligible_prs"] == 2
    assert row["merged_prs"] == row["timed_merged_prs"] == 0
    assert row["reviewed_share"] == 50
    assert row["median_hours_to_first_review"] == 1
    assert pd.isna(row["median_hours_to_merge"])


def test_identical_lifecycle_evidence_is_not_counted_twice():
    """Reordered or duplicated input gives identical results without inflating counts."""
    records = [_created(), _review(), _merged(), _merged(actor="alice")]
    expected = _observations(records)
    actual = _observations([*reversed(records), *records])
    pd.testing.assert_frame_equal(expected, actual)
    assert len(actual) == 1 and actual.iloc[0]["eligible"]


@pytest.mark.parametrize(
    "records",
    [
        [_merged()],  # creation absent (e.g. cutoff)
        [_created(3), _merged(2)],  # negative duration
        [_created(), _created(1), _merged(2)],  # conflicting creation dates
        [_created(), _created(actor="other"), _merged(2)],  # conflicting authors
        [_created(), _merged(2), _merged(3)],  # conflicting merge dates
        [_created(actor=""), _merged(2)],  # missing author
        [replace(_created(), occurred_at=None), _merged(2)],  # missing creation timestamp
        [replace(_created(), occurred_at="not a date"), _merged(2)],  # corrupt timestamp
    ],
)
def test_incomplete_observations_are_counted_but_never_timed(records):
    """Missing/conflicting evidence cannot be turned into a zero or inferred wait."""
    frame = _observations([*records, _review()])
    assert len(frame) == 1
    assert not frame.iloc[0]["eligible"]
    assert pd.isna(frame.iloc[0]["hours_to_first_review"])
    assert pd.isna(frame.iloc[0]["hours_to_merge"])
    row = responsiveness_summary(frame).iloc[0]
    assert row["merged_prs"] == row["incomplete_prs"] == 1
    assert row["eligible_prs"] == row["reviewed_prs"] == 0
    assert pd.isna(row["reviewed_share"])
    assert pd.isna(row["median_hours_to_merge"])


def test_known_bot_authors_are_excluded_even_if_creation_missing():
    """A bot-authored PR is out of scope; an automated merger is not."""
    records = [
        _created(actor="DEPENDABOT"),
        _merged(),
        _merged(number=2, target_author="automation[bot]"),
        _created(number=3),
        _merged(number=3, actor="github-actions"),
        _merged(number=4, target_author=None),
    ]
    frame = _observations(records).set_index("pr_number")
    assert frame.index.tolist() == [3, 4]
    assert frame.loc[3, "eligible"]
    assert not frame.loc[4, "eligible"]
    assert _observations(records[:3]).empty


def test_zero_waits_and_inclusive_review_boundaries():
    """Zero duration is genuine evidence; reviews exactly at merge count."""
    records = [
        _created(),
        _review(0),
        _merged(0),
        _created(number=2),
        _review(2, number=2),
        _merged(2, number=2),
    ]
    frame = _observations(records)
    assert frame["hours_to_first_review"].tolist() == [0, 2]
    assert frame["hours_to_merge"].tolist() == [0, 2]


def test_utc_elapsed_time_ignores_local_offset():
    """A timezone-offset event is compared by instant, not local clock display."""
    offset = timezone(timedelta(hours=5, minutes=30))
    review = _review(1.5)
    records = [_created(), replace(review, occurred_at=review.occurred_at.astimezone(offset)), _merged(3)]
    row = _observations(records).iloc[0]
    assert row["hours_to_first_review"] == 1.5
    assert row["hours_to_merge"] == 3


def test_as_of_and_period_boundaries_use_creation_not_merge():
    """Keep later feedback in the creation cohort, but never look past the as-of instant."""
    cutoff = NOW - timedelta(days=7)
    hours = (cutoff - START) / timedelta(hours=1)
    end_hours = (NOW - START) / timedelta(hours=1)
    records = [
        _created(),
        _review(),
        _merged(hours),
        _created(hours - 1 / 3600, number=2),
        _merged(hours + 1, number=2),
        _created(hours, number=3),
        _review(end_hours, number=3),
        _merged(end_hours, number=3),
        _created(hours + 1, number=4),
        _merged(end_hours + 1 / 3600, number=4),
        _review(end_hours + 1 / 3600, number=4),
        _created(end_hours, number=5),
        _created(end_hours + 1 / 3600, number=6),
        _review(hours, number=7),
        _created(hours, number=8),
        _created(hours + 1, number=8),
    ]
    prs = _observations(records)
    assert prs["pr_number"].tolist() == [1, 2, 3, 4, 5, 7, 8]
    summary = responsiveness_summary(prs, cutoff).iloc[0]
    assert summary["observed_prs"] == summary["eligible_prs"] == 3
    assert summary["reviewed_prs"] == summary["merged_prs"] == 1
    assert summary["unreviewed_prs"] == 2
    assert summary["median_hours_to_first_review"] == end_hours - hours
    assert summary["median_hours_to_merge"] == end_hours - hours
    assert responsiveness_summary(prs).iloc[0]["incomplete_prs"] == 2
    assert monthly_responsiveness(prs)["observed_prs"].sum() == 5


def test_conflicting_merge_is_diagnostic_in_creation_cohort():
    """Conflicting merge evidence is counted once, but cannot be timed."""
    prs = _observations([_created(), _merged(4), _merged(6)])
    row = responsiveness_summary(prs, START).iloc[0]
    assert row["observed_prs"] == row["merged_prs"] == row["incomplete_prs"] == 1
    assert row["timed_merged_prs"] == 0
    assert responsiveness_summary(prs, START + timedelta(hours=5)).iloc[0]["merged_prs"] == 0


def test_percentiles_use_independent_sample_sizes_and_linear_interpolation():
    """Ten merge values and nine review values suppress only the review percentile."""
    records = []
    for number in range(1, 11):
        records.extend([_created(number=number), _merged(number * 2, number=number)])
        if number != 10:
            records.append(_review(number, number=number))
    row = responsiveness_summary(_observations(records)).iloc[0]
    assert row["eligible_prs"] == 10
    assert row["reviewed_prs"] == 9
    assert row["reviewed_share"] == 90
    assert row["median_hours_to_first_review"] == 5
    assert pd.isna(row["p90_hours_to_first_review"])
    assert row["median_hours_to_merge"] == 11
    assert row["p90_hours_to_merge"] == 18.2

    records.append(_review(10, number=10))
    row = responsiveness_summary(_observations(records)).iloc[0]
    assert row["median_hours_to_first_review"] == 5.5
    assert row["p90_hours_to_first_review"] == 9.1
    assert row["reviewed_share"] == 100


def test_org_summary_aggregates_prs_not_repository_medians():
    """Large and small repositories contribute their actual observations to the org median."""
    other = "test-org/docs"
    records = [_created(repo=other), _merged(100, repo=other)]
    for number in range(1, 4):
        records.extend([_created(number=number), _merged(2, number=number)])
    prs = _observations(records)
    assert responsiveness_summary(prs).iloc[0]["median_hours_to_merge"] == 2
    repos = responsiveness_summary(prs, by_repo=True).set_index("repo")
    assert repos.loc[REPO, "median_hours_to_merge"] == 2
    assert repos.loc[other, "median_hours_to_merge"] == 100
    assert responsiveness_summary(prs, NOW, by_repo=True).empty


def test_monthly_uses_utc_creation_month_and_omits_empty_months():
    """Cross-month lifecycles stay in their creation month."""
    records = [
        _created(-24 * 45),
        _merged(1),
        _created(number=2),
        _merged(240, number=2),
    ]
    monthly = monthly_responsiveness(_observations(records))
    assert monthly["month"].tolist() == ["2026-04", "2026-05"]
    assert monthly["merged_prs"].tolist() == [1, 1]
    assert monthly["median_hours_to_merge"].tolist() == [1081, 240]
    assert monthly["reviewed_prs"].tolist() == [0, 0]
    assert monthly["median_hours_to_first_review"].isna().all()


def test_empty_results_have_stable_schemas_and_missing_statistics():
    """No observed population is not a zero-duration population."""
    frame = _observations([])
    assert frame.columns.tolist() == PR_RESPONSE_COLUMNS
    summary = responsiveness_summary(frame)
    assert summary.columns.tolist() == SUMMARY_COLUMNS
    assert summary.iloc[0]["merged_prs"] == 0
    assert pd.isna(summary.iloc[0]["median_hours_to_merge"])
    assert pd.isna(summary.iloc[0]["reviewed_share"])
    repos = responsiveness_summary(frame, by_repo=True)
    assert repos.empty and repos.columns.tolist() == REPO_SUMMARY_COLUMNS
    monthly = monthly_responsiveness(frame)
    assert monthly.empty and monthly.columns.tolist() == MONTHLY_COLUMNS
