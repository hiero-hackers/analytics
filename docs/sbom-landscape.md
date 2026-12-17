# Organisation-wide dependency landscape

The `sbom_landscape` pipeline uses GitHub's dependency graph SBOM reports to
describe the packages observed across an organisation. It answers five
questions:

- Which packages occur in the largest number of repositories?
- Which versions of each package were reported, and where?
- How is the dependency inventory distributed across package ecosystems?
- Which repositories share package identities?
- What does the observed dependency inventory of each repository look like?

It adds the **Dependencies** tab to the dashboard. Check coverage before
interpreting any of these metrics: the results reflect the reports available to
the token and the dependency graph, not necessarily every dependency in source.

## Run locally

From the repository root with the Python environment installed
(`uv sync`) and a valid `GITHUB_TOKEN` configured:

```bash
uv run hiero-analytics sbom_landscape --org hiero-ledger
uv run hiero-analytics data_api
```

Use the same organisation as your configured dashboard. Set
`HIERO_ANALYTICS_OFFLINE=1` to replay an already collected snapshot without
GitHub calls:

```bash
HIERO_ANALYTICS_OFFLINE=1 uv run hiero-analytics sbom_landscape --org hiero-ledger
uv run hiero-analytics data_api
```

If no snapshot is available, the pipeline logs a warning rather than inventing
an empty inventory. This also allows dashboard previews seeded from snapshots
collected before this pipeline existed. The default `all` run collects the
snapshot and exports its tables as part of the normal organisation pipeline.

For the first live collection, allow time for GitHub to generate the SBOM
reports. The fetcher polls the asynchronous report endpoint and reuses successful
per-repository results through the existing GitHub record cache. To force a
fresh repository listing and report fetch instead of using that cache:

```bash
GITHUB_CACHE_ENABLED=0 uv run hiero-analytics sbom_landscape --org hiero-ledger
```

## Source and coverage

The input is the existing `fetch_org_repos_graphql` repository roster and
`fetch_org_sbom_data` fetcher, which parses SPDX reports from GitHub's
dependency graph. No repository checkout, language-specific manifest scanner or
additional vulnerability API is required.

Each listed repository has exactly one outcome:

| Status | Meaning | Included in dependency metrics? |
| --- | --- | --- |
| `ok` | A report with a readable package list | Yes, including reports with zero parsed package records |
| `disabled` | Report endpoint unavailable (HTTP 404) | No; the inventory is unknown |
| `error` | Retrieval, polling, or parsing failed | No; the inventory is unknown |

A 404 does not establish why the report is unavailable. Unavailable and failed
repositories have blank package counts, not zero. A readable report with no
parseable package identities can have a zero count; this is not proof that it
has no dependencies.

Ingestion excludes the document-described root package and extracts the first
parseable package URL for each remaining entry. Entries without parseable
package URLs are not represented in the normalized records. The coverage
detail also exposes how many returned entries the analysis rejected for an
invalid package identity. A missing or malformed package list is a report
error, not a successful empty report.

## Identity, deduplication, and versions

A package identity is the tuple **(package URL type, namespaced name)**.
Package URL namespaces are retained, so `npm:@scope/example` and
`npm:example` are different identities. Ecosystem names are normalized to
lowercase. PyPI names follow PEP 503 normalization (case-insensitive, with
runs of hyphens, underscores, and periods equivalent); NuGet package IDs
are case-insensitive. Other names preserve case and punctuation to avoid
merging distinct packages. Unrecognized but syntactically valid ecosystem
types remain separate.

Each repository contributes once per package identity to adoption and ecosystem
counts, even if its SPDX document lists duplicate package entries or multiple
versions. For version distribution it contributes once per distinct version of
that identity. Known version strings are opaque: `01`, `1.0`, `1.0.0`, and
`NA` are not converted to numbers, parsed as semantic versions or replaced with
missing values. Missing or blank versions remain unknown. A package may have both
a known and an unknown observation in the same repository.

### Worked example

Consider five repositories with these normalized observations:

| Repository | Status | Package observations |
| --- | --- | --- |
| a | ok | npm:shared @ 1, npm:shared @ 1, npm:shared @ 2, pypi:example @ unknown |
| b | ok | npm:shared @ 2, npm:other @ 1 |
| c | ok | No parsed entries |
| d | disabled | Unknown |
| e | error | Unknown |

There are three readable reports out of five, so the observed adoption of
`npm:shared` is 2/3 (66.67%), not 2/5 and not 4/3. Version `1` occurs in one
repository; version `2` occurs in two. The sum of the version counts is three,
while package adoption is two. The PyPI package has one adopting repository,
zero known versions and one repository with an unknown version.

The npm ecosystem has two organisation-wide distinct package identities and
three repository-package occurrences (one in a and two in b). Repository a has
two distinct package identities; repository c has zero. Repositories d and e
are not part of the dependency denominator. Repositories a and b share one
identity, with three identities in their union, so their Jaccard similarity
is 1/3 (33.33%).

## Output contract

CSV and provenance sidecars are written under `outputs/data/org/<org>/`.
The same tables are published as sections of the versioned JSON data API.
Percent columns are on the dashboard's 0–100 scale. A missing denominator
is represented by an absent value, not by zero.

| CSV | Data API section ID | Grain |
| --- | --- | --- |
| `sbom_coverage.csv` | `sbom-coverage` | Repository report status |
| `sbom_repository_coverage.csv` | `sbom-repository-coverage` | Listed repository |
| `sbom_dependency_adoption.csv` | `sbom-adoption` | Package identity |
| `sbom_version_distribution.csv` | `sbom-versions` | Package identity and known version or unknown |
| `sbom_ecosystem_distribution.csv` | `sbom-ecosystems` | Ecosystem |
| `sbom_repository_profiles.csv` | `sbom-repositories` | Readable repository |
| `sbom_repository_ecosystems.csv` | `sbom-repository-ecosystems` | Readable repository and observed ecosystem |
| `sbom_shared_repositories.csv` | `sbom-sharing` | Unordered repository pair with positive package overlap |

Adoption reports counts across readable repositories, adoption percentage,
distinct known versions and repositories with any unknown-version observation.
Version rows include the names of the repositories contributing to that row.
Ecosystem distribution distinguishes distinct identities across the entire
organisation from the sum of distinct identities per repository.
Repository profiles count distinct identities, known package/version pairs,
packages with unknown versions and represented ecosystems.

Sharing is based on identity, irrespective of version. A repository pair
appears once, with the intersection and union sizes and Jaccard similarity
(100 × intersection / union). Pairs without shared identities are omitted;
unavailable repositories are not compared with any others. This is inventory
overlap, **not** a dependency edge between repositories.

## Persisted snapshot and refresh

The normalized source records are persisted together with coverage in
`outputs/data/datasets/sbom_inventory_<org>_all.json`. Each record is a
repository outcome and its list of normalized package entries. The snapshot
is replaced atomically after collecting the current roster and reports, not
merged with previous package rows; a dependency removed from a newly observed
report or a repository removed from a newly observed roster disappears from
the next snapshot.

Individual report errors remain explicit in the new coverage table; if every
repository report fails, the pipeline fails and preserves the previous
snapshot instead of publishing misleading empty results. Successful empty
organisations can still produce empty output tables with the expected columns.
Offline replay never refreshes reports or changes the source snapshot.

The fetcher uses the existing per-repository cache TTL (14 days by default,
configurable via `GITHUB_CACHE_TTL_SECONDS`). Cached successes can be reused,
while unavailable and failed results are retried on future online sweeps.
The roster likewise follows the existing GitHub cache settings.
The dataset's timestamp describes **snapshot assembly**, not when each SBOM
was generated or each dependency last changed. Individual underlying reports
may be older than the assembly timestamp. The nightly workflow restores
persisted datasets, not the local GitHub TTL cache, so a new runner normally
collects fresh reports.

## Limitations

- GitHub visibility, permissions and dependency-graph coverage determine what
  is observable. Compare organisations only after examining their coverage.
- Package URL qualifiers and subpaths are not retained by the existing parser.
  The analysis does not reconstruct resolved dependency relationships or
  distinguish direct, transitive, optional, development or runtime scope.
- The version distribution is descriptive. It does not establish which version
  is latest, outdated, vulnerable, compatible, or should be upgraded.
- Each run publishes a snapshot, not a time series or historical reconstruction.
  No counts are extrapolated to repositories with unknown inventories.
- Similarity counts are exact for the observed identities; the pair table can
  grow quadratically when many repositories share the same package.
