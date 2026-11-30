"""One WebSocket's share of the state service's message drafts: relay, authorise.

The state service owns the drafts; this only forwards a browser's writes,
stamped with the connection's own origin id, and tells the browser what
changed for the sessions it follows. A connection never hears its own write
back: it gets a `DraftAck` instead, always before any newer write by another
connection, so the browser can tell an older remote draft from a newer one.
Every write ends in a `DraftAck`, stored or refused: a write is kept here until
the state service's drafts show what became of it, and sent again when the
service connection it went out on ended before they did.

A write goes to the service only for a session this connection follows: one
for a session not (yet) followed waits here, so a tab that sends its offline
copy before it re-subscribes is stored once it has, while no connection can
write to sessions it is not shown.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

from jailbee.state_service.drafts import valid_update
from jailbee.state_service.protocol import DraftKey as StoredKey
from jailbee.state_service.protocol import DraftUpdate as StoredUpdate
from jailbee.web.protocol import DraftAck, DraftKey, DraftState, DraftUpdate
from jailbee.web.ws_follow import SessionRef

if TYPE_CHECKING:
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import _Message
    from jailbee.web.state import Subscriber
    from jailbee.web.ws_follow import ConnectionFollows

log = logging.getLogger(__name__)

Send = Callable[["_Message"], Awaitable[None]]

MAX_WAITING_WRITES = 256
"""Drafts one connection may have writes waiting on; a write to one more is refused."""


def _wire(key: StoredKey) -> DraftKey:
    return DraftKey(
        prefix=key.prefix, agent=key.agent, session_id=key.session_id, message_id=key.message_id
    )


@dataclass
class _Write:
    """A browser write not yet settled; ``sent_on`` numbers the service
    connection it went out on (None: not sent yet)."""

    update: StoredUpdate
    sent_on: int | None = None


class ConnectionDrafts:
    def __init__(
        self,
        ctx: WebContext,
        send: Send,
        follows: ConnectionFollows,
        subscriber: Subscriber,
    ) -> None:
        self._ctx = ctx
        self._send = send
        self._follows = follows
        self._subscriber = subscriber
        self.origin = uuid4().hex
        # The revision each followed draft was last shown (or written) at.
        self._shown: dict[StoredKey, int] = {}
        # The newest write per draft whose outcome the browser has not heard yet.
        self._writes: dict[StoredKey, _Write] = {}
        # The receive and push tasks both flush: one at a time, or a write is stored twice.
        self._flushing = asyncio.Lock()

    def resend(self, session: SessionRef) -> None:
        """Show ``session``'s drafts again on the next push. Called just before
        the session is (re)subscribed: the browser view that subscribes starts
        from nothing, so it needs the current drafts even when this connection
        showed them before and no push ran since it last left the session."""
        self._shown = {
            key: shown for key, shown in self._shown.items() if SessionRef.of(key) != session
        }

    async def unfollowable(self, session: SessionRef) -> None:
        """``session`` could not be followed: refuse the writes waiting for it,
        so the tab stops waiting (its copy stays in browser storage)."""
        if session in self._follows.sessions():
            return
        for key, write in list(self._writes.items()):
            if SessionRef.of(key) == session and write.sent_on is None:
                del self._writes[key]
                await self._send(
                    DraftAck(
                        key=_wire(key),
                        client_revision=write.update.client_revision,
                        refused=True,
                    )
                )

    def wake(self) -> None:
        """Push now: a new subscription gets its session's drafts at once."""
        self._subscriber.notify()

    async def update(self, message: DraftUpdate) -> None:
        key = message.key
        stored = StoredKey(key.prefix, key.agent, key.session_id, key.message_id)
        update = StoredUpdate(
            stored,
            message.content,
            self.origin,
            message.client_revision,
            message.base_revision,
            message.writer,
        )
        if (
            not self._ctx.scope.allows(key.prefix)
            or not valid_update(update)
            or (stored not in self._writes and len(self._writes) >= MAX_WAITING_WRITES)
        ):
            await self._send(
                DraftAck(key=key, client_revision=message.client_revision, refused=True)
            )
            return
        self._writes[stored] = _Write(update)
        await self._flush(None)

    async def _flush(self, connection: int | None) -> None:
        """Send every write not sent yet and, given the ``connection`` whose
        replay the outcomes come from, again every write sent on an earlier one."""
        from jailbee.state_service import StateServiceUnavailable

        async with self._flushing:
            followed = self._follows.sessions()
            for key, write in list(self._writes.items()):
                if self._writes.get(key) is not write:
                    continue  # superseded, or settled meanwhile
                if SessionRef.of(key) not in followed:
                    continue  # waits until its session is followed
                if write.sent_on is not None and (
                    connection is None or write.sent_on >= connection
                ):
                    continue  # on its way on the current connection
                try:
                    write.sent_on = await asyncio.to_thread(
                        self._ctx.hub.source.update_draft, write.update
                    )
                except (StateServiceUnavailable, OSError, RuntimeError):
                    log.debug("draft update deferred: state service unavailable", exc_info=True)
                    return

    async def push(self) -> None:
        """Send settled writes' acknowledgements, then other connections' writes,
        for followed sessions: both from one read of the service's drafts."""
        if not self._ctx.hub.connected:
            return
        view = self._ctx.hub.source.draft_view(self.origin)
        if view is None:
            # The service's replay has not arrived: nothing is known yet.
            if self._writes:
                await self._flush(None)
            return
        for key, write in list(self._writes.items()):
            outcome = view.outcomes.get(key)
            if outcome is None or outcome.client_revision < write.update.client_revision:
                continue
            if self._writes.get(key) is write:
                del self._writes[key]
            if outcome.stale:
                self._shown[key] = -1  # the stored copy follows, even if shown before
            await self._send(
                DraftAck(
                    key=_wire(key),
                    client_revision=outcome.client_revision,
                    refused=outcome.refused,
                    revision=outcome.revision,
                    stale=outcome.stale,
                )
            )
        if self._writes:
            await self._flush(view.connection)
        drafts = view.drafts
        sessions = {
            session for session in self._follows.sessions() if self._ctx.scope.allows(session[0])
        }
        candidates = {StoredKey(*session) for session in sessions}
        candidates |= {key for key in (*drafts, *self._shown) if SessionRef.of(key) in sessions}
        self._shown = {key: shown for key, shown in self._shown.items() if key in candidates}
        for key in candidates:
            entry = drafts.get(key)
            revision = entry.revision if entry is not None else 0
            if self._shown.get(key) == revision:
                continue
            self._shown[key] = revision
            if entry is not None and entry.origin == self.origin:
                continue  # this connection's own write: acknowledged, never echoed
            await self._send(
                DraftState(
                    key=_wire(key),
                    content=entry.content if entry is not None else "",
                    revision=revision,
                )
            )
