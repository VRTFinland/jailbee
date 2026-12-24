"""Host-wide severity rules for an agent session's measured context."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import cached_property
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

type ContextLevel = Literal["ok", "warn", "high"]
type ContextUrgency = Literal["normal", "warning", "optimize", "pressure"]
"""What a measured context calls for: `optimize` is a cost and speed threshold,
`pressure` a window that is nearly full. Both are the `high` level."""
Threshold = str | StrictInt | list[str | StrictInt]
type _Unit = Literal["tokens", "percent"]


@dataclass(frozen=True)
class ContextThreshold:
    """One configured limit that a measured context reached."""

    unit: _Unit
    limit: int

    @property
    def label(self) -> str:
        """`90%` or `300k tokens`, as the user would configure it."""
        if self.unit == "percent":
            return f"{self.limit}%"
        for suffix, size in (("M", 1_000_000), ("k", 1_000)):
            if self.limit % size == 0:
                return f"{self.limit // size}{suffix} tokens"
        return f"{self.limit:,} tokens"


@dataclass(frozen=True)
class ContextJudgment:
    """The one decision the broker and every dashboard make about a measured context."""

    tokens: int
    window: int | None
    """The window's capacity; None when it is unknown."""
    level: ContextLevel
    urgency: ContextUrgency
    threshold: ContextThreshold | None
    """The limit that decided the urgency; None when no limit was reached."""

    @property
    def percent(self) -> int | None:
        """The used share of the window, rounded down so it never claims a limit early."""
        return _percent(self.tokens, self.window) if self.window is not None else None

    @property
    def usage(self) -> str:
        return usage_text(self.tokens, self.window)


def _percent(tokens: int, window: int) -> int:
    return tokens * 100 // window


def usage_text(tokens: int | None, window: int | None) -> str:
    """The measured usage in words, e.g. `300,000 of 1,000,000 tokens (30%)`."""
    if tokens is None:
        return "token usage unknown"
    if window is None:
        return f"{tokens:,} tokens (window size unknown)"
    return f"{tokens:,} of {window:,} tokens ({_percent(tokens, window)}%)"


def grown_by_step(baseline: int, tokens: int, window: int | None) -> bool:
    """Whether a context grew enough since `baseline` to ask its agent again.

    A step is the smaller of 50,000 tokens and 5% of a known window.
    """
    grown = tokens - baseline
    return grown >= 50_000 or (window is not None and window > 0 and grown * 100 >= window * 5)


def _parse(threshold: Threshold) -> dict[_Unit, int]:
    values = threshold if isinstance(threshold, list) else [threshold]
    if not values:
        raise ValueError("a context threshold cannot be empty")
    limits: dict[_Unit, int] = {}
    for value in values:
        match = re.fullmatch(r"([0-9]+)([kKmM%]?)", str(value))
        if match is None:
            raise ValueError("use a token count (e.g. 300k) or a percentage (e.g. 90%)")
        digits, suffix = match.groups()
        unit: _Unit = "percent" if suffix == "%" else "tokens"
        count = int(digits) * {"k": 1_000, "m": 1_000_000}.get(suffix.lower(), 1)
        if count <= 0 or (unit == "percent" and count > 100):
            raise ValueError("token counts must be positive and percentages between 1% and 100%")
        if unit in limits:
            raise ValueError("a context threshold may include only one value per unit")
        limits[unit] = count
    return limits


class ContextLevelRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(min_length=1, description="Case-sensitive glob for the session model id.")
    warn: Threshold = Field(description="Token count, percentage, or one of each.")
    high: Threshold = Field(description="Token count, percentage, or one of each.")

    @cached_property
    def _limits(self) -> tuple[dict[_Unit, int], dict[_Unit, int]]:
        return _parse(self.warn), _parse(self.high)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        warn, high = self._limits
        # Any high threshold can be the first to fire, depending on the window size.
        if any(unit not in warn or warn[unit] > limit for unit, limit in high.items()):
            raise ValueError(
                "each high threshold needs a warn threshold in the same unit at or below it"
            )
        return self

    def judge(self, tokens: int, window: int | None) -> ContextJudgment:
        capacity = window if window is not None and window > 0 else None

        def percent(limits: dict[_Unit, int]) -> ContextThreshold | None:
            limit = limits.get("percent")
            if limit is None or capacity is None or tokens * 100 < capacity * limit:
                return None
            return ContextThreshold("percent", limit)

        def absolute(limits: dict[_Unit, int]) -> ContextThreshold | None:
            limit = limits.get("tokens")
            return None if limit is None or tokens < limit else ContextThreshold("tokens", limit)

        warn, high = self._limits
        # Precedence, most urgent first: a nearly full window outranks a token count.
        if (fired := percent(high)) is not None:
            return ContextJudgment(tokens, capacity, "high", "pressure", fired)
        if (fired := absolute(high)) is not None:
            return ContextJudgment(tokens, capacity, "high", "optimize", fired)
        if (fired := percent(warn) or absolute(warn)) is not None:
            return ContextJudgment(tokens, capacity, "warn", "warning", fired)
        return ContextJudgment(tokens, capacity, "ok", "normal", None)


_DEFAULT = ContextLevelRule(model="*", warn=["150k", "70%"], high=["300k", "90%"])


def judge_context(
    tokens: int | None,
    window: int | None,
    model: str | None = None,
    rules: Sequence[ContextLevelRule] = (),
) -> ContextJudgment | None:
    """Judge one measured context by the first matching rule; None without a measurement."""
    if tokens is None:
        return None
    for rule in rules:
        if rule.model == "*" or (model and fnmatchcase(model, rule.model)):
            return rule.judge(tokens, window)
    return _DEFAULT.judge(tokens, window)


def context_level(
    tokens: int | None,
    window: int | None,
    model: str | None = None,
    rules: Sequence[ContextLevelRule] = (),
) -> ContextLevel | None:
    """Only the level of `judge_context`, for clients that do not show the reason."""
    judgment = judge_context(tokens, window, model, rules)
    return judgment.level if judgment is not None else None
