"""What followed a `/compact` that JailBee typed, read from Claude's transcript.

The command is known by its own echo, which stands behind a boundary of the same session;
without one the command failed.
A lower token count, a session at rest or somebody else's compaction proves nothing.
Unlike `latest_compaction`, this still finds the compaction once the next turn has begun.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from jailbee.accounts.adapters.claude_activity import (
    COMPACTION_TAIL_BYTES,
    MESSAGE_CHARS,
    TURN_TAIL_BYTES,
    compact_command_id,
    one_line,
    read_tail,
    record_kind,
    record_time,
    user_content,
)
from jailbee.accounts.adapters.claude_commands import (
    CAVEAT,
    COMMAND,
    OUTPUTS,
    LocalCommand,
    QueuedInput,
    local_commands,
    local_text,
)
from jailbee.accounts.models import ActivityPaths, Compaction, SubmittedCompaction

TAILS = (COMPACTION_TAIL_BYTES, TURN_TAIL_BYTES)
"""How far back the turn end before the command is looked for."""

_MARKS = (b"compact_boundary", b"<command-name>/compact")
_CLOCK_STEP = timedelta(seconds=1)
"""Records are written a few milliseconds out of order; a larger step back is the clock's."""


def _since(paths: ActivityPaths, at: datetime) -> tuple[list[dict[str, Any]], datetime | None]:
    """The main session's records after the last turn that ended before `at`, and that end.

    The command is typed only when nothing but bookkeeping follows a turn end, so
    whatever stands after it in the file is newer. File order counts, not the
    timestamps, which are not always written in order.
    """
    records: list[dict[str, Any]] = []
    for limit in TAILS:
        try:
            whole = paths.transcript.lstat().st_size <= limit
        except OSError:
            return [], None
        raw = read_tail(paths.transcript, limit) or b""
        if records and not any(mark in raw for mark in _MARKS):
            break  # A long newer turn, and no trace of the command: that is known already.
        records = []
        echoed: datetime | None = None
        for line in reversed(raw.splitlines()):
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("isSidechain") is True:
                continue
            if record_kind(record) == "system/turn_duration":
                ended = record_time(record, None)
                if ended is not None and (ended <= at or _stepped_back(ended, echoed)):
                    return records[::-1], ended
            elif _compacts_here(record):
                echoed = record_time(record, None)
            records.append(record)
        if whole:
            return [], None  # No turn ended before the command: its place is unknown.
    return records[::-1], None


def _stepped_back(ended: datetime, typed: datetime | None) -> bool:
    """Whether a command that stands behind a turn end claims to be older than it."""
    return typed is not None and typed < ended - _CLOCK_STEP


def _compacts_here(record: dict[str, Any]) -> bool:
    return (local_text(record) or "").startswith("<command-name>/compact</command-name>")


def _newer_work(record: dict[str, Any], kind: str) -> str | None:
    """Why this record shows input or a turn that came after the command, if it does."""
    if kind == "attachment":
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
        # A command for the model starts with `<command-message>` instead.
        if text is None or not text.startswith((COMMAND, CAVEAT, *OUTPUTS)):
            return "a newer turn started"
    return None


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
    sends: int = 1,
) -> SubmittedCompaction:
    """See `AccountAdapter.submitted_compaction`."""
    completed: Compaction | None = None
    completed_at: datetime | None = None
    failed: LocalCommand | None = None
    # Our own commands whose result has not been seen.
    left = sends
    # Compactions by someone else, of an unknown origin, and without a readable command.
    foreign = doubtful = unreadable = False
    # Behind a completed one: another that may be ours, but whose echo is still missing.
    unfinished = False
    newer: str | None = None
    records, turn_end = _since(paths, at)
    name, _, arguments = command.partition(" ")
    line = (name, arguments.strip())
    commands, unanswered = local_commands(records)
    queue = QueuedInput()

    def is_ours(typed: datetime | None) -> bool:
        if typed is None:
            return False
        # A clock that was set back proves nothing; then the order in the file decides.
        return typed >= at or (turn_end is not None and _stepped_back(turn_end, typed))

    for position, record in enumerate(records):
        kind = record_kind(record)
        if kind == "queue-operation":
            queue.follow(record)
            continue
        if (local := commands.get(position)) is not None:
            queue.settle(local)
            if left > 0 and local.refused and local.line == line and is_ours(local.at):
                failed = failed or local
                left -= 1
        if kind != "system/compact_boundary":
            newer = newer or _newer_work(record, kind)
            continue
        ended = record_time(record, now)
        metadata = record.get("compactMetadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        readable = ended is not None and record.get("sessionId") == session_id
        automatic = metadata.get("trigger") == "auto"
        echo = _echo(records, position) if readable and not automatic else None
        typed = LocalCommand(echo, echo) if echo is not None else None
        if completed is not None:
            unfinished = readable and not automatic and typed is None and left > 0
            if unfinished:
                continue
            if left <= 0 or typed is None or typed.line != line:
                newer = newer or "the context was compacted again"
                continue
        if ended is None or not readable:
            unreadable = True
            continue
        if automatic:
            foreign = foreign or ended >= at
            continue
        if typed is None:
            unreadable = True
            continue
        theirs = left <= 0 or typed.line != line
        if theirs and ended >= at:
            foreign = True
        elif theirs or not is_ours(typed.at):
            # Someone may have typed the same just before, or the clock was set back a little.
            doubtful = True
        else:
            left -= 1
            completed_at = typed.at
            tokens = metadata.get("postTokens")
            completed = Compaction(
                ended, tokens if type(tokens) is int and tokens >= 0 else None, window
            )
    if queue.prompted:
        newer = "newer input was queued"
    unclear = queue.unclear or ("a command has not finished" if unanswered or unfinished else None)
    if completed is not None:
        return SubmittedCompaction("completed", completed, newer, unclear, typed_at=completed_at)
    if foreign or (failed is not None and doubtful):
        return SubmittedCompaction("foreign", None, newer, unclear)
    if failed is not None and not unreadable:
        said = one_line(failed.said, MESSAGE_CHARS).rstrip(".") or "no reason was given"
        return SubmittedCompaction("failed", None, newer, unclear, failure=said, typed_at=failed.at)
    return SubmittedCompaction("pending", None, newer, unclear)
