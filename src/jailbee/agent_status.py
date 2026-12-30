"""Which agent sessions are live: the input to the AGENT column.

An agent's session files say what state a session is in. They do not say
whether it is still running. Each container records its sessions in its own
private overlay (`AccountAdapter.session_home`), and a killed session leaves
its file behind: one real `sessions/` directory held 79 files, 3 of them live.
A file is therefore believed only when a process of *that* container matches
it on both its innermost namespace pid and its start time, which rejects a
stale file and a recycled pid alike. Another container's files are never
consulted, so its sessions cannot be mistaken for, or forged as, this one's.

The matching half is pure and imports nothing from jailbee but the models, so
it is tested without a /proc. `read_sessions` is the one function that
reaches the adapters, and it imports their registry lazily.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from jailbee.context_levels import ContextJudgment

if TYPE_CHECKING:
    from pathlib import Path

    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.lifecycle import ContainerInfo

log = logging.getLogger(__name__)

URGENCY: tuple[str, ...] = ("error", "waiting", "busy", "shell", "idle")
"""Known states, most urgent first. Any other state ranks after all of them.

`error` stands for every `error:<kind>` state: the latest turn ended in an API
error (quota, rate limit, auth, …) the agent gave up retrying, so nothing
moves until someone acts. `shell` is Claude Code's idle with a background
shell job still running: the agent wants nothing from you yet, but it is not
finished either.
"""

ERROR_PREFIX = "error:"


def error_state(kind: str) -> str:
    """The AGENT state of a session whose latest turn ended in an API error."""
    return f"{ERROR_PREFIX}{kind}"


def urgency(state: str) -> int:
    """`state`'s place in `URGENCY`; unknown states rank after every known one."""
    family = "error" if state.startswith(ERROR_PREFIX) else state
    try:
        return URGENCY.index(family)
    except ValueError:
        return len(URGENCY)


type ActivityLookup = Callable[[str, AgentSession, int], AgentActivity | None]
"""`(container, session, host pid)` → what that session is doing, or None."""

type StateSettler = Callable[[str, int, str], str]
"""`(container, host pid, recorded state)` → the state to show for that session."""


@dataclass(frozen=True)
class ModelRoute:
    """What a session's observed model id says about the gateway route it asked for.

    ``native`` is a model's own id; it names itself, and says nothing of the
    backend when the session ran in a gateway profile. ``route`` is a route
    alias, which names its route. ``current_mapping`` is a tier alias resolved
    through today's configuration: the mapping may have been another one when
    the session ran. ``unresolved`` is an alias this repository's configuration
    does not know (another scope's, or a removed one).
    """

    source: Literal["native", "route", "current_mapping", "unresolved"]
    route: str | None = None
    profile: str | None = None
    """The profile a tier alias names."""
    builtin: bool = False
    """Whether ``route`` is one JailBee ships, so its key may be shortened for display."""


@dataclass(frozen=True)
class SessionMark:
    """One live session's state, for the per-session indicator in the AGENT cell."""

    state: str
    since: datetime | None = None
    session_id: str | None = None
    latest_task: str | None = None
    last_event_at: datetime | None = None
    context_tokens: int | None = None
    context_window: int | None = None
    fresh_tokens: int | None = None
    cache_read_tokens: int | None = None
    question_source: str | None = None
    question_title: str | None = None
    questions_known: bool = False
    model: str | None = None
    """The session's latest real model id, from its transcript; None when unknown."""
    profile: str | None = None
    cache_ttl_seconds: float | None = None
    """The prompt-cache TTL, set by the state service (`prompt_cache`)."""
    cache_write_ttl_seconds: float | None = None
    """The TTL the transcript says the latest cache write used; wins over the model rules."""
    title: str = ""
    title_is_fallback: bool = False
    """The agent gave no title: ``title`` is the first prompt or the generic "<Profile> session"."""
    route: ModelRoute | None = None
    """What ``model`` resolves to, set by the state service (`annotate_routes`)."""
    context: ContextJudgment | None = None
    """What the measured context calls for, set by the state service (`context_usage`)."""
    # Account evidence stays inside the gatherer; only its resolved row key crosses the wire.
    quota_grant: SkipJsonSchema[Annotated[tuple[str, str, str] | None, Field(exclude=True)]] = (
        field(default=None, repr=False, compare=False)
    )
    quota_account: tuple[str, str, str | None] | None = None


@dataclass(frozen=True)
class AgentSummary:
    """One agent's live sessions in one container, as the AGENT cell shows them.

    `state`, `since` and `waiting_for` belong to the most urgent session;
    `count` is how many live sessions this agent has in the container.
    `activity` comes from the live session with the latest valid event in a readable transcript.
    """

    agent: str
    state: str
    since: datetime | None
    waiting_for: str | None
    count: int
    activity: AgentActivity | None = None
    session_ids: tuple[str, ...] = ()
    """The live sessions' ids (those that have one), for attributing transcripts."""
    sessions: tuple[SessionMark, ...] = ()
    """Every live session's state, most urgent first (`count` entries; empty on old data)."""


def annotate_routes(info: ContainerInfo, aliases: Mapping[str, ModelRoute]) -> None:
    """Resolve every live session's observed model id against its repository's ``aliases``."""
    info.agent_status = tuple(
        replace(
            summary,
            sessions=tuple(
                replace(mark, route=_model_route(mark.model, aliases)) for mark in summary.sessions
            ),
        )
        for summary in info.agent_status
    )


def _model_route(model: str | None, aliases: Mapping[str, ModelRoute]) -> ModelRoute | None:
    if model is None:
        return None
    # `litellm_render.alias`/`level_alias`: every gateway alias starts so, no model id does.
    return aliases.get(model) or ModelRoute(
        "unresolved" if model.startswith(("jb.", "jb-")) else "native"
    )


def fullest_context(summaries: Iterable[AgentSummary]) -> SessionMark | None:
    """The live session holding the most tokens, the one a container card shows."""
    return max(
        (
            mark
            for summary in summaries
            for mark in summary.sessions
            if mark.context_tokens is not None
        ),
        key=lambda mark: mark.context_tokens or 0,
        default=None,
    )


def _rank(session: AgentSession) -> tuple[int, bool, float]:
    return rank_key(session.state, session.since)


def rank_key(state: str, since: datetime | None) -> tuple[int, bool, float]:
    """Most urgent first; undated last among equals.

    Among equal `waiting` states the longest wait comes first: it is the one
    to answer. Among any other equal states the latest change comes first, so
    a session idle since yesterday does not hide one that just finished.
    """
    rank = urgency(state)
    if since is None:
        return (rank, True, 0.0)
    stamp = since.timestamp()
    return (rank, False, stamp if state == "waiting" else -stamp)


def _one_per_process(sessions: Iterable[AgentSession]) -> list[AgentSession]:
    """When two files claim one (pid, start), the newer `updated_at` wins."""
    best: dict[tuple[int, int], AgentSession] = {}
    for session in sessions:
        key = (session.pid, session.proc_start)
        held = best.get(key)
        if held is None or _updated(session) > _updated(held):
            best[key] = session
    return list(best.values())


def _updated(session: AgentSession) -> int:
    return -1 if session.updated_at is None else session.updated_at


def _latest_task(activity: AgentActivity) -> str | None:
    timed = [event for event in activity.recent if event.at is not None]
    if timed:
        # Reverse keeps the last transcript event when timestamps tie.
        latest = max(reversed(timed), key=lambda event: event.at.timestamp() if event.at else 0)
        return latest.text
    if activity.recent:
        return activity.recent[-1].text
    # Without event ordering, one known label is usable; two are ambiguous.
    if activity.last_tool and activity.last_message:
        return None
    return activity.last_tool or activity.last_message


def summarize(
    live: Iterable[AgentSession],
    activity_for: Callable[[Sequence[AgentSession]], AgentActivity | None] | None = None,
    *,
    session_activity: Mapping[tuple[int, int], AgentActivity] | None = None,
) -> tuple[AgentSummary, ...]:
    """One summary per agent, most urgent first, agent name as the tiebreak.

    `activity_for` receives all live sessions of an agent, ordered by urgency.
    When the chosen activity carries an API error, the agent's state is
    `error:<kind>` from the error's time, and so is its session's mark.
    """
    by_agent: dict[str, list[AgentSession]] = {}
    for session in live:
        by_agent.setdefault(session.agent, []).append(session)
    ranked: list[tuple[tuple[int, bool, float], str, AgentSummary]] = []
    for agent, items in by_agent.items():
        ordered = sorted(items, key=_rank)
        top = ordered[0]
        activity = None if activity_for is None else activity_for(ordered)
        marks = []
        for session in ordered:
            found = (session_activity or {}).get((session.pid, session.proc_start))
            task = _latest_task(found) if found else None
            marks.append(
                SessionMark(
                    session.state,
                    session.since,
                    session.session_id,
                    " ".join(task.split())[:240] if task else None,
                    found.last_event_at if found else None,
                    found.context_tokens if found else None,
                    found.context_window if found else None,
                    found.fresh_tokens if found else None,
                    found.cache_read_tokens if found else None,
                    found.question_source if found else None,
                    found.question_title if found else None,
                    found.questions_known if found else False,
                    found.model if found else None,
                    profile=session.profile,
                    quota_grant=(session.runner, session.profile, session.quota_grant)
                    if session.runner and session.profile and session.quota_grant
                    else None,
                    cache_write_ttl_seconds=found.cache_write_ttl_seconds if found else None,
                    title=found.session_title if found else "",
                    title_is_fallback=found.session_title_is_fallback if found else False,
                )
            )
        state, since, waiting_for = top.state, top.since, top.waiting_for
        if activity is not None and activity.api_error is not None:
            error = activity.api_error
            state, since, waiting_for = error_state(error.kind), error.at, None
            # The activity carries the state of the session it was read from.
            failed = next(
                (
                    i
                    for i, session in enumerate(ordered)
                    if (session_activity or {}).get((session.pid, session.proc_start)) is not None
                    and (session_activity or {})[(session.pid, session.proc_start)].api_error
                    == error
                ),
                next((i for i, m in enumerate(marks) if m.state == activity.state), 0),
            )
            marks[failed] = replace(marks[failed], state=state, since=since)
            marks.sort(key=lambda m: rank_key(m.state, m.since))
        summary = AgentSummary(
            agent=agent,
            state=state,
            since=since,
            waiting_for=waiting_for,
            count=len(items),
            activity=activity,
            session_ids=tuple(s.session_id for s in ordered if s.session_id),
            sessions=tuple(marks),
        )
        ranked.append((rank_key(state, since), agent, summary))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return tuple(summary for _, _, summary in ranked)


def _speaks_over(found: AgentActivity, chosen: AgentActivity) -> bool:
    """Whether `found` should speak for the agent instead of the earlier-ranked `chosen`.

    A session stuck on an API error wins; otherwise the later event wins, and
    the strict comparison keeps rank order for equal or unknown event dates.
    """
    if (found.api_error is None) != (chosen.api_error is None):
        return found.api_error is not None
    if found.last_event_at is None:
        return False
    return chosen.last_event_at is None or found.last_event_at > chosen.last_event_at


def _lookup_for(
    container: str, host_pids: Mapping[tuple[int, int], int], activity: ActivityLookup | None
) -> Callable[[Sequence[AgentSession]], AgentActivity | None] | None:
    if activity is None:
        return None

    def lookup(sessions: Sequence[AgentSession]) -> AgentActivity | None:
        chosen: AgentActivity | None = None
        for session in sessions:
            found = activity(container, session, host_pids[(session.pid, session.proc_start)])
            if found is None:
                continue
            if chosen is None or _speaks_over(found, chosen):
                chosen = replace(found, state=session.state, since=session.since)
        return chosen

    return lookup


def match_sessions(
    sessions: Mapping[str, Sequence[AgentSession]],
    processes: Mapping[str, Mapping[int, int]],
    nspid: Callable[[int], int | None],
    activity: ActivityLookup | None = None,
    *,
    settle: StateSettler | None = None,
) -> dict[str, tuple[AgentSummary, ...]]:
    """Container name → its live agents, most urgent first.

    `sessions` maps each container to what its own session homes recorded;
    a container is matched against its own sessions only. `processes` maps
    each container to its host pids and their start times
    (`procstat.ProcSample.starttime`). `nspid` turns a host pid into the pid
    the process has in its own namespace, and is called only for a process
    whose start time one of the container's sessions claims: about one read
    per live session, not one per process. Every container in `processes`
    gets an entry. `activity`, when given, is asked about every live session
    with the container name and the session's host pid;
    it must not raise. `settle`, when given, turns each live session's
    recorded state into the one shown (an idle session whose only background
    job is the inbox follower reads `idle`, not `shell`); ranking uses the
    shown state. It must not raise either.
    """
    out: dict[str, tuple[AgentSummary, ...]] = {}
    for name, procs in processes.items():
        by_start: dict[int, list[AgentSession]] = {}
        for session in _one_per_process(sessions.get(name, ())):
            by_start.setdefault(session.proc_start, []).append(session)
        live: dict[tuple[int, int], AgentSession] = {}
        host_pids: dict[tuple[int, int], int] = {}
        for host_pid, start in procs.items():
            claims = by_start.get(start)
            if not claims:
                continue
            inner = nspid(host_pid)
            for session in claims:
                if session.pid == inner:
                    if settle is not None:
                        shown = settle(name, host_pid, session.state)
                        if shown != session.state:
                            session = replace(session, state=shown)
                    live[(session.pid, session.proc_start)] = session
                    host_pids[(session.pid, session.proc_start)] = host_pid
        found_activity: dict[tuple[int, int], AgentActivity] = {}

        def retain(
            container: str,
            session: AgentSession,
            host_pid: int,
            held: dict[tuple[int, int], AgentActivity] = found_activity,
        ) -> AgentActivity | None:
            found = activity(container, session, host_pid) if activity else None
            if found is not None:
                held[(session.pid, session.proc_start)] = found
            return found

        out[name] = summarize(
            live.values(),
            _lookup_for(name, host_pids, retain if activity else None),
            session_activity=found_activity,
        )
    return out


def read_sessions(
    homes: Iterable[tuple[str, str, Path]], *, strict: bool = False
) -> dict[str, list[AgentSession]]:
    """Each container's recorded sessions, from `(container, agent, session home)`.

    Each distinct triple is read once. Only containers with at least one
    session appear. An agent with no adapter contributes nothing. An adapter
    that raises contributes nothing either: its contract says it never does,
    but it parses an undocumented format, and a bug there must not end the
    dashboard's refresh tick.
    """
    from jailbee.accounts.adapters import base

    by_container: dict[str, list[AgentSession]] = {}
    for container, name, home in dict.fromkeys(homes):
        try:
            adapter = base.get_adapter(name)
        except KeyError:
            if strict:
                raise
            continue
        try:
            if strict:
                reader = getattr(adapter, "read_sessions_strict", None)
                if reader is None:
                    raise RuntimeError(f"agent {name} does not support strict session discovery")
                found = reader(home)
            else:
                found = adapter.read_sessions(home)
        except Exception:  # dashboard reads are best-effort
            if strict:
                raise
            log.debug("reading %s sessions under %s failed", name, home, exc_info=True)
            continue
        if found:
            by_container.setdefault(container, []).extend(found)
    return by_container
