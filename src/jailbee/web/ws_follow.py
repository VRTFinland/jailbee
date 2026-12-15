"""One WebSocket's transcript subscriptions: validate, follow, forget.

A subscription is validated exactly as the REST transcript endpoints
validate (repo scope, the repository's own agents, the source's id checks),
and a refusal is one `SubscribeError` with the same text for every reason.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, NamedTuple, Protocol

from starlette.concurrency import run_in_threadpool

from jailbee.agent_status import context_level
from jailbee.web import chat
from jailbee.web.container_sessions import live_session_state, session_liveness
from jailbee.web.protocol import (
    SHELL_COMMAND_LIMIT,
    CardContext,
    ChatAvailability,
    FollowKey,
    FollowShell,
    FollowSubagent,
    MetaMode,
    RenderedEntry,
    Subscribe,
    SubscribeError,
    TranscriptAppend,
    Unsubscribe,
)
from jailbee.web.session_file_links import session_link_base
from jailbee.web.transcript_render import render_entries

if TYPE_CHECKING:
    from jailbee.transcripts.base import ShellActivity, SubagentActivity
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import _Message
    from jailbee.web.transcript_follow import Follower

Send = Callable[["_Message"], Awaitable[None]]
Authorized = Callable[[], Awaitable[bool]]
"""Whether the connection's session is still live; closes the socket when not."""

UNKNOWN_SESSION = "Unknown session"
MAX_SUBSCRIPTIONS = 32
"""Followed transcripts per socket; each holds a file watch and a read position."""
TOO_MANY_SUBSCRIPTIONS = "Too many subscriptions"

CHAT_CACHE_LIMIT = 512
"""Sessions whose last availability is kept; the least recently observed goes first."""
CHAT_CACHE_POLLS = 3
"""A cached availability older than this many poll intervals is not reported."""
CHAT_CACHE_MAX_AGE = 30.0
"""The age bound, in seconds, when polling is off or faster than it implies."""


class _InSession(Protocol):
    @property
    def prefix(self) -> str: ...
    @property
    def agent(self) -> str: ...
    @property
    def session_id(self) -> str: ...


def remember_chat(
    cache: dict[tuple[str, str, str], tuple[ChatAvailability, float]],
    session: tuple[str, str, str],
    status: ChatAvailability,
    *,
    now: float,
) -> None:
    """Record ``status`` as observed at ``now``; bounded to `CHAT_CACHE_LIMIT`."""
    cache.pop(session, None)
    cache[session] = (status, now)
    while len(cache) > CHAT_CACHE_LIMIT:
        cache.pop(next(iter(cache)))


def cached_chat(
    cache: dict[tuple[str, str, str], tuple[ChatAvailability, float]],
    session: tuple[str, str, str],
    *,
    now: float,
    max_age: float,
) -> ChatAvailability | None:
    """The last observed availability, unless it is older than ``max_age`` seconds.

    An old value (say "available" for a container stopped since) would be sent
    as current until the first probe returns, and a send then refused.
    """
    held = cache.get(session)
    if held is None or now - held[1] > max_age:
        return None
    return held[0]


class SessionRef(NamedTuple):
    """One agent session: what follows and drafts are grouped by."""

    prefix: str
    agent: str
    session_id: str

    @classmethod
    def of(cls, key: _InSession) -> SessionRef:
        return cls(key.prefix, key.agent, key.session_id)


def _wire_shells(rows: tuple[ShellActivity, ...]) -> list[FollowShell]:
    return [
        FollowShell(
            task_id=row.task_id,
            kind=row.kind,
            description=row.description,
            command=row.command
            if len(row.command) <= SHELL_COMMAND_LIMIT
            else row.command[: SHELL_COMMAND_LIMIT - 1] + "…",
            started_at=row.started_at,
            status="running" if row.ended_at is None else "finished",
            ended_at=row.ended_at,
            outcome=row.outcome,
            exit_code=row.exit_code,
        )
        for row in rows
    ]


def _wire_subagents(rows: tuple[SubagentActivity, ...]) -> list[FollowSubagent]:
    return [
        FollowSubagent(
            agent_id=row.agent_id,
            agent_type=row.agent_type,
            description=row.description,
            started_at=row.started_at,
            status="running" if row.ended_at is None else "finished",
            ended_at=row.ended_at,
        )
        for row in rows
    ]


class _Absence(NamedTuple):
    seq: int
    since: datetime


class ConnectionFollows:
    """The subscriptions of one connection; `close` when the socket ends."""

    def __init__(self, ctx: WebContext, send: Send, authorized: Authorized) -> None:
        self._ctx = ctx
        self._send = send
        self._authorized = authorized
        self._followers: dict[FollowKey, Follower] = {}
        self._chat_tasks: dict[FollowKey, asyncio.Task[None]] = {}
        self._states: dict[FollowKey, str | None] = {}
        self._contexts: dict[FollowKey, CardContext | None] = {}
        self._exited: set[FollowKey] = set()
        self._absence: dict[FollowKey, _Absence] = {}

    async def handle(self, message: Subscribe | Unsubscribe) -> None:
        if isinstance(message, Unsubscribe):
            self._drop(message.key)
            return
        await self._subscribe(message.key, message.offset, message.meta)

    def sessions(self) -> set[SessionRef]:
        """Every followed transcript's session, its subagents' included: what
        this connection is shown."""
        return {SessionRef.of(key) for key in self._followers}

    def close(self) -> None:
        for key in list(self._followers):
            self._drop(key)

    async def _subscribe(self, key: FollowKey, offset: int, meta: MetaMode) -> None:
        self._drop(key)
        if len(self._followers) >= MAX_SUBSCRIPTIONS:
            await self._send(SubscribeError(key=key, message=TOO_MANY_SUBSCRIPTIONS))
            return
        ctx = self._ctx
        found = None
        if ctx.scope.allows(key.prefix):
            await ctx.homes_ready()
            found = await run_in_threadpool(
                ctx.repo_sessions.transcript_file,
                key.prefix,
                key.agent,
                key.session_id,
                key.subagent_id,
            )
        if found is None:
            await self._send(SubscribeError(key=key, message=UNKNOWN_SESSION))
            return
        source, path = found

        async def deliver(
            entries: list[RenderedEntry],
            next_offset: int,
            subagents: tuple[SubagentActivity, ...] | None,
            shells: tuple[ShellActivity, ...] | None,
        ) -> None:
            if not await self._authorized():
                return  # revoked: the socket is closed, nothing more is sent
            status = (
                ChatAvailability(
                    available=False, code="unsupported_agent", message="Subagent chat unavailable"
                )
                if key.subagent_id
                else ChatAvailability(
                    available=False, code="permission_denied", message="Agent chat is disabled"
                )
                if not ctx.deps.agent_chat
                else cached_chat(
                    ctx.chat_status,
                    SessionRef.of(key),
                    now=ctx.deps.monotonic(),
                    max_age=max(
                        CHAT_CACHE_MAX_AGE, CHAT_CACHE_POLLS * (ctx.deps.chat_poll_seconds or 0)
                    ),
                )
                or ChatAvailability(
                    available=False, code="checking", message="Checking availability"
                )
            )
            await self._send(
                TranscriptAppend(
                    key=key,
                    entries=entries,
                    offset=next_offset,
                    chat=status,
                    agent_state=self._state(key),
                    context=self._context(key),
                    subagents=_wire_subagents(
                        tuple(row for row in subagents if row.ended_at is not None)
                        if key in self._exited
                        else subagents
                    )
                    if subagents is not None
                    else None,
                    shells=_wire_shells(
                        tuple(row for row in shells if row.ended_at is not None)
                        if key in self._exited
                        else shells
                    )
                    if shells is not None
                    else None,
                )
            )

        base = await run_in_threadpool(
            session_link_base, ctx, key.prefix, key.agent, key.session_id, key.subagent_id
        )
        await self._update_liveness(key)
        self._followers[key] = ctx.follows.follow(
            key,
            source,
            path,
            offset,
            deliver,
            meta,
            render=lambda entries, mode: render_entries(
                entries, ctx.render_cache, mode, link_base=base
            ),
        )
        self._states[key] = self._state(key)
        self._contexts[key] = self._context(key)
        if ctx.deps.agent_chat and key.subagent_id is None:
            self._chat_tasks[key] = asyncio.create_task(self._watch_chat(key))

    async def refresh_states(self) -> None:
        """Publish live state from snapshot wake-ups, independently of chat rights."""
        for key, follower in list(self._followers.items()):
            follower.refresh_subagents()
            current = self._state(key)
            context = self._context(key)
            was_exited = key in self._exited
            await self._update_liveness(key)
            exited = key in self._exited
            if key.subagent_id is not None or (
                current == self._states.get(key)
                and context == self._contexts.get(key)
                and exited == was_exited
            ):
                continue
            if not await self._authorized():
                return
            self._states[key] = current
            self._contexts[key] = context
            rows = follower.visible_subagents(exited=exited)
            previous_rows = follower.visible_subagents(exited=was_exited)
            shells = follower.visible_shells(exited=exited)
            previous_shells = follower.visible_shells(exited=was_exited)
            await self._send(
                TranscriptAppend(
                    key=key,
                    entries=[],
                    offset=follower.offset,
                    agent_state=current,
                    context=context,
                    subagents=_wire_subagents(rows)
                    if rows is not None and rows != previous_rows
                    else None,
                    shells=_wire_shells(shells)
                    if shells is not None and shells != previous_shells
                    else None,
                )
            )

    async def _update_liveness(self, key: FollowKey) -> None:
        if key.subagent_id is not None:
            return
        snapshot = self._ctx.hub.latest()
        if self._ctx.hub.status() is not None:
            self._absence.pop(key, None)
            return

        state = session_liveness(snapshot, key.prefix, key.agent, key.session_id)
        if state == "exited" and snapshot is not None:
            previous = self._absence.get(key)
            if previous is None or snapshot.seq not in (previous.seq, previous.seq + 1):
                self._absence[key] = _Absence(snapshot.seq, snapshot.gathered_at)
            elif snapshot.seq != previous.seq:
                if snapshot.gathered_at < previous.since:
                    self._absence[key] = _Absence(snapshot.seq, snapshot.gathered_at)
                else:
                    if snapshot.gathered_at - previous.since >= timedelta(seconds=5):
                        self._exited.add(key)
                    self._absence[key] = _Absence(snapshot.seq, previous.since)
        else:
            self._absence.pop(key, None)
            if state is not None:
                self._exited.discard(key)

    def _context(self, key: FollowKey) -> CardContext | None:
        snapshot = self._ctx.hub.latest()
        if snapshot is None or key.subagent_id is not None:
            return None
        matches = [
            mark
            for group in snapshot.groups
            if group.prefix == key.prefix
            for container in group.containers
            for summary in container.agent_status
            if summary.agent == key.agent
            for mark in summary.sessions
            if mark.session_id == key.session_id
        ]
        if len(matches) != 1:
            return None
        mark = matches[0]
        tokens = mark.context_tokens
        if tokens is None:
            return None
        level = context_level(tokens, mark.context_window, mark.model, snapshot.context_levels)
        if level is None:
            return None
        return CardContext(
            context_tokens=tokens, context_window=mark.context_window, context_level=level
        )

    def _state(self, key: FollowKey) -> str | None:
        if key.subagent_id is not None:
            return None
        return live_session_state(self._ctx.hub.latest(), key.prefix, key.agent, key.session_id)

    async def _watch_chat(self, key: FollowKey) -> None:
        async def availability() -> ChatAvailability | None:
            if not self._ctx.deps.agent_chat or key.subagent_id is not None:
                return None
            return await run_in_threadpool(
                chat.availability, self._ctx, key.prefix, key.agent, key.session_id
            )

        previous = await availability()
        if previous is not None:
            self._remember_chat(key, previous)
        if previous is not None and await self._authorized() and key in self._followers:
            await self._send(
                TranscriptAppend(
                    key=key,
                    entries=[],
                    offset=self._followers[key].offset,
                    chat=previous,
                    agent_state=self._state(key),
                    context=self._context(key),
                )
            )
        while self._ctx.deps.chat_poll_seconds is not None:
            await asyncio.sleep(self._ctx.deps.chat_poll_seconds)
            if not await self._authorized():
                return
            current = await availability()
            if current is not None:
                self._remember_chat(key, current)
            if current != previous and key in self._followers:
                previous = current
                await self._send(
                    TranscriptAppend(
                        key=key,
                        entries=[],
                        offset=self._followers[key].offset,
                        chat=current,
                        agent_state=self._state(key),
                        context=self._context(key),
                    )
                )

    def _remember_chat(self, key: FollowKey, status: ChatAvailability) -> None:
        remember_chat(
            self._ctx.chat_status, SessionRef.of(key), status, now=self._ctx.deps.monotonic()
        )

    def _drop(self, key: FollowKey) -> None:
        self._states.pop(key, None)
        self._contexts.pop(key, None)
        self._exited.discard(key)
        self._absence.pop(key, None)
        task = self._chat_tasks.pop(key, None)
        if task is not None:
            task.cancel()
        follower = self._followers.pop(key, None)
        if follower is not None:
            self._ctx.follows.unfollow(follower)
