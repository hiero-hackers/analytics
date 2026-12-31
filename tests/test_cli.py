"""Tests for the CLI and the pipeline registry that drives it."""

import inspect
from types import SimpleNamespace

import pytest

from hiero_analytics import cli
from hiero_analytics.pipelines import PIPELINES


def _fake_pipeline(entry, args=()):
    return SimpleNamespace(args=args, requires=frozenset(), resolve=lambda: entry)


def test_every_registered_pipeline_resolves_to_its_declared_signature():
    """Each registry entry imports, exposes main(), and accepts its declared options."""
    for pipeline in PIPELINES:
        entry = pipeline.resolve()
        params = inspect.signature(entry).parameters
        for option in pipeline.args:
            assert option in params, f"{pipeline.name} declares --{option} but main() does not accept it"


def test_unknown_command_exits_with_error():
    """Argparse rejects commands that are not in the registry."""
    with pytest.raises(SystemExit):
        cli.main(["not-a-pipeline"])


def test_difficulty_help_shows_description(capsys):
    """The pipeline help page displays its description."""
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["difficulty", "--help"])

    assert exc_info.value.code == 0

    output = capsys.readouterr().out
    assert "Run repo difficulty analysis" in output
    assert "--org" in output


def test_cli_lists_registered_pipelines(capsys):
    """The list command prints registered pipeline names and returns success."""
    assert cli.main(["list"]) == 0

    output = capsys.readouterr().out
    assert "difficulty" in output
    assert "discord_analytics" in output
    assert "[CLI-only]" in output


def test_cli_runs_single_pipeline_and_forwards_options(monkeypatch):
    """A subcommand runs its pipeline, forwarding explicitly set options."""
    calls = []
    monkeypatch.setitem(cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(lambda **kw: calls.append(kw), ("org",)))
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["scorecard", "--org", "my-org"]) == 0
    assert calls == [{"org": "my-org"}]


def test_cli_omits_unset_options_so_pipeline_defaults_apply(monkeypatch):
    """Options the user did not pass are omitted, so main()'s own defaults win."""
    calls = []
    monkeypatch.setitem(cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(lambda **kw: calls.append(kw), ("org",)))
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["scorecard"]) == 0
    assert calls == [{}]


def test_cli_reports_pipeline_failure_with_exit_code(monkeypatch):
    """A pipeline that raises makes the CLI return a non-zero exit code."""

    def boom():
        raise RuntimeError("kaboom")

    monkeypatch.setitem(cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(boom))
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["scorecard"]) == 1


def test_cli_defaults_to_full_run(monkeypatch):
    """No arguments (and the `all` command) run the full suite, lenient and continuing."""
    ran = []
    monkeypatch.setattr(cli.run_all, "main", lambda **kwargs: ran.append(kwargs))

    assert cli.main([]) == 0
    assert cli.main(["all"]) == 0
    assert ran == [{"fail_fast": False, "strict": False}] * 2


def test_cli_all_forwards_fail_fast_and_strict(monkeypatch):
    """The explicit `all` flags are forwarded to run_all.main()."""
    seen = []
    monkeypatch.setattr(cli.run_all, "main", lambda **kwargs: seen.append(kwargs))

    assert cli.main(["all", "--fail-fast"]) == 0
    assert cli.main(["all", "--strict"]) == 0
    assert seen == [{"fail_fast": True, "strict": False}, {"fail_fast": False, "strict": True}]


def test_cli_list_shows_capability_requirements(capsys):
    """`list` says which pipelines only run for orgs with a capability."""
    assert cli.main(["list"]) == 0

    lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()}
    assert "[requires: governed]" in lines["role_coverage"]
    assert "[requires: hips]" in lines["hip_implementation"]
    assert "requires" not in lines["difficulty"]


def test_cli_single_pipeline_attributes_its_requests_to_the_org_and_pipeline(monkeypatch):
    """A one-pipeline run is attributed like a full run: (its --org, its name)."""
    from hiero_analytics.data_sources.usage import current_scope

    seen = []
    monkeypatch.setitem(
        cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(lambda **_kw: seen.append(current_scope()), ("org",))
    )
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["scorecard", "--org", "my-org"]) == 0

    assert (seen[0].org, seen[0].dataset) == ("my-org", "scorecard")


def test_cli_single_pipeline_defaults_to_the_configured_org(monkeypatch):
    """Without --org the pipeline uses the configured org, and so does attribution."""
    from hiero_analytics.data_sources.usage import current_scope

    seen = []
    monkeypatch.setitem(
        cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(lambda **_kw: seen.append(current_scope()), ("org",))
    )
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    cli.main(["scorecard"])

    assert seen[0].org == cli.ORG


def test_cli_single_pipeline_logs_its_usage_even_when_it_fails(monkeypatch, caplog):
    """A failed one-pipeline run still reports what it spent."""
    import logging

    def boom():
        raise RuntimeError("kaboom")

    monkeypatch.setitem(cli.PIPELINES_BY_NAME, "scorecard", _fake_pipeline(boom))
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    with caplog.at_level(logging.INFO, logger="hiero_analytics.cli"):
        assert cli.main(["scorecard"]) == 1

    assert any("GitHub API usage" in record.getMessage() for record in caplog.records)


def test_cli_warns_when_the_org_lacks_the_pipelines_capability(monkeypatch, caplog):
    """Running a governance pipeline for an ungoverned org is allowed, but flagged."""
    import logging

    monkeypatch.setitem(
        cli.PIPELINES_BY_NAME,
        "role_coverage",
        SimpleNamespace(args=("org",), requires=frozenset({"governed"}), resolve=lambda: lambda **_kw: None),
    )
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    with caplog.at_level(logging.WARNING, logger="hiero_analytics.cli"):
        assert cli.main(["role_coverage", "--org", "some-ungoverned-org"]) == 0

    assert any("governed" in record.getMessage() for record in caplog.records)


def test_seed_datasets_command_is_registered_and_dispatches(monkeypatch, capsys):
    """seed-datasets forwards its options to the seeder, prints the summary, and returns success."""
    calls = []
    result = SimpleNamespace(
        run_id=5,
        run_url="https://github.com/o/r/actions/runs/5",
        git_sha="abc1234",
        data_as_of="2026-10-15T01:00:00+00:00",
        dataset_count=3,
        total_bytes=2048,
        datasets_dir="outputs/data/datasets",
    )
    monkeypatch.setattr(cli, "seed_datasets", lambda client, repo, **kw: calls.append((client, repo, kw)) or result)
    monkeypatch.setattr(cli, "shared_client", lambda: "client")
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["seed-datasets", "--repo", "o/r", "--run-id", "5", "--force"]) == 0

    assert calls == [("client", "o/r", {"run_id": 5, "force": True})]
    output = capsys.readouterr().out
    assert "abc1234" in output
    assert "2026-10-15T01:00:00+00:00" in output


def test_seed_datasets_defaults_to_the_project_repository(monkeypatch):
    """Without --repo the command targets the default repository, with no run id and no force."""
    calls = []
    monkeypatch.setattr(cli, "seed_datasets", lambda _client, repo, **kw: calls.append((repo, kw)) or SimpleNamespace())
    monkeypatch.setattr(cli, "format_summary", lambda _result: "ok")
    monkeypatch.setattr(cli, "shared_client", lambda: None)
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["seed-datasets"]) == 0

    assert calls == [(cli.DEFAULT_SEED_REPO, {"run_id": None, "force": False})]


def test_seed_datasets_failure_exits_non_zero_with_the_message(monkeypatch, capsys):
    """A SeedError becomes a one-line error on stderr and a non-zero exit."""

    def fail(client, repo, **kwargs):
        raise cli.SeedError("GITHUB_TOKEN is not set")

    monkeypatch.setattr(cli, "seed_datasets", fail)
    monkeypatch.setattr(cli, "shared_client", lambda: None)
    monkeypatch.setattr(cli, "setup_logging", lambda: None)

    assert cli.main(["seed-datasets"]) == 1

    assert "GITHUB_TOKEN is not set" in capsys.readouterr().err


def test_seed_datasets_is_not_listed_as_a_pipeline(capsys):
    """seed-datasets is a command, not a registered pipeline, so `list` does not show it."""
    assert cli.main(["list"]) == 0

    assert "seed-datasets" not in capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_seed_datasets_rejects_invalid_run_id(value, monkeypatch, capsys):
    """A bad --run-id is a usage error, and seeding never starts."""
    monkeypatch.setattr(cli, "_seed_datasets", lambda **_: pytest.fail("seeding started"))

    with pytest.raises(SystemExit) as exc:
        cli.main(["seed-datasets", "--run-id", value])

    assert exc.value.code == 2
    assert "--run-id" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["seed-datasets", "onboarding", "build_affiliations"])
def test_offline_rejects_live_commands_before_dispatch(monkeypatch, capsys, command):
    """Standalone commands cannot bypass the full run's offline policy."""
    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    monkeypatch.setattr(cli, "shared_client", lambda: pytest.fail("unexpected client"))
    assert cli.main([command]) == 1
    assert "offline" in capsys.readouterr().err


@pytest.mark.parametrize(("snapshot", "expected_status"), [("missing", 1), ("invalid", 1), ("empty", 0)])
def test_offline_releases_requires_a_compatible_snapshot(monkeypatch, tmp_path, caplog, snapshot, expected_status):
    """An explicitly requested report fails on missing inputs, but accepts valid empty data."""
    from datetime import UTC, datetime

    from hiero_analytics.config import paths
    from hiero_analytics.data_sources import dataset_store
    from hiero_analytics.data_sources.models import RepositoryRecord
    from hiero_analytics.pipelines import releases

    monkeypatch.setenv("HIERO_ANALYTICS_OFFLINE", "1")
    monkeypatch.setattr(paths, "ORG_DATA_DIR", tmp_path / "org")
    monkeypatch.setattr(cli, "setup_logging", lambda: None)
    monkeypatch.setattr(releases, "fetch_org_releases_graphql", lambda *_a, **_kw: pytest.fail("unexpected live fetch"))
    org = "my-org"
    now = datetime.now(UTC)
    repo = RepositoryRecord(full_name=f"{org}/demo", owner=org, name="demo")
    dataset_store.save_dataset(paths.dataset_path("org_repos", org), [repo], now)
    release_path = paths.dataset_path("releases", org)
    if snapshot == "invalid":
        release_path.write_text("invalid JSON", encoding="utf-8")
    elif snapshot == "empty":
        dataset_store.save_dataset(release_path, [], now)

    assert cli.main(["releases", "--org", org]) == expected_status

    report = paths.ORG_DATA_DIR / org / "release_repo_summary.csv"
    assert report.exists() == (expected_status == 0)
    if expected_status:
        assert f"missing or incompatible dataset {release_path.name}" in caplog.text
