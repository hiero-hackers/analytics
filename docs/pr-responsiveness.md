# PR responsiveness

The Contributors tab's **PR review responsiveness** group describes the waiting
experience of contributors, not the performance of individual reviewers. The
`pr_responsiveness` pipeline uses the existing persisted
`contributor_activity` all-history dataset. It introduces no ingestion resource,
query, API calls beyond the shared dataset loader, or frontend-specific logic.

## Population and event definitions

A PR is identified by (full repository name, PR number). Every PR with a
dated creation, review or merge event through the run's UTC as-of instant is
observed, including PRs that have not merged. The activity store does not
distinguish open PRs from PRs closed without a merge.

- **Eligible PRs:** observed PRs with a known human creation actor and one
  unique creation timestamp. A merge is optional; if observed, it must have a
  unique timestamp no earlier than creation. Identical events do not inflate
  counts.
- **Incomplete PRs:** observations with missing or conflicting creation or
  merge evidence. They are counted but never timed. Missing or conflicting
  creation timestamps appear only in all-time counts, not in a dated cohort.
  Review or merge time is never substituted for creation time.
- **Bots:** known bot-authored PRs are excluded. If creation evidence is
  missing, a unique merge target author can identify a bot, but cannot
  establish eligibility. Automated merges of human-authored PRs count.
  Unknown authors remain incomplete; PR creation and merge events preserve
  known bot identities, but GitHub may not expose an author's identity.
- **First review:** the earliest recorded approval (APPROVED) or request for
  changes (CHANGES_REQUESTED) by a human other than the PR author, including
  reviews subsequently dismissed (DISMISSED). A dismissal does not undo
  feedback already received: use the original submission timestamp, not the
  dismissal time. This also keeps first-review timing consistent when an
  incremental snapshot still holds the pre-dismissal state. Comment-only,
  pending and unknown review states do not count. Logins are matched
  case-insensitively. Reviews before creation, after the as-of instant, or
  after an observed merge do not count. The stored review state is the state
  at collection time, not a history of state changes.
- **Time to first review:** elapsed hours from creation to first qualifying
  review, only when such a review is observed. No observed feedback is not
  a zero-hour wait and is not proof that none occurred.
- **Time to merge:** elapsed hours from creation to merge, only for eligible
  PRs with a merge. Both waits include nights, weekends and holidays; an
  actual zero-hour wait is valid.

No first-time/established contributor cohort is advertised. Even the
all-history activity dataset does not prove an author's first-ever contribution
(e.g. imported repositories, unavailable/deleted accounts and incomplete past
data). This follows the earlier review of #549: avoid an unsupported newcomer
label or a misleading all/unknown cohort split. The classification can be
revisited if reliable historical scope is established.

## Dataset compatibility

Contributor activity schema version 3 retains known bot authors on PR
creation events, even when a PR never merges. It also retains the version 2
merge timestamps when the merger is a bot or unavailable, and unfiltered
target authors on merge events. Issue and review actors retain their existing
bot filter; human-activity views exclude bot/unattributed actors and hide bot
target authors. The per-repository TTL cache key includes the schema version.

Version 1 snapshots lack automated/unattributed merge evidence. Version 2
snapshots also cannot distinguish unmerged bot PRs from unknown-author PRs
because bot creation events were omitted. Both are rejected by the existing
schema check: the next online run performs a full refresh of the
contributor-activity resource, not of unrelated datasets. Offline mode
requires a version 3 snapshot; seeding an older snapshot does not recover
the missing evidence.

If a repository fails its first version 3 backfill, successful repository
slices are cached, but the scheduled run fails dataset health and skips Pages
deployment and the durable snapshot archive. The next online refresh retries
the missing history. See [snapshot health](snapshots.md) for the policy.

To regenerate the contributor-activity dataset, run with a configured
GitHub token and offline mode disabled:

```sh
HIERO_ANALYTICS_OFFLINE=0 uv run hiero-analytics pr_responsiveness
```

Once the refresh succeeds, the same pipeline can run offline.

## Aggregation and outputs

The lifecycle join happens before period filtering. Reporting windows use the
creation timestamp with inclusive bounds. The Week, 1 month and 1 year
windows use the rolling elapsed-day definitions in `domain/periods.py`.
All-time includes incomplete observations with unknown creation dates.
Monthly summaries group by UTC creation month; months without known creations
are omitted.

Each row contains:

- Observed PRs = eligible + incomplete.
- Eligible PRs = reviewed + no feedback observed; reviewed share is reviewed
  divided by eligible (blank when none are eligible).
- Observed merged PRs include incomplete merges; timed merged PRs are the
  sample for merge waits.
- Median and 90th percentile elapsed hours are calculated independently for
  review and merge, using linear interpolation. Medians require at least one
  observation and 90th percentiles require ten observations of that metric.
  A blank statistic is unavailable, not a zero wait.

Recent creation cohorts have had less time to receive feedback or merge.
Review waits describe only observed qualifying reviews, not the waiting time
of the unreviewed population. Read review share and sample counts alongside
the waits. The new population, review definition and creation-date windows
differ from the former merged-only metrics; old and new snapshots should not
be compared as if they measured the same thing.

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
[contributing](../CONTRIBUTING.md)). In a checkout with no existing datasets,
seed a version 3 snapshot (or run the online command above if the available
snapshot is older):

```sh
uv run hiero-analytics seed-datasets
HIERO_ANALYTICS_OFFLINE=1 uv run hiero-analytics pr_responsiveness
uv run hiero-analytics data_api
```

Inspect the CSVs under `outputs/data/org/<org>/`. Check observed, eligible,
incomplete, reviewed, no-feedback and timed-merge counts and compare medians and 90th percentiles for
each window. The sidecars identify the revision and source dataset freshness.
An older snapshot can undercount recent periods; do not treat a stale dataset
or a missing review observation as proof of prompt or delayed feedback.

Then run `uv run pytest`, `uv run ruff check src tests` and
`uv run ruff format --check src tests`.
