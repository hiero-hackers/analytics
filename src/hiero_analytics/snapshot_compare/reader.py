"""Read only local, manifest-listed Data API v1 documents."""

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

TABLE_KEYS = {
    "profiles": ("contributor",),
    "repo": ("repo", "user"),
    "affiliations": ("login",),
    "committeraffiliations": ("login",),
}
CHART_KINDS = {"timeseries", "categories"}


class InputError(ValueError):
    """A snapshot root or inventory cannot be trusted for comparison."""


def _float(token):
    result = float(token)
    if not math.isfinite(result) or (not result and any(c in "123456789" for c in token.lower().split("e")[0])):
        raise ValueError("out-of-range JSON number")
    return result


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _read(path):
    if not path.is_file():
        raise ValueError("missing file")
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw, parse_constant=_float, parse_float=_float, object_pairs_hook=_object)
    if re.search(r"\\u[dD][89a-fA-F]", raw):
        # Reject unpaired surrogates before rendering to a UTF-8 stream.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _mapping(value):
    if not isinstance(value, dict):
        raise InputError("expected an object in manifest")
    return value


def _entries(values):
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise InputError("expected a list of objects in manifest")
    return values


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise InputError("missing or invalid manifest identifier")
    return value


def _local(directory, name):
    # Reject non-portable paths even when inspecting Windows input on Linux.
    if (
        not isinstance(name, str)
        or not name.endswith(".json")
        or any(c in name for c in ("\\", ":", "\0"))
        or any(p in {"", ".", ".."} for p in name.split("/"))
    ):
        raise InputError(f"unsafe JSON reference {name!r}")
    path = (directory / name).resolve()
    if not path.is_relative_to(directory):
        raise InputError(f"JSON reference leaves its directory {name!r}")
    return path


@dataclass(frozen=True)
class Reference:
    """An inventory entry, even if its document is unavailable."""

    path: Path
    identity: str
    kind: str | None = None
    error: str | None = None

    def load(self, org: str) -> dict:
        """Check the payload against its inventory entry."""
        if self.error:
            raise ValueError(self.error)
        try:
            doc = _read(self.path)
        except (ValueError, OSError, RecursionError) as exc:
            raise ValueError(f"missing or malformed document {self.path.name}") from exc
        if doc.get("id") != self.identity or doc.get("org", None if self.kind else org) != org:
            raise ValueError("document identity mismatch")
        if self.kind and doc.get("kind") != self.kind:
            raise ValueError("chart kind disagrees with manifest")
        version = doc.get("schema_version", None if self.kind else 1)
        if type(version) is not int or version != 1:
            raise ValueError("unsupported document schema")
        return doc


@dataclass
class Snapshot:
    """Small inventory and run metadata. Payloads are loaded on demand."""

    provenance: dict
    metrics: dict = field(default_factory=lambda: defaultdict(list))
    charts: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)
    skipped: set = field(default_factory=set)
    warnings: list = field(default_factory=list)

    def index_org(self, org: str, entry: dict, directory: Path) -> None:
        """Index an organisation and reject unsafe references before following them."""
        for tab, tiles in _mapping(entry.get("metrics", {})).items():
            for tile in _entries(tiles):
                self.metrics[org, _name(tab), _name(tile.get("label"))].append(tile)

        for section in _entries(entry.get("sections", [])):
            name = _name(section.get("id"))
            path = _local(directory, section.get("path"))
            if name not in TABLE_KEYS:
                self.skipped.add((org, "table", name))
                continue
            key = org, name
            if key in self.tables:
                raise InputError(f"duplicate table reference {key}")
            self.tables[key] = Reference(path, name)

        for section in _entries(entry.get("chart_sections", [])):
            for chart in _entries(section.get("charts")):
                for variant in _entries(chart.get("variants")):
                    ref = variant.get("interactive")
                    if ref is None:
                        self.skipped.add((org, "non-interactive chart", _name(section.get("id"))))
                        continue
                    path = _local(directory, _mapping(ref).get("path"))
                    kind = _name(ref.get("kind"))
                    # The v1 emitter uses <id>.json. Keep that identity even when the file is missing.
                    name = Path(ref["path"]).stem
                    key = org, name
                    current = Reference(path, name, kind)
                    if self.charts.setdefault(key, current) != current:
                        raise InputError(f"conflicting chart references {key}")

        for view in _entries(entry.get("views", [])):
            _local(directory, view.get("path"))
            self.skipped.add((org, "view", _name(view.get("id"))))
        for name, index in _mapping(entry.get("entities", {})).items():
            _local(directory, _mapping(index).get("path"))
            self.skipped.add((org, "entity index and details", name))

    def resolve_roles(self) -> None:
        """A sole committer variant is hoisted under the parent section ID in v1."""
        for (org, name), ref in list(self.tables.items()):
            if name != "affiliations" or (org, "committeraffiliations") in self.tables:
                continue
            try:
                doc = ref.load(org)
            except ValueError:
                # A missing parent cannot establish which role was published.
                self.tables[org, "committeraffiliations"] = Reference(
                    ref.path, name, error="unavailable role inventory"
                )
                continue
            if doc.get("source") == "committer_affiliations.csv":
                self.tables[org, "committeraffiliations"] = self.tables.pop((org, name))


def _sidecar(root, snapshot):
    path = _local(root, "SNAPSHOT.json")
    if not path.exists():
        snapshot.warnings.append("no SNAPSHOT.json")
        return
    try:
        data = _read(path)
        datasets = {}
        for item in _entries(data.get("datasets", [])):
            key = _name(item.get("name"))
            if key in datasets:
                raise ValueError("duplicate dataset")
            datasets[key] = {
                k: item.get(k) for k in ("sha256", "fetched_at", "fetched_through", "watermark_unreadable")
            }
        failures = data.get("failed_pipelines")
        if failures is not None and not isinstance(failures, list):
            raise ValueError("invalid failed_pipelines")
    except (ValueError, OSError, RecursionError):
        snapshot.warnings.append("unreadable SNAPSHOT.json")
        return

    fields = {key: data.get(key) for key in ("generated_at", "git_sha", "data_as_of", "run_id")}
    snapshot.provenance["snapshot"] = {
        **fields,
        "datasets": datasets if "datasets" in data else None,
        "failed_pipelines": sorted(failures, key=lambda v: json.dumps(v, sort_keys=True))
        if failures is not None
        else None,
    }
    if failures:
        snapshot.warnings.append("run records failed pipelines")
    for key in ("git_sha", "data_as_of"):
        if key in data and snapshot.provenance[key] is not None and snapshot.provenance[key] != data[key]:
            snapshot.warnings.append(f"manifest and SNAPSHOT.json disagree on {key}")


def read_snapshot(root: str | Path) -> Snapshot:
    """Resolve a data root and validate the version before any payload is opened."""
    try:
        directory = Path(root).resolve(strict=True)
        api = directory / "api"
        if api.is_symlink() or not api.is_dir():
            raise InputError("expected a local api directory")
        versions = [p for p in api.iterdir() if not p.is_symlink() and (p / "manifest.json").is_file()]
        if len(versions) != 1:
            raise InputError("expected exactly one api/<version>/manifest.json")
        version = versions[0]
        manifest = _read(_local(version, "manifest.json"))
        if manifest.get("version") != version.name or version.name != "v1":
            raise InputError("expected a matching v1 manifest and directory")
        provenance = _mapping(manifest.get("provenance", {}))
        snapshot = Snapshot(
            {
                "path": str(root),
                "version": version.name,
                "generated_at": manifest.get("generated_at"),
                "git_sha": provenance.get("git_sha"),
                "data_as_of": provenance.get("data_as_of"),
            }
        )
        for org, entry in _mapping(manifest.get("orgs")).items():
            snapshot.index_org(_name(org), _mapping(entry), version)
        _sidecar(directory, snapshot)
        return snapshot
    except (OSError, RuntimeError, ValueError) as exc:
        raise InputError(f"{root}: {exc}") from exc


def fingerprints(baseline: dict, candidate: dict) -> Iterator[dict]:
    """Compare recorded dataset hashes only where inventories are available."""
    old, new = [p.get("snapshot", {}).get("datasets") for p in (baseline, candidate)]
    for name in sorted(set(old or {}) | set(new or {})):
        if old is None or new is None:
            yield {"name": name, "status": "unverifiable"}
            continue
        if name not in old or name not in new:
            yield {"name": name, "status": "added" if name not in old else "removed"}
            continue
        a, b = old[name]["sha256"], new[name]["sha256"]
        if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-fA-F]{64}", x) for x in (a, b)):
            status = "unverifiable"
        else:
            status = "unchanged" if a.lower() == b.lower() else "modified"
        yield {"name": name, "status": status}
