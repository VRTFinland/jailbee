"""The dashboards' shared data model: repo groups, targets, rows and selection.

Frontend-agnostic: the state service, the web dashboard and the terminal
dashboard all build on it. Must not import ``jailbee.dashboard.tui``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple

from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from jailbee import agent_status, git, notices
from jailbee.agent_status import ModelRoute
from jailbee.autostart_profiles import profile_names
from jailbee.config import (
    format_ttl,
    load_repo_config,
)
from jailbee.global_config import (
    GlobalConfig,
    default_global_config_path,
    load_global_config,
)
from jailbee.lifecycle import (
    ContainerInfo,
    agent_config_homes,
    agent_homes,
    annotate_activity,
    annotate_agent_status,
    list_containers,
    tracking_findings,
)
from jailbee.orchestration.grant import CheckpointAction
from jailbee.paths import repo_config_path
from jailbee.remote_ssh.repo_scope import RemoteRepoScope

if TYPE_CHECKING:
    from sqlmodel import Session

    from jailbee.agent_activity import ActivityReader
    from jailbee.apps import AppSpec
    from jailbee.config import Config
    from jailbee.host_target import ParentHead
    from jailbee.incus import Incus
    from jailbee.notices import Notice
    from jailbee.orchestration.runner_model import Runner
    from jailbee.procstat import ActivitySampler


log = logging.getLogger(__name__)

NOTHING_TO_SHOW = (
    "No repos registered, and no jailbee config could be loaded for the current "
    "directory. Run `jailbee config init` here, `jailbee config validate` if a "
    "config file already exists, or start the dashboard from a registered repo."
)
"""Launch-time guard message shared by the TUI and `cli`.

Deliberately does not name a cause: the current directory resolves to nothing
whether it has no `.jailbee/config.yaml` and `scratch.enabled` is false, or it
is `$HOME`/the filesystem root (which scratch refuses), or its name slugifies
to nothing, or its config file exists but does not parse.

The remedy is cause-neutral for the same reason: both branches out of it work
whichever of those fired, and naming no cause must not also mean leaving the
user with no next step — which is what the earlier, single-cause wording
carried by implication and this one has to say outright.
"""

# How long a dashboard waits for its first snapshot — a cold service's first
# gather included — before giving up on the user's own terminal.
STARTUP_TIMEOUT_SECONDS = 30.0


class AppMenuEntry(NamedTuple):
    """One registry app as the action menu needs it: a dispatch verb plus
    the text to show for it.

    ``verb`` is what :func:`_dispatch_action` splits and inserts the
    container name after — see :func:`_app_menu_verb` for why it is the bare
    `AppSpec.name` for a builtin (``ide``, ``chrome``, ``firefox``: each a
    real top-level ``jailbee`` command taking the container as a plain
    positional) but ``"apps run <name> --container"`` for a config-sourced
    `apps:` entry. ``label`` is `AppSpec.description` when the repo's config
    set one (JetBrains sets ``"JetBrains idea"``, a browser sets
    ``"Chrome"``); it falls back to the bare app name for a user's ``apps:``
    entry that left ``description`` empty, so the menu never renders a blank
    label.
    """

    verb: str
    label: str


def _app_menu_verb(spec: AppSpec) -> str:
    """The :func:`_dispatch_action` verb for one registry app.

    A builtin (``chrome``, ``firefox``, ``ide``) is a real top-level
    ``jailbee`` command that takes the container as a plain positional, so
    its bare name dispatches correctly, keeps ``action:ide``/``action:chrome``
    quick keys matching (:data:`KEY_BINDINGS`), and keeps `--force` working
    through the unmodified :data:`ATTACH_VERBS` check.

    A config-sourced ``apps:`` entry has no such command — dispatching its
    bare name only works at all when the entry set ``top_level: true``
    (`entry._top_level_app_names`), and even then `entry.rewrite_app_argv`
    turns ``jailbee <app> <name>`` into ``apps run <app> <name>``, where
    Ruling 24 made the container an *option* (``--container``), not a second
    positional — ``<name>`` would land in the app's own variadic ``args``
    instead of naming the container, silently launching in the default one.
    Routing explicitly through ``apps run <name> --container`` here — rather
    than through the top-level command and its rewrite — dispatches
    correctly whether or not the entry declared ``top_level``, and works for
    one that did not (which the bare-name form cannot reach at all: Typer has
    no such command to rewrite).
    """
    if spec.source == "builtin":
        return spec.name
    return f"apps run {spec.name} --container"


@dataclass(frozen=True)
class RepoAdvisory:
    """One thing a repo owes the user: an upgrade action or a deprecation notice.

    Gathered once by `gather_rows` and carried in the snapshot, so a front-end
    renders and dismisses it without reading the state DB or the config.
    ``key``/``scope`` are the dismissal identity (``"apply"``/``"base-build"``
    scoped to the container prefix, or a `notices.Notice`'s own);
    ``fingerprint`` is what a dismissal records (empty for a notice); ``lines``
    is the block body without the call-to-action footer; ``summary`` is the one
    line shown among the repo's warnings. ``action`` is None for a deprecation
    notice, which has no command to run.
    """

    key: str
    scope: str
    lines: tuple[str, ...]
    fingerprint: str
    summary: str
    action: Literal["apply", "base_build"] | None = None


@dataclass
class RepoGroup:
    """One repo's containers. ``repo_root`` is None for orphan groups
    (jailbee-managed containers whose repo config could not be loaded) and is
    what distinguishes them. ``config_path`` is None for those *and* for a repo
    that has no ``.jailbee/config.yaml`` of its own, whose config is
    synthesized — so it gates nothing on its own: it says only whether a child
    is addressed with ``--config`` or by its cwd (see :class:`RepoTarget`).
    ``apps`` mirrors the repo's GUI app registry (`apps.resolve_apps`,
    builtins and `apps:` entries alike) in registry order, and drives the
    corresponding action-menu entries; orphan groups keep it empty. It
    replaces what used to be two separate booleans (``ide_enabled``,
    ``chrome_enabled``) — the registry can hold any number of apps, not just
    those two, and each carries its own display label (see
    :class:`AppMenuEntry`).
    ``loose_ttl_default`` is the repo's effective ``loose_auto_revert.after``
    as prompt-ready text — what the GUI's duration dialog pre-selects — or
    None when auto-revert is disabled, which tells the GUI not to ask at all
    (there is no TTL to schedule). Orphan groups keep None.
    ``push_action_default``/``push_source_default`` mirror the repo's effective
    ``push.default_action``/``default_source``, so a front-end can tell whether
    `jailbee git push` would stop to ask a question its own child process
    cannot answer. Orphan groups keep ``PushConfig``'s defaults.
    ``agent_homes`` are ``(container, agent, session home)`` for this group's
    containers and the repo's pooled agents (``lifecycle.agent_homes``);
    `sample_activity` matches each container against its own. Orphan groups
    keep ``()``.
    ``agent_config_homes`` are the matching shared config homes
    (``lifecycle.agent_config_homes``), where an agent's transcripts live;
    orphan groups keep ``()``.
    ``optional_mounts`` lists the repo config's `optional_mounts:` kinds, which
    the terminal menu's Mounts… panel lists. Orphan groups keep
    it empty.
    ``mount_ttl_defaults`` maps each optional-mount kind to the TTL the Mount…
    flow pre-selects, None = attach without asking (policy off, `never`, or a
    malformed value the CLI will report).
    ``remote_mountable`` lists the kinds a restricted remote SSH session may
    attach under `remote.ssh` (`remote_ssh.mount_policy.grantable_kinds`); the
    Mounts… panel offers only these over SSH. ``web_mountable`` is computed
    independently against `remote.web`; neither transports host paths to the
    browser. Orphan groups keep both empty.
    ``checkout`` is what the repo's own working tree has checked out — a
    branch name, or ``@<sha>`` on a detached HEAD — shown beside the heading;
    None for orphan groups and when git cannot say.
    ``advisories`` are the repo's owed upgrade actions and deprecation notices
    (`RepoAdvisory`); orphan groups keep ``()``.
    ``orchestration_profiles`` are the sorted names of the orchestration
    profiles the repo can grant (host and host-local; the repo layer adds
    none); orphan groups keep ``()``."""

    prefix: str
    repo_root: str | None
    config_path: Path | None
    containers: list[ContainerInfo]
    apps: list[AppMenuEntry] = field(default_factory=list)
    loose_ttl_default: str | None = None
    push_action_default: str = "ask"
    push_source_default: str = "base"
    column_notice: str | None = None
    agent_state_complete: bool = False
    agent_homes: tuple[tuple[str, str, Path], ...] = ()
    agent_config_homes: tuple[tuple[str, str, Path], ...] = ()
    optional_mounts: tuple[str, ...] = ()
    mount_ttl_defaults: dict[str, str | None] = field(default_factory=dict)
    remote_mountable: tuple[str, ...] = ()
    web_mountable: tuple[str, ...] = ()
    checkout: str | None = None
    advisories: tuple[RepoAdvisory, ...] = ()
    memory_default: str = "16GiB"
    autostart_profiles: tuple[str, ...] = ()
    autostart_services: tuple[str, ...] = ()
    service_descriptions: dict[str, str] = field(default_factory=dict)
    autostart_default_profile: str | None = None
    orchestration_profiles: tuple[str, ...] = ()
    default_runner: str | None = None
    default_runner_source: str | None = None
    checkpoint_action: CheckpointAction = "fresh"
    checkpoint_self_action: CheckpointAction = "compact"
    # The effective agent as `profile/model` for the repo row (`claude/opus`, `codex`).
    agent_label: str | None = None
    runner_profiles: tuple[str, ...] = ()
    default_project: str | None = None
    # Outbox "Sent" log records of every container of this repo (destroyed ones
    # included); set by the state service's gatherer, 0 = none.
    sent_count: int = 0
    # Registered root whose config failed to load. Keep repo_root None so
    # ordinary repository actions stay disabled; local Resume can report it.
    unavailable_repo_root: str | None = None
    # Used only before the gatherer publishes the resolved TTLs.
    cache_aliases: SkipJsonSchema[Annotated[dict[str, str], Field(exclude=True)]] = field(
        default_factory=dict, repr=False, compare=False
    )
    # Used only before the gatherer publishes the resolved routes.
    alias_routes: SkipJsonSchema[Annotated[dict[str, ModelRoute], Field(exclude=True)]] = field(
        default_factory=dict, repr=False, compare=False
    )


def _github_slug_of(cfg: Config) -> str | None:
    """The repo's GitHub ``owner/name`` PR numbers resolve against, or None."""
    from jailbee.pr import pr_repo_slug

    return pr_repo_slug(cfg.repo_root, cfg.upstream_remote)


def _agent_label(cfg: Config, runner: Runner | None) -> str | None:
    """The repo's effective agent for its row: the default runner, else the legacy launch.

    A legacy value is parenthesised: no runner is set, so the picker marks no row current.
    """
    from jailbee.dashboard.agent_choice import legacy_label, runner_label

    if runner is not None:
        return runner_label(runner)
    from jailbee.agents import primary_agent
    from jailbee.autostart import litellm_autostart_on

    if litellm_autostart_on(cfg):
        profile = cfg.litellm_view().config.default_profile
        return legacy_label(profile) if profile else None
    name = primary_agent(cfg).name
    return legacy_label(name) if name else None


@dataclass(frozen=True)
class RepoTarget:
    """How a spawned `jailbee` child is pointed at one repo.

    A configured repo is addressed with ``--config <path>``, which works from
    any cwd and is what both front-ends have always done. A repo with no config
    file has no path to point at, so it is addressed by running the child in
    the repo root and letting the ordinary cwd resolution synthesize the config
    (`config.load_repo_config`). Setting the cwd for both cases keeps one code
    path; only the flag differs, and an explicit ``--config`` wins over cwd
    resolution anyway, so a configured repo's behaviour is unchanged.
    """

    repo_root: Path
    config_path: Path | None

    @classmethod
    def of(cls, group: RepoGroup) -> RepoTarget | None:
        """The target for ``group``, or None for an orphan group (no repo root).

        This is the actionability test both front-ends gate on. It is *not*
        ``config_path is not None``: that would refuse a repo whose config was
        synthesized rather than read, which is a real repo with real containers
        and a root to run in.
        """
        if group.repo_root is None:
            return None
        return cls(Path(group.repo_root), group.config_path)

    @classmethod
    def orphan(cls) -> RepoTarget:
        """The target for an orphan row's `jailbee orphan …` child: no repo, run from home.

        `orphan` commands read no repo, so the cwd only has to exist.
        """
        return cls(Path.home(), None)

    def flags(self) -> list[str]:
        """The ``--config`` argv fragment, empty when there is no file."""
        return ["--config", str(self.config_path)] if self.config_path is not None else []

    def cwd(self) -> Path:
        """The directory to run the child in — always the repo root."""
        return self.repo_root


def registered_repo_roots(*, scope: RemoteRepoScope | None = None) -> list[Path]:
    """Repo roots for all ``RegisteredRepo`` rows whose directory still exists.

    This used to return config-file paths, which silently dropped a repo that
    has no config file — the scratch case, which is a real repo with real
    containers. A row whose directory is gone is skipped; the dashboard never
    prunes the registry (``refresh_all`` does).

    The registry is the only source of repos besides the launch cwd; every
    other repo is swept into view-only "(orphan)" groups. So "all repos are
    orphans except the cwd one" means the table was emptied, not a dashboard
    bug. Only ``jb init``, ``jb apply`` and ``jb new`` write it, so the
    recovery is ``jb apply`` per repo.
    """
    from sqlmodel import Session, select

    from jailbee.db import get_engine
    from jailbee.db.models import RegisteredRepo

    out: list[Path] = []
    with Session(get_engine()) as session:
        for repo in session.exec(select(RegisteredRepo)).all():
            if scope is not None and not scope.allows(repo.container_prefix):
                continue
            root = Path(repo.repo_root)
            if root.is_dir():
                out.append(root)
    return out


def _dedupe_roots(candidates: Iterable[Path]) -> list[Path]:
    """Dedupe by resolved path (symlinks, relative forms), keeping the caller's
    original Path objects and their order."""
    seen: set[Path] = set()
    ordered: list[Path] = []
    for p in candidates:
        rp = p.resolve()
        if rp in seen:
            continue
        seen.add(rp)
        ordered.append(p)
    return ordered


def collect_repo_roots(
    cwd_root: Path | None, *, scope: RemoteRepoScope | None = None
) -> list[Path]:
    """Registered repo roots plus the cwd's, deduped, cwd first."""
    registered = registered_repo_roots() if scope is None else registered_repo_roots(scope=scope)
    return _dedupe_roots(([cwd_root] if cwd_root is not None else []) + registered)


def _loose_ttl_default(cfg: Config, gcfg: GlobalConfig) -> str | None:
    """The repo's effective loose TTL as prompt text, None when disabled."""
    policy = cfg.effective_loose_auto_revert(gcfg)
    return format_ttl(policy.after) if policy is not None else None


def _mount_ttl_defaults(cfg: Config, gcfg: GlobalConfig) -> dict[str, str | None]:
    """Per-kind prompt default; a malformed value maps to None (the CLI reports it)."""
    out: dict[str, str | None] = {}
    for kind in cfg.optional_mounts:
        try:
            out[kind] = cfg.effective_mount_ttl(gcfg, kind)
        except ValueError:
            out[kind] = None
    return out


def global_config_or_defaults() -> GlobalConfig:
    """Load the global config, falling back to defaults on any error.

    The dashboard is a read-only viewer refreshed on a timer; an unreadable
    or invalid ``global.yaml`` must degrade to defaults rather than abort the
    gather (the CLI, which can report and exit, is stricter). A typo'd
    column name is no longer one of those errors — `load_global_config`
    recovers from it and hands back the sanitized config (valid names
    honoured, invalid ones dropped) rather than the whole block being lost;
    this only still degrades to `GlobalConfig()` on a genuine host-level
    schema problem. The dropped names are logged rather than surfaced in
    the UI on every refresh tick; retired-column warnings are instead shown
    once at startup or on the grouped repo's status line.
    """
    try:
        gcfg, dropped = load_global_config(default_global_config_path())
    except Exception:  # ConfigError, OSError — any of them means "use defaults"
        return GlobalConfig()
    if dropped:
        log.debug("global config: %s", "; ".join(dropped))
    return gcfg


def dashboard_config_migration_notice() -> str | None:
    """Load-time migration warning for the retired global dashboard column."""
    try:
        _, warnings = load_global_config(default_global_config_path())
    except Exception:
        warnings = []  # the ordinary loader reports unrelated config failures
    retired = [warning for warning in warnings if "ahead_diff" in warning]
    return "; ".join(retired) if retired else None


def group_warnings(group: RepoGroup, *, advisories: bool = True) -> list[tuple[str, str]]:
    """``(label, text)`` warnings about one repository, for its heading.

    The configuration's own migration notice, then one line per base whose
    fetched remote-tracking ref is ahead of (or diverged from) the local one.
    Then, unless ``advisories`` is False (a front-end that renders them in
    their own block), one line per `RepoAdvisory`.
    Built from the already gathered group, so it reads nothing new.
    """
    out: list[tuple[str, str]] = []
    if group.column_notice:
        out.append(("config note", group.column_notice))
    for _repo, base, warning in tracking_findings(group.containers):
        out.append(("target", f"{base}: {warning}"))
    if advisories:
        for a in group.advisories:
            out.append(("upgrade" if a.action is not None else "deprecated", a.summary))
    return out


def gather_rows(
    incus: Incus,
    repo_roots: list[Path],
    *,
    with_git: bool,
    parent_heads: Mapping[str, ParentHead] | None = None,
) -> list[RepoGroup]:
    """Build per-repo groups, then append orphan groups.

    Unscoped and unpinned: named repos first, alphabetically, orphans last.
    `present` applies a client's scope and cwd pin.

    Each root's own config drives accurate git-status/base/background-jobs.
    Repos are identified by their root, not by their config file, so a repo
    with no ``.jailbee/config.yaml`` — whose config ``load_repo_config``
    synthesizes — groups its own containers instead of falling through to the
    orphan bucket. An unloadable config is skipped (read-only — the registry
    is never pruned here). A final ``all_repos=True`` scan surfaces
    jailbee-managed containers whose repo we could not load, as view-only
    groups. Registered roots with failed configs are retained separately for
    local-only Resume error recovery; ordinary repo actions stay disabled.

    Each repo's upgrade/deprecation advisories are gathered here too, from one
    state-DB session shared by the whole gather. The config load runs inside
    `notices.collecting()` — a ContextVar, so it is entered in this very
    thread — which turns the deprecation notices into data instead of lines in
    the state-service log.

    ``parent_heads`` (each container's HEAD from the previous gather pass) is
    what children and forks compare with; see `lifecycle.list_containers`.
    """
    with ExitStack() as stack:
        return _gather_rows(incus, repo_roots, with_git, stack, parent_heads)


def _repo_advisories(
    stack: ExitStack,
    sessions: list[Session],
    cfg: Config,
    root: Path,
    raised: Sequence[Notice],
) -> tuple[RepoAdvisory, ...]:
    """A repo's advisories, or ``()`` when anything about them fails.

    Advisories are a courtesy: an unreadable state DB must never cost the
    dashboard its rows. The session is opened lazily and shared via `sessions`.
    """
    from datetime import UTC, datetime

    from sqlmodel import Session as SqlSession

    from jailbee import __version__
    from jailbee.config.local_layer import local_config_path
    from jailbee.dashboard.advisories import repo_advisories
    from jailbee.db import get_engine

    try:
        if not sessions:
            sessions.append(stack.enter_context(SqlSession(get_engine())))
        # The strings the config loader passes as a notice's `source`: the repo
        # file by `str(path)`, the local layer by `str(local_config_path(prefix))`.
        files: set[str] = {str(local_config_path(cfg.container_prefix))}
        repo_file = repo_config_path(root)
        if repo_file is not None:
            files.add(str(repo_file))
        return repo_advisories(
            sessions[0],
            cfg.container_prefix,
            __version__,
            now=datetime.now(UTC),
            raised=raised,
            config_files=files,
        )
    except Exception:
        log.debug("advisories unavailable for %s", cfg.container_prefix, exc_info=True)
        # A failed flush/commit leaves the shared session unusable until rolled
        # back; without this every later repo in the gather would lose its advisories.
        for session in sessions:
            try:
                session.rollback()
            except Exception:
                log.debug("advisory session rollback failed", exc_info=True)
        return ()


def _gather_rows(
    incus: Incus,
    repo_roots: list[Path],
    with_git: bool,
    stack: ExitStack,
    parent_heads: Mapping[str, ParentHead] | None = None,
) -> list[RepoGroup]:
    from jailbee.apps import resolve_apps
    from jailbee.litellm_render import alias_routes, cache_aliases
    from jailbee.remote_ssh.mount_policy import grantable_kinds

    groups: list[RepoGroup] = []
    covered: set[str] = set()
    failed_roots: set[Path] = set()
    base_cfg = None
    # Collected, not printed: `clear_emit_caches` re-arms the once-per-process
    # emitters on every gather, so a legacy global key would hit the log each tick.
    with notices.collecting():
        gcfg = global_config_or_defaults()
    # One `incus list` per gather, shared by every repo and the orphan scan:
    # each listing makes the daemon build every instance's full state, and
    # the dashboards gather every few seconds. Fetched on first use, so a
    # gather with no loadable repo still never calls Incus.
    instances: list[dict[str, Any]] | None = None
    sessions: list[Session] = []
    for root in repo_roots:
        try:
            with notices.collecting() as raised:
                # Re-arm the once-per-process emitters, or a notice raised on
                # the first gather would never be raised (nor vanish) again.
                notices.clear_emit_caches()
                cfg = load_repo_config(root)
        except Exception:  # OSError, YAML parse, Pydantic validation, no scratch
            failed_roots.add(root.resolve())
            continue
        advisories = _repo_advisories(stack, sessions, cfg, root, raised)
        if base_cfg is None:
            base_cfg = cfg
        if instances is None:
            instances = incus.list_containers()
        containers = list_containers(
            cfg,
            incus,
            all_repos=False,
            with_git_status=with_git,
            with_background=True,
            instances=instances,
            parent_heads=parent_heads,
        )
        from jailbee.autostart_plan import TRIGGER_ORDER, rerunnable_stages
        from jailbee.autostart_profiles import profiled_config
        from jailbee.autostart_rerun import eligible_autostart, failed_targets

        slug = _github_slug_of(cfg)
        for c in containers:
            c.pr_slug = slug
            c.configured_mounts = tuple(cfg.optional_mounts)
            c.configured_mounts_known = True
            profile = (
                c.autostart_profile
                if c.autostart_profile in profile_names(cfg.autostart)
                else cfg.autostart.default_profile
            )
            effective = profiled_config(cfg, profile)
            c.autostart_failed = len(failed_targets(effective, c.name))
            c.autostart_rerunnable = any(
                rerunnable_stages(eligible_autostart(effective), trigger)
                for trigger in TRIGGER_ORDER
            )
        covered.add(cfg.container_prefix)
        orch_view = cfg.orchestration_view()
        runner = orch_view.default_runner
        from jailbee.autostart import effective_runner

        applied = effective_runner(cfg, None, runner, warn=False)  # what autostart launches
        for c in containers:
            if c.agent_runner is None:  # no label of its own: the repo default applies
                c.agent_runner = _agent_label(cfg, applied)
                c.agent_source = orch_view.default_runner_source if applied else "legacy"
        litellm_view = cfg.litellm_view()
        litellm_config = litellm_view.config
        groups.append(
            RepoGroup(
                cfg.container_prefix,
                str(cfg.repo_root),
                repo_config_path(root),
                containers,
                apps=[
                    AppMenuEntry(_app_menu_verb(spec), spec.description or spec.name)
                    for spec in resolve_apps(cfg)
                ],
                loose_ttl_default=_loose_ttl_default(cfg, gcfg),
                push_action_default=cfg.push.default_action,
                push_source_default=cfg.push.default_source,
                column_notice="; ".join(
                    warning for warning in cfg.column_warnings() if "ahead_diff" in warning
                )
                or None,
                agent_homes=agent_homes(cfg, [c.name for c in containers]),
                agent_config_homes=agent_config_homes(cfg, [c.name for c in containers]),
                optional_mounts=tuple(cfg.optional_mounts),
                mount_ttl_defaults=_mount_ttl_defaults(cfg, gcfg),
                remote_mountable=grantable_kinds(gcfg.remote.ssh, cfg),
                web_mountable=grantable_kinds(gcfg.remote.web.policy, cfg, transport="web"),
                checkout=git.get_checkout_label(root),
                advisories=advisories,
                memory_default=cfg.defaults.memory,
                autostart_profiles=profile_names(cfg.autostart),
                autostart_services=tuple(cfg.services),
                service_descriptions={
                    name: " ".join(svc.description.split())
                    for name, svc in cfg.services.items()
                    if svc.description.strip()
                },
                autostart_default_profile=cfg.autostart.default_profile or "all",
                orchestration_profiles=tuple(sorted(orch_view.profiles)),
                default_project=cfg.github.project,
                default_runner=runner.describe() if runner else None,
                default_runner_source=orch_view.default_runner_source,
                checkpoint_action=orch_view.repo.checkpoint.action,
                checkpoint_self_action=orch_view.repo.checkpoint.self_action,
                agent_label=_agent_label(cfg, runner),
                cache_aliases=cache_aliases(gcfg.litellm, litellm_view),
                alias_routes=alias_routes(gcfg.litellm, litellm_view),
                runner_profiles=tuple(sorted(litellm_config.effective_profiles()))
                if litellm_config.enabled
                else (),
            )
        )

    unavailable: dict[str, str] = {}
    if failed_roots:
        from jailbee.remote_ssh.repo_scope import registered_repos

        unavailable = {
            repo.prefix: str(repo.root)
            for repo in registered_repos()
            if repo.root.resolve() in failed_roots
        }
    if base_cfg is None and unavailable:
        from jailbee.config import load_orphan_base_config

        # No loaded repo is required to list the failed registered repos' rows.
        base_cfg = load_orphan_base_config(Path.home())
        instances = incus.list_containers()
    if base_cfg is not None:
        all_rows = list_containers(
            base_cfg,
            incus,
            all_repos=True,
            with_git_status=False,
            with_background=False,
            instances=instances,
        )
        orphans: dict[str, list[ContainerInfo]] = {}
        for c in all_rows:
            # `c.repo is None` is defensive AND narrows str|None -> str for
            # the dict key below (list_containers in practice always sets it).
            if c.repo is None or c.repo in covered:
                continue
            orphans.setdefault(c.repo, []).append(c)
        for prefix in sorted(orphans):
            groups.append(
                RepoGroup(
                    prefix,
                    None,
                    None,
                    orphans[prefix],
                    unavailable_repo_root=unavailable.get(prefix),
                )
            )

    def _sort_key(g: RepoGroup) -> tuple[bool, str]:
        # Orphan groups are the ones with no repo root — `config_path` is no
        # longer the discriminator, since a scratch repo has a root but no file.
        return (g.repo_root is None, g.prefix)

    groups.sort(key=_sort_key)
    return groups


def gather_live(
    incus: Incus,
    extra_roots: Sequence[Path],
    *,
    with_git: bool,
    parent_heads: Mapping[str, ParentHead] | None = None,
) -> list[RepoGroup]:
    """One snapshot for the state service: repo roots re-resolved per gather.

    Both dashboards refresh on a timer, and the set of registered repos moves
    underneath them: `jailbee new` registers a repo the first time it is used
    (`cli.py`), and `egress_pool.refresh_all` unregisters — then a later
    command re-registers — a repo whose config file momentarily disappeared.
    A root list captured at launch therefore goes stale, and a repo missing
    from it is not merely absent: `gather_rows`'s ``all_repos`` scan still
    finds its containers and files them under a view-only orphan group, where
    ``actions_for_container`` yields no actions and the right-click menu never
    opens. Re-resolving here is what keeps that self-healing instead of
    requiring a dashboard restart.

    The registry read is a single indexed SQLite select against a WAL
    database — cheap next to the `incus list` (and git probes) in the gather
    it precedes.

    ``extra_roots`` are the connected dashboards' cwd repos, which may not be
    registered. The result is unscoped and unpinned; each dashboard applies
    its own `present`. ``parent_heads`` is forwarded to `gather_rows`.
    """
    return gather_rows(
        incus,
        _dedupe_roots([*extra_roots, *registered_repo_roots()]),
        with_git=with_git,
        parent_heads=parent_heads,
    )


def present(
    groups: Sequence[RepoGroup],
    cwd_root: Path | None,
    scope: RemoteRepoScope | None = None,
) -> list[RepoGroup]:
    """A snapshot as one dashboard shows it: its scope applied, its cwd repo first.

    The state service gathers for every dashboard at once, so neither can be
    baked into the snapshot. Filtering by prefix matches what `gather_rows`
    used to do with a scope: excluded registered repos and orphan groups are
    both keyed by their container prefix.
    """
    shown = [g for g in groups if scope is None or scope.allows(g.prefix)]
    if cwd_root is not None:
        shown.sort(key=lambda g: g.repo_root != str(cwd_root))
    return shown


def carry_forward_git_status(new_groups: list[RepoGroup], prev_groups: list[RepoGroup]) -> None:
    """Copy last-known git_status into a fresh base-refresh snapshot.

    A base (non-git) gather leaves every ContainerInfo.git_status None. To
    avoid the git columns flickering blank between git-tier refreshes, fill
    each still-None git_status from the container of the same name in the
    previous snapshot (if it had one). Mutates new_groups in place.
    """
    prev_status = {
        c.name: c.git_status for g in prev_groups for c in g.containers if c.git_status is not None
    }
    for g in new_groups:
        for c in g.containers:
            if c.git_status is None and c.name in prev_status:
                c.git_status = prev_status[c.name]


def sample_activity(
    groups: list[RepoGroup],
    sampler: ActivitySampler,
    reader: ActivityReader | None = None,
) -> None:
    """Fill every container's CPU/DOING/AGENT fields from one sampler reading.

    One reading per screen, not one per repo group: the sampler stamps the
    elapsed time itself, so splitting a frame across several calls would
    measure several different windows.

    AGENT is then read per group from its containers' own session homes,
    from the same reading. One group's failure clears that group only.
    With a `reader`, each group's AGENT summaries also carry what the
    agent is doing, read from the repo's shared config home; the reader
    forgets sessions that were not live this tick.

    """
    annotate_activity([c for g in groups for c in g.containers], sampler)
    if reader is not None:
        reader.begin()
    try:
        for g in groups:
            g.agent_state_complete = False
            lookup = (
                None
                if reader is None
                else reader.lookup_for(
                    {(name, agent): home for name, agent, home in g.agent_config_homes},
                    sampler.processes,
                    cmdline=sampler.cmdline,
                )
            )
            try:
                complete = False
                try:
                    sessions = agent_status.read_sessions(g.agent_homes, strict=True)
                    complete = bool(g.agent_homes)
                except Exception:
                    log.debug("incomplete agent state for %s", g.prefix, exc_info=True)
                    sessions = agent_status.read_sessions(g.agent_homes)
                annotate_agent_status(g.containers, sessions, sampler, activity=lookup)
                g.agent_state_complete = complete and all(
                    sampler.complete(c.name) for c in g.containers if c.state == "Running"
                )
            except Exception:  # one group's reading must not end the tick for the rest
                log.debug("failed to read agent state for %s", g.prefix, exc_info=True)
                for c in g.containers:
                    c.agent_status = ()
    finally:
        if reader is not None:
            reader.finish()


@dataclass(frozen=True)
class Row:
    """One cursor stop in the dashboard: a repo header or a container.

    Headers are selectable so a folded group can be reached and unfolded, and
    so the cursor behaves like the tree it is drawing. ``key`` is the repo
    prefix for a header and the container name for a container — the two
    namespaces are kept apart by ``kind`` rather than by a sentinel prefix,
    which would break the moment a container name looked like a repo one.
    """

    kind: Literal["repo", "container"]
    key: str


def selectable_rows(groups: list[RepoGroup], folded: frozenset[str] = frozenset()) -> list[Row]:
    """Cursor stops in display order.

    Every group contributes its header, folded or not; a folded group
    contributes none of its containers.
    """
    rows: list[Row] = []
    for g in groups:
        rows.append(Row("repo", g.prefix))
        if g.prefix in folded:
            continue
        rows += [Row("container", c.name) for c in g.containers]
    return rows


def move_selection(rows: list[Row], current: Row | None, delta: int) -> Row | None:
    """Move the highlight by ``delta`` rows, clamped at both ends."""
    if not rows:
        return None
    if current not in rows:
        return rows[0]
    idx = rows.index(current)
    return rows[max(0, min(len(rows) - 1, idx + delta))]


def reconcile_selection(rows: list[Row], current: Row | None, last_index: int) -> Row | None:
    """Keep ``current`` if still present; else clamp ``last_index`` into the
    refreshed list (nearest remaining row). None when the list is empty."""
    if not rows:
        return None
    if current in rows:
        return current
    return rows[min(last_index, len(rows) - 1)]


def container_of(row: Row | None) -> str | None:
    """The container a row acts on, or None for a header or no selection.

    Every action path (``open_menu``, ``quick_verb``, ``view_only_note``,
    ``dispatch``) takes a container name, so a header row narrows to None
    here and falls into their existing "nothing selected" handling rather
    than each of them learning about rows.
    """
    return row.key if row is not None and row.kind == "container" else None


def fold_target(groups: list[RepoGroup], row: Row | None) -> str | None:
    """The repo prefix a fold key should act on for ``row``, else None.

    Accepts either kind of row so callers can resolve a group's prefix from
    its header or one of its container rows. The live-table fold action is
    currently triggered from a repo header; settings provide the other route.
    """
    if row is None:
        return None
    if row.kind == "repo":
        return row.key
    group = _find_group(groups, row.key)
    return group.prefix if group is not None else None


def toggle_folded(folded: frozenset[str], prefix: str) -> frozenset[str]:
    """``folded`` with ``prefix`` flipped."""
    return folded - {prefix} if prefix in folded else folded | {prefix}


def _find_group(groups: list[RepoGroup], name: str | None) -> RepoGroup | None:
    for g in groups:
        for c in g.containers:
            if c.name == name:
                return g
    return None


def prompt_target_kind(purpose: str, carry: tuple[str, ...] = ()) -> Literal["repo", "container"]:
    """What a prompt's or picker's ``target`` names, read from its ``purpose``.

    ``container-*`` and restart questions target a container; service toggles
    inherit the carried flow's target kind. Other questions target a repo prefix.
    A container may share its name with another repo's prefix (container
    ``alpha-x`` of repo ``alpha`` beside repo ``alpha-x``),
    so a target is never looked up as both.
    """
    if purpose == "autostart-services":
        return "container" if carry and carry[0] == "restart" else "repo"
    if purpose.startswith("container-") or purpose == "restart-autostart":
        return "container"
    return "repo"


def target_group(
    groups: list[RepoGroup], target: str, kind: Literal["repo", "container"]
) -> RepoGroup | None:
    """The listed repo that ``target`` — a prefix or a container name — belongs to."""
    if kind == "container":
        return _find_group(groups, target)
    return next((g for g in groups if g.prefix == target), None)
