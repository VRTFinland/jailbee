"""Global (host-level) configuration.

Stored at $XDG_CONFIG_HOME/jailbee/global.yaml (default
~/.config/jailbee/global.yaml). Optional file — if absent, defaults are used.
Carries `docker_registry_mirror`, `loose_auto_revert`, `mount_auto_revert`,
`credentials`, `litellm`, the `ls` column preferences and the dashboard settings.

Per-repo configuration lives in <repo>/.jailbee/config.yaml — see config.py.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
)

from jailbee.config import (
    ColumnConfig,
    ConfigError,
    Credentials,
    LooseAutoRevert,
    MountAutoRevert,
    _columns_already_sanitized,
    _split_host_keys,
)
from jailbee.config.common import service_storage_pool_from_raw
from jailbee.config.models_litellm import LiteLLMConfig
from jailbee.config.models_orchestration import OrchestrationHostConfig
from jailbee.config.models_remote import RemoteConfig
from jailbee.context_levels import ContextLevelRule
from jailbee.notification_types import DEFAULT_NOTIFICATION_TYPES, NotificationType
from jailbee.paths import expand_path, xdg_data_home


def _expand(value: str | Path) -> Path:
    return expand_path(value)


PathExpanded = Annotated[Path, BeforeValidator(_expand)]


def default_global_config_path() -> Path:
    """Return ~/.config/jailbee/global.yaml (or $XDG_CONFIG_HOME/jailbee/global.yaml)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "jailbee" / "global.yaml"


def _default_registry_data_dir() -> Path:
    return xdg_data_home() / "jailbee" / "registry"


class DockerRegistryMirror(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: int = Field(
        default=3128,
        description="Port the rpardini registry-proxy listens on inside the mirror container.",
    )
    data_dir: PathExpanded = Field(
        default=None,  # type: ignore[assignment]
        description=(
            "Host directory bind-mounted into the mirror container for its cache and "
            "CA storage. Defaults to `<xdg_data_home>/jailbee/registry`, computed "
            "after init since it depends on `Path.home()`."
        ),
    )
    image: str = Field(
        default="rpardini/docker-registry-proxy:0.7.0",
        description=(
            "OCI image tag the mirror container runs. Pinned to a specific tag rather "
            "than `latest`, since an upgrade should be deliberate."
        ),
    )
    # bool-first ordering follows the `Stacks.java: bool | str` idiom for
    # three-valued keys in this codebase; pydantic binds YAML `true`/`false`
    # to bool either way here, since `Literal["auto"]` cannot accept a bool.
    enabled: bool | Literal["auto"] = Field(
        default="auto",
        description=(
            "Whether the mirror is wired into containers' egress and `/etc/hosts`. "
            "`auto` (default) turns it on only for repos that show a signal they need "
            "Docker — see `docker_daemon.mirror_wanted` for the exact signals. `true` "
            "forces it on for every repo on the host; `false` turns off all "
            "mirror-related work regardless of what any repo asks for."
        ),
    )

    def model_post_init(self, __context: object) -> None:
        # Default is computed (uses Path.home()), so we set it post-init.
        if self.data_dir is None:
            object.__setattr__(self, "data_dir", _default_registry_data_dir())


class ScratchConfig(BaseModel):
    """Defaults for a directory that has no `.jailbee/config.yaml`.

    `config` is a repo-config document — the same schema as
    `.jailbee/config.yaml` — merged as the repo layer by
    `config.load_repo_config` when there is no file to read. Deliberately
    untyped here: declaring the `Config` schema a second time would create a
    second place to keep in sync with every future config key, and the real
    validator runs on it anyway at synthesis time.

    `enabled: false` restores the pre-feature behaviour — a missing config
    file is `ConfigNotFoundError` everywhere.
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(
        default=True,
        description=(
            "Whether `jailbee` synthesizes a repo config for a directory with no "
            "`.jailbee/config.yaml`. `false` restores the pre-feature behaviour: a "
            "missing config file is `ConfigNotFoundError` everywhere."
        ),
    )
    config: dict[str, object] = Field(
        default_factory=dict,
        description=(
            "Raw repo-config overrides applied on top of the built-in defaults for a "
            "directory with no `.jailbee/config.yaml`. Same shape as "
            "`.jailbee/config.yaml` itself — validated against the `Config` schema at "
            "synthesis time, not here."
        ),
    )


class ConfigEditPolicy(BaseModel):
    """How `jailbee config edit` writes the file it saves."""

    model_config = ConfigDict(extra="forbid")
    write_policy: Literal["auto", "patch", "regenerate"] = Field(
        default="auto",
        description=(
            "How `jailbee config edit` writes a file it saves. `patch` touches only the "
            "keys you changed and leaves comments, key order and formatting alone. "
            "`regenerate` rewrites the whole file with jailbee's own generated comments, "
            "which drops any note you wrote in it. `auto` picks per layer — `regenerate` "
            "for this file, which jailbee owns and nobody reviews, and `patch` for a "
            "repo's `.jailbee/config.yaml`, which is committed and read as a PR diff. "
            "`jailbee config edit --write patch|regenerate` overrides this for one run."
        ),
    )


class DashboardRefresh(BaseModel):
    """How often the shared dashboard state service gathers, for every dashboard."""

    model_config = ConfigDict(extra="forbid")
    interval: float = Field(
        default=3.0,
        gt=0,
        description="Seconds between base-state gathers (incus list, CPU, jobs). Floored at 0.5.",
    )
    git_interval: float = Field(
        default=10.0,
        gt=0,
        description=(
            "Seconds between git-status probes (one `incus exec` per running "
            "container). Never faster than `interval`."
        ),
    )
    git: bool = Field(default=True, description="Probe git status at all.")
    agent_activity: bool = Field(
        default=True,
        description=(
            "Read each live agent session's transcript for the details panel's "
            "activity lines: last tool, last message, subagent and shell counts. "
            "Off: no transcript is ever read."
        ),
    )


class RemoteTerminalNotifications(BaseModel):
    """Independent opt-in for terminal notifications over remote SSH."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = Field(
        default=False, description="Enable terminal dashboard notifications in remote sessions."
    )


class TerminalNotificationConfig(BaseModel):
    """Host user's terminal dashboard delivery preferences."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    archive_expiry: str | int = Field(
        default="1h", description="Archive expiry duration; 0 or never disables it."
    )

    @field_validator("archive_expiry", mode="before")
    @classmethod
    def validate_archive_expiry(cls, value: object) -> object:
        if value == "never" or (type(value) is int and value == 0) or value == "0":
            return value
        if (
            not isinstance(value, str)
            or len(value) < 2
            or value[-1] not in "smhd"
            or not value[:-1].isascii()
            or not value[:-1].isdigit()
        ):
            raise ValueError("archive_expiry must use s, m, h, or d units, or be 0 or never")
        return value if int(value[:-1]) else "never"

    @property
    def archive_expiry_seconds(self) -> int | None:
        if self.archive_expiry in (0, "0", "never"):
            return None
        duration = str(self.archive_expiry)
        return int(duration[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[duration[-1]]

    enabled: bool = Field(
        default=True, description="Enable terminal dashboard desktop notifications."
    )
    remote: RemoteTerminalNotifications = Field(
        default_factory=RemoteTerminalNotifications,
        description="Remote terminal notification preferences; editable over SSH.",
    )
    method: Literal["auto", "dbus", "osc", "off"] = Field(
        default="auto",
        description=(
            "Auto: notify-send with a local display and session bus; OSC otherwise or over SSH."
        ),
    )
    osc9: bool = Field(
        default=False, description="Use OSC 9 instead of OSC 777 for terminal delivery."
    )
    types: list[NotificationType] = Field(
        default_factory=lambda: list(DEFAULT_NOTIFICATION_TYPES),
        description="Enabled notification types; successful actions are opt-in.",
    )


class PromptCacheTtl(BaseModel):
    """One model-id glob and the prompt-cache TTL of the models it matches."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    match: str = Field(
        min_length=1,
        description="Shell-style glob matched against the session's model id, e.g. `claude-*`.",
    )
    minutes: float = Field(gt=0, description="Prompt-cache lifetime of a matching model.")


class DashboardConfig(BaseModel):
    """Host-wide dashboard settings. Columns live in each dashboard's own settings."""

    model_config = ConfigDict(extra="forbid")
    refresh: DashboardRefresh = Field(
        default_factory=DashboardRefresh,
        description=(
            "How often the shared state service gathers for every open dashboard. "
            "Read when the service starts; it exits once no dashboard is open."
        ),
    )
    notifications: TerminalNotificationConfig = Field(
        default_factory=TerminalNotificationConfig,
        description=(
            "Host-global terminal dashboard notifications; editable in Settings > Notifications."
        ),
    )
    prompt_cache_ttl: list[PromptCacheTtl] = Field(
        default_factory=list,
        description=(
            "Prompt-cache TTL per model, for the cooling/cold cache marker on each agent "
            "session (web and terminal dashboards). A Claude session's transcript comes "
            "first: the TTL (5 min or 1 h) of its latest cache-writing turn is used; these "
            "rows are the fallback when it records none. Rows are tried in order before the "
            "built-in ones (`claude-*` 5 min, `gpt-*` and `o[0-9]*` 30 min); the first glob "
            "matching the session's model id wins, and an unmatched or unknown model gets "
            "5 min. The marker turns cooling at 80 % of the TTL and cold at 100 %. Read "
            "when the state service starts: close every dashboard, including web dashboard "
            "tabs, and wait about a minute for it to exit to apply a change."
        ),
    )
    mouse: bool = Field(
        default=True,
        description=(
            "Terminal dashboard: clicks, wheel and hover. False leaves the mouse to the "
            "terminal (text selection); `m` toggles it for one session."
        ),
    )


class GlobalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # default_factory ensures DockerRegistryMirror's model_post_init re-runs
    # per GlobalConfig instance, picking up current $XDG_DATA_HOME each time.
    docker_registry_mirror: DockerRegistryMirror = Field(
        default_factory=DockerRegistryMirror,
        description=(
            "Host-global overrides for the rpardini Docker-registry-proxy mirror "
            "shared by every repo on this host — whether it's wired in, which "
            "port/image it runs, and where its cache lives. Host-level only: a repo's "
            "`.jailbee/config.yaml` can only add `extra_registries`, not touch this "
            "block."
        ),
    )
    loose_auto_revert: LooseAutoRevert = Field(
        default_factory=LooseAutoRevert,
        description=(
            "Host-wide default for auto-reverting `jailbee net loose` back to the "
            "previous network mode after a TTL. A repo's own `loose_auto_revert` "
            "block in `.jailbee/config.yaml` overrides this field-by-field — but not "
            "by reading this field: `loose_auto_revert` isn't host-level "
            "(`common.py`'s `_HOST_LEVEL_KEYS`), so a loaded `global.yaml` never "
            "populates this instance; the effective value comes from "
            "`Config.effective_loose_auto_revert()` instead."
        ),
    )
    mount_auto_revert: MountAutoRevert = Field(
        default_factory=MountAutoRevert,
        description=(
            "Host-wide default for auto-detaching optional mounts after a TTL. A "
            "repo's own `mount_auto_revert` block overrides this field-by-field; "
            "resolve with `Config.effective_mount_auto_revert()`."
        ),
    )
    ls: ColumnConfig = Field(
        default_factory=ColumnConfig,
        description=(
            "Host-wide default set of columns `jailbee ls` shows. A repo's own `ls` "
            "block in `.jailbee/config.yaml` overrides this field-by-field — naming "
            "`fields` there replaces this list outright rather than appending to it."
        ),
    )
    context_levels: list[ContextLevelRule] = Field(
        default_factory=list,
        description=(
            "Context severity rules shared by the dashboards and broker. First matching "
            "model glob wins. A '*' rule also covers unknown models. Without a match, "
            "warn at 150k or 70%, and high at 300k or 90%."
        ),
    )
    dashboard: DashboardConfig = Field(
        default_factory=DashboardConfig,
        description=(
            "Host-wide dashboard settings: `refresh` sets how often every dashboard "
            "updates, plus terminal notifications and mouse. Columns are chosen in "
            "each dashboard's own settings."
        ),
    )
    credentials: Credentials = Field(
        default_factory=Credentials,
        description=(
            "Lets several repos on this host share one Claude Code login instead of "
            "each needing its own `/login`. Host-level only — setting this or the "
            "computed `credential_group` in a repo's `.jailbee/config.yaml` is "
            "rejected at load time."
        ),
    )
    scratch: ScratchConfig = Field(
        default_factory=ScratchConfig,
        description=(
            "Defaults for a directory that has no `.jailbee/config.yaml`. Host-level "
            "only: a repo's own config file cannot set this — it would be an unknown "
            "top-level key there."
        ),
    )
    update_check: bool = Field(
        default=True,
        description=(
            "Whether jailbee tells you when a newer release is on PyPI. The check "
            "itself never runs on a command's path: a command reads the last answer "
            "from its state database and, when that is over a day old, starts a "
            "detached probe that fetches "
            "`https://pypi.org/pypi/jailbee/json` for the next run. Nothing "
            "identifying you or your repos is sent. `false` turns it off, as does "
            "`JAILBEE_NO_UPDATE_CHECK=1` for a single command. Host-level only "
            "(`common.py`'s `_HOST_LEVEL_KEYS`): whether your machine talks to PyPI "
            "is not a repo's decision."
        ),
    )
    default_command: Literal["dashboard", "console", "help"] = Field(
        default="dashboard",
        description=(
            "What `jailbee` run with no arguments opens on a terminal: the TUI "
            "`dashboard`, the interactive `console`, or `help`. "
            "Without a terminal (a pipe, a script, `JAILBEE_NONINTERACTIVE`) it "
            "always prints help. Host-level only (`common.py`'s `_HOST_LEVEL_KEYS`)."
        ),
    )
    install_host_skills: bool = Field(
        default=False,
        description=(
            "When true, `jailbee setup` installs jailbee's bundled skills for every "
            "skill-capable agent it finds on this host (claude, codex, gemini, "
            "opencode), each in its own skills directory, and `jailbee doctor` "
            "verifies them. Off by default: the containers get their skills without "
            "any host action, and which agents run on the host itself is the user's "
            "call. Host-level only (`common.py`'s `_HOST_LEVEL_KEYS`)."
        ),
    )
    agent_instructions: bool = Field(
        default=True,
        strict=True,
        description=(
            "When true (default), a built-in JailBee preamble and optional host "
            "`~/.config/jailbee/AGENTS.md` are staged and mounted read-only as each "
            "wired agent's host-wide instructions (Claude: `/etc/claude-code/CLAUDE.md`). "
            "`false` skips sync and omits the mount, retaining "
            "host staging. Apply in each repo and restart running containers to "
            "remove existing mounts. Host-level "
            "only (`common.py`'s `_HOST_LEVEL_KEYS`)."
        ),
    )
    config_edit: ConfigEditPolicy = Field(
        default_factory=ConfigEditPolicy,
        description=(
            "Settings for `jailbee config edit` itself. Host-level only "
            "(`common.py`'s `_HOST_LEVEL_KEYS`): how your own files get written is a "
            "personal editing habit, so a repo's `.jailbee/config.yaml` cannot set it."
        ),
    )
    remote: RemoteConfig = Field(
        default_factory=RemoteConfig,
        description=(
            "Remote access settings shared by every repo on this host. Host-level only: "
            "a repo's `.jailbee/config.yaml` cannot enable or broaden remote access."
        ),
    )
    litellm: LiteLLMConfig = Field(
        default_factory=LiteLLMConfig,
        description=(
            "Claude Code on non-Anthropic models through a jailbee-managed LiteLLM "
            "proxy: routes, profiles and `claude-jb`'s default. Host-level only: "
            "routes name this host's proxy and subscription login."
        ),
    )
    orchestration: OrchestrationHostConfig = Field(
        default_factory=lambda: OrchestrationHostConfig(),
        description=(
            "Orchestration profiles: which containers may spawn and manage child "
            "containers, and what they may hand on. Host-level only."
        ),
    )
    # Not a field: `defaults:` is a repo-layer key and is discarded from the
    # host-level model, so there is nothing to validate or edit here. It is
    # lifted out of the raw `global.yaml` by `validate_global_raw` for the
    # host-wide service containers (egress proxy, registry mirror, LiteLLM,
    # display), which belong to no repo and so cannot read a repo's config.
    _service_storage_pool: str | None = PrivateAttr(default=None)
    # `default_command: gui` named the Qt dashboard, removed in 2.0. The value is
    # accepted rather than rejected (a hard error would block every command) and
    # loads as `dashboard`; this records that the file said otherwise, for the
    # bare-`jb` notice and the doctor warning.
    _retired_default_command: bool = PrivateAttr(default=False)

    @property
    def retired_default_command(self) -> bool:
        """True when the file held the removed `default_command: gui`."""
        return self._retired_default_command

    @property
    def service_storage_pool(self) -> str | None:
        """`defaults.storage_pool` from `global.yaml`; None leaves the pool to the profile."""
        return self._service_storage_pool


_LS_DEFAULT = ColumnConfig()


def validate_global_raw(
    raw: dict[str, object],
    path: Path,
    *,
    emit_hint: bool = True,
) -> GlobalConfig:
    """Validate the host-level half of an already-parsed `global.yaml`.

    `global.yaml` is also the source for Config-layer overlay keys (gpg,
    ssh, chrome, jetbrains, host_mounts, ...). Those are split out by
    `_split_host_keys()` at `load_config()` time; here we discard them
    and validate only the host-level subset.

    Genuine schema problems (a ``docker_registry_mirror``/``ls``
    block shaped wrong — e.g. ``fields`` not a list) raise
    ``ConfigError``: those are host-level keys, and unlike a column *name*
    typo (see ``load_global_config``) there is nothing sensible to recover
    to.

    `emit_hint` mirrors `config.loader.load_config_from_layers`: the
    full-screen config editor calls this synchronously from its save handler
    and passes `False`, so a save never prints to the terminal the editor owns.

    Split from ``_load_unsanitized`` so a caller holding a mapping that is
    not on disk — the config editor validating a staged global layer
    before writing it — can reach the same rules. `path` is used only to
    label errors. The mirror of `config.loader.load_config_from_layers`
    on the `Config` side, and the reason that seam is symmetric: without
    it, ten of the twelve host-level paths the editor offers would be
    written unvalidated.
    """
    # Every global load path comes through here: `github.api_tokens` and
    # `credentials.repos` (retired in 2.0, `jailbee config migrate` moves them)
    # must not be skipped by a loader that never reaches `load_config`.
    from jailbee.config.retired import check_layers

    check_layers((("global", str(path), raw),))
    host_raw, _ = _split_host_keys(raw)
    retired_gui = host_raw.get("default_command") == "gui"
    if retired_gui:
        host_raw = {**host_raw, "default_command": "dashboard"}
    try:
        config = GlobalConfig.model_validate(host_raw)
        config._retired_default_command = retired_gui
        allow = config.remote.ssh.commands.allow
        if allow:
            from jailbee.remote_ssh.router import known_command_paths

            unknown = sorted(set(allow) - known_command_paths())
            if unknown:
                joined = ", ".join(unknown)
                from jailbee.removed_commands import message

                notes = [m for u in unknown if (m := message(tuple(u.split()), [])) is not None]
                detail = "".join(f"\n  {n}" for n in notes)
                raise ValueError(f"unknown remote Jailbee command path(s): {joined}{detail}")
        config._service_storage_pool = service_storage_pool_from_raw(raw)
        return config
    except ValidationError as e:
        # Unchained: the ValidationError carries `input_value`, a pasted key
        # included, into any traceback that prints the cause.
        raise ConfigError(
            f"Global config validation failed in {path}:\n{_validation_text(e)}"
        ) from None
    except ValueError as e:
        raise ConfigError(f"Global config validation failed in {path}:\n{e}") from e


def _validation_text(error: ValidationError) -> str:
    """Pydantic's own text, or input-free lines when a `litellm` value is at fault.

    `litellm.routes.<r>.api_key` takes a secrets.env *name*; someone who pastes
    the key itself would otherwise get it echoed back as `input_value`.
    `hide_input_in_errors` on the nested model does not help: pydantic honours
    it only on the model being validated, which here is `GlobalConfig`.
    """
    from jailbee.config.models_litellm import input_free_lines

    if not any(err["loc"][:1] == ("litellm",) for err in error.errors(include_url=False)):
        return str(error)
    return input_free_lines(error)


def _load_unsanitized(path: Path) -> GlobalConfig:
    """Load global config with schema validation but no column-block recovery.

    A missing file is an ordinary state and yields a defaulted
    ``GlobalConfig``. Bad YAML and a non-mapping top level raise
    ``ConfigError``; everything past the parse is
    ``validate_global_raw``'s.

    Shared by ``load_global_config`` (which sanitizes the result before
    returning it) and ``global_config_issues`` (which inspects it as-is, so
    `jailbee config validate` still sees exactly what's wrong).
    """
    if not path.exists():
        return GlobalConfig()
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ConfigError(f"Top level of {path} must be a mapping; got {type(raw).__name__}.")
    from jailbee.config.retired import check_layers

    check_layers([("global", str(path), raw)])
    return validate_global_raw(raw, path)


def load_global_config(path: Path) -> tuple[GlobalConfig, list[str]]:
    """Load global config; return (config, warnings).

    ``warnings`` lists column-name problems in the ``ls`` block that were
    fixed up rather than rejected — an unknown name
    dropped, a duplicate collapsed, an empty ``fields`` reset to the
    built-in default set (see ``config.sanitize_column_blocks``). Those
    blocks are host-level (``config._HOST_LEVEL_KEYS``) and read on every
    path that renders a table, so a typo there must never be fatal: it is a
    personal display preference, and breaking an unrelated command over a
    cosmetic typo is the wrong trade — the same principle that keeps a
    column preference from narrowing `--format json`. `cli._load_global()`
    is the one place ``warnings`` gets surfaced (via `tui.warn`); the
    dashboards (`jailbee.dashboard.model.global_config_or_defaults`) get the sanitized
    config and otherwise ignore the list.

    Genuine host-level schema problems (bad YAML, a malformed
    ``docker_registry_mirror``, ...) are a different matter and still raise
    ``ConfigError`` — see ``_load_unsanitized``. `jailbee config validate`
    reports column-name problems as errors instead of recovering from them
    — see ``global_config_issues``.
    """
    gcfg = _load_unsanitized(path)

    # Early return: both blocks already look exactly like their defaults
    # (the common case — most repos never touch column config), so skip
    # building `lifecycle.ls_field_specs`'s full field list just to confirm
    # nothing needs fixing. This loader runs on the dashboard's refresh
    # cadence (`jailbee.dashboard.model.gather_rows` calls it once per tick), so the
    # saved work is not one-time — the global-layer twin of `load_config`'s
    # short-circuit for the repo layer; see `_columns_already_sanitized` for
    # why comparing by value here is safe.
    if _columns_already_sanitized([(gcfg.ls, _LS_DEFAULT)]):
        return gcfg, []

    # Local import: config.py imports names from this module, so a
    # module-level import would form a cycle.
    from jailbee.config import sanitize_column_blocks

    fixed, warnings = sanitize_column_blocks([("ls", gcfg.ls)])
    gcfg = gcfg.model_copy(update=fixed)
    return gcfg, warnings


def global_config_issues(path: Path) -> list[str]:
    """Column-block problems in `global.yaml`, reported rather than fixed up.

    For `jailbee config validate`: unlike ordinary loading (`load_global_config`,
    which recovers from these so no other command breaks over a typo), the
    one command whose job is validating config should still fail on one,
    with the allowed names listed — the same treatment `Config.validate_runtime`
    gives the equivalent repo-level blocks.

    Raises ``ConfigError`` for a genuine host-level schema problem, same as
    `load_global_config` — those stay fatal everywhere, including here.
    """
    from jailbee.config import validate_column_blocks

    gcfg = _load_unsanitized(path)
    issues = validate_column_blocks([("global.ls", gcfg.ls)])
    return issues
