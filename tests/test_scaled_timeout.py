"""The timeout plugin uses the run's scale for effective test budgets."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("setting", ["marker", "cli", "ini", "expired"])
def test_effective_timeout_is_scaled(tmp_path: Path, setting: str) -> None:
    test = tmp_path / "test_sample.py"
    marker = "@pytest.mark.timeout(2)\n" if setting in {"marker", "expired"} else ""
    # Deliberately exceed the real deadline to exercise the plugin's thread dump.
    duration = 5 if setting == "expired" else 3
    test.write_text(
        f"import time\nimport pytest\n{marker}def test_wait():\n    time.sleep({duration})\n"
    )
    option = ["--timeout=2"] if setting == "cli" else ["-o", "timeout=2"]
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
        timeout=20,
    )
    output = result.stdout + result.stderr
    if setting == "expired":
        assert result.returncode != 0, output
        assert "Timeout" in output and "test_sample.py" in output, output
    else:
        assert result.returncode == 0, output
