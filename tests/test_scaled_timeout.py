"""The timeout plugin uses the run's scale for effective test budgets."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("setting", ["marker", "cli", "ini"])
def test_effective_timeout_is_scaled(tmp_path: Path, setting: str) -> None:
    test = tmp_path / "test_sample.py"
    marker = "@pytest.mark.timeout(0.3)\n" if setting == "marker" else ""
    test.write_text(
        f"import time\nimport pytest\n{marker}"
        "def test_wait():\n    time.sleep(0.45)\n"
    )
    option = ["--timeout=0.3"] if setting == "cli" else ["-o", "timeout=0.3"]
    env = {**os.environ, "JAILBEE_TEST_TIME_SCALE": "2"}
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-rfE",
            "-p",
            "no:cacheprovider",
            "--confcutdir",
            str(ROOT),
            str(test),
            "-p",
            "conftest",
            *option,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
