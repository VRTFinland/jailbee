"""One background state-service consumer, independent of open browser tabs."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import weakref
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from jailbee.notification_types import ONE_SHOT_TYPES
from jailbee.state_service.action_notifications import command_question_id
from jailbee.web.push_transport import PushDeliveryError, PushSend, send_push

if TYPE_CHECKING:
    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.context import WebContext
    from jailbee.web.push_subscriptions import PushTarget

log = logging.getLogger(__name__)


def _add_stale_after(payload: dict[str, Any], notice: UserNotification) -> None:
    if notice.type == "cache_cooling" and notice.stale_after is not None:
        # Epoch milliseconds avoid browser-specific parsing of microsecond timestamps.
        payload["stale_after"] = int(notice.stale_after.timestamp() * 1000)


def notification_payload(notice: UserNotification) -> dict[str, Any]:
    """The push message. Its URL is relative to the service worker's scope (the
    app's own path), so a dashboard behind a sub-path reverse proxy still works."""
    if question := command_question_id(notice.key):
        url = f"./#/?commandQuestion={question[0]}:{question[1]}"
    elif (
        notice.session
        and notice.agent
        and notice.prefix
        and notice.type in {"waiting", "questions", "agent", "cache_cooling"}
    ):
        url = "./#/repos/{}/sessions/{}/{}".format(
            *(quote(v, safe="") for v in (notice.prefix, notice.agent, notice.session))
        )
        if notice.type == "questions":
            url += "?answers=1"
    elif notice.container:
        url = "./#/containers/" + quote(notice.container, safe="")
    else:
        url = "./#/"  # a repo-free action: no container to open
    if notice.type in ONE_SHOT_TYPES:
        # Nothing else resolves a one-shot notice: the app resolves this key
        # once it is open and authenticated.
        url += ("&" if "?" in url else "?") + "notice=" + quote(notice.key, safe="")
    payload = {
        "kind": "notification",
        "tag": notice.key,
        "title": notice.title,
        "body": notice.body or "",
        "url": url,
        "created_at": notice.created_at.isoformat(),
    }
    _add_stale_after(payload, notice)
    return payload


LOCKED_TITLE = "JailBee: new notification"


def opaque_tag(secret: bytes, key: str) -> str:
    """A tag that stands for ``key`` without revealing it (a key carries the
    container, session id and so on): stable for one key, so a later close finds it."""
    return hmac.new(secret, key.encode(), hashlib.sha256).hexdigest()[:32]


def _push_headers(secret: bytes, key: str) -> dict[str, str]:
    # Separate the public topic from the encrypted locked-notification tag.
    digest = hmac.new(secret, b"topic-v1\0" + key.encode(), hashlib.sha256).digest()
    return {"Topic": base64.urlsafe_b64encode(digest).decode("ascii")[:32], "Urgency": "high"}


def locked_payload(notice: UserNotification, secret: bytes) -> dict[str, Any]:
    """A content-free push with an opaque tag and optional cooling expiry."""
    payload = {
        "kind": "notification",
        "tag": opaque_tag(secret, notice.key),
        "title": LOCKED_TITLE,
        "body": "",
        "url": "./#/",
    }
    _add_stale_after(payload, notice)
    return payload


GONE = (404, 410)
"""Push service answers meaning the subscription no longer exists."""


class PushDelivery:
    def __init__(self, ctx: WebContext, send: PushSend = send_push) -> None:
        self.ctx = ctx
        self.send = send
        # connection -> (session id, login token hash or None, visible)
        self._presence: dict[object, tuple[int, str | None, bool]] = {}
        self._enrolled = asyncio.Event()
        self._delivery: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._tag_secret: bytes | None = None

    def _secret(self) -> bytes:
        """Server-held and persistent: derived from the VAPID private key, which
        never leaves the host and survives restarts, so tags stay stable."""
        if self._tag_secret is None:
            self.ctx.push_keys.public_key()  # creates the key on first use
            pem = self.ctx.push_keys.path.read_bytes()
            self._tag_secret = hmac.new(b"jailbee-push-tag", pem, hashlib.sha256).digest()
        return self._tag_secret

    def enrolled(self) -> None:
        self._enrolled.set()

    def set_visible(
        self, connection: object, session_id: int, visible: bool, *, login: str | None = None
    ) -> None:
        """``login`` (the token hash) pins presence to one login, so a reused
        session id never inherits a revoked login's visible tab."""
        if session_id > 0:
            self._presence[connection] = (session_id, login, visible)

    def disconnect(self, connection: object) -> None:
        self._presence.pop(connection, None)

    def _target_visible(self, target: PushTarget) -> bool:
        return any(
            shown and owner == target.session_id and login in (None, target.login)
            for owner, login, shown in self._presence.values()
        )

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
                    # Replay is authoritative history, including on service reconnect:
                    # never re-announce it, but close what resolved or was
                    # archived while away.
                    try:
                        await asyncio.to_thread(
                            self.ctx.push_subscriptions.prune_mutes,
                            {
                                n.key: n.created_at.isoformat()
                                for n in notices.values()
                                if not n.resolved
                            },
                        )
                    except Exception as exc:
                        log.warning(
                            "Could not prune muted web notifications (%s)", type(exc).__name__
                        )
                    changed = [n for n in notices.values() if n.resolved or n.archived]
                else:
                    changed = [n for key, n in notices.items() if seen.get(key) != n]
                # A notice dropped without a resolved update is resolved too.
                changed += [
                    replace(n, resolved=True)
                    for key, n in seen.items()
                    if key not in notices and not n.resolved
                ]
                seen, generation = notices, current_generation
                for notice in changed:
                    if not self.ctx.scope.allows(notice.prefix):
                        continue
                    try:
                        await self.deliver(notice)
                    except Exception as exc:
                        # One failed notice (a locked database, say) must not
                        # end Web Push for the server's lifetime. The type
                        # only: a message could carry endpoint or key details.
                        log.warning(
                            "Could not deliver a web push notification (%s)", type(exc).__name__
                        )
        finally:
            self.ctx.hub.detach(subscriber)

    @contextlib.asynccontextmanager
    async def _serialize(self, key: str) -> AsyncIterator[None]:
        lock = self._delivery.setdefault(key, asyncio.Lock())
        async with lock:
            yield

    async def deliver(self, notice: UserNotification) -> None:
        """Push ``notice`` to each eligible device, or close it where delivery was attempted.

        A close ignores visibility and type filters: the device may have
        received the push. All provider work is outside DB scopes.
        """
        async with self._serialize(notice.key):
            if notice.resolved:
                await self._close(notice)
                await asyncio.to_thread(
                    self.ctx.push_subscriptions.unmute, notice.key, notice.created_at.isoformat()
                )
            elif notice.archived:
                # Archived (#239): still pending, but no longer attention.
                await self._close(notice)
            else:
                await self._announce(notice)

    async def _close(self, notice: UserNotification, *, skip: PushTarget | None = None) -> None:
        store = self.ctx.push_subscriptions
        targets = await asyncio.to_thread(store.active, self.ctx.deps.clock())
        secret = await asyncio.to_thread(self._secret)
        opaque = opaque_tag(secret, notice.key)
        headers = _push_headers(secret, notice.key)
        for target in targets:
            if target != skip and await asyncio.to_thread(store.was_attempted, target, notice.key):
                await self._send(
                    target, {"kind": "close", "tag": notice.key, "also": [opaque]}, headers
                )
        await asyncio.to_thread(store.forget, notice.key)

    @staticmethod
    def _dismiss_proof(secret: bytes, target: PushTarget, tag: str, episode: str) -> str:
        data = json.dumps(
            [
                target.login,
                target.subscription.endpoint,
                target.subscription.keys.auth,
                tag,
                episode,
            ],
            separators=(",", ":"),
        ).encode()
        return hmac.new(secret, b"dismiss-v1\0" + data, hashlib.sha256).hexdigest()

    async def dismiss(self, tag: str, proof: str) -> bool:
        """Authorize a dismissal only for a live enrollment and matching push attempt."""
        if len(proof) != 64 or not proof.isascii():
            return False
        source = self.ctx.hub.source
        if source.notification_connection() is None:
            return False
        secret = await asyncio.to_thread(self._secret)
        notice = next(
            (
                n
                for n in source.notifications().values()
                if not n.resolved
                and self.ctx.scope.allows(n.prefix)
                and (n.key == tag or opaque_tag(secret, n.key) == tag)
            ),
            None,
        )
        if notice is None or notice.type not in ONE_SHOT_TYPES | {
            "questions",
            "waiting",
            "cache_cooling",
        }:
            return False
        async with self._serialize(notice.key):
            store = self.ctx.push_subscriptions
            episode = notice.created_at.isoformat()
            targets = await asyncio.to_thread(store.active, self.ctx.deps.clock())
            for target in targets:
                expected = self._dismiss_proof(secret, target, tag, episode)
                if hmac.compare_digest(expected, proof) and await asyncio.to_thread(
                    store.was_attempted, target, notice.key
                ):
                    if (
                        await asyncio.to_thread(self.ctx.session_lock.state_of_login, target.login)
                        == "locked"
                    ):
                        return True  # The worker already closed this device locally.
                    if notice.type in ONE_SHOT_TYPES:
                        if not await asyncio.to_thread(
                            source.resolve_notification, notice.key, created_at=notice.created_at
                        ):
                            return False
                    else:
                        # System dismissal is not an answer or a dashboard acknowledgement.
                        await asyncio.to_thread(store.mute, notice.key, episode)
                    await self._close(notice, skip=target)
                    return True
            return False

    async def _announce(self, notice: UserNotification) -> None:
        if (
            command_question_id(notice.key)
            and self.ctx.deps.action_policy.commands.mode == "disabled"
        ):
            return
        store = self.ctx.push_subscriptions
        episode = notice.created_at.isoformat()
        if await asyncio.to_thread(store.muted, notice.key, episode):
            return
        targets = await asyncio.to_thread(store.active, self.ctx.deps.clock())
        if not targets:
            return
        secret = await asyncio.to_thread(self._secret)
        headers = _push_headers(secret, notice.key)
        visible_at_arrival = [t for t in targets if self._target_visible(t)]
        for target in targets:
            # A locked screen shows nothing, whatever visibility its tab last
            # reported: a locked device always gets the content-free push.
            state = await asyncio.to_thread(self.ctx.session_lock.state_of_login, target.login)
            locked = state == "locked"
            if not locked and target in visible_at_arrival:
                continue
            prefs = await asyncio.to_thread(self.ctx.notification_settings.get, target.session_id)
            if (
                not prefs.browser_enabled
                or notice.type not in prefs.enabled_types
                or (not locked and self._target_visible(target))
            ):
                continue
            payload = locked_payload(notice, secret) if locked else notification_payload(notice)
            payload["dismiss"] = self._dismiss_proof(secret, target, payload["tag"], episode)
            # A timeout can follow provider acceptance, so record before sending.
            await asyncio.to_thread(store.record_attempt, target, notice.key)
            await self._send(target, payload, headers)

    async def _send(
        self, target: PushTarget, payload: dict[str, Any], headers: dict[str, str]
    ) -> None:
        """One device, at most one retry. A failed device must not prevent
        delivery to the others; a gone one is removed and never retried."""
        store = self.ctx.push_subscriptions
        for attempt in range(2):
            # Re-check before every attempt: logout, expiry or re-enrollment
            # during a retry delay must stop delivery to the old device.
            if attempt and not await asyncio.to_thread(
                store.is_current, target, self.ctx.deps.clock()
            ):
                return
            try:
                await asyncio.to_thread(
                    self.send, target.subscription, payload, self.ctx.push_keys, headers
                )
                return
            except PushDeliveryError as exc:
                if exc.status in GONE:
                    await asyncio.to_thread(
                        store.remove, target.session_id, target.subscription.endpoint
                    )
                    return
                if exc.status is not None and exc.status != 429 and exc.status < 500:
                    return
                if attempt == 0:
                    await asyncio.sleep(0.25)
            except Exception:
                # Do not log endpoint/key/auth details, even inside an exception.
                log.warning("Could not deliver a web push notification")
                return
