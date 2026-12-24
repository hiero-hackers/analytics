"""Helpers for mapping governance config teams to repo-scoped contributor roles."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests
import yaml

from hiero_analytics.config.github import HTTP_TIMEOUT_SECONDS
from hiero_analytics.config.orgs import blanket_teams, governance_urls, primary_org
from hiero_analytics.config.paths import DATASETS_DIR, ORG, dataset_path
from hiero_analytics.data_sources.dataset_store import offline_mode_enabled
from hiero_analytics.data_sources.github_client import GitHubClient
from hiero_analytics.data_sources.github_ingest._common import resolve_repository
from hiero_analytics.domain.bots import is_bot_login
from hiero_analytics.domain.roles import ROLE_PRIORITY, permission_to_role

logger = logging.getLogger(__name__)

# Per-org governance config sources come from the org registry at call time
# (``config.orgs.governance_urls``): an org is governed because its profile says
# so. An org with no source fetches an empty config rather than inheriting
# another org's.

# Org-wide "blanket" teams live on each org's profile (config.orgs): assigned to
# (nearly) every repo, so counting them as a repo's role-holders would stamp the
# same handful of people onto all repos and drown out domain-specific
# maintainership. Excluded from domain repos, but used as a maintainer fallback
# for org/meta repos that have no domain maintainer team.


def _normalize_username(user: str) -> str:
    """Normalize GitHub logins for case-insensitive matching."""
    return user.strip().lower()


def _resolve_roles(
    assignments: dict[str, Any],
    team_members: dict[str, set[str]],
    *,
    skip: frozenset[str] = frozenset(),
    only: frozenset[str] | None = None,
) -> dict[str, str]:
    """Resolve ``user -> highest role`` for one repo's team assignments.

    Skips automation teams, bot logins, teams in ``skip``, and (when ``only`` is
    given) any team not in it.
    """
    roles: dict[str, str] = {}
    for team_name, permission in assignments.items():
        if not isinstance(team_name, str) or "automation" in team_name.lower():
            continue
        if only is not None and team_name not in only:
            continue
        if team_name in skip:
            continue
        role = permission_to_role(permission)
        if role is None:
            continue
        for user in team_members.get(team_name, set()):
            if is_bot_login(user):
                continue
            current = roles.get(user)
            if current is None or ROLE_PRIORITY[role] > ROLE_PRIORITY[current]:
                roles[user] = role
    return roles


def _validate_governance_config(data: Any) -> dict[str, Any]:
    """Return a parsed governance mapping or reject an invalid payload."""
    if not isinstance(data, dict):
        raise ValueError("Governance config did not parse into a mapping")
    return data


def fetch_governance_config(
    org: str = ORG,
    *,
    url: str | None = None,
    snapshot_path: Path | None = None,
) -> dict[str, Any]:
    """Fetch ``org``'s governance config live, or load its validated snapshot offline.

    The source resolves from the org registry's ``governance_urls()`` (or the explicit ``url``);
    an org with no configured source is ungoverned and gets an empty config.
    Snapshots are org-scoped so two governed orgs can never collide.
    """
    source = url or governance_urls().get(org)
    if source is None and snapshot_path is None:
        logger.info("No governance config source for org %s; treating it as ungoverned", org)
        return {}

    path = snapshot_path or dataset_path("governance_config", org)
    if offline_mode_enabled():
        if snapshot_path is None and not path.exists():
            # Transitional fallback: snapshots written before org-scoping used one
            # un-scoped filename. Remove once refreshed CI caches carry the
            # org-scoped name. Never applied to an explicitly given path.
            legacy = DATASETS_DIR / "governance_config.json"
            if legacy.exists():
                path = legacy
        if not path.exists():
            raise RuntimeError(f"Offline mode requires a governance config snapshot at {path}")
        try:
            return _validate_governance_config(json.loads(path.read_text(encoding="utf-8")))
        # ValueError covers both a JSON parse failure and a decoded-but-invalid
        # payload (_validate_governance_config), so the offline branch always fails
        # with a clear RuntimeError rather than leaking a raw ValueError.
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Offline governance config snapshot is invalid: {path}") from exc

    response = requests.get(source, timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    data = _validate_governance_config(yaml.safe_load(response.text))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    return data


def build_team_membership(config: dict[str, Any]) -> dict[str, set[str]]:
    """Map each governance team to its member logins (maintainers + members)."""
    membership: dict[str, set[str]] = {}
    for team in config.get("teams", []):
        if not isinstance(team, dict):
            continue
        name = team.get("name")
        if not isinstance(name, str):
            continue
        members: set[str] = set()
        for field in ("maintainers", "members"):
            values = team.get(field, [])
            if isinstance(values, list):
                members.update(_normalize_username(user) for user in values if isinstance(user, str) and user)
        membership[name] = members
    return membership


def build_repo_role_lookup(config: dict[str, Any], *, org: str | None = None) -> dict[str, dict[str, str]]:
    """Build repo -> user -> highest governance role from explicit per-repo teams.

    Applies each repo's listed team→permission grants directly (GitHub's real model),
    taking the highest role per user — so a team granted to several repos is counted on
    all of them. ``org``'s *blanket* teams (its profile's ``blanket_teams``; the
    primary org's when ``org`` is omitted) and bot/automation teams
    are excluded from domain repos, so they don't stamp the same people onto every repo.
    As a fallback, blanket *maintain* teams are credited on repos that have no domain
    maintainer team (e.g. ``governance``, ``.github``), so org-governed repos aren't
    shown as unmaintained.
    """
    team_members = build_team_membership(config)
    blanket = blanket_teams(org or primary_org())

    repo_roles: dict[str, dict[str, str]] = {}
    for repo in config.get("repositories", []):
        if not isinstance(repo, dict):
            continue
        repo_name = repo.get("name")
        assignments = repo.get("teams", {})
        if not isinstance(repo_name, str) or not isinstance(assignments, dict):
            continue

        roles = _resolve_roles(assignments, team_members, skip=blanket)
        # Org/meta repos have no domain maintainer team — credit the blanket maintain
        # teams there so they're not misreported as having zero maintainers.
        if not any(role == "maintainer" for role in roles.values()):
            for user, role in _resolve_roles(assignments, team_members, only=blanket).items():
                if role != "maintainer":
                    continue  # credit blanket *maintainers* only — not triage/write holders
                current = roles.get(user)
                if current is None or ROLE_PRIORITY[role] > ROLE_PRIORITY[current]:
                    roles[user] = role

        repo_roles[repo_name] = roles

    return repo_roles


class GovernanceHistory:
    """Validated branch states, indexed by effective UTC time."""

    def __init__(self, payload: dict[str, Any], source: str, org: str):
        """Initialize and validate the timeline."""
        self.org = org
        if payload["history_schema"] != 2 or payload["source"] != source:
            raise ValueError("History schema or source mismatch")
        self.states = payload["states"]
        self.configs = payload["configs"]
        self.aliases = payload["aliases"]
        if not isinstance(self.aliases, dict) or any(
            not isinstance(name, str) or (target is not None and not isinstance(target, str))
            for name, target in self.aliases.items()
        ):
            raise ValueError("Invalid repository aliases")
        if not re.fullmatch(r"[0-9a-f]{40}", payload["head"]):
            raise ValueError("Invalid history head")
        self.times = [datetime.fromisoformat(state["effective"]) for state in self.states]
        if any(t.utcoffset() != UTC.utcoffset(t) for t in self.times) or self.times != sorted(self.times):
            raise ValueError("Invalid history timestamps")
        for config in self.configs.values():
            _validate_history_config(config)
        for state in self.states:
            if not re.fullmatch(r"[0-9a-f]{40}", state["commit"]):
                raise ValueError("Invalid commit")
            if state["blob"] is not None and state["blob"] not in self.configs:
                raise ValueError("Missing historical blob")
        self.lookups: dict[str, dict[str, dict[str, str]]] = {}

    def lookup(self, cutoff: datetime, inclusive: bool = False) -> dict[str, dict[str, str]]:
        """Resolve roles at a UTC cutoff."""
        index = (bisect_right if inclusive else bisect_left)(self.times, cutoff) - 1
        if index < 0 or (blob := self.states[index]["blob"]) is None:
            return {}
        if blob not in self.lookups:
            roles = build_repo_role_lookup(self.configs[blob], org=self.org)
            canonical: dict[str, dict[str, str]] = {}
            for name, members in roles.items():
                target = self.aliases.get(name, name)
                if target is None:
                    continue
                destination = canonical.setdefault(target, {})
                for user, role in members.items():
                    current = destination.get(user)
                    if current is None or ROLE_PRIORITY[role] > ROLE_PRIORITY[current]:
                        destination[user] = role
            self.lookups[blob] = canonical
        return self.lookups[blob]


def _validate_history_config(config: Any) -> None:
    """Validate the historical fields consumed by role attribution."""
    _validate_governance_config(config)
    if not all(isinstance(config.get(key), list) for key in ("teams", "repositories")):
        raise ValueError("Historical config requires teams and repositories lists")

    for team in config["teams"]:
        if not isinstance(team, dict) or not isinstance(team.get("name"), str):
            raise ValueError("Historical team requires a string name")

        for field in ("maintainers", "members"):
            values = team.get(field, [])
            # Historical configs may represent empty membership as YAML null.
            if values is None:
                continue
            if not isinstance(values, list) or any(not isinstance(user, str) for user in values):
                raise ValueError(f"Historical team {team['name']!r} requires a list of strings for {field}")

    for repo in config["repositories"]:
        if not isinstance(repo, dict) or not isinstance(repo.get("name"), str):
            raise ValueError("Historical repository requires a string name")

        assignments = repo.get("teams", {})
        if not isinstance(assignments, dict) or any(
            not isinstance(team, str) or not isinstance(permission, str) for team, permission in assignments.items()
        ):
            raise ValueError(f"Historical repository {repo['name']!r} requires string team permissions")

        for team, permission in assignments.items():
            if permission.lower() != "read" and permission_to_role(permission) is None:
                raise ValueError(
                    f"Historical repository {repo['name']!r} has unrecognized "
                    f"permission {permission!r} for team {team!r}"
                )


def _git(directory: Path, *args: str) -> str:
    # Arguments are fixed Git operations and validated source components; no shell.
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(directory), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).stdout.strip()


def _read_history(remote: str, branch: str, path: str, source: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as directory:
        repo = Path(directory)
        _git(repo, "init", "--bare")
        _git(repo, "fetch", "--no-tags", remote, f"refs/heads/{branch}")
        head = _git(repo, "rev-parse", "FETCH_HEAD")
        commits = _git(repo, "log", "--first-parent", "--reverse", "--format=%H %ct", head)
        states = []
        configs: dict[str, Any] = {}
        previous = None
        effective = datetime.min.replace(tzinfo=UTC)
        for line in commits.splitlines():
            commit, timestamp = line.split()
            effective = max(effective, datetime.fromtimestamp(int(timestamp), UTC))
            tree = _git(repo, "ls-tree", commit, "--", path)
            blob = tree.split()[2] if tree else None
            if blob == previous:
                continue
            if blob is not None and blob not in configs:
                try:
                    config = yaml.safe_load(_git(repo, "cat-file", "blob", blob))
                    _validate_history_config(config)
                except (yaml.YAMLError, ValueError) as exc:
                    logger.warning(
                        "Skipping invalid historical governance config at commit %s (source: %s): %s",
                        commit,
                        source,
                        exc,
                    )
                    continue
                configs[blob] = config
            states.append({"effective": effective.isoformat(), "commit": commit, "blob": blob})
            previous = blob
        return {"history_schema": 1, "source": source, "head": head, "states": states, "configs": configs}


def _resolve_history_aliases(client: GitHubClient, org: str, configs: dict[str, Any]) -> dict[str, str | None]:
    """Resolve distinct historical names using GitHub repository redirects."""
    names = {
        repo["name"]
        for config in configs.values()
        for repo in config.get("repositories", [])
        if isinstance(repo, dict) and isinstance(repo.get("name"), str)
    }
    aliases: dict[str, str | None] = {}
    for name in sorted(names):
        resolved = resolve_repository(client, f"{org}/{name}")
        if resolved is None:
            logger.warning("Historical repository could not be resolved: %s/%s", org, name)
            aliases[name] = name
            continue
        owner, separator, target = resolved.partition("/")
        if separator and owner.lower() == org.lower():
            aliases[name] = target
        else:
            aliases[name] = None
    return aliases


def fetch_governance_history(org: str = ORG, *, client: GitHubClient | None = None) -> GovernanceHistory | None:
    """Refresh historical branch states or replay an org-scoped offline artifact."""
    source = governance_urls().get(org)
    if not source:
        return None
    match = re.fullmatch(r"https://raw\.githubusercontent\.com/([\w.-]+)/([\w.-]+)/([\w.-]+)/([\w./-]+)", source)
    if not match:
        logger.warning("No Git history available for governance source %s", source)
        return None
    owner, repository, branch, tracked_path = match.groups()
    if any(part in {"", ".", ".."} for part in tracked_path.split("/")):
        return None
    path = dataset_path("governance_config_history", org)
    if offline_mode_enabled():
        try:
            return GovernanceHistory(json.loads(path.read_text(encoding="utf-8")), source, org)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise RuntimeError(f"Invalid or missing governance history at {path}; refresh live") from exc
    payload = _read_history(f"https://github.com/{owner}/{repository}.git", branch, tracked_path, source)
    if client is None:
        raise ValueError("Live governance history requires a GitHub client")
    payload["aliases"] = _resolve_history_aliases(client, org, payload["configs"])
    payload["history_schema"] = 2
    history = GovernanceHistory(payload, source, org)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(payload, handle)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return history
