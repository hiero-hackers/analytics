"""Compare published scalars without manufacturing zeroes or inferring ratios."""

import math
import re
from collections import Counter
from collections.abc import Iterator
from decimal import Decimal, localcontext

ABSENT = object()
PERCENT = re.compile(r"([+-]?\d+(?:\.\d+)?)%")


def _kind(value):
    if value is ABSENT:
        return "missing"
    if value is None:
        return "null"
    if type(value) in (int, float):
        return "number"
    if isinstance(value, str):
        return "percent" if PERCENT.fullmatch(value) else "text"
    return "unsupported"


def _finite(number):
    # Preserve integer deltas beyond the precision of a binary float.
    if number.adjusted() > 308:
        return None
    if number == number.to_integral_value():
        return int(number)
    value = float(number)
    return value if math.isfinite(value) and (value or not number) else None


def difference(before: object, after: object, *, numeric_only: bool = False) -> dict:
    """Describe a matched scalar pair. A missing field differs from a published null."""
    left, right = _kind(before), _kind(after)
    record = {side: v for side, v in (("baseline", before), ("candidate", after)) if v is not ABSENT}
    if left != right or left in {"missing", "null", "unsupported"} or (numeric_only and left != "number"):
        return {**record, "status": "incomparable", "reason": f"{left} to {right}"}
    if left == "text":
        return {**record, "status": "unchanged" if before == after else "modified"}

    if left == "percent":
        if max(len(before), len(after)) > 320:
            return {**record, "status": "incomparable", "reason": "numeric range exceeded"}
        before, after = before[:-1], after[:-1]
        record["delta_unit"] = "percentage points"
    a, b = Decimal(str(before)), Decimal(str(after))
    with localcontext() as context:
        context.prec = max(28, len(a.as_tuple().digits), len(b.as_tuple().digits)) + 1
        delta = b - a
    record.update(
        status="unchanged" if a == b else "modified",
        delta=_finite(delta),
        percent_change=_finite(100 * delta / abs(a)) if a else None,
    )
    if not a:
        record["reason"] = "zero baseline"
    elif record["percent_change"] is None or record["delta"] is None:
        record["reason"] = "numeric range exceeded"
    return record


def inventory_status(before: object, after: object) -> str:
    """Classify an inventory change without treating a missing file as an absent entry."""
    if before is None:
        return "added"
    if after is None:
        return "removed"
    return "unchanged"


def counts(items: list[dict]) -> dict[str, int]:
    """Count all statuses, including coverage gaps."""
    return dict(sorted(Counter(item["status"] for item in items).items()))


def changed_definitions(old: dict, new: dict) -> list[str]:
    """Flag explicit differences when the published schema includes semantic fields."""
    return [k for k in ("unit", "population", "metric", "definition", "window") if old.get(k) != new.get(k)]


def metrics(baseline: dict, candidate: dict) -> Iterator[dict]:
    """Match by the exact published label within an organisation and dashboard tab."""
    for org, tab, label in sorted(baseline.keys() | candidate.keys()):
        key = org, tab, label
        a, b = baseline.get(key), candidate.get(key)
        row = {"org": org, "tab": tab, "label": label}
        if (a is not None and len(a) != 1) or (b is not None and len(b) != 1):
            yield {**row, "status": "incomparable", "reason": "duplicate label"}
            continue
        if not a or not b:
            tile = (a or b)[0]
            side = "baseline" if a else "candidate"
            yield {
                **row,
                "status": inventory_status(a, b),
                **({side: tile["value"]} if "value" in tile else {"reason": "missing value"}),
            }
            continue
        old, new = a[0], b[0]
        if any(old.get(k) != new.get(k) for k in ("note", "methodology")):
            row["context"] = "explanation changed"
        changes = changed_definitions(old, new)
        if changes:
            yield {**row, "status": "incomparable", "reason": "changed " + ", ".join(changes)}
        else:
            yield {**row, **difference(old.get("value", ABSENT), new.get("value", ABSENT))}
