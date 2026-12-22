"""Short-lived, single-use delivery of an authorized preview document."""

from __future__ import annotations

import hmac
import json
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
    source_access: SourceAccess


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
        self._receipts: dict[str, tuple[str, bool, float]] = {}
        self._watch_key = secrets.token_bytes(32)

    def watch_proof(self, binding: tuple[object, ...], dependencies: tuple[str, ...]) -> str:
        """Bind compiler-selected paths to this viewer without retaining a watch or bundle."""
        data = json.dumps((binding, dependencies), separators=(",", ":")).encode()
        return hmac.digest(self._watch_key, data, "sha256").hex()

    def issue(self, frame: Frame, clock: Callable[[], float]) -> str | None:
        now = clock()
        for key, pending in list(self._pending.items()):
            if pending.expires <= now:
                del self._pending[key]
        if (
            len(self._pending) >= 16
            or sum(pending.token == frame.token for pending in self._pending.values()) >= 4
        ):
            return None
        key = secrets.token_urlsafe(24)
        self._pending[key] = frame
        return key

    def consume(self, key: str, scripts: bool, clock: Callable[[], float]) -> Frame | None:
        frame = self._pending.pop(key, None)
        if frame is None or frame.expires <= clock() or frame.scripts != scripts:
            return None
        return frame

    def record_delivery(self, key: str, frame: Frame) -> None:
        # Receipts contain no document and have their own bounded, short-lived queue.
        self._receipts.pop(key, None)
        matching = [k for k, receipt in self._receipts.items() if receipt[0] == frame.token]
        if len(matching) >= 4:
            del self._receipts[matching[0]]
        if len(self._receipts) >= 64:
            del self._receipts[next(iter(self._receipts))]
        self._receipts[key] = (frame.token, frame.scripts, frame.expires)

    def take_receipt(self, key: str, token: str, scripts: bool, now: float) -> bool:
        receipt = self._receipts.get(key)
        if receipt is None or receipt[:2] != (token, scripts):
            return False
        del self._receipts[key]
        return receipt[2] > now
