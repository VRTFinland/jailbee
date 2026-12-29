"""tmux session management inside containers.

All operations route through ``Incus.exec`` so the module is unit-testable
with a mocked ``Incus`` instance. The session ``autostart`` is created on
demand and shared across all autostart steps for a container.
"""

from __future__ import annotations

import itertools
import os
import re
import shlex
import time
from collections.abc import Sequence
from dataclasses import dataclass

from jailbee.config import CONTAINER_USERNAME
from jailbee.incus import Incus, IncusError

SESSION_NAME = "autostart"
SENTINEL_DIR = "/tmp/.jailbee"
BACKGROUND_PROBE_SEC = 2
STEP_REMAIN_ON_EXIT = "failed"
"""Keep a step's window after it exits only when the step failed (tmux >= 3.2)."""

_WINDOW_NAME_SAFE = re.compile(r"[^A-Za-z0-9_-]")
_sig_counter = itertools.count()


class TmuxStepError(RuntimeError):
    """A tmux-run step failed. Carries structured fields so callers can
    render a friendly message without parsing the str() form.

    ``reason`` is one of:
      - ``"exit"``       — step finished with non-zero ``exit_code``
      - ``"timeout"``    — ``timeout`` seconds elapsed before exit
      - ``"crashed"``    — tmux died / sentinel file missing
      - ``"died_early"`` — background step exited within the probe window
    """

    def __init__(
        self,
        message: str,
        *,
        step_name: str,
        reason: str,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.step_name = step_name
        self.reason = reason
        self.exit_code = exit_code


def runuser(tmux_cmd: str) -> list[str]:
    """Wrap a shell command to run as the container user.

    Uses ``bash -lc`` (login shell) so the user's PATH additions from
    ``~/.profile`` (pnpm, nvm, etc.) are loaded — both for the initial
    tmux server start and for any tmux command we issue afterwards.
    """
    return ["runuser", "-u", CONTAINER_USERNAME, "--", "bash", "-lc", tmux_cmd]


def ensure_session(incus: Incus, container: str, start_dir: str | None = None) -> None:
    """Create the autostart tmux session if it doesn't exist.

    Idempotent. Also ensures the sentinel directory exists.

    ``remain-on-exit`` is deliberately left at its default here, and reset to
    it when the session already exists. It used to be set globally to ``on``,
    which kept *every* exited window in the list as ``[dead]`` — including the
    ones the user opens themselves, so quitting a shell or an agent left
    litter nobody could clear except by hand. Step windows now opt in per
    window instead (see :func:`_new_window`).

    ``start_dir``, if given, is passed via ``-c`` so window 0 (the empty
    shell users see when attaching) opens there. Autostart steps set
    their own ``cwd`` per window and are unaffected.
    """
    try:
        # The trailing group heals a session an older jailbee created: the
        # server-wide `remain-on-exit on` it set outlives every upgrade for as
        # long as the container keeps running, so without this the dead
        # windows stay until the next restart. Folded into the probe to keep
        # this one `incus exec`, and its failure swallowed so a tmux that
        # dislikes the reset cannot turn a live session into a missing one.
        incus.exec(
            container,
            runuser(
                f"tmux has-session -t {SESSION_NAME} && "
                f"(tmux set-option -gu remain-on-exit || true)"
            ),
        )
        return
    except IncusError:
        pass  # session missing — create it

    incus.exec(container, runuser(f"mkdir -p {SENTINEL_DIR}"))
    new_session = f"tmux new-session -d -s {SESSION_NAME} -x 200 -y 50"
    if start_dir is not None:
        new_session += f" -c {shlex.quote(start_dir)}"
    try:
        incus.exec(container, runuser(new_session))
    except IncusError as new_err:
        # Concurrent-creation race: a background `jailbee new` autostart can create
        # the session between our has-session check above and this new-session
        # call, so tmux reports "duplicate session". Tolerate it iff the session
        # now exists; otherwise the creation genuinely failed and the
        # original error must surface.
        try:
            incus.exec(container, runuser(f"tmux has-session -t {SESSION_NAME}"))
        except IncusError:
            raise new_err from None
        return


_TERMINAL_MARKER = "@jailbee-terminal"

_TERMINAL_FEATURES = (
    "tmux set -g allow-passthrough on; "
    "tmux set -as terminal-features ',xterm-ghostty:RGB:hyperlinks'; "
    "tmux set -as terminal-features ',xterm-kitty:RGB:hyperlinks'; "
    "tmux set -ga update-environment COLORTERM; "
    "tmux set -ga update-environment TERM_PROGRAM; "
    "tmux set -ga update-environment TERM_PROGRAM_VERSION; "
    f"tmux set -g {_TERMINAL_MARKER} 1"
)


def enable_terminal_features(incus: Incus, container: str) -> None:
    """Let the host terminal's own features through tmux; once per tmux server.

    ``allow-passthrough`` lets image protocols (kitty graphics, sixel
    wrappers, ...) reach the terminal; Ghostty and kitty are told they do
    truecolor and hyperlinks, which their terminfo entries do not say;
    ``update-environment`` hands the host's colour hints to new windows. A
    marker option on the server keeps a second attach from appending the same
    entries again. Best-effort: a tmux older than the options (3.3) must not
    block the attach.
    """
    try:
        incus.exec(
            container,
            runuser(
                f"tmux show-options -gqv {_TERMINAL_MARKER} | grep -q . || "
                f"{{ {_TERMINAL_FEATURES}; }}"
            ),
        )
    except IncusError:
        pass


def kill_window(incus: Incus, container: str, window: str, *, checked: bool = False) -> None:
    """Kill a window by name. Ignores 'no such window' errors.

    Every window target in this module is `<session>:=<name>`: the `=` makes
    tmux match the name exactly. A bare name falls back to a prefix match, so
    with no `claude` window yet, `kill-window -t autostart:claude` killed a
    running `claude-jb` (agent windows are named after the agent).
    """
    if checked:
        # Check absence inside the container so a transport failure is not
        # mistaken for an absent window. Exact names match launch_step targets.
        target = shlex.quote(f"{SESSION_NAME}:={window}")
        incus.exec(
            container,
            runuser(
                f"if tmux list-windows -t {SESSION_NAME} -F '#{{window_name}}' 2>/dev/null "
                f"| grep -Fxq -- {shlex.quote(window)}; then tmux kill-window -t {target}; fi"
            ),
        )
        return
    try:
        incus.exec(
            container,
            runuser(f"tmux kill-window -t {SESSION_NAME}:={window}"),
        )
    except IncusError:
        pass  # window didn't exist — fine


def has_window(incus: Incus, container: str, window: str) -> bool:
    """Whether a window of exactly this name exists; raises if the container cannot say."""
    listing = incus.exec(
        container,
        runuser(f"tmux list-windows -t {SESSION_NAME} -F '#{{window_name}}' 2>/dev/null || true"),
    )
    return window in listing.splitlines()


def select_window(incus: Incus, container: str, window: str) -> bool:
    """Select ``window`` as the active one in the autostart session.

    Returns True on success, False if the window does not exist or the
    command otherwise failed. Best-effort: callers (e.g. `jailbee tmux` with
    `claude.autostart`) use this for focus hinting and shouldn't fail
    when the target window died.
    """
    try:
        incus.exec(
            container,
            runuser(f"tmux select-window -t {SESSION_NAME}:={window}"),
        )
    except IncusError:
        return False
    return True


LANDING_OPTION = "@jailbee_window"
"""Autostart-session option holding the window id the last client was on."""

_WINDOW_ID = re.compile(r"@[0-9]+")

# Run by every grouped session whenever its current window changes, so the
# autostart session remembers it. `client-detached` would be the obvious hook,
# but `destroy-unattached` removes the grouped session before it can run.
# `run-shell` (not `set-option -F`) because only it expands `#{window_id}`
# in the grouped session's own context.
_REMEMBER_HOOK = f'run-shell -b "tmux set-option -t {SESSION_NAME} {LANDING_OPTION} #{{window_id}}"'


def landing_window(incus: Incus, container: str) -> str | None:
    """The window id a new attach should land on, or None for "no opinion".

    The remembered window (`LANDING_OPTION`) while it still exists; else,
    on a session a client attached to directly before grouped attaches
    existed, the autostart session's own current window (the one that
    client detached from). None on a session nobody has used yet — the
    caller then picks the agent window — and on any error, which only
    costs the focus hint.

    `#{session_last_attached}` is empty on a never-attached session;
    `"0"` is accepted as the same answer because not every tmux build
    leaves the format empty.
    """
    script = (
        f"w=$(tmux show-options -qv -t {SESSION_NAME} {LANDING_OPTION}); "
        f'if [ -n "$w" ] && tmux list-windows -t {SESSION_NAME} -F "#{{window_id}}" '
        f'| grep -Fxq -- "$w"; then printf %s "$w"; exit 0; fi; '
        f"a=$(tmux display-message -p -t {SESSION_NAME} '#{{session_last_attached}}'); "
        f'if [ -n "$a" ] && [ "$a" != 0 ]; then '
        f"tmux display-message -p -t {SESSION_NAME} '#{{window_id}}'; fi"
    )
    try:
        out = incus.exec(container, runuser(script))
    except IncusError:
        return None
    window = out.strip() if isinstance(out, str) else ""
    return window if _WINDOW_ID.fullmatch(window) else None


def grouped_attach_argv(window: str | None, repo_dir: str) -> list[str]:
    """`tmux` argv that attaches through a new session grouped with autostart.

    Each attach gets its own session sharing the autostart windows, so
    two clients (the dashboard and a terminal, say) each keep their own
    current window instead of dragging each other along. The grouped
    session is destroyed when its client detaches, so none accumulate.
    A new grouped session starts on window 0, hence the explicit
    `select-window` last, after the hook is in place to record it.
    """
    argv = [
        "tmux",
        "new-session",
        "-t",
        SESSION_NAME,
        "-c",
        repo_dir,
        ";",
        "set-option",
        "destroy-unattached",
        "on",
        ";",
        "set-hook",
        "session-window-changed",
        _REMEMBER_HOOK,
    ]
    if window is not None:
        argv += [";", "select-window", "-t", window]
    return argv


def set_server_environment(incus: Incus, container: str, env: dict[str, str | None]) -> None:
    """Copy ``env`` into the global environment of a running tmux server.

    A tmux window inherits the server's environment, and the server keeps the
    one it was started with, so a change to the container's ``environment.*``
    config never reaches a window opened afterwards. ``None`` removes the key.
    Best-effort and one ``incus exec``: no server (or no running container)
    leaves nothing stale to fix. Shells already open keep their old values.
    """
    if not env:
        return
    commands = ["tmux list-sessions >/dev/null 2>&1 || exit 0"]
    for key, value in env.items():
        if value is None:
            commands.append(f"tmux set-environment -gu {key}")
        else:
            commands.append(f"tmux set-environment -g {key} {shlex.quote(value)}")
    try:
        incus.exec(container, runuser("; ".join(commands)))
    except IncusError:
        pass


def _sanitize_window_name(name: str) -> str:
    """Replace tmux-unsafe characters in a window name with underscores."""
    return _WINDOW_NAME_SAFE.sub("_", name)


def _env_flags(env: dict[str, str]) -> str:
    """Build a string of `-e KEY=VALUE` flags for tmux new-window."""
    parts = []
    for k, v in env.items():
        parts.append(f"-e {shlex.quote(f'{k}={v}')}")
    return " ".join(parts)


def _new_window(incus: Incus, container: str, window: str, shell_cmd: str, env_flags: str) -> None:
    """Create one detached tmux window running ``shell_cmd`` in a login shell.

    ``-d`` is what keeps the window out of the way: without it tmux makes
    every new window the session's current one, so a run that starts steps
    while somebody is attached with `jailbee tmux` yanked their view to each
    step in turn. Focus is chosen explicitly instead — `_attach_tmux` calls
    :func:`select_window` on the agent window before it attaches.

    ``remain-on-exit`` is then scoped to this window alone, and only to a
    failing exit: a step that fails keeps its output on screen to be read,
    while a step that succeeds closes and leaves the window list clean.
    Setting it per window rather than globally is what keeps the user's own
    windows out of it — theirs close whatever they exit with.

    Both run in one ``incus exec``: the window creation still decides the
    call's fate, while the option is set in a group whose failure is
    swallowed, so a tmux older than 3.2 (which has no ``failed`` value)
    gets a plain window instead of a failed step.
    """
    inner = f"bash -lc {shlex.quote(shell_cmd)}"
    new_window = (
        f"tmux new-window -d -t {SESSION_NAME}: -n {window} {env_flags} {shlex.quote(inner)}"
    )
    set_remain = (
        f"tmux set-option -w -t {SESSION_NAME}:={window} remain-on-exit {STEP_REMAIN_ON_EXIT}"
    )
    incus.exec(container, runuser(f"{new_window} && ({set_remain} || true)"))


def respawn_pane(
    incus: Incus, container: str, pane: str, command: str, env: dict[str, str], cwd: str
) -> None:
    """Replace a pane's process without changing its window or attached view."""
    inner = f"bash -lc {shlex.quote(command.strip())}"
    cmd = (
        f"tmux respawn-pane -k -t {shlex.quote(pane)} -c {shlex.quote(cwd)} "
        f"{_env_flags(env)} {shlex.quote(inner)}"
    )
    incus.exec(container, runuser(cmd))


def open_window(
    incus: Incus, container: str, base: str, command: str, env: dict[str, str], cwd: str
) -> str:
    """Start ``command`` in a new detached window and return its name.

    Unlike :func:`run_step` this never replaces a window: the name is ``base``
    or, when taken, ``base-2``, ``base-3`` … so a running agent is left alone.
    """
    base = _sanitize_window_name(base)
    listing = incus.exec(
        container,
        runuser(f"tmux list-windows -t {SESSION_NAME} -F '#{{window_name}}' 2>/dev/null || true"),
    )
    taken = set(listing.split())
    window = base
    n = 2
    while window in taken:
        window = f"{base}-{n}"
        n += 1
    shell_cmd = f"cd {shlex.quote(cwd)} && {command.strip()}"
    _new_window(incus, container, window, shell_cmd, _env_flags(env))
    return window


def run_step(
    incus: Incus,
    container: str,
    *,
    name: str,
    command: str,
    env: dict[str, str],
    cwd: str,
    background: bool,
    timeout: int,
    replace: bool = True,
) -> None:
    """Run a step in a tmux window.

    For ``background=True``, returns immediately after creating the window.
    For ``background=False``, blocks until the step exits and raises
    ``RuntimeError`` if the exit code is non-zero or the step times out.

    ``command`` is stripped before it is composed into the surrounding shell
    line. Both paths append to it (``; rc=$?; …`` in the sync path), so a
    trailing newline — which YAML's ``run: |`` block scalar always produces,
    and which ``AutostartStep.run`` does not strip — would start the
    continuation on a fresh line and make the whole line a bash syntax error.
    The sync path would then never write its sentinel and the caller would
    block on ``tmux wait-for`` for the full timeout.
    """
    command = command.strip()
    window = _sanitize_window_name(name)
    if replace:
        kill_window(incus, container, window)
    else:
        listing = incus.exec(
            container,
            runuser(f"tmux list-windows -t {SESSION_NAME} -F '#{{window_name}}'"),
        )
        taken = set(listing.splitlines())
        base = window
        suffix = 2
        while window in taken:
            window = f"{base}-{suffix}"
            suffix += 1
    env_flags = _env_flags(env)

    if background:
        probe_sig = f"bg_{window}_{os.getpid()}_{next(_sig_counter)}"
        shell_cmd = (
            f"trap 'tmux wait-for -S {shlex.quote(probe_sig)}' EXIT; "
            f"cd {shlex.quote(cwd)} && {command}"
        )
        from jailbee.autostart import AutostartCancelledError

        try:
            _new_window(incus, container, window, shell_cmd, env_flags)
            # Probe early failure before acknowledging the restored session.
            try:
                incus.exec(
                    container,
                    runuser(
                        f"timeout {BACKGROUND_PROBE_SEC} tmux wait-for {shlex.quote(probe_sig)}"
                    ),
                )
            except IncusError:
                return  # timeout — still alive after probe
        except AutostartCancelledError:
            if not replace:
                interrupt_window(incus, container, window)
            raise
        raise TmuxStepError(
            f"background step '{name}' died within "
            f"{BACKGROUND_PROBE_SEC}s — check `jailbee tmux <container>`",
            step_name=name,
            reason="died_early",
        )

    # sync path
    sig = f"step_{window}_{os.getpid()}_{next(_sig_counter)}"
    sentinel = f"{SENTINEL_DIR}/{sig}.exit"
    shell_cmd = (
        f"cd {shlex.quote(cwd)} && {command}; "
        f"rc=$?; echo $rc > {shlex.quote(sentinel)}; "
        f"tmux wait-for -S {shlex.quote(sig)}; exit $rc"
    )
    _new_window(incus, container, window, shell_cmd, env_flags)

    try:
        incus.exec(
            container,
            runuser(f"timeout {timeout} tmux wait-for {shlex.quote(sig)}"),
        )
    except IncusError:
        interrupt_window(incus, container, window)
        raise TmuxStepError(
            f"step '{name}' timed out after {timeout}s",
            step_name=name,
            reason="timeout",
        ) from None

    exit_text = incus.exec(
        container,
        runuser(f"cat {shlex.quote(sentinel)} 2>/dev/null || true"),
    ).strip()
    incus.exec(container, runuser(f"rm -f {shlex.quote(sentinel)}"))

    if not exit_text:
        raise TmuxStepError(
            f"step '{name}' exit code missing — tmux likely crashed",
            step_name=name,
            reason="crashed",
        )
    rc = int(exit_text)
    if rc != 0:
        raise TmuxStepError(
            f"step '{name}' exit code {rc}",
            step_name=name,
            reason="exit",
            exit_code=rc,
        )


@dataclass(frozen=True)
class StepHandle:
    """A step that has been started in a window and not yet reaped.

    ``deadline`` is a ``time.monotonic()`` stamp: timeouts are tracked on
    the host because a stage runs several steps at once and the
    ``timeout N tmux wait-for`` trick only serves one channel at a time.
    """

    name: str
    window: str
    sentinel: str
    background: bool
    deadline: float


def launch_step(
    incus: Incus,
    container: str,
    *,
    name: str,
    command: str,
    env: dict[str, str],
    cwd: str,
    background: bool,
    timeout: int,
) -> StepHandle:
    """Start a step in its own window and return without waiting.

    The non-blocking half of :func:`run_step`, for stages that run several
    chains at once. ``background=True`` keeps the early-death probe, so a
    step that exits inside ``BACKGROUND_PROBE_SEC`` still raises rather
    than being silently reported as a running service.
    """
    command = command.strip()
    window = _sanitize_window_name(name)
    kill_window(incus, container, window)
    env_flags = _env_flags(env)

    if background:
        probe_sig = f"bg_{window}_{os.getpid()}_{next(_sig_counter)}"
        shell_cmd = (
            f"trap 'tmux wait-for -S {shlex.quote(probe_sig)}' EXIT; "
            f"cd {shlex.quote(cwd)} && {command}"
        )
        _new_window(incus, container, window, shell_cmd, env_flags)
        try:
            incus.exec(
                container,
                runuser(f"timeout {BACKGROUND_PROBE_SEC} tmux wait-for {shlex.quote(probe_sig)}"),
            )
        except IncusError:
            return StepHandle(name=name, window=window, sentinel="", background=True, deadline=0.0)
        raise TmuxStepError(
            f"background step '{name}' died within "
            f"{BACKGROUND_PROBE_SEC}s — check `jailbee tmux <container>`",
            step_name=name,
            reason="died_early",
        )

    sig = f"step_{window}_{os.getpid()}_{next(_sig_counter)}"
    sentinel = f"{SENTINEL_DIR}/{sig}.exit"
    shell_cmd = (
        f"cd {shlex.quote(cwd)} && {command}; "
        f"rc=$?; echo $rc > {shlex.quote(sentinel)}; "
        f"tmux wait-for -S {shlex.quote(sig)}; exit $rc"
    )
    _new_window(incus, container, window, shell_cmd, env_flags)
    return StepHandle(
        name=name,
        window=window,
        sentinel=sentinel,
        background=False,
        deadline=time.monotonic() + timeout,
    )


def poll_steps(incus: Incus, container: str, handles: Sequence[StepHandle]) -> dict[str, int]:
    """Reap whichever of ``handles`` have finished, as {step name: exit code}.

    One ``incus exec`` covers every pending step, so a stage's poll cost
    does not grow with its chain count. Background handles are skipped —
    they are fire-and-forget by definition.
    """
    pending = [h for h in handles if not h.background and h.sentinel]
    if not pending:
        return {}
    quoted = " ".join(shlex.quote(h.sentinel) for h in pending)
    script = (
        f'for f in {quoted}; do if [ -f "$f" ]; then echo "$f $(cat "$f")"; rm -f "$f"; fi; done'
    )
    out = incus.exec(container, runuser(script))

    by_sentinel = {h.sentinel: h for h in pending}
    done: dict[str, int] = {}
    for line in out.splitlines():
        path, _, code = line.strip().partition(" ")
        handle = by_sentinel.get(path)
        if handle is None:
            continue
        try:
            done[handle.name] = int(code)
        except ValueError:
            # Sentinel present but unreadable — tmux crashed mid-write.
            done[handle.name] = -1
    return done


def window_for(step_name: str) -> str:
    """The tmux window a step of this name runs in.

    Public because a caller with no :class:`StepHandle` sometimes has to reach
    the window anyway: the serial driver blocks inside :func:`run_step` and
    holds nothing, yet a cancelled run must still interrupt what is running
    before its stage unmounts. The name is derived, not stored, so deriving it
    the same way here is exact rather than a guess.
    """
    return _sanitize_window_name(step_name)


def interrupt_window(incus: Incus, container: str, window: str) -> None:
    """Send C-c to a window. Best-effort: a container or window that is
    already gone is not an error, and nothing waits for the command to die."""
    try:
        incus.exec(
            container,
            runuser(f"tmux send-keys -t {SESSION_NAME}:={window} C-c"),
        )
    except IncusError:
        pass


def interrupt_step(incus: Incus, container: str, handle: StepHandle) -> None:
    """Send C-c to a step's window. Best-effort, used on timeout and cancellation."""
    interrupt_window(incus, container, handle.window)
