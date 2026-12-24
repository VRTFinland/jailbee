"""Send user turns to live, foreground agent sessions through tmux."""

from __future__ import annotations

import fcntl
import hashlib
import logging
import re
import shlex
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from jailbee.accounts.adapters.base import get_adapter, wired_adapters
from jailbee.accounts.models import Screen
from jailbee.incus import IncusError
from jailbee.tmux import runuser

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from jailbee.accounts.models import AgentSession
    from jailbee.config import Config
    from jailbee.incus import Incus


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outcome:
    code: str
    message: str
    # The text may have reached the agent although delivery was not confirmed.
    typed: bool = field(default=False, kw_only=True)


_PROCESS_SCRIPT = """import os
for name in os.listdir('/proc'):
    if not name.isdigit():
        continue
    try:
        s = open('/proc/' + name + '/stat').read().rsplit(')', 1)[1].split()
        print(name, s[1], s[19], s[0], s[2], s[5], s[4])
    except (OSError, IndexError):
        pass
"""


def _running(incus: Incus, container: str) -> bool:
    return any(
        c.get("name") == container and c.get("status", "").lower() == "running"
        for c in incus.list_containers()
    )


@dataclass(frozen=True)
class _Process:
    parent: int
    start: int
    state: str
    group: int
    foreground: int
    tty: int


def _processes(incus: Incus, container: str) -> dict[int, _Process]:
    tree: dict[int, _Process] = {}
    for line in incus.exec(container, ["python3", "-c", _PROCESS_SCRIPT]).splitlines():
        try:
            pid, parent, start, state, group, foreground, tty = line.split()
            tree[int(pid)] = _Process(
                int(parent), int(start), state, int(group), int(foreground), int(tty)
            )
        except ValueError:
            continue
    return tree


def _sessions(cfg: Config, container: str, tree: dict[int, _Process]) -> list[AgentSession]:
    records: dict[tuple[str, int, int], list[AgentSession]] = {}
    for adapter in wired_adapters(cfg):
        for session in adapter.read_sessions(adapter.session_home(cfg, container)):
            process = tree.get(session.pid)
            if process and process.start == session.proc_start:
                records.setdefault((session.agent, session.pid, session.proc_start), []).append(
                    session
                )
    sessions = []
    for group in records.values():
        latest = max(s.updated_at if s.updated_at is not None else -1 for s in group)
        newest = [s for s in group if (s.updated_at if s.updated_at is not None else -1) == latest]
        if len(newest) == 1 and newest[0].session_id:
            sessions.append(newest[0])
    return sessions


REPLACE_LIMIT = 120.0
"""Seconds that closing an agent and starting its replacement may take for a caller that
bounds its checks. Generous, because a cut there can leave no agent; finite, because that
caller serves others from the same thread."""


def for_replacement(incus: Incus) -> Incus:
    """The wrapper for everything from the kill on: `REPLACE_LIMIT` from now, in total."""
    return incus.with_exec_timeout(None).with_deadline(time.monotonic() + REPLACE_LIMIT)


class ContainerNotRunningError(Exception):
    """The selected container is not running."""


def live_sessions(cfg: Config, incus: Incus, container: str) -> list[AgentSession]:
    """Return recorded sessions whose process identity still matches the container."""
    if not _running(incus, container):
        raise ContainerNotRunningError("Container not running")
    return _sessions(cfg, container, _processes(incus, container))


def _pane_of(
    incus: Incus, container: str, tree: dict[int, _Process], session: AgentSession
) -> str | None:
    """The one tmux pane the session's process runs in, or None."""
    process = tree[session.pid]
    try:
        panes = incus.exec(container, runuser("tmux list-panes -a -F '#{pane_id} #{pane_pid}'"))
    except IncusError:
        return None
    ancestors = set()
    pid = session.pid
    while pid in tree and pid not in ancestors:
        ancestors.add(pid)
        pid = tree[pid].parent
    found = []
    for line in panes.splitlines():
        parts = line.split()
        if len(parts) == 2 and re.fullmatch(r"%[0-9]+", parts[0]) and parts[1].isdigit():
            pane_process = tree.get(int(parts[1]))
            if int(parts[1]) in ancestors and pane_process and pane_process.tty == process.tty:
                found.append(parts[0])
    if len(set(found)) != 1:
        return None
    return found[0]


def _resolve(
    cfg: Config,
    incus: Incus,
    container: str,
    session_id: str,
    *,
    expected_process: tuple[int, int] | None = None,
    resolve_dialog_pane: bool = False,
) -> tuple[Outcome, str | None]:
    try:
        if not _running(incus, container):
            return Outcome("container_not_running", "Container not running"), None
        tree = _processes(incus, container)
        matches = [s for s in _sessions(cfg, container, tree) if s.session_id == session_id]
        if len(matches) != 1 or (
            expected_process is not None
            and (matches[0].pid, matches[0].proc_start) != expected_process
        ):
            return Outcome("no_live_session", "No live session"), None
        session = matches[0]
        if session.agent != "claude":
            return Outcome("unsupported_agent", "Unsupported agent"), None
        dialog = Outcome(
            "waiting_at_dialog",
            "The agent is waiting at a dialog in the terminal; answer it there first.",
        )
        if session.waiting_for and not resolve_dialog_pane:
            return dialog, None
        process = tree[session.pid]
        if (
            process.state in {"T", "t", "Z", "X"}
            or process.tty <= 0
            or process.group != process.foreground
        ):
            return Outcome("no_pane", "Agent is not in the foreground"), None
        pane = _pane_of(incus, container, tree, session)
        if pane is None:
            return Outcome("no_pane", "No pane"), None
        waiting = model_waiting(session) if resolve_dialog_pane else bool(session.waiting_for)
        return (dialog if waiting else Outcome("available", "Chat available")), pane
    except IncusError as exc:
        return Outcome("delivery_error", f"Delivery failed: {exc}"), None


def model_waiting(session: AgentSession) -> bool:
    """Model input defers even if the agent gives no reason for waiting."""
    return session.state == "waiting" or bool(session.waiting_for)


def model_pane(
    cfg: Config, incus: Incus, container: str, session_id: str, process: tuple[int, int]
) -> tuple[Outcome, str | None]:
    """Identify the foreground pane even if a known dialog blocks delivery."""
    return _resolve(
        cfg, incus, container, session_id, expected_process=process, resolve_dialog_pane=True
    )


def availability(cfg: Config, incus: Incus, container: str, session_id: str) -> Outcome:
    """Return the current availability; send repeats every check before delivery."""
    return _resolve(cfg, incus, container, session_id)[0]


def sanitize_text(text: str) -> str:
    """Strip terminal control characters while preserving multiline input."""
    return "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) <= 159))


@contextmanager
def _pane_lock(container: str, pane: str, *, wait: float | None = None) -> Iterator[None]:
    """Hold the pane for one turn. ``wait`` seconds bound the wait; past them, BlockingIOError."""
    from jailbee.state_service.paths import ensure_runtime_dir

    # Fixed lock stripes bound storage without unlinking held or awaited inodes.
    digest = hashlib.sha256(f"{container}\0{pane}".encode()).hexdigest()[:2]
    directory = ensure_runtime_dir() / "agent-input-locks"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / f"{digest}.lock").open("a") as lock:
        if wait is None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
        yield


def send(
    cfg: Config,
    incus: Incus,
    container: str,
    session_id: str,
    text: str,
    *,
    before_submit: Callable[[], Outcome | None] | None = None,
    expected_process: tuple[int, int] | None = None,
    expected_pane: str | None = None,
    model_change: bool = False,
    prepare_seconds: float | None = None,
    buffer: str | None = None,
    alone: bool = False,
) -> Outcome:
    """Deliver a user turn, optionally requiring a final check under the pane lock.

    With ``before_submit`` a pane that is in use is refused at once, unless
    ``prepare_seconds`` allows waiting: it bounds everything before the paste,
    that wait included, but never cuts the paste short. ``buffer`` names the tmux
    buffer, for a caller that must find out after a crash what became of the input: see
    `_submit_at_once`. With ``alone`` nothing is typed unless the input box is empty, so
    that the text never joins a user's draft; this is checked last.
    """
    text = sanitize_text(text)
    if not text.strip():
        return Outcome("invalid_message", "Message must not be blank")
    lock_wait = 0.0 if before_submit is not None else None
    timeout = 15 if before_submit is not None else None
    deadline = 0.0
    resolver = incus
    if prepare_seconds is not None:
        deadline = time.monotonic() + prepare_seconds
        resolver = incus.with_deadline(deadline)
    outcome, pane = _resolve(
        cfg,
        resolver,
        container,
        session_id,
        expected_process=expected_process,
        resolve_dialog_pane=model_change,
    )
    for _ in range(4):
        if pane is None or outcome.code == "waiting_at_dialog":
            return outcome
        if expected_pane is not None and pane != expected_pane:
            return Outcome("no_pane", "The agent pane changed")
        try:
            if prepare_seconds is not None:
                lock_wait = max(deadline - time.monotonic(), 0.0)
            with _pane_lock(container, pane, wait=lock_wait):
                outcome, current = _resolve(
                    cfg,
                    resolver,
                    container,
                    session_id,
                    expected_process=expected_process,
                    resolve_dialog_pane=model_change,
                )
                if outcome.code == "waiting_at_dialog":
                    return outcome
                if current == pane:
                    if before_submit is not None and (refusal := before_submit()) is not None:
                        return refusal
                    if alone and (blocked := input_blocked(incus, container, pane)) is not None:
                        return blocked
                    if buffer is not None:
                        return _submit_at_once(
                            incus, container, pane, text, buffer=buffer, timeout=timeout
                        )
                    return _paste(incus, container, pane, text, timeout=timeout)
                if current is None:
                    return outcome
                pane = current
        except BlockingIOError:
            return Outcome("pane_busy", "Another turn is being submitted")
    return Outcome("delivery_error", "Agent pane changed during delivery")


INPUT_BLOCKED = "input_blocked"
"""Outcome code: the input box holds a draft, or it could not be told that it does not."""


def input_blocked(incus: Incus, container: str, pane: str) -> Outcome | None:
    """Why typing into the pane, or closing it, could touch a user's unsent input, if so."""
    # Only Claude Code sessions get this far: see `_resolve`.
    adapter = get_adapter("claude")
    cursor = "#{cursor_flag} #{cursor_x} #{cursor_y}"
    # `-u`: a tmux client without a UTF-8 locale may replace what is not ASCII.
    command = f"tmux -u display-message -p -t {pane} '{cursor}' \\; capture-pane -p -e -t {pane}"
    try:
        head, _, text = incus.exec(container, runuser(command), timeout=15).partition("\n")
    except IncusError as exc:
        return Outcome("delivery_error", f"The agent's screen could not be read: {exc}")
    shown = re.fullmatch(r"([01]) (\d+) (\d+)", head.strip())
    if shown is None:
        return Outcome(INPUT_BLOCKED, "the agent's screen could not be read")
    visible, x, y = map(int, shown.groups())
    blocker = adapter.input_blocker(Screen(text, x, y, bool(visible)))
    return None if blocker is None else Outcome(INPUT_BLOCKED, blocker)


_TMUX_REFUSED = 93
"""Stands for tmux's own exit 1, which `incus` also uses, e.g. for a lost connection."""

_ELSE_REFUSED = f"|| {{ s=$?; [ $s != 1 ] || s={_TMUX_REFUSED}; exit $s; }}"

_TYPED = "typed"
"""What replaces the text in a named buffer once it was submitted."""


def new_buffer() -> str:
    return "jailbee-" + uuid.uuid4().hex


def was_typed(incus: Incus, container: str, buffer: str) -> bool:
    """Whether an interrupted `send` with this buffer submitted its text.

    Without the buffer it did not get that far. Raises `IncusError` if tmux does not say.
    """
    names = "#{buffer_name} #{buffer_sample}"
    listed = incus.exec(container, runuser(f"tmux list-buffers -F '{names}'"))
    return f"{buffer} {_TYPED}" in listed.splitlines()


def drop_buffer(incus: Incus, container: str, buffer: str) -> None:
    """Remove the input buffer of a `send` that was given its name."""
    command = f"tmux delete-buffer -b {shlex.quote(buffer)} 2>/dev/null || true"
    incus.exec(container, runuser(command))


def _undelivered(exc: IncusError, *, typed: bool) -> Outcome:
    if not typed:
        return Outcome("delivery_error", f"Delivery failed: {exc}")
    return Outcome(
        "delivery_error",
        "Delivery was not confirmed. Check the agent's terminal before sending "
        f"the message again: {exc}",
        typed=True,
    )


def _submit_at_once(
    incus: Incus, container: str, pane: str, text: str, *, buffer: str, timeout: int | None
) -> Outcome:
    """Paste and press Enter in one tmux command, and leave a mark that it was done.

    A caller that dies has submitted the text or left the prompt as it was. The mark replaces
    the text in `buffer`, which the caller removes once it has recorded the outcome; only
    a text that was certainly not pasted is removed here.

    Copy mode, or any other mode of the pane, is left first: it lets the paste through but
    takes the Enter, and tmux would mark the text as submitted all the same.
    """
    bound: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
    command = (
        f"tmux copy-mode -q -t {pane} \\; paste-buffer -pr -b {buffer} -t {pane} "
        f"\\; send-keys -t {pane} Enter \\; set-buffer -b {buffer} {_TYPED} {_ELSE_REFUSED}"
    )
    submitting = False
    try:
        incus.exec_with_input(
            container, runuser(f"tmux load-buffer -b {buffer} -"), text, timeout=timeout
        )
        submitting = True
        # tmux skips the rest of its command if the pane or the paste is refused.
        incus.exec(container, runuser(command), **bound)
    except IncusError as exc:
        typed = submitting and exc.returncode != _TMUX_REFUSED
        if not typed:
            try:
                drop_buffer(incus, container, buffer)
            except IncusError:
                log.warning("Could not delete tmux input buffer", exc_info=True)
        return _undelivered(exc, typed=typed)
    return Outcome("delivered", "Delivered")


def _paste(incus: Incus, container: str, pane: str, text: str, *, timeout: int | None) -> Outcome:
    buffer = new_buffer()
    bound: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
    pasted = False
    try:
        incus.exec_with_input(
            container, runuser(f"tmux load-buffer -b {buffer} -"), text, timeout=timeout
        )
        try:
            try:
                incus.exec(
                    container,
                    runuser(f"tmux paste-buffer -pr -b {buffer} -t {pane} {_ELSE_REFUSED}"),
                    **bound,
                )
            except IncusError as exc:
                # Otherwise it may have been pasted: only the answer is missing.
                pasted = exc.returncode != _TMUX_REFUSED
                raise
            pasted = True
            incus.exec(container, runuser(f"tmux send-keys -t {pane} Enter"), **bound)
        finally:
            try:
                incus.exec(container, runuser(f"tmux delete-buffer -b {buffer}"), **bound)
            except IncusError:
                log.warning("Could not delete tmux input buffer", exc_info=True)
    except IncusError as exc:
        return _undelivered(exc, typed=pasted)
    return Outcome("delivered", "Delivered")


def _same_pane(
    cfg: Config,
    incus: Incus,
    container: str,
    tree: dict[int, _Process],
    session: AgentSession,
    pane: str,
) -> bool:
    same = [s for s in _sessions(cfg, container, tree) if s.session_id == session.session_id]
    return (
        len(same) == 1
        and (same[0].agent, same[0].pid, same[0].proc_start)
        == (session.agent, session.pid, session.proc_start)
        and _pane_of(incus, container, tree, same[0]) == pane
    )


@contextmanager
def hold_session(cfg: Config, incus: Incus, container: str, session_id: str) -> Iterator[str]:
    """Keep other turns out of a live session's pane, for a caller that will close it.

    Yields the pane.

    LookupError if the session has no pane of its own; BlockingIOError if a turn is
    being submitted right now.
    """
    tree = _processes(incus, container)
    matches = [s for s in _sessions(cfg, container, tree) if s.session_id == session_id]
    pane = _pane_of(incus, container, tree, matches[0]) if len(matches) == 1 else None
    if pane is None:
        raise LookupError("the agent's tmux pane could not be identified")
    with _pane_lock(container, pane, wait=0.0):
        if not _same_pane(cfg, incus, container, _processes(incus, container), matches[0], pane):
            raise LookupError("the agent's tmux pane changed")
        yield pane


def close_session(cfg: Config, incus: Incus, container: str, session_id: str) -> Outcome:
    """End a live session by killing its tmux window.

    Only the window goes: the agent's transcript and session records are files
    in the container's agent home and stay as they are.
    """
    try:
        if not _running(incus, container):
            return Outcome("container_not_running", "Container not running")
        tree = _processes(incus, container)
        matches = [s for s in _sessions(cfg, container, tree) if s.session_id == session_id]
        if len(matches) != 1:
            return Outcome("no_live_session", "No live session")
        pane = _pane_of(incus, container, tree, matches[0])
        if pane is None:
            return Outcome("no_pane", "No tmux window for the session")
        with _pane_lock(container, pane, wait=0.0):
            current = _processes(incus, container)
            if not _same_pane(cfg, incus, container, current, matches[0], pane):
                return Outcome("no_live_session", "Session changed before close; nothing closed")
            incus.exec(container, runuser(f"tmux kill-window -t {pane}"))
    except BlockingIOError:
        return Outcome("pane_busy", "Another turn is being submitted")
    except (IncusError, OSError) as exc:
        return Outcome("close_error", f"Could not close the session: {exc}")
    return Outcome("closed", f"Closed session {session_id}")


def restart_defaults(
    cfg: Config, incus: Incus, container: str, session_id: str
) -> tuple[str | None, str | None, str | None]:
    """Read live metadata and the recorded launcher for picker defaults only."""
    import inspect
    import time

    from jailbee import agent_snapshot
    from jailbee.accounts.adapters.base import get_adapter
    from jailbee.agent_resume import parse_snapshot, replay_argv

    sessions = [s for s in live_sessions(cfg, incus, container) if s.session_id == session_id]
    if len(sessions) != 1 or sessions[0].agent != "claude":
        return None, None, None
    session = sessions[0]
    script = (
        inspect.getsource(agent_snapshot)
        + """
home = Path(pwd.getpwuid(os.getuid()).pw_dir)
row = restart_entry(home, sys.argv[1], sys.argv[2], sys.argv[3])
print(json.dumps({"version": 1, "source": "capture", "sessions": [row] if row else []}))
"""
    )
    raw = incus.exec_capped(
        container,
        ["python3", "-c", script, str(session.pid), str(session.proc_start), session_id],
        max_bytes=65536,
        uid=cfg.container_user.uid,
        timeout=15,
    )
    entries = parse_snapshot(raw)
    argv = (
        replay_argv(entries[0].launcher)
        if len(entries) == 1 and entries[0].session_id == session_id
        else []
    )
    profile = session.profile if session.profile != "claude" else None
    launch_profile = None
    launch_model = None
    for i, arg in enumerate(argv[1:], 1):
        if arg in ("-P", "--profile", "--model") and i + 1 < len(argv):
            if arg == "--model":
                launch_model = argv[i + 1]
            else:
                launch_profile = argv[i + 1]
        elif arg.startswith("--profile="):
            launch_profile = arg.partition("=")[2]
        elif arg.startswith("-P") and len(arg) > 2:
            launch_profile = arg[2:]
        elif arg.startswith("--model="):
            launch_model = arg.partition("=")[2]
    profile = profile or launch_profile
    runner = (
        "claude-jb" if profile or (argv and argv[0].rsplit("/", 1)[-1] == "claude-jb") else "claude"
    )
    adapter = get_adapter(session.agent)
    paths = adapter.locate_activity(adapter.config_home(cfg), session)
    activity = adapter.read_activity(paths, now=time.time()) if paths else None

    def tier_name(model: str | None) -> str | None:
        if not model:
            return None
        base = model.removesuffix("[1m]")
        if base in ("fable", "opus", "sonnet", "haiku"):
            return base
        return next(
            (
                tier
                for tier in ("fable", "opus", "sonnet", "haiku")
                if base.startswith(f"claude-{tier}-") or base.endswith(f".{tier}")
            ),
            None,
        )

    return (
        runner,
        profile,
        tier_name(activity.model if activity else None) or tier_name(launch_model),
    )


@dataclass(frozen=True)
class RestartOutcome(Outcome):
    session_id: str | None = None


def restart_session(
    cfg: Config,
    incus: Incus,
    container: str,
    session_id: str,
    *,
    agent: str | None = None,
    profile: str | None = None,
    model: str | None = None,
    resume: bool | None = None,
    prompt: str | None = None,
    before_restart: Callable[[], Outcome | None] | None = None,
    expected_process: tuple[int, int] | None = None,
    new_session: str | None = None,
) -> RestartOutcome:
    """Replay a live launch in its pane, optionally changing runner or resuming.

    ``new_session`` is the id for a session that is not resumed, chosen by the caller.
    With ``before_restart`` a draft in the input box refuses too: nobody is there to be asked.
    """
    import inspect

    from jailbee import agent_snapshot, tmux
    from jailbee.agent_resume import parse_snapshot, replay_argv
    from jailbee.claude_plugin import with_settings
    from jailbee.lifecycle import container_repo_dir
    from jailbee.orchestration.labels import child_env, orchestrator_env

    try:
        if not _running(incus, container):
            return RestartOutcome("container_not_running", "Container not running")
        tree = _processes(incus, container)
        sessions = [s for s in _sessions(cfg, container, tree) if s.session_id == session_id]
        if len(sessions) != 1 or (
            expected_process is not None
            and (sessions[0].pid, sessions[0].proc_start) != expected_process
        ):
            return RestartOutcome("no_live_session", "Session is closed or no longer live")
        session = sessions[0]
        if session.agent != "claude":
            return RestartOutcome("unsupported_agent", "Restart is not supported for this agent")
        pane = _pane_of(incus, container, tree, session)
        if pane is None:
            return RestartOutcome("no_pane", "No tmux window for the session")
        script = (
            inspect.getsource(agent_snapshot)
            + """
home = Path(pwd.getpwuid(os.getuid()).pw_dir)
row = restart_entry(home, sys.argv[1], sys.argv[2], sys.argv[3])
print(json.dumps({"version": 1, "source": "capture", "sessions": [row] if row else []}))
"""
        )
        raw = incus.exec_capped(
            container,
            ["python3", "-c", script, str(session.pid), str(session.proc_start), session_id],
            max_bytes=65536,
            uid=cfg.container_user.uid,
            timeout=15,
        )
        entries = parse_snapshot(raw)
        if len(entries) != 1 or entries[0].session_id != session_id:
            return RestartOutcome(
                "unknown_launcher", "Cannot safely recover this session's launcher"
            )
        entry = entries[0]
        argv = replay_argv(entry.launcher)
        # An explicitly selected runner with no tier uses that runner's default.
        replace_model = agent is not None or model is not None
        choosing = replace_model or profile is not None
        if choosing:
            if agent is None:
                agent = (
                    "claude-jb"
                    if profile or (session.profile and session.profile != "claude")
                    else argv[0].rsplit("/", 1)[-1]
                )
            if agent == "claude-jb" and profile is None:
                profile = session.profile if session.profile != "claude" else None
                if not profile:
                    for i, arg in enumerate(argv[1:], 1):
                        if arg in ("-P", "--profile") and i + 1 < len(argv):
                            profile = argv[i + 1]
                            break
                        if arg.startswith("--profile="):
                            profile = arg.split("=", 1)[1]
                            break
                        if arg.startswith("-P") and len(arg) > 2:
                            profile = arg[2:]
                            break
            if agent not in ("claude", "claude-jb") or (agent == "claude-jb" and not profile):
                return RestartOutcome(
                    "unavailable_agent", "Selected agent or profile is unavailable"
                )
            cleaned = []
            skip = False
            for arg in argv[1:]:
                if skip:
                    skip = False
                    continue
                if arg in ("-P", "--profile") or (arg == "--model" and replace_model):
                    skip = True
                    continue
                if arg.startswith(("--profile=", "-P")) or (
                    arg.startswith("--model=") and replace_model
                ):
                    continue
                cleaned.append(arg)
            argv = [agent] + (["-P", profile] if agent == "claude-jb" and profile else []) + cleaned
            if model:
                argv += ["--model", model]
        # claude-jb may have resolved a default profile before execing Claude.
        # Pin that recorded profile, never today's container default.
        if not choosing and session.profile and session.profile != "claude":
            argv[0] = "claude-jb"
            if not any(
                a in {"-P", "--profile"} or a.startswith(("--profile=", "-P")) for a in argv[1:]
            ):
                argv[1:1] = ["-P", session.profile]
        elif argv[0].rsplit("/", 1)[-1] == "claude-jb" and not any(
            a in {"-P", "--profile"} or a.startswith(("--profile=", "-P")) for a in argv[1:]
        ):
            return RestartOutcome(
                "unknown_launcher", "Cannot safely recover this session's runner profile"
            )
        import time

        from jailbee.accounts.adapters.base import get_adapter

        adapter = get_adapter(session.agent)
        paths = adapter.locate_activity(adapter.config_home(cfg), session)
        repo_dir = container_repo_dir(cfg, incus, container)
        if resume and paths is not None:
            if (error := adapter.resume_directory_error(paths, repo_dir)) is not None:
                return RestartOutcome("unavailable_agent", error)
        activity = adapter.read_activity(paths, now=time.time()) if paths else None
        model = activity.model if activity else None
        proxy = argv[0].rsplit("/", 1)[-1] == "claude-jb"
        # Proxy response model IDs may be provider IDs, not usable proxy routes.
        if proxy and model and not model.startswith(("jb.", "jb-")):
            model = None
        if model and not choosing:
            for i, arg in enumerate(argv):
                if arg == "--model" and i + 1 < len(argv):
                    value_index, prefix, launch_model = i + 1, "", argv[i + 1]
                elif arg.startswith("--model="):
                    value_index, prefix, launch_model = i, "--model=", arg[len("--model=") :]
                else:
                    continue
                base = launch_model.removesuffix("[1m]")
                # Explicit IDs need no inferred alias baseline. A model can be
                # switched before the transcript's first response is written.
                if base in {"opus", "sonnet", "haiku"}:
                    equivalent = bool(
                        activity
                        and activity.first_model == model
                        and model.startswith(f"claude-{base}-")
                    )
                else:
                    equivalent = base == model
                if not equivalent:
                    suffix = (
                        "[1m]"
                        if launch_model.endswith("[1m]") and not model.endswith("[1m]")
                        else ""
                    )
                    argv[value_index] = f"{prefix}{model}{suffix}"
                break
            else:
                argv += ["--model", model]
        new_id = session_id if resume else new_session or str(uuid.uuid4())
        if resume:
            resume_args = adapter.resume_args(session_id)
            if not resume_args:
                return RestartOutcome("unsupported_agent", "Session cannot be resumed")
            argv += shlex.split(resume_args)
        else:
            argv += ["--session-id", new_id]
        if prompt is not None:
            argv += ["--", prompt]
        run = shlex.join(argv)
        if cfg.claude.enabled:
            run = with_settings(run)
        spec = cfg.agents.get(session.agent)
        env = {
            **cfg.autostart.env,
            **(dict(spec.env) if spec else {}),
            **child_env(cfg, incus, container),
            **orchestrator_env(cfg, incus, container),
        }
        with _pane_lock(container, pane, wait=0.0):
            # State and timestamps can change while a busy agent keeps the same identity.
            current = _processes(incus, container)
            if not _same_pane(cfg, incus, container, current, session, pane):
                return RestartOutcome(
                    "no_live_session", "Session changed before restart; nothing closed"
                )
            if before_restart is not None:
                if (blocked := input_blocked(incus, container, pane)) is not None:
                    return RestartOutcome(blocked.code, blocked.message)
            if before_restart is not None and (refusal := before_restart()) is not None:
                return RestartOutcome(refusal.code, refusal.message)
            if before_restart is not None:
                # The limit of that caller's checks is too short for the replacement itself.
                incus = for_replacement(incus)
            tmux.respawn_pane(incus, container, pane, run, {**env, "REPO_DIR": repo_dir}, repo_dir)
        return RestartOutcome("restarted", f"Restarted session {session_id}", new_id)
    except BlockingIOError:
        return RestartOutcome("pane_busy", "Another turn is being submitted")
    except (IncusError, OSError, ValueError) as exc:
        return RestartOutcome("restart_error", f"Could not restart the session: {exc}")
