"""Verify coverage and shared-library semantics."""

from __future__ import annotations

import pytest

from hiero_analytics.analysis.sbom_landscape import (
    LIBRARY_COLUMNS,
    build_dependency_landscape,
    normalize_version,
    package_identity,
)
from hiero_analytics.data_sources.models import DependencyManifestRecord, SbomCoverageRecord


def _build(repos, packages=()):
    """Build from ``{repo: status}`` and ``(repo, ecosystem, name, version)`` tuples."""
    records = [DependencyManifestRecord(repo=r, ecosystem=e, package_name=n, version=v) for r, e, n, v in packages]
    coverage = [
        SbomCoverageRecord(repo=repo, status=status, package_count=sum(row.repo == repo for row in records))
        for repo, status in repos.items()
    ]
    return build_dependency_landscape(coverage, records, org="org")


@pytest.mark.parametrize(
    ("ecosystem", "name", "expected"),
    [
        (" PYPI ", "Foo.Bar_baz--Q", ("pypi", "foo-bar-baz-q")),
        (" NuGet ", "Newtonsoft.Json", ("nuget", "newtonsoft.json")),
        ("NPM", "@scope/package", ("npm", "@scope/package")),
        ("Maven", "com.example/Utils", ("maven", "com.example/Utils")),
        ("golang", "github.com/Example/Go", ("golang", "github.com/Example/Go")),
        ("cargo", "foo_bar", ("cargo", "foo_bar")),
        ("custom", "Example", ("custom", "Example")),
        ("", "x", None),
        ("npm", " ", None),
        ("npm:legacy", "x", None),
    ],
)
def test_package_identity_is_ecosystem_specific(ecosystem, name, expected):
    """Normalize only ecosystem-defined equivalences and preserve namespaces."""
    assert package_identity(ecosystem, name) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.2.3", "1.2.3"),
        ("v1.2", "1.2.0"),
        ("= 1", "1.0.0"),
        ("2.0.0-rc.1", "2.0.0-rc.1"),
        ("^1.2.0", None),
        (">= 1.0, < 2", None),
        ("1.x", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_version(raw, expected):
    """Spellings of one version unify; ranges are not versions."""
    assert normalize_version(raw) == expected


def test_coverage_needs_code_dependencies():
    """Empty, actions-only and self-only reports do not count as covered."""
    landscape = _build(
        {"code": "ok", "ci": "ok", "empty": "ok", "off": "disabled", "failed": "error"},
        [
            ("code", "npm", "left-pad", "1.0.0"),
            ("ci", "githubactions", "actions/checkout", "4"),
            ("ci", "github", "org/ci", "main"),
        ],
    )
    assert landscape.coverage.set_index("result")["repositories"].to_dict() == {
        "Dependencies found": 1,
        "No dependencies found": 2,
        "Report unavailable": 2,
    }


def test_shared_libraries_count_repositories_and_versions():
    """Single-repository libraries are omitted; duplicate spellings count once."""
    rows = _build(
        {"a": "ok", "b": "ok"},
        [
            ("a", "npm", "lodash", "v4.17.21"),
            ("b", "npm", "lodash", "4.17.21"),
            ("b", "npm", "lodash", "^4.0.0"),
            ("a", "npm", "requests", "1"),
            ("b", "npm", "requests", "2"),
            ("a", "pypi", "requests", None),
            ("b", "pypi", "requests", None),
            ("a", "npm", "only-here", "1"),
        ],
    ).shared_libraries.set_index("library")
    assert set(rows.index) == {"lodash", "requests (npm)", "requests (pypi)"}
    assert rows.loc["lodash", "versions"] == "4.17.21"
    assert rows.loc["requests (npm)", "version_count"] == 2
    assert rows.loc["requests (pypi)", "version_count"] == 0
    assert rows.loc["lodash", "repo_names"] == "a, b"


def test_empty_snapshot_keeps_schemas():
    """No repositories still yields schema-correct tables."""
    landscape = _build({})
    assert landscape.coverage.empty
    assert tuple(landscape.shared_libraries.columns) == LIBRARY_COLUMNS


def test_rejects_package_without_readable_report():
    """A package cannot belong to a repository with no readable report."""
    package = DependencyManifestRecord(repo="ghost", ecosystem="npm", package_name="x", version="1")
    with pytest.raises(ValueError, match="without readable coverage"):
        build_dependency_landscape([], [package], org="org")


def test_version_range_orders_by_number():
    """10.x is newer than 8.x, and a pre-release is older than its release."""
    rows = _build(
        {"a": "ok", "b": "ok"},
        [("a", "npm", "x", v) for v in ("10.1.0", "8.52.0", "9.0.0")] + [("b", "npm", "x", "10.1.0-rc.1")],
    ).shared_libraries
    assert rows.loc[0, "versions"] == "8.52.0 – 10.1.0"
    assert rows.loc[0, "version_count"] == 4


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("1.0.0rc1", "1.0.0"),
        ("1.0.0-rc.2", "1.0.0-rc.10"),
        ("1.0.0", "1.0.0.post1"),
        ("1.0.0-beta", "1.0.0+build.5"),
    ],
)
def test_version_range_orders_suffixes(older, newer):
    """Pre-releases come first, and suffix numbers compare as numbers."""
    rows = _build({"a": "ok", "b": "ok"}, [("a", "npm", "x", newer), ("b", "npm", "x", older)]).shared_libraries
    assert rows.loc[0, "versions"] == f"{older} – {newer}"
