"""Mark the processes a remote session starts, and recognise them later.

The markers are transport-neutral: a remote transport (`ssh` today, `web`
later) starts its children through `child_environment(..., transport=...)`,
and downstream checks ask these helpers instead of which transport it was.
Only the behaviour that is intrinsically SSH (waypipe, the shared RDP
display, `LESSSECURE`) keys off `is_ssh_session()`, a transport-name check.

Every child the SSH server starts (`pty.py`) gets the markers in its
environment, and so does everything that child starts in turn — dashboard
actions, console commands, background workers. A command that behaves
differently for a remote caller asks `is_restricted_session()` rather than taking
a flag, because a flag has to be threaded through every re-exec by hand and
the one that is forgotten fails open.

The marker only ever takes capability away, so a local user who sets it by
hand restricts their own session and nothing else. The SSH client cannot
remove it: client environment requests never reach the child (see
`server.handle_process`), bar the terminal's identity in
`TERMINAL_IDENTITY_ENV`.

`remote.ssh.restrict_host: false` is the one way to leave it off, and only
for a server that is not itself running inside a restricted session: a
marker already in the server's own environment is inherited, never removed,
so a server started from a restricted session cannot lift the restriction
it runs under (see `host_restricted`).

A later transport (the web server) builds its children's environment with
`child_environment(base, transport=TRANSPORT_WEB, ...)`; nothing else sets
the markers.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from jailbee.config.models_remote import RemoteConfig, RemotePolicy, RemoteTransport

TRANSPORT_SSH: RemoteTransport = "ssh"
TRANSPORT_WEB: RemoteTransport = "web"
# Set for every child of a remote transport, restricted or not. It says only
# that the person at the other end is not at this host's keyboard — which
# decides what is pointless to offer (a window on the host, the setup steps, the
# server's own working directory as a repo) rather than what is forbidden.
REMOTE_SESSION_ENV = "JAILBEE_REMOTE_SESSION"
# The name of the transport that started the session (`TRANSPORT_SSH`, ...).
REMOTE_TRANSPORT_ENV = "JAILBEE_REMOTE_TRANSPORT"
# Set only for a restricted session (`remote.<transport>.restrict_host`).
REMOTE_RESTRICTED_ENV = "JAILBEE_REMOTE_RESTRICTED"
REMOTE_EXCLUDED_REPOS_ENV = "JAILBEE_REMOTE_EXCLUDED_REPOS"
# Set (to the SSH server's port) for a child of a server whose
# `remote.ssh.rdp` is on, and only then: `child_environment` removes any value
# it inherits. It says GUI apps launched here belong on the shared RDP display
# and tells the child which port to print in the connection recipe.
# Who is at the other end: the SSH key fingerprint of the connection (set by the
# SSH server; the web transport will set its own client name). Audit records of
# actions a remote dashboard runs carry it.
REMOTE_CLIENT_ENV = "JAILBEE_REMOTE_CLIENT"
REMOTE_GUI_PORT_ENV = "JAILBEE_REMOTE_GUI_PORT"
# Set only for a child of a `waypipe ssh` session on a server whose
# `remote.ssh.waypipe` is on (`server.handle_process`); `child_environment` removes
# any inherited value. GUI apps launched here draw through the session's
# waypipe forward instead of the shared RDP screen; the compression must match
# the laptop's waypipe client, or every connection fails.
WAYPIPE_SESSION_ENV = "JAILBEE_WAYPIPE_SESSION"
WAYPIPE_COMPRESS_ENV = "JAILBEE_WAYPIPE_COMPRESS"
# Set only when the session's own command is a GUI launcher: that launch runs
# attached, so the session (and the forward) lives as long as the app.
WAYPIPE_ATTACH_ENV = "JAILBEE_WAYPIPE_ATTACH"
_WAYPIPE_ID_RE = re.compile(r"^[0-9a-f]{8}$")
# The one exception to "client environment requests never reach the child":
# the names a terminal uses to identify itself. Only the client knows which
# terminal is at the other end, and Textual decides by them — it leaves
# iTerm2's broken pixel-mouse mode off only when LC_TERMINAL/TERM_PROGRAM say
# iTerm2, which iTerm2 sends over SSH (`SendEnv LC_*`) for exactly this.
TERMINAL_IDENTITY_ENV = (
    "LC_TERMINAL",
    "LC_TERMINAL_VERSION",
    "TERM_PROGRAM",
    "TERM_PROGRAM_VERSION",
    "COLORTERM",
)
_TERMINAL_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,63}$")


@dataclass(frozen=True)
class WaypipeSession:
    """One `waypipe ssh` session: its id and the client's compression."""

    id: str
    compress: str


def child_environment(
    base: Mapping[str, str],
    *,
    transport: RemoteTransport,
    term: str | None = None,
    restricted: bool = True,
    excluded_repos: Sequence[str] = (),
    gui_port: int | None = None,
    waypipe: WaypipeSession | None = None,
    waypipe_attach: bool = False,
    terminal: Mapping[str, str] | None = None,
    client: str | None = None,
) -> dict[str, str]:
    """The environment for a child of a remote transport, built from ``base``.

    Every child carries `REMOTE_SESSION_ENV`, the ``transport`` name and the
    excluded repos; inherited values of those are replaced. A ``restricted``
    one is also marked with `REMOTE_RESTRICTED_ENV`. Over ``ssh`` it gets
    `LESSSECURE=1` too (the web transport has no terminal), so a `less` reached
    through any path — a pager, a tool's own paging — cannot start a shell
    (`!`), an editor (`v`) or a pipe (`|`) on the host. An unrestricted one
    otherwise gets ``base`` unchanged, the restriction marker included if
    ``base`` already carries it. ``gui_port`` and ``waypipe`` apply only to
    the ``ssh`` transport and are ignored for any other. ``waypipe`` marks the
    child as part of that `waypipe ssh` session; ``waypipe_attach`` adds that its own command is a
    GUI launcher. Inherited waypipe markers are always removed.
    ``terminal`` is the client's own terminal identity (`terminal_identity`);
    the server's inherited values for those names describe the wrong
    terminal and are always removed.
    """
    env = dict(base)
    for name in TERMINAL_IDENTITY_ENV:
        env.pop(name, None)
    env.update(terminal or {})
    is_ssh = transport == TRANSPORT_SSH
    env[REMOTE_SESSION_ENV] = "1"
    env[REMOTE_TRANSPORT_ENV] = transport
    env[REMOTE_EXCLUDED_REPOS_ENV] = json.dumps(list(excluded_repos))
    env.pop(REMOTE_GUI_PORT_ENV, None)
    env.pop(REMOTE_CLIENT_ENV, None)
    if client:
        env[REMOTE_CLIENT_ENV] = client
    if is_ssh and gui_port is not None:
        env[REMOTE_GUI_PORT_ENV] = str(gui_port)
    for name in (WAYPIPE_SESSION_ENV, WAYPIPE_COMPRESS_ENV, WAYPIPE_ATTACH_ENV):
        env.pop(name, None)
    if is_ssh and waypipe is not None:
        env[WAYPIPE_SESSION_ENV] = waypipe.id
        env[WAYPIPE_COMPRESS_ENV] = waypipe.compress
        if waypipe_attach:
            env[WAYPIPE_ATTACH_ENV] = "1"
    if restricted:
        env[REMOTE_RESTRICTED_ENV] = "1"
        if is_ssh:
            env["LESSSECURE"] = "1"
    if term is not None:
        env["TERM"] = term
    return env


def terminal_identity(client_env: Mapping[str, object]) -> dict[str, str]:
    """The client's `TERMINAL_IDENTITY_ENV` entries that are plain identifiers.

    Every other name, and any value that is not a short identifier, is dropped.
    """
    return {
        name: value
        for name, value in client_env.items()
        if name in TERMINAL_IDENTITY_ENV
        and isinstance(value, str)
        and _TERMINAL_VALUE_RE.fullmatch(value)
    }


def is_restricted_session(environ: Mapping[str, str] | None = None) -> bool:
    """True when this process descends from a restricted remote session.

    Any non-empty value counts: the marker fails closed.
    """
    return bool((os.environ if environ is None else environ).get(REMOTE_RESTRICTED_ENV))


def is_remote_session(environ: Mapping[str, str] | None = None) -> bool:
    """True when this process descends from any remote session, restricted or not."""
    env = os.environ if environ is None else environ
    return bool(
        env.get(REMOTE_SESSION_ENV) or env.get(REMOTE_TRANSPORT_ENV)
    ) or is_restricted_session(env)


def remote_transport(environ: Mapping[str, str] | None = None) -> RemoteTransport | None:
    """The transport that started this session, or None (unmarked, or not a known one)."""
    env = os.environ if environ is None else environ
    value = env.get(REMOTE_TRANSPORT_ENV)
    if value == TRANSPORT_SSH:
        return TRANSPORT_SSH
    if value == TRANSPORT_WEB:
        return TRANSPORT_WEB
    return None


def policy_transport(environ: Mapping[str, str] | None = None) -> RemoteTransport:
    """The transport whose `remote.<name>` policy governs this session (ssh when unmarked)."""
    return remote_transport(environ) or TRANSPORT_SSH


def remote_client(environ: Mapping[str, str] | None = None) -> str | None:
    """Who is at the other end of this remote session (its key fingerprint), or None."""
    return (os.environ if environ is None else environ).get(REMOTE_CLIENT_ENV) or None


def remote_session_policy(
    load_remote: Callable[[], RemoteConfig], environ: Mapping[str, str] | None = None
) -> RemotePolicy | None:
    """The `remote.<transport>` policy a restricted session answers to; None otherwise.

    ``load_remote`` reads the `remote` block of `global.yaml` and is called only
    for a restricted session, so an edit to it applies to the next command even
    inside a session that opened before the edit.
    """
    if not is_restricted_session(environ):
        return None
    remote = load_remote()
    return remote.web.policy if policy_transport(environ) == TRANSPORT_WEB else remote.ssh.policy


def is_ssh_session(environ: Mapping[str, str] | None = None) -> bool:
    """True when the session's transport is SSH (a transport-name check)."""
    return remote_transport(environ) == TRANSPORT_SSH


def shared_display_port(environ: Mapping[str, str] | None = None) -> int | None:
    """The SSH server port a GUI-enabled session was started under, or None."""
    value = (os.environ if environ is None else environ).get(REMOTE_GUI_PORT_ENV, "")
    return int(value) if value.isascii() and value.isdigit() else None


def is_shared_display_session(environ: Mapping[str, str] | None = None) -> bool:
    """True for an SSH session whose GUI apps belong on the shared RDP display."""
    env = os.environ if environ is None else environ
    return is_ssh_session(env) and shared_display_port(env) is not None


def waypipe_session(environ: Mapping[str, str] | None = None) -> WaypipeSession | None:
    """The `waypipe ssh` session this process belongs to, or None.

    Only inside an SSH session (the server sets the markers and strips inherited
    ones), and only for a well-formed id: the id becomes part of a unit name and
    a socket path.
    """
    env = os.environ if environ is None else environ
    if not is_ssh_session(env):
        return None
    session_id = env.get(WAYPIPE_SESSION_ENV, "")
    compress = env.get(WAYPIPE_COMPRESS_ENV, "")
    if not _WAYPIPE_ID_RE.fullmatch(session_id) or not compress:
        return None
    return WaypipeSession(id=session_id, compress=compress)


def waypipe_attach(environ: Mapping[str, str] | None = None) -> bool:
    """True when this process is a waypipe session's own GUI launch."""
    env = os.environ if environ is None else environ
    return waypipe_session(env) is not None and env.get(WAYPIPE_ATTACH_ENV) == "1"


def host_tree_refusal(action: str, hint: str | None = None) -> str:
    """Why a restricted remote session may not do ``action`` to the host tree.

    A remote session moves refs only: whatever it would put into the host's
    checked-out working tree — a repo config that decides host mounts, a
    build script, a submodule's files — the host's own tools read next.
    """
    message = (
        f"{action} would change the host's checked-out working tree, which a "
        f"remote SSH session never does."
    )
    if hint:
        message += f" {hint}"
    return message + " Run it on the host itself."


def mount_container_refusal(short: str) -> str:
    """Why a restricted remote session may not enter a mount-mode container.

    `jailbee new --mount` binds the host repo read-write, `.git` included:
    inside the container is the host's own working tree, which a remote
    session never writes (see `host_tree_refusal`).
    """
    return (
        f"'{short}' is a mount-mode container: it shares the host repo's working "
        f"tree, which a remote SSH session never reaches. Use a clone-mode "
        f"container, or enter this one on the host itself."
    )


def escalation_refusal(baseline_source: str) -> str:
    """Why a restricted remote session cannot approve a privilege widening.

    The branch-autostart gate asks the operator; over SSH the person
    answering is the remote user the gate exists to hold back, so neither
    the prompt nor `--yes` counts as an answer there.
    """
    return (
        f"The target branch's autostart config widens privileges beyond "
        f"{baseline_source}, and a remote SSH session cannot approve that, not "
        f"even with --yes. Run `jailbee new` on the host itself, or edit the "
        f"branch's .jailbee/config.yaml."
    )


def host_restricted(restrict_host: bool, environ: Mapping[str, str] | None = None) -> bool:
    """Whether a session under `remote.ssh.restrict_host` is held off the host.

    True when the setting says so, and also whenever this process already
    runs inside a restricted session, whatever the setting says.
    """
    return restrict_host or is_restricted_session(environ)
