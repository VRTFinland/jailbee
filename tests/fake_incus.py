"""A stand-in ``incus`` executable, so tests run the real wrapper and real scripts."""

from __future__ import annotations

import os
from pathlib import Path

from jailbee.incus import Incus

# `exec` keeps the PID, so a recorded PID is the "container" command itself.
_SCRIPT = """#!/bin/sh
echo "$$" >> "$0.pids"
echo "$*" | head -n 1 >> "$0.args"
while [ "$#" -gt 0 ] && [ "$1" != python3 ] && [ "$1" != bash ]; do shift; done
exec "$@"
"""


class FakeIncusBinary:
    """Runs ``incus exec … python3 …`` (or ``bash``) on this machine as the current user."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "incus"
        self.path.write_text(_SCRIPT)
        self.path.chmod(0o755)

    def incus(self, *, new_session: bool = False) -> Incus:
        return Incus(binary=str(self.path), new_session=new_session)

    @property
    def pids(self) -> list[int]:
        try:
            return [int(line) for line in Path(f"{self.path}.pids").read_text().split()]
        except FileNotFoundError:
            return []

    @property
    def calls(self) -> list[str]:
        try:
            return Path(f"{self.path}.args").read_text().splitlines()
        except FileNotFoundError:
            return []

    def unreaped(self) -> list[int]:
        """Started commands that still exist, running or as zombies."""
        return [pid for pid in self.pids if os.path.exists(f"/proc/{pid}")]
