"""Dependency landscape — observed GitHub SBOM coverage and package adoption.

Uses the existing table/chart contracts, so no bespoke frontend is needed.
All values describe a snapshot, not a historical or vulnerability assessment.
"""

from __future__ import annotations

from hiero_analytics.dashboard_spec.columns import Column

SUMMARY = "Explore dependency adoption, version diversity and shared packages across repositories."
ABSENT_NOTE = "No SBOM inventory has been collected for this organisation yet."

_COVERAGE = "SBOM coverage"
_ADOPTION = "Package adoption & versions"
_ECOSYSTEMS = "Ecosystem distribution"
_REPOSITORIES = "Repository inventories"
_SHARING = "Shared dependencies"

_READABLE = (
    "Repositories with a readable SBOM, including those with zero parsed package entries. "
    "Unavailable or failed repositories are excluded from dependency counts."
)
_SCOPE = "Package identity is the ecosystem plus the normalized namespaced package name, independent of version."


def _ranked_source(file: str, category: str, category_label: str, key: str, label: str, population: str) -> dict:
    """Use the standard interactive category chart, with full data available in its Data view."""
    return {
        "kind": "categories",
        "file": file,
        "category": category,
        "category_label": category_label,
        "series": [{"key": key, "label": label}],
        "orientation": "horizontal",
        "rank": True,
        "top_n": 15,
        "window": "snapshot",
        "metric": f"sbom_{key}",
        "unit": label,
        "population": population,
    }


CHART_MACRO = {
    "name": "Dependencies",
    "charts": {
        "*": [
            {
                "id": "sbom-coverage-chart",
                "group": _COVERAGE,
                "title": "Dependency graph availability",
                "description": "Check how much of the organisation is represented before interpreting package counts.",
                "variants": [("SBOM availability", "sbom_coverage_chart")],
                "sources": {
                    "sbom_coverage_chart": {
                        "kind": "categories",
                        "file": "sbom_coverage.csv",
                        "category": "status",
                        "category_label": "Report status",
                        "series": [{"key": "repositories", "label": "Repositories"}],
                        "window": "snapshot",
                        "metric": "sbom_coverage",
                        "unit": "Repositories",
                        "population": "Every repository listed at collection time, including unavailable and failed reports.",
                    },
                },
            },
            {
                "id": "sbom-adoption-chart",
                "group": _ADOPTION,
                "title": "Most adopted packages and version diversity",
                "description": (
                    "Rank packages by repository adoption or by the number of distinct observed version strings. "
                    "Version diversity is not evidence of vulnerabilities or outdated dependencies."
                ),
                "variants": [
                    ("Repository adoption", "sbom_adoption_chart"),
                    ("Version diversity", "sbom_version_diversity_chart"),
                ],
                "sources": {
                    "sbom_adoption_chart": _ranked_source(
                        "sbom_dependency_adoption.csv",
                        "package",
                        "Package",
                        "repositories",
                        "Repositories",
                        f"{_READABLE} {_SCOPE}",
                    ),
                    "sbom_version_diversity_chart": _ranked_source(
                        "sbom_dependency_adoption.csv",
                        "package",
                        "Package",
                        "known_versions",
                        "Distinct known versions",
                        f"{_READABLE} Missing versions are not counted as known versions.",
                    ),
                },
            },
            {
                "id": "sbom-ecosystem-chart",
                "group": _ECOSYSTEMS,
                "title": "Dependency ecosystem mix",
                "description": "Compare distinct package identities and repository-package occurrences per ecosystem.",
                "variants": [("Ecosystems", "sbom_ecosystem_chart")],
                "sources": {
                    "sbom_ecosystem_chart": {
                        "kind": "categories",
                        "file": "sbom_ecosystem_distribution.csv",
                        "category": "ecosystem",
                        "category_label": "Ecosystem",
                        "series": [{"key": "repo_package_occurrences", "label": "Repository-package occurrences"}],
                        "orientation": "horizontal",
                        "window": "snapshot",
                        "metric": "sbom_ecosystem_occurrences",
                        "unit": "Repository-package occurrences",
                        "population": _READABLE,
                    },
                },
            },
            {
                "id": "sbom-repository-chart",
                "group": _REPOSITORIES,
                "title": "Largest observed dependency inventories",
                "description": "Rank repositories by distinct reported packages, regardless of version.",
                "variants": [("Repository inventory", "sbom_repository_chart")],
                "sources": {
                    "sbom_repository_chart": {
                        **_ranked_source(
                            "sbom_repository_profiles.csv",
                            "repo",
                            "Repository",
                            "distinct_packages",
                            "Distinct packages",
                            _READABLE,
                        ),
                        "strip_org_prefix": True,
                    },
                },
            },
        ],
    },
}

_REPO = Column("repo", "Repository", description="Full repository name (owner/name).")
_ECOSYSTEM = Column("ecosystem", "Ecosystem", description="Normalized package URL type, e.g. npm, pypi or maven.")
_PACKAGE = Column(
    "package_name", "Package", description="Canonical package name, including its namespace when present."
)
_REPOSITORIES_COLUMN = Column(
    "repositories", "Repositories", format="number", description="Number of distinct repositories."
)
_DISTINCT = Column("distinct_packages", "Distinct packages", format="number", description=_SCOPE)
_VERSIONS = Column(
    "known_package_versions",
    "Known package versions",
    format="number",
    description="Distinct (package identity, non-empty version) combinations within the row's scope.",
)

SECTION_SPECS = [
    {
        "id": "sbom-coverage",
        "title": "SBOM availability summary",
        "file": "sbom_coverage.csv",
        "description": "Status counts across every listed repository. A failed fetch is not evidence of zero dependencies.",
        "text_columns": ["status"],
        "columns": [
            Column(
                "status",
                "Status",
                description="ok: readable; disabled: endpoint unavailable (404); error: fetch or parse failure.",
            ),
            _REPOSITORIES_COLUMN,
            Column(
                "repository_share",
                "Share of all repositories",
                format="percent",
                description="Repositories with this status divided by all listed repositories.",
            ),
        ],
    },
    {
        "id": "sbom-repository-coverage",
        "title": "SBOM availability by repository",
        "file": "sbom_repository_coverage.csv",
        "description": (
            "A readable report can contain zero parsed package entries. Failed/unavailable reports have "
            "blank counts rather than zero. Entries without a parseable package URL are not returned by ingestion."
        ),
        "text_columns": ["repo", "status"],
        "columns": [
            _REPO,
            Column("status", "Status", description="ok, disabled or error; see the coverage summary."),
            Column(
                "parsed_entries",
                "Parsed entries",
                format="number",
                description="Raw package records returned by ingestion, before deduplication.",
            ),
            Column(
                "ignored_entries",
                "Ignored entries",
                format="number",
                description="Parsed entries rejected by analysis for missing or invalid identity.",
            ),
        ],
    },
    {
        "id": "sbom-adoption",
        "title": "Package adoption",
        "file": "sbom_dependency_adoption.csv",
        "description": (
            "Each repository contributes at most once per package, regardless of how many versions or "
            "duplicate entries it reports. Filter or sort by ecosystem, adoption or version diversity."
        ),
        "text_columns": ["ecosystem", "package_name"],
        "columns": [
            _ECOSYSTEM,
            _PACKAGE,
            _REPOSITORIES_COLUMN,
            Column(
                "readable_repositories",
                "Readable repositories",
                format="number",
                description="Denominator for observed adoption, including readable empty reports.",
            ),
            Column(
                "adoption_share",
                "Adoption among readable reports",
                format="percent",
                description="Repositories reporting this package divided by readable repositories.",
            ),
            Column(
                "known_versions",
                "Distinct known versions",
                format="number",
                description="Number of distinct non-empty reported version strings.",
            ),
            Column(
                "unknown_version_repositories",
                "Repositories with unknown version",
                format="number",
                description="Repositories reporting the package at least once without a known version.",
            ),
        ],
    },
    {
        "id": "sbom-versions",
        "title": "Package version distribution",
        "file": "sbom_version_distribution.csv",
        "description": (
            "One row per package and reported version (including a separate unknown row). "
            "A repository can appear in multiple version rows; version counts do not sum to package adoption."
        ),
        "text_columns": ["ecosystem", "package_name", "version", "version_status", "repo_names"],
        "columns": [
            _ECOSYSTEM,
            _PACKAGE,
            Column("version", "Version", description="Literal reported version string, blank when unknown."),
            Column("version_status", "Version status", description="Whether the reported version is known or missing."),
            _REPOSITORIES_COLUMN,
            Column("repo_names", "Repository names", description="Repositories reporting this exact package/version."),
        ],
    },
    {
        "id": "sbom-ecosystems",
        "title": "Ecosystem distribution",
        "file": "sbom_ecosystem_distribution.csv",
        "description": "Counts per ecosystem, with organisation-wide identities separated from per-repository occurrences.",
        "text_columns": ["ecosystem"],
        "columns": [
            _ECOSYSTEM,
            _DISTINCT,
            _REPOSITORIES_COLUMN,
            Column(
                "repo_package_occurrences",
                "Repository-package occurrences",
                format="number",
                description="Sum of distinct package identities across repositories for this ecosystem.",
            ),
        ],
    },
    {
        "id": "sbom-repositories",
        "title": "Repository dependency profiles",
        "file": "sbom_repository_profiles.csv",
        "description": (
            "Readable reports only. A zero means no parseable package identities were observed, "
            "not proof that the repository has no dependencies."
        ),
        "text_columns": ["repo"],
        "columns": [
            _REPO,
            _DISTINCT,
            _VERSIONS,
            Column(
                "packages_with_unknown_version",
                "Packages with unknown version",
                format="number",
                description="Distinct package identities with at least one record lacking a version.",
            ),
            Column("ecosystems", "Ecosystems", format="number", description="Number of represented package URL types."),
        ],
    },
    {
        "id": "sbom-repository-ecosystems",
        "title": "Repository ecosystem composition",
        "file": "sbom_repository_ecosystems.csv",
        "description": "One row per repository and observed ecosystem; no fabricated zero rows for absent data.",
        "text_columns": ["repo", "ecosystem"],
        "columns": [_REPO, _ECOSYSTEM, _DISTINCT, _VERSIONS],
    },
    {
        "id": "sbom-sharing",
        "title": "Repository pairs sharing packages",
        "file": "sbom_shared_repositories.csv",
        "description": (
            "Pairs of readable repositories with at least one shared package identity, regardless of version. "
            "This shows inventory overlap, not dependency edges between repositories."
        ),
        "text_columns": ["repo_a", "repo_b"],
        "columns": [
            Column("repo_a", "Repository A", description="First repository in a unique, unordered pair."),
            Column("repo_b", "Repository B", description="Second repository in a unique, unordered pair."),
            Column("shared_packages", "Shared packages", format="number", description="Size of identity intersection."),
            Column(
                "union_packages", "Combined distinct packages", format="number", description="Size of identity union."
            ),
            Column(
                "similarity_share",
                "Jaccard similarity",
                format="percent",
                description="Shared packages divided by combined distinct packages, expressed as a percent.",
            ),
        ],
    },
]

SECTION_GROUPS = [
    (_COVERAGE, ["sbom-coverage", "sbom-repository-coverage"]),
    (_ADOPTION, ["sbom-adoption", "sbom-versions"]),
    (_ECOSYSTEMS, ["sbom-ecosystems"]),
    (_REPOSITORIES, ["sbom-repositories", "sbom-repository-ecosystems"]),
    (_SHARING, ["sbom-sharing"]),
]
SECTION_ORDER = [sid for _group, ids in SECTION_GROUPS for sid in ids]
SECTION_GROUP_OF = {sid: group for group, ids in SECTION_GROUPS for sid in ids}

GLOSSARY = {
    "title": "How to read this tab — what the numbers mean",
    "layout": "notes",
    "terms": [
        {
            "term": "Coverage.",
            "definition": (
                "GitHub dependency-graph SBOMs are the source. An unavailable (404) or failed report is "
                "unknown, not an empty inventory; check coverage before comparing organisations."
            ),
        },
        {
            "term": "Package identity.",
            "definition": (
                "The package URL ecosystem and namespaced name. PyPI names are normalized using case and "
                "separator equivalence, NuGet names case-insensitively; other names retain case."
            ),
        },
        {
            "term": "Versions.",
            "definition": (
                "Version strings are kept as reported, not ordered or interpreted as semantic versions. "
                "Missing versions are shown separately. The same repository may report multiple versions."
            ),
        },
        {
            "term": "Repository sharing.",
            "definition": (
                "Two readable repositories share a package if both report its identity, even with different "
                "versions. Similarity is the intersection divided by the union of their package sets."
            ),
        },
        {
            "term": "Limitations.",
            "definition": (
                "This is a snapshot assembled from live or cached reports, not a history of dependency changes. "
                "It cannot establish direct/transitive scope, exact resolved graphs, vulnerability, or upgrade need."
            ),
        },
    ],
}

CHART_NOTES = {
    "sbom_coverage_chart": "Counts all listed repositories by readable (ok), unavailable (disabled) or failed (error) report.",
    "sbom_adoption_chart": "Each package counts each readable repository once, independent of versions and duplicate rows.",
    "sbom_version_diversity_chart": "Distinct known version strings for each package; unknown versions are excluded.",
    "sbom_ecosystem_chart": "Sum of distinct package identities per repository, grouped by package URL ecosystem.",
    "sbom_repository_chart": "Largest distinct package inventories among readable reports only; a zero is observed, not unknown.",
}
CHART_METHODOLOGY = {
    "sbom_coverage_chart": [
        "List repositories and reuse the existing cached SBOM fetcher.",
        "Keep every repository's readable, unavailable or failed outcome.",
        "Count repositories in each outcome, including zero-count categories.",
    ],
    "sbom_adoption_chart": [
        "Use normalized package identity (ecosystem, namespaced name).",
        "Deduplicate identities within each readable repository, regardless of version.",
        "Count distinct repositories per identity and rank by that count.",
    ],
    "sbom_version_diversity_chart": [
        "Group normalized package entries across the readable repositories.",
        "Deduplicate non-empty version strings without semver coercion.",
        "Count distinct known versions per identity and rank by that count.",
    ],
    "sbom_ecosystem_chart": [
        "Group each readable repository's distinct identities by ecosystem.",
        "Sum the per-repository counts by ecosystem; a package in two repositories contributes twice.",
        "Do not count duplicate versions or unavailable reports.",
    ],
    "sbom_repository_chart": [
        "Use repositories whose report is readable, including those with zero parsed identities.",
        "Deduplicate normalized package identities regardless of version.",
        "Rank by number of distinct identities; exclude unavailable and failed reports.",
    ],
}

WIDE_CHARTS: set[str] = set()
FULL_ROW_CHARTS: set[str] = set()
