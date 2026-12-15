"""Exercise historical governance with real local Git commits and offline replay."""

import json
from datetime import UTC, datetime

import pytest

from hiero_analytics.data_sources import governance_config as governance


def test_git_history_and_offline(tmp_path, monkeypatch):
    """Read additions, changes and deletions from a local Git branch."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = governance._git
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.test")
    config = repo / "config.yaml"
    for day, role in [(1, "triage"), (2, "invalid"), (3, "maintain"), (4, None)]:
        date = f"2026-01-0{day}T12:00:00+00:00"
        monkeypatch.setenv("GIT_AUTHOR_DATE", date)
        monkeypatch.setenv("GIT_COMMITTER_DATE", date)
        if role is None:
            config.unlink()
        elif role == "invalid":
            config.write_text("teams: [invalid", encoding="utf-8")
        else:
            config.write_text(
                json.dumps(
                    {
                        "teams": [{"name": "domain", "members": ["alice"]}],
                        "repositories": [{"name": "repo", "teams": {"domain": role}}],
                    }
                ),
                encoding="utf-8",
            )
        git(repo, "add", "-A")
        git(repo, "commit", "-m", f"state {day}")
    source = "https://raw.githubusercontent.com/hiero-ledger/governance/main/config.yaml"
    payload = governance._read_history(str(repo), "main", "config.yaml", source)
    payload["history_schema"] = 2
    payload["aliases"] = {"repo": "repo"}
    path = tmp_path / "history.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(governance, "dataset_path", lambda *_: path)
    monkeypatch.setattr(governance, "governance_urls", lambda: {"hiero-ledger": source})
    monkeypatch.setattr(governance, "offline_mode_enabled", lambda: True)
    history = governance.fetch_governance_history("hiero-ledger")
    assert history.lookup(datetime(2026, 1, 1, tzinfo=UTC)) == {}
    assert history.lookup(datetime(2026, 1, 2, tzinfo=UTC))["repo"]["alice"] == "triage"
    assert history.lookup(datetime(2026, 1, 3, tzinfo=UTC))["repo"]["alice"] == "triage"
    assert history.lookup(datetime(2026, 1, 4, tzinfo=UTC))["repo"]["alice"] == "maintainer"
    assert history.lookup(datetime(2026, 1, 5, tzinfo=UTC)) == {}
    path.unlink()
    with pytest.raises(RuntimeError, match="refresh live"):
        governance.fetch_governance_history("hiero-ledger")


def test_resolve_history_aliases(monkeypatch):
    """Resolve each historical name once without crossing organization boundaries."""
    answers = {
        "hiero-ledger/old-repo": "hiero-ledger/new-repo",
        "hiero-ledger/older-repo": "hiero-ledger/new-repo",
        "hiero-ledger/deleted": None,
        "hiero-ledger/transferred": "other-org/transferred",
    }
    calls = []

    def resolve(_client, name):
        calls.append(name)
        return answers[name]

    monkeypatch.setattr(governance, "resolve_repository", resolve)
    config = {"repositories": [{"name": name.split("/")[-1]} for name in answers]}
    aliases = governance._resolve_history_aliases(object(), "hiero-ledger", {"a": config, "b": config})
    assert aliases == {
        "old-repo": "new-repo",
        "older-repo": "new-repo",
        "deleted": "deleted",
        "transferred": None,
    }
    assert sorted(calls) == sorted(answers)
