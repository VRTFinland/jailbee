"""`/api/ws`: the browser's live channel. Ported from codereader's `ws_routes.py`.

After the auth handshake (see `jailbee.web.protocol`) two loops run per
connection: one pushes the front page whenever the state hub wakes it, the
other reads client messages (transcript subscriptions, `ws_follow`) until the
browser goes away. Every send goes through one `_Outbox`, so the push loop
and live transcript appends never interleave on the socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from jailbee.dashboard.commands import refusal_reason
from jailbee.web import assets, card_settings
from jailbee.web.actions import BrowserActions
from jailbee.web.agent_sessions import (
    close_agent_session,
    open_agent_session,
    restart_agent_session,
    row_session_options,
)
from jailbee.web.auth import SessionInfo, token_hash
from jailbee.web.context import WebContext
from jailbee.web.deps import anonymous_session, get_context
from jailbee.web.orchestration import edit_orchestration
from jailbee.web.protocol import (
    CLOSE_BAD_MESSAGE,
    CLOSE_INTERNAL_ERROR,
    CLOSE_PROTOCOL_MISMATCH,
    CLOSE_UNAUTHORIZED,
    PROTOCOL_VERSION,
    ActionAccepted,
    AnswerQuestion,
    CardSettings,
    CardSettingsError,
    ClearFinished,
    ClearFinishedResult,
    ClientAuth,
    CloseAgentSession,
    ContainerDetails,
    ContainerDetailsError,
    ContainerDetailsRequest,
    ContainerDetailsView,
    DismissActions,
    DismissResult,
    DismissUserNotification,
    DraftUpdate,
    EditOrchestration,
    FrontPage,
    GetActionMenus,
    GetActionState,
    GetActionView,
    GetBulkActions,
    GetCardSettings,
    GetViewSettings,
    HistorySample,
    HostHistory,
    HostHistoryError,
    HostHistoryRequest,
    HostHistorySample,
    Locked,
    NotificationVisibility,
    OpenAgentSession,
    ProtocolError,
    QuestionAttention,
    QuestionResolved,
    ResolveResult,
    ResolveUserNotification,
    RestartAgentSession,
    RunBulkAction,
    RunMenuItem,
    RunMerge,
    ServerHello,
    SetCardSettings,
    SetViewSettings,
    Status,
    StopAction,
    Subscribe,
    Unlocked,
    Unsubscribe,
    UserNotifications,
    ViewSettings,
    ViewSettingsError,
    Visit,
    decode_client,
    encode,
)
from jailbee.web.state import Subscriber
from jailbee.web.view import CardScope, container_card, front_page_view
from jailbee.web.ws_drafts import ConnectionDrafts
from jailbee.web.ws_follow import ConnectionFollows, SessionRef

if TYPE_CHECKING:
    from jailbee.web.protocol import _Message

router = APIRouter()
log = logging.getLogger(__name__)

AUTH_TIMEOUT_SECONDS = 10.0


async def _authenticate(ws: WebSocket, ctx: WebContext) -> tuple[str, SessionInfo] | None:
    """Read the first message; close the socket and return None unless it logs in."""
    try:
        first = await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT_SECONDS)
    except (WebSocketDisconnect, TimeoutError):
        return None
    try:
        message = decode_client(first)
    except ProtocolError:
        await ws.close(code=CLOSE_BAD_MESSAGE, reason="Bad message")
        return None
    if not isinstance(message, ClientAuth):
        await ws.close(code=CLOSE_BAD_MESSAGE, reason="Expected auth")
        return None
    if message.v != PROTOCOL_VERSION:
        await ws.close(code=CLOSE_PROTOCOL_MISMATCH, reason="Protocol version mismatch")
        return None
    if not ctx.deps.auth_enabled:
        return message.token, anonymous_session(ctx.deps.clock())
    session = await run_in_threadpool(ctx.sessions.validate, message.token)
    if session is None:
        await ws.close(code=CLOSE_UNAUTHORIZED, reason="Invalid token")
        return None
    return message.token, session


class _Outbox:
    """Serialises sends on one socket. While the session is locked it carries
    `Locked`/`Unlocked` only: every other message is dropped, whoever sends it."""

    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws
        self._lock = asyncio.Lock()
        self.locked = False
        self.told: bool | None = False
        """The `locked` the browser was last told. None from the start of a
        notice until it is out: if its sender is cancelled, the next look at the
        session sends one again."""
        self.unlocked_since_push = False
        """Set by an unlock; the push loop clears it after sending afresh."""

    async def send(self, message: _Message, *, exclude_none: bool = False) -> None:
        async with self._lock:
            if self.locked:
                return
            await self._ws.send_text(message.model_dump_json(exclude_none=exclude_none))

    async def send_quietly(self, message: _Message, *, exclude_none: bool = False) -> None:
        """For background senders: a socket already gone is not an error."""
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await self.send(message, exclude_none=exclude_none)

    async def send_menus(self, menus: _Message) -> None:
        """A menu push: disabled means no action data, not a list of dead controls."""
        await self.send_quietly(menus, exclude_none=True)

    async def set_locked(self, locked: bool, *, missed_lock: bool = False) -> None:
        """Switch between data and quiet, telling the browser. Under the send
        lock, so no data frame is in flight once `Locked` has gone out.

        ``missed_lock``: a lock came and went unseen, so `Unlocked` is due
        even though this outbox was never quiet (#289).

        The caller may be cancelled at any await. Quiet starts before the first
        one, and ends only once `Unlocked` is out."""
        if locked:
            self.locked = True
            if not self.told:
                self.told = None
        async with self._lock:
            if self.told == locked and not missed_lock:
                return
            self.told = None
            notice: _Message = Locked() if locked else Unlocked()
            await self._ws.send_text(notice.model_dump_json())
            self.told = locked
            if not locked:
                self.locked = False
                self.unlocked_since_push = True


class _Lanes:
    """One connection's work that must not hold up its receive loop (#226).

    The receive loop reads every message at once and handles a light one
    (a run's acknowledgement, a dismissal, an answer) there and then. Work
    that waits on a worker thread or the state service goes to a lane: work
    in one lane runs in arrival order, lanes run side by side, so a slow bulk
    menu never delays a run's resolution and two runs still resolve in the
    order they were chosen.

    Every request carrying a ``request_id`` is answered. A job that fails
    unexpectedly (a bug, the state service gone) cannot answer in its own
    reply type, so ``on_failure`` closes the socket instead: the browser
    reconnects and resyncs, replaying what it still waits for.
    """

    def __init__(self, on_failure: Callable[[], Awaitable[None]]) -> None:
        self._queues: dict[str, asyncio.Queue[Callable[[], Awaitable[object]]]] = {}
        self._workers: list[asyncio.Task[None]] = []
        self._on_failure = on_failure

    def submit(self, lane: str, job: Callable[[], Awaitable[object]]) -> None:
        queue = self._queues.get(lane)
        if queue is None:
            queue = self._queues[lane] = asyncio.Queue()
            self._workers.append(asyncio.create_task(self._drain(queue)))
        queue.put_nowait(job)

    async def _drain(self, queue: asyncio.Queue[Callable[[], Awaitable[object]]]) -> None:
        while True:
            job = await queue.get()
            try:
                await job()
            except WebSocketDisconnect:
                log.debug("web socket request ended early", exc_info=True)
            except Exception:
                # Also a RuntimeError: a send to a socket already closed (the
                # close below is then a no-op) or the state service gone.
                log.exception("web socket request failed")
                await self._on_failure()

    async def aclose(self) -> None:
        for worker in self._workers:
            worker.cancel()
        for worker in self._workers:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await worker


SessionState = Literal["active", "locked", "gone"]


class _SessionGate:
    """What one connection's session may do right now: ``active`` (data flows),
    ``locked`` (quiet; the screen lock, #206) or ``gone`` (revoked or expired:
    the socket closes with 4001).

    Every send and every client request asks `state` first, and the answer
    switches the outbox there and then: a lock is honoured by the very next
    send, not by the watcher's next tick."""

    def __init__(
        self,
        ws: WebSocket,
        ctx: WebContext,
        token: str,
        outbox: _Outbox,
        subscriber: Subscriber,
        *,
        unlocks: int,
    ) -> None:
        """``unlocks``: the session's `LockStatus.unlocks` when it connected."""
        self._ws = ws
        self._ctx = ctx
        self._token = token
        self._outbox = outbox
        self._subscriber = subscriber
        self._state_lock = asyncio.Lock()
        self._unlocks = unlocks

    def _query(self) -> tuple[SessionState, int]:
        """The session's state, and its `LockStatus.unlocks`."""
        if not self._ctx.sessions.is_active(self._token):
            return "gone", 0
        lock = self._ctx.session_lock.status(self._token)
        # Revocation can remove the row after the liveness check. An absent
        # row is not an unlocked session.
        if lock is None:
            return "gone", 0
        return ("locked" if lock.state == "locked" else "active"), lock.unlocks

    async def state(self) -> SessionState:
        """The one query behind every send. ``gone`` closes the socket; a change
        between ``locked`` and ``active`` tells the browser (`Locked` once, or
        `Unlocked` and a fresh push). So does an unlock since the last look
        whose lock no look saw: a tab may have locked itself meanwhile (#289)."""
        if not self._ctx.deps.auth_enabled:
            return "active"
        # Apply each observation before starting the next one. Otherwise a
        # slower lookup can undo a newer lock notification on this socket.
        async with self._state_lock:
            state, unlocks = await run_in_threadpool(self._query)
            if state == "gone":
                with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                    await self._ws.close(code=CLOSE_UNAUTHORIZED, reason="Session revoked")
                return state
            locked = state == "locked"
            missed_lock = not locked and unlocks != self._unlocks
            if locked != self._outbox.told or missed_lock:
                await self._outbox.set_locked(locked, missed_lock=missed_lock)
                if not locked:
                    self._subscriber.notify()  # the push loop sends everything afresh
            # Only now: a look cancelled above told nobody, and the next one must.
            self._unlocks = unlocks
            return state

    async def alive(self) -> bool:
        """False once the session is revoked or logged out. A locked session is
        alive, but its outbox is quiet by the time this returns."""
        return await self.state() != "gone"


async def _watch_lock(gate: _SessionGate, poll: float) -> None:
    """Deliver `Locked`/`Unlocked` to a socket that sends nothing meanwhile
    (the lock may come from any tab sharing the token). Ends when the session
    is gone."""
    while await gate.state() != "gone":
        await asyncio.sleep(poll)


async def _push(
    ctx: WebContext,
    subscriber: Subscriber,
    gate: _SessionGate,
    outbox: _Outbox,
    follows: ConnectionFollows,
    actions: BrowserActions,
    drafts: ConnectionDrafts,
) -> None:
    """Send what changed on each wake-up; stop once the session is revoked."""
    last_view: FrontPage | None = None
    last_status: str | None = None
    last_notifications: UserNotifications | None = None
    last_snapshot: object = None
    last_stale: str | None = None
    last_view_revision = last_sessions_revision = -1
    while True:
        periodic_refresh = False
        try:
            await asyncio.wait_for(subscriber.wait(), timeout=ctx.deps.front_page_refresh_seconds)
        except TimeoutError:
            periodic_refresh = True
        state = await gate.state()
        if state == "gone":
            return
        if state == "locked":
            # Nothing is computed or marked as sent while locked.
            continue
        if outbox.unlocked_since_push:
            # The browser dropped its data when the lock came: send it all again.
            outbox.unlocked_since_push = False
            last_view = last_status = last_notifications = last_snapshot = None
            actions.last_state = None
            actions.last_questions = None
        await follows.refresh_states()
        ctx.menus.snapshot_changed()
        # Before the status: a page that is stale because the service is in trouble
        # never overtakes the message that says so. And before the snapshot: one that
        # arrives in between is only called stale too long, never current too early.
        stale_reason = ctx.hub.stale_reason()
        status = ctx.hub.status()
        if status != last_status:
            last_status = status
            await outbox.send(Status(message=status))
        if actions.ctx.deps.action_policy.commands.mode != "disabled":
            for resolution in subscriber.resolutions:
                entry = ctx.hub.source.action_entries().get(resolution.entry_id)
                if (
                    entry is not None and ctx.scope.allows(entry.prefix)
                ) or resolution.entry_id in actions.visible_entries:
                    await outbox.send(
                        QuestionResolved(
                            entry_id=actions.wire_id(resolution.entry_id),
                            question_id=resolution.question_id,
                            answered_by=resolution.answered_by,
                        )
                    )
            for update in [*actions.updates(), *actions.question_updates()]:
                await outbox.send(update)
        subscriber.resolutions.clear()
        # Only once the service's authoritative replay arrived, and then even
        # empty: the browser treats its first notifications message as history
        # already seen and only shows later changes.
        if ctx.hub.source.notification_connection() is not None:
            notices = UserNotifications(
                entries=[
                    entry
                    for entry in ctx.hub.source.notifications().values()
                    if ctx.scope.allows(entry.prefix)
                ]
            )
            if notices != last_notifications:
                await outbox.send(notices)
            last_notifications = notices
        await drafts.push()
        snapshot = ctx.hub.latest()
        # Notification-only wakes must not recalculate time-varying card ages
        # and enqueue a duplicate of the previous gathered page.
        if snapshot is not None and (
            snapshot is not last_snapshot
            or stale_reason != last_stale
            or periodic_refresh
            or last_view_revision != ctx.view_settings_revision
            or last_sessions_revision != ctx.latest_sessions.revision
        ):
            last_snapshot = snapshot
            last_stale = stale_reason
            from jailbee.dashboard.columns import seed_view_state

            if ctx.view_state is None:
                async with ctx.card_settings_lock:
                    if ctx.view_state is None:
                        ctx.view_state = await run_in_threadpool(
                            seed_view_state, ctx.deps.engine, "web"
                        )
            view_state = ctx.view_state
            last_view_revision = ctx.view_settings_revision
            last_sessions_revision = ctx.latest_sessions.revision
            page = FrontPage(
                view=front_page_view(
                    snapshot,
                    ctx.scope,
                    ctx.deps.clock(),
                    view_state,
                    ended=ctx.ended_sessions(snapshot),
                    session_options=lambda group, row: row_session_options(ctx, group, row),
                    stale_reason=stale_reason,
                    job_log_readable=_job_log_readable(ctx),
                )
            )
            if page != last_view:
                last_view = page
                await outbox.send(page)


def _job_log_readable(ctx: WebContext) -> bool:
    """Whether the policy in force lets this server's viewers open a job log."""
    refusal = refusal_reason(
        ["job", "log", "any"],
        ctx.deps.action_policy.policy,
        transport="web",
        excluded_prefixes=ctx.scope.excluded,
    )
    return refusal is None


async def _host_history(ctx: WebContext, request: HostHistoryRequest, outbox: _Outbox) -> None:
    from jailbee.state_service import StateServiceUnavailable

    if request.metric == "pool":
        from jailbee.web.view import _scoped_system

        snapshot = ctx.hub.latest()
        allowed = [g for g in snapshot.groups if ctx.scope.allows(g.prefix)] if snapshot else []
        system = _scoped_system(snapshot.system, allowed, ctx.scope) if snapshot else None
        if not request.pool or system is None or request.pool not in {p.name for p in system.pools}:
            await outbox.send(
                HostHistoryError(request_id=request.request_id, message="History unavailable")
            )
            return
    try:
        reply = await ctx.hub.host_history(request.metric, request.window_seconds, request.pool)
    except (StateServiceUnavailable, OSError):
        await outbox.send(
            HostHistoryError(request_id=request.request_id, message="History unavailable")
        )
        return
    if reply.error is not None:
        await outbox.send(HostHistoryError(request_id=request.request_id, message=reply.error))
        return
    await outbox.send(
        HostHistory(
            request_id=request.request_id,
            metric=reply.metric,
            samples=[HostHistorySample(at=s.at, value=s.value) for s in reply.samples],
            cpus=[HostHistorySample(at=s.at, value=s.value) for s in reply.cpus],
            capacity_bytes=(
                [HostHistorySample(at=s.at, value=s.value) for s in reply.capacity_bytes]
                if reply.metric != "load1"
                else None
            ),
            # The state service's clock, which chose the window.
            now=reply.now,
        ),
        exclude_none=True,
    )


async def _details(ctx: WebContext, request: ContainerDetailsRequest, outbox: _Outbox) -> None:
    from datetime import datetime

    from jailbee.state_service import StateServiceUnavailable

    snapshot = ctx.hub.latest()
    if snapshot is None or not any(
        c.name == request.name
        for g in snapshot.groups
        if ctx.scope.allows(g.prefix)
        for c in g.containers
    ):
        await outbox.send(
            ContainerDetailsError(request_id=request.request_id, message="Container not found")
        )
        return
    try:
        reply = await ctx.hub.container_details(request.name)
    except (StateServiceUnavailable, OSError):
        await outbox.send(
            ContainerDetailsError(request_id=request.request_id, message="Details unavailable")
        )
        return
    info = reply.container
    if info is None or reply.snapshot is None or not ctx.scope.allows(info.repo):
        await outbox.send(
            ContainerDetailsError(request_id=request.request_id, message="Container not found")
        )
        return
    uptime = None
    if info.state.lower() == "running" and info.start_identity:
        try:
            uptime = max(
                0.0,
                (ctx.deps.clock() - datetime.fromisoformat(info.start_identity)).total_seconds(),
            )
        except (ValueError, TypeError):
            pass
    await outbox.send(
        ContainerDetails(
            request_id=request.request_id,
            details=ContainerDetailsView(
                name=info.name,
                card=container_card(
                    info,
                    reply.snapshot,
                    ctx.deps.clock(),
                    # The reply's snapshot has no groups. The one that showed the
                    # container stands in when the source closed meanwhile.
                    CardScope.of(
                        ctx.hub.latest() or snapshot, ctx.scope, ctx.latest_sessions.found
                    ),
                ),
                history=[
                    HistorySample(
                        at=s.at,
                        cpu_percent=s.cpu_percent,
                        memory_bytes=s.memory_bytes,
                        agent_state=s.agent_state,
                        fresh_tokens=s.fresh_tokens,
                        fresh_token_delta=s.fresh_token_delta,
                    )
                    for s in reply.samples
                ],
                uptime_seconds=uptime,
                base_image=info.base_image,
                mode=info.mode,
            ),
        )
    )


async def _receive(
    ws: WebSocket,
    follows: ConnectionFollows,
    ctx: WebContext,
    gate: _SessionGate,
    outbox: _Outbox,
    actions: BrowserActions,
    session_id: int,
    login: str,
    drafts: ConnectionDrafts,
) -> None:
    """Dispatch client messages until the browser disconnects.

    A message that does not parse closes the socket; a repeated auth is ignored.
    """
    details_tasks: dict[str, set[asyncio.Task[None]]] = {}
    view_tasks: set[asyncio.Task[None]] = set()

    def track_query(request_id: str, reply: Coroutine[Any, Any, None]) -> None:
        """Run a query reply as a task, held by its request id until done."""
        task = asyncio.create_task(reply)
        details_tasks.setdefault(request_id, set()).add(task)

        def forget(done: asyncio.Task[None]) -> None:
            group = details_tasks.get(request_id)
            if group is not None:
                group.discard(done)
                if not group:
                    details_tasks.pop(request_id, None)

        task.add_done_callback(forget)

    async def close_unanswered() -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await ws.close(code=CLOSE_INTERNAL_ERROR, reason="Request failed")

    lanes = _Lanes(close_unanswered)

    async def push_menus(menus: _Message) -> None:
        """A menu push asks the session gate like every other send: a lock that
        came after this connection last asked is honoured, not the cached flag."""
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            if await gate.state() == "active":
                await outbox.send_menus(menus)

    async def send_view(message: GetActionView) -> None:
        await outbox.send(await actions.read_view(message))

    async def reply(resolve: Callable[..., _Message], *args: object) -> None:
        """Resolve in a worker thread (policy checks, the state service) and send the answer."""
        await outbox.send(await run_in_threadpool(resolve, *args))

    async def resolve_run(message: RunMenuItem) -> None:
        """An accepted run always gets its answer: an unexpected failure is a refusal."""
        try:
            result = await run_in_threadpool(actions.run, message)
        except Exception as exc:
            log.exception("menu run failed")
            result = actions.refused(message.request_id, RuntimeError(f"Action failed: {exc}"))
        if result is not None:
            await outbox.send(result)

    async def resolve_session(
        resolve: Callable[..., _Message],
        message: OpenAgentSession | CloseAgentSession | RestartAgentSession,
    ) -> None:
        try:
            result = await run_in_threadpool(resolve, actions, message)
        except Exception as exc:
            log.exception("session action failed")
            result = actions.refused(message.request_id, RuntimeError(f"Action failed: {exc}"))
        await outbox.send(result)

    async def clear_finished_impl(message: ClearFinished) -> None:
        if ctx.deps.action_policy.commands.mode == "disabled":
            reason = "Commands disabled"
            for kind, values in (
                ("entry", message.entry_ids),
                ("notice", message.notice_keys),
                ("job", message.job_targets),
            ):
                for value in values:
                    actions.audit("action_refused", f"dismiss {kind} {value}: {reason}")
            await outbox.send(
                ClearFinishedResult(
                    request_id=message.request_id,
                    entry_rejections=dict.fromkeys(message.entry_ids, reason),
                    notice_rejections=dict.fromkeys(message.notice_keys, reason),
                    job_rejections=dict.fromkeys(message.job_targets, reason),
                )
            )
            return
        entries = ctx.hub.source.action_entries()
        notices = ctx.hub.source.notifications()
        ids = [actions.source_id(entry_id) for entry_id in message.entry_ids]
        allowed_ids = [
            entry_id
            for entry_id in ids
            if entry_id in entries and ctx.scope.allows(entries[entry_id].prefix)
        ]
        allowed_notices = [
            key
            for key in message.notice_keys
            if key in notices and ctx.scope.allows(notices[key].prefix)
        ]
        from jailbee.state_service.dismissed_jobs import fingerprint

        snapshot = ctx.hub.latest()
        job_errors: dict[str, str] = {}
        allowed_jobs = []
        for target in message.job_targets:
            info = (
                next(
                    (
                        container
                        for group in snapshot.groups
                        if ctx.scope.allows(group.prefix)
                        for container in group.containers
                        if container.name == target
                    ),
                    None,
                )
                if snapshot
                else None
            )
            expected = message.job_identities.get(target)
            if info is None:
                job_errors[target] = "Job outside scope"
            elif expected == "":
                # The browser's row named no job identity: nothing to compare.
                job_errors[target] = "Job unavailable or missing identity"
            elif expected is not None and fingerprint(info) != expected:
                job_errors[target] = "Job changed; review the new job"
            else:
                allowed_jobs.append(target)
        try:
            batch_result = await asyncio.to_thread(
                ctx.hub.source.dismiss_batch,
                allowed_ids,
                allowed_notices,
                allowed_jobs,
                job_identities=message.job_identities,
            )
            entry_errors = {
                actions.wire_id(entry_id): "Entry unavailable or outside scope"
                for entry_id in ids
                if entry_id in entries and entry_id not in allowed_ids
            }
            entry_errors.update(
                {
                    actions.wire_id(entry_id): reason
                    for entry_id, reason in batch_result.entry_rejections.items()
                }
            )
            notice_errors = {
                key: "Notice unavailable or outside scope"
                for key in message.notice_keys
                if key in notices and key not in allowed_notices
            }
            notice_errors.update(batch_result.notice_rejections)
            reply = ClearFinishedResult(
                request_id=message.request_id,
                entry_rejections=entry_errors,
                notice_rejections=notice_errors,
                job_rejections={**job_errors, **batch_result.job_rejections},
            )
        except Exception:
            log.exception("batch dismissal failed")
            reason = "Dismissal unavailable; retry"
            reply = ClearFinishedResult(
                request_id=message.request_id,
                entry_rejections=dict.fromkeys(message.entry_ids, reason),
                notice_rejections=dict.fromkeys(message.notice_keys, reason),
                job_rejections=dict.fromkeys(message.job_targets, reason),
            )
        reply = reply.model_copy(
            update={
                "removed_entries": [
                    value for value in message.entry_ids if value not in reply.entry_rejections
                ],
                "removed_notices": [
                    value for value in message.notice_keys if value not in reply.notice_rejections
                ],
                "removed_jobs": [
                    value for value in message.job_targets if value not in reply.job_rejections
                ],
            }
        )
        outcomes = [
            *(
                ("entry", str(value), reply.entry_rejections.get(value))
                for value in message.entry_ids
            ),
            *(
                ("notice", value, reply.notice_rejections.get(value))
                for value in message.notice_keys
            ),
            *(("job", value, reply.job_rejections.get(value)) for value in message.job_targets),
        ]
        for kind, value, rejection in outcomes:
            try:
                if rejection is None:
                    actions.audit("action_dismiss", f"{kind} {value}")
                else:
                    actions.audit("action_refused", f"dismiss {kind} {value}: {rejection}")
            except Exception:
                log.exception("dismissal audit failed")
        await outbox.send(reply)

    async def clear_finished(message: ClearFinished) -> None:
        try:
            await clear_finished_impl(message)
        except Exception:
            log.exception("batch dismissal request failed")
            reason = "Dismissal unavailable; retry"
            await outbox.send(
                ClearFinishedResult(
                    request_id=message.request_id,
                    entry_rejections=dict.fromkeys(message.entry_ids, reason),
                    notice_rejections=dict.fromkeys(message.notice_keys, reason),
                    job_rejections=dict.fromkeys(message.job_targets, reason),
                )
            )

    async def dismiss_actions_impl(message: DismissActions) -> None:
        entries = ctx.hub.source.action_entries()
        ids = (
            [actions.source_id(message.entry_id)]
            if message.entry_id is not None
            else [
                entry.entry_id
                for entry in entries.values()
                if entry.finished and ctx.scope.allows(entry.prefix)
            ]
        )
        refused: dict[int, str] = {}
        allowed = []
        already_removed = []
        for entry_id in ids:
            entry = entries.get(entry_id)
            if entry is None and ctx.deps.action_policy.commands.mode != "disabled":
                already_removed.append(actions.wire_id(entry_id))
                continue
            if (
                ctx.deps.action_policy.commands.mode == "disabled"
                or entry is None
                or not entry.finished
                or not ctx.scope.allows(entry.prefix)
            ):
                refused[actions.wire_id(entry_id)] = "Entry unavailable or outside scope"
            else:
                allowed.append(entry_id)
        try:
            result = await asyncio.to_thread(ctx.hub.source.dismiss_batch, allowed, [], [])
            # A refusal of an entry that is gone by now lost a race to another
            # dismissal (another tab, or this request's replayed original): it
            # is removed, as asked.
            remaining = ctx.hub.source.action_entries() if result.entry_rejections else {}
            refused.update(
                {
                    actions.wire_id(key): reason
                    for key, reason in result.entry_rejections.items()
                    if key in remaining
                }
            )
        except Exception:
            log.exception("dismissal failed")
            refused.update(
                dict.fromkeys(
                    (actions.wire_id(key) for key in allowed), "Dismissal unavailable; retry"
                )
            )
        removed = already_removed + [
            actions.wire_id(key) for key in allowed if actions.wire_id(key) not in refused
        ]
        try:
            for entry_id in removed:
                actions.audit("action_dismiss", f"entry {entry_id}")
            for entry_id, reason in refused.items():
                actions.audit("action_refused", f"dismiss {entry_id}: {reason}")
        except Exception:
            log.exception("dismissal audit failed")
        await outbox.send(
            DismissResult(request_id=message.request_id, removed=removed, refused=refused)
        )

    async def dismiss_actions(message: DismissActions) -> None:
        try:
            await dismiss_actions_impl(message)
        except Exception:
            log.exception("dismissal request failed")
            refused = (
                {message.entry_id: "Dismissal unavailable; retry"}
                if message.entry_id is not None
                else {}
            )
            await outbox.send(
                DismissResult(
                    request_id=message.request_id,
                    removed=[],
                    refused=refused,
                    error="Dismissal unavailable; retry",
                )
            )

    async def resolve_notice_impl(message: ResolveUserNotification) -> None:
        entry = ctx.hub.source.notifications().get(message.key)
        reason = None
        if entry is None or entry.resolved:
            pass  # The dismissal has already taken effect.
        elif not ctx.scope.allows(entry.prefix):
            reason = "Notice unavailable or outside scope"
        else:
            try:
                if not await asyncio.to_thread(ctx.hub.source.resolve_notification, message.key):
                    # False is also "already resolved": the service publishes
                    # notifications before it replies, so the cache tells which.
                    now = ctx.hub.source.notifications().get(message.key)
                    if now is not None and not now.resolved:
                        reason = "Notice already resolved or unavailable"
            except Exception:
                log.exception("notification resolution failed")
                reason = "Notification resolution unavailable; retry"
        await outbox.send(
            ResolveResult(
                request_id=message.request_id,
                removed=[message.key] if reason is None else [],
                refused={message.key: reason} if reason else {},
            )
        )

    async def resolve_notice(message: ResolveUserNotification) -> None:
        try:
            await resolve_notice_impl(message)
        except Exception:
            log.exception("notification resolution request failed")
            await outbox.send(
                ResolveResult(
                    request_id=message.request_id,
                    removed=[],
                    refused={message.key: "Notification resolution unavailable; retry"},
                )
            )

    async def view_settings_reply(message: GetViewSettings | SetViewSettings) -> None:
        from dataclasses import replace

        from jailbee.dashboard.columns import (
            RESOURCE_DISPLAY_COLUMNS,
            all_column_names,
            normalize_columns,
            seed_view_state,
        )
        from jailbee.db.view_prefs import decode_display_modes, save_view_state
        from jailbee.lifecycle import ls_field_specs
        from jailbee.web.protocol import ViewField

        async with ctx.card_settings_lock:
            try:
                if ctx.view_state is None:
                    ctx.view_state = await run_in_threadpool(
                        seed_view_state, ctx.deps.engine, "web"
                    )
                state = ctx.view_state
                specs = ls_field_specs(now=ctx.deps.clock(), all_repos=False)
                sortable = {spec.name for spec in specs if spec.sort is not None}
                resources = RESOURCE_DISPLAY_COLUMNS.intersection(spec.name for spec in specs)
                modes = (
                    decode_display_modes(message.display_modes)
                    if isinstance(message, SetViewSettings) and message.display_modes is not None
                    else state.display_modes
                )
                available_modes = tuple((name, mode) for name, mode in modes if name in resources)
                if isinstance(message, SetViewSettings):
                    if any(name not in all_column_names() for name in message.columns):
                        raise ValueError("Unknown column name")
                    if message.sort_field is not None and message.sort_field not in sortable:
                        raise ValueError("Unknown or non-sortable sort column")
                    state = replace(
                        state,
                        columns=normalize_columns(message.columns),
                        sort_field=message.sort_field,
                        sort_desc=message.sort_desc,
                        display_modes=available_modes,
                    )
                    await run_in_threadpool(save_view_state, ctx.deps.engine, "web", state)
                    ctx.view_state = state
                valid_sort = state.sort_field in sortable
                result = ViewSettings(
                    display_modes=dict(available_modes),
                    columns=list(state.columns or ()),
                    sort_field=state.sort_field if valid_sort else None,
                    sort_desc=state.sort_desc if valid_sort else False,
                    request_id=getattr(message, "request_id", None),
                    fields=[
                        ViewField(
                            name=spec.name,
                            label=spec.header,
                            sortable=spec.sort is not None,
                            sort_desc_first=spec.sort_desc_first,
                            resource_display=spec.name in resources,
                        )
                        for spec in specs
                    ],
                )
                if isinstance(message, SetViewSettings):
                    for listener, check in tuple(ctx.card_listeners.items()):
                        if await check():
                            await listener.send_quietly(result)
                    ctx.view_settings_revision += 1
                    ctx.hub.wake_subscribers()
                else:
                    await outbox.send(result)
            except ValueError as exc:
                await outbox.send(
                    ViewSettingsError(
                        message=str(exc), request_id=getattr(message, "request_id", None)
                    )
                )
            except Exception:
                log.exception("view settings failed")
                await outbox.send(
                    ViewSettingsError(
                        message="View settings unavailable",
                        request_id=getattr(message, "request_id", None),
                    )
                )

    def dismiss_target(key: str) -> str | None:
        """The service key ``key`` names when the user may dismiss it here, else None.

        A notice must be listed and in scope. An action key may name a failed
        entry that has no notice of its own (a stopped command): the entry's
        scope decides, and the browser's alias becomes the source id.
        """
        from jailbee.state_service.action_notifications import action_entry_id, action_key

        entry = ctx.hub.source.notifications().get(key)
        if entry is not None:
            return key if ctx.scope.allows(entry.prefix) else None
        wire = action_entry_id(key)
        if wire is None or ctx.deps.action_policy.commands.mode == "disabled":
            return None
        source = actions.source_id(wire)
        action = ctx.hub.source.action_entries().get(source)
        if action is None or not ctx.scope.allows(action.prefix):
            return None
        target = action_key(source)
        notice = ctx.hub.source.notifications().get(target)
        return target if notice is None or ctx.scope.allows(notice.prefix) else None

    async def dismiss_notice(message: DismissUserNotification) -> None:
        reason = None
        try:
            target = dismiss_target(message.key)
            if target is None:
                reason = "Notice unavailable or outside scope"
            elif not await asyncio.to_thread(ctx.hub.source.dismiss_notification, target):
                reason = "Notice already dismissed or unavailable"
        except Exception:
            log.exception("notification dismissal failed")
            reason = "Dismissal unavailable; retry"
        await outbox.send(
            ResolveResult(
                request_id=message.request_id,
                removed=[message.key] if reason is None else [],
                refused={message.key: reason} if reason else {},
            )
        )

    async def card_settings_reply(message: GetCardSettings | SetCardSettings) -> None:
        async with ctx.card_settings_lock:
            try:
                if isinstance(message, SetCardSettings):
                    popup = card_settings.normalize(message.popup)
                    await run_in_threadpool(card_settings.save, ctx.deps.engine, popup)
                popup = await run_in_threadpool(card_settings.load, ctx.deps.engine)
                result = CardSettings(
                    request_id=message.request_id if isinstance(message, SetCardSettings) else None,
                    fields=[
                        {"name": name, "label": label, "popup_default": default}
                        for name, label, default in card_settings.FIELDS
                    ],
                    popup=popup,
                )
                if isinstance(message, SetCardSettings):
                    for listener, check in tuple(ctx.card_listeners.items()):
                        if await check():
                            await listener.send_quietly(result)
                else:
                    await outbox.send(result)
            except ValueError as exc:
                await outbox.send(CardSettingsError(message=str(exc)))
            except Exception:
                await outbox.send(CardSettingsError(message="Panel settings unavailable"))

    try:
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                text = await ws.receive_text()
                try:
                    message = decode_client(text)
                except ProtocolError:
                    await ws.close(code=CLOSE_BAD_MESSAGE, reason="Bad message")
                    return
                if not isinstance(message, (ClientAuth, Unsubscribe)):
                    state = await gate.state()
                    if state == "gone":
                        return
                    if state == "locked":
                        # A locked session is quiet both ways: the browser asks
                        # again (it resynchronises) once it is unlocked.
                        continue
                if isinstance(message, (AnswerQuestion, QuestionAttention)):
                    if isinstance(message, QuestionAttention):
                        actions.set_attention(message)
                    else:
                        refusal = actions.answer(message)
                        if refusal is not None:
                            await outbox.send(refusal)
                elif isinstance(message, NotificationVisibility):
                    ctx.push_delivery.set_visible(outbox, session_id, message.visible, login=login)
                elif isinstance(message, ResolveUserNotification):
                    lanes.submit("notifications", partial(resolve_notice, message))
                elif isinstance(message, DismissUserNotification):
                    lanes.submit("notifications", partial(dismiss_notice, message))
                elif isinstance(message, GetActionView):
                    task = asyncio.create_task(send_view(message))
                    view_tasks.add(task)
                    task.add_done_callback(view_tasks.discard)
                elif isinstance(message, GetActionState):
                    if ctx.deps.action_policy.commands.mode != "disabled":
                        actions.last_state = None
                        for update in actions.updates():
                            await outbox.send(update)
                elif isinstance(message, ClearFinished):
                    lanes.submit("dismissals", partial(clear_finished, message))
                elif isinstance(message, DismissActions):
                    lanes.submit("dismissals", partial(dismiss_actions, message))
                elif isinstance(message, StopAction):
                    stop_refusal = actions.stop(message)
                    if stop_refusal is not None:
                        await outbox.send(stop_refusal)
                elif isinstance(message, RunMerge):
                    actions.choosing()
                    lanes.submit("bulk", partial(reply, actions.run_merge, message))
                elif isinstance(message, (GetBulkActions, RunBulkAction)):
                    # Menu resolution policy-checks every leaf of every
                    # container: seconds of CPU on a large dashboard, which
                    # must not stall the event loop (every request and socket).
                    if isinstance(message, RunBulkAction):
                        actions.choosing()
                        lanes.submit("bulk", partial(reply, actions.run_bulk, message))
                    else:
                        lanes.submit("bulk", partial(reply, actions.bulk_menu, message))
                elif isinstance(message, OpenAgentSession):
                    actions.choosing()
                    lanes.submit(
                        "sessions",
                        partial(resolve_session, open_agent_session, message),
                    )
                elif isinstance(message, RestartAgentSession):
                    await outbox.send(ActionAccepted(request_id=message.request_id))
                    actions.choosing()
                    lanes.submit(
                        "sessions",
                        partial(resolve_session, restart_agent_session, message),
                    )
                elif isinstance(message, CloseAgentSession):
                    actions.choosing()
                    lanes.submit(
                        "sessions",
                        partial(resolve_session, close_agent_session, message),
                    )
                elif isinstance(message, EditOrchestration):
                    lanes.submit(
                        "orchestration",
                        partial(reply, edit_orchestration, actions, message),
                    )
                elif isinstance(message, GetActionMenus):
                    # An explicit load (first, resync, a context change) is
                    # served from the shared cache; later changes are pushed.
                    actions.context_container = message.context_container
                    cached = ctx.menus.watch(outbox, message.context_container, push_menus)
                    if cached is not None:
                        await outbox.send_menus(cached)
                elif isinstance(message, RunMenuItem):
                    # Acknowledged at once, before any heavy work: accepted (the
                    # item is known; its resolution follows in the runs lane) or
                    # refused. `action_started`/`action_rejected` comes next.
                    actions.choosing()
                    run_refusal = actions.accept(message)
                    if run_refusal is not None:
                        await outbox.send(run_refusal)
                    else:
                        await outbox.send(ActionAccepted(request_id=message.request_id))
                        lanes.submit("runs", partial(resolve_run, message))
                elif isinstance(message, (GetViewSettings, SetViewSettings)):
                    lanes.submit("settings", partial(view_settings_reply, message))
                elif isinstance(message, (GetCardSettings, SetCardSettings)):
                    lanes.submit("settings", partial(card_settings_reply, message))
                elif isinstance(message, ContainerDetailsRequest):
                    track_query(message.request_id, _details(ctx, message, outbox))
                elif isinstance(message, HostHistoryRequest):
                    track_query(message.request_id, _host_history(ctx, message, outbox))
                elif isinstance(message, DraftUpdate):
                    await drafts.update(message)
                elif isinstance(message, Visit):
                    if ctx.scope.allows(message.prefix) and ctx.hub.connected:
                        # A socket send to the state service: off the receive
                        # loop, in a lane so visits keep their order.
                        lanes.submit(
                            "visits",
                            partial(
                                asyncio.to_thread,
                                ctx.hub.source.visit,
                                message.prefix,
                                message.container,
                            ),
                        )
                elif not isinstance(message, ClientAuth):
                    if isinstance(message, Subscribe):
                        # Before following: a push in between must not show it twice.
                        drafts.resend(SessionRef.of(message.key))
                    await follows.handle(message)
                    if isinstance(message, Subscribe):
                        await drafts.unfollowable(SessionRef.of(message.key))
                    drafts.wake()
    finally:
        await lanes.aclose()
        for task in view_tasks:
            task.cancel()
        remaining_details = [task for group in details_tasks.values() for task in group]
        for task in remaining_details:
            task.cancel()
        for task in remaining_details:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await task


@router.websocket("/api/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    ctx = get_context(ws)
    await ws.accept()
    authed = await _authenticate(ws, ctx)
    if authed is None:
        return
    token, session = authed
    # Before `hello`, on which a tab at the lock screen asks for the lock status:
    # the gate then notices every unlock after that answer.
    unlocks = ctx.session_lock.unlocks(token)
    await ws.send_text(
        encode(
            ServerHello(
                device_name=session.device_name,
                build_id=assets.build_id(ctx.deps.static_dir),
                uploads=ctx.deps.uploads.model_dump(),
            )
        )
    )
    subscriber = ctx.hub.attach()
    outbox = _Outbox(ws)
    gate = _SessionGate(ws, ctx, token, outbox, subscriber, unlocks=unlocks)
    ctx.card_listeners[outbox] = gate.alive
    follows = ConnectionFollows(ctx, outbox.send_quietly, gate.alive)
    actions = BrowserActions(ctx, session.device_name)
    drafts = ConnectionDrafts(ctx, outbox.send_quietly, follows, subscriber)
    # A session that is already locked never gets a data frame: decided before
    # any task can send one.
    if await gate.state() == "gone":
        ctx.card_listeners.pop(outbox, None)
        ctx.hub.detach(subscriber)
        return
    tasks = [
        asyncio.create_task(_push(ctx, subscriber, gate, outbox, follows, actions, drafts)),
        asyncio.create_task(_watch_lock(gate, ctx.deps.lock_poll_seconds)),
        asyncio.create_task(
            _receive(
                ws,
                follows,
                ctx,
                gate,
                outbox,
                actions,
                session.id,
                token_hash(token),
                drafts,
            )
        ),
    ]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect):
                await task
        for task in done:
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                task.result()  # a send to a closed socket ends the push loop
    finally:
        ctx.menus.unwatch(outbox)
        ctx.card_listeners.pop(outbox, None)
        ctx.push_delivery.disconnect(outbox)
        follows.close()
        ctx.hub.detach(subscriber)
