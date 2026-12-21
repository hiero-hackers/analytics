"""Compare v1 chart series and keyed table periods, one document pair at a time."""

from collections import Counter
from collections.abc import Iterator

from .reader import CHART_KINDS, TABLE_KEYS
from .values import ABSENT, changed_definitions, difference, inventory_status

DETAIL_LIMIT = 20


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing or invalid key")
    return value


def _objects(items):
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("expected a list of objects")
    return items


def _keys(entries):
    names = [_name(item.get("key")) for item in _objects(entries)]
    if not names or len(names) != len(set(names)):
        raise ValueError("missing or duplicate series or column key")
    return set(names)


def _index(rows, fields):
    indexed = {}
    for row in _objects(rows):
        key = tuple(_name(row.get(field)) for field in fields)
        if key in indexed:
            raise ValueError(f"duplicate key for {', '.join(fields)}")
        indexed[key] = row
    return indexed


def _changes(old, new):
    return {"added": sorted(new - old), "removed": sorted(old - new)}


def _summarise(items):
    totals, examples = Counter(), []
    for item in items:
        totals[item["status"]] += 1
        if item["status"] != "unchanged" and len(examples) < DETAIL_LIMIT:
            examples.append(item)
    omitted = totals.total() - totals["unchanged"] - len(examples)
    return {"counts": dict(totals), "examples": examples, "omitted": omitted}


def _status(a, b, summary, schema):
    if a is None or b is None:
        return inventory_status(a, b)
    totals = summary["counts"]
    if any(schema.values()) or any(totals.get(k) for k in ("added", "removed", "modified")):
        return "modified"
    if totals.get("incomparable"):
        return "partial" if totals.get("unchanged") else "incomparable"
    return "unchanged"


def _chart_shape(doc):
    category = doc.get("category")
    group = doc.get("group")
    window = doc.get("window")
    if (
        not isinstance(category, dict)
        or not isinstance(window, dict)
        or (group is not None and not isinstance(group, dict))
    ):
        raise ValueError("invalid chart axes or window")
    shape = {k: _name(doc.get(k)) for k in ("kind", "unit", "population", "metric")}
    shape["category"] = _name(category.get("key"))
    shape["group"] = _name(group.get("key")) if group is not None else None
    shape["window"] = _name(window.get("kind"))
    shape["days"] = window.get("days")
    if shape["window"] == "trailing" and (type(shape["days"]) is not int or shape["days"] <= 0):
        raise ValueError("invalid trailing window")
    if shape["kind"] == "timeseries":
        shape.update({key: _name(doc.get(key)) for key in ("frequency", "timezone")})
        if shape["category"] != "bucket" or shape["group"] or shape["window"] != "calendar":
            raise ValueError("invalid timeseries axes or window")
    elif shape["window"] not in ("snapshot", "all", "trailing"):
        raise ValueError("unsupported category window")
    return shape


def _points(a, b, axes, series_a, series_b):
    before, after = [_index(doc.get("rows"), axes) if doc is not None else {} for doc in (a, b)]
    keys = sorted(before.keys() | after.keys())
    for series in sorted(series_a | series_b):
        for key in keys:
            old = before.get(key) if series in series_a else None
            new = after.get(key) if series in series_b else None
            if old is None and new is None:
                continue
            point = {"series": series, "key": dict(zip(axes, key, strict=True))}
            if old is None or new is None:
                row = new if old is None else old
                if series not in row or type(row[series]) not in (int, float):
                    yield {**point, "status": "incomparable", "reason": "missing or non-numeric point"}
                else:
                    side = "candidate" if old is None else "baseline"
                    yield {
                        **point,
                        "status": inventory_status(old, new),
                        side: row[series],
                        "partial": row.get("partial", False),
                    }
            elif any(row.get("partial", False) is not False for row in (old, new)):
                yield {
                    **point,
                    "status": "incomparable",
                    "reason": "partial bucket",
                    "baseline": old.get(series),
                    "candidate": new.get(series),
                }
            else:
                yield {**point, **difference(old.get(series, ABSENT), new.get(series, ABSENT), numeric_only=True)}


def _chart(a, b):
    shape = _chart_shape(a if a is not None else b)
    context = []
    if a is not None and b is not None:
        other = _chart_shape(b)
        changed = [k for k in shape if shape[k] != other[k]]
        if changed:
            raise ValueError("incompatible chart fields " + ", ".join(changed))
        if shape["window"] == "trailing":
            ends = [d["window"].get("end") for d in (a, b)]
            if not all(ends) or ends[0] != ends[1]:
                context.append("trailing window end differs or is unknown")
        if any(a.get(k) != b.get(k) for k in ("note", "methodology")):
            context.append("explanation changed")
    axes = [shape["category"]]
    if shape["group"]:
        axes.append(shape["group"])
    series_a, series_b = [_keys(doc.get("series")) if doc is not None else set() for doc in (a, b)]
    if len(set(axes)) != len(axes) or set(axes) & (series_a | series_b):
        raise ValueError("duplicate or overlapping chart axes and series")
    series = _changes(series_a, series_b)
    summary = _summarise(_points(a, b, axes, series_a, series_b))
    windows = {side: doc["window"] for side, doc in (("baseline", a), ("candidate", b)) if doc is not None}
    return {
        "status": _status(a, b, summary, series),
        "shape": shape,
        "windows": windows,
        "context": context,
        "series": series,
        **summary,
    }


def _rows(before, after, keys, columns):
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        identity = dict(zip(keys, key, strict=True))
        if old is None or new is None:
            yield {"key": identity, "status": inventory_status(old, new)}
            continue
        changes = {}
        for column in columns:
            x, y = old.get(column, ABSENT), new.get(column, ABSENT)
            if x is None and y is None:
                continue
            diff = difference(x, y)
            if (x is None or y is None) and x is not ABSENT and y is not ABSENT:
                diff["status"] = "modified"
            if diff["status"] != "unchanged":
                changes[column] = diff
        status = "unchanged"
        if changes:
            status = "modified"
            if any(cell["status"] == "incomparable" for cell in changes.values()):
                status = "incomparable"
        yield {"key": identity, "status": status, "cells": changes}


def _periods(doc, keys):
    if doc is None:
        return {}, set()
    columns = _keys(doc.get("columns"))
    if not columns.issuperset(keys):
        raise ValueError("required key column absent")
    periods = doc.get("periods", {})
    if not isinstance(periods, dict) or any(not k.strip() for k in periods):
        raise ValueError("invalid periods")
    return {None: doc.get("rows"), **periods}, columns


def _tables(a, b, keys):
    if a is not None and b is not None:
        changes = changed_definitions(a, b)
        if changes:
            raise ValueError("incompatible table fields " + ", ".join(changes))
    before, columns_a = _periods(a, keys)
    after, columns_b = _periods(b, keys)
    columns = _changes(columns_a, columns_b)
    common = sorted((columns_a & columns_b) - set(keys))
    for period in sorted(before.keys() | after.keys(), key=lambda k: k or ""):
        try:
            old = _index(before[period], keys) if period in before else None
            new = _index(after[period], keys) if period in after else None
            summary = _summarise(_rows(old or {}, new or {}, keys, common))
            yield {"period": period, "status": _status(old, new, summary, columns), "columns": columns, **summary}
        except ValueError as exc:
            yield {"period": period, "status": "incomparable", "reason": str(exc)}


def artifacts(baseline: dict, candidate: dict, *, charts: bool) -> Iterator[dict]:
    """Yield one comparison per chart or table period, including explicit gaps."""
    for org, name in sorted(baseline.keys() | candidate.keys()):
        key = org, name
        refs = baseline.get(key), candidate.get(key)
        # An unreadable parent could contain a hoisted role. Only report
        # that uncertainty if the other side actually lists this role.
        if all(ref is None or ref.error for ref in refs):
            continue
        identity = {"org": org, "id": name}
        if charts and any(ref and ref.kind not in CHART_KINDS for ref in refs):
            kinds = sorted({ref.kind for ref in refs if ref})
            yield {**identity, "status": "unsupported", "reason": "unsupported chart kind " + ", ".join(kinds)}
            continue
        try:
            docs = []
            for side, ref in zip(("baseline", "candidate"), refs, strict=True):
                try:
                    docs.append(ref.load(org) if ref else None)
                except ValueError as exc:
                    raise ValueError(f"{side} {exc}") from exc
            if charts:
                yield {**identity, **_chart(*docs)}
            else:
                for result in _tables(*docs, TABLE_KEYS[name]):
                    yield {**identity, **result}
        except ValueError as exc:
            yield {**identity, "status": "incomparable", "reason": str(exc)}
