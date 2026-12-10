"""Run one dashboard action: policy check, child with a prompt channel, audit.

Frontend-agnostic: the terminal dashboard and the web dashboard both call
:func:`run_action`. It checks the action against the transport's remote policy
*before* anything is started, runs JailBee's own CLI as a child with a prompt
channel (`jailbee.prompt_channel`), relays the child's questions to a UI
callback, streams its output to a sink and returns the exit status. Remote
transports are audited (one JSONL record per action, never its arguments).

Attach-style actions (shell, tmux, GUI apps) need the client's own terminal or
display and are not run through here; see :func:`is_attach_style`.
"""

from __future__ import annotations

import codecs
import json
import logging
import os
import secrets
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Protocol

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard import actions as dact
from jailbee.dashboard.commands import Transport, check_dashboard_command, requests_help
from jailbee.dashboard.member_progress import MARKER_ENV, MemberEvent, MemberStream
from jailbee.dashboard.menus import APPS_RUN_PREFIX, ATTACH_VERBS
from jailbee.prompt_channel import PROMPT_FD_ENV, Prompt, UiEnd
from jailbee.remote_ssh import router
from jailbee.remote_ssh.router import RouteError

log = logging.getLogger(__name__)


# A prompt handler returns the wire value (see `prompt_channel`: bool for
# confirm, option id for choose_one, list of ids for choose_many, str for
# text/secret) or None to cancel the question.
PromptHandler = Callable[[Prompt], Any]
OutputSink = Callable[[str], None]
AuditSink = Callable[[dict[str, Any]], None]


class ChildProcess(Protocol):
    """What the runner needs from a started command."""

    stdout: IO[bytes] | None  # merged stdout+stderr; None = no output

    def wait(self) -> int: ...

    def kill(self) -> None: ...


class ActionCancellation:
    """Thread-safe force-stop handle for a running action."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._child: ChildProcess | None = None
        self._socket: socket.socket | None = None

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def attach(self, child: ChildProcess, sock: socket.socket) -> None:
        with self._lock:
            self._child, self._socket = child, sock
            if self._cancelled:
                self._stop()

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._stop()

    def detach(self) -> None:
        with self._lock:
            self._child, self._socket = None, None

    def _stop(self) -> None:
        if self._child is not None:
            try:
                self._child.kill()
            except (OSError, ProcessLookupError):
                pass
        if self._socket is not None:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


# spawn(argv, cwd=, env=, prompt_sock=) -> child. The spawner owns `prompt_sock`
# (the child's end of the channel) from the call on and must close this
# process's copy once the child has its own.
Spawner = Callable[..., ChildProcess]


@dataclass(frozen=True)
class RunResult:
    """How an action ended. ``refused`` set means no child was started."""

    status: int | None = None
    refused: str | None = None
    error: str | None = None
    cancelled: bool = False  # the UI cancelled a prompt, not the answer "no"
    declined: bool = False  # a confirmation was answered "no"

    @property
    def ok(self) -> bool:
        return self.refused is None and self.error is None and self.status == 0


@dataclass(frozen=True)
class ActionRun:
    """One action of a batch: ``jailbee <argv>`` in ``cwd``."""

    argv: list[str]  # without the program name, already addressed at its repo
    cwd: Path


@dataclass(frozen=True)
class ActionOutcome:
    """How a batch of runs ended, and what they printed."""

    results: list[RunResult]  # one per run that was started, in order
    output: str
    # What each run of ``results`` printed on its own, without the batch headers.
    outputs: list[str] = field(default_factory=list)


# The orphan rows' own attach verbs (terminal dashboard only, never remote).
_ORPHAN_ATTACH_VERBS: frozenset[str] = frozenset({"orphan tmux", "orphan shell"})


def is_attach_style(argv: Sequence[str]) -> bool:
    """True for actions that must own the client's terminal or display."""
    if requests_help(argv):
        return False
    label = _command_path(argv)
    return (
        label in ATTACH_VERBS
        or label in _ORPHAN_ATTACH_VERBS
        or (label + " ").startswith(APPS_RUN_PREFIX)
    )


def _command_path(argv: Sequence[str]) -> str:
    """The command path of ``argv`` (``git pull``), never its arguments."""
    try:
        return router.command_path(argv)
    except RouteError:
        return "unknown"


def cli_argv(argv: Sequence[str]) -> list[str]:
    """``argv`` behind JailBee's own entry point (the running interpreter)."""
    return [sys.executable, "-m", "jailbee", *argv]


def default_audit_path() -> Path:
    from jailbee.db import state_dir

    return state_dir() / "audit" / "remote-actions.jsonl"


def jsonl_audit(path: Path | None = None) -> AuditSink:
    """An audit sink appending one JSON object per line to ``path`` (0600)."""
    lock = threading.Lock()

    def write(record: dict[str, Any]) -> None:
        target = path or default_audit_path()
        line = json.dumps(record, sort_keys=True) + "\n"
        with lock:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as stream:
                stream.write(line)

    return write


class _PopenChild:
    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self._proc = proc
        self.stdout = proc.stdout

    def wait(self) -> int:
        return self._proc.wait()

    def kill(self) -> None:
        pgid = self._proc.pid
        os.killpg(pgid, signal.SIGINT)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            self._proc.poll()  # Reap the leader so an empty group disappears.
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def popen_spawn(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], prompt_sock: socket.socket
) -> ChildProcess:
    """Start ``argv`` with the child's end of the channel inherited (``pass_fds``)."""
    fd = prompt_sock.fileno()
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env={**env, PROMPT_FD_ENV: str(fd)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            pass_fds=(fd,),
            start_new_session=True,
        )
    finally:
        prompt_sock.close()
    return _PopenChild(proc)


def _child_env(
    transport: Transport,
    policy: RemotePolicy | None,
    client: str | None = None,
    *,
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The child's environment: ``base`` (default: this process's), plus the
    remote-session markers for a remote ``transport``.

    A dashboard child has no terminal (stdin is /dev/null, its own session), so
    git is told never to prompt: a push that needs a username fails at once with
    a clear message instead of "could not read Username".
    """
    environment = os.environ if base is None else base
    if transport == "none" or policy is None:
        env = dict(environment)
    else:
        from jailbee.remote_ssh.repo_scope import scope_for_session
        from jailbee.remote_ssh.session import child_environment, host_restricted

        excluded = sorted(
            scope_for_session(environment).excluded | frozenset(policy.excluded_repos)
        )
        env = child_environment(
            environment,
            transport=transport,
            restricted=host_restricted(policy.restrict_host, environment),
            excluded_repos=excluded,
            client=client,
        )
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


OUTPUT_KEEP_CHARS = 64_000
OUTPUT_DROPPED_MARKER = "… earlier output dropped …\n"


class _TailBuffer:
    """Output text bounded to its last ``OUTPUT_KEEP_CHARS`` characters."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._size = 0
        self._dropped = False

    def append(self, chunk: str) -> None:
        self._parts.append(chunk)
        self._size += len(chunk)
        if self._size > 2 * OUTPUT_KEEP_CHARS:  # trim in bulk, not per chunk
            self._trim()

    def _trim(self) -> None:
        text = "".join(self._parts)
        if len(text) > OUTPUT_KEEP_CHARS:
            text = text[-OUTPUT_KEEP_CHARS:]
            self._dropped = True
        self._parts = [text]
        self._size = len(text)

    def text(self) -> str:
        self._trim()
        body = self._parts[0] if self._parts else ""
        return OUTPUT_DROPPED_MARKER + body if self._dropped else body


class RunProgress(Protocol):
    """Live word of a batch: output as it arrives, a question opening and closing.

    ``index`` is the run's position in the batch. Both are called on the
    thread that runs the action (the output sink's helper thread, the
    prompt handler's thread): a frontend moves them to its own thread.
    """

    def entry_id(self, index: int) -> int:
        """Queue entry owning the run at ``index`` (for frontend prompt routing)."""
        ...

    def output(self, index: int, chunk: str) -> None: ...

    def question(self, index: int, asking: bool) -> None: ...


def run_actions(
    runs: Sequence[ActionRun],
    *,
    run: Callable[..., RunResult] | None = None,
    progress: RunProgress | None = None,
    on_entry_prompt: Callable[[int, Prompt], Any] | None = None,
    on_entry_disconnect: Callable[[int], None] | None = None,
    **common: Any,
) -> ActionOutcome:
    """Run ``runs`` one after another through ``run`` (default `run_action`).

    ``common`` is what every run shares (`transport`, `policy`, `on_prompt`,
    `client`, `spawn`...). The output of all runs is one text: with more than
    one run each starts with a ``── jailbee <command> ──`` header. The batch
    stops at the first run that was refused or could not start; a run that
    merely exits non-zero does not stop the others. Frontend-agnostic: the
    terminal and web dashboards both run bulk actions through it. ``progress``
    hears each run's output chunks and its questions while it runs.
    """
    runner_fn = run if run is not None else run_action
    chunks = _TailBuffer()
    results: list[RunResult] = []
    outputs: list[str] = []
    try:
        for index, item in enumerate(runs):
            if len(runs) > 1:
                chunks.append(f"── jailbee {_command_path(item.argv)} ──\n")
            own = _TailBuffer()

            def sink(chunk: str, own: _TailBuffer = own, index: int = index) -> None:
                chunks.append(chunk)
                own.append(chunk)
                if progress is not None:
                    progress.output(index, chunk)

            run_common = dict(common)
            handler = common.get("on_prompt")
            if progress is not None and on_entry_prompt is not None:
                entry_id = progress.entry_id(index)

                def handler(prompt: Prompt, entry_id: int = entry_id) -> Any:
                    assert on_entry_prompt is not None
                    return on_entry_prompt(entry_id, prompt)

            if progress is not None and handler is not None:
                run_common["on_prompt"] = _announcing(handler, progress, index)
            if progress is not None and on_entry_disconnect is not None:
                entry_id = progress.entry_id(index)
                run_common["on_disconnect"] = lambda entry_id=entry_id: on_entry_disconnect(
                    entry_id
                )

            try:
                result = runner_fn(item.argv, cwd=item.cwd, on_output=sink, **run_common)
            except Exception as exc:
                result = RunResult(error=str(exc))
            if result.error is not None:
                sink(f"\n{result.error}\n")
            outputs.append(own.text())
            results.append(result)
            if result.error is not None or result.refused is not None:
                break
    except Exception as exc:
        results.append(RunResult(error=str(exc)))
    return ActionOutcome(results, chunks.text(), outputs)


def _announcing(handler: PromptHandler, progress: RunProgress, index: int) -> PromptHandler:
    """``handler`` that tells ``progress`` while a question is open."""

    def ask(prompt: Prompt) -> Any:
        progress.question(index, True)
        try:
            return handler(prompt)
        finally:
            progress.question(index, False)

    return ask


def run_action(
    argv: Sequence[str],
    *,
    transport: Transport,
    policy: RemotePolicy | None,
    cwd: Path,
    on_prompt: PromptHandler,
    on_output: OutputSink,
    client: str | None = None,
    address_flags: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    spawn: Spawner = popen_spawn,
    audit: AuditSink | None = None,
    on_disconnect: Callable[[], None] | None = None,
    cancellation: ActionCancellation | None = None,
    approved_outbox: bool = False,
    on_member: Callable[[MemberEvent], None] | None = None,
    members: tuple[str, ...] = (),
) -> RunResult:
    """Run ``jailbee <argv>`` and return how it ended; blocks until it exits.

    ``argv`` is the action without the program name and is policy-checked
    exactly as given. ``address_flags`` (``--config`` ...) are added only for
    the local transport. ``client`` is the remote client's identity (key
    fingerprint, device name) for the audit record. ``environment`` is the
    caller's base environment; omitted preserves the historical process environment.
    ``on_prompt`` runs on the calling thread, one prompt at a time; ``on_output``
    runs on a helper thread.
    A refusal returns ``RunResult(refused=...)`` and starts nothing. A handler
    exception kills the child, is audited as ``error`` and propagates.
    """
    remote = transport != "none"
    sink = audit if audit is not None else (jsonl_audit() if remote else None)
    label = _command_path(argv)

    def record(outcome: str) -> None:
        if not remote or sink is None:
            return
        try:
            sink(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "transport": transport,
                    "client": client,
                    "command": label,
                    "outcome": outcome,
                }
            )
        except OSError as exc:
            log.warning("could not write the remote action audit record: %s", exc)

    if is_attach_style(argv):
        reason = f"{label}: attach-style actions are not run through the action runner"
        record("refused")
        return RunResult(refused=reason)
    try:
        from jailbee.remote_ssh.repo_scope import scope_for_session

        excluded = scope_for_session(environment).excluded if environment is not None else None
        check_dashboard_command(
            argv,
            policy,
            transport=transport,
            excluded_prefixes=excluded,
            approved_outbox=approved_outbox,
        )
    except (RouteError, ValueError) as exc:  # ValueError: unreadable repo scope snapshot
        record("refused")
        return RunResult(refused=str(exc))

    full = cli_argv(dact.addressed(argv, address_flags, transport=transport))
    try:
        env = _child_env(transport, policy, client, base=environment)
    except Exception as exc:  # scope snapshot unreadable: fail closed, nothing started
        record("refused")
        return RunResult(refused=f"remote policy snapshot unavailable: {exc}")

    env.pop(MARKER_ENV, None)
    member_stream = None
    if on_member is not None and members:
        marker = secrets.token_hex(16)
        env[MARKER_ENV] = marker
        member_stream = MemberStream(marker, members, on_output, on_member)

    ui_sock, child_sock = socket.socketpair()
    try:
        child = spawn(full, cwd=cwd, env=env, prompt_sock=child_sock)
    except OSError as exc:
        ui_sock.close()
        child_sock.close()
        record("error")
        return RunResult(error=str(exc))

    if cancellation is not None:
        cancellation.attach(child, ui_sock)
    reader = threading.Thread(target=_pump, args=(child, on_output, member_stream), daemon=True)
    reader.start()
    ui = UiEnd(ui_sock)
    cancelled = False
    declined = False

    def ask(prompt: Prompt) -> Any:
        nonlocal cancelled, declined
        stop_watch = threading.Event()
        disconnected = threading.Event()

        def watch() -> None:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(ui_sock, selectors.EVENT_READ)
                    while not stop_watch.is_set():
                        if selector.select(0.1):
                            if not ui_sock.recv(1, socket.MSG_PEEK):
                                break
                            stop_watch.wait(0.05)
                    else:
                        return
            except Exception:
                # An unusable channel must not leave its question waiting forever.
                log.debug("prompt channel watcher failed", exc_info=True)
            disconnected.set()
            if on_disconnect is not None:
                on_disconnect()

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            answer = on_prompt(prompt)
        finally:
            stop_watch.set()
            # A frontend callback may itself be waiting on a closing UI thread.
            watcher.join(timeout=0.2)
        if disconnected.is_set():
            raise ConnectionAbortedError("prompt channel closed while awaiting an answer")
        cancelled |= answer is None
        declined |= prompt.kind == "confirm" and answer is False
        return answer

    try:
        ui.serve(ask)
    except ConnectionAbortedError:
        ui.close()
        status = child.wait()
        reader.join(timeout=2)
        if cancellation is not None:
            cancellation.detach()
        record(f"exit:{status}")
        return RunResult(
            status=status or 1, cancelled=cancellation is not None and cancellation.cancelled
        )
    except BaseException:
        try:
            child.kill()
        except ProcessLookupError:
            pass
        ui.close()
        child.wait()
        reader.join(timeout=2)
        if cancellation is not None:
            cancellation.detach()
        record("error")
        raise
    ui.close()
    status = child.wait()
    reader.join(timeout=2)
    if cancellation is not None:
        cancellation.detach()
    record(f"exit:{status}")
    return RunResult(status=status, cancelled=cancelled, declined=declined)


def _pump(
    child: ChildProcess, on_output: OutputSink, member_stream: MemberStream | None = None
) -> None:
    stream = child.stdout
    if stream is None:
        return
    emit = member_stream.feed if member_stream else on_output
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    while True:
        chunk = os.read(stream.fileno(), 4096)
        if not chunk:
            break
        text = decoder.decode(chunk)
        if text:
            emit(text)
    tail = decoder.decode(b"", final=True)
    if member_stream:
        member_stream.feed(tail, final=True)
    elif tail:
        emit(tail)
    stream.close()
