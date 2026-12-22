"""Run the real container CLI with only the installed-image gates substituted."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def artifact_command(path: Path, *, before_main: str = "") -> tuple[list[str], dict[str, str]]:
    bootstrap = (
        "from pathlib import Path\n"
        "from jailbee import container_main, entry\n"
        "container_main.container_deps.check = lambda: None\n"
        "container_main.PACKAGE_DIR = Path.cwd()\n"
        f"{before_main}\n"
        "entry.main()\n"
    )
    env = {**os.environ, "JAILBEE_CONTEXT": "container"}
    env.pop("JAILBEE_ROLE", None)
    env.pop("JAILBEE_PROMPT_FD", None)
    return [sys.executable, "-c", bootstrap, "artifact", "update", str(path)], env


def publish_artifact(path: Path) -> subprocess.CompletedProcess[str]:
    args, env = artifact_command(path)
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
