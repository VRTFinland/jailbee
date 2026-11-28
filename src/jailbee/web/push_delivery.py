"""One background state-service consumer, independent of open browser tabs."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from jailbee.web.push_transport import PushDeliveryError, PushSend, send_push

if TYPE_CHECKING:
    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.context import WebContext

log = logging.getLogger(__name__)


def notification_payload(notice: UserNotification) -> dict[str, Any]:
    if (
        notice.session
        and notice.agent
        and notice.prefix
        and notice.type in {"waiting", "questions", "agent"}
    ):
        url = "/#/repos/{}/sessions/{}/{}".format(
            *(quote(v, safe="") for v in (notice.prefix, notice.agent, notice.session))
        )
        if notice.type == "questions":
            url += "?answers=1"
    else:
        url = "/#/containers/" + quote(notice.container, safe="")
    return {
        "kind": "notification",
        "tag": notice.key,
        "title": notice.title,
        "body": notice.body or "",
        "url": url,
    }


class PushDelivery:
    def __init__(self, ctx: WebContext, send: PushSend = send_push) -> None:
        self.ctx = ctx
        self.send = send
        self._presence: dict[object, tuple[int, bool]] = {}
        self._enrolled = asyncio.Event()

    def enrolled(self) -> None:
        self._enrolled.set()

    def set_visible(self, connection: object, session_id: int, visible: bool) -> None:
        if session_id > 0:
            self._presence[connection] = (session_id, visible)

    def disconnect(self, connection: object) -> None:
        self._presence.pop(connection, None)

    def visible(self, session_id: int) -> bool:
        return any(owner == session_id and shown for owner, shown in self._presence.values())

    async def run(self) -> None:
        if not await asyncio.to_thread(self.ctx.push_subscriptions.active, self.ctx.deps.clock()):
            await self._enrolled.wait()
        subscriber = self.ctx.hub.attach()
        seen: dict[str, UserNotification] = {}
        generation: int | None = None
        try:
            while True:
                await subscriber.wait()
                source = self.ctx.hub.source
                current_generation = source.notification_connection()
                if current_generation is None:
                    continue
                notices = source.notifications()
                if generation != current_generation:
                    # Replay is authoritative history, including on service reconnect.
                    seen, generation = notices, current_generation
                    continue
                changed = [n for key, n in notices.items() if seen.get(key) != n]
                seen = notices
                for notice in changed:
                    if notice.resolved or not self.ctx.scope.allows(notice.prefix):
                        continue
                    await self.deliver(notice)
        finally:
            self.ctx.hub.detach(subscriber)

    async def deliver(self, notice: UserNotification) -> None:
        """Extension seam for close pushes; all provider work is outside DB scopes."""
        visible_at_arrival = {owner for owner, shown in self._presence.values() if shown}
        subscriptions = await asyncio.to_thread(
            self.ctx.push_subscriptions.active, self.ctx.deps.clock()
        )
        for session_id, subscription in subscriptions:
            if session_id in visible_at_arrival:
                continue
            prefs = await asyncio.to_thread(self.ctx.notification_settings.get, session_id)
            if (
                not prefs.browser_enabled
                or notice.type not in prefs.enabled_types
                or self.visible(session_id)
            ):
                continue
            # A failed device must not prevent delivery to the other devices.
            for attempt in range(2):
                try:
                    await asyncio.to_thread(
                        self.send, subscription, notification_payload(notice), self.ctx.push_keys
                    )
                    break
                except PushDeliveryError as exc:
                    if exc.status not in (None, 429) and (exc.status is None or exc.status < 500):
                        break
                    if attempt == 0:
                        await asyncio.sleep(0.25)
                except Exception:
                    # Do not log endpoint/key/auth details, even inside an exception.
                    log.warning("Could not deliver a web push notification")
                    break
