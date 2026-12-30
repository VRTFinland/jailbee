"""The web server's on-demand state-service connection.

The server is a `StateClient` consumer like the terminal dashboard, but holds
the connection only while a browser is looking: `StateHub` opens it when the
first WebSocket attaches and closes it ``grace_seconds`` after the last one
detaches, so a page reload does not tear it down and respawn it.

`StateClient` reports from its reader thread; the hub hops those reports onto
the event loop and wakes every attached `Subscriber`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from datetime import datetime

    from jailbee.state_service.drafts import DraftView
    from jailbee.state_service.protocol import (
        ActionEntry,
        ActionQuestion,
        ActionQuestionResolved,
        ActionViewReply,
        ContainerDetailsReply,
        DismissBatchReply,
        DraftUpdate,
        HostHistoryReply,
        RunAction,
        RunActionBatch,
        Snapshot,
        UserNotification,
    )

log = logging.getLogger(__name__)

DEFAULT_GRACE_SECONDS = 10.0
DEFAULT_SNAPSHOT_WAIT_SECONDS = 5.0


STATE_CLOSED = "state service disconnected"


class StaleStateError(ValueError):
    """An action was asked for while the state it would be resolved against is not current."""

    def __init__(self, reason: str) -> None:
        self.retained = f"the dashboard shows the last known state ({reason})"
        super().__init__(f"Not run: {self.retained}")


class SnapshotSource(Protocol):
    """What the hub needs of a `StateClient`."""

    @property
    def dashboard_id(self) -> str | None: ...

    def run_action(self, request: RunAction) -> None: ...

    def run_action_batch(self, request: RunActionBatch) -> None: ...

    def action_connection(self) -> int | None: ...

    def action_entries(self) -> dict[int, ActionEntry]: ...

    def action_questions(self) -> dict[int, ActionQuestion]: ...

    def action_rejection(self, entry_id: int) -> str | None: ...

    def drain_question_resolutions(self) -> list[ActionQuestionResolved]: ...

    def answer_action_question(self, entry_id: int, question_id: int, value: Any) -> None: ...

    def dismiss_action(self, entry_id: int) -> None: ...

    def dismiss_batch(
        self,
        entry_ids: list[int],
        notice_keys: list[str],
        job_targets: list[str] | None = None,
        timeout: float = 5.0,
        *,
        job_identities: dict[str, str] | None = None,
    ) -> DismissBatchReply: ...

    def cancel_action(self, entry_id: int, *, cancelled: bool = False) -> None: ...

    def start(self) -> None: ...

    def latest(self) -> Snapshot | None: ...

    def notification_connection(self) -> int | None: ...

    def notifications(self) -> dict[str, UserNotification]: ...

    def resolve_notification(self, key: str, *, created_at: datetime | None = None) -> bool: ...

    def dismiss_notification(self, key: str) -> bool: ...

    def draft_view(self, origin: str) -> DraftView | None: ...

    def update_draft(self, update: DraftUpdate) -> int: ...

    def visit(self, prefix: str, container: str | None = None) -> None: ...

    def status(self) -> str | None: ...

    def stale_reason(self) -> str | None: ...

    def container_details(self, name: str, timeout: float = 5.0) -> ContainerDetailsReply: ...

    def host_history(
        self,
        metric: str,
        window_seconds: float | None = None,
        timeout: float = 5.0,
        *,
        pool: str | None = None,
    ) -> HostHistoryReply: ...

    def action_view(
        self,
        view: Literal["accounts", "egress", "outbox", "mounts", "quota"],
        name: str | None = None,
        excluded_prefixes: list[str] | None = None,
        timeout: float = 5.0,
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
    ) -> ActionViewReply: ...

    def close(self) -> None: ...


SnapshotSourceFactory = Callable[[Callable[[], None]], SnapshotSource]
"""Builds an unstarted source; the argument is its ``on_update`` callback,
which may be called from any thread."""


def state_client_source(
    on_update: Callable[[], None], *, excluded_prefixes: tuple[str, ...] = ()
) -> SnapshotSource:
    """The real source: a host-global `StateClient` (no repo of its own)."""
    from uuid import uuid4

    from jailbee.state_service.client import StateClient

    return StateClient(
        None,
        on_update=on_update,
        dashboard_id=str(uuid4()),
        transport="web",
        excluded_prefixes=excluded_prefixes,
    )


class Subscriber:
    """One WebSocket's wake-up signal. Coalescing: many updates, one wake."""

    def __init__(self) -> None:
        self._changed = asyncio.Event()
        self.resolutions: list[ActionQuestionResolved] = []

    def notify(self) -> None:
        self._changed.set()

    async def wait(self) -> None:
        await self._changed.wait()
        self._changed.clear()


class StateHub:
    """Shares one snapshot source among the attached WebSockets.

    All methods but the source's callback run on the event loop.
    """

    def __init__(self, factory: SnapshotSourceFactory, *, grace_seconds: float) -> None:
        self._factory = factory
        self._grace = grace_seconds
        self._source: SnapshotSource | None = None
        self._subscribers: set[Subscriber] = set()
        self._closer: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_known: Snapshot | None = None

    @property
    def connected(self) -> bool:
        return self._source is not None

    @property
    def source(self) -> SnapshotSource:
        if self._source is None:
            raise RuntimeError("State service disconnected")
        return self._source

    def latest(self) -> Snapshot | None:
        return self._source.latest() if self._source is not None else None

    def last_known(self) -> Snapshot | None:
        """The latest snapshot, or else the last one seen before the source closed.

        Only for what rarely changes, such as where a repository's
        transcripts live: a deep link reads a session with it instead of
        waiting for a reopened source's first snapshot. Live state comes
        from `latest` alone.
        """
        return self.latest() or self._last_known

    def _remember_latest(self) -> None:
        """Keep the source's latest snapshot for `last_known` (on every update)."""
        latest = self.latest()
        if latest is not None:
            self._last_known = latest

    def status(self) -> str | None:
        return self._source.status() if self._source is not None else None

    def stale_reason(self) -> str | None:
        """Why `latest` may not be current (None: it is). Read it before `latest`:
        the snapshot read after a None is at least as new as the one it vouched for."""
        return self._source.stale_reason() if self._source is not None else STATE_CLOSED

    def require_current(self) -> None:
        """Refuse to act on retained state: what it shows may be gone or changed."""
        reason = self.stale_reason()
        if reason is not None:
            raise StaleStateError(reason)

    async def container_details(self, name: str) -> ContainerDetailsReply:
        if self._source is None:
            from jailbee.state_service import StateServiceUnavailable

            raise StateServiceUnavailable("state service disconnected")
        return await asyncio.to_thread(self._source.container_details, name)

    async def host_history(
        self, metric: str, window_seconds: float | None, pool: str | None = None
    ) -> HostHistoryReply:
        if self._source is None:
            from jailbee.state_service import StateServiceUnavailable

            raise StateServiceUnavailable("state service disconnected")
        if pool is None:
            return await asyncio.to_thread(self._source.host_history, metric, window_seconds)
        return await asyncio.to_thread(self._source.host_history, metric, window_seconds, pool=pool)

    def attach(self) -> Subscriber:
        if self._closer is not None:
            self._closer.cancel()
            self._closer = None
        if self._source is None:
            self._loop = asyncio.get_running_loop()
            source = self._factory(self._on_update)
            source.start()
            self._source = source
        self._fan_out()
        subscriber = Subscriber()
        self._subscribers.add(subscriber)
        subscriber.notify()
        return subscriber

    def detach(self, subscriber: Subscriber) -> None:
        self._subscribers.discard(subscriber)
        if not self._subscribers and self._source is not None and self._closer is None:
            self._closer = asyncio.get_running_loop().create_task(self._close_after_grace())

    async def snapshot(self, timeout: float) -> Snapshot | None:
        """The latest snapshot, opening the source for a moment if none is held.

        For REST routes on a deep link, where no WebSocket holds the source:
        attach, wait at most ``timeout`` seconds for the first snapshot (or a
        status, which means none is coming soon), then detach, so the source
        still closes after the grace period once no browser looks.
        """
        latest = self.latest()
        if latest is not None:
            return latest
        subscriber = self.attach()
        try:
            async with asyncio.timeout(timeout):
                while self.latest() is None and self.status() is None:
                    await subscriber.wait()
        except TimeoutError:
            pass
        finally:
            self.detach(subscriber)
        return self.latest()

    async def aclose(self) -> None:
        """Close the source now (server shutdown)."""
        if self._closer is not None:
            self._closer.cancel()
            self._closer = None
        await self._close_source()

    async def _close_after_grace(self) -> None:
        await asyncio.sleep(self._grace)
        self._closer = None
        if not self._subscribers:
            await self._close_source()

    async def _close_source(self) -> None:
        source, self._source = self._source, None
        if source is not None:
            # `StateClient.close` joins its reader thread: keep it off the loop.
            await asyncio.to_thread(source.close)

    def _on_update(self) -> None:
        loop = self._loop
        if loop is None:
            return
        with contextlib.suppress(RuntimeError):  # the loop is already closed
            loop.call_soon_threadsafe(self._fan_out)

    def wake_subscribers(self) -> None:
        """Wake sockets without consuming state-service updates."""
        for subscriber in self._subscribers:
            subscriber.notify()

    def _fan_out(self) -> None:
        # Drain exactly once, then retain a copy until each socket consumes it.
        self._remember_latest()
        resolutions = self._source.drain_question_resolutions() if self._source else []
        for subscriber in self._subscribers:
            subscriber.resolutions.extend(resolutions)
            subscriber.notify()
