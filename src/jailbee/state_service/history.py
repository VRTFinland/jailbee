"""Bounded, volatile gather history owned exclusively by the state service."""

from __future__ import annotations

import itertools
from collections import deque
from datetime import timedelta

from jailbee.agent_status import AgentSummary
from jailbee.state_service.protocol import ResourceSample, Snapshot

WINDOW_SECONDS = 600
# Cadence.from_refresh floors scheduled gathers at 0.5 seconds. Include both
# window endpoints; the hard bound also limits extra user-triggered refreshes.
MIN_GATHER_SECONDS = 0.5
MAX_SAMPLES = int(WINDOW_SECONDS / MIN_GATHER_SECONDS) + 1
CARD_MAX_SAMPLES = 32
STATE_URGENCY = ("waiting", "error", "busy", "shell", "idle")
# A temporal bucket approximates an interval, not concurrent current sessions:
# retain an incident even if waiting followed it before the bucket ended.
BUCKET_URGENCY = ("error", "waiting", "busy", "shell", "idle")


class ResourceHistory:
    def __init__(self) -> None:
        self._samples: dict[tuple[str, str | None], deque[ResourceSample]] = {}
        self._previous: dict[tuple[str, str | None], dict[str, int | None] | None] = {}

    def record(self, snapshot: Snapshot) -> None:
        present = {(c.name, c.uuid) for g in snapshot.groups for c in g.containers}
        self._samples = {key: samples for key, samples in self._samples.items() if key in present}
        self._previous = {key: value for key, value in self._previous.items() if key in present}
        cutoff = snapshot.gathered_at - timedelta(seconds=WINDOW_SECONDS)
        for group in snapshot.groups:
            for info in group.containers:
                samples = self._samples.setdefault(
                    (info.name, info.uuid), deque(maxlen=MAX_SAMPLES)
                )
                key = (info.name, info.uuid)
                current = session_tokens(info.agent_status)
                previous = self._previous.get(key)
                delta = token_delta(previous, current)
                self._previous[key] = current
                # A clock reset starts a fresh window; never connect time backwards.
                if samples and samples[-1].at >= snapshot.gathered_at:
                    samples.clear()
                    delta = None
                samples.append(
                    ResourceSample(
                        snapshot.gathered_at,
                        info.cpu_percent,
                        info.memory_usage,
                        aggregate_state(info.agent_status),
                        aggregate_fresh_tokens(info.agent_status),
                        delta,
                    )
                )
                while samples and samples[0].at < cutoff:
                    samples.popleft()

    def samples(self, name: str, uuid: str | None) -> list[ResourceSample]:
        return list(self._samples.get((name, uuid), ()))

    def card_samples(self, name: str, uuid: str | None) -> list[ResourceSample]:
        samples = self.samples(name, uuid)
        if len(samples) <= CARD_MAX_SAMPLES:
            return samples
        result = []
        for i in range(CARD_MAX_SAMPLES):
            bucket = samples[
                i * len(samples) // CARD_MAX_SAMPLES : (i + 1) * len(samples) // CARD_MAX_SAMPLES
            ]
            last = bucket[-1]
            start = i * len(samples) // CARD_MAX_SAMPLES
            preceding = samples[max(0, start - 1) : (i + 1) * len(samples) // CARD_MAX_SAMPLES]
            gap = any((b.at - a.at).total_seconds() > 60 for a, b in itertools.pairwise(preceding))
            result.append(
                ResourceSample(
                    last.at,
                    max(s.cpu_percent for s in bucket if s.cpu_percent is not None)
                    if not gap and all(s.cpu_percent is not None for s in bucket)
                    else None,
                    last.memory_bytes
                    if not gap and all(s.memory_bytes is not None for s in bucket)
                    else None,
                    next(
                        (
                            state
                            for state in BUCKET_URGENCY
                            if any(s.agent_state == state for s in bucket)
                        ),
                        None,
                    )
                    if not gap and all(s.agent_state is not None for s in bucket)
                    else None,
                    last.fresh_tokens
                    if not gap and all(s.fresh_tokens is not None for s in bucket)
                    else None,
                    sum(s.fresh_token_delta for s in bucket if s.fresh_token_delta is not None)
                    if not gap and all(s.fresh_token_delta is not None for s in bucket)
                    else None,
                )
            )
        return result


def session_tokens(summaries: tuple[AgentSummary, ...]) -> dict[str, int | None] | None:
    marks = [
        mark for summary in summaries if summary.agent == "claude" for mark in summary.sessions
    ]
    if not marks or any(mark.session_id is None for mark in marks):
        return None
    result = {mark.session_id: mark.fresh_tokens for mark in marks if mark.session_id is not None}
    return result if len(result) == len(marks) else None


def token_delta(
    previous: dict[str, int | None] | None, current: dict[str, int | None] | None
) -> int | None:
    if previous is None or current is None:
        return None
    # Unknown accounting anywhere makes the whole interval unreliable.
    if any(v is None for v in (*previous.values(), *current.values())):
        return None
    common = previous.keys() & current.keys()
    if not common:
        return None
    changes = [current[k] - previous[k] for k in common]  # type: ignore[operator]  # Checked above.
    return sum(changes) if all(change >= 0 for change in changes) else None


def aggregate_fresh_tokens(summaries: tuple[AgentSummary, ...]) -> int | None:
    values = [
        mark.fresh_tokens
        for summary in summaries
        if summary.agent == "claude"
        for mark in summary.sessions
    ]
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def aggregate_state(summaries: tuple[AgentSummary, ...]) -> str | None:
    states = [s.state for summary in summaries for s in summary.sessions]
    states = ["error" if state.startswith("error") else state for state in states]
    return next((state for state in STATE_URGENCY if state in states), None)
