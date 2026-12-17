"""Verify SBOM aggregation against distinct identity, version, and coverage semantics."""

from __future__ import annotations

import pandas as pd
import pytest

from hiero_analytics.analysis.sbom_landscape import (
    ADOPTION_COLUMNS,
    COVERAGE_COLUMNS,
    ECOSYSTEM_COLUMNS,
    REPO_COVERAGE_COLUMNS,
    REPO_ECOSYSTEM_COLUMNS,
    REPO_PROFILE_COLUMNS,
    SHARING_COLUMNS,
    VERSION_COLUMNS,
    build_dependency_landscape,
    package_identity,
)
from hiero_analytics.data_sources.models import DependencyManifestRecord, SbomCoverageRecord


def _package(repo, ecosystem, name, version=None):
    return DependencyManifestRecord(repo=repo, ecosystem=ecosystem, package_name=name, version=version)


def _coverage(repo, count=0, status="ok"):
    return SbomCoverageRecord(repo=repo, status=status, package_count=count)


@pytest.fixture
def scenario():
    """Several versions, namespaces, repeated rows and unavailable reports in one snapshot."""
    packages = [
        _package("alpha", " PyPI ", "Requests", "01"),
        _package("alpha", "pypi", "requests", "01"),  # a duplicate entry
        _package("alpha", "pypi", "requests", "1.0"),
        _package("alpha", "pypi", "requests", None),
        _package("alpha", "npm", "requests", "1.0"),  # cross-ecosystem collision
        _package("alpha", "maven", "com.example/Utils", "2"),
        _package("alpha", "maven", "com.other/Utils", "2"),  # same short name
        _package("alpha", "nuget", "Newtonsoft.Json", "NA"),
        _package("alpha", "pypi", "foo_bar", "3"),
        _package("beta", "pypi", "REQUESTS", "1.0"),
        _package("beta", "pypi", "requests", "NULL"),  # literal version, not null
        _package("beta", "pypi", "foo.bar", "3"),
        _package("beta", "pypi", "foo-bar", "3"),
        _package("beta", "nuget", "newtonsoft.json", "NA"),
        _package("beta", "npm", "@scope/requests", "1"),
        _package("beta", "maven", "com.example/utils", "2"),  # distinct case
        _package("gamma", "golang", "github.com/example/module", "v1.2"),
        _package("gamma", "pypi", "requests", ""),
        _package("gamma", "pypi", "invalid ", "5"),
        _package("gamma", "  ", "no-ecosystem", "5"),
    ]
    coverage = [
        _coverage("alpha", 9),
        _coverage("beta", 7),
        _coverage("gamma", 4),
        _coverage("empty"),
        _coverage("disabled", status="disabled"),
        _coverage("failed", status="error"),
    ]
    return coverage, packages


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


def test_coverage_counts_all_repositories_and_distinguishes_unknown(scenario):
    """Readable-empty and failed reports both remain visible but never equivalent."""
    landscape = build_dependency_landscape(*scenario, org="org")
    coverage = landscape.coverage.set_index("status")
    assert coverage["repositories"].to_dict() == {"ok": 4, "disabled": 1, "error": 1}
    assert coverage["repository_share"].sum() == pytest.approx(100)
    detail = landscape.repository_coverage.set_index("repo")
    assert detail.loc["org/empty", "parsed_entries"] == 0
    assert pd.isna(detail.loc["org/disabled", "parsed_entries"])
    assert pd.isna(detail.loc["org/failed", "parsed_entries"])
    assert detail.loc["org/gamma", "ignored_entries"] == 1
    assert detail.loc["org/alpha", "ignored_entries"] == 0


def test_adoption_counts_repository_once_independent_of_version(scenario):
    """Multiple versions and duplicate spellings must not inflate adoption."""
    adoption = build_dependency_landscape(*scenario, org="org").adoption.set_index(["ecosystem", "package_name"])
    requests = adoption.loc[("pypi", "requests")]
    assert requests["repositories"] == 3
    assert requests["readable_repositories"] == 4  # including the empty report
    assert requests["adoption_share"] == 75
    assert requests["known_versions"] == 3
    assert requests["unknown_version_repositories"] == 2
    assert adoption.loc[("npm", "requests"), "repositories"] == 1
    assert adoption.loc[("pypi", "foo-bar"), "repositories"] == 2
    assert adoption.loc[("nuget", "newtonsoft.json"), "repositories"] == 2
    assert ("maven", "com.example/Utils") in adoption.index
    assert ("maven", "com.example/utils") in adoption.index
    assert ("maven", "com.other/Utils") in adoption.index
    assert adoption["package"].is_unique


def test_version_distribution_retains_literal_versions_and_missing_rows(scenario):
    """Do not coerce versions to numbers or count absent versions as known."""
    versions = build_dependency_landscape(*scenario, org="org").versions
    pypi = versions.loc[(versions["ecosystem"] == "pypi") & (versions["package_name"] == "requests")]
    known = pypi.loc[pypi["version_status"] == "known"].set_index("version")
    assert list(known.index) == ["01", "1.0", "NULL"]
    assert known["repositories"].to_dict() == {"01": 1, "1.0": 2, "NULL": 1}
    assert known.loc["1.0", "repo_names"] == "org/alpha, org/beta"
    unknown = pypi.loc[pypi["version_status"] == "unknown"].iloc[0]
    assert pd.isna(unknown["version"])
    assert unknown["repositories"] == 2
    assert unknown["repo_names"] == "org/alpha, org/gamma"
    assert versions.loc[versions["ecosystem"] == "nuget", "version"].tolist() == ["NA"]
    assert pypi["repositories"].sum() > 3  # repo memberships need not partition adoption


def test_ecosystem_counts_distinct_identities_and_occurrences(scenario):
    """Separate distinct organisation packages from repository-package occurrences."""
    landscape = build_dependency_landscape(*scenario, org="org")
    ecosystems = landscape.ecosystems.set_index("ecosystem")
    assert ecosystems.loc["pypi", "distinct_packages"] == 3
    assert ecosystems.loc["pypi", "repositories"] == 3
    assert ecosystems.loc["pypi", "repo_package_occurrences"] == 6
    assert ecosystems.loc["maven", "distinct_packages"] == 3
    assert ecosystems.loc["nuget", "distinct_packages"] == 1
    assert ecosystems.loc["nuget", "repo_package_occurrences"] == 2
    assert ecosystems["distinct_packages"].sum() == len(landscape.adoption)
    assert ecosystems["repo_package_occurrences"].sum() == landscape.repository_profiles["distinct_packages"].sum()


def test_repository_profiles_and_ecosystem_breakdown_reconcile(scenario):
    """Include zero inventories and omit unavailable repositories from package profiles."""
    landscape = build_dependency_landscape(*scenario, org="org")
    profiles = landscape.repository_profiles.set_index("repo")
    assert set(profiles.index) == {"org/alpha", "org/beta", "org/gamma", "org/empty"}
    assert profiles.loc["org/alpha"].to_dict() == {
        "distinct_packages": 6,
        "known_package_versions": 7,
        "packages_with_unknown_version": 1,
        "ecosystems": 4,
    }
    assert profiles.loc["org/beta", "distinct_packages"] == 5
    assert profiles.loc["org/beta", "known_package_versions"] == 6
    assert profiles.loc["org/gamma", "distinct_packages"] == 3
    assert profiles.loc["org/gamma", "known_package_versions"] == 2
    assert (profiles.loc["org/empty"] == 0).all()
    per_repo = landscape.repository_ecosystems.groupby("repo")[["distinct_packages", "known_package_versions"]].sum()
    assert per_repo.loc["org/alpha"].to_dict() == {
        "distinct_packages": 6,
        "known_package_versions": 7,
    }
    assert "org/empty" not in per_repo.index
    assert per_repo.loc["org/beta", "distinct_packages"] == profiles.loc["org/beta", "distinct_packages"]


def test_repository_sharing_counts_intersection_and_union(scenario):
    """Sharing is symmetric, unique, version-independent and not a dependency edge."""
    pairs = build_dependency_landscape(*scenario, org="org").shared_repositories.set_index(["repo_a", "repo_b"])
    assert set(pairs.index) == {
        ("org/alpha", "org/beta"),
        ("org/alpha", "org/gamma"),
        ("org/beta", "org/gamma"),
    }
    alpha_beta = pairs.loc[("org/alpha", "org/beta")]
    assert alpha_beta["shared_packages"] == 3
    assert alpha_beta["union_packages"] == 8
    assert alpha_beta["similarity_share"] == pytest.approx(37.5)
    assert pairs.loc[("org/alpha", "org/gamma"), "shared_packages"] == 1
    assert pairs.loc[("org/beta", "org/gamma"), "shared_packages"] == 1


def test_identical_sets_with_disjoint_versions_are_shared():
    """Overlap is based on package identity, not equality of versions."""
    coverage = [_coverage("left", 1), _coverage("right", 1)]
    packages = [_package("left", "npm", "thing", "1"), _package("right", "npm", "thing", "2")]
    row = build_dependency_landscape(coverage, packages, org="org").shared_repositories.iloc[0]
    assert row["shared_packages"] == row["union_packages"] == 1
    assert row["similarity_share"] == 100


def test_disjoint_and_empty_repos_do_not_create_pair_rows():
    """Only positive overlap appears in the pairs table."""
    coverage = [_coverage("left", 1), _coverage("right", 1), _coverage("empty")]
    packages = [_package("left", "npm", "a"), _package("right", "npm", "b")]
    assert build_dependency_landscape(coverage, packages, org="org").shared_repositories.empty


def test_only_unknown_versions_do_not_count_as_version_diversity():
    """A package can be adopted without any reported known versions."""
    result = build_dependency_landscape(
        [_coverage("a", 3), _coverage("b", 1)],
        [_package("a", "npm", "thing", version) for version in (None, "", " ")] + [_package("b", "npm", "thing")],
        org="org",
    )
    row = result.adoption.iloc[0]
    assert row["repositories"] == row["unknown_version_repositories"] == 2
    assert row["known_versions"] == 0
    assert len(result.versions) == 1
    assert result.versions.iloc[0]["version_status"] == "unknown"


def test_output_is_deterministic_under_fetch_reordering(scenario):
    """Threaded fetch completion order must not affect exported ordering."""
    coverage, packages = scenario
    first = build_dependency_landscape(coverage, packages, org="org")
    coverage.reverse()
    packages.reverse()
    second = build_dependency_landscape(coverage, packages, org="org")
    for name, frame in first.tables().items():
        pd.testing.assert_frame_equal(frame, second.tables()[name])


def test_empty_org_has_all_output_schemas():
    """Even absent observations produce fixed-column empty datasets."""
    landscape = build_dependency_landscape([], [], org="org")
    expected = [
        COVERAGE_COLUMNS,
        REPO_COVERAGE_COLUMNS,
        ADOPTION_COLUMNS,
        VERSION_COLUMNS,
        ECOSYSTEM_COLUMNS,
        REPO_PROFILE_COLUMNS,
        REPO_ECOSYSTEM_COLUMNS,
        SHARING_COLUMNS,
    ]
    for frame, columns in zip(landscape.tables().values(), expected, strict=True):
        assert frame.empty
        assert tuple(frame.columns) == columns


def test_only_unavailable_coverage_never_reports_dependency_zeros():
    """Unknown is not a valid denominator or a zero-sized inventory."""
    landscape = build_dependency_landscape(
        [_coverage("disabled", status="disabled"), _coverage("failed", status="error")], [], org="org"
    )
    assert landscape.coverage["repositories"].tolist() == [0, 1, 1]
    assert landscape.repository_coverage["parsed_entries"].isna().all()
    for frame in [
        landscape.adoption,
        landscape.versions,
        landscape.ecosystems,
        landscape.repository_profiles,
        landscape.repository_ecosystems,
        landscape.shared_repositories,
    ]:
        assert frame.empty


@pytest.mark.parametrize(
    ("coverage", "packages", "message"),
    [
        ([_coverage("a"), _coverage("a")], [], "Duplicate SBOM coverage"),
        ([_coverage("a", 1)], [], "package count mismatch"),
        ([], [_package("a", "npm", "pkg")], "without readable coverage"),
        ([_coverage("a", status="error")], [_package("a", "npm", "pkg")], "without readable coverage"),
        ([_coverage("a", 1, "disabled")], [], "Unavailable SBOM"),
        ([_coverage("a", -1)], [], "Invalid SBOM coverage"),
        ([_coverage("a", status="bogus")], [], "Invalid SBOM coverage"),
    ],
)
def test_contract_violations_are_not_silently_aggregated(coverage, packages, message):
    """Malformed fetch combinations must fail, not publish misleading metrics."""
    with pytest.raises(ValueError, match=message):
        build_dependency_landscape(coverage, packages, org="org")
