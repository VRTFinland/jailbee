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
    name: str
    prefix: str | None
    agent: str | None
    session_id: str | None
    repo_prefix: str
    repo_root: str
    source_access: SourceAccess | None = None


@dataclass(frozen=True)
class SourceAccess:
    path: str
    dependencies: tuple[str, ...]
    uid: int
    gid: int


class ArtifactFrames:
    """Event-loop owned, bounded independently of the configured file limit."""

    def __init__(self) -> None:
        self._pending: dict[str, Frame] = {}

    def issue(self, frame: Frame, clock: Callable[[], float]) -> str | None:
        now = clock()
        for key, pending in list(self._pending.items()):
            if pending.expires <= now:
                del self._pending[key]
        if len(self._pending) >= 16:
            return None
        key = secrets.token_urlsafe(24)
        self._pending[key] = frame
        return key

    def consume(self, key: str, scripts: bool, clock: Callable[[], float]) -> Frame | None:
        frame = self._pending.pop(key, None)
        if frame is None or frame.expires <= clock() or frame.scripts != scripts:
            return None
        return frame
