# Snapshot archive

Every successful scheduled refresh appends its data API to the orphan branch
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

## Compare snapshots offline

Use `compare-snapshots` to review changes in published results. Each argument
is a local **data root** containing `api/v1/manifest.json`. A root can be an
extracted archive, `outputs/data` or a preview's `data` directory. The command
reads no Git history, starts no pipelines and requires no GitHub token.

With two revisions of `origin/data/snapshots` already available locally and
dependencies installed, run these commands from the project root.

```bash
work=$(mktemp -d)
mkdir "$work/baseline" "$work/candidate"
git archive origin/data/snapshots^ | tar -x -C "$work/baseline"
git archive origin/data/snapshots  | tar -x -C "$work/candidate"
uv run --offline hiero-analytics compare-snapshots "$work/baseline" "$work/candidate" > review.md
uv run --offline hiero-analytics compare-snapshots "$work/baseline" "$work/candidate" --format json > review.json
```

For a local rebuild and an extracted dashboard preview, substitute the
directories that contain `api/` on your machine.

```bash
uv run --offline hiero-analytics compare-snapshots outputs/data preview/data
```

### Reading the report

The default Markdown report starts with the two inputs, coverage and counts.
JSON (`report_version: 1`) includes every headline metric, even unchanged ones.
Both formats use stable key order and omit the comparison time. Counts cover
every matched or one-sided entry in a valid document. Each chart and table
period includes at most the first 20 changed or incomparable examples and
the number omitted. The reader loads one document pair at a time.

- **Headline metrics** match on organisation, tab and exact label. A rename
  appears as a removal and an addition. Duplicate labels are ambiguous. Notes
  and methodology changes appear as context. Ordering, styling, generation
  times and freshness flags do not affect the metric status.
- **Charts** support schema 1 `timeseries` and `categories`. Match on
  organisation, chart ID, series key and bucket or category plus optional
  group. Different metrics, units, populations, axes, frequencies, time zones,
  window kinds or durations suppress comparisons. Equal-length trailing windows
  with different or unknown ends carry a warning. Shared partial buckets get
  no delta. An incoming or outgoing bucket has only one value.
- **Tables** compare base rows separately from each period. Keys are
  `contributor` for `profiles`, the pair `repo` and `user` for `repo`, and
  `login` for `affiliations` and `committeraffiliations`. The reader counts
  standalone roles once and recognises a committer-only parent by its
  `committer_affiliations.csv` source. A missing or duplicate row key invalidates
  that period. Column additions and removals are separate from cell changes.
- **Coverage** lists unsupported chart kinds, other tables, views and entity
  details. A listed document that is missing, malformed or incompatible is
  incomparable. An absent inventory entry is added or removed. A summary marked
  `partial` has unchanged matches and unresolved points or rows. A modified
  summary can also contain incomparable entries. Inspect the individual counts.

The signed delta is candidate minus baseline. Relative change is
`100 × delta / abs(baseline)`. For example, `22%` to `24%` is **+2 percentage
points** or **+9.09% relative**. At a zero baseline relative change is undefined
(JSON `null`), even for zero to zero. Missing fields, nulls, booleans and mixed
types have no numeric delta. Composite values such as `3 of 10` stay text.

Check both code revisions and data timestamps. When present, root-level
`SNAPSHOT.json` adds run IDs, failed pipelines and dataset fingerprints.
JSON also preserves dataset watermarks. Missing or unreadable sidecars produce
warnings. Agreement on a hash only establishes agreement on that recorded file.
Definitions, populations and exact dates may be absent from v1. To isolate code
changes, rerun both revisions against identical inputs and reporting periods.
The command makes no regression judgement.

A report on stdout returns **0**, including changes and coverage gaps.
Invalid roots, ambiguous versions, malformed manifests or unsafe references
return **1** with an error on stderr. Invalid arguments return **2**.

## Reading a snapshot's shape

Snapshots accumulate across API versions. Every one carries its own
`manifest.json` with the API `version` field, so a consumer reading a year-old
snapshot can tell what shape it holds rather than assuming today's. Check the
version before parsing anything older than the current release.

## Guarantees and non-guarantees

- **Only published data is archived.** The archive job runs after a successful
  refresh. A primary organisation failure prevents archiving. Failures for an
  extra organisation can appear in `SNAPSHOT.json`. Trial runs never archive.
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
