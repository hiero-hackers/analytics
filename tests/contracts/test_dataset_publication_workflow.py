"""Keep the publication gate aligned with the dataset health verdict."""

from pathlib import Path

import yaml


def test_incomplete_backfills_block_both_publication_jobs_without_blocking_cache_save():
    """Only explicit publishable verdicts reach Pages or the durable snapshot archive."""
    path = Path(__file__).resolve().parents[2] / ".github/workflows/update-analytics.yml"
    jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    publishable = (
        "${{ !inputs.trial_orgs && "
        "(needs.refresh-data.outputs.dataset_health == 'ok' || needs.refresh-data.outputs.dataset_health == 'fail') }}"
    )
    for job in ("archive-snapshot", "deploy-pages"):
        assert jobs[job]["needs"] == "refresh-data"
        assert jobs[job]["if"] == publishable

    refresh = jobs["refresh-data"]
    assert refresh["outputs"]["dataset_health"] == "${{ steps.pipelines.outputs.dataset_health }}"
    steps = {step["name"]: step for step in refresh["steps"] if "name" in step}
    assert steps["Save incremental datasets"]["if"] == "${{ !inputs.trial_orgs }}"
    assert steps["Archive dataset snapshot"]["if"] == "always()"
    health_step = next(step for step in jobs["dataset-health"]["steps"] if step["name"] == "Fail on unhealthy datasets")
    assert health_step["env"]["DATASET_HEALTH"] == "${{ needs.refresh-data.outputs.dataset_health }}"
    assert 'if [ "$DATASET_HEALTH" = "ok" ]' in health_step["run"]
