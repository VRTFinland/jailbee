"""Frontend-independent pending question coordination."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal

from jailbee.dashboard.notifications import NotificationQueue, should_show_question

if TYPE_CHECKING:
    from jailbee.prompt_channel import Prompt


class QuestionRouter:
    """Track which actions this dashboard attends and whether their questions may open."""

    def __init__(self, queue: NotificationQueue) -> None:
        self.queue = queue
        self._attending: set[int] = set()
        self._surface: dict[int, str] = {}

    def dispatched(self, ids: Iterable[int], surface: str | None = None) -> None:
        ids = tuple(ids)
        self._attending.update(ids)
        if surface is not None:
            self._surface.update(dict.fromkeys(ids, surface))

    def finished(self, entry_id: int) -> None:
        self._attending.discard(entry_id)
        self._surface.pop(entry_id, None)

    def answered(self, entry_id: int) -> None:
        """An answer given here makes this dashboard attend the action's follow-ups."""
        if self.queue.get(entry_id) is not None:
            self._attending.add(entry_id)

    def deferred(self, entry_id: int) -> None:
        """Later/Background here puts the action aside: its next question waits
        in the queue until one of its questions is answered here again."""
        self._attending.discard(entry_id)

    def arrived(
        self,
        entry_id: int,
        prompt: Prompt,
        *,
        on_top: bool,
        overlay: Literal["none", "queue", "other"],
        suspended: bool,
        top_surface: str | None = None,
    ) -> bool:
        entry = self.queue.get(entry_id)
        if entry is None:
            self.finished(entry_id)
            return False
        self.queue.set_question(entry_id, prompt)
        return should_show_question(
            attending=entry_id in self._attending,
            on_top=on_top,
            overlay=overlay,
            suspended=suspended,
            origin_surface=self._surface.get(entry_id),
            top_surface=top_surface,
        )


class AnswerRegistry:
    """Track answers and arbitrate the first answer to each question."""

    def __init__(self) -> None:
        self._answers: dict[int, asyncio.Future[Any]] = {}
        self._disconnected: set[int] = set()
        self._shown: set[int] = set()

    def register(self, entry_id: int, answer: asyncio.Future[Any]) -> None:
        self._answers[entry_id] = answer

    def get(self, entry_id: int) -> asyncio.Future[Any] | None:
        return self._answers.get(entry_id)

    @staticmethod
    def resolve_future(answer: asyncio.Future[Any], value: Any) -> bool:
        if answer.done():
            return False
        answer.set_result(value)
        return True

    def resolve(self, entry_id: int, value: Any) -> bool:
        answer = self.get(entry_id)
        return answer is not None and self.resolve_future(answer, value)

    def disconnect(self, entry_id: int) -> None:
        self._disconnected.add(entry_id)
        self.resolve(entry_id, None)

    def disconnected(self, entry_id: int) -> bool:
        return entry_id in self._disconnected

    def finish(self, entry_id: int) -> None:
        self._answers.pop(entry_id, None)
        self._disconnected.discard(entry_id)

    def show(self, entry_id: int) -> bool:
        answer = self.get(entry_id)
        if answer is None or answer.done() or entry_id in self._shown:
            return False
        self._shown.add(entry_id)
        return True

    def shown(self, entry_id: int) -> bool:
        return entry_id in self._shown

    def hide(self, entry_id: int) -> None:
        self._shown.discard(entry_id)
