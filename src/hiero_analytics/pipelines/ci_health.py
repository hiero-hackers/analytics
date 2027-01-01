"""Pipeline for GitHub Actions workflow security checks."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from hiero_analytics.analysis.ci_health import (
    check_actions_sha_pinned,
    check_dependabot_ecosystems,
    check_explicit_permissions,
    check_repository_security_configuration,
)
from hiero_analytics.config.paths import ORG
from hiero_analytics.data_sources.dataset_store import fetch_snapshot
from hiero_analytics.data_sources.github_ingest.ci_health import (
    CIHealthRecord,
    fetch_repo_ci_health_graphql,
)
from hiero_analytics.export.save import save_dataframe
from hiero_analytics.pipelines._shared import fetch_org_repos, org_context


@dataclass(frozen=True, kw_only=True)
class RepoCIHealthRecord(CIHealthRecord):
    """Keep the repository identity with the raw inputs so changed checks replay offline."""

    repo: str


def main(org: str = ORG) -> None:
    """Check organization repositories for CI health issues."""
    client, org_data_dir = org_context(org)

    def fetch_records() -> list[RepoCIHealthRecord]:
        records = []
        for repo in fetch_org_repos(client, org):
            record = fetch_repo_ci_health_graphql(client, repo.owner, repo.name)
            if record is not None:
                records.append(RepoCIHealthRecord(repo=repo.full_name, **asdict(record)))
        return records

    findings: list[dict[str, str]] = []
    for record in fetch_snapshot("ci_health", org, RepoCIHealthRecord, fetch_records):
        results = [
            check_actions_sha_pinned(record.workflows),
            check_explicit_permissions(record.workflows),
            check_repository_security_configuration(
                record.workflows,
                has_wiki_enabled=record.has_wiki_enabled,
                has_issues_enabled=record.has_issues_enabled,
                has_discussions_enabled=record.has_discussions_enabled,
                has_projects_enabled=record.has_projects_enabled,
                web_commit_signoff_required=record.web_commit_signoff_required,
            ),
            *check_dependabot_ecosystems(
                record.root_entries,
                record.workflows,
                record.dependabot_config,
            ),
        ]

        findings.extend(
            {
                "repo": record.repo,
                "check": result.check,
                "band": result.band,
                "status": result.status,
                "evidence": result.evidence,
                "location": result.location,
                "subject": result.subject,
            }
            for result in results
        )

    df = pd.DataFrame(
        findings,
        columns=[
            "repo",
            "check",
            "band",
            "status",
            "evidence",
            "location",
            "subject",
        ],
    )

    save_dataframe(
        df=df,
        path=org_data_dir / "ci_health_checks.csv",
    )


if __name__ == "__main__":
    main()
