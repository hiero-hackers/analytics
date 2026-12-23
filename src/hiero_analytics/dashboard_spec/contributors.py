"""Contributors — the people and their activity.

The community-focused family: who contributes, how activity moves month to
month, and how repositories connect through shared people. Authority, coverage
risk, and employer concentration live in the governance family. Pure data; see
the package __init__ for assembly.
"""

from __future__ import annotations

from hiero_analytics.dashboard_spec.columns import Column
from hiero_analytics.dashboard_spec.glossary import glossary_of
from hiero_analytics.dashboard_spec.interactive import (
    ACTIVITY_HEATMAP_SOURCES,
    CONTRIBUTOR_HEATMAP,
    CONTRIBUTOR_NETWORK,
    OVERVIEW_SOURCES,
    REPO_GROWTH_SOURCES,
)

# One line under the tab's title saying what the tab is for.
SUMMARY = "Explore the people behind Hiero. Follow contribution activity, collaboration, and community growth."

CHART_MACRO = {
    "name": "Contributors",
    "charts": {
        # "*": org-independent — these cards render for any org whose pipelines
        # produced the files (missing variants drop out per org).
        "*": [
            {
                "id": "contributor-network",
                "title": "Contributor network",
                "group": "Activity & networks",
                "description": (
                    "The widest view of how work connects the ecosystem: each bubble is a repository "
                    "sized by its active contributors, and two repos are linked when they share "
                    "contributors (thicker = more). Colour = repository type. Per-role versions "
                    "(maintainers, committers, triage) live in the Governance tab. Click to enlarge."
                ),
                "variants": [("Repositories linked by shared contributors", "all_network")],
                "sources": {"all_network": CONTRIBUTOR_NETWORK},
            },
            {
                "id": "activity-heatmap",
                "title": "Contributor activity heatmap",
                "group": "Activity & networks",
                "description": (
                    "Weighted monthly activity for the most active contributors over the last six "
                    "months (greener = more active that month)."
                ),
                "variants": [("Activity heatmap", "contributor_activity_heatmap")],
                "sources": {"contributor_activity_heatmap": CONTRIBUTOR_HEATMAP},
            },
            {
                "id": "repo-growth",
                "title": "Repository growth",
                "group": "Activity & networks",
                "description": (
                    "How quickly the organisation is creating new repositories. The monthly view shows "
                    "new repos per month; the cumulative view shows the total repo count over time. Data "
                    "comes from each repository's createdAt timestamp."
                ),
                "variants": [
                    ("New repos per month", "repos_created_per_month"),
                    ("Cumulative repo count", "cumulative_repo_count"),
                ],
                "sources": REPO_GROWTH_SOURCES,
            },
        ],
        # "@governed": governed orgs run the affiliation pipeline.
        "@governed": [
            {
                "id": "activity-heatmap",
                "title": "Activity heatmaps",
                "group": "Activity & networks",
                "slideshow": True,
                "description": (
                    "Weighted monthly activity over the last six months (stronger colour = more active). Slide "
                    "through the same activity zooming steadily out — from each individual contributor, "
                    "to their governance team, to their employer, and finally to the repositories the "
                    "work lands in. For employer concentration and authority risk, see the Governance tab."
                ),
                "variants": [
                    ("By contributor", "contributor_activity_heatmap"),
                    ("By team", "team_activity_heatmap"),
                    ("By organisation", "org_activity_heatmap"),
                    ("By repository", "repo_activity_heatmap"),
                ],
                "sources": ACTIVITY_HEATMAP_SOURCES,
            },
        ],
        # "@org_overview": the orgs whose composition is worth a card of its own.
        "@org_overview": [
            {
                "id": "org-overview",
                "sources": OVERVIEW_SOURCES,
                "title": "Organization overview (org-wide)",
                "group": "Org overview",
                "description": (
                    "Org-wide view: repositories ranked by contributor count, "
                    "the language mix across repos, and how many repos pushed in the last 30 days."
                ),
                "variants": [
                    ("Top repositories by contributors", "contributor_counts"),
                    ("Programming languages", "language_distribution"),
                    ("Repository push activity (30d)", "push_activity"),
                ],
            },
        ],
    },
}

# Shared across all three responsiveness tables so the units and denominators
# cannot drift between the overall, repository, and monthly views.
_PR_WAIT_COLUMNS = [
    Column(
        "observed_prs",
        "Observed PRs",
        format="number",
        description="Distinct PRs with dated activity, excluding known bot authors.",
    ),
    Column(
        "merged_prs",
        "Observed merged PRs",
        format="number",
        description="Distinct PRs with recorded merge evidence; known bot authors are excluded.",
    ),
    Column(
        "timed_merged_prs",
        "Timed merged PRs",
        format="number",
        description="Merged PRs with reliable creation and merge evidence.",
    ),
    Column(
        "eligible_prs",
        "Eligible PRs",
        format="number",
        description="PRs with a known human author and reliable creation evidence; any observed merge must be consistent.",
    ),
    Column(
        "incomplete_prs",
        "Incomplete PRs",
        format="number",
        description="Observed PRs excluded from timing because lifecycle evidence is missing or conflicting.",
    ),
    Column(
        "reviewed_prs",
        "Reviewed PRs",
        format="number",
        description=(
            "Eligible PRs with a human approval or changes requested (including later-dismissed reviews) "
            "before or at merge, if merged."
        ),
    ),
    Column(
        "unreviewed_prs",
        "No feedback observed",
        format="number",
        description="Eligible PRs with no qualifying review observed; includes PRs closed without feedback.",
    ),
    Column(
        "reviewed_share",
        "Reviewed share",
        format="percent",
        description="Reviewed PRs divided by eligible PRs; blank if none are eligible.",
    ),
    Column(
        "median_hours_to_first_review",
        "Median time to first review (hours)",
        format="number",
        description="Median elapsed hours from creation to first qualifying review, among reviewed PRs.",
    ),
    Column(
        "p90_hours_to_first_review",
        "90th percentile time to first review (hours)",
        format="number",
        description="90th percentile elapsed hours to first qualifying review; blank with fewer than 10 reviewed PRs.",
    ),
    Column(
        "median_hours_to_merge",
        "Median time to merge (hours)",
        format="number",
        description="Median elapsed hours between creation and merge, among timed merged PRs.",
    ),
    Column(
        "p90_hours_to_merge",
        "90th percentile time to merge (hours)",
        format="number",
        description="90th percentile elapsed hours to merge; blank with fewer than 10 timed merged PRs.",
    ),
]
_PR_WAIT_NOTE = (
    "PRs grouped by creation date (UTC). Feedback means a human approval or changes requested, "
    "even if later dismissed. "
    "Recent PRs may still be waiting; review waits use reviewed PRs only, and merge waits use timed merged PRs."
)

# Each section: which CSV it reads and how to render it. Sections appear only when
# their CSV exists and is non-empty.
SECTION_SPECS = [
    {
        "id": "profiles",
        "file": "contributor_activity_profiles.csv",
        "periods": True,
        "title": "All contributors",
        "description": "Every contributor's org-wide activity in the selected period, most recently active first.",
        "columns": [
            Column(
                "contributor",
                "Contributor",
                description="The unique identifier for each person tracked on this dashboard, usually their GitHub login.",
            ),
            Column(
                "prs_opened",
                "PRs opened",
                format="number",
                description="Pull requests opened by this contributor. Used to measure contribution volume.",
            ),
            Column(
                "reviews_given",
                "Reviews",
                format="number",
                description="Pull request reviews submitted by this contributor. Highlights code review activity.",
            ),
            Column(
                "merges_done",
                "Merges",
                format="number",
                description="Merged pull requests by this contributor. Tracks contribution volume through merged work.",
            ),
            Column(
                "issues_opened",
                "Issues opened",
                format="number",
                description="Issues opened by this contributor. Shows how actively they file and track bugs or feature requests.",
            ),
            Column(
                "labels_applied",
                "Labels applied",
                format="number",
                description="Labels applied by this contributor across repositories. Indicates their involvement in code ownership or triage.",
            ),
            Column(
                "repos_touched",
                "Repositories touched",
                format="number",
                description="Distinct repositories this contributor has committed to. Shows the breadth of their impact across the codebase.",
            ),
            Column(
                "last_active",
                "Last active",
                format="date",
                description="The most recent date this contributor had any tracked activity. Used to measure ongoing engagement.",
            ),
        ],
    },
    {
        "id": "prwaits",
        "file": "pr_responsiveness.csv",
        "periods": True,
        "title": "PR responsiveness (organisation)",
        "description": _PR_WAIT_NOTE,
        "columns": _PR_WAIT_COLUMNS,
    },
    {
        "id": "prwaitsrepo",
        "file": "pr_responsiveness_by_repo.csv",
        "periods": True,
        "title": "PR responsiveness by repository",
        "description": "Compare repositories using the sample counts alongside the timing estimates. " + _PR_WAIT_NOTE,
        "columns": [Column("repo", "Repo"), *_PR_WAIT_COLUMNS],
    },
    {
        "id": "prwaitsmonthly",
        "file": "pr_responsiveness_monthly.csv",
        "title": "Monthly PR responsiveness",
        "description": _PR_WAIT_NOTE,
        "columns": [Column("month", "Month"), *_PR_WAIT_COLUMNS],
    },
    {
        "id": "bot-suspects",
        "file": "bot_suspects.csv",
        "title": "Bot suspects (review)",
        "description": (
            "Contributor logins is_bot_login() does not exclude, but that trip a weaker automation "
            "signal — one of 'automation', 'actions', 'service', 'auto', 'svc', 'ci', or 'bot' "
            "appearing as a whole segment of the login (e.g. 'hiero-automation'), never glued onto "
            "a longer word. These stay counted as people everywhere else on this dashboard; a "
            "maintainer confirming one is automation adds it to BOT_LOGINS, confirming one is a "
            "real person adds it to bot_suspect_dismissals.yaml so it stops reappearing. False "
            "positives can still happen (a login segment that just happens to be 'ci', say) but "
            "should be rare."
        ),
        "columns": [
            Column(
                "login",
                "Login",
                description="The unique GitHub login identifying a contributor. Used to track all activity attributed to this person.",
            ),
            Column(
                "signal",
                "Signal matched",
                description="A weak automation signal found in the login. Triggers bot suspects review: matches patterns like 'automation', 'actions', 'service', 'auto', 'svc', 'ci', or 'bot' as a whole segment.",
            ),
        ],
    },
]

# This tab's "how to read this": only the columns the contributor tables show.
GLOSSARY = glossary_of(
    (
        "contributor / account / member / user",
        "issues opened / issues",
        "labels applied / labels",
        "PRs opened / PRs",
        "repositories touched / repos",
        "reviews",
        "merges",
        "signal matched",
        "last active",
        "login",
        "observed PRs",
        "observed merged PRs",
        "timed merged PRs",
        "eligible PRs",
        "incomplete PRs",
        "reviewed PRs",
        "No feedback observed",
        "reviewed share",
        "median time to first review (hours)",
        "90th percentile time to first review (hours)",
        "median time to merge (hours)",
        "90th percentile time to merge (hours)",
        "month",
    ),
    note=(
        "Tabbed activity tables use the selected period; the all-time columns are cumulative. Tracked "
        "activities are opening PRs/issues, reviewing, merging, and labeling — comments and reactions "
        "are not counted. " + _PR_WAIT_NOTE + " First-time contributor cohorts are not reported because "
        "the activity history cannot establish them reliably."
    ),
)

SECTION_GROUPS = [
    # Chart-only groups first: the org-wide overview (extra orgs only), then
    # the network and heatmap cards; the per-person table closes the tab.
    ("Org overview", []),
    ("Activity & networks", []),
    ("PR review responsiveness", ["prwaits", "prwaitsrepo", "prwaitsmonthly"]),
    # The full per-person list.
    ("All contributors", ["profiles"]),
    ("Bot suspects (review)", ["bot-suspects"]),
]
SECTION_ORDER = [sid for _name, ids in SECTION_GROUPS for sid in ids]
SECTION_GROUP_OF = {sid: name for name, ids in SECTION_GROUPS for sid in ids}

WIDE_CHARTS: set[str] = set()

# Full-row charts: few categories but a long legend, or a panoramic timeline —
# they span the row scaled to fit rather than scrolling like WIDE_CHARTS.
FULL_ROW_CHARTS: set[str] = set()

# "How to read this" notes, keyed by chart filename. These describe how to read the
# chart (its encoding and window) — never the current data values — so they stay
# accurate across every refresh. A chart with no entry here simply shows no note.
CHART_NOTES = {
    "all_network": "Each bubble is a repository, sized by its active contributors; two repos are linked when they "
    "share contributors. Bubble colour is the repo's category; the link threshold scales with org size.",
    "contributor_activity_heatmap": "Rows are the 25 busiest contributors over the last six months; columns are those months. The "
    "colour and number in each cell are a weighted activity score (issues ×2, reviews ×3, PRs opened "
    "×3, merges ×2) for that month — darker blue = more active. Bots are excluded.",
    "org_activity_heatmap": "Rows are organisations, columns are the last six months; each cell is that org's people's "
    "weighted activity that month (issues ×2, reviews ×3, PRs opened ×3, merges ×2) — darker blue = "
    "more active. It shows which employers carry the work over time, the activity counterpart to the "
    "head-count chart. Bots and contributors not mapped to an organisation are excluded.",
    "team_activity_heatmap": "Rows are governance teams, columns are the last six months; each cell is the weighted activity of "
    "the team's members that month (same weights as the other heatmaps). A contributor on several teams "
    "counts toward each, so team totals overlap — this measures each team's activity, not a partition. "
    "The 25 busiest teams are shown; bots are excluded.",
    "repo_activity_heatmap": "Rows are repositories, columns are the last six months; each cell is the repo's weighted activity "
    "that month (issues ×2, reviews ×3, PRs opened ×3, merges ×2) — darker blue = more active. Aggregated "
    "straight from the events, so each counts once. The 25 busiest repositories are shown; bots are "
    "excluded.",
    "contributor_counts": "Repositories ranked by distinct contributors over the last six months; bar height is the "
    "number of unique contributors. The chart and its CSV hold every "
    "repository.",
    "language_distribution": "How many repositories use each primary language (current snapshot). Repositories with no "
    "detected language are grouped as 'Unknown'.",
    "push_activity": "The share of repositories that received a push in the last 30 days (active) versus those that "
    "did not (inactive).",
    "repos_created_per_month": "The monthly count of new repositories created in the organisation. "
    "Zero-creation months are shown as 0 so the full timeline is visible.",
    "cumulative_repo_count": "The running total of repositories over time. "
    "Flat stretches mean no new repos were created; steps up mark creation months.",
}

# Step-by-step "how this was built" methodology, keyed by chart filename. Shown as
# an expandable list in the zoom (lightbox) view, under the short note. Like the
# notes these describe the method, never the current values, so they stay accurate.
# A chart with no entry simply shows no methodology block.
CHART_METHODOLOGY = {
    "all_network": [
        (
            "Take every tracked contributor activity (PRs opened, reviews, merges, issues, labels) and "
            "reduce it to which people were active in which repositories."
        ),
        "Make each repository a node, sized by how many contributors it has.",
        (
            "Link two repositories when they share contributors; the link's thickness is how many they "
            "share. Links use all contributors, active or not, so latent structure shows even in a quiet "
            "period."
        ),
        (
            "Thin the links with a minimum-shared threshold that scales with the number of repositories, "
            "so a dense organisation stays readable rather than becoming a hairball."
        ),
    ],
    "contributor_counts": [
        "Take the organisation's contributor activity records.",
        "Count the distinct contributors active in each repository.",
        "Rank the repositories by that count; the chart and the CSV keep them all.",
    ],
    "language_distribution": [
        "List the organisation's repositories and read GitHub's primary-language field for each.",
        (
            "Count repositories per language. This is GitHub's own per-repository classification — one "
            "language per repository, not a line-count breakdown."
        ),
    ],
    "push_activity": [
        "List the organisation's repositories with their last-push timestamp.",
        "Classify each repository by whether it received a push in the last 30 days.",
        "Count repositories in each state. Pushes are counted, not merged PRs.",
    ],
    "contributor_activity_heatmap": [
        (
            "Take every tracked event in the last six months — issues opened, PRs opened, reviews, merges — "
            "excluding bots."
        ),
        ("Weight each event (issues ×2, reviews ×3, PRs opened ×3, merges ×2) and bucket it by the month it happened."),
        "Sum the weighted score per contributor per month.",
        "Rank contributors by their six-month total and keep the top 25.",
        "Colour each cell by its monthly score (greener = more active).",
    ],
    "org_activity_heatmap": [
        "Start from the contributor activity matrix (weighted monthly scores, bots excluded).",
        "Map each contributor to an organisation via the affiliations file; drop those with no organisation.",
        "Sum the contributors' monthly scores within each organisation.",
        "Rank organisations by total and colour each cell by its monthly score.",
    ],
    "team_activity_heatmap": [
        "Start from the contributor activity matrix (weighted monthly scores, bots excluded).",
        "For each governance team, add up the monthly scores of its members.",
        (
            "A contributor on several teams counts toward each, so team totals overlap — this measures each "
            "team's activity, not a partition."
        ),
        "Rank teams by total, show the busiest 25, and colour each cell by its monthly score.",
    ],
    "repo_activity_heatmap": [
        "Take every tracked event in the last six months (bots excluded), keyed by the repository it occurred in.",
        "Weight each event (issues ×2, reviews ×3, PRs opened ×3, merges ×2) and bucket by month.",
        "Sum the weighted score per repository per month — each event counts once.",
        "Rank repositories by total, show the busiest 25, and colour each cell by its monthly score.",
    ],
    "repos_created_per_month": [
        "Fetch every repository in the organisation via the GitHub GraphQL API.",
        "Extract each repository's createdAt timestamp and bucket it by calendar month.",
        "Count repos created per month; months with zero creations are filled in so the timeline is continuous.",
        "The peak month and the latest month are annotated on the chart.",
    ],
    "cumulative_repo_count": [
        "Start from the same monthly creation counts as the per-month chart.",
        "Compute the running total (cumulative sum) so each month shows the total number of repos that existed by that point.",
        "The latest month and its total are annotated on the chart.",
    ],
}
