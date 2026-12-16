"""Governance — authority, coverage, teams, and concentration.

The risk-focused family: who holds which role, where coverage is thin or
quiet, how the maintainer pipeline is developing, what the governance bodies
are doing, and how concentrated authority is across employers. One tab; the
jump bar links each themed section group. Pure data; see the package
__init__ for assembly.
"""

from __future__ import annotations

from hiero_analytics.dashboard_spec.columns import Column
from hiero_analytics.dashboard_spec.constants import PROJECT_ISSUES_URL
from hiero_analytics.dashboard_spec.glossary import GLOSSARY_NOTE, glossary_of
from hiero_analytics.dashboard_spec.interactive import (
    ROLE_ACTIVITY,
    ROLE_BY_REPO,
    SINGLE_EMPLOYER_SOURCES,
    SPAN_WINDOWS,
    affiliation_share,
    composition,
    role_network,
)

# "Suggest a correction" target for the affiliations reference table. That table
# earns a contextual link because its data is hand-curated: a correction is either
# a row in data/affiliation_overrides.yaml or an issue. Tables
# of computed counts get no such link — the footer's general report link covers
# "this looks wrong" everywhere else.
AFFILIATION_ISSUE_URL = PROJECT_ISSUES_URL

# One line under the tab's title saying what the tab is for.
SUMMARY = "Understand project stewardship, role coverage, and the people guiding the ecosystem."

# Shown when the selected org has no content for this tab (see the manifest's
# macro_absent_notes): say *why*, so absence reads as a property of the data,
# not a bug.
ABSENT_NOTE = (
    "Governance analytics are derived from an org's governance config (team → permission "
    "grants). None is configured for this org, so roles, coverage, teams, and organisation "
    "diversity can't be inferred."
)

CHART_MACRO = {
    "name": "Governance",
    "charts": {
        "@governed": [
            {
                "id": "maintainer-pipeline",
                # Same windows as the span tabs: all years, 12 months, 5 ISO weeks, 7 days.
                "sources": {
                    f"maintainer_pipeline_{name}": {
                        **ROLE_ACTIVITY,
                        "file": f"maintainer_pipeline_{name}.csv",
                        "category": frequency,
                        "frequency": frequency,
                        **({"buckets": buckets} if buckets else {}),
                    }
                    for name, frequency, buckets in [
                        ("yearly", "year", None),
                        ("monthly", "month", 12),
                        ("weekly", "week", 5),
                        ("daily", "day", 7),
                    ]
                },
                "title": "Maintainer pipeline over time",
                "group": "Maintainer pipeline",
                "description": (
                    "How the maintainer/committer pipeline has moved over time — is the bench of "
                    "future maintainers developing? The same spans, per repository, are the next card."
                ),
                "variants": [
                    (
                        "Unique active contributors by role",
                        [
                            # One rule at four resolutions, widest first.
                            # See analysis/maintainer_pipeline.py.
                            ("All time", "maintainer_pipeline_yearly"),
                            ("1 year", "maintainer_pipeline_monthly"),
                            ("1 month", "maintainer_pipeline_weekly"),
                            ("Week", "maintainer_pipeline_daily"),
                        ],
                    ),
                ],
            },
            {
                "id": "maintainer-pipeline-by-repo",
                "sources": {
                    f"maintainer_pipeline_by_repo{suffix}": {
                        **ROLE_BY_REPO,
                        "file": f"maintainer_pipeline_by_repo{suffix}.csv",
                        "window": window,
                    }
                    for suffix, window in SPAN_WINDOWS
                },
                "title": "Maintainer pipeline by repository",
                "group": "Maintainer pipeline",
                "description": (
                    "The same role split, cut by repository instead of time: who is active in each "
                    "repo over the selected span. Spans match the over-time card, so the two cards "
                    "answer 'when' and 'where' with one vocabulary."
                ),
                "variants": [
                    (
                        "Active contributors by role and repository",
                        [
                            ("All time", "maintainer_pipeline_by_repo"),
                            ("1 year", "maintainer_pipeline_by_repo_365d"),
                            ("1 month", "maintainer_pipeline_by_repo_30d"),
                            ("Week", "maintainer_pipeline_by_repo_7d"),
                        ],
                    ),
                ],
            },
            {
                "id": "role-networks",
                "title": "Role networks",
                "group": "Roles",
                "slideshow": True,
                "description": (
                    "Repositories linked by the people who hold each governance role — one slide per "
                    "tier, narrowing from maintainers (the most governance-relevant view) through "
                    "committers to triage. Each bubble is a repo sized by that role's active holders; "
                    "links mean shared holders (thicker = more). Colour = repository type. The "
                    "all-contributors view lives in the Contributors tab. Use Prev/Next; click to "
                    "enlarge."
                ),
                "variants": [
                    ("Maintainers", "maintainer_network"),
                    ("Committers", "committer_network"),
                    ("Triage", "triage_network"),
                ],
                "sources": {
                    f"{key}_network": role_network(key, label)
                    for key, label in [
                        ("maintainer", "maintainers"),
                        ("committer", "committers"),
                        ("triage", "triage holders"),
                    ]
                },
            },
            {
                "id": "org-diversity",
                "title": "Organisation diversity",
                # Renders inside the Organisation-diversity section, directly
                # above its companion tables — the jump bar lands on charts +
                # tables together.
                "group": "Organisation diversity",
                "description": (
                    "Where write authority sits — org-wide, per team and per repo. The role tabs switch "
                    "between maintainers (merge rights) and committers (write access, but no maintainer "
                    "seat anywhere), so the two benches can be compared: a committer bench spread across "
                    "more employers is the leading indicator that maintainer diversity will follow. The "
                    "first chart is the ecosystem-wide split by employer (solo contributors pooled as "
                    "'Independent' and unmapped people excluded; the Governance metric tiles report "
                    "curation coverage for each role); "
                    "the next two count the governance teams and the repositories that a single employer "
                    "solely controls (an organisational bus-factor); the last two break down each "
                    "repository's and each team's mix. The team charts are membership-based and so have no "
                    "role tabs. See the affiliations and repo-diversity tables below for the underlying detail."
                ),
                "sources": {
                    **SINGLE_EMPLOYER_SOURCES,
                    "affiliation_donut": affiliation_share("maintainer", "maintainers", ""),
                    "affiliation_donut_committers": affiliation_share("committer", "committers", "_committers"),
                    **{
                        f"repo_affiliation_composition{suffix}": composition(
                            "repo",
                            "Repository",
                            f"repo_affiliation_composition{suffix}.csv",
                            f"{plural.capitalize()} (share of repository)",
                            f"People holding the {role} role in each repository, by curated employer; "
                            "a person is counted in every repository where they hold it.",
                        )
                        for suffix, role, plural in [
                            ("", "maintainer", "maintainers"),
                            ("_committers", "committer", "committers"),
                        ]
                    },
                    "team_affiliation_composition": composition(
                        "team",
                        "Team",
                        "team_affiliation_composition.csv",
                        "Members (share of team)",
                        "Members of each governance team with at least four resolved members, by curated "
                        "employer; a person is counted in every team they belong to.",
                    ),
                },
                # Deliberately not time-filterable (charts and tables alike):
                # diversity is a property of the roster, and windowing it mostly
                # re-measures activity, which the activity views already show.
                # The compact charts share the top rows; the two wide
                # composition charts then stack full-width, one row each.
                "variants": [
                    (
                        "Role-holders by organisation",
                        [
                            ("Maintainers", "affiliation_donut"),
                            ("Committers", "affiliation_donut_committers"),
                        ],
                    ),
                    ("Single-employer teams by org", "single_employer_teams_by_org"),
                    (
                        "Single-employer repos by org",
                        [
                            ("Maintainers", "single_employer_repos_by_org"),
                            ("Committers", "single_employer_repos_by_org_committers"),
                        ],
                    ),
                    (
                        "Organisation mix by repo",
                        [
                            ("Maintainers", "repo_affiliation_composition"),
                            ("Committers", "repo_affiliation_composition_committers"),
                        ],
                    ),
                    ("Organisation mix by team", "team_affiliation_composition"),
                ],
            },
        ],
    },
}

# Each section: which CSV it reads and how to render it. Sections appear only when
# their CSV exists and is non-empty, so governance-only tables are simply absent
# for orgs without a governance config.
# Shared column descriptions (deduplicated).
REPO_NAME_DESC = "The repository name."
TOTAL_COMMITTERS_DESC = "Total committers with write access to this repository."
TOTAL_TRIAGE_DESC = "Total users granted the triage role on this repository."
GOVERNANCE_TEAM_DESC = "The governance team name."
TEAM_PRS_OPENED_DESC = "Pull requests opened by active team members in the selected period."
TEAM_REVIEWS_DESC = "Pull request reviews submitted by active team members in the selected period."
TEAM_MERGES_DESC = "Pull requests merged by active team members in the selected period."
TEAM_ISSUES_DESC = "Issues opened by active team members in the selected period."
TEAM_LABELS_DESC = "Labels applied by active team members in the selected period."


SECTION_SPECS = [
    {
        "id": "repoactivity",
        "file": "repo_activity_overview.csv",
        "periods": True,
        "title": "Repository activity — permission-holders by role",
        "description": (
            "One row per repo: how many maintainers, committers and triage hold it, how many "
            "are active in the selected period, and activity split by role. Sorted by activity "
            "within that period. 'actions' = PRs + reviews + merges + issues + labels, summed."
        ),
        "columns": [
            Column("repo", "repo", description="The repository name, as known to the governance config."),
            Column(
                "maintainers",
                "maintainers",
                format="number",
                description="Total maintainers with access to this repository, regardless of recent activity.",
            ),
            Column(
                "committers",
                "committers",
                format="number",
                description=TOTAL_COMMITTERS_DESC,
            ),
            Column(
                "triage",
                "triage",
                format="number",
                description=TOTAL_TRIAGE_DESC,
            ),
            Column(
                "active_recent",
                "active",
                format="number",
                description="Permission-holders active in this repository within the selected period.",
            ),
            Column(
                "maintainer_actions_recent",
                "maint. actions",
                format="number",
                description="Tracked actions (PRs, reviews, merges, issues, labels) by active maintainers in the selected period.",
            ),
            Column(
                "committer_actions_recent",
                "comm. actions",
                format="number",
                description="Tracked actions (PRs, reviews, merges, issues, labels) by active committers in the selected period.",
            ),
            Column(
                "triage_actions_recent",
                "triage actions",
                format="number",
                description="Tracked actions (PRs, reviews, merges, issues, labels) by active triage holders in the selected period.",
            ),
            Column(
                "actions_recent",
                "actions",
                format="number",
                description="All tracked actions in this repository within the selected period, summed across roles.",
            ),
            Column(
                "last_active",
                "last active",
                format="date",
                description="The most recent date any permission-holder had activity in this repository.",
            ),
        ],
    },
    {
        "id": "understaffed",
        "file": "maintainer_coverage_risk.csv",
        "periods": True,
        "title": "Repos with one or fewer active maintainers",
        "description": (
            "Repos where at most one maintainer has been active in the selected period. 'maintainers' is "
            "the total on paper; 'committers' and 'triage' show others with access to the repo. Fewest "
            "active maintainers first."
        ),
        "columns": [
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column(
                "maintainers",
                "maintainers",
                format="number",
                description="Total maintainers with access to this repository.",
            ),
            Column(
                "active_maintainers",
                "active maintainers",
                format="number",
                description="Maintainers with activity in this repository within the selected period.",
            ),
            Column(
                "committers",
                "committers",
                format="number",
                description=TOTAL_COMMITTERS_DESC,
            ),
            Column(
                "triage",
                "triage",
                format="number",
                description=TOTAL_TRIAGE_DESC,
            ),
        ],
    },
    {
        "id": "loadshare",
        "file": "review_load_share.csv",
        "periods": True,
        "title": "Who carries the review load",
        "description": (
            "For each repo, the share of review+merge work in the selected period done by the single busiest "
            "person who can merge — committer or maintainer. 'top role' is whether the busiest is a "
            "committer or maintainer; 'top %' is their share, 'top-2 %' the top two combined. Highest "
            "concentration first; repos with under 20 review+merge actions in the selected period are omitted."
        ),
        "columns": [
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column(
                "top_carrier",
                "top carrier",
                description="The user carrying the most review+merge work in this repository within the selected period.",
            ),
            Column("top_role", "top role", description="Whether the busiest carrier is a maintainer or committer."),
            Column(
                "top_pct",
                "top %",
                format="percent",
                description="Share of review+merge work in this repository within the selected period done by the busiest person.",
            ),
            Column(
                "top2_pct",
                "top-2 %",
                format="percent",
                description="Combined share of review+merge work done by the two busiest carriers in this repository.",
            ),
        ],
    },
    {
        "id": "gonedark",
        "file": "role_coverage_globally_quiet.csv",
        "periods": True,
        "title": "Permission-holders with no recent activity",
        "description": (
            "Permission-holders with no recorded activity in any repo within the selected "
            "period; 'All time' lists those with no recorded activity at all. Useful for "
            "keeping access lists current. A blank 'days since active' means no recorded "
            "activity yet. The 'quiet permission-holders' KPI tile above stays at a fixed "
            "180-day threshold regardless of the tab."
        ),
        "columns": [
            Column("user", "user", description="The permission-holder's GitHub login."),
            Column(
                "highest_role",
                "highest role",
                description="The most senior governance role this user holds anywhere: maintainer, committer, triage, or general.",
            ),
            Column("roles", "roles held", description="All governance roles this user holds, across repositories."),
            Column(
                "repos_held",
                "repos",
                format="number",
                description="Number of repositories where this user holds a governance role.",
            ),
            Column(
                "days_since_active",
                "days since active",
                format="number",
                description="Days since this user's last recorded activity. Blank means no recorded activity yet.",
            ),
            Column(
                "last_active",
                "last active",
                format="date",
                description="The most recent date this user had any tracked activity, across all repositories.",
            ),
        ],
    },
    {
        "id": "repo",
        "file": "role_coverage_all.csv",
        "periods": True,
        "title": "Roles and recent activity by repo",
        "description": (
            "Type a repo to see its permission-holders and their contributions in this repo "
            "during the selected period, plus whether each has activity here in that period. "
            "Days since active always refers to the latest recorded activity."
        ),
        "columns": [
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column("user", "user", description="A permission-holder's GitHub login."),
            Column("granted_role", "role", description="The governance role this user holds in this repository."),
            Column(
                "status",
                "status",
                description="Whether this user has activity in this repository within the selected period.",
            ),
            Column(
                "days_since_active",
                "days since active",
                format="number",
                description="Days since this user's last activity in this repository.",
            ),
            Column(
                "prs_recent",
                "PRs",
                format="number",
                description="Pull requests opened by this user in this repository within the selected period.",
            ),
            Column(
                "reviews_recent",
                "reviews",
                format="number",
                description="Pull request reviews submitted by this user in this repository within the selected period.",
            ),
            Column(
                "merges_recent",
                "merges",
                format="number",
                description="Pull requests merged by this user in this repository within the selected period.",
            ),
            Column(
                "issues_recent",
                "issues",
                format="number",
                description="Issues opened by this user in this repository within the selected period.",
            ),
            Column(
                "labels_recent",
                "labels",
                format="number",
                description="Labels applied by this user in this repository within the selected period.",
            ),
        ],
    },
    {
        "id": "teams",
        "file": "team_activity_summary.csv",
        "periods": True,
        "title": "Team activity overview",
        "description": (
            "Each governance team's size, how many members have activity in the selected period, "
            "and its active or quiet status. Teams with no activity in that period are listed first."
        ),
        "columns": [
            Column("team", "team", description=GOVERNANCE_TEAM_DESC),
            Column("members", "members", description="Total members of this team."),
            Column("active_members", "active", description="Members with activity within the selected period."),
            Column("status", "status", description="Whether this team is active or quiet in the selected period."),
            Column(
                "days_since_active",
                "days since active",
                format="number",
                description="Days since this team's last recorded activity.",
            ),
            Column("prs_opened", "PRs", description=TEAM_PRS_OPENED_DESC),
            Column(
                "reviews_given",
                "reviews",
                description=TEAM_REVIEWS_DESC,
            ),
            Column(
                "merges_done",
                "merges",
                description=TEAM_MERGES_DESC,
            ),
            Column("issues_opened", "issues", description=TEAM_ISSUES_DESC),
            Column("labels_applied", "labels", description=TEAM_LABELS_DESC),
        ],
    },
    {
        "id": "teamrepo",
        "file": "team_activity_by_repo.csv",
        "periods": True,
        "title": "Team activity by repo",
        "description": (
            "Which repos each team is active in — type a team or repo to filter. This is a team-wide "
            "rollup (headcount + totals per repo); for a named maintainer's own by-repo activity, see the "
            "'Roles and recent activity by repo' table, and for individual TSC members, see the TSC table."
        ),
        "columns": [
            Column("team", "team", description=GOVERNANCE_TEAM_DESC),
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column(
                "members_active",
                "members active",
                description="The number of active team members in the selected period.",
            ),
            Column("prs_opened", "PRs", description=TEAM_PRS_OPENED_DESC),
            Column("reviews_given", "reviews", description=TEAM_REVIEWS_DESC),
            Column("merges_done", "merges", description=TEAM_MERGES_DESC),
            Column("issues_opened", "issues", description=TEAM_ISSUES_DESC),
            Column("labels_applied", "labels", description=TEAM_LABELS_DESC),
            Column(
                "last_active",
                "last active",
                description="The most recent date this team had activity in the selected period.",
            ),
        ],
    },
    {
        "id": "tscrepo",
        "file": "tsc_activity_by_repo.csv",
        "periods": True,
        "title": "TSC activity by repo",
        "description": "For TSC members with activity, which repos they work in and the role they hold there.",
        "columns": [
            Column("account", "member", description="The TSC member's GitHub login."),
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column("repo_role", "role here", description="The governance role this member holds in this repository."),
            Column("prs_opened", "PRs", description="Pull requests opened by this member in this repository."),
            Column(
                "reviews_given",
                "reviews",
                description="Pull request reviews submitted by this member in this repository.",
            ),
            Column("merges_done", "merges", description="Pull requests merged by this member in this repository."),
            Column("issues_opened", "issues", description="Issues opened by this member in this repository."),
            Column("labels_applied", "labels", description="Labels applied by this member in this repository."),
            Column(
                "last_active",
                "last active",
                description="The most recent date this member had activity in this repository.",
            ),
        ],
    },
    {
        "id": "affiliations",
        "file": "maintainer_affiliations.csv",
        "title": "Organisation affiliations — reference",
        "description": (
            "Reference: each maintainer, the organisation they were mapped to, and how it was decided — "
            "'automated' (the resolver placed them from public signals) or 'manual' (a hand-correction). "
            "Status is 'affiliated' (named employer), 'independent' (solo / personal-email only), or "
            "'unknown' (no public signal). To fix a mapping or resolve an unknown, add a row for the login "
            "to data/affiliation_overrides.yaml with the reason as a comment (it then survives regeneration "
            "and reads 'manual' here), or use 'Suggest a correction' to open an issue on the analytics repo."
        ),
        "action_url": AFFILIATION_ISSUE_URL,
        "action_label": "Suggest a correction",
        "columns": [
            Column("login", "maintainer", description="The maintainer's GitHub login."),
            Column("organisation", "organisation", description="The organisation the maintainer is affiliated with."),
            Column("status", "status", description="The status of the maintainer's affiliation."),
            Column("method", "method", description="The method used to determine the maintainer's affiliation."),
        ],
        # Role tabs, not two stacked cards: the populations are disjoint views
        # of one reference table and are read against each other. Both variants
        # declare the same column *keys*; only the first column's label differs,
        # so the committer variant restates the list purely to relabel it.
        "variants": [
            {"id": "affiliations", "label": "Maintainers", "title": "Maintainer affiliations — reference"},
            {
                "id": "committeraffiliations",
                "label": "Committers",
                "title": "Committer affiliations — reference",
                "file": "committer_affiliations.csv",
                "description": (
                    "The same reference as the Maintainers tab, for people whose highest role anywhere is "
                    "committer — write access, but no maintainer seat in any repository. The two populations "
                    "are disjoint, so nobody appears in both. Curation coverage is thinner here than for "
                    "maintainers, so expect more 'unknown' rows; each one resolved makes the committer "
                    "diversity chart sharper. To fix a mapping or resolve an unknown, add a row for the login "
                    "to data/affiliation_overrides.yaml with the reason as a comment, or use 'Suggest a "
                    "correction' to open an issue on the analytics repo."
                ),
                "columns": [
                    Column("login", "committer", description="The committer's GitHub login."),
                    Column(
                        "organisation", "organisation", description="The organisation the committer is affiliated with."
                    ),
                    Column("status", "status", description="The status of the committer's affiliation."),
                    Column("method", "method", description="The method used to determine the committer's affiliation."),
                ],
            },
        ],
    },
    {
        "id": "repodiversity",
        "file": "repo_affiliation_diversity.csv",
        # Deliberately not time-filterable (like the diversity charts):
        # diversity is a property of the roster, not of a window's activity.
        "title": "Organisation diversity by repo",
        "description": (
            "Per repo: how many maintainers it has, how many distinct employers they span, the largest "
            "employer and its share of resolved (mapped) maintainers — the same definition as the team "
            "table — and the independent / unknown counts. Repos where one employer holds every maintainer "
            "seat ('distinct orgs' = 1) are an organisational bus-factor. Single-employer repos first."
        ),
        "columns": [
            Column("repo", "repo", description=REPO_NAME_DESC),
            Column(
                "maintainers",
                "maintainers",
                format="number",
                description="Number of maintainers active in this repository.",
            ),
            Column(
                "distinct_orgs",
                "distinct orgs",
                format="number",
                description="Number of distinct organisations these maintainers span.",
            ),
            Column(
                "top_org", "largest org", description="The organisation with the most maintainers in this repository."
            ),
            Column(
                "top_org_pct",
                "largest org %",
                format="percent",
                description="Share of maintainers in this repository belonging to the largest organisation.",
            ),
            Column(
                "independent",
                "independent",
                description="Maintainers with no curated employer affiliation, counted separately.",
            ),
            Column("unknown", "unknown", description="Maintainers whose employer could not be determined."),
            Column(
                "organisations",
                "organisations",
                description="Organisation mix - full list of organisations with mapped maintainers in this repository.",
            ),
        ],
        # Same role tabs as the affiliations table above. Here the two variants
        # genuinely differ in shape: the count column is named for the role it
        # counts ('maintainers' / 'committers') in each produced CSV. The
        # variant declares its own column list rather than the API inventing a
        # shared key, so each tab publishes its table exactly as produced.
        "variants": [
            {"id": "repodiversity", "label": "Maintainers", "title": "Maintainer organisation diversity by repo"},
            {
                "id": "committerrepodiversity",
                "label": "Committers",
                "title": "Committer organisation diversity by repo",
                "file": "repo_affiliation_diversity_committers.csv",
                "description": (
                    "The Maintainers tab's table over committers instead of maintainers: per repo, how many "
                    "committers it has, how many distinct employers they span, the largest employer and its "
                    "share of resolved committers, and the independent / unknown counts. Read it against the "
                    "Maintainers tab — a repo whose maintainers are single-employer but whose committers are "
                    "not has a bench it could promote from. The 'unknown' count is higher here, so weigh a "
                    "single-employer reading against it."
                ),
                "columns": [
                    Column("repo", "repo", description=REPO_NAME_DESC),
                    Column(
                        "committers",
                        "committers",
                        format="number",
                        description="Number of committers active in this repository.",
                    ),
                    Column(
                        "distinct_orgs",
                        "distinct orgs",
                        format="number",
                        description="Number of distinct organisations these committers span.",
                    ),
                    Column(
                        "top_org",
                        "largest org",
                        description="The organisation with the most committers in this repository.",
                    ),
                    Column(
                        "top_org_pct",
                        "largest org %",
                        format="percent",
                        description="Share of committers in this repository belonging to the largest organisation.",
                    ),
                    Column(
                        "independent",
                        "independent",
                        description="Committers with no curated employer affiliation, counted separately.",
                    ),
                    Column("unknown", "unknown", description="Committers whose employer could not be determined."),
                    Column(
                        "organisations",
                        "organisations",
                        description="Organisation mix - full list of organisations with mapped committers in this repository.",
                    ),
                ],
            },
        ],
    },
    {
        "id": "teamdiversity",
        "file": "team_affiliation_diversity.csv",
        # Deliberately not time-filterable — see repodiversity above.
        "title": "Team organisation concentration",
        "description": (
            "Per governance team: how many members resolve to an employer, how many distinct employers "
            "they span, the largest employer and its share, and the concentration (HHI, 10000 = one "
            "employer). 'single employer' = one employer holds every resolved seat — a capture / "
            "bus-factor risk, most serious for admin, release, security, and maintainer teams; teams with "
            "more unmapped than resolved members are never flagged. 'unknown' "
            "is how many members aren't in the affiliations map (mostly non-maintainers), so read a flag "
            "on a mostly-unknown team with caution. Most concentrated first."
        ),
        "columns": [
            Column("team", "team", description="The governance team."),
            Column("members", "members", description="The total number of members in the team."),
            Column("resolved", "resolved", description="The number of members whose employer has been resolved."),
            Column(
                "distinct_orgs",
                "distinct orgs",
                description="The number of distinct organisations the members are affiliated with.",
            ),
            Column("top_org", "largest org", description="The organisation with the most members in the team."),
            Column(
                "top_org_pct",
                "largest org %",
                format="percent",
                description="The percentage of members in the team belonging to the largest organisation.",
            ),
            Column("hhi", "HHI", description="The Herfindahl-Hirschman Index for organisation concentration."),
            Column("unknown", "unknown", description="The number of members whose employer could not be determined."),
            Column(
                "single_employer",
                "single employer",
                description="The number of teams where one employer holds all resolved seats.",
            ),
            Column(
                "organisations",
                "organisation mix",
                description="A list of organisations with mapped members in the team.",
            ),
        ],
    },
]


# This tab's "how to read this": role and activity columns, plus the team,
# affiliation, and organisation-diversity vocabulary its sections use.
GLOSSARY = glossary_of(
    (
        "contributor / account / member / user",
        "PRs",
        "reviews",
        "merges",
        "issues",
        "labels",
        "actions",
        "top carrier / top % / top role",
        "role / role here",
        "highest role",
        "roles held",
        "how roles are set",
        "maintainers / committers / triage",
        "members",
        "active / members active",
        "org-wide teams",
        "status",
        "days since active",
        "last active",
        "repos",
        "period tabs",
        "organisation",
        "method",
        "committer",
        "role tabs",
        "resolved",
        "distinct orgs",
        "largest org / largest org %",
        "HHI",
        "single employer",
        "independent",
        "unknown",
        "organisation mix",
    ),
    note=GLOSSARY_NOTE,
)

# Everything grouped by purpose so viewers get a short, scannable menu instead
# of one long stack. Each group renders under its own heading (with a jump-bar
# link); chart cards join the group they name via their "group" key, and a
# group with no table ids is chart-only. Within a group the order goes
# high-level aggregate → most granular. Order here is the on-screen order.
SECTION_GROUPS = [
    # The bench of future maintainers, over time and by repo (chart-only).
    ("Maintainer pipeline", []),
    # The actionable headlines — where coverage is thin or work is concentrated.
    ("Coverage & risk", ["repoactivity", "understaffed", "loadshare", "gonedark"]),
    # Who holds which role: the role networks, then per repo.
    ("Roles", ["repo"]),
    # The governance bodies: teams as groups, then the TSC members individually.
    ("Teams & TSC", ["teams", "teamrepo", "tscrepo"]),
    # Who is affiliated with which organisation, and how concentrated that is —
    # the org-diversity chart card renders at the top of this group. Each role's
    # reference table sits beside its repo-diversity breakdown.
    (
        "Organisation diversity",
        ["affiliations", "repodiversity", "teamdiversity"],
    ),
]
SECTION_ORDER = [sid for _name, ids in SECTION_GROUPS for sid in ids]
SECTION_GROUP_OF = {sid: name for name, ids in SECTION_GROUPS for sid in ids}

# Wide charts (vertical bars across many items): the dashboard scrolls these
# horizontally at a readable height instead of squashing them to the card width.
WIDE_CHARTS = {
    "repo_affiliation_composition",
    "repo_affiliation_composition_committers",
    "team_affiliation_composition",
}

# Full-row charts: few categories but a long legend, or a panoramic timeline —
# they span the row scaled to fit rather than scrolling like WIDE_CHARTS.
FULL_ROW_CHARTS = {
    "maintainer_pipeline_yearly",
    "maintainer_pipeline_monthly",
    "maintainer_pipeline_weekly",
    "maintainer_pipeline_daily",
    "maintainer_pipeline_by_repo",
    "maintainer_pipeline_by_repo_365d",
    "maintainer_pipeline_by_repo_30d",
    "maintainer_pipeline_by_repo_7d",
}

# "How to read this" notes, keyed by chart filename. These describe how to read the
# chart (its encoding and window) — never the current data values — so they stay
# accurate across every refresh. A chart with no entry here simply shows no note.
CHART_NOTES = {
    "maintainer_pipeline_yearly": "The widest view: one bar per calendar year, all the way back, counting everyone active at "
    "any point in that year. Each person is counted once, under the highest governance role they hold "
    "in the repos they were active in that year (general → triage → committer → maintainer), so a bar's total is the distinct people "
    "active. The narrower tabs beside it apply the same rule to shorter spans — this one is the whole "
    "history. Roles come from the current governance config, so a past bar's total doesn't change with the "
    "config but its split across roles can; the current year is partial by definition.",
    "maintainer_pipeline_daily": "The narrowest view: the last seven days, one bar per day, same counting rule as the wider "
    "tabs. Useful for spotting whether a quiet week is quiet everywhere or just in one role; too "
    "short to read a trend from, which is what the 1 month and 1 year views are for. Today's bar "
    "covers activity so far today.",
    "maintainer_pipeline_monthly": "Each bar is a calendar month, counting the distinct people active that month — once each, under "
    "the highest governance role they hold in the repos they were active in (general → triage → committer → maintainer). "
    "Counts are strictly per-month (not a trailing window), so the current month is month-to-date. "
    "Only the most recent 12 months are charted — the '1 year' span; full history stays in the CSV.",
    "maintainer_pipeline_weekly": "Each bar is an ISO week (Mon–Sun), counting the distinct people active that week — once each, "
    "under the highest governance role they hold in the repos they were active in (general → triage → committer → "
    "maintainer). Counts are strictly per-week (not a trailing window), so the current week is "
    "week-to-date. Only the most recent 5 weeks are charted — the '1 month' span; full history stays in the CSV.",
    "maintainer_pipeline_by_repo": "Each bar is a repository, counting people active there over the selected span (the tabs match "
    "the over-time card: all time, 1 year, 1 month, week), grouped by the governance role they hold "
    "in that repo (general → triage → committer → maintainer). A person active in several repos is "
    "counted in each; smaller repos are pooled into 'Other Repos'.",
    "maintainer_network": "Each bubble is a repository, sized by how many maintainers are active in it; two repos are "
    "linked when they share a maintainer (thicker line = more shared). Bubble colour is the repo's "
    "category.",
    "committer_network": "Each bubble is a repository, sized by how many committers are active in it; two repos are "
    "linked when they share a committer (thicker line = more shared). Bubble colour is the repo's "
    "category.",
    "triage_network": "Each bubble is a repository, sized by how many triage-role holders are active in it; two repos "
    "are linked when they share a triage holder (thicker line = more shared). Bubble colour is the "
    "repo's category.",
    "affiliation_donut": "The share of resolved role-holders employed by the two largest organisations, with everyone else "
    "pooled into 'Other' — the concentration at a glance. Only employers are ranked: solo 'Independent' "
    "contributors always pool into 'Other' rather than competing for a slice, so the named slices are "
    "always the two largest employers. People with no curated affiliation are excluded from the pie and "
    "its percentages. The known share for each role is shown in the Governance metric tiles; check it "
    "before interpreting the slices. The per-repo mix chart below breaks 'Independent' out separately, "
    "and the companion CSV keeps every organisation's own row. The role tabs switch between maintainers "
    "and committers.",
    "affiliation_donut_committers": "The committer view of the same chart: people whose highest role anywhere is committer (write "
    "access, no maintainer seat), so this population never overlaps the maintainer tab. Curation is "
    "thinner here, so every percentage is a share of resolved committers only. The committer-affiliations "
    "known tile states the current coverage; weigh the employer slices against that number. Independents "
    "are a larger share of this bench than of the maintainers, and they sit inside 'Other' — read the "
    "affiliations table for the split.",
    "repo_affiliation_composition": "Each bar is a repository, normalised to 100% so the segments show each employer's share of that "
    "repo's role-holders. The dashed line marks 50%: a segment reaching past it means one employer holds "
    "the majority (an organisational bus-factor). Largest employers get their own colour, smaller ones "
    "pool into 'Other orgs', and solo or unmapped holders show as 'Independent' and 'Unknown'. Repos "
    "are ordered most-concentrated first — by the largest single employer's share — and repos with the "
    "same concentration are grouped by their leading organisation (colour), so like sits next to like. "
    "The role tabs switch between maintainers and committers; a repo counts only where it grants that role.",
    "repo_affiliation_composition_committers": "The committer view of the same chart. Repos appear only where someone holds committer as their "
    "highest role, so the set of bars differs from the maintainer tab — a repo whose committer bar is "
    "multi-colour while its maintainer bar is single-colour has a cross-org bench it could promote from.",
    "team_affiliation_composition": "Each bar is a governance team, normalised to 100% so the segments show each employer's share of the "
    "team's members. The dashed line marks 50%: a segment past it means one employer holds the majority "
    "(a capture / bus-factor risk). Largest employers get their own colour, smaller ones pool into "
    "'Other orgs', and solo or unmapped members show as 'Independent' and 'Unknown'. Limited to teams "
    "with at least four resolved members and ordered most-concentrated first; teams with the same "
    "concentration are grouped by their leading organisation (colour). Every team is in the concentration table.",
    "single_employer_teams_by_org": "Each bar is an organisation; bar height is how many governance teams it solely controls — every "
    "resolved member of that team shares this one employer. Taller bars mean more single-employer "
    "teams, a governance-capture / bus-factor risk. Teams are counted only where their members "
    "resolve to an employer, so teams dominated by unmapped members are not over-counted here.",
    "single_employer_repos_by_org": "Each bar is an organisation; bar height is how many repositories it solely holds — every "
    "resolved holder of that role in the repo shares this one employer (at least two of them, no "
    "independents). Taller bars mean more single-employer repos, an organisational bus-factor. Repos "
    "dominated by unmapped holders are not counted here. The role tabs switch between maintainers and "
    "committers.",
    "single_employer_repos_by_org_committers": "The committer view of the same chart: repositories where every resolved committer shares one "
    "employer. Because committer curation is thinner, more repos fall below the 'enough of the roster "
    "is known' bar and are left uncounted — treat this as a floor, not a total.",
}

# Step-by-step "how this was built" methodology, keyed by chart filename. Shown as
# an expandable list in the zoom (lightbox) view, under the short note. Like the
# notes these describe the method, never the current values, so they stay accurate.
# A chart with no entry simply shows no methodology block.
CHART_METHODOLOGY = {
    "maintainer_pipeline_yearly": [
        (
            "Take every tracked activity event (issues and PRs opened, PRs reviewed, PRs merged) and attach "
            "the governance role its actor holds in the current governance config: maintainer, committer, "
            "triage, or general user. Roles are not looked up as of the event date."
        ),
        (
            "Bucket events by period (year, month, or week — the variant tabs) and count *distinct* "
            "people active in each role per bucket, so one very busy person does not inflate a tier."
        ),
        (
            "Stack the tiers to show whether the bench below maintainers is developing; the by-repo "
            "variant does the same across repositories instead of time."
        ),
        (
            "Membership in a bucket is whole-bucket: one tracked event anywhere in the year (or month, "
            "or week) counts. No recency window is applied here — that is what separates this view "
            "from the 'active at year end' variant, and from the per-repo activity tables, which use "
            "their own recent-activity window."
        ),
    ],
    "maintainer_pipeline_by_repo": [
        (
            "Take the same role-attached activity events as the over-time card, filtered to the "
            "selected span: everything, the last year, the last month, or the last week."
        ),
        (
            "Count distinct people per repository at the highest role they hold in that repo — a "
            "person active in several repos counts in each, so bars overlap deliberately."
        ),
        "Pool repositories below the display threshold into 'Other Repos' so the chart stays readable.",
    ],
    "maintainer_network": [
        (
            "Resolve who holds the role in each repository from the governance config's team→permission "
            "grants (maintain/admin → maintainer, write → committer, triage → triage)."
        ),
        "Make each repository a node, sized by how many holders of that role it has.",
        (
            "Link two repositories when they share role-holders; thickness is how many they share. Edges "
            "use all holders, active or not, so shared ownership shows even where the group is quiet."
        ),
        ("Colour nodes by repository type, and thin links with a minimum-shared threshold so the graph stays legible."),
    ],
    "affiliation_donut": [
        (
            "Resolve every person's role per repository from the governance config, then reduce each to the "
            "most senior role they hold anywhere — so the maintainer and committer tabs are disjoint "
            "populations and can be compared directly."
        ),
        "Look up each person's organisation in the curated affiliations file.",
        (
            "That file resolves each person from public signals in priority order: GPG-key email, profile email, "
            "the project MAINTAINERS.md, the GitHub company field, profile bio, public org membership, then "
            "commit-author email. Obfuscated noreply addresses are ignored; Swirlds Labs counts as Hashgraph."
        ),
        (
            "Count distinct people per organisation; people with an identity but no employer are pooled as "
            "'Independent'. Exclude people with no public signal from the pie; they remain visible as unknown "
            "rows in the companion affiliations table so its known share can be assessed."
        ),
        (
            "Rank employers only, keep the two largest, and fold everyone else — the smaller employers and the "
            "whole 'Independent' band — into a single 'Other' slice, then draw a filled pie of their shares."
        ),
    ],
    "affiliation_donut_committers": [
        (
            "Same construction as the maintainer tab, over the people whose highest role anywhere is "
            "committer: write access in at least one repository and a maintainer seat in none."
        ),
        "Look up each committer's organisation in the same curated affiliations file, by the same priority order.",
        (
            "Count distinct resolved committers per organisation, pooling employer-less people as "
            "'Independent' and then, as on the maintainer tab, into 'Other' — only employers are ranked. "
            "Exclude unmapped people from the pie and use the unknown rows in the companion table to assess "
            "the known share, which is materially lower than for maintainers."
        ),
    ],
    "single_employer_teams_by_org": [
        "Take every team in the governance config and list its members.",
        "Map each member to an organisation via the affiliations file (same resolution as the other org charts).",
        (
            "Flag a team 'single-employer' when every member that resolves to an organisation shares the same one "
            "(at least two such members, and no independents)."
        ),
        "Group those single-employer teams by the organisation that controls them.",
        "Plot one bar per organisation — its height is how many teams it solely controls.",
    ],
    "single_employer_repos_by_org": [
        "For each repository, take the people holding the selected role there (the tabs pick maintainer or committer).",
        "Map each to an organisation via the affiliations file (same resolution as the other org charts).",
        (
            "Flag a repo 'single-employer' when every resolved holder shares the same organisation "
            "(at least two such holders, and no independents)."
        ),
        "Group those single-employer repos by the organisation that holds them.",
        "Plot one bar per organisation — its height is how many repos it solely holds.",
    ],
    "single_employer_repos_by_org_committers": [
        "Same construction over each repository's committers — people with write access there and no maintainer seat anywhere.",
        "Repos where unmapped committers outnumber resolved ones are never flagged, so thin curation under-counts rather than over-claims.",
    ],
    "repo_affiliation_composition": [
        "For each repository, take the people holding the selected role there (the tabs pick maintainer or committer).",
        "Map each to an organisation via the affiliations file.",
        (
            "Count holders per organisation within the repo; the largest employers across all repos get their "
            "own colour, the rest pool into 'Other orgs', and solo/unmapped holders show as "
            "'Independent'/'Unknown'."
        ),
        (
            "Normalise each repo's counts to 100% and stack them into one bar, ordered most-concentrated first "
            "(by the largest single employer's share); ties are grouped by the leading organisation's colour."
        ),
        (
            "A dashed line marks 50%: a segment past it means one employer holds the majority. Single-colour "
            "bars are single-employer repos; multi-colour bars are cross-org."
        ),
    ],
    "repo_affiliation_composition_committers": [
        "Same construction over each repository's committers, so only repos that grant committer appear.",
        (
            "Compare a repo's two bars: a single-colour maintainer bar beside a multi-colour committer bar is "
            "a concentrated top with a diverse bench underneath it."
        ),
    ],
    "team_affiliation_composition": [
        "For each governance team, take its members.",
        "Map each member to an organisation via the affiliations file.",
        (
            "Count members per organisation (top employers coloured individually, the rest as 'Other orgs', plus "
            "'Independent' and 'Unknown')."
        ),
        (
            "Normalise each team's counts to 100% and stack into one bar, ordered most-concentrated first with "
            "same-concentration teams grouped by their leading organisation's colour; only teams with at least "
            "four resolved members are shown (the full set is in the team-concentration table)."
        ),
        (
            "A dashed line marks 50%: a segment past it means one employer holds the majority. Single-colour "
            "bars are employer-controlled teams; multi-colour bars are cross-org."
        ),
    ],
}

# The committer and triage networks are the same construction over a different
# role, so they share the maintainer network's steps rather than restating them.
CHART_METHODOLOGY["committer_network"] = CHART_METHODOLOGY["maintainer_network"]
CHART_METHODOLOGY["triage_network"] = CHART_METHODOLOGY["maintainer_network"]
