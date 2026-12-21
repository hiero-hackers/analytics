"""Coverage of supported chart axes and table identities."""

import pytest

from hiero_analytics.snapshot_compare import compare
from hiero_analytics.snapshot_compare.render import render


def _chart(rows, **values):
    return {
        "id": "prs",
        "org": "team",
        "kind": "categories",
        "schema_version": 1,
        "unit": "PRs",
        "metric": "merged",
        "population": "all",
        "category": {"key": "repo"},
        "series": [{"key": "count"}],
        "rows": rows,
        "window": {"kind": "trailing", "days": 7, "end": "2026-01-01"},
        **values,
    }


def _time(rows, **changes):
    return _chart(
        rows,
        **{
            "kind": "timeseries",
            "frequency": "week",
            "timezone": "UTC",
            "category": {"key": "bucket"},
            "window": {"kind": "calendar"},
            **changes,
        },
    )


def _table(rows, name="profiles", columns=("contributor", "n"), **values):
    return {"id": name, "columns": [{"key": key} for key in columns], "rows": rows, **values}


def test_grouped_categories(pair):
    """A repeated chart reference, reordered rows and new series are handled once."""
    left = _chart(
        [{"repo": "a", "team": "X", "count": 1}, {"repo": "a", "team": "Y", "count": 2}],
        group={"key": "team"},
        series=[{"key": "count", "label": "old"}],
    )
    right = _chart(
        [{"repo": "a", "team": "Y", "count": 4, "n": 2}, {"repo": "a", "team": "X", "count": 1, "n": 1}],
        group={"key": "team"},
        series=[{"key": "n"}, {"key": "count", "label": "new"}],
        window={"kind": "trailing", "days": 7, "end": "2026-01-02"},
        methodology="changed",
    )
    (chart,) = compare(*pair(a={"charts": [left, left]}, b={"charts": [right]}))["charts"]
    assert chart["counts"] == {"added": 2, "modified": 1, "unchanged": 1}
    assert chart["series"] == {"added": ["n"], "removed": []}
    assert chart["examples"][0]["key"] == {"repo": "a", "team": "Y"}
    assert chart["examples"][0]["delta"] == 2
    assert "trailing" in chart["context"][0] and "explanation changed" in chart["context"]


def test_calendar_points(pair):
    """Only shared complete buckets receive numeric changes."""
    left = _time(
        [{"bucket": "A", "count": 3}, {"bucket": "B", "count": 1, "partial": True}, {"bucket": "C", "count": 2}]
    )
    right = _time(
        [{"bucket": "D", "count": 3, "partial": True}, {"bucket": "C", "count": 4}, {"bucket": "B", "count": 7}]
    )
    (chart,) = compare(*pair(a={"charts": [left]}, b={"charts": [right]}))["charts"]
    assert chart["counts"] == {"added": 1, "removed": 1, "modified": 1, "incomparable": 1}
    gone, partial, changed, added = chart["examples"]
    assert changed["delta"] == 2 and changed["percent_change"] == 100
    assert all("delta" not in r for r in (gone, partial, added))
    assert partial["reason"] == "partial bucket" and added["partial"]


@pytest.mark.parametrize(
    "changes",
    [
        {"unit": "weeks"},
        {"population": "external"},
        {"metric": "closed"},
        {"schema_version": 2},
        {"category": {"key": "name"}},
        {"window": {"kind": "trailing", "days": 30}},
        {"window": {"kind": "all"}},
        {"group": {"key": "team"}},
        {"series": [{"key": "x"}, {"key": "x"}]},
        {"org": "other"},
        {"rows": [{"repo": "r", "count": 1}, {"repo": "r", "count": 2}]},
        {"rows": [{"repo": "r", "count": True}]},
        {"timezone": "local"},
        {"frequency": "month"},
    ],
)
def test_chart_incompatibilities(pair, changes):
    """Schema, axis, window, duplicate key and invalid point failures suppress deltas."""
    if "timezone" in changes or "frequency" in changes:
        doc = _time([{"bucket": "m", "count": 1}])
    else:
        doc = _chart([{"repo": "r", "count": 1}])
    (chart,) = compare(*pair(a={"charts": [doc]}, b={"charts": [{**doc, **changes}]}))["charts"]
    assert chart["status"] == "incomparable"
    assert "delta" not in str(chart)


def test_changed_rows_and_periods(pair):
    """Keep composite keys, columns, null transitions and periods separate."""
    rows = [{"repo": name, "user": "alex", "role": "member", "n": 2} for name in ("one", "two")]
    columns = ("repo", "user", "role", "n")
    left = _table(rows, "repo", columns, periods={"7d": rows, "30d": rows, "90d": []})
    right = _table(
        [rows[1], {**rows[0], "role": "committer", "n": None}],
        "repo",
        (*columns, "new"),
        periods={"7d": [rows[1], rows[1]], "30d": [{"repo": "two"}], "365d": [rows[0]]},
    )
    report = compare(*pair(a={"tables": [left]}, b={"tables": [right]}))
    data = {r["period"]: r for r in report["tables"]}
    assert data[None]["counts"] == {"modified": 1, "unchanged": 1}
    assert data[None]["columns"]["added"] == ["new"]
    (row,) = data[None]["examples"]
    assert row["key"] == {"repo": "one", "user": "alex"}
    assert row["cells"]["role"]["candidate"] == "committer"
    assert row["cells"]["n"]["candidate"] is None and "delta" not in row["cells"]["n"]
    assert data["7d"]["status"] == data["30d"]["status"] == "incomparable"
    assert data["90d"]["status"] == "removed" and data["365d"]["counts"] == {"added": 1}


def test_table_schema_and_missing_values(pair):
    """Unusable keys invalidate a period, and type changes are reported at cell level."""
    rows = [{"contributor": "a", "n": 0}]
    left = _table(rows, periods={"30d": rows, "7d": rows})
    right = _table([{"contributor": "a", "n": "0"}], periods={"30d": [{"contributor": "a"}], "7d": []})
    broken = _table([], "repo", ("user", "n"))
    result = compare(*pair(a={"tables": [left]}, b={"tables": [right, broken]}))
    base, month, week, bad = result["tables"]
    assert base["status"] == month["status"] == bad["status"] == "incomparable"
    assert "missing" in month["examples"][0]["cells"]["n"]["reason"]
    assert week["counts"] == {"removed": 1}
    assert "key column" in bad["reason"]


def test_hoisted_committers(pair):
    """The committer-only tab matches the standalone committer document exactly once."""

    def role(name, n, **options):
        return _table([{"login": "alex", "n": n}], name, ("login", "n"), **options)

    parent = role("affiliations", 5, variants=[{"login": "other"}])
    committers = role("committeraffiliations", 2)
    hoisted = role("affiliations", 3, source="committer_affiliations.csv")
    roles = compare(*pair(a={"tables": [parent, committers]}, b={"tables": [hoisted]}))["tables"]
    assert [(r["id"], r["status"]) for r in roles] == [
        ("affiliations", "removed"),
        ("committeraffiliations", "modified"),
    ]
    assert roles[1]["examples"][0]["cells"]["n"]["delta"] == 1


def test_bounded_details(pair):
    """Limit examples after stable matching, preserving all counts even for large inputs."""

    def inputs(v):
        return {
            "charts": [_chart([{"repo": str(i), "count": v} for i in reversed(range(23))])],
            "tables": [_table([{"contributor": f"{i:04}", "n": v} for i in reversed(range(2000))])],
        }

    result = compare(*pair(a=inputs(1), b=inputs(2)))
    for name, n in (("charts", 23), ("tables", 2000)):
        (entry,) = result[name]
        assert entry["counts"] == {"modified": n}
        assert len(entry["examples"]) == 20 and entry["omitted"] == n - 20
        assert f"{n - 20} more examples omitted" in render(result)
    assert result["tables"][0]["examples"][0]["key"] == {"contributor": "0000"}


def test_unlisted_and_missing(pair):
    """Missing files are gaps, while an unlisted artifact really left the inventory."""
    doc = _chart([])
    table = _table([])
    a, b = pair(a={"charts": [doc], "tables": [table]}, b={"charts": [doc], "tables": [table]})
    (b / "api/v1/team/charts/prs.json").unlink()
    (b / "api/v1/team/profiles.json").write_text("{")
    result = compare(a, b)
    for name in ("charts", "tables"):
        assert result[name][0]["status"] == "incomparable"
        assert "candidate" in result[name][0]["reason"]
    (b / "api/v1/manifest.json").write_text('{"version":"v1","orgs":{}}')
    result = compare(a, b)
    assert result["charts"][0]["status"] == result["tables"][0]["status"] == "removed"


def test_unsupported_inventory(pair):
    """Unsupported payloads are listed without reading the files."""
    extra = {
        "sections": [{"id": "other", "path": "other.json"}],
        "views": [{"id": "grid", "path": "grid.json"}],
        "entities": {"users": {"path": "users.json"}},
    }
    a, b = pair(a={"charts": [_chart([], kind="network")], "extra": extra})
    (a / "api/v1/team/charts/prs.json").unlink()
    report = compare(a, b)
    assert report["charts"][0]["status"] == "unsupported"
    assert len(report["skipped"]) == 3
    assert "unsupported chart kind network" in render(report)


def test_table_population_drift(pair):
    """Suppress table deltas where an explicit population changed."""
    a = _table([{"contributor": "a", "n": 10}], population="all")
    b = _table([{"contributor": "a", "n": 5}], population="maintainers")
    (table,) = compare(*pair(a={"tables": [a]}, b={"tables": [b]}))["tables"]
    assert table["status"] == "incomparable" and "population" in table["reason"]
    assert "examples" not in table


def test_unavailable_role_inventory(pair):
    """An unreadable role parent could include the only committer tab."""
    parent = _table([], "affiliations", ("login",))
    committer = _table([], "committeraffiliations", ("login",))
    a, b = pair(a={"tables": [parent, committer]}, b={"tables": [parent]})
    (b / "api/v1/team/affiliations.json").unlink()
    result = compare(a, b)
    assert result["summary"]["tables"] == {"incomparable": 2}
    assert "unavailable role inventory" in render(result)


def test_sole_partial_and_mixed_buckets(pair):
    """A partial bucket alone does not conceal a valid match in a different bucket."""
    partial = {"bucket": "Jul", "count": 7, "partial": True}
    full = {"bucket": "Jun", "count": 4}
    options = {"charts": [_time([full, partial]), _time([partial], id="other")]}
    reports = compare(*pair(a=options, b=options))
    assert reports["summary"]["charts"] == {"partial": 1, "incomparable": 1}
    assert "No headline metrics" in render(reports)
