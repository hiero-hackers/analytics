# Architecture

How `hiero_analytics` is put together, for contributors. This is the top-down map;
each module's own docstring is the authoritative detail.

The system is a batch pipeline: **fetch** GitHub data → **analyze** it into tables →
**emit** tables and a versioned JSON data API, which the web dashboard
(`web/`, a static Vite + React app) renders. It is an application, not a library —
its public surface is the `hiero-analytics` CLI, the data API, and the dashboard,
not an importable Python API.

## Layers

Packages form a strict, acyclic, downward-only dependency graph. Nothing in a lower
layer imports from a higher one (enforceable by reading imports; there are zero
violations today).

```
config, domain          base vocabulary — no internal dependencies
      ▲
data_sources            fetch + cache + persist GitHub data
      ▲
analysis                pure DataFrame transforms (no I/O, no network)
      ▲
export                  write CSVs and emit the JSON data API
      ▲
dashboard_spec          declarative: which charts/tables the dashboard shows
      ▲
pipelines, cli          orchestration — wire a fetch → analysis → output run
```

- **`config`** — paths, env parsing (`env.py` clamps/validates), chart colour
  constants, logging. `.env` is loaded once in `config/__init__`, before any
  config module reads the environment.
- **`domain`** — the shared vocabulary that everything agrees on: `roles`
  (`ROLE_PRIORITY`, `permission_to_role`), `repo_categories`, `bots`, `labels`,
  `periods` (the rolling activity windows), `recency`, `repos`. Pure data and
  predicates; no I/O. If two layers need to agree on a concept, it lives here.
- **`data_sources`** — everything touching GitHub. Transport (`github_client` owns
  all retry/backoff/rate-limit handling; `rate_limit` is a pure policy;
  `adaptive_limiter` an AIMD concurrency limiter), ingestion (`github_ingest/`),
  persistence (`dataset_store`, `cache`, `serialization`), `models`, and
  `governance_config`, and `affiliations` (the curated login -> organisation map).
  `usage` attributes every request to the org and dataset it was made for
  (a context-scoped ledger; the numbers feed `SNAPSHOT.json` and the Actions job
  summary — see [api-budget.md](api-budget.md)).
- **`analysis`** — pure transforms from record lists / DataFrames to output
  DataFrames. No network, no file I/O beyond what it is handed. This is the most
  heavily unit-tested layer and the safest to refactor.
- **`export`** — `export/save` writes CSVs plus a `.csv.meta.json` sidecar
  (`generated_at`, `git_sha`, `record_count`); `export/chart_data` builds the
  JSON chart documents from those CSVs; `export/data_api` emits the JSON
  documents the web dashboard fetches. It is data-agnostic beyond `config`,
  `domain`, and the spec.
- **`dashboard_spec`** — pure data: one module per dashboard *family*
  (`contributors`, `governance`, `onboarding`, `hips`, `security`, `community`)
  declaring its charts (keyed by chart id), notes, methodology, and optionally its table sections,
  its own "how to read this" glossary, and a module that builds views a table or
  chart gallery cannot express. The package `__init__` assembles them and fails
  loudly if two families claim the same chart.
- **`pipelines` / `cli`** — the orchestration layer. Each pipeline reads a fetch,
  runs analysis, and writes outputs.

## The registries

Extensibility flows through four declarative registries rather than scattered
special-casing. Adding a capability means adding a registry entry, not editing a
dispatcher.

**Pipeline registry** (`pipelines/__init__.py`). Each `Pipeline` declares its name
(= module name = CLI subcommand), description, CLI options (`org`/`repo`), whether it
is `offline`-capable, whether it is in the default full run, and the org
capabilities it `requires` (empty by default, meaning it runs for every org). Both
the CLI (`cli.py`) and the orchestrator (`pipelines/run_all.py`) are driven by this
list. *To add a pipeline:* create `pipelines/<name>.py` with a `main(org=ORG)`,
append one `Pipeline(...)` entry, and add `requires=` only if it needs a governance
config, a proposals repo, or another capability.

**Ingestion resource registry** (`data_sources/github_ingest/`). Each
`OrgIncrementalResource` declares a fetched dataset's name, model, record identity
(`key_of`), and watermark accessor (`updated_at_of`). The shared skeleton
(`incremental.py`) owns the fetch shape — full fetch on first run, guarded
since-delta afterwards, periodic forced refresh, dataset-store persistence — so a new
resource is a declaration plus its query plumbing, not another copy of the skeleton.
See `ORG_INCREMENTAL_RESOURCES`.

**Dashboard family registry** (`dashboard_spec/__init__.py`). A family module is a
pure-data description of one dashboard tab; the package discovers what each one
opts into by attribute, so the renderer never names a family. `SECTION_SPECS` adds
filterable tables (`TABLE_FAMILIES`); `GLOSSARY_HTML` replaces the shared column
glossary with the tab's own (`MACRO_GLOSSARIES`); `CUSTOM_VIEWS_MODULE` names a
module exposing `build_views(org, org_data_dir)` for views that are neither a
table nor a chart gallery (`CUSTOM_VIEW_MODULES`) — the HIPs tab's governance
board and coverage matrix are built that way, in `export/hip_views.py`.
*To add a family:* create the module, list it in `_FAMILIES`.

**Org registry** (`config/orgs.py`). Each `OrgProfile` names one GitHub
organisation and the capabilities it has (`governed`, `org_overview`, `hips`,
`discord`). The orchestrator schedules pipelines by those capabilities and the
spec assembles cards by them, so nothing else names an org (see
[Multi-org](#multi-org)). *To add an org:* append one profile.

## Data flow and persistence

**The data API.** After the pipelines write their tables, `export/data_api.py`
emits `outputs/data/api/v1/` — one JSON document per spec-listed section plus a
`manifest.json` (orgs, sections, chart sections, bespoke views, per-macro
glossaries, provenance). It is the consumption
contract for everything downstream of the pipelines (the web dashboard,
notebooks, external tools), and it enforces the producer↔spec agreement: a
produced table missing a spec-declared column fails the emit, so a renamed
output is a red build rather than a silently blank dashboard column. Breaking
shape changes bump the version directory; `v1` is additive-only, with one recorded exception (October 2026): the PNG-only variant fields `file`, `width` and `height` were removed when chart PNGs were retired. No consumer read them, so the version was not bumped. A chart variant is listed when every CSV its source names exists (a network also needs its edge list), its sidecar does not record zero rows, and the chart document built from it has something to draw — so a span tab whose window is empty stays off the card. Each org also
publishes repository and contributor detail documents (an index of each, plus one
lazily fetched document per entity) from the `entity_activity` pipeline's tables;
see [entity-views.md](entity-views.md).

**The web dashboard.** `web/` is a static Vite + React app deployed at the Pages
site root with `data/api/` nested beneath it. It is manifest-driven:
it renders whatever orgs, sections, chart sections, and metric tiles the API
lists, so adding analytics rarely requires frontend changes. Its styles live in
`web/src/app.css` on shadcn/ui (see [web/README.md](../web/README.md)).


A pipeline's `main(org=ORG)` obtains a GitHub client + output dirs from
`pipelines/_shared` (one shared client per process), fetches records, runs `analysis`
transforms, and writes CSVs (with sidecars) under `outputs/data/org/<org>/`.

Fetching is **incremental** and has two persistence layers, by design:

- **`cache`** — a short-TTL cache for repeated within-day runs (e.g. per-repo
  fetches). Disposable.
- **`dataset_store`** — the durable "system of record" for org-wide datasets. Keeps
  full history and a watermark *per repository*; later runs fetch only the delta
  since each repository's watermark and merge it (idempotent upsert). A repository
  with no watermark (first run, or one that joined the org later) is fetched in full.
  A repository whose fetch fails *holds* its own watermark so the gap refetches next
  run rather than being lost; any other delta failure falls back to a full fetch.
  Every repository is fully refreshed at least every 30 days, on staggered nights,
  which replaces its rows and so drops what a delta cannot see (deletions, transfers).
  A repository that leaves the org has its rows retired once a direct lookup confirms
  it is gone; one renamed inside the org is retired the night its new name is fetched.
  A successful fetch never advances a watermark past the moment that fetch started
  (the newest record's `updated_at` is capped there), because a fetch can run for
  many minutes and an item changed mid-run would otherwise fall between two runs;
  the 10-minute overlap only absorbs clock skew. Gaps the earlier, uncapped rule may
  have left heal at the next scheduled full refresh, with no version bump.
  Each dataset is refreshed at most once per run, however many pipelines read it.
  Reuse is bounded (`load_or_fetch` refuses data older than a few hours).
  Both stores fail safe: a corrupt file is a cache miss. Each resource declares a
  record `schema_version`, and bumping it invalidates that resource's dataset only.
  The `dataset_store` and `dataset_health` module docstrings have the details.

`run_all` executes the default pipelines in order, isolating failures (one bad
pipeline can't sink the run; CI still sees a non-zero exit), then emits the data
API once.

### Contributor activity types

`ContributorActivityRecord.activity_type` is the vocabulary the activity heatmaps
and contributor profiles are scored from:

| Activity type | Source |
|---|---|
| `authored_issue`, `authored_pull_request`, `reviewed_pull_request`, `merged_pull_request` | GraphQL (`github_ingest.contributors`) |

### PR responsiveness

The `pr_responsiveness` pipeline derives elapsed first-review and merge waits from
the same persisted activity dataset. See [PR responsiveness](pr-responsiveness.md)
for the observation rules, period selection, output contract and limitations.

### SBOM dependency landscape

The `sbom_landscape` pipeline assembles the existing GitHub dependency graph
fetcher's normalized package records and coverage outcomes into one durable
repository inventory snapshot. The analysis layer derives adoption, reported
version distribution, ecosystem and repository profiles, and repository
overlap; unavailable inventories remain distinct from readable empty reports.
The pipeline replaces the snapshot rather than appending events, and supports
offline replay. See [SBOM dependency landscape](sbom-landscape.md) for metric
definitions, refresh behavior, and limitations.

### Repository growth timeline

An org-level signal using the `createdAt` timestamp that the repos GraphQL query
already returns. The `repo_growth` pipeline (`analysis/repo_growth`,
`pipelines/repo_growth`) aggregates repos by creation month and writes two timeline
tables, which the dashboard draws as line charts:

- **Repos created per month** — the pace at which the org spins up new work.
- **Cumulative repo count** — total repos over time (steeper = faster growth).

This needs no extra token, has no retention window, and goes back to the org's
founding. It answers "how fast is the org growing?" and sits alongside the
contributor charts.

## Provenance

Nothing generated is committed, and each Pages deploy overwrites the last, so an
artifact has to carry its own identity. `provenance` resolves two facts — the
oldest dataset watermark (`data as of`) and the code revision (`GITHUB_SHA` in
CI, `git rev-parse` locally, suffixed `-dirty` on an uncommitted tree) — and they
are applied in three places:

- **The dashboard** stamps the generation time and revision in its page footer
  (from the manifest's provenance block), on top of the per-section `data as of`
  badges fed by the `.meta.json` sidecars that `export/save.write_output_meta`
  writes next to each CSV (they also carry `record_count`). CSVs downloaded from a table carry the same stamp as
  `#` comment lines.
- **The dataset snapshot** is archived per CI run as an immutable artifact,
  carrying a `SNAPSHOT.json` manifest (revision, per-dataset watermark and
  SHA-256, and any failed pipelines). This is distinct from the Actions *cache*
  of the same directory: the cache is mutable, evictable, and only reachable by
  the next run, so it can't answer "which data drew this view?".

## Multi-org

`config/orgs.py` is the single source of truth: one `OrgProfile` per org, and
everything org-shaped reads it instead of naming orgs. **Adding an org is adding
one profile**; [adding-an-organisation.md](adding-an-organisation.md) is the
checklist.

A profile's fields map to *capabilities* (`config.orgs.CAPABILITIES`), the join
between the three places that care about an org:

| Capability | Profile field | Pipelines that `require` it | Spec key |
|---|---|---|---|
| `governed` | `governed` + `governance_url` | `maintainer_pipeline`, `role_coverage`, `affiliation` | `"@governed"` |
| `org_overview` | `org_overview` | `org_overview` | `"@org_overview"` |
| `hips` | `hip_proposals_repo` | `hip_implementation` | `"@hips"` |
| `discord` | `discord` | `discord_analytics` (CLI-only) | `"@discord"` |

- **Which orgs run.** `config.orgs.rendered_orgs()`: the primary org
  (`GITHUB_ORG`, default `hiero-ledger`), then the registry's `extra` orgs
  (narrowed by `GITHUB_EXTRA_ORGS` when set), then any trial orgs
  (`HIERO_ANALYTICS_TRIAL_ORGS`, unregistered, run once for evaluation). The env
  is a view over the registry, never a second roster.
- **Which pipelines run for an org.** `run_all` loops over the rendered orgs and
  runs each default-run pipeline whose `requires` the org's capabilities cover.
  Repo-scoped pipelines (`GITHUB_REPO`) run for the primary org only. Each
  pipeline receives the org explicitly and runs under that org's API usage
  scope, so `SNAPSHOT.json` attributes spend per org.
- **Which cards an org gets.** A family's `charts` compose per org
  (`chart_specs_for_org` in `dashboard_spec/_assembly.py`): `"*"` cards for
  every org, then the `"@<capability>"` cards the org has. A bare org key is
  supported for a one-off but a spec test forbids it in the shipped spec. A tab
  an org has nothing for shows the family's `ABSENT_NOTE`.
- **Governance is per org.** `fetch_governance_config(org)` resolves the
  profile's `governance_url` and snapshots it under an org-scoped path; each
  org's own `blanket_teams` are excluded from its per-repo role holders. An
  ungoverned org gets an empty config and never inherits another org's roles.
- **The data API** lists orgs primary first, then in registry order, and gives
  each its `display_name`, `github_url` and optional `brand`, which the web app
  uses for the switcher label and the top-left logo.

**Failure policy.** A failure confined to an extra or trial org is recorded
(labelled `pipeline[org]`) in `SNAPSHOT.json` and the job summary but does not
fail the run, so one org's outage cannot hold every org's dashboard back. A
primary-org failure, a missing snapshot manifest or a data API failure still
exits non-zero. `hiero-analytics all --strict`, used by PR previews, fails on
any failure. Before fetching, each org's login is checked against GitHub's
spelling, since output paths and `owner/repo` joins are case-sensitive; offline
runs skip an extra org that has no cached datasets yet.

Two tests keep this true: `tests/test_org_literals.py` fails on an org login
written anywhere in `src/` outside the registry, and the output contract
(`tests/contracts/`) runs a synthetic governed extra org and a plain extra org
alongside the primary and asserts what each one gets.

## The dashboard contract

The data API is assembled by `export/data_api` from whatever CSVs exist,
following `dashboard_spec`. The join key between producer (a pipeline) and consumer
(the spec) is the **chart id** and its `sources` (source CSV filenames) — a fragile, stringly-typed seam. Two test
tiers guard it:

- `tests/dashboard_spec/` — internal spec consistency (every note/methodology entry
  references a listed chart id; section groups cover the declared sections).
- `tests/contracts/test_output_contract.py` — runs the whole default pipeline set
  against synthetic fetches into a temp `outputs/` and asserts every spec-listed CSV
  and every chart source dataset is actually produced (and no orphans), and that the API lists a
  document for every produced section. This is what makes a renamed output fail
  loudly instead of silently blanking a dashboard section.

Every CSV is written with a `<name>.csv.meta.json` freshness sidecar; each API
section document carries the sidecar's timestamp and a `stale` flag past the
refresh cadence, which the dashboard shows as a per-section "data as of …" badge —
so a silently-reused stale CSV is visible to viewers.

## Test conventions

`tests/` mirrors `src/` package-for-package, with one addition: `tests/contracts/`
holds the cross-layer tests (README ↔ pipeline registry, outputs ↔ dashboard spec).
Analysis tests feed DataFrames into pure functions (robust to refactor); pipeline
tests are integration-style, stubbing the fetch layer at the pipeline module's
namespace and asserting the output files. Coverage floor is enforced in CI.

## Where things commonly go

| Task | Touch |
|---|---|
| Add a chart | its family module in `dashboard_spec/` + the producing pipeline |
| Add a chart *kind* | a document builder in `export/chart_data.py` plus a view in `web/src/components/charts/` |
| Add a bespoke dashboard view | `CUSTOM_VIEWS_MODULE` on the family + a `build_views()` module returning pure data |
| Add a pipeline | `pipelines/<name>.py` + one `Pipeline` entry in `pipelines/__init__.py` |
| Add an organisation | one `OrgProfile` in `config/orgs.py` (see [adding-an-organisation.md](adding-an-organisation.md)) |
| Add a fetched resource | `models` + `queries/` + `github_ingest/<x>.py` + one `OrgIncrementalResource` |
| A concept two layers share | `domain/` |
| Tune a threshold/window | `config/analysis.py` |
| Consume outputs programmatically | `outputs/data/api/v1/` (emitted by `export/data_api.py`) |
