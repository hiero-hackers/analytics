# Organisation-wide dependency landscape

The `sbom_landscape` pipeline uses GitHub's dependency graph SBOM reports to
answer three questions for readers who are not SBOM experts:

- Which libraries do the most repositories use?
- Are those repositories on the same versions?
- How many repositories does this data cover?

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

## What is counted

The input is the existing repository roster and SBOM fetcher. Each repository is
reported as **Dependencies found**, **No dependencies found** or **Report
unavailable** (404 or failed fetch). Only the first counts as covered.

- A library is its ecosystem plus namespaced name. PyPI and NuGet names are
  normalized; other names keep their case.
- `githubactions` (CI tooling) and `github` (a repository's entry for itself)
  are left out.
- Only packages linked (`DEPENDS_ON`) from the repository's own entry are
  counted. If a report has no such links, all its packages are counted.
- Only libraries used by at least two repositories are listed.
- `v1.2`, `=1.2.0` and `1.2.0` are one version. Ranges such as `^1.2.0` are not
  exact versions and are not counted as one.

## Outputs

| File | Contents |
| --- | --- |
| `sbom_shared_libraries.csv` | Library, ecosystem, repository count, version count and range, users |
| `sbom_coverage.csv` | Repository count per result |
| `sbom_repository_coverage.csv` | Result per repository |

The snapshot is replaced on each successful run, so removed dependencies
disappear. If every report fails, the previous snapshot is kept.

## Limitations

This is not a vulnerability scan. It does not distinguish runtime from
development dependencies, and GitHub's links may not match the manifests exactly.
