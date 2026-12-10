"""Tests for the repo-growth pipeline entry point."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

import hiero_analytics.pipelines.repo_growth as repo_growth


def _patch_context(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the pipeline at a fake client and a temporary output directory."""
    monkeypatch.setattr(repo_growth, "org_context", lambda *_args, **_kwargs: (MagicMock(), tmp_path))


def test_fetch_failure_propagates_so_run_all_can_record_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A failed fetch must raise, not be swallowed, or run_all reports a false success."""
    _patch_context(monkeypatch, tmp_path)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("GitHub is down")

    monkeypatch.setattr(repo_growth, "fetch_org_repos_graphql", boom)

    with pytest.raises(RuntimeError, match="GitHub is down"):
        repo_growth.main("some-org")

    assert not (tmp_path / "repo_growth_timeline.csv").exists()


def test_no_repo_records_writes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An org with no repos is a normal empty result: no error and no file."""
    _patch_context(monkeypatch, tmp_path)
    monkeypatch.setattr(repo_growth, "fetch_org_repos_graphql", lambda *_args, **_kwargs: [])

    repo_growth.main("some-org")

    assert not (tmp_path / "repo_growth_timeline.csv").exists()
