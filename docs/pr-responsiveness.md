# PR responsiveness

The Contributors tab's **PR review responsiveness** group describes the waiting
experience of contributors, not the performance of individual reviewers. The
`pr_responsiveness` pipeline uses the existing persisted
`contributor_activity` all-history dataset. It introduces no ingestion resource,
query, API calls beyond the shared dataset loader, or frontend-specific logic.

## Population and event definitions

A PR is identified by the pair (full repository name, PR number). Only PRs with
a recorded merge event and usable merge timestamp at or before the run's UTC
as-of instant are observed. Open PRs and PRs closed without merge are excluded;
these measurements can therefore understate delays across all PRs.

- **Eligible PRs:** observed merged PRs with a known human creation actor, one
  unique creation timestamp, and one unique merge timestamp no earlier than
  creation. Duplicate events at the same time do not inflate the counts.
- **Incomplete PRs:** observed merged PRs without reliable creation or merge
  evidence (including missing creation, inconsistent dates or conflicting
  creation authors). These are counted, but never used for durations. A PR with
  conflicting merge dates is counted in the earliest observed merge's window
  solely for diagnostics; neither conflicting date is used to compute waits.
  A missing or unparseable merge time cannot establish a window and is omitted.
  The historical store may lack events due to cutoffs, old snapshots,
  unavailable/deleted actors, or ingestion failures; a review or merge time
  must never be substituted for the creation time.
- **Bots:** exclude known bot-authored PRs using `domain.bots.is_bot_login`.
  If creation evidence is missing, a unique merge event's target author can
  identify a known bot author, but cannot establish eligibility. A human PR
  merged by a bot or with an unavailable merge actor still counts when the
  creation and merge evidence is valid. Truly unknown authors remain incomplete;
  bot identity is retained on merge events only, not on human activity events.
- **First review:** the earliest recorded submitted, non-pending GitHub
  pull-request review by someone other than the creation actor, excluding
  known bots. GitHub logins are matched case-insensitively. Submitted review
  states, including comment-only reviews, count; standalone issue/PR comments
  do not. Reviews before creation or after merge do not count.
- **Time to first review:** first qualifying review timestamp minus creation
  timestamp in elapsed hours. A PR with no qualifying review *observed* has
  no value for this metric, not zero.
- **Time to merge:** merge timestamp minus creation timestamp in elapsed hours.
  A zero-hour wait is valid when the timestamps match. Both metrics include
  nights, weekends and holidays; they are not business-hour or SLA measures.

No first-time/established contributor cohort is advertised. Even the
all-history activity dataset does not prove an author's first-ever contribution
(e.g. imported repositories, unavailable/deleted accounts and incomplete past
data). This follows the earlier review of #549: avoid an unsupported newcomer
label or a misleading all/unknown cohort split. The classification can be
revisited if reliable historical scope is established.

## Dataset compatibility

Contributor activity schema version 2 retains merge timestamps even when
the actor is a bot or unavailable, and retains the unfiltered target author
on merge events. Other activity events still use the existing bot filter;
human-activity views exclude bot/unattributed actors and hide bot target
authors. The per-repository TTL cache key also includes the schema version.

Version 1 snapshots cannot distinguish filtered bot authors from genuinely
unknown authors and lack automation merge events entirely. They are rejected
by the existing schema check: the next online run performs a full refresh of
the contributor-activity resource, not of unrelated datasets. Offline mode
requires a version 2 snapshot; seeding an old version 1 snapshot does not
recover the missing evidence.

To regenerate the contributor-activity dataset, run with a configured
GitHub token and offline mode disabled:

```sh
HIERO_ANALYTICS_OFFLINE=0 uv run hiero-analytics pr_responsiveness
```

Once the refresh succeeds, the same pipeline can run offline.

## Aggregation and outputs

The lifecycle join happens before period filtering. Reporting windows use the
merge timestamp, with inclusive start and end bounds. The Week, 1 month and
1 year windows are the rolling elapsed-day definitions in `domain/periods.py`;
all-time means all observed data through the as-of instant. Monthly summaries
group by UTC merge month; months with no observed merges are omitted and the
latest month may be partial.

Each row contains:

- Observed merged PRs = eligible + incomplete.
- Reviewed PRs = eligible PRs with a qualifying review observed; the reviewed
  share divides this count by eligible PRs (blank for an empty denominator).
- Median and 90th percentile elapsed hours, computed over valid samples for
  each duration independently, using linear interpolation. Medians require
  at least one observation. The 90th percentile requires at least ten
  observations of its own metric; ten eligible PRs may still have too few
  qualifying reviews. Read both statistics alongside the sample counts. A
  blank statistic is unavailable, not a zero wait.

The organisation summary has a row even for zero observations; repository
rows only appear for repositories with observations in the requested period.
All-time base CSVs and per-period variants are written with standard freshness
sidecars and a common `window_end` column:

- `pr_responsiveness.csv` and `pr_responsiveness_{7d,30d,365d}.csv`
- `pr_responsiveness_by_repo.csv` and `pr_responsiveness_by_repo_{7d,30d,365d}.csv`
- `pr_responsiveness_monthly.csv`

The dashboard spec publishes these as standard sections in the versioned data
API. It renders percentiles in hours, not percentages; review share is the
percentage column. No PR-level author or reviewer ranking is published.

## Verify with a real snapshot

Use a configured local `GITHUB_TOKEN` for the authenticated dataset seed (see
[contributing](../CONTRIBUTING.md)). In a checkout with no existing datasets, seed a version 2 snapshot (or run
the online command above if the available snapshot is still version 1):

```sh
uv run hiero-analytics seed-datasets
HIERO_ANALYTICS_OFFLINE=1 uv run hiero-analytics pr_responsiveness
uv run hiero-analytics data_api
```

Inspect the CSVs under `outputs/data/org/<org>/`. Check observed, eligible,
incomplete and reviewed counts and compare medians and 90th percentiles for
each window. The sidecars identify the revision and source dataset freshness.
An older snapshot can undercount recent periods; do not treat a stale dataset
or a missing review observation as proof of prompt or delayed feedback.

Then run `uv run pytest`, `uv run ruff check src tests` and
`uv run ruff format --check src tests`.
