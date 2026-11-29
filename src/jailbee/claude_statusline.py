"""JailBee's managed Claude statusline: record the live window, then run the user's own line.

Claude Code tells only its statusline how large the session's context window
is (`context_window.context_window_size`): the transcript records the model id
without the `[1m]` choice, hooks carry no model, and an alias such as
`--model opus` may resolve to a 1M window server-side. JailBee's managed
settings therefore name this command as the statusline. It writes the size to
`<config home>/jailbee/context-window/<session id>.json`, where the host's
activity reader finds it next to the transcripts, and then replaces itself with
the statusline the user configured (local, project, then user settings), fed
the same input. Claude merges the managed `statusLine` object over the user's,
so their `padding` and `refreshInterval` still apply.

Container-side and standard library only. Any failure records nothing and
still runs the user's line: a statusline must never break the session.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any

MAX_INPUT = 256 * 1024
MAX_SETTINGS = 1024 * 1024
MAX_WINDOW = 100_000_000
WINDOW_DIR = ("jailbee", "context-window")
WRAPPED_ENV = "JAILBEE_STATUSLINE_WRAPPED"
SESSION_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def window_path(config_home: Path, session_id: str) -> Path | None:
    """Where a session's recorded window lives; None for anything but a UUID."""
    if SESSION_ID.fullmatch(session_id) is None:
        return None
    return config_home.joinpath(*WINDOW_DIR, f"{session_id}.json")


def parse_window(value: object) -> int | None:
    """A plausible window size, or None (bools and strings are not sizes)."""
    if type(value) is not int or not 0 < value <= MAX_WINDOW:
        return None
    return value


def config_home() -> Path:
    """Claude's own resolution: `CLAUDE_CONFIG_DIR`, else `~/.claude`."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def record(data: dict[str, Any], home: Path) -> None:
    """Write the payload's window for its session, unless it is already there."""
    session_id = data.get("session_id")
    window_info = data.get("context_window")
    if not isinstance(session_id, str) or not isinstance(window_info, dict):
        return
    window = parse_window(window_info.get("context_window_size"))
    target = window_path(home, session_id)
    if window is None or target is None:
        return
    content = json.dumps({"context_window_size": window}) + "\n"
    try:
        if target.read_bytes() == content.encode():
            return
    except OSError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".window-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _settings_line(path: Path) -> str | None:
    """The statusline command a settings file names, or None."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_SETTINGS + 1)
        if len(raw) > MAX_SETTINGS:
            return None
        settings = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    line = settings.get("statusLine") if isinstance(settings, dict) else None
    if not isinstance(line, dict) or line.get("type") != "command":
        return None
    command = line.get("command")
    return command if isinstance(command, str) and command.strip() else None


def _is_wrapper(command: str) -> bool:
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return (
        len(words) >= 3
        and Path(words[0]).name in {"jailbee", "jb"}
        and words[1:3] == ["hook", "statusline"]
    )


def user_command(data: dict[str, Any], home: Path) -> str | None:
    """The user's own statusline: local, then project, then user settings."""
    workspace = data.get("workspace")
    candidates = [workspace.get("project_dir") if isinstance(workspace, dict) else None]
    candidates.append(data.get("cwd"))
    project = next((c for c in candidates if isinstance(c, str) and c), os.getcwd())
    for path in (
        Path(project) / ".claude" / "settings.local.json",
        Path(project) / ".claude" / "settings.json",
        home / "settings.json",
    ):
        command = _settings_line(path)
        if command is not None:
            return None if _is_wrapper(command) else command
    return None


def _exec_user_line(command: str, raw: bytes) -> None:
    """Replace this process with `command` reading `raw` on stdin."""
    stdin = tempfile.TemporaryFile()
    stdin.write(raw)
    stdin.flush()
    stdin.seek(0)
    os.dup2(stdin.fileno(), 0)
    sys.stdout.flush()
    shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
    os.execve(shell, [shell, "-c", command], {**os.environ, WRAPPED_ENV: "1"})


def main() -> int:
    """Record, then hand over to the user's statusline; never fail the session.

    Anything wrong with the input or with files on disk only skips recording
    (or finding the user's line): the statusline must keep drawing.
    """
    if os.environ.get(WRAPPED_ENV):
        return 0
    try:
        raw = sys.stdin.buffer.read()
    except OSError:
        raw = b""
    data: object = None
    if len(raw) <= MAX_INPUT:
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            data = None
    payload = data if isinstance(data, dict) else {}
    try:
        home = config_home()
        record(payload, home)
        command = user_command(payload, home)
    except Exception:  # a statusline never fails over a file JailBee does not own
        return 0
    if command is None:
        return 0
    try:
        _exec_user_line(command, raw)
    except OSError:
        return 0
    return 0
