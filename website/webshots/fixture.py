"""Strict parsing of the web-specific part of a shared shots fixture."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from website.shots.fixture import FixtureError


@dataclass(frozen=True)
class WebFixture:
    viewport: tuple[int, int]
    scale: float
    theme: str
    steps: list[tuple[str, Any]]


def _mapping(value: Any, path: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FixtureError(f"{path} must be a mapping")
    for key in value:
        if key not in allowed:
            raise FixtureError(f"unknown key {path}.{key}")
    return value


def parse_web(value: Any) -> WebFixture:
    raw = _mapping(value, "web", {"viewport", "scale", "theme", "steps"})
    viewport = _mapping(
        raw.get("viewport", {"width": 1920, "height": 1080}), "web.viewport", {"width", "height"}
    )
    dimensions = []
    for key in ("width", "height"):
        size = viewport.get(key)
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise FixtureError(f"web.viewport.{key} must be a positive integer")
        dimensions.append(size)
    scale = raw.get("scale", 2)
    if (
        isinstance(scale, bool)
        or not isinstance(scale, (int, float))
        or not math.isfinite(scale)
        or scale <= 0
    ):
        raise FixtureError("web.scale must be a positive number")
    theme = raw.get("theme", "light")
    if theme not in ("light", "dark", "eink"):
        raise FixtureError("web.theme must be light, dark or eink")
    steps = raw.get("steps")
    if not isinstance(steps, list):
        raise FixtureError("web.steps must be a list")
    parsed = []
    for index, step in enumerate(steps):
        path = f"web.steps[{index}]"
        item = _mapping(step, path, {"goto", "wait", "shot"})
        if len(item) != 1:
            raise FixtureError(f"{path} must contain exactly one step")
        kind, argument = next(iter(item.items()))
        valid = False
        if kind == "goto":
            valid = (
                isinstance(argument, str)
                and argument.startswith("/")
                and not argument.startswith("//")
            )
        elif kind == "wait":
            valid = (
                not isinstance(argument, bool)
                and isinstance(argument, (int, float))
                and math.isfinite(argument)
                and argument >= 0
            )
        elif kind == "shot":
            valid = isinstance(argument, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", argument))
        if not valid:
            raise FixtureError(f"invalid {path}.{kind}")
        parsed.append((kind, argument))
    return WebFixture((dimensions[0], dimensions[1]), float(scale), theme, parsed)
