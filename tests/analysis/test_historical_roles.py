"""Historical calendar role attribution regression tests."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from hiero_analytics.analysis.maintainer_pipeline import (
    build_maintainer_daily_pipeline,
    build_maintainer_monthly_pipeline,
    build_maintainer_weekly_pipeline,
    build_maintainer_yearly_pipeline,
)
from hiero_analytics.data_sources.governance_config import GovernanceHistory


@pytest.mark.parametrize("org", ["hiero-ledger", "LFDT-CLPR"])
def test_period_close_and_current_roles(org):
    """Use period close roles without changing the event frame."""
    config = {
        "teams": [{"name": "domain", "members": ["alice"]}],
        "repositories": [{"name": "repo", "teams": {"domain": "maintain"}}],
    }
    history = GovernanceHistory(
        {
            "history_schema": 2,
            "aliases": {"repo": "repo"},
            "source": "test",
            "head": "a" * 40,
            "states": [{"effective": "2026-01-02T00:00:00+00:00", "commit": "a" * 40, "blob": "b"}],
            "configs": {"b": config},
        },
        "test",
        org,
    )
    frame = pd.DataFrame(
        {
            "repo": ["repo"],
            "actor": ["Alice"],
            "occurred_at": pd.to_datetime(["2026-01-01"], utc=True),
            "year": [2026],
            "stage": ["maintainer"],
        }
    )
    now = datetime(2026, 1, 3, tzinfo=UTC)
    daily = build_maintainer_daily_pipeline(frame, role_lookup=history.lookup, now=now)
    assert daily.iloc[0]["general_user"] == 1
    for builder in (
        build_maintainer_weekly_pipeline,
        build_maintainer_monthly_pipeline,
        build_maintainer_yearly_pipeline,
    ):
        assert builder(frame, role_lookup=history.lookup, now=now).iloc[0]["maintainer"] == 1
    assert frame.iloc[0]["stage"] == "maintainer"
    boundary = datetime(2026, 1, 2, tzinfo=UTC)
    assert history.lookup(boundary) == {}
    assert history.lookup(boundary, True)["repo"]["alice"] == "maintainer"


@pytest.mark.parametrize(
    "builder",
    [
        build_maintainer_daily_pipeline,
        build_maintainer_weekly_pipeline,
        build_maintainer_monthly_pipeline,
        build_maintainer_yearly_pipeline,
    ],
)
def test_historical_roles_survive_repository_rename(builder):
    """Current repository names must match historical governance grants."""
    config = {
        "teams": [{"name": "domain", "members": ["alice"]}],
        "repositories": [{"name": "old-repo", "teams": {"domain": "maintain"}}],
    }
    history = GovernanceHistory(
        {
            "history_schema": 2,
            "source": "test",
            "head": "a" * 40,
            "aliases": {"old-repo": "new-repo"},
            "states": [
                {
                    "effective": "2025-01-01T00:00:00+00:00",
                    "commit": "a" * 40,
                    "blob": "b",
                }
            ],
            "configs": {"b": config},
        },
        "test",
        "hiero-ledger",
    )
    frame = pd.DataFrame(
        {
            "repo": ["new-repo"],
            "actor": ["Alice"],
            "occurred_at": pd.to_datetime(["2025-01-02"], utc=True),
            "year": [2025],
            "stage": ["general_user"],
        }
    )
    result = builder(
        frame,
        role_lookup=history.lookup,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert result.iloc[0]["maintainer"] == 1
    assert result.iloc[0]["general_user"] == 0
    assert frame.iloc[0]["stage"] == "general_user"
