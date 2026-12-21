"""Snapshot inventory safety, provenance and real emitter integration."""

import json
from types import SimpleNamespace

import pytest

from hiero_analytics.export import data_api
from hiero_analytics.snapshot_compare import compare
from hiero_analytics.snapshot_compare.reader import InputError, read_snapshot
from hiero_analytics.snapshot_compare.render import render


@pytest.mark.parametrize(
    "data",
    [
        "{",
        "null",
        '{"version":"v2","orgs":{}}',
        '{"version":"v1","orgs":[]}',
        '{"version":"v1","orgs":{},"orgs":{}}',
        '{"version":"v1","orgs":{},"bad":NaN}',
        '{"version":"v1","orgs":{"org":{"metrics":{"tab":[{}]}}}}',
        '{"version":"v1","orgs":{"x":{"chart_sections":[{}]}}}',
        '{"version":"v1","orgs":{},"bad":1e400}',
        r'{"version":"v1","orgs":{"\ud800":{}}}',
    ],
)
def test_bad_manifests(pair, data):
    """Fail closed on untrustworthy inventories before producing a report."""
    a, b = pair()
    (b / "api/v1/manifest.json").write_text(data)
    with pytest.raises(InputError):
        compare(a, b)


def test_multiple_or_no_versions(pair):
    """A root must unambiguously identify one version."""
    a, b = pair()
    (a / "api/v2").mkdir()
    (a / "api/v2/manifest.json").write_text("{}")
    (b / "api/v1/manifest.json").unlink()
    for root in (a, b):
        with pytest.raises(InputError, match="exactly one"):
            read_snapshot(root)


@pytest.mark.parametrize(
    "path",
    [
        "../file.json",
        "/file.json",
        "C:/file.json",
        r"..\file.json",
        "https://example.org/x.json",
        "x//a.json",
        "./a.json",
        "file.csv",
        None,
    ],
)
def test_unsafe_references(pair, path):
    """Validate even unsupported references without opening them."""
    a, b = pair(b={"extra": {"views": [{"id": "x", "path": path}]}})
    with pytest.raises(InputError, match="unsafe"):
        compare(a, b)


@pytest.mark.parametrize("path", ["api/v1/team/link.json", "SNAPSHOT.json"])
def test_escaping_symlink(pair, path):
    """Neither payloads nor run metadata may reach outside their root."""
    a, b = pair(b={"extra": {"sections": [{"id": "profiles", "path": "team/link.json"}]}})
    (b / path).symlink_to(a / "api/v1/manifest.json")
    with pytest.raises(InputError, match="leaves"):
        compare(a, b)


def test_partial_provenance(pair):
    """Missing sidecars do not turn recorded files into added datasets."""
    a, b = pair(b={"sidecar": {"datasets": [{"name": "activity", "sha256": "d" * 64}]}})
    for warning in ("no SNAPSHOT.json", "unreadable SNAPSHOT.json"):
        result = compare(a, b)
        assert "baseline " + warning in result["warnings"]
        assert result["datasets"] == [{"name": "activity", "status": "unverifiable"}]
        (a / "SNAPSHOT.json").write_text("{")


def test_fingerprints(pair):
    """Both provenance sources and partial runs remain visible, separate from metrics."""

    def dataset(name, char):
        return {"name": name, "sha256": char * 64, "fetched_at": "then", "fetched_through": "until"}

    before = {
        "run_id": "1",
        "git_sha": "drift",
        "failed_pipelines": ["test"],
        "datasets": [dataset("same", "c"), dataset("diff", "d"), dataset("gone", "a"), dataset("unknown", "x")],
    }
    after = {
        "run_id": "2",
        "data_as_of": "yesterday",
        "datasets": [dataset("new", "b"), dataset("unknown", "a"), dataset("diff", "e"), dataset("same", "C")],
    }
    result = compare(*pair(a={"sidecar": before}, b={"sidecar": after}))
    assert result["baseline"]["git_sha"] == "a"
    assert result["baseline"]["snapshot"]["git_sha"] == "drift"
    assert result["candidate"]["snapshot"]["datasets"]["new"]["fetched_through"] == "until"
    assert result["summary"]["datasets"] == {"added": 1, "removed": 1, "unchanged": 1, "modified": 1, "unverifiable": 1}
    md = render(result)
    for text in ("disagree on git_sha", "disagree on data_as_of", "failed pipelines", "c" * 64):
        assert text in md
    assert not result["metrics"]


def test_exporter_round_trip(tmp_path, monkeypatch):
    """Use two actual Data API emissions from CSV, including a table, chart and tile."""
    section = {
        "id": "profiles",
        "title": "People",
        "description": "People",
        "file": "sample.csv",
        "columns": [("contributor", "Name"), ("n", "Value")],
    }
    chart = {
        "id": "people",
        "title": "People",
        "description": "People",
        "variants": [("Totals", [("All", "sample")])],
        "sources": {
            "sample": {
                "kind": "categories",
                "file": "sample.csv",
                "category": "contributor",
                "category_label": "Contributor",
                "series": [{"key": "n", "label": "Value"}],
                "metric": "prs",
                "unit": "PRs",
                "population": "All",
            }
        },
    }
    macro = {"name": "Testing", "charts": {"test-org": [chart]}}
    family = SimpleNamespace(
        SECTION_SPECS=[section], SECTION_ORDER=["profiles"], SECTION_GROUP_OF={}, CHART_MACRO=macro
    )
    monkeypatch.setattr(data_api, "TABLE_FAMILIES", {"Testing": family})
    monkeypatch.setattr(data_api, "CHART_MACROS", [macro])
    monkeypatch.setattr(data_api, "CUSTOM_VIEW_MODULES", {})
    monkeypatch.setattr(data_api, "MACRO_GLOSSARIES", {})
    monkeypatch.setattr(data_api.paths, "ORG", "test-org")
    roots = []
    for n in (2, 3):
        root = tmp_path / str(n)
        directory = root / "org" / "test-org"
        directory.mkdir(parents=True)
        (directory / "sample.csv").write_text(f"contributor,n\nAlex,{n}\n")
        monkeypatch.setattr(data_api.paths, "DATA_DIR", root)
        monkeypatch.setattr(data_api.paths, "ORG_DATA_DIR", root / "org")
        monkeypatch.setattr(data_api, "macro_metrics", lambda *_, value=n: [("Count", value)])
        data_api.emit_data_api()
        roots.append(root)
    report = compare(*roots)
    assert report["metrics"][0]["delta"] == 1
    assert report["charts"][0]["examples"][0]["percent_change"] == 50
    assert report["tables"][0]["examples"][0]["cells"]["n"]["delta"] == 1
    assert json.loads(render(report, "json"))["report_version"] == 1
