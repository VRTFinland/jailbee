"""What followed a `/compact` that JailBee typed, read from Claude's transcript.

The command is known by its own echo and a boundary of the same session after it.
A lower token count, a session at rest or somebody else's compaction proves nothing.
Unlike `latest_compaction`, this still finds the compaction once the next turn has begun.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from jailbee.accounts.adapters.claude_activity import (
    COMPACT_COMMAND_PREFIXES,
    COMPACTION_TAIL_BYTES,
    TURN_TAIL_BYTES,
    compact_command_id,
    read_tail,
    record_kind,
    record_time,
    starts_work,
    user_content,
)
from jailbee.accounts.models import ActivityPaths, Compaction, SubmittedCompaction

TAILS = (COMPACTION_TAIL_BYTES, TURN_TAIL_BYTES)
"""How far back the turn end before the command is looked for."""

_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)


def _arguments(command: str) -> str:
    return "".join(command.split(maxsplit=1)[1:]).strip()


def _since(paths: ActivityPaths, at: datetime, now: float) -> list[dict[str, Any]]:
    """The main session's records after the last turn that ended before `at`.

    The command is typed only when nothing but bookkeeping follows a turn end, so
    whatever stands after it in the file is newer. File order counts, not the
    timestamps, which are not always written in order.
    """
    records: list[dict[str, Any]] = []
    for limit in TAILS:
        try:
            whole = paths.transcript.lstat().st_size <= limit
        except OSError:
            return []
        raw = read_tail(paths.transcript, limit) or b""
        records = []
        found = False
        for line in raw.splitlines():
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("isSidechain") is True:
                continue
            if record_kind(record) == "system/turn_duration":
                ended = record_time(record, now)
                if ended is not None and ended <= at:
                    found, records = True, []
                    continue
            records.append(record)
        if found:
            return records
        if whole:
            return []  # No turn ended before the command: its place is unknown.
    return records


def _newer_work(record: dict[str, Any], kind: str) -> str | None:
    """Why this record shows input or a turn that came after the command, if it does."""
    if kind == "queue-operation":
        text = record.get("content")
        if record.get("operation") == "enqueue" and isinstance(text, str) and not _compacts(text):
            return "newer input was queued"
    elif kind == "attachment":
        attachment = record.get("attachment")
        if isinstance(attachment, dict) and attachment.get("type") == "queued_command":
            return "newer input arrived"
    elif kind == "system/scheduled_task_fire":
        return "a scheduled task started"
    elif kind == "system/turn_duration":
        return "a newer turn ended"
    elif kind == "assistant":
        message = record.get("message")
        if isinstance(message, dict) and message.get("model") != "<synthetic>":
            return "a newer turn started"
    elif kind == "user" and not (record.get("isMeta") or record.get("isCompactSummary")):
        text = user_content(record)
        if (
            text is None
            or not starts_work(record)
            or not text.startswith(("<command-name>", *COMPACT_COMMAND_PREFIXES))
        ):
            return "a newer turn started"
    return None


def _compacts(text: str) -> bool:
    return text.split(maxsplit=1)[:1] == ["/compact"]


def _echo(records: list[dict[str, Any]], position: int) -> dict[str, Any] | None:
    """The command behind a manual boundary, once its echo is completely on disk."""
    tail = [r for r in records[position + 1 :] if r.get("type") in ("user", "attachment")][:4]
    command_id = compact_command_id(records[position], tail[::-1])
    return next((r for r in tail if r.get("uuid") == command_id), None) if command_id else None


def submitted_compaction(
    paths: ActivityPaths,
    session_id: str,
    command: str,
    *,
    at: datetime,
    now: float,
    window: int | None,
) -> SubmittedCompaction:
    """See `AccountAdapter.submitted_compaction`."""
    completed: Compaction | None = None
    foreign = False
    newer = unclear = None
    records = _since(paths, at, now)
    for position, record in enumerate(records):
        kind = record_kind(record)
        if kind != "system/compact_boundary":
            newer = newer or _newer_work(record, kind)
            if kind == "queue-operation" and record.get("operation") == "enqueue":
                # Claude Code leaves the text out of some records, a queued `/compact` included.
                unclear = "unidentified input was queued"
            continue
        ended = record_time(record, now)
        if ended is None or ended < at or record.get("sessionId") != session_id:
            continue
        if completed is not None:
            newer = newer or "the context was compacted again"
            continue
        metadata = record.get("compactMetadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        if metadata.get("trigger") == "auto":
            foreign = True
            continue
        if (echo := _echo(records, position)) is None:
            continue
        typed = record_time(echo, now)
        arguments = _ARGS.search(user_content(echo) or "")
        if (
            typed is None
            or typed < at
            or (arguments[1].strip() if arguments else "") != _arguments(command)
        ):
            foreign = True
            continue
        tokens = metadata.get("postTokens")
        completed = Compaction(
            ended, tokens if type(tokens) is int and tokens >= 0 else None, window
        )
    if completed is not None:
        return SubmittedCompaction("completed", completed, newer, unclear)
    return SubmittedCompaction("foreign" if foreign else "pending", None, newer, unclear)
