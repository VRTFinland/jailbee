"""Run the install recipe's dependency step with a local, offline uv double."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("export_status", "install_status"), [(0, 0), (1, 0), (0, 1)])
def test_install_uses_frozen_runtime_constraints_and_cleans_up(
    tmp_path: Path, export_status: int, install_status: int
) -> None:
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "root = pathlib.Path(os.environ['INSTALL_TEST_ROOT'])\n"
        "with (root / 'calls').open('a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == 'export':\n"
        "    print('fastapi==0.165.0\\nopentelemetry-api==1.45.2\\nasyncssh==2.24.0')\n"
        "    sys.exit(int(os.environ['EXPORT_STATUS']))\n"
        "constraints = pathlib.Path(sys.argv[sys.argv.index('--constraints') + 1])\n"
        "(root / 'constraints-content').write_text(constraints.read_text())\n"
        "sys.exit(int(os.environ['INSTALL_STATUS']))\n"
    )
    uv.chmod(0o755)
    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\t@set -euo pipefail;", 1)[1].split("\n\tjailbee setup", 1)[0]
    result = subprocess.run(
        ["bash", "-c", "set -euo pipefail;" + recipe.replace("$$", "$")],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "TMPDIR": str(tmp_path),
            "INSTALL_TEST_ROOT": str(tmp_path),
            "EXPORT_STATUS": str(export_status),
            "INSTALL_STATUS": str(install_status),
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == (export_status or install_status), result.stderr
    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert calls[0] == [
        "export",
        "--frozen",
        "--no-hashes",
        "--no-default-groups",
        "--extra",
        "ssh",
        "--no-emit-project",
    ]
    if export_status:
        assert len(calls) == 1, "a failed export must never fall back to an unlocked install"
    else:
        assert len(calls) == 2
        assert calls[1][:-1] == [
            "tool",
            "install",
            ".[ssh]",
            "--force",
            "--reinstall",
            "--constraints",
        ]
        assert (tmp_path / "constraints-content").read_text() == (
            "fastapi==0.165.0\nopentelemetry-api==1.45.2\nasyncssh==2.24.0\n"
        )
        assert not Path(calls[1][-1]).exists()
    assert not list(tmp_path.glob("tmp.*")), "clean up constraints even on failure"
