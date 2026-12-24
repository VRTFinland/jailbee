"""Subprocess wrapper for the `incus` CLI.

This is the only module that calls subprocess. All other modules go through
this interface, which makes them unit-testable with mocks.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import os
import re
import selectors
import subprocess
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Collection, Generator, Mapping
from dataclasses import dataclass
from typing import Any, BinaryIO

import yaml

# Per-instance disk device through which the host broker mounts an orchestrated
# container's private socket directory. `incus copy` duplicates per-instance
# devices, and a started copy would then reach the broker with the SOURCE
# container's identity, so every copy must drop this device before it starts.
ORCHESTRATION_DEVICE = "jailbee-orchestration"


class IncusError(Exception):
    """Raised when an `incus` CLI invocation fails.

    ``returncode`` is its exit status, where the wrapper recorded one (`Incus.exec` does).
    """

    def __init__(self, *args: object, returncode: int | None = None) -> None:
        super().__init__(*args)
        self.returncode = returncode


def is_busy_operation(exc: IncusError) -> bool:
    """Whether Incus rejected a request because an instance operation owns it."""
    return re.search(r'Instance is busy running a "[^"]+" operation', str(exc)) is not None


class IncusTimeoutError(IncusError):
    """Raised when an `incus` CLI invocation exceeded its ``timeout``.

    A subclass so that every existing ``except IncusError`` keeps catching
    timeouts unchanged. Callers that can say something useful *specifically*
    about an expiry — as opposed to a missing binary or a non-zero exit —
    catch this first; `pr_ai` does, to point at the transcript the timed-out
    Claude run left behind in the container.
    """


@dataclass(frozen=True)
class ExecResult:
    """Outcome of `Incus.exec_bytes`: the command's own exit status and raw output."""

    returncode: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True)
class RunningInstance:
    """A live app process found through its profile lock, and its display."""

    pid: int
    wayland_display: str | None
    display: str | None


RUNNING_INSTANCE_SCRIPT = r"""
for f in $1; do
  [ -L "$f" ] || continue
  pid=$(readlink "$f" | grep -o '[0-9]*$')
  [ -n "$pid" ] || continue
  exe=$(readlink "$2/$pid/exe" 2>/dev/null) || continue
  exe=${exe% (deleted)}
  case " $3 " in *" ${exe##*/} "*) ;; *) continue ;; esac
  [ -O "$2/$pid" ] && [ -r "$2/$pid/environ" ] || continue
  echo "pid=$pid"
  tr '\0' '\n' < "$2/$pid/environ" | grep -E '^(WAYLAND_DISPLAY|DISPLAY)=' || true
  exit 0
done
exit 0
"""
"""Find the live process behind an app's profile lock.

``$1`` is the lock glob (unquoted on purpose: it is expanded here), ``$2``
the proc root (``/proc``; a parameter only so tests can point it at a fake
tree), ``$3`` the space-separated executable basenames that count as the
app. The PID is the last run of digits in the lock's target — Chrome writes
``<host>-<pid>``, Firefox ``<ip>:+<pid>``. A PID whose executable is not the
app's is skipped: a lock left by a crash outlives a container restart, and
its PID then belongs to whatever got it next. A `` (deleted)`` suffix on the
executable (the binary was replaced by an update) is ignored. Always exits 0; the answer is
on stdout.
"""


def parse_running_instance(out: str) -> RunningInstance | None:
    """Parse `RUNNING_INSTANCE_SCRIPT`'s output; None when it found nothing."""
    values: dict[str, str] = {}
    for line in out.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values.setdefault(key, value)
    pid = values.get("pid", "")
    if not pid.isdigit():
        return None
    return RunningInstance(
        pid=int(pid),
        wayland_display=values.get("WAYLAND_DISPLAY"),
        display=values.get("DISPLAY"),
    )


class ExecStop:
    """Ends `Incus.exec_bytes` calls from another thread, now and from now on.

    A stopped call raises `IncusError`, with its ``incus`` client killed and reaped.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen[bytes]] = set()
        self._stopped = False

    @property
    def stopped(self) -> bool:
        return self._stopped

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            for proc in self._running:
                proc.kill()

    @contextlib.contextmanager
    def covering(self, proc: subprocess.Popen[bytes]) -> Generator[None]:
        with self._lock:
            self._running.add(proc)
            if self._stopped:
                proc.kill()
        try:
            yield
        finally:
            with self._lock:
                self._running.discard(proc)


class ExecOutput:
    """Stdout of a running command, read piece by piece (`Incus.exec_output`).

    At most the pipe and a fixed read buffer are held, so a reader that pauses
    makes the command wait. The stall timeout runs only while a read waits for
    the command, never while the caller is busy with what it got.
    """

    _MAX_FIELD = 16 * 1024

    def __init__(
        self,
        proc: asyncio.subprocess.Process,
        stdout: asyncio.StreamReader,
        label: str,
        stall_timeout: float,
    ) -> None:
        self._proc = proc
        self._stdout = stdout
        self._label = label
        self._stall_timeout = stall_timeout

    async def read(self, limit: int) -> bytes:
        """Up to ``limit`` bytes; ``b""`` only once the command ended successfully."""
        data = await self._in_time(self._stdout.read(limit))
        if not data and (code := await self._in_time(self._proc.wait())) != 0:
            raise IncusError(f"`{self._label}` failed (exit {code})")
        return data

    async def read_field(self, timeout: float | None = None) -> bytes:
        """The bytes before the next NUL, which is consumed. ``timeout`` replaces the stall one."""
        try:
            data = await self._in_time(self._stdout.readuntil(b"\0"), timeout)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
            raise IncusError(f"`{self._label}` returned an incomplete field") from exc
        if len(data) > self._MAX_FIELD:
            raise IncusError(f"`{self._label}` returned an oversized field")
        return data[:-1]

    async def _in_time[T](self, step: Awaitable[T], timeout: float | None = None) -> T:
        allowed = self._stall_timeout if timeout is None else timeout
        try:
            async with asyncio.timeout(allowed):
                return await step
        except TimeoutError as exc:
            raise IncusTimeoutError(f"`{self._label}` sent nothing for {allowed:g}s") from exc


# An argument longer than this, or one spanning lines, is summarised rather
# than echoed in an error message.
_ARG_ECHO_LIMIT = 160


def _render_args(args: list[str]) -> str:
    """Args as a one-line command, with bulky ones summarised.

    `incus exec <name> -- bash -c <script>` carries its entire script as a
    single argument. The registry mirror's provisioning script is some sixty
    lines, and echoing it buried the actual failure under it — twice, once
    per exception in the chain — leaving a screenful of shell in which the
    reason appeared exactly once, at the very end. The caller knows which
    script it passed; what the message has to say is which container and
    why.
    """
    out: list[str] = []
    for arg in args:
        if len(arg) > _ARG_ECHO_LIMIT or "\n" in arg:
            out.append(f"<{len(arg)}-byte script, {arg.count(chr(10)) + 1} lines>")
        else:
            out.append(arg)
    return " ".join(out)


def _missing_binary_error(binary: str) -> IncusError:
    """The `incus` binary is not on PATH — as an IncusError, not an OSError.

    Every caller in the codebase catches ``IncusError`` and nothing else,
    because incus.py is the sole subprocess boundary. An unwrapped
    ``FileNotFoundError`` therefore escapes as a raw traceback out of
    whichever command the user ran — including `jailbee doctor`, whose whole
    job is to *report* a host that isn't set up yet. Normalised here for the
    same reason timeouts are.
    """
    return IncusError(
        f"`{binary}` not found in PATH — Incus does not appear to be installed. "
        f"Install it and re-run."
    )


def _partial_output(exc: subprocess.TimeoutExpired) -> str:
    """Whatever the timed-out command managed to write, as text.

    `TimeoutExpired` carries raw bytes even when the call asked for text
    mode — CPython builds it from the undecoded read buffers — so this
    decodes leniently for the same reason `_run` passes ``errors="replace"``.
    """

    def as_text(raw: object) -> str:
        if raw is None:
            return ""
        if isinstance(raw, bytes):
            return raw.decode(errors="replace").strip()
        return str(raw).strip()

    stdout, stderr = as_text(exc.stdout), as_text(exc.stderr)
    if stdout and stderr:
        return f"{stderr}\n--- stdout ---\n{stdout}"
    return stderr or stdout


_READ_ONLY_VERBS = frozenset({"show", "get", "list", "info"})


def _keeps_instance_listing(args: list[str]) -> bool:
    """True when `incus <args>` cannot change what `incus list` reports.

    Conservative: anything not recognised here drops an open
    `Incus.instance_snapshot`. `exec` and `file` touch only the guest's
    filesystem, and network ACLs live outside the instance records.
    """
    if not args:
        return False
    verb = args[0]
    if verb in ("list", "info", "exec", "file", "console", "version"):
        return True
    if verb == "query":
        for i, arg in enumerate(args):
            if arg in ("-X", "--request"):
                method = args[i + 1] if i + 1 < len(args) else ""
            elif arg.startswith("--request="):
                method = arg.partition("=")[2]
            else:
                continue
            if method.upper() != "GET":
                return False
        return True
    if verb in ("config", "profile", "network"):
        rest = args[1:]
        if verb == "config" and rest[:1] == ["device"]:
            rest = rest[1:]
        if verb == "network" and rest[:1] == ["acl"]:
            return True
        return bool(rest) and rest[0] in _READ_ONLY_VERBS
    return False


class Incus:
    """Typed wrapper around the `incus` CLI.

    Set ``dry_run=True`` to log commands without executing them — useful for
    development debugging. ``binary`` allows overriding the `incus` path.
    With ``new_session=True`` captured commands run in sessions of their own, so
    a Ctrl-C at the caller's terminal reaches the caller alone, which can then
    finish or end them in order.
    """

    def __init__(
        self, binary: str = "incus", dry_run: bool = False, *, new_session: bool = False
    ) -> None:
        self.binary = binary
        self._session_kwargs: dict[str, Any] = {"start_new_session": True} if new_session else {}
        self.dry_run = dry_run
        # Default for `exec` calls that pass no timeout; see `with_exec_timeout`.
        self.exec_timeout: int | None = None
        self._deadline: float | None = None
        self._client_version: tuple[int, ...] | None = None
        self._client_version_probed = False
        self._guarded_instances: dict[str, str] = {}
        # Active `instance_snapshot` cache, keyed by (fast, all_projects);
        # None when no snapshot is open.
        self._instance_snapshot: dict[tuple[bool, bool], list[dict[str, Any]]] | None = None

    def guard_instance(self, name: str, uuid: str) -> None:
        """Pin worker-side exec/config writes to an Incus instance, not its name."""
        self._guarded_instances[name] = uuid

    # ---- Internal helpers ---------------------------------------------------

    def with_deadline(self, deadline: float) -> Incus:
        """Return a shallow copy bounded by an absolute monotonic deadline."""
        clone = copy.copy(self)
        clone._deadline = deadline if self._deadline is None else min(self._deadline, deadline)
        return clone

    def _bounded_timeout(self, timeout: float | None, args: list[str]) -> float | None:
        if self._deadline is None:
            return timeout
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise IncusTimeoutError(f"`incus {_render_args(args)}` timed out: deadline expired")
        return remaining if timeout is None else min(timeout, remaining)

    @contextlib.contextmanager
    def instance_snapshot(self) -> Generator[None]:
        """Serve `list_containers` from one listing for the block's duration.

        `incus list` is `GET /1.0/instances?recursion=2`, which makes incusd
        build every instance's full state; a periodic pass that lists once per
        helper keeps the daemon busy (issue #106). Inside this block a listing
        is fetched once and reused until a command that may change what it
        reports (see `_keeps_instance_listing`) drops it. Callers get copies,
        so mutating a returned dict cannot leak into the next call. Nested
        blocks reuse the outer snapshot.
        """
        if self._instance_snapshot is not None:
            yield
            return
        self._instance_snapshot = {}
        try:
            yield
        finally:
            self._instance_snapshot = None

    def _run(
        self,
        args: list[str],
        *,
        capture_output: bool = True,
        check: bool = True,
        timeout: float | None = None,
        input_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self._check_guard(args)
        if self._instance_snapshot and not _keeps_instance_listing(args):
            self._instance_snapshot.clear()
        cmd = [self.binary, *args]
        if self.dry_run:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        # Non-interactive calls use DEVNULL; the explicit-input path uses
        # subprocess.run(input=...), which supplies a pipe without ever
        # inheriting or draining the parent's terminal stdin.
        # The interactive shell path (exec_interactive) is a separate
        # method and still inherits stdin so tmux/bash get keypresses.
        stdin_kwargs: dict[str, Any] = (
            {"stdin": subprocess.DEVNULL} if input_text is None else {"input": input_text}
        )
        timeout = self._bounded_timeout(timeout, args)
        try:
            result = subprocess.run(
                cmd,
                capture_output=capture_output,
                text=True,
                # Decode leniently: `incus exec` streams arbitrary command
                # output, and `git diff --submodule=diff` in particular emits
                # raw file bytes. A latin-1 text file or mislabeled binary puts
                # invalid-UTF-8 bytes on stdout, which strict decoding turns
                # into a UnicodeDecodeError that crashes the whole `jailbee`
                # invocation (e.g. `jailbee diff`). incus's own JSON/YAML output is
                # always UTF-8, so replacement only ever kicks in for pass-through
                # command output, where a U+FFFD beats a traceback.
                errors="replace",
                check=False,
                timeout=timeout,
                **stdin_kwargs,
                **self._session_kwargs,
            )
        except FileNotFoundError as e:
            raise _missing_binary_error(self.binary) from e
        except subprocess.TimeoutExpired as e:
            # Normalize into IncusError so callers — which only ever catch
            # IncusError (incus.py is the sole subprocess boundary) — handle
            # timeouts uniformly. The git-status probe relies on this to
            # degrade a busy/mid-create container to "?" instead of crashing.
            #
            # Carry the partial output: a command that timed out got *some*
            # way, and how far is the entire diagnosis. A 10-minute
            # provisioning timeout whose message is only "timed out" cannot
            # be told apart from a DNS failure in its first second.
            detail = _partial_output(e)
            message = f"`incus {_render_args(args)}` timed out after {timeout}s"
            raise IncusTimeoutError(f"{message}: {detail}" if detail else message) from e
        if check and result.returncode != 0:
            # Include stdout AND stderr — `incus exec` runs scripts whose
            # progress (echo) goes to stdout, while errors (set -u traps,
            # apt-get warnings) go to stderr. Dropping stdout leaves
            # failures unreadable because the last `==> ...` banner that
            # tells us WHICH step failed lives there.
            stdout = result.stdout.strip() if result.stdout else ""
            stderr = result.stderr.strip() if result.stderr else ""
            detail = stderr
            if stdout:
                detail = f"{stderr}\n--- stdout ---\n{stdout}" if stderr else stdout
            raise IncusError(
                f"`incus {_render_args(args)}` failed (exit {result.returncode}): {detail}",
                returncode=result.returncode,
            )
        return result

    def _check_guard(self, args: list[str]) -> None:
        target = (
            args[1]
            if len(args) > 1 and args[0] == "exec"
            else args[2]
            if len(args) > 2 and args[:2] in (["config", "set"], ["config", "unset"])
            else None
        )
        if target is not None and target in self._guarded_instances:
            current = self.config_get_checked(target, "volatile.uuid")
            if current != self._guarded_instances[target]:
                raise IncusError(
                    "container identity changed during publication; refusing worker write"
                )

    # Optimistic-concurrency retry tuning for instance-config read-modify-writes.
    _ETAG_RETRIES = 5
    _ETAG_BACKOFF = 0.2  # seconds; linear backoff (attempt+1) * _ETAG_BACKOFF

    def _run_retrying_on_etag(
        self, args: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        """`_run`, but retry on a transient optimistic-concurrency (ETag) race.

        `incus config set`, `config device add/remove`, and `profile assign` are
        read-modify-writes against the instance config: Incus GETs the config
        (capturing its ETag), mutates it, and PUTs back with an `If-Match`
        precondition. A freshly-started container churns `volatile.*` keys
        asynchronously as it boots and the network comes up, bumping the ETag
        between the GET and the PUT, so the PUT can fail with
        `Error: ETag doesn't match: <old> vs <new>`.

        That failure is transient and the operations are idempotent — the next
        GET picks up the new ETag — so retry with a small bounded backoff rather
        than aborting the whole `jailbee new`. Non-ETag failures fail fast so real
        errors (e.g. a device that already exists) are never masked.
        """
        for attempt in range(self._ETAG_RETRIES):
            try:
                return self._run(args, **kwargs)
            except IncusError as e:
                if "ETag doesn't match" in str(e) and attempt < self._ETAG_RETRIES - 1:
                    delay = self._bounded_timeout(self._ETAG_BACKOFF * (attempt + 1), args)
                    assert delay is not None
                    time.sleep(delay)
                    continue
                raise
        # Unreachable: the loop either returns or raises on the final attempt.
        raise AssertionError("unreachable")

    def _run_retrying_on_busy(
        self,
        args: list[str],
        *,
        budget: float = 120,
        stopped_ok: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Wait out an instance operation, never extending the caller's deadline.

        Only a rejected busy request is replayed; errors after an accepted
        operation (including a shutdown timeout) are not retried.
        """
        deadline = time.monotonic() + budget
        if self._deadline is not None:
            deadline = min(deadline, self._deadline)
        runner = self
        busy_error: IncusError | None = None
        while True:
            try:
                return runner._run_retrying_on_etag(args)
            except IncusError as exc:
                if busy_error is not None and isinstance(exc, IncusTimeoutError):
                    raise IncusError(
                        f"Instance is still busy after waiting up to {budget:g}s: "
                        f"{busy_error}; {exc}"
                    ) from exc
                if stopped_ok and "The instance is already stopped" in str(exc):
                    return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
                if not is_busy_operation(exc):
                    raise
                busy_error = exc
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise IncusError(
                        f"Instance is still busy after waiting up to {budget:g}s: {exc}"
                    ) from exc
                runner = self.with_deadline(deadline)
                # Sleep is capped by the same deadline above. Let the next
                # attempt report expiry inside the try block, retaining busy
                # context even when the deadline passes just before sleep.
                time.sleep(min(1.0, remaining))

    # ---- Client version -----------------------------------------------------

    # `incus --version` prints the client version and nothing else (e.g. `7.3`).
    # MULTILINE + anchored on both ends so a line that is *only* a version is
    # the match: extra banner lines are tolerated, but a reformatted or
    # decorated value falls through to None rather than being misparsed.
    _CLIENT_VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$", re.MULTILINE)

    # `--version` never touches the daemon socket, so this bounds a hung fork
    # or a stuck binary, not a wedged daemon.
    _VERSION_PROBE_TIMEOUT = 5

    def client_version(self) -> tuple[int, ...] | None:
        """Return the `incus` client version (e.g. ``(7, 3)``), or None if unknown.

        Used to pick between CLI syntaxes that changed across Incus releases
        (see `profile_assign`). The *client* version is the relevant one:
        `incus` parses command arguments locally, so the answer holds even when
        the daemon is unreachable.

        Memoized for the lifetime of this wrapper, which is a single `jailbee`
        process — the binary cannot be swapped underneath a running process, so
        there is deliberately no on-disk cache to go stale after an Incus
        upgrade and nothing for a maintenance command to clear. `jailbee doctor`
        reports the detected version so a mismatch is visible.
        """
        if not self._client_version_probed:
            self._client_version_probed = True
            self._client_version = self._probe_client_version()
        return self._client_version

    def _probe_client_version(self) -> tuple[int, ...] | None:
        # `--version`, not the `version` subcommand: the subcommand also reports
        # the *server* version and therefore dials the daemon socket, so a
        # daemon that accepts the connection but never answers would hang every
        # command that assigns profiles. `--version` answers from the binary
        # alone.
        #
        # stdout is parsed regardless of exit status, and every failure mode
        # (timeout, missing/non-executable binary) degrades to None: "unknown"
        # is a supported answer, handled in `_profile_assign_args`.
        try:
            result = self._run(["--version"], check=False, timeout=self._VERSION_PROBE_TIMEOUT)
        except (IncusError, OSError):
            return None
        match = self._CLIENT_VERSION_RE.search(result.stdout)
        if match is None:
            return None
        return tuple(int(part) for part in match.group(1).split("."))

    # ---- Container queries --------------------------------------------------

    def list_containers(
        self,
        *,
        fast: bool = False,
        timeout: int | None = None,
        all_projects: bool = False,
    ) -> list[dict[str, Any]]:
        """Return all containers as a list of dicts.

        ``fast=True`` adds ``--fast``, which skips the per-instance state
        fetch — ``state`` comes back null, so ``ip`` and memory figures are
        unavailable. Verified against Incus 6.0.5: every other top-level key,
        including ``profiles`` and ``config``, is unchanged, so profile-based
        filtering still works. Used by shell completion, which needs names and
        nothing else.

        ``timeout`` bounds the call; `_run` normalises an expiry into
        ``IncusError``. Completion sets it so a wedged daemon cannot hang the
        user's shell.

        ``all_projects=True`` adds ``--all-projects``: every entry then carries
        its ``project``, and names may repeat across projects.
        """
        key = (fast, all_projects)
        if self._instance_snapshot is not None and key in self._instance_snapshot:
            return copy.deepcopy(self._instance_snapshot[key])
        args = ["list", "--format", "json"]
        if fast:
            args.append("--fast")
        if all_projects:
            args.append("--all-projects")
        result = self._run(args, timeout=timeout)
        instances: list[dict[str, Any]] = json.loads(result.stdout) if result.stdout else []
        if self._instance_snapshot is not None:
            self._instance_snapshot[key] = copy.deepcopy(instances)
        return instances

    def exists(self, name: str) -> bool:
        """Return True if a container with this name exists."""
        return any(c["name"] == name for c in self.list_containers())

    def console_log(self, name: str, *, timeout: int | None = None) -> str:
        """The container's console ring buffer (`incus console --show-log`).

        This is where systemd's own shutdown narration lands — ``A stop job
        is running for …`` — which is the one place that names the unit
        blocking a shutdown. Distinct from ``incus info --show-log``, which
        shows the LXC log rather than the guest's console.
        """
        return self._run(["console", name, "--show-log"], timeout=timeout).stdout

    # ---- Container lifecycle ------------------------------------------------

    def init(
        self,
        image: str,
        name: str,
        *,
        storage_pool: str | None = None,
        config: Mapping[str, str] | None = None,
    ) -> None:
        """Create an instance from an image without starting it.

        `storage_pool` gives the instance its own root disk on that pool, which
        pins it there whatever the `default` profile's root disk says later. None
        leaves the pool to the profile. `config` is set on the instance as it is
        created, so it never exists without it.
        """
        args = ["init", image, name]
        if storage_pool:
            args += ["-s", storage_pool]
        for key, value in (config or {}).items():
            args += ["-c", f"{key}={value}"]
        self._run(args)

    def copy(
        self,
        source: str,
        dest: str,
        *,
        storage_pool: str | None = None,
        instance_only: bool = False,
        config: Mapping[str, str] | None = None,
    ) -> None:
        """Copy an instance (or snapshot-bearing instance) to ``dest``.

        ``instance_only`` matters because ``incus copy`` otherwise copies the
        source's snapshots too (verified 2026-10-16). ``storage_pool`` puts the
        copy's root disk on that pool; None leaves the pool to the profile.
        ``config`` is set on the copy as it is created.

        The copy then has its inherited ``ORCHESTRATION_DEVICE`` removed, if
        it has one (most sources do not), so it cannot start under the
        source's broker identity. The probe lists the copy's local devices and
        the removal is strict: when either fails the copy is deleted and the
        error raised, so a transient error never leaves a copy that may carry
        the device (fail closed).
        """
        args = ["copy", source, dest]
        if instance_only:
            args.append("--instance-only")
        if storage_pool:
            args += ["-s", storage_pool]
        for key, value in (config or {}).items():
            args += ["-c", f"{key}={value}"]
        self._run(args)
        try:
            devices = self._run(["config", "device", "list", dest]).stdout.split()
            if ORCHESTRATION_DEVICE in devices:
                self.config_device_remove(dest, ORCHESTRATION_DEVICE)
        except IncusError:
            # Do not leave a copy that could start as the source.
            with contextlib.suppress(IncusError):
                self.delete(dest, force=True)
            raise

    def rename(self, old: str, new: str) -> None:
        """Rename an instance. Incus refuses while it is running."""
        self._run(["rename", old, new])

    def start(self, name: str) -> None:
        self._run_retrying_on_busy(["start", name])

    def stop(self, name: str, force: bool = False, timeout: int | None = None) -> None:
        """Stop a container; ``timeout`` bounds the clean shutdown, in seconds.

        Omitting ``timeout`` is not the neutral default it looks like: incusd
        turns the CLI's ``--timeout -1`` into **600 seconds**
        (``cmd/incusd/instance_state.go``, ``doInstanceStatePut``), so a
        container whose init never finishes shutting down blocks for ten
        minutes and then fails with ``Failed shutting down instance, status
        is "Running": context deadline exceeded``. Callers that a user is
        watching should pass a budget — see `jailbee.stopping`.

        ``force`` is a power cut and maps to a zero timeout server-side, so
        the two flags are mutually exclusive; ``force`` wins.
        """
        args = ["stop", name]
        if force:
            args.append("--force")
        elif timeout is not None:
            args += ["--timeout", str(timeout)]
        self._run_retrying_on_busy(
            args,
            budget=min(timeout, 120) if timeout is not None and not force else 120,
            stopped_ok=True,
        )

    def delete(self, name: str, force: bool = False) -> None:
        args = ["delete", name]
        if force:
            args.append("--force")
        self._run(args)

    # ---- Container exec -----------------------------------------------------

    def _exec_args(
        self,
        name: str,
        cmd: list[str],
        *,
        uid: int | None,
        gid: int | None,
        cwd: str | None,
        env: dict[str, str] | None,
        init_groups: bool,
    ) -> list[str]:
        """Build ``incus exec`` args shared by ``exec`` / ``exec_interactive``.

        When ``init_groups`` is set for a non-root ``uid``, the command runs
        as container root and drops to the user via ``setpriv … --init-groups``
        instead of ``incus exec --user/--group``. Incus's ``--user/--group``
        does NOT call ``initgroups(3)``, so the user's *supplementary* groups
        (e.g. ``kvm``, ``docker``) are dropped and group-based device/file
        access fails; ``setpriv --init-groups`` restores them. ``incus exec``
        still injects the base-profile ``environment.X`` and ``--env`` vars,
        and ``setpriv`` preserves the environment (unlike ``sudo -i``).
        """
        use_setpriv = init_groups and uid is not None and uid != 0
        args = ["exec", name]
        if not use_setpriv:
            if uid is not None:
                args += ["--user", str(uid)]
            if gid is not None:
                args += ["--group", str(gid)]
        if cwd is not None:
            args += ["--cwd", cwd]
        if env:
            for k, v in env.items():
                args += ["--env", f"{k}={v}"]
        if use_setpriv:
            assert uid is not None  # guarded by use_setpriv
            regid = str(gid) if gid is not None else str(uid)
            args += [
                "--",
                "setpriv",
                "--reuid",
                str(uid),
                "--regid",
                regid,
                "--init-groups",
                "--",
                *cmd,
            ]
        else:
            args += ["--", *cmd]
        return args

    def with_exec_timeout(self, seconds: int | None) -> Incus:
        """A copy of this wrapper whose `exec` bounds every call to `seconds`
        unless the call passes its own ``timeout``. None lifts an earlier bound.

        For callers that run shared helpers (`sync`, `lifecycle`) against a
        container they do not trust — the orchestration broker — without
        threading a timeout through each of them. Only `exec` is affected; an
        expiry raises `IncusError` like any failed exec.
        """
        clone = copy.copy(self)
        clone.exec_timeout = seconds
        return clone

    def exec(
        self,
        name: str,
        cmd: list[str],
        *,
        uid: int | None = None,
        gid: int | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout: int | None = None,
        init_groups: bool = False,
    ) -> str:
        """Run a command inside the container, return stdout.

        ``uid`` and ``gid`` are passed to ``incus exec --user`` /
        ``--group`` (Incus requires numeric IDs, not names). Set
        ``init_groups`` to run with the user's full supplementary groups
        (see ``_exec_args``). Without ``timeout`` the wrapper's
        `exec_timeout` applies (None unless set by `with_exec_timeout`).
        """
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=cwd, env=env, init_groups=init_groups
        )
        result = self._run(args, timeout=timeout if timeout is not None else self.exec_timeout)
        return result.stdout

    def exec_pipe(
        self,
        src: str,
        src_cmd: list[str],
        dst: str,
        dst_cmd: list[str],
        *,
        timeout: int | None = None,
    ) -> str:
        """Stream source stdout directly to destination stdin and return its output."""
        src_args = self._exec_args(
            src, src_cmd, uid=None, gid=None, cwd=None, env=None, init_groups=False
        )
        dst_args = self._exec_args(
            dst, dst_cmd, uid=None, gid=None, cwd=None, env=None, init_groups=False
        )
        self._check_guard(src_args)
        self._check_guard(dst_args)
        if self.dry_run:
            return ""
        timeout = timeout if timeout is not None else self.exec_timeout
        deadline = None if timeout is None else time.monotonic() + timeout
        if self._deadline is not None:
            deadline = self._deadline if deadline is None else min(deadline, self._deadline)

        def remaining() -> float | None:
            return None if deadline is None else max(0.0, deadline - time.monotonic())

        processes: list[subprocess.Popen[bytes]] = []
        with tempfile.TemporaryFile() as src_err, tempfile.TemporaryFile() as dst_err:
            try:
                if self._deadline is not None:
                    self._bounded_timeout(None, src_args)
                source = subprocess.Popen(
                    [self.binary, *src_args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=src_err,
                )
                processes.append(source)
                assert source.stdout is not None
                if self._deadline is not None:
                    self._bounded_timeout(None, dst_args)
                destination = subprocess.Popen(
                    [self.binary, *dst_args],
                    stdin=source.stdout,
                    stdout=subprocess.PIPE,
                    stderr=dst_err,
                )
                processes.append(destination)
                source.stdout.close()
                output, _ = destination.communicate(timeout=remaining())
                source.wait(timeout=remaining())
            except FileNotFoundError as e:
                raise _missing_binary_error(self.binary) from e
            except subprocess.TimeoutExpired as e:
                message = (
                    f"`incus exec` pipe {src} -> {dst} exceeded its deadline"
                    if timeout is None and self._deadline is not None
                    else f"`incus exec` pipe {src} -> {dst} timed out after {timeout}s"
                )
                raise IncusTimeoutError(message) from e
            finally:
                for proc in processes:
                    if proc.poll() is None:
                        proc.kill()
                for proc in processes:
                    proc.wait()
                    if proc.stdout is not None:
                        proc.stdout.close()
            failures = []
            for side, args, proc, stderr in (
                ("source", src_args, source, src_err),
                ("destination", dst_args, destination, dst_err),
            ):
                if proc.returncode:
                    stderr.seek(0)
                    detail = stderr.read().decode(errors="replace").strip()
                    failures.append(
                        f"{side} `incus {_render_args(args)}` failed "
                        f"(exit {proc.returncode}): {detail}"
                    )
            if failures:
                raise IncusError("\n".join(failures))
            return output.decode(errors="replace")

    def running_instance(
        self, name: str, lock_glob: str, exe_names: Collection[str], *, uid: int, gid: int
    ) -> RunningInstance | None:
        """The live process holding ``lock_glob`` in ``name``, or None.

        Runs as the container user: the lock lives in that user's profile,
        and `/proc/<pid>/environ` is readable only by the process's owner.
        """
        out = self.exec(
            name,
            ["sh", "-c", RUNNING_INSTANCE_SCRIPT, "sh", lock_glob, "/proc", " ".join(exe_names)],
            uid=uid,
            gid=gid,
        )
        return parse_running_instance(out)

    def exec_with_input(
        self,
        name: str,
        cmd: list[str],
        input_text: str,
        *,
        timeout: int | None = None,
        uid: int | None = None,
        gid: int | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        init_groups: bool = False,
    ) -> str:
        """Run with private stdin and the same user options as ``exec``; return stdout."""
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=cwd, env=env, init_groups=init_groups
        )
        return self._run(args, timeout=timeout, input_text=input_text).stdout

    def exec_bytes(
        self,
        name: str,
        cmd: list[str],
        *,
        input_bytes: bytes | None = None,
        input_file: BinaryIO | None = None,
        uid: int | None = None,
        gid: int | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        max_bytes: int | None = None,
        env: dict[str, str] | None = None,
        init_groups: bool = False,
        stop: ExecStop | None = None,
    ) -> ExecResult:
        """Run a command in the container with binary stdin/stdout; never raise on its exit.

        ``exec`` decodes stdout as text and raises on a non-zero exit; file
        contents are bytes, and the file-transfer scripts report their result
        as an exit status, so this returns both untouched. ``input_bytes`` goes
        through a private pipe (never argv, never the terminal). ``max_bytes``
        is checked only after the whole output has been captured, so it limits
        what is returned (exceeding it is an ``IncusError``), not memory use.
        ``stop`` lets another thread end the call before its ``timeout``.
        """
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=cwd, env=env, init_groups=init_groups
        )
        if self.dry_run:
            return ExecResult(0, b"", b"")
        if input_bytes is not None and input_file is not None:
            raise ValueError("Specify either input_bytes or input_file")
        stdin_kwargs: dict[str, Any] = (
            {"input": input_bytes}
            if input_bytes is not None
            else {"stdin": input_file if input_file is not None else subprocess.DEVNULL}
        )
        bounded_timeout = self._bounded_timeout(timeout, args)
        try:
            if stop is None:
                result = subprocess.run(
                    [self.binary, *args],
                    capture_output=True,
                    check=False,
                    timeout=bounded_timeout,
                    **stdin_kwargs,
                    **self._session_kwargs,
                )
            else:
                result = self._run_until(stop, args, bounded_timeout, **stdin_kwargs)
        except FileNotFoundError as e:
            raise _missing_binary_error(self.binary) from e
        except subprocess.TimeoutExpired as e:
            raise IncusTimeoutError(
                f"`incus {_render_args(args)}` timed out after {bounded_timeout}s"
            ) from e
        if max_bytes is not None and len(result.stdout) > max_bytes:
            raise IncusError(f"`incus {_render_args(args)}` output exceeded {max_bytes} bytes")
        return ExecResult(result.returncode, result.stdout, result.stderr)

    def _run_until(
        self,
        stop: ExecStop,
        args: list[str],
        timeout: float | None,
        *,
        input: bytes | None = None,
        stdin: int | BinaryIO = subprocess.PIPE,
    ) -> subprocess.CompletedProcess[bytes]:
        """`subprocess.run` with captured output, for a process that ``stop`` can end."""
        with subprocess.Popen(
            [self.binary, *args],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **self._session_kwargs,
        ) as proc:
            try:
                with stop.covering(proc):
                    stdout, stderr = proc.communicate(input, timeout=timeout)
            except BaseException:
                proc.kill()
                raise
        if stop.stopped and proc.returncode < 0:
            raise IncusError(f"`incus {_render_args(args)}` was stopped")
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)

    @contextlib.asynccontextmanager
    async def exec_stream(
        self, name: str, cmd: list[str], *, uid: int, gid: int
    ) -> AsyncIterator[tuple[asyncio.StreamWriter, asyncio.StreamReader]]:
        """Expose binary stdin/stdout for a caller-managed request/reply protocol."""
        args = self._exec_args(name, cmd, uid=uid, gid=gid, cwd=None, env=None, init_groups=False)
        if self.dry_run:
            raise IncusError("streaming exec unavailable in dry-run mode")
        try:
            proc = await asyncio.create_subprocess_exec(
                self.binary,
                *args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError as exc:
            raise _missing_binary_error(self.binary) from exc
        assert proc.stdin is not None and proc.stdout is not None
        try:
            yield proc.stdin, proc.stdout
        finally:
            proc.stdin.close()
            # Do not keep a writer slot or buffer output during process cleanup.
            try:
                async with asyncio.timeout(0.25):
                    while await proc.stdout.read(65536):
                        pass
                    await proc.wait()
            except TimeoutError:
                pass
            finally:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    while await proc.stdout.read(65536):
                        pass
                    await proc.wait()

    @contextlib.asynccontextmanager
    async def exec_output(
        self,
        name: str,
        cmd: list[str],
        *,
        uid: int,
        gid: int,
        init_groups: bool = False,
        stall_timeout: float,
    ) -> AsyncIterator[ExecOutput]:
        """Stream a command's stdout with bounded memory and no total deadline.

        For output of any size (a file download): the caller sets the pace and
        a read fails only when the command sends nothing for ``stall_timeout``
        seconds. Leaving the block for any reason, cancellation included, ends
        and reaps the ``incus`` client. stderr is discarded, as its size is
        the container's choice.
        """
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=None, env=None, init_groups=init_groups
        )
        if self.dry_run:
            raise IncusError("streaming exec unavailable in dry-run mode")
        try:
            proc = await asyncio.create_subprocess_exec(
                self.binary,
                *args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError as exc:
            raise _missing_binary_error(self.binary) from exc
        except OSError as exc:
            raise IncusError(f"could not start `{self.binary}`: {exc.strerror or exc}") from exc
        assert proc.stdout is not None  # stdout=PIPE
        output = ExecOutput(proc, proc.stdout, f"incus {_render_args(args)}", stall_timeout)
        try:
            yield output
        finally:
            # Shielded: a second cancellation must not leave the client running.
            await asyncio.shield(asyncio.ensure_future(self._end_client(proc, proc.stdout)))

    @staticmethod
    async def _end_client(proc: asyncio.subprocess.Process, stdout: asyncio.StreamReader) -> None:
        async def finish() -> None:
            # A full pipe must be drained, or asyncio never reports the exit.
            while await stdout.read(65536):
                pass
            await proc.wait()

        try:
            # SIGTERM first: the incus client forwards it to the remote command.
            # A client that has exited still leaves unread output, and its pipe.
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
            async with asyncio.timeout(0.5):
                await finish()
        except TimeoutError:
            pass
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await finish()

    _EXEC_CAPPED_CHUNK = 64 * 1024

    def exec_capped(
        self,
        name: str,
        cmd: list[str],
        *,
        max_bytes: int,
        uid: int | None = None,
        timeout: int | None = None,
    ) -> str:
        """Like ``exec``, but never hold more than ``max_bytes`` of stdout.

        For output the container controls (the orchestration outbox): stdout
        is read in chunks as it arrives, and the command is killed — raising
        ``IncusError`` — as soon as it writes more than ``max_bytes``, so a
        hostile container cannot make the host buffer an unbounded stream for
        the whole ``timeout``. stderr goes to a temporary file, as in
        ``exec_lines``. Decoded leniently, like ``exec``.
        """
        return self.exec_capped_bytes(
            name, cmd, max_bytes=max_bytes, uid=uid, timeout=timeout
        ).decode(errors="replace")

    def exec_capped_bytes(
        self,
        name: str,
        cmd: list[str],
        *,
        max_bytes: int,
        uid: int | None = None,
        gid: int | None = None,
        init_groups: bool = False,
        timeout: int | None = None,
    ) -> bytes:
        """Binary-safe streaming exec; kill on overflow without buffering the stream."""
        if max_bytes < 0:
            raise ValueError("max_bytes must not be negative")
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=None, env=None, init_groups=init_groups
        )
        if self.dry_run:
            return b""
        deadline = None if timeout is None else time.monotonic() + timeout
        if self._deadline is not None:
            self._bounded_timeout(None, args)
            deadline = self._deadline if deadline is None else min(deadline, self._deadline)
        chunks: list[bytes] = []
        size = 0
        with tempfile.TemporaryFile() as stderr:
            try:
                proc = subprocess.Popen(
                    [self.binary, *args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=stderr,
                )
            except FileNotFoundError as e:
                raise _missing_binary_error(self.binary) from e
            assert proc.stdout is not None  # stdout=PIPE
            fd = proc.stdout.fileno()
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(fd, selectors.EVENT_READ)
                    while True:
                        left = None if deadline is None else deadline - time.monotonic()
                        if left is not None and left <= 0:
                            raise IncusTimeoutError(
                                f"`incus {_render_args(args)}` timed out after {timeout}s"
                            )
                        if not sel.select(left):
                            continue
                        data = os.read(fd, min(self._EXEC_CAPPED_CHUNK, max_bytes - size + 1))
                        if not data:
                            break
                        size += len(data)
                        if size > max_bytes:
                            raise IncusError(
                                f"`incus {_render_args(args)}` output exceeded {max_bytes} bytes"
                            )
                        chunks.append(data)
                left = None if deadline is None else max(deadline - time.monotonic(), 0.0)
                try:
                    returncode = proc.wait(timeout=left)
                except subprocess.TimeoutExpired as e:
                    raise IncusTimeoutError(
                        f"`incus {_render_args(args)}` timed out after {timeout}s"
                    ) from e
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
            if returncode != 0:
                stderr.seek(0)
                detail = stderr.read(self._EXEC_CAPPED_CHUNK).decode(errors="replace").strip()
                raise IncusError(
                    f"`incus {_render_args(args)}` failed (exit {returncode}): {detail}"
                )
        return b"".join(chunks)

    # How long `exec_lines` lets an abandoned command act on SIGTERM before
    # killing it.
    _EXEC_LINES_TERM_GRACE = 3

    def exec_lines(self, name: str, cmd: list[str]) -> Generator[str, None, None]:
        """Run a command inside the container, yielding stdout lines as they arrive.

        For long commands whose progress the caller shows (the registry cache
        scan): ``exec`` returns only once everything is done. Lines come
        without their trailing newline. A non-zero exit raises ``IncusError``
        with the command's stderr once stdout is exhausted.

        Closing the generator early — the caller stopped reading, or Ctrl+C
        interrupted it — terminates the ``incus`` client (killing it if it has
        not exited within ``_EXEC_LINES_TERM_GRACE`` seconds); the remote
        command then dies of the forwarded signal, or of SIGPIPE on its next
        write. stderr goes to a temporary file rather than a pipe: a
        chatty command could otherwise fill the pipe and block while we are
        reading stdout.
        """
        args = self._exec_args(name, cmd, uid=None, gid=None, cwd=None, env=None, init_groups=False)
        if self.dry_run:
            return
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stderr:
            try:
                proc = subprocess.Popen(
                    [self.binary, *args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=stderr,
                    text=True,
                    errors="replace",
                )
            except FileNotFoundError as e:
                raise _missing_binary_error(self.binary) from e
            assert proc.stdout is not None  # stdout=PIPE
            try:
                for line in proc.stdout:
                    yield line.rstrip("\n")
                returncode = proc.wait()
            finally:
                if proc.poll() is None:
                    # SIGTERM first: the incus client forwards it to the remote
                    # command, which a SIGKILLed client cannot do.
                    proc.terminate()
                    try:
                        proc.wait(timeout=self._EXEC_LINES_TERM_GRACE)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                proc.stdout.close()
            if returncode != 0:
                stderr.seek(0)
                detail = stderr.read().strip()
                raise IncusError(
                    f"`incus {_render_args(args)}` failed (exit {returncode}): {detail}"
                )

    def exec_interactive(
        self,
        name: str,
        cmd: list[str],
        *,
        uid: int | None = None,
        gid: int | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        init_groups: bool = False,
    ) -> int:
        """Run an interactive command (no stdout capture). Returns exit code.

        ``uid``/``gid``/``cwd``/``env`` map to ``incus exec
        --user/--group/--cwd/--env``. Using these instead of wrapping the
        command in ``sudo`` keeps the env vars Incus injects from the base
        profile (``environment.X``) reachable to the launched shell —
        ``sudo -i`` would otherwise wipe everything not in ``env_keep``.
        Note that ``--user UID`` does NOT read ``/etc/passwd`` to derive
        ``HOME``, so callers that need it must pass it via ``env``.

        Set ``init_groups`` to load the user's supplementary groups (see
        ``_exec_args``) — required for group-based access (kvm, docker, …)
        from interactive sessions.
        """
        args = self._exec_args(
            name, cmd, uid=uid, gid=gid, cwd=cwd, env=env, init_groups=init_groups
        )
        full = [self.binary, *args]
        if self.dry_run:
            return 0
        try:
            return subprocess.run(full, check=False).returncode
        except FileNotFoundError as e:
            raise _missing_binary_error(self.binary) from e

    # ---- Profiles -----------------------------------------------------------

    def profile_list(self) -> list[str]:
        """Names of every profile known to the daemon."""
        result = self._run(["profile", "list", "--format", "json"], check=True)
        profiles = json.loads(result.stdout) if result.stdout else []
        return [profile["name"] for profile in profiles]

    def profile_create(self, name: str) -> None:
        self._run(["profile", "create", name])

    def profile_delete(self, name: str) -> None:
        self._run(["profile", "delete", name])

    def profile_exists(self, name: str) -> bool:
        result = self._run(["profile", "list", "--format", "json"], check=True)
        profiles = json.loads(result.stdout) if result.stdout else []
        return any(p["name"] == name for p in profiles)

    def profile_set_yaml(self, name: str, yaml_content: str) -> None:
        """Replace a profile's content with the given YAML string."""
        cmd = [self.binary, "profile", "edit", name]
        if self.dry_run:
            return
        try:
            result = subprocess.run(
                cmd,
                input=yaml_content,
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as e:
            raise _missing_binary_error(self.binary) from e
        if result.returncode != 0:
            raise IncusError(f"`incus profile edit {name}` failed: {result.stderr.strip()}")

    # `incus profile assign` changed shape in Incus 7.3. Up to 7.2 it took the
    # profiles as ONE comma-joined argument (upstream: `checkArgs(cmd, args, 2, 2)`
    # plus `strings.Split(args[1], ",")` in 6.x, `u.Profile.List(1, ",")` in
    # 7.0-7.2); 7.3 dropped the separator (`u.Profile.List(1)`) and takes them as
    # separate arguments. Either form fails on the other side of that line: a
    # comma list on 7.3+ is read as one literal profile name ("Profile not
    # found"), and extra positional args on <= 7.2 are rejected outright
    # ("Invalid number of arguments").
    _PROFILE_ASSIGN_VARIADIC_SINCE = (7, 3)

    def profile_config_get(self, name: str, key: str) -> str | None:
        """Return one `config` key of a profile, or None when it is unset.

        Read out of `profile show` rather than `incus profile get`: the
        latter prints an empty line and exits 0 both for an unset key and
        for a key set to the empty string, and the caller here has to tell
        those apart (an explicitly set value is never overwritten).
        """
        parsed = yaml.safe_load(self.profile_show(name)) or {}
        value = (parsed.get("config") or {}).get(key)
        return None if value is None else str(value)

    def profile_config_set(self, name: str, key: str, value: str) -> None:
        """Set a single `config` key on a profile, leaving the rest as-is."""
        self._run(["profile", "set", name, key, value])

    def profile_assign(self, container: str, profiles: list[str]) -> None:
        self._run_retrying_on_etag(
            ["profile", "assign", container, *self._profile_assign_args(profiles)]
        )

    def _profile_assign_args(self, profiles: list[str]) -> list[str]:
        """Render `profiles` in the syntax this `incus` client understands."""
        # A single profile is spelled identically either way, so that call
        # never pays for the version probe.
        if len(profiles) == 1:
            return list(profiles)
        version = self.client_version()
        # Unknown version → the comma-joined form. It is correct on the 6.0 LTS
        # series that docs/installation.md documents as the supported floor, and
        # was correct on every release up to 7.2, so an unrecognised client (a
        # source build with no version stamp, a wrapper script named `incus` on
        # PATH, a reworded `--version` output) degrades to the syntax with the
        # widest support rather than the newest one.
        if version is not None and version >= self._PROFILE_ASSIGN_VARIADIC_SINCE:
            return list(profiles)
        return [",".join(profiles)]

    def profile_show(self, name: str) -> str:
        """Return the profile's current state as YAML (raw stdout)."""
        result = self._run(["profile", "show", name])
        return result.stdout

    # ---- Container config ---------------------------------------------------

    def config_set(self, name: str, key: str, value: str) -> None:
        self._run_retrying_on_etag(["config", "set", name, key, value])

    def config_get(self, name: str, key: str) -> str | None:
        """Return the value of a container config key, or None if unset.

        Returns None when the key is unset (Incus prints an empty line on
        stdout) or when the command exits non-zero. Used by `jailbee git fetch` to
        read ``user.jailbee.branch`` persisted at container creation.
        """
        result = self._run(["config", "get", name, key], check=False)
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def config_get_checked(self, name: str, key: str) -> str | None:
        """Return a config value or None when unset; propagate command failures."""
        result = self._run(["config", "get", name, key])
        return result.stdout.strip() or None

    def config_device_get(self, name: str, device: str, key: str) -> str | None:
        """Return one key of an instance-local device, or None.

        None when the device (or the key) is absent — Incus exits non-zero —
        or the value is empty. Mirrors `config_get`.
        """
        result = self._run(["config", "device", "get", name, device, key], check=False)
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def config_show(self, name: str, *, expanded: bool = False) -> str:
        """Return an instance's config YAML, optionally including profile devices."""
        args = ["config", "show", name]
        if expanded:
            args.append("--expanded")
        return self._run(args).stdout

    def config_unset(self, name: str, key: str) -> None:
        """Remove a container config key. Idempotent — unsetting an absent
        key is a no-op (Incus prints `Error: Config option not found` to
        stderr and exits non-zero, which we swallow).
        """
        self._run(["config", "unset", name, key], check=False)

    def config_unset_checked(self, name: str, key: str) -> None:
        """Clear a label idempotently, retrying conflicts and surfacing failures."""
        try:
            self._run_retrying_on_etag(["config", "unset", name, key])
        except IncusError as error:
            # Older Incus says "Config option not found"; 6.x says
            # "Can't unset key '<key>', it's not currently set".
            message = str(error)
            if message.endswith(": Error: Config option not found") or message.endswith(
                "it's not currently set"
            ):
                return
            raise

    def config_device_add(
        self,
        name: str,
        device_name: str,
        device_type: str,
        properties: dict[str, str],
    ) -> None:
        args = ["config", "device", "add", name, device_name, device_type]
        for k, v in properties.items():
            args.append(f"{k}={v}")
        self._run_retrying_on_busy(args)

    def config_device_override(
        self,
        name: str,
        device_name: str,
        properties: dict[str, str],
    ) -> None:
        """Copy a profile-inherited device onto the instance, with overrides.

        Fails when the instance already has a local device of this name —
        use `config_device_set` for that case.
        """
        args = ["config", "device", "override", name, device_name]
        for k, v in properties.items():
            args.append(f"{k}={v}")
        self._run_retrying_on_etag(args)

    def config_device_set(
        self,
        name: str,
        device_name: str,
        properties: dict[str, str],
    ) -> None:
        """Update keys on an instance-local device."""
        args = ["config", "device", "set", name, device_name]
        for k, v in properties.items():
            args.append(f"{k}={v}")
        self._run_retrying_on_etag(args)

    def config_device_remove(
        self,
        name: str,
        device_name: str,
        *,
        missing_ok: bool = False,
        project: str | None = None,
    ) -> None:
        """Remove an instance-local device (of ``project``, default the current one).

        ``missing_ok=True`` swallows the failure when there is no such local
        device, mirroring `config_unset`. Callers that re-materialise derived
        state want removal to be idempotent.
        """
        args = ["config", "device", "remove", name, device_name]
        if project is not None:
            args += ["--project", project]
        if missing_ok:
            # Keep check=True so busy/ETag failures are retried before the
            # legacy best-effort removal suppresses other failures. Busy
            # expiry is never success: the device may still be attached.
            try:
                self._run_retrying_on_busy(args)
            except IncusError as exc:
                if is_busy_operation(exc):
                    raise
            return
        self._run_retrying_on_busy(args)

    def current_project(self) -> str:
        """Return the CLI's active project (including environment overrides)."""
        return self._run(["project", "get-current"]).stdout.strip()

    # ---- Snapshots ----------------------------------------------------------

    # Operands follow `--` so a tag that looks like an option (`--help`) is
    # never parsed by incus as a flag.
    def snapshot_create(self, name: str, snap: str) -> None:
        self._run(["snapshot", "create", "--", name, snap])

    def snapshot_restore(self, name: str, snap: str) -> None:
        self._run(["snapshot", "restore", "--", name, snap])

    def snapshot_delete(self, name: str, snap: str) -> None:
        self._run(["snapshot", "delete", "--", name, snap])

    def snapshot_list(self, name: str, *, timeout: int | None = None) -> list[dict[str, Any]]:
        result = self._run(["snapshot", "list", name, "--format", "json"], timeout=timeout)
        return json.loads(result.stdout) if result.stdout else []

    # ---- Networks / ACLs ----------------------------------------------------

    def network_acl_create(self, name: str) -> None:
        self._run(["network", "acl", "create", name])

    def network_acl_delete(self, name: str) -> None:
        self._run(["network", "acl", "delete", name])

    def network_acl_set_yaml(self, name: str, yaml_content: str) -> None:
        cmd = [self.binary, "network", "acl", "edit", name]
        if self.dry_run:
            return
        try:
            result = subprocess.run(
                cmd,
                input=yaml_content,
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as e:
            raise _missing_binary_error(self.binary) from e
        if result.returncode != 0:
            raise IncusError(f"`incus network acl edit {name}` failed: {result.stderr.strip()}")

    def network_acl_list(self) -> list[str]:
        """Names of every network ACL known to the daemon."""
        result = self._run(["network", "acl", "list", "--format", "json"])
        acls = json.loads(result.stdout) if result.stdout else []
        return [a["name"] for a in acls]

    def network_acl_exists(self, name: str) -> bool:
        """Return True if the network ACL ``name`` exists.

        Asks for the one ACL, never the list: `network acl list` computes every
        ACL's used-by set across all instances and took 1-4 s per call on a
        19-instance host, while `show` answers in ~20 ms — and a single work
        network switch makes about ten of these checks. Only Incus's own
        not-found answer means absent; any other failure raises, so a daemon
        error is never mistaken for a missing ACL.
        """
        if self.dry_run:
            return False  # what the list-based check answered under dry-run
        result = self._run(["network", "acl", "show", name], check=False)
        if result.returncode == 0:
            return True
        if "not found" in (result.stderr or "").lower():
            return False
        raise IncusError(
            f"`incus network acl show {name}` failed (exit {result.returncode}): "
            f"{(result.stderr or '').strip()}"
        )

    def network_acl_show(self, name: str) -> str:
        """Return the ACL's current state as YAML (raw stdout)."""
        result = self._run(["network", "acl", "show", name])
        return result.stdout

    def network_acl_used_by(self, name: str) -> list[str]:
        """Return API paths of networks referencing this ACL."""
        parsed = yaml.safe_load(self.network_acl_show(name)) or {}
        return [str(item) for item in parsed.get("used_by") or []]

    def network_get(self, name: str, key: str) -> str:
        """Get a single network config key. Returns empty string if unset."""
        result = self._run(["network", "get", name, key])
        return result.stdout.strip()

    def network_leases(self, name: str) -> list[dict[str, Any]]:
        """Return DHCP leases reported for a managed network."""
        result = self._run(["network", "list-leases", name, "--format", "json"])
        leases = json.loads(result.stdout) if result.stdout else []
        return [lease for lease in leases if isinstance(lease, dict)]

    def network_set(self, name: str, key: str, value: str) -> None:
        """Set a single network config key."""
        self._run(["network", "set", name, key, value])

    def network_exists(self, name: str) -> bool:
        """Return True if a managed network with this name exists."""
        result = self._run(["network", "list", "--format", "json"])
        nets = json.loads(result.stdout) if result.stdout else []
        return any(n["name"] == name for n in nets)

    def network_type(self, name: str) -> str | None:
        """Return a network's Incus type (for example, ``bridge``)."""
        result = self._run(["network", "list", "--format", "json"])
        nets = json.loads(result.stdout) if result.stdout else []
        for network in nets:
            if network["name"] == name:
                network_type = network.get("type")
                return network_type if isinstance(network_type, str) else None
        return None

    def network_create(self, name: str, network_type: str = "bridge") -> None:
        """Create a managed Incus network. Caller ensures idempotency."""
        self._run(["network", "create", name, f"--type={network_type}"])

    def network_rename(self, old: str, new: str) -> None:
        """Rename a managed network.

        Incus refuses while the network is in use by any instance or profile,
        surfacing as `IncusError`; callers are expected to have checked.
        """
        self._run(["network", "rename", old, new])

    def network_delete(self, name: str) -> None:
        """Delete a managed network.

        Like `network_rename`, Incus refuses while the network is in use by
        any instance or profile — check `network_used_by` first if you need
        to report *what* is holding it rather than an `IncusError`.
        """
        self._run(["network", "delete", name])

    def network_used_by(self, name: str) -> list[str]:
        """Return the API paths of the objects referencing this network.

        Entries look like ``/1.0/instances/app-feat`` and
        ``/1.0/profiles/app-net-loose`` (possibly with a ``?project=`` query).
        An unknown network reports no users rather than raising, so callers
        can treat "gone" and "unused" alike.
        """
        result = self._run(["network", "list", "--format", "json"])
        nets = json.loads(result.stdout) if result.stdout else []
        for net in nets:
            if net["name"] == name:
                return [str(u) for u in net.get("used_by") or []]
        return []

    # ---- Images -------------------------------------------------------------

    def launch(
        self,
        image: str,
        container_name: str,
        *,
        config: dict[str, str] | None = None,
        network: str | None = None,
        storage_pool: str | None = None,
    ) -> None:
        """Launch a container from `image` named `container_name`.

        Optional `storage_pool` puts its root disk on that pool (``-s``); None
        leaves the pool to the profile.

        Optional `config` becomes one or more ``-c key=value`` flags, e.g.
        ``config={"security.nesting": "true"}`` is required for systemd-networkd
        to start: on Ubuntu 24.04+ hosts that set
        ``kernel.apparmor_restrict_unprivileged_userns=1``, the unprivileged
        user namespace systemd (>=256) needs for nested workloads and for
        services using ``DynamicUser=``/``PrivateUsers=`` is otherwise blocked.

        Optional `network` overrides the default profile's network (passed
        as ``--network <name>``). Used by `jailbee base build` to attach the
        build container to ``jailbee-loose`` — the default ``incusbr0`` bridge
        carries a strict egress ACL that would block ``archive.ubuntu.com``
        and other distro repos.
        """
        args = ["launch", image, container_name]
        if network:
            args += ["--network", network]
        if storage_pool:
            args += ["-s", storage_pool]
        if config:
            for key, value in config.items():
                args += ["-c", f"{key}={value}"]
        self._run(args)

    def publish(self, container_name: str, alias: str) -> None:
        self._run(["publish", container_name, "--alias", alias])

    def image_alias_rename(self, old_alias: str, new_alias: str) -> None:
        """Rename an image alias (e.g. archive `gisgro-base` as `gisgro-base-YYYY-MM-DD`)."""
        self._run(["image", "alias", "rename", old_alias, new_alias])

    def image_alias_delete(self, alias: str) -> None:
        """Delete an image alias (the underlying image stays unless it had no other refs)."""
        self._run(["image", "alias", "delete", alias])

    def list_images(self) -> list[dict[str, Any]]:
        """Return `incus image list --format json` parsed into a list of dicts."""
        result = self._run(["image", "list", "--format", "json"])
        images: list[dict[str, Any]] = json.loads(result.stdout) if result.stdout else []
        return images

    def list_storage_pools(self) -> list[dict[str, Any]]:
        """Return `incus storage list --format json` parsed into a list of dicts.

        Each entry carries at least ``name``, ``driver`` and ``config`` (whose
        ``source`` is the on-disk root for a ``dir`` pool). Used by disk-usage
        to measure containers on the pool's real path rather than the symlink
        farm under ``/var/lib/incus/containers``.
        """
        result = self._run(["storage", "list", "--format", "json"])
        pools: list[dict[str, Any]] = json.loads(result.stdout) if result.stdout else []
        return pools

    def storage_pool_resources(self, pool: str, *, timeout: int | None = None) -> dict[str, Any]:
        """Return the daemon's ``/1.0/storage-pools/<pool>/resources`` document parsed.

        ``space`` carries ``used`` and ``total`` in bytes. Read through the
        API (``incus query``) rather than ``incus storage info`` so the
        figures are structured and need no text parsing.
        """
        result = self._run(["query", f"/1.0/storage-pools/{pool}/resources"], timeout=timeout)
        resources: dict[str, Any] = json.loads(result.stdout) if result.stdout else {}
        return resources

    def storage_volume_exists(self, pool: str, name: str) -> bool:
        """Whether custom volume `name` exists in `pool`."""
        result = self._run(["storage", "volume", "list", pool, "--format", "json"])
        volumes: list[dict[str, Any]] = json.loads(result.stdout) if result.stdout else []
        return any(v.get("type") == "custom" and v.get("name") == name for v in volumes)

    def storage_volume_create(self, pool: str, name: str) -> None:
        self._run(["storage", "volume", "create", pool, name])

    def storage_volume_delete(self, pool: str, name: str) -> None:
        self._run(["storage", "volume", "delete", pool, name])

    def image_delete(self, ref: str) -> None:
        """Delete an image by alias or fingerprint (removes the image and its
        aliases). Raises IncusError if the image is still in use by a container."""
        self._run(["image", "delete", ref])

    def image_exists(self, alias: str) -> bool:
        return any(
            any(a.get("name") == alias for a in img.get("aliases", []))
            for img in self.list_images()
        )
