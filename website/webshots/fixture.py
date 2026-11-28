"""Strict parsing of the web-specific part of a shared shots fixture."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from website.shots.fixture import FixtureError
from website.webshots.ambient import HistorySpike
from website.webshots.transcripts import parse_homes, parse_step


@dataclass(frozen=True)
class WebFixture:
    viewport: tuple[int, int]
    scale: float
    theme: str
    steps: list[tuple[str, Any]]
    touch: bool = False
    ambient: dict[str, Any] = field(default_factory=dict)
    history: dict[str, HistorySpike] = field(default_factory=dict)
    homes: list[dict[str, Any]] = field(default_factory=list)
    cursor: list[bool] = field(default_factory=list)


def _mapping(value: Any, path: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FixtureError(f"{path} must be a mapping")
    for key in value:
        if key not in allowed:
            raise FixtureError(f"unknown key {path}.{key}")
    return value


def _number(value: Any, path: str, *, positive: bool = False) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
        or (positive and value == 0)
    ):
        raise FixtureError(f"invalid {path}")


def _target(value: Any, path: str) -> None:
    target = _mapping(value, path, {"role", "name", "text", "css"})
    if set(target) not in ({"role", "name"}, {"text"}, {"css"}) or any(
        not isinstance(v, str) or not v for v in target.values()
    ):
        raise FixtureError(f"invalid {path}")


def parse_web(value: Any) -> WebFixture:
    raw = _mapping(
        value,
        "web",
        {"viewport", "scale", "theme", "touch", "ambient", "history", "homes", "steps"},
    )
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
    _number(scale, "web.scale", positive=True)
    theme = raw.get("theme", "light")
    if theme not in ("light", "dark", "eink"):
        raise FixtureError("web.theme must be light, dark or eink")
    touch = raw.get("touch", False)
    if not isinstance(touch, bool):
        raise FixtureError("invalid web.touch")
    ambient = _mapping(
        raw.get("ambient", {}),
        "web.ambient",
        {"enabled", "interval", "seed", "cpu_band", "memory_band"},
    )
    if "enabled" in ambient and not isinstance(ambient["enabled"], bool):
        raise FixtureError("invalid web.ambient.enabled")
    for key in ("interval", "cpu_band", "memory_band"):
        if key in ambient:
            _number(ambient[key], f"web.ambient.{key}", positive=key == "interval")
    for key in ("seed", "memory_band"):
        if key in ambient and (isinstance(ambient[key], bool) or not isinstance(ambient[key], int)):
            raise FixtureError(f"invalid web.ambient.{key}")
    history_raw = raw.get("history", {})
    if not isinstance(history_raw, dict):
        raise FixtureError("web.history must be a mapping")
    history = {}
    for name, hint in history_raw.items():
        path = f"web.history.{name}"
        hint = _mapping(hint, path, {"seconds_ago", "width", "cpu_increase"})
        for key in ("seconds_ago", "width", "cpu_increase"):
            _number(hint.get(key), f"{path}.{key}", positive=key == "width")
        history[name] = HistorySpike(**hint)
    steps = raw.get("steps")
    if not isinstance(steps, list):
        raise FixtureError("web.steps must be a list")
    parsed = []
    cursor = []
    for index, step in enumerate(steps):
        path = f"web.steps[{index}]"
        item = _mapping(
            step,
            path,
            {
                "goto",
                "wait",
                "shot",
                "click",
                "type",
                "scroll",
                "set",
                "mark",
                "cursor",
                "append",
                "replay",
                "reply",
                "send",
                "record_start",
                "record_stop",
            },
        )
        visible = item.get("cursor", True)
        if not isinstance(visible, bool):
            raise FixtureError(f"invalid {path}.cursor")
        cursor.append(visible)
        item = {key: value for key, value in item.items() if key != "cursor"}
        if len(item) != 1:
            raise FixtureError(f"{path} must contain exactly one step")
        kind, arg = next(iter(item.items()))
        p = f"{path}.{kind}"
        if kind in ("append", "replay", "reply", "send"):
            arg = parse_step(kind, arg, path)
        elif kind in ("record_start", "record_stop"):
            if arg is not None:
                raise FixtureError(f"invalid {p}")
        elif kind == "goto":
            if not isinstance(arg, str) or not arg.startswith("/") or arg.startswith("//"):
                raise FixtureError(f"invalid {p}")
        elif kind == "wait":
            _number(arg, p)
        elif kind in ("shot", "mark"):
            if not isinstance(arg, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", arg):
                raise FixtureError(f"invalid {p}")
        elif kind == "click":
            _target(arg, p)
        elif kind in ("type", "scroll"):
            allowed = {"target", "text", "seed"} if kind == "type" else {"target", "duration"}
            _mapping(arg, p, allowed)
            _target(arg.get("target"), f"{p}.target")
            if kind == "type":
                if (
                    not isinstance(arg.get("text"), str)
                    or isinstance(arg.get("seed", 0), bool)
                    or not isinstance(arg.get("seed", 0), int)
                ):
                    raise FixtureError(f"invalid {p}")
            else:
                _number(arg.get("duration"), f"{p}.duration", positive=True)
        else:
            _mapping(arg, p, {"container", "agent", "patch"})
            if (
                not isinstance(arg.get("container"), str)
                or not arg["container"]
                or ("agent" in arg and (not isinstance(arg["agent"], str) or not arg["agent"]))
            ):
                raise FixtureError(f"invalid {p}")
            allowed = (
                {"state", "waiting_for", "count"}
                if "agent" in arg
                else {
                    "state",
                    "network",
                    "ip",
                    "memory_limit",
                    "cpu_percent",
                    "memory_usage",
                    "alias",
                }
            )
            patch = _mapping(arg.get("patch"), f"{p}.patch", allowed)
            if not patch:
                raise FixtureError(f"invalid {p}.patch")
            for key, value in patch.items():
                if key in {"cpu_percent", "memory_usage", "count"}:
                    _number(value, f"{p}.patch.{key}")
                    if key in {"memory_usage", "count"} and not isinstance(value, int):
                        raise FixtureError(f"invalid {p}.patch.{key}")
                elif not isinstance(value, str) and not (value is None and key not in {"state"}):
                    raise FixtureError(f"invalid {p}.patch.{key}")
        parsed.append((kind, arg))
    return WebFixture(
        (dimensions[0], dimensions[1]),
        float(scale),
        theme,
        parsed,
        touch,
        ambient,
        history,
        parse_homes(raw.get("homes", [])),
        cursor,
    )
