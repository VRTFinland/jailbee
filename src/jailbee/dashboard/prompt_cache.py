"""Prompt-cache state of an agent session: warm, cooling or cold.

The provider keeps a session's prompt cache for a TTL after the last model
call. The transcript's last real event stands in for that call, so the state
is an estimate. The TTL is the one the transcript's latest cache-writing turn
recorded (`SessionMark.cache_write_ttl_seconds`), else comes from the session's
model id: the host's
`dashboard.prompt_cache_ttl` rows first, then `DEFAULT_TTL_RULES`, then
`FALLBACK_TTL_MINUTES`. The state service resolves each live session's TTL
once per gather (`annotate_cache_ttl`); every frontend and the notification
producer then read the state through `cache_reading`, the one place that
knows the thresholds.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from jailbee.agent_status import SessionMark
    from jailbee.dashboard.model import RepoGroup

type CacheState = Literal["warm", "cooling", "cold"]

DEFAULT_TTL_RULES: tuple[tuple[str, float], ...] = (("claude-*", 5), ("gpt-*", 30), ("o[0-9]*", 30))
"""Built-in `(glob, minutes)` rows, tried after the configured ones."""
FALLBACK_TTL_MINUTES = 5.0
"""The TTL of a model no row matches, and of a session whose model is unknown."""
COOLING_FRACTION = 0.8
"""Share of the TTL after which the cache is cooling; at the full TTL it is cold."""


class TtlRule(Protocol):
    """A configured row (`global_config.PromptCacheTtl`)."""

    @property
    def match(self) -> str: ...

    @property
    def minutes(self) -> float: ...


@dataclass(frozen=True)
class CacheReading:
    state: CacheState
    age_seconds: float
    """Seconds since the session's last real transcript event."""
    last_event_at: datetime
    """That event: it names one cache episode."""
    expires_at: datetime


def ttl_seconds(model: str | None, rules: Sequence[TtlRule] = ()) -> float:
    """The prompt-cache TTL of `model`: the first matching row wins."""
    if model:
        rows = [(rule.match, rule.minutes) for rule in rules] + list(DEFAULT_TTL_RULES)
        for pattern, minutes in rows:
            if fnmatchcase(model, pattern):
                return minutes * 60
    return FALLBACK_TTL_MINUTES * 60


def cache_reading(
    last_event_at: datetime | None, ttl: float | None, now: datetime
) -> CacheReading | None:
    """The cache state `ttl` seconds after an event at `last_event_at`; None without one.

    A `ttl` of None (a mark no gather annotated) is the fallback TTL.
    """
    if last_event_at is None:
        return None
    age = max(0.0, (now - last_event_at).total_seconds())
    limit = FALLBACK_TTL_MINUTES * 60 if ttl is None else ttl
    state: CacheState = (
        "cold" if age >= limit else "cooling" if age >= limit * COOLING_FRACTION else "warm"
    )
    return CacheReading(state, age, last_event_at, last_event_at + timedelta(seconds=limit))


def session_cache(mark: SessionMark, now: datetime) -> CacheReading | None:
    """`cache_reading` for one live session as the state service carries it.

    A busy session has none: the marker asks for an answer soon, and a session
    at work needs no answer. Every frontend reads the state through here.
    """
    if mark.state == "busy":
        return None
    return cache_reading(mark.last_event_at, mark.cache_ttl_seconds, now)


def annotate_cache_ttl(
    groups: Iterable[RepoGroup], rules: Sequence[TtlRule], aliases: Mapping[str, str] | None = None
) -> None:
    """Set every live session's `cache_ttl_seconds`.

    The TTL its transcript recorded wins; without one, its model and `rules`.
    """
    for group in groups:
        for info in group.containers:
            info.agent_status = tuple(
                replace(
                    summary,
                    sessions=tuple(
                        replace(
                            mark,
                            cache_ttl_seconds=mark.cache_write_ttl_seconds
                            or ttl_seconds(
                                aliases[mark.model].rsplit("/", 1)[-1]
                                if aliases and mark.model is not None and mark.model in aliases
                                else mark.model,
                                rules,
                            ),
                        )
                        for mark in summary.sessions
                    ),
                )
                for summary in info.agent_status
            )
