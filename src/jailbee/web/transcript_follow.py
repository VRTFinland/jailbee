"""Live transcript follow: one file watch per followed transcript, one read position per browser.

A transcript file is watched only while at least one `Follower` follows it;
the watch closes when the last one leaves. Every follower keeps its own byte
offset (the one its browser's REST view was read to), so a browser that
subscribes late, or after a reconnect, catches up from where it stands. Reads
use the source's incremental `read_from`, which never consumes a partly
written line; the initial read always sends an acknowledgement. Later empty
reads send nothing unless the offset advanced, including when entries render
to nothing (hidden agent context).

Everything here runs on the event loop except the watch callback, which hops
onto the loop, and the read + render, which run in a worker thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from jailbee.transcripts.base import ShellActivitySource, SubagentActivitySource

if TYPE_CHECKING:
    from datetime import datetime

    from jailbee.transcripts.base import (
        Entry,
        ShellActivity,
        SubagentActivity,
        TranscriptSource,
    )
    from jailbee.web.file_watch import FileWatch, WatchFactory
    from jailbee.web.protocol import FollowKey, MetaMode, RenderedEntry

log = logging.getLogger(__name__)

Render = Callable[[Sequence["Entry"], "MetaMode"], list["RenderedEntry"]]
Deliver = Callable[
    [
        list["RenderedEntry"],
        int,
        "tuple[SubagentActivity, ...] | None",
        "tuple[ShellActivity, ...] | None",
    ],
    Awaitable[None],
]
"""Sends one append: rendered entries, their offset, and any changed subagent
or shell list."""

_Read = tuple[
    "list[RenderedEntry]",
    int,
    "tuple[SubagentActivity, ...] | None",
    "tuple[ShellActivity, ...] | None",
]


class _Ends(Protocol):
    @property
    def ended_at(self) -> datetime | None: ...


def visible_activity[R: _Ends](rows: tuple[R, ...] | None, *, exited: bool) -> tuple[R, ...] | None:
    """An exited session never claims live work: only finished rows."""
    if rows is None or not exited:
        return rows
    return tuple(row for row in rows if row.ended_at is not None)


class Follower:
    """One browser following one transcript. Created by `TranscriptFollows.follow`."""

    def __init__(
        self,
        key: FollowKey,
        source: TranscriptSource,
        path: Path,
        offset: int,
        deliver: Deliver,
        render: Render,
        meta: MetaMode = "hidden",
    ) -> None:
        self.key = key
        self.meta = meta
        self.path = path
        self.offset = offset
        self._source = source
        self._subagent_source = (
            source
            if key.subagent_id is None and isinstance(source, SubagentActivitySource)
            else None
        )
        self._shell_source = (
            source if key.subagent_id is None and isinstance(source, ShellActivitySource) else None
        )
        self._deliver = deliver
        self._render = render
        self._task: asyncio.Task[None] | None = None
        self._again = False
        self._read_entries = False
        self._initial = True
        self._subagents: tuple[SubagentActivity, ...] | None = None
        self._shells: tuple[ShellActivity, ...] | None = None

    def visible_subagents(self, *, exited: bool) -> tuple[SubagentActivity, ...] | None:
        return visible_activity(self._subagents, exited=exited)

    def visible_shells(self, *, exited: bool) -> tuple[ShellActivity, ...] | None:
        return visible_activity(self._shells, exited=exited)

    def refresh_subagents(self) -> None:
        # The child can appear before the main transcript changes again.
        if self._subagent_source is not None:
            self._wake(read_entries=False)

    def wake(self) -> None:
        """Read what is new; coalesces wake-ups that arrive during a read."""
        self._wake(read_entries=True)

    def _wake(self, *, read_entries: bool) -> None:
        self._read_entries |= read_entries
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = asyncio.get_running_loop().create_task(self._pump())

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    async def _pump(self) -> None:
        """Read until no wake-up is pending. A failure is logged (a task's
        exception is otherwise lost); the next wake-up tries again."""
        try:
            while True:
                self._again = False
                read_entries, self._read_entries = self._read_entries, False
                entries, offset, subagents, shells = await asyncio.to_thread(
                    self._read, read_entries
                )
                changed = subagents != self._subagents
                shells_changed = shells != self._shells
                advanced, self.offset = offset != self.offset, offset
                # A batch the Agent context setting renders to nothing still
                # moves the browser's offset (an empty append), or a reconnect
                # would read it again.
                if entries or advanced or changed or shells_changed or self._initial:
                    await self._deliver(
                        entries,
                        offset,
                        subagents if changed else None,
                        shells if shells_changed else None,
                    )
                    self._subagents = subagents
                    self._shells = shells
                    self._initial = False
                if not self._again:
                    return
        except Exception:
            log.exception("following %s failed", self.path)

    def _read(self, read_entries: bool) -> _Read:
        source = self._subagent_source
        if not read_entries:
            assert source is not None
            # Leave main-transcript changes to the file watch so the list and
            # the entries that explain it arrive together.
            try:
                before = self.path.stat()
                if before.st_size == self.offset:
                    refreshed = source.subagent_activity(self.path)
                    after = self.path.stat()
                    if (before.st_ino, before.st_size, before.st_mtime_ns) == (
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                    ):
                        return [], self.offset, refreshed, self._shells
            except OSError:
                pass
            return [], self.offset, self._subagents, self._shells
        read = self._source.read_from(self.path, self.offset)
        subagents = source.subagent_activity(self.path) if source is not None else None
        shells = (
            self._shell_source.shell_activity(self.path) if self._shell_source is not None else None
        )
        entries = self._render(read.entries, self.meta) if read.entries else []
        return entries, read.offset, subagents, shells


class _Watched:
    def __init__(self, watch: FileWatch) -> None:
        self.watch = watch
        self.followers: set[Follower] = set()


class TranscriptFollows:
    """The web app's followed transcripts, keyed by file."""

    def __init__(self, watch: WatchFactory, render: Render) -> None:
        self._watch = watch
        self._render = render
        self._files: dict[Path, _Watched] = {}

    def watching(self, path: Path) -> bool:
        return path in self._files

    def follow(
        self,
        key: FollowKey,
        source: TranscriptSource,
        path: Path,
        offset: int,
        deliver: Deliver,
        meta: MetaMode = "hidden",
        *,
        render: Render | None = None,
    ) -> Follower:
        """Start following; catches up from ``offset`` at once. ``meta`` is the
        Agent context setting the appends are rendered with."""
        follower = Follower(key, source, path, offset, deliver, render or self._render, meta)
        watched = self._files.get(path)
        if watched is None:
            loop = asyncio.get_running_loop()

            def changed() -> None:
                with contextlib.suppress(RuntimeError):  # the loop is already closed
                    loop.call_soon_threadsafe(self._changed, path)

            watched = _Watched(self._watch(path, changed))
            self._files[path] = watched
        watched.followers.add(follower)
        follower.wake()
        return follower

    def unfollow(self, follower: Follower) -> None:
        follower.cancel()
        watched = self._files.get(follower.path)
        if watched is None:
            return
        watched.followers.discard(follower)
        if not watched.followers:
            del self._files[follower.path]
            watched.watch.close()

    def close(self) -> None:
        """Stop every watch (server shutdown)."""
        files, self._files = self._files, {}
        for watched in files.values():
            for follower in watched.followers:
                follower.cancel()
            watched.watch.close()

    def _changed(self, path: Path) -> None:
        watched = self._files.get(path)
        if watched is None:
            return  # a late event from a watch already closed
        for follower in list(watched.followers):
            follower.wake()
