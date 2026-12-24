"""Probe a prompted agent, independently of its shell wrapper's survival."""

from __future__ import annotations

import inspect
import json
import shlex
import signal
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from jailbee import inbox_waiters
from jailbee.incus import IncusError
from jailbee.initial_prompt import AGENT_EXIT_PATH, AGENT_PID_PATH

if TYPE_CHECKING:
    from jailbee.accounts.adapters.base import AccountAdapter
    from jailbee.accounts.models import AgentActivity, AgentApiError, AgentSession, CommandShell
    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.orchestration.actions import Node, Outcome
    from jailbee.orchestration.watch import WatchEntry


def advance(
    entry: WatchEntry,
    child: Node | None,
    status: AgentStatus | None,
    *,
    now: datetime,
    has_jailbee: bool,
) -> tuple[WatchEntry | None, Outcome | None]:
    """Pure durable state transition after boot work has finished."""
    from jailbee.orchestration import labels
    from jailbee.orchestration.actions import done, failed

    if child is not None and child.config.get(labels.STATE) == labels.STATE_DONE:
        if entry.confirmed:
            return None, None  # Readiness was already reported; nothing left to say.
        # A fast child can finish before readiness is confirmed; the spawn or
        # restart ref still needs its final status.
        return None, done(f"child `{child.short}` is ready; it already reported done")
    if child is None or not child.running:
        return None, failed("[jailbee] child stopped or disappeared without accepted done")
    if status is None:
        return entry, None  # Transport failure is not evidence of agent death.
    if entry.ready_since is None:
        entry = replace(entry, ready_since=now.isoformat())
    if status.alive:
        if entry.confirmed:
            return entry, None
        if entry.live_since is None:
            return replace(entry, live_since=now.isoformat()), None
        if (now - datetime.fromisoformat(entry.live_since)).total_seconds() >= 2:
            if not has_jailbee:
                from jailbee.orchestration.outbox import MISSING_JAILBEE_MESSAGE

                return None, failed(MISSING_JAILBEE_MESSAGE)
            return replace(entry, confirmed=True), done(
                f"child `{child.short}` is ready; agent is alive"
            )
        return entry, None
    assert entry.ready_since is not None
    expired = (now - datetime.fromisoformat(entry.ready_since)).total_seconds() >= 120
    if entry.confirmed or status.rc is not None or entry.live_since is not None or expired:
        return None, failed(describe(status))
    return entry, None


@dataclass(frozen=True)
class AgentStatus:
    alive: bool
    agent: str = "agent"
    rc: int | None = None
    recorded: bool = False
    pid: int | None = None
    proc_start: int | None = None
    waiters_only: bool | None = None
    processes_clear: bool | None = None
    process_snapshot: str | None = None
    # The non-waiter process that kept the snapshot from being taken, if any.
    process_blocker: str | None = None
    # The agent's command shells besides the inbox waiters; None when it has
    # another child process too (named here), or the processes are unknown.
    commands: tuple[CommandShell, ...] | None = None
    foreign_process: str | None = None


def _matched_session(
    cfg: Config, name: str, status: AgentStatus
) -> tuple[AccountAdapter, AgentSession] | None:
    from jailbee.accounts.adapters import base
    from jailbee.agent_status import _one_per_process

    if not status.alive or status.pid is None or status.proc_start is None:
        return None
    adapter = base.get_adapter(status.agent)
    sessions = _one_per_process(adapter.read_sessions(adapter.session_home(cfg, name)))
    session = next(
        (s for s in sessions if (s.pid, s.proc_start) == (status.pid, status.proc_start)), None
    )
    return (adapter, session) if session is not None else None


def _session_activity(
    cfg: Config, name: str, status: AgentStatus, *, now: datetime
) -> tuple[AgentSession, AgentActivity | None] | None:
    """The prompted process's session and what its transcript says; None if unmatched.

    Adapter formats are undocumented: callers catch what this raises.
    """
    matched = _matched_session(cfg, name, status)
    if matched is None:
        return None
    adapter, session = matched
    paths = adapter.locate_activity(adapter.config_home(cfg), session)
    activity = adapter.read_activity(paths, now=now.timestamp()) if paths is not None else None
    return session, activity


def current_model(cfg: Config, name: str, status: AgentStatus, *, now: datetime) -> str | None:
    """The model this process last used, best effort."""
    try:
        read = _session_activity(cfg, name, status, now=now)
    except Exception:
        return None
    return read[1].model if read is not None and read[1] is not None else None


class Unknown(Enum):
    """Evidence that could not be read, as distinct from evidence of nothing."""

    UNKNOWN = "unknown"


UNKNOWN = Unknown.UNKNOWN


def current_session(cfg: Config, name: str, status: AgentStatus) -> str | None:
    """Find a safe session ID for the prompted process, best effort."""
    from jailbee.orchestration.labels import valid_session_id

    try:
        matched = _matched_session(cfg, name, status)
        sid = matched[1].session_id if matched is not None else None
        return sid if valid_session_id(sid) else None
    except Exception:
        return None


def idle_signal(
    cfg: Config,
    name: str,
    status: AgentStatus,
    *,
    now: datetime,
    background_clear: bool = False,
) -> str | None:
    """Adapter evidence for this prompted process only; unknown is never idle.

    `background_clear` also requires a waiting session to prove no background
    work runs, for callers that kill the session rather than report it.

    Do not infer idleness from an unchanged pane: long-running tool calls can
    be silent. The adapter owns all agent-specific session/transcript formats.
    """
    try:
        matched = _matched_session(cfg, name, status)
        if matched is None:
            return None
        adapter, session = matched
        if session.state not in ("waiting", "idle"):
            return None
        paths = adapter.locate_activity(adapter.config_home(cfg), session)
        activity = adapter.read_activity(paths, now=now.timestamp()) if paths is not None else None
        # Waiting means input is required, even if background work exists.
        # Idle without readable activity cannot rule out a running subagent.
        needs_clear = background_clear or session.state == "idle"
        if needs_clear and (activity is None or activity.background_clear is not True):
            return None
        return json.dumps(
            [
                session.session_id,
                session.state,
                str(session.since),
                activity.modified if activity else None,
                str(activity.last_event_at) if activity else None,
            ]
        )
    except Exception:
        # Adapter formats are undocumented; a broken reader must not stall supervision.
        return None


@dataclass(frozen=True)
class RestartIdleEvidence:
    status: AgentStatus
    session: AgentSession
    activity: AgentActivity


def restart_idle_evidence(
    cfg: Config, name: str, status: AgentStatus | None, *, now: datetime
) -> RestartIdleEvidence | str:
    """Fail closed unless this exact agent is idle with no background work."""
    if status is None or not status.alive:
        return "unknown agent state"
    if not status.process_snapshot:
        return (
            f"busy: {status.process_blocker}" if status.process_blocker else "process state unknown"
        )
    try:
        matched = _matched_session(cfg, name, status)
        if matched is None:
            return "unreadable session state"
        adapter, session = matched
        if session.state not in ("idle", "shell"):
            return f"session state is {session.state}"
        paths = adapter.locate_activity(adapter.config_home(cfg), session)
        activity = adapter.read_activity(paths, now=now.timestamp()) if paths is not None else None
        if activity is None or activity.background_clear is not True:
            return "subagents running or background activity unknown"
        if session.state == "idle" and status.processes_clear is True:
            return RestartIdleEvidence(status, session, activity)
        if session.state == "shell" and status.waiters_only is True:
            return RestartIdleEvidence(status, session, activity)
        return "background commands running or process state unknown"
    except Exception:
        return "unreadable session or activity state"


def compact_idle_evidence(
    cfg: Config, name: str, status: AgentStatus | None, *, now: datetime
) -> RestartIdleEvidence | str:
    """Fail closed unless this exact agent's main prompt can take a compaction.

    Nothing is killed, so ordinary background commands and subagents may go on
    running where the adapter has evidence that they survive. Everywhere else this is the
    restart check. The session's state never suffices: it can look idle just
    before queued input starts a turn.
    """
    if status is None or not status.alive:
        return "unknown agent state"
    try:
        matched = _matched_session(cfg, name, status)
        if matched is None:
            return "unreadable session state"
        adapter, session = matched
        prompt = adapter.compact_prompt(cfg, session, shells=status.commands)
        if prompt is None:
            return restart_idle_evidence(cfg, name, status, now=now)
        if session.state == "waiting":
            return "session state is waiting"
        if prompt.blocker is not None:
            return prompt.blocker
        if prompt.busy and session.state != "busy":
            # The count of running subagents stands until the next turn ends.
            return "a background subagent has finished and is about to report back"
        if not prompt.busy and session.state not in ("idle", "shell"):
            return f"session state is {session.state}"
        if status.foreign_process is not None:
            return f"busy: {status.foreign_process}"
        if status.commands is None:
            return "process state unknown"
        paths = adapter.locate_activity(adapter.config_home(cfg), session)
        activity = adapter.read_activity(paths, now=now.timestamp()) if paths is not None else None
        if activity is None:
            return "unreadable session or activity state"
        return RestartIdleEvidence(status, session, activity)
    except Exception:
        return "unreadable session or activity state"


def agent_snapshot(
    cfg: Config, name: str, status: AgentStatus, *, now: datetime
) -> dict[str, object]:
    """Structured agent evidence for status display, whatever the session state.

    Unlike `idle_signal` this also covers busy sessions. Times are epoch
    seconds; unknown fields are None. Any adapter failure leaves only `alive`.
    An open API error makes `state` `error:<kind>`; `session_state` keeps the
    session's own state and `error` holds the kind, time, detail and reset.
    """
    from jailbee.agent_status import error_state
    from jailbee.orchestration.child_status import clean_text

    # No pid ever recorded and no exit status: the agent is not launched yet
    # (create or restart still running), which is not the same as dead.
    starting = not status.alive and not status.recorded and status.rc is None
    snap: dict[str, object] = {
        "alive": None if starting else status.alive,
        "state": "starting" if starting else None,
        "session_state": None,
        "since": None,
        "last_event_at": None,
        "last_tool": None,
        "error": None,
    }
    try:
        read = _session_activity(cfg, name, status, now=now)
        if read is None:
            return snap
        session, activity = read
        result = dict(snap)
        result["state"] = session.state
        result["session_state"] = session.state
        result["since"] = session.since.timestamp() if session.since else None
        if activity is not None:
            if activity.last_event_at is not None:
                result["last_event_at"] = activity.last_event_at.timestamp()
            if activity.last_tool is not None:
                result["last_tool"] = clean_text(activity.last_tool, 160)
            error = activity.api_error
            if error is not None:
                # The session may say idle or busy; the turn itself has failed.
                result["state"] = error_state(error.kind)
                result["error"] = {
                    "kind": error.kind,
                    "at": error.at.timestamp() if error.at else None,
                    "detail": clean_text(error.detail, 160),
                    "resets_at": error.resets_at.timestamp() if error.resets_at else None,
                }
        return result
    except Exception:
        return snap


def advance_idle(
    entry: WatchEntry, token: str | None, *, now: datetime, after: int
) -> tuple[WatchEntry, str | None]:
    """One durable idle episode, with at most one notification per interval."""
    if token is None or entry.last_message_kind == "blocked" or entry.api_error_key is not None:
        return replace(entry, idle_since=None, idle_reported_at=None, idle_token=None), None
    if entry.idle_token != token or entry.idle_since is None:
        return replace(
            entry, idle_since=now.isoformat(), idle_reported_at=None, idle_token=token
        ), None
    since = datetime.fromisoformat(entry.idle_since)
    due = datetime.fromisoformat(entry.idle_reported_at) if entry.idle_reported_at else since
    if (now - due).total_seconds() < after:
        return entry, None
    minutes = int((now - since).total_seconds() // 60)
    last = (
        f"{entry.last_message_kind} {entry.last_message_line or ''}"
        if entry.last_message_kind
        else "none"
    )
    body = (
        f"[jailbee] child `{entry.child_full}` has been waiting for input for {minutes}m; "
        f"last message: {last}"
    )
    return replace(entry, idle_reported_at=now.isoformat()), body


def advance_api_error(
    entry: WatchEntry, error: AgentApiError | Unknown | None
) -> tuple[WatchEntry, str | None]:
    """One `blocked` report per API-error episode; progress (None) closes the episode.

    A new error key while the episode is open updates the key silently.

    `UNKNOWN` (an unreadable transcript) leaves the episode as it is.

    `error` must come from this tick's read: a stale error is never reported.
    The episode key lives on the durable entry, so a broker restart does not
    report it again.
    """
    if error is UNKNOWN:
        return entry, None
    if error is None:
        return (replace(entry, api_error_key=None) if entry.api_error_key else entry), None
    if entry.api_error_key == error.key:
        return entry, None
    if entry.api_error_key is not None:
        # The episode is still open (no recovery seen): another error record
        # is the same stoppage, so only the stored key moves.
        return replace(entry, api_error_key=error.key), None
    body = f"[jailbee] child `{entry.child_full}` agent stopped on an API error ({error.kind})"
    if error.detail:
        body += f": {error.detail}"
    resets = error.resets_text()
    if resets is not None:
        body += f"; resets at {resets}"
    return replace(entry, api_error_key=error.key), body


def api_error(
    cfg: Config, name: str, status: AgentStatus, *, now: datetime
) -> AgentApiError | Unknown | None:
    """The API error this prompted agent's latest turn ended in, read now.

    None means the transcript was read and shows no open error; `UNKNOWN`
    that it could not be read, which must not close an episode.
    """
    try:
        read = _session_activity(cfg, name, status, now=now)
    except Exception:
        return UNKNOWN
    if read is None or read[1] is None:
        return UNKNOWN
    return read[1].api_error


# Read /proc identity as well as kill(0): a reused PID or a zombie is not our agent.
# The waiter classification is `jailbee.inbox_waiters`, sent ahead of this body
# as plain source: the dashboards use the same functions on the host.
_PROBE_BODY = r"""
import json, os, pathlib, pwd, sys
runtime, exit_path = map(pathlib.Path, sys.argv[1:3])

def home():
    # Trust only Claude-generated snapshots, using the exec uid's home.
    return pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)

SHELLS = ('bash', 'sh', 'dash', 'zsh', 'fish')

def process_tree():
    procs = {}
    for path in pathlib.Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            raw = (path / 'stat').read_text()
        except FileNotFoundError:
            continue
        tail = raw.rsplit(')', 1)[1].split()
        if tail[0] not in ('Z', 'X'):
            procs[int(path.name)] = (int(tail[1]), tail[19], raw.split('(', 1)[1].rsplit(')', 1)[0])
    children = {}
    for child, (parent, _, _) in procs.items():
        children.setdefault(parent, set()).add(child)
    return procs, children

def busy(procs, child, what='non-waiter process'):
    # Name what keeps the agent busy; the host formats it for the restart refusal.
    return None, [what, procs[child][2], child]

def opaque_claude_wrapper(argv):
    # The command is not in argv. Never read the process environment.
    return (len(argv) == 3 and pathlib.Path(argv[0]).name == 'bash' and argv[1] == '-c'
            and '${__CLAUDE_CC_COMMAND_TEXT?}' in argv[2])

# (waiters only, no children, snapshot, busy process); no snapshot fails closed.
def background(pid, start):
    procs, children = process_tree()
    if pid not in procs or procs[pid][1] != start:
        return None, None, None, None
    roots = children.get(pid, set())
    leaves = []
    commands = {}
    for child in sorted(roots):
        descendants = children.get(child, [])
        if descendants:
            if procs[child][2] not in SHELLS:
                return False, False, *busy(procs, child)
            raw = pathlib.Path('/proc', str(child), 'cmdline').read_bytes()
            argv = raw.rstrip(b'\0').decode('utf-8').split('\0')
            if not waiter_shell(argv, home()):
                reason = ('opaque Claude command wrapper' if opaque_claude_wrapper(argv)
                          else 'unrecognised shell wrapper')
                return False, False, *busy(procs, child, reason)
            commands[child] = raw
            leaves.extend(descendants)
        else:
            leaves.append(child)
    for child in leaves:
        if children.get(child):
            return False, False, *busy(procs, child)
        raw = pathlib.Path('/proc', str(child), 'cmdline').read_bytes()
        argv = raw.rstrip(b'\0').decode('utf-8').split('\0')
        if not waiter(argv):
            if opaque_claude_wrapper(argv):
                return False, False, *busy(procs, child, 'opaque Claude command wrapper')
            return False, False, *busy(procs, child)
        commands[child] = raw
    # Revalidate child sets too: stable identities alone miss a new fork.
    current, current_children = process_tree()
    for child in {pid, *roots, *leaves}:
        if (current.get(child) != procs.get(child)
                or current_children.get(child, set()) != children.get(child, set())):
            return None, None, None, None
    for child, raw in commands.items():
        if pathlib.Path('/proc', str(child), 'cmdline').read_bytes() != raw:
            return None, None, None, None
    snapshot = json.dumps([(child, procs[child], sorted(children.get(child, set())),
                            commands[child].hex() if child in commands else None)
                           for child in sorted({pid, *roots, *leaves})])
    return bool(leaves), not roots, snapshot, None

def argv_of(child):
    raw = pathlib.Path('/proc', str(child), 'cmdline').read_bytes()
    return raw.rstrip(b'\0').decode('utf-8').split('\0')

def task_of(child):
    # Claude writes a Bash command's output to a file named by the task id that the
    # transcript records. A Monitor's output goes to a socket.
    path = pathlib.Path(os.readlink(f'/proc/{child}/fd/1'))
    task = path.name.removesuffix('.output')
    named = path.parent.name == 'tasks' and path.suffix == '.output'
    return task if named and task.isascii() and task.isalnum() and len(task) <= 64 else None

# (command shells besides the inbox waiters, a child that is neither).
def command_shells(pid, start):
    procs, children = process_tree()
    if pid not in procs or procs[pid][1] != start:
        return None, None
    shells = []
    for child in sorted(children.get(pid, set())):
        argv = argv_of(child)
        if statusline(argv):
            continue
        below = children.get(child, set())
        shell = procs[child][2] in SHELLS
        waits = all(waiter(argv_of(leaf)) and not children.get(leaf) for leaf in below)
        if shell and waiter_shell(argv, home()) and waits:
            continue
        if waiter(argv) and not below:
            continue
        if not shell or not (task_wrapper(argv, home()) or opaque_claude_wrapper(argv)):
            return None, busy(procs, child, 'unrecognised process')[1]
        shells.append([task_of(child), bool(below) and waits])
    return shells, None

def add_command_shells(result, pid, start):
    try:
        result['commands'], result['foreign_process'] = command_shells(pid, start)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass

result = dict(alive=False, agent='agent', rc=None, recorded=False)
if sys.argv[3:4] == ['--live-session']:
    # Orchestrator panes don't write the prompted child's runtime or exit files.
    agent, pid, start = sys.argv[4:7]
    try:
        pid = int(pid)
        waits, clear, snapshot, blocker = background(pid, start)
        if snapshot is not None or blocker is not None:
            result.update(alive=True, agent=agent, pid=pid, proc_start=int(start),
                          waiters_only=waits, processes_clear=clear, process_snapshot=snapshot,
                          process_blocker=blocker)
            add_command_shells(result, pid, start)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    print(json.dumps(result))
    sys.exit()
try:
    data = json.loads(runtime.read_text())
    result['agent'] = data['agent']
    pid = int(data['pid'])
    result['recorded'] = pid > 1
    stat = pathlib.Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
    boot = pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    result['alive'] = (pid > 1 and stat[0] not in ('Z', 'X')
                       and stat[19] == data['start'] and boot == data['boot'])
    if result['alive']:
        result['pid'] = pid
        result['proc_start'] = int(stat[19])
        if sys.argv[3:] == ['--background']:
            try:
                (result['waiters_only'], result['processes_clear'],
                 result['process_snapshot'], result['process_blocker']) = background(
                    pid, data['start'])
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                pass
            add_command_shells(result, pid, data['start'])
except (OSError, ValueError, KeyError, TypeError, IndexError):
    pass
try:
    result['rc'] = int(exit_path.read_text())
    result['alive'] = False
except (OSError, ValueError):
    pass
print(json.dumps(result))
"""
_PROBE = inspect.getsource(inbox_waiters) + _PROBE_BODY


def probe(incus: Incus, name: str, *, uid: int, background: bool = False) -> AgentStatus | None:
    """Return None for a transport/protocol error, not a false death report."""
    return _probe(incus, name, ["--background"] if background else [], uid=uid)


def probe_live_session(
    cfg: Config, incus: Incus, name: str, session_id: str | None
) -> AgentStatus | None:
    """Gather the restart guard's process evidence for a session, not a child wrapper."""
    from jailbee.agent_input import ContainerNotRunningError, live_sessions

    if session_id is None:
        return None
    try:
        matches = live_sessions(cfg, incus, name)
    except (IncusError, ContainerNotRunningError):
        return None
    if len(matches) != 1 or matches[0].session_id != session_id:
        return None
    session = matches[0]
    return _probe(
        incus,
        name,
        ["--live-session", session.agent, str(session.pid), str(session.proc_start)],
        uid=cfg.container_user.uid,
    )


def _probe(incus: Incus, name: str, args: list[str], *, uid: int) -> AgentStatus | None:
    try:
        raw = incus.exec(
            name,
            ["python3", "-c", _PROBE, AGENT_PID_PATH, AGENT_EXIT_PATH, *args],
            uid=uid,
            timeout=15,
        )
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("alive"), bool):
            return None
        agent = data.get("agent", "agent")
        rc = data.get("rc")
        if not isinstance(agent, str) or (
            rc is not None and (type(rc) is not int or not 0 <= rc <= 255)
        ):
            return None
        recorded = data.get("recorded", False)
        if not isinstance(recorded, bool):
            return None
        pid, start = data.get("pid"), data.get("proc_start")
        if any(
            value is not None and (type(value) is not int or value < 0) for value in (pid, start)
        ):
            return None
        waiters_only, processes_clear = data.get("waiters_only"), data.get("processes_clear")
        if any(
            value is not None and type(value) is not bool
            for value in (waiters_only, processes_clear)
        ):
            return None
        snapshot = data.get("process_snapshot")
        if snapshot is not None and not isinstance(snapshot, str):
            return None
        blocker, foreign = data.get("process_blocker"), data.get("foreign_process")
        if blocker is not None:
            blocker = _blocker(blocker)
            if blocker is None:
                return None
        if foreign is not None:
            foreign = _blocker(foreign)
            if foreign is None:
                return None
        commands = data.get("commands")
        if commands is not None:
            commands = _command_shells(commands)
            if commands is None:
                return None
        return AgentStatus(
            data["alive"],
            agent,
            rc,
            recorded,
            pid,
            start,
            waiters_only,
            processes_clear,
            snapshot,
            blocker,
            commands,
            foreign,
        )
    except (IncusError, ValueError, TypeError):
        return None


def _command_shells(raw: object) -> tuple[CommandShell, ...] | None:
    """The probe's ``[task id, waiter]`` entries; None if any is malformed."""
    from jailbee.accounts.models import CommandShell

    shells = []
    for entry in raw if isinstance(raw, list) else (None,):
        if not isinstance(entry, list) or len(entry) != 2:
            return None
        task, waits = entry
        if not (task is None or isinstance(task, str)) or not isinstance(waits, bool):
            return None
        shells.append(CommandShell(task, waits))
    return tuple(shells)


_BLOCKERS = (
    "non-waiter process",
    "unrecognised shell wrapper",
    "opaque Claude command wrapper",
    "unrecognised process",
)


def _blocker(raw: object) -> str | None:
    """Format the probe's ``[kind, comm, pid]``; None if it is malformed."""
    if not isinstance(raw, list) or len(raw) != 3:
        return None
    kind, comm, pid = raw
    if kind not in _BLOCKERS or not isinstance(comm, str) or type(pid) is not int or pid < 0:
        return None
    return f"{kind} `{_printable(comm)}` (pid {pid})"


def _printable(text: str) -> str:
    """A process name is untrusted: one short printable line that cannot close a code span."""
    return "".join(c if c.isprintable() and c != "`" else "?" for c in text)[:64]


def process_identity_alive(
    incus: Incus, name: str, pid: int, start: int, *, uid: int
) -> bool | None:
    script = """import json, pathlib, sys
p = pathlib.Path('/proc', sys.argv[1], 'stat')
try:
    s = p.read_text().rsplit(')', 1)[1].split()
    print(json.dumps(s[0] not in ('Z', 'X') and int(s[19]) == int(sys.argv[2])))
except FileNotFoundError:
    print('false')
except Exception:
    print('null')
"""
    try:
        value = json.loads(
            incus.exec(name, ["python3", "-c", script, str(pid), str(start)], uid=uid, timeout=15)
        )
        return value if isinstance(value, bool) else None
    except (IncusError, ValueError, TypeError):
        return None


def describe(status: AgentStatus) -> str:
    """Include the shell status and the conventional signal interpretation."""
    reason = "exit status unknown (process disappeared or never started)"
    if status.rc is not None:
        reason = f"exited with status {status.rc}"
        if status.rc > 128:
            number = status.rc - 128
            try:
                sig = signal.Signals(number).name
            except ValueError:
                sig = f"signal {number}"
            reason += f" ({sig})"
    return f"[jailbee] the agent `{status.agent}` {reason} without accepted done"


def output_tail(incus: Incus, name: str, agent: str, *, uid: int) -> str:
    """Best effort: interactive output stays in tmux, never piped through tee."""
    from jailbee.tmux import SESSION_NAME, window_for

    target = shlex.quote(f"{SESSION_NAME}:={window_for(agent)}")
    try:
        return incus.exec(
            name,
            ["bash", "-lc", f"tmux capture-pane -p -S -30 -t {target}"],
            uid=uid,
            timeout=15,
        )[-4096:].strip()
    except IncusError:
        return ""
