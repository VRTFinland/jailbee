"""Child context from the host state service; the broker never gathers it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict

from jailbee.agent_status import context_level, fullest_context

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from jailbee.orchestration.actions import Node
    from jailbee.state_service.protocol import Snapshot


MAX_SAMPLE_AGE = 90.0


class ContextUsage(TypedDict):
    tokens: int | None
    window: int | None
    level: Literal["ok", "warn", "high"] | None


@dataclass(frozen=True)
class _Reading:
    boot: float | None
    usage: ContextUsage


class ChildContexts:
    """Keep the last measured context for a kept child at its done boundary."""

    def __init__(self) -> None:
        self.snapshot: Callable[[], Snapshot | None] = lambda: None
        self._last: dict[str, _Reading] = {}
        self._restarted: dict[str, float] = {}

    def restarted(self, child: Node, at: float) -> None:
        """An agent-only restart changes the session without changing the boot time."""
        self._last.pop(child.key, None)
        self._restarted[child.key] = at

    def prune(self, children: Collection[str]) -> None:
        for cache in (self._last, self._restarted):
            for key in list(cache):
                if key not in children:
                    del cache[key]

    def read(self, child: Node, *, now: float, done: bool) -> ContextUsage:
        unknown: ContextUsage = {"tokens": None, "window": None, "level": None}
        if not child.running:
            self._last.pop(child.key, None)
            return unknown
        snap = self.snapshot()
        if snap is not None:
            at = snap.gathered_at.timestamp()
            since = max(child.started_at or 0, self._restarted.get(child.key, 0))
            if now - at <= MAX_SAMPLE_AGE and at >= since:
                for group in snap.groups:
                    for row in group.containers:
                        if (
                            row.name != child.full
                            or row.uuid != child.key
                            or row.state != "Running"
                        ):
                            continue
                        mark = fullest_context(row.agent_status)
                        if mark is not None:
                            tokens, window = mark.context_tokens, mark.context_window
                            usage: ContextUsage = {
                                "tokens": tokens,
                                "window": window,
                                "level": context_level(tokens, window),
                            }
                            self._last[child.key] = _Reading(child.started_at, usage)
                            return usage
        previous = self._last.get(child.key)
        return (
            previous.usage if done and previous and previous.boot == child.started_at else unknown
        )
