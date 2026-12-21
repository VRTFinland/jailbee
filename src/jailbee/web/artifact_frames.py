"""Short-lived, single-use delivery of an authorized preview document."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    html: str
    token: str
    scripts: bool
    expires: float


class ArtifactFrames:
    """Event-loop owned, bounded independently of the configured file limit."""

    def __init__(self) -> None:
        self._pending: dict[str, Frame] = {}

    def issue(
        self, html: str, token: str, scripts: bool, clock: Callable[[], float]
    ) -> str | None:
        now = clock()
        for key, frame in list(self._pending.items()):
            if frame.expires <= now:
                del self._pending[key]
        if len(self._pending) >= 16:
            return None
        key = secrets.token_urlsafe(24)
        self._pending[key] = Frame(html, token, scripts, now + 30)
        return key

    def consume(self, key: str, scripts: bool, clock: Callable[[], float]) -> Frame | None:
        frame = self._pending.pop(key, None)
        if frame is None or frame.expires <= clock() or frame.scripts != scripts:
            return None
        return frame
