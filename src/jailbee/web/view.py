"""The browser's view model, built from a state-service snapshot.

Everything shown comes from the frontend-agnostic dashboard core, the same
functions the terminal dashboard renders with: `default_columns` and
`visible_fields` choose the columns, `dashboard_header` / `dashboard_cell`
format the values, `sort_groups` orders the rows and `visible_repo_groups`
filters. This module only converts the core's Rich markup to plain text and
applies `remote.web.excluded_repos`, on the server, before anything is
serialised, so a hidden repository never reaches a REST response or a
WebSocket message.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from rich.text import Text

from jailbee.agent_status import ERROR_PREFIX, fullest_context
from jailbee.dashboard.columns import default_columns, visible_fields
from jailbee.dashboard.context_usage import LABELS, context_reason
from jailbee.dashboard.fork_tree import fork_layout
from jailbee.dashboard.format import RECENT_IDLE, mount_states, row_phase
from jailbee.dashboard.notifications import job_row
from jailbee.dashboard.prompt_cache import session_cache
from jailbee.dashboard.sorting import DEFAULT_SORT, SortSpec, sort_groups
from jailbee.dashboard.system import pool_names
from jailbee.dashboard.system_bar import host_segments
from jailbee.dashboard.visibility import (
    container_matches_filter,
    filter_repo_groups,
    live_create,
    visible_repo_groups,
)
from jailbee.db.view_prefs import ViewState
from jailbee.git_status import BEHIND_UNKNOWN
from jailbee.github_repo import is_github_slug
from jailbee.lifecycle import (
    _parse_cpu_limit,
    _parse_memory_limit,
    agent_compact_marks,
    format_duration_coarse,
    is_recent_idle,
    sync_target_text,
)
from jailbee.transcripts.base import is_generic_title, session_display_title
from jailbee.web.protocol import (
    AccountQuotaView,
    CardContext,
    CardCPU,
    CardExceptions,
    CardGit,
    CardLatestSession,
    CardMemory,
    CardMount,
    CardPr,
    CardRoute,
    CardSession,
    CardWarning,
    ChildRelation,
    ColumnHead,
    ContainerCard,
    ContainerFilterRows,
    ContainerJob,
    ContainerRow,
    FrontPageView,
    HistorySample,
    HostSegment,
    HostStatus,
    LoadLevel,
    QuietAggregate,
    QuotaWindowView,
    RepoRow,
)

if TYPE_CHECKING:
    from jailbee.context_levels import ContextJudgment
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.system import SystemStatus
    from jailbee.lifecycle import ContainerInfo
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.state_service.protocol import Snapshot
    from jailbee.table_format import FieldSpec
    from jailbee.web.container_sessions import NewSessionOptions
    from jailbee.web.latest_sessions import EndedSession


type SessionKey = tuple[str, str]
"""``(agent, session id)``."""


def _plain(markup: str) -> str:
    return Text.from_markup(markup).plain


def agent_state(info: ContainerInfo) -> str | None:
    """The most urgent agent state in the container (the core ranks them), or None."""
    return info.agent_status[0].state if info.agent_status else None


def front_page_view(
    snapshot: Snapshot,
    scope: RemoteRepoScope,
    now: datetime,
    state: ViewState | None = None,
    *,
    ended: Mapping[str, EndedSession] | None = None,
    session_options: Callable[[RepoGroup, ContainerInfo], NewSessionOptions | None] | None = None,
    stale_reason: str | None = None,
) -> FrontPageView:
    allowed = [g for g in snapshot.groups if scope.allows(g.prefix)]
    groups = visible_repo_groups(allowed, show_empty_repos=True, hidden_repos=frozenset())
    enabled = state.columns if state and state.columns else default_columns()
    sort = SortSpec(state.sort_field, state.sort_desc) if state else DEFAULT_SORT
    groups = sort_groups(groups, sort, enabled, now=now)
    containers = [c for g in groups for c in g.containers]
    prefixes = sorted(
        {g.prefix for g in snapshot.groups} | set(scope.excluded), key=len, reverse=True
    )
    parent_repos = {c.name: g.prefix for g in snapshot.groups for c in g.containers}
    child_counts = Counter(c.child.orchestrator for c in containers if c.child is not None)
    active_children = Counter(
        c.child.orchestrator
        for c in containers
        if c.child is not None and container_matches_filter(c, "active", now=now)
    )
    needs = _child_needs(groups)
    child_states: dict[str, Counter[str]] = {}
    for child in containers:
        if child.child is not None:
            child_states.setdefault(child.child.orchestrator, Counter())[child.child.state] += 1
    specs = visible_fields(now, containers, enabled, apply_conditions=False)
    visible = CardScope.of(snapshot, scope, ended)
    from jailbee.accounts.models import account_display_labels
    from jailbee.quota import scoped_rows

    visible_quota = scoped_rows(snapshot.quota, allowed)
    labels = account_display_labels([(row.agent, row.account) for row in visible_quota])
    return FrontPageView(
        quota=[
            AccountQuotaView(
                agent=row.agent,
                account=row.account,
                display_label=label,
                group=row.group,
                repos=list(row.repos),
                containers=list(row.containers),
                observed_at=row.observed_at,
                windows=[
                    QuotaWindowView(
                        name=w.name, used_percentage=w.used_percentage, resets_at=w.resets_at
                    )
                    for w in row.windows
                    if w.resets_at > now
                ],
            )
            for row, label in zip(visible_quota, labels, strict=True)
        ],
        repository_activity_order=[
            prefix for prefix in snapshot.repository_activity_order if scope.allows(prefix)
        ],
        recent_repositories=[p for p in snapshot.recent_repositories if scope.allows(p)],
        recent_containers={
            p: list(names) for p, names in snapshot.recent_containers.items() if scope.allows(p)
        },
        seq=snapshot.seq,
        gathered_at=snapshot.gathered_at,
        stale=stale_reason is not None,
        stale_reason=stale_reason,
        columns=[ColumnHead(name=s.name, header=s.header) for s in specs],
        filters={
            mode: ContainerFilterRows(
                visible=[c.name for g in filtered.groups for c in g.containers],
                context=sorted(filtered.context),
                aggregate=QuietAggregate(
                    hidden_repositories=sum(
                        not any(c.name in visible for c in group.containers) for group in groups
                    ),
                    quiet_containers=len(hidden),
                    stopped=sum(c.state.lower() == "stopped" for c in hidden),
                ),
            )
            for mode in ("running", "active")
            for filtered in [filter_repo_groups(groups, mode, now=now)]
            for visible in [{c.name for g in filtered.groups for c in g.containers}]
            for hidden in [[c for c in containers if c.name not in visible]]
        },
        host=host_status(_scoped_system(snapshot.system, allowed, scope)),
        repos=[
            RepoRow(
                prefix=group.prefix,
                containers=_rows(
                    group,
                    specs,
                    prefixes,
                    parent_repos,
                    child_counts,
                    active_children,
                    child_states,
                    needs,
                    scope,
                    now,
                    snapshot,
                    visible,
                    session_options=session_options,
                ),
            )
            for group in groups
        ],
    )


def _scoped_system(
    system: SystemStatus | None, allowed: list[RepoGroup], scope: RemoteRepoScope
) -> SystemStatus | None:
    """A scoped session's host figures: only the pools its visible containers use.

    Mem, Swap, Load and the ``/`` disk are host-level and stay; a pool that only
    an excluded repository's containers use would leak its name and usage.
    """
    if system is None or not scope.excluded:
        return system
    visible = set(pool_names(allowed))
    return replace(system, pools=tuple(p for p in system.pools if p.name in visible))


def host_status(system: SystemStatus | None) -> HostStatus | None:
    """The host bar's figures; the terminal bar's segments and thresholds, classified here."""
    if system is None:
        return None
    segments: list[HostSegment] = []
    pools = iter(system.pools)
    for seg in host_segments(system):
        if seg.kind == "load":
            if system.load is not None:
                segments.append(
                    HostSegment(
                        kind="load",
                        label="Load",
                        text=f"{seg.numbers.strip()} / {system.load.cpus}",
                        short=seg.numbers.strip(),
                        level=seg.lvl,
                    )
                )
            continue
        segments.append(
            HostSegment(
                kind=seg.kind,
                label=seg.label,
                text=seg.numbers,
                short=seg.short,
                fraction=min(1.0, max(0.0, seg.used)),
                level=seg.lvl,
                pool=next(pools).name if seg.kind == "pool" else None,
            )
        )
    return HostStatus(segments=segments) if segments else None


def _child_relation(
    info: ContainerInfo,
    prefixes: list[str],
    parent_repos: dict[str, str],
    scope: RemoteRepoScope,
) -> ChildRelation | None:
    if info.child is None:
        return None
    parent = info.child.orchestrator
    prefix = parent_repos.get(parent)
    if prefix is None:
        prefix = next((p for p in prefixes if parent.startswith(f"{p}-")), info.repo)
    hidden = not scope.allows(prefix)
    return ChildRelation(
        orchestrator=None if hidden else parent,
        orchestrator_short_name=(
            "hidden orchestrator" if hidden else parent.removeprefix(f"{prefix}-")
        ),
        state=info.child.state,
        runner=info.child.runner,
    )


def _load_level(value: float | None, capacity: float | None) -> LoadLevel:
    if value is None or capacity is None or capacity <= 0:
        return "ok"
    if value > capacity * 0.9:
        return "hi"
    return "mid" if value >= capacity * 0.5 else "ok"


def _live_sessions(groups: Iterable[RepoGroup]) -> Counter[SessionKey]:
    """In how many of these containers each session is live."""
    seen: Counter[SessionKey] = Counter()
    for group in groups:
        for info in group.containers:
            seen.update(
                {
                    (summary.agent, mark.session_id)
                    for summary in info.agent_status
                    for mark in summary.sessions
                    if mark.session_id
                }
            )
    return seen


def _identity(
    agent: str, session_id: str | None, ambiguous: Collection[SessionKey]
) -> Literal["unique", "missing", "ambiguous"]:
    if not session_id:
        return "missing"
    return "ambiguous" if (agent, session_id) in ambiguous else "unique"


def _context_session(info: ContainerInfo) -> int | None:
    """The position in `_sessions` of the session whose context the card shows."""
    fullest = fullest_context(info.agent_status)
    position = 0
    for summary in info.agent_status:
        for mark in summary.sessions:
            if mark is fullest:
                return position
            position += 1
        if not summary.sessions:
            position += max(summary.count, 1)  # as `agent_compact_marks` stands in
    return None


def _sessions(
    info: ContainerInfo, now: datetime, ambiguous: Collection[SessionKey]
) -> list[CardSession]:
    result = []
    for summary in info.agent_status:
        if summary.sessions:
            for source in summary.sessions:
                cache = session_cache(source, now)
                stamp = source.last_event_at or source.since
                if (
                    not source.session_id
                    and summary.activity
                    and summary.activity.state == source.state
                ):
                    stamp = summary.activity.last_event_at or stamp
                result.append(
                    CardSession(
                        agent=summary.agent,
                        state=source.state,
                        state_age_seconds=max(0.0, (now - source.since).total_seconds())
                        if source.since
                        else None,
                        session_id=source.session_id,
                        latest_task=source.latest_task,
                        title=session_display_title(summary.agent, source.profile, source.title),
                        context=card_context(source.context),
                        activity_age_seconds=max(0.0, (now - stamp).total_seconds())
                        if stamp
                        else None,
                        recent_idle=is_recent_idle(source.state, stamp, now, RECENT_IDLE),
                        cache_state=cache.state if cache else None,
                        cache_age_seconds=cache.age_seconds if cache else None,
                        model=source.model,
                        quota_account=source.quota_account,
                        identity=_identity(summary.agent, source.session_id, ambiguous),
                        profile=source.profile,
                        title_is_fallback=source.title_is_fallback or not source.title,
                        title_is_generic=is_generic_title(
                            source.title, fallback=source.title_is_fallback
                        ),
                        route=None
                        if source.route is None
                        else CardRoute(
                            source=source.route.source,
                            route=source.route.route,
                            profile=source.route.profile,
                            builtin=source.route.builtin,
                        ),
                    )
                )
        else:
            for mark in agent_compact_marks((summary,), now, activity_age=True):
                result.append(
                    CardSession(
                        agent=summary.agent,
                        state=mark.state,
                        activity_age_seconds=max(0.0, (now - mark.stamp).total_seconds())
                        if mark.stamp
                        else None,
                        recent_idle=is_recent_idle(mark.state, mark.stamp, now, RECENT_IDLE),
                    )
                )
    return result


def card_context(judgment: ContextJudgment | None) -> CardContext | None:
    """The state service's judgment as the browser shows it; None when unknown."""
    if judgment is None:
        return None
    return CardContext(
        context_tokens=judgment.tokens,
        context_window=judgment.window,
        context_percent=judgment.percent,
        context_urgency=judgment.urgency,
        context_label=LABELS[judgment.urgency],
        context_reason=context_reason(judgment),
    )


@dataclass(frozen=True)
class CardScope:
    """What a card needs from beyond its own container, over the visible ones only."""

    live: frozenset[SessionKey] = frozenset()
    ambiguous: frozenset[SessionKey] = frozenset()
    ended: Mapping[str, EndedSession] = field(default_factory=dict)
    """Each container's last active ended session, by instance uuid."""
    unread: frozenset[str] = frozenset()
    """Containers whose live agents could not all be read: a session may still run."""

    @classmethod
    def of(
        cls,
        snapshot: Snapshot,
        scope: RemoteRepoScope,
        ended: Mapping[str, EndedSession] | None = None,
    ) -> CardScope:
        allowed = [g for g in snapshot.groups if scope.allows(g.prefix)]
        seen = _live_sessions(allowed)
        return cls(
            live=frozenset(seen),
            ambiguous=frozenset(key for key, count in seen.items() if count > 1),
            ended=ended or {},
            unread=frozenset(
                info.name
                for group in allowed
                if not group.agent_state_complete
                for info in group.containers
                if info.state.lower() == "running"
            ),
        )


def _latest_session(
    info: ContainerInfo, sessions: Sequence[CardSession], now: datetime, visible: CardScope
) -> CardLatestSession | None:
    """The container's most recently active session, live or ended.

    None when the newest one has no identity to open: an older session would be
    named as the latest work. A live session without a known activity time
    cannot be placed and is left out.
    """
    timed = [(s.activity_age_seconds, s) for s in sessions if s.activity_age_seconds is not None]
    newest = min(timed, key=lambda pair: pair[0], default=None)
    ended = visible.ended.get(info.uuid) if info.uuid else None
    if ended is not None and (ended.agent, ended.session_id) in visible.live:
        ended = None
    if ended is not None and ended.prefix == info.repo:
        age = max(0.0, (now - ended.last_activity).total_seconds())
        if newest is None or age < newest[0]:
            return CardLatestSession(
                prefix=ended.prefix,
                agent=ended.agent,
                session_id=ended.session_id,
                title=ended.title,
                title_is_fallback=ended.title_is_fallback,
                title_is_generic=ended.title_is_generic,
                live=None if info.name in visible.unread else False,
                activity_age_seconds=age,
            )
    if (
        newest is None
        or newest[1].identity != "unique"
        or not newest[1].session_id
        or not info.repo
    ):
        return None
    age, session = newest
    return CardLatestSession(
        prefix=info.repo,
        agent=session.agent,
        session_id=newest[1].session_id,
        title=session.title or "",
        title_is_fallback=session.title_is_fallback,
        title_is_generic=session.title_is_generic,
        live=True,
        activity_age_seconds=age,
    )


def container_card(
    info: ContainerInfo, snapshot: Snapshot, now: datetime, visible: CardScope
) -> ContainerCard:
    system = snapshot.system
    host_cpus = system.load.cpus if system and system.load else None
    host_memory = system.memory.total if system and system.memory else None
    cores = _parse_cpu_limit(info.cpu_limit)
    memory = _parse_memory_limit(info.memory_limit)
    raw_memory = (info.memory_limit or "").strip()
    if host_memory and raw_memory.endswith("%") and raw_memory[:-1].isdigit():
        percentage = int(raw_memory[:-1])
        if 0 < percentage <= 100:
            memory = host_memory * percentage // 100
    capacity = cores or host_cpus
    sessions = _sessions(info, now, visible.ambiguous)
    fullest = fullest_context(info.agent_status)
    context = card_context(fullest.context) if fullest else None
    marks = [
        mark
        for summary in info.agent_status
        if summary.agent == "claude"
        for mark in summary.sessions
    ]
    from jailbee.state_service.history import aggregate_fresh_tokens

    cached = [mark.cache_read_tokens for mark in marks if mark.cache_read_tokens is not None]
    return ContainerCard(
        sessions=sessions,
        latest_session=_latest_session(info, sessions, now, visible),
        context=context,
        context_session=_context_session(info) if context is not None else None,
        fresh_tokens=aggregate_fresh_tokens(info.agent_status),
        cache_read_tokens=sum(cached) if cached and len(cached) == len(marks) else None,
        history=[
            HistorySample(
                at=sample.at,
                cpu_percent=sample.cpu_percent,
                memory_bytes=sample.memory_bytes,
                agent_state=sample.agent_state,
                fresh_tokens=sample.fresh_tokens,
                fresh_token_delta=sample.fresh_token_delta,
            )
            for sample in snapshot.resource_history.get(info.name, [])
        ],
        cpu=CardCPU(
            percent=info.cpu_percent,
            limit_cores=cores,
            load_level=_load_level(info.cpu_percent, capacity * 100 if capacity else None),
        ),
        memory=CardMemory(
            used_bytes=info.memory_usage,
            limit_bytes=memory,
            load_level=_load_level(info.memory_usage, memory or host_memory),
        ),
        pr=CardPr(
            number=info.pr_number,
            state=info.pr_state,
            slug=info.pr_slug if info.pr_slug and is_github_slug(info.pr_slug) else None,
        )
        if info.pr_number is not None
        else None,
        inbox_unread=info.inbox_unread,
        # One unreadable store makes the sum unavailable, never the other's count alone.
        outbox_pending=None
        if info.outbox_pr is None or info.outbox_issue is None
        else info.outbox_pr + info.outbox_issue,
        warnings=_warnings(info),
        network="strict"
        if info.network == "strict"
        else "loose"
        if info.network == "loose"
        else None,
        git=_card_git(info),
        exceptions=_card_exceptions(info, now),
    )


def _card_exceptions(info: ContainerInfo, now: datetime) -> CardExceptions:
    """The baseline deviations, mount letters and TTL buckets from the shared core."""
    loose = info.network == "loose"
    return CardExceptions(
        loose=loose,
        loose_seconds_left=(info.loose_until - now).total_seconds()
        if loose and info.loose_until is not None
        else None,
        mounts=[
            CardMount(
                kind=m.kind,
                letter=m.letter,
                attached=m.attached,
                configured=m.configured if info.configured_mounts_known else None,
                seconds_left=None if m.left is None else max(0.0, m.left.total_seconds()),
                level=m.level,
                mode=info.mount_modes.get(m.kind) if m.attached else None,
                expiry_known=not m.attached or m.kind not in info.mount_until_unreadable,
            )
            for m in mount_states(info, now)
        ],
        egress=list(info.egress_extra),
        egress_known=info.egress_known,
        loose_expiry_known=not loose or not info.loose_until_unreadable,
        mounts_known=info.mounts_known,
        mounts_access="live" if info.state in ("Running", "Frozen") else "configured",
    )


def _count(value: str) -> int | None:
    return int(value) if value.isdigit() else None


def _diff_text(value: str) -> str | None:
    return value if value not in ("?", "—", "") else None


def _card_git(info: ContainerInfo) -> CardGit:
    """The SYNC column's facts from the gathered git status; nothing is probed here."""
    gs = info.git_status
    # A mount-mode container has no clone: its Git facts do not exist.
    applicable = info.mode != "mount"
    if gs is None or not applicable:
        return CardGit(ahead=None, behind=None, applicable=applicable)
    sync = gs.sync_target
    target: Literal["host", "orchestrator", "pr"] | None = None
    if sync is not None:
        if sync.kind == "parent" or (sync.fallback and sync.parent is not None):
            target = "orchestrator"
        elif sync.kind == "pr" or sync.fallback:
            target = "pr"
        else:
            target = "host"
    return CardGit(
        ahead=_count(gs.ahead_count),
        behind=_count(gs.behind_count),
        target=target,
        fallback=sync is not None and sync.fallback,
        diff=_diff_text(gs.target_diff),
        ref_label=sync_target_text(gs) if sync is not None else None,
        applicable=True,
        wt=_diff_text(gs.wt),
        target_missing=gs.behind_count == BEHIND_UNKNOWN,
        predicted_conflict={"ok": False, "conflict": True}.get(gs.conflict),
        unmerged=gs.unmerged,
        in_progress=None if gs.in_progress == "?" else gs.in_progress,
    )


def _warnings(info: ContainerInfo) -> list[CardWarning]:
    """What needs the operator, the more pressing first; each kind at most once.

    Conflicts open in the container now and a predicted one are different facts
    and can hold together: the prediction is about a merge nobody ran.
    """
    found: list[CardWarning] = []
    git = info.git_status
    if git is not None and git.unmerged:
        files = "file" if git.unmerged == 1 else "files"
        label = f"Unresolved conflicts in {git.unmerged} {files}"
        found.append(CardWarning(kind="unresolved", label=label))
    if git is not None and git.conflict == "conflict":
        found.append(CardWarning(kind="conflict", label="Predicted merge conflict"))
    if row_phase(info) == "failed":
        found.append(CardWarning(kind="failed_job", label="Failed job"))
    return found


_ERROR_LIMIT = 240
_QUOTED_PATH = re.compile(r"""(["'`])/(?:[^/\n]+/)+([^/\n]*?)/?\1""")
_PATH = re.compile(r"(?<![\w./…-])/(?:[^\s/'\"`:]+/)+([^\s/'\"`:]*)")


def error_line(text: str | None) -> str | None:
    """A recorded failure as one bounded line, each absolute path cut to its last part."""
    line = " ".join((text or "").split())
    if not line:
        return None
    line = _QUOTED_PATH.sub(r"\1…/\2\1", line)
    line = _PATH.sub(r"…/\1", line)
    return line if len(line) <= _ERROR_LIMIT else line[: _ERROR_LIMIT - 1] + "…"


def _job_visible(info: ContainerInfo, snapshot: Snapshot) -> bool:
    from jailbee.state_service.dismissed_jobs import fingerprint

    return fingerprint(info) not in snapshot.dismissed_jobs


def _job(info: ContainerInfo) -> ContainerJob | None:
    """The lifecycle job of ``info``, the row the terminal queue lists for it."""
    from jailbee.state_service.dismissed_jobs import fingerprint

    row = job_row(info)
    return (
        None
        if row is None
        else ContainerJob(
            label=row.phase,
            failed=row.failed,
            identity=fingerprint(info),
            kind=info.job_kind,
            phase=info.job_phase,
            error=error_line(info.job_error),
        )
    )


def _child_needs(groups: Iterable[RepoGroup]) -> dict[str, Counter[str]]:
    """Each orchestrator's children that wait, failed or could not be read, by the visible rows."""
    found: dict[str, Counter[str]] = {}
    for group in groups:
        for info in group.containers:
            if info.child is None:
                continue
            states = {
                state
                for summary in info.agent_status
                for state in (summary.state, *(mark.state for mark in summary.sessions))
            }
            found.setdefault(info.child.orchestrator, Counter()).update(
                waiting="waiting" in states,
                error=any(state.startswith(ERROR_PREFIX) for state in states),
                unknown=info.state == "Running" and not group.agent_state_complete,
            )
    return found


def _rows(
    group: RepoGroup,
    specs: list[FieldSpec[ContainerInfo]],
    prefixes: list[str],
    parent_repos: dict[str, str],
    child_counts: Counter[str],
    active_children: Counter[str],
    child_states: dict[str, Counter[str]],
    needs: Mapping[str, Counter[str]],
    scope: RemoteRepoScope,
    now: datetime,
    snapshot: Snapshot,
    visible: CardScope,
    *,
    session_options: Callable[[RepoGroup, ContainerInfo], NewSessionOptions | None] | None,
) -> list[ContainerRow]:
    containers = group.containers
    layout = fork_layout(containers)
    return [
        ContainerRow(
            name=info.name,
            short_name=info.shown_name,
            agent=agent_state(info),
            agent_recent_idle=next(
                (
                    format_duration_coarse(now - mark.stamp)
                    for mark in agent_compact_marks(
                        info.agent_status, now, recent_idle=RECENT_IDLE, activity_age=True
                    )
                    if mark.state == "idle" and mark.emphasized and mark.stamp is not None
                ),
                None,
            ),
            state=info.state,
            actions_key=json.dumps(
                [
                    group.repo_root is not None,
                    info.state,
                    info.alias,
                    info.network,
                    info.mode,
                    info.outbox_pr,
                    info.outbox_issue,
                    info.git_status.pending_pr_actions if info.git_status else None,
                    info.git_status.pending_issue_actions if info.git_status else None,
                    info.git_status.ahead_of_host if info.git_status else None,
                ],
                separators=(",", ":"),
            ),
            phase=row_phase(info),
            create_phase=info.job_phase if live_create(info) else None,
            # The browser marks an orchestrator with an icon (``orchestrator``),
            # so its name cell drops the terminal's glyph.
            cells=[info.shown_name if s.name == "name" else _plain(s.cell(info)) for s in specs],
            card=container_card(info, snapshot, now, visible),
            new_session=session_options(group, info) if session_options else None,
            depth=layout.depth.get(info.name, 0),
            orchestrator=info.grant is not None,
            child_count=child_counts[info.name],
            active_child_count=active_children[info.name],
            waiting_child_count=needs.get(info.name, Counter())["waiting"],
            error_child_count=needs.get(info.name, Counter())["error"],
            unknown_child_count=needs.get(info.name, Counter())["unknown"],
            child_states=dict(child_states.get(info.name, {})),
            child=_child_relation(info, prefixes, parent_repos, scope),
            job=_job(info) if _job_visible(info, snapshot) else None,
        )
        for info in containers
    ]
