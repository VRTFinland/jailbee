"""What followed the command that sent a checkpoint, read from Claude's transcript.

A checkpoint allows one action, at the end of the turn that sent it. That turn
is recognised by its own records only: the command, its result, closing text
and the technical records around them. Newer work ends the permission, and a
record nobody has classified proves nothing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from jailbee.accounts.adapters.claude_activity import (
    COMPACTION_TAIL_BYTES,
    TRAILING_METADATA_TYPES,
    read_tail,
    record_kind,
    record_time,
)
from jailbee.accounts.models import ActivityPaths, OfferedTurn

REQUEST_KINDS = frozenset(
    {"api-request", "api-request-blob", "api-request-shape", "system/stop_hook_summary"}
)
"""Bookkeeping of the model calls and hooks inside a turn. After a turn end the
same records belong to a new one."""

TECHNICAL_ATTACHMENTS = frozenset(
    {
        "agent_listing_delta",
        "auto_mode",
        "bash_output_audience_note",
        "batching_reminder_sent",
        "command_permissions",
        "critical_system_reminder",
        "date",
        "deferred_tools_delta",
        "deferred_tools_record",
        "edited_text_file",
        "environment",
        "hook_additional_context",
        "hook_success",
        "hook_system_message",
        "instructions",
        "mcp_instructions_delta",
        "model",
        "prompt_snapshot",
        "session_context",
        "silent_turn_reminder",
        "skill_listing",
        "task_reminder",
        "thinking_drop",
        "total_tokens_reminder",
    }
)
"""Context that Claude Code adds by itself, without any new event behind it."""

NEW_WORK_ATTACHMENTS = frozenset({"queued_command", "task_status"})
"""Input or a background result that was handed to the agent in the middle of its turn."""

COMPACT_COMMAND = "/compact"


def _new_work(detail: str) -> OfferedTurn:
    return OfferedTurn("superseded", detail)


def _blocks(record: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The content blocks of a message; plain text counts as one, malformed is None."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
        return None
    return content


def _offering(record: dict[str, Any], request: str) -> str | None:
    """The tool call id of the command that sent the checkpoint, if this is it."""
    if record.get("type") != "assistant" or record.get("isSidechain"):
        return None
    for block in reversed(_blocks(record) or []):
        tool_input = block.get("input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if (
            block.get("type") == "tool_use"
            and block.get("name") == "Bash"
            and isinstance(command, str)
            and request in command
            and "checkpoint" in command
            and isinstance(block.get("id"), str)
        ):
            return str(block["id"])
    return None


class _Queue:
    """Input waiting for the agent, since the last turn end."""

    def __init__(self) -> None:
        self.size = 0

    def follow(self, record: dict[str, Any], kind: str) -> None:
        # Whatever a turn end leaves queued starts the next turn, so older counts are void.
        if kind in ("system/turn_duration", "system/compact_boundary"):
            self.size = 0
        elif kind == "queue-operation":
            operation = record.get("operation")
            if operation == "enqueue":
                self.size += 1
            elif operation == "popAll":
                self.size = 0
            else:
                self.size = max(0, self.size - 1)


def _after_offering(
    record: dict[str, Any], kind: str, call: str, *, ended: bool
) -> OfferedTurn | None:
    """What one later record says about the turn; None when it changes nothing."""
    if kind == "queue-operation":
        content = record.get("content")
        if (
            record.get("operation") == "enqueue"
            and isinstance(content, str)
            and content.strip().split(maxsplit=1)[:1] == [COMPACT_COMMAND]
        ):
            # The boundary that follows settles it; until then nothing may be done.
            return OfferedTurn("unproven", "a compaction is queued")
        return _new_work("new input arrived")
    if kind == "system/scheduled_task_fire":
        return _new_work("a scheduled task started")
    if kind == "attachment":
        attachment = record.get("attachment")
        name = attachment.get("type") if isinstance(attachment, dict) else None
        if name in NEW_WORK_ATTACHMENTS:
            return _new_work("new input arrived")
        if not ended and name in TECHNICAL_ATTACHMENTS:
            return None
        return OfferedTurn("unproven", f"unrecognised attachment {name} after the checkpoint")
    if kind == "user":
        blocks = _blocks(record)
        if blocks is None:
            return OfferedTurn("unproven", "unreadable message after the checkpoint")
        if ended or not blocks:
            return _new_work("a new turn started")
        for block in blocks:
            if block.get("type") != "tool_result":
                return _new_work("new input arrived")
            if block.get("tool_use_id") != call:
                return _new_work("another command finished after the checkpoint")
        return None
    if kind == "assistant":
        if ended:
            return _new_work("a new turn started")
        for block in _blocks(record) or [{}]:
            if block.get("type") == "tool_use":
                return _new_work("the agent used another tool after the checkpoint")
            if block.get("type") not in ("text", "thinking", "redacted_thinking"):
                return OfferedTurn("unproven", "unrecognised reply after the checkpoint")
        return None
    if kind == "call-started":
        if record.get("toolUseId") != call:
            return _new_work("the agent used another tool after the checkpoint")
        return None
    if not ended and kind in REQUEST_KINDS:
        return None
    return OfferedTurn("unproven", f"unrecognised record {kind} after the checkpoint")


def offered_turn(
    paths: ActivityPaths, request: str, *, accepted_at: datetime, now: float
) -> OfferedTurn:
    """Follow the turn that sent the checkpoint for `request`, from its command on."""
    raw = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
    if raw is None:
        return OfferedTurn("unproven", "the session has no readable transcript")
    queue = _Queue()
    call: str | None = None
    ended = False
    doubt: OfferedTurn | None = None
    newer: OfferedTurn | None = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            record = None
        if not isinstance(record, dict):
            # Possibly half written: the next read decides.
            doubt = OfferedTurn("unproven", "unreadable record after the checkpoint")
            continue
        if record.get("isSidechain") is True:
            continue
        kind = record_kind(record)
        at = record_time(record, now)
        if (offered := _offering(record, request)) is not None and (
            at is not None and at <= accepted_at
        ):
            # A later command for the same request replaces this one, e.g. after a defer.
            call, ended, doubt, newer = offered, False, None, None
            message = _blocks(record) or []
            position = next(i for i, block in enumerate(message) if block.get("id") == offered)
            if any(block.get("type") == "tool_use" for block in message[position + 1 :]):
                newer = _new_work("the agent used another tool after the checkpoint")
            if queue.size:
                newer = _new_work("other input was already waiting")
            continue
        queue.follow(record, kind)
        if call is None or kind in TRAILING_METADATA_TYPES:
            continue
        if kind == "system/compact_boundary":
            return OfferedTurn("compacted", "the context was compacted")
        if kind == "system/turn_duration" and not ended:
            ended = True
            continue
        found = _after_offering(record, kind, call, ended=ended)
        if found is None:
            continue
        if found.state == "superseded":
            newer = newer or found
        else:
            doubt = doubt or found
    if call is None:
        return OfferedTurn("unproven", "the command that sent the checkpoint was not found")
    if (verdict := newer or doubt) is not None:
        return verdict
    return OfferedTurn("ended" if ended else "open")


def compacted_since(paths: ActivityPaths, since: datetime, *, now: float) -> datetime | None:
    """When the session was last compacted, manually or automatically, after `since`."""
    raw = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
    for line in reversed((raw or b"").splitlines()):
        if b"compact_boundary" not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(record, dict)
            and record_kind(record) == "system/compact_boundary"
            and record.get("isSidechain") is not True
        ):
            at = record_time(record, now)
            return at if at is not None and at > since.astimezone(UTC) else None
    return None
