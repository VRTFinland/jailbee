"""What followed the command that sent a checkpoint, read from Claude's transcript.

A checkpoint allows one action, at the end of the turn that sent it. That turn
is recognised by its own records only: the command, its result, closing text
and the technical records around them. Newer work ends the permission, and a
record nobody has classified proves nothing.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from jailbee.accounts.adapters.claude_activity import (
    BACKGROUND_AGENTS,
    COMPACTION_TAIL_BYTES,
    TRAILING_METADATA_TYPES,
    SnapshotRepeats,
    read_tail,
    record_kind,
    record_time,
    starts_work,
    subagents_running,
    user_content,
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
COMPACT_PENDING = "a compaction is queued"
TAKEN_BACK = "queued input was taken back for editing"

_NOT_TYPED = ("<command-name>", "<local-command-", "<task-notification>")

_CHECKPOINT_KIND = re.compile(r"""--kind[=\s\\]+["']?checkpoint\b""")


def _new_work(detail: str) -> OfferedTurn:
    return OfferedTurn("superseded", detail)


def _asks_compaction(text: object) -> bool:
    return isinstance(text, str) and text.split(maxsplit=1)[:1] == [COMPACT_COMMAND]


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
            and _CHECKPOINT_KIND.search(command) is not None
            and isinstance(block.get("id"), str)
        ):
            return str(block["id"])
    return None


def _by_user(record: dict[str, Any], kind: str) -> bool:
    """Whether the user submitted this: not a notification, nor what a command leaves behind."""
    if kind == "attachment":
        attachment = record.get("attachment")
        source = attachment if isinstance(attachment, dict) else {}
        if source.get("type") != "queued_command":
            return False
    elif kind == "user" and record.get("isMeta") is not True and starts_work(record):
        source = record
        text = user_content(record) or ""
        if record.get("isCompactSummary") is True or text.startswith(_NOT_TYPED):
            return False
    else:
        return False
    origin = source.get("origin")
    return not isinstance(origin, dict) or origin.get("kind") == "human"


class _Queue:
    """Input waiting for the agent, since the last turn end.

    The count is deliberately not carried over a turn end, although a second
    waiting input is then forgotten until its own record shows it. Claude Code
    loses removal records: of 13,063 turn ends in 1,477 real transcripts
    (2026-12), 423 had a nonzero count, and in 389 of those it never returned to
    zero. One such session would have refused every checkpoint for 252 turns.
    """

    def __init__(self) -> None:
        self.size = 0
        # The user took queued input back into the input box, where it may still be: true
        # until their next message. Unlike a removal, this is known not to get lost.
        self.taken_back = False

    def follow(self, record: dict[str, Any], kind: str) -> None:
        if _by_user(record, kind):
            self.taken_back = False
        if kind in ("system/turn_duration", "system/compact_boundary"):
            self.size = 0
        elif kind == "queue-operation":
            operation = record.get("operation")
            if operation == "enqueue":
                self.size += 1
            elif operation == "popAll":
                self.size = 0
                self.taken_back = True
            else:
                self.size = max(0, self.size - 1)


class _QueuedCompaction:
    """A `/compact` that waits for the turn to end, or input that may be one.

    Its removal from the queue proves no new work: the boundary, or the message
    that it turns out to be, settles it. Until then nothing may be done.
    """

    def __init__(self) -> None:
        self.waiting = 0
        self.seen = False

    def follow(self, record: dict[str, Any]) -> OfferedTurn | None:
        """Read one queue record after the checkpoint; None when it changes nothing."""
        operation, content = record.get("operation"), record.get("content")
        if operation == "enqueue" and (content is None or _asks_compaction(content)):
            self.waiting += 1
            self.seen = True
            # Claude Code 2.1.357 leaves the text out, also for some other input.
            return OfferedTurn(
                "unproven", "unidentified input is queued" if content is None else COMPACT_PENDING
            )
        if operation in ("dequeue", "remove") and self.waiting:
            self.waiting -= 1
            return None
        return _new_work("new input arrived")


def _after_offering(
    record: dict[str, Any], kind: str, call: str, *, ended: bool
) -> OfferedTurn | None:
    """What one later record says about the turn; None when it changes nothing."""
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
        if [_asks_compaction(block.get("text")) for block in blocks] == [True]:
            return OfferedTurn("unproven", COMPACT_PENDING)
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
    compaction = _QueuedCompaction()
    snapshots = SnapshotRepeats()
    call: str | None = None
    ended = explained = subagents = False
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
        repeated = snapshots.follow(record)
        if (offered := _offering(record, request)) is not None and (
            at is not None and at <= accepted_at
        ):
            # A later command for the same request replaces this one, e.g. after a defer.
            call, ended, explained, subagents = offered, False, False, False
            doubt = newer = None
            compaction = _QueuedCompaction()
            message = _blocks(record) or []
            position = next(i for i, block in enumerate(message) if block.get("id") == offered)
            if any(block.get("type") == "tool_use" for block in message[position + 1 :]):
                newer = _new_work("the agent used another tool after the checkpoint")
            if queue.size:
                newer = _new_work("other input was already waiting")
            if queue.taken_back:
                doubt = OfferedTurn("unproven", TAKEN_BACK)
            continue
        queue.follow(record, kind)
        if call is None or kind in TRAILING_METADATA_TYPES:
            continue
        if kind == "system/compact_boundary":
            return OfferedTurn("compacted", "the context was compacted")
        if kind == "system/turn_duration" and not ended:
            ended = True
            # A session stays busy while its subagents run.
            explained = bool(record.get(BACKGROUND_AGENTS))
            subagents = subagents_running(record)
            continue
        if repeated and (not ended or subagents):
            # Written by the first tool call under the prompt, the checkpoint's own
            # included. At rest only a running subagent can make one.
            continue
        if kind == "queue-operation":
            found = compaction.follow(record)
        else:
            found = _after_offering(record, kind, call, ended=ended)
        if found is None:
            continue
        if found.state == "superseded":
            newer = newer or found
        else:
            doubt = doubt or found
    if call is None:
        return OfferedTurn("unproven", "the command that sent the checkpoint was not found")
    if newer is not None:
        return newer
    verdict = doubt or OfferedTurn("ended" if ended else "open")
    return replace(verdict, may_compact=compaction.seen or (ended and not explained))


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
