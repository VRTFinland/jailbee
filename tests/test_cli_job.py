"""CLI tests for the `jailbee job` group (ls / log / clear)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlmodel import Session
from typer.testing import CliRunner

from jailbee.cli import app
from tests.conftest import make_cfg

# Now, not a fixed date: some rows name this test process's own pid, and a
# row written before the process began reads as a recycled pid (`worker_alive`).
NOW = datetime.now(UTC)


def _cfg(tmp_path: Path, mocker, prefix: str = "myrepo"):
    repo = tmp_path / prefix
    repo.mkdir()
    cfg = make_cfg(repo)
    object.__setattr__(cfg, "container_prefix", prefix)
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    return cfg


def _seed(
    name: str,
    *,
    prefix: str = "myrepo",
    phase: str,
    pid: int = 4242,
    log_path: str = "/l",
    started_at: datetime = NOW,
):
    from jailbee import background
    from jailbee.db import get_engine

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=name,
            container_prefix=prefix,
            branch=None,
            pid=pid,
            log_path=log_path,
            now=started_at,
        )
        if phase == background.PHASE_FAILED:
            background.fail_job(s, name, "autostart step 'deps' failed", now=NOW)
        elif phase != background.PHASE_STARTING:
            background.set_phase(s, name, phase, now=NOW)


def _row_exists(name: str) -> bool:
    """Read the job table directly — every test gets a fresh state DB from the
    autouse `_isolate_state_dir` fixture (tests/conftest.py:81), which makes a
    numbered tmp dir per test, so rows never leak between tests."""
    from jailbee.db import get_engine
    from jailbee.db.models import BackgroundJob

    with Session(get_engine()) as s:
        return s.get(BackgroundJob, name) is not None


def _out(result) -> str:
    return result.stdout + (result.stderr or "")


def test_job_ls_lists_this_repos_jobs_with_the_error(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)

    result = CliRunner().invoke(app, ["job", "ls"])

    assert result.exit_code == 0, _out(result)
    assert "feat-x" in result.stdout
    assert "failed" in result.stdout
    assert "autostart step" in result.stdout


def test_job_ls_empty_prints_a_message(tmp_path, mocker) -> None:
    _cfg(tmp_path, mocker)

    result = CliRunner().invoke(app, ["job", "ls"])

    assert result.exit_code == 0, _out(result)
    assert "no background jobs" in result.stdout.lower()


def test_job_ls_hides_other_repos_unless_all_repos(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("other-feat-y", prefix="other", phase=background.PHASE_FAILED)

    scoped = CliRunner().invoke(app, ["job", "ls"])
    assert "feat-y" not in scoped.stdout

    everything = CliRunner().invoke(app, ["job", "ls", "--all-repos"])
    assert everything.exit_code == 0, _out(everything)
    assert "other-feat-y" in everything.stdout


def test_job_ls_all_repos_applies_ssh_scope(tmp_path, mocker) -> None:
    from jailbee import background
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    _cfg(tmp_path, mocker)
    _seed("other-feat-y", prefix="other", phase=background.PHASE_FAILED)
    _seed("myrepo-feat-z", phase=background.PHASE_FAILED)
    mocker.patch(
        "jailbee.remote_ssh.repo_scope.scope_for_session",
        return_value=RemoteRepoScope(frozenset({"other"})),
    )

    result = CliRunner().invoke(app, ["job", "ls", "--all-repos"])

    assert result.exit_code == 0, _out(result)
    assert "feat-z" in result.stdout
    assert "other-feat-y" not in result.stdout


def test_job_ls_json_emits_the_untruncated_error(tmp_path, mocker) -> None:
    import json

    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)

    result = CliRunner().invoke(app, ["job", "ls", "-o", "json"])

    assert result.exit_code == 0, _out(result)
    payload = json.loads(result.stdout)
    assert payload[0]["error"] == "autostart step 'deps' failed"


def test_job_clear_removes_a_failed_row_without_touching_the_container(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    destroy = mocker.patch("jailbee.lifecycle.destroy_container")

    result = CliRunner().invoke(app, ["job", "clear", "feat-x"])

    assert result.exit_code == 0, _out(result)
    assert "Cleared failed create job for 'feat-x'" in result.stdout
    assert "container untouched" in result.stdout
    assert not _row_exists("myrepo-feat-x")
    destroy.assert_not_called()


def test_job_clear_works_when_no_container_ever_existed(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-ghost", phase=background.PHASE_FAILED)
    incus_cls = mocker.patch("jailbee.incus.Incus")
    incus_cls.return_value.exists.return_value = False

    result = CliRunner().invoke(app, ["job", "clear", "ghost"])

    assert result.exit_code == 0, _out(result)
    assert not _row_exists("myrepo-ghost")


def test_job_clear_reports_the_last_phase_for_a_dead_worker(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-y", phase=background.PHASE_CLONING, pid=999)
    mocker.patch.object(background, "worker_alive", return_value=False)

    result = CliRunner().invoke(app, ["job", "clear", "feat-y"])

    assert result.exit_code == 0, _out(result)
    assert "stale create job" in result.stdout
    assert "cloning" in result.stdout
    assert not _row_exists("myrepo-feat-y")


def test_job_clear_refuses_a_live_job_and_points_at_the_log(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-z", phase=background.PHASE_CLONING, pid=1234)
    mocker.patch.object(background, "worker_alive", return_value=True)

    result = CliRunner().invoke(app, ["job", "clear", "feat-z"])

    assert result.exit_code == 1
    combined = _out(result)
    assert "still running" in combined
    assert "phase=cloning" in combined
    assert "pid 1234" in combined
    assert "jailbee job log feat-z --follow" in combined
    assert _row_exists("myrepo-feat-z")


def test_job_clear_unknown_name_exits_one(tmp_path, mocker) -> None:
    _cfg(tmp_path, mocker)

    result = CliRunner().invoke(app, ["job", "clear", "nope"])

    assert result.exit_code == 1
    assert "no background job for 'nope'" in _out(result)


def test_job_clear_reports_missing_when_row_vanishes_between_lookup_and_clear(
    tmp_path, mocker
) -> None:
    """TOCTOU: lookup_background_job finds the row, but clear_job's own read
    (a moment later) does not — e.g. a worker's delete_job or `jailbee destroy`
    raced it. clear_job then returns reason="missing", and the CLI must
    report the same "no background job for" message as the up-front check,
    not the "still running" message meant for reason="running"."""
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    mocker.patch.object(
        background,
        "clear_job",
        return_value=background.ClearOutcome(cleared=False, reason="missing"),
    )

    result = CliRunner().invoke(app, ["job", "clear", "feat-x"])

    assert result.exit_code == 1
    combined = _out(result)
    assert "no background job for 'feat-x'" in combined
    assert "still running" not in combined


def test_job_clear_all_clears_dead_and_skips_live(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-dead", phase=background.PHASE_FAILED)
    _seed("myrepo-live", phase=background.PHASE_CLONING, pid=1234)
    mocker.patch.object(background, "worker_alive", side_effect=lambda pid, **_kw: pid == 1234)

    result = CliRunner().invoke(app, ["job", "clear", "--all"])

    assert result.exit_code == 0, _out(result)
    assert not _row_exists("myrepo-dead")
    assert _row_exists("myrepo-live")
    assert "still running" in _out(result)


def test_job_clear_name_and_all_are_mutually_exclusive(tmp_path, mocker) -> None:
    _cfg(tmp_path, mocker)

    result = CliRunner().invoke(app, ["job", "clear", "feat-x", "--all"])

    assert result.exit_code == 2
    assert "mutually exclusive" in _out(result)


def test_job_clear_without_name_off_a_tty_mentions_all(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = CliRunner().invoke(app, ["job", "clear"])
    assert result.exit_code == 2
    combined = _out(result)
    assert "--all" in combined
    assert "feat-x" in combined
    assert _row_exists("myrepo-feat-x")


def test_job_clear_without_name_asks_even_for_one(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    select = mocker.patch("jailbee.prompting._select", return_value="myrepo-feat-x")
    result = CliRunner().invoke(app, ["job", "clear"])
    assert result.exit_code == 0, _out(result)
    assert select.call_count == 1
    assert not _row_exists("myrepo-feat-x")


def test_job_clear_without_name_cancelled_clears_nothing(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.prompting._select", return_value=None)
    result = CliRunner().invoke(app, ["job", "clear"])
    assert result.exit_code == 1
    assert _row_exists("myrepo-feat-x")


def test_job_clear_without_name_offers_only_clearable_jobs(tmp_path, mocker) -> None:
    import os

    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    _seed("myrepo-feat-live", phase=background.PHASE_STARTING, pid=os.getpid())
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = CliRunner().invoke(app, ["job", "clear"])
    assert result.exit_code == 2
    assert "feat-x" in _out(result)
    assert "feat-live" not in _out(result)


def test_job_clear_without_name_and_nothing_clearable_exits_2(tmp_path, mocker) -> None:
    import os

    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-live", phase=background.PHASE_STARTING, pid=os.getpid())
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    select = mocker.patch("jailbee.prompting._select")
    result = CliRunner().invoke(app, ["job", "clear"])
    assert result.exit_code == 2
    assert "no clearable background jobs" in _out(result)
    select.assert_not_called()
    assert _row_exists("myrepo-feat-live")


def test_job_log_without_name_takes_the_only_job(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    log = tmp_path / "worker.log"
    log.write_text("cloning repo\n")
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED, log_path=str(log))
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = CliRunner().invoke(app, ["job", "log"])
    assert result.exit_code == 0, _out(result)
    assert result.stdout == "cloning repo\n"  # the Using-line is not in the data stream
    assert "Using background job" in result.stderr
    assert "feat-x" in result.stderr


def test_job_log_without_name_off_a_tty_names_the_jobs(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED)
    _seed("myrepo-feat-y", phase=background.PHASE_FAILED)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = CliRunner().invoke(app, ["job", "log"])
    assert result.exit_code == 2
    assert "Candidates: feat-x, feat-y" in _out(result)


def test_job_log_without_name_and_no_jobs_exits_2(tmp_path, mocker) -> None:
    _cfg(tmp_path, mocker)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    result = CliRunner().invoke(app, ["job", "log"])
    assert result.exit_code == 2
    assert "no background jobs in this repo" in _out(result)


def test_job_log_prints_the_workers_log(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    log = tmp_path / "worker.log"
    log.write_text("cloning repo\ndone\n")
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED, log_path=str(log))

    result = CliRunner().invoke(app, ["job", "log", "feat-x"])

    assert result.exit_code == 0, _out(result)
    assert "cloning repo" in result.stdout


def test_job_log_refuses_another_run_than_the_one_named(tmp_path, mocker) -> None:
    from datetime import timedelta

    from jailbee import background

    _cfg(tmp_path, mocker)
    log = tmp_path / "worker.log"
    log.write_text("newer output\n")
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED, log_path=str(log))

    def run(started: datetime):
        return CliRunner().invoke(
            app, ["job", "log", "--started-at", started.isoformat(), "feat-x"]
        )

    older = run(NOW - timedelta(minutes=5))
    assert older.exit_code == 1
    assert "newer background job" in _out(older)
    assert "newer output" not in _out(older)
    same = run(NOW)
    assert same.exit_code == 0, _out(same)
    assert "newer output" in same.stdout


def test_job_log_missing_file_names_the_path(tmp_path, mocker) -> None:
    from jailbee import background

    _cfg(tmp_path, mocker)
    missing = tmp_path / "gone.log"
    _seed("myrepo-feat-x", phase=background.PHASE_FAILED, log_path=str(missing))

    result = CliRunner().invoke(app, ["job", "log", "feat-x"])

    assert result.exit_code == 1
    assert str(missing) in _out(result)


def test_job_log_unknown_name_exits_one(tmp_path, mocker) -> None:
    _cfg(tmp_path, mocker)

    result = CliRunner().invoke(app, ["job", "log", "nope"])

    assert result.exit_code == 1
    assert "no background job for 'nope'" in _out(result)


@pytest.mark.parametrize(
    "ending", ["failed", "dead", "cleared", "replaced", "new-log", "failed-stage", "db-error"]
)
def test_job_log_follow_stops_when_the_original_job_ends(tmp_path, mocker, ending) -> None:
    import os
    from functools import partial

    from sqlalchemy.exc import OperationalError

    from jailbee import background, jobs
    from jailbee.db import get_engine

    _cfg(tmp_path, mocker)
    name = "myrepo-feat-x"
    log = tmp_path / "worker.log"
    log.write_text("worker output\n")
    phase = background.PHASE_FAILED if ending == "failed" else background.PHASE_STARTING
    _seed(name, phase=phase, pid=2**31 - 1 if ending == "dead" else os.getpid(), log_path=str(log))
    if ending == "failed-stage":
        with Session(get_engine()) as session:
            background.adopt_autostart(session, name, now=NOW)
            background.set_phase(session, name, background.PHASE_FAILED, now=NOW)
    if ending == "db-error":
        list_jobs = background.list_jobs
        reads = 0

        def fail_second_read(*args):
            nonlocal reads
            reads += 1
            if reads == 2:
                raise OperationalError("SELECT", None, OSError("job tracking unavailable"))
            return list_jobs(*args)

        mocker.patch("jailbee.background.list_jobs", side_effect=fail_second_read)

    expect_sleep = ending not in {"failed", "dead"}
    slept = False

    def sleep(_seconds: float) -> None:
        nonlocal slept
        assert expect_sleep and not slept, "follow outlived its job"
        slept = True
        if ending in {"replaced", "new-log"}:
            _seed(
                name,
                phase=phase,
                pid=os.getpid(),
                log_path=str(tmp_path / "new.log" if ending == "new-log" else log),
                started_at=NOW + timedelta(seconds=1) if ending == "replaced" else NOW,
            )
        else:
            with Session(get_engine()) as session:
                background.delete_job(session, name)

    mocker.patch("jailbee.jobs.follow_log", new=partial(jobs.follow_log, sleep=sleep))

    result = CliRunner().invoke(app, ["job", "log", "feat-x", "--follow"])

    assert result.exit_code == 0, repr(result.exception)
    assert result.stdout == "worker output\n"
    assert slept == expect_sleep
