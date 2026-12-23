"""Measure elapsed review and merge waits for observed pull requests.

Use the persisted contributor activity events directly: merge events retain
their timestamp and target author even when the merger is a bot or unavailable.
People-activity projections drop such actors and therefore cannot supply
complete merge evidence. No network, I/O, or clock reads belong in this transform.

Creation, review, and merge events are joined by (repository, PR number).
Review coverage includes PRs regardless of merge outcome. Reliable creation
evidence is required for timing; a merge is optional but, when observed, must
be unambiguous and not precede creation. Incomplete observations remain visible
in the counts, never as zero-duration waits. All waits are elapsed hours in UTC.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import pandas as pd

from hiero_analytics.analysis.dataframe_utils import records_to_dataframe
from hiero_analytics.config.analysis import PR_RESPONSIVENESS_P90_MIN_SAMPLE
from hiero_analytics.data_sources.models import ContributorActivityRecord
from hiero_analytics.domain.bots import is_bot_login

_PR_KEY = ["repo", "target_number"]
_PR_EVENTS = {"authored_pull_request", "reviewed_pull_request", "merged_pull_request"}
# Dismissal invalidates a review's current approval status, not the fact that
# feedback was submitted. Count it at submission time so historical waits
# agree whether an incremental snapshot has seen the dismissal or not.
_FEEDBACK_STATES = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
_EVENT_COLUMNS = [*_PR_KEY, "activity_type", "actor", "target_author", "occurred_at", "detail"]

PR_RESPONSE_COLUMNS = [
    "repo",
    "pr_number",
    "author",
    "created_at",
    "first_review_at",
    "merged_at",
    "eligible",
    "hours_to_first_review",
    "hours_to_merge",
]
SUMMARY_COLUMNS = [
    "observed_prs",
    "merged_prs",
    "timed_merged_prs",
    "eligible_prs",
    "incomplete_prs",
    "reviewed_prs",
    "unreviewed_prs",
    "reviewed_share",
    "median_hours_to_first_review",
    "p90_hours_to_first_review",
    "median_hours_to_merge",
    "p90_hours_to_merge",
]
REPO_SUMMARY_COLUMNS = ["repo", *SUMMARY_COLUMNS]
MONTHLY_COLUMNS = ["month", *SUMMARY_COLUMNS]


def _events(records: Sequence[ContributorActivityRecord], now: datetime) -> pd.DataFrame:
    """Flatten only PR events, normalizing timestamps and GitHub logins."""
    frame = records_to_dataframe(
        records,
        lambda record: (
            {
                "repo": record.repo,
                "target_number": record.target_number,
                "activity_type": record.activity_type,
                "actor": record.actor,
                "target_author": record.target_author,
                "occurred_at": record.occurred_at,
                "detail": record.detail,
            }
            if record.target_type == "pull_request"
            and record.activity_type in _PR_EVENTS
            and record.repo
            and record.target_number > 0
            else None
        ),
        _EVENT_COLUMNS,
    )
    frame["occurred_at"] = pd.to_datetime(frame["occurred_at"], utc=True, errors="coerce", format="mixed")
    for column in ("actor", "target_author"):
        frame[column] = frame[column].astype("string").str.strip().str.lower().replace("", pd.NA)
    # A future event is not evidence at the report's as-of instant. Events
    # without a parseable timestamp also cannot establish a lifecycle boundary.
    return frame.loc[frame["occurred_at"].notna() & (frame["occurred_at"] <= now)]


def _first_reviews(frame: pd.DataFrame, prs: pd.DataFrame) -> pd.DataFrame:
    """Find the earliest qualifying human feedback, including dismissed reviews."""
    reviews = frame.loc[
        (frame["activity_type"] == "reviewed_pull_request")
        & frame["actor"].notna()
        & frame["detail"].isin(_FEEDBACK_STATES)
    ].copy()
    reviews = reviews.loc[~reviews["actor"].map(is_bot_login).astype(bool)]
    bounds = prs.loc[prs["eligible"], [*_PR_KEY, "author", "created_at", "merged_at"]]
    reviews = reviews.merge(bounds, on=_PR_KEY, how="inner", validate="many_to_one")
    reviews = reviews.loc[
        (reviews["actor"] != reviews["author"])
        & (reviews["occurred_at"] >= reviews["created_at"])
        & (reviews["merged_at"].isna() | (reviews["occurred_at"] <= reviews["merged_at"]))
    ]
    return (
        reviews.groupby(_PR_KEY, as_index=False)["occurred_at"].min().rename(columns={"occurred_at": "first_review_at"})
    )


def pr_response_times(records: Sequence[ContributorActivityRecord], *, now: datetime) -> pd.DataFrame:
    """Return one observation per PR with dated activity, merged or not.

    Identical events collapse to one observation. Conflicting creation dates
    have no trustworthy cohort; retain these and observations missing creation
    in all-time counts only. Conflicting merge dates or a merge before creation
    invalidate timing. Known bot authors are excluded; automated mergers count.
    """
    frame = _events(records, now)
    if frame.empty:
        return pd.DataFrame(columns=PR_RESPONSE_COLUMNS)
    merges = frame.loc[frame["activity_type"] == "merged_pull_request"]

    created = (
        frame.loc[frame["activity_type"] == "authored_pull_request"]
        .groupby(_PR_KEY, as_index=False)
        .agg(
            created_at=("occurred_at", "min"),
            creation_dates=("occurred_at", "nunique"),
            creation_author=("actor", "first"),
            creation_authors=("actor", "nunique"),
        )
    )
    merged = merges.groupby(_PR_KEY, as_index=False).agg(
        merged_at=("occurred_at", "min"),
        merge_dates=("occurred_at", "nunique"),
        merge_author=("target_author", "first"),
        merge_authors=("target_author", "nunique"),
    )
    prs = frame[_PR_KEY].drop_duplicates().merge(created, on=_PR_KEY, how="left", validate="one_to_one")
    prs = prs.merge(merged, on=_PR_KEY, how="left", validate="one_to_one")
    # Creation actor is authoritative. Fall back to a unique merge's target
    # author only to identify known bot-authored incomplete PRs, never to
    # fabricate creation evidence.
    authors = prs["creation_authors"].fillna(0)
    prs["author"] = (
        prs["creation_author"]
        .where(authors == 1)
        .fillna(prs["merge_author"].where((authors == 0) & (prs["merge_authors"] == 1)))
    )
    prs = prs.loc[~prs["author"].map(lambda login: pd.notna(login) and is_bot_login(login))].copy()
    # Do not assign ambiguous or missing creation dates to a reporting period.
    prs["created_at"] = prs["created_at"].where(prs["creation_dates"] == 1)
    prs["eligible"] = (
        (prs["creation_dates"] == 1)
        & (prs["creation_authors"] == 1)
        & (prs["merged_at"].isna() | ((prs["merge_dates"] == 1) & (prs["created_at"] <= prs["merged_at"])))
    ).fillna(False)

    prs = prs.merge(_first_reviews(frame, prs), on=_PR_KEY, how="left", validate="one_to_one")
    hour = pd.Timedelta(hours=1)
    prs["hours_to_first_review"] = (prs["first_review_at"] - prs["created_at"]) / hour
    prs["hours_to_merge"] = ((prs["merged_at"] - prs["created_at"]) / hour).where(prs["eligible"])
    prs = prs.rename(columns={"target_number": "pr_number"})
    return prs[PR_RESPONSE_COLUMNS].sort_values(["repo", "pr_number"], ignore_index=True)


def _percentile(values: pd.Series, q: float, *, min_sample: int = 1) -> float:
    """Return a percentile in hours or missing when the sample is too small."""
    observed = values.dropna()
    return (
        round(float(observed.quantile(q, interpolation="linear")), 1) if len(observed) >= min_sample else float("nan")
    )


def _stats(prs: pd.DataFrame) -> dict[str, float | int]:
    """Summarize a population with metric-specific sample counts."""
    to_review = prs["hours_to_first_review"]
    to_merge = prs["hours_to_merge"]
    eligible = int(prs["eligible"].sum())
    reviewed = int(to_review.notna().sum())
    return {
        "observed_prs": len(prs),
        "merged_prs": int(prs["merged_at"].notna().sum()),
        "timed_merged_prs": int(to_merge.notna().sum()),
        "eligible_prs": eligible,
        "incomplete_prs": len(prs) - eligible,
        "reviewed_prs": reviewed,
        "unreviewed_prs": eligible - reviewed,
        "reviewed_share": round(100 * reviewed / eligible, 1) if eligible else float("nan"),
        "median_hours_to_first_review": _percentile(to_review, 0.5),
        "p90_hours_to_first_review": _percentile(to_review, 0.9, min_sample=PR_RESPONSIVENESS_P90_MIN_SAMPLE),
        "median_hours_to_merge": _percentile(to_merge, 0.5),
        "p90_hours_to_merge": _percentile(to_merge, 0.9, min_sample=PR_RESPONSIVENESS_P90_MIN_SAMPLE),
    }


def responsiveness_summary(prs: pd.DataFrame, cutoff: datetime | None = None, *, by_repo: bool = False) -> pd.DataFrame:
    """Aggregate PRs by an inclusive creation-date lower bound.

    The transform has already applied the upper as-of bound. Missing or
    conflicting creation dates are visible only in all-time counts. The org
    row exists even when empty; repo rows require observations in the window.
    """
    selected = prs if cutoff is None or prs.empty else prs.loc[prs["created_at"] >= cutoff]
    if not by_repo:
        return pd.DataFrame([_stats(selected)], columns=SUMMARY_COLUMNS)
    return pd.DataFrame(
        [{"repo": repo, **_stats(group)} for repo, group in selected.groupby("repo", sort=True)],
        columns=REPO_SUMMARY_COLUMNS,
    )


def monthly_responsiveness(prs: pd.DataFrame) -> pd.DataFrame:
    """Summarize by UTC creation month, omitting unknown creation dates."""
    if prs.empty:
        return pd.DataFrame(columns=MONTHLY_COLUMNS)
    month = prs["created_at"].dt.strftime("%Y-%m")
    return pd.DataFrame(
        [{"month": key, **_stats(group)} for key, group in prs.groupby(month, sort=True)],
        columns=MONTHLY_COLUMNS,
    )
