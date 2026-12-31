"""Dependencies — which libraries repositories share, and on which versions.

Written for readers who are not SBOM experts, using the existing table and chart
contracts.
"""

from __future__ import annotations

from hiero_analytics.dashboard_spec.columns import Column

SUMMARY = "See which libraries your repositories share and which versions they use."
ABSENT_NOTE = "No dependency data has been collected for this organisation yet."

_COVERAGE = "How complete is this data?"
_LIBRARIES = "Shared libraries"

CHART_MACRO = {
    "name": "Dependencies",
    "charts": {
        "*": [
            {
                "id": "sbom-libraries-chart",
                "group": _LIBRARIES,
                "title": "Which libraries do the most repositories use?",
                "description": "A problem in one of these libraries would affect the most repositories.",
                "variants": [("Repositories using it", "sbom_libraries_chart")],
                "sources": {
                    "sbom_libraries_chart": {
                        "kind": "categories",
                        "file": "sbom_shared_libraries.csv",
                        "category": "library",
                        "category_label": "Library",
                        "literal_text": True,
                        "series": [{"key": "repositories", "label": "Repositories"}],
                        "orientation": "horizontal",
                        "rank": True,
                        "top_n": 10,
                        "window": "snapshot",
                        "metric": "sbom_library_repositories",
                        "unit": "Repositories",
                        "population": "Libraries used by at least two repositories.",
                    },
                },
            },
            {
                "id": "sbom-coverage-chart",
                "group": _COVERAGE,
                "title": "How many repositories does this cover?",
                "description": "Only repositories where dependencies were found appear in the library figures.",
                "variants": [("Coverage", "sbom_coverage_chart")],
                "sources": {
                    "sbom_coverage_chart": {
                        "kind": "categories",
                        "file": "sbom_coverage.csv",
                        "category": "result",
                        "category_label": "Result",
                        "series": [{"key": "repositories", "label": "Repositories"}],
                        "orientation": "horizontal",
                        "window": "snapshot",
                        "metric": "sbom_coverage",
                        "unit": "Repositories",
                        "population": "All listed repositories.",
                    },
                },
            },
        ],
    },
}

SECTION_SPECS = [
    {
        "id": "sbom-libraries",
        "title": "Shared libraries and their versions",
        "file": "sbom_shared_libraries.csv",
        "description": (
            "Libraries used by two or more repositories. More than one version may be worth aligning, "
            "but does not by itself mean anything is wrong."
        ),
        "text_columns": ["library", "ecosystem", "versions", "repo_names"],
        "columns": [
            Column("library", "Library", description="Name of the library."),
            Column("ecosystem", "Type", description="Package manager, such as npm, pypi or maven."),
            Column("repositories", "Repositories", format="number", description="Repositories using it."),
            Column(
                "version_count",
                "Versions",
                format="number",
                description="Different exact versions reported. Zero means no exact version was given.",
            ),
            Column("versions", "Version range", description="Oldest and newest exact version across repositories."),
            Column("repo_names", "Used by", description="Repositories using the library."),
        ],
    },
    {
        "id": "sbom-repository-coverage",
        "title": "Coverage by repository",
        "file": "sbom_repository_coverage.csv",
        "description": "Whether dependencies could be read for each repository.",
        "text_columns": ["repo", "result"],
        "columns": [
            Column("repo", "Repository", description="Full repository name (owner/name)."),
            Column("result", "Result", description="What GitHub's report contained."),
        ],
    },
]

SECTION_GROUPS = [
    (_LIBRARIES, ["sbom-libraries"]),
    (_COVERAGE, ["sbom-repository-coverage"]),
]
SECTION_ORDER = [sid for _group, ids in SECTION_GROUPS for sid in ids]
SECTION_GROUP_OF = {sid: group for group, ids in SECTION_GROUPS for sid in ids}

GLOSSARY = {
    "title": "How to read this tab",
    "layout": "notes",
    "terms": [
        {
            "term": "Source.",
            "definition": "GitHub's dependency graph, as a snapshot. It is not a security scan.",
        },
        {
            "term": "What is counted.",
            "definition": (
                "Code libraries GitHub links directly to a repository. Libraries pulled in by other libraries, "
                "GitHub Actions and each repository's entry for itself are left out where the report allows."
            ),
        },
        {
            "term": "What it cannot tell you.",
            "definition": (
                "Whether a library is used at runtime or only for development. If a report has no links, "
                "everything in it is counted."
            ),
        },
    ],
}

CHART_NOTES = {
    "sbom_libraries_chart": "Each repository counts once per library, whatever the version.",
    "sbom_coverage_chart": "An empty or unavailable report does not prove a repository has no dependencies.",
}
CHART_METHODOLOGY = {
    "sbom_libraries_chart": [
        "Leave out GitHub Actions and each repository's entry for itself.",
        "Count the repositories using each library once, whatever the version.",
        "Keep libraries used by at least two repositories and rank them.",
    ],
    "sbom_coverage_chart": [
        "List every repository and request its GitHub dependency report.",
        "Mark it as found, empty or unavailable.",
    ],
}

WIDE_CHARTS: set[str] = set()
FULL_ROW_CHARTS: set[str] = set()
