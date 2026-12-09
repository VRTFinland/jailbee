import os
import subprocess
import sys
from pathlib import Path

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
