import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import test_loaded
from tests.load_env import scaled


def test_ci_runs_suite_without_hog(tmp_path):
    marker = tmp_path / "ran"
    env = {**os.environ, "CI": "true", "LOADED_SUITE": f"printf ok > {marker}"}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        capture_output=True,
        text=True,
        timeout=scaled(10),
    )
    assert result.returncode == 0, result.stderr
    assert marker.read_text() == "ok"


def test_invalid_cpu_count_is_refused():
    env = {**os.environ, "CI": "", "LOADED_CPUS": "0", "LOADED_SUITE": "exit 0"}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        capture_output=True,
        text=True,
        timeout=scaled(10),
    )
    assert result.returncode == 2
    assert "LOADED_CPUS" in result.stderr


def test_ci_propagates_suite_failure():
    env = {**os.environ, "CI": "true", "LOADED_SUITE": "exit 17"}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        capture_output=True,
        text=True,
        timeout=scaled(10),
    )
    assert result.returncode == 17


@pytest.mark.parametrize("suite_status", [0, 17])
def test_load_generator_is_reaped_on_suite_exit(tmp_path, monkeypatch, suite_status):
    marker = tmp_path / "hog"
    fake = tmp_path / "stress-ng"
    fake.write_text(f'#!/bin/sh\nprintf "%s" "$$" > {marker}\nexec sleep 300\n')
    fake.chmod(0o755)
    monkeypatch.setenv("CI", "")
    monkeypatch.setenv("LOADED_CPUS", "1")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("LOADED_SUITE", f'test -s "{marker}" && exit {suite_status}')
    monkeypatch.setattr(test_loaded.os, "sched_setaffinity", lambda *_: None)

    def pressure() -> int:
        return int(marker.exists() and marker.stat().st_size > 0)

    monkeypatch.setattr(test_loaded, "pressure_total", pressure)
    # main() installs process-wide handlers; restore them after exercising it.
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    handlers = [signal.getsignal(sig) for sig in signals]
    try:
        assert test_loaded.main() == suite_status
        assert not Path(f"/proc/{int(marker.read_text())}").exists()
    finally:
        for sig, previous in zip(signals, handlers, strict=True):
            signal.signal(sig, previous)


def test_interrupt_stops_load_generator(tmp_path):
    marker = tmp_path / "hog"
    suite_marker = tmp_path / "suite"
    fake = tmp_path / "stress-ng"
    fake.write_text(f'#!/bin/sh\nprintf "%s" "$$" > {marker}\nwhile :; do :; done\n')
    fake.chmod(0o755)
    env = {
        **os.environ,
        "CI": "",
        "LOADED_CPUS": "1",
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        # The suite must not finish between the hog's readiness and SIGINT.
        "LOADED_SUITE": f'printf "%s" "$$" > {suite_marker}; exec sleep 300',
    }
    runner = subprocess.Popen(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + scaled(10)
        while time.monotonic() < deadline:
            if all(p.exists() and p.stat().st_size for p in (suite_marker, marker)):
                break
            time.sleep(0.01)
        assert all(p.exists() and p.stat().st_size for p in (suite_marker, marker))
        pid = int(marker.read_text())
        suite_pid = int(suite_marker.read_text())
        runner.send_signal(signal.SIGINT)
        assert runner.wait(timeout=scaled(10)) == 130
        assert not Path(f"/proc/{pid}").exists()
        assert not Path(f"/proc/{suite_pid}").exists()
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux process state")
def test_killed_runner_stops_hog_and_suite_descendants(tmp_path):
    marker = tmp_path / "hog-pids"
    suite_marker = tmp_path / "suite"
    fake = tmp_path / "stress-ng"
    fake.write_text(
        f'#!/bin/sh\n(while :; do :; done) &\nprintf "%s %s" "$$" "$!" > {marker}\nwait\n'
    )
    fake.chmod(0o755)
    env = {
        **os.environ,
        "CI": "",
        "LOADED_CPUS": "1",
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "LOADED_SUITE": f'sleep 300 & printf "%s %s" "$$" "$!" > {suite_marker}; wait',
    }
    runner = subprocess.Popen(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pids = []
    try:
        deadline = time.monotonic() + scaled(15)
        while time.monotonic() < deadline:
            if all(p.exists() and p.stat().st_size for p in (suite_marker, marker)):
                break
            time.sleep(0.01)
        assert all(p.exists() and p.stat().st_size for p in (suite_marker, marker))
        pids = [int(pid) for path in (marker, suite_marker) for pid in path.read_text().split()]
        runner.kill()
        runner.wait(timeout=scaled(10))
        deadline = time.monotonic() + scaled(5)
        while time.monotonic() < deadline:
            if all(not _running(pid) for pid in pids):
                break
            time.sleep(0.02)
        assert all(not _running(pid) for pid in pids), "hog or suite survived runner death"
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        for path in (marker, suite_marker):
            if path.exists():
                for pid in path.read_text().split():
                    if _running(int(pid)):
                        try:
                            os.kill(int(pid), signal.SIGKILL)
                        except ProcessLookupError:
                            pass


def _running(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


def test_load_generator_exit_invalidates_a_successful_suite(monkeypatch, mocker, capsys):
    monkeypatch.setenv("CI", "")
    monkeypatch.setenv("LOADED_CPUS", "1")
    monkeypatch.setenv("LOADED_SUITE", "exit 0")
    monkeypatch.setattr(test_loaded.os, "sched_setaffinity", lambda *_: None)
    monkeypatch.setattr(test_loaded, "pressure_total", lambda: None)
    hog = mocker.Mock()
    suite = mocker.Mock()
    suite.wait.return_value = 0
    hog.poll.return_value = 0
    mocker.patch.object(test_loaded.shutil, "which", return_value="stress-ng")
    mocker.patch.object(test_loaded.subprocess, "Popen", side_effect=[hog, suite])
    mocker.patch.object(test_loaded, "stop")
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    handlers = [signal.getsignal(sig) for sig in signals]
    try:
        assert test_loaded.main() == 1
        assert "load generator exited" in capsys.readouterr().err
    finally:
        for sig, previous in zip(signals, handlers, strict=True):
            signal.signal(sig, previous)
