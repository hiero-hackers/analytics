"""Construct pairs of local Data API v1 roots without ingestion."""

import json

import pytest


@pytest.fixture
def pair(tmp_path):
    """Write supplied documents and matching references under two snapshot roots."""

    def build(name, *, tiles=None, tables=(), charts=(), orgs=None, sidecar=None, extra=None):
        root = tmp_path / name
        base = root / "api" / "v1"
        (base / "team" / "charts").mkdir(parents=True)
        refs, sections = [], []
        for doc in charts:
            path = f"team/charts/{doc['id']}.json"
            (base / path).write_text(json.dumps(doc))
            refs.append({"interactive": {"path": path, "kind": doc["kind"]}})
        for doc in tables:
            path = f"team/{doc['id']}.json"
            (base / path).write_text(json.dumps(doc))
            sections.append({"path": path, "id": doc["id"]})
        entry = {
            "metrics": {"People": tiles or []},
            "sections": sections,
            "chart_sections": [{"id": "card", "charts": [{"variants": refs}]}],
            **(extra or {}),
        }
        data = {
            "version": "v1",
            "orgs": {"team": entry, **(orgs or {})},
            "generated_at": name,
            "provenance": {"git_sha": name, "data_as_of": "today"},
        }
        (base / "manifest.json").write_text(json.dumps(data))
        if sidecar is not None:
            (root / "SNAPSHOT.json").write_text(json.dumps(sidecar))
        return root

    return lambda **options: (build("a", **options.get("a", {})), build("b", **options.get("b", {})))
