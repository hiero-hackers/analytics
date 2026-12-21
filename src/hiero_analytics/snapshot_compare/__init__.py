"""Read-only comparisons of published Data API snapshots, independent of ingestion."""

from pathlib import Path

from .artifacts import DETAIL_LIMIT, artifacts
from .reader import fingerprints, read_snapshot
from .values import counts, metrics


def compare(baseline: str | Path, candidate: str | Path) -> dict:
    """Return a deterministic comparison with coverage gaps separate from input errors."""
    a, b = read_snapshot(baseline), read_snapshot(candidate)
    warnings = ["Headline and table definitions, populations and exact windows may be unavailable in v1."]
    for side, snapshot in (("baseline", a), ("candidate", b)):
        snapshot.resolve_roles()
        warnings.extend(f"{side} {note}" for note in snapshot.warnings)
    if a.provenance["data_as_of"] != b.provenance["data_as_of"]:
        warnings.append("Data timestamps differ. Input data and reporting periods may have changed.")
    elif not a.provenance["data_as_of"]:
        warnings.append("Data timestamps are unknown.")
    groups = {
        "metrics": list(metrics(a.metrics, b.metrics)),
        "charts": list(artifacts(a.charts, b.charts, charts=True)),
        "tables": list(artifacts(a.tables, b.tables, charts=False)),
        "datasets": list(fingerprints(a.provenance, b.provenance)),
    }
    return {
        "report_version": 1,
        "baseline": a.provenance,
        "candidate": b.provenance,
        "warnings": warnings,
        "example_limit": DETAIL_LIMIT,
        "summary": {name: counts(items) for name, items in groups.items()},
        "skipped": [{"org": org, "kind": kind, "id": name} for org, kind, name in sorted(a.skipped | b.skipped)],
        **groups,
    }
