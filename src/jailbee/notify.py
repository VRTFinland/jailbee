"""Small, agent-agnostic notification spool writer (standard library only)."""

from __future__ import annotations

import json
import os
import sys
import unicodedata
import uuid
from itertools import islice
from pathlib import Path
from typing import Literal

CONTAINER_SPOOL = Path("/opt/jailbee/notifications")
TITLE_LIMIT = 80
BODY_LIMIT = 300
MAX_ENTRY_BYTES = 8192
MAX_QUEUED_ENTRIES = 500
"""A cooperative bound for a spool no dashboard consumes: a writer refuses once
it holds this many names. It stops a looping agent, not a hostile container,
which can write the mounted directory directly."""


def plain_text(value: object, limit: int, *, required: bool = False, truncate: bool = False) -> str:
    """Validated plain text; over ``limit`` it is cut with ``truncate``, else refused."""
    if isinstance(value, str) and truncate:
        value = value[:limit]
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(
            "notification text must be a nonempty string"
            if required
            else "notification text must be a string"
        )
    if len(value) > limit:
        raise ValueError("notification text exceeds its limit")
    if any(unicodedata.category(char).startswith("C") and char not in "\n\t" for char in value):
        raise ValueError("notification text contains control characters")
    return value


def queue_notify(
    title: str,
    body: str | None = None,
    *,
    session: str | None = None,
    source: Literal["notify", "hook"] = "notify",
    hook_kind: str | None = None,
    spool: Path | None = None,
    name: str | None = None,
) -> Path:
    """Queue atomically; return after writing, without awaiting host delivery.

    Hooks use the same transport with ``source='hook'``, ``session`` and
    ``hook_kind``. The host alone decides whether that session belongs here.
    A second entry of the same ``name`` replaces the first.
    """
    title = plain_text(title, TITLE_LIMIT, required=True)
    if body is not None:
        body = plain_text(body, BODY_LIMIT)
    if session is not None:
        plain_text(session, 200, required=True)
    if source not in ("notify", "hook"):
        raise ValueError("unknown notification source")
    if hook_kind is not None:
        plain_text(hook_kind, 80, required=True)
    directory = CONTAINER_SPOOL if spool is None else spool
    name = name or uuid.uuid4().hex
    entry = {
        "title": title,
        "body": body,
        "session": session,
        "source": source,
        "hook_kind": hook_kind,
    }
    # The host ignores temporary files, so it never consumes a partial write.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = "." + uuid.uuid4().hex + ".tmp"
    try:
        with os.scandir(fd) as scan:
            if sum(1 for _ in islice(scan, MAX_QUEUED_ENTRIES)) >= MAX_QUEUED_ENTRIES:
                raise OSError("the notification spool is full until the host consumes it")
        out = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
        )
        try:
            with os.fdopen(out, "w", encoding="utf-8") as stream:
                json.dump(entry, stream, ensure_ascii=True)
                stream.write("\n")
            os.rename(temporary, name + ".json", src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass
    finally:
        os.close(fd)
    return directory / (name + ".json")


def notify(title: str, body: str | None = None) -> int:
    """CLI behaviour without importing Typer or host configuration."""
    if len(title) > TITLE_LIMIT:
        print(f"Warning: notification title truncated to {TITLE_LIMIT} characters", file=sys.stderr)
        title = title[:TITLE_LIMIT]
    if body is not None and len(body) > BODY_LIMIT:
        print(f"Warning: notification body truncated to {BODY_LIMIT} characters", file=sys.stderr)
        body = body[:BODY_LIMIT]
    try:
        queue_notify(title, body)
    except (OSError, ValueError) as exc:
        print(
            f"Cannot queue notification: {exc}. "
            "Run `jb apply` on the host if the spool is missing.",
            file=sys.stderr,
        )
        return 2
    return 0
