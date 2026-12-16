"""Pipeline integration checks for all-time and period CSV contracts."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

import hiero_analytics.pipelines.pr_responsiveness as runner
from hiero_analytics.data_sources.models import ContributorActivityRecord
from hiero_analytics.domain.periods import ACTIVITY_PERIODS
from hiero_analytics.pipelines import PIPELINES_BY_NAME

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _record(activity_type, days, actor, *, number=1):
    return ContributorActivityRecord(
        repo="test-org/sdk",
        activity_type=activity_type,
        actor=actor,
        occurred_at=NOW - timedelta(days=days),
        target_type="pull_request",
        target_number=number,
        target_author="alice",
    )


def _patch(monkeypatch, stub_pipeline_context, records):
    _, data_dir = stub_pipeline_context(runner)
    monkeypatch.setattr(runner, "load_contributor_activity", lambda _client, _org: records)
    return data_dir


def _expected_files():
    bases = (runner.PR_RESPONSIVENESS_FILE, runner.PR_RESPONSIVENESS_BY_REPO_FILE)
    return {
        *bases,
        runner.PR_RESPONSIVENESS_MONTHLY_FILE,
        *(period.filename(Path(base).stem) for base in bases for period in ACTIVITY_PERIODS),
    }


def test_pipeline_registered_for_offline_default_run():
    """The default orchestrator and CLI discover the analysis without new fetches."""
    pipeline = PIPELINES_BY_NAME["pr_responsiveness"]
    assert pipeline.offline and pipeline.in_default_run
    assert pipeline.args == ("org",)
    assert not pipeline.requires


def test_pipeline_exports_each_window_with_sidecar(monkeypatch, stub_pipeline_context):
    """All-time and rolling tables share an exact end, with no duplicated period rows."""
    records = [
        _record("authored_pull_request", 40, "alice"),
        _record("reviewed_pull_request", 10, "bob"),
        _record("merged_pull_request", 7, "github-actions"),
        _record("authored_pull_request", 500, "alice", number=2),
        _record("merged_pull_request", 400, "bob", number=2),
    ]
    directory = _patch(monkeypatch, stub_pipeline_context, records)
    runner.main("test-org", now=NOW)

    assert {path.name for path in directory.glob("*.csv")} == _expected_files()
    for name in _expected_files():
        rows = pd.read_csv(directory / name)
        meta = json.loads((directory / f"{name}.meta.json").read_text())
        assert meta["record_count"] == len(rows)
        assert meta["generated_at"] and meta["git_sha"]
        assert set(rows["window_end"]) == {NOW.isoformat()}
        assert "period" not in rows.columns

    all_time = pd.read_csv(directory / runner.PR_RESPONSIVENESS_FILE)
    assert len(all_time) == 1 and all_time.iloc[0]["eligible_prs"] == 2
    for period in ACTIVITY_PERIODS:
        row = pd.read_csv(directory / period.filename(Path(runner.PR_RESPONSIVENESS_FILE).stem)).iloc[0]
        assert row["eligible_prs"] == row["reviewed_prs"] == 1
        assert row["median_hours_to_first_review"] == 30 * 24
        assert row["median_hours_to_merge"] == 33 * 24


def test_pipeline_empty_snapshot_writes_all_files(monkeypatch, stub_pipeline_context):
    """Empty inputs have zero counts, absent timings and schema-correct empty tables."""
    directory = _patch(monkeypatch, stub_pipeline_context, [])
    runner.main("test-org", now=NOW)
    assert {path.name for path in directory.glob("*.csv")} == _expected_files()
    for name in _expected_files():
        rows = pd.read_csv(directory / name)
        if name.startswith("pr_responsiveness_by_repo") or name == runner.PR_RESPONSIVENESS_MONTHLY_FILE:
            assert rows.empty
        else:
            assert len(rows) == 1
            assert rows.iloc[0]["eligible_prs"] == 0
            assert pd.isna(rows.iloc[0]["median_hours_to_merge"])
            assert pd.isna(rows.iloc[0]["reviewed_share"])
        meta = json.loads((directory / f"{name}.meta.json").read_text())
        assert meta["record_count"] == len(rows)
