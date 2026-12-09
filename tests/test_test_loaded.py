import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def test_ci_runs_suite_without_hog(tmp_path):
    marker = tmp_path / "ran"
    env = {**os.environ, "CI": "true", "LOADED_SUITE": f"printf ok > {marker}"}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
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
        timeout=10,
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
        timeout=10,
    )
    assert result.returncode == 17


def test_interrupt_stops_load_generator(tmp_path):
    marker = tmp_path / "hog"
    fake = tmp_path / "stress-ng"
    fake.write_text(f'#!/bin/sh\nprintf "%s" "$$" > {marker}\nexec sleep 300\n')
    fake.chmod(0o755)
    env = {
        **os.environ,
        "CI": "",
        "LOADED_CPUS": "1",
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "LOADED_SUITE": "true",
    }
    runner = subprocess.Popen(
        [sys.executable, "-m", "scripts.test_loaded"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), "load generator did not start"
        pid = int(marker.read_text())
        runner.send_signal(signal.SIGINT)
        assert runner.wait(timeout=10) == 130
        assert not Path(f"/proc/{pid}").exists()
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
