"""Validate saved Claude launchers and prepare safe resume commands."""

from __future__ import annotations

import json
import logging
import os
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from jailbee.accounts.adapters.claude import ClaudeAdapter
from jailbee.claude_options import VALUE_OPTIONS, VARIADIC_OPTIONS
from jailbee.config.models_agents import AutostartStep
from jailbee.incus import IncusError

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.incus import Incus

log = logging.getLogger(__name__)
BOOT_SESSION_ENV = "JAILBEE_BOOT_SESSION_ID"
BOOT_EXTRA_ENV = "JAILBEE_BOOT_EXTRA_WINDOW"


@dataclass(frozen=True)
class ResumeEntry:
    session_id: str
    cwd: str  # Snapshot metadata, not the launch directory.
    launcher: tuple[str, ...]
    window: str | None


_OPTIONAL_OPTIONS = {
    "--prompt-suggestions",
    "--worktree",
    "-w",
    "--debug",
    "-d",
    "--remote-control",
}
_REMOVE_FLAGS = {"-r", "--resume", "-c", "--continue", "--fork-session", "-p", "--print"}


def parse_snapshot(raw: str) -> list[ResumeEntry]:
    """Parse untrusted snapshot JSON, dropping malformed session rows."""
    if len(raw) > 65536:
        return []
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError, TypeError):
        return []
    if (
        not isinstance(payload, dict)
        or type(payload.get("version")) is not int
        or payload["version"] != 1
    ):
        return []
    if payload.get("source") not in ("capture", "stale"):
        return []
    rows = payload.get("sessions")
    if not isinstance(rows, list):
        return []

    entries: list[ResumeEntry] = []
    for row in rows:
        try:
            entry = _parse_entry(row)
        except (TypeError, ValueError, RecursionError):
            continue
        if entry is not None:
            entries.append(entry)
    return entries


def _parse_entry(row: Any) -> ResumeEntry | None:
    if not isinstance(row, dict) or row.get("agent") != "claude":
        return None
    session_id = row.get("session_id")
    cwd = row.get("cwd")
    launcher = row.get("launcher")
    window = row.get("window")
    if not isinstance(session_id, str) or ClaudeAdapter().resume_args(session_id) is None:
        return None
    if (
        not isinstance(cwd, str)
        or not os.path.isabs(cwd)
        or "\0" in cwd
        or "\n" in cwd
        or "\r" in cwd
    ):
        return None
    if (
        not isinstance(launcher, list)
        or not launcher
        or any(not isinstance(arg, str) or "\0" in arg for arg in launcher)
    ):
        return None
    if os.path.basename(launcher[0]) not in {"claude", "claude-jb"}:
        return None
    if window is not None and (not isinstance(window, str) or "\0" in window):
        return None
    return ResumeEntry(session_id, cwd, tuple(launcher), window)


def replay_argv(launcher: Sequence[str]) -> list[str]:
    """Remove the prior session selector and prompt while preserving options."""
    args = list(launcher)
    if not args:
        return []
    result = [args[0]]
    index = 1
    while index < len(args):
        arg = args[index]
        if arg in {"--from-pr", "--teleport", "--cloud"}:
            index += 1
            if index < len(args) and not args[index].startswith("-"):
                index += 1
            continue
        if arg == "--session-id":
            index += 1
            if index < len(args):
                index += 1
            continue
        if arg in {"-r", "--resume"}:
            index += 1
            if index < len(args) and not args[index].startswith("-"):
                index += 1
            continue
        if arg == "--":
            break
        if (
            arg.startswith("--resume=")
            or arg.startswith("--session-id=")
            or arg.startswith(("--from-pr=", "--teleport=", "--cloud="))
            or arg in _REMOVE_FLAGS
        ):
            index += 1
            continue
        if arg in _OPTIONAL_OPTIONS:
            result.append(arg)
            index += 1
            if index < len(args) and not args[index].startswith("-"):
                result.append(args[index])
                index += 1
            continue
        if arg in VALUE_OPTIONS:
            result.append(arg)
            index += 1
            if arg in VARIADIC_OPTIONS:
                while index < len(args) and not args[index].startswith("-"):
                    result.append(args[index])
                    index += 1
            elif index < len(args):
                result.append(args[index])
                index += 1
            continue
        if arg.startswith("-"):
            result.append(arg)
        # Bare positional arguments are prompts and must not be replayed.
        index += 1
    return result


def resume_run(entry: ResumeEntry, *, enabled: bool = True) -> str:
    """Build a shell-safe resume command; autostart sets the repo directory."""
    resume = ClaudeAdapter().resume_args(entry.session_id)
    if resume is None:
        raise ValueError("invalid Claude session id")
    from jailbee.claude_plugin import with_settings

    command = shlex.join(replay_argv(entry.launcher))
    if enabled:
        command = with_settings(command)
    return f"exec {command} {resume}"


def capture(cfg: Config, incus: Incus, container: str) -> None:
    """Capture live sessions before a clean shutdown, best effort."""
    try:
        incus.exec(
            container,
            ["jailbee", "_agent-snapshot", "--capture"],
            uid=cfg.container_user.uid,
            timeout=15,
        )
    except IncusError:
        log.debug("Could not capture agent sessions", exc_info=True)


def boot_entries(
    cfg: Config, incus: Incus, container: str, repo_dir: str, *, retain: bool = False
) -> list[ResumeEntry]:
    """Read boot sessions, optionally retaining them until launch acknowledgement."""
    try:
        raw = incus.exec_capped(
            container,
            ["jailbee", "_agent-snapshot", "--boot", *(["--retain"] if retain else [])],
            max_bytes=65536,
            uid=cfg.container_user.uid,
            timeout=15,
        )
    except IncusError:
        log.debug("Could not consume agent sessions", exc_info=True)
        return []
    adapter = ClaudeAdapter()
    entries = []
    for entry in parse_snapshot(raw):
        paths = adapter.locate_transcript(cfg, entry.session_id)
        if paths is not None:
            error = adapter.resume_directory_error(paths, repo_dir)
            if error is None:
                entries.append(entry)
                continue
            if retain:
                log.warning(
                    "Skipping Claude session %s in %s: %s", entry.session_id, container, error
                )
        if retain:
            acknowledge_boot(cfg, incus, container, entry.session_id)
    return entries


def acknowledge_boot(cfg: Config, incus: Incus, container: str, session_id: str) -> None:
    """A successful tmux launch is the acknowledgement boundary."""
    try:
        incus.exec(
            container,
            ["jailbee", "_agent-snapshot", "--ack-boot", session_id],
            uid=cfg.container_user.uid,
            timeout=15,
        )
    except IncusError:
        log.warning("Could not acknowledge restored agent session %s", session_id, exc_info=True)


def restore_steps(
    cfg: Config,
    steps: list[AutostartStep],
    entries: Sequence[ResumeEntry],
    *,
    prompted: str | None,
    extra_env: Mapping[str, str],
) -> list[AutostartStep]:
    """Replace matching agent steps and append other saved windows."""
    from jailbee.autostart_plan import normalize_stages
    from jailbee.services.runtime import WINDOW_PREFIX
    from jailbee.tmux import window_for

    result = list(steps)
    names = {step.name for step in result}
    windows = {window_for(name) for name in names}
    for stage in normalize_stages(cfg.autostart.on_start):
        for chain in stage.all_chains():
            windows.update(window_for(step.name) for step in chain.steps)
    windows.update(window_for(WINDOW_PREFIX + name) for name in cfg.services)
    prompted_window = window_for(prompted) if prompted is not None else None

    def launcher(command: str) -> tuple[str | None, dict[str, str]]:
        try:
            words = shlex.split(command)
        except ValueError:
            return None, {}
        # Track the raw spelling independently: shlex removes expansion-relevant quotes.
        raw: list[str] = []
        start = None
        quote = ""
        escaped = False
        for i, char in enumerate(command):
            if start is None:
                if char in " \t\r\n":
                    continue
                start = i
            if escaped:
                escaped = False
            elif char == "\\" and quote != "'":
                escaped = True
            elif quote:
                if char == quote:
                    quote = ""
            elif char in "'\"":
                quote = char
            elif char in " \t\r\n":
                raw.append(command[start:i])
                start = None
        if start is not None:
            raw.append(command[start:])
        if len(raw) != len(words):
            raw = [""] * len(words)
        if words and words[0] == "exec":
            words, raw = words[1:], raw[1:]
        if words and os.path.basename(words[0]) == "env":
            words, raw = words[1:], raw[1:]
            if words and words[0] == "--":
                words, raw = words[1:], raw[1:]
        env: dict[str, str] = {}
        while words and "=" in words[0] and not words[0].startswith("-"):
            key, value = words.pop(0).split("=", 1)
            raw_word = raw.pop(0)
            if not key.isidentifier():
                return None, {}
            # A later unsupported assignment must not resurrect an earlier value.
            env.pop(key, None)
            # Unquoted keys only: their RHS starts in a known quote state.
            if not raw_word.startswith(key + "="):
                continue
            spelling = raw_word[len(key) + 1 :]
            quote = ""
            escaped = False
            dynamic = False
            for i, char in enumerate(spelling):
                if escaped:
                    if char == "\n" or (quote == '"' and char in "$`"):
                        dynamic = True
                    escaped = False
                elif char == "\\" and quote != "'":
                    escaped = True
                elif quote == "'":
                    if char == "'":
                        quote = ""
                elif char == "'" and not quote:
                    quote = "'"
                elif char == '"':
                    quote = "" if quote else '"'
                elif char == "$":
                    following = spelling[i + 1 : i + 2]
                    if following and not (following == '"' and quote == '"'):
                        dynamic = True
                elif char == "`" or (not quote and char in "~*?[]{}"):
                    dynamic = True
            if not dynamic:
                env[key] = value
        return (os.path.basename(words[0]) if words else None), env

    def is_claude_step(step: AutostartStep) -> bool:
        return launcher(step.run)[0] in {"claude", "claude-jb"}

    matches: dict[int, int] = {}
    claimed: set[int] = set()
    # Claim all exact windows before assigning the default fallback.
    for index, entry in enumerate(entries):
        if entry.window is None or entry.window == prompted_window:
            continue
        match = next(
            (
                i
                for i, step in enumerate(steps)
                if i not in claimed
                and step.name != prompted
                and is_claude_step(step)
                and window_for(step.name) == entry.window
            ),
            None,
        )
        if match is not None:
            matches[index] = match
            claimed.add(match)
    default = next(
        (
            i
            for i, step in enumerate(steps)
            if step.name == "claude"
            and step.name != prompted
            and i not in claimed
            and is_claude_step(step)
        ),
        None,
    )
    if default is not None:
        fallback = next(
            (
                i
                for i, entry in enumerate(entries)
                if i not in matches and (entry.window is None or entry.window != prompted_window)
            ),
            None,
        )
        if fallback is not None:
            matches[fallback] = default

    for index, entry in enumerate(entries):
        if entry.window is not None and entry.window == prompted_window:
            continue
        match = matches.get(index)
        exact = match is not None and entry.window == window_for(steps[match].name)
        name = steps[match].name if match is not None else ""
        if not name:
            base = window_for(entry.window or "claude")[:48].strip("_") or "claude"
            name = base
            suffix = 2
            while name in names or window_for(name) in windows:
                name = f"{base}-{suffix}"
                suffix += 1
            names.add(name)
            windows.add(window_for(name))
        env = dict(extra_env) if match is None else dict(result[match].env)
        if exact and match is not None:
            env.update(launcher(steps[match].run)[1])
        if not exact:
            binary_name = os.path.basename(entry.launcher[0])
            own = cfg.agents.get(steps[match].name) if match is not None else None
            specs = sorted(cfg.agents.values(), key=lambda spec: not spec.enabled)
            if own is not None and launcher(own.command)[0] == binary_name:
                specs = [own]
            for spec in specs:
                binary, inline_env = launcher(spec.command)
                if binary == binary_name:
                    env.update(dict(spec.env))
                    env.update(inline_env)
                    break
        update = {
            "name": name,
            "run": resume_run(entry, enabled=cfg.claude.enabled),
            "env": {**env, BOOT_SESSION_ENV: entry.session_id},
        }
        if match is not None:
            result[match] = result[match].model_copy(update=update)
        else:
            result.append(
                AutostartStep(
                    name=name,
                    run=resume_run(entry, enabled=cfg.claude.enabled),
                    env={**env, BOOT_SESSION_ENV: entry.session_id, BOOT_EXTRA_ENV: "1"},
                    background=True,
                    continue_on_error=True,
                )
            )
    if default is not None and default not in matches.values() and matches:
        result.pop(default)
    return result
