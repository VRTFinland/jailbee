"""Container lifecycle: new/start/stop/restart/destroy/list/shell."""

from __future__ import annotations

import re
import signal
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from rich.markup import escape
from rich.text import Text

from jailbee import agent_status, table_format
from jailbee.config import CONTAINER_USERNAME, Config, HostMount, SharedCache
from jailbee.git import (
    GitFetchError,
    branch_exists_in_source,
    branch_exists_locally,
    count_commits_between,
    diff_shortstat_between,
    fetch_remote_ref,
    get_head_sha,
    has_commit,
    list_remotes,
    rev_parse,
    rev_parse_remote,
)

# `parse_shortstat` is imported (not reimplemented) so the host-side
# fallback below produces byte-identical `clean` / `+N -M` / `?` strings to
# the container-side probe — duplicating the parser is how the two would drift.
from jailbee.git_status import (
    BEHIND_UNKNOWN,
    PROBE_MISSING,
    GitStatus,
    merge_label,
    parse_shortstat,
    probe_many_parallel,
)
from jailbee.host_target import (
    ParentHead,
    SyncInputs,
    SyncTarget,
    TargetSnapshot,
    resolve_sync_target,
    resolve_target,
)
from jailbee.incus import Incus, IncusError
from jailbee.memory_limit import LIMIT_KEY
from jailbee.mounts import MountMode, PermanentMount
from jailbee.orchestration import labels as orch_labels
from jailbee.orchestration import view
from jailbee.procstat import ActivitySampler, SampleInput, read_container_cache
from jailbee.profiles import (
    _device_name_from_path,
    is_under_repo,
    profile_names,
)
from jailbee.retry import with_remote_retry
from jailbee.stopping import stop_container
from jailbee.tui import ConfirmFn, default_confirm, info, warn, warn_plain

if TYPE_CHECKING:
    from jailbee.accounts.models import AgentSession
    from jailbee.agent_status import ActivityLookup, AgentSummary, StateSettler
    from jailbee.autostart_plan import AutostartPlan
    from jailbee.branch_config import EscalationVerdict
    from jailbee.config import Autostart
    from jailbee.dashboard.prompt_cache import CacheState
    from jailbee.db.models import BackgroundJob
    from jailbee.orchestration.grant import ChildRights
    from jailbee.orchestration.runner import Runner
    from jailbee.orchestration.view import ChildView, GrantView
    from jailbee.procstat import ProcessActivity, ProcessMemory
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope


@dataclass(frozen=True)
class ServiceState:
    """One service of a running container: its name and `service ls` state."""

    name: str
    state: str


@dataclass
class ContainerInfo:
    name: str
    state: str
    network: str | None
    ip: str | None
    memory_limit: str | None
    repo: str | None = None
    mode: str = "clone"
    loose_until: datetime | None = None
    # The deadline label is set but unusable: loose, and nobody knows until when.
    loose_until_unreadable: bool = False
    base_branch: str | None = None
    repo_dir: str | None = None
    # The branch the container was created on (`user.jailbee.branch`), as typed;
    # None for a mount-mode container. The web dashboard attributes past
    # agent sessions by it.
    branch: str | None = None
    pr_number: int | None = None
    pr_state: Literal["open", "draft", "merged", "closed"] | None = None
    pr_author: bool = False
    # `owner/name` of the repo's GitHub upstream, set by the dashboard gather
    # (never parsed from container text); the PR hyperlink is built from it.
    pr_slug: str | None = None
    # The container's credential group, from
    # `user.jailbee.credential_group` (or its legacy spelling). None means it
    # inherits the repo's group; `accounts.groups.NO_GROUP` means it
    # deliberately shares none.
    credential_group: str | None = None
    autostart_profile: str | None = None
    autostart_failed: int = 0
    # Effective ordinary stages, derived by the dashboard gatherer from the host config.
    autostart_rerunnable: bool = False
    created_at: datetime | None = None
    # Incus last_used_at changes on every start, including daemon autostart.
    # Preserve RFC3339Nano verbatim: sub-microsecond starts must stay distinct.
    start_identity: str | None = None
    base_image: str | None = None
    memory_usage: int | None = None
    memory_override: bool = False
    # Raw inputs for the CPU/DOING columns, from the same `incus list`
    # payload as `memory_usage`. `init_pid` is the container's pid 1 on the
    # host, which is how `procstat` finds the container's cgroup.
    init_pid: int | None = None
    cpu_usage_ns: int | None = None
    cpu_limit: str | None = None  # raw `limits.cpu`; see `_parse_cpu_limit`
    # Derived from two readings, written in place by `annotate_activity` the
    # way `git_status` is written by the git tier — never by `list_containers`.
    cpu_percent: float | None = None
    activity: tuple[ProcessActivity, ...] = ()
    # Top programs by CPU share (no threshold) and by resident memory, from
    # the same reading; written in place by `annotate_activity`.
    top_cpu: tuple[ProcessActivity, ...] = ()
    top_mem: tuple[ProcessMemory, ...] = ()
    # From the same sampler reading as `activity`, written in place by
    # `annotate_agent_status`; never by `list_containers`.
    agent_status: tuple[AgentSummary, ...] = ()
    git_status: GitStatus | None = None
    # Incus volatile.uuid, the key of the host outbox store; set by `list_containers`.
    uuid: str | None = None
    # Staged proposals per kind read from the host outbox store, whatever the
    # container's state or mount mode (`git_status` is None for stopped and
    # mount rows). None = not read or unreadable, never zero.
    outbox_pr: int | None = None
    outbox_issue: int | None = None
    # Actionable unread inbox items from the host broker store, whatever the
    # container's state. 0 = none; None = the store or the uuid is unreadable.
    inbox_unread: int | None = None
    # Liveness belongs to the gathered phase, not to the later rendering time.
    # None is an unobserved/hand-built row; real job snapshots carry a bool.
    job_live: bool | None = None
    # Outbox "Sent" log records of this container's current incarnation; set by
    # the state service's gatherer (never by `list_containers`), 0 = none.
    sent_count: int = 0
    # The container's services and their `service ls` states, written by the
    # state service's service probe (never by `list_containers`). None = none
    # gathered (stopped, not probed yet); `services_unknown` = the probe failed.
    services: tuple[ServiceState, ...] | None = None
    services_unknown: bool = False
    job_phase: str | None = None
    job_pid: int | None = None
    job_kind: str | None = None
    job_started_at: datetime | None = None
    # Recorded failure message of the job row, so UIs can explain *why* a job
    # failed. Not a `jailbee ls` column — `jailbee job ls` is where errors are listed.
    job_error: str | None = None
    # The `optional_mounts` kinds attached right now, read from the instance's
    # own `optional-<kind>` disk devices (`mounts.DEVICE_NAME_PREFIX`). The
    # dashboard's Mounts… panel offers from this.
    optional_mounts: tuple[str, ...] = ()
    # Every kind the container's repo config offers, attached or not, in config
    # order. Set by the dashboard gather (`list_containers` leaves it empty: with
    # `all_repos` it holds only the base repo's config); the MOUNT column shows
    # the kinds that are off next to the ones that are on.
    configured_mounts: tuple[str, ...] = ()
    # Deadlines from mounts.mount_until; attached kinds without one never expire.
    mount_until: dict[str, datetime] = field(default_factory=dict)
    # Kinds whose deadline label is set but unusable (`mounts.unreadable_deadlines`).
    mount_until_unreadable: tuple[str, ...] = ()
    # Whether the instance's devices were read, so that `optional_mounts` is an
    # answer and not a gap. A row without an instance (a job, a fake) has none.
    mounts_known: bool = False
    # Whether the repo config was read, so that `configured_mounts` is an answer.
    configured_mounts_known: bool = False
    # Attached kind -> read-only or read-write, from its device; absent = unreadable.
    mount_modes: dict[str, MountMode] = field(default_factory=dict)
    # Every other host mount of the instance; None = its devices were not read.
    permanent_mounts: tuple[PermanentMount, ...] | None = None
    # Container-scope egress overrides from `user.jailbee.egress_extra`
    # (`jailbee net egress add` on this container), sorted; empty when the
    # label is absent or unreadable.
    egress_extra: tuple[str, ...] = ()
    # Whether that label was read, so that an empty `egress_extra` is an answer.
    egress_known: bool = False
    # `user.jailbee.alias`: the user's rename (`jailbee rename`). The real
    # name never changes; `shown_name` displays this, resolution accepts it.
    alias: str | None = None
    # `user.jailbee.fork_of`: the full name of the container this one was
    # forked from (`jailbee fork`). May name a container that no longer exists.
    fork_of: str | None = None
    # `pool` of the instance's root disk device (path "/"), read for the
    # dashboard's storage pool status; None when it has none.
    root_pool: str | None = None
    # Orchestration (`jailbee.orchestration.view`): `grant` from the grant
    # label, `child` from the spawned-by/state/rights labels; the counts and
    # `orchestrator_running` are derived across the whole list by
    # `view.annotate` (None for a container that is not a child).
    grant: GrantView | None = None
    child: ChildView | None = None
    running_children: int = 0
    queued_children: int = 0
    orchestrator_running: bool | None = None
    # The agent the next session launches, as `profile/model`, and where the
    # choice comes from: `container` (its own runner label), a layer of the
    # repo's default runner (`local`/`repo`/`global`) or `legacy`. `list_containers`
    # sets only the label; the dashboard gatherer fills in the repo default.
    agent_runner: str | None = None
    agent_source: str | None = None
    # The default push's candidate head and required PR number, if fixed by the
    # labels. The state service supplies a separate observation of open PRs.
    pr_push_candidate: tuple[str, int | None] | None = None
    pr_push_match: int | Literal["absent"] | None = None

    @property
    def display_name(self) -> str:
        """Short name with the ``<repo>-`` prefix stripped, if present."""
        if self.repo and self.name.startswith(f"{self.repo}-"):
            return self.name[len(self.repo) + 1 :]
        return self.name

    @property
    def shown_name(self) -> str:
        """NAME as listed: ``"alias (short)"`` with an alias, else :attr:`display_name`.

        Display only. Anything the user types back (pickers' values,
        missing-value candidates) keeps using ``display_name``.
        """
        if self.alias:
            return f"{self.alias} ({self.display_name})"
        return self.display_name

    @property
    def name_label(self) -> str:
        """:attr:`shown_name` led by the orchestrator glyph when the container holds a grant.

        The dashboard's NAME cell (which may be cut at its width cap) and the
        details card's title (never cut) both show this.
        """
        return f"{ORCHESTRATOR_GLYPH} {self.shown_name}" if self.grant else self.shown_name


def fork_source(c: ContainerInfo) -> str | None:
    """The short name of the container ``c`` was forked from; None when not a fork."""
    if not c.fork_of:
        return None
    source = c.fork_of
    if c.repo and source.startswith(f"{c.repo}-"):
        source = source[len(c.repo) + 1 :]
    return source


# Trims sub-microsecond precision that Incus (Go's RFC3339Nano) emits but
# datetime.fromisoformat can't parse: "...123456789Z" -> "...123456Z".
_SUBSEC_RE = re.compile(r"(\.\d{6})\d+")

# How many program names the DOING column spells out before folding the
# rest into "+N". A glance, not a process list.
DOING_MAX_NAMES = 2

# Sentinel used to sort containers with no known creation time first (they are
# either mid-creation background rows or legacy containers) under "newest first".
_NEWEST_FIRST = datetime.max.replace(tzinfo=UTC)


def _parse_cpu_limit(raw: str | None) -> int | None:
    """How many CPUs a ``limits.cpu`` value grants, or None if it says nothing.

    Incus accepts three spellings: a count (``"4"``), a pinned range
    (``"0-3"``) and a pinned set (``"0,2,4"``). They are not
    interchangeable — rendering a set's first number as a count would
    misreport the container's width — so anything unrecognised returns None
    and the column simply shows no cap.
    """
    if not raw:
        return None
    text = raw.strip()
    if text.isdigit():
        return int(text) or None
    total = 0
    for part in text.split(","):
        item = part.strip()
        low, sep, high = item.partition("-")
        if sep:
            if not (low.isdigit() and high.isdigit()):
                return None
            span = int(high) - int(low) + 1
            if span <= 0:
                return None
            total += span
        elif item.isdigit():
            total += 1
        else:
            return None
    return total or None


_MEMORY_UNITS: dict[str, int] = {
    "": 1,
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "pb": 1000**5,
    "eb": 1000**6,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
    "pib": 1024**5,
    "eib": 1024**6,
}
_MEMORY_LIMIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([A-Za-z]*)")


def _parse_memory_limit(raw: str | None) -> int | None:
    """Bytes a ``limits.memory`` value grants, or None if it names no fixed size.

    Incus takes a byte count (``"1073741824"``) or a size with a decimal
    (``kB``/``MB``/``GB``…) or binary (``KiB``/``MiB``/``GiB``…) suffix. A
    percentage (``"50%"``) is a share of the *host's* memory, which this
    module does not know, so it — like anything unrecognised — returns None
    and MEM% shows no value rather than a wrong one.
    """
    if not raw:
        return None
    match = _MEMORY_LIMIT_RE.fullmatch(raw.strip())
    if match is None:
        return None
    multiplier = _MEMORY_UNITS.get(match.group(2).lower())
    if multiplier is None:
        return None
    return int(float(match.group(1)) * multiplier) or None


_MIB64 = 64 * 1024 * 1024
_DIFF_RE = re.compile(r"^\+(\d+) -(\d+)$")

STATE_SORT_RANK: dict[str, int] = {"Running": 0, "Frozen": 1, "Stopped": 2}
"""Dashboard sort order of container states; any other state ranks after these."""


def _text_key(value: str | None) -> table_format.SortKey | None:
    """Case-insensitive text; blank or missing sorts last."""
    if value is None or not value.strip():
        return None
    return (value.casefold(),)


def _diff_key(value: str | None) -> table_format.SortKey | None:
    """``"clean"`` before any change, changes by total lines; unknown is None."""
    if value == "clean":
        return (0, 0)
    match = _DIFF_RE.match(value or "")
    if match is None:
        return None
    return (1, int(match[1]) + int(match[2]))


def _json_count(value: str) -> str:
    """JSON keeps the ASCII probe token for a missing target, not the display bullet."""
    return PROBE_MISSING if value == BEHIND_UNKNOWN else value


def _count_key(value: str | None) -> table_format.SortKey | None:
    """A git count string (``"3"``); ``"•"`` (target missing) above every count;
    ``"—"`` / ``"?"`` are None."""
    if value == BEHIND_UNKNOWN:  # at least one commit behind, count unknown
        return (float("inf"),)
    return (int(value),) if value is not None and value.isdigit() else None


def _ip_key(value: str | None) -> table_format.SortKey | None:
    """Numeric address order (``10.0.0.9`` before ``10.0.0.10``)."""
    import ipaddress

    try:
        address = ipaddress.ip_address(value or "")
    except ValueError:
        return None
    return (address.version, int(address))


def _parse_incus_timestamp(raw: object) -> datetime | None:
    """Parse an Incus ``created_at`` string into an aware datetime, or None.

    Incus reports RFC3339Nano (``2026-07-13T14:30:00.123456789Z``) and uses
    the Go zero time (``0001-01-01T00:00:00Z``) for unset timestamps.
    """
    if not isinstance(raw, str) or not raw:
        return None
    s = _SUBSEC_RE.sub(r"\1", raw.strip())
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return None if dt.year <= 1 else dt


def _resolve_local_on_host(cfg: Config, status: GitStatus) -> GitStatus:
    """Fill in LOCAL ±/↑ from the host when the container could not.

    The container reports ``?`` when it does not hold the host's current
    tip. The host may still hold the *container's* HEAD — any earlier
    ``jailbee git pull`` put it there — so try the mirror direction locally.
    Both directions are object-presence checks; neither fetches, and
    neither writes a ref.

    Returns ``status`` unchanged when there is nothing to do, so the common
    case allocates nothing and runs no subprocess.
    """
    if status.local_diff != "?" or not status.head_sha:
        return status
    if not has_commit(cfg.repo_root, status.head_sha):
        return status
    raw_diff = diff_shortstat_between(cfg.repo_root, "HEAD", status.head_sha)
    raw_count = count_commits_between(cfg.repo_root, "HEAD", status.head_sha)
    if raw_diff is None or raw_count is None:
        # A present object but a failed command is still "unknown" — never
        # let a git failure render as `clean`.
        return status
    return replace(
        status,
        local_diff=parse_shortstat(raw_diff),
        local_count=raw_count if raw_count.isdigit() else "?",
    )


def _unimported_branches(cfg: Config, status: GitStatus) -> GitStatus:
    """Keep only the other branches whose tip is on neither the host nor a remote.

    Unknown remote containment counts as unimported, like the HEAD check in
    the destroy guard. Object-presence checks only; nothing is fetched.
    """
    if status.other_branches is None:
        return status
    kept = tuple(
        b
        for b in status.other_branches
        if b.remote_contained is not True and not has_commit(cfg.repo_root, b.sha)
    )
    return replace(status, other_branches=kept)


def snapshot_targets_for(
    cfg: Config,
    containers: Sequence[ContainerInfo],
    *,
    all_repos: bool = False,
    scope: RemoteRepoScope | None = None,
) -> dict[tuple[str, str], TargetSnapshot]:
    """Resolve one immutable host target per visible repository and base branch."""
    snapshots, _defaults, _roots = _snapshot_targets_with_defaults(
        cfg, containers, all_repos=all_repos, scope=scope
    )
    return snapshots


def _snapshot_targets_with_defaults(
    cfg: Config,
    containers: Sequence[ContainerInfo],
    *,
    all_repos: bool = False,
    scope: RemoteRepoScope | None = None,
) -> tuple[dict[tuple[str, str], TargetSnapshot], dict[str, str], dict[str, Path | None]]:
    """Return snapshots, each repository's effective default branch and its root.

    The root is None for a repository whose config cannot be loaded.
    """
    from sqlmodel import Session, col, select

    from jailbee.config import load_repo_config
    from jailbee.config.errors import ConfigError
    from jailbee.db import get_engine
    from jailbee.db.models import RegisteredRepo

    eligible = [
        c
        for c in containers
        if c.repo
        and (all_repos or c.repo == cfg.container_prefix)
        and (scope is None or scope.allows(c.repo))
        and c.state == "Running"
        and c.mode != "mount"
        and c.repo_dir
    ]
    if not eligible:
        return {}, {}, {}

    foreign = {c.repo for c in eligible if c.repo != cfg.container_prefix}
    roots: dict[str, Path] = {}
    if foreign:
        with Session(get_engine()) as session:
            for record in session.exec(
                select(RegisteredRepo).where(col(RegisteredRepo.container_prefix).in_(foreign))
            ).all():
                roots[record.container_prefix] = Path(record.repo_root)

    snapshots: dict[tuple[str, str], TargetSnapshot] = {}
    defaults: dict[str, str] = {}
    repo_roots: dict[str, Path | None] = {}
    foreign_configs: dict[str, Config | None] = {}
    for c in eligible:
        assert c.repo is not None
        repo_cfg: Config | None = cfg
        if c.repo != cfg.container_prefix:
            if c.repo not in foreign_configs:
                root = roots.get(c.repo)
                try:
                    foreign_configs[c.repo] = (
                        load_repo_config(root) if root and root.is_dir() else None
                    )
                except (OSError, ValueError, ConfigError):
                    foreign_configs[c.repo] = None
            repo_cfg = foreign_configs[c.repo]
        defaults[c.repo] = repo_cfg.default_branch if repo_cfg is not None else cfg.default_branch
        repo_roots[c.repo] = repo_cfg.repo_root if repo_cfg is not None else None
        branch = c.base_branch or defaults[c.repo]
        key = (c.repo, branch)
        if key in snapshots:
            continue
        if repo_cfg is None:
            snapshots[key] = TargetSnapshot(branch, None, "unavailable", "", "unavailable")
        else:
            snapshots[key] = resolve_target(repo_cfg.repo_root, branch, repo_cfg.upstream_remote)
    return snapshots, defaults, repo_roots


def _parent_of(c: ContainerInfo) -> str | None:
    """The full name of the orchestrator ``c`` syncs with; None when ``c`` is not a child.

    A fork is an independent line of work, so its fork source is never its
    sync target: it compares with its PR head or host branch like any other.
    """
    return c.child.orchestrator if c.child is not None else None


def _repo_short(c: ContainerInfo, full: str) -> str:
    """``full`` without ``c``'s repo prefix, as the dashboard names it."""
    prefix = f"{c.repo}-"
    return full[len(prefix) :] if c.repo and full.startswith(prefix) else full


def _sync_inputs(
    c: ContainerInfo,
    running: set[str],
    parent_heads: Mapping[str, ParentHead],
    last_imports: Mapping[str, str],
    *,
    heads_known: bool = True,
) -> SyncInputs:
    """What ``c``'s sync target is chosen from.

    A parent's head counts only while the parent is running now and the
    previous pass saw it: a stopped parent's last head would hide that it
    can no longer receive anything.
    """
    parent = _parent_of(c)
    if parent is None:
        return SyncInputs(pr_number=c.pr_number)
    from jailbee.forking import fork_pin_ref_of

    return SyncInputs(
        pr_number=c.pr_number,
        parent=_repo_short(c, parent),
        parent_head=parent_heads.get(parent) if parent in running else None,
        last_import=last_imports.get(c.name),
        fork_pin_ref=fork_pin_ref_of(_repo_short(c, c.name)) if c.fork_of else None,
        heads_known=heads_known,
    )


def _sync_targets(
    containers: Sequence[ContainerInfo],
    host_by_name: dict[str, TargetSnapshot],
    roots: dict[str, Path | None],
    *,
    running: set[str] | None = None,
    parent_heads: Mapping[str, ParentHead] | None = None,
    last_imports: Mapping[str, str] | None = None,
) -> dict[str, SyncTarget]:
    """Each probed container's sync target, one ref read per (repo, inputs, host branch).

    ``running`` names every running instance (any repo), ``parent_heads`` the
    HEADs the previous gather pass saw, ``last_imports`` each child's
    orchestration last-import label.
    """
    cache: dict[tuple[str, SyncInputs, TargetSnapshot], SyncTarget] = {}
    out: dict[str, SyncTarget] = {}
    for c in containers:
        host = host_by_name.get(c.name)
        if host is None or c.repo is None:
            continue
        inputs = _sync_inputs(
            c,
            running or set(),
            parent_heads or {},
            last_imports or {},
            heads_known=parent_heads is not None,
        )
        key = (c.repo, inputs, host)
        if key not in cache:
            cache[key] = resolve_sync_target(roots.get(c.repo), inputs, host)
        out[c.name] = cache[key]
    return out


def _root_pool(raw: dict[str, Any]) -> str | None:
    """The `pool` of the root disk device, expanded devices first, or None."""
    for key in ("expanded_devices", "devices"):
        for device in (raw.get(key) or {}).values():
            if not isinstance(device, dict):
                continue
            pool = device.get("pool")
            if device.get("type") == "disk" and device.get("path") == "/":
                return pool if isinstance(pool, str) and pool else None
    return None


def _pr_push_candidate(
    labels: Mapping[str, str], branch: str | None
) -> tuple[str, int | None] | None:
    from jailbee.pr_flow import PR_INHERITANCE_PENDING, PR_LABEL_PREFIX, STACKED_LABEL_PREFIX

    if labels.get(PR_INHERITANCE_PENDING):
        return None
    own, stacked = PR_LABEL_PREFIX, STACKED_LABEL_PREFIX
    try:
        own_number = int(labels[own]) if labels.get(own) else None
        stacked_number = int(labels[stacked]) if labels.get(stacked) else None
    except (ValueError, TypeError):
        return None
    if stacked_number is not None or labels.get(f"{stacked}_branch"):
        prefix, number = stacked, stacked_number
    else:
        prefix, number = own, own_number
    head = labels.get(f"{prefix}_branch")
    if number is not None:
        if prefix == own and not (labels.get(f"{own}_author") or labels.get(f"{own}_adopted")):
            return None  # The command will ask whether to adopt or stack.
        return (head, number) if number > 0 and head else None
    if prefix == stacked or head or labels.get(f"{own}_author") or labels.get(f"{own}_adopted"):
        return None  # Incomplete binding; the ordinary unbound path is not known.
    return (branch, None) if branch else None


def list_containers(
    cfg: Config,
    incus: Incus,
    *,
    all_repos: bool = False,
    with_git_status: bool = False,
    with_background: bool = False,
    fast: bool = False,
    timeout: int | None = None,
    scope: RemoteRepoScope | None = None,
    instances: list[dict[str, Any]] | None = None,
    parent_heads: Mapping[str, ParentHead] | None = None,
) -> list[ContainerInfo]:
    """Return container infos for jailbee-managed containers.

    By default, filters to containers carrying this repo's <repo>-base
    profile. With ``all_repos=True``, returns containers carrying any
    profile that ends in ``-base`` (heuristic for "jailbee-managed by some
    repo"); the inferred repo prefix is exposed on ``ContainerInfo.repo``.

    ``fast`` and ``timeout`` are forwarded to ``Incus.list_containers``.
    ``fast=True`` leaves ``ip`` and ``memory_usage`` as None because the
    per-instance state is not fetched; callers that only need names (shell
    completion) use it.

    ``instances`` is an ``Incus.list_containers()`` result fetched by the
    caller; when given, Incus is not listed again (``fast`` and ``timeout``
    are then unused). A caller that reads several repos from one snapshot
    — the dashboards, every refresh tick — passes it so the daemon builds
    the full instance state once instead of once per repo.

    ``parent_heads`` is each container's HEAD as the previous gather pass saw
    it, keyed by full name; a child or fork syncs with its parent's entry
    (`host_target.SyncInputs`). Without one, it falls back to its host branch.
    """
    from jailbee import egress_scope
    from jailbee.accounts import groups
    from jailbee.boot_state import start_identity
    from jailbee.mounts import (
        attached_kinds,
        mount_modes,
        mount_until,
        permanent_mounts,
        unreadable_deadlines,
    )
    from jailbee.network_generation import generation_of
    from jailbee.work_mode import work_mode_state

    own_names = profile_names(cfg)
    own_net_to_mode = {v: k for k, v in own_names.net_by_mode.items()}

    out: list[ContainerInfo] = []
    if instances is None:
        instances = incus.list_containers(fast=fast, timeout=timeout)
    for raw in instances:
        # A container mid-destroy can be reported with "profiles": null, so the
        # `.get(..., [])` default is bypassed (key present, value None) — same
        # trap the state/network chain below guards against with `or {}`.
        profiles = raw.get("profiles") or []

        # Identify the *-base profile (if any) and derive repo prefix from it.
        repo: str | None = None
        for p in profiles:
            if p.endswith("-base") and p != "default":
                repo = p[: -len("-base")]
                break
        if repo is None:
            # Not jailbee-managed. Also why profile cleanup must come after
            # container deletion: without its `-base` profile a container is
            # skipped here and only `incus list` still sees it.
            continue

        if not all_repos and repo != cfg.container_prefix:
            continue
        if scope is not None and not scope.allows(repo):
            continue

        # Determine network mode from profile names. For own-repo we have a
        # known mapping; for foreign repos, strip "<repo>-net-" prefix.
        network: str | None = None
        if generation_of(cfg, raw) == "work":
            # Work-generation instances carry `<repo>-net-work-<mode>` as a
            # marker, not a mode profile. For the own repo the answer is
            # cross-checked against the NIC's ACL, as current_network_mode
            # does; a foreign repo's ACL name is unknown, so trust its marker.
            if repo == cfg.container_prefix:
                network = work_mode_state(cfg, raw)[0]
            else:
                network = next(
                    p.rsplit("-", 1)[-1]
                    for p in profiles
                    if p.endswith(("-net-work-strict", "-net-work-loose"))
                )
        else:
            for p in profiles:
                if p in own_net_to_mode:
                    network = own_net_to_mode[p]
                    break
                prefix = f"{repo}-net-"
                if p.startswith(prefix):
                    mode = p[len(prefix) :]
                    if mode in ("strict", "loose"):
                        network = mode
                    break

        # Extract IP for running containers. Stopped containers have
        # state.network = null (not {}), so the explicit `or {}` chain
        # is required at every level — `.get(key, {})` returns None when
        # the key exists with a None value.
        ip: str | None = None
        state_data = raw.get("state") or {}
        net_state = state_data.get("network") or {}
        eth0 = net_state.get("eth0") or {}
        for addr in eth0.get("addresses", []):
            if addr.get("family") == "inet":
                ip = addr.get("address")
                break

        config = raw.get("config") or {}
        effective_config = raw.get("expanded_config", config) or {}
        memory_limit = effective_config.get(LIMIT_KEY)
        memory_override = LIMIT_KEY in config

        mem_usage_raw = (state_data.get("memory") or {}).get("usage")
        memory_usage = mem_usage_raw if isinstance(mem_usage_raw, int) else None

        pid_raw = state_data.get("pid")
        init_pid = pid_raw if isinstance(pid_raw, int) and pid_raw > 0 else None

        # Incus reports `memory.current`, which counts memory the kernel frees
        # under pressure; what is left is what drives a container towards OOM.
        if memory_usage is not None and init_pid is not None:
            cache = read_container_cache(init_pid, raw["name"])
            if cache is not None:
                memory_usage = max(0, memory_usage - cache)

        cpu_usage_raw = (state_data.get("cpu") or {}).get("usage")
        cpu_usage_ns = cpu_usage_raw if isinstance(cpu_usage_raw, int) else None

        cpu_limit = config.get("limits.cpu")

        mode_value = config.get("user.jailbee.mode") or "clone"

        base_branch_raw = config.get("user.jailbee.base_branch")
        base_branch = (
            base_branch_raw if isinstance(base_branch_raw, str) and base_branch_raw else None
        )

        alias_raw = config.get("user.jailbee.alias")
        alias = alias_raw if isinstance(alias_raw, str) and alias_raw else None
        fork_of_raw = config.get("user.jailbee.fork_of")
        fork_of = fork_of_raw if isinstance(fork_of_raw, str) and fork_of_raw else None

        grant_view = view.parse_grant_view(config.get(orch_labels.GRANT))
        child_view = view.parse_child_view(
            config.get(orch_labels.SPAWNED_BY),
            config.get(orch_labels.STATE),
            config.get(orch_labels.RIGHTS),
            config.get(orch_labels.RUNNER),
        )

        from jailbee.dashboard.agent_choice import runner_label
        from jailbee.orchestration.runner import parse_runner_label

        own_runner = parse_runner_label(config.get(orch_labels.RUNNER))

        repo_dir_raw = config.get("user.jailbee.repo_dir")
        repo_dir = repo_dir_raw if isinstance(repo_dir_raw, str) and repo_dir_raw else None
        branch_raw = config.get("user.jailbee.branch")
        branch = branch_raw if isinstance(branch_raw, str) and branch_raw else None

        pr_raw = config.get("user.jailbee.pr")
        pr_number: int | None = None
        if isinstance(pr_raw, str) and pr_raw:
            try:
                pr_number = int(pr_raw)
            except ValueError:
                # Corrupt label — treat as "no PR" rather than raising, like
                # cli._pr_head_for does.
                pr_number = None
        pr_author = config.get("user.jailbee.pr_author") == "1"

        credential_group_raw = config.get(groups.GROUP_LABEL) or config.get(
            groups.LEGACY_GROUP_LABEL
        )

        loose_until_raw = config.get("user.jailbee.loose_until")
        loose_until: datetime | None = None
        if isinstance(loose_until_raw, str) and loose_until_raw:
            try:
                loose_until = datetime.fromisoformat(loose_until_raw)
            except ValueError:
                # Treat unparseable timestamps as absent; loose_revert will
                # clean the corrupt label on its next pass.
                loose_until = None
            if loose_until is not None and loose_until.utcoffset() is None:
                loose_until = None  # naive: cannot be compared with now

        devices, expanded = raw.get("devices"), raw.get("expanded_devices")
        attached = attached_kinds(devices or {})
        deadlines = mount_until(config)
        extras_raw = config.get(egress_scope.EGRESS_EXTRA_KEY)
        egress_extra, egress_problem = egress_scope.parse_extras(extras_raw)

        out.append(
            ContainerInfo(
                name=raw["name"],
                state=raw.get("status", "Unknown"),
                network=network,
                ip=ip,
                memory_limit=memory_limit,
                memory_override=memory_override,
                repo=repo,
                mode=mode_value,
                loose_until=loose_until,
                loose_until_unreadable=bool(loose_until_raw) and loose_until is None,
                base_branch=base_branch,
                repo_dir=repo_dir,
                branch=branch,
                pr_number=pr_number,
                pr_author=pr_author,
                pr_push_candidate=_pr_push_candidate(config, branch),
                credential_group=credential_group_raw or None,
                autostart_profile=config.get("user.jailbee.autostart_profile") or None,
                created_at=_parse_incus_timestamp(raw.get("created_at")),
                start_identity=start_identity(raw.get("last_used_at")),
                base_image=config.get("image.description")
                or config.get("volatile.base_image")
                or None,
                uuid=config.get("volatile.uuid") or None,
                memory_usage=memory_usage,
                init_pid=init_pid,
                cpu_usage_ns=cpu_usage_ns,
                cpu_limit=cpu_limit,
                optional_mounts=attached,
                mount_until=deadlines,
                mount_until_unreadable=unreadable_deadlines(config),
                mounts_known=isinstance(devices, dict),
                mount_modes=mount_modes(devices or {}),
                permanent_mounts=permanent_mounts(expanded) if isinstance(expanded, dict) else None,
                egress_extra=tuple(egress_extra),
                egress_known=egress_problem is None,
                alias=alias,
                fork_of=fork_of,
                root_pool=_root_pool(raw),
                grant=grant_view,
                child=child_view,
                agent_runner=runner_label(own_runner) if own_runner is not None else None,
                agent_source="container" if own_runner is not None else None,
            )
        )

    # The outbox store is a cheap host-side db read, so every gather counts it,
    # not just the git tier: a stopped container has no probe to carry the
    # count, and a stale one hides a freshly staged proposal.
    issue_counts = issue_outbox_counts()
    pr_counts = pr_outbox_counts()
    for c in out:
        c.outbox_issue = _issue_count(issue_counts, c.uuid)
        c.outbox_pr = _issue_count(pr_counts, c.uuid)
    from jailbee.db import state_dir
    from jailbee.orchestration.store import StoreError, unread_counts_by_uuid

    # As cheap as the outbox counts: one read-only aggregate, no payloads.
    try:
        unread_counts: dict[str, int] | None = unread_counts_by_uuid(state_dir() / "orchestration")
    except (StoreError, ValueError, OSError):
        unread_counts = None
    for c in out:
        c.inbox_unread = _issue_count(unread_counts, c.uuid)

    if with_git_status:
        targets: list[tuple[str, str, str | None]] = []
        for c in out:
            if c.state != "Running":
                continue
            if c.mode == "mount":
                continue
            if not c.repo_dir:
                continue
            targets.append((c.name, c.repo_dir, c.base_branch))

        # `get_head_sha` is a real `git rev-parse` on the host, so it stays
        # inside the `if targets` guard: with nothing to probe there is
        # nothing to compare against and the subprocess would be wasted
        # (`probe_many_parallel` early-returns on an empty target list, but
        # its arguments are evaluated first).
        statuses: dict[str, GitStatus] = {}
        if targets:
            snapshots, defaults, roots = _snapshot_targets_with_defaults(
                cfg, out, all_repos=all_repos, scope=scope
            )
            target_names = {name for name, _, _ in targets}
            target_by_name = {
                c.name: snapshots[(c.repo, c.base_branch or defaults[c.repo])]
                for c in out
                if c.name in target_names and c.repo
            }
            host_head = (
                get_head_sha(cfg.repo_root)
                if any(c.repo == cfg.container_prefix for c in out if c.name in target_names)
                else None
            )
            statuses = probe_many_parallel(
                incus,
                targets,
                cfg.default_branch,
                uid=cfg.container_user.uid,
                host_head=host_head,
                target_by_name=target_by_name,
                sync_by_name=_sync_targets(
                    out,
                    target_by_name,
                    roots,
                    running={raw["name"] for raw in instances if raw.get("status") == "Running"},
                    parent_heads=parent_heads,
                    last_imports={
                        raw["name"]: raw["config"][orch_labels.LAST_IMPORT]
                        for raw in instances
                        if (raw.get("config") or {}).get(orch_labels.LAST_IMPORT)
                    },
                ),
                host_head_by_name={
                    name: host_head
                    if any(c.name == name and c.repo == cfg.container_prefix for c in out)
                    else None
                    for name in target_names
                },
            )
        uuids = {
            raw.get("name"): (raw.get("config") or {}).get("volatile.uuid") for raw in instances
        }
        for c in out:
            status = statuses.get(c.name)
            uuid = uuids.get(c.name)
            c.uuid = uuid if isinstance(uuid, str) and uuid else None
            unread = c.inbox_unread
            if status is None and unread:
                status = GitStatus("?", "?", "?", "?")
            if status is not None:
                status = replace(status, unread_inbox=unread)
                status = replace(status, pending_issue_actions=_issue_count(issue_counts, uuid))
                status = replace(status, pending_pr_actions=_issue_count(pr_counts, uuid))
            if status is not None:
                # The host check needs this repo's object store; another repo's
                # container keeps the branches unmeasured rather than unfiltered.
                status = (
                    _unimported_branches(cfg, _resolve_local_on_host(cfg, status))
                    if c.repo == cfg.container_prefix
                    else replace(status, other_branches=None)
                )
            c.git_status = status

    if with_background:
        from sqlmodel import Session

        from jailbee import background
        from jailbee.db import get_engine

        with Session(get_engine()) as session:
            ops = background.list_jobs(session, cfg.container_prefix)
        seen = {c.name for c in out}
        for c in out:
            row = ops.get(c.name)
            if row is not None:
                c.job_live = not background.clearable(row.phase, row.pid, live=row.observed_live)
                c.job_phase = row.phase
                c.job_pid = row.pid
                c.job_kind = row.op_kind
                c.job_started_at = row.started_at
                c.job_error = row.error_msg
        for name, row in ops.items():
            if name in seen:
                continue
            out.append(
                ContainerInfo(
                    name=name,
                    state="—",
                    network=None,
                    ip=None,
                    memory_limit=None,
                    repo=cfg.container_prefix,
                    job_live=not background.clearable(row.phase, row.pid, live=row.observed_live),
                    job_phase=row.phase,
                    job_pid=row.pid,
                    job_kind=row.op_kind,
                    job_started_at=row.started_at,
                    job_error=row.error_msg,
                    child=view.parse_child_view(row.spawned_by, None, None),
                    created_at=row.started_at if row.spawned_by is not None else None,
                )
            )

    from jailbee import autostart_outcomes
    from jailbee.autostart_profiles import profile_names as autostart_profile_names
    from jailbee.autostart_profiles import profiled_config
    from jailbee.autostart_rerun import failed_targets

    for c in out:
        if c.repo == cfg.container_prefix:
            profile = (
                c.autostart_profile
                if c.autostart_profile in autostart_profile_names(cfg.autostart)
                else cfg.autostart.default_profile
            )
            c.autostart_failed = len(failed_targets(profiled_config(cfg, profile), c.name))
        else:
            # Foreign/orphan rows have no loaded config to filter against.
            c.autostart_failed = autostart_outcomes.failed_count(c.name)

    view.annotate(out, view.queued_counts())

    # Newest first. Containers with no known creation time (mid-creation
    # background rows, legacy containers) sort ahead of dated ones.
    out.sort(key=lambda c: c.created_at or _NEWEST_FIRST, reverse=True)
    return out


def issue_outbox_counts() -> dict[str, int] | None:
    """Pending issue proposals per container uuid from the host store, or None when
    the store cannot be read (the count is then unknown, never zero)."""
    from jailbee.db import state_dir
    from jailbee.orchestration.store import StoreError
    from jailbee.outbox.store_db import read_pending_counts

    try:
        return read_pending_counts(state_dir() / "orchestration", "issue")
    except (StoreError, ValueError, OSError):
        return None


def _issue_count(counts: dict[str, int] | None, uuid: object) -> int | None:
    if counts is None or not isinstance(uuid, str) or not uuid:
        return None
    return counts.get(uuid, 0)


def stamp_issue_outbox(ci: ContainerInfo) -> None:
    """Set the issue count of ``ci.git_status`` from the host outbox store.

    For callers that probe one container themselves (the destroy guard). The
    count is also kept on ``ci.outbox_issue``, so a container never probed
    (stopped, mount mode) keeps ``git_status`` None but is still counted.
    """
    count = _issue_count(issue_outbox_counts(), ci.uuid)
    ci.outbox_issue = count
    if ci.git_status is not None:
        ci.git_status = replace(ci.git_status, pending_issue_actions=count)


def pr_outbox_counts() -> dict[str, int] | None:
    """Pending PR proposals per container uuid from the host store (journal-aware),
    or None when the store cannot be read (the count is then unknown, never zero)."""
    from jailbee.db import state_dir
    from jailbee.orchestration.store import StoreError
    from jailbee.outbox.store_db import read_pending_counts

    try:
        return read_pending_counts(state_dir() / "orchestration", "pr")
    except (StoreError, ValueError, OSError):
        return None


def stamp_pr_outbox(ci: ContainerInfo) -> None:
    """Replace the probed PR proposal count of ``ci.git_status`` with the store's."""
    count = _issue_count(pr_outbox_counts(), ci.uuid)
    ci.outbox_pr = count
    if ci.git_status is not None:
        ci.git_status = replace(ci.git_status, pending_pr_actions=count)


def annotate_activity(containers: Sequence[ContainerInfo], sampler: ActivitySampler) -> None:
    """Fill ``cpu_percent`` and ``activity`` from one sampler reading.

    The counterpart to ``jailbee.dashboard.model.carry_forward_git_status``: a derived
    value the gather cannot produce on its own, written in place after it.
    Rows the sampler did not answer for are cleared rather than left holding
    the previous tick's numbers.

    The first call on a fresh sampler leaves everything None — it primes it —
    so a caller that renders immediately calls this twice,
    ``procstat.PRIME_INTERVAL_SECONDS`` apart.
    """
    results = sampler.sample([SampleInput(c.name, c.init_pid, c.cpu_usage_ns) for c in containers])
    for c in containers:
        result = results.get(c.name)
        c.cpu_percent = result.cpu_percent if result else None
        c.activity = result.processes if result else ()
        c.top_cpu = result.top_cpu if result else ()
        c.top_mem = result.top_mem if result else ()


def annotate_agent_status(
    containers: Sequence[ContainerInfo],
    sessions: Mapping[str, Sequence[AgentSession]],
    sampler: ActivitySampler,
    *,
    activity: ActivityLookup | None = None,
) -> None:
    """Fill ``agent_status`` from the sampler's latest reading.

    ``sessions`` maps a container name to what that container's own session
    homes recorded (``agent_homes``), and each container is matched against
    its own entry only.

    Needs no second reading, unlike ``annotate_activity``: a state is a fact,
    not a rate. Rows it did not answer for are cleared. With no sessions at
    all it reads nothing. `activity`, when given, is asked what each agent's
    most urgent live session is doing.
    """
    if not any(sessions.values()):
        for c in containers:
            c.agent_status = ()
        return
    processes = {
        c.name: {pid: sample.starttime for pid, sample in sampler.processes(c.name).items()}
        for c in containers
    }
    results = agent_status.match_sessions(
        sessions, processes, sampler.nspid, activity, settle=_follower_settler(sampler)
    )
    for c in containers:
        c.agent_status = results.get(c.name, ())


def _follower_settler(sampler: ActivitySampler) -> StateSettler:
    """Show a ``shell`` session as idle when only inbox waiters run as its tasks.

    Claude reports ``shell`` while any background task runs, and the JailBee
    plugin's inbox follower is one in every session. A task is a shell child
    of the agent process, with everything under it. The processes come from
    the sampler's reading already taken; argv is read from /proc only for the
    processes under a ``shell`` session. Only Claude's tool-command wrappers
    are tasks: its status line and hook commands are shell children too, and
    one sampled mid-run must not hold an idle session at ``shell``. A process
    that vanished in between is no longer running anything, so it is skipped.
    """
    from jailbee import inbox_waiters, procstat

    home = Path(f"/home/{CONTAINER_USERNAME}")

    def settle(container: str, host_pid: int, state: str) -> str:
        if state != "shell":
            return state
        procs = sampler.processes(container)
        # Claude runs every background task in a shell wrapper; other direct
        # children (stdio MCP servers, language servers) are not tasks.
        argvs: list[tuple[str, ...]] = []
        for root, sample in procs.items():
            if sample.ppid != host_pid or sample.comm not in procstat.SHELL_COMMS:
                continue
            wrapper = sampler.cmdline(root)
            if wrapper is None or not inbox_waiters.task_wrapper(wrapper, home):
                continue
            argvs.append(wrapper)
            for pid in procstat.descendants(procs, root):
                argv = sampler.cmdline(pid)
                if argv is not None:
                    argvs.append(argv)
        try:
            return inbox_waiters.settle_state(state, argvs, home=home)
        except ValueError:  # shlex on argv the container wrote: never fail the tick
            return state

    return settle


def agent_homes(cfg: Config, containers: Iterable[str]) -> tuple[tuple[str, str, Path], ...]:
    """``(container, agent, session home)`` for each container and pooled agent.

    Per container: each records its sessions in its own private overlay
    (``AccountAdapter.session_home``), never in the repo's shared config
    home, so no container can see or supply another's.
    """
    from jailbee.accounts.adapters import base

    adapters = base.pooled_adapters(cfg)
    return tuple(
        (name, adapter.name, adapter.session_home(cfg, name))
        for name in containers
        for adapter in adapters
    )


def agent_config_homes(cfg: Config, containers: Iterable[str]) -> tuple[tuple[str, str, Path], ...]:
    """``(container, agent, shared config home)`` for each container and pooled agent.

    Where the agent keeps what is *shared* across the repo's containers — for
    Claude the transcripts under ``projects/``. Unlike ``agent_homes`` it names
    no container's private state, so what is read from it must be found by an
    identifier the container's own session file gave.
    """
    from jailbee.accounts.adapters import base

    adapters = base.pooled_adapters(cfg)
    return tuple(
        (name, adapter.name, adapter.config_home(cfg))
        for name in containers
        for adapter in adapters
    )


def sample_ls_columns(
    cfg: Config,
    containers: Sequence[ContainerInfo],
    requested: Iterable[str],
    *,
    sampler: ActivitySampler | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Take the /proc readings the requested `jailbee ls` columns need.

    `cpu` and `doing` are rates, so they cost two readings and a
    `PRIME_INTERVAL_SECONDS` sleep. `agent` and `agent_compact` are a state and cost one reading.
    A listing that asked for none of them reads nothing.

    Only this repo's rows get an AGENT value: it resolves session homes for its
    own containers only. Resolving every other repo's under `--all` would mean
    loading their configs.
    """
    from jailbee import procstat

    names = {name.strip() for name in requested}
    rates = bool(names & {"cpu", "doing"})
    agent = bool(names & {"agent", "agent_compact", "context"})
    if not (rates or agent):
        return
    if sampler is None:
        sampler = procstat.ActivitySampler()
    annotate_activity(containers, sampler)
    if rates:
        # Looked up on the module at call time so tests can zero it.
        sleep(procstat.PRIME_INTERVAL_SECONDS)
        annotate_activity(containers, sampler)
    if agent:
        own = [c for c in containers if c.repo == cfg.container_prefix]
        own_names = [c.name for c in own]
        homes = agent_homes(cfg, own_names)
        activity = None
        if "context" in names:
            from jailbee.agent_activity import ActivityReader

            activity = ActivityReader().lookup_for(
                {(name, agent): home for name, agent, home in agent_config_homes(cfg, own_names)},
                sampler.processes,
                cmdline=sampler.cmdline,
            )
        annotate_agent_status(own, agent_status.read_sessions(homes), sampler, activity=activity)


def container_repo_dir(cfg: Config, incus: Incus, name: str) -> str:
    """In-container path where the repo is cloned.

    Reads the per-container ``user.jailbee.repo_dir`` label persisted at
    create time. Pre-feature containers without the label fall back to
    the legacy ``/home/<user>/<repo_root.name>`` path — that is where
    their clone actually lives.
    """
    persisted = incus.config_get(name, "user.jailbee.repo_dir")
    if isinstance(persisted, str) and persisted:
        return persisted
    return f"/home/{CONTAINER_USERNAME}/{cfg.repo_root.name}"


_VALID_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")


def merge_default_target(sources: Sequence[ContainerInfo]) -> str | None:
    """The target a merge of ``sources`` most likely means: their common fork source.

    Used only to place a picker's cursor — a merge target is never inferred.
    """
    forks = {c.fork_of for c in sources}
    if len(forks) != 1:
        return None
    return next(iter(forks))


def short_name(cfg: Config, name: str) -> str:
    """User-facing form: strip the ``<container_prefix>-`` prefix if present.

    Returns the input unchanged when the name does not start with this
    repo's prefix (foreign-repo or manually imported containers).
    """
    prefix = f"{cfg.container_prefix}-"
    if name.startswith(prefix):
        return name[len(prefix) :]
    return name


def find_by_alias(cfg: Config, instances: list[dict[str, Any]], alias: str) -> str | None:
    """Full name of this repo's container whose alias is ``alias``, else None.

    Case-insensitive: an alias keeps its case for display only.

    Only containers carrying ``<container_prefix>-base`` count: an alias is a
    per-repo name, and a foreign repo's alias must never resolve here.
    """
    own_base = f"{cfg.container_prefix}-base"
    for raw in instances:
        if own_base not in (raw.get("profiles") or []):
            continue
        stored = (raw.get("config") or {}).get("user.jailbee.alias")
        if stored is not None and stored.casefold() == alias.casefold():
            return str(raw["name"])
    return None


def resolve_container_name(cfg: Config, incus: Incus, name: str) -> str:
    """Resolve a user-supplied container name to its full Incus name.

    1. If a container exists with the exact ``name``, return it.
    2. Else try ``f"{cfg.container_prefix}-{name}"``; return if it exists.
    3. Else the container of this repo whose alias is ``name``.
    4. Else raise ValueError listing both attempts.
    """
    from jailbee.remote_ssh.repo_scope import scope_for_session

    scope = scope_for_session()
    if scope.excluded:
        prefixed_candidate = f"{cfg.container_prefix}-{name}"
        candidates = {name, prefixed_candidate}
        for raw in incus.list_containers(fast=True):
            container_name = raw.get("name")
            if container_name not in candidates:
                continue
            profiles = raw.get("profiles") or []
            repo = next(
                (profile[: -len("-base")] for profile in profiles if profile.endswith("-base")),
                None,
            )
            if not scope.allows(repo):
                raise ValueError(f"no such container: '{name}' (also tried '{prefixed_candidate}')")

    if incus.exists(name):
        return name
    prefixed = f"{cfg.container_prefix}-{name}"
    if prefixed != name and incus.exists(prefixed):
        return prefixed
    if not scope.excluded or scope.allows(cfg.container_prefix):
        aliased = find_by_alias(cfg, incus.list_containers(fast=True), name)
        if aliased is not None:
            return aliased
    raise ValueError(f"no such container: '{name}' (also tried '{prefixed}')")


def lookup_background_job(cfg: Config, name: str) -> BackgroundJob | None:
    """Return the in-flight background job row matching a user-typed name.

    Tries the name as-is and with the ``<container_prefix>-`` prefix, so
    ``jailbee tmux feat-foo`` resolves a still-being-created container before
    it exists in Incus. Returns None when no op matches.
    """
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    prefixed = f"{cfg.container_prefix}-{name}"
    candidates = (name,) if prefixed == name else (name, prefixed)
    with Session(get_engine()) as session:
        ops = background.list_jobs(session, cfg.container_prefix)
    for cand in candidates:
        row = ops.get(cand)
        if row is not None:
            return row
    return None


def background_job_still_running(cfg: Config, original: BackgroundJob) -> bool:
    """Whether the job that owns the open log is still running."""
    from sqlalchemy.exc import SQLAlchemyError

    from jailbee import background

    def worker_alive(row: BackgroundJob) -> bool:
        return background.worker_alive(row.pid, pid_start=row.pid_start)

    try:
        current = lookup_background_job(cfg, original.container_name)
    except (OSError, SQLAlchemyError):
        # A tracking failure is not evidence that the worker stopped.
        return original.observed_live is not False and worker_alive(original)

    if (
        current is None
        or current.started_at != original.started_at
        or current.log_path != original.log_path
    ):
        return False
    if (
        current.op_kind == background.JOB_AUTOSTART
        and current.phase == background.PHASE_FAILED
        and current.error_msg is None
    ):
        # Detached stages use their configured names as phases. A recorded
        # failure carries an error; a stage named "failed" does not.
        return worker_alive(current)
    return not background.clearable(current.phase, current.pid, live=current.observed_live)


POLL_INTERVAL_SEC = 0.5


def wait_for_background_ready(
    cfg: Config,
    name: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    on_phase: Callable[[str], None] | None = None,
) -> None:
    """Block until the background op for ``name`` finishes, or fail fast.

    ``name`` is the full Incus container name. Polls the ``background_op``
    table:

    * row gone          -> ready; return (returns instantly when already done)
    * attachable        -> ready; return (a create or boot that reached the
      autostart phase, or any detached autostart supervisor: the container is
      already started, so shell/tmux can attach while its steps still run —
      see :func:`background.attachable`)
    * phase == failed   -> raise ValueError carrying the recorded error
    * worker pid dead   -> raise ValueError (stale op, worker crashed)

    The last two do not apply to an `autostart`-kind row: a failed or killed
    supervisor still leaves a container that is up and attachable.

    On each phase change, ``on_phase(phase)`` is invoked so the caller can
    update a spinner. ``sleep`` is injectable for deterministic testing.
    """
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import BackgroundJob

    engine = get_engine()
    last_phase: str | None = None
    short = short_name(cfg, name)
    while True:
        with Session(engine) as session:
            row = session.get(BackgroundJob, name)
        if row is None:
            return
        if row.op_kind == background.JOB_DESTROY and background.worker_alive(
            row.pid, pid_start=row.pid_start
        ):
            raise ValueError(f"'{short}' is being destroyed")
        if row.op_kind == background.JOB_STOP:
            if background.worker_alive(row.pid, pid_start=row.pid_start):
                raise ValueError(f"'{short}' is being stopped")
            return  # a stop that died mid-way gates nothing; the row is bookkeeping
        # A detached autostart supervisor never gates an attach — not when it
        # failed a stage, and not when its worker was killed. The container is
        # up, running and usable by construction: the supervisor only exists
        # because the blocking stages finished and handed the session over.
        # Refusing a shell over a failed deferred stage would be the exact
        # behaviour this job kind was added to prevent; `jailbee ls` reports
        # the failed row, and `jailbee job log` has the detail.
        supervising = row.op_kind == background.JOB_AUTOSTART
        if row.phase in background.TERMINAL_PHASES and not supervising:
            # An unknown kind (a row written by a newer jailbee) falls back to
            # "creation", the kind that predates the column. `autostart` is
            # listed for completeness — the guard above returns before a failed
            # supervisor can reach this — so a future non-attach caller of this
            # function gets the right noun rather than "creation".
            verb = {
                background.JOB_DESTROY: "destroy",
                background.JOB_BOOT: "boot",
                background.JOB_AUTOSTART: "autostart",
            }.get(row.op_kind, "creation")
            raise ValueError(
                f"background {verb} of '{short}' failed: {row.error_msg or 'unknown error'}"
            )
        if not background.worker_alive(row.pid, pid_start=row.pid_start) and not supervising:
            raise ValueError(f"background worker for '{short}' is gone (last phase: {row.phase})")
        if on_phase is not None and row.phase != last_phase:
            on_phase(row.phase)
            last_phase = row.phase
        if background.attachable(row.op_kind, row.phase):
            return
        sleep(POLL_INTERVAL_SEC)


def derive_container_name(cfg: Config, branch: str) -> str:
    """Derive a valid Incus container name from a branch name.

    Lowercases, replaces any character outside ``[a-z0-9-]`` with ``-``
    (so common refname punctuation like ``/`` and ``#`` survives), strips
    leading dots from each segment, collapses runs of ``-``, trims leading
    and trailing ``-``, and prefixes with ``<container_prefix>-``. Raises
    only when the result is structurally unusable (empty, all dashes).
    """
    sanitized = branch.lower()
    sanitized = "-".join(seg.lstrip(".") for seg in sanitized.split("-"))
    sanitized = re.sub(r"[^a-z0-9-]+", "-", sanitized)
    sanitized = re.sub(r"-+", "-", sanitized).strip("-")
    full = f"{cfg.container_prefix}-{sanitized}"
    if not _VALID_NAME_RE.match(full):
        raise ValueError(
            f"Branch '{branch}' yields invalid container name: '{full}'. "
            "Use only [a-z0-9-] and ensure first char is alphanumeric."
        )
    return full


@dataclass
class NewContainerOptions:
    # The git branch created or checked out inside the container's clone
    # (clone mode). In --mount mode this is unused ("") — the positional the
    # user typed is a container name, not a branch, and the container name
    # comes from `name` instead.
    container_branch: str
    name: str | None
    network: str
    memory: str | None
    cpu: int
    from_base: str
    clone: bool
    autostart: bool = True
    mirror_endpoint: tuple[str, int] | None = None
    mirror_ca_path: Path | None = None
    # Computed by the CLI like mirror_endpoint; None writes nothing.
    litellm_payload: dict[str, object] | None = None
    base: str | None = None
    mount: bool = False
    base_branch_label: str | None = None
    # A fork's inherited `user.jailbee.base_explicit` value ("true"/"false").
    base_explicit_label: str | None = None
    # PR number when created via `jailbee new --pr N` (review container).
    # Persisted as the `user.jailbee.pr` label; None for non-PR containers.
    pr: int | None = None
    # The clone's head is code nobody with push access to this repo has
    # vouched for: a PR whose head lives in a fork (`is_cross_repository`).
    # Consulted by the autostart privilege gate — see `EscalationVerdict`.
    #
    # Deliberately not "is a PR": an internal PR's head is a branch in the
    # operator's own origin, byte-identical to what `jailbee new <branch>` would
    # clone and pushed by someone who can already run code in these
    # containers. Gating one spelling and not the other would only teach the
    # operator to click through. MUST be mirrored in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    untrusted_head: bool = False
    # Exact commit to check `container_branch` out at, bypassing all
    # host branch resolution. Set for PR containers, whose head lives in
    # `refs/jailbee/pr/<N>/head` and deliberately not in any branch (see
    # `pr.pr_head_ref`); a same-named host branch must not win over it.
    clone_commit: str | None = None
    # Full name of the container this one is forked from (`jailbee fork`);
    # written to `user.jailbee.fork_of`. The clone itself is pinned by
    # `clone_commit`; this is only the remembered upstream. MUST be mirrored in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    fork_of: str | None = None
    # Resolved ignored outputs. MUST be mirrored in background.py.
    warm_paths: list[str] | None = None
    # MUST be mirrored in `background.op_to_job`/`job_to_opts`.
    inherited_labels: dict[str, str] | None = None
    # Suppress interactive confirmations (`jailbee new --yes`). Consulted for the
    # branch-autostart escalation prompt. MUST be mirrored in both
    # `background.op_to_job` and `background.job_to_opts` — a field added to
    # only one side is silently dropped in background `jailbee new`.
    assume_yes: bool = False
    # The ref whose autostart escalation the operator has already accepted, set
    # by the foreground pre-flight of a background `jailbee new`. Narrower than
    # `assume_yes`: the answer only carries while the resolved ref matches.
    # Mirror in `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    approved_autostart_ref: str | None = None
    # The host-side `git fetch` (if any) already happened in the foreground, so
    # the worker must not repeat it: a second fetch costs another round trip —
    # and another hardware-key touch on an SSH remote — and could resolve a
    # newer commit than the one the operator was shown. Mirror in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    autofetch_done: bool = False
    # Credential group this container joins for its lifetime
    # (`jailbee new --credential-group`). None means it inherits the repo's
    # group. Applied before `incus start` so the agent finds the right
    # credential on its first run. MUST be mirrored in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    credential_group: str | None = None
    # `jailbee new --wait` / `--no-wait`: force every autostart stage into the
    # foreground, or defer everything after the first stage to the detached
    # supervisor, whatever `detach:` says. None leaves the decision to the
    # config. MUST be mirrored in `background.op_to_job`/`job_to_opts` — see
    # `assume_yes`.
    autostart_override: Literal["wait", "no_wait"] | None = None
    autostart_profile: str | None = None
    # MUST be mirrored in background.op_to_job/job_to_opts.
    autostart_services: list[str] | None = None
    # Suppress agent stages during autostart (used by Docker seed containers).
    # MUST be mirrored in background.op_to_job/job_to_opts.
    skip_agents: bool = False
    # Task text for the primary agent's first launch (`jailbee new --prompt`),
    # written into the container after start and before autostart. MUST be
    # mirrored in `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    initial_prompt: str | None = None
    # Incus storage pool the container's root disk is created on
    # (`jailbee new --storage`, else `defaults.storage_pool`). None leaves it to
    # the `default` profile. MUST be mirrored in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    storage_pool: str | None = None
    # Orchestration children (plan D): the orchestrator's full name, written to
    # `SPAWNED_BY`, and the exact rights the child is created with, written to
    # `RIGHTS` and applied before start. MUST be mirrored in
    # `background.op_to_job`/`job_to_opts` — see `assume_yes`.
    spawned_by: str | None = None
    rights: ChildRights | None = None
    # The agent a spawned child runs (orchestration child runner); None keeps
    # the configured launch.
    runner: Runner | None = None
    on_done: Literal["destroy", "keep"] | None = None
    checkpoint: str | None = None


def check_storage_pool(incus: Incus, pool: str | None) -> None:
    """Raise `ValueError` naming the pools that exist when `pool` is not one.

    Checked before anything is created, so a repo config that names a pool
    this host does not have fails with the candidates rather than half-way
    through `incus init`. None means the profile decides and needs no check.
    """
    if not pool:
        return
    names = sorted(str(p.get("name", "")) for p in incus.list_storage_pools())
    if pool not in names:
        raise ValueError(
            f"Incus storage pool '{pool}' does not exist. Pools on this host: "
            f"{', '.join(n for n in names if n) or '(none)'}."
        )


@dataclass(frozen=True)
class CloneRef:
    """Where a clone-mode `jailbee new` starts from, resolved against the host repo.

    Produced by `resolve_clone_ref` and consumed by both `new_container` and the
    foreground pre-flight, so the two can never disagree about which commit the
    container will hold.
    """

    # None in mount / `--no-clone` mode, where no host branch is consulted.
    source_branch: str | None
    create_new_branch: bool
    use_origin_mode: bool
    # The exact commit to check out, when the clone is pinned to one (origin
    # mode, or a caller-supplied `clone_commit` such as a PR head).
    checkout_commit: str | None

    @property
    def autostart_ref(self) -> str | None:
        """The git ref the branch's autostart config is read at.

        A pinned commit when there is one, so the read cannot drift from what
        gets cloned; otherwise the local branch ref.
        """
        if self.source_branch is None:
            return None
        if self.checkout_commit is not None:
            return self.checkout_commit
        return f"refs/heads/{self.source_branch}"

    @property
    def autostart_source_label(self) -> str | None:
        """How `autostart_ref` is named to the user: the full ref for a local
        branch, `<sha12> (<branch>)` for a pinned commit."""
        if self.source_branch is None:
            return None
        if self.checkout_commit is not None:
            return f"{self.checkout_commit[:12]} ({self.source_branch})"
        return f"refs/heads/{self.source_branch}"


def resolve_clone_ref(cfg: Config, opts: NewContainerOptions, *, autofetch: bool) -> CloneRef:
    """Decide what a clone-mode `jailbee new` starts from, fetching if asked to.

    Split out of `new_container` so a background run can resolve — and
    therefore assess and ask about — the very same ref in the foreground,
    before there is a detached worker that cannot be asked anything.

    Raises `ValueError` for the two user-fixable failures: a failed autofetch,
    and a source branch that exists on neither `refs/heads/*` nor
    `refs/remotes/origin/*`.
    """
    # Decide the branch story up front so the user sees it in the first
    # status line, not after `incus init` + start.
    #
    # `opts.base` names the container's *base branch*; forking off it is only
    # implied when `container_branch` does not exist yet. An existing branch is
    # therefore checked first: `jailbee new <existing> <base>` clones the branch as
    # it is and uses `base` purely as the comparison anchor (`base_label`),
    # which is what a review or a hand-off container needs.
    source_branch: str | None = None
    create_new_branch = False
    if opts.clone:
        if opts.clone_commit is not None:
            # The commit *is* the starting point; nothing on the host is
            # consulted, so there is no source branch to speak of.
            source_branch = opts.container_branch
            create_new_branch = False
        elif branch_exists_in_source(cfg.repo_root, cfg.upstream_remote, opts.container_branch):
            source_branch = opts.container_branch
            create_new_branch = False
        elif opts.base is not None:
            source_branch = opts.base
            create_new_branch = True
        else:
            source_branch = cfg.default_branch
            create_new_branch = True

    # Origin-mode triggers in two cases:
    #   1. User prefers origin (`clone_from=origin`) AND we're starting from
    #      cfg.default_branch with no explicit base — the historical case
    #      that clones from the fresh upstream tip rather than the host's
    #      possibly-stale local branch.
    #   2. The chosen source_branch exists only as `refs/remotes/origin/...`
    #      on the host — e.g. the user `git fetch`ed but never checked out
    #      a local copy. A `git clone --shared --branch X` from the bind-
    #      mounted repo would fail because `--branch` only resolves against
    #      `refs/heads/*`. Falling back to origin-mode (clone + checkout -B
    #      <branch> <origin-sha>) is the only way to honour validation that
    #      already accepted the origin-only ref.
    #
    # `opts.clone_commit` is the third, unconditional case: the caller already
    # holds the exact commit (a PR head in `refs/jailbee/pr/<N>/head`), so no host
    # branch — local or remote-tracking, stale or not — may influence the
    # clone, and there is nothing to fetch.
    checkout_commit: str | None = None
    use_origin_mode = False
    if opts.clone and opts.clone_commit is not None:
        checkout_commit = opts.clone_commit
    elif opts.clone:
        assert source_branch is not None
        prefer_origin_default = (
            opts.base is None
            and source_branch == cfg.default_branch
            and cfg.new.clone_from == "origin"
        )
        is_local = branch_exists_locally(cfg.repo_root, source_branch)
        use_origin_mode = prefer_origin_default or not is_local
    if use_origin_mode:
        assert source_branch is not None
        # Bound to a local so the closure below carries the narrowed `str` type
        # rather than the enclosing `str | None`.
        fetch_branch: str = source_branch
        remote = cfg.upstream_remote
        if autofetch:
            info(f"→ Fetching {remote}/{fetch_branch} on host...")
            try:
                # Retry only the host fetch — never container creation.
                with_remote_retry(
                    lambda: fetch_remote_ref(cfg.repo_root, remote, fetch_branch),
                    label=f"fetching {remote}/{fetch_branch}",
                    catch=GitFetchError,
                )
            except GitFetchError as e:
                # A synthetic config has no `.jailbee/config.yaml` — that
                # absence is what makes it synthetic, and `jailbee new` has
                # already said so on stderr a moment earlier. Naming that file
                # as the place to put the escape sends the user to a file they
                # are not supposed to create; `scratch.config` is where a
                # scratch directory's `new:` block actually lives.
                from jailbee.global_config import default_global_config_path

                where = (
                    f"scratch.config.new.autofetch=false in {default_global_config_path()}"
                    if cfg.is_synthetic()
                    else "new.autofetch=false in .jailbee/config.yaml"
                )
                raise ValueError(
                    f"jailbee new: autofetch of '{remote}/{fetch_branch}' failed: "
                    f"{e.stderr.strip() or e}\n"
                    f"Resolve the underlying issue, or set {where} to skip."
                ) from e
        checkout_commit = rev_parse_remote(cfg.repo_root, remote, source_branch)
        if checkout_commit is None:
            # A repo with no such remote can never answer origin mode, and
            # `cfg.upstream_remote` does not promise one exists: it falls back
            # to the literal `origin` whenever `detect_upstream_remote` finds
            # no remotes at all, or several with nothing to pick between them.
            # So the preference for the upstream tip (`new.clone_from:
            # origin`, the default) used to refuse a local-only repo outright
            # — the ordinary shape of a `git init` scratch directory — even
            # with the branch sitting in `refs/heads/`. There is no upstream
            # to be stale against here, so the local branch is not second best;
            # it is the only truth this repo has.
            #
            # Read here rather than beside `prefer_origin_default`: the answer
            # only ever changes an outcome on this path, and probing every
            # successful `jailbee new` for a remote it is about to use anyway
            # would buy nothing.
            if remote not in list_remotes(cfg.repo_root):
                if is_local:
                    use_origin_mode = False
                else:
                    raise ValueError(
                        f"jailbee new: branch '{source_branch}' not found in "
                        f"{cfg.repo_root} — no local `refs/heads/{source_branch}`, "
                        f"and no remote named '{remote}' to fetch it from.\n"
                        f"Create it: git branch {source_branch}\n"
                        f"Or start from a branch this repo has: "
                        f"jailbee new {opts.container_branch} <base-branch>"
                    )
            elif is_local:
                # The remote is there and the branch is checked out here; what
                # is missing is the *fetch*. Saying "no local branch either"
                # (as this message once did unconditionally) is false, and it
                # hides the one-word escape: this repo asked for the upstream
                # tip, so the local branch is used only when told to.
                raise ValueError(
                    f"jailbee new: 'refs/remotes/{remote}/{source_branch}' not found "
                    f"in {cfg.repo_root}, though `refs/heads/{source_branch}` is.\n"
                    f"Fetch it first: git fetch {remote} {source_branch}\n"
                    f"Or start from the local branch instead: "
                    f"new.clone_from=local (see `jailbee config edit`)"
                )
            else:
                raise ValueError(
                    f"jailbee new: 'refs/remotes/{remote}/{source_branch}' not found "
                    f"in {cfg.repo_root}, and no local `refs/heads/{source_branch}` "
                    f"either.\n"
                    f"Fetch it first: git fetch {remote} {source_branch}\n"
                    f"Or create a local branch: git branch {source_branch} "
                    f"{remote}/{source_branch}"
                )
    return CloneRef(
        source_branch=source_branch,
        create_new_branch=create_new_branch,
        use_origin_mode=use_origin_mode,
        checkout_commit=checkout_commit,
    )


@dataclass(frozen=True)
class BranchAutostartAssessment:
    """The outcome of reading the target branch's autostart config.

    `verdict` is None when there was nothing to assess — mount mode,
    `--no-clone`, `--no-autostart`, or a branch that commits no
    `.jailbee/config.yaml` — in which case `effective_cfg` is the host config
    unchanged and nothing needs confirming.
    """

    ref: str | None
    effective_cfg: Config
    verdict: EscalationVerdict | None


def assess_branch_autostart(
    cfg: Config, opts: NewContainerOptions, clone_ref: CloneRef
) -> BranchAutostartAssessment:
    """Read the branch's autostart, report both comparisons, return the verdict.

    Deliberately never prompts: the caller owns that, because *where* the
    question can be asked differs. `new_container` asks inline; a background
    `jailbee new` asks in the foreground before detaching, then hands the answer to
    the worker via `opts.approved_autostart_ref`.

    Skipped entirely without `opts.autostart`: `--no-autostart` runs neither
    `run_autostart` call, so the branch's autostart has no effect and neither a
    diff nor an escalation prompt would be about anything.
    """
    ref = clone_ref.autostart_ref
    label = clone_ref.autostart_source_label
    if not (opts.clone and opts.autostart) or ref is None or label is None:
        return BranchAutostartAssessment(ref=None, effective_cfg=cfg, verdict=None)

    from jailbee import branch_config

    loaded = branch_config.load_branch_autostart(cfg, ref, source_label=label)
    if loaded is None:
        return BranchAutostartAssessment(ref=ref, effective_cfg=cfg, verdict=None)
    if loaded.deviation.any_change:
        # `warn_plain`, not `warn`: step names are trigger-qualified
        # (`on_create[build]`) and the label can hold a branch name like
        # `feat/[wip]`, both of which Rich's markup parser would eat.
        warn_plain(branch_config.format_deviation(loaded.deviation, source=loaded.source))
    # A *separate* comparison, against the repo's reviewed baseline rather than
    # this checkout — see branch_config's module docstring. A checkout that
    # merely lags `origin/<default_branch>` is not a privilege escalation, and
    # used to be treated as one.
    profile_name = opts.autostart_profile or loaded.cfg.autostart.default_profile
    from jailbee.autostart_profiles import selection

    profile = selection(loaded.cfg.autostart, profile_name)
    selected_services = profile.services if profile != "all" else None
    if opts.autostart_services is not None:
        selected_services = opts.autostart_services
    verdict = branch_config.assess_escalation(
        cfg,
        loaded.cfg.autostart,
        untrusted=opts.untrusted_head,
        services=loaded.cfg.services,
        selected_services=selected_services,
    )
    if verdict.any_widening:
        warn_plain(branch_config.format_escalation(verdict))
    return BranchAutostartAssessment(ref=ref, effective_cfg=loaded.cfg, verdict=verdict)


def assert_remote_may_enter(incus: Incus, name: str, short: str) -> None:
    """Refuse a restricted remote session a way into a mount-mode container.

    Called by every command that opens a session or runs a process inside a
    container (`shell`, `tmux`, `exec`, the GUI app launchers). Clone-mode
    containers, and every container outside a restricted session, pass.
    """
    from jailbee.remote_ssh.session import is_restricted_session, mount_container_refusal

    if is_restricted_session() and incus.config_get(name, "user.jailbee.mode") == "mount":
        raise ValueError(mount_container_refusal(short))


def _autostart_approved(opts: NewContainerOptions, ref: str | None) -> bool:
    """True when the operator has already answered the escalation question.

    `--yes` accepts whatever the branch config turns out to say. The pre-flight
    carry is narrower on purpose: it accepts *one* ref, so a worker that ends up
    resolving another commit asks again (and, being detached, fails loudly)
    instead of provisioning a config nobody was shown.
    """
    return opts.assume_yes or (
        opts.approved_autostart_ref is not None and opts.approved_autostart_ref == ref
    )


def _child_instance_config(opts: NewContainerOptions) -> dict[str, str]:
    """Orchestration child labels, set as the instance is created.

    The broker counts a child against its orchestrator's limit by `SPAWNED_BY`;
    the clone and autostart that follow take minutes, so a child that gained its
    label only later would be invisible to the limit while it was being made.
    Not best-effort — a child without its labels would be an unattributed
    container. Written before the default profile below, so
    `apply_default_profile` sees the child and skips it: a child never receives
    the default grant.
    """
    if opts.spawned_by is None:
        return {}
    from jailbee.orchestration import labels as orchestration_labels

    config = {orchestration_labels.SPAWNED_BY: opts.spawned_by}
    if opts.rights is not None:
        config[orchestration_labels.RIGHTS] = opts.rights.to_label()
    if opts.runner is not None:
        config[orchestration_labels.RUNNER] = opts.runner.to_label()
    if opts.on_done is not None:
        config[orchestration_labels.ON_DONE] = opts.on_done
    if opts.checkpoint is not None:
        config[orchestration_labels.CHECKPOINT] = opts.checkpoint
    return config


def _record_child_baseline(cfg: Config, incus: Incus, name: str, repo_dir: str) -> None:
    """Record a fresh child's HEAD as its `LAST_IMPORT`.

    The orchestrator already has the commit a child starts from (its fork
    commit or the base), so a child that never commits has nothing to import
    and the destroy guard must let it go. Best-effort: without the label the
    guard stays conservative and refuses until an import or `force`.
    """
    from jailbee import sync

    try:
        oid = sync._container_head_oid(incus, name, repo_dir, uid=cfg.container_user.uid)
        incus.config_set(name, orch_labels.LAST_IMPORT, oid)
    except Exception as e:
        warn(f"Container created, but failed to record the child's starting commit: {e}")


@contextmanager
def _finish_instance_creation() -> Iterator[None]:
    """Keep the worker alive until the synchronous Incus create has settled.

    Killing the Python worker (or the Incus client) cannot cancel a request
    already accepted by incusd. Destroy must not observe its absence before
    that request makes an instance visible.
    """
    if threading.current_thread() is not threading.main_thread():
        yield  # The detached worker runs creation on its main thread.
        return
    interrupted = False

    def defer(signum: int, frame: object) -> None:
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGTERM, defer)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)
        if interrupted:
            signal.raise_signal(signal.SIGTERM)


def _create_instance(cfg: Config, incus: Incus, opts: NewContainerOptions, name: str) -> None:
    """Create the instance: copy the golden instance, or init from an image.

    Only the configured golden alias is ever copied, and only under its real
    instance name; any other ``--from-base`` is an image and goes to ``init``.
    """
    from jailbee.golden import golden_instance_name, golden_instance_pool
    from jailbee.pr_flow import PR_INHERITANCE_PENDING

    config = _child_instance_config(opts)
    if opts.inherited_labels:
        # Creation-time config closes the window before a running clone exists.
        config[PR_INHERITANCE_PENDING] = "1"
    extra = {"config": config} if config else {}
    golden = golden_instance_name(cfg.golden.alias)
    if opts.from_base == cfg.golden.alias and incus.exists(golden):
        golden_pool = golden_instance_pool(incus, golden)
        target = opts.storage_pool or golden_pool
        if opts.storage_pool and golden_pool and opts.storage_pool != golden_pool:
            info(
                f"Copying the golden to pool '{opts.storage_pool}' "
                f"(golden is on '{golden_pool}'): a full copy, not a snapshot"
            )
        with _finish_instance_creation():
            incus.copy(golden, name, storage_pool=target, instance_only=True, **extra)
        return
    with _finish_instance_creation():
        incus.init(opts.from_base, name, storage_pool=opts.storage_pool, **extra)


@dataclass
class _CreateProgress:
    """How far `_new_container` got: the instance it created, and whether
    provisioning reached autostart."""

    instance: str | None = None
    provisioned: bool = False


def new_container(
    cfg: Config,
    incus: Incus,
    opts: NewContainerOptions,
    *,
    on_phase: Callable[[str], None] | None = None,
    on_created: Callable[[str], None] | None = None,
    confirm_fn: ConfirmFn | None = None,
    on_detach: Callable[[Autostart, str, str, bool, AutostartPlan | None], None] | None = None,
) -> str:
    """Create a new container from the golden. Returns container name.

    See `_new_container` for the steps. An orchestration child
    (``opts.spawned_by``) whose create fails after its instance exists, and
    before autostart, is deleted again (best effort): nobody watches a
    child's create, and a half-built child would keep its name blocked
    while the default grant cannot destroy it. Ordinary containers are left
    as they were for the user to inspect.
    """
    progress = _CreateProgress()
    try:
        return _new_container(
            cfg,
            incus,
            opts,
            progress=progress,
            on_phase=on_phase,
            on_created=on_created,
            confirm_fn=confirm_fn,
            on_detach=on_detach,
        )
    except BaseException:
        if opts.spawned_by is not None and progress.instance and not progress.provisioned:
            try:
                incus.delete(progress.instance, force=True)
            except Exception as e:
                # Best effort: never replace the real cause of the failure.
                warn(f"Could not delete the failed child '{progress.instance}': {e}")
            else:
                warn(f"Deleted the failed child '{progress.instance}' so its name is free again.")
        raise


def _new_container(
    cfg: Config,
    incus: Incus,
    opts: NewContainerOptions,
    *,
    progress: _CreateProgress,
    on_phase: Callable[[str], None] | None = None,
    on_created: Callable[[str], None] | None = None,
    confirm_fn: ConfirmFn | None = None,
    on_detach: Callable[[Autostart, str, str, bool, AutostartPlan | None], None] | None = None,
) -> str:
    """Create a new container from the golden. Returns container name.

    Steps:
      1. Derive name from branch (or use opts.name)
      2. Verify container does not already exist
      3. Create it: ``incus copy`` of the golden instance when present,
         otherwise ``incus init`` from the golden image
      4. Assign profiles (default + base + binds + selected net)
      5. Set memory and CPU limits
      6. Start the container
      7. (optional) git-clone the repo from /mnt/host-source

    ``on_phase``, if given, is invoked with a short phase label at each
    major boundary — ``"creating"`` (before the instance is copied or initialised), ``"cloning"``
    (before the repo clone), and ``"autostart"`` (before autostart). The
    background worker uses it to record progress; the synchronous path
    passes ``None`` and the callback is a no-op.

    ``confirm_fn``, if given, replaces the interactive prompt used when the
    target branch's autostart config widens privileges (network access, or a
    host mount it attaches). The detached background worker injects one that
    always declines, so it never blocks on stdin; tests inject their own.

    ``on_detach(autostart_block, trigger, repo_dir, services_present)``, if given, is invoked
    once when a stage deferred the rest of the run — the caller then decides
    who finishes it (the CLI spawns `_autostart-worker`; a background worker
    carries on in-process). ``lifecycle`` must not import ``cli``, which is
    why this arrives as a callback rather than a direct call. Without it the
    deferred stages are simply not run.
    """

    def _phase(label: str) -> None:
        if on_phase is not None:
            on_phase(label)

    name = opts.name or derive_container_name(cfg, opts.container_branch)
    # One listing rather than `incus.exists`, because the entry also carries
    # `profiles`, and that is what tells a real container apart from a
    # leftover: an instance with none of this repo's profiles is the residue
    # of a create that failed after `incus init`. `jailbee ls` selects on
    # profile membership, so it cannot show that instance — a bare "already
    # exists" would leave the user holding a name the tool denies having.
    instances = incus.list_containers()
    existing = next((c for c in instances if c["name"] == name), None)
    if existing is not None:
        repo_names = profile_names(cfg)
        repo_profiles = {
            repo_names.base,
            repo_names.binds,
            repo_names.net_strict,
            repo_names.net_loose,
        }
        if not repo_profiles & set(existing.get("profiles") or []):
            raise ValueError(
                f"Container '{name}' already exists but carries none of this repo's "
                f"profiles — a leftover from a create that failed, which is why "
                f"`jailbee ls` does not list it.\n"
                f"Remove it with `jailbee destroy {short_name(cfg, name)} --force`."
            )
        raise ValueError(f"Container '{name}' already exists")

    owner = find_by_alias(cfg, instances, short_name(cfg, name))
    if owner is not None:
        raise ValueError(
            f"'{short_name(cfg, name)}' is the alias of '{short_name(cfg, owner)}'. "
            f"Pick another name, or clear the alias with "
            f"`jailbee rename {short_name(cfg, owner)} --clear`."
        )

    if opts.mount:
        if opts.base is not None:
            raise ValueError("base argument is for clone mode; not applicable with --mount.")
        if opts.clone:
            raise ValueError("--mount and clone-mode are mutually exclusive; clone must be False.")
        if not cfg.repo_root.exists():
            raise ValueError(f"repo_root does not exist: {cfg.repo_root}")

    if opts.clone_commit is not None:
        if not opts.clone:
            raise ValueError(
                "clone_commit requires clone (incompatible with --no-clone and --mount)."
            )
        if opts.base is not None:
            raise ValueError(
                "clone_commit and base are mutually exclusive: a raw commit is "
                "already the exact starting point."
            )

    if opts.base is not None:
        if not opts.clone:
            raise ValueError("base argument requires clone (incompatible with --no-clone).")
        if not branch_exists_in_source(cfg.repo_root, cfg.upstream_remote, opts.base):
            raise ValueError(
                f"Base branch '{opts.base}' not found in source repo at "
                f"{cfg.repo_root}. Fetch it first:\n"
                f"  git fetch {cfg.upstream_remote} {opts.base}"
            )

    names = profile_names(cfg)
    if opts.network not in names.net_by_mode:
        raise ValueError(f"Unknown network mode: {opts.network}")

    # Resolving the clone ref is `resolve_clone_ref`'s job — shared with the
    # foreground pre-flight a background `jailbee new` runs before detaching. The
    # locals below keep the rest of this function reading as it did.
    clone_ref = resolve_clone_ref(
        cfg, opts, autofetch=cfg.new.autofetch and not opts.autofetch_done
    )
    source_branch = clone_ref.source_branch
    create_new_branch = clone_ref.create_new_branch
    use_origin_mode = clone_ref.use_origin_mode
    checkout_commit = clone_ref.checkout_commit

    # The branch's own autostart config wins over the host checkout's: the
    # container runs the branch's files, so it must run the branch's startup
    # steps. Everything else stays under host control. Done here, after the
    # clone ref is resolved (so the read is never fetch-stale) and before
    # `_phase("creating")` below, so declining costs nothing.
    assessment = assess_branch_autostart(cfg, opts, clone_ref)
    effective_cfg = assessment.effective_cfg
    from jailbee.autostart_profiles import profiled_config, validate_profile_name

    selected_profile = opts.autostart_profile or effective_cfg.autostart.default_profile
    if selected_profile is not None:
        validate_profile_name(effective_cfg.autostart, selected_profile)
        effective_cfg = profiled_config(effective_cfg, selected_profile)
    verdict = assessment.verdict
    if verdict is not None and verdict.prompts:
        from jailbee.remote_ssh.session import escalation_refusal, is_restricted_session

        # Ahead of `_autostart_approved`: over SSH neither `--yes` nor a
        # carried approval came from the operator the gate asks.
        if is_restricted_session():
            raise ValueError(f"Aborted: {escalation_refusal(verdict.baseline_source)}")
    if verdict is not None and verdict.prompts and not _autostart_approved(opts, assessment.ref):
        if opts.approved_autostart_ref is not None:
            # Approved, but for a different commit than this run resolved: the
            # branch moved in between. Carrying the answer over would grant
            # privileges to a config nobody looked at.
            raise ValueError(
                f"Aborted: the target branch moved between the confirmation and "
                f"provisioning (approved {opts.approved_autostart_ref[:12]}, "
                f"resolved {(assessment.ref or '?')[:12]}). Re-run `jailbee new`."
            )
        fn = confirm_fn or default_confirm
        if not fn("Provision with the branch's widened privileges?"):
            raise ValueError(
                "Aborted: declined the target branch's autostart config. "
                "Pass --yes to accept it, or edit the branch's "
                ".jailbee/config.yaml."
            )

    if opts.mount:
        branch_note = f"mount mode, host repo at {cfg.repo_root}"
    elif not opts.clone:
        branch_note = "no clone"
    elif opts.clone_commit is not None:
        branch_note = f"'{opts.container_branch}' at commit {opts.clone_commit[:12]}"
    elif use_origin_mode and create_new_branch:
        branch_note = f"new branch '{opts.container_branch}' off 'origin/{source_branch}'"
    elif use_origin_mode:
        branch_note = f"checking out 'origin/{source_branch}' as '{opts.container_branch}'"
    elif create_new_branch:
        branch_note = f"new branch '{opts.container_branch}' off '{source_branch}'"
    else:
        branch_note = f"cloning existing branch '{opts.container_branch}'"
        if opts.base is not None:
            # The base did not decide the clone (the branch already existed),
            # so name it explicitly — it is what `jailbee ls` / `jailbee git pull` use.
            branch_note += f" (base '{opts.base}')"

    info(
        f"→ Creating '{short_name(cfg, name)}' from base image "
        f"'{opts.from_base}' ({branch_note})..."
    )
    # Migrate a legacy `<shared_dir>/claude.json` before the container exists.
    # `jailbee base build` is global and `jailbee apply` is per-repo, so a repo
    # that hasn't been re-`apply`ed yet would otherwise never run this: the
    # destination wouldn't exist, Claude Code would onboard from scratch and
    # write a fresh file there, and a later `jailbee apply` no-ops once that
    # destination exists — orphaning the real, pre-move file for good.
    #
    # Here rather than after the clone (where it used to sit) because it
    # rewrites `<prefix>-binds`: doing that before `incus init` means this
    # container is created from an already-correct profile, and the write
    # lands before anything in this run can fail half-way.
    if cfg.claude.enabled:
        from jailbee.init_command import (
            ensure_claude_config_dir,
            ensure_claude_credentials_env,
            migrate_claude_json,
        )

        migrate_claude_json(cfg, incus)
        # The other half of that migration: retiring the device without
        # `CLAUDE_CONFIG_DIR` in place leaves Claude Code reading a
        # container-local `$HOME/.claude.json`, i.e. onboarding from scratch
        # in every container until the user happens to run `jailbee apply`.
        ensure_claude_config_dir(cfg, incus)
        ensure_claude_credentials_env(cfg, incus)

    # Incus needs the instruction mount's source directory before creation.
    from jailbee import container_app
    from jailbee.agent_instructions import sync_global_instructions

    container_app.stage()
    sync_global_instructions(cfg)
    from jailbee.claude_plugin import stage as stage_claude_plugin

    stage_claude_plugin(cfg)

    # Before `incus.init`, deliberately. `profile_assign` below is the first
    # thing that fails on a repo that never ran `jailbee init`, and by then the
    # instance exists — an orphan carrying only `default`, which `jailbee ls`
    # cannot show (it selects on profile membership) yet which blocks the next
    # `jailbee new` with "already exists". Refusing up front leaves nothing
    # behind, and says what Incus's own "Profile not found" does not.
    from sqlmodel import Session

    from jailbee.db import get_engine
    from jailbee.network_generation import default_generation

    with Session(get_engine()) as session:
        generation = default_generation(session)
    if generation == "work":
        from jailbee.profiles import work_profile_yamls

        for profile_name, content in work_profile_yamls(cfg).items():
            if not incus.profile_exists(profile_name):
                incus.profile_create(profile_name)
                incus.profile_set_yaml(profile_name, content)
    missing = (
        [
            p
            for p in (names.base, names.binds, names.net_strict, names.net_loose)
            if not incus.profile_exists(p)
        ]
        if generation == "legacy"
        else [p for p in (names.base, names.binds) if not incus.profile_exists(p)]
    )
    if missing:
        raise ValueError(
            f"jailbee new: this repo's profiles do not exist yet: {', '.join(missing)}.\n"
            f"Run `jailbee init` in {cfg.repo_root} first "
            f"(or `jailbee apply` if some already exist)."
        )

    if opts.memory is None:
        from jailbee.memory_limit import profile_limit

        planned_profiles = ["default", names.base, names.binds]
        planned_profiles.extend(
            [f"{cfg.container_prefix}-net-work", f"{cfg.container_prefix}-net-work-{opts.network}"]
            if generation == "work"
            else [names.net_by_mode[opts.network]]
        )
        if profile_limit(incus, planned_profiles) is None:
            raise ValueError(
                "Repository profiles have no inherited memory cap; "
                "run `jb apply` before creating without --memory."
            )

    from jailbee.autostart_outcomes import remove as remove_old_outcomes

    _phase("creating")
    if generation == "work":
        from jailbee.network import strict_nic_acls
        from jailbee.network_generation import ensure_work_bridge
        from jailbee.work_acl import ensure_work_repo_acl, grant_work_loose
        from jailbee.work_network import (
            reserve_work_ipv4,
            verify_work_nic,
            work_network_lock,
            work_nic,
        )

        with work_network_lock():
            fresh = False
            try:
                ensure_work_bridge(incus)
                ensure_work_repo_acl(cfg, incus)
                ip = reserve_work_ipv4(incus, name)
                _create_instance(cfg, incus, opts, name)
                fresh = True
                progress.instance = name
                if on_created is not None:
                    on_created(name)
                remove_old_outcomes(name)
                incus.profile_assign(
                    name,
                    [
                        "default",
                        names.base,
                        names.binds,
                        f"{cfg.container_prefix}-net-work",
                        f"{cfg.container_prefix}-net-work-{opts.network}",
                    ],
                )
                acl_names = strict_nic_acls(cfg) if opts.network == "strict" else []
                incus.config_device_override(name, "eth0", work_nic(ip, acl_names))
                verify_work_nic(incus, name, ip)
                if opts.network == "loose":
                    grant_work_loose(cfg, incus, name)
            except Exception:
                if fresh:
                    progress.instance = None  # rolled back here already
                    try:
                        incus.delete(name, force=True)
                    except Exception:
                        pass
                raise
    else:
        _create_instance(cfg, incus, opts, name)
        progress.instance = name
        if on_created is not None:
            on_created(name)
        remove_old_outcomes(name)
    try:
        if generation == "legacy":
            incus.profile_assign(
                name,
                [
                    "default",
                    names.base,
                    names.binds,
                    names.net_by_mode[opts.network],
                ],
            )
    except IncusError:
        # The profiles exist (the pre-flight above said so) but Incus rejected
        # them anyway — a `host_mounts` entry whose source path is gone does
        # this. Roll the instance back: it was created seconds ago and holds
        # nothing, while leaving it behind produces a container with only
        # `default`, which `jailbee ls` cannot show and which blocks the next
        # `jailbee new` with "already exists".
        progress.instance = None  # rolled back here already
        try:
            incus.delete(name, force=True)
        except IncusError:
            # Cleanup is best-effort. Never let it replace the real cause —
            # the assign error is what the user has to act on.
            pass
        raise
    if opts.memory is not None:
        incus.config_set(name, LIMIT_KEY, opts.memory)
    incus.config_set(name, "limits.cpu", str(opts.cpu))

    # Persist the in-container clone path so later commands (shell,
    # tmux, fetch, merge, …) can look it up without re-deriving from
    # config — pre-feature containers without this label fall back to
    # /home/<user>/<repo_root.name>.
    repo_dir = f"/home/{CONTAINER_USERNAME}/{cfg.container_prefix}"
    incus.config_set(name, "user.jailbee.repo_dir", repo_dir)

    if opts.mount:
        incus.config_set(name, "user.jailbee.mode", "mount")
    else:
        incus.config_set(name, "user.jailbee.mode", "clone")
        # Persist the user-provided branch name (not the sanitized short name)
        # so `jailbee git fetch / checkout / merge` can recover it later via
        # `incus.config_get(name, "user.jailbee.branch")`. The container name is
        # a lossy projection of the branch (`/` → `-`, lowercased) and can't
        # be reversed reliably.
        incus.config_set(name, "user.jailbee.branch", opts.container_branch)
        # Surface the branch to processes inside the container so the
        # provisioned bash prompt can render `(<branch>)` next to the cwd.
        # `environment.X` config keys are inherited by `incus exec`, so
        # interactive shells launched via `jailbee shell` see it automatically.
        incus.config_set(name, "environment.JAILBEE_BRANCH", opts.container_branch)

    # `user.jailbee.base_branch`: where this container's work conceptually
    # branches from. Read by `jailbee ls` / pickers. Precedence: explicit
    # label override (e.g. PR's baseRefName) → the user-named `base` (which
    # is the base whether or not we forked off it) → the source branch we
    # cloned from → cfg.default_branch (mount / --no-clone paths have
    # no real clone source).
    base_label = opts.base_branch_label or opts.base
    if base_label is None:
        base_label = source_branch if opts.clone and source_branch else cfg.default_branch
    incus.config_set(name, "user.jailbee.base_branch", base_label)
    # `user.jailbee.base_explicit`: "true" when the user named the base
    # (`jailbee new --base`, or inherited from a fork's source), which
    # `jailbee pr bind` must not replace with the PR's base; "false" for a
    # derived one. A fork whose source predates the marker writes none.
    if opts.base is not None:
        base_explicit: str | None = "true"
    elif opts.base_explicit_label is not None:
        base_explicit = opts.base_explicit_label
    elif opts.fork_of is not None:
        base_explicit = None
    else:
        base_explicit = "false"
    if base_explicit is not None:
        incus.config_set(name, "user.jailbee.base_explicit", base_explicit)

    # `user.jailbee.pr`: the PR number for a `jailbee new --pr N` review container,
    # read back by `jailbee ls` / `jailbee pr`. Written here — alongside the other
    # metadata labels and *before* autostart — so it survives an autostart
    # step failure (the container is left running for debugging and must keep
    # its PR association). Best-effort: unlike branch/mode this is display-only
    # metadata, so a set failure warns but must not abort an otherwise-good
    # container.
    if opts.pr is not None:
        try:
            incus.config_set(name, "user.jailbee.pr", str(opts.pr))
        except Exception as e:
            warn(f"Container created, but failed to set PR label: {e}")

    if opts.fork_of is not None:
        try:
            incus.config_set(name, "user.jailbee.fork_of", opts.fork_of)
        except Exception as e:
            warn(f"Container created, but failed to set fork label: {e}")

    if opts.inherited_labels:
        from jailbee.pr_flow import PR_INHERITANCE_PENDING

        try:
            for key, value in opts.inherited_labels.items():
                incus.config_set(name, key, value)
            incus.config_unset_checked(name, PR_INHERITANCE_PENDING)
        except Exception as e:
            raise RuntimeError(
                f"PR inheritance failed for '{name}'; publishing is blocked. Inspect the failed "
                f"fork, then destroy and recreate it from its source: {e}"
            ) from e

    # Orchestration `default_profile`: grant the new container its profile.
    # Plan D writes `SPAWNED_BY` before this point, so a spawned container's
    # grants are already attributable. Best-effort, like the labels above;
    # mount-mode containers are not orchestrated.
    if not opts.mount:
        from jailbee.orchestration import commands as orchestration_commands

        try:
            orchestration_commands.apply_default_profile(cfg, incus, name)
        except Exception as e:
            warn(f"Container created, but failed to apply the default orchestration profile: {e}")

    if opts.rights is not None:
        from jailbee import egress_scope, mounts

        for kind in opts.rights.mounts:
            mounts.attach(cfg, incus, name, kind, until=None)
        for entry in opts.rights.egress:
            egress_scope.add_container_entry(cfg, incus, name, entry)

    # Repo source bind (RO). Per-container rather than in the
    # `<prefix>-binds` profile so multiple clones of the same upstream
    # sharing a `container_prefix` each get their own clone source.
    incus.config_device_add(
        name,
        "host-source",
        "disk",
        {
            "source": str(cfg.repo_root),
            "path": "/mnt/host-source",
            "readonly": "true",
        },
    )

    if opts.mount:
        incus.config_device_add(
            name,
            "host-repo-rw",
            "disk",
            {
                "source": str(cfg.repo_root),
                "path": repo_dir,
            },
        )

    from jailbee.container_bindings import sync as sync_pr_bindings

    sync_pr_bindings(incus, name, cfg=cfg)
    from jailbee.notification_spool import ensure_mount as ensure_notification_spool

    ensure_notification_spool(incus, name)

    # Before `start`: the credential mount and its env key must be in place
    # when autostart first runs the agent, or the container's first session
    # authenticates against the repo's group and only picks up the override
    # after a restart.
    if opts.credential_group is not None:
        from jailbee.accounts import groups

        wanted = None if opts.credential_group == groups.NO_GROUP else opts.credential_group
        # An override naming the group this repo already resolves to is not a
        # preference but leftover state: it outranks the profile, so the next
        # `jailbee account group set` would leave this one container behind on
        # the old group. See `accounts.groups.override_is_redundant`.
        if not groups.override_is_redundant(cfg, wanted):
            groups.set_container_group(cfg, incus, name, wanted)

    incus.start(name)
    from jailbee.boot_state import current_start, record

    boot_identity = current_start(incus, name)
    marker_written = record(incus, name, "started")
    # Clear a failed-refresh guard only after the repaired disk is mounted.
    sync_pr_bindings(incus, name, cfg=cfg)

    # Attach /run/user/<uid>/* GUI sockets after logind has provisioned
    # the dev-owned tmpfs at /run/user/<uid> — see the runtime_mounts
    # module docstring for why this can't be a profile device.
    from jailbee.runtime_mounts import attach_runtime_devices

    attach_runtime_devices(cfg, incus, name)

    # Add the dev user to the groups owning any host_devices nodes (e.g.
    # `kvm` for /dev/kvm). A device with a udev `static_node` rule gets
    # reset to its distro default (root:kvm 0660) by the container's
    # systemd-udevd regardless of the profile `mode`, so group membership —
    # not `mode` — is what grants `dev` access. Runs before autostart so
    # those steps' sessions pick up the group. See device_groups module.
    from jailbee.device_groups import ensure_device_groups

    ensure_device_groups(cfg, incus, name)

    # Attach the repo's `host_ports` forwards (Incus proxy devices) before
    # autostart, so a step can use a forwarded host service — an adb command
    # or a database client is exactly the case this exists for. Proxy devices
    # hotplug, so this needs no restart.
    if cfg.host_ports:
        from jailbee.ports import PortError, attach_config_ports

        # Warn and continue rather than let this abort `new_container`: the
        # container is already created and started at this point, so it is
        # usable regardless, and `jailbee apply` will attach the forward on
        # its next run (`reconcile_config_ports` treats a missing `port-cfg-*`
        # device the same as any other drift).
        try:
            attached = attach_config_ports(cfg, incus, name)
        except PortError as e:
            warn_plain(
                f"Could not attach port forward(s) to {short_name(cfg, name)}: {e}\n"
                f"  The container is usable; run `jailbee apply` to retry the forward."
            )
        else:
            if attached:
                info(f"Attached {len(attached)} port forward(s) to {short_name(cfg, name)}")

    # Pin /etc/hosts so the container's resolver sees the ACL'd IPs (strict)
    # and the registry mirror (both modes) before autostart's first network
    # use. Must run after `incus.start` because the pin uses `incus exec`.
    # Only jailbee-loose's dnsmasq knows jailbee-registry-mirror.incus.
    from jailbee.hosts import sync_hosts

    sync_hosts(cfg, incus, name, opts.network, mirror_endpoint=opts.mirror_endpoint)

    from jailbee import egress_proxy

    egress_proxy.sync_container(cfg, incus, name, opts.network)

    # Wire dockerd to the registry mirror via HTTPS_PROXY. Strict
    # mode needs the proxy to reach upstreams under its ACL; loose mode
    # gets it too for caching. None endpoint OR None CA path means caller
    # didn't compute them (e.g. unit tests, mirror disabled globally) —
    # no-op.
    if opts.mirror_endpoint is not None and opts.mirror_ca_path is not None:
        from jailbee.docker_daemon import apply_docker_proxy
        from jailbee.registry import sync_mirror_env

        # Push per-repo extra upstreams (e.g. ECR) into the mirror's
        # REGISTRIES before dockerd starts using the proxy, so the first
        # pull through HTTPS_PROXY already hits the cache path (the
        # locked-down mirror refuses unlisted hosts). Also brings the
        # host-global proxy tuning and nginx.conf/unit up to date. No-op when
        # everything already matches.
        sync_mirror_env(incus, cfg.docker_registry_mirror.extra_registries)

        _, port = opts.mirror_endpoint
        ca_pem = opts.mirror_ca_path.read_text()
        if apply_docker_proxy(incus, name, ca_cert_pem=ca_pem, port=port):
            # Unlike `jailbee apply`, no need to ask: the container was just
            # created, so the restart cannot stop a workload anyone has.
            from jailbee.docker_daemon import restart_dockerd

            restart_dockerd(incus, name)

    if opts.litellm_payload is not None:
        from jailbee.litellm import sync_container

        try:
            sync_container(incus, name, opts.litellm_payload)
        except (IncusError, OSError) as e:
            warn(f"Could not write the LiteLLM settings: {e}; run `jailbee apply` to retry.")

    # Identity snapshot for an agent inside, which has no `jailbee` binary but
    # must tell the operator which host command to run. Best-effort: purely
    # informational, so a failure warns and must not abort a good container.
    from jailbee.container_info import build_payload, write_container_info

    try:
        write_container_info(
            incus,
            name,
            build_payload(
                cfg,
                name,
                mode="mount" if opts.mount else "clone",
                branch=None if opts.mount else opts.container_branch,
                base_branch=base_label,
                repo_dir=repo_dir,
                pr=opts.pr,
                fork_of=opts.fork_of,
            ),
        )
    except (IncusError, OSError) as e:
        warn(f"Could not write /etc/jailbee/container.json: {e}")

    if opts.clone:
        assert source_branch is not None
        _phase("cloning")
        _clone_repo_in_container(
            cfg,
            incus,
            name,
            opts.container_branch,
            source_branch=source_branch,
            create_new_branch=create_new_branch,
            repo_target=repo_dir,
            base_branch=base_label,
            checkout_commit=checkout_commit,
        )
        if opts.spawned_by is not None:
            _record_child_baseline(cfg, incus, name, repo_dir)

    if opts.clone and opts.fork_of and opts.clone_commit and opts.warm_paths:
        from jailbee.fork_warm import seed_warm_paths

        _phase("warming")
        seed_warm_paths(
            cfg,
            incus,
            child=name,
            source=opts.fork_of,
            commit=opts.clone_commit,
            patterns=opts.warm_paths,
        )

    # Attach host_mounts whose container path is under /home/<user>/<repo>/.
    # These cannot live in the <prefix>-binds profile: Incus pre-creates the
    # mount target at `incus start`, which pre-populates the clone destination
    # and breaks `git clone`. Attaching them after the clone (or after start
    # in mount / --no-clone mode) sidesteps that.
    _attach_under_repo_host_mounts(cfg, incus, name)

    # Auto-share <repo>/.local (RW) for host<->container file transfer.
    # Mount-mode is excluded: host-repo-rw already exposes it. Must follow
    # the clone for the same reason as under-repo host_mounts above.
    if not opts.mount:
        _attach_share_local(cfg, incus, name, repo_dir=repo_dir, clone=opts.clone)

    # Same trick for under-repo shared_caches (e.g. jetbrains-idea), but
    # only in clone mode. In --mount mode the host-repo-rw bind already
    # covers /home/<user>/<container_prefix>/, and the host's own .idea
    # is what the user wants live — don't shadow it with the shared cache.
    if not opts.mount:
        _attach_under_repo_shared_caches(cfg, incus, name)

    # Pooled caches (Gradle, Maven, ...) attach as per-container devices.
    # Must run in both clone and --mount mode (unlike the block above,
    # which is clone-only) and must precede autostart, which may run a
    # build that expects its cache slot already mounted.
    from jailbee.pool import allocate_startup

    allocate_startup(cfg, incus, name)

    # Carve the per-container subpaths out of each shared agent mount. The
    # container is already running (`incus.start` above), which is the point:
    # the device is hot-plugged into an already-mounted parent so the nested
    # mount lands on top of the shared one. Must precede `ensure_agents`,
    # which installs and may launch the agents that write there.
    from jailbee import agent_private

    agent_private.attach(cfg, incus, name)

    # Every container gets its broker socket device now, not on the broker's
    # next round (5-60 s): the first agent may already want the socket. A
    # failure is only a warning; the broker repairs the device.
    from jailbee.orchestration import socket_device
    from jailbee.orchestration.state import state_root

    try:
        socket_device.attach_new(incus, name, state_root())
    except (IncusError, OSError) as e:
        warn(f"Container created, but its broker socket was not attached (the broker will): {e}")

    # Before cloning or autostart: a child must know its role from the start.
    if opts.spawned_by is not None:
        from jailbee.orchestration.labels import ensure_child_role

        ensure_child_role(incus, name, uid=cfg.container_user.uid)

    # Before agents, autostart and `on_create`, any of which may commit. Both
    # modes: the XDG file never touches the host repo's own config.
    from jailbee import git_identity

    git_identity.sync(cfg, incus, name)

    # GH_TOKEN goes in before anything creates the autostart tmux session
    # (`ensure_agents` below is the first): window 0 inherits the tmux
    # server's environment, so a token written after the session exists never
    # reaches the shell users land in. Deliberately `cfg`, not `effective_cfg`:
    # this is jailbee's own step, and the fork's tree is already cloned in by
    # now, so the branch's `autostart` must not reach it. Infrastructure, not a
    # user autostart command — written regardless of --no-autostart so `gh`
    # works in every container. Removes the file when the github integration is off or no
    # token applies.
    from jailbee.autostart import inject_github_token

    inject_github_token(cfg, incus, name, mirror_endpoint=opts.mirror_endpoint)

    # The container is running by now and autostart has not run. Written even
    # with --no-autostart (a later start consumes it). Not best-effort: a
    # prompted create that lost its prompt must fail visibly.
    if opts.initial_prompt is not None:
        from jailbee import initial_prompt

        initial_prompt.write_prompt(
            incus,
            name,
            opts.initial_prompt,
            uid=cfg.container_user.uid,
            gid=cfg.container_user.gid,
        )

    # Install/update every enabled agent before autostart execs them. Must
    # come after mounts are attached (each agent's shared cache, e.g.
    # claude-install, provides its persistent store) and after the network
    # ACL warm-up, so installers/updaters can reach their egress hosts.
    from jailbee.agents import ensure_agents

    ensure_agents(cfg, incus, name, repo_dir, mirror_endpoint=opts.mirror_endpoint)

    # Sync jailbee's own skills into each enabled agent's shared skills
    # directory (e.g. ~/.claude/skills) so the in-container agents understand
    # jailbee and can help with .jailbee/config.yaml edits. Host-side file
    # copy; no-op for every agent that is disabled or has
    # install_jailbee_skills off. Non-fatal — never block container creation.
    from jailbee.agent_skills import sync_agent_skills

    try:
        sync_agent_skills(cfg)
    except Exception as e:  # non-fatal
        warn(f"jailbee-skills sync failed (continuing): {e}")

    # From here on the container is complete; an autostart failure leaves it
    # in place (and running) for debugging, child or not.
    progress.provisioned = True
    if selected_profile is not None:
        from jailbee.autostart_plan import normalize_stages
        from jailbee.autostart_profiles import CREATED_KEY, PROFILE_KEY

        assert selected_profile is not None
        incus.config_set(name, PROFILE_KEY, selected_profile)
        attempted = (
            ""
            if opts.autostart
            else ",".join(s.stage for s in normalize_stages(effective_cfg.autostart.on_create))
        )
        # Incus deletes empty values; a delimiter persists an empty attempted set.
        incus.config_set(name, CREATED_KEY, attempted or ",")
    if opts.autostart_services is not None:
        from jailbee.autostart_profiles import SERVICES_KEY, encode_names

        incus.config_set(name, SERVICES_KEY, encode_names(opts.autostart_services))
    detached_from: str | None = None
    if opts.autostart:
        from jailbee.autostart_profiles import selection
        from jailbee.services.autostart import ENVELOPE_KEY, approval_envelope

        profile = selection(assessment.effective_cfg.autostart, selected_profile)
        service_names = profile.services if profile != "all" else None
        if opts.autostart_services is not None:
            service_names = opts.autostart_services
        incus.config_set(
            name, ENVELOPE_KEY, approval_envelope(assessment.effective_cfg, service_names)
        )
        _phase("autostart")
        from jailbee.autostart import AutostartTrigger, run_autostart

        short = short_name(cfg, name)
        info(
            f"→ Running autostart "
            f"[dim](tip: 'jailbee tmux {short}' in another terminal to follow live)[/dim]"
        )
        create_plan = run_autostart(
            effective_cfg,
            incus,
            name,
            AutostartTrigger.ON_CREATE,
            repo_dir=repo_dir,
            mirror_endpoint=opts.mirror_endpoint,
            override=opts.autostart_override,
            skip_agents=opts.skip_agents,
        )
        # A stage deferred in `on_create` moves the boundary for the whole
        # run: everything after it — the entire `on_start` trigger included —
        # belongs to whoever takes the hand-off, so this process must not run
        # it as well. `run_detached` resumes from the trigger it is told.
        detached_from = AutostartTrigger.ON_CREATE.value if create_plan.detached else None
        if detached_from is None:
            # `incus.start` above transitioned the container into the running
            # state, so on_start steps apply on this first launch too.
            start_plan = run_autostart(
                effective_cfg,
                incus,
                name,
                AutostartTrigger.ON_START,
                repo_dir=repo_dir,
                mirror_endpoint=opts.mirror_endpoint,
                override=opts.autostart_override,
                skip_agents=opts.skip_agents,
            )
            if start_plan.detached:
                detached_from = AutostartTrigger.ON_START.value
        if detached_from is not None and on_detach is not None:
            from dataclasses import replace

            handoff = (
                start_plan if detached_from == AutostartTrigger.ON_START.value else create_plan
            )
            handoff = replace(handoff, boot_identity=boot_identity)
            on_detach(
                effective_cfg.autostart,
                detached_from,
                repo_dir,
                bool(effective_cfg.services),
                handoff,
            )

    if detached_from is None and marker_written:
        record(
            incus, name, "handled" if opts.autostart else "skipped", expected_start=boot_identity
        )
    return name


def _under_repo_host_mounts(cfg: Config) -> list[HostMount]:
    """Return the effective host_mounts whose container path is under the
    container's repo dir. These can't be attached via the binds profile —
    see ``profiles.is_under_repo``.
    """
    return [m for m in cfg.effective_host_mounts() if is_under_repo(m.container, cfg)]


def _attach_under_repo_host_mounts(cfg: Config, incus: Incus, name: str) -> None:
    """Attach each under-repo host_mount as a per-container disk device.

    Device names share the ``host-<derived>`` namespace with the binds
    profile's entries; collisions are not expected because the profile
    excludes the same set of mounts (``profiles.binds_profile_yaml``).
    """
    for device_name, props in _under_repo_host_mount_devices(cfg).items():
        incus.config_device_add(name, device_name, "disk", props)


def _under_repo_host_mount_devices(cfg: Config) -> dict[str, dict[str, str]]:
    """Device name -> disk properties for each under-repo host_mount."""
    devices: dict[str, dict[str, str]] = {}
    for mount in _under_repo_host_mounts(cfg):
        props: dict[str, str] = {
            "source": str(mount.host),
            "path": mount.container,
        }
        if mount.readonly:
            props["readonly"] = "true"
        devices["host-" + _device_name_from_path(mount.host)] = props
    return devices


# Per-container `host-*` devices `new_container` adds for its own reasons.
_NON_HOST_MOUNT_DEVICES = frozenset({"host-source", "host-repo-rw"})


def reconcile_under_repo_host_mounts(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    local_devices: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Make one container's under-repo host_mount devices match the config.

    `new_container` attaches these once, after the clone; without this an
    entry added, changed or removed later never reaches an existing container,
    not even across a restart — the binds profile excludes them by design.
    Disk devices hotplug, so a running container sees the change at once.

    ``local_devices`` is the instance's own ``devices`` map (from `incus
    list`). A local ``host-*`` disk under the repo dir that no entry wants is
    removed: it is a dropped or moved entry, and left in place it would also
    shadow a same-named device of the binds profile. Returns the device names
    added, replaced or removed.
    """
    wanted = _under_repo_host_mount_devices(cfg)
    changed: list[str] = []
    for device_name, props in wanted.items():
        current = local_devices.get(device_name)
        if current is not None:
            if {k: str(v) for k, v in current.items() if k != "type"} == props:
                continue
            incus.config_device_remove(name, device_name)
        incus.config_device_add(name, device_name, "disk", props)
        changed.append(device_name)
    for device_name, current in local_devices.items():
        if (
            device_name.startswith("host-")
            and device_name not in wanted
            and device_name not in _NON_HOST_MOUNT_DEVICES
            and current.get("type") == "disk"
            and is_under_repo(str(current.get("path", "")), cfg)
        ):
            incus.config_device_remove(name, device_name)
            changed.append(device_name)
    return changed


def _attach_share_local(
    cfg: Config, incus: Incus, name: str, *, repo_dir: str, clone: bool
) -> None:
    """Attach the auto-shared ``<repo>/.local`` dir as a RW disk device.

    No-op unless ``share_local`` is enabled and ``<repo_root>/.local`` exists
    (see ``Config.share_local_mount``). Mount-mode is handled by the caller —
    the ``host-repo-rw`` bind already exposes ``.local`` there.

    Must run AFTER the clone: a profile/early device would pre-create the
    mount target and break ``git clone`` (same constraint as the other
    under-repo mounts). When a clone is present, ``/.local/`` is appended to
    the clone's ``.git/info/exclude`` (idempotently) so the mount doesn't show
    up as untracked in ``jailbee ls`` / ``jailbee git diff``.
    """
    mount = cfg.share_local_mount()
    if mount is None:
        return
    incus.config_device_add(
        name,
        "share-local",
        "disk",
        {"source": str(mount.host), "path": mount.container},
    )
    if clone:
        incus.exec(
            name,
            [
                "bash",
                "-lc",
                "grep -qxF '/.local/' .git/info/exclude 2>/dev/null "
                "|| echo '/.local/' >> .git/info/exclude",
            ],
            uid=cfg.container_user.uid,
            cwd=repo_dir,
        )


def _under_repo_shared_caches(cfg: Config) -> list[tuple[SharedCache, str]]:
    """Return effective shared_caches whose resolved container path is
    under /home/<user>/<container_prefix>/.

    The resolved path (with ``~`` expanded) is returned alongside the
    cache so the caller doesn't repeat the expansion. Pooled entries
    (``cache.pool is not None``) are excluded: they're attached per
    container by `pool.allocate` (see `pool.allocate_startup` in
    `new_container`), and attaching them again here as a plain
    ``shared-<name>`` device would reintroduce the cross-container
    sharing pooling exists to remove. Mirrors the skip in
    `profiles.binds_profile_yaml`.
    """
    home = f"/home/{CONTAINER_USERNAME}"
    result: list[tuple[SharedCache, str]] = []
    for cache in cfg.effective_shared_caches():
        if cache.pool is not None:
            continue
        path = (
            cache.container_path.replace("~", home, 1)
            if cache.container_path.startswith("~")
            else cache.container_path
        )
        if is_under_repo(path, cfg):
            result.append((cache, path))
    return result


def _attach_under_repo_shared_caches(cfg: Config, incus: Incus, name: str) -> None:
    """Attach each under-repo shared_cache as a per-container disk device.

    Mirrors ``_attach_under_repo_host_mounts`` for the shared-cache list.
    Must run AFTER ``git clone``, same reason: profile-level disks would
    pre-create the mount target and break the clone.

    Creates the source path on the host if it doesn't exist yet. Init/apply
    own that lifecycle (and the user-visible "create the empty subdir"
    semantics), but this defensive mkdir lets ``jailbee new`` succeed even on
    upgrades where the user hasn't re-run ``jailbee apply`` yet — Incus
    ``config device add`` validates the source path and fails the create
    otherwise.
    """
    assert cfg.shared_dir is not None  # set by load_config
    shared_root = cfg.shared_dir
    for cache, path in _under_repo_shared_caches(cfg):
        source = shared_root / cache.host_subpath
        source.mkdir(parents=True, exist_ok=True)
        incus.config_device_add(
            name,
            f"shared-{cache.name}",
            "disk",
            {
                "source": str(source),
                "path": path,
            },
        )


def _clone_repo_in_container(
    cfg: Config,
    incus: Incus,
    container: str,
    branch: str,
    *,
    source_branch: str,
    create_new_branch: bool,
    repo_target: str,
    base_branch: str,
    checkout_commit: str | None = None,
) -> None:
    """Clone the repo from /mnt/host-source into ``repo_target``.

    Two modes:

    * **Commit mode** (``checkout_commit`` set): clone without ``--branch``
      and then ``git checkout -B <branch> <checkout_commit>``. This lands
      the working tree at exactly that commit — the host's
      ``refs/remotes/origin/<source_branch>`` tip, or a PR head the caller
      resolved — regardless of what any host branch of that name points at.
      The object is available via the ``--shared`` alternates pointing at
      the host repo's object store, so no network fetch is involved.

    * **Local mode** (``checkout_commit`` is None): clone with
      ``--branch <source_branch>``, which resolves to the host's local
      ``refs/heads/<source_branch>``. If ``create_new_branch`` is True,
      ``git checkout -b <branch>`` afterwards so the working tree ends
      up on the requested (new) branch; otherwise ``source_branch ==
      branch`` and the initial clone already checks it out.

    After the clone, rewrites `origin` to the host repo's real upstream URL
    (so `git push`/`fetch` reach the actual remote when network ACL allows)
    and explicitly sets `branch.<branch>.remote`/`merge` so the first
    `git push` works without `-u`.
    """
    uid = cfg.container_user.uid
    gid = cfg.container_user.gid

    if checkout_commit is not None:
        incus.exec(
            container,
            [
                "git",
                "clone",
                "--shared",
                "/mnt/host-source",
                repo_target,
            ],
            uid=uid,
            gid=gid,
        )
        incus.exec(
            container,
            ["git", "-C", repo_target, "checkout", "-B", branch, checkout_commit],
            uid=uid,
            gid=gid,
        )
    else:
        incus.exec(
            container,
            [
                "git",
                "clone",
                "--shared",
                "--branch",
                source_branch,
                "/mnt/host-source",
                repo_target,
            ],
            uid=uid,
            gid=gid,
        )
        if create_new_branch:
            incus.exec(
                container,
                ["git", "-C", repo_target, "checkout", "-b", branch],
                uid=uid,
                gid=gid,
            )

    _wire_origin_and_tracking(cfg, incus, container, branch, repo_target, uid=uid, gid=gid)

    # Seed the jailbee-managed base ref so `jailbee ls` AHEAD has a stable, fetch-proof
    # comparison point from day one. The container is a `git clone` of the host
    # repo, which carries only the host's local refs/heads/*; the base branch
    # (e.g. a PR's baseRefName) commonly exists on the host *only* as
    # refs/remotes/origin/<base>, so it is absent inside the container. Resolve
    # the base tip on the HOST and update-ref to that raw SHA — the object is
    # reachable through the --shared alternates, so no network fetch is needed.
    # Without this the probe's BASE resolution falls through to
    # origin/<default_branch> and reports AHEAD against the wrong branch.
    base_sha = rev_parse_remote(cfg.repo_root, cfg.upstream_remote, base_branch) or rev_parse(
        cfg.repo_root, f"refs/heads/{base_branch}"
    )
    if base_sha is not None:
        try:
            incus.exec(
                container,
                [
                    "git",
                    "-C",
                    repo_target,
                    "update-ref",
                    f"refs/jailbee/base/{base_branch}",
                    base_sha,
                ],
                uid=uid,
                gid=gid,
            )
        except IncusError:
            pass

    if cfg.new.submodules:
        from jailbee.submodules import (
            init_submodules_in_container,
            transport_submodules_to_container,
        )

        if checkout_commit is not None:
            transport_submodules_to_container(
                cfg,
                incus,
                container,
                repo_dir=repo_target,
                commit=checkout_commit,
                base_commit=base_sha,
                pin_commits=True,
            )
        init_submodules_in_container(
            incus,
            container,
            repo_dir=repo_target,
            uid=uid,
            gid=gid,
            branch=branch,
            base_branch=base_branch,
            preseeded=checkout_commit is not None,
        )


def _wire_origin_and_tracking(
    cfg: Config,
    incus: Incus,
    container: str,
    branch: str,
    repo_target: str,
    *,
    uid: int,
    gid: int,
) -> None:
    """Rewrite `origin` to upstream URL + set `branch.<branch>` tracking config.

    The container's remote is always named `origin`; only the `merge` ref is
    read from the host. See the comment at the tracking write below.

    Origin rewrite is skipped if the host repo has no `origin` remote (the
    in-container clone retains `/mnt/host-source` as origin — fallback).
    Branch tracking mirrors the host repo's config when present; otherwise
    defaults to `origin` + `refs/heads/<branch>` so `git push` Just Works
    once the user toggles loose-mode for the push.
    """
    from jailbee.git import get_branch_tracking, get_remote_url

    upstream = get_remote_url(cfg.repo_root, cfg.upstream_remote)
    if upstream is not None:
        incus.exec(
            container,
            ["git", "-C", repo_target, "remote", "set-url", "origin", upstream],
            uid=uid,
            gid=gid,
        )

    # The remote name is jailbee's own invariant, never the host's: the clone
    # above is `git clone --shared /mnt/host-source`, whose only remote is
    # `origin`. A host that calls its upstream something else would otherwise
    # leave the container tracking a remote that does not exist there. Only
    # `merge` is host-derived — that is a ref name on the shared upstream.
    tracking = get_branch_tracking(cfg.repo_root, branch)
    merge_ref = tracking[1] if tracking is not None else f"refs/heads/{branch}"
    incus.exec(
        container,
        ["git", "-C", repo_target, "config", f"branch.{branch}.remote", "origin"],
        uid=uid,
        gid=gid,
    )
    incus.exec(
        container,
        ["git", "-C", repo_target, "config", f"branch.{branch}.merge", merge_ref],
        uid=uid,
        gid=gid,
    )


def boot_container(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    restart: bool,
    initial_prompt: str | None = None,
    ensure_running: bool = False,
) -> None:
    """Bring a container up, re-attaching GUI sockets in the right order.

    The single boot path behind `jailbee start` (``restart=False``) and
    `jailbee restart` (``restart=True``), foreground and background alike,
    so all four share one ordering.

    Detach happens after a successful stop and *before* the boot so the
    /run/user/<uid>/* socket devices don't race with logind's tmpfs creation
    on next boot, or mutate a container still shutting down. Attach
    happens after the boot returns, by which time PID 1 + logind are
    running. See the runtime_mounts module docstring.

    ``restart=True`` stops a running container through
    `stopping.stop_container` (bounded, diagnosed) and starts it again; a
    stopped one is just started: `jailbee restart` means "ensure running,
    then run autostart".
    ``restart=False`` never reboots — a running container reaching
    `incus start` fails, which is what `jailbee start` should report.
    ``ensure_running=True`` is the host-reboot recovery path: an Incus-restored
    running container gets the same wiring without another start or reboot.
    After boot and attachment, its AHEAD base anchor is caught up forward-only.
    """
    from jailbee.runtime_mounts import (
        attach_runtime_devices,
        detach_runtime_devices,
    )

    if restart:
        from jailbee.stopping import refuse_while_stopping

        refuse_while_stopping(cfg, name)

    if initial_prompt is not None:
        from jailbee import initial_prompt as prompt_file

        # Before anything is touched: a prompt the primary agent cannot take
        # would be written and left `pending`, reopening its window forever.
        prompt_file.validate_prompt_text(initial_prompt)  # PromptError is a ValueError
        from jailbee.orchestration.runner import read_runner

        problem = prompt_file.prompt_problem(cfg, read_runner(incus, name))
        if problem is not None:
            raise ValueError(problem)

    state = "Stopped"
    labels: dict[str, Any] = {}
    for raw in incus.list_containers():
        if raw["name"] == name:
            state = raw.get("status", "Stopped")
            labels = raw.get("config") or {}
            break

    # Create the mounted source before boot; report a failed mkdir ourselves
    # rather than leaving Incus to fail with an opaque disk-device error.
    from jailbee import container_app
    from jailbee.agent_instructions import missing_staging_dirs, sync_global_instructions

    try:
        container_app.stage()
    except Exception as e:
        raise ValueError(f"cannot start: jailbee app staging failed: {e}") from e
    from jailbee.agent_skills import sync_agent_skills

    sync_agent_skills(cfg)
    sync_global_instructions(cfg)
    from jailbee.claude_plugin import stage as stage_claude_plugin

    stage_claude_plugin(cfg)
    missing = missing_staging_dirs(cfg)
    if missing:
        raise ValueError(
            "cannot start: the agent-instructions directory the container mounts is "
            f"missing and could not be created: {', '.join(str(p) for p in missing)}"
        )

    if (restart and state == "Running") or state == "Stopping":
        # Finish shutdown before any device edits (including metadata mounts).
        # No force fallback: this container holds the user's work. Incus.stop
        # also accepts an in-flight stop finishing while it waits out "busy".
        from jailbee.agent_resume import capture

        if state == "Running":
            capture(cfg, incus, name)
        stop_container(incus, name, label=short_name(cfg, name))
        state = "Stopped"

    from jailbee.container_bindings import sync as sync_pr_bindings

    sync_pr_bindings(incus, name, cfg=cfg)
    from jailbee.notification_spool import ensure_mount as ensure_notification_spool

    ensure_notification_spool(incus, name)

    # Idempotent: this is also how a container created before pooling
    # existed acquires its slot.
    from jailbee.pool import allocate_startup

    allocate_startup(cfg, incus, name)

    detach_runtime_devices(cfg, incus, name)
    if ensure_running and state == "Running" and not restart:
        # Device edits may have waited out an external stop operation.
        state = next(
            (
                raw.get("status", "Stopped")
                for raw in incus.list_containers()
                if raw["name"] == name
            ),
            "Stopped",
        )
    if not (ensure_running and state == "Running" and not restart):
        incus.start(name)
    # Clear a failed-refresh guard only after the repaired disk is mounted.
    sync_pr_bindings(incus, name, cfg=cfg)
    attach_runtime_devices(cfg, incus, name)

    # After the start, not before: see `agent_private.attach`. Re-adding the
    # device against the running container is what fixes the mount order of
    # a carve-out nested inside a shared agent mount.
    from jailbee import agent_private

    agent_private.attach(cfg, incus, name)

    # Pick up a host identity change made since the last start. Best-effort:
    # `sync` warns rather than raising.
    from jailbee import git_identity

    git_identity.sync(cfg, incus, name)

    if initial_prompt is not None:
        prompt_file.write_prompt(
            incus,
            name,
            initial_prompt,
            uid=cfg.container_user.uid,
            gid=cfg.container_user.gid,
        )

    # Catch the AHEAD base anchor up with the host branch. Forward-only: nothing
    # moved `refs/heads/<base>` here, and for a base never checked out on the
    # host that ref is often older than the `origin/<base>` the anchor was
    # seeded from — a forced push would inflate AHEAD on every start. See
    # `sync.refresh_container_base`. Best-effort, silent.
    base_branch = labels.get("user.jailbee.base_branch")
    if isinstance(base_branch, str) and base_branch and labels.get("user.jailbee.mode") != "mount":
        from jailbee import sync

        try:
            sync.refresh_container_base(cfg, incus, name, base_branch=base_branch, force=False)
        except Exception:
            pass


def destroy_candidates(
    cfg: Config, incus: Incus, *, stopped: bool, with_git_status: bool
) -> list[ContainerInfo]:
    """List live instances and active creations, never stale bookkeeping rows."""
    from jailbee import background
    from jailbee.container_locks import creation_locked
    from jailbee.remote_ssh.repo_scope import scope_for_session

    if stopped or not scope_for_session().allows(cfg.container_prefix):
        return list_containers(cfg, incus, with_git_status=with_git_status)
    with creation_locked(cfg.container_prefix):
        containers = list_containers(
            cfg, incus, with_git_status=with_git_status, with_background=True
        )
    return [
        c
        for c in containers
        if c.state != "—" or (c.job_kind == background.JOB_CREATE and c.job_live)
    ]


def _job_identity(job: BackgroundJob | None) -> tuple[str, int, int | None, datetime] | None:
    if job is None:
        return None
    return job.container_name, job.pid, job.pid_start, job.started_at


@dataclass(frozen=True)
class DestroyTarget:
    instance: str | None
    job: BackgroundJob | None
    missing: ValueError | None = None

    @property
    def creating(self) -> bool:
        from jailbee import background

        return (
            self.job is not None
            and self.job.op_kind == background.JOB_CREATE
            and self.job.observed_live is True
        )


def inspect_destroy_target(
    cfg: Config, incus: Incus, name: str, *, listed: bool = False
) -> DestroyTarget:
    from jailbee.remote_ssh.repo_scope import scope_for_session

    job = (
        lookup_background_job(cfg, name)
        if scope_for_session().allows(cfg.container_prefix)
        else None
    )
    if listed:
        return DestroyTarget(name, job if job is not None and job.container_name == name else None)
    try:
        resolved = resolve_container_name(cfg, incus, name)
    except ValueError as exc:
        return DestroyTarget(None, job, exc)
    # An exact instance can shadow the short spelling of a different job.
    return DestroyTarget(
        resolved, job if job is not None and job.container_name == resolved else None
    )


def prepare_destroy_target(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    approved: DestroyTarget | None = None,
    listed: bool = False,
) -> tuple[str | None, str | None]:
    """Stop a tracked creation, then return the exact instance and an optional result line."""
    from jailbee import background
    from jailbee.container_locks import creation_locked
    from jailbee.remote_ssh.repo_scope import scope_for_session

    if not scope_for_session().allows(cfg.container_prefix):
        target = inspect_destroy_target(cfg, incus, name, listed=listed)
        return target.instance, None
    with creation_locked(cfg.container_prefix):
        target = inspect_destroy_target(cfg, incus, name, listed=listed)
        if approved is not None and (
            target.instance != approved.instance
            or _job_identity(target.job) != _job_identity(approved.job)
        ):
            # A previously absent instance may now be visible, but only if
            # it is the very creation the user approved stopping.
            if not (
                approved.creating
                and _job_identity(approved.job) == _job_identity(target.job)
                and target.job is not None
                and target.instance == target.job.container_name
            ):
                raise ValueError("Destroy target changed; confirm the new target first")
        job = target.job
        stop_job = (
            job is not None
            and job.op_kind == background.JOB_CREATE
            and (approved is None or approved.instance is not None or approved.creating)
        )

    # The worker can take up to 30 seconds to leave an in-flight Incus call.
    # Other creations must not wait behind that process-wide operation.
    stopped = background.stop_create_worker(job) if stop_job and job is not None else False
    with creation_locked(cfg.container_prefix):
        current = inspect_destroy_target(cfg, incus, name, listed=listed)
        if _job_identity(current.job) not in (_job_identity(job), None) or (
            not stop_job and current.instance != target.instance
        ):
            raise ValueError("Destroy target changed; confirm the new target first")
        resolved = current.instance
        if stop_job and job is not None:
            try:
                remaining = resolve_container_name(cfg, incus, job.container_name)
            except ValueError:
                remaining = None
            resolved = remaining if remaining == job.container_name else None
        if resolved is not None:
            return resolved, None
        if job is not None:
            clear_destroy_job(job)
        if stopped and job is not None:
            return None, f"Stopped creation: {short_name(cfg, job.container_name)}"
        return None, None


def clear_destroy_job(job: BackgroundJob) -> bool:
    """Clear a dead job, but not a replacement that started during destroy."""
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    with Session(get_engine()) as session:
        current = background.get_job(session, job.container_name)
        if current is None or (current.pid, current.started_at) != (job.pid, job.started_at):
            return False
        return background.clear_job(session, job.container_name).cleared


def destroy_container(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    force: bool,
    on_phase: Callable[[str], None] | None = None,
) -> None:
    """Stop (if running), release pooled cache slots, clean refs/jailbee/*, and delete.

    ``on_phase``, if given, is invoked with ``"stopping"`` before
    ``incus.stop`` (only when the container is running) and ``"deleting"``
    before ``incus.delete``. ``on_phase=None`` leaves behaviour unchanged.
    """

    from jailbee.container_locks import locked

    with locked(name):
        _destroy_container_locked(cfg, incus, name, force=force, on_phase=on_phase)


def _destroy_container_locked(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    force: bool,
    on_phase: Callable[[str], None] | None,
) -> None:
    def _phase(label: str) -> None:
        if on_phase is not None:
            on_phase(label)

    if not incus.exists(name):
        raise ValueError(f"Container '{name}' does not exist")

    from jailbee.accounts import groups

    state = "Stopped"
    had_group_override = False
    fork_source: str | None = None
    for raw in incus.list_containers():
        if raw["name"] == name:
            state = raw.get("status", "Stopped")
            # Read while the container still exists: the override lives in a
            # label on the instance itself, gone once it is deleted. Any
            # label at all — a named group or the explicit "no group"
            # marker — counts; only its presence matters here, not its
            # validity (spec §7.2), so this reads the raw config directly
            # rather than through `accounts.groups.container_override` (which
            # also validates and would need a second `incus.config_get`
            # round trip for data already in hand). Both spellings count.
            labels = raw.get("config") or {}
            fork_source = labels.get("user.jailbee.fork_of")
            had_group_override = bool(
                labels.get(groups.GROUP_LABEL) or labels.get(groups.LEGACY_GROUP_LABEL)
            )
            break

    if state == "Running":
        _phase("stopping")
        # The clean shutdown here is a courtesy — `incus delete --force`
        # below would kill the container regardless — so give it a bounded
        # budget and pull the plug if it expires rather than leaving the
        # user's destroy wedged for incusd's ten minutes.
        #
        # show_progress=False: the dashboards call this with an
        # `on_phase` reporter while their own Rich Live display is up.
        stop_container(
            incus,
            name,
            force=force,
            force_fallback=True,
            show_progress=False,
        )

    # Release every pooled cache slot before deleting. Best-effort: a
    # leaked slot is self-healing — pool._reconcile drops the
    # by-container/<name> symlink for a container that no longer exists,
    # so the next allocate/list_slots/prune reclaims it on its own. The
    # cost of swallowing a failure here is a slot that stays marked
    # allocated until the next pool operation; the cost of not
    # swallowing it is a container the user asked to destroy but that
    # never gets deleted.
    #
    # Say so, though: silently swallowing meant a signature mismatch or
    # any other breakage in `release_all` stopped pooling with no
    # user-visible sign at all.
    try:
        from jailbee.pool import release_all

        release_all(cfg, incus, name)
    except Exception as e:
        warn(f"Could not release pooled cache slots for '{name}' (continuing): {e}")

    # Same posture for the per-container agent carve-outs: warn, never block
    # a destroy the user asked for.
    try:
        from jailbee import agent_private

        agent_private.release(cfg, incus, name)
    except Exception as e:
        warn(f"Could not release private agent subpaths for '{name}' (continuing): {e}")

    # Clean refs/jailbee/<short>/* on the host. Best-effort: a failure here
    # (git missing, repo broken) must not block destroy — leftover refs
    # are not visible in `git branch` output, so leakage is cosmetic.
    try:
        from jailbee import git as git_helpers

        short = short_name(cfg, name)
        for ref in git_helpers.list_refs(cfg.repo_root, f"refs/jailbee/{short}/"):
            git_helpers.delete_ref(cfg.repo_root, ref)
        from jailbee.submodules import prune_host_submodule_refs

        prune_host_submodule_refs(cfg, short)
    except Exception as exc:
        warn(f"Could not prune transfer refs for '{name}' (continuing): {exc}")

    # Read while the instance and its job row still exist; see `host_teardown`.
    from jailbee import host_teardown

    teardown = host_teardown.snapshot(incus, name)

    _phase("deleting")
    incus.delete(name, force=force)

    from jailbee import host_resume

    try:
        host_resume.remove(name, destroyed=True)
    except (OSError, ValueError) as exc:
        warn(f"Could not remove resume entry for '{name}' (continuing): {exc}")

    from jailbee import autostart_outcomes

    autostart_outcomes.remove(name)

    if fork_source:
        from jailbee.fork_warm import SNAPSHOT_PREFIX

        try:
            snap = f"{SNAPSHOT_PREFIX}{name}"
            if any(s.get("name") == snap for s in incus.snapshot_list(fork_source)):
                incus.snapshot_delete(fork_source, snap)
        except Exception as exc:
            warn(f"Could not remove warm snapshot for '{name}' (continuing): {exc}")

    # Publication and deletion share the stable name lock, including waiting refreshes.
    try:
        import shutil

        from jailbee.container_bindings import metadata_root

        directory = metadata_root() / name
        if directory.is_symlink():
            directory.unlink()
        elif directory.exists():
            shutil.rmtree(directory)
    except OSError as exc:
        warn(f"Could not remove container metadata for '{name}' (continuing): {exc}")

    # The container had a temporary credential-group override, so the
    # repo's shared config home may still record `oauthAccount` for a login
    # this container was actually using instead. Gated on the override so a
    # repo that never touches `jailbee account group` pays nothing extra.
    # Spec §7.2: "One rule, two call sites — `jb account group use`/`reset`
    # and the destroy path."
    if had_group_override:
        from jailbee.accounts.adapters.claude import CLAUDE, invalidate_identity

        invalidate_identity(CLAUDE.config_home(cfg))

    # After the instance is gone, never before: Incus refuses to delete an
    # ACL still referenced by an instance NIC. The label died with the
    # container; this is the ACL it left behind.
    #
    # Best-effort: the container is already gone at this point, so an ACL
    # deletion failure must not turn a successful destroy into a reported
    # failure. `apply._sweep_orphan_extra_acls` is the safety net that
    # reclaims it later.
    from jailbee import egress_scope

    try:
        egress_scope.drop_container_acl(incus, name)
    except IncusError as e:
        warn(f"Could not remove egress ACL for '{name}' (continuing): {e}")

    # The repo's bridge-level union carried this container's grants into
    # `incusbr0`'s ACL chain; rebuild it now that the container is gone.
    # Best-effort for the same reason as the ACL delete above, and in its own
    # try so a failed delete does not also skip the rebuild — the union is
    # derived from the ACLs that remain, not from the one just dropped.
    try:
        egress_scope.sync_bridge_extras(cfg, incus)
    except IncusError as e:
        warn(f"Could not refresh the bridge egress ACL after destroying '{name}': {e}")

    # Drop any background job tracking row so `jailbee ls` stops showing it.
    # Best-effort: a DB hiccup must not turn a successful destroy into a
    # failure.
    try:
        from sqlmodel import Session

        from jailbee import background
        from jailbee.db import get_engine

        with Session(get_engine()) as session:
            background.delete_job(session, name)
    except Exception:
        pass

    # Job logs, orchestration queue entries and outbox journals of exactly this
    # incarnation. Best-effort: never masks the successful deletion.
    try:
        host_teardown.cleanup(teardown)
    except Exception as exc:
        warn(f"Could not clean up host-side leftovers of '{name}' (continuing): {exc}")


def current_network_mode(
    cfg: Config,
    incus: Incus,
    name: str,
) -> str | None:
    """Return the container's current network mode ('strict'/'loose').

    Returns ``None`` if the container has no recognised jailbee-managed net
    profile attached (e.g. brand-new container before init, or user-
    customised profiles).
    """
    from jailbee.network_generation import generation_of

    names = profile_names(cfg)
    mode_by_profile = {v: k for k, v in names.net_by_mode.items()}
    for raw in incus.list_containers():
        if raw["name"] == name:
            if generation_of(cfg, raw) == "work":
                from jailbee.work_mode import work_mode_state

                mode, agrees = work_mode_state(cfg, raw, incus)
                if not agrees:
                    warn_plain(
                        f"Network mode mismatch for '{name}' (work marker and eth0 ACL disagree); "
                        "treating it as strict until reconciled."
                    )
                return mode
            for p in raw["profiles"]:
                if p in mode_by_profile:
                    return mode_by_profile[p]
            return None
    return None


def switch_network(
    cfg: Config,
    incus: Incus,
    name: str,
    mode: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
) -> None:
    """Replace the container's network profile with <repo>-net-<mode>.

    `mirror_endpoint=(ip, port)` is forwarded to ``hosts.sync_hosts`` in
    both directions, so the jailbee-registry-mirror.incus row stays pinned
    in /etc/hosts (the mirror lives on jailbee-loose, whose dnsmasq is the
    only one with its record).
    """
    names = profile_names(cfg)
    if mode not in names.net_by_mode:
        raise ValueError(f"Unknown network mode: {mode}")

    from jailbee.network_generation import generation_of

    raw = next((item for item in incus.list_containers() if item.get("name") == name), None)
    if raw is None:
        raise ValueError(f"Container '{name}' not found")
    if generation_of(cfg, raw) == "work":
        from jailbee.work_mode import switch_work_network

        if mode not in ("strict", "loose"):
            raise ValueError(f"Unknown network mode: {mode}")
        switch_work_network(
            cfg,
            incus,
            name,
            cast(Literal["strict", "loose"], mode),
            mirror_endpoint=mirror_endpoint,
        )
        return

    target_profile = names.net_by_mode[mode]
    own_net_profiles = set(names.net_by_mode.values())
    new_profiles: list[str] = []
    found_net = False
    for raw in incus.list_containers():
        if raw["name"] == name:
            for p in raw["profiles"]:
                if p in own_net_profiles:
                    new_profiles.append(target_profile)
                    found_net = True
                else:
                    new_profiles.append(p)
            break
    else:
        raise ValueError(f"Container '{name}' not found")

    if not found_net:
        raise ValueError(f"Container '{name}' has no network profile attached — cannot switch.")

    incus.profile_assign(name, new_profiles)

    # Re-materialise the container's own egress ACL for the new mode. This
    # MUST run on every switch: `apply_container_acl` owns the local `eth0`
    # override, and a local device shadows whichever net profile was just
    # assigned — leaving a strict override in place would pin a "loose"
    # container to incusbr0 with the allowlist still enforced.
    from jailbee import egress_scope

    egress_scope.apply_container_acl(cfg, incus, name, mode=mode)

    # Keep /etc/hosts in sync with the new profile. Strict mode pins
    # allowlisted hostnames so the container sees the same IPs the ACL
    # enforces; loose restores normal DNS resolution but keeps the mirror.
    from jailbee.hosts import sync_hosts

    sync_hosts(cfg, incus, name, mode, mirror_endpoint=mirror_endpoint)

    # Last, with the new mode: the profile and ACL switch above have landed,
    # so the proxy rules and environment now match the container's real mode.
    from jailbee import egress_proxy

    egress_proxy.sync_container(cfg, incus, name, mode)


@dataclass(frozen=True)
class ResolvedContainer:
    """A resolved container name plus how it was chosen.

    ``auto_selected`` is True only when the caller passed no name *and* the
    picker never ran — i.e. jailbee silently settled on the single candidate. That
    is the case the bridge commands confirm before mutating anything, because
    nothing on screen told the user which container (or which branch) they were
    about to hit.
    """

    name: str
    auto_selected: bool


def resolve_container_for_interactive_detailed(
    cfg: Config,
    incus: Incus,
    name: str | None,
    *,
    picker: Callable[[list[ContainerInfo]], str | None] | None = None,
    is_interactive: Callable[[], bool] | None = None,
    with_background: bool = False,
    always_prompt: bool = False,
) -> ResolvedContainer:
    """Resolve a container name, reporting whether jailbee chose it unprompted.

    Same behaviour as :func:`resolve_container_for_interactive` — that is now a
    thin wrapper — plus the ``auto_selected`` flag callers need to decide
    whether to confirm the operation.

    When ``with_background`` is set, a named lookup that finds no live
    container falls back to an in-flight ``jailbee new --background`` op of the
    same name, and the picker includes in-flight-only rows.

    No containers, or several off a TTY, raise ``prompting.MissingValue``
    (exit 2); a cancelled picker raises ``prompting.Cancelled``. A single
    container is taken with a ``Using container <short>`` note on stderr.

    ``always_prompt`` marks the choice destructive: the picker runs even for
    a single candidate, and off a TTY that single candidate is a
    ``MissingValue`` too — a script must name the target of a destructive
    action. Used by commands that mutate something and therefore show the
    user their target rather than settling on one silently.
    """
    from jailbee import prompting

    interactive = is_interactive if is_interactive is not None else prompting.is_interactive

    if name is not None:
        try:
            return ResolvedContainer(
                name=resolve_container_name(cfg, incus, name), auto_selected=False
            )
        except ValueError:
            if with_background:
                row = lookup_background_job(cfg, name)
                if row is not None:
                    return ResolvedContainer(name=row.container_name, auto_selected=False)
            raise

    containers = list_containers(cfg, incus, with_git_status=True, with_background=with_background)
    by_name = {c.name: c for c in containers}
    answers: list[bool] = []

    def tty() -> bool:
        # Asked at most once, and only when a choice may need a terminal.
        if not answers:
            answers.append(interactive())
        return answers[0]

    from jailbee.tui import container_options, pick_container

    asks = always_prompt and tty()
    chosen = prompting.choose_one(
        "container",
        container_options(containers),
        question="Select a container:",
        destructive=always_prompt,
        empty_reason=f"no managed containers found for repo '{cfg.container_prefix}'",
        picker=lambda _opts: (picker or pick_container)(list(by_name.values())),
        is_interactive=tty,
    )
    return ResolvedContainer(name=chosen, auto_selected=len(containers) == 1 and not asks)


def resolve_container_for_interactive(
    cfg: Config,
    incus: Incus,
    name: str | None,
    *,
    picker: Callable[[list[ContainerInfo]], str | None] | None = None,
    is_interactive: Callable[[], bool] | None = None,
    with_background: bool = False,
    always_prompt: bool = False,
) -> str:
    """Resolve a container name; auto-pick or prompt if name is omitted.

    Thin wrapper over :func:`resolve_container_for_interactive_detailed` for the
    callers that do not care how the container was chosen.
    """
    return resolve_container_for_interactive_detailed(
        cfg,
        incus,
        name,
        picker=picker,
        is_interactive=is_interactive,
        with_background=with_background,
        always_prompt=always_prompt,
    ).name


def _format_bytes(num: int) -> str:
    """Compact binary size: 4_000_000_000 -> '3.7G', 0 -> '0B'."""
    size = float(num)
    units = ("B", "K", "M", "G", "T", "P")
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{int(size)}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024.0
    return f"{size:.1f}P"  # unreachable; satisfies type checker


def format_duration_short(delta: timedelta) -> str:
    """Render a duration compactly: ``4h``, ``3h 59m``, ``12m``, ``45s``.

    Truncates rather than rounds (a 2m30s remainder reads ``2m``), and clamps
    a non-positive delta to ``0s``. Public because `jailbee.dashboard.format` and
    `cli.py` render the same loose TTL.
    """
    total = max(0, int(delta.total_seconds()))
    if total < 60:
        return f"{total}s"
    minutes = total // 60
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


def format_duration_coarse(delta: timedelta) -> str:
    """Render a duration as its largest unit only: ``30h``, ``12m``, ``45s``.

    For a column where the order of magnitude is the information; truncates,
    and clamps a non-positive delta to ``0s``.
    """
    total = max(0, int(delta.total_seconds()))
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m"
    return f"{total // 3600}h"


AGENT_COMPACT_MAX_CELLS = 24
"""Widest the dashboard lets the `agent_compact` cell grow before it abbreviates."""

_AGENT_GLYPHS: dict[str, tuple[str, str | None]] = {
    "waiting": ("◆", "yellow"),
    "busy": ("●", "green"),
    "shell": ("◐", "cyan"),
    "idle": ("○", "dim"),
}
"""The `agent_compact` mark and Rich style per known state."""
_AGENT_ERROR_GLYPH: tuple[str, str] = ("✖", "red")
"""The mark of any `error:<kind>` state, followed by the kind."""


@dataclass(frozen=True)
class AgentCompactMark:
    """One urgency-ordered session mark, independent of rendering and cell width."""

    state: str
    stamp: datetime | None
    colour: str | None
    emphasized: bool
    cache: CacheState | None = None
    """The session's prompt-cache state (`dashboard.prompt_cache`); dashboards only."""


_CACHE_MARKERS: dict[str, tuple[str, str]] = {
    "cooling": ("⧗", "dark_orange"),
    "cold": ("❆", "dim blue"),
}
"""The `agent_compact` marker and Rich style per prompt-cache state; warm has none."""


def is_recent_idle(state: str, stamp: datetime | None, now: datetime, window: timedelta) -> bool:
    """The bright-idle rule: an idle session whose age is younger than `window`."""
    return state == "idle" and stamp is not None and timedelta(0) <= now - stamp < window


def agent_compact_marks(
    statuses: Sequence[AgentSummary],
    now: datetime,
    *,
    recent_idle: timedelta | None = None,
    recent_idle_style: str = "bold bright_white",
    activity_age: bool = False,
) -> list[AgentCompactMark]:
    """Resolve session freshness and emphasis once for every dashboard frontend."""
    from jailbee.agent_status import ERROR_PREFIX, rank_key
    from jailbee.dashboard.prompt_cache import session_cache

    marks: list[AgentCompactMark] = []
    for summary in statuses:
        # Old snapshots carry no per-session marks: `count` stands in for them.
        entries = [(m.state, m.since) for m in summary.sessions] or [(summary.state, None)] * max(
            summary.count, 1
        )
        caches = [
            reading.state if activity_age and (reading := session_cache(m, now)) else None
            for m in summary.sessions
        ] or [None] * len(entries)
        activity = summary.activity
        event = activity.last_event_at if activity is not None else None
        event_state = activity.state if activity is not None else None
        # Activity belongs to the latest-event session, not necessarily the
        # most urgent one. Legacy activity without a state belongs to the first.
        event_index = next(
            (i for i, (state, _) in enumerate(entries) if event_state in (None, state)), None
        )
        for i, (state, stamp) in enumerate(entries):
            if activity_age and event is not None and i == event_index:
                stamp = event
            elif i == 0 and stamp is None and not activity_age:
                stamp = summary.since
            colour = _AGENT_GLYPHS.get(state, ("?", None))[1]
            emphasized = state in ("waiting", "busy", "shell") or state.startswith(ERROR_PREFIX)
            if state.startswith(ERROR_PREFIX):
                colour = _AGENT_ERROR_GLYPH[1]
            if recent_idle is not None and is_recent_idle(state, stamp, now, recent_idle):
                colour = recent_idle_style
                emphasized = True
            marks.append(AgentCompactMark(state, stamp, colour, emphasized, caches[i]))
    marks.sort(key=lambda mark: rank_key(mark.state, mark.stamp))
    return marks


def agent_compact_is_active(
    statuses: Sequence[AgentSummary], now: datetime, *, recent_idle: timedelta
) -> bool:
    """Whether any session has activity emphasis, regardless of the rendered width."""
    return any(
        mark.emphasized
        for mark in agent_compact_marks(statuses, now, recent_idle=recent_idle, activity_age=True)
    )


def agent_compact_cell(
    statuses: Sequence[AgentSummary],
    now: datetime,
    *,
    recent_idle: timedelta | None = None,
    recent_idle_style: str = "bold bright_white",
    activity_age: bool = False,
    max_cells: int | None = None,
) -> str:
    """The `agent_compact` cell: one glyph per live session.

    Sessions of every agent are ordered by urgency; only the first of each
    state carries a coarse age (its own, the others are bare glyphs). When the result is wider
    than ``max_cells`` it falls back to bare glyphs, and past that to as many
    glyphs as fit followed by ``+N`` for the rest.

    ``activity_age`` selects the latest real event for dashboard freshness;
    the default preserves `jailbee ls`'s state duration. Unknown event ages
    never fall back to state duration.

    ``recent_idle`` highlights an ``idle`` agent whose displayed age is younger
    than that window in ``recent_idle_style`` instead of dim. ``None`` — what
    `jailbee ls` passes — keeps every idle agent dim.
    """
    if not statuses:
        return "[dim]—[/dim]"

    from jailbee.agent_status import ERROR_PREFIX

    def glyph_of(mark: AgentCompactMark, *, with_age: bool = False) -> str:
        state, age_from, colour = mark.state, mark.stamp, mark.colour
        glyph = _AGENT_GLYPHS.get(state, ("?", None))[0]
        text = glyph
        if state.startswith(ERROR_PREFIX):
            glyph = _AGENT_ERROR_GLYPH[0]
            text = f"{glyph} {escape(state.removeprefix(ERROR_PREFIX))}"
        elif state not in _AGENT_GLYPHS:
            # The state is raw text from a file the container wrote.
            text += f" {escape(state)}"
        if with_age and age_from is not None and age_from <= now:
            age = now - age_from
            text += f" {format_duration_coarse(age)}"
        text = f"[{colour}]{text}[/{colour}]" if colour else text
        if mark.cache in _CACHE_MARKERS:
            marker, style = _CACHE_MARKERS[mark.cache]
            text += f"[{style}]{marker}[/{style}]"
        return text

    # One urgency-ordered list over every agent's sessions, so truncation drops
    # the least urgent session whichever agent owns it.
    marks = agent_compact_marks(
        statuses,
        now,
        recent_idle=recent_idle,
        recent_idle_style=recent_idle_style,
        activity_age=activity_age,
    )
    glyphs = [glyph_of(mark) for mark in marks]
    full: list[str] = []
    seen: set[str] = set()
    for mark in marks:
        full.append(glyph_of(mark, with_age=mark.state not in seen))
        seen.add(mark.state)
    cell = " ".join(full)
    if max_cells is None or Text.from_markup(cell).cell_len <= max_cells:
        return cell
    plain = " ".join(glyphs)
    if Text.from_markup(plain).cell_len <= max_cells:
        return plain
    for keep in range(len(glyphs) - 1, -1, -1):
        shown = " ".join([*glyphs[:keep], f"+{len(glyphs) - keep}"])
        if Text.from_markup(shown).cell_len <= max_cells:
            return shown
    # Even a bare `+N` does not fit: the column is narrower than any useful
    # answer, so the count wins over the width.
    return f"+{len(glyphs)}"


def repo_has_submodules(cfg: Config) -> bool:
    """True iff the repo declares submodules (a ``.gitmodules`` file exists)."""
    return (cfg.repo_root / ".gitmodules").exists()


def _sub_stat_str(ins: int | None, dels: int | None) -> str:
    """Render an ``(ins, del)`` pair as the table shows it."""
    if ins is None or dels is None:
        return "?"
    if ins == 0 and dels == 0:
        return "clean"
    return f"+{ins} -{dels}"


def _sub_count_str(count: int | None) -> str:
    """Render a submodule commit count, preserving unknown probe results."""
    if count is None:
        return "?"
    return str(count) if count else ""


def submodule_sub_rows(
    c: ContainerInfo, *, containers: Sequence[ContainerInfo] = ()
) -> list[dict[str, str]]:
    """Continuation rows (one per changed submodule) for ``jailbee ls``.

    Keys match the ``ls`` field names (``name``/``wt``/``target_diff``/
    ``ahead_count``/``behind_count``); other columns render blank. Returns ``[]`` when the
    container has no git status or no submodule changes.
    """
    if c.git_status is None:
        return []
    rows: list[dict[str, str]] = []
    widths = _sync_count_widths(containers or (c,), show_submodules=True)
    for s in c.git_status.submodules:
        rows.append(
            {
                "sync": _sync_comparison(
                    "",
                    "?" if s.ahead_commits is None else str(s.ahead_commits),
                    "?" if s.behind_commits is None else str(s.behind_commits),
                    _sub_stat_str(s.target_ins, s.target_del),
                    widths,
                ),
                "name": f"  └ {s.path}",
                "wt": _sub_stat_str(s.wt_ins, s.wt_del),
                "target_diff": _sub_stat_str(s.target_ins, s.target_del),
                "ahead_count": _sub_count_str(s.ahead_commits),
                "behind_count": _sub_count_str(s.behind_commits),
            }
        )
    return rows


def tracking_warning(c: ContainerInfo) -> str | None:
    """What is wrong with the container's fetched target, or None.

    The text names the remote-tracking ref but not the repository: the
    container's own card or panel already says which repo it is in.
    """
    status = c.git_status
    if status is None or status.tracking_relation not in ("tracking-ahead", "diverged"):
        return None
    upstream = status.upstream_ref or "tracking ref"
    if status.tracking_relation == "tracking-ahead":
        return f"local target behind fetched {upstream}"
    return f"local target diverged from fetched {upstream}"


def tracking_findings(containers: Sequence[ContainerInfo]) -> list[tuple[str, str, str]]:
    """``(repo, base, warning)`` once per affected repository and base, never per container."""
    seen: set[tuple[str | None, str | None]] = set()
    found: list[tuple[str, str, str]] = []
    for c in containers:
        warning = tracking_warning(c)
        key = (c.repo, c.base_branch)
        if warning is None or key in seen:
            continue
        seen.add(key)
        found.append((c.repo or "repo", c.base_branch or "?", warning))
    return found


def tracking_notices(containers: Sequence[ContainerInfo]) -> list[str]:
    """``tracking_findings`` as the lines ``jailbee ls`` prints."""
    return [f"{repo}/{base}: {warning}" for repo, base, warning in tracking_findings(containers)]


# Leads an orchestrator's NAME cell (helm: it steers its children).
ORCHESTRATOR_GLYPH = "⎈"
# The dashboard's NAME column, tree indent and glyph included, never grows past
# this many cells; a longer name ends in an ellipsis.
NAME_MAX_WIDTH = 20

# Rich style per `git_status.merge_label` kind. Module-level because it is a
# constant with no dependency on `ls_field_specs`' arguments — rebuilding it per
# call bought nothing, and at function scope the `_UPPER` name (this module's
# convention for constants, cf. `_SUBSEC_RE`) is a ruff N806 violation.
_MERGE_KIND_STYLE: dict[str, str] = {
    "none": "dim",
    "ok": "dim",
    "predicted": "red",
    "active": "red",
    "unknown": "yellow",
}


LS_FIT_DROP_ORDER: tuple[str, ...] = (
    "created",
    "group",
    "children",
    "role",
    "inbox",
    "mounts",
    "ttl",
    "mode",
    "issues",
    "network",
    "outbox",
    "target_diff",
    "base",
    "conflict",
    "behind_count",
    "ahead_count",
    "sync",
    "pr",
    "wt",
    "job",
    "repo",
    "state",
)


def sync_marker(status: GitStatus | None) -> str:
    """The leading SYNC marker for a non-host target.

    ``pr``: the cell compares with the PR head. ``pr?`` (yellow): a PR-bound
    container whose PR head the host has not fetched, compared with the host
    branch instead. ``⑂``: an orchestrated child compared with its orchestrator;
    ``⑂?`` (yellow): its orchestrator is stopped, missing or not yet seen, so the
    host branch stands in. Empty for the host branch, so plain rows are
    unchanged.
    """
    target = status.sync_target if status is not None else None
    if target is None:
        return ""
    if target.kind == "pr":
        return "[dim]pr[/dim]"
    if target.kind == "parent":
        return "[dim]⑂[/dim]"
    if target.fallback:
        return "[yellow]⑂?[/yellow]" if target.parent is not None else "[yellow]pr?[/yellow]"
    return ""


def plain_sync_marker(status: GitStatus | None) -> str:
    """:func:`sync_marker` without markup, for plain-text surfaces."""
    return re.sub(r"\[/?[a-z]+\]", "", sync_marker(status))


_BEHIND_ATTRS = ("behind_count", "host_behind_count")

SYNC_FIELDS = ("sync", "target_diff", "ahead_count", "behind_count", "conflict")
"""The columns that compare with the sync target (only SYNC carries a marker)."""


def sync_target_text(status: GitStatus | None, *, hidden_parent: bool = False) -> str:
    """What the sync columns compare with, as one plain sentence.

    ``hidden_parent`` is for a reader who may not know the orchestrator's name.
    """
    target = status.sync_target if status is not None else None
    if target is None:
        return "vs the host branch"
    if target.kind == "pr":
        return f"vs {target.label} head"
    if target.kind == "parent":
        return "vs hidden orchestrator" if hidden_parent else f"vs orchestrator {target.label}"
    orchestrator = "hidden orchestrator" if hidden_parent else f"orchestrator {target.parent}"
    if target.fallback and target.parent is not None and target.parent_unknown:
        return f"vs host branch {target.label} ({orchestrator} head unknown outside the dashboard)"
    if target.fallback and target.parent is not None:
        return f"vs host branch {target.label} ({orchestrator} not running or not seen yet)"
    if target.fallback:
        return f"vs host branch {target.label} (PR head not fetched)"
    return f"vs host branch {target.label}"


def _sync_count_widths(
    containers: Sequence[ContainerInfo], *, show_submodules: bool = False
) -> tuple[int, int]:
    ahead = ["0"]
    behind = ["0"]
    for c in containers:
        if c.git_status is None:
            continue
        ahead.append(c.git_status.ahead_count)
        behind.append(c.git_status.behind_count)
        if show_submodules:
            for sub in c.git_status.submodules:
                ahead.append("?" if sub.ahead_commits is None else str(sub.ahead_commits))
                behind.append("?" if sub.behind_commits is None else str(sub.behind_commits))
    return (
        max(Text(v).cell_len for v in ahead),
        max(Text(v).cell_len for v in behind),
    )


_SYNC_DIFF_RE = re.compile(r"^\+(\d+) -(\d+)$")
_SYNC_ARROW_STYLE = {"↑": "cyan", "↓": "yellow"}


def _sync_count_segment(arrow: str, value: str, width: int) -> str:
    """One aligned ``↑``/``↓`` count; colour wraps arrow, padding and number.

    Padding stays inside the markup so the plain text, and so the cell width,
    is the same as without colour. Unknown values keep their own markup.
    """
    plain = Text.from_markup(value).plain
    segment = f"{arrow}{' ' * max(0, width - Text(plain).cell_len)}{value}"
    if plain == "0":
        return f"[dim]{arrow}{' ' * max(0, width - 1)}0[/dim]"
    if plain.isdigit():
        style = _SYNC_ARROW_STYLE[arrow]
        return f"[{style}]{segment}[/{style}]"
    return segment


def _sync_diff(diff: str) -> str:
    """Colour ``+N -M`` (green insertions, red deletions, zeros dim)."""
    if diff == "clean":
        return "[dim]clean[/dim]"
    match = _SYNC_DIFF_RE.match(diff)
    if match is None:
        return diff
    parts = []
    for sign, count, style in (("+", match[1], "green"), ("-", match[2], "red")):
        style = "dim" if int(count) == 0 else style
        parts.append(f"[{style}]{sign}{count}[/{style}]")
    return " ".join(parts)


def _sync_comparison(
    marker: str, ahead: str, behind: str, diff: str, widths: tuple[int, int]
) -> str:
    marker_width = max(Text(m).cell_len for m in ("pr", "pr?", "⑂", "⑂?"))
    parts = [marker + " " * (marker_width - Text.from_markup(marker).cell_len)]
    for arrow, value, width in zip(("↑", "↓"), (ahead, behind), widths, strict=True):
        parts.append(_sync_count_segment(arrow, value, width))
    return " ".join((*parts, _sync_diff(diff)))


def ls_field_specs(
    *,
    now: datetime,
    all_repos: bool = False,
    show_submodules: bool = False,
    containers: Sequence[ContainerInfo] = (),
) -> list[table_format.FieldSpec[ContainerInfo]]:
    """Build the FieldSpec list for ``jailbee ls``.

    ``all_repos`` flips the REPO column on by default; users can also
    request it explicitly via ``--fields``.
    """

    def _ttl_cell(c: ContainerInfo) -> str:
        if c.network != "loose":
            return ""
        if c.loose_until is None:
            return "—"
        return format_duration_short(c.loose_until - now)

    def _mount_rest(c: ContainerInfo, kind: str) -> str:
        until = c.mount_until.get(kind)
        return "∞" if until is None else format_duration_short(until - now).replace(" ", "")

    def _mounts_cell(c: ContainerInfo) -> str:
        return ", ".join(f"{k} {_mount_rest(c, k)}" for k in c.optional_mounts)

    def _mounts_key(c: ContainerInfo) -> table_format.SortKey | None:
        if not c.optional_mounts:
            return None
        ends = [c.mount_until.get(k) for k in c.optional_mounts]
        if any(e is None for e in ends):
            return (float("inf"),)
        return (max((e - now).total_seconds() for e in ends if e is not None),)

    def _ttl_json(c: ContainerInfo) -> int | None:
        if c.network != "loose" or c.loose_until is None:
            return None
        delta = c.loose_until - now
        return max(0, int(delta.total_seconds() // 60))

    def _git_cell(attr: str, zero_dim: bool = False) -> Callable[[ContainerInfo], str]:
        def value(c: ContainerInfo) -> str:
            if c.git_status is None:
                return "[dim]—[/dim]"
            v: str = getattr(c.git_status, attr)
            if v == "clean":
                return "[dim]clean[/dim]"
            if v == "?":
                return "[yellow]?[/yellow]"
            if zero_dim and v == "0":
                return "[dim]0[/dim]"
            if attr in _BEHIND_ATTRS and v == BEHIND_UNKNOWN:
                return "[yellow]↓•[/yellow]"
            return v

        return value

    def _count_cell(c: ContainerInfo, attr: str) -> str:
        value = _git_cell(attr, zero_dim=True)(c)
        # The combined cell supplies the arrow, including for a missing target.
        return value.replace("↓•", "•")

    count_widths = _sync_count_widths(containers, show_submodules=show_submodules)

    def _sync_cell(c: ContainerInfo) -> str:
        if c.git_status is None:
            return "[dim]—[/dim]"
        return _sync_comparison(
            sync_marker(c.git_status),
            _count_cell(c, "ahead_count"),
            _count_cell(c, "behind_count"),
            _git_cell("target_diff")(c),
            count_widths,
        )

    def _git_json(attr: str) -> Callable[[ContainerInfo], str | None]:
        def get(c: ContainerInfo) -> str | None:
            if c.git_status is None:
                return None
            v: str = getattr(c.git_status, attr)
            return _json_count(v) if attr in _BEHIND_ATTRS else v

        return get

    def _conflict_cell(c: ContainerInfo) -> str:
        text, kind = merge_label(c.git_status)
        style = _MERGE_KIND_STYLE[kind]
        return f"[{style}]{text}[/{style}]"

    def _git_status_json(c: ContainerInfo) -> dict[str, object] | None:
        if c.git_status is None:
            return None
        payload: dict[str, object] = {
            "wt": c.git_status.wt,
            "target_diff": c.git_status.target_diff,
            "ahead_count": c.git_status.ahead_count,
            "behind_count": _json_count(c.git_status.behind_count),
            "base_sha": c.git_status.base_sha,
            "base_source": c.git_status.base_source,
            "tracking_relation": c.git_status.tracking_relation,
            "upstream_ref": c.git_status.upstream_ref,
            "conflict": c.git_status.conflict,
            "head_sha": c.git_status.head_sha,
            "remote_contained": c.git_status.remote_contained,
            "local_diff": c.git_status.local_diff,
            "local_count": c.git_status.local_count,
            "in_progress": c.git_status.in_progress,
            "unmerged": c.git_status.unmerged,
            "sync_target": (
                asdict(c.git_status.sync_target) if c.git_status.sync_target is not None else None
            ),
            "host_ahead_count": c.git_status.host_ahead_count,
            "host_behind_count": _json_count(c.git_status.host_behind_count),
        }
        if show_submodules:
            payload["submodules"] = [
                {
                    "path": s.path,
                    "target_ins": s.target_ins,
                    "target_del": s.target_del,
                    "ahead_commits": s.ahead_commits,
                    "behind_commits": s.behind_commits,
                    "wt_ins": s.wt_ins,
                    "wt_del": s.wt_del,
                    "status": s.status,
                }
                for s in c.git_status.submodules
            ]
        return payload

    def _job_dead(c: ContainerInfo) -> bool:
        """True when nothing is progressing for this row's job.

        Kept separate from the label text: `background.job_label` can now
        render a live `destroy`-kind job in `starting` as `"destroying"`, so
        `label != phase` is no longer a valid deadness test — this uses
        `background.clearable` instead (falling back to bare terminal-phase
        membership for a pid-less row, which is only reachable from a
        hand-built ContainerInfo; every populated row has a non-null pid).
        """
        from jailbee import background

        assert c.job_phase is not None
        if c.job_pid is None:
            return c.job_phase in background.TERMINAL_PHASES
        return background.clearable(c.job_phase, c.job_pid, live=c.job_live)

    def _job_cell(c: ContainerInfo) -> str:
        from jailbee import background

        if c.job_phase is None:
            return ""
        label = background.job_label_or_empty(
            c.job_phase, c.job_pid, kind=c.job_kind, live=c.job_live
        )
        if _job_dead(c):
            return f"[red]{label}[/red]"
        return f"[yellow]{label}[/yellow]"

    def _job_json(c: ContainerInfo) -> str | None:
        from jailbee import background

        if c.job_phase is None:
            return None
        return background.job_label_or_empty(
            c.job_phase, c.job_pid, kind=c.job_kind, live=c.job_live
        )

    def _created_cell(c: ContainerInfo) -> str:
        if c.created_at is None:
            return "[dim]—[/dim]"
        return c.created_at.astimezone().strftime("%Y-%m-%d %H:%M")

    def _memory_limit_cell(c: ContainerInfo) -> str:
        if not c.memory_limit:
            return "-"
        return c.memory_limit + ("*" if c.memory_override else "")

    def _mem_cell(c: ContainerInfo) -> str:
        if c.state != "Running" or c.memory_usage is None:
            return _memory_limit_cell(c) if c.memory_limit else "[dim]—[/dim]"
        used = _format_bytes(c.memory_usage)
        return f"{used} / {_memory_limit_cell(c)}" if c.memory_limit else used

    def _mem_used(c: ContainerInfo) -> int | None:
        return c.memory_usage if c.state == "Running" else None

    def _mem_used_cell(c: ContainerInfo) -> str:
        used = _mem_used(c)
        return "[dim]—[/dim]" if used is None else _format_bytes(used)

    def _mem_pct(c: ContainerInfo) -> int | None:
        used = _mem_used(c)
        limit = _parse_memory_limit(c.memory_limit)
        if used is None or limit is None:
            return None
        return round(used / limit * 100)

    def _mem_pct_cell(c: ContainerInfo) -> str:
        pct = _mem_pct(c)
        return "[dim]—[/dim]" if pct is None else f"{pct}%"

    def _cpu_cell(c: ContainerInfo) -> str:
        if c.cpu_percent is None:
            return "[dim]—[/dim]"
        cores = _parse_cpu_limit(c.cpu_limit)
        shown = f"{c.cpu_percent:.0f}%"
        return shown if cores is None else f"{shown}[dim]·{cores}[/dim]"

    def _doing_cell(c: ContainerInfo) -> str:
        if not c.activity:
            return "[dim]—[/dim]"
        names = [
            p.comm if p.count == 1 else f"{p.comm} x{p.count}" for p in c.activity[:DOING_MAX_NAMES]
        ]
        hidden = len(c.activity) - len(names)
        if hidden > 0:
            names.append(f"[dim]+{hidden}[/dim]")
        return ", ".join(names)

    def _context_key(c: ContainerInfo) -> table_format.SortKey | None:
        mark = agent_status.fullest_context(c.agent_status)
        if mark is None or mark.context_tokens is None:
            return None
        if mark.context_window:
            return (1, mark.context_tokens / mark.context_window)
        return (0, mark.context_tokens)

    def _context_cell(c: ContainerInfo) -> str:
        mark = agent_status.fullest_context(c.agent_status)
        if mark is None or mark.context_tokens is None:
            return "[dim]—[/dim]"
        tokens, window = mark.context_tokens, mark.context_window
        if window:
            # Rounded down, like `ContextJudgment.percent`: never claims a limit early.
            return f"{tokens * 100 // window}%"
        if tokens < 1_000:
            return str(tokens)
        scale, unit = (1_000, "k") if tokens < 1_000_000 else (1_000_000, "M")
        digits = 10 if tokens < 10 * scale else 1
        return f"{tokens * digits // scale / digits:g}{unit}"

    def _agent_text(s: AgentSummary) -> str:
        text = f"{s.agent}: {s.state}"
        if s.since is not None and s.since <= now:
            text += f" {format_duration_short(now - s.since)}"
        if s.count > 1:
            text += f"·{s.count}"
        # The state is raw text from a file the container wrote.
        text = escape(text)
        if s.state.startswith(agent_status.ERROR_PREFIX):
            return f"[red]{text}[/red]"
        return f"[yellow]{text}[/yellow]" if s.state == "waiting" else text

    def _agent_cell(c: ContainerInfo) -> str:
        if not c.agent_status:
            return "[dim]—[/dim]"
        return ", ".join(_agent_text(s) for s in c.agent_status)

    def _agent_json(c: ContainerInfo) -> list[dict[str, object]]:
        return [
            {
                "agent": s.agent,
                "state": s.state,
                "since": s.since.isoformat() if s.since is not None else None,
                "waiting_for": s.waiting_for,
                "count": s.count,
                "error": _api_error_json(s),
            }
            for s in c.agent_status
        ]

    def _api_error_json(s: AgentSummary) -> dict[str, object] | None:
        error = s.activity.api_error if s.activity is not None else None
        if error is None:
            return None
        return {
            "kind": error.kind,
            "at": error.at.isoformat() if error.at is not None else None,
            "detail": error.detail,
            "resets_at": error.resets_at.isoformat() if error.resets_at is not None else None,
        }

    def _pending_pr_actions(c: ContainerInfo) -> int:
        # The row's own store count is fresh every tick; the probe's copy is
        # carried forward between git ticks, so it is only the fallback.
        if c.outbox_pr is not None:
            return c.outbox_pr
        return (c.git_status.pending_pr_actions or 0) if c.git_status else 0

    def _pr_cell(c: ContainerInfo) -> str:
        # "✉N" = N manifests waiting in the container's PR outbox. Shown even
        # with no PR label: a container can hold a description for a PR
        # `jailbee pr` has not opened yet.
        pending = _pending_pr_actions(c)
        mark = f"✉{pending}" if pending else ""
        if c.pr_number is None:
            return mark
        base = f"#{c.pr_number}" if c.pr_author else f"#{c.pr_number}↓"
        return f"{base} {mark}" if mark else base

    def _pr_json(c: ContainerInfo) -> dict[str, object] | None:
        pending = _pending_pr_actions(c)
        if c.pr_number is None:
            return {"pending_actions": pending} if pending else None
        return {
            "number": c.pr_number,
            "role": "author" if c.pr_author else "review",
            "pending_actions": pending,
        }

    def _pending_issue_actions(c: ContainerInfo) -> int:
        if c.outbox_issue is not None:
            return c.outbox_issue
        return (c.git_status.pending_issue_actions or 0) if c.git_status else 0

    def _issues_cell(c: ContainerInfo) -> str:
        # "✉N" = N manifests waiting in the container's issue outbox. Mirrors
        # `_pr_cell`'s marker; unlike PR there is no issue number to prefix.
        pending = _pending_issue_actions(c)
        return f"✉{pending}" if pending else ""

    def _issues_json(c: ContainerInfo) -> dict[str, object] | None:
        pending = _pending_issue_actions(c)
        return {"pending_actions": pending} if pending else None

    def _outbox_cell(c: ContainerInfo) -> str:
        # One count for both outboxes: the dashboards' "is there staged work"
        # glance. `pr` and `issues` still split it for `jailbee ls`.
        pending = _pending_pr_actions(c) + _pending_issue_actions(c)
        return f"✉{pending}" if pending else ""

    def _outbox_json(c: ContainerInfo) -> dict[str, int]:
        return {"pr": _pending_pr_actions(c), "issues": _pending_issue_actions(c)}

    def _role_cell(c: ContainerInfo) -> str:
        if c.grant is not None:
            return "orch"
        if c.child is not None:
            return "child" if c.orchestrator_running is not False else "child!"
        return ""

    def _role_json(c: ContainerInfo) -> dict[str, object] | None:
        if c.grant is not None:
            return {
                "kind": "orchestrator",
                "grant": {
                    "limit": c.grant.limit,
                    "operations": list(c.grant.operations),
                    "mounts": list(c.grant.mounts),
                    "loose": c.grant.loose,
                    "egress": list(c.grant.egress),
                },
            }
        if c.child is not None:
            parent = c.child.orchestrator
            if c.repo and parent.startswith(f"{c.repo}-"):
                parent = parent[len(c.repo) + 1 :]
            return {
                "kind": "child",
                "orchestrator": parent,
                "orchestrator_running": c.orchestrator_running is not False,
                "state": c.child.state,
                "rights": {
                    "mounts": list(c.child.mounts),
                    "loose": c.child.loose,
                    "egress": list(c.child.egress),
                },
            }
        return None

    def _role_key(c: ContainerInfo) -> table_format.SortKey | None:
        if c.grant is not None:
            return (0,)
        return (1,) if c.child is not None else None

    def _children_cell(c: ContainerInfo) -> str:
        if c.grant is None:
            return ""
        cell = f"{c.running_children}/{c.grant.limit}"
        return f"{cell} +{c.queued_children}" if c.queued_children else cell

    def _children_json(c: ContainerInfo) -> dict[str, int] | None:
        if c.grant is None:
            return None
        return {
            "running": c.running_children,
            "limit": c.grant.limit,
            "queued": c.queued_children,
        }

    def _unread_inbox(c: ContainerInfo) -> int:
        return (c.git_status.unread_inbox or 0) if c.git_status else 0

    def _is_orchestration(c: ContainerInfo) -> bool:
        return c.grant is not None or c.child is not None

    def _inbox_cell(c: ContainerInfo) -> str:
        unread = _unread_inbox(c)
        return f"✉{unread}" if unread > 0 else ""

    def _inbox_json(c: ContainerInfo) -> dict[str, int | None] | None:
        if not _is_orchestration(c):
            return None
        gs = c.git_status
        return {
            "unread": gs.unread_inbox if gs else None,
        }

    def _git_key(
        attr: str, key: Callable[[str | None], table_format.SortKey | None]
    ) -> Callable[[ContainerInfo], table_format.SortKey | None]:
        def get(c: ContainerInfo) -> table_format.SortKey | None:
            return None if c.git_status is None else key(getattr(c.git_status, attr))

        return get

    def _state_key(c: ContainerInfo) -> table_format.SortKey | None:
        return (STATE_SORT_RANK.get(c.state, len(STATE_SORT_RANK)), c.state.casefold())

    def _remaining(c: ContainerInfo) -> float:
        if c.loose_until is None:
            return float("inf")
        return (c.loose_until - now).total_seconds()

    def _network_key(c: ContainerInfo) -> table_format.SortKey | None:
        if c.network == "loose":
            return (0, _remaining(c))
        if c.network == "strict":
            return (1, 0.0)
        return None if not c.network else (2, 0.0)

    def _ttl_key(c: ContainerInfo) -> table_format.SortKey | None:
        return (_remaining(c),) if c.network == "loose" else None

    def _job_key(c: ContainerInfo) -> table_format.SortKey | None:
        if c.job_phase is None:
            return None
        return (1 if _job_dead(c) else 0, (_job_json(c) or "").casefold())

    def _bytes_step(value: int | None) -> table_format.SortKey | None:
        return None if value is None else (value // _MIB64,)

    def _mem_key(c: ContainerInfo) -> table_format.SortKey | None:
        return _bytes_step(c.memory_usage if c.state == "Running" else None)

    def _mem_pct_key(c: ContainerInfo) -> table_format.SortKey | None:
        pct = _mem_pct(c)
        return None if pct is None else (pct // 5,)

    def _cpu_key(c: ContainerInfo) -> table_format.SortKey | None:
        return None if c.cpu_percent is None else (int(c.cpu_percent // 5),)

    def _limit_key(c: ContainerInfo) -> table_format.SortKey | None:
        limit = _parse_memory_limit(c.memory_limit)
        return None if limit is None else (limit,)

    def _doing_key(c: ContainerInfo) -> table_format.SortKey | None:
        return _text_key(", ".join(p.comm for p in c.activity))

    def _agent_key(c: ContainerInfo) -> table_format.SortKey | None:
        # Statuses arrive most urgent first (`agent_status._rank`).
        if not c.agent_status:
            return None
        s = c.agent_status[0]
        urgency = agent_status.urgency(s.state)
        # Within a state, the latest change first: "just finished" above "idle since yesterday".
        return (urgency, -s.since.timestamp() if s.since is not None else 0.0)

    def _conflict_key(c: ContainerInfo) -> table_format.SortKey | None:
        if c.git_status is None:
            return None
        return {"ok": (0,), "conflict": (1,)}.get(c.git_status.conflict)

    def _git_status_key(c: ContainerInfo) -> table_format.SortKey | None:
        conflict = _conflict_key(c)
        wt = _git_key("wt", _diff_key)(c)
        if conflict is None and wt is None:
            return None
        return (*(conflict or (0,)), *(wt or (0, 0)))

    def _count(n: int) -> table_format.SortKey | None:
        return (n,) if n else None

    return [
        table_format.FieldSpec(
            name="name",
            sort=lambda c: _text_key(c.shown_name),
            header="NAME",
            # An orchestrator (a container holding a grant) leads with ⎈.
            cell=lambda c: c.name_label,
            json=lambda c: c.display_name,
            dashboard_max_width=NAME_MAX_WIDTH,
        ),
        table_format.FieldSpec(
            name="full_name",
            sort=lambda c: _text_key(c.name),
            header="FULL NAME",
            cell=lambda c: c.name,
            json=lambda c: c.name,
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="alias",
            sort=lambda c: _text_key(c.alias),
            header="ALIAS",
            cell=lambda c: c.alias or "—",
            json=lambda c: c.alias,
            default_table=False,
        ),
        table_format.FieldSpec(
            name="repo",
            sort=lambda c: _text_key(c.repo),
            header="REPO",
            cell=lambda c: c.repo or "-",
            json=lambda c: c.repo,
            default_table=all_repos,
            default_json=all_repos,
        ),
        table_format.FieldSpec(
            name="mode",
            sort=lambda c: _text_key(c.mode),
            header="MODE",
            cell=lambda c: c.mode,
            json=lambda c: c.mode,
            # `clone` is both the default and the overwhelmingly common mode,
            # so on most hosts this column is a constant — pure width. It
            # appears as soon as one mount-mode container exists, which is
            # exactly when telling the two apart starts to matter.
            show_if=lambda rows: any(c.mode != "clone" for c in rows),
        ),
        table_format.FieldSpec(
            name="base",
            sort=lambda c: _text_key(c.base_branch),
            header="BASE",
            cell=lambda c: (
                f"{c.base_branch} (tracking)"
                if c.base_branch and c.git_status and c.git_status.base_source == "tracking"
                else c.base_branch or "—"
            ),
            json=lambda c: c.base_branch,
            # Cut like NAME: a long branch would otherwise widen the whole
            # table. The details card shows it in full.
            dashboard_max_width=NAME_MAX_WIDTH,
        ),
        table_format.FieldSpec(
            name="state",
            sort=_state_key,
            header="STATE",
            cell=lambda c: c.state,
            json=lambda c: c.state,
            # Running / Stopped / Frozen: a container changing state must
            # not shift the columns after it.
            dashboard_min_width=7,
        ),
        table_format.FieldSpec(
            name="created",
            sort=lambda c: None if c.created_at is None else (c.created_at.timestamp(),),
            sort_desc_first=True,
            header="CREATED",
            cell=_created_cell,
            json=lambda c: c.created_at.isoformat() if c.created_at else None,
        ),
        table_format.FieldSpec(
            name="job",
            sort=_job_key,
            header="JOB",
            cell=_job_cell,
            json=_job_json,
            default_json=False,
            show_if=lambda rows: any(c.job_phase is not None for c in rows),
            # A stage name is the user's own text; past the cap it ends in an
            # ellipsis, the colour still telling a dead job from a live one.
            dashboard_min_width=10,
            dashboard_max_width=22,
        ),
        table_format.FieldSpec(
            name="network",
            sort=_network_key,
            header="NETWORK",
            cell=lambda c: c.network or "-",
            json=lambda c: c.network,
        ),
        table_format.FieldSpec(
            name="ttl",
            sort=_ttl_key,
            header="TTL",
            cell=_ttl_cell,
            json=_ttl_json,
            default_json=False,
            # TTL column shows when at least one container is in loose mode —
            # this also lets `--no-revert` users see the explicit "—" indicator.
            show_if=lambda rows: any(c.network == "loose" for c in rows),
            dashboard_min_width=6,
        ),
        table_format.FieldSpec(
            name="loose_until",
            sort=lambda c: None if c.loose_until is None else (c.loose_until.timestamp(),),
            header="LOOSE UNTIL",
            cell=lambda c: c.loose_until.isoformat() if c.loose_until else "—",
            json=lambda c: c.loose_until.isoformat() if c.loose_until else None,
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="mounts",
            sort=_mounts_key,
            header="MOUNTS",
            cell=_mounts_cell,
            json=lambda c: {
                k: (c.mount_until[k].isoformat() if k in c.mount_until else None)
                for k in c.optional_mounts
            },
            default_table=False,
            default_dashboard=True,
            default_json=False,
            show_if=lambda rows: any(c.optional_mounts or c.configured_mounts for c in rows),
            dashboard_min_width=5,
        ),
        table_format.FieldSpec(
            name="ip",
            sort=lambda c: _ip_key(c.ip),
            header="IP",
            cell=lambda c: c.ip or "-",
            json=lambda c: c.ip,
            # `jailbee apply` writes /etc/hosts entries, so the address is
            # rarely what you reach a container by — it costs 15 columns to
            # answer a question most views never ask. Off in the dashboards
            # too, so the two default sets differ in exactly one column
            # (`mem`); enable it in the dashboard settings UI or ask for it
            # with `--fields ip`. Still on in JSON, where scripts depend on it.
            default_table=False,
        ),
        table_format.FieldSpec(
            name="memory_limit",
            sort=_limit_key,
            sort_desc_first=True,
            header="MEMORY LIMIT",
            cell=_memory_limit_cell,
            json=lambda c: c.memory_limit,
            # The default table shows `mem` (used / limit) instead; the bare
            # limit stays available via `--fields memory_limit`. JSON keeps
            # this key by default for backward-compatible scripting.
            default_table=False,
        ),
        table_format.FieldSpec(
            name="mem",
            sort=_mem_key,
            sort_desc_first=True,
            header="MEM",
            cell=_mem_cell,
            json=lambda c: {
                "usage": c.memory_usage,
                "limit": c.memory_limit,
                "override": c.memory_override,
            },
            # A live number, and therefore a dashboard column rather than an
            # `ls` one: in a one-shot listing it is a single stale sample,
            # while in a view that refreshes it is the reason to keep the
            # view open. `--fields mem` still reaches it from `ls`. The
            # dashboards default to the narrower `mem_used` + `mem_pct` pair.
            default_table=False,
            default_dashboard=False,
            default_json=False,
            # "1023.9M / 16GiB": room for the usage at its widest.
            dashboard_min_width=15,
        ),
        table_format.FieldSpec(
            name="mem_used",
            sort=_mem_key,
            sort_desc_first=True,
            header="MEM USED",
            cell=_mem_used_cell,
            json=_mem_used,
            justify="right",
            # `mem` split in two for the dashboards: the used figure and its
            # share of the limit read at a glance in a third of the width.
            default_table=False,
            default_dashboard=True,
            default_json=False,
            dashboard_min_width=6,
        ),
        table_format.FieldSpec(
            name="mem_pct",
            sort=_mem_pct_key,
            sort_desc_first=True,
            header="MEM%",
            cell=_mem_pct_cell,
            json=_mem_pct,
            justify="right",
            default_table=False,
            default_dashboard=True,
            default_json=False,
            dashboard_min_width=4,
        ),
        table_format.FieldSpec(
            name="cpu",
            sort=_cpu_key,
            sort_desc_first=True,
            header="CPU",
            cell=_cpu_cell,
            json=lambda c: {"percent": c.cpu_percent, "limit": _parse_cpu_limit(c.cpu_limit)},
            justify="right",
            # A rate, not a reading: it exists only where two samples exist,
            # which is a live view. `--fields cpu` reaches it from `ls`, and
            # `ls` then takes the second sample itself rather than printing a
            # column that could never hold a value.
            default_table=False,
            default_dashboard=True,
            default_json=False,
            # "100%·16": a single core's full load on a 16-CPU limit.
            dashboard_min_width=7,
        ),
        table_format.FieldSpec(
            name="doing",
            sort=_doing_key,
            header="DOING",
            cell=_doing_cell,
            json=lambda c: [
                {"comm": p.comm, "percent": p.percent, "count": p.count} for p in c.activity
            ],
            # Off in the dashboards' default set too: the details panel
            # lists every busy process, and the column cost 20+ cells.
            default_table=False,
            default_dashboard=False,
            default_json=False,
            # Process names change every refresh; the column holds its width
            # and an ellipsis takes what does not fit.
            dashboard_min_width=20,
            dashboard_max_width=32,
        ),
        table_format.FieldSpec(
            name="agent",
            sort=_agent_key,
            header="AGENT",
            cell=_agent_cell,
            json=_agent_json,
            # Live like CPU/DOING, and the reason to keep a dashboard open:
            # which container is waiting for you. `--fields agent` reaches it
            # from `ls`, at the cost of one /proc reading.
            default_table=False,
            default_dashboard=False,
            default_json=False,
            dashboard_min_width=16,
            dashboard_max_width=40,
        ),
        table_format.FieldSpec(
            name="agent_compact",
            sort=_agent_key,
            header="AGENT*",
            cell=lambda c: agent_compact_cell(c.agent_status, now),
            json=_agent_json,
            default_table=False,
            default_dashboard=True,
            default_json=False,
            dashboard_min_width=6,
            dashboard_max_width=AGENT_COMPACT_MAX_CELLS,
        ),
        table_format.FieldSpec(
            name="context",
            sort=_context_key,
            sort_desc_first=True,
            header="CONTEXT",
            cell=_context_cell,
            json=lambda c: (
                _context_cell(c) if agent_status.fullest_context(c.agent_status) else None
            ),
            default_table=False,
            default_dashboard=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="wt",
            sort=_git_key("wt", _diff_key),
            sort_desc_first=True,
            header="WT",
            cell=_git_cell("wt"),
            json=_git_json("wt"),
            default_json=False,
        ),
        table_format.FieldSpec(
            name="sync",
            sort=_git_key("target_diff", _diff_key),
            sort_desc_first=True,
            header="SYNC",
            cell=_sync_cell,
            json=None,
            json_hint="use git_status for JSON",
            default_json=False,
        ),
        table_format.FieldSpec(
            name="target_diff",
            sort=_git_key("target_diff", _diff_key),
            sort_desc_first=True,
            header="DIFF ±",
            cell=_git_cell("target_diff"),
            json=_git_json("target_diff"),
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="ahead_count",
            sort=_git_key("ahead_count", _count_key),
            sort_desc_first=True,
            header="↑",
            cell=_git_cell("ahead_count", zero_dim=True),
            json=_git_json("ahead_count"),
            justify="right",
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="behind_count",
            sort=_git_key("behind_count", _count_key),
            sort_desc_first=True,
            header="↓",
            cell=_git_cell("behind_count", zero_dim=True),
            json=_git_json("behind_count"),
            justify="right",
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="conflict",
            sort=_conflict_key,
            sort_desc_first=True,
            header="MERGE",
            cell=_conflict_cell,
            json=lambda c: c.git_status.conflict if c.git_status else None,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="host_ahead",
            sort=_git_key("host_ahead_count", _count_key),
            sort_desc_first=True,
            header="H↑",
            cell=_git_cell("host_ahead_count", zero_dim=True),
            json=_git_json("host_ahead_count"),
            justify="right",
            # Always the host branch, whatever the sync target is; equals ↑ on
            # rows that sync with the host branch. Opt in via --fields or
            # `ls.fields` / `columns.fields`.
            default_table=False,
            default_dashboard=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="host_behind",
            sort=_git_key("host_behind_count", _count_key),
            sort_desc_first=True,
            header="H↓",
            cell=_git_cell("host_behind_count", zero_dim=True),
            json=_git_json("host_behind_count"),
            justify="right",
            default_table=False,
            default_dashboard=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="local_diff",
            sort=_git_key("local_diff", _diff_key),
            sort_desc_first=True,
            header="LOCAL ±",
            cell=_git_cell("local_diff"),
            json=_git_json("local_diff"),
            # Checked-out host HEAD, distinct from the configured target branch.
            # Opt in via --fields or `ls.fields`.
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="local_count",
            sort=_git_key("local_count", _count_key),
            sort_desc_first=True,
            header="L↑",
            cell=_git_cell("local_count", zero_dim=True),
            json=_git_json("local_count"),
            justify="right",
            default_table=False,
            default_json=False,
        ),
        table_format.FieldSpec(
            name="git_status",
            sort=_git_status_key,
            sort_desc_first=True,
            header="GIT STATUS",
            cell=lambda c: (
                f"wt={c.git_status.wt} ±={c.git_status.target_diff} "
                f"↑={c.git_status.ahead_count} ↓={c.git_status.behind_count} "
                f"merge={c.git_status.conflict}"
                + (f" {m}" if (m := plain_sync_marker(c.git_status)) else "")
                if c.git_status
                else "—"
            ),
            json=_git_status_json,
            default_table=False,
        ),
        table_format.FieldSpec(
            name="pr",
            sort=lambda c: None if c.pr_number is None else (c.pr_number,),
            header="PR",
            cell=_pr_cell,
            json=_pr_json,
            show_if=lambda rows: any(
                c.pr_number is not None or _pending_pr_actions(c) for c in rows
            ),
        ),
        table_format.FieldSpec(
            name="issues",
            sort=lambda c: _count(_pending_issue_actions(c)),
            sort_desc_first=True,
            header="ISSUES",
            cell=_issues_cell,
            json=_issues_json,
            show_if=lambda rows: any(_pending_issue_actions(c) for c in rows),
            # The dashboards fold this count into `outbox`.
            default_dashboard=False,
        ),
        table_format.FieldSpec(
            name="outbox",
            sort=lambda c: _count(_pending_pr_actions(c) + _pending_issue_actions(c)),
            sort_desc_first=True,
            header="OUTBOX",
            cell=_outbox_cell,
            json=_outbox_json,
            default_table=False,
            default_dashboard=True,
            default_json=False,
            show_if=lambda rows: any(
                _pending_pr_actions(c) + _pending_issue_actions(c) for c in rows
            ),
        ),
        table_format.FieldSpec(
            name="role",
            sort=_role_key,
            header="ROLE",
            cell=_role_cell,
            json=_role_json,
            show_if=lambda rows: any(_is_orchestration(c) for c in rows),
        ),
        table_format.FieldSpec(
            name="children",
            sort=lambda c: _count(c.running_children) if c.grant is not None else None,
            sort_desc_first=True,
            header="CHILDREN",
            cell=_children_cell,
            json=_children_json,
            show_if=lambda rows: any(c.grant is not None for c in rows),
        ),
        table_format.FieldSpec(
            name="inbox",
            sort=lambda c: _count(_unread_inbox(c)) if _is_orchestration(c) else None,
            sort_desc_first=True,
            header="INBOX",
            cell=_inbox_cell,
            json=_inbox_json,
            show_if=lambda rows: any(_is_orchestration(c) and _unread_inbox(c) > 0 for c in rows),
        ),
        table_format.FieldSpec(
            name="autostart_profile",
            sort=lambda c: _text_key(c.autostart_profile),
            header="PROFILE",
            cell=lambda c: c.autostart_profile or "",
            json=lambda c: c.autostart_profile,
            default_table=False,
        ),
        table_format.FieldSpec(
            name="group",
            sort=lambda c: _text_key(c.credential_group),
            header="GROUP",
            cell=lambda c: c.credential_group or "",
            json=lambda c: c.credential_group,
            # Only worth a column when a container actually deviates: on
            # every other host every row would carry the same value, or
            # none at all.
            show_if=lambda rows: any(c.credential_group for c in rows),
        ),
    ]
