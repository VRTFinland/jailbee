from __future__ import annotations

import ipaddress
import os
import re
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jailbee.config.models_host import _PREFIX_RE
from jailbee.paths import xdg_data_home

CommandMode = Literal["disabled", "allowlist", "full"]
# The remote transports that have a `remote.<name>` policy: the one type every
# signature that names a transport uses (a dashboard adds ``"none"`` for the
# local keyboard, see `dashboard.commands.Transport`).
RemoteTransport = Literal["ssh", "web"]

_COMMAND_PATH_RE = re.compile(r"^[a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)*$")


def fold_legacy_gui(ssh: Mapping[str, object], origin: str) -> tuple[dict[str, object], bool]:
    """Fold the pre-split `remote.ssh.gui` into `rdp` + `waypipe`. Pure.

    `gui` used to switch both the shared RDP display and `waypipe ssh`
    sessions, so a written value keeps meaning exactly that: `true` turns
    both on, `false` both off (an explicit "no GUI" must not gain waypipe on
    upgrade). Next to either new key it is an error, not a precedence
    question. Returns a new mapping; ``ssh`` is never mutated.
    """
    if "gui" not in ssh:
        return dict(ssh), False
    clash = [key for key in ("rdp", "waypipe") if key in ssh]
    if clash:
        named = " and ".join(f"`remote.ssh.{key}`" for key in clash)
        raise ValueError(
            f"Both {named} and deprecated `remote.ssh.gui` are set in {origin}; "
            "remove the old key instead of making jailbee choose."
        )
    out = {key: value for key, value in ssh.items() if key != "gui"}
    out["rdp"] = ssh["gui"]
    out["waypipe"] = ssh["gui"]
    return out, True


def _jailbee_dirs() -> tuple[Path, ...]:
    """JailBee's own config, data and state dirs, resolved.

    Spelled out here rather than imported: `global_config` imports this
    module, and `db.state_dir` drags in the database layer.
    """
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    xdg_state = os.environ.get("XDG_STATE_HOME")
    config = (Path(xdg_config) if xdg_config else Path.home() / ".config") / "jailbee"
    state = (Path(xdg_state) if xdg_state else Path.home() / ".local" / "state") / "jailbee"
    data = xdg_data_home() / "jailbee"
    return tuple(Path(os.path.realpath(p)) for p in (config, data, state))


class RemoteMountRoot(BaseModel):
    """One host directory a restricted remote session may bind into a container."""

    model_config = ConfigDict(extra="forbid")
    path: Path = Field(
        description=(
            "Host directory, absolute and fully resolved (no symlinks). An "
            "`optional_mounts` entry is attachable over remote SSH only when its "
            "host path resolves to exactly this path; subdirectories are not."
        ),
    )
    readonly: bool = Field(
        default=True,
        description="Attach read-only over remote SSH whatever the mount itself says.",
    )
    repos: list[str] = Field(
        default_factory=list,
        description="Container prefixes allowed to attach it; empty means every repo.",
    )

    @field_validator("path")
    @classmethod
    def _path_is_a_safe_resolved_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("remote.ssh.mount_roots paths must be absolute")
        resolved = Path(os.path.realpath(value))
        if str(value) != str(resolved):
            raise ValueError(
                f"remote.ssh.mount_roots path {value} is not fully resolved; write {resolved}"
            )
        home = Path(os.path.realpath(Path.home()))
        if resolved == Path("/") or home.is_relative_to(resolved):
            raise ValueError(
                f"remote.ssh.mount_roots path {resolved} is too broad: it is /, your home "
                "directory or one of its parents"
            )
        for own in _jailbee_dirs():
            if own.is_relative_to(resolved):
                raise ValueError(
                    f"remote.ssh.mount_roots path {resolved} holds JailBee's own directory {own}"
                )
        return value

    @field_validator("repos")
    @classmethod
    def _repos_are_prefixes(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("remote.ssh.mount_roots repos contains duplicates")
        if any(not _PREFIX_RE.fullmatch(v) for v in values):
            raise ValueError(
                "remote.ssh.mount_roots repos entries must be valid container prefixes"
            )
        return values


class RemoteCommandPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: CommandMode = Field(
        default="disabled",
        description="Command policy for remote console and exec entry points.",
    )
    allow: list[str] = Field(
        default_factory=list,
        description="Command paths accepted in allowlist mode, such as `ls` or `git pull`.",
    )

    @field_validator("allow")
    @classmethod
    def _validate_allow(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("remote.ssh.commands.allow contains duplicates")
        for value in values:
            if not _COMMAND_PATH_RE.fullmatch(value):
                raise ValueError(
                    "remote.ssh.commands.allow entries must be command paths "
                    "such as 'ls' or 'git pull'"
                )
        return values

    @model_validator(mode="after")
    def _allowlist_is_not_empty(self) -> Self:
        if self.mode == "allowlist" and not self.allow:
            raise ValueError("remote.ssh.commands.mode=allowlist requires a non-empty allow list")
        return self


class _RemotePolicyBase(BaseModel):
    """Transport-agnostic remote permissions: what a remote session may do.

    Shared by every remote transport (`remote.ssh`, `remote.web`). The defaults
    live here only, so the transports cannot drift apart: commands `full` and
    orchestration bounded by the session's own transport, with host access,
    network widening, mounts and RDP off. `restrict_host` is forced on for the web.
    """

    model_config = ConfigDict(extra="forbid")
    _label: ClassVar[str] = "remote"

    agent_chat: bool | None = Field(
        default=None,
        description="Allow messages to live agents; unset follows the command policy.",
    )
    commands: RemoteCommandPolicy = Field(
        default_factory=lambda: RemoteCommandPolicy(mode="full"),
        description="Shared command policy for all remote entry points.",
    )
    restrict_host: bool = Field(
        default=True,
        description=(
            "Keep remote sessions off the host itself: no host-path arguments, no "
            "`new --mount`, no config editor, pager or GUI apps in the dashboard. "
            "`false` makes an allowed command behave exactly as it does locally."
        ),
    )
    rdp: bool = Field(
        default=False,
        description=(
            "Let remote sessions use the shared RDP display: GUI apps "
            "(`ide`, `chrome`, `firefox`, `browser`, `apps run`) draw on it, "
            "SSH may forward to it, and dev containers mount its socket "
            "directory. Every container shares that one screen and clipboard. "
            "Off by default."
        ),
    )
    network: bool = Field(
        default=False,
        description=(
            "Let remote sessions widen a container's network: `net loose` and "
            "container-scope `net egress add`. Either can open the host's LAN "
            "to the container. Narrowing (`net strict`, `net egress rm`) is "
            "always allowed; `--repo` on `net egress add`/`rm` never is. "
            "Off by default."
        ),
    )
    mount_roots: list[RemoteMountRoot] = Field(
        default_factory=list,
        description=(
            "Host directories a restricted session may attach with `mount`: an "
            "`optional_mounts` entry whose host path resolves to exactly one of "
            "them. Requires restrict_host=true."
        ),
    )
    mounts: bool = Field(
        default=False,
        description=(
            "Let remote sessions attach every `optional_mounts` entry as defined, "
            "with no path check. The repo config then decides which host path a "
            "remote session can reach. Off by default; prefer `mount_roots`."
        ),
    )
    orchestration: Literal["off", "ssh", "orchestrator"] = Field(
        default="ssh",
        description=(
            "Let remote sessions (SSH or web) run `orchestrate grant`, `adopt` and "
            "`profile save`: `ssh` (also `true`; the name is historical, it means the "
            "session's own transport) bounds what children may be given to what the "
            "session could do itself, `orchestrator` to the orchestrator's own permanent "
            "rights, `off` (also `false`) refuses it. `revoke` never needs this. Default: "
            "`ssh`."
        ),
    )
    excluded_repos: list[str] = Field(
        default_factory=list,
        description="Registered repository prefixes unavailable through a remote session.",
    )

    @field_validator("orchestration", mode="before")
    @classmethod
    def _orchestration_bool(cls, value: object) -> object:
        if isinstance(value, bool):
            return "ssh" if value else "off"
        return value

    def agent_chat_enabled(self) -> bool:
        """Resolve the explicit setting against the current command policy."""
        if self.agent_chat is not None:
            return self.agent_chat
        return self.commands.mode != "disabled"

    @property
    def policy(self) -> RemotePolicy:
        """This transport's permissions as a plain `RemotePolicy`.

        Built on read from the current field values (a property, so it follows
        `model_copy(update=...)` and override rebuilds; never stored).
        """
        return RemotePolicy.model_validate(
            {name: getattr(self, name) for name in _RemotePolicyBase.model_fields}
        )

    @model_validator(mode="after")
    def _policy_is_consistent(self) -> Self:
        if self.excluded_repos and not self.restrict_host:
            raise ValueError(f"{self._label}.excluded_repos requires restrict_host=true")
        if self.mount_roots and not self.restrict_host:
            raise ValueError(f"{self._label}.mount_roots requires restrict_host=true")
        paths = [root.path for root in self.mount_roots]
        if len(paths) != len(set(paths)):
            raise ValueError(f"{self._label}.mount_roots contains duplicate paths")
        return self

    @field_validator("excluded_repos")
    @classmethod
    def _validate_excluded_repos(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError(f"{cls._label}.excluded_repos contains duplicates")
        if any(not _PREFIX_RE.fullmatch(value) for value in values):
            raise ValueError(
                f"{cls._label}.excluded_repos entries must be valid container prefixes"
            )
        return values


class RemotePolicy(_RemotePolicyBase):
    files: bool | None = Field(
        default=None,
        description=(
            "Let remote sessions use SFTP/SCP on container repositories only. "
            "Unset follows commands.mode: on with full, off otherwise."
        ),
    )

    def files_enabled(self) -> bool:
        return self.files if self.files is not None else self.commands.mode == "full"

    @property
    def policy(self) -> RemotePolicy:
        return RemotePolicy.model_validate(
            {name: getattr(self, name) for name in RemotePolicy.model_fields}
        )


class RemoteSSHConfig(RemotePolicy):
    """`remote.ssh`: the SSH-only settings on top of the shared `RemotePolicy`.

    The policy fields and their defaults are the shared ones.
    """

    _label: ClassVar[str] = "remote.ssh"
    listen: str = Field(
        default="127.0.0.1",
        description="IP address the SSH server binds to.",
    )
    port: int = Field(
        default=8022,
        ge=1,
        le=65535,
        description="TCP port the SSH server listens on.",
    )
    dashboard: bool = Field(
        default=True,
        description="Whether SSH clients may open the dashboard.",
    )
    console: bool = Field(
        default=True,
        description="Enable the interactive JailBee console entry point.",
    )
    exec: bool = Field(
        default=True,
        description="Enable one-shot JailBee command routing.",
    )
    default_entrypoint: Literal["help", "dashboard", "console"] = Field(
        default="help",
        description="Entry point opened when an SSH client supplies no command.",
    )
    waypipe: bool = Field(
        default=True,
        description=(
            "Let `waypipe ssh` sessions launch GUI apps as native windows on "
            "the client. Each container reaches only its own waypipe server. "
            "On by default."
        ),
    )
    gpg: bool = Field(
        default=False,
        description=(
            "Let a `jb remote ssh` client forward its gpg-agent "
            "(`RemoteForward /jailbee/gpg-agent <agent-extra-socket>`); while "
            "the forward is up, every `gpg.enabled` container uses the client's "
            "keys instead of the host's agent. Containers pick the change up "
            "on their next start. Off by default."
        ),
    )

    @field_validator("listen")
    @classmethod
    def _listen_is_an_ip_literal(cls, value: str) -> str:
        ipaddress.ip_address(value)
        return value

    @model_validator(mode="before")
    @classmethod
    def _fold_legacy_gui(cls, data: object) -> object:
        # Here as well as in `normalize_remote_ssh_gui`: a model built from a
        # mapping that never went through the loader (a serve override, a
        # policy JSON, a test) must read `gui` the same way.
        if isinstance(data, Mapping):
            folded, _ = fold_legacy_gui(data, "remote.ssh")
            return folded
        return data

    @model_validator(mode="after")
    def _entrypoints_are_usable(self) -> Self:
        if not (self.dashboard or self.console or self.exec):
            raise ValueError("remote.ssh must enable at least one entry point")
        if self.default_entrypoint != "help" and not getattr(self, self.default_entrypoint):
            raise ValueError("remote.ssh.default_entrypoint must be an enabled entry point")
        return self


class RemoteWebAuthConfig(BaseModel):
    """`remote.web.auth`: how browsers log in to the web dashboard."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(
        default=True,
        description=(
            "Require a login (one-time PIN) before the web dashboard serves anything. "
            "Never relaxed for requests from localhost: behind a reverse proxy or an "
            "SSH tunnel every request comes from localhost."
        ),
    )

    allow_unauthenticated_remote: bool = Field(
        default=False,
        description=(
            "With auth.enabled false, allow the server to listen on a non-loopback "
            "address. Anyone who can reach the port then sees the dashboard, and a "
            "reverse proxy or SSH tunnel to the port bypasses auth too."
        ),
    )


class RemoteWebUploadsConfig(BaseModel):
    """Limits on browser uploads to an agent session."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(default=True, description="Allow attachments in agent messages.")
    max_file_mib: int = Field(default=25, ge=1, description="Maximum attachment size in MiB.")
    max_files: int = Field(default=10, ge=1, description="Maximum attachments per message.")
    max_request_mib: int = Field(
        default=50, ge=1, description="Maximum multipart request size in MiB."
    )

    @model_validator(mode="after")
    def _request_covers_file(self) -> Self:
        if self.max_request_mib < self.max_file_mib:
            raise ValueError("max_request_mib must be at least max_file_mib")
        return self


class RemoteWebFilesConfig(BaseModel):
    """Read-only container file access in the web dashboard."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(default=True, description="Allow reading container files.")
    max_view_mib: int = Field(default=2, ge=1, description="Maximum viewed file size in MiB.")
    max_download_mib: int = Field(
        default=50, ge=1, description="Maximum downloaded file size in MiB."
    )
    max_dir_entries: int = Field(default=2000, ge=1, description="Maximum folder entries returned.")

    @model_validator(mode="after")
    def _download_covers_view(self) -> Self:
        if self.max_download_mib < self.max_view_mib:
            raise ValueError("max_download_mib must be at least max_view_mib")
        return self


class RemoteWebConfig(_RemotePolicyBase):
    """`remote.web`: the web server settings on top of the shared `RemotePolicy`.

    The policy fields have the same defaults as `remote.ssh` and `restrict_host`
    is forced on: the web never gets host access. `listen`, `port` and `auth`
    belong to the web server (spec #109) and never reach `policy`.
    """

    _label: ClassVar[str] = "remote.web"
    listen: str = Field(
        default="127.0.0.1",
        description="IP address the web dashboard server binds to.",
    )
    port: int = Field(
        default=8910,
        ge=1,
        le=65535,
        description="TCP port the web dashboard server listens on.",
    )
    auth: RemoteWebAuthConfig = Field(
        default_factory=RemoteWebAuthConfig,
        description="Browser login settings for the web dashboard.",
    )
    uploads: RemoteWebUploadsConfig = Field(
        default_factory=RemoteWebUploadsConfig,
        description="Agent message attachment settings and size limits.",
    )

    files: RemoteWebFilesConfig = Field(
        default_factory=RemoteWebFilesConfig,
        description="Read-only container file settings and limits.",
    )

    @field_validator("files", mode="before")
    @classmethod
    def _legacy_files_boolean(cls, value: object) -> object:
        if isinstance(value, bool):
            warnings.warn(
                "remote.web.files as a boolean is deprecated; use "
                "remote.web.files.enabled instead.",
                FutureWarning,
                stacklevel=2,
            )
            return {"enabled": value}
        return value

    @field_validator("listen")
    @classmethod
    def _listen_is_an_ip_literal(cls, value: str) -> str:
        ipaddress.ip_address(value)
        return value

    @model_validator(mode="after")
    def _host_restriction_is_forced(self) -> Self:
        if not self.restrict_host:
            raise ValueError(
                "remote.web.restrict_host cannot be false: the web is always host-restricted"
            )
        return self

    @model_validator(mode="after")
    def _login_off_fails_closed(self) -> Self:
        """Without a login, unset command and orchestration rights default off.

        SSH has no unauthenticated mode, so its defaults (which the web shares)
        must not reach anonymous browsers. Agent chat follows `commands` when
        unset, so it closes too. Explicit values are honoured. The derived values
        are written to `__dict__`, so they never count as explicitly set.
        """
        if self.auth.enabled:
            return self
        if "commands" not in self.model_fields_set:
            self.__dict__["commands"] = RemoteCommandPolicy()
        if "orchestration" not in self.model_fields_set:
            self.__dict__["orchestration"] = "off"
        return self


class RemoteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ssh: RemoteSSHConfig = Field(
        default_factory=RemoteSSHConfig,
        description="Host-global SSH server settings.",
    )
    web: RemoteWebConfig = Field(
        default_factory=RemoteWebConfig,
        description=(
            "Host-global web policy: the same permission settings and defaults as "
            "`remote.ssh`, host restriction always on."
        ),
    )
