"""Parse remote SSH requests into restricted Jailbee routes."""

from __future__ import annotations

import functools
import shlex
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from sqlalchemy.engine import Engine
from sqlmodel import Session

from jailbee.config.models_remote import (
    RemoteCommandPolicy,
    RemotePolicy,
    RemoteSSHConfig,
    RemoteTransport,
)
from jailbee.db import get_engine
from jailbee.db.models import RegisteredRepo
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.remote_ssh.session import host_restricted

if TYPE_CHECKING:
    from typer._click.core import Parameter
    from typer.core import TyperCommand

RouteKind = Literal["help", "repos", "dashboard", "console", "command"]


@dataclass(frozen=True)
class Route:
    kind: RouteKind
    argv: tuple[str, ...]
    repo_prefix: str | None
    repo_root: Path | None
    requires_pty: bool
    # The child resolves an omitted repository through the scoped picker.
    pick_repo: bool = False


class RouteError(ValueError):
    """A remote request does not match an enabled, permitted route."""


class RepoScopeRouteError(RouteError):
    """Refused only because repository exclusions are active for the session."""


class HostCommandRouteError(RouteError):
    """Refused because the command manages the host, which a restricted session never does."""


@dataclass(frozen=True)
class _CommandTree:
    """One cached walk of Jailbee's Click command tree, indexed for routing.

    `public_leaves` is exactly what `known_command_paths()` has always
    returned, and stays public-leaf-only: it is still what allowlist config
    validation (`overrides.py`, `global_config.py`) and console
    completion/help read — an alias is deliberately never a valid allowlist
    entry or a completion of its own.

    `aliases` maps a hidden leaf's path (e.g. "merge", "git pr") to the
    public leaf path it is byte-for-byte identical to, keyed on Click
    callback identity (see `_leaf_identity`) rather than name or docstring —
    the only signal that survives a `hidden=True` re-registration of the very
    same function, and the only one an unrelated command that merely *looks*
    like an alias can't spoof. A hidden command with no such public twin
    (`_remote-console` and the `_*-worker` internals) is simply absent from this map and stays
    unknown to every router lookup below.

    `public_groups` maps a public *group* path (e.g. "git", "net egress") to
    whether invoking it bare — no subcommand, no `--help` — would only print
    help, i.e. whether its Click `invoke_without_command` is false. Every
    group in this codebase leaves that at Click's default (false), but the
    check stays generic instead of assuming so.

    `top_level_names` is every name mounted directly on the root command,
    public or hidden, used only to tell "genuinely unknown command" apart
    from "known but hidden or otherwise disallowed" (see `unknown_command`).

    `public_short_help` maps each public leaf path to its Click short help
    text (`Command.get_short_help_str()`), read by the console's `help` in
    `allowlist` mode to list each allowed command with the same one-line
    description Typer itself would show for it.

    `leaf_commands` maps every routable leaf path — public and alias alike,
    as typed — to its Click command, whose parameters `check_arguments`
    parses a remote argv against.

    `leaf_by_words` maps each routable leaf's words (public and alias alike)
    to its typed path, so resolving an argv is a lookup per prefix length,
    not a scan of every path.
    """

    public_leaves: frozenset[str]
    aliases: dict[str, str]
    public_groups: dict[str, bool]
    top_level_names: frozenset[str]
    public_short_help: dict[str, str]
    leaf_commands: dict[str, TyperCommand]
    leaf_by_words: dict[tuple[str, ...], str]


def _leaf_identity(command: object) -> int:
    """Identity of a Click command's underlying Python callback.

    Typer wraps every callback in a fresh closure each time it builds a Click
    tree (to marshal parameters — see `typer.main.get_callback`), so
    `command.callback` itself is never the same object across two
    registrations of one function, even two builds of the same registration.
    `get_callback` runs `functools.update_wrapper(wrapper, callback)`, which
    sets `__wrapped__` to the original function — that reference IS stable,
    and is what alias detection compares.
    """
    callback = getattr(command, "callback", None)
    return id(getattr(callback, "__wrapped__", callback))


@functools.cache
def _command_tree() -> _CommandTree:
    """Walk the Click command tree exactly once per process.

    A second, uncached walk here would rebuild the whole Typer/Click tree a
    second time (see the project's test-suite-speed-traps note on
    `typer.main.get_command` rebuilding the tree) — this is the single walk
    every routing lookup below reads from, including `known_command_paths()`.
    """
    from typer.core import TyperCommand, TyperGroup
    from typer.main import get_command

    from jailbee.cli import app

    public_leaves: set[str] = set()
    public_by_identity: dict[int, str] = {}
    public_short_help: dict[str, str] = {}
    hidden_leaves: list[tuple[str, int]] = []
    commands: dict[str, TyperCommand] = {}
    public_groups: dict[str, bool] = {}

    def walk(
        command: TyperCommand | TyperGroup, prefix: tuple[str, ...], hidden_ancestor: bool
    ) -> None:
        is_hidden = hidden_ancestor or getattr(command, "hidden", False)
        if isinstance(command, TyperGroup):
            if prefix and not is_hidden:
                public_groups[" ".join(prefix)] = not getattr(
                    command, "invoke_without_command", False
                )
            for name, child in command.commands.items():
                walk(cast(TyperCommand | TyperGroup, child), (*prefix, name), is_hidden)
            return
        if not prefix:
            return
        path = " ".join(prefix)
        commands[path] = command
        if is_hidden:
            hidden_leaves.append((path, _leaf_identity(command)))
        else:
            public_leaves.add(path)
            public_by_identity[_leaf_identity(command)] = path
            if not is_hidden:
                public_short_help[path] = command.get_short_help_str()

    root = cast(TyperCommand | TyperGroup, get_command(app))
    walk(root, (), False)

    aliases = {
        path: public_by_identity[identity]
        for path, identity in hidden_leaves
        if identity in public_by_identity and public_by_identity[identity] != path
    }
    top_level_names = frozenset(cast(TyperGroup, root).commands)
    return _CommandTree(
        public_leaves=frozenset(public_leaves),
        aliases=aliases,
        public_groups=public_groups,
        top_level_names=top_level_names,
        public_short_help=public_short_help,
        leaf_commands={
            path: commands[path] for path in (*public_leaves, *aliases) if path in commands
        },
        leaf_by_words={tuple(path.split()): path for path in (*public_leaves, *aliases)},
    )


def known_command_paths() -> frozenset[str]:
    """Return the public leaf paths in Jailbee's Click command tree."""
    return _command_tree().public_leaves


def command_leaf(argv: Sequence[str]) -> tuple[str, TyperCommand]:
    """Return the typed leaf path and its cached Click command."""
    typed, _ = _resolve_leaf(argv)
    return typed, _command_tree().leaf_commands[typed]


def known_command_aliases() -> dict[str, str]:
    """Return hidden command aliases mapped to their canonical public paths."""
    return dict(_command_tree().aliases)


def known_command_short_help() -> dict[str, str]:
    """Return each public command path's Click short help text."""
    return _command_tree().public_short_help


def routable_leaf_paths() -> frozenset[str]:
    """Every leaf path a command may be typed as: public leaves and their aliases."""
    return frozenset(_command_tree().leaf_commands)


def leaf_owns_option(path: str, option: str) -> bool:
    """Whether the leaf typed as `path` declares `option` itself."""
    command = _command_tree().leaf_commands[path]
    return any(option in (*param.opts, *param.secondary_opts) for param in command.params)


def _resolve_leaf(argv: Sequence[str]) -> tuple[str, str]:
    """(typed, canonical) paths of the longest public or aliased leaf `argv` names."""
    from jailbee.cli_outbox import normalize_outbox_argv

    argv = normalize_outbox_argv(argv)
    tree = _command_tree()
    for length in range(len(argv), 0, -1):
        longest = tree.leaf_by_words.get(tuple(argv[:length]))
        if longest is not None:
            return longest, tree.aliases.get(longest, longest)
    raise RouteError("unknown Jailbee command")


def command_path(argv: Sequence[str]) -> str:
    """Resolve an argument vector to its longest public or aliased command leaf.

    A hidden alias (its Click callback is byte-identical to some public
    leaf's — see `_CommandTree`) resolves to that public leaf's path, the
    canonical path every policy decision is made against, even though `argv`
    itself keeps whichever spelling the caller actually typed.
    """
    return _resolve_leaf(argv)[1]


# Commands a restricted remote session may never run, whatever `commands.mode`
# says — `full` included. An entry names a leaf or a whole group. Each one
# reaches past the containers and the git bridge into the host itself:
#   - host configuration and the SSH service itself: `config edit`/`init`
#     (a config decides host mounts and this very policy), `remote ...`;
#   - host installation and host-level infrastructure: `setup`, `init`,
#     `apply`, `upgrade`, `base build`/`prune`, `net refresh`,
#     `net migrate`, `net egress proxy up`/`down`, `registry up`/`down`,
#     `display up`/`down`/`attach`,
#     `litellm up`/`down`/`login`/`logout`/`logs`;
#   - widening a container's network: `net loose` and `net egress add`
#     can open the host's own and its LAN's addresses to it, so both are
#     host commands unless `remote.ssh.network` is on (`RemoteUnlocks`);
#   - widening what a container may do: `orchestrate grant` and `orchestrate adopt`
#     let it start and manage child containers; `orchestrate profile save` stores
#     its grant under global.yaml's orchestration.profiles only. All are host
#     commands unless `remote.ssh.orchestration` unlocks them (`RemoteUnlocks`);
#   - host credentials shared by every container: `account` writes; only group
#     assignment (`account group set` / `use`) can be unlocked with
#     `remote.<transport>.credential_groups`, never their `--force` option;
#   - a host path or service brought into a container: `mount` (an
#     `optional_mounts` entry) unless `remote.ssh.mount_roots` or
#     `remote.ssh.mounts` unlocks it (`RemoteUnlocks`), `port to-container`;
#   - windows on the host's display: `ide`, the browsers, `apps run`;
#   - a second console: `console` runs with the local, unrestricted policy;
#   - containers no repo owns: `orphan` — the excluded-repo scope has no repo
#     to check them against;
# `tests/test_remote_ssh_router.py` partitions every public leaf between this
# set and the container-side rest, so a new command fails the suite until
# someone decides which side it is on.
_HOST_COMMANDS: frozenset[str] = frozenset(
    {
        # Opening a PR launches a browser on the host display.
        "pr open",
        "submodule pr open",
        "config edit",
        "config init",
        "config migrate",
        "remote",
        # `remote web serve`'s alias: starts a host-side server.
        "serve",
        "setup",
        "init",
        "apply",
        "upgrade",
        "base build",
        "base seed",
        "base prune",
        "repo ls",
        "repo rm",
        "quota",
        "net migrate",
        "net refresh",
        "net egress add",
        "net egress proxy up",
        "net egress proxy down",
        "net loose",
        "service refresh",
        "orchestrate grant",
        "orchestrate profile save",
        "orchestrate adopt",
        "registry up",
        "registry down",
        "display up",
        "display attach",
        "display down",
        "litellm up",
        "litellm down",
        "litellm login",
        "litellm logout",
        "litellm logs",
        "account use",
        "account park",
        "account rm",
        "account group create",
        "account group rm",
        # Assignment may expose any host group's read-write credential holder.
        "account group set",
        "account group use",
        "account group unset",
        "account group reset",
        "mount",
        "port to-container",
        "ide",
        "chrome",
        "firefox",
        "browser",
        "apps run",
        "console",
        "outbox attachment-resolve",
        "outbox attachments",
        "orphan",
    }
)

# The GUI app launchers that `remote.ssh.rdp` (or `remote.ssh.waypipe`, in a
# `waypipe ssh` session) turn from host commands into container commands: they
# draw on the shared RDP display or on the client, not on the host's screen.
_GUI_APP_COMMANDS: frozenset[str] = frozenset({"ide", "chrome", "firefox", "browser", "apps run"})


def is_gui_app_command(argv: Sequence[str]) -> bool:
    """Whether ``argv`` is one of the GUI app launchers."""
    try:
        return command_path(argv) in _GUI_APP_COMMANDS
    except RouteError:
        return False


# The network-widening commands that `remote.ssh.network` turns from host
# commands into container commands. Narrowing (`net strict`, `net egress rm`)
# is a container command outright.
_NETWORK_WIDENING_COMMANDS: frozenset[str] = frozenset({"net loose", "net egress add"})


# `mount` (attach an `optional_mounts` entry), turned into a container command
# by `remote.ssh.mount_roots` or `remote.ssh.mounts`. The router only lets it
# through: which host path a session may bind is decided by `jailbee mount`
# itself (`remote_ssh.mount_policy`), since it needs the repo config and the
# filesystem.
_MOUNT_COMMANDS: frozenset[str] = frozenset({"mount"})


# The orchestration commands that `remote.ssh.orchestration` turns from a host
# command into a container command. `revoke` and `release` are already container commands.
_ORCHESTRATION_COMMANDS: frozenset[str] = frozenset(
    {"orchestrate grant", "orchestrate adopt", "orchestrate profile save"}
)


# Assignment can expose a host credential holder read-write across repositories.
_CREDENTIAL_GROUP_COMMANDS: frozenset[str] = frozenset({"account group set", "account group use"})


def credential_group_commands() -> frozenset[str]:
    """The commands `remote.<transport>.credential_groups` unlocks."""
    return _CREDENTIAL_GROUP_COMMANDS


def network_widening_commands() -> frozenset[str]:
    """The commands `remote.<transport>.network` turns into container commands."""
    return _NETWORK_WIDENING_COMMANDS


def mount_commands() -> frozenset[str]:
    """The commands `remote.<transport>.mounts` turns into container commands."""
    return _MOUNT_COMMANDS


@dataclass(frozen=True)
class RemoteUnlocks:
    """The `remote.ssh` switches that move host commands to the container side.

    Each switch only reclassifies: an allowlist still has to name the command,
    and `restrict_host: false` makes the whole question moot.
    """

    gui: bool = False
    network: bool = False
    mounts: bool = False
    credential_groups: bool = False
    repo_remove: bool = False
    orchestration: bool = False
    agent_chat: bool = False
    # Whether `remote.ssh.waypipe` is on: only worded into the GUI refusal.
    waypipe_available: bool = False
    # The transport named in refusals (`remote.<transport>.network is on`).
    transport: RemoteTransport = "ssh"

    @classmethod
    def of(
        cls,
        config: RemotePolicy | None,
        *,
        waypipe: bool | None = None,
        transport: RemoteTransport = "ssh",
    ) -> RemoteUnlocks:
        """The switches `config` turns on; only agent chat is on without a config.

        ``transport`` names the remote transport; waypipe is an SSH-only
        feature, so only an SSH policy (a `RemoteSSHConfig`) can enable it.

        GUI launchers are container commands with `rdp` on (they draw on the
        shared display), or with `waypipe` on inside a `waypipe ssh` session
        (they draw on the client). ``waypipe`` says whether this is such a
        session; `None` asks the current process (`session.waypipe_session`),
        which is right everywhere but in the server itself, before a child
        exists.
        """
        if config is None:
            return cls(agent_chat=True, transport=transport)
        waypipe_on = transport == "ssh" and isinstance(config, RemoteSSHConfig) and config.waypipe
        if waypipe is None:
            from jailbee.remote_ssh.session import waypipe_session

            waypipe = waypipe_session() is not None
        return cls(
            gui=config.rdp or (waypipe_on and waypipe),
            network=config.network,
            mounts=config.mounts or bool(config.mount_roots),
            credential_groups=config.credential_groups,
            repo_remove=config.repo_remove,
            orchestration=config.orchestration != "off",
            agent_chat=config.agent_chat_enabled(),
            waypipe_available=waypipe_on,
            transport=transport,
        )

    def commands(self) -> frozenset[str]:
        """Host commands these switches turn into container commands."""
        return (
            (_GUI_APP_COMMANDS if self.gui else frozenset())
            | (_NETWORK_WIDENING_COMMANDS if self.network else frozenset())
            | (_MOUNT_COMMANDS if self.mounts else frozenset())
            | (_CREDENTIAL_GROUP_COMMANDS if self.credential_groups else frozenset())
            | (frozenset({"repo rm"}) if self.repo_remove else frozenset())
            | (_ORCHESTRATION_COMMANDS if self.orchestration else frozenset())
        )


# The default for every `unlocks` parameter: nothing unlocked. A shared
# immutable value, since a call in a default argument trips ruff B008.
NO_UNLOCKS = RemoteUnlocks()

_CONTAINER_COMMANDS = frozenset(
    {
        "service ls",
        "service wait",
        "service logs",
        "service start",
        "service stop",
        "service restart",
        "account ls",
        "account group ls",
        "orchestrate ls",
        "orchestrate revoke",
        "orchestrate release",
        "orchestrate show",
        "orchestrate messages",
        "apps ls",
        "autostart cancel",
        "autostart run",
        "autostart status",
        "autostart profile",
        "base usage",
        "branch",
        "config show",
        "config validate",
        "dashboard",
        "destroy",
        "display status",
        "disk-usage",
        "dismiss",
        "doctor",
        "exec",
        "fork",
        "git checkout",
        "git diff",
        "git fetch",
        "git merge",
        "git pull",
        "git push",
        "git retarget",
        "issue apply",
        "issue resolve",
        "job clear",
        "job log",
        "job ls",
        "ls",
        "agent show",
        "agent say",
        # Writes the repo's local-layer `agents.default_runner` and resyncs
        # `claude-jb` defaults in its containers; with `--container` it writes
        # that container's runner label instead. The repo scope check applies.
        "agent use",
        # Starts the agent in a tmux window of a container the repo scope covers;
        # no more than `shell` or `exec`, which are allowed.
        "agent open",
        # Kills one agent session's tmux window in a container the repo scope
        # covers; no more than `exec` or `tmux`, which are allowed.
        "agent close",
        "agent restart",
        "litellm ls",
        "litellm status",
        "net egress export",
        "net egress ls",
        "net egress proxy status",
        "net egress rm",
        "net status",
        "net strict",
        "new",
        "outbox browse",
        "outbox ls",
        "outbox show",
        "outbox drop",
        "outbox clear",
        "outbox apply",
        "outbox resolve",
        "outbox sent ls",
        "outbox sent show",
        "outbox sent clear",
        "pool ls",
        "pool prune",
        "port ls",
        "port rm",
        "port to-host",
        "pr ls",
        "pr push",
        "pr bind",
        "pr unbind",
        "pr fetch",
        "prune",
        "registry status",
        "registry verify",
        "mem",
        "rename",
        "restart",
        "review apply",
        "review resolve",
        "shell",
        "snapshot create",
        "snapshot delete",
        "snapshot ls",
        "snapshot restore",
        "start",
        "stop",
        # Aggregate lifecycle commands enforce the remote repo scope themselves.
        "resume",
        "submodule pr push",
        "submodule pr bind",
        "submodule pr unbind",
        "tmux",
        "tui",
        "unmount",
        "version",
    }
)


def is_host_command(path: str, *, unlocks: RemoteUnlocks = NO_UNLOCKS) -> bool:
    """True when canonical `path` is, or lies under, a `_HOST_COMMANDS` entry.

    A command `unlocks` turns on (see `RemoteUnlocks`) is not.
    """
    if path in unlocks.commands():
        return False
    return any(path == entry or path.startswith(entry + " ") for entry in _HOST_COMMANDS)


def allowed_command_paths(
    policy: RemoteCommandPolicy,
    *,
    restrict_host: bool = True,
    scope: RemoteRepoScope | None = None,
    unlocks: RemoteUnlocks = NO_UNLOCKS,
) -> frozenset[str]:
    """Return public leaf paths accepted by the common command decision."""
    allowed: set[str] = set()
    for path in known_command_paths():
        try:
            policy_allows(
                path.split(), policy, restrict_host=restrict_host, scope=scope, unlocks=unlocks
            )
        except RouteError:
            continue
        allowed.add(path)
    return frozenset(allowed)


# Parameters a remote caller may never set, by canonical command path, on top
# of every path-typed one (see `_host_reaching_params`). Each reaches the host
# in a way no argument type reveals:
#   - `new --mount` bind-mounts the host repo read-write, `.git` included, so
#     the container could plant a hook or `core.fsmonitor` that the host's own
#     git later runs;
#   - `net egress add`/`rm` `--repo` writes the host-local repo layer
#     (`repos/<prefix>.yaml`) and so changes every container of the repo, not
#     only the session's own;
#   - `pr push --web`, `submodule pr push --web` and the `pr open` commands
#     run `gh pr view --web`, a browser
#     on the host's display;
#   - `--yes` on the commands that publish to GitHub with the host's own
#     credentials (`pr push`, `pr bind`, `pr unbind`, `submodule pr`,
#     `review apply`, `issue apply`): the remote user may publish, but each
#     action is shown and confirmed rather
#     than waved through — the same reasoning that refuses `--yes` for a
#     branch's privilege widening.
_REMOTE_DENIED_PARAMS: dict[str, frozenset[str]] = {
    # This hidden option is a server-to-child transport, never a caller
    # capability. A dashboard command inside a console must not forge it.
    "dashboard": frozenset({"remote_policy_json"}),
    "repo rm": frozenset({"force", "purge", "yes"}),
    # Dashboard and SSH restarts must still confirm through their prompt channel.
    "agent restart": frozenset({"yes"}),
    "new": frozenset({"mount"}),
    # Never bypass a live agent's credential-group swap guard remotely.
    "account group set": frozenset({"force"}),
    "account group use": frozenset({"force"}),
    "net egress add": frozenset({"repo"}),
    "net egress rm": frozenset({"repo"}),
    "pr push": frozenset({"web", "yes"}),
    "pr bind": frozenset({"yes"}),
    "pr unbind": frozenset({"yes"}),
    "submodule pr push": frozenset({"web", "yes"}),
    "submodule pr bind": frozenset({"yes"}),
    "submodule pr unbind": frozenset({"yes"}),
    "review apply": frozenset({"yes"}),
    "issue apply": frozenset({"yes"}),
    "outbox apply": frozenset({"yes"}),
}

# Parameters a remote caller may set only to a narrowing value unless
# `remote.ssh.network` is on, by (canonical command path, parameter name). The
# parameter itself stays usable, so `_REMOTE_DENIED_PARAMS` cannot express it.
# `new --net loose` (and `fork --net loose`) creates a container on the
# wide-egress network: the same widening `net loose` is, which
# `RemoteUnlocks.network` already gates. Values
# compare stripped and lower-cased, as the leaf's own `str` option is not
# normalised by Click.
_NETWORK_WIDENING_VALUES: dict[tuple[str, str], frozenset[str]] = {
    ("new", "network"): frozenset({"loose"}),
    ("fork", "network"): frozenset({"loose"}),
}


def _host_reaching_params(command: TyperCommand, canonical: str) -> list[Parameter]:
    """The parameters of `command` a remote argv must leave at their default.

    Every path-typed parameter qualifies without being listed: a host path
    chosen by the SSH client is a host file read (`--config` reports what it
    could not parse, contents included) or a host directory treated as a repo
    (a config it points at decides host mounts). Typer builds each `Path`
    annotation as a `TyperPath`, and a file argument as Click's `File`.
    """
    from typer._click.types import File
    from typer.models import TyperPath

    denied = _REMOTE_DENIED_PARAMS.get(canonical, frozenset())
    return [
        param
        for param in command.params
        if isinstance(param.type, TyperPath | File) or param.name in denied
    ]


def check_arguments(argv: Sequence[str], *, unlocks: RemoteUnlocks = NO_UNLOCKS) -> None:
    """Refuse a remote argv that sets a host-reaching parameter of its leaf.

    A parameter in `_NETWORK_WIDENING_VALUES` is refused only when set to a
    widening value and `unlocks.network` is off.

    The argv is parsed by the leaf's own Click command, exactly as the real
    invocation will parse it, and only the resulting parameter sources are
    consulted. No token scan could be trusted with this: `-c` hides inside a
    short-option cluster, `--config=x` carries its value, and a `--` taken
    as an option's value leaves the options after it live. A parse this
    cannot complete is refused — the real one would fail too.
    """
    from typer._click.core import ParameterSource
    from typer.exceptions import Exit

    from jailbee.cli_outbox import normalize_outbox_argv

    argv = normalize_outbox_argv(argv)
    typed, canonical = _resolve_leaf(argv)
    command = _command_tree().leaf_commands[typed]
    params = _host_reaching_params(command, canonical)
    widening = {
        name: values
        for (path, name), values in _NETWORK_WIDENING_VALUES.items()
        if path == canonical and not unlocks.network
    }
    if not params and not widening:
        return
    words = typed.split()
    try:
        # Publication and credential flags must fail closed on parser errors;
        # resilient parsing discards sources for malformed equals/short-option forms.
        ctx = command.make_context(
            words[-1],
            list(argv[len(words) :]),
            resilient_parsing=not (
                canonical.startswith("outbox ")
                or canonical in _CREDENTIAL_GROUP_COMMANDS
                or canonical == "repo rm"
            ),
        )
    except Exit as error:
        if error.exit_code == 0:
            return
        raise RouteError(f"cannot parse remote command arguments: {canonical}") from error
    except Exception as error:
        raise RouteError(f"cannot parse remote command arguments: {canonical}") from error
    with ctx:
        for param in params:
            if param.name is None:
                continue
            if ctx.get_parameter_source(param.name) is ParameterSource.COMMANDLINE:
                shown = param.opts[0] if param.opts else param.name
                raise RouteError(f"remote Jailbee commands may not set {shown}: {canonical}")
        for name, values in widening.items():
            if ctx.get_parameter_source(name) is not ParameterSource.COMMANDLINE:
                continue
            value = str(ctx.params.get(name) or "").strip().lower()
            if value in values:
                option = next((p.opts[0] for p in command.params if p.name == name), name)
                raise RouteError(
                    f"remote Jailbee commands may not set {option}={value} "
                    f"unless remote.{unlocks.transport}.network is on: {canonical}"
                )


def _help_only_path(argv: Sequence[str]) -> str | None:
    """The public group path (or "" for top-level) a pure help invocation names.

    `None` for anything else, including a bare group path whose group would
    actually run an action (`invoke_without_command`) rather than just print
    help — only that group's path *plus* `--help`/`-h` counts then, since
    Click's own `--help` handling always short-circuits before a callback
    runs. Options ahead of the command path are still rejected exactly like
    `command_path`: an unrecognized prefix here simply fails to match a known
    group path and this returns `None`, falling through to the same
    "unknown Jailbee command" `command_path` already raises for those.
    """
    words = tuple(argv)
    if not words:
        return None
    if words in (("--help",), ("-h",)):
        return ""
    trailing_help = words[-1] in ("--help", "-h")
    group_words = words[:-1] if trailing_help else words
    if not group_words:
        return None
    path = " ".join(group_words)
    bare_is_help = _command_tree().public_groups.get(path)
    if bare_is_help is None:
        return None
    return path if (trailing_help or bare_is_help) else None


def unknown_command(argv: Sequence[str], policy: RemoteCommandPolicy) -> bool:
    """True when argv's first token names no command anywhere in the tree.

    Used to hand a request straight through to `python -m jailbee` instead of
    rejecting it here, so Typer prints its own "No such command" error (with
    suggestions) — see `console.run` and `route`. A leading option other than
    the `--help`/`-h` `_help_only_path` already handles is left to the
    existing rejection path, and so is a genuinely hidden command with no
    public alias: this only catches a name that matches nothing at all, at
    any visibility. Always false in `disabled` mode, where every command is
    rejected the same way regardless of what it names.
    """
    if policy.mode == "disabled" or not argv:
        return False
    token = argv[0]
    if token.startswith("-"):
        return False
    return token not in _command_tree().top_level_names


def policy_allows(
    argv: Sequence[str],
    policy: RemoteCommandPolicy,
    *,
    restrict_host: bool = True,
    scope: RemoteRepoScope | None = None,
    allow_scoped_aggregates: bool = True,
    unlocks: RemoteUnlocks = NO_UNLOCKS,
) -> str:
    """Return the public command path when the remote policy permits it.

    A pure help invocation (see `_help_only_path`) is checked directly rather
    than through `command_path`, since it never resolves to a leaf: `full`
    permits it outright; `allowlist` permits it only when some allowed leaf
    lies under that group, or — for the bare top-level `--help`/`-h` — only
    when the allowlist is non-empty at all.

    A permitted command is then held, in every mode `full` included, to
    `is_host_command` and `check_arguments`: the policy names which commands
    a remote caller may run, never that they may manage the host or hand a
    command a host path. Only
    `remote.ssh.restrict_host: false` (``restrict_host``) skips it, and not
    even that inside an already restricted session (`host_restricted`).

    ``unlocks`` (`RemoteUnlocks`) turns the host commands its `remote.ssh`
    switches cover into container commands; an allowlist still has to name them.
    """
    from jailbee.cli_outbox import normalize_outbox_argv

    argv = normalize_outbox_argv(argv)
    if policy.mode == "disabled":
        raise RouteError("remote Jailbee commands are disabled")
    help_path = _help_only_path(argv)
    if help_path is not None:
        if policy.mode == "allowlist":
            allowed = (
                bool(policy.allow)
                if help_path == ""
                else any(
                    leaf == help_path or leaf.startswith(help_path + " ") for leaf in policy.allow
                )
            )
            if not allowed:
                raise RouteError(f"Jailbee command is not allowed: {help_path or '--help'}")
        return help_path
    path = command_path(argv)
    if path == "repo ls":
        raise HostCommandRouteError("`repo ls` is available only on the host")
    if path == "agent say" and not unlocks.agent_chat:
        raise RouteError(f"remote.{unlocks.transport}.agent_chat is off")
    if policy.mode == "allowlist" and path not in policy.allow:
        raise RouteError(f"Jailbee command is not allowed: {path}")
    if path == "dashboard":
        check_arguments(argv, unlocks=unlocks)
    if scope is not None and scope.excluded:
        # Until aggregate sources are individually audited, only commands
        # whose scope is inherently the selected/specified single repo pass.
        safe = {
            "shell",
            "config show",
            "tmux",
            "git diff",
            "git pull",
            "git push",
            "git fetch",
            "git checkout",
            "git merge",
            "pr ls",
            "pr push",
            "pr bind",
            "pr unbind",
            "pr fetch",
            "submodule pr push",
            "submodule pr bind",
            "submodule pr unbind",
            "new",
            "fork",
            "destroy",
            "start",
            "stop",
            "rename",
            "restart",
            "snapshot create",
            "snapshot delete",
            "snapshot ls",
            "snapshot restore",
            "branch",
            "exec",
            "job ls",
            # Filtered to the visible repos inside the command itself.
            "resume",
            "repo rm",
            "outbox sent ls",
            "outbox sent show",
            "outbox sent clear",
            "prune",
            "base usage",
            "net status",
        }
        if path not in safe and path != "ls":
            raise RepoScopeRouteError(
                f"command is unavailable when SSH repository exclusions are active: {path}"
            )
        if not allow_scoped_aggregates:
            _, typed = _resolve_leaf(argv)
            command = _command_tree().leaf_commands[typed]
            from typer._click.core import ParameterSource

            words = typed.split()
            try:
                ctx = command.make_context(
                    words[-1], list(argv[len(words) :]), resilient_parsing=True
                )
            except Exception as error:
                raise RouteError(f"cannot parse remote command arguments: {path}") from error
            with ctx:
                if any(
                    param.name in {"all", "all_repos"}
                    and ctx.get_parameter_source(param.name) is ParameterSource.COMMANDLINE
                    for param in command.params
                ):
                    raise RepoScopeRouteError(
                        "aggregate options are unavailable when SSH repository exclusions are "
                        f"active: {path}"
                    )
        if path == "config show":
            _, typed = _resolve_leaf(argv)
            command = _command_tree().leaf_commands[typed]

            words = typed.split()
            try:
                ctx = command.make_context(
                    words[-1], list(argv[len(words) :]), resilient_parsing=True
                )
            except Exception as error:
                raise RouteError(f"cannot parse remote command arguments: {path}") from error
            with ctx:
                if ctx.params.get("layer", "effective") == "global":
                    raise RepoScopeRouteError(
                        "config show --layer global is unavailable when SSH repository "
                        "exclusions are active"
                    )
    # `console` runs the unrestricted local console, so a remote policy must
    # never reach it, however permissive its mode or `restrict_host` is.
    if path in {"dashboard", "tui", "console"}:
        raise RouteError(f"`{path}` is reserved; use the dashboard or console navigation")
    # A nested dashboard cannot claim the server-to-child transport option,
    # even when host access is deliberately unrestricted.
    # Credential swaps must keep their live-agent guard even without host restriction.
    if path in _CREDENTIAL_GROUP_COMMANDS or path == "repo rm":
        check_arguments(argv, unlocks=unlocks)
    if path == "repo rm" and not unlocks.repo_remove:
        raise HostCommandRouteError(
            f"remote.{unlocks.transport}.repo_remove is off: `repo rm` removes host resources"
        )
    if host_restricted(restrict_host):
        if is_host_command(path, unlocks=unlocks):
            if path in _GUI_APP_COMMANDS:
                rdp = f"remote.{unlocks.transport}.rdp"
                advice = (
                    f"run it from a `waypipe ssh` session, or enable {rdp} on "
                    "the host for the shared RDP display"
                    if unlocks.waypipe_available
                    else f"enable {rdp} on the host for the shared RDP display"
                )
                raise RouteError(
                    f"`{path}` opens a window, which this session has no display for: {advice}"
                )
            if path in _CREDENTIAL_GROUP_COMMANDS:
                raise HostCommandRouteError(
                    f"remote.{unlocks.transport}.credential_groups is off: "
                    f"`{path}` shares host credentials read-write"
                )
            if path in _ORCHESTRATION_COMMANDS and not unlocks.orchestration:
                raise RouteError(
                    f"remote.{unlocks.transport}.orchestration is off: "
                    f"`{path}` manages the host itself"
                )
            raise HostCommandRouteError(
                f"`{path}` manages the host itself, which a restricted remote session never does"
            )
        if path not in _CONTAINER_COMMANDS and path not in unlocks.commands():
            raise RouteError(f"remote Jailbee command is not classified: {path}")
        check_arguments(argv, unlocks=unlocks)
    return path


def resolve_repo(
    prefix: str, *, engine: Engine | None = None, scope: RemoteRepoScope | None = None
) -> Path:
    """Resolve an exact registered-repository prefix to an existing directory."""
    with Session(engine or get_engine()) as session:
        row = session.get(RegisteredRepo, prefix)
    if row is None or (scope is not None and not scope.allows(prefix)):
        raise RouteError(f"unknown registered repo: {prefix}")
    root = Path(row.repo_root)
    if not root.is_dir():
        raise RouteError(f"registered repo directory is missing: {prefix}")
    return root


def _parse(raw: str) -> tuple[str, ...]:
    if any(unicodedata.category(char) == "Cc" for char in raw):
        raise RouteError("remote command contains a control character")
    try:
        return tuple(shlex.split(raw))
    except ValueError as error:
        raise RouteError(f"cannot parse remote command: {error}") from error


def _is_legacy_console(argv: Sequence[str]) -> bool:
    """`shell` / `shell --repo X`, the console's former name, removed in 2.0."""
    return argv[0] == "shell" and (len(argv) == 1 or (len(argv) == 3 and argv[1] == "--repo"))


def _is_help_request(argv: Sequence[str]) -> bool:
    """Recognise pure help or --help before the opaque argument payload."""
    end = list(argv).index("--") if "--" in argv else len(argv)
    return _help_only_path(argv) is not None or "--help" in argv[:end]


def route(
    raw: str | None,
    config: RemoteSSHConfig,
    *,
    engine: Engine | None = None,
    waypipe: bool = False,
) -> Route:
    """Route one remote SSH command according to the restricted grammar."""
    argv = _parse(raw) if raw is not None else ()
    scope = RemoteRepoScope.of(config)
    if not argv:
        if config.default_entrypoint != "help":
            return route(config.default_entrypoint, config, engine=engine, waypipe=waypipe)
        return Route("help", (), None, None, False)

    if argv == ("help",):
        return Route("help", (), None, None, False)

    if argv[0] == "dashboard":
        if argv != ("dashboard",):
            raise RouteError("dashboard does not accept remote arguments")
        if not config.dashboard:
            raise RouteError("remote dashboard is disabled")
        return Route("dashboard", ("dashboard",), None, None, True)

    if argv == ("repos",):
        if not config.exec:
            raise RouteError("remote command execution is disabled")
        return Route("repos", (), None, None, False)

    if _is_legacy_console(argv):
        raise RouteError("`shell` was removed in 2.0; use `console`")

    if argv[0] == "console":
        if not config.console:
            raise RouteError("remote console is disabled")
        prefix: str | None
        root: Path | None
        console_argv: tuple[str, ...]
        if len(argv) == 1:
            prefix = None
            root = None
            console_argv = ("_remote-console",)
        elif len(argv) == 3 and argv[1] == "--repo":
            prefix = argv[2]
            root = resolve_repo(prefix, engine=engine, scope=scope)
            console_argv = ("_remote-console", "--repo", prefix)
        else:
            raise RouteError("remote console accepts only an optional --repo PREFIX")
        return Route("console", console_argv, prefix, root, True)

    if not config.exec:
        raise RouteError("remote command execution is disabled")
    from jailbee.repo_option import RepoOptionError, lift_repo

    # Click accepts equals-form long options too. Never trust client-supplied
    # picker transport, even on help requests; payload after -- stays opaque.
    end = argv.index("--") if "--" in argv else len(argv)
    if any(token == "--pick-repo" or token.startswith("--pick-repo=") for token in argv[:end]):
        raise RouteError("--pick-repo is internal to the SSH server")
    try:
        prefix, lifted = lift_repo(argv)
    except RepoOptionError as error:
        raise RouteError(str(error)) from error
    if not lifted:
        raise RouteError("remote commands need a command, e.g. `ls --repo PREFIX`")
    command_argv = tuple(lifted)
    policy_allows(
        command_argv,
        config.commands,
        restrict_host=config.restrict_host,
        scope=scope,
        allow_scoped_aggregates=True,
        unlocks=RemoteUnlocks.of(config, waypipe=waypipe),
    )
    if prefix is None:
        return Route(
            "command", command_argv, None, None, False, pick_repo=not _is_help_request(command_argv)
        )
    root = resolve_repo(prefix, engine=engine, scope=scope)
    return Route("command", command_argv, prefix, root, False)


def help_text(config: RemoteSSHConfig, *, waypipe: bool = False) -> str:
    """Describe enabled entry points and commands this session may run."""
    lines = ["Available remote commands:", "  help"]
    if config.dashboard:
        lines.append("  dashboard")
    if config.console:
        lines.append("  console [--repo PREFIX]")
    if not config.exec:
        return "\n".join(lines) + "\n"
    lines += [
        "  repos",
        "  COMMAND [ARGS...] [--repo PREFIX]",
        "",
        "Commands this session may run:",
    ]
    paths = sorted(
        allowed_command_paths(
            config.commands,
            restrict_host=config.restrict_host,
            scope=RemoteRepoScope.of(config),
            unlocks=RemoteUnlocks.of(config, waypipe=waypipe),
        )
    )
    short = known_command_short_help()
    width = max((len(path) for path in paths), default=0)
    lines += [f"  {path.ljust(width)}  {short.get(path, '')}".rstrip() for path in paths]
    return "\n".join(lines) + "\n"


def repos_text(config: RemoteSSHConfig, *, engine: Engine | None = None) -> str:
    """List prefix<TAB>root for registered repositories this session may reach."""
    from jailbee.remote_ssh.repo_scope import registered_repos

    scope = RemoteRepoScope.of(config)
    return "".join(
        f"{repo.prefix}\t{repo.root}\n" for repo in registered_repos(engine=engine, scope=scope)
    )
