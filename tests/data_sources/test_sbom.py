"""Test the durable SBOM snapshot lifecycle without making GitHub requests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hiero_analytics.config.paths import dataset_path
from hiero_analytics.data_sources import dataset_store, sbom
from hiero_analytics.data_sources.github_rest import _parse_sbom_document
from hiero_analytics.data_sources.models import DependencyManifestRecord, SbomCoverageRecord

ORG = "test-org"


def _coverage(repo, count=0, status="ok"):
    return SbomCoverageRecord(repo=repo, status=status, package_count=count)


def _package(repo, name, version="1"):
    return DependencyManifestRecord(repo=repo, ecosystem="npm", package_name=name, version=version)


def _repo(name):
    return SimpleNamespace(name=name)


@pytest.fixture
def fetchers(monkeypatch):
    """Patch only the roster and existing SBOM fan-out, retaining real dataset I/O."""
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "0")
    roster = Mock(return_value=[_repo("b"), _repo("a"), _repo("empty"), _repo("disabled")])
    fetch = Mock(
        return_value=(
            [_coverage("a", 2), _coverage("b", 1), _coverage("empty"), _coverage("disabled", status="disabled")],
            [_package("a", "@scope/foo"), _package("b", "foo", None), _package("a", "@scope/foo", "01")],
        )
    )
    monkeypatch.setattr(sbom, "fetch_org_repos_graphql", roster)
    monkeypatch.setattr(sbom, "fetch_org_sbom_data", fetch)
    return roster, fetch


def test_snapshot_round_trip_preserves_raw_duplicates_and_missing_values(fetchers, monkeypatch):
    """The same durable input is replayed offline, including the status of every repo."""
    roster, fetch = fetchers
    client = Mock()
    stamp = datetime.now(UTC)
    records = sbom.load_sbom_snapshot(client, ORG)
    path = dataset_path(sbom.SBOM_RESOURCE, ORG)
    stored = json.loads(path.read_text())
    assert [row["repo"] for row in stored["records"]] == ["a", "b", "disabled", "empty"]
    assert datetime.fromisoformat(stored["fetched_at"]) >= stamp
    assert records[0].package_records() == [_package("a", "@scope/foo"), _package("a", "@scope/foo", "01")]
    assert records[1].package_records() == [_package("b", "foo", None)]
    assert records[2].status == "disabled"
    assert records[3].coverage_record() == _coverage("empty")

    roster.assert_called_once_with(client, ORG)
    fetch.assert_called_once_with(client, ORG, ["a", "b", "disabled", "empty"])

    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    roster.reset_mock()
    fetch.reset_mock()
    with dataset_store.track_pipeline_datasets():
        assert sbom.load_sbom_snapshot(client, ORG) == records
        assert path.resolve() in dataset_store.current_pipeline_datasets()
    roster.assert_not_called()
    fetch.assert_not_called()
    assert path.read_text() == json.dumps(stored, separators=(",", ":"))


def test_online_refresh_replaces_deleted_packages_and_repositories(fetchers):
    """A snapshot is replacement, not a historical union of stale packages."""
    roster, fetch = fetchers
    client = Mock()
    sbom.load_sbom_snapshot(client, ORG)
    roster.return_value = [_repo("a"), _repo("new")]
    fetch.return_value = (
        [_coverage("a", 1), _coverage("new", status="error")],
        [_package("a", "replacement", "2")],
    )
    result = sbom.load_sbom_snapshot(client, ORG)
    assert [row.repo for row in result] == ["a", "new"]
    assert result[0].package_records() == [_package("a", "replacement", "2")]
    assert result[1].status == "error" and not result[1].packages
    assert dataset_store.load_dataset(dataset_path(sbom.SBOM_RESOURCE, ORG), sbom.RepositorySbomSnapshot)[0] == result


def test_all_error_refresh_does_not_destroy_previous_snapshot(fetchers):
    """If all requests failed there is no new trustworthy landscape to publish."""
    roster, fetch = fetchers
    client = Mock()
    sbom.load_sbom_snapshot(client, ORG)
    path = dataset_path(sbom.SBOM_RESOURCE, ORG)
    original = path.read_bytes()
    roster.return_value = [_repo("a"), _repo("b")]
    fetch.return_value = ([_coverage("a", status="error"), _coverage("b", status="error")], [])
    with pytest.raises(RuntimeError, match="failed for all 2"):
        sbom.load_sbom_snapshot(client, ORG)
    assert path.read_bytes() == original


def test_empty_organisation_writes_empty_snapshot_without_sbom_fetch(fetchers):
    """A successful empty repository roster does not require any report requests."""
    roster, fetch = fetchers
    roster.return_value = []
    assert sbom.load_sbom_snapshot(Mock(), ORG) == []
    fetch.assert_not_called()
    path = dataset_path(sbom.SBOM_RESOURCE, ORG)
    assert json.loads(path.read_text())["records"] == []


def test_roster_is_deduplicated_before_fetch(fetchers):
    """A repeated repository in the listing never triggers duplicate fetches."""
    roster, fetch = fetchers
    roster.return_value.append(_repo("a"))
    client = Mock()
    sbom.load_sbom_snapshot(client, ORG)
    fetch.assert_called_once_with(client, ORG, ["a", "b", "disabled", "empty"])


def test_offline_missing_dataset_does_not_fetch(fetchers, monkeypatch):
    """Even with a client configured, offline replay must make no live requests."""
    roster, fetch = fetchers
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    with pytest.raises(dataset_store.OfflineDatasetMissingError, match="sbom_inventory/test-org"):
        sbom.load_sbom_snapshot(Mock(), ORG)
    roster.assert_not_called()
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"repo": ""},
        {"status": "unrecognized"},
        {"status": "disabled"},
        {"packages": None},
        {"packages": [{"ecosystem": "npm", "package_name": "foo"}]},
        {"packages": [{"ecosystem": "npm", "package_name": 1, "version": "1"}]},
        {"packages": [{"ecosystem": "npm", "package_name": "foo", "version": 1}]},
        {"packages": ["not a record"]},
    ],
)
def test_incompatible_snapshot_rows_are_rejected_on_read(fetchers, monkeypatch, changes):
    """Corrupted nested rows are cache misses, not trustworthy zero inventories."""
    roster, fetch = fetchers
    sbom.load_sbom_snapshot(Mock(), ORG)
    path = dataset_path(sbom.SBOM_RESOURCE, ORG)
    payload = json.loads(path.read_text())
    payload["records"][0].update(changes)
    path.write_text(json.dumps(payload))
    roster.reset_mock()
    fetch.reset_mock()
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    with pytest.raises(dataset_store.OfflineDatasetMissingError):
        sbom.load_sbom_snapshot(Mock(), ORG)
    roster.assert_not_called()
    fetch.assert_not_called()


def test_duplicate_persisted_repo_is_rejected(fetchers, monkeypatch):
    """A corrupted roster cannot silently double count repositories."""
    sbom.load_sbom_snapshot(Mock(), ORG)
    path = dataset_path(sbom.SBOM_RESOURCE, ORG)
    payload = json.loads(path.read_text())
    payload["records"].append(payload["records"][0])
    path.write_text(json.dumps(payload))
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    with pytest.raises(ValueError, match="Duplicate repositories"):
        sbom.load_sbom_snapshot(Mock(), ORG)


@pytest.mark.parametrize(
    ("requested", "coverage", "packages", "message"),
    [
        (["a"], [_coverage("a"), _coverage("a")], [], "Duplicate SBOM coverage"),
        (["a"], [], [], "does not match"),
        (["a"], [_coverage("b")], [], "does not match"),
        (["a"], [_coverage("a")], [_package("b", "x")], "no coverage row"),
        (["a"], [_coverage("a", 2)], [_package("a", "x")], "package count mismatch"),
        (["a"], [_coverage("a", 1, "error")], [_package("a", "x")], "Only readable SBOMs"),
    ],
)
def test_invalid_fetch_contract_is_rejected(requested, coverage, packages, message):
    """Do not persist a contradictory coverage/package join."""
    with pytest.raises(ValueError, match=message):
        sbom.build_snapshot(requested, coverage, packages)


def test_only_packages_linked_from_the_repository_are_top_level():
    """A package reached through another package is marked as not top level."""
    purls = {"root": "pkg:github/org/repo@main", "direct": "pkg:npm/direct@1", "deep": "pkg:npm/deep@1"}
    links = [
        ("SPDXRef-DOCUMENT", "DESCRIBES", "root"),
        ("root", "DEPENDS_ON", "direct"),
        ("direct", "DEPENDS_ON", "deep"),
    ]
    document = {
        "packages": [
            {"SPDXID": key, "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}]}
            for key, purl in purls.items()
        ],
        "relationships": [
            {"spdxElementId": a, "relationshipType": kind, "relatedSpdxElement": b} for a, kind, b in links
        ],
    }
    _, records = _parse_sbom_document("org", "repo", document)
    assert {row.package_name: row.top_level for row in records} == {"direct": True, "deep": False}
