"""The state service process: gather on one schedule, push to every dashboard.

Run as `jailbee _state-service`, spawned detached by the first dashboard that
finds no server (`client.StateClient`). One per host user, enforced by a
lifetime `flock`; exits once no client has been connected for
``IDLE_TIMEOUT_SECONDS``.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from jailbee import __version__
from jailbee.prompt_channel import Prompt
from jailbee.state_service.host_history import host_load as read_host_load
from jailbee.state_service.host_history import host_memory as read_host_memory
from jailbee.state_service.paths import ensure_runtime_dir, lock_path, socket_path
from jailbee.state_service.protocol import (
    DEFAULT_SETTLE_SECONDS,
    MAX_WIRE_LINE_BYTES,
    PROTOCOL,
    ActionDismissed,
    ActionEntry,
    ActionFinish,
    ActionOutput,
    ActionQuestion,
    ActionQuestionResolved,
    ActionRejected,
    ActionSyncEnd,
    ActionSyncStart,
    ActionViewQuery,
    ActionViewReply,
    Active,
    ActivityQuery,
    AnswerActionQuestion,
    CancelAction,
    ContainerDetailsQuery,
    ContainerDetailsReply,
    DismissAction,
    DismissBatch,
    DismissBatchReply,
    DismissNotification,
    DraftRefused,
    Drafts,
    DraftUpdate,
    Drain,
    Hello,
    HostHistoryQuery,
    HostHistoryReply,
    MemberProgress,
    Notifications,
    ProtocolError,
    Refresh,
    ResolveNotification,
    ResolveNotificationReply,
    RunAction,
    RunActionBatch,
    ServiceActivity,
    Shutdown,
    Snapshot,
    Visit,
    decode,
    encode,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.dashboard.member_progress import MemberEvent
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.runner import ActionCancellation, Spawner
    from jailbee.incus import Incus
    from jailbee.state_service.gatherer import Gatherer
    from jailbee.state_service.protocol import (
        Draft,
        DraftKey,
        GatherError,
        ResourceSample,
        UserNotification,
    )
    from jailbee.state_service.recent_use import Use, UseKey
    from jailbee.state_service.service_probe import ServiceProbe
    from jailbee.sysstat import LoadStatus, MemoryStatus

log = logging.getLogger(__name__)

IDLE_TIMEOUT_SECONDS = 30.0
TICK_SECONDS = 0.1
# A gather still running this long is logged, and again each time as long
# again passes: the tick has no deadline, and while it runs every dashboard
# keeps showing the previous snapshot (#210).
SLOW_GATHER_WARN_SECONDS = 60.0
ACTION_PRUNE_INTERVAL_SECONDS = 60.0
ACTION_SCOPE_CACHE_SECONDS = 5.0
# A client that cannot take a snapshot within this long is dropped, so one
# wedged dashboard never stalls the others.
DRAIN_TIMEOUT_SECONDS = 5.0
# Larger than a worst-case escaped output tail, but bounded per action recipient.
MAX_ACTION_BUFFER_BYTES = 1024 * 1024
# A draft line may alone be several MiB (`drafts.MAX_REPLAY_LINE_BYTES`): a
# draft change is dropped only past this, a few such lines unread.
MAX_DRAFT_BUFFER_BYTES = 16 * 1024 * 1024
# How long a starting server waits for the previous one to let go of the
# lifetime lock — the gap between that server unlinking its socket and exiting.
LOCK_WAIT_SECONDS = 2.0
# The longest settle window one Refresh may ask for.
MAX_SETTLE_SECONDS = 30.0


def _abort(writer: asyncio.StreamWriter) -> None:
    """Drop a connection now, without flushing.

    `close()` only completes once the write buffer is empty, so a client that
    stopped reading would stay open and block `Server.wait_closed()` forever.
    """
    transport = writer.transport
    if transport is not None and not transport.is_closing():
        transport.abort()


@dataclass(eq=False)
class _Client:
    writer: asyncio.StreamWriter
    cwd_root: Path | None
    dashboard_id: str | None = None
    excluded_prefixes: frozenset[str] = frozenset()
    transport: Literal["none", "ssh", "web"] = "none"
    active: bool = True
    replaying: bool = False
    pending: list[bytes] = field(default_factory=list)
    pending_bytes: int = 0
    action_scope: dict[int, bool] = field(default_factory=dict)
    action_scope_until: float = 0.0


class StateServer:
    def __init__(
        self,
        gatherer: Gatherer,
        *,
        version: str = __version__,
        idle_timeout: float = IDLE_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        action_spawn: Spawner | None = None,
        engine: Engine | None = None,
        view_incus: Incus | None = None,
        archive_expiry: timedelta | None = timedelta(hours=1),
        host_load: Callable[[], LoadStatus | None] = read_host_load,
        host_memory: Callable[[], MemoryStatus | None] = read_host_memory,
    ) -> None:
        from jailbee.db.actions import load as load_actions
        from jailbee.db.notifications import load as load_notifications
        from jailbee.state_service.notifications import NotificationProducer

        self._actions = {entry.entry_id: entry for entry in load_actions(engine)} if engine else {}
        self.notifications = NotificationProducer(
            load_notifications(engine) if engine else (),
            archive_expiry=archive_expiry,
            retains_action=self._retains_finished_action,
        )
        from jailbee.db.notifications import load_cursors

        self._notification_cursors = load_cursors(engine) if engine else {}
        from jailbee.state_service.action_notifications import command_question_id

        # A command never survives a state service restart. Replay its close.
        for key in list(self.notifications.entries):
            if command_question_id(key) is not None:
                self.notifications.resolve(key)
        from jailbee.db.drafts import load as load_drafts
        from jailbee.state_service.drafts import DraftStore

        self.drafts = DraftStore(load_drafts(engine) if engine else ())
        from jailbee.state_service.view_workers import ViewWorkers

        self._view_workers = ViewWorkers()
        self._outbox_plan_workers = ViewWorkers(workers=2, per_connection=2)
        self._view_incus = view_incus
        self._action_spawn = action_spawn
        self._engine = engine
        from jailbee.state_service.dismissed_jobs import load as load_dismissed_jobs

        self._dismissed_jobs = load_dismissed_jobs(engine) if engine else set()
        from jailbee.state_service.recent_use import RecentUse

        if engine is not None:
            from jailbee.db.recent_use import load as load_recent_use

            self.recent_use = RecentUse(load_recent_use(engine))
        else:
            self.recent_use = RecentUse()
        self._questions: dict[int, tuple[ActionQuestion, asyncio.Future[Any]]] = {}
        # Dashboards (by transport and dashboard id) once admitted to each entry; see
        # `_resolve_action_scope`. Outlives the scope cache and reconnects.
        self._admitted: dict[int, set[tuple[str, str]]] = {}
        # Record and forget run on worker threads and the loop; one lock makes
        # "entry still exists, then admit" atomic against a dismissal.
        self._admitted_lock = threading.Lock()
        self._question_serial = 0
        self._action_tasks: set[asyncio.Task[None]] = set()
        self._dismiss_tasks: set[asyncio.Task[None]] = set()
        self._recent_use_tasks: set[asyncio.Task[None]] = set()
        self._action_cancellations: dict[int, ActionCancellation] = {}
        self._cancelled_actions: set[int] = set()
        self._persist_pending: dict[int, ActionEntry | None] = {}
        self._persist_task: asyncio.Task[None] | None = None
        self._persistence_closed = False
        self._gatherer = gatherer
        self._version = version
        self._idle_timeout = idle_timeout
        self._clock = clock
        self._clients: set[_Client] = set()
        # Every open connection, registered or not: a client of another
        # version is never in `_clients` but must still be closed on exit.
        self._writers: set[asyncio.StreamWriter] = set()
        from jailbee.state_service.history import ResourceHistory

        self._history = ResourceHistory()
        # Samples the host itself: history waits for no client and no gather.
        from jailbee.dashboard.system import PoolStatus, SystemReader
        from jailbee.state_service.host_history import HostHistorySampler
        from jailbee.sysstat import DiskStatus

        history_system = SystemReader(interval=30.0)

        def disks() -> tuple[tuple[PoolStatus, ...], DiskStatus | None]:
            from jailbee.dashboard.system import pool_names

            names = pool_names(self._latest.groups) if self._latest else ()
            return history_system.read_history_disks(self._view_incus, names)

        self._host_history = HostHistorySampler(
            clock=clock, load=host_load, memory=host_memory, disks=disks
        )
        self._latest: Snapshot | None = None
        self._gather_error: GatherError | None = None
        """Set while the newest gather failed: ``_latest`` is then retained state."""
        self._refresh = False
        self._fast_until = 0.0
        self._stopping = False
        self._draining = False
        self._idle_since = clock()
        self._wake = asyncio.Event()
        self._notification_lock = asyncio.Lock()
        self._notifications_dirty = False
        # SQLite admits one writer: every database write of the service takes
        # this lock, so a slow notification save never fails an action save.
        self._db_write_lock = asyncio.Lock()

    def _retains_finished_action(self, key: str) -> bool:
        from jailbee.state_service.action_notifications import action_entry_id

        entry_id = action_entry_id(key)
        entry = self._actions.get(entry_id) if entry_id is not None else None
        return entry is not None and entry.finished

    async def serve(self, path: Path) -> None:
        """Serve on ``path`` until shut down or idle for ``idle_timeout``."""
        server = await asyncio.start_unix_server(
            self._handle, path=str(path), limit=MAX_WIRE_LINE_BYTES
        )
        os.chmod(path, 0o600)
        sampling = asyncio.create_task(self._sample_host_history())
        try:
            await self._schedule()
        finally:
            sampling.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sampling
            server.close()
            for cancellation in self._action_cancellations.values():
                cancellation.cancel()
            for entry_id in list(self._questions):
                self._resolve_question(entry_id, None, None)
            if self._action_tasks:
                await asyncio.wait(self._action_tasks, timeout=5)
            for client in list(self._clients):
                self._drop(client)
            # `wait_closed` blocks on open connections (3.12+), so close them all.
            for writer in list(self._writers):
                _abort(writer)
            await server.wait_closed()
            if self._dismiss_tasks:
                await asyncio.gather(*self._dismiss_tasks)
            if self._recent_use_tasks:
                await asyncio.gather(*self._recent_use_tasks)
            # Action callbacks may arrive while the current write is in flight.
            # Drain them before closing persistence; later callbacks belong to a
            # stopped service and must not create orphan tasks.
            while self._persist_task is not None:
                task = self._persist_task
                await asyncio.shield(task)
                if self._persist_task is task:
                    self._persist_task = None
            # Waits out a publish still writing for a closed client, then
            # writes a notice no tick got to persist before the stop.
            if self._notifications_dirty:
                self._notifications_dirty = False
                await self.publish_notifications()
            else:
                async with self._notification_lock:
                    pass
            self._persistence_closed = True
            self._view_workers.close()
            self._outbox_plan_workers.close()

    async def _schedule(self) -> None:
        next_prune = self._clock() + ACTION_PRUNE_INTERVAL_SECONDS
        while not self._stopping:
            if self._draining and not self._action_tasks and not self._questions:
                return
            if self._clock() >= next_prune:
                self._prune_finished_actions()
                next_prune = self._clock() + ACTION_PRUNE_INTERVAL_SECONDS
            if (
                not self._clients
                and not self._action_tasks
                and not self._questions
                and self._clock() - self._idle_since >= self._idle_timeout
            ):
                log.info("no clients for %.0fs; exiting", self._idle_timeout)
                return
            refresh, self._refresh = self._refresh, False
            # Cleared before the tick, not after: a Refresh or Shutdown that
            # arrives mid-tick must cut the next wait short, not be erased.
            self._wake.clear()
            result = await self._watched_tick(
                active=any(c.active for c in self._clients),
                refresh=refresh,
                fast=self._clock() < self._fast_until,
                roots=sorted({c.cwd_root for c in self._clients if c.cwd_root is not None}),
            )
            if result is not None:
                if isinstance(result, Snapshot):
                    from jailbee.state_service.child_notifications import observe_reports

                    self.expire_archive_actions(result.gathered_at)
                    changed = self.notifications.observe(result)
                    if removed := self.drafts.observe(result):
                        await self._drafts_changed([], removed)
                    if pruned := self.recent_use.observe(result):
                        await self._persist_recent_use([], pruned)
                    reports, cursors = await asyncio.to_thread(
                        observe_reports, result, dict(self._notification_cursors)
                    )
                    for entry in reports:
                        if entry.key not in self.notifications.entries:
                            changed |= self.notifications.publish(entry)
                    self._notification_cursors.update(cursors)
                    for entry in self._gatherer.take_notifications():
                        changed |= self.notifications.ingest(entry)
                    if changed or cursors:
                        await self.publish_notifications()
                    self._history.record(result)
                    # Recording happens on the loop; only read-only downsampling
                    # runs in the worker, so concurrent details queries are safe.
                    history = await asyncio.to_thread(self._card_history, result.groups)
                    result = self._with_recent_use(
                        replace(
                            result,
                            resource_history=history,
                            dismissed_jobs=sorted(self._dismissed_jobs),
                        )
                    )
                    self._latest, self._gather_error = result, None
                else:
                    self._gather_error = result
                await self._broadcast(result)
            if self._notifications_dirty:
                self._notifications_dirty = False
                await self.publish_notifications()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), TICK_SECONDS)

    async def _watched_tick(
        self, *, active: bool, refresh: bool, fast: bool, roots: list[Path]
    ) -> Snapshot | GatherError | None:
        """`Gatherer.tick` on a worker thread, logged while it overruns.

        Nothing bounds a tick as a whole, and until it returns no client gets a
        new snapshot. The warning makes such a freeze visible in the log.
        """
        task = asyncio.ensure_future(
            asyncio.to_thread(
                self._gatherer.tick, active=active, refresh=refresh, fast=fast, roots=roots
            )
        )
        started = time.monotonic()
        while True:
            done, _ = await asyncio.wait({task}, timeout=SLOW_GATHER_WARN_SECONDS)
            if done:
                break
            log.warning(
                "gather still running after %.0fs; dashboards show the previous snapshot",
                time.monotonic() - started,
            )
        return task.result()

    async def publish_notifications(self) -> None:
        """Persist and fan out producer changes; shared by every notification source."""
        async with self._notification_lock:
            if self._engine is not None:
                from jailbee.db.notifications import save

                try:
                    async with self._db_write_lock:
                        # Snapshot after any in-flight dismissal has taken effect.
                        await asyncio.to_thread(
                            save,
                            self._engine,
                            list(self.notifications.entries.values()),
                            dict(self._notification_cursors),
                        )
                except Exception:
                    self._notifications_dirty = True
                    log.exception("Could not persist user notifications")
            for recipient in list(self._clients):
                self._send_action(recipient, self._notification_state(recipient))

    async def _scoped_notifications(self, client: _Client) -> Notifications:
        return await asyncio.to_thread(
            self._notification_state,
            client,
            list(self.notifications.entries.values()),
            dict(self._actions),
        )

    def _notification_state(
        self,
        client: _Client,
        entries: list[UserNotification] | None = None,
        actions: dict[int, ActionEntry] | None = None,
    ) -> Notifications:
        return Notifications(
            [
                entry
                for entry in (
                    entries if entries is not None else self.notifications.entries.values()
                )
                if self._owns_notice(entry, client, actions=actions)
                or (
                    entry.prefix not in client.excluded_prefixes
                    and (
                        client.cwd_root is None
                        or (
                            entry.repo_root is not None
                            and Path(entry.repo_root).is_relative_to(client.cwd_root)
                        )
                    )
                    and self._action_notice_visible(entry, client, actions=actions)
                )
            ]
        )

    def _owns_notice(
        self,
        entry: UserNotification,
        client: _Client,
        *,
        actions: dict[int, ActionEntry] | None = None,
    ) -> bool:
        """A local dashboard sees the notices of the actions it started (their
        result and their questions), like the actions themselves."""
        from jailbee.state_service.action_notifications import action_entry_id, command_question_id

        question = command_question_id(entry.key)
        entry_id = question[0] if question is not None else action_entry_id(entry.key)
        if entry_id is None:
            return False
        action = (actions if actions is not None else self._actions).get(entry_id)
        return action is not None and self._owns(action, client)

    @staticmethod
    def _owns(entry: ActionEntry, client: _Client) -> bool:
        """A local dashboard always sees the action it started, whatever
        directory it was started in: it is waiting for that entry and must be
        able to answer its questions."""
        return (
            client.transport == "none"
            and entry.owner_id is not None
            and entry.owner_id == client.dashboard_id
        )

    def _action_notice_visible(
        self,
        entry: UserNotification,
        client: _Client,
        *,
        actions: dict[int, ActionEntry] | None = None,
    ) -> bool:
        """Command prompts and repo-free results inherit their action's scope."""
        from jailbee.state_service.action_notifications import action_key, command_question_id

        if identity := command_question_id(entry.key):
            action = (actions if actions is not None else self._actions).get(identity[0])
            return self._resolve_action_scope(action, client) if action is not None else False
        if entry.repo_root is not None or entry.type not in ("action_succeeded", "action_failed"):
            return True

        action = next(
            (
                a
                for a in (actions if actions is not None else self._actions).values()
                if action_key(a.entry_id) == entry.key
            ),
            None,
        )
        if action is not None:
            return self._resolve_action_scope(action, client)
        return client.transport == "none" and not client.excluded_prefixes

    def _prefix_visible(self, client: _Client, prefix: str) -> bool:
        """Whether ``client`` may see a repository (its drafts, its recorded
        use): never under an excluded prefix, and for a client scoped to a
        directory only for a gathered repository inside it."""
        if prefix in client.excluded_prefixes:
            return False
        if client.cwd_root is None:
            return True
        groups = self._latest.groups if self._latest else []
        return any(
            group.prefix == prefix
            and group.repo_root is not None
            and Path(group.repo_root).is_relative_to(client.cwd_root)
            for group in groups
        )

    def _draft_state(self, client: _Client) -> list[Drafts]:
        """The client's whole draft state, as one or more replay lines."""
        from jailbee.state_service.drafts import replay_lines

        return replay_lines(
            [d for d in self.drafts.entries.values() if self._prefix_visible(client, d.key.prefix)]
        )

    def _store_draft(
        self, client: _Client, update: DraftUpdate
    ) -> tuple[Draft | None, list[DraftKey], bool]:
        """Store ``update`` unless refused: for a repository the client may not
        see, one not gathered (once gathering has begun), invalid, or stale.
        The stored draft (None: refused), the keys evicted for it, and whether
        it was refused as stale."""
        if not self._prefix_visible(client, update.key.prefix) or (
            self._latest is not None
            and all(group.prefix != update.key.prefix for group in self._latest.groups)
        ):
            return None, [], False
        if self.drafts.stale(update, datetime.now(UTC)):
            return None, [], True
        draft, evicted = self.drafts.update(update, datetime.now(UTC))
        return draft, evicted, False

    async def _drafts_changed(self, changed: list[Draft], removed: list[DraftKey]) -> None:
        """Persist a draft change, then send it to every client that may see it."""
        if self._engine is not None:
            from jailbee.db.drafts import save

            try:
                await self._write(save, self._engine, changed, removed)
            except Exception:
                log.exception("Could not persist message drafts")
        for recipient in list(self._clients):
            entries = [d for d in changed if self._prefix_visible(recipient, d.key.prefix)]
            gone = [key for key in removed if self._prefix_visible(recipient, key.prefix)]
            if entries or gone:
                self._send_action(recipient, Drafts(entries, gone))

    def _with_recent_use(self, snapshot: Snapshot) -> Snapshot:
        return replace(
            snapshot,
            recent_repositories=self.recent_use.repositories(),
            recent_containers=self.recent_use.containers(),
        )

    def _record_use(self, client: _Client, prefix: str, container: str | None) -> bool:
        """Record a visit the client may make: to a repository it may see that
        the latest gather holds, and only to that repository's own container.
        Before the first gather nothing is known, so nothing is recorded.
        Whether it was recorded."""
        if not prefix or not self._prefix_visible(client, prefix) or self._latest is None:
            return False
        group = next((g for g in self._latest.groups if g.prefix == prefix), None)
        if group is None or (
            container and all(info.name != container for info in group.containers)
        ):
            return False
        order = (self.recent_use.repositories(), self.recent_use.containers())
        changed = self.recent_use.visit(prefix, container, datetime.now(UTC))
        if order == (self.recent_use.repositories(), self.recent_use.containers()):
            # Already on top: nothing any client shows moves, so neither write
            # nor broadcast -- every web navigation reports a visit. The kept
            # stored times still give the same order.
            return True
        task = asyncio.create_task(self._recent_use_changed(changed))
        self._recent_use_tasks.add(task)
        task.add_done_callback(self._recent_use_tasks.discard)
        return True

    async def _recent_use_changed(self, changed: list[Use]) -> None:
        """Persist a visit, then send every client the latest snapshot with the new order."""
        await self._persist_recent_use(changed, [])
        if self._latest is not None:
            self._latest = self._with_recent_use(self._latest)
            await self._broadcast(self._latest)

    async def _persist_recent_use(self, changed: list[Use], removed: list[UseKey]) -> None:
        if self._engine is None:
            return
        from jailbee.db.recent_use import save

        try:
            await self._write(save, self._engine, changed, removed)
        except Exception:
            log.exception("Could not persist recent use")

    async def _sample_host_history(self) -> None:
        """Offer the sampler a sample every tick, on its own task: a gather
        that stalls or runs long never leaves a gap in the host history."""
        if self._engine is None:
            return
        while True:
            await self._take_host_sample()
            await asyncio.sleep(TICK_SECONDS)

    async def _take_host_sample(self) -> None:
        assert self._engine is not None
        from jailbee.state_service.host_history import store

        try:
            plan = await asyncio.to_thread(self._host_history.due)
            if plan is None:
                return
            # Shielded: a shutdown cancels the sampling, never a write in flight.
            await asyncio.shield(self._write(store, self._engine, plan))
        except Exception:
            log.exception("Could not sample host history")

    def _host_history_reply(self, query: HostHistoryQuery) -> HostHistoryReply:
        from jailbee.state_service.host_history import read_window

        now = datetime.now(UTC)
        try:
            samples, reference = read_window(
                self._engine, query.metric, query.window_seconds, now, pool=query.pool
            )
        except ValueError as exc:
            return HostHistoryReply(query.request_id, query.metric, now, error=str(exc))
        except Exception:
            log.exception("Could not read host history")
            return HostHistoryReply(
                query.request_id, query.metric, now, error="host history unavailable"
            )
        if query.metric != "load1":
            return HostHistoryReply(
                query.request_id, query.metric, now, samples, capacity_bytes=reference
            )
        return HostHistoryReply(query.request_id, query.metric, now, samples, cpus=reference)

    def _card_history(self, groups: list[RepoGroup]) -> dict[str, list[ResourceSample]]:
        return {
            info.name: self._history.card_samples(info.name, info.uuid)
            for group in groups
            for info in group.containers
        }

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client: _Client | None = None
        view_tasks: set[asyncio.Task[None]] = set()
        self._writers.add(writer)
        try:
            hello = decode(await reader.readline())
            if not isinstance(hello, Hello):
                raise ProtocolError(f"expected hello, got {type(hello).__name__}")
            writer.write(encode(Hello(PROTOCOL, self._version)))
            await writer.drain()
            # A client of another version only gets to ask us to go away.
            if hello.protocol == PROTOCOL and hello.version == self._version:
                client = _Client(
                    writer,
                    Path(hello.cwd_root) if hello.cwd_root else None,
                    hello.dashboard_id,
                    frozenset(hello.excluded_prefixes),
                    hello.transport,
                )
                client.replaying = True
                self._clients.add(client)
                entries = [
                    entry for entry in self._actions.values() if self._in_scope(entry, client)
                ]
                if not self._send_action(client, ActionSyncStart(), replay=True):
                    return
                for entry in entries:
                    if not self._send_action(client, replace(entry, output=""), replay=True):
                        return
                    if entry.output and not self._send_action(
                        client, ActionOutput(entry.entry_id, entry.output), replay=True
                    ):
                        return
                    if (
                        entry.finished
                        and entry.state != "interrupted"
                        and not self._send_action(
                            client,
                            ActionFinish(
                                entry.entry_id,
                                entry.status,
                                entry.refused,
                                entry.error,
                                entry.cancelled,
                                entry.declined,
                                finished_at=entry.finished_at,
                            ),
                            replay=True,
                        )
                    ):
                        return
                    question = self._questions.get(entry.entry_id)
                    if question is not None and not self._send_action(
                        client, self._question_for_client(client, question[0]), replay=True
                    ):
                        return
                    await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT_SECONDS)
                if not self._send_action(client, ActionSyncEnd(), replay=True):
                    return
                await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT_SECONDS)
                while client.pending:
                    line = client.pending.pop(0)
                    client.pending_bytes -= len(line)
                    writer.write(line)
                    await asyncio.wait_for(writer.drain(), DRAIN_TIMEOUT_SECONDS)
                client.replaying = False
                # Always, even empty: a frontend treats this first replay as
                # history already seen, and only later changes as new.
                writer.write(encode(self._notification_state(client)))
                for drafts in self._draft_state(client):
                    writer.write(encode(drafts))
                if self._gather_error is not None:
                    # First, so the retained snapshot is never taken for current state.
                    writer.write(encode(self._gather_error))
                if self._latest is not None:
                    writer.write(encode(_scope_quota(self._latest, client.excluded_prefixes)))
                await writer.drain()
            while line := await reader.readline():
                message = decode(line)
                if isinstance(message, (Shutdown, Drain)) and hello.transport != "none":
                    log.warning("remote client attempted service lifecycle control")
                    break
                if isinstance(message, Shutdown):
                    log.info("shutdown requested by a client")
                    self._stopping = True
                elif isinstance(message, (ActivityQuery, Drain)):
                    if isinstance(message, Drain):
                        self._draining = True
                    writer.write(
                        encode(
                            ServiceActivity(
                                len(self._action_tasks), len(self._questions), self._draining
                            )
                        )
                    )
                    await writer.drain()
                elif client is None:
                    continue
                elif isinstance(message, ResolveNotification):
                    from jailbee.state_service.action_notifications import command_question_id

                    visible = any(
                        entry.key == message.key
                        for entry in (await self._scoped_notifications(client)).entries
                    )
                    current = self.notifications.entries.get(message.key)
                    resolved = (
                        visible
                        and current is not None
                        and command_question_id(message.key) is None
                        and (message.created_at is None or current.created_at == message.created_at)
                        and self.notifications.resolve(message.key)
                    )
                    if resolved:
                        await self.publish_notifications()
                    if message.request_id:
                        self._send_action(
                            client, ResolveNotificationReply(message.request_id, resolved)
                        )
                elif isinstance(message, Visit):
                    self._record_use(client, message.prefix, message.container)
                elif isinstance(message, DismissNotification):
                    dismissed = await self._dismiss_notification(client, message.key)
                    if dismissed:
                        await self.publish_notifications()
                    if message.request_id:
                        self._send_action(
                            client, ResolveNotificationReply(message.request_id, dismissed)
                        )
                elif isinstance(message, DraftUpdate):
                    draft, evicted, stale = self._store_draft(client, message)
                    if draft is None:
                        # The writer must hear of it, or its tab waits for an ack forever.
                        refused = DraftRefused(
                            message.key, message.origin, message.client_revision, stale
                        )
                        self._send_action(client, refused)
                    else:
                        await self._drafts_changed([draft], evicted)
                elif isinstance(message, ActionViewQuery):
                    task = asyncio.create_task(self._send_view(client, message))
                    view_tasks.add(task)
                    task.add_done_callback(view_tasks.discard)
                elif isinstance(message, ContainerDetailsQuery):
                    snapshot = self._latest
                    info = (
                        next(
                            (
                                c
                                for g in snapshot.groups
                                if g.prefix not in client.excluded_prefixes
                                and (
                                    client.cwd_root is None
                                    or (
                                        g.repo_root is not None
                                        and Path(g.repo_root).is_relative_to(client.cwd_root)
                                    )
                                )
                                for c in g.containers
                                if c.name == message.name
                            ),
                            None,
                        )
                        if snapshot
                        else None
                    )
                    writer.write(
                        encode(
                            ContainerDetailsReply(
                                message.request_id,
                                info,
                                self._history.samples(info.name, info.uuid) if info else [],
                                replace(_scope_quota(snapshot, client.excluded_prefixes), groups=[])
                                if info and snapshot
                                else None,
                            )
                        )
                    )
                    await writer.drain()
                elif isinstance(message, HostHistoryQuery):
                    reply = await asyncio.to_thread(self._host_history_reply, message)
                    writer.write(encode(reply))
                    await writer.drain()
                elif isinstance(message, RunActionBatch):
                    self._start_batch(client, message)
                elif isinstance(message, RunAction):
                    self._start_action(client, message)
                elif isinstance(message, DismissBatch):
                    task = asyncio.create_task(self._dismiss_batch(client, message))
                    self._dismiss_tasks.add(task)
                    task.add_done_callback(self._dismiss_tasks.discard)
                elif isinstance(message, DismissAction):
                    self._dismiss_action(client, message.entry_id)
                elif isinstance(message, CancelAction):
                    self._cancel_action(client, message.entry_id, message.cancelled)
                elif isinstance(message, AnswerActionQuestion):
                    await self._answer_question(client, message)
                elif isinstance(message, Active):
                    client.active = message.value
                elif isinstance(message, Refresh):
                    client.action_scope.clear()
                    self._refresh = True
                    settle = min(max(message.settle, 0.0), MAX_SETTLE_SECONDS)
                    self._fast_until = max(self._fast_until, self._clock() + settle)
                self._wake.set()
        except (ProtocolError, ConnectionError, ValueError, TimeoutError) as exc:
            # ValueError: a line over the reader's limit (LimitOverrunError's base).
            log.info("dropping a client: %s", exc)
        finally:
            for task in view_tasks:
                task.cancel()
            self._writers.discard(writer)
            if client is not None:
                self._drop(client)
            else:
                writer.close()

    async def _send_view(self, client: _Client, query: ActionViewQuery) -> None:
        try:
            workers = (
                self._outbox_plan_workers
                if query.view == "outbox" and query.argv[:2] == ["outbox", "apply"]
                else self._view_workers
            )
            reply = await workers.run(client, lambda: self._read_action_view(client, query))
        except ValueError as exc:
            reply = ActionViewReply(query.request_id, error=str(exc))
        if client.writer.is_closing():
            return
        try:
            client.writer.write(encode(reply))
            await client.writer.drain()
        except (ConnectionError, OSError):
            pass

    def _view_groups(self, client: _Client, query: ActionViewQuery) -> list[RepoGroup]:
        from jailbee.global_config import default_global_config_path, load_global_config
        from jailbee.state_service.action_views import check_view_policy

        if client.transport != "none":
            config, _ = load_global_config(default_global_config_path())
            check_view_policy(
                getattr(config.remote, client.transport), query.view, transport=client.transport
            )
        groups = []
        for group in self._latest.groups if self._latest else []:
            if (
                group.prefix in client.excluded_prefixes
                or group.prefix in query.excluded_prefixes
                or group.repo_root is None
            ):
                continue
            if client.transport != "none":
                try:
                    _, prefix = self._remote_repo(client, group.repo_root, group.repo_root)
                except (ValueError, OSError):
                    continue
                if prefix != group.prefix:
                    continue
            elif client.cwd_root and not Path(group.repo_root).is_relative_to(client.cwd_root):
                continue
            groups.append(group)
        return groups

    def _read_action_view(self, client: _Client, query: ActionViewQuery) -> ActionViewReply:
        from jailbee.state_service.action_views import account_rows, egress_rows, mount_rows

        try:
            if self._latest is None or self._view_incus is None:
                raise ValueError("View unavailable while state service is disconnected")
            groups = self._view_groups(client, query)

            def scope_key(values: list[RepoGroup]) -> list[Any]:
                return [(g.prefix, g.repo_root, [c.name for c in g.containers]) for g in values]

            scope_before = scope_key(groups)
            if query.view == "quota":
                from jailbee.state_service.action_views import quota_rows

                rows = quota_rows(groups, self._view_incus)
                self._gatherer.quota_requested()
            elif query.view == "accounts":
                rows = account_rows(groups, self._view_incus)
            elif query.view == "outbox":
                from jailbee.state_service.action_views import outbox_rows

                excluded = list(query.excluded_prefixes)
                if client.transport != "none":
                    from jailbee.global_config import default_global_config_path, load_global_config

                    config, _ = load_global_config(default_global_config_path())
                    policy = getattr(config.remote, client.transport)
                    excluded = sorted(
                        client.excluded_prefixes
                        | frozenset(query.excluded_prefixes)
                        | frozenset(policy.excluded_repos)
                    )
                rows = outbox_rows(
                    groups,
                    query.name,
                    query.argv,
                    lambda argv: self._check_policy(client, argv),
                    incus=self._view_incus,
                    environment=query.environment,
                    transport=client.transport,
                    excluded_prefixes=excluded,
                )
            else:
                repository = (query.name or "").startswith("repo:")
                group = next(
                    (
                        g
                        for g in groups
                        if (
                            g.prefix == (query.name or "").removeprefix("repo:")
                            if repository
                            else any(c.name == query.name for c in g.containers)
                        )
                    ),
                    None,
                )
                if group is None or query.name is None:
                    raise ValueError("Target unavailable or outside repository scope")
                if query.view == "mounts":
                    from jailbee.config import load_repo_config

                    assert group.repo_root is not None
                    cfg = load_repo_config(Path(group.repo_root))
                    info = next(c for c in group.containers if c.name == query.name)
                    rows = mount_rows(
                        info,
                        [
                            (kind, mount.description, mount.container)
                            for kind, mount in cfg.optional_mounts.items()
                        ],
                    )
                else:
                    rows = egress_rows(group, None if repository else query.name, self._view_incus)
            # Config can change during a domain read. Never return data acquired
            # under a wider scope than the policy currently permits.
            if scope_before != scope_key(self._view_groups(client, query)):
                raise ValueError("Repository scope changed; refresh this view")
            return ActionViewReply(query.request_id, rows)
        except Exception:
            log.debug("action view query failed", exc_info=True)
            return ActionViewReply(
                query.request_id,
                error=(
                    "View unavailable or no longer permitted; refresh and check "
                    "repository scope and command policy"
                ),
            )

    def _check_policy(
        self, client: _Client, argv: list[str], *, approved_outbox: bool = False
    ) -> Any:
        from jailbee.dashboard.commands import check_dashboard_command
        from jailbee.global_config import default_global_config_path, load_global_config

        policy = None
        if client.transport != "none":
            config, _ = load_global_config(default_global_config_path())
            policy = getattr(config.remote, client.transport)
        check_dashboard_command(
            argv,
            policy,
            transport=client.transport,
            excluded_prefixes=client.excluded_prefixes,
            approved_outbox=approved_outbox,
        )
        return policy

    @staticmethod
    def _repo_free_action(argv: list[str]) -> bool:
        from jailbee.remote_ssh.router import command_path

        path = command_path(argv)
        return (
            path.startswith("orphan ")
            or path in {"resume", "account ls"}
            or (
                path == "stop"
                and "--all" in argv[: argv.index("--") if "--" in argv else len(argv)]
            )
        )

    def _remote_repo(
        self, client: _Client, root: str, cwd: str, *, admitted_prefix: str | None = None
    ) -> tuple[str, str]:
        """The registered repository a remote client may see at ``root``.

        ``admitted_prefix`` stands in for a registry row that has gone: an
        entry the client was already admitted to stays visible after its
        repository is unregistered (`repo rm` deletes the row last), still
        subject to the policy's ``excluded_repos`` and the client's scope.
        """
        from jailbee.global_config import default_global_config_path, load_global_config
        from jailbee.remote_ssh.repo_scope import registered_repos

        config, _ = load_global_config(default_global_config_path())
        policy = getattr(config.remote, client.transport)
        root_path, cwd_path = Path(root).resolve(), Path(cwd).resolve()
        matches = [
            repo
            for repo in registered_repos(engine=self._engine)
            if repo.root.resolve() == root_path
        ]
        prefix = matches[0].prefix if matches else admitted_prefix
        if prefix is None or prefix in policy.excluded_repos:
            raise ValueError("repository is not visible to this remote dashboard")
        if not cwd_path.is_relative_to(root_path):
            raise ValueError("action directory is outside the registered repository")
        if client.cwd_root is not None and not root_path.is_relative_to(client.cwd_root.resolve()):
            raise ValueError("repository is outside the dashboard scope")
        return str(root_path), prefix

    def _question_for_client(self, client: _Client, question: ActionQuestion) -> ActionQuestion:
        entry = self._actions[question.entry_id]
        try:
            self._check_policy(client, entry.argv)
        except (ValueError, OSError):
            return replace(question, can_answer=False, reason="answer in a local dashboard")
        return question

    def _prepare_action(
        self, client: _Client, request: RunAction
    ) -> tuple[ActionEntry, Any] | None:
        if self._draining:
            self._send_action(client, ActionRejected(request.entry_id, "state service is draining"))
            return None
        owner = request.owner_id if client.transport == "web" else request.origin
        if (
            not client.dashboard_id
            or owner != client.dashboard_id
            or (
                client.transport == "web"
                and (
                    not request.origin
                    or len(request.origin) > 128
                    or any(ord(c) < 32 for c in request.origin)
                )
            )
        ):
            self._send_action(
                client, ActionRejected(request.entry_id, "dashboard identity mismatch")
            )
            return None
        if request.entry_id <= 0 or request.entry_id >= 2**63 or request.entry_id in self._actions:
            self._send_action(
                client, ActionRejected(request.entry_id, "invalid or duplicate action id")
            )
            return None
        try:
            policy = self._check_policy(
                client, request.argv, approved_outbox=request.approved_outbox
            )
            root, prefix, cwd = request.repo_root, request.prefix, request.cwd
            if client.transport != "none":
                if self._repo_free_action(request.argv):
                    root = cwd = str(Path.home().resolve())
                    prefix = ""
                else:
                    root, prefix = self._remote_repo(client, request.repo_root, request.cwd)
        except (ValueError, OSError) as exc:
            self._send_action(client, ActionRejected(request.entry_id, str(exc)))
            return None
        entry = ActionEntry(
            request.entry_id,
            request.argv,
            cwd,
            request.target,
            request.origin,
            client.transport,
            root,
            prefix,
        )
        entry = replace(
            entry,
            owner_id=client.dashboard_id,
            request_id=request.request_id,
            batch_id=request.batch_id,
            batch_members=request.batch_members,
            member_progress=dict.fromkeys(request.batch_members, MemberProgress())
            if request.batch_id is not None and len(request.batch_members) > 1
            else {},
            approved_outbox=client.transport == "web" and request.approved_outbox,
            cwd_root=(root if client.transport != "none" else request.cwd_root or root),
            excluded_prefixes=(
                sorted(
                    client.excluded_prefixes
                    | frozenset(request.excluded_prefixes)
                    | frozenset(policy.excluded_repos)
                )
                if client.transport != "none"
                else list(request.excluded_prefixes)
            ),
        )
        return entry, policy

    def _start_action(self, client: _Client, request: RunAction) -> None:
        prepared = self._prepare_action(client, request)
        if prepared is None:
            return
        entry, policy = prepared
        self._actions[entry.entry_id] = entry
        self._broadcast_action(entry)
        self._action_changed(entry)
        self._record_action_use(client, entry)
        self._launch_action(client, request, entry, policy)

    def _record_action_use(self, client: _Client, entry: ActionEntry) -> None:
        """A dashboard action started on a repository or its container is use
        of it; an action of no repository (the host) is none."""
        groups = self._latest.groups if self._latest is not None else []
        container = next(
            (
                info.name
                for group in groups
                if group.prefix == entry.prefix
                for info in group.containers
                if info.name == entry.target
            ),
            None,
        )
        self._record_use(client, entry.prefix, container)

    def _launch_action(
        self, client: _Client, request: RunAction, entry: ActionEntry, policy: Any
    ) -> asyncio.Task[None]:
        from jailbee.dashboard.runner import ActionCancellation, popen_spawn, run_action

        entry = replace(entry, started_at=datetime.now(UTC))
        self._actions[entry.entry_id] = entry
        self._broadcast_action(entry)
        self._action_changed(entry)
        cwd = entry.cwd
        loop = asyncio.get_running_loop()

        def send_output(chunk: str) -> None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(
                    self._action_output, ActionOutput(request.entry_id, chunk)
                )

        def send_member(event: MemberEvent) -> None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(
                    self._action_output,
                    ActionOutput(request.entry_id, event.output, event.name, event.state),
                )

        disconnected = threading.Event()
        cancellation = ActionCancellation()
        self._action_cancellations[request.entry_id] = cancellation

        def ask(prompt: Prompt) -> Any:
            future = asyncio.run_coroutine_threadsafe(
                self._ask_question(request.entry_id, prompt, disconnected), loop
            )
            return future.result()

        def disconnect() -> None:
            disconnected.set()
            loop.call_soon_threadsafe(self._resolve_question, request.entry_id, None, None)

        def run() -> None:
            environment = dict(request.environment)
            if client.transport == "web":
                import json

                from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_SESSION_ENV

                environment[REMOTE_SESSION_ENV] = "1"
                environment[REMOTE_EXCLUDED_REPOS_ENV] = json.dumps(entry.excluded_prefixes)
            try:
                result = run_action(
                    request.argv,
                    cwd=Path(cwd),
                    transport=client.transport,
                    policy=policy,
                    on_prompt=ask,
                    on_disconnect=disconnect,
                    spawn=self._action_spawn or popen_spawn,
                    on_output=send_output,
                    address_flags=request.address_flags,
                    cancellation=cancellation,
                    environment=environment,
                    approved_outbox=request.approved_outbox,
                    on_member=send_member if entry.member_progress else None,
                    members=tuple(entry.member_progress),
                )
                finish = ActionFinish(
                    request.entry_id,
                    result.status,
                    result.refused,
                    result.error,
                    result.cancelled,
                    result.declined,
                )
            except Exception as exc:
                finish = ActionFinish(request.entry_id, error=str(exc))
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._action_finish, finish, cancellation.cancelled)

        async def wait_for_action() -> None:
            done = loop.create_future()

            def work() -> None:
                try:
                    run()
                finally:
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(done.set_result, None)

            threading.Thread(target=work, name="jailbee-action", daemon=True).start()
            await done

        task = asyncio.create_task(wait_for_action())
        self._action_tasks.add(task)

        def action_done(done: asyncio.Task[None]) -> None:
            self._action_tasks.discard(done)
            self._action_cancellations.pop(request.entry_id, None)
            if not self._clients and not self._action_tasks and not self._questions:
                self._idle_since = self._clock()
            self._wake.set()

        task.add_done_callback(action_done)
        return task

    def _start_batch(self, client: _Client, batch: RunActionBatch) -> None:
        requests = batch.requests
        if not requests:
            return
        ids = [request.entry_id for request in requests]
        if len(set(ids)) != len(ids):
            self._send_action(client, ActionRejected(ids[0], "invalid or duplicate action id"))
            return
        prepared = []
        for request in requests:
            item = self._prepare_action(client, request)
            if item is None:
                if request is not requests[0]:
                    self._send_action(client, ActionRejected(ids[0], "batch rejected"))
                return
            prepared.append(item)
        for entry, _policy in prepared:
            self._actions[entry.entry_id] = entry
            self._broadcast_action(entry)
            self._action_changed(entry)
            self._record_action_use(client, entry)

        if batch.mode == "parallel":
            for request, (entry, policy) in zip(requests, prepared, strict=True):
                self._launch_action(client, request, entry, policy)
            return

        async def run_batch() -> None:
            for _index, (request, (entry, policy)) in enumerate(
                zip(requests, prepared, strict=True)
            ):
                if self._stopping:
                    break
                await self._launch_action(client, request, entry, policy)
                finished = self._actions.get(entry.entry_id)
                if finished is None or finished.error is not None or finished.refused is not None:
                    break
            else:
                return
            for remaining in requests[_index + (0 if self._stopping else 1) :]:
                self._action_finish(ActionFinish(remaining.entry_id, error="batch stopped"), True)

        task = asyncio.create_task(run_batch())
        self._action_tasks.add(task)
        task.add_done_callback(self._action_tasks.discard)

    async def _ask_question(
        self, entry_id: int, prompt: Prompt, disconnected: threading.Event
    ) -> Any:
        if disconnected.is_set():
            return None
        self._question_serial += 1
        question = ActionQuestion(entry_id, self._question_serial, prompt)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._questions[entry_id] = (question, future)
        entry = replace(self._actions[entry_id], state="awaiting")
        self._actions[entry_id] = entry
        self._broadcast_action(entry)
        self._action_changed(entry)
        self._broadcast_action(question)
        from jailbee.state_service.action_notifications import command_question_notification

        self._notifications_dirty |= self.notifications.publish(
            command_question_notification(entry, question)
        )
        self._wake.set()
        try:
            return await future
        finally:
            if self._questions.get(entry_id, (None, None))[0] == question:
                self._questions.pop(entry_id, None)
                self._close_command_question(question)

    def _close_command_question(self, question: ActionQuestion) -> None:
        from jailbee.state_service.action_notifications import command_question_key

        if self.notifications.resolve(command_question_key(question)):
            self._notifications_dirty = True
            self._wake.set()

    async def _answer_question(self, client: _Client, answer: AnswerActionQuestion) -> None:
        entry = self._actions.get(answer.entry_id)
        pending = self._questions.get(answer.entry_id)
        if (
            entry is None
            or pending is None
            or not client.dashboard_id
            or pending[0].question_id != answer.question_id
        ):
            return
        try:
            allowed = await asyncio.to_thread(
                self._resolve_action_scope, entry, client, strict=True
            )
            if not allowed:
                raise ValueError("action is outside the dashboard scope")
            await asyncio.to_thread(self._check_policy, client, entry.argv)
        except (ValueError, OSError) as exc:
            self._send_action(client, ActionRejected(answer.entry_id, str(exc)))
            return
        if self._questions.get(answer.entry_id) == pending:
            self._resolve_question(answer.entry_id, answer.value, client.dashboard_id)

    def _resolve_question(self, entry_id: int, value: Any, answered_by: str | None) -> None:
        pending = self._questions.pop(entry_id, None)
        if pending is None:
            return
        question, future = pending
        self._close_command_question(question)
        entry = self._actions[entry_id]
        prompt = question.prompt
        argv = entry.argv
        is_merge = bool(argv and (argv[0] == "merge" or argv[:2] == ["git", "merge"]))
        if (
            is_merge
            and prompt.kind == "choose_many"
            and prompt.context is not None
            and prompt.context.purpose == "merge_targets"
            and isinstance(value, list)
            and all(isinstance(item, str) for item in value)
        ):
            labels = {option.id: option.label for option in prompt.options}
            if all(item in labels for item in value):
                entry = replace(entry, merge_targets=[labels[item] for item in value])
        entry = replace(entry, state="running")
        self._actions[entry_id] = entry
        self._broadcast_action(entry)
        self._action_changed(entry)
        if not future.done():
            future.set_result(value)
        self._broadcast_action(ActionQuestionResolved(entry_id, question.question_id, answered_by))

    def _in_scope(self, entry: ActionEntry, client: _Client) -> bool:
        # Output bursts reuse a read-scope decision. Refresh/reconnect or the
        # short TTL revalidates changed policy/registrations; writes never cache.
        if client.transport != "none" and self._repo_free_action(entry.argv):
            return self._resolve_action_scope(entry, client)
        now = self._clock()
        if now >= client.action_scope_until:
            client.action_scope.clear()
            client.action_scope_until = now + ACTION_SCOPE_CACHE_SECONDS
        if entry.entry_id not in client.action_scope:
            client.action_scope[entry.entry_id] = self._resolve_action_scope(entry, client)
        return client.action_scope[entry.entry_id]

    def _resolve_action_scope(
        self, entry: ActionEntry, client: _Client, *, strict: bool = False
    ) -> bool:
        """Whether ``client`` may see ``entry``, remembering each admission.

        Policy and exclusions are re-checked every time; only a vanished
        registry row does not revoke an entry this dashboard was already
        admitted to, so a `repo rm` still reaches it with output and finish.
        ``strict`` ignores that fallback: answering and cancelling need a
        repository that is still registered.
        """
        allowed = self._check_action_scope(entry, client, strict=strict)
        key = self._admission_key(client)
        if allowed and key is not None:
            with self._admitted_lock:
                # A dismissed or pruned entry is never re-admitted.
                if entry.entry_id in self._actions:
                    self._admitted.setdefault(entry.entry_id, set()).add(key)
        return allowed

    @staticmethod
    def _admission_key(client: _Client) -> tuple[str, str] | None:
        # Local clients never need the fallback: their scope has no registry check.
        if client.transport == "none" or not client.dashboard_id:
            return None
        return (client.transport, client.dashboard_id)

    def _forget_admissions(self, entry_id: int) -> None:
        with self._admitted_lock:
            self._admitted.pop(entry_id, None)

    def _check_action_scope(
        self, entry: ActionEntry, client: _Client, *, strict: bool = False
    ) -> bool:
        if self._owns(entry, client):
            return True
        if (
            client.excluded_prefixes
            and not client.excluded_prefixes.issubset(entry.excluded_prefixes)
            and self._repo_free_action(entry.argv)
        ):
            return False
        if client.transport != "none":
            try:
                if self._repo_free_action(entry.argv):
                    from jailbee.global_config import (
                        default_global_config_path,
                        load_global_config,
                    )

                    config, _ = load_global_config(default_global_config_path())
                    policy = getattr(config.remote, client.transport)
                    excluded = client.excluded_prefixes | frozenset(policy.excluded_repos)
                    # Repo-free output/questions may name every repository the
                    # command could touch. Never replay a broader action scope.
                    return (
                        client.cwd_root is None
                        and Path(entry.cwd).resolve() == Path.home().resolve()
                        and excluded.issubset(entry.excluded_prefixes)
                    )
                key = self._admission_key(client)
                with self._admitted_lock:
                    admitted = (
                        not strict
                        and key is not None
                        and key in self._admitted.get(entry.entry_id, ())
                    )
                root, prefix = self._remote_repo(
                    client,
                    entry.repo_root,
                    entry.cwd,
                    admitted_prefix=entry.prefix if admitted else None,
                )
            except (ValueError, OSError):
                return False
            if root != str(Path(entry.repo_root).resolve()) or prefix != entry.prefix:
                return False
        if entry.prefix in client.excluded_prefixes:
            return False
        if client.cwd_root is None or entry.cwd_root is None:
            return True
        try:
            Path(entry.cwd_root).resolve().relative_to(client.cwd_root.resolve())
        except ValueError:
            return False
        return True

    def _broadcast_action(
        self,
        message: ActionEntry
        | ActionOutput
        | ActionFinish
        | ActionQuestion
        | ActionQuestionResolved,
    ) -> None:
        entry = self._actions[message.entry_id] if not isinstance(message, ActionEntry) else message
        for recipient in list(self._clients):
            if self._in_scope(entry, recipient):
                outgoing = (
                    self._question_for_client(recipient, message)
                    if isinstance(message, ActionQuestion)
                    else message
                )
                self._send_action(recipient, outgoing)

    async def _dismiss_batch(self, client: _Client, batch: DismissBatch) -> None:
        from jailbee.dashboard.notifications import job_row
        from jailbee.state_service.action_notifications import action_key
        from jailbee.state_service.dismissed_jobs import fingerprint, save_batch

        entry_rejections: dict[int, str] = {}
        notice_rejections: dict[str, str] = {}
        job_rejections: dict[str, str] = {}
        jobs: dict[str, str] = {}
        actions: dict[int, ActionEntry] = {}
        notices: set[str] = set()
        groups = self._latest.groups if self._latest else []
        for target in dict.fromkeys(batch.job_targets):
            group = next((g for g in groups if any(c.name == target for c in g.containers)), None)
            info = next((c for c in group.containers if c.name == target), None) if group else None
            allowed = bool(
                group
                and group.prefix not in client.excluded_prefixes
                and (
                    client.cwd_root is None
                    or (
                        group.repo_root is not None
                        and Path(group.repo_root)
                        .resolve()
                        .is_relative_to(client.cwd_root.resolve())
                    )
                )
            )
            if allowed and client.transport != "none":
                try:
                    assert group is not None and group.repo_root is not None
                    root, prefix = await asyncio.to_thread(
                        self._remote_repo, client, group.repo_root, group.repo_root
                    )
                    allowed = prefix == group.prefix and root == str(
                        Path(group.repo_root).resolve()
                    )
                except (ValueError, OSError, AssertionError):
                    allowed = False
            row = job_row(info) if info and allowed else None
            key = fingerprint(info) if info and allowed else None
            if row is None or not row.failed or key is None:
                job_rejections[target] = "Job unavailable, running or missing identity"
            elif (batch.job_identities or {}).get(target) == "":
                job_rejections[target] = "Job unavailable or missing identity"
            elif (batch.job_identities or {}).get(target, key) != key:
                job_rejections[target] = "Job changed; review the new job"
            else:
                jobs[target] = key
        visible_notices = {
            entry.key for entry in (await self._scoped_notifications(client)).entries
        }
        for key in dict.fromkeys(batch.notice_keys):
            notice = self.notifications.entries.get(key)
            if key not in visible_notices or notice is None:
                notice_rejections[key] = "notification not found or outside dashboard scope"
            elif notice.type in ("waiting", "questions"):
                notice_rejections[key] = "Notification still needs an answer"
            else:
                notices.add(key)
        for entry_id in dict.fromkeys(batch.entry_ids):
            entry = self._actions.get(entry_id)
            if entry is None or not entry.finished:
                entry_rejections[entry_id] = "action not found or not finished"
            elif not await asyncio.to_thread(self._resolve_action_scope, entry, client):
                entry_rejections[entry_id] = "action is outside the dashboard scope"
            elif self._actions.get(entry_id) is not entry:
                entry_rejections[entry_id] = "action not found or no longer finished"
            else:
                actions[entry_id] = entry
                notices.add(action_key(entry_id))
        changed = [
            replace(n, resolved=True)
            for key, n in self.notifications.entries.items()
            if key in notices and not n.resolved
        ]
        if jobs or actions or changed:
            try:
                # Only wait for an in-flight write, not unrelated streaming actions.
                for entry_id in actions:
                    self._persist_pending.pop(entry_id, None)
                if self._engine is not None:
                    await self._write(
                        save_batch, self._engine, set(jobs.values()), list(actions), changed
                    )
            except Exception:
                log.exception("Could not persist batch dismissal")
                for entry_id, entry in actions.items():
                    if self._actions.get(entry_id) is entry:
                        self._action_changed(entry)
                entry_rejections.update(dict.fromkeys(actions, "Could not save action dismissal"))
                notice_rejections.update(
                    dict.fromkeys(
                        notices.intersection(batch.notice_keys),
                        "Could not save notification dismissal",
                    )
                )
                job_rejections.update(dict.fromkeys(jobs, "Could not save job dismissal"))
                actions.clear()
                jobs.clear()
                notices.clear()
            else:
                self._dismissed_jobs.update(jobs.values())
                for key in notices:
                    self.notifications.resolve(key)
                for entry_id in actions:
                    self._actions.pop(entry_id, None)
                if self._latest is not None and jobs:
                    self._latest = replace(
                        self._latest, dismissed_jobs=sorted(self._dismissed_jobs)
                    )
                for recipient in list(self._clients):
                    visible = []
                    for entry_id, entry in actions.items():
                        if await asyncio.to_thread(self._resolve_action_scope, entry, recipient):
                            visible.append(entry_id)
                    for entry_id in actions:
                        recipient.action_scope.pop(entry_id, None)
                    state = await self._scoped_notifications(recipient)
                    self._send_action(
                        recipient,
                        replace(
                            state,
                            dismissed_actions=visible,
                            dismissed_jobs=sorted(self._dismissed_jobs) if jobs else None,
                        ),
                    )
                for entry_id in actions:
                    self._forget_admissions(entry_id)
        self._send_action(
            client,
            DismissBatchReply(
                batch.request_id, entry_rejections, notice_rejections, job_rejections
            ),
        )

    async def _dismiss_notification(self, client: _Client, key: str) -> bool:
        """The dismiss model (#239): put a notice away without destroying work.

        A finished action entry's notice is acknowledged (resolved), which files
        the entry in the archive; finished work without a notice of its own (a
        stopped or cancelled command, or one whose notice was bounded away) gets
        an acknowledged one. Every other notice -- a pending question or waiting
        agent, a message, a one-shot notice -- is archived: kept, out of
        attention, still answerable, until the archive expiry or Clear archive
        resolves it. Nothing is answered, cancelled or deleted.
        """
        from jailbee.state_service.action_notifications import (
            action_entry_id,
            action_notification,
        )

        current = self.notifications.entries.get(key)
        entry_id = action_entry_id(key)
        entry = self._actions.get(entry_id) if entry_id is not None else None
        if current is None:
            if (
                entry is None
                or not entry.finished
                or not await asyncio.to_thread(self._resolve_action_scope, entry, client)
            ):
                return False
            return self.notifications.publish(replace(action_notification(entry), resolved=True))
        visible = any(
            held.key == key for held in (await self._scoped_notifications(client)).entries
        )
        if not visible:
            return False
        if entry is not None and entry.finished:
            return self.notifications.resolve(key)
        return self.notifications.archive(key)

    def _dismiss_action(self, client: _Client, entry_id: int) -> None:
        entry = self._actions.get(entry_id)
        if entry is None or not entry.finished or not self._in_scope(entry, client):
            return
        try:
            if not self._resolve_action_scope(entry, client):
                raise ValueError("action is outside the dashboard scope")
        except (ValueError, OSError) as exc:
            self._send_action(client, ActionRejected(entry_id, str(exc)))
            return
        del self._actions[entry_id]
        self._action_dismissed(entry_id)
        message = ActionDismissed(entry_id)
        for recipient in list(self._clients):
            if self._in_scope(entry, recipient):
                self._send_action(recipient, message)
            recipient.action_scope.pop(entry_id, None)
        self._forget_admissions(entry_id)

    def _cancel_action(self, client: _Client, entry_id: int, cancelled: bool = False) -> None:
        """Stop a running entry's command, under the same checks as a dismissal.

        Only a launched run can be stopped: its runner then returns and
        finishes the entry as interrupted, the one path every finish takes.
        A sequential batch's queued entry has no run yet and is left alone.
        """
        entry = self._actions.get(entry_id)
        cancellation = self._action_cancellations.get(entry_id)
        if entry is None or entry.finished or not self._in_scope(entry, client):
            return
        try:
            if not self._resolve_action_scope(entry, client, strict=True):
                raise ValueError("action is outside the dashboard scope")
            # An admitted web apply was already revision-pinned and approved.
            self._check_policy(client, entry.argv, approved_outbox=entry.approved_outbox)
            if cancellation is None:
                raise ValueError("the action has not started yet")
        except (ValueError, OSError) as exc:
            self._send_action(client, ActionRejected(entry_id, str(exc)))
            return
        if cancelled:
            self._cancelled_actions.add(entry_id)
        cancellation.cancel()

    def _action_output(self, message: ActionOutput) -> None:
        from jailbee.state_service.action_progress import apply_output

        previous = self._actions.get(message.entry_id)
        if previous is None:
            return
        if previous.finished and message.member_state is not None:
            # The output reader may outlive the command's wait. Keep its text,
            # but a late boundary must not reopen a settled member.
            if not message.chunk:
                return
            message = replace(message, member_state=None)
        entry = apply_output(previous, message)
        if entry is previous:
            return
        self._actions[entry.entry_id] = entry
        self._broadcast_action(message)
        self._action_changed(entry)

    def _action_finish(self, finish: ActionFinish, interrupted: bool = False) -> None:
        self._resolve_question(finish.entry_id, None, None)
        if finish.entry_id in self._cancelled_actions:
            self._cancelled_actions.discard(finish.entry_id)
            finish = replace(finish, cancelled=True)
            interrupted = False
        previous = self._actions[finish.entry_id]
        if (
            finish.declined
            and not (finish.error or finish.refused)
            and previous.argv[:1] == ["merge"]
            and all(member.state == "queued" for member in previous.member_progress.values())
        ):
            # The merge confirmation precedes work on any target.
            finish = replace(finish, cancelled=True)
        entry = replace(
            previous,
            finished_at=datetime.now(UTC),
            finished=True,
            state=(
                "interrupted"
                if interrupted
                else "cancelled"
                if finish.cancelled
                else "done"
                if finish.status == 0
                and not (finish.error or finish.refused or finish.cancelled or finish.declined)
                else "failed"
            ),
            status=finish.status,
            refused=finish.refused,
            error=finish.error,
            cancelled=finish.cancelled,
            declined=finish.declined,
        )
        from jailbee.state_service.action_progress import finish_members

        entry = finish_members(entry)
        self._actions[finish.entry_id] = entry
        self._broadcast_action(
            entry if interrupted else replace(finish, finished_at=entry.finished_at)
        )
        self._action_changed(entry)
        if entry.state == "done" and entry.argv and entry.argv[0] in {"mount", "unmount"}:
            # The device change can take another gather to show up in Incus.
            self._refresh = True
            self._fast_until = max(self._fast_until, self._clock() + DEFAULT_SETTLE_SECONDS)
            self._wake.set()
        if not interrupted and not finish.cancelled:
            from jailbee.state_service.action_notifications import action_notification

            notice = action_notification(entry)
            if notice.key not in self.notifications.entries:
                self._notifications_dirty |= self.notifications.publish(notice)
                self._wake.set()
        self._prune_finished_actions()

    def expire_archive_actions(self, now: datetime) -> None:
        expiry = self.notifications.archive_expiry
        if expiry is None:
            return
        cutoff = now - expiry
        for entry_id, entry in list(self._actions.items()):
            # An action enters the archive only once it finishes.
            created = entry.finished_at
            if (
                entry.finished
                and (
                    entry.state in ("done", "cancelled")
                    or (entry.state == "failed" and entry.cancelled)
                )
                and created is not None
                and created < cutoff
            ):
                del self._actions[entry_id]
                self._action_dismissed(entry_id)
                message = ActionDismissed(entry_id)
                for recipient in list(self._clients):
                    if self._in_scope(entry, recipient):
                        self._send_action(recipient, message)
                    recipient.action_scope.pop(entry_id, None)
                self._forget_admissions(entry_id)

    def _prune_finished_actions(self) -> None:
        from jailbee.db.actions import prune_finished

        entries, evicted = prune_finished(list(self._actions.values()), now=datetime.now(UTC))
        evicted_entries = {entry.entry_id: entry for entry in self._actions.values()}
        self._actions = {entry.entry_id: entry for entry in entries}
        for entry_id in evicted:
            entry = evicted_entries[entry_id]
            self._action_dismissed(entry_id)
            message = ActionDismissed(entry_id)
            for recipient in list(self._clients):
                if self._in_scope(entry, recipient):
                    self._send_action(recipient, message)
                recipient.action_scope.pop(entry_id, None)
            self._forget_admissions(entry_id)

    def _action_changed(self, entry: ActionEntry) -> None:
        self._queue_persist(entry.entry_id, entry)

    def _action_dismissed(self, entry_id: int) -> None:
        from jailbee.state_service.action_notifications import action_key

        self._queue_persist(entry_id, None)
        self._notifications_dirty |= self.notifications.resolve(action_key(entry_id))
        self._wake.set()

    def _queue_persist(self, entry_id: int, entry: ActionEntry | None) -> None:
        if self._engine is None or self._persistence_closed:
            return
        self._persist_pending[entry_id] = entry
        if self._persist_task is None or self._persist_task.done():
            self._persist_task = asyncio.create_task(self._persist_actions())

    async def _write[**P](
        self, write: Callable[P, object], *args: P.args, **kwargs: P.kwargs
    ) -> None:
        async with self._db_write_lock:
            await asyncio.to_thread(write, *args, **kwargs)

    async def _persist_actions(self) -> None:
        from jailbee.db.actions import delete_many, save

        assert self._engine is not None
        while self._persist_pending:
            # Coalesce rapidly arriving output before rewriting the snapshot.
            await asyncio.sleep(0.1)
            pending, self._persist_pending = self._persist_pending, {}
            deleted = [entry_id for entry_id, entry in pending.items() if entry is None]
            if deleted:
                try:
                    await self._write(delete_many, self._engine, deleted)
                except Exception:
                    log.exception("Could not persist dismissed actions")
            for entry_id, entry in pending.items():
                try:
                    if entry is not None:
                        async with self._db_write_lock:
                            # A queued snapshot must not resurrect a dismissed row.
                            if self._actions.get(entry_id) is entry:
                                await asyncio.to_thread(save, self._engine, entry)
                except Exception:
                    log.exception("Could not persist action %s", entry_id)

    def _send_action(
        self,
        client: _Client,
        message: ActionEntry
        | ActionOutput
        | ActionFinish
        | ActionRejected
        | ActionDismissed
        | DismissBatchReply
        | ResolveNotificationReply
        | ActionSyncStart
        | ActionSyncEnd
        | ActionQuestion
        | ActionQuestionResolved
        | Notifications
        | Drafts
        | DraftRefused,
        *,
        replay: bool = False,
    ) -> bool:
        transport = client.writer.transport
        if client not in self._clients or transport is None or transport.is_closing():
            self._drop(client)
            return False
        line = encode(message)
        limit = MAX_DRAFT_BUFFER_BYTES if isinstance(message, Drafts) else MAX_ACTION_BUFFER_BYTES
        if client.replaying and not replay:
            if client.pending_bytes + len(line) > limit:
                self._drop(client)
                return False
            client.pending.append(line)
            client.pending_bytes += len(line)
            return True
        if transport.get_write_buffer_size() + len(line) > limit:
            log.info("dropping action client that cannot keep up")
            self._drop(client)
            return False
        try:
            client.writer.write(line)
        except (ConnectionError, OSError, RuntimeError):
            self._drop(client)
            return False
        return True

    async def _broadcast(self, message: Snapshot | GatherError) -> None:
        clients = list(self._clients)
        for client in clients:
            scoped = (
                _scope_quota(message, client.excluded_prefixes)
                if isinstance(message, Snapshot)
                else message
            )
            client.writer.write(encode(scoped))
        for client in clients:
            try:
                await asyncio.wait_for(client.writer.drain(), DRAIN_TIMEOUT_SECONDS)
            except (TimeoutError, ConnectionError) as exc:
                log.info("dropping a client that cannot keep up: %s", exc)
                self._drop(client)

    def _drop(self, client: _Client) -> None:
        if client in self._clients:
            self._clients.discard(client)
            if not self._clients:
                self._idle_since = self._clock()
        _abort(client.writer)


def _take_lifetime_lock(path: Path) -> int | None:
    """An fd holding the exclusive lock on ``path``, or None if another server has it."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return None
            time.sleep(0.05)


def run_service(incus: Incus) -> int:
    """Body of `jailbee _state-service`. Exits 0 when another server is running."""
    from jailbee.dashboard.model import global_config_or_defaults
    from jailbee.state_service.gatherer import Cadence, Gatherer

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    ensure_runtime_dir()
    lock_fd = _take_lifetime_lock(lock_path())
    if lock_fd is None:
        log.info("another state service holds the lock; exiting")
        return 0
    sock = socket_path()
    probe: ServiceProbe | None = None
    try:
        # Only the lock holder may remove a socket: whatever is there is stale.
        sock.unlink(missing_ok=True)
        config = global_config_or_defaults()
        dashboard = config.dashboard
        cadence = Cadence.from_config(dashboard.refresh)
        log.info("state service %s starting (%s)", __version__, cadence)
        from jailbee.db import get_engine
        from jailbee.pr_autofetch import PrHeadAutofetcher, read_pr_state
        from jailbee.state_service.service_probe import ServiceProbe, live_fetch
        from jailbee.state_service.session_log import SessionRecorder

        engine = get_engine()
        recorder = SessionRecorder(engine)
        probe = ServiceProbe(live_fetch(incus))
        asyncio.run(
            StateServer(
                Gatherer(
                    incus,
                    cadence,
                    recorder=recorder,
                    pr_heads=PrHeadAutofetcher(metadata=read_pr_state),
                    services=probe,
                    cache_ttl=dashboard.prompt_cache_ttl,
                    context_levels=config.context_levels,
                ),
                engine=engine,
                view_incus=incus,
                archive_expiry=(
                    timedelta(seconds=dashboard.notifications.archive_expiry_seconds)
                    if dashboard.notifications.archive_expiry_seconds is not None
                    else None
                ),
            ).serve(sock)
        )
        return 0
    finally:
        if probe is not None:
            probe.shutdown()
        sock.unlink(missing_ok=True)
        os.close(lock_fd)


def _scope_quota(snapshot: Snapshot, excluded: frozenset[str]) -> Snapshot:
    if not excluded:
        return snapshot
    snapshot = replace(
        snapshot,
        recent_repositories=[p for p in snapshot.recent_repositories if p not in excluded],
        recent_containers={
            p: names for p, names in snapshot.recent_containers.items() if p not in excluded
        },
    )
    live_accounts = {
        m.quota_account
        for g in snapshot.groups
        if g.prefix not in excluded
        for c in g.containers
        for s in c.agent_status
        for m in s.sessions
        if m.quota_account is not None
    }
    quota = []
    for row in snapshot.quota:
        groups = [g for g in snapshot.groups if g.prefix not in excluded and g.prefix in row.repos]
        names = {c.name for g in groups for c in g.containers}
        containers = tuple(c for c in row.containers if c in names)
        if containers or (groups and row.key in live_accounts):
            quota.append(
                replace(
                    row,
                    repos=tuple(g.prefix for g in groups),
                    containers=containers,
                )
            )
    visible_accounts = {row.key for row in quota}
    groups = [
        replace(
            g,
            containers=[
                replace(
                    c,
                    agent_status=tuple(
                        replace(
                            s,
                            sessions=tuple(
                                m
                                if g.prefix not in excluded and m.quota_account in visible_accounts
                                else replace(m, quota_account=None)
                                for m in s.sessions
                            ),
                        )
                        for s in c.agent_status
                    ),
                )
                for c in g.containers
            ],
        )
        for g in snapshot.groups
    ]
    return replace(snapshot, groups=groups, quota=quota)
