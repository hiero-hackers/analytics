"""Exercise the live/offline selector using real three-dot Git diffs."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/dashboard-preview.yml"


@pytest.mark.parametrize(
    ("path", "offline"),
    [
        ("src/hiero_analytics/data_sources/queries/issues.graphql", False),
        ("src/hiero_analytics/data_sources/queries/fragments/IssueFields.graphql", False),
        ("src/hiero_analytics/data_sources/new_source.py", False),
        ("src/hiero_analytics/pipelines/__init__.py", False),
        ("src/hiero_analytics/config/orgs.py", False),
        ("src/hiero_analytics/data_sources/github_client.py", True),
        ("src/hiero_analytics/data_sources/README.md", True),
        ("web/src/app.css", True),
        (None, None),  # Invalid revision: fail rather than use live data.
    ],
)
def test_preview_mode(tmp_path, path, offline):
    """Query-only changes fetch data; unrelated changes stay offline."""
    git, bash = shutil.which("git"), shutil.which("bash")
    if not git or not bash:
        pytest.skip("The workflow requires Git and Bash")

    def run_git(*args):
        return subprocess.run(  # noqa: S603
            [git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    run_git("init", "-q")
    run_git("commit", "--allow-empty", "--no-gpg-sign", "-qm", "base")
    base = run_git("rev-parse", "HEAD")
    if path:
        file = tmp_path / path
        file.parent.mkdir(parents=True)
        file.write_text("changed\n", encoding="utf-8")
        run_git("add", path)
        run_git("commit", "--no-gpg-sign", "-qm", "change")
    head = run_git("rev-parse", "HEAD") if path else "invalid-revision"

    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    selector = next(step["run"] for step in workflow["jobs"]["build-preview"]["steps"] if step.get("id") == "data-mode")
    script = selector.replace("${{ github.event.pull_request.base.sha }}", base).replace(
        "${{ github.event.pull_request.head.sha }}", head
    )
    output = tmp_path / "github-output"
    result = subprocess.run(  # noqa: S603
        [bash, "-e", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        check=False,
    )
    if offline is None:
        assert result.returncode != 0
        assert not output.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert output.read_text(encoding="utf-8") == f"offline={int(offline)}\n"
