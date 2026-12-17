# GitHub API budget

What a refresh costs in GitHub API budget, what adding an organisation adds, and
why the refresh cadence is what it is. Every run reports its own spend, so this
document is meant to be kept honest with that data rather than with estimates.

## Where the numbers come from

Every request is attributed to the **organisation** and **dataset** (or pipeline,
for requests outside a persisted dataset) it was made for. The data
(`src/hiero_analytics/data_sources/usage.py`) is reported in two places, from the
same figures:

- the `api_usage` block of `SNAPSHOT.json` (archived with every snapshot), and
- the **GitHub API usage** table in the Actions job summary for the run.

Per organisation and dataset it records REST requests, GraphQL requests, and
GraphQL points spent; per run it also records the `rateLimit.remaining` GitHub
last reported.

Counting rules, so the numbers are read correctly:

- A request is counted **per HTTP response received**, so a retried request counts
  each attempt. A request that never got a response (connection error, timeout)
  is not counted.
- GraphQL points come from the `rateLimit.cost` GitHub returns, not an estimate.
- `graphql_remaining` is the *last* value observed. With concurrent workers
  "last" is approximate: use it as a gauge of how close a run came to the limit,
  not as an exact figure.
- Requests made outside any scope appear under `unattributed`. A large
  `unattributed` row means some fetch path is not scoped; it is a prompt to fix
  the scoping, not noise to ignore.

## The budget model

Two tokens can run the refresh, and they have different limits:

| Token | GraphQL budget | Notes |
| --- | --- | --- |
| `ANALYTICS_PAT` (classic PAT) | 5,000 points / hour | Used when the secret is configured. |
| Actions `GITHUB_TOKEN` | 1,000 points / hour per repository | Fallback, so forks keep working. |

(Limits as documented in the workflow comments; GitHub can change them.)

The client does not fail when the budget runs out: it sleeps until the window
resets and carries on. Budget therefore shows up as **wall time**, not errors,
which is why the workflow's job timeout is generous. Concurrency is capped by
`GITHUB_MAX_WORKERS` (3 in CI, 6 by default) to avoid secondary rate limits.

How much of that budget a run spends depends on how each dataset is fetched.
Most datasets follow one of two paths; the SBOM inventory is a replaceable snapshot:

| Path | Datasets (examples) | Behaviour on an existing dataset |
| --- | --- | --- |
| Reused (`load_or_fetch`) | `contributor_activity`, `ci_health`, `onboarding`, the REST `codeowner_and_runner` data | Reused with **no fetch** by a run's later pipelines while the last fetch is under 6 hours old (`DEFAULT_REUSE_MAX_AGE`, measured from `fetched_at`); every new run refetches. |
| Incremental (`fetch_incremental_by_repo`) | `issues`, `issue_label_events`, `merged_pr_difficulty`, `releases`, `pr_hip_references` | Fetches records updated since each repository's watermark **on every run**, regardless of age. Each repository is also refetched in full every 30 days (`full_refresh_after`), on its own staggered night, so a night carries about 1/30 of the org's full-fetch cost rather than all of it; a repository with no watermark yet (new to the org) is fetched in full the night it appears. |
| Replaceable snapshot | `sbom_inventory` | Lists repositories and collects their SBOM outcomes through the existing per-repo TTL cache. The asynchronous REST report endpoint requires a generation request and one or more polling/download requests per uncached repository. Unavailable and failed reports are not cached as successes. Offline replay makes no requests. |

A fresh CI runner restores the durable SBOM snapshot but not the local REST TTL
cache, so collection adds REST calls proportional to the number of repositories
and report polling. See [SBOM dependency landscape](sbom-landscape.md) for details.
The measured costs below predate this pipeline.

So a run's floor is not zero: the incremental datasets are always queried. The
reuse window only saves the datasets on the first path, and only within one run.

The dataset cache is restored between runs by `actions/cache`. If it is evicted,
the next run does one full fetch and then resumes incrementally.

This is why the cost of an organisation has two very different parts, and why
they are reported separately below.

Page size is not a budget lever. GitHub charges GraphQL points per node
requested, so a page of 25 costs the same points as a quarter of a page of 100
and only adds round trips. The client requests 100 nodes per page
(`GITHUB_GRAPHQL_PAGE_SIZE`) and shrinks only on the failure path: when GitHub
answers a query that ran too long with a 502 or 504, pagination halves the page
(never below `GITHUB_GRAPHQL_MIN_PAGE_SIZE`, default 10), retries the same
cursor, and doubles back up after three clean pages. Batched rounds shrink
together, since the round's cost is the sum of its repositories. A
`RESOURCE_LIMITS_EXCEEDED` error in a 200 response is handled the same way, and
the round's width (repositories per request, `GITHUB_GRAPHQL_BATCH_SIZE`) halves
with it. Aliases that succeeded in the same response are kept, so a failure
re-spends only the affected repositories' current page.

## Measured cost

Measured on 2026-10-09 against `hiero-hackers` with a personal classic PAT
(5,000 points/hour), `GITHUB_MAX_WORKERS=3`, from a developer machine.
`GITHUB_REPO=analytics` was set: repo-level pipelines (`onboarding`,
`contributor_profiles`) default to `hiero-sdk-python` and fail on an org that has
no repository of that name, so set `GITHUB_REPO` when measuring another org.

How to reproduce: `uv run hiero-analytics` with a token, then read the **GitHub
API usage** table in the job summary (`GITHUB_STEP_SUMMARY`), or `api_usage` in
`SNAPSHOT.json`. Measure cold start from an empty `outputs/` directory.

| Run | REST requests | GraphQL requests | GraphQL points | % of one hour (PAT) | Wall time |
| --- | ---: | ---: | ---: | ---: | --- |
| Cold start (empty `outputs/`) | 165 | 217 | 525 | 10.5% | 12m 12s |
| Warm, run straight after (nothing cleared) | 0 | 42 | 292 | 5.8% | 6m 19s |

Where the points go (GraphQL points, cold / warm):

| Dataset | Cold | Warm |
| --- | ---: | ---: |
| `merged_pr_difficulty` | 192 | 168 |
| `issue_label_events` | 86 | 56 |
| `contributor_activity` | 62 | reused |
| `org_overview` | 62 | reused |
| `issues` | 58 | 56 |
| `ci_health` | 28 | reused |
| `onboarding` | 20 | reused |
| `pr_hip_references` | 10 | 6 |
| `releases` | 6 | 5 |
| `hip_implementation` | 1 | 1 |
| `codeowner_and_runner` (REST) | 165 requests | reused |

Reading the table:

- The incremental datasets are most of the steady-state cost. Their warm cost
  (e.g. 168 of 192 points for `merged_pr_difficulty`) is close to their cold cost,
  so a delta fetch at this size is far from free. Why is not yet investigated.
- **Limits of this data.** The warm run came minutes after the cold run, so its
  deltas were as small as they get; a nightly run has a day to fetch and may
  cost somewhat more. It is a lower bound for steady state, not an average. It is
  also a single org and a single run of each kind, from a developer machine.

### Nightly production runs, per organisation

Since #537 every run records its spend per org. The scheduled refresh (Actions,
`ANALYTICS_PAT`, `GITHUB_MAX_WORKERS=3`) has been almost exactly the same each
night, read from `api_usage` in the archived `SNAPSHOT.json` files on the
`data/snapshots` branch:

| Run (UTC) | hiero-ledger points | hiero-ledger REST | hiero-hackers points | hiero-hackers REST | Total points | Wall time |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 2026-10-12 01:32 | 788 | 595 | 399 | 165 | 1,187 | 8 min |
| 2026-10-13 01:26 | 787 | 599 | 399 | 165 | 1,186 | 10 min |
| 2026-10-14 01:13 | 788 | 598 | 399 | 166 | 1,187 | 12 min |

Two notes on reading it:

- About 63 of hiero-ledger's points each night were in fact hiero-hackers'
  org-overview pipeline, which ran in the primary org's pass and fetched its own
  six-month activity window. It now runs under hiero-hackers' own scope and reads
  the persisted `contributor_activity` dataset instead, so those points are no
  longer spent at all.
- `graphql_remaining` after these runs was about 8,200 to 8,800, so the token in
  use has a larger hourly allowance than the 5,000 points listed above. Either
  way a nightly run uses well under a quarter of one hour's budget.

### A small org's first fetch: LFDT-CLPR

A local trial run on 2026-10-14 (`HIERO_ANALYTICS_TRIAL_ORGS=LFDT-CLPR`, a
personal PAT, `GITHUB_MAX_WORKERS=3`) fetched LFDT-CLPR, 5 public repositories,
from nothing:

| Org | GraphQL points | GraphQL requests | REST requests | Wall time |
| --- | ---: | ---: | ---: | --- |
| LFDT-CLPR, cold | 73 | 24 | 18 | about 22 seconds |

Its largest dataset was `merged_pr_difficulty` (30 points). Its nightly cost
will be lower still, so an org of this size is negligible against either token.

### Periodic full refreshes (projected)

Every repository of every org-wide dataset is refetched in full once every 30
days, on a night chosen for it (#623). A
full refresh costs a repository's extra pages over the one page its nightly
delta already pays for, so it only matters for repositories with history.
Projected from the 2026-11-01 nightly snapshot (1,000 points that night) by
pricing each extra page at that dataset's own points per repository that
night. This is an estimate, not a measurement:

| | Extra GraphQL points |
| --- | ---: |
| Deploy night (backfills of listed repositories with no rows) | about 155 |
| Average night | about 160 |
| Worst night | about 620 |
| One 30-day window | about 5,000 (about one full fetch of everything) |

The worst nights are each one large repository: `hiero-consensus-node`'s full
merged-PR history is about 580 points on its own, a floor no schedule can go
below without splitting one repository's refresh across nights. The stagger
puts each dataset's largest repositories on the least-loaded nights, and the
datasets' phases keep an org's largest repositories on different nights (here
1, 7, 13 and 19). If the job misses nights, at most twice a fair share of a
dataset's repositories are refreshed per run, most overdue first, until the
backlog drains. Even the worst night stays far inside one hour of either
token's budget.

## Forecast: adding one more organisation

Registering an org in `config/orgs.py` (see
[adding-an-organisation.md](adding-an-organisation.md)) adds two costs, and
they must not be summed into one number. The cheapest way to measure both for
a specific org is a trial run (`trial_orgs` on the workflow dispatch), whose job
summary has a row for the candidate org:

1. **A one-off cold fetch**, for `hiero-hackers`-sized orgs about 525 GraphQL
   points plus about 165 REST requests and roughly 12 minutes. Divide by the
   token's hourly limit to get the hours of budget it consumes. Scale by
   repository and activity volume for other orgs; `hiero-ledger`'s cold fetch
   has **not** been measured, though its nightly cost has (above).
2. **A recurring cost per run**, at least the warm figure (about 290 points for
   `hiero-hackers`), times runs per month (about 30 at the daily cadence), so
   about 8,700 points per month per org of this size.

Only the second matters for "does the schedule still fit?". The first matters
for "can this token and timeout survive onboarding?". The Actions
`GITHUB_TOKEN` has a lower hourly budget than a PAT (see above), so the cold
fetch of a large org is the case that needs `ANALYTICS_PAT` configured first.

## Cadence decision

**Current: refresh daily at 04:00 EAT, 01:00 UTC (`cron: '0 1 * * *'`), since
2026-10-10.** That is outside working hours for the maintainers (02:00-03:00 in
Central Europe, evening in the Americas), so a manual run
during the day has the hour's budget to itself. The reuse window
(`DEFAULT_REUSE_MAX_AGE`, 6 hours) only spans one run, so it does not have to
match the cron. `STALE_AFTER` (36 hours, `export/data_api.py`, mirrored in
`web/src/components/AppHeader.tsx`) does: it is one day plus 12 hours of slack,
so one missed night shows as stale.

Before that the refresh ran every 5 days (`cron: '0 9 */5 * *'`), so the
recent-activity windows were up to 5 days behind between runs.

Until 2026-10-10 the reuse window was 5 days, measured from the newest event
rather than the last fetch, and was meant to match the cron. It made runs skip
fetching: the dispatched run of 2026-10-09 reused the activity data of
2026-10-06, and `*/5` restarts each month, so runs 1 to 3 days apart (the 31st
then the 1st, or 26 February then 1 March) skip too. Each such run still ended
its Week, 1 month and 1 year windows at its own clock, so `hiero-ledger`'s
repository and contributor views showed days of missing activity as a quiet
week (for example, 0 issues opened in `hiero-sdk-python`'s Week against 9 on
GitHub). The change makes every run pull the contributor-activity delta, which
is cheap next to the incremental datasets.

**Budget for the daily run.** The dispatched run of 2026-10-09 (run
`37984987230`, `api_usage` in its `SNAPSHOT.json`) spent 970 GraphQL points and
760 REST requests across both orgs: 656 points and 595 requests for
`hiero-ledger`, 314 points and 165 requests for `hiero-hackers`. It reused
`contributor_activity`, which every run now fetches as a delta: about two
requests per repository, so on the order of 100 to 200 more points for
`hiero-ledger`'s 44 repositories (an estimate, not yet measured). That is about a
quarter of one hour's PAT budget, once a day, so the daily schedule has ample
headroom. Points for anyone revisiting it:

- Because incremental datasets are fetched on every run, total monthly cost
  scales roughly with the number of runs: about 30 runs a month now, against
  about 6 at the old cadence.
- Re-measure from the first nightly runs' `api_usage` and record the figures
  here; the Actions `GITHUB_TOKEN` fallback (1,000 points / hour) would not fit
  a cold fetch of `hiero-ledger` in one hour either way.

Record any change here with its supporting figures and the date.
