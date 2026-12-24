"""Child context from the host state service; the broker never gathers it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, TypedDict

from jailbee.agent_status import fullest_context
from jailbee.context_levels import judge_context
from jailbee.dashboard.prompt_cache import session_cache

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from jailbee.agent_status import SessionMark
    from jailbee.context_levels import ContextJudgment
    from jailbee.dashboard.prompt_cache import CacheReading
    from jailbee.orchestration.actions import Node
    from jailbee.state_service.protocol import Snapshot


MAX_SAMPLE_AGE = 90.0


# Instance key, container boot time, and explicit agent restart boundary.
type ChildRun = tuple[str, float | None, float | None]


class ContextUsage(TypedDict):
    tokens: int | None
    window: int | None
    level: Literal["ok", "warn", "high"] | None
    urgency: Literal["normal", "warning", "optimize", "pressure"] | None
    # The configured limit behind the urgency, e.g. `90%` or `300k tokens`.
    threshold: str | None


def context_usage(judgment: ContextJudgment | None) -> ContextUsage:
    """The judgment as the children view and follower events publish it."""
    if judgment is None:
        return {"tokens": None, "window": None, "level": None, "urgency": None, "threshold": None}
    return {
        "tokens": judgment.tokens,
        "window": judgment.window,
        "level": judgment.level,
        "urgency": judgment.urgency,
        "threshold": judgment.threshold.label if judgment.threshold is not None else None,
    }


@dataclass(frozen=True)
class Sample:
    """One look at an agent's context, for its checkpoint negotiation."""

    usage: ContextUsage
    # When the last usable measurement was gathered, and of which session.
    at: float | None = None
    session_id: str | None = None
    # None unless the agent is idle, and without a measurement, or without a known last event.
    cache: CacheReading | None = None


@dataclass(frozen=True)
class _Reading:
    boot: float | None
    at: float
    usage: ContextUsage
    finished: bool = False
    mark: SessionMark | None = None


class ChildContexts:
    """Keep the last measured context for a kept child at its done boundary."""

    def __init__(self) -> None:
        self.snapshot: Callable[[], Snapshot | None] = lambda: None
        self._last: dict[str, _Reading] = {}
        self._ambiguous: set[str] = set()
        self._restarted: dict[str, float] = {}
        self._resumed: dict[str, float] = {}
        # Called with every restart that begins a new run.
        self.on_restart: Callable[[str, float], None] = lambda key, at: None

    def identity(self, child: Node) -> ChildRun:
        return child.key, child.started_at, self._restarted.get(child.key)

    def restarted(self, key: str, at: float, *, resumed: bool = False) -> None:
        """Reject pre-restart samples without rearming alerts on agent-only resume."""
        self._last.pop(key, None)
        if resumed:
            self._resumed[key] = at
        else:
            self._restarted[key] = at
            self._resumed.pop(key, None)
            self.on_restart(key, at)

    def prune(self, children: Collection[str]) -> None:
        self._ambiguous.intersection_update(children)
        for cache in (self._last, self._restarted, self._resumed):
            for key in list(cache):
                if key not in children:
                    del cache[key]

    def ambiguous(self, node: Node) -> bool:
        return node.key in self._ambiguous

    def sample(self, node: Node, *, now: float, done: bool) -> Sample:
        """`read`, with the measurement's time, session and prompt cache."""
        usage = self.read(node, now=now, done=done)
        reading = self._last.get(node.key)
        if reading is None or reading.mark is None:
            return Sample(usage)
        cache = None
        # An agent at a dialog cannot answer, so its cache calls for nothing either.
        if usage["tokens"] is not None and reading.mark.state in ("idle", "shell"):
            cache = session_cache(reading.mark, datetime.fromtimestamp(now, UTC))
        return Sample(usage, reading.at, reading.mark.session_id, cache)

    def read(self, child: Node, *, now: float, done: bool) -> ContextUsage:
        unknown = context_usage(None)
        if not child.running:
            self._last.pop(child.key, None)
            return unknown
        snap = self.snapshot()
        if snap is not None:
            at = snap.gathered_at.timestamp()
            since = max(
                child.started_at or 0,
                self._restarted.get(child.key, 0),
                self._resumed.get(child.key, 0),
            )
            if now - at <= MAX_SAMPLE_AGE and at >= since:
                for group in snap.groups:
                    for row in group.containers:
                        if (
                            row.name != child.full
                            or row.uuid != child.key
                            or row.state != "Running"
                        ):
                            continue
                        if sum(summary.count for summary in row.agent_status) > 1:
                            self._ambiguous.add(child.key)
                            self._last.pop(child.key, None)
                            return unknown
                        self._ambiguous.discard(child.key)
                        mark = fullest_context(row.agent_status)
                        if mark is not None:
                            usage = context_usage(
                                judge_context(
                                    mark.context_tokens,
                                    mark.context_window,
                                    mark.model,
                                    snap.context_levels,
                                )
                            )
                            self._last[child.key] = _Reading(
                                child.started_at, at, usage, done, mark
                            )
                            return usage
        previous = self._last.get(child.key)
        if (
            done
            and previous is not None
            and previous.boot == child.started_at
            and (previous.finished or now - previous.at <= MAX_SAMPLE_AGE)
        ):
            self._last[child.key] = replace(previous, finished=True)
            return previous.usage
        return unknown
