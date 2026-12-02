"""`jailbee autostart status|cancel`, and the stop/net guards around them."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session
from typer.testing import CliRunner

from jailbee.cli import app
from tests.conftest import make_cfg

runner = CliRunner()

# Now, not a fixed date: the rows name this test process's own pid, and a row
# written before the process began reads as a recycled pid (`worker_alive`).
NOW = datetime.now(UTC)
DEAD_PID = 999999


def _setup(tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    object.__setattr__(cfg, "container_prefix", "myrepo")
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.branch_config.effective_autostart_config",
        side_effect=lambda cfg, *_args, **_kwargs: cfg,
    )
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-feat-a"))
    return cfg, incus


def _insert_job(pid: int, phase: str, log_path: str, *, kind: str | None = None) -> None:
    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_AUTOSTART

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name="myrepo-feat-a",
            container_prefix="myrepo",
            branch=None,
            pid=pid,
            log_path=log_path,
            now=NOW,
            op_kind=kind or JOB_AUTOSTART,
        )
        background.set_phase(s, "myrepo-feat-a", phase, now=NOW)


def _write_progress(path: Path, *entries: tuple[str, str, str]) -> None:
    from jailbee.autostart_progress import ProgressEntry, append

    for i, (stage, step, state) in enumerate(entries):
        append(path, ProgressEntry(stage=stage, step=step, state=state, at=f"10:0{i}"))


def _point_at(mocker, path: Path) -> None:
    mocker.patch("jailbee.cli._autostart_progress_path", return_value=path)


def _out(result) -> str:
    return result.stdout + (result.stderr or "")


# --- status ---------------------------------------------------------------


def test_status_groups_the_steps_by_stage_under_a_phase_and_pid_header(tmp_path, mocker) -> None:
    """The header names the running stage and its pid; the rows name the steps.

    Mutation: drop the pid or the phase from the header (the whole header line
    is asserted, so neither survives), or stop naming a stage once per group,
    and this fails.
    """
    _setup(tmp_path, mocker)
    progress = tmp_path / "p.json"
    _write_progress(
        progress,
        ("deps", "uv-sync", "start"),
        ("deps", "uv-sync", "ok"),
        ("deps", "npm-ci", "start"),
        ("deps", "npm-ci", "ok"),
        ("services", "docker-up", "start"),
    )
    _insert_job(os.getpid(), "services", str(tmp_path / "x.log"))
    _point_at(mocker, progress)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert f"Autostart for 'feat-a': autostart:services (pid {os.getpid()})" in out
    assert "uv-sync" in out
    assert "npm-ci" in out
    assert "docker-up" in out
    # Grouped: the stage is named once, on the first of its steps. ("services"
    # is in the header too, so "deps" is the one that counts here.)
    assert out.count("deps") == 1


def test_status_calls_an_unterminated_step_running_while_the_worker_lives(tmp_path, mocker) -> None:
    """A `start` with no `ok`/`fail` is genuinely in flight under a live worker.

    Mutation: render every dangling `start` as interrupted and this fails.
    """
    _setup(tmp_path, mocker)
    progress = tmp_path / "p.json"
    _write_progress(progress, ("deps", "uv-sync", "start"))
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    _point_at(mocker, progress)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "running" in out
    assert "interrupted" not in out


def test_status_calls_an_unterminated_step_interrupted_when_the_worker_is_gone(
    tmp_path, mocker
) -> None:
    """The executor's abort path leaves a `start` dangling forever, so a dead
    worker's unfinished step must not read as still running.

    Mutation: decide the step's state from the entries alone (ignoring
    liveness) and this fails.
    """
    _setup(tmp_path, mocker)
    progress = tmp_path / "p.json"
    _write_progress(progress, ("deps", "uv-sync", "start"))
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.background.worker_alive", return_value=False)
    _point_at(mocker, progress)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "interrupted" in out
    assert "running" not in out


def test_status_reports_a_finished_run_step_by_step(tmp_path, mocker) -> None:
    """Every step terminal: each keeps the result it recorded, live or not.

    Mutation: map `fail` to anything but `failed` — or let liveness override a
    terminal state — and this fails. The row's phase is deliberately *not*
    `failed` here: `job_label` renders the phase into the header verbatim, so
    a terminal phase would let the assertion pass off the header alone.
    """
    _setup(tmp_path, mocker)
    progress = tmp_path / "p.json"
    _write_progress(
        progress,
        ("deps", "uv-sync", "start"),
        ("deps", "uv-sync", "ok"),
        ("deps", "npm-ci", "start"),
        ("deps", "npm-ci", "fail"),
    )
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.background.worker_alive", return_value=False)
    _point_at(mocker, progress)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "ok" in out
    assert "failed" in out
    assert "running" not in out
    assert "interrupted" not in out


def test_status_without_a_job_row_says_so(tmp_path, mocker) -> None:
    """Mutation: exit 1 (or raise on the missing row) and this fails."""
    _setup(tmp_path, mocker)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "no autostart job" in out.lower()


def test_status_ignores_a_job_row_of_another_kind(tmp_path, mocker) -> None:
    """A `new --background` worker before its detach boundary owns a `create`
    row and has run no stage.

    Mutation: key the lookup on "a row exists" and this fails.
    """
    from jailbee.db.models import JOB_CREATE

    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "creating", str(tmp_path / "x.log"), kind=JOB_CREATE)

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "no autostart job" in out.lower()


def test_status_with_no_progress_file_yet_says_nothing_is_recorded(tmp_path, mocker) -> None:
    """A supervisor that has not reached its first step yet.

    Mutation: let the missing file raise instead of reading as empty.
    """
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    _point_at(mocker, tmp_path / "absent.json")

    result = runner.invoke(app, ["autostart", "status", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "no steps" in out.lower()


# --- cancel ---------------------------------------------------------------


def test_cancel_signals_the_worker(tmp_path, mocker) -> None:
    """Mutation: drop the signal (report only) and this fails."""
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    sig = mocker.patch("jailbee.autostart_status.signal_worker")

    result = runner.invoke(app, ["autostart", "cancel", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    sig.assert_called_once_with(os.getpid())


def test_cancel_refuses_when_the_worker_is_already_gone(tmp_path, mocker) -> None:
    """Mutation: signal unconditionally and this fails — the pid may have been
    recycled, and the user needs `jailbee job clear`, not a kill."""
    _setup(tmp_path, mocker)
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.background.worker_alive", return_value=False)
    sig = mocker.patch("jailbee.autostart_status.signal_worker")

    result = runner.invoke(app, ["autostart", "cancel", "feat-a"])

    out = _out(result)
    assert result.exit_code == 1
    assert "jailbee job clear" in out
    sig.assert_not_called()


def test_cancel_without_an_autostart_job_errors(tmp_path, mocker) -> None:
    """Mutation: exit 0 on a missing row and this fails — there was nothing to
    cancel, and a script must be able to tell."""
    _setup(tmp_path, mocker)
    sig = mocker.patch("jailbee.autostart_status.signal_worker")

    result = runner.invoke(app, ["autostart", "cancel", "feat-a"])

    out = _out(result)
    assert result.exit_code == 1
    assert "no autostart job" in out.lower()
    sig.assert_not_called()


# --- the guards -----------------------------------------------------------


def test_stop_refuses_while_a_supervisor_is_live(tmp_path, mocker) -> None:
    """Stopping the container would kill the stages mid-step.

    Mutation: drop the guard and `incus.stop` is called.
    """
    _, incus = _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))

    result = runner.invoke(app, ["stop", "feat-a"])

    out = _out(result)
    assert result.exit_code == 1
    assert "jailbee autostart cancel" in out
    incus.stop.assert_not_called()


def test_stop_force_skips_the_guard(tmp_path, mocker) -> None:
    """`--force` is the lever for getting a container down now; the guard is
    advice for the clean path, not a lock.

    Mutation: guard both paths and this fails.
    """
    _, incus = _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))

    result = runner.invoke(app, ["stop", "--force", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    incus.stop.assert_called_once_with("myrepo-feat-a", force=True)


def test_stop_proceeds_when_the_autostart_worker_is_gone(tmp_path, mocker) -> None:
    """A row whose worker died blocks nothing.

    Mutation: key the guard on "an autostart row exists" and this fails.
    """
    _, incus = _setup(tmp_path, mocker)
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.background.worker_alive", return_value=False)

    result = runner.invoke(app, ["stop", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    incus.stop.assert_called_once()


def test_stop_proceeds_with_a_live_job_of_another_kind(tmp_path, mocker) -> None:
    """The guard is about autostart stages, not about background jobs at large.

    Mutation: key the guard on "a live row exists" and this fails.
    """
    from jailbee.db.models import JOB_BOOT

    _, incus = _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "starting", str(tmp_path / "x.log"), kind=JOB_BOOT)

    result = runner.invoke(app, ["stop", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    incus.stop.assert_called_once()


@pytest.mark.parametrize("fails", [False, True])
def test_stop_holds_a_stop_row_only_while_it_runs(tmp_path, mocker, fails) -> None:
    """Incus says Running for the whole shutdown; the row is what says "stopping".

    Mutation: drop the row and the first assertion fails; release it only on
    success and a failed stop leaves a stale "stopping" behind.
    """
    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_STOP

    _, incus = _setup(tmp_path, mocker)
    seen: list[tuple[str, str] | None] = []

    def stop(*_a, **_kw):
        with Session(get_engine()) as s:
            row = background.get_job(s, "myrepo-feat-a")
            seen.append(None if row is None else (row.op_kind, row.phase))
        if fails:
            raise RuntimeError("boom")

    incus.stop.side_effect = stop

    runner.invoke(app, ["stop", "feat-a"])

    assert seen == [(JOB_STOP, background.PHASE_STOPPING)]
    with Session(get_engine()) as s:
        assert background.get_job(s, "myrepo-feat-a") is None


def _restart_env(mocker):
    """Neutralise everything `restart` does past the guard."""
    mocker.patch("jailbee.cli._preflight_cache_pools")
    mocker.patch("jailbee.cli._post_start_actions")
    mocker.patch("jailbee.cli._clear_superseded_boot_job")
    mocker.patch("jailbee.cli._mirror_endpoint_or_none", return_value=None)
    return mocker.patch("jailbee.lifecycle.boot_container")


def test_restart_refuses_while_a_supervisor_is_live(tmp_path, mocker) -> None:
    """A restart stops the container first, so it carries `stop`'s exposure.

    Mutation: guard `stop` only and this fails — `boot_container` runs.
    """
    _setup(tmp_path, mocker)
    boot = _restart_env(mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))

    result = runner.invoke(app, ["restart", "feat-a", "--no-background"])

    out = _out(result)
    assert result.exit_code == 1
    assert "jailbee autostart cancel" in out
    boot.assert_not_called()


@pytest.mark.parametrize("background", ["--background", "--no-background"])
def test_restart_refuses_while_a_stop_job_is_live(tmp_path, mocker, background) -> None:
    from jailbee.db.models import JOB_STOP

    _setup(tmp_path, mocker)
    boot = _restart_env(mocker)
    spawn = mocker.patch("jailbee.cli._spawn_boot_worker")
    _insert_job(os.getpid(), "stopping", str(tmp_path / "x.log"), kind=JOB_STOP)

    result = runner.invoke(app, ["restart", "feat-a", background])

    assert result.exit_code == 1, _out(result)
    assert "stop operation is still running" in _out(result)
    boot.assert_not_called()
    spawn.assert_not_called()


def test_restart_proceeds_when_the_stop_worker_is_gone(tmp_path, mocker) -> None:
    from jailbee.db.models import JOB_STOP

    _setup(tmp_path, mocker)
    boot = _restart_env(mocker)
    _insert_job(DEAD_PID, "stopping", str(tmp_path / "x.log"), kind=JOB_STOP)
    mocker.patch("jailbee.background.worker_alive", return_value=False)

    result = runner.invoke(app, ["restart", "feat-a", "--no-background"])

    assert result.exit_code == 0, _out(result)
    boot.assert_called_once()


def test_restart_proceeds_when_the_autostart_worker_is_gone(tmp_path, mocker) -> None:
    """Mutation: guard on "an autostart row exists" and this fails."""
    _setup(tmp_path, mocker)
    boot = _restart_env(mocker)
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.background.worker_alive", return_value=False)

    result = runner.invoke(app, ["restart", "feat-a", "--no-background"])

    out = _out(result)
    assert result.exit_code == 0, out
    boot.assert_called_once()


def test_net_warns_but_proceeds_while_a_supervisor_is_live(tmp_path, mocker) -> None:
    """The detached stage's restore is compare-and-swap, so the user's choice
    survives it — warn, don't refuse.

    Mutation: refuse (as `stop` does) and this fails.
    """
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    switch = mocker.patch("jailbee.lifecycle.switch_network")

    result = runner.invoke(app, ["net", "loose", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "autostart" in out.lower()
    assert switch.call_count == 1


def test_net_is_quiet_when_no_autostart_run_is_in_flight(tmp_path, mocker) -> None:
    """Mutation: warn unconditionally and this fails."""
    _setup(tmp_path, mocker)
    switch = mocker.patch("jailbee.lifecycle.switch_network")

    result = runner.invoke(app, ["net", "loose", "feat-a"])

    out = _out(result)
    assert result.exit_code == 0, out
    assert "autostart" not in out.lower()
    assert switch.call_count == 1


# --- missing name -----------------------------------------------------------


def test_cancel_without_name_asks_even_for_one(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    select = mocker.patch("jailbee.prompting._select", return_value="myrepo-feat-a")
    sig = mocker.patch("jailbee.autostart_status.signal_worker")
    result = runner.invoke(app, ["autostart", "cancel"])
    assert result.exit_code == 0, _out(result)
    assert select.call_count == 1
    sig.assert_called_once_with(os.getpid())


def test_cancel_without_name_cancelled_signals_nothing(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.prompting._select", return_value=None)
    sig = mocker.patch("jailbee.autostart_status.signal_worker")
    result = runner.invoke(app, ["autostart", "cancel"])
    assert result.exit_code == 1
    sig.assert_not_called()


def test_cancel_without_name_off_a_tty_exits_2(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    sig = mocker.patch("jailbee.autostart_status.signal_worker")
    result = runner.invoke(app, ["autostart", "cancel"])
    assert result.exit_code == 2
    assert "feat-a" in _out(result)
    sig.assert_not_called()


def test_cancel_without_name_ignores_a_dead_worker(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(DEAD_PID, "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    select = mocker.patch("jailbee.prompting._select")
    sig = mocker.patch("jailbee.autostart_status.signal_worker")
    result = runner.invoke(app, ["autostart", "cancel"])
    assert result.exit_code == 2
    assert "no running autostart jobs" in _out(result)
    select.assert_not_called()
    sig.assert_not_called()


def test_status_without_name_takes_the_only_job_on_stderr(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = runner.invoke(app, ["autostart", "status"])
    assert result.exit_code == 0, _out(result)
    assert "Using autostart job" in result.stderr
    assert "Using autostart job" not in result.stdout


def test_status_without_name_and_no_autostart_jobs_exits_2(tmp_path, mocker) -> None:
    _setup(tmp_path, mocker)
    _insert_job(os.getpid(), "starting", str(tmp_path / "x.log"), kind="create")
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = runner.invoke(app, ["autostart", "status"])
    assert result.exit_code == 2
    assert "no autostart" in _out(result).lower()


def test_run_requires_selector_off_terminal(tmp_path, mocker):
    _, incus = _setup(tmp_path, mocker)
    incus.config_get_checked.return_value = None
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = runner.invoke(app, ["autostart", "run", "feat-a"])
    assert result.exit_code == 2
    assert "--stage/--step/--failed" in _out(result)


def test_run_list_json_has_never_run_steps(tmp_path, mocker):
    import json

    from jailbee.config import Autostart

    cfg, incus = _setup(tmp_path, mocker)
    object.__setattr__(
        cfg,
        "autostart",
        Autostart.model_validate(
            {"on_start": [{"stage": "deps", "steps": [{"name": "npm", "run": "true"}]}]}
        ),
    )
    incus.config_get.return_value = ""
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--list", "--json"])
    assert result.exit_code == 0, _out(result)
    assert json.loads(result.stdout) == [
        {
            "trigger": "on_start",
            "stage": "deps",
            "state": None,
            "at": None,
            "steps": [{"step": "npm", "state": None, "at": None}],
        }
    ]


@pytest.mark.parametrize("machine", [True, False], ids=["json", "human"])
def test_run_list_removed_profile_keeps_warning_and_dashboard_parseable_stdout(
    tmp_path, mocker, machine
):
    from jailbee.config import Autostart
    from jailbee.dashboard.actions import parse_rerun_rows

    cfg, incus = _setup(tmp_path, mocker)
    cfg = cfg.model_copy(
        update={
            "autostart": Autostart.model_validate(
                {
                    "on_start": [{"stage": "deps", "steps": [{"name": "npm", "run": "true"}]}],
                    "profiles": {"full": "all"},
                    "default_profile": "full",
                }
            )
        }
    )
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    incus.config_get.return_value = "removed"
    result = runner.invoke(
        app, ["autostart", "run", "feat-a", "--list", *(["--json"] if machine else [])]
    )
    assert result.exit_code == 0, _out(result)
    warning = "autostart profile `removed` is not defined; using 'full'"
    if machine:
        rows = parse_rerun_rows(result.stdout)
        assert [(r.trigger, r.stage, [s.step for s in r.steps]) for r in rows] == [
            ("on_start", "deps", ["npm"])
        ]
        assert warning in result.stderr
        assert warning not in result.stdout
    else:
        assert warning in result.stdout
        assert "deps" in result.stdout


def _rerun_setup(tmp_path, mocker):
    from jailbee.config import Autostart

    cfg, incus = _setup(tmp_path, mocker)
    object.__setattr__(
        cfg,
        "autostart",
        Autostart.model_validate(
            {
                "on_create": [{"stage": "setup", "steps": [{"name": "init", "run": "true"}]}],
                "on_start": [
                    {
                        "stage": "deps",
                        "steps": [{"name": "npm", "run": "true"}, {"name": "other", "run": "true"}],
                    }
                ],
            }
        ),
    )
    incus.config_get.return_value = ""
    incus.config_get_checked.return_value = None
    incus.list_containers.return_value = [{"name": "myrepo-feat-a", "status": "Running"}]
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    return cfg, incus


def test_run_failed_empty_and_live_guard(tmp_path, mocker):
    _rerun_setup(tmp_path, mocker)
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--failed"])
    assert result.exit_code == 0, _out(result)
    assert "no failed autostart steps in 'feat-a'" in _out(result)
    mocker.patch(
        "jailbee.autostart_status.refuse_while_running", side_effect=RuntimeError("live run")
    )
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--failed"])
    assert result.exit_code == 1
    assert "live run" in _out(result)


def test_run_background_forwards_combined_targets(tmp_path, mocker):
    from jailbee import autostart_outcomes

    _, incus = _rerun_setup(tmp_path, mocker)
    autostart_outcomes.record("myrepo-feat-a", "on_start", "deps", "other", "fail")
    spawn = mocker.patch("jailbee.cli._spawn_autostart_worker")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/repo")
    mocker.patch("jailbee.cli._mirror_endpoint_or_none", return_value=None)
    result = runner.invoke(
        app,
        ["autostart", "run", "feat-a", "--step", "deps/npm", "--failed", "--trigger", "on_start"],
    )
    assert result.exit_code == 0, _out(result)
    assert spawn.call_args.kwargs["rerun"] is True
    assert spawn.call_args.kwargs["from_trigger"] == "on_start"
    block = spawn.call_args.kwargs["autostart"]
    assert [s.name for c in block.on_start[0].all_chains() for s in c.steps] == ["npm", "other"]
    incus.config_set.assert_called_with(
        "myrepo-feat-a", "user.jailbee.autostart_in_progress", f"rerun:{os.getpid()}"
    )


def test_run_spawn_refusal_clears_marker(tmp_path, mocker):
    _, incus = _rerun_setup(tmp_path, mocker)
    incus.config_get.side_effect = lambda name, key: (
        f"rerun:{os.getpid()}" if key.endswith("autostart_in_progress") else ""
    )
    mocker.patch("jailbee.cli._spawn_autostart_worker", side_effect=RuntimeError("live job"))
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/repo")
    mocker.patch("jailbee.cli._mirror_endpoint_or_none", return_value=None)
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "deps"])
    assert result.exit_code == 1
    assert "live job" in _out(result)
    assert "Re-running in the background" not in _out(result)
    incus.config_unset.assert_called_with("myrepo-feat-a", "user.jailbee.autostart_in_progress")


@pytest.mark.parametrize("verb", ["start", "restart"])
@pytest.mark.parametrize("background", [False, True])
def test_boot_cli_refuses_actual_foreground_rerun_lock(tmp_path, mocker, verb, background):
    from jailbee.autostart_rerun import command
    from jailbee.autostart_status import live_run

    cfg, incus = _rerun_setup(tmp_path, mocker)
    boot = mocker.patch("jailbee.lifecycle.boot_container")
    worker = mocker.patch("jailbee.cli._spawn_boot_worker")
    post = mocker.patch("jailbee.cli._post_start_actions")
    choice = mocker.patch("jailbee.autostart_profiles.store_choice")
    preflight = mocker.patch("jailbee.cli._preflight_cache_pools")
    results = []

    def during_foreground(*args, **kwargs):
        assert live_run(cfg, "myrepo-feat-a") is None
        result = runner.invoke(
            app, [verb, "feat-a", "--background" if background else "--no-background"]
        )
        results.append(result)
        assert result.exit_code == 1, _out(result)
        assert "re-run" in _out(result) and "progress" in _out(result)

    mocker.patch("jailbee.autostart_rerun.run_foreground", side_effect=during_foreground)
    command(
        cfg,
        incus,
        "myrepo-feat-a",
        stages=["deps"],
        steps=[],
        failed=False,
        trigger=None,
        listing=False,
        json_output=False,
        wait=True,
        spawn=lambda *_: pytest.fail("must not spawn"),
    )
    assert len(results) == 1
    boot.assert_not_called()
    worker.assert_not_called()
    post.assert_not_called()
    choice.assert_not_called()
    preflight.assert_not_called()


def test_run_wait_failure(tmp_path, mocker):
    _rerun_setup(tmp_path, mocker)
    mocker.patch("jailbee.autostart_rerun.run_foreground", side_effect=RuntimeError("step failed"))
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "deps", "--wait"])
    assert result.exit_code == 1
    assert "step failed" in _out(result)


@pytest.mark.parametrize(
    "args", [["--list", "--stage", "deps"], ["--json"], ["--list", "--trigger", "on_start"]]
)
def test_run_rejects_conflicting_options(tmp_path, mocker, args):
    _rerun_setup(tmp_path, mocker)
    result = runner.invoke(app, ["autostart", "run", "feat-a", *args])
    assert result.exit_code == 2


def test_run_ambiguous_stage_and_reserved_agent(tmp_path, mocker):
    cfg, _ = _rerun_setup(tmp_path, mocker)
    object.__setattr__(cfg.autostart, "on_create", cfg.autostart.on_start)
    spawn = mocker.patch("jailbee.cli._spawn_autostart_worker")
    foreground = mocker.patch("jailbee.autostart_rerun.run_foreground")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "deps"])
    assert result.exit_code == 2
    assert "on_create, on_start" in _out(result)
    for wait_args in ([], ["--wait"]):
        result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "agents", *wait_args])
        assert result.exit_code == 1
    spawn.assert_not_called()
    foreground.assert_not_called()


def test_run_list_corrupt_outcomes_and_failed(tmp_path, mocker):
    from jailbee.autostart_outcomes import outcomes_path

    _rerun_setup(tmp_path, mocker)
    path = outcomes_path("myrepo-feat-a")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--list", "--json"])
    assert result.exit_code == 0, _out(result)
    assert '"state": null' in result.stdout
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--failed"])
    assert result.exit_code == 0, _out(result)


def test_run_interactive_picker_counts_interrupted_steps(tmp_path, mocker):
    from jailbee import autostart_outcomes

    _rerun_setup(tmp_path, mocker)
    autostart_outcomes.record("myrepo-feat-a", "on_start", "deps", "npm", "start")
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    picker = mocker.patch(
        "jailbee.prompting._select", side_effect=lambda noun, options, **_: options[0].value
    )
    foreground = mocker.patch("jailbee.autostart_rerun.run_foreground")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--wait"])
    assert result.exit_code == 0, _out(result)
    assert picker.call_args.args[1][0].title == "Re-run failed steps (1)"
    foreground.assert_called_once()


def test_run_list_fail_dominates_newer_success(tmp_path, mocker):
    import json

    from jailbee import autostart_outcomes

    _rerun_setup(tmp_path, mocker)
    autostart_outcomes.record("myrepo-feat-a", "on_start", "deps", "npm", "fail")
    autostart_outcomes.record("myrepo-feat-a", "on_start", "deps", "other", "ok")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--list", "--json"])
    assert result.exit_code == 0, _out(result)
    row = json.loads(result.stdout)[1]
    assert row["state"] == "fail"
    assert [s["state"] for s in row["steps"]] == ["fail", "ok"]


def test_run_refuses_live_supervisor_without_job_file(tmp_path, mocker):
    _, incus = _rerun_setup(tmp_path, mocker)
    _insert_job(os.getpid(), "deps", str(tmp_path / "x.log"))
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "deps"])
    assert result.exit_code == 1
    assert not list(tmp_path.rglob("*.job.json"))
    incus.config_set.assert_not_called()


def test_run_reserved_service_slot_refused(tmp_path, mocker):
    from jailbee.config import Autostart

    cfg, _ = _rerun_setup(tmp_path, mocker)
    object.__setattr__(
        cfg,
        "autostart",
        Autostart.model_validate({"on_start": [{"stage": "services", "services": ["db"]}]}),
    )
    spawn = mocker.patch("jailbee.cli._spawn_autostart_worker")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "services"])
    assert result.exit_code == 1, _out(result)
    spawn.assert_not_called()


def test_run_spawn_failure_preserves_transferred_marker(tmp_path, mocker):
    _, incus = _rerun_setup(tmp_path, mocker)
    incus.config_get.side_effect = lambda name, key: (
        "12345" if key.endswith("autostart_in_progress") else ""
    )
    mocker.patch("jailbee.cli._spawn_autostart_worker", side_effect=RuntimeError("handoff failed"))
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/repo")
    mocker.patch("jailbee.cli._mirror_endpoint_or_none", return_value=None)
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--stage", "deps"])
    assert result.exit_code == 1
    incus.config_unset.assert_not_called()


@pytest.mark.parametrize("profile", ["none", "all"])
@pytest.mark.parametrize("default", ["none", "all"])
def test_builtin_profile_rerun_listing_and_failed_filter(tmp_path, mocker, profile, default):
    import json

    from jailbee import autostart_outcomes
    from jailbee.autostart_plan import AutostartTrigger, RerunTarget
    from jailbee.autostart_rerun import effective_config, failed_targets, prepare
    from jailbee.config import Autostart

    cfg, incus = _setup(tmp_path, mocker)
    cfg = cfg.model_copy(
        update={
            "autostart": Autostart.model_validate(
                {
                    "on_create": [{"stage": "setup", "steps": [{"name": "init", "run": "true"}]}],
                    "on_start": [
                        {"stage": "deps", "steps": [{"name": "sync", "run": "true"}]},
                        {"stage": "agents", "steps": []},
                        {"stage": "services"},
                    ],
                    "default_profile": default,
                }
            )
        }
    )
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    incus.config_get.return_value = profile
    incus.list_containers.return_value = [{"name": "myrepo-feat-a", "status": "Running"}]
    for trigger, stage, step in [
        ("on_create", "setup", "init"),
        ("on_start", "deps", "sync"),
        ("on_start", "agents", "claude"),
        ("on_start", "services", "db"),
    ]:
        autostart_outcomes.record("myrepo-feat-a", trigger, stage, step, "fail")
    result = runner.invoke(app, ["autostart", "run", "feat-a", "--list", "--json"])
    assert result.exit_code == 0, _out(result)
    rows = json.loads(result.stdout)
    expected = [("on_create", "setup"), ("on_start", "deps")] if profile == "all" else []
    assert [(r["trigger"], r["stage"]) for r in rows] == expected
    effective = effective_config(cfg, incus, "myrepo-feat-a")
    failures = failed_targets(effective, "myrepo-feat-a")
    assert [(t.trigger.value, t.stage) for t in failures] == expected
    targets = [
        RerunTarget(AutostartTrigger.ON_CREATE, "setup", None),
        RerunTarget(AutostartTrigger.ON_START, "deps", None),
    ]
    block = prepare(cfg, incus, "myrepo-feat-a", targets)
    assert [s.stage for s in block.on_create] == (["setup"] if profile == "all" else [])
    assert [s.stage for s in block.on_start] == (["deps"] if profile == "all" else [])
