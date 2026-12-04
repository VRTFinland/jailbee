"""Bound blocking view reads separately from database and authorization work."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

_T = TypeVar("_T")


class ViewWorkers:
    """Reject overload without queuing; cancellation never frees a running slot."""

    def __init__(self, *, workers: int = 4, per_connection: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="view-read")
        self._limit = workers
        self._per_connection = per_connection
        self._owners: dict[object, int] = {}

    async def run(self, owner: object, read: Callable[[], _T]) -> _T:
        if (
            sum(self._owners.values()) >= self._limit
            or self._owners.get(owner, 0) >= self._per_connection
        ):
            raise ValueError("View service busy; retry after another view finishes")
        loop = asyncio.get_running_loop()
        self._owners[owner] = self._owners.get(owner, 0) + 1

        def release() -> None:
            remaining = self._owners[owner] - 1
            if remaining:
                self._owners[owner] = remaining
            else:
                del self._owners[owner]

        try:
            future = self._executor.submit(read)
        except BaseException:
            release()
            raise

        def completed(_: object) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(release)

        future.add_done_callback(completed)
        return await asyncio.shield(asyncio.wrap_future(future))

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
