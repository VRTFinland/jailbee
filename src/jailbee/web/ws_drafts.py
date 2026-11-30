"""One WebSocket's share of the state service's message drafts: relay, authorise.

The state service owns the drafts; this only forwards a browser's writes,
stamped with the connection's own origin id, and tells the browser what
changed for the sessions it follows. A connection never hears its own write
back: it gets a `DraftAck` instead, always before any newer write by another
connection, so the browser can tell an older remote draft from a newer one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING
from uuid import uuid4

from jailbee.state_service.drafts import MAX_DRAFT_CHARS
from jailbee.state_service.protocol import DraftKey as StoredKey
from jailbee.state_service.protocol import DraftUpdate as StoredUpdate
from jailbee.web.protocol import DraftAck, DraftKey, DraftState, DraftUpdate

if TYPE_CHECKING:
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import _Message
    from jailbee.web.state import Subscriber
    from jailbee.web.ws_follow import ConnectionFollows

log = logging.getLogger(__name__)

Send = Callable[["_Message"], Awaitable[None]]


def _wire(key: StoredKey) -> DraftKey:
    return DraftKey(
        prefix=key.prefix, agent=key.agent, session_id=key.session_id, message_id=key.message_id
    )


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
        self._acked: dict[StoredKey, int] = {}
        # Writes the state service could not take yet; retried on each wake.
        self._unsent: dict[StoredKey, StoredUpdate] = {}
        # The receive and push tasks both flush: one at a time, or a write is stored twice.
        self._flushing = asyncio.Lock()

    def resend(self, session: tuple[str, str, str]) -> None:
        """Show ``session``'s drafts again on the next push. Called just before
        the session is (re)subscribed: the browser view that subscribes starts
        from nothing, so it needs the current drafts even when this connection
        showed them before and no push ran since it last left the session."""
        self._shown = {
            key: shown
            for key, shown in self._shown.items()
            if (key.prefix, key.agent, key.session_id) != session
        }

    def wake(self) -> None:
        """Push now: a new subscription gets its session's drafts at once."""
        self._subscriber.notify()

    async def update(self, message: DraftUpdate) -> None:
        key = message.key
        if not self._ctx.scope.allows(key.prefix) or len(message.content) > MAX_DRAFT_CHARS:
            return
        stored = StoredKey(key.prefix, key.agent, key.session_id, key.message_id)
        self._acked.setdefault(stored, -1)
        self._unsent[stored] = StoredUpdate(
            stored, message.content, self.origin, message.client_revision
        )
        await self._flush()

    async def _flush(self) -> None:
        from jailbee.state_service import StateServiceUnavailable

        async with self._flushing:
            for key, update in list(self._unsent.items()):
                if self._unsent.get(key) is not update:
                    continue  # superseded, or stored by the flush this one waited for
                try:
                    await asyncio.to_thread(self._ctx.hub.source.update_draft, update)
                except (StateServiceUnavailable, OSError, RuntimeError):
                    log.debug("draft update deferred: state service unavailable", exc_info=True)
                    return
                if self._unsent.get(key) is update:
                    del self._unsent[key]

    async def push(self) -> None:
        """Send acknowledgements, then other connections' writes, for followed sessions."""
        if not self._ctx.hub.connected:
            return
        if self._unsent:
            await self._flush()
        source = self._ctx.hub.source
        drafts = source.drafts()
        if drafts is None:
            return  # the service's replay has not arrived: nothing is known yet
        for key, acked in list(self._acked.items()):
            revision = source.draft_ack(key, self.origin)
            if revision is not None and revision != acked:
                self._acked[key] = revision
                await self._send(DraftAck(key=_wire(key), client_revision=revision))
        sessions = {
            session for session in self._follows.sessions() if self._ctx.scope.allows(session[0])
        }
        candidates = {StoredKey(*session) for session in sessions}
        candidates |= {
            key
            for key in (*drafts, *self._shown)
            if (key.prefix, key.agent, key.session_id) in sessions
        }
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
