"""Tests for GitHub Actions workflow security checks."""

import pytest

from hiero_analytics.analysis.ci_health import (
    CODEQL_PATTERNS,
    check_actions_sha_pinned,
    check_dependabot_ecosystems,
    check_docker_pinning,
    check_explicit_permissions,
    check_repository_security_configuration,
    detect_manifests,
    extract_action_references,
    find_dockerfile_base_images_with_lines,
    find_permissions_with_lines,
    find_unpinned_actions,
    find_unpinned_actions_with_lines,
    find_workflow_names_containing,
    has_explicit_permissions,
    is_sha_pinned,
)


def test_extract_action_references() -> None:
    """Test extraction of Actions references from workflow YAML."""
    workflow = """
    jobs:
      build:
        steps:
          - uses: actions/checkout@v4
          - uses: actions/setup-java@main
        permissions:
          uses: something/example@v1
    """

    assert extract_action_references(workflow) == [
        "actions/checkout@v4",
        "actions/setup-java@main",
        "something/example@v1",
    ]


def test_is_sha_pinned() -> None:
    """Test detection of full commit SHA references."""
    assert is_sha_pinned("actions/checkout@0123456789abcdef0123456789abcdef01234567")
    assert not is_sha_pinned("actions/checkout@v4")
    assert not is_sha_pinned("actions/checkout@main")


def test_is_sha_pinned_rejects_invalid_sha_lengths() -> None:
    """Test that only full-length commit SHAs are accepted."""
    assert not is_sha_pinned("actions/checkout@0123456789abcdef")
    assert not is_sha_pinned("actions/checkout@0123456789abcdef0123456789abcdef012345678")


def test_is_sha_pinned_accepts_full_commit_sha() -> None:
    """Accept a full 40-character commit SHA."""
    assert is_sha_pinned("actions/checkout@0123456789abcdef0123456789abcdef01234567")


def test_is_sha_pinned_accepts_dollar_references() -> None:
    """Accept immutable dollar-prefixed references."""
    assert is_sha_pinned("$/some-reference")


def test_is_sha_pinned_accepts_full_docker_digest() -> None:
    """Accept Docker references with a full SHA-256 digest."""
    assert is_sha_pinned(
        "docker://ghcr.io/owner/image@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    )


def test_is_sha_pinned_rejects_partial_docker_digest() -> None:
    """Reject Docker references with an incomplete digest."""
    assert not is_sha_pinned("docker://ghcr.io/owner/image@sha256:0123456789abcdef")


def test_is_sha_pinned_rejects_local_action() -> None:
    """Reject local actions that are not pinned to an immutable revision."""
    assert not is_sha_pinned("./some-local-action")


def test_find_unpinned_actions() -> None:
    """Test detection of Actions references that are not SHA pinned."""
    workflow = """
    jobs:
      build:
        steps:
          - uses: actions/checkout@v4
          - uses: actions/setup-java@0123456789abcdef0123456789abcdef01234567
          - uses: actions/setup-node@main
    """

    assert find_unpinned_actions(workflow) == [
        "actions/checkout@v4",
        "actions/setup-node@main",
    ]


def test_find_unpinned_actions_with_lines() -> None:
    """Test detection of unpinned Actions references with line numbers."""
    workflow = """name: CI

jobs:
  build:
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-java@0123456789abcdef0123456789abcdef01234567
      - uses: actions/setup-node@main
"""

    assert find_unpinned_actions_with_lines(workflow) == [
        ("actions/checkout@v4", 6),
        ("actions/setup-node@main", 8),
    ]


def test_check_actions_sha_pinned_fails_for_unpinned_actions() -> None:
    """Test that unpinned Actions produce a failing check result."""
    workflows = [
        {
            "name": "build.yml",
            "text": """jobs:
  build:
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-java@0123456789abcdef0123456789abcdef01234567
""",
        },
        {
            "name": "release.yml",
            "text": """jobs:
  release:
    steps:
      - uses: actions/checkout@0123456789abcdef0123456789abcdef01234567
""",
        },
    ]

    result = check_actions_sha_pinned(workflows)

    assert result.check == "actions_sha_pinned"
    assert result.band == "actions"
    assert result.status == "fail"
    assert "actions/checkout@v4" in result.evidence
    assert result.location == ".github/workflows/build.yml:4"


def test_check_actions_sha_pinned_passes_when_all_actions_are_pinned() -> None:
    """Test that fully pinned workflows produce a passing check result."""
    workflows = [
        {
            "name": "build.yml",
            "text": """
            jobs:
              build:
                steps:
                  - uses: actions/checkout@0123456789abcdef0123456789abcdef01234567
                  - uses: actions/setup-java@0123456789abcdef0123456789abcdef01234567
            """,
        },
        {
            "name": "release.yml",
            "text": """
            jobs:
              release:
                steps:
                  - uses: actions/checkout@0123456789abcdef0123456789abcdef01234567
            """,
        },
    ]

    result = check_actions_sha_pinned(workflows)

    assert result.check == "actions_sha_pinned"
    assert result.band == "actions"
    assert result.status == "pass"
    assert result.evidence == "All GitHub Actions are pinned to full commit SHAs."
    assert result.location == ""


def test_find_workflow_names_containing_ignores_comments() -> None:
    """Ignore security-control patterns appearing only in YAML comments."""
    workflows = [
        {
            "name": "security.yml",
            "text": """
name: Security

# TODO: add codeql
# uses: github/codeql-action/init
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo "test"
""",
        }
    ]

    assert find_workflow_names_containing(workflows, CODEQL_PATTERNS) == []


def test_find_workflow_names_containing_detects_active_codeql() -> None:
    """Detect an active CodeQL workflow reference."""
    workflows = [
        {
            "name": "security.yml",
            "text": """
name: Security

jobs:
  codeql:
    steps:
      - uses: github/codeql-action/init@0123456789abcdef0123456789abcdef01234567
""",
        }
    ]

    assert find_workflow_names_containing(workflows, CODEQL_PATTERNS) == ["security.yml"]


def test_find_permissions_with_lines() -> None:
    """Test detection of explicit permissions declarations with line numbers."""
    workflow = """name: CI

permissions:
  contents: read

jobs:
  build:
    permissions:
      packages: read
"""

    assert find_permissions_with_lines(workflow) == [3, 8]


def test_has_explicit_permissions_accepts_workflow_permissions() -> None:
    """Accept workflow-level permissions coverage."""
    workflow = """name: CI

permissions:
  contents: read

jobs:
  build:
    runs-on: ubuntu-latest
"""

    assert has_explicit_permissions(workflow)


def test_has_explicit_permissions_accepts_per_job_permissions() -> None:
    """Accept permissions declared for every job."""
    workflow = """name: CI

jobs:
  build:
    permissions:
      contents: read
  test:
    permissions:
      contents: read
"""

    assert has_explicit_permissions(workflow)


def test_has_explicit_permissions_rejects_partial_job_permissions() -> None:
    """Reject workflows where only some jobs declare permissions."""
    workflow = """name: CI

jobs:
  build:
    permissions:
      contents: read
  test:
    runs-on: ubuntu-latest
"""

    assert not has_explicit_permissions(workflow)


def test_has_explicit_permissions_rejects_missing_permissions() -> None:
    """Reject workflows without explicit permissions coverage."""
    workflow = """name: CI

jobs:
  build:
    runs-on: ubuntu-latest
"""

    assert not has_explicit_permissions(workflow)


def test_check_explicit_permissions_passes_with_top_level_permissions() -> None:
    """Test that top-level permissions produce a passing check result."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

permissions:
  contents: read

jobs:
  build:
    runs-on: ubuntu-latest
""",
        }
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "pass"
    assert "All 1 workflow(s)" in result.evidence
    assert result.location == ".github/workflows/build.yml:3"


def test_check_explicit_permissions_passes_with_job_permissions() -> None:
    """Test that every job declaring permissions produces a passing check."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

jobs:
  build:
    permissions:
      contents: read
    runs-on: ubuntu-latest
  test:
    permissions:
      contents: read
    runs-on: ubuntu-latest
""",
        }
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "pass"
    assert result.location == (".github/workflows/build.yml:5; .github/workflows/build.yml:9")


def test_check_explicit_permissions_fails_with_partial_job_permissions() -> None:
    """Test that partial job-level permissions coverage fails."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

jobs:
  build:
    permissions:
      contents: read
    runs-on: ubuntu-latest
  test:
    runs-on: ubuntu-latest
""",
        }
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "fail"
    assert "build.yml" in result.evidence
    assert result.location == ".github/workflows/build.yml:5"


def test_check_explicit_permissions_passes_with_empty_permissions() -> None:
    """Test that an explicit empty permissions block passes."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

permissions: {}

jobs:
  build:
    runs-on: ubuntu-latest
""",
        }
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "pass"
    assert result.location == ".github/workflows/build.yml:3"


def test_check_explicit_permissions_fails_when_permissions_are_missing() -> None:
    """Test that missing permissions produce a failing check result."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

jobs:
  build:
    runs-on: ubuntu-latest
""",
        },
        {
            "name": "release.yml",
            "text": """name: Release

jobs:
  release:
    runs-on: ubuntu-latest
""",
        },
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "fail"
    assert "2 workflow(s)" in result.evidence
    assert "build.yml" in result.evidence
    assert "release.yml" in result.evidence
    assert result.location == (".github/workflows/build.yml; .github/workflows/release.yml")


def test_check_explicit_permissions_passes_when_all_workflows_declare_permissions() -> None:
    """Test that all workflows with explicit permissions pass."""
    workflows = [
        {
            "name": "build.yml",
            "text": """name: CI

permissions:
  contents: read
""",
        },
        {
            "name": "release.yml",
            "text": """name: Release

jobs:
  release:
    permissions:
      contents: read
""",
        },
    ]

    result = check_explicit_permissions(workflows)

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "pass"
    assert result.evidence == ("All 2 workflow(s) have explicit GitHub Actions permissions coverage.")
    assert result.location == (".github/workflows/build.yml:3; .github/workflows/release.yml:5")


def test_check_explicit_permissions_returns_na_without_workflows() -> None:
    """Test that repositories without workflows return not applicable."""
    result = check_explicit_permissions([])

    assert result.check == "explicit_permissions"
    assert result.band == "permissions"
    assert result.status == "na"
    assert result.evidence == "Repository has no GitHub Actions workflows."
    assert result.location == ""


def test_repository_security_configuration_pass():
    """Pass when sign-off, DCO, and CodeQL controls are detected."""
    workflows = [
        {
            "name": "dco.yml",
            "text": "name: DCO\n",
        },
        {
            "name": "codeql.yml",
            "text": "uses: github/codeql-action/upload-sarif@v3\n",
        },
    ]

    result = check_repository_security_configuration(
        workflows,
        has_wiki_enabled=False,
        has_issues_enabled=True,
        has_discussions_enabled=False,
        has_projects_enabled=False,
        web_commit_signoff_required=True,
    )

    assert result.status == "pass"
    assert "DCO workflow detected" in result.evidence
    assert "CodeQL workflow detected" in result.evidence


def test_repository_security_configuration_fail_without_signoff():
    """Fail when web commit sign-off is disabled."""
    workflows = [
        {
            "name": "dco.yml",
            "text": "name: DCO\n",
        },
        {
            "name": "codeql.yml",
            "text": "uses: github/codeql-action/upload-sarif@v3\n",
        },
    ]

    result = check_repository_security_configuration(
        workflows,
        has_wiki_enabled=True,
        has_issues_enabled=True,
        has_discussions_enabled=True,
        has_projects_enabled=True,
        web_commit_signoff_required=False,
    )

    assert result.status == "fail"
    assert "web commit sign-off disabled" in result.evidence


def test_repository_security_configuration_review_without_codeql():
    """Request review when CodeQL is not detected."""
    workflows = [
        {
            "name": "dco.yml",
            "text": "name: DCO\n",
        },
    ]

    result = check_repository_security_configuration(
        workflows,
        has_wiki_enabled=False,
        has_issues_enabled=True,
        has_discussions_enabled=False,
        has_projects_enabled=False,
        web_commit_signoff_required=True,
    )

    assert result.status == "review"
    assert "CodeQL workflow not detected" in result.evidence


def test_repository_security_configuration_detects_codeql_by_content():
    """Detect CodeQL even when the workflow filename is generic."""
    workflows = [
        {
            "name": "security.yml",
            "text": ("name: Security\nuses: github/codeql-action/init@v3\n"),
        },
    ]

    result = check_repository_security_configuration(
        workflows,
        has_wiki_enabled=False,
        has_issues_enabled=True,
        has_discussions_enabled=False,
        has_projects_enabled=False,
        web_commit_signoff_required=True,
    )

    assert result.status == "review"
    assert "CodeQL workflow detected" in result.evidence


def test_find_dockerfile_base_images_with_lines_digest_and_tags() -> None:
    """Classify tagged images, full digests, and partial digests."""
    full_sha = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    dockerfile = f"""FROM python:3.11
FROM alpine@sha256:{full_sha}
FROM node:20@sha256:deadbeef
"""
    findings = find_dockerfile_base_images_with_lines(dockerfile)
    assert len(findings) == 3

    assert findings[0].reference == "python:3.11"
    assert findings[0].classification == "unpinned"
    assert findings[0].line_number == 1

    assert findings[1].reference == f"alpine@sha256:{full_sha}"
    assert findings[1].classification == "pinned"
    assert findings[1].line_number == 2

    assert findings[2].reference == "node:20@sha256:deadbeef"
    assert findings[2].classification == "unpinned"
    assert findings[2].line_number == 3


def test_find_dockerfile_base_images_with_lines_platform_flag_and_lowercase() -> None:
    """Ignore --platform flag and match lowercase from keyword."""
    dockerfile = """from --platform=linux/amd64 ubuntu:22.04
FROM --platform=$BUILDPLATFORM golang:1.21 AS builder
"""
    findings = find_dockerfile_base_images_with_lines(dockerfile)
    assert len(findings) == 2

    assert findings[0].reference == "ubuntu:22.04"
    assert findings[0].classification == "unpinned"
    assert findings[0].line_number == 1

    assert findings[1].reference == "golang:1.21"
    assert findings[1].classification == "unpinned"
    assert findings[1].line_number == 2


def test_find_dockerfile_base_images_with_lines_multistage_and_scratch() -> None:
    """Skip scratch and references to earlier build stages regardless of case."""
    dockerfile = """FROM scratch
FROM golang:1.21 AS builder
FROM builder AS tester
FROM BUILDER AS runner
"""
    findings = find_dockerfile_base_images_with_lines(dockerfile)
    assert len(findings) == 1
    assert findings[0].reference == "golang:1.21"
    assert findings[0].line_number == 2


def test_find_dockerfile_base_images_with_lines_continuation() -> None:
    """Report the 1-based start line when FROM instruction continues across lines."""
    dockerfile = """# Comment line 1
FROM \\
  --platform=linux/amd64 \\
  alpine:3.18
"""
    findings = find_dockerfile_base_images_with_lines(dockerfile)
    assert len(findings) == 1
    assert findings[0].reference == "alpine:3.18"
    assert findings[0].classification == "unpinned"
    assert findings[0].line_number == 2


@pytest.mark.parametrize(
    ("dockerfile", "expected"),
    [
        ("# escape=`\nFROM --platform=linux/amd64`\n  alpine:latest\n", ["alpine:latest"]),
        ("# syntax=docker/dockerfile:1\n# escape=`\nFROM `\n  alpine:latest\n", ["alpine:latest"]),
        # After an ordinary comment the line is no longer a directive.
        ("# a comment\n# escape=`\nFROM \\\n  alpine:latest\n", ["alpine:latest"]),
    ],
)
def test_find_dockerfile_base_images_with_lines_escape_directive(dockerfile: str, expected: list[str]) -> None:
    """Honour the escape directive only where Docker itself would."""
    assert [finding.reference for finding in find_dockerfile_base_images_with_lines(dockerfile)] == expected


def test_find_dockerfile_base_images_with_lines_unresolved_variable() -> None:
    """Classify references with variable expansions ($) without a full digest as unresolved."""
    dockerfile = """FROM ${BASE_IMAGE}
FROM ${REPO}/app@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
"""
    findings = find_dockerfile_base_images_with_lines(dockerfile)
    assert len(findings) == 2
    assert findings[0].reference == "${BASE_IMAGE}"
    assert findings[0].classification == "unresolved"

    assert findings[1].classification == "pinned"


def test_check_docker_pinning_fail_multiple_files() -> None:
    """Fail reports the exact count, references, and '; '-joined locations in file/line order."""
    dockerfiles = [
        {
            "path": "Dockerfile",
            "text": "FROM python:3.11\nFROM alpine:3.18\n",
        },
        {
            "path": "docker/app.dockerfile",
            "text": "FROM node:20\n",
        },
    ]
    result = check_docker_pinning(dockerfiles, discovery_complete=True)
    assert result.check == "docker_pinning"
    assert result.band == "docker"
    assert result.status == "fail"
    assert result.evidence == (
        "Found 3 Dockerfile base image reference(s) that are not pinned to a digest: python:3.11, alpine:3.18, node:20"
    )
    assert result.location == "Dockerfile:1; Dockerfile:2; docker/app.dockerfile:1"


def test_check_docker_pinning_pass() -> None:
    """Pass returns empty location when all base images are pinned."""
    full_sha = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    dockerfiles = [
        {
            "path": "Dockerfile",
            "text": f"FROM alpine@sha256:{full_sha} AS base\nFROM scratch\nFROM base\n",
        }
    ]
    result = check_docker_pinning(dockerfiles, discovery_complete=True)
    assert result.status == "pass"
    assert result.location == ""
    assert "pinned by digest" in result.evidence


def test_check_docker_pinning_na() -> None:
    """Na is returned only when discovery is complete and no Dockerfiles exist."""
    result = check_docker_pinning([], discovery_complete=True)
    assert result.status == "na"
    assert result.evidence == "Repository has no Dockerfiles."
    assert result.location == ""


def test_check_docker_pinning_review_incomplete_discovery() -> None:
    """Incomplete discovery returns review with empty location when no unpinned references exist."""
    result = check_docker_pinning([], discovery_complete=False)
    assert result.status == "review"
    assert "Dockerfile inventory could not be confirmed" in result.evidence
    assert result.location == ""


def test_check_docker_pinning_review_unresolved_and_unavailable() -> None:
    """Unresolved references or unavailable content return review with reported locations."""
    dockerfiles = [
        {
            "path": "Dockerfile.missing",
            "text": None,
        },
        {
            "path": "sub/Dockerfile",
            "text": "FROM ${BASE}\n",
        },
    ]
    result = check_docker_pinning(dockerfiles, discovery_complete=True)
    assert result.status == "review"
    assert result.location == "Dockerfile.missing; sub/Dockerfile:1"


def test_check_docker_pinning_fail_precedence_over_incomplete_discovery() -> None:
    """Confirmed unpinned failure takes priority over incomplete discovery."""
    dockerfiles = [
        {
            "path": "Dockerfile",
            "text": "FROM python:3.11\n",
        }
    ]
    result = check_docker_pinning(dockerfiles, discovery_complete=False)
    assert result.status == "fail"
    assert result.location == "Dockerfile:1"


# --- check_dependabot_ecosystems -------------------------------------------

DEPENDABOT_NPM_AND_ACTIONS = """version: 2
updates:
  - package-ecosystem: npm
    directory: /
    schedule:
      interval: weekly
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
"""


def _rows_by_subject(results):
    return {result.subject: result for result in results}


def test_dependabot_declared_and_needed_passes() -> None:
    """Declared ecosystems with manifests pass and cite the manifest paths."""
    results = check_dependabot_ecosystems(
        ["package.json"],
        [{"name": "ci.yml", "text": "name: CI\n"}],
        DEPENDABOT_NPM_AND_ACTIONS,
    )

    rows = _rows_by_subject(results)
    assert set(rows) == {"npm", "github-actions"}
    assert all(result.status == "pass" for result in results)
    assert all(result.check == "dependabot_ecosystems" and result.band == "dependabot" for result in results)
    assert rows["npm"].location == "package.json"
    assert rows["github-actions"].location == ".github/workflows/ci.yml"


def test_dependabot_needed_but_undeclared_fails() -> None:
    """A manifest with no matching Dependabot entry is a failure."""
    results = check_dependabot_ecosystems(
        ["package.json", "Dockerfile", "go.mod"],
        [],
        DEPENDABOT_NPM_AND_ACTIONS,
    )

    rows = _rows_by_subject(results)
    assert rows["npm"].status == "pass"
    assert rows["docker"].status == "fail"
    assert rows["gomod"].status == "fail"
    assert "Dockerfile" in rows["docker"].evidence
    assert rows["gomod"].location == "go.mod"
    assert "github-actions" in rows
    assert rows["github-actions"].status == "na"


def test_dependabot_declared_but_unneeded_is_na_not_pass() -> None:
    """Declaring an ecosystem the repo does not ship is na, never pass."""
    results = check_dependabot_ecosystems([], [], DEPENDABOT_NPM_AND_ACTIONS)

    assert {result.subject: result.status for result in results} == {
        "github-actions": "na",
        "npm": "na",
    }


def test_dependabot_missing_config_with_manifests_fails() -> None:
    """No config file is its own finding when manifests exist."""
    results = check_dependabot_ecosystems(["Cargo.toml", "pyproject.toml"], [], None)

    assert len(results) == 1
    assert results[0].status == "fail"
    assert results[0].subject == "config"
    assert results[0].location == ".github/dependabot.yml"
    assert "cargo" in results[0].evidence
    assert "pip" in results[0].evidence


def test_dependabot_missing_config_without_manifests_is_na() -> None:
    """No config and nothing to update is not applicable."""
    results = check_dependabot_ecosystems(["README.md"], [], None)

    assert [(result.status, result.subject) for result in results] == [("na", "")]


@pytest.mark.parametrize(
    "config",
    [
        "updates: [unclosed",
        "just a string",
        "version: 2\n",
        "version: 2\nupdates: not-a-list\n",
        "version: 2\nupdates:\n  - directory: /\n",
    ],
)
def test_dependabot_malformed_config_fails(config: str) -> None:
    """Unparseable or structurally invalid configs fail as a config finding."""
    results = check_dependabot_ecosystems(["package.json"], [], config)

    assert len(results) == 1
    assert results[0].status == "fail"
    assert results[0].subject == "config"


def test_dependabot_uv_ecosystem_covers_python_manifests() -> None:
    """The uv ecosystem satisfies pip-style manifests."""
    config = "version: 2\nupdates:\n  - package-ecosystem: uv\n    directory: /\n"
    results = check_dependabot_ecosystems(["pyproject.toml", "requirements-dev.txt"], [], config)

    assert [(result.subject, result.status) for result in results] == [("pip", "pass")]
    assert results[0].location == "pyproject.toml; requirements-dev.txt"


def test_dependabot_empty_updates_and_nothing_needed_is_na() -> None:
    """An empty updates list in a repo with no manifests is a single na row."""
    results = check_dependabot_ecosystems([], [], "version: 2\nupdates: []\n")

    assert [(result.status, result.subject) for result in results] == [("na", "")]


def test_detect_manifests_matches_patterns() -> None:
    """Wildcard manifest patterns match, and unrelated files do not."""
    detected = detect_manifests(
        ["Dockerfile.dev", "main.tf", "requirements-test.txt", "notes.txt", "package.json.bak"],
        [],
    )

    assert detected == {
        "docker": ["Dockerfile.dev"],
        "pip": ["requirements-test.txt"],
        "terraform": ["main.tf"],
    }
