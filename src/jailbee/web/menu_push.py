"""Action menus computed once for every connection and pushed only on change (#226).

Building the action menus policy-checks every leaf of every container and
builds four context trees per container: seconds of CPU on a large dashboard.
The browser used to ask for them again on every front-page push, and each
request waited in its socket's receive loop, ahead of every lighter message.

`MenuPublisher` owns that work instead. It keeps one builder per *menu
context* (the container a tab's title bar names, or none), shared by every
connection in that context, and:

- rebuilds off the event loop (a worker thread) when the gathered snapshot is
  a new one, never for a front page whose only change is its card ages;
- runs one build at a time; requests made while one runs mark their context
  dirty again, so they coalesce into a single follow-up build and the last
  change is never lost;
- pushes a context's menus to its connections only when their digest changed;
- serves an explicit `get_action_menus` (initial load, resync after an unlock,
  a context change) from the cached result.

Menu item ids are opaque handles drawn by a context's builder; `item` resolves
one for any connection. A context nobody watches any more is retired, not
forgotten at once: a tab that switched context keeps showing the old menus
until the new ones arrive, so their ids stay valid for `RETIRED_GRACE`
seconds, and a context watched again within it gets its builder (and ids)
back. Every run is still checked against the live policy and scope
(`BrowserActions.run`), so a shared handle grants nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

from starlette.concurrency import run_in_threadpool

if TYPE_CHECKING:
    from jailbee.web.actions import BrowserActions
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import ActionMenus

log = logging.getLogger(__name__)

MenuContext = str | None
"""The container a connection's menus are built around (merge-from/merge-into
rows name it), or None on pages that name none."""

RETIRED_GRACE = 60.0
"""Seconds an unwatched context's item ids stay valid (well past a menu build)."""

RETRY_DELAY = 1.0
"""Seconds before a failed build is tried again, once, for its waiting tabs."""

RETIRED_LIMIT = 16
"""Retired builders kept at most; the oldest goes first."""

MenuSend = Callable[["ActionMenus"], Coroutine[Any, Any, None]]
"""Delivers one connection's menus; a socket already gone is not an error."""


def menu_digest(menus: ActionMenus) -> str:
    """What decides whether menus changed: their wire form, as sent."""
    return hashlib.sha256(menus.model_dump_json(exclude_none=True).encode()).hexdigest()


class MenuPublisher:
    """One app's action menus, per menu context. Event loop only."""

    def __init__(self, ctx: WebContext) -> None:
        self._ctx = ctx
        self._listeners: dict[object, tuple[MenuContext, MenuSend]] = {}
        self._builders: dict[MenuContext, BrowserActions] = {}
        self._retired: dict[MenuContext, tuple[BrowserActions, float]] = {}
        self._menus: dict[MenuContext, ActionMenus] = {}
        self._digests: dict[MenuContext, str] = {}
        self._built_from: dict[MenuContext, object] = {}
        self._waiting: set[object] = set()
        self._dirty: set[MenuContext] = set()
        self._seen: object = None
        self._worker: asyncio.Task[None] | None = None
        self._retried: set[MenuContext] = set()
        self._retries: dict[MenuContext, asyncio.TimerHandle] = {}
        self._sends: set[asyncio.Task[None]] = set()

    def watch(self, listener: object, context: MenuContext, send: MenuSend) -> ActionMenus | None:
        """Push ``context``'s menus to ``listener`` from now on (replacing its
        earlier context).

        Returns the cached menus to answer the request with when they were
        built from the current snapshot. Otherwise None: the listener gets the
        next build of its context, even one whose digest did not change.
        """
        self._listeners[listener] = (context, send)
        self._drop_unwatched()
        self.snapshot_changed()
        if context in self._menus and self._built_from.get(context) is self._ctx.hub.latest():
            self._waiting.discard(listener)
            return self._menus[context]
        self._waiting.add(listener)
        self._request({context})
        return None

    def unwatch(self, listener: object) -> None:
        self._listeners.pop(listener, None)
        self._waiting.discard(listener)
        self._drop_unwatched()

    def snapshot_changed(self) -> None:
        """Called on every state wake: rebuild only for a new snapshot.

        A wake for notifications, drafts or the periodic front-page refresh
        (card ages) leaves the snapshot object as it was, and builds nothing.
        """
        latest = self._ctx.hub.latest()
        if latest is self._seen:
            return
        self._seen = latest
        self._retried.clear()  # a new snapshot's builds get their own retry
        self._request(self._contexts())

    def item(self, item_id: str) -> tuple[tuple[str, str, str], MenuContext] | None:
        """The ``(kind, name, verb)`` a menu item id stands for, and its context.

        Called from run workers too: reads a copy of the builders, never the
        dict the event loop changes.
        """
        now = self._ctx.deps.monotonic()
        retired = [
            (context, builder)
            for context, (builder, until) in list(self._retired.items())
            if until > now
        ]
        for context, builder in [*list(self._builders.items()), *retired]:
            key = builder.items.get(item_id)
            if key is not None:
                return key, context
        return None

    async def aclose(self) -> None:
        for handle in self._retries.values():
            handle.cancel()
        self._retries.clear()
        for task in (self._worker, *self._sends):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    async def _deliver(
        self, listener: object, context: MenuContext, send: MenuSend, menus: ActionMenus
    ) -> None:
        """Send unless the listener moved to another context meanwhile: its
        cached reply for the new one must not be overtaken by the old menus."""
        current = self._listeners.get(listener)
        if current is not None and current[0] == context:
            await send(menus)

    def _contexts(self) -> set[MenuContext]:
        return {context for context, _ in self._listeners.values()}

    def _drop_unwatched(self) -> None:
        live = self._contexts()
        now = self._ctx.deps.monotonic()
        for context in [c for c in self._builders if c not in live]:
            self._retired.pop(context, None)
            self._retired[context] = (self._builders.pop(context), now + RETIRED_GRACE)
            self._menus.pop(context, None)
            self._digests.pop(context, None)
            self._built_from.pop(context, None)
        for context, (_, until) in list(self._retired.items()):
            if until <= now or len(self._retired) > RETIRED_LIMIT:
                del self._retired[context]
        self._dirty &= live
        self._retried &= live

    def _retry(self, context: MenuContext) -> None:
        self._retries.pop(context, None)
        if context in self._contexts():
            self._request({context})

    def _request(self, contexts: set[MenuContext]) -> None:
        self._dirty |= contexts
        if self._dirty and self._worker is None:
            self._worker = asyncio.get_running_loop().create_task(self._build_dirty())

    async def _build_dirty(self) -> None:
        try:
            while self._dirty:
                context = self._dirty.pop()
                builder = self._builders.get(context)
                if (
                    builder is None
                    and context in self._retired
                    and self._retired[context][1] > self._ctx.deps.monotonic()
                ):
                    # Watched again within the grace: the same ids come back.
                    builder = self._retired.pop(context)[0]
                    self._builders[context] = builder
                if builder is None:
                    from jailbee.web.actions import BrowserActions

                    builder = BrowserActions(self._ctx, "")
                    builder.context_container = context
                    self._builders[context] = builder
                # Read before the build: a snapshot arriving meanwhile marks
                # the context dirty again, so this one is never mistaken for it.
                source = self._ctx.hub.latest()
                try:
                    menus = await run_in_threadpool(builder.menus)
                except Exception:
                    log.exception("action menu build failed")
                    # One retry, so a tab waiting for its first menus is not left
                    # without until the next snapshot (which may be minutes away).
                    if context not in self._retried:
                        self._retried.add(context)
                        self._retries[context] = asyncio.get_running_loop().call_later(
                            RETRY_DELAY, self._retry, context
                        )
                    continue
                self._retried.discard(context)
                if self._builders.get(context) is not builder:
                    continue  # nobody watches this context any more
                self._built_from[context] = source
                digest = menu_digest(menus)
                changed = digest != self._digests.get(context)
                self._digests[context] = digest
                self._menus[context] = menus
                for listener, (watched, send) in list(self._listeners.items()):
                    if watched != context or not (changed or listener in self._waiting):
                        continue
                    self._waiting.discard(listener)
                    task = asyncio.get_running_loop().create_task(
                        self._deliver(listener, context, send, menus)
                    )
                    self._sends.add(task)
                    task.add_done_callback(self._sends.discard)
        finally:
            self._worker = None
