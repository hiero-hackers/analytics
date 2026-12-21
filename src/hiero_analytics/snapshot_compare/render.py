"""Render a comparison without consulting the clock, network or filesystem."""

import json
from collections import defaultdict


def _code(value):
    # Untrusted labels may contain Markdown, HTML, mentions or line breaks.
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False)
    text = " ".join(value.splitlines()).replace("`", "ˋ").replace("|", r"\|")
    return f"` {text} `" if text else '`""`'


def _counts(totals):
    return ", ".join(f"{count} {name}" for name, count in sorted(totals.items())) or "none"


def _change(item):
    parts = [item["status"]]
    if "baseline" in item or "candidate" in item:
        parts.append(" → ".join(_code(item[k]) if k in item else "—" for k in ("baseline", "candidate")))
    if item.get("delta") is not None:
        parts.append(f"{item['delta']:+} {item.get('delta_unit', '')}".rstrip())
    if "percent_change" in item:
        pct = item["percent_change"]
        if pct is None:
            parts.append("relative change undefined")
        elif isinstance(pct, int):
            parts.append(f"{pct:+}% relative")
        else:
            parts.append(f"{pct:+.2f}% relative")
    if "reason" in item:
        parts.append(_code(item["reason"]))
    if item.get("partial"):
        parts.append("partial bucket")
    return " · ".join(parts)


def _provenance(report):
    yield "| Input | Baseline | Candidate |"
    yield "| --- | --- | --- |"
    pair = [report["baseline"], report["candidate"]]
    for key in ("path", "version", "git_sha", "generated_at", "data_as_of"):
        yield f"| {key} | " + " | ".join(_code(p.get(key)) for p in pair) + " |"
    for key in ("run_id", "git_sha", "generated_at", "data_as_of", "failed_pipelines"):
        values = [p.get("snapshot", {}).get(key) for p in pair]
        yield f"| SNAPSHOT.json {key} | " + " | ".join(_code(v) for v in values) + " |"
    yield ""
    yield "Changes can reflect code, input data or reporting periods. This report does not infer a cause."
    yield ""
    for note in report["warnings"]:
        yield f"- {note}"


def _example(item):
    key = ", ".join(f"{k}={v}" for k, v in sorted(item["key"].items()))
    if "series" in item:
        key = f"{item['series']} · {key}"
    yield f"- {_code(key)} · {_change(item)}"
    for name, cell in item.get("cells", {}).items():
        yield f"  - {_code(name)} · {_change(cell)}"


def _artifacts(rows):
    for row in rows:
        if row["status"] == "unsupported" or (row["status"] == "unchanged" and not row.get("context")):
            continue
        title = f"{row['org']} / {row['id']}"
        if "period" in row:
            title += " / " + (row["period"] or "base rows")
        yield f"### {_code(title)} · {row['status']}"
        yield ""
        if "reason" in row:
            yield _code(row["reason"])
        else:
            yield _counts(row["counts"])
            for note in row.get("context", []):
                yield f"- {note}"
            for field in ("columns", "series"):
                for status, names in row.get(field, {}).items():
                    if names:
                        yield f"- {field} {status} " + ", ".join(map(_code, names))
            for item in row["examples"]:
                yield from _example(item)
            if row["omitted"]:
                yield f"- {row['omitted']} more examples omitted"
        yield ""


def _markdown(report):
    yield "# Snapshot comparison"
    yield ""
    yield from _provenance(report)
    yield ""
    for group, summary in report["summary"].items():
        name = "Table periods" if group == "tables" else group.title()
        yield f"- **{name}** · {_counts(summary)}"
    yield ""
    yield "## Headline metrics"
    yield ""
    if not report["metrics"]:
        yield "No headline metrics were published."
    elif all(row["status"] == "unchanged" and not row.get("context") for row in report["metrics"]):
        yield "No headline values or explanations changed."
    for row in report["metrics"]:
        if row["status"] == "unchanged" and not row.get("context"):
            continue
        identity = " / ".join(row[key] for key in ("org", "tab", "label"))
        yield f"- {_code(identity)} · {_change(row)}" + (" · " + row["context"] if row.get("context") else "")
    yield ""
    yield f"Unchanged entries without context changes are hidden. Up to {report['example_limit']} examples per chart or table period."
    yield ""
    for name in ("charts", "tables"):
        yield f"## {name.title()}"
        yield ""
        yield from _artifacts(report[name])
    if report["datasets"]:
        yield "## Dataset fingerprints"
        yield ""
        yield "| Dataset | Status | Baseline SHA-256 | Candidate SHA-256 |"
        yield "| --- | --- | --- | --- |"
        for entry in report["datasets"]:
            name = entry["name"]
            hashes = [
                (report[side].get("snapshot", {}).get("datasets") or {}).get(name, {}).get("sha256")
                for side in ("baseline", "candidate")
            ]
            yield f"| {_code(name)} | {entry['status']} | {_code(hashes[0])} | {_code(hashes[1])} |"
        yield ""
    skipped = defaultdict(list)
    for item in report["skipped"]:
        skipped[item["org"], item["kind"]].append(item["id"])
    for row in report["charts"]:
        if row["status"] == "unsupported":
            skipped[row["org"], row["reason"]].append(row["id"])
    if skipped:
        yield "## Outside comparison scope"
        yield ""
        for (org, kind), names in sorted(skipped.items()):
            yield f"- {_code(org)} · {_code(kind)} · " + ", ".join(map(_code, names))


def render(report: dict, fmt: str = "markdown") -> str:
    """Serialize the same comparison as strict JSON or review-oriented Markdown."""
    if fmt == "json":
        return json.dumps(report, allow_nan=False, sort_keys=True, indent=2)
    return "\n".join(_markdown(report)).rstrip()
