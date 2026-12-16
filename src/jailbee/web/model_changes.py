"""Host-owned, process-scoped model changes shared by dashboard clients."""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING
from uuid import uuid4

from jailbee.agent_input import Outcome

if TYPE_CHECKING:
    from pathlib import Path


CONFIRM_SECONDS = 30
DEFER_SECONDS = 300
RESULT_RETENTION_SECONDS = 300
DEFERRED = Outcome(
    "model_deferred", "Waiting for the terminal dialog to close. Answer it in the terminal."
)
WAITING = Outcome(
    "model_awaiting", "Waiting for model confirmation. Check the terminal for any prompt."
)
IDLE = Outcome("model_idle", "")
UNVERIFIED = Outcome("model_unverified", "Model change could not be verified. Check the terminal.")
INVALIDATED = Outcome("model_invalidated", "The live agent session changed.")
CANCELLED = Outcome("model_cancelled", "Pending model change cancelled. Nothing was sent.")
EXPIRED = Outcome("model_expired", "The model change expired before submission. Nothing was sent.")
DENIED = Outcome("permission_denied", "Agent chat is unavailable to this device.")

SessionKey = tuple[str, str, str]


@dataclass(frozen=True)
class ModelChangeResult(Outcome):
    model: str | None = None
    request_id: str | None = None
    confirmed_model: str | None = None


@dataclass(frozen=True)
class TranscriptBaseline:
    path: Path
    device: int
    inode: int
    offset: int


@dataclass(frozen=True)
class LiveTarget:
    owner: str
    repo_root: Path
    process: tuple[int, int]
    pane: str


@dataclass
class ModelChange:
    target: LiveTarget
    model: str
    deadline: float
    token: str
    request_id: str = field(default_factory=lambda: uuid4().hex)
    baseline: TranscriptBaseline | None = None
    outcome: Outcome = DEFERRED

    @property
    def pending(self) -> bool:
        return self.outcome in (DEFERRED, WAITING)

    def finish(self, outcome: Outcome, now: float) -> None:
        self.outcome = outcome
        self.deadline = now
        self.token = ""


@dataclass
class ModelChangeStripe:
    lock: Lock = field(default_factory=Lock)
    changes: dict[SessionKey, ModelChange] = field(default_factory=dict)
    confirmed: dict[SessionKey, tuple[LiveTarget, str]] = field(default_factory=dict)

    def remember(self, key: SessionKey, change: ModelChange) -> None:
        self.confirmed.pop(key, None)
        self.confirmed[key] = (change.target, change.model)
        if len(self.confirmed) > 64:
            self.confirmed.pop(next(iter(self.confirmed)))

    def prune(self, now: float) -> None:
        for key, change in list(self.changes.items()):
            if not change.pending and now >= change.deadline + RESULT_RETENTION_SECONDS:
                del self.changes[key]


def _open(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)


def baseline_for(path: Path | None) -> TranscriptBaseline | None:
    if path is None:
        return None
    try:
        with os.fdopen(_open(path), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            if info.st_size:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    return None
            return TranscriptBaseline(path, info.st_dev, info.st_ino, info.st_size)
    except OSError:
        return None


def receipt(baseline: TranscriptBaseline | None, session_id: str, model: str) -> Outcome | None:
    if baseline is None:
        return None
    limit = 256 * 1024
    try:
        with os.fdopen(_open(baseline.path), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != (
                baseline.device,
                baseline.inode,
            ):
                return None
            stream.seek(baseline.offset)
            delta = stream.read(limit + 1)
    except OSError:
        return None
    if len(delta) > limit:
        return None
    command = re.compile(
        r"<command-name>/model</command-name>\s*<command-message>model</command-message>"
        r"\s*<command-args>" + re.escape(model) + r"</command-args>"
    )
    echoes: dict[str, str] = {}
    for line in delta.split(b"\n")[:-1]:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if (
            not isinstance(row, dict)
            or row.get("sessionId") != session_id
            or row.get("isSidechain")
        ):
            continue
        kind = row.get("type")
        if (
            kind == "user"
            and "commandRun" not in row
            and isinstance(message := row.get("message"), dict)
            and message.get("role") == "user"
        ):
            body = message.get("content")
        elif kind == "system" and row.get("subtype") == "local_command":
            body = row.get("content")
        else:
            continue
        if not isinstance(body, str):
            continue
        ident, parent = row.get("uuid"), row.get("parentUuid")
        if isinstance(ident, str) and command.fullmatch(body.strip()):
            echoes[ident] = kind
            continue
        if not isinstance(parent, str) or echoes.get(parent) != kind:
            continue
        output = re.fullmatch(
            r"<local-command-stdout>(.*?)</local-command-stdout>", body.strip(), re.S
        )
        if output is None:
            continue
        text = output[1].strip()
        if kind == "user" and text.startswith("Set model to "):
            return Outcome("model_confirmed", f"Model change to {model} confirmed.")
        if (
            kind == "system"
            and isinstance(row.get("commandRun"), dict)
            and (text.startswith("API error: 400") and "model not changed" in text.lower())
        ):
            return Outcome("model_rejected", f"The agent rejected the model {model}.")
    return None


class ModelChanges:
    def __init__(self) -> None:
        self._stripes = [ModelChangeStripe() for _ in range(32)]
        self.wake = asyncio.Event()

    def stripe(self, key: SessionKey) -> ModelChangeStripe:
        return self._stripes[hash(key) % len(self._stripes)]

    def pending(self, now: float) -> list[SessionKey]:
        keys: list[SessionKey] = []
        for stripe in self._stripes:
            with stripe.lock:
                stripe.prune(now)
                keys.extend(key for key, change in stripe.changes.items() if change.pending)
        return keys
