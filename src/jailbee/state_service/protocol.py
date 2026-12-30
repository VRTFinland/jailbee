"""Wire protocol between the state service and the dashboards.

Newline-delimited JSON over a unix socket: one object per line, its ``type``
field naming the message. Snapshots carry the dashboards' own `RepoGroup` /
`ContainerInfo` dataclasses, encoded by pydantic straight from their type
annotations — there is no second schema to keep in step with them.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter, ValidationError

from jailbee.accounts.models import ActivityEvent, AgentActivity, AgentApiError
from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.context_levels import ContextLevelRule
from jailbee.dashboard.model import AppMenuEntry, RepoAdvisory, RepoGroup
from jailbee.dashboard.system import PoolStatus, SystemStatus
from jailbee.git_status import GitStatus, OtherBranch, SubmoduleChange
from jailbee.host_target import SyncTarget
from jailbee.lifecycle import ContainerInfo, ServiceState
from jailbee.notification_types import NotificationType
from jailbee.orchestration.view import ChildView, GrantView
from jailbee.procstat import ProcessActivity, ProcessMemory
from jailbee.prompt_channel import Prompt
from jailbee.quota import AccountQuota
from jailbee.state_service.host_history import DEFAULT_WINDOW_SECONDS
from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus
from jailbee.update_check import UpdateNotice

# Bumped on any change a client of another version could misread. 8 added
# RepoGroup.advisories, Snapshot.system and each container's top_cpu, top_mem
# and root_pool. 9 added Refresh.settle. 10 added RepoGroup.memory_default
# and ContainerInfo.memory_override, needed for safe memory-limit editing.
# 11 added the orchestration fields: ContainerInfo grant/child/children counts,
# GitStatus inbox/outbox counts, RepoGroup.orchestration_profiles. 12 added
# ChildView.runner. 13 adds default runner and profile fields to the dashboard.
# 14 added SystemStatus.load.
# 15 adds repo autostart choices/default and container autostart profile.
# 16 adds the per-container autostart failed-step count.
# 17 adds gathered job liveness.
# 18 adds profile-aware autostart re-run eligibility.
# 19 combines these with service choices and built-in autostart profiles.
# 20 adds the outbox Sent record counts: ContainerInfo and RepoGroup.sent_count.
# 21 adds ContainerInfo.uuid: Sent records are keyed by the instance uuid.
# 22 adds MemoryStatus.swap_cached and .zswapped: swap use leaves them out.
# 23 adds immutable board-scoped GrantView.publish_projects.
# 24 adds RepoGroup.default_project for the board picker.
# 25 adds AgentSummary.session_ids for the web dashboard's session attribution.
# 26 adds GitStatus.sync_target (the resolved comparison target), the
# host-branch ↑/↓ host_ahead_count/host_behind_count and host_branch.
# 27 adds RepoGroup.agent_label, the repo's effective agent as `profile/model`.
# 28 adds ContainerInfo.agent_runner and .agent_source, the agent the next session launches.
# 29 adds RepoGroup.service_descriptions, the repo services' optional descriptions.
# 30 adds SyncTarget.autofetch, .fetched_at, .fetch_error and .fetch_error_at.
# 31 adds GrantView.publish_pr_comment_edits, the PR comment-edit publish right.
# 32 adds GitStatus.other_branches and OtherBranch, local branches with unimported commits.
# 33 adds AgentSummary.sessions, one SessionMark per live session.
# 34 adds ContainerInfo.pr_slug, the repo's GitHub slug for PR hyperlinks.
# 35 adds ContainerInfo.services (ServiceState) and .services_unknown.
# 36 adds SyncTarget kind "parent" and .parent, .ahead_sha, .seen_at: children and
# forks compare with their parent container.
# 37 adds SyncTarget.parent_unknown: the parent's head is unknown (no gather pass).
# 38 makes ContainerInfo.job_live nullable: None means no gathered observation.
# 39 adds AgentActivity.api_error (AgentApiError): the API error a session is stuck on.
# 40 adds ContainerInfo.branch, the branch the container was created on.
# 41 adds Snapshot.resumable_repos for scoped Resume menu visibility.
# 42 adds None entries for local-only config/journal error recovery in resumable_repos.
# 43 adds ContainerInfo.start_identity for precise host-side boot recovery.
# 44 distinguishes registered repos with unloadable configs from true orphans.
# 45 adds action hosting messages. 46 adds action scope and dismissal.
# 47 adds an atomic action replay boundary. 48 adds shared action questions,
# answers and request-scoped action environment. 49 adds action environment
# transport fields. 50 adds action completion timestamps. 51 adds connection
# transport identity. 52 adds cross-version activity and drain messages.
# 53 adds atomic action batches.
# 54 drops critical from RunAction/ActionEntry.
# 55 adds front-page card PR/image facts, per-session task labels, and query-only
# resource history (volatile in the state service, never snapshot/DB state).
# 56 coordinates the front-page quiet aggregate and bounded card history.
# 57 adds per-session context, token totals, and agent state and token history.
# 58 adds per-interval fresh token deltas.
# 59 separates trusted web connection ownership from the displayed device origin.
# 60 adds scoped read-only accounts and egress queries.
# 61 carries web-specific mount eligibility separately from SSH mount roots.
# 62 adds explicit sequential/parallel action batch execution.
# 63 adds persisted user notifications and session question-set observations.
# 64 adds ``must_match`` to a command question's prompt.
# 65 adds shared web message drafts: DraftUpdate and Drafts; DraftRefused (the
#    writer hears of a draft write the service refused); DraftUpdate.base_revision,
#    a conditional write (DraftRefused.stale); the writing tab (DraftUpdate.writer,
#    Draft.writer); and a connect replay of drafts spanning several lines
#    (Drafts.more). (The drafts branch numbered these 64-66 before it met 64 above.)
# 66 adds AgentActivity.model, SessionMark.model and .cache_ttl_seconds (prompt-cache
#    state) and the cache_cooling user notification type. (The #200 branch numbered
#    these 64-65 before it met 64-65 above.)
# 67 adds AgentActivity.cache_write_ttl_seconds and SessionMark.cache_write_ttl_seconds
#    (the prompt-cache TTL the transcript recorded).
# 68 adds CancelAction (stop a running shared action, #210)
# 69 adds scoped Outbox/Mounts queries and the recorded session profile.
# 70 adds AgentActivity.first_model, the bounded transcript baseline for restart.
# 71 (#221) adds account quota snapshots.
# 71 (#219) adds the shared repository activity ordering.
# 72 merges both 71s: quota snapshots and repository activity ordering.
# 73 (#221 review) adds the on-demand quota action view (merged after 72).
# 75 adds batch dismissal requests and replies.
# 77 publishes batch dismissal changes atomically with notification state.
# 78 adds action start times and propagates completion times on live finishes.
# 79 acknowledges notification resolution, including failed resolutions.
# 80 carries expected job identities in batch dismissals.
# 81 adds merge targets and originating request IDs to shared actions.
# 82 adds gathered session titles to activity and session marks.
# 83 initially added action creation timestamps for archive expiry; review removed
#    them before release because archive age starts at completion instead.
# 84 lets push dismissal resolve only the specific notice episode it displayed.
# 85 adds UserNotification.archived and DismissNotification (#239 dismiss model).
# 86 (#239) adds Visit and the snapshot's recent-use order: Snapshot.recent_repositories
#    and .recent_containers.
# 87 adds the Outbox approval marker to RunAction.
# 88 retains the approval on ActionEntry for cancellation policy checks.
# 89 adds UserNotification.stale_after for prompt-cache cooling.
# 90 carries bulk action identity and members across the action wire, and
#    streams and replays per-container output and state in bulk CLI invocations.
# 91 carries host-wide context level rules with each snapshot.
# 92 carries repo checkpoint defaults and per-orchestrator overrides.
# 93 adds per-repository agent state read completeness.
# 94 adds environment variables to ActionViewQuery.
# 95 adds HostHistoryQuery and HostHistoryReply (#271).
# 96 carries the state service's clock in HostHistoryReply.now (#271).
# 97 adds host memory history with capacity in bytes.
# 98 adds a resolved quota account key to live session marks and carries
#    the dashboard's advisory PR push match.
# 99 (#283) adds SessionMark.context, the shared judgment of a measured context.
# 100 adds swap, pool and root host history metrics and pool identity.
# 101 (#287) carries the web container card's facts: SessionMark.route and
#    title_is_fallback. GatherError.seq orders failures with snapshots, and a
#    failing service tells a new client before it sends the retained snapshot.
PROTOCOL = 101

# Allows escaped output tails and ordinary snapshots while bounding incoming lines.
MAX_WIRE_LINE_BYTES = 16 * 1024 * 1024


class ProtocolError(ValueError):
    """A line that is not a valid message."""


@dataclass(frozen=True)
class Hello:
    """First message each way. A client sends its ``cwd_root``; the server, None."""

    protocol: int
    version: str
    cwd_root: str | None = None
    dashboard_id: str | None = None
    excluded_prefixes: list[str] = field(default_factory=list)
    transport: Literal["none", "ssh", "web"] = "none"


@dataclass(frozen=True)
class Active:
    """The client is (not) on screen; the server gathers only for active clients."""

    value: bool


DEFAULT_SETTLE_SECONDS = 8.0


@dataclass(frozen=True)
class Refresh:
    """Gather now, git tier included.

    ``settle`` seconds: then keep gathering at the fast cadence, for an
    action whose effect takes a while to show (a container still booting).
    """

    settle: float = 0.0


@dataclass(frozen=True)
class Shutdown:
    """Exit: sent by a client of another version before it starts its own server."""


@dataclass(frozen=True)
class ActivityQuery:
    pass


@dataclass(frozen=True)
class Drain:
    pass


@dataclass(frozen=True)
class ServiceActivity:
    running_actions: int
    pending_questions: int
    draining: bool = False


@dataclass(frozen=True)
class Snapshot:
    """One complete gather. ``git_enabled`` is the server's cadence setting.

    ``update`` is a newer jailbee release to advertise, or None. ``system`` is
    the host's memory and storage status, or None when it could not be read.
    """

    seq: int
    gathered_at: datetime
    git_enabled: bool
    groups: list[RepoGroup]
    update: UpdateNotice | None = None
    system: SystemStatus | None = None
    # Shared host-wide snapshot: consumers MUST filter excluded prefixes by
    # their caller's repo scope. None means local-only config/journal error recovery.
    resumable_repos: list[str | None] = field(default_factory=list)
    resource_history: dict[str, list[ResourceSample]] = field(default_factory=dict)
    quota: list[AccountQuota] = field(default_factory=list)
    repository_activity_order: list[str] = field(default_factory=list)
    dismissed_jobs: list[str] = field(default_factory=list)
    # The user's recent use, most recent first: repository prefixes, and per
    # repository its container names. Host-wide like the activity order:
    # consumers filter by their caller's repo scope.
    recent_repositories: list[str] = field(default_factory=list)
    recent_containers: dict[str, list[str]] = field(default_factory=dict)
    context_levels: tuple[ContextLevelRule, ...] = ()


@dataclass(frozen=True)
class ResourceSample:
    at: datetime
    cpu_percent: float | None
    memory_bytes: int | None
    agent_state: str | None = None
    fresh_tokens: int | None = None
    fresh_token_delta: int | None = None


@dataclass(frozen=True)
class ContainerDetailsQuery:
    request_id: str
    name: str


@dataclass(frozen=True)
class ContainerDetailsReply:
    request_id: str
    container: ContainerInfo | None
    samples: list[ResourceSample] = field(default_factory=list)
    snapshot: Snapshot | None = None


@dataclass(frozen=True)
class HostSample:
    """One stored host history value (`jailbee.db.host_history`)."""

    at: datetime
    value: float


@dataclass(frozen=True)
class HostHistoryQuery:
    """Ask for one host metric's samples over the last ``window_seconds``."""

    request_id: str
    metric: str
    window_seconds: float = DEFAULT_WINDOW_SECONDS
    pool: str | None = None


@dataclass(frozen=True)
class HostHistoryReply:
    """Load samples with CPU counts, or used bytes with total capacity bytes.

    The reference series contains change points. ``error`` names a refused
    query; ``now`` is the service's clock that chose the window.
    """

    request_id: str
    metric: str
    now: datetime
    samples: list[HostSample] = field(default_factory=list)
    cpus: list[HostSample] = field(default_factory=list)
    error: str | None = None
    capacity_bytes: list[HostSample] = field(default_factory=list)


@dataclass(frozen=True)
class ActionViewQuery:
    request_id: str
    view: Literal["accounts", "egress", "outbox", "mounts", "quota"]
    name: str | None = None
    excluded_prefixes: list[str] = field(default_factory=list)
    argv: list[str] = field(default_factory=list)
    environment: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionViewReply:
    request_id: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True)
class Visit:
    """The user used a repository, or one of its containers (``container``):
    a frontend opened its view, or handed off a terminal to it."""

    prefix: str
    container: str | None = None


@dataclass(frozen=True)
class GatherError:
    """The last gather failed; the previous snapshot is still the latest.

    ``seq`` counts with `Snapshot.seq`: a snapshot with a lower one is the
    retained state sent again, not a recovery.
    """

    message: str
    seq: int = 0


@dataclass(frozen=True)
class UserNotification:
    key: str
    type: NotificationType
    container: str
    session: str | None
    title: str
    body: str | None
    created_at: datetime
    resolved: bool = False
    prefix: str = ""
    repo_root: str | None = None
    agent: str | None = None
    source: str | None = None
    stale_after: datetime | None = None
    archived: bool = False
    """Dismissed while still pending (a question, a waiting agent): in the
    archive, still answerable, no longer attention and never pushed again.
    Holds for this episode; a new question or wait arrives active."""


@dataclass(frozen=True)
class ResolveNotification:
    key: str
    request_id: str = ""
    created_at: datetime | None = None


@dataclass(frozen=True)
class DismissNotification:
    """The user dismissed a notice; the service picks the outcome by its kind.

    A finished action entry's notice is acknowledged (resolved), which files the
    entry in the archive; every other notice -- a pending question or waiting
    agent, a message, a one-shot notice -- is archived: kept unresolved and out
    of attention until the archive expiry or Clear archive resolves it. An
    action key (``["action", id]``) of finished work without a notice of its
    own gets an acknowledged one.
    Answered by a :class:`ResolveNotificationReply` with the same request id.
    """

    key: str
    request_id: str = ""


@dataclass(frozen=True)
class ResolveNotificationReply:
    request_id: str
    resolved: bool


@dataclass(frozen=True)
class Notifications:
    """Authoritative in-scope notification state, including resolved entries."""

    entries: list[UserNotification]
    dismissed_actions: list[int] = field(default_factory=list)
    dismissed_jobs: list[str] | None = None


@dataclass(frozen=True)
class DraftKey:
    """Which draft: a session's free message (``message_id`` None), or another
    draft of that session named by ``message_id`` (such as an answer session)."""

    prefix: str
    agent: str
    session_id: str
    message_id: str | None = None


@dataclass(frozen=True)
class Draft:
    """A stored draft. ``revision`` is the service's write order: the write's
    time in microseconds, raised past the previous write when needed, so it
    increases over all drafts and across restarts; ``origin`` and
    ``client_revision`` name the write that made it. Empty ``content`` is a
    cleared draft, kept a while so every client hears of it."""

    key: DraftKey
    content: str
    revision: int
    origin: str
    client_revision: int
    updated_at: datetime
    writer: str = ""
    """The browser tab that wrote it, across its connections ("": unknown)."""


@dataclass(frozen=True)
class DraftUpdate:
    """Replace a draft's content (opaque text; empty clears it)."""

    key: DraftKey
    content: str
    origin: str
    client_revision: int
    base_revision: int = 0
    """The stored revision the writer's content is based on (0: it knows of
    none). The write is stale, and refused, when another writer's newer draft
    is stored, or when one was stored since and is gone."""
    writer: str = ""
    """The browser tab writing, the same over its connections ("": unknown),
    so its own write on an earlier connection never makes it stale."""


@dataclass(frozen=True)
class DraftRefused:
    """Sent to the writer only: its `DraftUpdate` was not stored (invalid, for
    a repository the connection may not see, or ``stale``)."""

    key: DraftKey
    origin: str
    client_revision: int
    stale: bool = False


@dataclass(frozen=True)
class Drafts:
    """In-scope draft changes. ``full`` starts a replay of the client's whole
    draft state (sent on connect), continued on the next lines while ``more``,
    and applied whole at its last line; otherwise ``entries`` changed and
    ``removed`` were pruned."""

    entries: list[Draft]
    removed: list[DraftKey] = field(default_factory=list)
    full: bool = False
    more: bool = False


@dataclass(frozen=True)
class RunAction:
    entry_id: int
    argv: list[str]
    cwd: str
    target: str
    origin: str
    transport: Literal["none", "ssh", "web"]
    repo_root: str
    prefix: str
    address_flags: list[str] = field(default_factory=list)
    cwd_root: str | None = None
    excluded_prefixes: list[str] = field(default_factory=list)
    environment: dict[str, str] = field(default_factory=dict)
    owner_id: str | None = None
    request_id: str | None = None
    # Set by the web server only after the user accepts its Outbox plan.
    approved_outbox: bool = False
    batch_id: int | None = None
    batch_members: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RunActionBatch:
    requests: list[RunAction]
    mode: Literal["sequential", "parallel"] = "sequential"


@dataclass(frozen=True)
class MemberProgress:
    state: Literal["queued", "running", "done", "failed"] = "queued"
    output: str = ""


@dataclass(frozen=True)
class ActionEntry:
    entry_id: int
    argv: list[str]
    cwd: str
    target: str
    origin: str
    transport: Literal["none", "ssh", "web"]
    repo_root: str
    prefix: str
    output: str = ""
    status: int | None = None
    finished: bool = False
    refused: str | None = None
    error: str | None = None
    cancelled: bool = False
    declined: bool = False
    state: Literal["running", "awaiting", "done", "failed", "interrupted", "cancelled"] = "running"
    cwd_root: str | None = None
    excluded_prefixes: list[str] = field(default_factory=list)
    finished_at: datetime | None = None
    owner_id: str | None = None
    started_at: datetime | None = None
    merge_targets: list[str] = field(default_factory=list)
    request_id: str | None = None
    approved_outbox: bool = False
    batch_id: int | None = None
    batch_members: list[str] = field(default_factory=list)
    member_progress: dict[str, MemberProgress] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionSyncStart:
    """Begin a complete in-scope action replay."""


@dataclass(frozen=True)
class ActionSyncEnd:
    """Commit the preceding action replay."""


@dataclass(frozen=True)
class ActionQuestion:
    entry_id: int
    question_id: int
    prompt: Prompt
    can_answer: bool = True
    reason: str | None = None


@dataclass(frozen=True)
class AnswerActionQuestion:
    entry_id: int
    question_id: int
    value: Any


@dataclass(frozen=True)
class ActionQuestionResolved:
    entry_id: int
    question_id: int
    answered_by: str | None


@dataclass(frozen=True)
class ActionOutput:
    entry_id: int
    chunk: str
    member: str | None = None
    member_state: Literal["running", "done", "failed"] | None = None


@dataclass(frozen=True)
class DismissAction:
    entry_id: int


@dataclass(frozen=True)
class DismissBatch:
    request_id: str
    entry_ids: list[int]
    notice_keys: list[str]
    job_targets: list[str] = field(default_factory=list)
    job_identities: dict[str, str] | None = None


@dataclass(frozen=True)
class DismissBatchReply:
    request_id: str
    entry_rejections: dict[int, str]
    notice_rejections: dict[str, str]
    job_rejections: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CancelAction:
    """Stop a running entry's command: the way out of a run that never ends."""

    entry_id: int
    cancelled: bool = False


@dataclass(frozen=True)
class ActionDismissed:
    entry_id: int


@dataclass(frozen=True)
class ActionRejected:
    entry_id: int
    reason: str


@dataclass(frozen=True)
class ActionFinish:
    entry_id: int
    status: int | None = None
    refused: str | None = None
    error: str | None = None
    cancelled: bool = False
    declined: bool = False
    finished_at: datetime | None = None


Message = (
    Hello
    | Active
    | Refresh
    | Shutdown
    | ActivityQuery
    | Drain
    | ServiceActivity
    | Snapshot
    | GatherError
    | Notifications
    | ResolveNotification
    | DismissNotification
    | ResolveNotificationReply
    | DraftUpdate
    | DraftRefused
    | Drafts
    | ContainerDetailsQuery
    | ContainerDetailsReply
    | HostHistoryQuery
    | HostHistoryReply
    | ActionViewQuery
    | ActionViewReply
    | RunAction
    | RunActionBatch
    | ActionEntry
    | ActionSyncStart
    | ActionSyncEnd
    | ActionOutput
    | ActionQuestion
    | AnswerActionQuestion
    | ActionQuestionResolved
    | ActionFinish
    | ActionRejected
    | DismissAction
    | DismissBatch
    | DismissBatchReply
    | CancelAction
    | ActionDismissed
    | Visit
)

_NAMES: dict[type[Any], str] = {
    RunAction: "run_action",
    RunActionBatch: "run_action_batch",
    ActionEntry: "action_entry",
    ActionSyncStart: "action_sync_start",
    ActionSyncEnd: "action_sync_end",
    ActionOutput: "action_output",
    ActionQuestion: "action_question",
    AnswerActionQuestion: "answer_action_question",
    ActionQuestionResolved: "action_question_resolved",
    ActionFinish: "action_finish",
    ActionRejected: "action_rejected",
    DismissAction: "dismiss_action",
    DismissBatch: "dismiss_batch",
    DismissBatchReply: "dismiss_batch_reply",
    CancelAction: "cancel_action",
    ActionDismissed: "action_dismissed",
    Hello: "hello",
    Active: "active",
    Refresh: "refresh",
    Shutdown: "shutdown",
    ActivityQuery: "activity_query",
    Drain: "drain",
    ServiceActivity: "service_activity",
    Snapshot: "snapshot",
    GatherError: "error",
    Notifications: "notifications",
    ResolveNotification: "resolve_notification",
    DismissNotification: "dismiss_notification",
    ResolveNotificationReply: "resolve_notification_reply",
    DraftUpdate: "draft_update",
    DraftRefused: "draft_refused",
    Drafts: "drafts",
    ContainerDetailsQuery: "container_details_query",
    ContainerDetailsReply: "container_details_reply",
    HostHistoryQuery: "host_history_query",
    HostHistoryReply: "host_history_reply",
    ActionViewQuery: "action_view_query",
    ActionViewReply: "action_view_reply",
    Visit: "visit",
}
_TYPES: dict[str, type[Any]] = {name: cls for cls, name in _NAMES.items()}

# The dataclasses' own modules import these under TYPE_CHECKING only, so
# their (string) annotations cannot be resolved without being handed them.
_NAMESPACE: dict[str, Any] = {
    cls.__name__: cls
    for cls in (
        ActivityEvent,
        AgentActivity,
        AgentApiError,
        AgentSummary,
        AppMenuEntry,
        ChildView,
        ContainerInfo,
        DiskStatus,
        GitStatus,
        GrantView,
        LoadStatus,
        MemoryStatus,
        OtherBranch,
        Path,
        PoolStatus,
        ProcessActivity,
        ProcessMemory,
        RepoAdvisory,
        RepoGroup,
        ServiceState,
        SessionMark,
        SubmoduleChange,
        SyncTarget,
        SystemStatus,
        UpdateNotice,
        datetime,
    )
}


@functools.lru_cache(maxsize=8)
def _adapter(cls: type[Any]) -> TypeAdapter[Any]:
    adapter: TypeAdapter[Any] = TypeAdapter(cls)
    adapter.rebuild(_types_namespace=_NAMESPACE)
    return adapter


def wire_schema() -> dict[str, Any]:
    """The JSON schema of each message, keyed by its wire ``type`` name.

    Docstring descriptions and class titles are left out: neither crosses the
    wire, so only a change a client could misread changes the schema.
    """
    # cls is one of the Message union types, but mypy sees it as type[Any]
    return {
        name: _wire_only(_adapter(cls).json_schema())  # type: ignore[arg-type]
        for cls, name in _NAMES.items()
    }


def _wire_only(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: _wire_only(value)
            for key, value in node.items()
            if not (key in ("title", "description") and isinstance(value, str))
        }
    if isinstance(node, list):
        return [_wire_only(item) for item in node]
    return node


def encode(message: Message) -> bytes:
    """``message`` as one wire line, newline included."""
    # type(message) is one of the Message union types, but mypy sees it as type[Any]
    body = _adapter(type(message)).dump_python(message, mode="json")  # type: ignore[arg-type]
    msg_dict = {"type": _NAMES[type(message)], **body}
    return json.dumps(msg_dict, separators=(",", ":")).encode() + b"\n"


def decode(line: bytes) -> Message:
    """The message on ``line``; `ProtocolError` for anything else."""
    try:
        raw = json.loads(line)
    except ValueError as exc:
        raise ProtocolError(f"not a JSON line: {line[:80]!r}") from exc
    if not isinstance(raw, dict):
        raise ProtocolError(f"unknown message: {line[:80]!r}")
    msg_type = raw.get("type")
    if not isinstance(msg_type, str) or msg_type not in _TYPES:
        raise ProtocolError(f"unknown message: {line[:80]!r}")
    cls = _TYPES[raw.pop("type")]
    try:
        # cls is one of the Message union types, but mypy sees it as type[Any]
        message: Message = _adapter(cls).validate_python(raw)  # type: ignore[arg-type]
    except ValidationError as exc:
        raise ProtocolError(f"invalid {_NAMES[cls]} message: {exc}") from exc
    return message
