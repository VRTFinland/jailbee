"""Host-wide severity rules for an agent session's measured context."""

from __future__ import annotations

import re
from collections.abc import Sequence
from fnmatch import fnmatchcase
from functools import cached_property
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

type ContextLevel = Literal["ok", "warn", "high"]
Threshold = str | StrictInt | list[str | StrictInt]
type _Unit = Literal["tokens", "percent"]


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

    def level(self, tokens: int, window: int | None) -> ContextLevel:
        def reached(limits: dict[_Unit, int]) -> bool:
            return ("tokens" in limits and tokens >= limits["tokens"]) or (
                window is not None
                and window > 0
                and "percent" in limits
                and tokens * 100 >= window * limits["percent"]
            )

        warn, high = self._limits
        if reached(high):
            return "high"
        if reached(warn):
            return "warn"
        return "ok"


_DEFAULT = ContextLevelRule(model="*", warn=["150k", "70%"], high=["300k", "90%"])


def context_level(
    tokens: int | None,
    window: int | None,
    model: str | None = None,
    rules: Sequence[ContextLevelRule] = (),
) -> ContextLevel | None:
    if tokens is None:
        return None
    for rule in rules:
        if rule.model == "*" or (model and fnmatchcase(model, rule.model)):
            return rule.level(tokens, window)
    return _DEFAULT.level(tokens, window)
