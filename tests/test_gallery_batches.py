import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.load_env import scaled

RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "gallery_batches.py"


def test_runner_discovers_groups_runs_serial_batches_and_reports_failures(tmp_path: Path) -> None:
    fake = tmp_path / "pytest"
    fake.write_text("""#!/usr/bin/env python3
import sys
if "--collect-only" in sys.argv:
 print("tests_e2e/test_gallery_snapshots.py::test_gallery_snapshot[phone]")
 print("tests_e2e/test_gallery_snapshots.py::test_gallery_snapshot[desktop]")
elif "--list-gallery-groups" in sys.argv:
 print("GALLERY_GROUPS=buttons,overlays")
else:
 print("1 failed" if "overlays" in " ".join(sys.argv) else "1 passed")
 sys.exit(1 if "overlays" in " ".join(sys.argv) else 0)
""")
    fake.chmod(0o755)
    env = {**os.environ, "JAILBEE_TEST_TIME_SCALE": "1"}
    result = subprocess.run(
        [sys.executable, str(RUNNER), "--output", str(tmp_path / "out"), "--pytest", str(fake)],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 1
    assert "buttons" in result.stdout and "overlays" in result.stdout
    assert "passed" in result.stdout and "failed" in result.stdout
    logs = list((tmp_path / "out").glob("gallery-*.log"))
    assert len(logs) == 1
    assert logs[0].read_text().count("--gallery-groups") == 4


@pytest.mark.parametrize(
    ("message", "status"),
    [
        (
            "FAILED test_timeout_setting - AssertionError: unexpected timeout configuration",
            "failed",
        ),
        ("++++++++++++++++ Timeout ++++++++++++++++\nThread 1:\n", "timed out"),
    ],
)
def test_runner_distinguishes_thread_timeouts_from_assertion_failures(
    tmp_path: Path, message: str, status: str
) -> None:
    fake = tmp_path / "pytest"
    fake.write_text(f"""#!/usr/bin/env python3
import sys
if '--collect-only' in sys.argv:
 print('tests_e2e/test_gallery_snapshots.py::test_gallery_snapshot[phone]')
elif '--list-gallery-groups' in sys.argv:
 assert '-rfE' in sys.argv
 print('GALLERY_GROUPS=buttons')
else:
 print({message!r})
 sys.exit(1)
""")
    fake.chmod(0o755)
    result = subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--output",
            str(tmp_path / "out"),
            "--pytest",
            str(fake),
            "--groups",
            "buttons",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert f"phone]: {status}" in result.stdout


def test_full_run_checks_aggregate_expected_references(tmp_path: Path) -> None:
    fake = tmp_path / "pytest"
    fake.write_text("""#!/usr/bin/env python3
import json, os, sys
if '--collect-only' in sys.argv:
 print('tests_e2e/test_gallery_snapshots.py::test_gallery_snapshot[phone]')
elif '--list-gallery-groups' in sys.argv:
 print('GALLERY_GROUPS=buttons,overlays')
else:
 from pathlib import Path
 import shutil
 shutil.rmtree(sys.argv[sys.argv.index('--output') + 1], ignore_errors=True)
 refs = Path('tests_e2e/snapshots')
 names = sorted(p.name for p in refs.glob('390-jailbee-dark-normal-*.png'))
 assert len(names) > 2
 group = sys.argv[sys.argv.index('--gallery-groups') + 1]
 expected = names[1:len(names)//2] if group == 'buttons' else names[len(names)//2:]
 Path(os.environ['JAILBEE_GALLERY_EXPECTED']).write_text(json.dumps({
  'stem': '390-jailbee-dark-normal', 'width': 390, 'theme': 'dark',
  'profile': 'normal', 'expected': expected}))
 print('1 passed')
""")
    fake.chmod(0o755)
    result = subprocess.run(
        [sys.executable, str(RUNNER), "--output", str(tmp_path / "out"), "--pytest", str(fake)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout.count("No gallery group for reference") == 1


def test_interrupt_kills_process_group(tmp_path: Path) -> None:
    fake = tmp_path / "pytest"
    ready = tmp_path / "ready"
    fake.write_text(f"""#!/usr/bin/env python3
import pathlib, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])
pathlib.Path({str(ready)!r}).write_text(str(child.pid))
time.sleep(300)
""")
    fake.chmod(0o755)
    process = subprocess.Popen(
        [sys.executable, str(RUNNER), "--output", str(tmp_path / "out"), "--pytest", str(fake)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + scaled(10)
        while not (ready.exists() and ready.stat().st_size) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists() and ready.stat().st_size
        pid = int(ready.read_text())
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=scaled(5))
        deadline = time.monotonic() + scaled(5)
        while time.monotonic() < deadline:
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            time.sleep(0.02)
        else:
            pytest.fail("gallery descendant survived interrupt")
        assert process.returncode != 0
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
