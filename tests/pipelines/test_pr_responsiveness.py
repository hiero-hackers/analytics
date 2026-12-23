"""Pipeline integration checks for all-time and period CSV contracts."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

import hiero_analytics.pipelines.pr_responsiveness as runner
from hiero_analytics.analysis.contributor_activity_profile import (
    contributor_activity_to_dataframe,
    latest_activity_by_account,
    latest_activity_by_repo_account,
)
from hiero_analytics.config.paths import dataset_path
from hiero_analytics.data_sources import dataset_store
from hiero_analytics.data_sources.github_ingest import _common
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
        detail="APPROVED" if activity_type == "reviewed_pull_request" else None,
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
        _record("authored_pull_request", 7, "alice", number=3),
        _record("reviewed_pull_request", 3, "bob", number=3),
        _record("authored_pull_request", 2, "alice", number=4),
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
    assert len(all_time) == 1 and all_time.iloc[0]["eligible_prs"] == 4
    assert all_time.iloc[0]["reviewed_share"] == 50
    assert all_time.iloc[0]["timed_merged_prs"] == 2
    for period in ACTIVITY_PERIODS:
        row = pd.read_csv(directory / period.filename(Path(runner.PR_RESPONSIVENESS_FILE).stem)).iloc[0]
        if period.key == "365d":
            assert row["eligible_prs"] == 3
            assert row["reviewed_prs"] == 2
            assert row["median_hours_to_first_review"] == 17 * 24
            assert row["median_hours_to_merge"] == 33 * 24
        else:
            assert row["eligible_prs"] == 2
            assert row["reviewed_prs"] == row["unreviewed_prs"] == 1
            assert row["median_hours_to_first_review"] == 4 * 24
            assert pd.isna(row["median_hours_to_merge"])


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


@pytest.mark.parametrize("legacy_schema", [1, 2])
def test_legacy_snapshot_backfills_pr_lifecycle(monkeypatch, stub_pipeline_context, legacy_schema):
    """Exercise GraphQL normalization, schema migration, persistence and the actual CSV pipeline."""
    client, directory = stub_pipeline_context(runner)
    org = "test-org"
    path = dataset_path("contributor_activity", org)
    legacy = [
        _record("authored_pull_request", 5, "alice"),
        _record("merged_pull_request", 3, "carol", number=2),
    ]
    # Older schemas can contain a review of an unmerged bot PR but no creation event.
    legacy.append(
        ContributorActivityRecord(
            repo=f"{org}/sdk",
            activity_type="reviewed_pull_request",
            actor="bob",
            occurred_at=NOW - timedelta(days=4),
            target_type="pull_request",
            target_number=9,
            detail="APPROVED",
        )
    )
    dataset_store.save_dataset(path, legacy, NOW, schema_version=legacy_schema)

    # A recent legacy snapshot must not be silently reused, even offline.
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    with pytest.raises(dataset_store.OfflineDatasetMissingError):
        runner.main(org, now=NOW)
    client.graphql.assert_not_called()

    def node(number, author, merger):
        return {
            "number": number,
            "createdAt": (NOW - timedelta(days=5)).isoformat(),
            "updatedAt": (NOW - timedelta(days=3)).isoformat(),
            "mergedAt": (NOW - timedelta(days=3)).isoformat(),
            "author": {"login": author} if author else None,
            "mergedBy": {"login": merger} if merger else None,
            "reviews": {
                "nodes": [
                    {
                        "author": {"login": login},
                        "state": "APPROVED",
                        "submittedAt": (NOW - timedelta(days=days)).isoformat(),
                    }
                    for login, days in [("coderabbitai", 4.5), ("bob", 4)]
                ],
            },
        }

    nodes = [
        node(1, "alice", "github-actions"),
        node(2, "dependabot[bot]", "carol"),
        node(3, None, "carol"),
        node(4, "alice", None),
        node(5, "renovate", "github-actions"),
        node(6, "alice", "carol"),
        {**node(7, "alice", None), "mergedAt": None},
        {**node(8, "alice", None), "mergedAt": None, "reviews": {"nodes": []}},
        {**node(9, "dependabot[bot]", None), "mergedAt": None},
        {**node(10, None, None), "mergedAt": None},
    ]
    page_info = {"hasNextPage": False, "endCursor": None}
    client.graphql.side_effect = [
        {"data": {"repository": {"pullRequests": {"nodes": nodes, "pageInfo": page_info}}}},
        {"data": {"repository": {"issues": {"nodes": [], "pageInfo": page_info}}}},
    ]
    monkeypatch.setattr(
        _common,
        "fetch_org_repos_graphql",
        Mock(return_value=[SimpleNamespace(owner=org, name="sdk", full_name=f"{org}/sdk")]),
    )

    # Go through the shared live loader, not a stubbed list of activity records.
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "0")
    runner.main(org, now=NOW)
    assert client.graphql.call_count == 2
    payload = json.loads(path.read_text())
    assert payload["schema"] == 3
    records, _ = dataset_store.load_dataset(path, ContributorActivityRecord, schema_version=3)
    merges = {r.target_number: r for r in records if r.activity_type == "merged_pull_request"}
    assert len(merges) == 6
    assert merges[1].actor == "github-actions"
    assert merges[2].target_author == "dependabot[bot]"
    assert merges[3].target_author is None
    assert merges[4].actor is None
    creations = {r.target_number: r for r in records if r.activity_type == "authored_pull_request"}
    assert set(creations) == {1, 2, 4, 5, 6, 7, 8, 9}
    assert creations[9].actor == creations[9].target_author == "dependabot[bot]"
    reviews = [r for r in records if r.activity_type == "reviewed_pull_request"]
    assert {r.actor for r in reviews} == {"bob"}
    assert all(r.target_author is None for r in reviews if r.target_number in {2, 3, 5, 9, 10})

    # Existing people metrics must retain exactly their human-activity policy.
    frame = contributor_activity_to_dataframe(records)
    assert set(frame["contributor"]) == {"alice", "bob", "carol"}
    human_creations = frame.loc[frame["activity_type"] == "authored_pull_request"]
    assert set(human_creations["target_number"]) == {1, 4, 6, 7, 8}
    human_merges = frame.loc[frame["activity_type"] == "merged_pull_request"]
    assert set(human_merges["target_number"]) == {2, 3, 6}
    assert pd.isna(human_merges.loc[human_merges["target_number"] == 2, "target_author"].iloc[0])
    assert set(latest_activity_by_account(records)) == {"alice", "bob", "carol"}
    assert set(latest_activity_by_repo_account(records)) == {(f"{org}/sdk", name) for name in ("alice", "bob", "carol")}

    summary = pd.read_csv(directory / runner.PR_RESPONSIVENESS_FILE).iloc[0]
    assert summary["merged_prs"] == 4
    assert summary["observed_prs"] == 7
    assert summary["eligible_prs"] == 5
    assert summary["reviewed_prs"] == 4
    assert summary["unreviewed_prs"] == 1
    assert summary["reviewed_share"] == 80
    assert summary["timed_merged_prs"] == 3
    assert summary["incomplete_prs"] == 2
    assert summary["median_hours_to_first_review"] == 24
    assert summary["median_hours_to_merge"] == 48

    # A regenerated snapshot must support the identical analysis offline.
    expected = (directory / runner.PR_RESPONSIVENESS_FILE).read_bytes()
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    client.graphql.reset_mock()
    runner.main(org, now=NOW)
    client.graphql.assert_not_called()
    assert (directory / runner.PR_RESPONSIVENESS_FILE).read_bytes() == expected
