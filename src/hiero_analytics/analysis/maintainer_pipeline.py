"""Analytics helpers for maintainer-pipeline role classification.

This module classifies contributor activity records, including both
pull request and issue activity, into governance roles and builds
aggregated pipeline tables.

The time views are one rule at four resolutions — a person counts for a bucket
if they were active anywhere in it — so the tabs zoom rather than disagree:
all time by year, the last year by month, the last month by week, the last week
by day. The repository view is the odd one out: it is a trailing activity
window rather than a bucket, because "which repos are alive now" is a different
question from "how has this moved".
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pandas as pd

from hiero_analytics.analysis.dataframe_utils import records_to_dataframe
from hiero_analytics.data_sources.models import ContributorActivityRecord
from hiero_analytics.domain.bots import is_bot_login
from hiero_analytics.domain.repos import bare_repo

STAGE_COLUMNS = ["general_user", "triage", "committer", "maintainer"]

# For the yearly rollup: rank a person's roles so we can keep only their highest.
_STAGE_RANK = {stage: rank for rank, stage in enumerate(STAGE_COLUMNS)}

# Window of days used to determine "active" contributors.
ACTIVE_WINDOW_DAYS = 183

_MAINTAINER_ACTIVITY_TYPES = {
    "authored_issue",
    "authored_pull_request",
    "reviewed_pull_request",
    "merged_pull_request",
}


def activity_to_role_dataframe(
    records: list[ContributorActivityRecord],
    repo_role_lookup: dict[str, dict[str, str]],
) -> pd.DataFrame:
    """Classify each contributor activity record by governance role.

    Includes ``occurred_at`` so downstream aggregations can apply per-year
    activity windows without re-fetching.
    """

    def to_row(record: ContributorActivityRecord) -> dict[str, object] | None:
        if record.activity_type not in _MAINTAINER_ACTIVITY_TYPES:
            return None

        # Automation accounts (bots) aren't people in the maintainer pipeline.
        if not record.actor or is_bot_login(record.actor):
            return None

        repo_name = bare_repo(record.repo)
        actor_key = record.actor.strip().lower()
        role = repo_role_lookup.get(repo_name, {}).get(actor_key, "general_user")

        # Normalize to UTC so downstream window comparisons never hit
        # a naive-vs-aware mismatch.
        occurred_at = record.occurred_at
        occurred_at = occurred_at.replace(tzinfo=UTC) if occurred_at.tzinfo is None else occurred_at.astimezone(UTC)

        return {
            "repo": repo_name,
            "actor": record.actor,
            "occurred_at": occurred_at,
            "year": occurred_at.year,
            "stage": role,
        }

    return records_to_dataframe(
        records,
        to_row,
        ["repo", "actor", "occurred_at", "year", "stage"],
    )


def _counts_by_bucket(labelled: pd.DataFrame, bucket_col: str) -> pd.DataFrame:
    """Count distinct people per ``_bucket`` under their highest governance role.

    ``labelled`` must carry a ``_bucket`` column holding each row's
    chronologically-sortable period label. Each person is counted once per bucket,
    under the highest role they held in any repo that period, so the stacked bands
    are mutually exclusive and a bucket's total is the number of distinct active
    people.
    """
    highest = (
        labelled.assign(_rank=labelled["stage"].map(_STAGE_RANK))
        .sort_values("_rank")
        .drop_duplicates(subset=["_bucket", "actor"], keep="last")
    )

    counts = (
        highest.groupby(["_bucket", "stage"])["actor"]
        .nunique()
        .unstack(fill_value=0)
        .reindex(columns=STAGE_COLUMNS, fill_value=0)
        .reset_index()
        .rename(columns={"_bucket": bucket_col})
        .sort_values(bucket_col)
    )

    return counts.astype({column: int for column in STAGE_COLUMNS})


RoleLookup = Callable[[datetime, bool], dict[str, dict[str, str]]]


def _historical_stages(
    labelled: pd.DataFrame, frequency: str, lookup: RoleLookup | None, now: datetime | None
) -> pd.DataFrame:
    if lookup is None:
        return labelled
    now = now or datetime.now(UTC)
    result = labelled.copy()
    for bucket, group in result.groupby("_bucket"):
        if frequency == "year":
            end = datetime(int(bucket) + 1, 1, 1, tzinfo=UTC)
        elif frequency == "month":
            year, month = map(int, bucket.split("-"))
            end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC)
        elif frequency == "week":
            year, week = map(int, bucket.split("-W"))
            end = datetime.fromisocalendar(year, week, 1).replace(tzinfo=UTC) + timedelta(days=7)
        else:
            end = datetime.fromisoformat(bucket).replace(tzinfo=UTC) + timedelta(days=1)
        roles = lookup(min(end, now), now < end)
        result.loc[group.index, "stage"] = [
            roles.get(repo, {}).get(actor.strip().lower(), "general_user")
            for repo, actor in zip(group["repo"], group["actor"], strict=True)
        ]
    return result


def build_maintainer_monthly_pipeline(
    stage_df: pd.DataFrame, *, role_lookup: RoleLookup | None = None, now: datetime | None = None
) -> pd.DataFrame:
    """Build monthly counts of distinct active people by their highest governance role.

    Each person is counted once per calendar month, under the highest role they held
    in any repo that month. Counts are strictly per-month (not a trailing window):
    someone active one month but not the next appears only in the month they were
    active, and the current, in-progress month reflects activity month-to-date.
    """
    if stage_df.empty:
        return pd.DataFrame(columns=["month", *STAGE_COLUMNS])

    # Vectorized 'YYYY-MM' label (occurred_at is UTC-normalized upstream).
    labelled = stage_df.assign(_bucket=stage_df["occurred_at"].dt.strftime("%Y-%m"))
    return _counts_by_bucket(_historical_stages(labelled, "month", role_lookup, now), "month")


def build_maintainer_weekly_pipeline(
    stage_df: pd.DataFrame, *, role_lookup: RoleLookup | None = None, now: datetime | None = None
) -> pd.DataFrame:
    """Build weekly counts of distinct active people by their highest governance role.

    Each person is counted once per ISO week (Mon–Sun), under the highest role they
    held in any repo that week. Counts are strictly per-week (not a trailing window),
    and the current, in-progress week reflects activity week-to-date.
    """
    if stage_df.empty:
        return pd.DataFrame(columns=["week", *STAGE_COLUMNS])

    # Vectorized 'YYYY-Www' ISO-week label.
    iso = stage_df["occurred_at"].dt.isocalendar()
    week_label = iso["year"].astype(str).str.zfill(4) + "-W" + iso["week"].astype(str).str.zfill(2)
    labelled = stage_df.assign(_bucket=week_label)
    return _counts_by_bucket(_historical_stages(labelled, "week", role_lookup, now), "week")


def build_maintainer_daily_pipeline(
    stage_df: pd.DataFrame, *, role_lookup: RoleLookup | None = None, now: datetime | None = None
) -> pd.DataFrame:
    """Build daily counts of distinct active people by their highest governance role.

    The finest bucket the tab row offers: the last week, one bar per day. Counts
    are strictly per-day, and today's bar reflects activity so far today.
    """
    if stage_df.empty:
        return pd.DataFrame(columns=["day", *STAGE_COLUMNS])

    labelled = stage_df.assign(_bucket=stage_df["occurred_at"].dt.strftime("%Y-%m-%d"))
    return _counts_by_bucket(_historical_stages(labelled, "day", role_lookup, now), "day")


def build_maintainer_yearly_pipeline(
    stage_df: pd.DataFrame, *, role_lookup: RoleLookup | None = None, now: datetime | None = None
) -> pd.DataFrame:
    """Build calendar-year counts of distinct active people by their highest role.

    Anyone active at any point in the year counts for that year — the same
    whole-bucket rule the daily, weekly, and monthly builders use, so every tab
    answers one question at a different resolution.

    Each person is counted once per year, under the highest role they held in any
    repo, so the stacked bands stay mutually exclusive and a year's total is the
    number of distinct active people.

    Past-year bars are stable across refreshes: a completed year's events cannot
    change, and nothing here depends on the run date. Only the current year moves,
    and only because the year is still in progress.
    """
    if stage_df.empty:
        return pd.DataFrame(columns=["year", *STAGE_COLUMNS])

    labelled = stage_df.assign(_bucket=stage_df["year"])
    return _counts_by_bucket(_historical_stages(labelled, "year", role_lookup, now), "year")


def build_maintainer_repo_pipeline(
    stage_df: pd.DataFrame,
    *,
    active_window_days: int | None = ACTIVE_WINDOW_DAYS,
    today: datetime | None = None,
) -> pd.DataFrame:
    """Build repository-level active contributor counts per governance stage.

    Counts contributors active within the trailing ``active_window_days``
    window ending today; ``None`` means all recorded time, so the same builder
    serves every span tab of the by-repository card.
    """
    if stage_df.empty:
        return pd.DataFrame(columns=["repo", *STAGE_COLUMNS])

    if active_window_days is None:
        active_df = stage_df
    else:
        cutoff = (today or datetime.now(UTC)) - timedelta(days=active_window_days)
        active_df = stage_df[stage_df["occurred_at"] >= cutoff]

    if active_df.empty:
        return pd.DataFrame(columns=["repo", *STAGE_COLUMNS])

    by_repo = (
        active_df.groupby(["repo", "stage"])["actor"]
        .nunique()
        .unstack(fill_value=0)
        .reindex(columns=STAGE_COLUMNS, fill_value=0)
        .reset_index()
    )

    by_repo["total"] = by_repo[STAGE_COLUMNS].sum(axis=1)
    by_repo = by_repo.sort_values("total", ascending=False).drop(columns=["total"])

    return by_repo.astype({column: int for column in STAGE_COLUMNS})


def last_calendar_buckets(now: datetime, count: int, freq: str) -> list[str]:
    """The last ``count`` calendar bucket labels ending at ``now``'s bucket, oldest first.

    ``freq`` is ``"day"`` ('YYYY-MM-DD'), ``"week"`` (ISO 'YYYY-Www'), or
    ``"month"`` ('YYYY-MM') — the label formats the pipeline builders emit.
    """
    if freq == "day":
        return [(now.date() - timedelta(days=i)).strftime("%Y-%m-%d") for i in reversed(range(count))]
    if freq == "week":
        monday = now.date() - timedelta(days=now.date().weekday())
        weeks = [(monday - timedelta(weeks=i)).isocalendar() for i in reversed(range(count))]
        return [f"{iso.year:04d}-W{iso.week:02d}" for iso in weeks]
    if freq == "month":
        year, month = now.year, now.month
        labels = []
        for _ in range(count):
            labels.append(f"{year:04d}-{month:02d}")
            year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        return list(reversed(labels))
    raise ValueError(f"unknown bucket frequency: {freq!r}")
