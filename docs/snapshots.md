# Snapshot archive

Every publishable scheduled refresh appends its data API to the orphan branch
`data/snapshots`, so the dashboard has a queryable, diffable history instead of
only its latest state.

## Layout

The branch's working tree holds **one** snapshot — the most recent:

```
api/v1/                    the emitted JSON API, exactly as published
  manifest.json
  <org>/<section>.json
SNAPSHOT.json              the run's provenance: git sha, run id, per-dataset
                           watermarks and SHA-256s, failed pipelines, the
                           run's GitHub API spend (`api_usage`, see api-budget.md),
                           and what each incremental dataset's refresh did
                           (`dataset_refresh`, see below)
```

`dataset_refresh` has a `healthy` verdict, the `problems` that fail the
workflow's **Check dataset health** job, `warnings`, and per dataset: row counts
before and after, the repositories fully refreshed (and which of those were
backfills), deferred by the nightly budget, held (with how many runs in a row)
or retired, rows lost outside a full refresh, overdue full refreshes, and how
many runs the dataset has gone without shrinking. The rules are in
`data_sources/dataset_health.py`.

Repositories that have not completed their initial backfill in the current
dataset schema are listed as `unbackfilled`. They fail the health check immediately
and set `publication_blocked: true`. Both Pages deployment and snapshot archiving
are skipped until those repositories complete their initial backfill or are
retired. Successful repository slices are still cached for the next run, which
retries incomplete backfills even inside the reuse window. Ordinary health
failures for previously backfilled repositories retain the existing publication
policy.

History lives in the commits, not in dated directories. Each commit message
carries the lookup keys:

```
snapshot: 2026-08-06 run 31090950169 code 8930636
```

There are no chart PNGs: the snapshot is the JSON data API, and the dashboard
draws every chart from it.

## Reading it

```bash
# The latest snapshot's manifest
git show data/snapshots:api/v1/manifest.json

# The snapshot as of a date (rev-list finds the last commit before it)
SHA=$(git rev-list -1 --before=2026-08-01 origin/data/snapshots)
git show "$SHA:api/v1/hiero-ledger/repo.json"

# What changed between two runs
git diff <sha1> <sha2> -- api/v1/

# Just the section list, without checking anything out
git show <sha>:api/v1/manifest.json | jq '.orgs | keys'
```

Fetch the branch first if you have not already — it shares no history with
`main`, so a normal clone does not carry it:

```bash
git fetch origin data/snapshots
```

## Reading a snapshot's shape

Snapshots accumulate across API versions. Every one carries its own
`manifest.json` with the API `version` field, so a consumer reading a year-old
snapshot can tell what shape it holds rather than assuming today's. Check the
version before parsing anything older than the current release.

## Guarantees and non-guarantees

- **Only published data is archived.** The archive job runs after a successful
  refresh, so a run with failed pipelines never enters the history.
- **Re-runs are safe.** A run whose output is byte-identical to the branch tip
  commits nothing, so replays and manual dispatches do not create noise.
- **Deletions propagate.** The tree is cleared before each snapshot is written,
  so a section removed from the spec disappears from the latest snapshot rather
  than lingering as an orphan. Earlier commits keep it, which is the point.
- **No retention policy yet.** The repository and contributor detail documents
  ([entity-views.md](entity-views.md)) grew a snapshot to ~24 MB across ~1,660
  files (1.3 MB gzipped), and most of them change on every refresh because they
  carry their generation time, so re-measure the packed history after a few
  snapshots. Before them, one snapshot was ~3.5 MB of JSON across ~20 files,
  but consecutive snapshots are near-identical and git packs the deltas: a
  rehearsal of two snapshots (3.2 MB each on disk) packed to 632 KB of history
  in total. At the daily cadence that is likely tens of MB a year, so there is nothing to
  manage yet. Revisit if the branch gets large; it can be pruned or rewritten
  later without touching `main`.

## Adding a consumer

Read the branch rather than re-inventing persistence. Anything that needs
"what did this look like N weeks ago" — score trends, weekly digests,
regression detection on published metrics — should source it here.

## Historical maintainer roles

Calendar maintainer pipeline buckets use the governance configuration effective
immediately before the next UTC period starts (or at run time for an open
period). Before the first available configuration, contributors are general
users. Event and repository views retain current governance roles.

Live runs fetch first-parent governance Git history for each configured GitHub
source and write `governance_config_history_<org>_all.json` in the datasets
directory. Offline runs require this artifact; refresh live if it is missing
or invalid. Non-GitHub configuration overrides retain current-role attribution.

Malformed historical governance revisions are skipped with a warning.
The last valid configuration remains effective until a subsequent valid
revision or configuration deletion. Roles during malformed revisions
therefore reflect the last known valid state rather than verified roles
at those revisions.
