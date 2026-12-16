"""Exercise historical governance with real local Git commits and offline replay."""

import json
from datetime import UTC, datetime

import pandas as pd
import pytest

from hiero_analytics.analysis.maintainer_pipeline import build_maintainer_daily_pipeline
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


def test_malformed_members_preserve_daily_roles(tmp_path, monkeypatch):
    """Retain the last valid role through a malformed membership revision."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = governance._git
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.test")

    config = repo / "config.yaml"

    for day, members in [(1, ["alice"]), (2, "alice"), (3, ["alice"])]:
        date = f"2026-01-0{day}T12:00:00+00:00"
        monkeypatch.setenv("GIT_AUTHOR_DATE", date)
        monkeypatch.setenv("GIT_COMMITTER_DATE", date)

        config.write_text(
            json.dumps(
                {
                    "teams": [{"name": "domain", "members": members}],
                    "repositories": [{"name": "repo", "teams": {"domain": "maintain"}}],
                }
            ),
            encoding="utf-8",
        )
        git(repo, "add", "-A")
        git(repo, "commit", "-m", f"state {day}")

    source = "test"
    payload = governance._read_history(str(repo), "main", "config.yaml", source)
    payload["history_schema"] = 2
    payload["aliases"] = {"repo": "repo"}

    history = governance.GovernanceHistory(payload, source, "hiero-ledger")

    frame = pd.DataFrame(
        {
            "repo": ["repo"] * 3,
            "actor": ["alice"] * 3,
            "occurred_at": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"], utc=True),
            "year": [2026] * 3,
            "stage": ["maintainer"] * 3,
        }
    )

    result = build_maintainer_daily_pipeline(
        frame,
        role_lookup=history.lookup,
        now=datetime(2026, 1, 4, tzinfo=UTC),
    )

    assert result["day"].tolist() == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
    ]
    assert result["maintainer"].tolist() == [1, 1, 1]
    assert result["general_user"].tolist() == [0, 0, 0]
    assert len(history.states) == 1
    assert len(history.configs) == 1


@pytest.mark.parametrize(
    "config",
    [
        {"teams": ["domain"], "repositories": []},
        {"teams": [{"name": 123}], "repositories": []},
        {"teams": [{"name": "domain", "members": "alice"}], "repositories": []},
        {"teams": [{"name": "domain", "members": [123]}], "repositories": []},
        {"teams": [{"name": "domain", "maintainers": "alice"}], "repositories": []},
        {"teams": [{"name": "domain", "maintainers": [None]}], "repositories": []},
        {"teams": [], "repositories": ["repo"]},
        {"teams": [], "repositories": [{"name": 123}]},
        {"teams": [], "repositories": [{"name": "repo", "teams": ["domain"]}]},
        {"teams": [], "repositories": [{"name": "repo", "teams": {123: "maintain"}}]},
        {"teams": [], "repositories": [{"name": "repo", "teams": {"domain": None}}]},
        {"teams": [], "repositories": [{"name": "repo", "teams": {"domain": ["maintain"]}}]},
    ],
)
def test_reject_malformed_nested_history_config(config):
    """Reject malformed fields instead of silently losing governance roles."""
    with pytest.raises(ValueError, match="Historical"):
        governance._validate_history_config(config)


@pytest.mark.parametrize(
    "config",
    [
        {"teams": [], "repositories": []},
        {
            "teams": [{"name": "domain"}],
            "repositories": [{"name": "repo"}],
        },
        {
            "teams": [{"name": "domain", "members": [], "maintainers": []}],
            "repositories": [{"name": "repo", "teams": {}}],
        },
        {
            "teams": [{"name": "domain", "members": ["alice"]}],
            "repositories": [{"name": "repo", "teams": {"domain": "maintain"}}],
        },
    ],
)
def test_accept_valid_nested_history_config(config):
    """Preserve support for optional and empty governance fields."""
    governance._validate_history_config(config)


@pytest.mark.parametrize("field", ["members", "maintainers"])
def test_accept_null_historical_membership(field):
    """Historical YAML null membership represents an empty membership list."""
    config = {
        "teams": [
            {"name": "empty-team", field: None},
            {"name": "domain", "members": ["alice"]},
        ],
        "repositories": [
            {
                "name": "repo",
                "teams": {
                    "empty-team": "maintain",
                    "domain": "maintain",
                },
            },
        ],
    }

    governance._validate_history_config(config)

    roles = governance.build_repo_role_lookup(config, org="hiero-ledger")
    assert roles == {"repo": {"alice": "maintainer"}}


def test_malformed_permission_preserves_daily_roles(tmp_path, monkeypatch, caplog):
    """Retain the last valid role through a unrecognized permission revision."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = governance._git
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.test")

    config = repo / "config.yaml"

    for day, permission in [(1, "maintain"), (2, "maintian"), (3, "maintain")]:
        date = f"2026-01-0{day}T12:00:00+00:00"
        monkeypatch.setenv("GIT_AUTHOR_DATE", date)
        monkeypatch.setenv("GIT_COMMITTER_DATE", date)

        config.write_text(
            json.dumps(
                {
                    "teams": [{"name": "domain", "members": ["alice"]}],
                    "repositories": [{"name": "repo", "teams": {"domain": permission}}],
                }
            ),
            encoding="utf-8",
        )
        git(repo, "add", "-A")
        git(repo, "commit", "-m", f"state {day}")

    source = "test"
    payload = governance._read_history(str(repo), "main", "config.yaml", source)
    payload["history_schema"] = 2
    payload["aliases"] = {"repo": "repo"}

    history = governance.GovernanceHistory(payload, source, "hiero-ledger")

    frame = pd.DataFrame(
        {
            "repo": ["repo"] * 3,
            "actor": ["alice"] * 3,
            "occurred_at": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"], utc=True),
            "year": [2026] * 3,
            "stage": ["maintainer"] * 3,
        }
    )

    result = build_maintainer_daily_pipeline(
        frame,
        role_lookup=history.lookup,
        now=datetime(2026, 1, 4, tzinfo=UTC),
    )

    assert result["day"].tolist() == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
    ]
    assert result["maintainer"].tolist() == [1, 1, 1]
    assert result["general_user"].tolist() == [0, 0, 0]
    assert len(history.states) == 1
    assert len(history.configs) == 1
    assert "Skipping invalid historical governance config" in caplog.text
    assert "maintian" in caplog.text


@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        ("read", None),
        ("triage", "triage"),
        ("write", "committer"),
        ("maintain", "maintainer"),
        ("admin", "maintainer"),
        ("READ", None),
        ("MAINTAIN", "maintainer"),
    ],
)
def test_accept_recognized_historical_permissions(permission, expected):
    """Accept recognized permissions, including read."""
    config = {
        "teams": [{"name": "domain", "members": ["alice"]}],
        "repositories": [{"name": "repo", "teams": {"domain": permission}}],
    }

    governance._validate_history_config(config)
    roles = governance.build_repo_role_lookup(config, org="hiero-ledger")
    assert roles["repo"].get("alice") == expected


@pytest.mark.parametrize(
    "permission",
    ["maintian", "unknown", "", "maintainer", "committer"],
)
def test_reject_unrecognized_historical_permissions(permission):
    """Reject unrecognized permission strings."""
    config = {
        "teams": [{"name": "domain", "members": ["alice"]}],
        "repositories": [{"name": "repo", "teams": {"domain": permission}}],
    }

    with pytest.raises(ValueError, match="unrecognized permission"):
        governance._validate_history_config(config)
