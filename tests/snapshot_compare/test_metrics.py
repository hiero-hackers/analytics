"""Semantics of headline values and report rendering."""

import json

import pytest

from hiero_analytics.snapshot_compare import compare
from hiero_analytics.snapshot_compare.render import render
from hiero_analytics.snapshot_compare.values import difference


@pytest.mark.parametrize(
    ("before", "after", "delta", "pct"),
    [
        (0, 0, 0, None),
        (0, 5, 5, None),
        (-8, -6, 2, 25),
        (3, 0, -3, -100),
        ("20%", "25%", 5, 25),
        ("0%", "0.5%", 0.5, None),
        (7, 6.9, -0.1, pytest.approx(-100 / 70)),
        (10**30, 10**30 + 1, 1, pytest.approx(1e-28)),
    ],
)
def test_numbers(before, after, delta, pct):
    """Compare like units with an absolute denominator and no division by zero."""
    result = difference(before, after)
    assert result["delta"] == delta
    assert result["percent_change"] == pct
    assert result["status"] == ("unchanged" if before == after else "modified")
    if pct is None:
        assert result["reason"] == "zero baseline"
    if isinstance(before, str):
        assert result["delta_unit"] == "percentage points"


def test_metric_identity_and_context(pair):
    """Labels are exact and local to one tab and organisation, regardless of order."""
    left = [{"label": "Active", "value": 3, "color": "red"}, {"label": "Prior", "value": 5}]
    right = [{"label": "prior", "value": 5}, {"label": "Active", "value": 3, "note": "update", "color": "blue"}]
    other = {"org2": {"metrics": {"People": [{"label": "Active", "value": 1}], "Details": left}}}
    a, b = pair(a={"tiles": left, "orgs": other}, b={"tiles": right, "orgs": other})
    report = compare(a, b)
    assert report["summary"]["metrics"] == {"added": 1, "removed": 1, "unchanged": 4}
    active = next(x for x in report["metrics"] if x["org"] == "team" and x["label"] == "Active")
    assert active["context"] == "explanation changed" and active["status"] == "unchanged"
    assert "explanation changed" in render(report)
    # Rewriting the same directory with a different inventory order cannot affect either report.
    file = b / "api/v1/manifest.json"
    manifest = json.loads(file.read_text())
    manifest["orgs"]["team"]["metrics"]["People"].reverse()
    file.write_text(json.dumps(manifest, sort_keys=True))
    for fmt in ("markdown", "json"):
        assert render(compare(a, b), fmt) == render(report, fmt)


def test_no_invented_deltas(pair):
    """Missing values, boolean, ambiguous keys, text, mixed units and definitions."""
    old = [{"label": k, "value": 0} for k in ("missing", "null", "boolean", "mixed", "twice", "definition")]
    old.append({"label": "ratio", "value": "3 of 10"})
    new = [
        {"label": "missing"},
        {"label": "null", "value": None},
        {"label": "boolean", "value": False},
        {"label": "mixed", "value": "2%"},
        {"label": "twice", "value": 1},
        {"label": "twice", "value": 2},
        {"label": "definition", "value": 1, "unit": "days"},
        {"label": "ratio", "value": "4 of 10"},
    ]
    result = compare(*pair(a={"tiles": old}, b={"tiles": new}))
    assert result["summary"]["metrics"] == {"incomparable": 6, "modified": 1}
    rows = {r["label"]: r for r in result["metrics"]}
    assert "candidate" not in rows["missing"] and rows["null"]["candidate"] is None
    assert rows["twice"]["reason"] == "duplicate label"
    assert rows["ratio"]["status"] == "modified"
    assert all("delta" not in row for row in rows.values())


def test_formats(pair):
    """JSON keeps original strings while Markdown confines them to code spans."""
    label = "hello`\n## bogus | @test <i>"

    def options(v):
        return {"tiles": [{"label": label, "value": v}]}

    report = compare(*pair(a=options("20%"), b=options("25%")))
    assert json.loads(render(report, "json")) == report
    md = render(report)
    assert "+5 percentage points" in md and "+25% relative" in md
    assert "\n## bogus" not in md and r"\|" in md
    assert report["metrics"][0]["label"] == label
