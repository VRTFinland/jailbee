"""Loaders that turn `.jailbee/config.yaml` (plus `global.yaml`) into a
validated `Config`.

Layering rules: scalars override, lists append (`[]` resets), dicts
deep-merge. See `common.deep_merge()` and docs/config.md for details.
"""

from __future__ import annotations

import functools
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from jailbee.config.common import (
    SCRATCH_ORIGIN_SUFFIX,
    _copy,
    _parse_yaml_text,
    _read_yaml_or_empty,
    _split_host_keys,
    deep_merge,
    merge_apps_raw,
    normalize_credentials_key,
    service_storage_pool_from_raw,
)
from jailbee.config.errors import ConfigError, ConfigNotFoundError
from jailbee.config.legacy_pr import fold_legacy_pr_keys
from jailbee.config.local_layer import (
    local_config_path,
    local_litellm_overlay,
    local_orchestration_overlay,
    repo_litellm_view,
    split_local_raw,
    token_perms_warning,
)
from jailbee.config.models_agents import AutostartStage
from jailbee.config.models_columns import (
    _COLUMN_DEFAULT,
    _columns_already_sanitized,
    sanitize_column_blocks,
)
from jailbee.config.models_golden import _RESERVED_PROVISION_ENV_KEYS
from jailbee.config.models_host import (
    _CACHE_NAME_RE,
    _PREFIX_RE,
    POOL_PRESETS,
    slugify_prefix,
)
from jailbee.config.models_litellm import LiteLLMConfig, input_free_lines
from jailbee.config.models_net import Credentials
from jailbee.config.models_orchestration import (
    AgentsRunnerLayers,
    OrchestrationHostConfig,
    OrchestrationView,
    RepoOrchestration,
    build_view,
    peel_agents_runner,
)
from jailbee.config.retired import _check_agents_spelling, check_layers
from jailbee.config.root import Config
from jailbee.constants import LEGACY_REMOVAL_VERSION
from jailbee.git import DEFAULT_REMOTE, detect_default_branch, detect_upstream_remote
from jailbee.paths import REPO_CONFIG_DIRS, repo_config_path_warned, xdg_data_home

if TYPE_CHECKING:
    from collections.abc import Sequence

    from jailbee.config.models_net import LocalCredentials

    # Runtime import would be a cycle: `global_config` imports from
    # `jailbee.config` at module level. `from __future__ import annotations`
    # keeps the `scratch_repo_layer` annotation a string, so this is enough.
    from jailbee.global_config import ScratchConfig


def _credentials_from_host_raw(
    host_raw: dict[str, object],
    origin: Path,
) -> Credentials:
    """Validate the host layer's `credentials` block.

    A second validation site for the same model class — `GlobalConfig` also
    carries it, so `jailbee config validate` and `doctor` see it through
    `load_global_config`. Only the error wrapper differs; the shape cannot
    drift because both validate `Credentials`.

    Resolution happens here rather than in `_build_config_from_dict` because
    it needs `container_prefix`, which that function derives, and because
    `_build_config_from_dict` has callers that never see the host layer.
    """
    block = host_raw.get("credentials")
    if block is None:
        return Credentials()
    try:
        return Credentials.model_validate(block)
    except ValidationError as e:
        raise ConfigError(f"Invalid `credentials` in {origin}:\n{e}") from e


def _agent_instructions_from_host_raw(host_raw: dict[str, object], origin: str) -> bool:
    value = host_raw.get("agent_instructions", True)
    if not isinstance(value, bool):
        raise ConfigError(f"`agent_instructions` in {origin} must be true or false, got {value!r}")
    return value


def _litellm_from_host_raw(host_raw: dict[str, object], origin: str) -> LiteLLMConfig:
    """Validate the host `litellm:` block; `GlobalConfig` does too, for its own callers.

    Input-free and unchained, like `global_config.validate_global_raw`.
    """
    try:
        return LiteLLMConfig.model_validate(host_raw.get("litellm") or {})
    except ValidationError as e:
        raise ConfigError(
            f"Invalid `litellm` in {origin}:\n{input_free_lines(e, ('litellm',))}"
        ) from None


def _repo_orchestration(block: object, origin: str) -> RepoOrchestration:
    """Validate a repo's `orchestration:` block; it may only narrow."""
    if block is None:
        return RepoOrchestration()
    if isinstance(block, dict):
        for key in ("profiles", "default_profile"):
            if key in block:
                raise ConfigError(
                    f"`orchestration.{key}` is not allowed in repo .jailbee/config.yaml: "
                    "profiles grant rights and are host-local. Set them in "
                    "~/.config/jailbee/global.yaml or "
                    f"{local_config_path('<container_prefix>')}."
                )
    try:
        return RepoOrchestration.model_validate(block)
    except ValidationError as e:
        raise ConfigError(f"Invalid `orchestration` in {origin}:\n{e}") from e


def _orchestration_view(
    host_raw: dict[str, object],
    local: OrchestrationHostConfig | None,
    repo: RepoOrchestration,
    global_from: str,
    local_from: str,
    agents: AgentsRunnerLayers | None = None,
) -> OrchestrationView:
    try:
        host = OrchestrationHostConfig.model_validate(
            host_raw.get("orchestration") or {}, context={"partial": True}
        )
    except ValidationError as e:
        raise ConfigError(f"Invalid `orchestration` in {global_from}:\n{e}") from e
    try:
        return build_view(host, local, repo, agents)
    except ValueError as e:
        raise ConfigError(
            f"Invalid `orchestration`: {e} (profiles come from {global_from} and "
            f"{local_from}; the default may be set in either)."
        ) from None


def _validate_pooled_caches(cfg: Config) -> None:
    """Reject `pooled_caches` keys that name nothing, have no preset, or
    try to un-pool a `PoolPreset.pool_only` cache."""
    if not cfg.pooled_caches:
        return
    caches = {c.name: c for c in cfg.effective_shared_caches()}
    for name, wanted in cfg.pooled_caches.items():
        cache = caches.get(name)
        if cache is None:
            raise ConfigError(
                f"pooled_caches: no shared cache named '{name}'. "
                f"Known names: {', '.join(sorted(caches))}"
            )
        if wanted and cache.pool is None:
            raise ConfigError(
                f"pooled_caches: '{name}' has no builtin pool preset. "
                f"Give the shared_caches entry an explicit `pool:` block instead."
            )
        preset = POOL_PRESETS.get(name)
        if not wanted and preset is not None and preset.pool_only:
            remedy = (
                "Set `browsers.chrome.enabled: false` to turn Chrome off instead."
                if name == "chrome-profile"
                else "Disable the integration that adds it instead."
            )
            raise ConfigError(
                f"pooled_caches: '{name}' cannot be un-pooled — its host "
                f"directory is the pool root itself, so a plain shared mount "
                f"would point every container at the pool's own `slots/` and "
                f"`by-container/`. {remedy}"
            )


def _derive_repo_root(config_path: Path) -> Path:
    """repo_root = directory containing .jailbee/.

    Standard case: config_path = <repo>/.jailbee/config.yaml → parent.parent = <repo>.
    Override case (jailbee -c /weird/path.yaml): we still take parent.parent. The
    --config flag is a debug tool and accepts odd inputs.
    """
    return config_path.parent.parent


def derive_prefix(merged_raw: dict[str, object], config_path: Path) -> str:
    """Resolve an explicit prefix or the repo directory name before validation."""
    explicit = merged_raw.get("container_prefix")
    if isinstance(explicit, str) and explicit:
        return explicit
    return _derive_repo_root(config_path).name


def _default_shared_dir(container_prefix: str) -> Path:
    return xdg_data_home() / "jailbee" / "shared" / container_prefix


def device_name(subpath: str) -> str:
    """Incus disk-device name for a shared subpath.

    `.` → `-` is not cosmetic: it must yield exactly `claude` and
    `claude-install` for Claude's two subpaths, because those are live
    device names in every existing container's binds profile. The same rule
    still matters for any user-declared `type: file` mount whose subpath
    contains a dot. A different rule renames disk devices under running
    containers.
    """
    return subpath.replace(".", "-")


def resolve_agents_raw(raw: dict[str, object]) -> dict[str, object]:
    """Normalise the `agents:`/`claude:` region of a merged raw config.

    Returns a new dict in which:
      * a legacy `claude:` block has been moved to `agents.claude`,
      * every entry has been deep-merged over its preset (preset first, so
        user scalars win and user `egress_allow` appends).

    Runs on the *merged* global+repo raw dict, before validation, so a
    partially-specified entry (`{enabled: true}`) validates against the
    preset's completed shape.
    """
    from jailbee.agent_presets import AGENT_PRESETS, claude_preset

    # Backstop for the merged mapping: the load path folds each layer on its own
    # first (`_fold_legacy_pr_layers`), which is what keeps a later layer's old
    # spelling from losing to an earlier layer's `pr:`. Idempotent.
    raw, _ = fold_legacy_pr_keys(raw)
    result = {k: _copy(v) for k, v in raw.items()}
    raw_agents = result.pop("agents", {})
    if not isinstance(raw_agents, dict):
        raise ConfigError("`agents` must be a mapping of agent name to settings.")
    # Not an agent (see `peel_agents_runner`); a caller that skipped the peel
    # must not see it validated as one, but its own value is still checked.
    if "default_runner" in raw_agents:
        peel_agents_runner({"agents": raw_agents}, "the merged config")
    from jailbee.config.models_agents import AGENT_SETTINGS_KEYS, AgentModelGuidance

    try:
        AgentModelGuidance.model_validate(
            {k: v for k, v in raw_agents.items() if k in {"models", "model_policy"}}
        )
    except ValidationError as e:
        raise ConfigError(f"Invalid model guidance in `agents`:\n{e}") from e
    agents: dict[str, object] = {
        k: _copy(v) for k, v in raw_agents.items() if k not in AGENT_SETTINGS_KEYS
    }

    legacy = result.pop("claude", None)
    if legacy is not None:
        if "claude" in agents:
            # No file is named: this runs on the *merged* global+repo dict, so
            # either layer (or both) may carry either spelling, and the
            # `Config validation failed in <repo config>` wrapper in
            # `_build_config_from_dict` would assert the wrong one. The load
            # path checks the layers separately first
            # (`_check_agents_spelling`) and does name every file; this is the
            # backstop for callers that reach `resolve_agents_raw` directly.
            raise ConfigError(
                "config defines both `claude:` and `agents.claude` — keep one, "
                "in whichever of ~/.config/jailbee/global.yaml and the repo's "
                ".jailbee/config.yaml defines it. `agents.claude` is the "
                "preferred spelling; the `claude:` block is a supported legacy "
                "alias."
            )
        if not isinstance(legacy, dict):
            raise ConfigError("`claude` must be a mapping.")
        agents["claude"] = legacy

    presets: dict[str, dict[str, object]] = dict(AGENT_PRESETS)
    presets["claude"] = claude_preset()

    for name, entry in agents.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"`agents.{name}` must be a mapping.")
        base = presets.get(name)
        agents[name] = deep_merge(base, entry) if base is not None else entry

    if agents:
        result["agents"] = agents
    return result


@functools.cache
def _warn_legacy_chrome_block(source: str) -> None:
    """Print the legacy `chrome:` notice once per process, per source file.

    One command loads the config many times, and each load folds the block
    again. `jailbee new` is the worst case at three — the CLI's own
    `_load_or_exit`, then `branch_config._baseline_autostart` and
    `branch_config.load_branch_autostart`, the latter two building a whole
    `Config` apiece through `load_config_from_text` — and it printed the
    same sentence three times. The dashboard refresh loop reloads too.

    Cached rather than flag-guarded so a fourth load added later stays quiet
    by construction instead of re-arming that bug, and keyed on `source` —
    like `paths._warn_legacy_config_dir` — because the notice names the file
    to edit. Naming it matters for the same reason it does there: a
    host-wide command (`jailbee account ls`, the dashboards) loads every
    registered repo's config, so an unnamed notice sent the user looking in
    the wrong file. Two files carrying a `chrome:` block therefore get a
    line each: they are two edits, not one.

    `tests/conftest.py` clears the cache between tests via the autouse
    `_reset_deprecation_notices` fixture.

    Routed through `notices.emit` rather than calling `hint` directly, which
    is what makes it dismissible (`jb dismiss legacy-chrome-block`) and what
    adds the footer saying so. `source` is the notice's scope, so two files
    spelling `chrome:` stay two independent decisions — the same reason the
    message names the file.
    """
    from jailbee.notices import Notice, emit

    emit(
        Notice(
            key="legacy-chrome-block",
            scope=source,
            lines=(
                f"`chrome:` in {source} is deprecated and moves to `browsers.chrome` — "
                f"run `jailbee config migrate`, or see docs/config.md. It keeps "
                f"working until {LEGACY_REMOVAL_VERSION}, "
                "where it is removed.",
            ),
        )
    )


def _warn_legacy_chrome_layers(layers: Sequence[tuple[str, dict[str, object]]]) -> None:
    """Emit `_warn_legacy_chrome_block` for each layer that still spells `chrome:`.

    Lives here, at the one call site that still knows which file each key came
    from, rather than inside `resolve_browsers_raw`: that function folds the
    *merged* mapping, by which point the block's origin is gone. Keeping the
    fold pure also means every non-loading caller of it — the config editor's
    `layers.resolve`, `tests.conftest.make_cfg` — is quiet by construction
    instead of by remembering to pass a suppression flag.
    """
    for label, raw in layers:
        if isinstance(raw.get("chrome"), dict):
            _warn_legacy_chrome_block(label)


@functools.cache
def _warn_insecure_perms(message: str) -> None:
    """Print a token-file permission warning once per process, per message.

    Cached for the same reason as `_warn_legacy_chrome_block`: one command loads
    the config several times. The message names the file, so it is the key.
    `tests/conftest.py` clears the cache between tests.
    """
    from jailbee.tui import hint

    hint([message])


@functools.cache
def _warn_legacy_pr_keys(source: str) -> None:
    """Print the `ai_pr_*` / `pr_prompt` notice once per process, per source file.

    The sibling of `_warn_legacy_chrome_block`, cached and dismissible
    (`jb dismiss legacy-pr-keys`) for the same reasons, and keyed on the file it
    names. `tests/conftest.py` clears the cache between tests.
    """
    from jailbee.notices import Notice, emit

    emit(
        Notice(
            key="legacy-pr-keys",
            scope=source,
            lines=(
                f"`ai_pr_description`, `ai_pr_branch`, `ai_pr_model`, `ai_pr_timeout` and "
                f"`pr_prompt` in {source} are deprecated and move to the `pr:` block "
                f"(`ai_description`, `ai_branch`, `model`, `timeout`, `prompt`) — run "
                f"`jailbee config migrate`, or see docs/config.md. They keep working "
                f"until {LEGACY_REMOVAL_VERSION}, "
                "where they are removed.",
            ),
        )
    )


def _fold_legacy_pr_layers(
    layers: Sequence[tuple[str, dict[str, object]]], *, emit_hint: bool
) -> list[dict[str, object]]:
    """Fold each layer's legacy PR keys into its own `pr:`, warning per file.

    Per layer, before the merge: folded after it, a repo's `ai_pr_timeout` would
    lose to a `pr.timeout` the global layer set, though the repo is the more
    specific of the two. The notice lives here for the reason
    `_warn_legacy_chrome_layers` does — this is where the file is still known.
    """
    out: list[dict[str, object]] = []
    for label, raw in layers:
        folded, changed = fold_legacy_pr_keys(raw)
        if changed and emit_hint:
            _warn_legacy_pr_keys(label)
        out.append(folded)
    return out


@functools.cache
def _warn_legacy_credentials_block(source: str) -> None:
    """Print the legacy `claude_credentials:` notice once per process, per source.

    The sibling of `_warn_legacy_chrome_block`, for the same reasons: a command
    loads the config many times, so the notice is `functools.cache`-guarded and
    keyed on the file it names. Routed through `notices.emit`, which makes it
    dismissible (`jb dismiss legacy-credentials-block`) and adds the footer
    saying so; `source` is the notice's scope, so two files spelling the old
    key stay two independent decisions.

    `tests/conftest.py` clears the cache between tests.
    """
    from jailbee.notices import Notice, emit

    emit(
        Notice(
            key="legacy-credentials-block",
            scope=source,
            lines=(
                f"`claude_credentials` in {source} is deprecated and renamed to "
                f"`credentials` — run `jailbee config migrate`, or see docs/config.md. "
                "It keeps working until "
                f"{LEGACY_REMOVAL_VERSION}, where it is removed.",
            ),
        )
    )


@functools.cache
def _warn_legacy_remote_shell(source: str) -> None:
    """Print the 1.6.0 `remote.ssh.shell` rename notice once per process, per source."""
    from jailbee.notices import Notice, emit

    emit(
        Notice(
            key="legacy-remote-ssh-shell",
            scope=source,
            lines=(
                f"`remote.ssh.shell` (and `default_entrypoint: shell`) in {source} is "
                "deprecated and renamed to `console` — run `jailbee config migrate`, "
                f"or see docs/config.md. It keeps working until {LEGACY_REMOVAL_VERSION}.",
            ),
        )
    )


@functools.cache
def _warn_legacy_remote_gui(source: str) -> None:
    """Print the `remote.ssh.gui` split notice once per process, per source."""
    from jailbee.notices import Notice, emit

    emit(
        Notice(
            key="legacy-remote-ssh-gui",
            scope=source,
            lines=(
                f"`remote.ssh.gui` in {source} is deprecated and split into "
                "`remote.ssh.rdp` and `remote.ssh.waypipe` — run `jailbee config "
                "migrate`, or see docs/config.md. It keeps working until "
                f"{LEGACY_REMOVAL_VERSION}.",
            ),
        )
    )


@functools.cache
def _warn_legacy_per_repo_entry(
    source: str, key: str, prefix: str, local_path: str, conflict: bool
) -> None:
    """Warn once about a repo entry in a deprecated global per-repo map."""
    from jailbee.notices import Notice, emit

    lines = [
        f"`{key}.{prefix}` in {source} is deprecated — per-repo values move to "
        f"{local_path}. Run `jailbee config migrate` to move it. It keeps working "
        f"until {LEGACY_REMOVAL_VERSION}.",
    ]
    if conflict:
        lines.append(f"{local_path} also sets it, with a different value; that one wins.")
    emit(Notice(key="legacy-per-repo-map", scope=source, lines=tuple(lines)))


def _warn_per_repo_maps(
    global_from: str,
    host_raw: dict[str, object],
    cfg: Config,
    local_creds: LocalCredentials | None,
) -> None:
    """Emit deprecation notices for this repo's entries in old global maps."""
    prefix = cfg.container_prefix
    local_path = str(local_config_path(prefix))
    legacy_token = cfg.github.api_tokens.get(prefix)
    if legacy_token is not None:
        local_token = cfg.github.token
        conflict = local_token is not None and (
            local_token.get_secret_value() != legacy_token.get_secret_value()
        )
        _warn_legacy_per_repo_entry(global_from, "github.api_tokens", prefix, local_path, conflict)
    block = host_raw.get("credentials")
    repos = block.get("repos") if isinstance(block, dict) else None
    if isinstance(repos, dict) and prefix in repos:
        conflict = (
            local_creds is not None
            and "group" in local_creds.model_fields_set
            and local_creds.group != repos[prefix]
        )
        _warn_legacy_per_repo_entry(global_from, "credentials.repos", prefix, local_path, conflict)


def resolve_browsers_raw(raw: dict[str, object]) -> dict[str, object]:
    """Fold a legacy top-level `chrome:` block into `browsers.chrome`.

    `chrome:` was the only browser block through 1.2.x. Rather than the hard
    `retired.py` error other renames got, it is accepted with a warning: it
    lives in `~/.config/jailbee/global.yaml` on every host that ever enabled
    Chrome, and a hard error there would break every command in every repo at
    once. Retire in 2.0.0, alongside `.gie/config.yaml` — the two legacy
    spellings share a removal so there is one break, not two, and the cost of
    carrying this one is inert: with no `chrome:` key the function returns at
    its first branch.

    An explicit `browsers:` block wins, so a half-migrated config behaves the
    way the newer spelling says. The legacy block predates `source:`, so it
    resolves to `source: host` — the behaviour it has always had.

    A pure fold: the deprecation notice belongs to whoever knows which *file*
    spelled it the old way, and this function is handed the merged mapping,
    where that is no longer knowable. `load_config_from_layers` emits it
    per layer through `_warn_legacy_chrome_layers`; callers that only want
    the fold — `config_edit.layers.resolve` on every editor reload,
    `tests.conftest.make_cfg` — get silence without asking for it.
    """
    legacy = raw.get("chrome")
    if not isinstance(legacy, dict):
        return raw
    merged = deep_merge({"source": "host", **legacy}, {})
    browsers = raw.get("browsers")
    overlay = browsers if isinstance(browsers, dict) else {}
    result = {k: v for k, v in raw.items() if k != "chrome"}
    result["browsers"] = deep_merge({"chrome": merged}, overlay)
    return result


def _build_config_from_dict(
    raw: dict[str, object],
    config_path: Path,
    *,
    origin: str | None = None,
    repo_layer: bool = False,
    skip_git: bool = False,
) -> Config:
    """Validate a raw merged dict and populate computed Config fields.

    Used by load_config to build the final Config from a (possibly merged)
    raw dict. Computed fields (repo_root, default_branch, upstream_remote,
    credential_group, shared_dir, golden.alias) are set after Pydantic
    validation. container_prefix is conditionally derived: when left empty,
    it defaults to repo_root.name. Cross-field invariants (prefix regex,
    reserved env keys, shared_caches uniqueness, autostart step-name
    uniqueness) are checked here as well.

    `origin` labels the source in error messages when it is not the file at
    `config_path` — a config layer synthesized from `global.yaml`'s
    `scratch.config` has no file of its own.

    Emits no deprecation notice for the `chrome:` fold: by the time a mapping
    reaches here the layers are merged, so the file to name is unknowable —
    see `_warn_legacy_chrome_layers`, which runs one level up.
    """
    from jailbee.config.models_agents import AgentModelGuidance

    label = origin or str(config_path)
    raw_agents = raw.get("agents")
    try:
        guidance = AgentModelGuidance.model_validate(
            {k: v for k, v in raw_agents.items() if k in {"models", "model_policy"}}
            if isinstance(raw_agents, dict)
            else {}
        )
        raw = resolve_agents_raw(raw)
    except (ConfigError, ValidationError) as e:
        raise ConfigError(f"Config validation failed in {label}:\n{e}") from e
    raw = resolve_browsers_raw(raw)
    try:
        cfg = Config.model_validate(raw, context={"repo_layer": repo_layer})
    except ValidationError as e:
        raise ConfigError(f"Config validation failed in {label}:\n{e}") from e

    cfg._agent_models = guidance
    repo_root = _derive_repo_root(config_path)
    object.__setattr__(cfg, "repo_root", repo_root)
    # Resolve the upstream remote before the default branch: the latter is
    # `refs/remotes/<remote>/HEAD`, so it depends on the former.
    if not skip_git:
        upstream_remote = detect_upstream_remote(repo_root) or DEFAULT_REMOTE
        object.__setattr__(cfg, "upstream_remote", upstream_remote)
        object.__setattr__(cfg, "default_branch", detect_default_branch(repo_root, upstream_remote))
    if not cfg.container_prefix:
        object.__setattr__(cfg, "container_prefix", derive_prefix(raw, config_path))
    if not _PREFIX_RE.match(cfg.container_prefix):
        raise ConfigError(
            f"Invalid container_prefix '{cfg.container_prefix}': must match "
            f"[a-z0-9][a-z0-9-]*. Set `container_prefix:` in {label} explicitly."
        )

    if cfg.shared_dir is None:
        object.__setattr__(cfg, "shared_dir", _default_shared_dir(cfg.container_prefix))

    if not cfg.golden.alias:
        object.__setattr__(cfg.golden, "alias", f"{cfg.container_prefix}-base")

    reserved = _RESERVED_PROVISION_ENV_KEYS & set(cfg.golden.provision_env)
    if reserved:
        raise ConfigError(
            f"golden.provision_env may not override built-in keys: "
            f"{sorted(reserved)}. These are set automatically by "
            f"`jailbee base build`."
        )

    seen_cache_names: set[str] = set()
    for cache in cfg.shared_caches:
        if not _CACHE_NAME_RE.match(cache.name):
            raise ConfigError(
                f"Invalid shared_caches name '{cache.name}': must match [a-z0-9][a-z0-9-]*"
            )
        if cache.name in seen_cache_names:
            raise ConfigError(f"duplicate shared_caches name: '{cache.name}'")
        seen_cache_names.add(cache.name)
        if not (cache.container_path.startswith("/") or cache.container_path.startswith("~")):
            raise ConfigError(
                f"shared_caches[{cache.name}].container_path must be "
                f"absolute or start with '~', got: {cache.container_path}"
            )

    from jailbee.autostart_plan import AGENTS_STAGE, normalize_stages

    for trigger_name in ("on_create", "on_start"):
        entries = getattr(cfg.autostart, trigger_name)
        # The reserved `agents` stage only exists in the stage form — see
        # `jailbee.autostart_plan.plan_autostart`. Normalizing a flat trigger
        # can synthesize an implicit stage named after its first step (e.g. a
        # step literally called `agents`), which must NOT trip this check.
        is_stage_form = bool(entries) and isinstance(entries[0], AutostartStage)
        stages = normalize_stages(entries)
        seen_stage_names: set[str] = set()
        # Step names are tmux window names and `tmux.run_step` kills an
        # existing window of that name before creating its own. With
        # parallel chains a collision kills a *running* step in a sibling
        # chain, so uniqueness is load-bearing, not cosmetic.
        seen_step_names: set[str] = set()
        for stage in stages:
            is_slot = is_stage_form and trigger_name == "on_start" and stage.is_services_slot()
            if not is_slot:
                if stage.stage in seen_stage_names:
                    raise ConfigError(
                        f"duplicate autostart.{trigger_name} stage name: '{stage.stage}'"
                    )
                seen_stage_names.add(stage.stage)
            if is_stage_form and stage.stage == AGENTS_STAGE and (stage.chains or stage.steps):
                raise ConfigError(
                    f"autostart.{trigger_name} stage 'agents' may not carry `chains`/`steps` "
                    f"of its own: its steps are generated from the `agents` config, which "
                    f"would overwrite whatever this stage holds"
                )
            seen_chain_names: set[str] = set()
            for chain in stage.all_chains():
                if chain.name in seen_chain_names:
                    raise ConfigError(
                        f"duplicate autostart.{trigger_name}[{stage.stage}] chain name: "
                        f"'{chain.name}'"
                    )
                seen_chain_names.add(chain.name)
                for step in chain.steps:
                    if step.name in seen_step_names:
                        raise ConfigError(
                            f"duplicate autostart.{trigger_name} step name: '{step.name}'"
                        )
                    seen_step_names.add(step.name)

    # Each autostarting agent contributes a generated step whose name is the
    # agent's, and a step name is a tmux window name. A user step of the same
    # name would kill the agent's window (or be killed by it) — the hazard
    # docs/agents.md describes, promoted from a warning to an error now that
    # parallel chains make it fatal rather than untidy.
    agent_window_names = {
        n
        for n, agent in cfg.agents.items()
        if agent.enabled and agent.autostart and agent.command.strip()
    }
    for stage in normalize_stages(cfg.autostart.on_start):
        for chain in stage.all_chains():
            for step in chain.steps:
                if step.name in agent_window_names:
                    raise ConfigError(
                        f"autostart.on_start step name '{step.name}' is reserved by the "
                        f"'{step.name}' agent, which autostarts into a tmux window of that "
                        f"name — rename the step"
                    )

    return cfg


def load_config_unsanitized(path: Path) -> Config:
    """Load and validate the per-repo YAML config from disk, without
    recovering from an `ls:`/`dashboard:` column-block problem.

    Layering rules: scalars override, lists append (`[]` resets), dicts
    deep-merge. See deep_merge() and docs/config.md for details.

    This is the raw builder: an unknown/duplicate/empty column name in
    `cfg.ls`/`cfg.dashboard` survives untouched, exactly as the YAML wrote
    it. `load_config` (the loader almost everyone should use) wraps this
    with `sanitize_column_blocks`, mirroring the global layer's
    `_load_unsanitized` / `load_global_config` split. `jailbee config validate`
    (`cli.config_validate`) calls this one directly, so `cfg.validate_runtime()`
    still sees the unrecovered blocks and reports a typo as an error there —
    the one command whose job is telling you what's wrong, same as
    `global_config.global_config_issues` does for `global.yaml`.
    """
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")
    return load_config_from_text(path.read_text(), path)


def load_config_from_text(text: str, path: Path) -> Config:
    """Build a validated Config from repo-config YAML *text*.

    Identical to `load_config_unsanitized` except the repo layer comes from
    `text` instead of from disk: same host-key split, retired-key check,
    `github` placement restriction, global deep-merge, and token
    checks. `path` is used only to derive `repo_root` and to label errors — the
    file at `path` is never read and need not exist.

    Exists so a config committed on another git branch can be loaded with
    exactly the host's semantics (`branch_config`). Hand-merging a single
    block would diverge, because `deep_merge` appends lists and `global.yaml`
    may define its own `autostart` steps.
    """
    return _load_config_from_repo_raw(_parse_yaml_text(text, str(path)), path, origin=str(path))


def _load_config_from_repo_raw(
    repo_raw: dict[str, object], path: Path, *, origin: str, skip_git: bool = False
) -> Config:
    """Build a validated `Config` from an already-parsed repo layer.

    The shared body of `load_config_from_text` (repo layer from YAML text) and
    the synthesized layer built in memory from `global.yaml`'s
    `scratch.config`. `path` derives `repo_root` and need not exist; `origin`
    is the human-readable source used in error messages, which for a
    synthesized layer is the global config file rather than `path`.

    Reads the global layer from disk. A caller holding a global layer that
    is not on disk — the config editor validating a staged change before
    writing it — calls `load_config_from_layers` directly.
    """
    # Local import avoids a circular dependency at module load: global_config
    # already imports from this module's ConfigError, and importing
    # default_global_config_path at module top would form a cycle.
    from jailbee.global_config import default_global_config_path

    global_raw = _read_yaml_or_empty(default_global_config_path())
    return load_config_from_layers(global_raw, repo_raw, path, origin=origin, skip_git=skip_git)


def load_config_from_layers(
    global_raw: dict[str, object],
    repo_raw: dict[str, object],
    path: Path,
    *,
    origin: str,
    global_origin: str | None = None,
    emit_hint: bool = True,
    local_raw: dict[str, object] | None = None,
    local_origin: str | None = None,
    repo_layer: bool = False,
    skip_git: bool = False,
) -> Config:
    """Build a validated `Config` from two already-parsed raw layers.

    Every rule `_load_config_from_repo_raw` applies also applies here — the
    retired-key check, the agents spelling check, the `github`
    and credential-group placement restrictions, the deep merge, the 0600
    token-permission check — because this *is* that function's body. The
    only difference is that `global_raw` is supplied rather than read, so
    the config editor can validate a staged global layer before anything
    reaches disk (spec 3.5 step 2).

    `global_raw` is the whole `global.yaml` mapping, host-level keys
    included; the split is done here, exactly as the on-disk path does it.

    `emit_hint` gates the legacy `chrome:` and `claude_credentials:` notices,
    which are emitted here — the last point at which each key's source file is
    still known. The default `True` is right for every real load: the CLI path
    (`_load_config_from_repo_raw`) never overrides it, and each notice is
    capped at one line per source file per process by
    `_warn_legacy_chrome_block` / `_warn_legacy_credentials_block`, so a command
    that loads the config several times (`jailbee new` loads it three times)
    still prints it once. `config_edit.layers.validate` passes `False`: it
    calls this function synchronously from the editor's save handler, while the
    full-screen `Application` is live, and `hint()` writes straight to a Rich
    stderr `Console` that bypasses prompt_toolkit — the same terminal-corruption
    hazard `config_edit.layers.resolve` already guards against on reload.
    """
    # Local import for the same cycle as in `_load_config_from_repo_raw`:
    # global_config imports ConfigError from this package, so importing
    # default_global_config_path at module top would close the loop. Only
    # the path is wanted here — the file itself is never read.
    from jailbee.global_config import default_global_config_path

    # `global_raw` need not have come from the default path — the config editor
    # validates a staged copy of `layer_set.global_path` — so the caller may
    # name where it really came from, and every message about it says so.
    global_from = global_origin or str(default_global_config_path())
    # The local layer's file is named by the prefix, which only the global and
    # repo layers can set; read it now so all three are checked for retired
    # keys before anything else reads them.
    prefix = derive_prefix({**_split_host_keys(global_raw)[1], **repo_raw}, path)
    local_path = local_config_path(prefix) if _PREFIX_RE.match(prefix) else None
    if local_raw is None:
        local_raw = _read_yaml_or_empty(local_path) if local_path is not None else {}
    local_from = local_origin or str(local_path)
    check_layers(
        (
            ("global", global_from, global_raw),
            ("repo", origin, repo_raw),
            ("local", local_from, local_raw),
        ),
        _derive_repo_root(path),
    )
    global_raw, folded = normalize_credentials_key(global_raw, global_from)
    if emit_hint and folded:
        _warn_legacy_credentials_block(global_from)
    host_raw, global_for_merge = _split_host_keys(global_raw)
    if emit_hint:
        _warn_legacy_chrome_layers([(global_from, global_for_merge), (origin, repo_raw)])
    global_for_merge, repo_raw = _fold_legacy_pr_layers(
        [(global_from, global_for_merge), (origin, repo_raw)], emit_hint=emit_hint
    )
    _check_agents_spelling(global_for_merge, repo_raw, default_global_config_path(), path)
    # `agents.default_runner` is not an agent: peel it off each layer before the merge.
    global_for_merge, global_runner = peel_agents_runner(global_for_merge, global_from)
    repo_raw, repo_runner = peel_agents_runner(repo_raw, origin)

    # A committed repo may disable GitHub, but must not contain host settings or tokens.
    repo_github = repo_raw.get("github")
    if "github" in repo_raw and not (
        isinstance(repo_github, dict)
        and bool(repo_github)
        and set(repo_github) <= {"enabled", "project"}
        and ("enabled" not in repo_github or repo_github["enabled"] is False)
        and ("project" not in repo_github or isinstance(repo_github["project"], str))
    ):
        raise ConfigError(
            "Only `github: {enabled: false}` is allowed in repo .jailbee/config.yaml; "
            "github.project may also specify a default project; "
            "enable GitHub and keep legacy api_tokens in ~/.config/jailbee/global.yaml; "
            f"put github.token in the host-local {local_config_path('<container_prefix>')}."
        )

    # Host-only, for the same reason as `github`: a repo config is typically
    # committed, and a credential-group name applies to whoever holds the
    # checkout. Both spellings of the block, and both the new and legacy names
    # of the computed `Config` field, are banned: the field is declared, so
    # YAML could set it and be overwritten silently.
    for banned in (
        "credentials",
        "claude_credentials",
        "credential_group",
        "claude_credentials_dir",
    ):
        if banned in repo_raw:
            raise ConfigError(
                f"`{banned}` is not allowed in repo .jailbee/config.yaml — "
                f"move it to ~/.config/jailbee/global.yaml. A credential group "
                f"is host-local: committed here it would apply to every "
                f"teammate and name a group that exists on one machine only."
            )

    # Host-only like `github`: a git identity is personal, and a committed repo
    # file would sign every teammate's commits with one person's name.
    repo_git = repo_raw.get("git")
    if isinstance(repo_git, dict) and "user" in repo_git:
        raise ConfigError(
            "`git.user` is not allowed in repo .jailbee/config.yaml — a git identity "
            "is personal. Set it in ~/.config/jailbee/global.yaml or "
            f"{local_config_path('<container_prefix>')}."
        )

    if "litellm" in repo_raw:
        raise ConfigError(
            "`litellm` is not allowed in repo .jailbee/config.yaml: it names this host's "
            "proxy and logins. Set it in ~/.config/jailbee/global.yaml; override routes "
            f"and profiles for one repo in {local_config_path('<container_prefix>')}."
        )

    global_github = global_for_merge.get("github")
    if isinstance(global_github, dict):
        for key in ("token", "projects"):
            if key in global_github:
                raise ConfigError(
                    f"`github.{key}` in {global_from} is per-repo — set it in "
                    f"{local_config_path('<container_prefix>')}."
                )

    repo_raw = dict(repo_raw)
    repo_orch_raw = repo_raw.pop("orchestration", None)
    repo_orch = _repo_orchestration(repo_orch_raw, origin)

    merged = deep_merge(global_for_merge, repo_raw)
    # `apps:` needs one rule `deep_merge` cannot express: `AppEntry.command`
    # must be replaced by the repo layer, not appended to (see
    # `merge_apps_raw`). Only both layers defining `apps:` can hit it.
    global_apps = global_for_merge.get("apps")
    repo_apps = repo_raw.get("apps")
    if isinstance(global_apps, dict) and isinstance(repo_apps, dict):
        merged["apps"] = merge_apps_raw(global_apps, repo_apps)

    local_overlay, local_creds = split_local_raw(local_raw, local_from)
    local_overlay, local_runner = peel_agents_runner(local_overlay, local_from)
    local_litellm = local_litellm_overlay(local_raw, local_from)
    local_orch = local_orchestration_overlay(local_raw, local_from)
    if emit_hint:
        _warn_legacy_chrome_layers([(local_from, local_overlay)])
    (local_overlay,) = _fold_legacy_pr_layers([(local_from, local_overlay)], emit_hint=emit_hint)

    before_apps = merged.get("apps")
    merged = deep_merge(merged, local_overlay)
    local_apps = local_overlay.get("apps")
    if isinstance(before_apps, dict) and isinstance(local_apps, dict):
        merged["apps"] = merge_apps_raw(before_apps, local_apps)

    label = f"{origin} (+ {local_from})" if local_overlay else origin
    cfg = _build_config_from_dict(
        merged, path, origin=label, repo_layer=repo_layer, skip_git=skip_git
    )

    creds = _credentials_from_host_raw(host_raw, default_global_config_path())
    object.__setattr__(cfg, "credential_group", creds.group_for(cfg.container_prefix, local_creds))
    cfg._agent_instructions = _agent_instructions_from_host_raw(host_raw, global_from)
    cfg._service_storage_pool = service_storage_pool_from_raw(global_for_merge)
    cfg._litellm_view = repo_litellm_view(
        _litellm_from_host_raw(host_raw, global_from),
        cfg.container_prefix,
        local_litellm,
        local_from,
    )
    cfg._orchestration_view = _orchestration_view(
        host_raw,
        local_orch,
        repo_orch,
        global_from,
        local_from,
        AgentsRunnerLayers(host=global_runner, repo=repo_runner, local=local_runner),
    )

    _validate_pooled_caches(cfg)

    # Token security: a file holding a token should be private. Advisory only.
    if emit_hint:
        if cfg.github.api_tokens:
            gy = default_global_config_path()
            if gy.exists():
                mode = gy.stat().st_mode & 0o777
                if mode & 0o077 != 0:
                    _warn_insecure_perms(
                        f"{gy} contains github.api_tokens but has insecure perms "
                        f"(0{mode:03o}). Run `chmod 600 {gy}`."
                    )
        if local_path is not None and local_origin is None:
            local_warning = token_perms_warning(local_path, local_overlay)
            if local_warning is not None:
                _warn_insecure_perms(local_warning)

    if (
        cfg.github.enabled
        and not cfg.github.api_tokens
        and cfg.github.token_for(cfg.container_prefix) is None
    ):
        raise ConfigError(
            "github.enabled=true but no github.token is set in "
            f"{local_config_path(cfg.container_prefix)}. Set one there (mode 0600)."
        )

    if emit_hint:
        _warn_per_repo_maps(global_from, host_raw, cfg, local_creds)

    return cfg


def _sanitize_columns(cfg: Config) -> Config:
    """Apply `sanitize_column_blocks` to `cfg.ls`/`cfg.dashboard` in place.

    Shared by `load_config` and the synthesized path, so a column typo
    degrades identically wherever the config came from. Fixes are recorded on
    `_column_warnings` for `cli._load_or_exit` to surface; this module never
    prints.
    """
    # Early return: both blocks already look exactly like their defaults
    # (the common case — most repos never touch column config), so skip
    # building `lifecycle.ls_field_specs`'s full field list just to confirm
    # nothing needs fixing. `jailbee.dashboard.model.gather_rows` calls this loader once
    # per registered repo on every refresh tick, so the saved work is not
    # one-time — the repo-layer twin of `global_config.load_global_config`'s
    # short-circuit for the global layer.
    if _columns_already_sanitized([(cfg.ls, _COLUMN_DEFAULT), (cfg.dashboard, _COLUMN_DEFAULT)]):
        return cfg

    # Applied unconditionally — see the twin in `global_config.load_global_config`
    # for why: an alias rewrite fixes a block without warning about it.
    fixed, warnings = sanitize_column_blocks([("ls", cfg.ls), ("dashboard", cfg.dashboard)])
    object.__setattr__(cfg, "ls", fixed["ls"])
    object.__setattr__(cfg, "dashboard", fixed["dashboard"])
    cfg._column_warnings = warnings
    return cfg


def load_config(path: Path) -> Config:
    """Load the per-repo config, recovering from `ls:`/`dashboard:` typos.

    Wraps `load_config_unsanitized` with `sanitize_column_blocks` — the same
    recovery `global_config.load_global_config` gives `global.yaml`: an
    unknown column name is dropped, a duplicate collapsed to its first
    occurrence, and an empty (or emptied-by-dropping) `fields` reset to the
    built-in default set, so a typo in a repo's `.jailbee/config.yaml` degrades
    gracefully instead of rendering a zero-column table for everyone working
    in that repo. `hide` is never reset to a default when empty — an
    explicitly empty `hide` is a real, deliberate value (see
    `sanitize_column_blocks`'s docstring), not the same footgun as an empty
    `fields`.

    Any fixes made are recorded on the returned `Config` (see
    `Config.column_warnings()`) rather than printed here — this module never
    prints. `cli._load_or_exit()` is the one place that surfaces them, via
    `tui.warn`, mirroring `cli._load_global()` for the global layer.
    """
    return _sanitize_columns(load_config_unsanitized(path))


SCRATCH_BASE_ALIAS = "jailbee-scratch-base"
"""Golden-image alias every synthesized config shares.

Pinned rather than derived from `container_prefix`, so the image is built once
for the host instead of once per directory. Because it is shared, its content
comes only from `global.yaml` — a scratch directory contributes no config of
its own — which is what makes one image sound rather than merely convenient.
The `jailbee-` prefix keeps it from colliding with a real repo in a directory
named `scratch`.
"""


_PATH_DIGEST_LEN = 6
"""Hex characters of the path digest appended to a synthesized prefix.

Six gives 16.7M buckets, so a host would need thousands of scratch
directories before a birthday collision is worth thinking about, while
keeping the prefix short enough to read in `incus list`.
"""


def _scratch_prefix(repo_root: Path) -> str:
    """`<slug>-<path digest>` — the identity of a directory with no config file.

    The slug alone is not an identity: it comes from the directory *name*, so
    `~/a/test-repo` and `~/b/test-repo` derived one prefix and therefore shared
    profiles, container names, an egress ACL and a single `RegisteredRepo` row,
    each silently overwriting the other. Appending a digest of the path makes
    the prefix unique per directory while keeping the slug readable at the
    front.

    The digest is taken of the *resolved* path, so reaching one directory
    through a symlink does not mint a second identity. It is a pure function of
    that path — never of load order or database state — because the prefix
    names Incus objects that must resolve the same way on every invocation.

    The consequence, which is the same mechanism seen from the other side:
    *moving* a scratch directory changes its identity, orphaning the containers
    and profiles created under the old path.
    """
    slug = slugify_prefix(repo_root.name)
    if not slug:
        raise ConfigError(
            f"Cannot derive a container prefix from the directory name "
            f"{repo_root.name!r} ({repo_root}). Run `jailbee config init` here "
            f"and set `container_prefix:` explicitly."
        )
    digest = hashlib.sha256(str(repo_root.resolve()).encode()).hexdigest()[:_PATH_DIGEST_LEN]
    return f"{slug}-{digest}"


def scratch_repo_layer(repo_root: Path, scratch: ScratchConfig) -> dict[str, object]:
    """The repo layer a directory with no config file gets.

    Two keys are set here rather than left to `_build_config_from_dict`:
    `container_prefix`, whose derivation from `repo_root.name` would reject a
    name like `Tutkimus_A`, advise setting the key in a file that does not
    exist, and give two same-named directories one identity (see
    `_scratch_prefix`); and `golden.alias`, whose derived `<prefix>-base` would
    give every scratch directory its own image. The user's `scratch.config`
    merges on top with the usual `deep_merge` rules, so both remain
    overridable.

    The unguarded builder: it neither consults `scratch.enabled` nor refuses a
    root directory, because it takes the `ScratchConfig` as an argument and has
    no view of either. Callers outside this module want
    `synthesized_repo_layer`, which applies both guards — printing a layer that
    no command in that directory would ever load is worse than printing
    nothing.
    """
    base: dict[str, object] = {
        "container_prefix": _scratch_prefix(repo_root),
        "golden": {"alias": SCRATCH_BASE_ALIAS},
    }
    return deep_merge(base, scratch.config)


def _refuse_scratch_root(repo_root: Path) -> None:
    """Refuse `$HOME`, the filesystem root, and anything in between.

    All are a mistaken `cd`, never a research directory, and the cost of
    being wrong is a container bind-mounting the user's whole home. Refusing
    `$HOME` alone was not enough: `/home` (or `/Users`, or any other ancestor
    of it) is strictly worse — it holds *every* user's home — yet slipped
    through an equality test. Hence the ancestor predicate, which subsumes the
    filesystem root as well; the root keeps its own message only because the
    remedy differs. Every directory that is not an ancestor of `$HOME` is
    allowed.
    """
    resolved = repo_root.resolve()
    if resolved == Path(resolved.anchor):
        raise ConfigError(
            f"Refusing to create a jailbee environment for {resolved} — that is "
            f"the filesystem root. `cd` into a project directory first."
        )
    try:
        home: Path | None = Path.home().resolve()
    except RuntimeError:  # home directory not resolvable; nothing to compare against
        home = None
    if home is not None and home.is_relative_to(resolved):
        what = (
            "your home directory"
            if resolved == home
            else f"an ancestor of your home directory ({home})"
        )
        raise ConfigError(
            f"Refusing to create a jailbee environment for {resolved} — that is "
            f"{what}. `cd` into a project directory, or run "
            f"`jailbee config init` there if you really mean it."
        )


def synthesized_repo_layer(repo_root: Path) -> dict[str, object]:
    """The repo layer `repo_root` gets when it has no config file — guarded.

    The single gate in front of `scratch_repo_layer`: it reads `global.yaml`
    itself, so it can refuse when `scratch.enabled` is false
    (`ConfigNotFoundError`) or when the directory is `$HOME` or an ancestor of
    it (`ConfigError`). Both the load path (`_synthesize_repo_config`) and the
    diagnostic path (`jailbee config show --layer repo`) go through here, which
    is what keeps them from disagreeing: the layer that is printed is exactly
    the layer that would be loaded, or neither happens.

    Local import: `global_config` imports from this module, so importing it at
    module level would form a cycle (see `_load_config_from_repo_raw`).
    """
    from jailbee.global_config import default_global_config_path, load_global_config

    gpath = default_global_config_path()
    gcfg, _ = load_global_config(gpath)
    if not gcfg.scratch.enabled:
        raise ConfigNotFoundError(
            f"No .jailbee/config.yaml in {repo_root}, and `scratch.enabled` is "
            f"false in {gpath}.\nRun `jailbee config init` to create one."
        )
    _refuse_scratch_root(repo_root)
    return scratch_repo_layer(repo_root, gcfg.scratch)


def _synthesize_repo_config(repo_root: Path) -> Config:
    """Build `repo_root`'s config from `global.yaml`'s `scratch:` block.

    Local import: `global_config` imports from this module, so importing it at
    module level would form a cycle (see `_load_config_from_repo_raw`).
    """
    from jailbee.global_config import default_global_config_path

    raw = synthesized_repo_layer(repo_root)
    cfg = _load_config_from_repo_raw(
        raw,
        repo_root / REPO_CONFIG_DIRS[0] / "config.yaml",
        origin=f"{default_global_config_path()}{SCRATCH_ORIGIN_SUFFIX}",
    )
    cfg._synthetic = True
    return cfg


ORPHAN_BASE_PREFIX = "jailbee-orphan"
"""`container_prefix` of the repo-less config `load_orphan_base_config` falls back to."""


def load_orphan_base_config(repo_root: Path) -> Config:
    """`repo_root`'s config for a command that acts on no repo — `jailbee orphan …`.

    The same as `load_repo_config`, except that a directory with no config file
    which `load_repo_config` would refuse (`$HOME`, an ancestor of it, the
    filesystem root, or `scratch.enabled: false`) gets a minimal config built
    from `global.yaml` alone instead. The refusal exists to stop a container
    from bind-mounting that directory; an orphan command creates no container
    and reads no repo, and the terminal dashboard runs it from `$HOME`. A config
    file that exists but fails to load still raises.
    """
    if repo_config_path_warned(repo_root) is not None:
        return load_repo_config(repo_root)
    try:
        return load_repo_config(repo_root)
    except ConfigError:
        from jailbee.global_config import default_global_config_path

        cfg = _load_config_from_repo_raw(
            {"container_prefix": ORPHAN_BASE_PREFIX, "golden": {"alias": SCRATCH_BASE_ALIAS}},
            repo_root / REPO_CONFIG_DIRS[0] / "config.yaml",
            origin=f"{default_global_config_path()}{SCRATCH_ORIGIN_SUFFIX}",
        )
        cfg._synthetic = True
        return _sanitize_columns(cfg)


def load_repo_config_without_git(repo_root: Path) -> Config:
    """Load current layers for read-only queries that need no branch or remote."""
    path = repo_config_path_warned(repo_root)
    if path is None:
        raw = synthesized_repo_layer(repo_root)
        path = repo_root / REPO_CONFIG_DIRS[0] / "config.yaml"
    else:
        raw = _parse_yaml_text(path.read_text(), str(path))
    return _load_config_from_repo_raw(raw, path, origin=str(path), skip_git=True)


def load_repo_config_unsanitized(repo_root: Path) -> Config:
    """`load_config_unsanitized` for a repo root, synthesizing when it has no file.

    For `jailbee config validate`, which must still report an `ls:`/`dashboard:`
    column typo as an error — the same reason the file-backed loader comes in
    two flavours.
    """
    path = repo_config_path_warned(repo_root)
    if path is None:
        return _synthesize_repo_config(repo_root)
    return load_config_unsanitized(path)


def load_repo_config(repo_root: Path) -> Config:
    """`repo_root`'s config, synthesized when it has no `.jailbee/config.yaml`.

    The loader every command should use. A directory with a config file behaves
    exactly as before (`load_config`); one without gets a config built from
    `global.yaml`'s `scratch:` block — see `_synthesize_repo_config` and
    `scratch_repo_layer`. `ConfigNotFoundError` is still raised when
    `scratch.enabled` is false, so disabling the feature restores the previous
    behaviour everywhere at once.
    """
    path = repo_config_path_warned(repo_root)
    if path is None:
        return _sanitize_columns(_synthesize_repo_config(repo_root))
    return load_config(path)
