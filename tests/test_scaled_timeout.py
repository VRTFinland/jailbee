"""The timeout plugin uses the run's scale for effective test budgets."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_marker_timeout_is_scaled(tmp_path: Path) -> None:
    test = tmp_path / "test_sample.py"
    test.write_text(
        "import time\nimport pytest\n@pytest.mark.timeout(0.3)\n"
        "def test_wait():\n    time.sleep(0.45)\n"
    )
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
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
