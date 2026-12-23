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

from jailbee.agent_input import Outcome

if TYPE_CHECKING:
    from pathlib import Path


CONFIRM_SECONDS = 30
DEFER_SECONDS = 300
RESULT_RETENTION_SECONDS = 300
ATTEMPT_TTL_MS = 600_000
ATTEMPT_CLOCK_SKEW_MS = 30_000
ATTEMPTS_PER_STRIPE = 256
DEFERRED = Outcome(
    "model_deferred", "Waiting for the terminal dialog to close. Answer it in the terminal."
)
DEFERRED_BUSY = Outcome("model_deferred", "Waiting for another turn to finish submitting.")
WAITING = Outcome(
    "model_awaiting", "Waiting for model confirmation. Check the terminal for any prompt."
)
IDLE = Outcome("model_idle", "")
UNVERIFIED = Outcome("model_unverified", "Model change could not be verified. Check the terminal.")
INVALIDATED = Outcome("model_invalidated", "The live agent session changed.")
CANCELLED = Outcome("model_cancelled", "Pending model change cancelled. Nothing was sent.")
EXPIRED = Outcome("model_expired", "The model change expired before submission. Nothing was sent.")
CONFLICT = Outcome(
    "model_conflict",
    "The model request changed or was already handled. Check its status before trying again.",
)
REQUEST_EXPIRED = Outcome(
    "model_request_expired",
    "This request is outside the retry window. Check the device clock before trying again.",
)
REQUEST_LIMIT = Outcome("model_request_limit", "Too many recent model requests. Try again later.")
DENIED = Outcome("permission_denied", "Agent chat is unavailable to this device.")

SessionKey = tuple[str, str, str]


@dataclass(frozen=True)
class ModelChangeResult(Outcome):
    model: str | None = None
    request_id: str | None = None
    last_confirmed_model: str | None = None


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
    request_id: str
    replaces: str | None
    baseline: TranscriptBaseline | None = None
    outcome: Outcome = DEFERRED

    @property
    def pending(self) -> bool:
        return self.deferred or self.outcome == WAITING

    @property
    def deferred(self) -> bool:
        return self.outcome.code == DEFERRED.code

    def finish(self, outcome: Outcome, now: float) -> None:
        self.outcome = outcome
        self.deadline = now
        self.token = ""


@dataclass
class OrdinarySends:
    # Taken on the event loop; the stripe's lock guards ``count``.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    count: int = 0


@dataclass
class ModelChangeStripe:
    lock: Lock = field(default_factory=Lock)
    sending: dict[SessionKey, OrdinarySends] = field(default_factory=dict)
    changes: dict[SessionKey, ModelChange] = field(default_factory=dict)
    confirmed: dict[SessionKey, tuple[LiveTarget, str]] = field(default_factory=dict)
    attempts: dict[tuple[SessionKey, str], int] = field(default_factory=dict)
    attempt_clock_ms: int = 0

    def claim(self, key: SessionKey, request_id: str, now_ms: int) -> Outcome | None:
        # Wall clock rollback must not make an expired, pruned ID usable again.
        now_ms = self.attempt_clock_ms = max(now_ms, self.attempt_clock_ms)
        for attempt, expires in list(self.attempts.items()):
            if expires <= now_ms:
                del self.attempts[attempt]
        if (key, request_id) in self.attempts:
            return CONFLICT
        issued = int(request_id[:12], 16)
        expires = issued + ATTEMPT_TTL_MS
        if expires <= now_ms or issued > now_ms + ATTEMPT_CLOCK_SKEW_MS:
            return REQUEST_EXPIRED
        if len(self.attempts) >= ATTEMPTS_PER_STRIPE:
            return REQUEST_LIMIT
        self.attempts[key, request_id] = expires
        return None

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
        success = re.fullmatch(
            r"Set model to `([^`\r\n]+)`(?: and saved as your default for new sessions)?",
            text,
        )
        if kind == "user" and success is not None:
            reported = success[1]
            # Tier names may be capitalized in native output. Do not infer a
            # provider model or gateway alias from a similarly named tier.
            if reported == model or (
                model in {"fable", "opus", "sonnet", "haiku"} and reported == model.title()
            ):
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

    def pending(self, now: float) -> tuple[dict[int, list[SessionKey]], bool]:
        batches: dict[int, list[SessionKey]] = {}
        contended = False
        for index, stripe in enumerate(self._stripes):
            if not stripe.lock.acquire(blocking=False):
                contended = True
                continue
            try:
                stripe.prune(now)
                keys = [key for key, change in stripe.changes.items() if change.pending]
                if keys:
                    batches[index] = keys
            finally:
                stripe.lock.release()
        return batches, contended
