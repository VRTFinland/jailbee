"""One message from the web to a live agent, from its place in the queue to its audit row.

Messages to one session go one at a time, and an upload can take minutes, so a
waiting message holds no thread. Until its turn comes a message can be given up,
and is as soon as its client has left, because its upload holds one of few slots;
once delivery has started it runs to its end whatever happens to the request,
because the next message must not overtake it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from anyio import CapacityLimiter, to_thread

from jailbee.agent_input import Outcome
from jailbee.web import auth_admin, chat, uploads
from jailbee.web.container_sessions import find_container
from jailbee.web.downloads import ClientGoneError, StoppingError
from jailbee.web.model_changes import DENIED

if TYPE_CHECKING:
    from jailbee.incus import Incus
    from jailbee.web.context import WebContext
    from jailbee.web.model_changes import OrdinarySends

STOPPING = Outcome("server_stopping", "The server is stopping. The message was not sent.")
CLIENT_GONE = Outcome("client_gone", "The client left before delivery started. Nothing was sent.")
UPLOAD_ERROR = Outcome("upload_error", "Attachment write failed")

CLIENT_POLL_SECONDS = 1.0
"""How often a waiting message checks that its client is still there."""


@dataclass
class Message:
    """What to send, and on whose authority. Owns the upload from here on."""

    prefix: str
    agent: str
    session_id: str
    text: str
    token: str
    device_name: str
    upload: uploads.Upload | None = None


async def deliver(
    ctx: WebContext, message: Message, disconnected: Callable[[], Awaitable[bool]]
) -> Outcome:
    """Send ``message`` in its turn, unless ``disconnected`` by then, and audit the result."""
    delivery = _Delivery(ctx, message, disconnected)
    task = ctx.transfers.start_send(delivery.run())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        delivery.abandoned = True
        raise
    return delivery.outcome


async def record(
    ctx: WebContext,
    message: Message,
    outcome: Outcome,
    *,
    attachments: list[dict[str, object]] | None = None,
    owner: str | None = None,
    owner_uuid: str | None = None,
) -> None:
    await to_thread.run_sync(
        lambda: auth_admin.record_event(
            ctx.deps.engine,
            "agent_message",
            clock=ctx.deps.clock,
            method=outcome.code,
            device_name=message.device_name,
            source=json.dumps(
                {
                    "prefix": message.prefix,
                    "agent": message.agent,
                    "session_id": message.session_id,
                    "text": message.text,
                    "attachments": attachments or [],
                    "owner": owner,
                    "owner_uuid": owner_uuid,
                }
            ),
        )
    )


class _Delivery:
    def __init__(
        self, ctx: WebContext, message: Message, disconnected: Callable[[], Awaitable[bool]]
    ) -> None:
        self.outcome = Outcome("delivery_error", "Agent chat unavailable")
        self.abandoned = False
        self._ctx = ctx
        self._message = message
        self._disconnected = disconnected
        self._files = message.upload.files if message.upload is not None else []
        self._attachments: list[dict[str, object]] = []
        self._owner: str | None = None
        self._owner_uuid: str | None = None

    async def run(self) -> None:
        try:
            self.outcome = await self._in_turn()
        finally:
            if self._message.upload is not None:
                self._message.upload.close()
            await record(
                self._ctx,
                self._message,
                self.outcome,
                attachments=self._attachments,
                owner=self._owner,
                owner_uuid=self._owner_uuid,
            )

    async def _in_turn(self) -> Outcome:
        message = self._message
        key = (message.prefix, message.agent, message.session_id)
        sends = await to_thread.run_sync(chat.reserve, self._ctx, key)
        if isinstance(sends, Outcome):
            return sends
        try:
            async with self._turn(sends):
                if await self._client_gone():
                    return CLIENT_GONE
                # An upload has its slot already, so it needs none of the shared threads.
                own = CapacityLimiter(1) if self._files else None
                return await to_thread.run_sync(self._deliver, limiter=own)
        except StoppingError:
            return STOPPING
        except ClientGoneError:
            return CLIENT_GONE
        finally:
            await to_thread.run_sync(chat.release, self._ctx, key, sends)

    @contextlib.asynccontextmanager
    async def _turn(self, sends: OrdinarySends) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as held:
            async with self._ctx.transfers.until_stopping(), self._until_client_gone():
                await held.enter_async_context(sends.lock)
                if self._files:
                    await held.enter_async_context(self._ctx.transfers.upload_threads)
            yield

    async def _client_gone(self) -> bool:
        return self.abandoned or await self._disconnected()

    @contextlib.asynccontextmanager
    async def _until_client_gone(self) -> AsyncIterator[None]:
        """Raise `ClientGoneError` in the block soon after the client has left.

        Nothing watches once the block has ended, so a delivery that has begun
        keeps its files.
        """
        scope = asyncio.timeout(None)
        waiting = True

        async def watch() -> None:
            while waiting:
                # The block may have ended during the check.
                if await self._client_gone() and waiting:
                    scope.reschedule(asyncio.get_running_loop().time())
                    return
                await asyncio.sleep(CLIENT_POLL_SECONDS)

        try:
            async with scope:
                watcher = asyncio.create_task(watch())
                try:
                    yield
                finally:
                    waiting = False
                    watcher.cancel()
        except TimeoutError as exc:
            if scope.expired():
                raise ClientGoneError from exc
            raise

    def _deliver(self) -> Outcome:
        """In a thread. The login may have been revoked or locked while this waited."""
        ctx, message = self._ctx, self._message
        if not chat.authorized(ctx, message.prefix, message.token):
            return DENIED
        target = chat.target(ctx, message.prefix, message.agent, message.session_id)
        if isinstance(target, Outcome):
            return target
        _, incus, owner = target
        text = message.text
        if self._files:
            if (refusal := self._write(incus, owner)) is not None:
                return refusal
            lines = "\n".join(f"[attachment: {item['path']}]" for item in self._attachments)
            text = f"{text}\n\n{lines}" if text.strip() else lines
        pasting = False

        def before_paste() -> Outcome | None:
            nonlocal pasting
            if ctx.transfers.writes.stopped:
                return STOPPING
            if not chat.authorized(ctx, message.prefix, message.token):
                return DENIED
            pasting = True
            return None

        outcome = chat.send_to_target(target, message.session_id, text, before_paste)
        if not pasting:  # Otherwise the agent may have the paths, whatever the outcome.
            uploads.remove(incus, owner, [str(item["path"]) for item in self._attachments])
        return outcome

    def _write(self, incus: Incus, owner: str) -> Outcome | None:
        ctx, message = self._ctx, self._message
        found = find_container(ctx.hub.latest(), owner, ctx.scope)
        if found is not None and found[0].prefix == message.prefix:
            self._owner, self._owner_uuid = owner, found[1].uuid
        stop = ctx.transfers.writes
        try:
            self._attachments = uploads.write(
                incus, owner, message.session_id, self._files, stop=stop
            )
        except uploads.UploadWriteError as exc:
            self._attachments = exc.attachments
            return STOPPING if stop.stopped else UPLOAD_ERROR
        return None
