"""Build per-repository role-coverage tables: governance roles vs. real activity.

For each repo with governance-assigned roles, writes who holds triage / committer
/ maintainer permissions and their activity. The dashboard's combined
``role_coverage_all`` base and its summaries count all recorded history; their
period variants scope ``*_recent`` counts and active/quiet status to that period.
Days-since-active always reflects the latest recorded activity in the repo.
Legacy per-repo coverage, promotion candidates and role networks keep the fixed
``ROLE_ACTIVE_DAYS`` recency window independently of the dashboard period tabs.
Because roles are granted per repo, the only org-wide quiet list is
``role_coverage_globally_quiet``: holders with no activity in *any* repo within
the shared activity periods (the base file lists holders never active at all).
Also emits team-activity and TSC tables.

This complements the role-agnostic contributor-activity tables; here we use the
role names deliberately, to show each permission-holder's recent activity in the
context of the role they hold.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pandas as pd

from hiero_analytics.analysis.comembership import build_comembership_network, role_membership
from hiero_analytics.analysis.contributor_activity_profile import (
    build_account_activity_by_repo,
    build_contributor_profiles,
    build_contributor_profiles_by_repo,
    latest_activity_by_account,
    latest_activity_by_repo_account,
)
from hiero_analytics.analysis.network_layout import network_tables
from hiero_analytics.analysis.repo_summaries import (
    build_repo_activity_overview,
    build_review_load_share,
    find_understaffed_repos,
)
from hiero_analytics.analysis.role_coverage import (
    annotate_repo_roles,
    build_repo_role_coverage,
    find_globally_quiet_role_holders,
    find_unbadged_role_work,
)
from hiero_analytics.analysis.team_activity import (
    build_team_activity_by_repo,
    build_team_activity_summary,
)
from hiero_analytics.config.analysis import (
    LOAD_SHARE_MIN_ACTIONS,
    ROLE_ACTIVE_DAYS,
    ROLE_NETWORK_MIN_SHARED,
    UNDERSTAFFED_MAX_ACTIVE_MAINTAINERS,
)
from hiero_analytics.config.paths import ORG, ensure_repo_dirs
from hiero_analytics.data_sources.governance_config import (
    build_repo_role_lookup,
    build_team_membership,
    fetch_governance_config,
)
from hiero_analytics.domain.periods import ACTIVITY_PERIODS, Period
from hiero_analytics.domain.repos import bare_repo
from hiero_analytics.export.save import save_dataframe
from hiero_analytics.pipelines._shared import load_contributor_activity, load_issue_label_events, org_context

logger = logging.getLogger(__name__)
# Thresholds live in config.analysis (ROLE_ACTIVE_DAYS, the network link
# cutoffs, etc.) so they're discoverable and tunable in one place.


def _build_profile_sets(records, label_events, now):
    """All-time + windowed per-repo profiles and the all-time recency maps.

    Returns ``(all_time_by_repo, all_time_org_profiles, recent_by_repo,
    repo_last_seen, global_last_seen)``. Counts are all-time except ``recent_by_repo``
    (the last ``ROLE_ACTIVE_DAYS`` days, for legacy per-repo coverage and networks).
    """
    all_time_by_repo = build_contributor_profiles_by_repo(records, label_events)
    all_time_org_profiles = build_contributor_profiles(records, label_events)
    cutoff = now - timedelta(days=ROLE_ACTIVE_DAYS)
    w_records = [r for r in records if r.occurred_at and r.occurred_at >= cutoff]
    w_labels = [e for e in label_events if e.occurred_at and e.occurred_at >= cutoff]
    recent_by_repo = build_contributor_profiles_by_repo(w_records, w_labels)
    repo_last_seen = latest_activity_by_repo_account(records, label_events)
    global_last_seen = latest_activity_by_account(records, label_events)
    return all_time_by_repo, all_time_org_profiles, recent_by_repo, repo_last_seen, global_last_seen


def _build_role_coverage(
    roles_by_repo,
    all_time_by_repo,
    recent_by_repo,
    last_seen_by_repo,
    *,
    now,
    active_within_days: int | None = ROLE_ACTIVE_DAYS,
    write_repo_files: bool = True,
    org: str = ORG,
):
    """Build combined coverage, optionally writing legacy per-repo tables.

    ``recent_by_repo`` supplies the selected window's ``*_recent`` counts;
    ``active_within_days`` scopes status. Use all-time profiles and ``None`` for
    the dashboard base. Last-active dates always use the full history. Every repo
    with role-holders is covered, even quiet ones.
    """
    # Cover every governance repo that has role-holders — including quiet ones with
    # no recorded activity (often the highest-risk repos) — not just repos seen in
    # the activity data.
    role_repo_fulls = {f"{org}/{bare}" for bare in roles_by_repo}
    all_repo_names = set(last_seen_by_repo) | set(all_time_by_repo) | role_repo_fulls
    coverage_all = []
    for repo_full in sorted(all_repo_names):
        holders = roles_by_repo.get(bare_repo(repo_full))
        if not holders:
            continue
        profiles = all_time_by_repo.get(repo_full, pd.DataFrame())
        recent = recent_by_repo.get(repo_full, pd.DataFrame())
        seen = last_seen_by_repo.get(repo_full, {})

        coverage = build_repo_role_coverage(
            holders, profiles, seen, now=now, active_within_days=active_within_days, recent_profiles=recent
        )
        if write_repo_files:
            candidates = find_unbadged_role_work(profiles, holders, now=now, active_within_days=ROLE_ACTIVE_DAYS)
            repo_data_dir = ensure_repo_dirs(repo_full)
            save_dataframe(coverage, repo_data_dir / "role_coverage.csv")
            save_dataframe(candidates, repo_data_dir / "role_promotion_candidates.csv")

        if not coverage.empty:
            labelled = coverage.copy()
            labelled.insert(0, "repo", repo_full)
            coverage_all.append(labelled)

    return pd.concat(coverage_all, ignore_index=True) if coverage_all else pd.DataFrame()


def _write_repo_summaries(combined, org_data_dir, period: Period | None = None):
    """Per-repo activity overview, maintainer-coverage, and review-load-share tables."""

    def output_path(stem):
        filename = f"{stem}.csv" if period is None else period.filename(stem)
        return org_data_dir / filename

    overview = build_repo_activity_overview(combined)
    save_dataframe(overview, output_path("repo_activity_overview"))
    logger.info("Repo activity overview: %d repositories with role-holders", len(overview))

    understaffed = find_understaffed_repos(combined, max_active_maintainers=UNDERSTAFFED_MAX_ACTIVE_MAINTAINERS)
    save_dataframe(understaffed, output_path("maintainer_coverage_risk"))
    logger.info("Repos with <=1 active maintainer: %d", len(understaffed))

    load_share = build_review_load_share(combined, min_actions=LOAD_SHARE_MIN_ACTIONS)
    load_cols = ["repo", "mergers", "load_recent", "top_carrier", "top_role", "top_pct", "top2_pct"]
    if load_share.empty:
        load_table = pd.DataFrame(columns=load_cols)
    else:
        load_table = load_share.assign(
            top_pct=(load_share["top_share"] * 100).round().astype(int),
            top2_pct=(load_share["top2_share"] * 100).round().astype(int),
        )[load_cols]
    save_dataframe(load_table, output_path("review_load_share"))
    logger.info("Review load share: %d repos (>=%d review+merge in window)", len(load_share), LOAD_SHARE_MIN_ACTIONS)


def _write_role_networks(combined, org_data_dir):
    """Co-membership networks per governance role (maintainer, committer, triage).

    The Governance tab shows how each permission tier connects the repos; the
    all-contributors network (governance-independent, produced by the
    contributor_activity pipeline for every org) stays the Contributors tab's
    widest view. A role no repo grants writes no tables.
    """
    groups = [
        ("maintainer", "maintainers", role_membership(combined, "maintainer"), ROLE_NETWORK_MIN_SHARED["maintainer"]),
        ("committer", "committers", role_membership(combined, "committer"), ROLE_NETWORK_MIN_SHARED["committer"]),
        ("triage", "triage holders", role_membership(combined, "triage"), ROLE_NETWORK_MIN_SHARED["triage"]),
    ]
    for key, label, membership, min_shared in groups:
        nodes, edges = build_comembership_network(membership, min_shared=min_shared)
        if nodes.empty:
            continue
        # The interactive network reads these: nodes with laid-out x/y, and the weighted edges.
        node_table, edge_table = network_tables(nodes, edges)
        save_dataframe(node_table, org_data_dir / f"{key}_network_nodes.csv")
        save_dataframe(edge_table, org_data_dir / f"{key}_network_edges.csv")
        logger.info("%s network: %d repos, %d links (shared>=%d)", label, len(nodes), len(edges), min_shared)


def _write_team_tables(
    team_members, role_lookup, all_time_by_repo, all_time_org_profiles, global_last_seen, org_data_dir, *, now
):
    """Gone-dark holders, team-activity tables, and the TSC-by-repo spotlight table.

    Maintainer-by-repo activity isn't duplicated here — the "repo" dashboard table
    (``role_coverage_all.csv``) already has repo+user+role+activity at the same
    per-person granularity, filterable to any maintainer.
    """
    # The quiet table follows the shared periods: the base ("All time") lists
    # holders with no recorded activity at all; each variant lists those with
    # none inside that window. The fixed-threshold "quiet 180d+" KPI tile is
    # derived from the 1-month variant in export/macro_metrics (quiet for a
    # month is a superset of quiet for 180 days).
    never_active = find_globally_quiet_role_holders(role_lookup, global_last_seen, now=now, threshold_days=None)
    save_dataframe(never_active, org_data_dir / "role_coverage_globally_quiet.csv")
    for period in ACTIVITY_PERIODS:
        globally_quiet = find_globally_quiet_role_holders(
            role_lookup, global_last_seen, now=now, threshold_days=period.days
        )
        save_dataframe(globally_quiet, org_data_dir / period.filename("role_coverage_globally_quiet"))
    logger.info("%d role-holders with no recorded activity in any repo, ever", len(never_active))

    # The base ("All time") team summary: all-time counts, and a team is quiet
    # only if no member has any recorded activity at all (dark_after_days=None
    # is the all-time reading). The period variants — windowed counts *and*
    # windowed status — are written from the main period loop alongside the
    # other tables (#286). The fixed-180d "quiet teams" KPI tile is derived
    # from this base table's days_since_active in export/macro_metrics.
    team_summary = build_team_activity_summary(
        team_members, all_time_org_profiles, global_last_seen, now=now, dark_after_days=None
    )
    team_by_repo = build_team_activity_by_repo(team_members, all_time_by_repo)
    save_dataframe(team_summary, org_data_dir / "team_activity_summary.csv")
    save_dataframe(team_by_repo, org_data_dir / "team_activity_by_repo.csv")
    quiet_teams = int((team_summary["status"] == "quiet").sum()) if not team_summary.empty else 0
    logger.info("Team activity: %d teams (%d quiet)", len(team_summary), quiet_teams)

    tsc_table = annotate_repo_roles(
        build_account_activity_by_repo(team_members.get("tsc", set()), all_time_by_repo), role_lookup
    )
    save_dataframe(tsc_table, org_data_dir / "tsc_activity_by_repo.csv")
    tsc_count = tsc_table["account"].nunique() if not tsc_table.empty else 0
    logger.info("Wrote tsc-by-repo activity for %d accounts", tsc_count)


def main(org: str = ORG) -> None:
    """Build per-repo role-coverage tables for the org's governance roles."""
    client, org_data_dir = org_context(org)
    now = datetime.now(UTC)

    config = fetch_governance_config(org)
    role_lookup = build_repo_role_lookup(config, org=org)
    team_members = build_team_membership(config)
    # Governance keys are bare repo names; activity keys are "owner/repo".
    roles_by_repo = {bare_repo(repo): holders for repo, holders in role_lookup.items()}
    logger.info("Loaded governance roles for %d repos", len(roles_by_repo))

    records = load_contributor_activity(client, org)
    label_events = load_issue_label_events(client, org)

    profiles = _build_profile_sets(records, label_events, now)
    all_time_by_repo, all_time_org_profiles, recent_by_repo, repo_last_seen, global_last_seen = profiles
    last_seen_by_repo = {}
    for (repo, account), when in repo_last_seen.items():
        last_seen_by_repo.setdefault(repo, {})[account] = when
    logger.info(
        "All-time profiles across %d repos; legacy coverage and networks use last %d days",
        len(all_time_by_repo),
        ROLE_ACTIVE_DAYS,
    )

    # Preserve the fixed recency window for the legacy per-repo files and networks.
    recent_coverage = _build_role_coverage(
        roles_by_repo, all_time_by_repo, recent_by_repo, last_seen_by_repo, now=now, org=org
    )
    # The dashboard's no-period base means all recorded time, including status.
    # Do not overwrite the legacy per-repo files with this different window.
    combined = _build_role_coverage(
        roles_by_repo,
        all_time_by_repo,
        all_time_by_repo,
        last_seen_by_repo,
        now=now,
        active_within_days=None,
        write_repo_files=False,
        org=org,
    )
    if not combined.empty:
        save_dataframe(combined, org_data_dir / "role_coverage_all.csv")
        _write_repo_summaries(combined, org_data_dir)
        _write_role_networks(recent_coverage, org_data_dir)

    for period in ACTIVITY_PERIODS:
        # Every ACTIVITY_PERIODS entry is a bounded window (all-time is the
        # base file, not a period), so the cutoff is always a real datetime.
        cutoff = period.cutoff(now)
        period_records = [record for record in records if record.occurred_at and record.occurred_at >= cutoff]
        period_labels = [event for event in label_events if event.occurred_at and event.occurred_at >= cutoff]
        period_by_repo = build_contributor_profiles_by_repo(period_records, period_labels)
        period_coverage = _build_role_coverage(
            roles_by_repo,
            all_time_by_repo,
            period_by_repo,
            last_seen_by_repo,
            now=now,
            active_within_days=period.days,
            write_repo_files=False,
            org=org,
        )
        save_dataframe(period_coverage, org_data_dir / period.filename("role_coverage_all"))
        _write_repo_summaries(period_coverage, org_data_dir, period)

        # The team and TSC tables follow the same periods as every other
        # table: same builders, windowed profiles. The team summary's counts
        # are windowed too (#286) — org-level profiles rebuilt from the
        # period's records, not the all-time table with a windowed status.
        period_org_profiles = build_contributor_profiles(period_records, period_labels)
        save_dataframe(
            build_team_activity_summary(
                team_members, period_org_profiles, global_last_seen, now=now, dark_after_days=period.days
            ),
            org_data_dir / period.filename("team_activity_summary"),
        )
        save_dataframe(
            build_team_activity_by_repo(team_members, period_by_repo),
            org_data_dir / period.filename("team_activity_by_repo"),
        )
        save_dataframe(
            annotate_repo_roles(
                build_account_activity_by_repo(team_members.get("tsc", set()), period_by_repo), role_lookup
            ),
            org_data_dir / period.filename("tsc_activity_by_repo"),
        )

    _write_team_tables(
        team_members, role_lookup, all_time_by_repo, all_time_org_profiles, global_last_seen, org_data_dir, now=now
    )
    logger.info("Role coverage complete")
