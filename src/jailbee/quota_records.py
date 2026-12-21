"""Standard-library records for agent quota windows."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_RECORD = 4096
MAX_FILES = 1024
MAX_PERCENTAGE = 100.0
QUOTA_DIR = ("jailbee", "quota")
WINDOW_NAMES = ("five_hour", "seven_day")
SESSION_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


@dataclass(frozen=True)
class QuotaWindow:
    """One independently reported rate-limit window."""

    name: str
    used_percentage: float
    resets_at: datetime


@dataclass(frozen=True)
class QuotaRecord:
    """A session's last reported quota snapshot."""

    session_id: str
    observed_at: datetime
    grant_fingerprint: str | None
    windows: tuple[QuotaWindow, ...]


def quota_path(config_home: Path, session_id: str) -> Path | None:
    """Where the quota record for `session_id` lives, or None for an invalid id."""
    if SESSION_ID.fullmatch(session_id) is None:
        return None
    return config_home.joinpath(*QUOTA_DIR, f"{session_id}.json")


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if not math.isfinite(value):
                return None
            return datetime.fromtimestamp(value, UTC)
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
        except (ValueError, OverflowError):
            return None
    return None


def parse_record(raw: bytes | str) -> QuotaRecord | None:
    """Parse a bounded quota record, rejecting malformed or unsafe shapes."""
    if len(raw) > MAX_RECORD:
        return None
    try:
        data: Any = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or SESSION_ID.fullmatch(session_id) is None:
        return None
    observed_at = _timestamp(data.get("observed_at"))
    if observed_at is None:
        return None
    fingerprint = data.get("grant_fingerprint")
    if fingerprint is not None and (
        not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
    ):
        return None
    raw_windows = data.get("windows")
    if not isinstance(raw_windows, list):
        return None
    windows: list[QuotaWindow] = []
    seen: set[str] = set()
    for item in raw_windows:
        if not isinstance(item, dict):
            return None
        name = item.get("name")
        percent = item.get("used_percentage")
        reset = item.get("resets_at")
        resets_at = _timestamp(reset)
        if (
            name not in WINDOW_NAMES
            or name in seen
            or not isinstance(percent, (int, float))
            or isinstance(percent, bool)
            or not 0 <= percent <= MAX_PERCENTAGE
            or resets_at is None
        ):
            return None
        seen.add(name)
        windows.append(QuotaWindow(name, float(percent), resets_at))
    return QuotaRecord(session_id, observed_at, fingerprint, tuple(windows))


def record_payload(
    data: dict[str, Any],
    *,
    observed_at: datetime,
    grant_fingerprint: str | None,
) -> dict[str, object] | None:
    """Build a validated persisted record from Claude's documented payload."""
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or SESSION_ID.fullmatch(session_id) is None:
        return None
    limits = data.get("rate_limits")
    if limits is not None and not isinstance(limits, dict):
        return None
    windows: list[dict[str, object]] = []
    for name in WINDOW_NAMES:
        window = limits.get(name) if isinstance(limits, dict) else None
        if window is None:
            continue
        if not isinstance(window, dict):
            return None
        percent = window.get("used_percentage")
        resets_at = window.get("resets_at")
        parsed_reset = _timestamp(resets_at)
        if (
            not isinstance(percent, (int, float))
            or isinstance(percent, bool)
            or not 0 <= percent <= MAX_PERCENTAGE
            or parsed_reset is None
        ):
            return None
        windows.append(
            {
                "name": name,
                "used_percentage": float(percent),
                "resets_at": parsed_reset.isoformat(),
            }
        )
    return {
        "session_id": session_id,
        "observed_at": observed_at.astimezone(UTC).isoformat(),
        "grant_fingerprint": grant_fingerprint,
        "windows": windows,
    }


def write_record(config_home: Path, data: dict[str, Any], *, grant_fingerprint: str | None) -> None:
    """Atomically record valid quota windows; all storage failures are ignored."""
    try:
        session_id = data.get("session_id")
        target = quota_path(config_home, session_id) if isinstance(session_id, str) else None
        if target is None:
            return
        payload = record_payload(
            data, observed_at=datetime.now(UTC), grant_fingerprint=grant_fingerprint
        )
        if payload is None:
            return
        previous = read_record(target)
        if previous is not None and previous.grant_fingerprint == grant_fingerprint:
            if not payload["windows"] or payload["windows"] == [
                {
                    "name": window.name,
                    "used_percentage": window.used_percentage,
                    "resets_at": window.resets_at.isoformat(),
                }
                for window in previous.windows
            ]:
                return
        content = json.dumps(payload, separators=(",", ":")) + "\n"
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".quota-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
    except Exception:
        return


def read_records(config_home: Path) -> list[QuotaRecord]:
    """Read a bounded directory through pinned, non-symlink directory handles."""
    directory_fd = None
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory_fd = os.open(config_home, flags)
        for component in QUOTA_DIR:
            child_fd = os.open(component, flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
        records = []
        with os.scandir(directory_fd) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_FILES:
                    break
                if entry.name.endswith(".json"):
                    record = read_record(Path(entry.name), directory_fd=directory_fd)
                    if record is not None:
                        records.append(record)
        return records
    except OSError:
        return []
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def read_record(path: Path, *, directory_fd: int | None = None) -> QuotaRecord | None:
    """Read a bounded regular quota file without following symlinks."""
    try:
        fd = os.open(
            path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory_fd
        )
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RECORD:
            return None
        chunks: list[bytes] = []
        size = 0
        while size <= MAX_RECORD:
            chunk = os.read(fd, MAX_RECORD + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    return parse_record(b"".join(chunks))


def fingerprint_token(token: str | None) -> str | None:
    """Hash the live refresh token so stored quota cannot follow a new login."""
    if not token:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def proxy_fingerprint(endpoint: str | None, token: str | None) -> str | None:
    """Tie a proxy launch to the configured endpoint as well as its grant."""
    return fingerprint_token(f"{endpoint}\0{token}") if endpoint and token else None
