"""Tests for the dashboard's detached command runner."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from jailbee.dashboard.jobs import JobResult, JobRunner, needs_terminal


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _drain(runner: JobRunner, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while runner.active() and time.monotonic() < deadline:
        runner.poll()
        time.sleep(0.01)
    runner.poll()


def test_success_reports_returncode_to_callback(tmp_path: Path) -> None:
    results: list[JobResult] = []
    runner = JobRunner()
    runner.start("k", "doing", _py("pass"), tmp_path, results.append)
    _drain(runner)
    assert results == [JobResult(returncode=0, stderr="")]
    assert runner.active() == []


def test_snapshot_job_captures_stdout_only_when_requested(tmp_path: Path) -> None:
    results: list[JobResult] = []
    runner = JobRunner()
    runner.start(
        "k", "snapshot", _py("print('snapshot')"), tmp_path, results.append, capture_stdout=True
    )
    _drain(runner)
    assert results[0].stdout == "snapshot\n"


def test_job_runner_delivers_progress_and_strips_it(tmp_path: Path) -> None:
    import threading

    events = []
    runner = JobRunner()
    code = (
        "import os,sys; assert os.environ['JAILBEE_PROGRESS_LINES'] == '1'; "
        "sys.stderr.write('jailbee-progress: 1/2\\nreal warning\\n"
        "prefix jailbee-progress: 9/9\\njailbee-progress: 2/2\\n'); sys.stderr.flush()"
    )
    runner.start(
        "k",
        "publish",
        _py(code),
        tmp_path,
        lambda result: events.append(("done", result)),
        on_progress=lambda n, total: events.append(
            ("progress", n, total, threading.current_thread())
        ),
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with runner._lock:
            finished = bool(runner._finished)
        if finished:
            break
        time.sleep(0.01)
    assert finished
    assert events == []
    runner.poll()
    assert len(events) == 2
    assert events[0] == ("progress", 2, 2, threading.current_thread())
    result = events[-1][1]
    assert result.returncode == 0
    assert result.stderr.strip() == "real warning\nprefix jailbee-progress: 9/9"


def test_job_runner_progress_does_not_deadlock_on_stdout(tmp_path: Path) -> None:
    results = []
    runner = JobRunner()
    code = (
        "import sys; sys.stdout.write('x' * (1 << 20)); "
        "sys.stderr.write('jailbee-progress: 1/1\\n')"
    )
    runner.start(
        "k",
        "publish",
        _py(code),
        tmp_path,
        results.append,
        capture_stdout=True,
        on_progress=lambda n, total: None,
    )
    _drain(runner)
    assert results and len(results[0].stdout) == 1 << 20


def test_job_runner_without_progress_leaves_env_alone(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JAILBEE_PROGRESS_LINES", raising=False)
    results = []
    runner = JobRunner()
    code = "import os,sys; sys.exit(3 if 'JAILBEE_PROGRESS_LINES' in os.environ else 0)"
    runner.start("k", "publish", _py(code), tmp_path, results.append)
    _drain(runner)
    assert results[0].returncode == 0


def test_failure_keeps_stderr_and_failure_line(tmp_path: Path) -> None:
    results: list[JobResult] = []
    runner = JobRunner()
    code = "import sys; sys.stderr.write('noise\\n\\nreal reason\\n\\n'); sys.exit(3)"
    runner.start("k", "doing", _py(code), tmp_path, results.append)
    _drain(runner)
    assert results[0].returncode == 3
    assert results[0].failure_line() == "real reason"


def test_callbacks_run_only_on_the_polling_thread(tmp_path: Path) -> None:
    import threading

    seen: list[threading.Thread] = []
    runner = JobRunner()
    runner.start(
        "k", "doing", _py("pass"), tmp_path, lambda _r: seen.append(threading.current_thread())
    )
    deadline = time.monotonic() + 10
    while not runner._finished and time.monotonic() < deadline:  # finished, not yet polled
        time.sleep(0.01)
    assert runner._finished
    assert seen == []  # finished, but nothing delivered until poll()
    runner.poll()
    assert seen == [threading.current_thread()]


def test_key_is_busy_until_the_job_is_delivered(tmp_path: Path) -> None:
    runner = JobRunner()
    runner.start("k", "doing", _py("import time; time.sleep(0.3)"), tmp_path, lambda _r: None)
    assert runner.busy("k")
    assert not runner.busy("other")
    assert runner.active() == ["doing"]
    _drain(runner)
    assert not runner.busy("k")


def test_starting_a_busy_key_is_refused(tmp_path: Path) -> None:
    runner = JobRunner()
    runner.start("k", "doing", _py("import time; time.sleep(0.3)"), tmp_path, lambda _r: None)
    with pytest.raises(ValueError, match="already running"):
        runner.start("k", "again", _py("pass"), tmp_path, lambda _r: None)
    _drain(runner)


def test_call_runs_off_thread_and_delivers_on_poll() -> None:
    import threading

    release = threading.Event()
    ran_on: list[threading.Thread] = []
    seen: list[tuple[str, threading.Thread]] = []

    def fn() -> str:
        ran_on.append(threading.current_thread())
        release.wait(5)
        return "listing"

    runner = JobRunner()
    runner.call("k", "listing", fn, lambda value: seen.append((value, threading.current_thread())))
    assert runner.active() == ["listing"]  # returned before fn finished
    with pytest.raises(ValueError, match="already running"):
        runner.call("k", "again", lambda: "x", lambda _v: None)
    release.set()
    _drain(runner)
    assert ran_on and ran_on[0] is not threading.current_thread()
    assert seen == [("listing", threading.current_thread())]
    assert runner.active() == []


def test_unspawnable_command_raises_and_does_not_stay_busy(tmp_path: Path) -> None:
    runner = JobRunner()
    with pytest.raises(OSError):
        runner.start("k", "doing", _py("pass"), tmp_path / "vanished", lambda _r: None)
    assert not runner.busy("k")


def test_child_has_no_stdin(tmp_path: Path) -> None:
    results: list[JobResult] = []
    runner = JobRunner()
    code = "import sys; sys.exit(0 if sys.stdin.read() == '' else 1)"
    runner.start("k", "doing", _py(code), tmp_path, results.append)
    _drain(runner)
    assert results[0].returncode == 0


def test_needs_terminal_matches_the_questions_jb_new_asks() -> None:
    assert needs_terminal(JobResult(2, "error: ... there is no terminal to ask on. Re-run"))
    assert needs_terminal(JobResult(1, "confirmation needed"))
    assert not needs_terminal(JobResult(1, "git fetch failed"))
    assert not needs_terminal(JobResult(0, "confirmation needed"))


# A helper daemon the command leaves behind — an ssh ControlPersist master, a
# git credential cache, a gpg-agent — inherits its stdout/stderr and keeps
# the pipes open long after the command itself has exited (#210). The
# command's last stderr line has no newline, and a progress line is mixed in.
_LEAVES_A_DAEMON = (
    "import pathlib, subprocess, sys\n"
    "daemon = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],"
    " stdin=subprocess.DEVNULL, start_new_session=True)\n"
    "pathlib.Path(sys.argv[1]).write_text(str(daemon.pid))\n"
    "print('out', flush=True)\n"
    "print('creating', file=sys.stderr, flush=True)\n"
    "print('{progress}', file=sys.stderr, flush=True)\n"
    "sys.stderr.write('created in the background'); sys.stderr.flush()\n"
)


@pytest.mark.parametrize("progress", [False, True])
def test_a_finished_command_is_delivered_although_a_daemon_holds_its_pipes(
    tmp_path: Path, progress: bool
) -> None:
    """The job ends when the command exits, not when the last pipe writer does.

    Waiting for EOF kept a `jailbee new --background` that had already handed
    over to its worker showing as running for as long as the daemon lived.
    """
    import os
    import signal

    from jailbee.publish_progress import progress_line

    line = progress_line(1, 2)
    results: list[JobResult] = []
    seen: list[tuple[int, int]] = []
    pid_file = tmp_path / "daemon.pid"
    runner = JobRunner()
    started = time.monotonic()
    try:
        runner.start(
            "k",
            "creating",
            [sys.executable, "-c", _LEAVES_A_DAEMON.replace("{progress}", line), str(pid_file)],
            tmp_path,
            results.append,
            capture_stdout=True,
            on_progress=(lambda n, t: seen.append((n, t))) if progress else None,
        )
        _drain(runner, timeout=15.0)
        assert runner.active() == []
        assert time.monotonic() - started < 10.0
        expected = "creating\n" + ("" if progress else line + "\n") + "created in the background"
        assert results == [JobResult(0, expected, "out\n")]
        assert seen == ([(1, 2)] if progress else [])
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), signal.SIGKILL)
