"""End-to-end SBOM ingestion, persistence, offline replay and dashboard contracts."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from hiero_analytics.config import paths
from hiero_analytics.dashboard_spec import dependencies
from hiero_analytics.data_sources import dataset_store, sbom
from hiero_analytics.export.data_api import emit_data_api
from hiero_analytics.pipelines import PIPELINES_BY_NAME
from hiero_analytics.pipelines import sbom_landscape as runner

ORG = "test-org"


def _report(*purls):
    return {
        "spdxVersion": "SPDX-2.3",
        "documentDescribes": ["root"],
        "packages": [
            {"SPDXID": "root", "externalRefs": [{"referenceType": "purl", "referenceLocator": "pkg:github/org/root"}]},
            *[
                {"SPDXID": f"p-{i}", "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}]}
                for i, purl in enumerate(purls)
            ],
        ],
    }


def _client_for_reports():
    """Use mock HTTP only, leaving the real SBOM parser, fan-out and cache in place."""
    client = Mock()
    reports = {
        "alpha": _report(
            "pkg:pypi/Foo_Bar@01",
            "pkg:pypi/foo-bar@01",
            "pkg:pypi/foo-bar@1.0",
            "pkg:pypi/foo-bar",
            "pkg:npm/%40scope/needed@NA",
        ),
        "beta": _report("pkg:pypi/foo.bar@NULL", "pkg:pypi/foo-bar@1.0", "pkg:npm/%40scope/needed@NA"),
        "empty": _report(),
    }

    def generate(url):
        repo = url.split("/")[5]
        if repo == "disabled":
            response = requests.Response()
            response.status_code = 404
            raise requests.HTTPError(response=response)
        if repo == "failed":
            response = requests.Response()
            response.status_code = 403
            raise requests.HTTPError(response=response)
        return {"sbom_url": f"https://api.github.com/repos/{ORG}/{repo}/dependency-graph/sbom/fetch-report/report"}

    def download(url):
        repo = url.split("/")[5]
        response = Mock(status_code=200)
        response.json.return_value = reports[repo]
        return response

    client.get.side_effect = generate
    client.get_response.side_effect = download
    return client


def test_sbom_pipeline_registered_for_all_organisations_and_offline():
    """No governance requirements; old offline previews can safely omit this snapshot."""
    pipeline = PIPELINES_BY_NAME["sbom_landscape"]
    assert pipeline.in_default_run and pipeline.offline
    assert pipeline.args == ("org",) and not pipeline.requires


def test_real_fetcher_snapshot_csv_and_dashboard_replay(monkeypatch, tmp_path):
    """Reconcile the actual normalized fetch, durable artifact, CSVs and JSON documents."""
    client = _client_for_reports()
    roster = Mock(
        return_value=[SimpleNamespace(name=name) for name in ["alpha", "beta", "empty", "disabled", "failed"]]
    )
    monkeypatch.setattr(sbom, "fetch_org_repos_graphql", roster)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "ORG_DATA_DIR", tmp_path / "data" / "org")
    monkeypatch.setattr(paths, "ORG", ORG)
    data_dir = paths.ensure_org_dirs(ORG)
    monkeypatch.setattr(runner, "org_context", lambda _org: (client, data_dir))
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "0")
    monkeypatch.setenv("GITHUB_CACHE_ENABLED", "1")

    with dataset_store.track_pipeline_datasets():
        runner.main(ORG)
    assert client.get.call_count == 6  # 5 repos, one retry for failed
    assert client.get_response.call_count == 3
    snapshot_path = paths.dataset_path(sbom.SBOM_RESOURCE, ORG)
    snapshot = json.loads(snapshot_path.read_text())
    assert {row["repo"]: row["status"] for row in snapshot["records"]} == {
        "alpha": "ok",
        "beta": "ok",
        "empty": "ok",
        "disabled": "disabled",
        "failed": "error",
    }

    data_files = {path.name for path in data_dir.glob("*.csv")}
    assert data_files == {section["file"] for section in dependencies.SECTION_SPECS}
    for name in data_files:
        path = data_dir / name
        metadata = json.loads(Path(f"{path}.meta.json").read_text())
        assert metadata["record_count"] == len(pd.read_csv(path))
        assert metadata["source_datasets"] == [{"name": snapshot_path.name, "fetched_at": snapshot["fetched_at"]}]

    # Re-running online reuses the successful SBOM report cache, but unavailable
    # or failed reports can recover, so their outcomes are re-tried.
    client.get.reset_mock()
    client.get_response.reset_mock()
    runner.main(ORG)
    assert client.get.call_count == 3
    client.get_response.assert_not_called()

    manifest_path = emit_data_api()
    manifest = json.loads(manifest_path.read_text())
    org_entry = manifest["orgs"][ORG]
    sections = [section for section in org_entry["sections"] if section["macro"] == "Dependencies"]
    assert {section["id"] for section in sections} == {section["id"] for section in dependencies.SECTION_SPECS}
    assert "Dependencies" in manifest["macro_order"]
    api_root = manifest_path.parent / ORG
    adoption = json.loads((api_root / "sbom-adoption.json").read_text())["rows"]
    pypi = next(row for row in adoption if row["ecosystem"] == "pypi")
    assert pypi["package_name"] == "foo-bar"
    assert pypi["repositories"] == 2
    assert pypi["readable_repositories"] == 3
    assert pypi["adoption_share"] == pytest.approx(2 / 3 * 100)
    assert pypi["known_versions"] == 3
    assert pypi["unknown_version_repositories"] == 1
    versions = json.loads((api_root / "sbom-versions.json").read_text())["rows"]
    assert {row["version"] for row in versions} == {"01", "1.0", "NULL", "NA", None}
    assert next(row for row in versions if row["version"] == "1.0")["repo_names"] == f"{ORG}/alpha, {ORG}/beta"
    coverage = json.loads((api_root / "sbom-repository-coverage.json").read_text())["rows"]
    assert {row["repo"]: row["parsed_entries"] for row in coverage} == {
        f"{ORG}/alpha": 5,
        f"{ORG}/beta": 3,
        f"{ORG}/empty": 0,
        f"{ORG}/disabled": None,
        f"{ORG}/failed": None,
    }
    pairs = json.loads((api_root / "sbom-sharing.json").read_text())["rows"]
    assert pairs == [
        {
            "repo_a": f"{ORG}/alpha",
            "repo_b": f"{ORG}/beta",
            "shared_packages": 2,
            "union_packages": 2,
            "similarity_share": 100,
        }
    ]
    chart_ids = {chart_id for card in dependencies.CHART_MACRO["charts"]["*"] for _label, chart_id in card["variants"]}
    for chart_id in chart_ids:
        chart = json.loads((api_root / "charts" / f"{chart_id}.json").read_text())
        assert chart["kind"] == "categories" and chart["rows"]
        assert chart["window"]["kind"] == "snapshot"

    # Offline replay does not even list the repositories. Outputs are identical
    # byte for byte (only provenance generation timestamps may change).
    previous = {path.name: path.read_bytes() for path in data_dir.glob("*.csv")}
    snapshot_bytes = snapshot_path.read_bytes()
    client.get.reset_mock()
    client.get_response.reset_mock()
    roster.reset_mock()
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    runner.main(ORG)
    roster.assert_not_called()
    client.get.assert_not_called()
    client.get_response.assert_not_called()
    assert {path.name: path.read_bytes() for path in data_dir.glob("*.csv")} == previous
    assert snapshot_path.read_bytes() == snapshot_bytes


def test_offline_without_snapshot_skips_instead_of_reporting_empty(monkeypatch, stub_pipeline_context, caplog):
    """Older seeded datasets do not contain SBOMs: preserve the offline preview."""
    client, data_dir = stub_pipeline_context(runner)
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    roster = Mock()
    monkeypatch.setattr(sbom, "fetch_org_repos_graphql", roster)
    runner.main(ORG)
    assert "run sbom_landscape online first" in caplog.text
    roster.assert_not_called()
    client.get.assert_not_called()
    assert not list(data_dir.glob("*.csv"))


def test_unavailable_org_and_empty_readable_org_publish_distinct_results(monkeypatch, tmp_path):
    """A complete lack of readable reports must not become a zero dependency inventory.

    Use two organisations with the same repository name to exercise the actual
    org-scoped snapshot, CSV and API output paths as well as empty chart exports.
    """
    from hiero_analytics.data_sources.models import SbomCoverageRecord

    unknown_org = "unknown-org"
    empty_org = "empty-org"
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "ORG_DATA_DIR", tmp_path / "data" / "org")
    monkeypatch.setattr(paths, "ORG", unknown_org)
    monkeypatch.setenv("HIERO_ANALYTICS_TRIAL_ORGS", empty_org)
    client = Mock()
    monkeypatch.setattr(runner, "org_context", lambda org: (client, paths.ensure_org_dirs(org)))
    monkeypatch.setattr(sbom, "fetch_org_repos_graphql", lambda _client, _org: [SimpleNamespace(name="same")])

    def fetch(_client, org, names):
        assert names == ["same"]
        return [SbomCoverageRecord(repo="same", status="disabled" if org == unknown_org else "ok", package_count=0)], []

    monkeypatch.setattr(sbom, "fetch_org_sbom_data", fetch)
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "0")
    for org in (unknown_org, empty_org):
        with dataset_store.track_pipeline_datasets():
            runner.main(org)

    manifest = emit_data_api()
    api = manifest.parent
    unknown_coverage = json.loads((api / unknown_org / "sbom-repository-coverage.json").read_text())
    empty_coverage = json.loads((api / empty_org / "sbom-repository-coverage.json").read_text())
    assert unknown_coverage["rows"] == [
        {"repo": f"{unknown_org}/same", "status": "disabled", "parsed_entries": None, "ignored_entries": None}
    ]
    assert empty_coverage["rows"] == [
        {"repo": f"{empty_org}/same", "status": "ok", "parsed_entries": 0, "ignored_entries": 0}
    ]
    unknown_profiles = json.loads((api / unknown_org / "sbom-repositories.json").read_text())
    empty_profiles = json.loads((api / empty_org / "sbom-repositories.json").read_text())
    assert unknown_profiles["rows"] == []
    assert empty_profiles["rows"] == [
        {
            "repo": f"{empty_org}/same",
            "distinct_packages": 0,
            "known_package_versions": 0,
            "packages_with_unknown_version": 0,
            "ecosystems": 0,
        }
    ]
    for org in (unknown_org, empty_org):
        for section in ("sbom-adoption", "sbom-versions", "sbom-ecosystems", "sbom-sharing"):
            assert not json.loads((api / org / f"{section}.json").read_text())["rows"]
        assert (api / org / "charts" / "sbom_coverage_chart.json").exists()
        assert not (api / org / "charts" / "sbom_adoption_chart.json").exists()

    # Replay each organisation independently even though their repo names match.
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    assert sbom.load_sbom_snapshot(client, unknown_org)[0].status == "disabled"
    assert sbom.load_sbom_snapshot(client, empty_org)[0].status == "ok"
