"""The timeout plugin uses the run's scale for effective test budgets."""

import os
import subprocess
import sys
from pathlib import Path

from tests.load_env import scaled

ROOT = Path(__file__).resolve().parents[1]


def run_pytest(test: Path, *options: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-rfE",
            "-p",
            "no:cacheprovider",
            "--confcutdir",
            str(test.parent),
            str(test),
            "-p",
            "conftest",
            *options,
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "JAILBEE_TEST_TIME_SCALE": "2",
            "PYTEST_ADDOPTS": "-p pytest_timeout",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
        capture_output=True,
        text=True,
        timeout=scaled(30),
    )


def test_effective_timeout_is_scaled(tmp_path: Path) -> None:
    # Observe the actual timer budget without waiting for it to elapse.
    (tmp_path / "conftest.py").write_text("""
import threading
from types import SimpleNamespace
import pytest_timeout

class Timer:
    def __init__(self, budget, callback, args):
        args[0].timer_budget = budget
    def start(self): pass
    def cancel(self): pass
    def join(self): pass

pytest_timeout.threading = SimpleNamespace(
    Timer=Timer, current_thread=threading.current_thread, main_thread=threading.main_thread,
)
""")
    test = tmp_path / "test_sample.py"
    test.write_text("""
import pytest

def test_default(request):
    assert request.node.timer_budget == (6 if request.config.getoption("timeout") else 4)

@pytest.mark.timeout(.5)
def test_marker(request):
    assert request.node.timer_budget == 1
""")
    for options in ((), ("--timeout=3",)):
        result = run_pytest(test, "-o", "timeout=2", "-o", "timeout_method=thread", *options)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "2 passed" in result.stdout


def test_expired_timeout_dumps_the_waiting_thread(tmp_path: Path) -> None:
    test = tmp_path / "test_expiry.py"
    test.write_text("""
from threading import Event
import pytest

@pytest.mark.timeout(.5, method="thread")
def test_blocked():
    Event().wait()
""")
    result = run_pytest(test)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "Timeout" in output and "test_blocked" in output and "Thread" in output, output
