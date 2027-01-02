"""End-to-end output contract: pipelines must produce what the dashboard spec lists.

Runs the entire default pipeline run (plus the extra-org contributor pass and the
data API emit) against synthetic fetch results, into a temporary outputs tree,
then asserts the producer↔spec contract in both directions:

- every CSV a table section lists (including derived period variants) exists;
- every chart PNG a macro lists exists (except charts owned by CLI-only
  pipelines, which the default run legitimately does not execute);
- every org-level CSV/PNG actually produced is either listed by the spec or
  explicitly accounted for below.

Without this, a renamed pipeline output fails *silently*: the web dashboard
skips missing PNGs, renders blank cells for renamed CSV columns, and drops
metric tiles — all with zero test failures. Here the drift fails loudly instead.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import hiero_analytics.config.orgs as org_registry
import hiero_analytics.config.paths as paths
import hiero_analytics.pipelines._shared as shared_mod
import hiero_analytics.pipelines.affiliation as affiliation_mod
import hiero_analytics.pipelines.ci_health as ci_health_mod
import hiero_analytics.pipelines.codeowner_and_runner as codeowner_mod
import hiero_analytics.pipelines.contributor_activity as activity_mod
import hiero_analytics.pipelines.contributor_heatmap as heatmap_mod
import hiero_analytics.pipelines.contributor_profiles as profiles_mod
import hiero_analytics.pipelines.difficulty as difficulty_mod
import hiero_analytics.pipelines.difficulty_over_time as difficulty_time_mod
import hiero_analytics.pipelines.entity_activity as entity_mod
import hiero_analytics.pipelines.hip_implementation as hip_mod
import hiero_analytics.pipelines.maintainer_pipeline as maintainer_mod
import hiero_analytics.pipelines.onboarding as onboarding_mod
import hiero_analytics.pipelines.org_overview as overview_mod
import hiero_analytics.pipelines.pr_responsiveness as responsiveness_mod
import hiero_analytics.pipelines.releases as releases_mod
import hiero_analytics.pipelines.role_coverage as role_coverage_mod
import hiero_analytics.pipelines.run_all as run_all
import hiero_analytics.pipelines.scorecard as scorecard_mod
from hiero_analytics.analysis.ci_health_types import CheckResult
from hiero_analytics.dashboard_spec import CHART_MACROS, TABLE_FAMILIES, table_variants
from hiero_analytics.dashboard_spec import entities as entity_spec
from hiero_analytics.dashboard_spec._assembly import chart_specs_for_org
from hiero_analytics.data_sources import sbom as sbom_source
from hiero_analytics.data_sources.github_ingest.ci_health import CIHealthRecord
from hiero_analytics.data_sources.models import (
    CodeOwnersRecord,
    ContributorActivityRecord,
    DependencyManifestRecord,
    HipReferenceRecord,
    HipSpecRecord,
    IssueRecord,
    IssueTimelineEventRecord,
    PullRequestDifficultyRecord,
    ReleaseRecord,
    RepositoryRecord,
    RunnerRecord,
    SbomCoverageRecord,
    ScorecardRecord,
)
from hiero_analytics.domain.periods import ACTIVITY_PERIODS
from hiero_analytics.export.columns import column_key

# Every table section across the table-bearing macros (Contributors, Governance),
# flattened through its role variants: a variant the dashboard renders as a tab
# is still its own produced CSV with its own id, columns and API document, so it
# has to face the same production/coverage/orphan checks a top-level section does.
ALL_SECTION_SPECS = [
    variant for family in TABLE_FAMILIES.values() for spec in family.SECTION_SPECS for variant in table_variants(spec)
]

PRIMARY = "hiero-ledger"
# A synthetic roster around the real primary org: one governed extra org (so the
# governance pipelines must run for an org that is not primary) and one plain
# extra org with the org-overview capability. Nothing here names a real extra
# org, so registering one in config/orgs.py never edits this test.
GOVERNED_EXTRA = "governed-org"
PLAIN_EXTRA = "plain-org"
EXTRA_ORGS = (GOVERNED_EXTRA, PLAIN_EXTRA)
_NOW = datetime.now(UTC)

# Chart cards owned by CLI-only pipelines: the default run legitimately does
# not produce their datasets, so existence is not asserted here.
CLI_ONLY_CHART_CARDS = {"discord"}

# Org-level artifacts pipelines produce that the dashboard spec deliberately
# does not list: companion tables behind a chart or KPI tile (read through a
# chart source or a tile loader rather than a table section) and
# non-dashboard reports.
CHART_COMPANION_CSVS = {
    "ci_health_checks.csv",  # long-format CI health findings behind the CI health matrix
    "difficulty_distribution.csv",  # base of the shared-period variants (_7d/_30d/_365d) derived below
    "maintainer_activity_events.csv",  # event-level source behind the maintainer pipeline tables
    "gfi_completers.csv",  # Contributors-tab KPI tile source (completed-a-GFI %)
    "org_runner_status.csv",  # per-repo runner detail behind the org runner summary
    "hip_repo_activity.csv",  # long-format source of the coverage matrix (wide CSV embeds in the page)
    "hip_summary.csv",  # per-HIP ledger data behind the funnel, process checks, and matrix (no table dup)
    "hip_process_checks.csv",  # HIP-1 conformance findings; data artifact only, no dashboard table
}


# ---------------------------------------------------------------------------
# Synthetic fetch results (one coherent scenario shared by every pipeline)
# ---------------------------------------------------------------------------


def _activity(repo: str, actor: str, activity_type: str, days_ago: int, number: int, target_author: str | None = None):
    return ContributorActivityRecord(
        repo=repo,
        activity_type=activity_type,
        actor=actor,
        occurred_at=_NOW - timedelta(days=days_ago),
        target_type="pull_request" if "pull" in activity_type else "issue",
        target_number=number,
        target_author=target_author or actor,
    )


def _label_event(repo: str, number: int, label: str, days_ago: int, actor: str = "alice", event: str = "labeled"):
    return IssueTimelineEventRecord(
        repo=repo,
        issue_number=number,
        event_type=event,
        occurred_at=_NOW - timedelta(days=days_ago),
        label=label,
        actor=actor,
    )


def _issue(repo: str, number: int, labels: list[str], days_ago: int, state: str = "OPEN"):
    return IssueRecord(
        repo=repo,
        number=number,
        title=f"Issue {number}",
        state=state,
        created_at=_NOW - timedelta(days=days_ago),
        closed_at=None,
        labels=labels,
    )


def _pr(repo: str, number: int, author: str, labels: list[str], merged_days_ago: int):
    merged = _NOW - timedelta(days=merged_days_ago)
    return PullRequestDifficultyRecord(
        repo=repo,
        pr_number=number,
        pr_created_at=merged - timedelta(days=3),
        pr_merged_at=merged,
        pr_additions=10,
        pr_deletions=2,
        pr_changed_files=2,
        issue_number=number * 10,
        issue_labels=labels,
        author=author,
    )


def _repo(org: str, name: str, language: str | None = "Python"):
    return RepositoryRecord(
        full_name=f"{org}/{name}",
        name=name,
        owner=org,
        created_at=_NOW - timedelta(days=120),
        pushed_at=_NOW - timedelta(days=3),
        language=language,
    )


def _org_activity(org: str) -> list[ContributorActivityRecord]:
    """Activity spanning two repos and several actors, recent and stale."""
    repo_a, repo_b = f"{org}/sdk-python", f"{org}/sdk-java"
    records = []
    number = 1
    for days_ago in (2, 5, 10, 40, 200):
        for actor, target in (
            ("alice", "bob"),
            ("bob", "alice"),
            ("carol", "alice"),
            ("dave", "erin"),
            ("erin", "dave"),
        ):
            records.append(_activity(repo_a, actor, "authored_pull_request", days_ago, number))
            records.append(_activity(repo_a, actor, "reviewed_pull_request", days_ago, number + 1, target))
            records.append(_activity(repo_a, actor, "merged_pull_request", days_ago, number + 2, target))
            records.append(_activity(repo_b, actor, "authored_issue", days_ago, number + 3))
            number += 4
    # A complete lifecycle and an automated merge are needed to exercise
    # the responsiveness join, alongside the unmatched events above.
    records.extend(
        [
            _activity(repo_a, "alice", "authored_pull_request", 10, number),
            _activity(repo_a, "bob", "reviewed_pull_request", 3, number, "alice"),
            _activity(repo_a, "github-actions", "merged_pull_request", 2, number, "alice"),
        ]
    )
    return records


GOVERNANCE = {
    "teams": [
        {"name": "sdk-python-maintainers", "maintainers": ["alice"], "members": ["bob"]},
        {"name": "sdk-java-maintainers", "maintainers": ["carol"], "members": ["dave"]},
        {"name": "tsc", "maintainers": [], "members": ["alice", "carol"]},
        # Five resolved, recently active members so the team-composition charts
        # (which need >= 4 resolved members) render in both All and Active views.
        {"name": "core", "maintainers": [], "members": ["alice", "bob", "carol", "dave", "erin"]},
        # Write- and triage-permission teams so the committer and triage role
        # networks (Governance tab) have holders to render. frank and grace hold
        # write and nothing higher, so the committer role tab on the
        # organisation-diversity card has a population of its own.
        {"name": "sdk-devs", "maintainers": [], "members": ["bob", "dave", "frank", "grace"]},
        {"name": "triagers", "maintainers": [], "members": ["erin"]},
    ],
    "repositories": [
        {
            "name": "sdk-python",
            "teams": {"sdk-python-maintainers": "maintain", "sdk-devs": "write", "triagers": "triage"},
        },
        {"name": "sdk-java", "teams": {"sdk-java-maintainers": "maintain", "sdk-devs": "write"}},
    ],
}

AFFILIATIONS = {
    "alice": "Acme Corp",
    "bob": "Acme Corp",
    "carol": "Independent",
    "dave": "Beta LLC",
    "erin": "Acme Corp",
    "frank": "Acme Corp",
    "grace": "Acme Corp",
}

ISSUES = [
    _issue(f"{PRIMARY}/sdk-python", 1, ["good first issue"], days_ago=5),
    _issue(f"{PRIMARY}/sdk-python", 2, ["beginner"], days_ago=10),
    _issue(f"{PRIMARY}/sdk-java", 3, ["advanced"], days_ago=15),
    _issue(f"{PRIMARY}/sdk-java", 4, [], days_ago=3),
]

TIMELINE = [
    _label_event(f"{PRIMARY}/sdk-python", 1, "good first issue", days_ago=5),
    _label_event(f"{PRIMARY}/sdk-python", 2, "beginner", days_ago=10),
    _label_event(f"{PRIMARY}/sdk-java", 3, "advanced", days_ago=15),
]

REPO_ISSUES = [_issue(f"{PRIMARY}/hiero-sdk-python", n, ["good first issue"], days_ago=60 - n * 7) for n in range(1, 6)]

REPO_PRS = [
    _pr(f"{PRIMARY}/hiero-sdk-python", n, "alice" if n % 2 else "bob", ["good first issue"], merged_days_ago=50 - n * 7)
    for n in range(1, 6)
]

# One repo with releases (including a prerelease), one deliberately with none —
# the second is what exercises the honest-denominator staleness join.
RELEASES = [
    ReleaseRecord(
        repo=f"{PRIMARY}/sdk-python",
        tag_name="v1.0.0",
        name="v1.0.0",
        published_at=_NOW - timedelta(days=200),
        is_prerelease=False,
    ),
    ReleaseRecord(
        repo=f"{PRIMARY}/sdk-python",
        tag_name="v1.1.0-rc1",
        name="v1.1.0-rc1",
        published_at=_NOW - timedelta(days=10),
        is_prerelease=True,
    ),
    ReleaseRecord(
        # Within the last 7 days so every period-tab variant of the release
        # timeline chart (Week/1 month/1 year/Last 18 months) actually renders.
        repo=f"{PRIMARY}/sdk-python",
        tag_name="v1.1.0",
        name="v1.1.0",
        published_at=_NOW - timedelta(days=2),
        is_prerelease=False,
    ),
]


def _hip_spec(number: int, status: str, created: str) -> HipSpecRecord:
    return HipSpecRecord(
        number=number,
        title=f"Spec {number}",
        status=status,
        category="Service",
        hip_type="Standards Track",
        created=created,
        updated="",
        updated_at=_NOW,
    )


def _hip_ref(repo: str, pr_number: int, hip: int | None, state: str = "MERGED") -> HipReferenceRecord:
    return HipReferenceRecord(
        repo=repo,
        pr_number=pr_number,
        pr_title=f"PR {pr_number}",
        pr_state=state,
        pr_created_at=_NOW,
        pr_merged_at=_NOW if state == "MERGED" else None,
        hip=hip,
        match_sources="title" if hip is not None else "",
        snippet=f"HIP-{hip}" if hip is not None else "",
        author="alice",
        updated_at=_NOW,
    )


# Recent spec with merged PRs in two SDKs (drives the coverage matrix + both
# charts), an accepted spec with no activity (drives the attention list), and
# an unknown-number mention (drives the review table).
HIP_SPECS = [
    _hip_spec(551, "Final", f"{_NOW.year}-01-01"),
    _hip_spec(904, "Approved", f"{_NOW.year}-01-01"),
    _hip_spec(173, "Accepted", "2021-10-18"),
]

HIP_REFS = [
    _hip_ref(f"{PRIMARY}/hiero-sdk-python", 1, 551),
    _hip_ref(f"{PRIMARY}/hiero-sdk-java", 2, 551),
    _hip_ref(f"{PRIMARY}/hiero-sdk-java", 3, 904, state="OPEN"),
    _hip_ref(f"{PRIMARY}/hiero-sdk-python", 4, None),
    _hip_ref(f"{PRIMARY}/hiero-sdk-python", 5, 9999),
]


# ---------------------------------------------------------------------------
# The full run, once per module
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def outputs_root(tmp_path_factory) -> Path:
    """Run every default pipeline + the data API emit into a temp outputs tree."""
    root = tmp_path_factory.mktemp("outputs")
    mp = pytest.MonkeyPatch()
    try:
        # Redirect the whole output tree; ensure_* helpers read these at call time.
        mp.setattr(paths, "OUTPUTS_DIR", root)
        mp.setattr(paths, "DATA_DIR", root / "data")
        mp.setattr(paths, "ORG_DATA_DIR", root / "data" / "org")
        mp.setattr(paths, "REPO_DATA_DIR", root / "data" / "repo")
        mp.setattr(paths, "DATASETS_DIR", root / "data" / "datasets")

        # Fetch-layer stubs, per pipeline namespace.
        for mod in (difficulty_mod, difficulty_time_mod):
            mp.setattr(mod, "fetch_org_issues_graphql", lambda _c, **_k: ISSUES)
        mp.setattr(onboarding_mod, "fetch_repo_issues_graphql", lambda _c, **_k: REPO_ISSUES)
        mp.setattr(onboarding_mod, "fetch_repo_merged_pr_difficulty_graphql", lambda _c, **_k: REPO_PRS)
        mp.setattr(profiles_mod, "fetch_repo_merged_pr_difficulty_graphql", lambda _c, **_k: REPO_PRS)
        mp.setattr(activity_mod, "fetch_org_merged_pr_difficulty_graphql", lambda _c, _org, **_k: REPO_PRS)
        mp.setattr(maintainer_mod, "fetch_governance_history", lambda *_a, **_k: None)
        for mod in (maintainer_mod, heatmap_mod, role_coverage_mod, affiliation_mod):
            mp.setattr(mod, "fetch_governance_config", lambda *_a, **_k: GOVERNANCE)
        for mod in (
            maintainer_mod,
            heatmap_mod,
            role_coverage_mod,
            affiliation_mod,
            activity_mod,
            entity_mod,
            overview_mod,
            responsiveness_mod,
        ):
            mp.setattr(mod, "load_contributor_activity", lambda _c, org: _org_activity(org))
        # Every label-event consumer now reads the one shared dataset, so they
        # all stub the same helper (difficulty passes max_workers too).
        for mod in (
            role_coverage_mod,
            activity_mod,
            entity_mod,
            difficulty_mod,
            difficulty_time_mod,
        ):
            mp.setattr(mod, "load_issue_label_events", lambda _c, _org, **_k: TIMELINE)
        mp.setattr(affiliation_mod, "load_affiliations", lambda: AFFILIATIONS)
        mp.setattr(affiliation_mod, "load_manual_logins", set)
        mp.setattr(
            sbom_source, "fetch_org_repos_graphql", lambda _c, org: [_repo(org, "sdk-python"), _repo(org, "sdk-java")]
        )
        mp.setattr(
            sbom_source,
            "fetch_org_sbom_data",
            lambda _c, _org, names: (
                [SbomCoverageRecord(repo=repo, status="ok", package_count=1) for repo in names],
                [
                    DependencyManifestRecord(repo=repo, package_name="example", ecosystem="pypi", version="01")
                    for repo in names
                ],
            ),
        )
        mp.setattr(
            shared_mod, "fetch_org_repos_graphql", lambda _c, org: [_repo(org, "sdk-python"), _repo(org, "sdk-java")]
        )
        mp.setattr(
            scorecard_mod,
            "fetch_repo_scorecard",
            lambda name, **_kwargs: ScorecardRecord(
                repo=name, score=7.5, checks={"Maintained": 10, "Code-Review": 8}, date=_NOW
            ),
        )
        mp.setattr(
            ci_health_mod,
            "fetch_repo_ci_health_graphql",
            lambda _c, _owner, _repo: CIHealthRecord(
                workflows=[
                    {
                        "name": "ci.yml",
                        "text": "uses: actions/checkout@v4",
                    }
                ],
                has_wiki_enabled=False,
                has_issues_enabled=True,
                has_discussions_enabled=False,
                has_projects_enabled=False,
                web_commit_signoff_required=True,
                root_entries=["package.json"],
                dependabot_config=None,
            ),
        )
        mp.setattr(
            ci_health_mod,
            "check_actions_sha_pinned",
            lambda _workflows: CheckResult(
                check="actions_sha_pinned",
                band="actions",
                status="fail",
                evidence=(
                    "Found 1 GitHub Actions reference(s) that are not pinned to a full commit SHA: actions/checkout@v4"
                ),
                location=".github/workflows/ci.yml",
            ),
        )
        mp.setattr(
            ci_health_mod,
            "check_explicit_permissions",
            lambda _workflows: CheckResult(
                check="explicit_permissions",
                band="permissions",
                status="fail",
                evidence=("Found 1 workflow(s) without an explicit permissions declaration: ci.yml"),
                location=".github/workflows/ci.yml",
            ),
        )
        mp.setattr(
            codeowner_mod,
            "get_codeowners_for_repos",
            lambda _c, _org, repos: [CodeOwnersRecord(repo=r.name, status=i % 2 == 0) for i, r in enumerate(repos)],
        )
        mp.setattr(
            codeowner_mod,
            "get_workflow_for_repos",
            lambda _c, _org, repos: [
                RunnerRecord(
                    repo=r.name,
                    workflow_file="ci.yml",
                    job_name="build",
                    runner="ubuntu-latest",
                    is_self_hosted=i % 2 == 0,
                )
                for i, r in enumerate(repos)
            ],
        )
        mp.setattr(
            overview_mod,
            "fetch_org_repos_graphql",
            lambda _c, org: [_repo(org, "analytics"), _repo(org, "hips", "Markdown")],
        )
        mp.setattr(releases_mod, "fetch_org_releases_graphql", lambda _c, _org, **_kwargs: RELEASES)
        mp.setattr(hip_mod, "fetch_hip_inventory", lambda _c, **_k: HIP_SPECS)
        mp.setattr(hip_mod, "fetch_org_pr_hip_refs_graphql", lambda _c, _org, **_k: HIP_REFS)

        mp.setattr(run_all, "setup_logging", lambda: None)
        mp.setattr(
            org_registry,
            "ORGS",
            (
                org_registry.profile_for(PRIMARY),
                org_registry.OrgProfile(
                    name=GOVERNED_EXTRA,
                    governed=True,
                    governance_url="https://example.test/governance.yaml",
                    extra=True,
                ),
                org_registry.OrgProfile(name=PLAIN_EXTRA, org_overview=True, extra=True, display_name="Plain Org"),
            ),
        )
        mp.setenv("GITHUB_ORG", PRIMARY)
        mp.setattr(paths, "ORG", PRIMARY)
        # This module-scoped fixture runs before the suite's per-test isolation,
        # so it isolates itself: a developer's .env must not narrow the roster,
        # and the org preflight must not reach GitHub.
        for name in ("GITHUB_EXTRA_ORGS", "HIERO_ANALYTICS_TRIAL_ORGS", "GOVERNANCE_CONFIG_URL", "HIP_PROPOSALS_REPO"):
            mp.delenv(name, raising=False)
        mp.setattr(run_all, "shared_client", lambda: None)
        mp.setattr(run_all, "fetch_org_login", lambda _client, org: org)

        run_all.main()  # raises SystemExit(1) if any pipeline failed
        yield root
    finally:
        mp.undo()


# ---------------------------------------------------------------------------
# Contract assertions
# ---------------------------------------------------------------------------


def test_data_api_covers_every_produced_spec_section(outputs_root: Path):
    """The JSON API lists a document for each spec section whose CSV exists.

    Column validation happened during the run itself (the emitter raises on a
    missing spec-declared column and run_all would have failed); this asserts
    the coverage side: nothing produced+spec-listed is missing from the API.
    """
    api_dir = outputs_root / "data" / "api" / "v1"
    manifest = json.loads((api_dir / "manifest.json").read_text())
    org_data = outputs_root / "data" / "org" / PRIMARY

    listed = {section["id"] for section in manifest["orgs"][PRIMARY]["sections"]}
    for spec in ALL_SECTION_SPECS:
        if (org_data / spec["file"]).exists():
            assert spec["id"] in listed, f"{spec['id']} produced but absent from the data API"
            document = json.loads((api_dir / PRIMARY / f"{spec['id']}.json").read_text())
            declared = {column_key(column) for column in spec["columns"]}
            emitted = {column["key"] for column in document["columns"]}
            assert declared == emitted
            # The column list agreeing is not enough: the rows are what a
            # consumer actually reads, so an undeclared key leaking into the
            # payload has to fail here too.
            if document["rows"]:
                assert set(document["rows"][0]) == declared
            for period_rows in document.get("periods", {}).values():
                if period_rows:
                    assert set(period_rows[0]) == declared


def test_pr_responsiveness_publishes_real_waits_and_incomplete_counts(outputs_root: Path):
    """The organisation and repository API documents expose correct sample counts and waits."""
    for org in (PRIMARY, *EXTRA_ORGS):
        api = outputs_root / "data" / "api" / "v1" / org
        section = json.loads((api / "prwaits.json").read_text())
        row = section["rows"][0]
        assert row["eligible_prs"] == row["reviewed_prs"] == 1
        assert row["incomplete_prs"] == 25
        assert row["merged_prs"] == 26
        assert row["reviewed_share"] == 100
        assert row["median_hours_to_first_review"] == 168
        assert row["median_hours_to_merge"] == 192
        assert row["p90_hours_to_merge"] is None
        assert section["periods"]["7d"][0]["median_hours_to_merge"] == 192

        repositories = json.loads((api / "prwaitsrepo.json").read_text())
        assert repositories["rows"][0]["repo"] == f"{org}/sdk-python"
        assert repositories["rows"][0]["median_hours_to_merge"] == 192
        monthly = json.loads((api / "prwaitsmonthly.json").read_text())
        assert sum(row["eligible_prs"] for row in monthly["rows"]) == 1


def test_data_api_emits_the_bespoke_views(outputs_root: Path):
    """The bespoke dashboard views ship as view documents for the org.

    These are the views the frontend renders as custom components; if a
    pipeline produced the underlying data but the API listed no view, the
    corresponding dashboard component would silently disappear.
    """
    api_dir = outputs_root / "data" / "api" / "v1"
    manifest = json.loads((api_dir / "manifest.json").read_text())

    views = manifest["orgs"][PRIMARY]["views"]
    view_pairs = {(view["id"], view["kind"]) for view in views}

    assert ("hip-board", "board") in view_pairs
    assert ("hip-matrix", "matrix") in view_pairs
    assert ("ci-health-matrix", "ci_health_matrix") in view_pairs

    for view in views:
        document = json.loads((api_dir / view["path"]).read_text())

        if view["id"] in {"hip-board", "hip-matrix"}:
            assert document["macro"] == "HIPs"

        if view["id"] == "ci-health-matrix":
            assert document["macro"] == "Security & scorecards"

    matrix = json.loads((api_dir / PRIMARY / "hip-matrix.json").read_text())
    assert matrix["rows"], "matrix emitted with no rows"
    assert matrix["bands"], "matrix emitted with no header bands"

    ci_health_matrix = json.loads((api_dir / PRIMARY / "ci-health-matrix.json").read_text())
    assert ci_health_matrix["rows"], "CI health matrix emitted with no rows"
    assert ci_health_matrix["columns"], "CI health matrix emitted with no columns"
    assert ci_health_matrix["bands"], "CI health matrix emitted with no header bands"
    assert sum(band["span"] for band in ci_health_matrix["bands"]) == len(ci_health_matrix["columns"])
    # Dependabot ecosystems: per-ecosystem rows collapse to exactly one cell per repo,
    # with the same cell keys as every other column.
    assert "dependabot_ecosystems" in [column["key"] for column in ci_health_matrix["columns"]]
    for matrix_row in ci_health_matrix["rows"]:
        dependabot_cells = [cell for cell in matrix_row["cells"] if cell["key"] == "dependabot_ecosystems"]
        assert len(dependabot_cells) == 1
        assert set(dependabot_cells[0]) == {"key", "label", "status", "evidence", "location"}
        assert dependabot_cells[0]["status"] == "fail"


def test_data_api_ships_every_declared_chart_csv(outputs_root: Path):
    """Every chart-declared companion CSV is copied into the API tree.

    The Pages deploy publishes only the API tree and the PNGs, so a download
    the dashboard offers must travel inside the API or 404 in production.
    """
    api_dir = outputs_root / "data" / "api" / "v1"
    manifest = json.loads((api_dir / "manifest.json").read_text())

    missing = []
    for entry in manifest["orgs"].values():
        for section in entry["chart_sections"]:
            download = section.get("download")
            if download and not (api_dir / download["path"]).exists():
                missing.append(download["path"])
    assert not missing, f"chart downloads referenced but not copied: {missing}"
    # The HIP funnel declares a CSV and its pipeline ran, so at least one
    # download must exist end to end.
    hip_charts = [s for s in manifest["orgs"][PRIMARY]["chart_sections"] if s["macro"] == "HIPs"]
    assert any("download" in section for section in hip_charts)


def test_data_api_ships_every_interactive_chart(outputs_root: Path):
    """Every interactive reference resolves, and every source whose CSV was produced publishes."""
    api_dir = outputs_root / "data" / "api" / "v1"
    manifest = json.loads((api_dir / "manifest.json").read_text())

    published, missing = set(), []
    for entry in manifest["orgs"].values():
        for section in entry["chart_sections"]:
            for chart in section["charts"]:
                for variant in chart["variants"]:
                    if reference := variant.get("interactive"):
                        path = api_dir / reference["path"]
                        if not path.exists():
                            missing.append(reference["path"])
                            continue
                        document = json.loads(path.read_text())
                        assert document["kind"] == reference["kind"]
                        content = {"network": "nodes"}.get(document["kind"], "rows")
                        assert document["population"] and content in document
                        published.add(Path(reference["path"]).name)
    assert not missing, f"interactive charts referenced but not written: {missing}"

    org_data = outputs_root / "data" / "org" / PRIMARY
    expected = {
        f"{chart_id}.json"
        for macro in CHART_MACROS
        for spec in chart_specs_for_org(macro["charts"], PRIMARY)
        for chart_id, source in spec["sources"].items()
        if _rows_recorded(org_data / source["file"])
    }
    assert expected <= published, f"sources with data but no interactive chart: {sorted(expected - published)}"


def _rows_recorded(csv_path: Path) -> bool:
    """Whether the CSV exists and its sidecar counts at least one row (the data API's listing rule)."""
    meta = Path(f"{csv_path}.meta.json")
    if not csv_path.exists():
        return False
    return not meta.exists() or json.loads(meta.read_text()).get("record_count", 1) > 0


def test_every_spec_table_csv_is_produced(outputs_root: Path):
    """Each section's CSV (and every derived period variant) exists for the primary org."""
    org_data = outputs_root / "data" / "org" / PRIMARY
    missing = []
    for spec in ALL_SECTION_SPECS:
        expected = [spec["file"]]
        if spec.get("periods"):
            stem = Path(spec["file"]).stem
            expected += [period.filename(stem) for period in ACTIVITY_PERIODS]
        missing += [name for name in expected if not (org_data / name).exists()]
        # Freshness contract: every spec-listed base CSV carries its sidecar.
        if (org_data / spec["file"]).exists() and not (org_data / f"{spec['file']}.meta.json").exists():
            missing.append(f"{spec['file']}.meta.json")
    assert not missing, f"spec lists CSVs no pipeline produced: {sorted(missing)}"


def test_every_spec_chart_source_is_produced(outputs_root: Path):
    """Each chart variant's dataset exists for its org (CLI-only pipelines excepted).

    Card keys are resolved per org — ``"*"`` is org-independent and best-effort,
    but every org the run renders must have the datasets its own cards declare.
    The primary org runs every pipeline, so a capability key's cards are pinned
    against whichever orgs actually have that capability.
    """
    rendered = org_registry.rendered_orgs()
    missing = []
    for macro in CHART_MACROS:
        for org in rendered:
            for spec in chart_specs_for_org(macro["charts"], org):
                if spec["id"] in CLI_ONLY_CHART_CARDS:
                    continue
                org_data = outputs_root / "data" / "org" / org
                names = [
                    n for source in spec["sources"].values() for n in (source["file"], source.get("edges_file")) if n
                ]
                missing += [f"{org}/{name}" for name in names if not (org_data / name).exists()]
    assert not missing, f"spec lists chart datasets no pipeline produced: {sorted(set(missing))}"


def _spec_listed_csvs() -> set[str]:
    """Every CSV the spec reaches: table sections (with period variants), chart sources, entity tables."""
    listed = set()
    for spec in ALL_SECTION_SPECS:
        listed.add(spec["file"])
        if spec.get("periods"):
            stem = Path(spec["file"]).stem
            listed.update(period.filename(stem) for period in ACTIVITY_PERIODS)
    listed.update(
        name
        for macro in CHART_MACROS
        for specs in macro["charts"].values()
        for spec in specs
        for source in spec["sources"].values()
        for name in (source["file"], source.get("edges_file"))
        if name
    )
    listed.update(entity_spec.ENTITY_FILES)
    return listed


def test_companion_list_names_only_unlisted_outputs():
    """The companion allow-list may only name outputs the spec does not already reach.

    Anything the spec lists through a section, a chart source or an entity table
    is already accounted for; keeping it here too would let the orphan check
    silently cover an output after the spec stops reading it.
    """
    redundant = CHART_COMPANION_CSVS & _spec_listed_csvs()
    assert not redundant, f"companion entries the spec already lists: {sorted(redundant)}"


def test_no_orphan_org_level_outputs(outputs_root: Path):
    """Everything produced at org level is spec-listed or explicitly accounted for."""
    spec_csvs = _spec_listed_csvs()
    period_suffixes = tuple(f"_{period.key}.csv" for period in ACTIVITY_PERIODS)

    orphans = []
    org_data = outputs_root / "data" / "org" / PRIMARY
    for path in org_data.glob("*.csv"):
        name = path.name
        known = name in spec_csvs or name in CHART_COMPANION_CSVS
        # Period variants of chart-companion tables are companions too.
        if not known and name.endswith(period_suffixes):
            base = name
            for suffix in period_suffixes:
                if name.endswith(suffix):
                    base = name.removesuffix(suffix) + ".csv"
                    break
            known = base in CHART_COMPANION_CSVS
        if not known:
            orphans.append(name)

    assert not orphans, f"outputs the dashboard spec doesn't know about: {sorted(orphans)}"


def test_every_emitted_kpi_tile_explains_itself(outputs_root: Path):
    """A tile is a lone number, so it must ship its note and derivation steps.

    Charts are guarded by the spec tests; tiles are produced dynamically from
    whatever data exists, so the end-to-end run is where their coverage can
    actually be checked.
    """
    manifest = json.loads((outputs_root / "data" / "api" / "v1" / "manifest.json").read_text())

    unexplained = [
        (org, macro, tile["label"])
        for org, entry in manifest["orgs"].items()
        for macro, tiles in entry["metrics"].items()
        for tile in tiles
        if not tile.get("note") or not tile.get("methodology")
    ]
    assert not unexplained, f"KPI tiles with no explanation: {unexplained}"


def test_every_produced_chart_has_interactive_data(outputs_root: Path):
    """Every published chart variant carries an interactive document that exists on disk.

    ``interactive`` is the only way a variant renders, so a listed variant
    without one (or pointing at a document that was not written) is a blank
    tab. The legacy ``file`` field must not come back: the PNG it named is no
    longer produced.
    """
    manifest = json.loads((outputs_root / "data/api/v1/manifest.json").read_text())
    for org in manifest["orgs"].values():
        for section in org["chart_sections"]:
            for chart in section["charts"]:
                for variant in chart["variants"]:
                    assert "file" not in variant, variant
                    assert variant.get("interactive"), variant
                    target = outputs_root / "data/api/v1" / variant["interactive"]["path"]
                    assert target.exists(), variant["interactive"]["path"]


def test_data_api_publishes_entity_indexes_and_their_documents(outputs_root: Path):
    """Every org's entity indexes resolve, row by row, to a detail document of their kind."""
    api_dir = outputs_root / "data" / "api" / "v1"
    manifest = json.loads((api_dir / "manifest.json").read_text())
    for org in (PRIMARY, *EXTRA_ORGS):
        entry = manifest["orgs"][org]["entities"]
        for kind, detail_kind in (("repositories", "repository"), ("contributors", "contributor")):
            index = json.loads((api_dir / entry[kind]["path"]).read_text())
            assert index["rows"], f"{org} publishes no {kind}"
            assert entry[kind]["count"] == len(index["rows"])
            for row in index["rows"]:
                document = json.loads((api_dir / index["detail_path"].format(id=row["id"])).read_text())
                assert (document["schema_version"], document["kind"], document["id"]) == (1, detail_kind, row["id"])
                assert set(document["summary"]) == {"all", "7d", "30d", "365d"}
                assert document["scope"] and document["methodology"] and document["population"]
                assert "generated_at" in document


def test_repository_views_join_tables_the_pipelines_produce(outputs_root: Path):
    """Each optional table a repository view joins is one the run actually writes.

    A renamed release, governance, onboarding or security table would otherwise
    quietly turn into "unavailable" on every repository.
    """
    org_data = outputs_root / "data" / "org" / PRIMARY
    declared = set()
    for section in entity_spec.REPO_RELATED.values():
        declared.add(section["file"])
        declared.update(part["file"] for part in section.get("extra", []))
        if listing := section.get("list"):
            declared.add(listing["file"])
    missing = sorted(name for name in declared if not (org_data / name).exists())
    assert not missing, f"repository views join tables no pipeline produced: {missing}"


# ---------------------------------------------------------------------------
# Multi-org: what each kind of org gets
# ---------------------------------------------------------------------------


def _manifest(outputs_root: Path) -> dict:
    return json.loads((outputs_root / "data" / "api" / "v1" / "manifest.json").read_text())


def _macros(entry: dict) -> set[str]:
    return {item["macro"] for kind in ("sections", "chart_sections", "views") for item in entry.get(kind, [])}


def test_every_rendered_org_is_published_in_registry_order(outputs_root: Path):
    """The manifest lists the primary org first, then the extras in registry order."""
    assert list(_manifest(outputs_root)["orgs"]) == [PRIMARY, *EXTRA_ORGS]


def test_a_governed_extra_org_gets_the_governance_tab(outputs_root: Path):
    """Registering an extra org as governed is enough for its Governance tab to fill in."""
    entry = _manifest(outputs_root)["orgs"][GOVERNED_EXTRA]

    assert "Governance" in _macros(entry)
    governance_cards = {section["id"] for section in entry["chart_sections"] if section["macro"] == "Governance"}
    assert "maintainer-pipeline" in governance_cards
    assert (outputs_root / "data" / "org" / GOVERNED_EXTRA / "role_coverage_all.csv").exists()


def test_a_plain_extra_org_gets_the_org_independent_tabs_only(outputs_root: Path):
    """An ungoverned org gets no Governance or HIPs content, but does get its overview card."""
    entry = _manifest(outputs_root)["orgs"][PLAIN_EXTRA]

    assert {"Governance", "HIPs", "Community"}.isdisjoint(_macros(entry))
    assert {"Contributors", "Security & scorecards", "Releases"} <= _macros(entry)
    assert "org-overview" in {section["id"] for section in entry["chart_sections"]}
    assert not (outputs_root / "data" / "org" / PLAIN_EXTRA / "role_coverage_all.csv").exists()


def test_hips_are_published_only_for_the_org_with_the_capability(outputs_root: Path):
    """HIPs belong to the org whose profile names a proposals repo, not to every governed org."""
    orgs = _manifest(outputs_root)["orgs"]

    assert "HIPs" in _macros(orgs[PRIMARY])
    assert "HIPs" not in _macros(orgs[GOVERNED_EXTRA])


def test_every_tab_an_org_lacks_has_an_absent_note(outputs_root: Path):
    """A tab an org has no data for explains itself rather than rendering blank."""
    manifest = _manifest(outputs_root)
    notes = manifest["macro_absent_notes"]
    for org, entry in manifest["orgs"].items():
        missing = set(manifest["macro_order"]) - _macros(entry)
        assert missing <= set(notes), f"{org} lacks {sorted(missing - set(notes))} with no absent note"


def test_each_org_carries_its_registry_metadata(outputs_root: Path):
    """Display name and GitHub link come from the registry; brand only when a profile sets one."""
    orgs = _manifest(outputs_root)["orgs"]

    assert orgs[PLAIN_EXTRA]["display_name"] == "Plain Org"
    assert orgs[GOVERNED_EXTRA]["display_name"] == GOVERNED_EXTRA
    for org, entry in orgs.items():
        assert entry["github_url"] == f"https://github.com/{org}"
        assert "brand" not in entry or entry["brand"]


@pytest.mark.parametrize("org", [PRIMARY, PLAIN_EXTRA])
def test_preview_replays_snapshot_inputs_without_fetching(outputs_root, tmp_path, monkeypatch, org):
    """Rebuild the live fixture's reports in a clean directory with only durable inputs."""
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    monkeypatch.setattr(paths, "DATASETS_DIR", outputs_root / "data" / "datasets")
    monkeypatch.setattr(paths, "ORG_DATA_DIR", tmp_path)

    def no_fetch(*_args, **_kwargs):
        pytest.fail("offline replay attempted a live fetch")

    monkeypatch.setattr(shared_mod, "fetch_org_repos_graphql", no_fetch)
    monkeypatch.setattr(releases_mod, "fetch_org_releases_graphql", no_fetch)
    monkeypatch.setattr(scorecard_mod, "fetch_repo_scorecard", no_fetch)
    monkeypatch.setattr(codeowner_mod, "get_codeowners_for_repos", no_fetch)
    monkeypatch.setattr(codeowner_mod, "get_workflow_for_repos", no_fetch)
    monkeypatch.setattr(ci_health_mod, "fetch_repo_ci_health_graphql", no_fetch)

    names = {"releases", "scorecard", "codeowner_and_runner", "ci_health", "repo_growth"}
    selected = [p for p in run_all.pipelines_for(org, primary=org == PRIMARY) if p.name in names]
    assert {p.name for p in selected} == names
    for pipeline in selected:
        pipeline.resolve()(org=org)

    original = outputs_root / "data" / "org" / org
    for filename in (
        "release_timeline.csv",
        "release_repo_summary.csv",
        "org_scorecard.csv",
        "org_scorecard_checks.csv",
        "org_codeowner_summary.csv",
        "repo_wise_codeowner_status.csv",
        "org_runner_status.csv",
        "org_runner_summary.csv",
        "codeowners_report.md",
        "runner_report.md",
        "ci_health_checks.csv",
        "repo_growth_timeline.csv",
    ):
        assert (tmp_path / org / filename).read_bytes() == (original / filename).read_bytes()
