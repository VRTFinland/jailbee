"""Claude Code transcripts (`claude` and `claude-jb`).

Paths come from the agent-activity code (`claude_activity.locate`): a session
is `<config home>/projects/<encoded cwd>/<sessionId>.jsonl` with its
subagents in `<sessionId>/subagents/agent-<agentId>.jsonl`. `claude-jb` runs
the same Claude Code against the LiteLLM gateway, so it writes the same files
and differs only by the model names in them.

Undocumented, internal format: every unexpected shape degrades to "nothing".
The files are written from inside a container, so they are opened without
following links and only when they are regular files.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import stat
import threading
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal, Protocol, cast

from jailbee.accounts.adapters.claude_activity import (
    PROJECTS_DIRNAME,
    SESSION_ID,
    locate,
    one_line,
    read_tail,
    tool_summary,
    turn_end_pending_counts,
)
from jailbee.transcripts.base import (
    AssistantText,
    Compaction,
    Entry,
    ImageRef,
    QueuedMessage,
    ReadResult,
    SessionFiles,
    SessionInfo,
    ShellActivity,
    ShellKind,
    ShellOutcome,
    SubagentActivity,
    SubagentRef,
    Thinking,
    ToolCall,
    ToolResult,
    UserMessage,
    register,
)
from jailbee.transcripts.markup import (
    command_name,
    is_interruption,
    is_meta_wrapper,
    prompt_text,
    split_trailing_reminders,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator
    from pathlib import Path

    from jailbee.transcripts.base import SessionInfoCache

IMAGE_RECORD_BYTES = 32 * 1024 * 1024
"""Maximum JSONL record read by an image request, including duplicate tool payloads."""

RESULT_CHARS = 4000
"""A tool result is cut to this many characters; the entry says it was cut."""

SYNTHETIC_MODEL = "<synthetic>"
"""What Claude writes as the model of a message no model wrote (an API error)."""

TITLE_CHARS = 120
"""Display titles fit on one line and are cut to this length."""

TITLE_CANDIDATES = 32
"""Stop looking for a typed prompt once a command was seen and this budget is spent."""

HEAD_BYTES = 4 * 1024 * 1024
"""The title search never reads past this many bytes from the start."""
TAIL_BYTES = 256 * 1024
"""The last activity and recent models come from this many bytes at the end."""
TAIL_MAX_BYTES = 4 * 1024 * 1024
"""How far the tail grows while it holds no timestamp (one huge last record)."""
READ_CHUNK = 64 * 1024

_TIMESTAMP = re.compile(rb'"timestamp"\s*:\s*"([^"]{1,64})"')
"""Found without parsing the line."""
_USER_RECORD = (b'"type":"user"', b'"type": "user"')
_MODEL = re.compile(rb'"model"\s*:\s*"([^"]{1,200})"')
"""Candidate model names in a line; only a parse says which one is the record's."""

AGENT_ID = re.compile(r"[0-9A-Za-z]{1,64}")
"""A subagent id as Claude writes it (`a` + hex). It becomes part of a file
name, so nothing else is accepted."""


@dataclass
class _QueueState:
    pending: list[QueuedMessage] = field(default_factory=list)
    absorbed: set[str] = field(default_factory=set)
    removed_commands: set[str] = field(default_factory=set)
    hidden: set[str] = field(default_factory=set)
    origins: dict[str, object] = field(default_factory=dict)
    dequeued: tuple[int, QueuedMessage] | None = None


type _QueueKey = tuple[Path, int, int, int]
type _QueueCache = OrderedDict[_QueueKey, tuple[int, int, _QueueState]]


def _read_bytes(
    path: Path, offset: int, cache: _QueueCache
) -> tuple[int, bytes, bytes, _QueueState | None, os.stat_result] | None:
    """Where the read started and the bytes of a regular file from there on.

    None when `path` is not a regular file. An `offset` past the end means the
    file was replaced by a shorter one, so it is read from the start.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if offset > info.st_size:
            offset = 0
        os.lseek(fd, offset, os.SEEK_SET)
        chunks: list[bytes] = []
        while chunk := os.read(fd, 1 << 20):
            chunks.append(chunk)
        data = b"".join(chunks)
        history = b""
        hit = cache.get((path, info.st_dev, info.st_ino, offset))
        state = (
            deepcopy(hit[2])
            if hit is not None
            and (info.st_size > hit[0] or (info.st_size == hit[0] and info.st_mtime_ns == hit[1]))
            else None
        )
        if (
            offset
            and state is None
            and (
                b"queue-operation" in data
                or b"queued_command" in data
                or any(marker in data for marker in _USER_RECORD)
            )
        ):
            os.lseek(fd, 0, os.SEEK_SET)
            chunks = []
            remaining = offset
            while remaining:
                chunk = os.read(fd, min(remaining, 1 << 20))
                if not chunk:
                    return None
                chunks.append(chunk)
                remaining -= len(chunk)
            history = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    return offset, data, history, state, info


def _is_regular(path: Path) -> bool:
    """A regular file, not reached through a symlink."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _subagents_dir(config_home: Path, session_id: str) -> Path | None:
    """The session's subagent directory, unless a link sits on the way to it."""
    paths = locate(config_home, session_id)
    if paths is None:
        return None
    return _agent_transcript_directory(paths.transcript)


def _model_name(value: object) -> str | None:
    """A model name, or None for none and for Claude's own `<synthetic>` messages."""
    if not isinstance(value, str) or not value or value == SYNTHETIC_MODEL:
        return None
    return value


def _timestamp(record: dict[str, object]) -> datetime | None:
    value = record.get("timestamp")
    return _parse_time(value) if isinstance(value, str) else None


def _parse_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _result_text(content: object) -> str:
    """A tool result's content as text: a string, or its text blocks joined."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts)


def _tool_call(
    block: dict[str, object], entry_id: str, when: datetime | None, model: str | None
) -> ToolCall | None:
    name = block.get("name")
    call_id = block.get("id")
    summary = tool_summary(block)
    if not isinstance(name, str) or not isinstance(call_id, str) or summary is None:
        return None
    tool_input = block.get("input")
    return ToolCall(
        id=entry_id,
        timestamp=when,
        call_id=call_id,
        name=name,
        summary=summary,
        input=dict(tool_input) if isinstance(tool_input, dict) else {},
        model=model,
    )


def _tool_result(
    block: dict[str, object],
    record: dict[str, object],
    entry_id: str,
    when: datetime | None,
    offset: int,
    index: int,
) -> list[Entry]:
    call_id = block.get("tool_use_id")
    if not isinstance(call_id, str):
        return []
    content = block.get("content")
    images = []
    if offset >= 0 and isinstance(content, list):
        for nested, item in enumerate(content):
            image = image_data(item)
            if image is not None:
                media, data = image
                images.append(
                    ImageRef(offset, index, media, len(data), _image_digest(media, data), nested)
                )
    text, context = split_trailing_reminders(_result_text(content))
    found: list[Entry] = [
        ToolResult(
            id=entry_id,
            timestamp=when,
            call_id=call_id,
            text=text[:RESULT_CHARS],
            truncated=len(text) > RESULT_CHARS,
            full_length=len(text),
            is_error=block.get("is_error") is True,
            images=tuple(images),
            context=context[:RESULT_CHARS],
        )
    ]
    outcome = record.get("toolUseResult")
    if isinstance(outcome, dict):
        agent_id = outcome.get("agentId")
        if isinstance(agent_id, str) and AGENT_ID.fullmatch(agent_id):
            agent_type = outcome.get("agentType")
            description = outcome.get("description")
            found.append(
                SubagentRef(
                    id=f"{entry_id}:agent",
                    timestamp=when,
                    call_id=call_id,
                    agent_id=agent_id,
                    agent_type=agent_type if isinstance(agent_type, str) else None,
                    description=description if isinstance(description, str) else None,
                )
            )
    return found


def image_data(block: object) -> tuple[str, bytes] | None:
    if not isinstance(block, dict) or block.get("type") != "image":
        return None
    source = block.get("source")
    if not isinstance(source, dict) or source.get("type") != "base64":
        return None
    media = source.get("media_type")
    data = source.get("data")
    if media not in ("image/png", "image/jpeg", "image/gif", "image/webp") or not isinstance(
        data, str
    ):
        return None
    try:
        decoded = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        return None
    valid = {
        "image/png": decoded.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": decoded.startswith(b"\xff\xd8\xff"),
        "image/gif": decoded.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP",
    }
    return (media, decoded) if valid[media] else None


def _image_digest(media: str, data: bytes) -> str:
    return hashlib.sha256(media.encode("ascii") + b"\0" + data).hexdigest()


def read_image(
    path: Path, offset: int, index: int, digest: str, nested: int | None = None
) -> tuple[str, bytes] | None:
    if offset < 0 or index < 0 or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b"\n":
                    return None
            line = stream.readline(IMAGE_RECORD_BYTES + 1)
            if len(line) > IMAGE_RECORD_BYTES:
                return None
            record = json.loads(line)
        if (
            not isinstance(record, dict)
            or record.get("type") != "user"
            or record.get("isMeta") is True
        ):
            return None
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list) or index >= len(content):
            return None
        block = content[index]
        if nested is not None:
            if nested < 0 or not isinstance(block, dict) or block.get("type") != "tool_result":
                return None
            items = block.get("content")
            if not isinstance(items, list) or nested >= len(items):
                return None
            block = items[nested]
        image = image_data(block)
        if image is None or _image_digest(*image) != digest:
            return None
        return image
    except (OSError, ValueError, OverflowError):
        return None


def _entries(record: dict[str, object], record_id: str, offset: int = -1) -> list[Entry]:
    """The normalised entries of one JSONL record."""
    kind = record.get("type")
    when = _timestamp(record)
    if kind == "system" and record.get("subtype") == "compact_boundary":
        metadata = record.get("compactMetadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        trigger = metadata.get("trigger")
        before, after = metadata.get("preTokens"), metadata.get("postTokens")
        return [
            Compaction(
                id=f"{record_id}:compact",
                timestamp=when,
                trigger=trigger if isinstance(trigger, str) else None,
                pre_tokens=before if type(before) is int and before >= 0 else None,
                post_tokens=after if type(after) is int and after >= 0 else None,
            )
        ]
    if kind == "attachment":
        attachment = record.get("attachment")
        if not isinstance(attachment, dict) or record.get("isMeta") is True:
            return []
        origin = attachment.get("origin")
        prompt = _result_text(attachment.get("prompt"))
        if (
            attachment.get("type") == "queued_command"
            and attachment.get("commandMode") == "prompt"
            and attachment.get("isMeta") is not True
            and (
                origin.get("kind") == "human"
                if isinstance(origin, dict)
                else origin is None and attachment.get("humanTurn") is True
            )
            and isinstance(prompt, str)
            and prompt
        ):
            return [UserMessage(id=f"{record_id}:0", timestamp=when, text=prompt)]
        return []
    message = record.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    found: list[Entry] = []
    if kind == "user":
        if record.get("isMeta") is True or record.get("isCompactSummary") is True:
            return []
        if isinstance(content, str):
            return (
                [
                    UserMessage(
                        id=f"{record_id}:0",
                        timestamp=when,
                        text=content,
                        meta=is_interruption(content),
                    )
                ]
                if content
                else []
            )
        if not isinstance(content, list):
            return []
        for index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            entry_id = f"{record_id}:{index}"
            block_type = block.get("type")
            if block_type == "text" and isinstance(block.get("text"), str) and block["text"]:
                found.append(
                    UserMessage(
                        id=entry_id,
                        timestamp=when,
                        text=block["text"],
                        meta=is_interruption(block["text"]),
                    )
                )
            elif block_type == "image" and offset >= 0:
                image = image_data(block)
                if image is not None:
                    media, data = image
                    found.append(
                        UserMessage(
                            id=entry_id,
                            timestamp=when,
                            text="",
                            image=ImageRef(
                                offset=offset,
                                block=index,
                                media_type=media,
                                size=len(data),
                                digest=_image_digest(media, data),
                            ),
                        )
                    )
            elif block_type == "tool_result":
                found.extend(_tool_result(block, record, entry_id, when, offset, index))
    elif kind == "assistant":
        model = _model_name(message.get("model"))
        if not isinstance(content, list):
            return []
        for index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            entry_id = f"{record_id}:{index}"
            text = block.get("text")
            block_type = block.get("type")
            if block_type == "text" and isinstance(text, str) and text:
                found.append(AssistantText(id=entry_id, timestamp=when, text=text, model=model))
            elif block_type == "thinking":
                thought = block.get("thinking")
                is_update = (
                    record.get("thinkingDisplay") == "updates"
                    and record.get("staysIfReplyIsCut") is True
                    and message.get("type") == "message"
                    and message.get("role") == "assistant"
                    and len(content) == 1
                    and isinstance(thought, str)
                    and bool(thought.strip())
                )
                entry_type = AssistantText if is_update else Thinking
                found.append(
                    entry_type(
                        id=entry_id,
                        timestamp=when,
                        text=thought if isinstance(thought, str) else "",
                        model=model,
                    )
                )
            elif block_type == "tool_use":
                call = _tool_call(block, entry_id, when, model)
                if call is not None:
                    found.append(call)
        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id:
            message_id = record_id
        found = [
            replace(entry, message_id=message_id)
            if isinstance(entry, (AssistantText, Thinking, ToolCall))
            else entry
            for entry in found
        ]
    return found


def _parse(data: bytes, base_offset: int) -> list[Entry]:
    """Entries of the complete lines in `data`, which starts at `base_offset`."""
    found: list[Entry] = []
    position = base_offset
    for line in data.splitlines(keepends=True):
        start = position
        position += len(line)
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        uuid = record.get("uuid")
        record_id = uuid if isinstance(uuid, str) and uuid else f"@{start}"
        found.extend(_entries(record, record_id, start))
    return found


def _origin_kind(record: dict[str, object]) -> object:
    origin = record.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind")
    mode = record.get("commandMode")
    return mode if isinstance(mode, str) and mode != "prompt" else "human"


def _queue_origin_matches(queued: object, origin: object) -> bool:
    return (
        queued is None or queued == origin or (queued == "internal-wrapper" and origin != "human")
    )


def _queue_state(
    data: bytes, stop: int, state: _QueueState | None = None, base: int = 0
) -> _QueueState:
    state = state if state is not None else _QueueState()
    pending = state.pending
    absorbed = state.absorbed
    removed_commands = state.removed_commands
    hidden = state.hidden
    origins = state.origins
    attachment_origins: dict[str, object] = {}
    for line in data[:stop].splitlines(keepends=True):
        if not line.endswith(b"\n") or b"queued_command" not in line:
            continue
        record = _record(line)
        attachment = (
            record.get("attachment") if record and record.get("type") == "attachment" else None
        )
        if isinstance(attachment, dict) and attachment.get("type") == "queued_command":
            source = attachment.get("source_uuid")
            if isinstance(source, str):
                attachment_origins[source] = _origin_kind(attachment)
    position = base
    for line in data.splitlines(keepends=True):
        start = position
        position += len(line)
        if position > stop or not line.endswith(b"\n"):
            break
        record = _record(line)
        if record is None:
            continue
        kind = record.get("type")
        if kind == "user":
            message = record.get("message")
            text = _result_text(message.get("content")) if isinstance(message, dict) else ""
            if state.dequeued is not None and record.get("isMeta") is not True:
                index, dequeued = state.dequeued
                state.dequeued = None
                if dequeued.text == text:
                    continue
                if any(item.text == text for item in pending):
                    # A split append revealed that FIFO settled the wrong item.
                    pending.insert(index, dequeued)
            if record.get("isMeta") is not True:
                for index, item in enumerate(pending):
                    if item.text == text:
                        pending.pop(index)
                        break
        elif kind == "attachment":
            attachment = record.get("attachment")
            if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
                continue
            source = attachment.get("source_uuid")
            prompt = _result_text(attachment.get("prompt"))
            if isinstance(source, str):
                if source in removed_commands:
                    removed_commands.remove(source)
                    continue
                absorbed.add(source)
            if isinstance(prompt, str):
                for index, item in enumerate(pending):
                    if item.text == prompt and _queue_origin_matches(
                        origins[item.id], _origin_kind(attachment)
                    ):
                        pending.pop(index)
                        break
        elif kind == "queue-operation":
            state.dequeued = None
            operation = record.get("operation")
            content = record.get("content")
            if operation == "enqueue" and isinstance(content, str) and content:
                item = QueuedMessage(
                    id=f"queue:{start}", timestamp=_timestamp(record), text=content
                )
                pending.append(item)
                origin = record.get("origin")
                origins[item.id] = (
                    "internal-wrapper"
                    if origin is None
                    and (is_meta_wrapper(content) or content.lstrip().startswith("<agent-message"))
                    else origin.get("kind")
                    if isinstance(origin, dict)
                    else None
                )
                if record.get("isMeta") is True or (
                    isinstance(origin, dict) and origin.get("kind") != "human"
                ):
                    hidden.add(item.id)
            elif operation == "popAll":
                pending.clear()
            elif operation == "dequeue" and pending:
                state.dequeued = (0, pending.pop(0))
            elif operation == "remove":
                source = record.get("commandUuid")
                if isinstance(source, str) and source in absorbed:
                    absorbed.remove(source)
                    continue
                origin = (
                    "internal-wrapper"
                    if isinstance(content, str)
                    and (is_meta_wrapper(content) or content.lstrip().startswith("<agent-message"))
                    else _origin_kind(record)
                )
                if isinstance(source, str) and record.get("reason") == "absorbed_mid_turn":
                    origin = attachment_origins.get(source, origin)
                    removed_commands.add(source)
                if isinstance(content, str):
                    for index, item in enumerate(pending):
                        if item.text == content and _queue_origin_matches(origins[item.id], origin):
                            pending.pop(index)
                            break
    live_ids = {item.id for item in pending}
    if state.dequeued is not None:
        live_ids.add(state.dequeued[1].id)
    state.origins = {key: value for key, value in origins.items() if key in live_ids}
    state.hidden.intersection_update(live_ids)
    return state


def _visible_queue(state: _QueueState) -> list[QueuedMessage]:
    return [
        item
        for item in state.pending
        if item.id not in state.hidden
        and not is_meta_wrapper(item.text)
        and not item.text.lstrip().startswith("<agent-message")
    ]


def _time_at(data: bytes, at: int) -> datetime | None:
    match = _TIMESTAMP.match(data, at) if at >= 0 else None
    if match is None:
        return None
    return _parse_time(match.group(1).decode("utf-8", "replace"))


def _record(line: bytes) -> dict[str, object] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _record_model(record: dict[str, object]) -> str | None:
    message = record.get("message")
    if record.get("type") != "assistant" or not isinstance(message, dict):
        return None
    return _model_name(message.get("model"))


class _InfoScan:
    """What a listing gathers from a transcript's lines, fed one line at a time."""

    def __init__(self) -> None:
        self.title = ""
        self.ai_title = ""
        self.custom_title = ""
        self.saw_command = False
        self.candidates = 0
        self.started: datetime | None = None
        self.models: dict[str, None] = {}
        self.cwd: str | None = None
        self.git_branch: str | None = None

    @property
    def title_settled(self) -> bool:
        """The first prompt was found, or a command was seen and the budget spent."""
        return bool(self.title) or (self.saw_command and self.candidates >= TITLE_CANDIDATES)

    def head_line(self, line: bytes) -> None:
        if self.started is None:
            self.started = _time_at(line, line.find(b'"timestamp"'))
        if self.cwd is None and b'"cwd"' in line:
            self.place_line(line)
        self.model_line(line)
        self.title_line(line)
        if self.title_settled or not any(marker in line for marker in _USER_RECORD):
            return
        self.candidates += 1
        record = _record(line)
        users = [e for e in _entries(record, "") if isinstance(e, UserMessage)] if record else []
        for user in users:
            if user.meta:
                continue
            if not self.saw_command:
                self.saw_command = bool(command_name(user.text))
            typed = prompt_text(user.text)
            if typed:
                self.title = one_line(typed[: TITLE_CHARS * 8], TITLE_CHARS)
                return

    def title_line(self, line: bytes) -> None:
        if b"ai-title" not in line and b"custom-title" not in line:
            return
        record = _record(line)
        if record is None:
            return
        kind = record.get("type")
        key = (
            {"ai-title": "aiTitle", "custom-title": "customTitle"}.get(kind)
            if isinstance(kind, str)
            else None
        )
        value = record.get(key) if key else None
        if isinstance(value, str) and value.strip():
            title = one_line(value, TITLE_CHARS)
            if kind == "custom-title":
                self.custom_title = title
            else:
                self.ai_title = title

    def place_line(self, line: bytes) -> None:
        """Where the session started: the first record with a ``cwd``, and its
        ``gitBranch`` (empty or missing is no branch)."""
        record = _record(line)
        cwd = record.get("cwd") if record is not None else None
        if record is None or not isinstance(cwd, str) or not cwd:
            return
        self.cwd = cwd
        branch = record.get("gitBranch")
        self.git_branch = branch if isinstance(branch, str) and branch else None

    def model_line(self, line: bytes) -> None:
        """Parse `line` only when it names a model not seen yet: a tool input may
        name one too, so only the parse tells whether it is the record's."""
        for match in _MODEL.finditer(line):
            if match.group(1).decode("utf-8", "replace") in self.models:
                continue
            record = _record(line)
            model = _record_model(record) if record is not None else None
            if model is not None:
                self.models.setdefault(model, None)
            return


def _lines(
    fd: int, start: int, end: int, *, complete_only: bool = False
) -> Iterator[tuple[int, bytes]]:
    """``(offset after the line, line)`` for each line in ``[start, end)``.

    A line still open at ``end`` is yielded only when ``end`` is the end of the
    file (the last line may lack its newline); otherwise it is not consumed.
    """
    size = os.fstat(fd).st_size
    buffer = b""
    at = start
    while at < end:
        chunk = os.pread(fd, min(READ_CHUNK, end - at), at)
        if not chunk:
            break
        at += len(chunk)
        buffer += chunk
        consumed = at - len(buffer)
        cut = 0
        while (newline := buffer.find(b"\n", cut)) >= 0:
            consumed += newline + 1 - cut
            yield consumed, buffer[cut:newline]
            cut = newline + 1
        buffer = buffer[cut:]
    if buffer and at >= size and not complete_only:
        yield at, buffer


def session_info(session_id: str, path: Path) -> SessionInfo | None:
    """A session's list metadata, from a bounded head and tail of its transcript.

    Sessions run to tens of megabytes and a listing reads every one, so only
    the ends are read. The head is read line by line until the title is
    settled: the first typed prompt, or the candidate budget is spent after
    seeing a command, and never past HEAD_BYTES. A custom title found in either
    window takes precedence over an AI title. The transcript's
    first timestamp is when the session started, and its first record with a
    ``cwd`` says where and on which ``gitBranch``. The last TAIL_BYTES (more,
    up to TAIL_MAX_BYTES, while they hold no timestamp) give the last
    activity: the last complete timestamp in that window, even one in a
    record that began before it. Models are those named in the head and the
    tail, in first-use order: a model used only in the middle of a long
    session is not listed (the transcript itself shows every entry's model).
    A line is parsed only when it is a title candidate or names a model not
    seen yet. A caller listing many sessions should cache the result by the
    file's size and mtime; a change to what is derived here bumps
    `SESSION_INFO_FORMAT`.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        size = info.st_size
        scan = _InfoScan()
        head_end = 0
        last_line_time: datetime | None = None
        for end, line in _lines(fd, 0, min(size, HEAD_BYTES)):
            head_end = end
            scan.head_line(line)
            last_line_time = _time_at(line, line.rfind(b'"timestamp"')) or last_line_time
            if scan.title_settled:
                break
        last_activity = None
        window = TAIL_BYTES
        while True:
            start = max(head_end, size - window)
            data = os.pread(fd, size - start, start) if start < size else b""
            # Searched before the cut's partial line is dropped: a record puts
            # its timestamp near its end, so one record longer than the whole
            # window (a pasted image) still shows its own.
            last_activity = _time_at(data, data.rfind(b'"timestamp"'))
            if start > head_end:
                # The cut lands inside a line: drop that partial line.
                data = data[data.find(b"\n") + 1 :] if b"\n" in data else b""
            if last_activity is not None or start <= head_end or window >= TAIL_MAX_BYTES:
                break
            window *= 4
        for line in data.split(b"\n"):
            scan.model_line(line)
            scan.title_line(line)
    except OSError:
        return None
    finally:
        os.close(fd)
    profile = next(
        (
            match.group(1)
            for model in scan.models
            if (match := re.match(r"^jb(?:-[^.]+)?\.([^.]+)\.", model))
        ),
        None,
    )
    label = f"{profile.capitalize()} session" if profile else "Claude session"
    explicit = scan.custom_title or scan.ai_title
    return SessionInfo(
        session_id=session_id,
        path=path,
        title=explicit or scan.title or label,
        title_is_fallback=not bool(explicit),
        started=scan.started,
        last_activity=last_activity or last_line_time,
        models=tuple(scan.models),
        cwd=scan.cwd,
        git_branch=scan.git_branch,
    )


def _cached_info(session_id: str, path: Path, cache: SessionInfoCache | None) -> SessionInfo | None:
    if cache is None:
        return session_info(session_id, path)
    try:
        st = path.stat()
    except OSError:
        return None
    return cache.get(path, lambda: session_info(session_id, path), (st.st_size, st.st_mtime_ns))


_NOT_IN_NAME = re.compile(r"[^A-Za-z0-9]")


def project_dirname(cwd: str) -> str:
    """The `projects/` directory Claude Code keeps a session started in `cwd`
    in: every character but an ASCII letter or digit becomes `-`."""
    return _NOT_IN_NAME.sub("-", cwd)


def _dir_match(project: str, names: Collection[str]) -> bool | None:
    """True when `project` is one of `names`; False when it only extends one
    with a dash (a directory below it, or a sibling: `/r/a/b` and `/r/a-b`
    share the name `-r-a-b`); None when it is neither."""
    if project in names:
        return True
    return False if any(project.startswith(name + "-") for name in names) else None


def _below(cwd: str, cwds: Collection[str]) -> bool:
    """`cwd` is one of `cwds` or a directory below one."""
    return any(cwd == c or cwd.startswith(c.rstrip("/") + "/") for c in cwds)


def _session_files(
    config_home: Path, cwds: Collection[str] | None = None
) -> list[tuple[str, Path, bool]]:
    """Every `<sessionId>.jsonl` directly in a project directory; no links followed.

    With `cwds`, only the project directories whose name is that of one of
    `cwds` or extends it with a dash. Each file comes with whether its
    directory's name is exactly one of theirs: the dash form is ambiguous,
    and only the session's own `cwd` tells a subdirectory from a sibling."""
    try:
        projects = sorted((config_home / PROJECTS_DIRNAME).iterdir())
    except OSError:
        return []
    wanted = None if cwds is None else {project_dirname(cwd) for cwd in cwds}
    found: list[tuple[str, Path, bool]] = []
    for project in projects:
        if project.is_symlink():
            continue
        exact = True if wanted is None else _dir_match(project.name, wanted)
        if exact is None:
            continue
        try:
            names = sorted(os.listdir(project))
        except OSError:
            continue
        for name in names:
            session_id = name.removesuffix(".jsonl")
            if name.endswith(".jsonl") and SESSION_ID.fullmatch(session_id):
                if _is_regular(project / name):
                    found.append((session_id, project / name, exact))
    return found


def _wanted(info: SessionInfo, exact: bool, cwds: Collection[str] | None) -> bool:
    """A session read from a candidate directory belongs to `cwds`: by its own
    `cwd` when the transcript names one, else only from an exactly named
    directory."""
    if cwds is None:
        return True
    return _below(info.cwd, cwds) if info.cwd is not None else exact


@dataclass
class _AgentCall:
    tool: ToolCall
    result: ToolResult | None = None
    reference: SubagentRef | None = None
    launched_id: str | None = None
    background: bool = False


_ASYNC_AGENT = re.compile(
    r"^\s*Async agent launched\b[^\n]*\n\s*agentId: ([0-9A-Za-z]{1,64})(?=\s|$)"
)
_TASK_ID = re.compile(r"[0-9A-Za-z]{1,64}")
_NOTIFICATION_START = re.compile(r"\s*<task-notification>")
_NOTIFICATION_TAG = re.compile(
    r"\s*<(task-id|tool-use-id|output-file|status|summary|event)>([^<]*)</\1>"
)
_TASK_STATUSES = frozenset({"completed", "failed", "stopped", "killed"})
_ORPHAN_MARKER = "__orphan_summary"
"""Resume names the orphaned tasks plus internal scan markers (any id with this prefix)."""
_UNKNOWN_TAG = re.compile(r"\s*<([a-z][a-z-]*)>[^<]*</\1>")
_TaskStatus = Literal["completed", "failed", "stopped", "killed"]
_MONITOR_EXPIRED = "[Monitor expired"


@dataclass(frozen=True)
class _TaskNotice:
    """A `<task-notification>`: the tasks it names, its status and text.
    A Monitor event carries no status."""

    task_ids: tuple[str, ...]
    tool_use_id: str | None
    status: _TaskStatus | None
    summary: str
    event: str

    @property
    def monitor_expired(self) -> bool:
        return self.status is None and self.event.startswith(_MONITOR_EXPIRED)


def _task_notice(text: str) -> _TaskNotice | None:
    start = _NOTIFICATION_START.match(text)
    if start is None:
        return None
    tags: dict[str, list[str]] = {}
    position = start.end()
    while True:
        if tag := _NOTIFICATION_TAG.match(text, position):
            tags.setdefault(tag[1], []).append(tag[2])
            position = tag.end()
        elif unknown := _UNKNOWN_TAG.match(text, position):
            position = unknown.end()  # a tag added by a newer Claude Code
        else:
            break
    ids = [task for task in tags.get("task-id", ()) if not task.startswith(_ORPHAN_MARKER)]
    statuses = tags.get("status", [])
    if not ids or not all(_TASK_ID.fullmatch(task) for task in ids) or len(statuses) > 1:
        return None
    status: _TaskStatus | None = None
    if statuses:
        if statuses[0] not in _TASK_STATUSES:
            return None
        status = cast(_TaskStatus, statuses[0])
    call = tags.get("tool-use-id")
    return _TaskNotice(
        task_ids=tuple(ids),
        tool_use_id=call[0].strip() if call else None,
        status=status,
        summary=(tags.get("summary") or [""])[0],
        event=(tags.get("event") or [""])[0],
    )


def _task_notification(record: dict[str, object]) -> _TaskNotice | None:
    # The payload is also valid prompt text. A bare user record or an untyped
    # enqueue (also used for human prompts) cannot establish who produced it.
    kind = record.get("type")
    if kind == "user" and (
        _origin_kind(record) == "task-notification"
        or (
            record.get("promptSource") == "system"
            and record.get("turnOrigin") == "task_notification"
        )
    ):
        message = record.get("message")
        prompt = message.get("content") if isinstance(message, dict) else None
    elif kind == "attachment":
        attachment = record.get("attachment")
        if (
            not isinstance(attachment, dict)
            or attachment.get("type") != "queued_command"
            or _origin_kind(attachment) != "task-notification"
        ):
            return None
        prompt = attachment.get("prompt")
    elif (
        kind == "queue-operation"
        and record.get("operation") == "enqueue"
        and _origin_kind(record) == "task-notification"
    ):
        prompt = record.get("content")
    else:
        return None
    return _task_notice(_result_text(prompt))


# The activity layer exposes aggregate pending counts, not agent identities, so
# follow parses per-agent launch/notification records while reusing its turn-end parser.
@dataclass
class _SubagentTurn:
    last_activity: datetime | None = None
    calls: dict[str, _AgentCall] = field(default_factory=dict)
    messages: set[str] = field(default_factory=set)
    resumptions: dict[str, datetime] = field(default_factory=dict)
    completions: dict[str, datetime] = field(default_factory=dict)
    latest_user: datetime | None = None
    last_zero_pending: datetime | None = None
    last_turn_end: datetime | None = None

    def ingest(self, record: dict[str, object], offset: int) -> None:
        if (when := _timestamp(record)) is not None:
            self.last_activity = when
        if record.get("isSidechain") is True:
            return
        kind = record.get("type")
        if kind == "system":
            counts = turn_end_pending_counts(record)
            if counts is not None:
                self.last_turn_end = _timestamp(record) or self.last_turn_end
                if not counts.get("pendingBackgroundAgentCount"):
                    self.last_zero_pending = _timestamp(record) or self.last_zero_pending
        if kind in ("user", "attachment", "queue-operation") and (
            notice := _task_notification(record)
        ):
            # A status-less Monitor event never completes an agent.
            if notice.status is not None and (when := _timestamp(record)) is not None:
                for agent_id in notice.task_ids:
                    resumed = self.resumptions.get(agent_id)
                    previous = self.completions.get(agent_id)
                    if previous is None or (resumed is not None and previous < resumed <= when):
                        self.completions[agent_id] = when
            return
        if kind not in ("assistant", "user", "attachment"):
            return
        if kind == "assistant":
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list) or not any(
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and block.get("name") in ("Agent", "Task", "SendMessage")
                for block in content
            ):
                return
        for entry in _entries(record, f"@{offset}", offset if kind == "user" else -1):
            if isinstance(entry, ToolCall) and entry.name in ("Agent", "Task"):
                self.calls.setdefault(entry.call_id, _AgentCall(entry))
            elif isinstance(entry, ToolCall) and entry.name == "SendMessage":
                self.messages.add(entry.call_id)
            elif isinstance(entry, UserMessage) and (
                not entry.meta
                and entry.timestamp is not None
                and _origin_kind(record) in (None, "human")
                and (entry.image is not None or not is_meta_wrapper(entry.text))
            ):
                self.latest_user = entry.timestamp
            elif isinstance(entry, ToolResult) and (call := self.calls.get(entry.call_id)):
                call.result = entry
                outcome = record.get("toolUseResult")
                # Batched launches can omit toolUseResult altogether.
                launch = _ASYNC_AGENT.match(entry.text) if not entry.is_error else None
                call.launched_id = launch[1] if launch is not None else None
                call.background = not entry.is_error and (
                    launch is not None
                    or (isinstance(outcome, dict) and outcome.get("status") == "async_launched")
                )
            elif isinstance(entry, ToolResult) and entry.call_id in self.messages:
                outcome = record.get("toolUseResult")
                if (
                    not entry.is_error
                    and entry.timestamp is not None
                    and isinstance(outcome, dict)
                    and outcome.get("success") is True
                    and isinstance(resumed_id := outcome.get("resumedAgentId"), str)
                    and AGENT_ID.fullmatch(resumed_id)
                ):
                    self.resumptions[resumed_id] = entry.timestamp
            elif isinstance(entry, SubagentRef) and (call := self.calls.get(entry.call_id)):
                call.reference = entry


def _agent_transcript_directory(path: Path) -> Path | None:
    directory = path.with_suffix("") / "subagents"
    return None if directory.parent.is_symlink() or directory.is_symlink() else directory


def _agent_metadata(
    directory: Path,
    cache: OrderedDict[Path, tuple[tuple[int, int, int, int], dict[str, object]]],
) -> Iterator[tuple[str, dict[str, object]]]:
    """Use only IDs with a real transcript, never a tool call ID or an mtime guess."""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return
    for name in names:
        agent_id = name.removeprefix("agent-").removesuffix(".jsonl")
        if (
            f"agent-{agent_id}.jsonl" == name
            and AGENT_ID.fullmatch(agent_id)
            and _is_regular(directory / name)
        ):
            path = directory / f"agent-{agent_id}.meta.json"
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise OSError("not a regular file")
                fingerprint = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
            except OSError:
                cache.pop(path, None)
                yield agent_id, {}
                continue
            held = cache.get(path)
            if held is None or held[0] != fingerprint:
                raw = read_tail(path, limit=64 * 1024)
                held = (fingerprint, (_record(raw) if raw else None) or {})
                cache[path] = held
            cache.move_to_end(path)
            while len(cache) > 1024:
                cache.popitem(last=False)
            yield agent_id, held[1]


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


BACKGROUND_STALE_AFTER = timedelta(hours=24)


def _last_transcript_time(path: Path) -> datetime | None:
    try:
        size = path.lstat().st_size
    except OSError:
        return None
    size = min(size, 4 * 1024 * 1024)
    limit = min(size, 64 * 1024)
    while limit:
        data = read_tail(path, limit=limit)
        if data:
            for line in reversed(data.splitlines()):
                record = _record(line)
                if record is not None and (when := _timestamp(record)) is not None:
                    return when
        if limit >= size or data is None:
            break
        limit = min(size, limit * 2)
    return None


def _subagent_rows(
    turn: _SubagentTurn,
    directory: Path,
    cache: OrderedDict[Path, tuple[tuple[int, int, int, int], dict[str, object]]],
    time_cache: OrderedDict[Path, tuple[tuple[int, int, int, int], datetime | None]],
) -> tuple[SubagentActivity, ...]:
    if not turn.calls:
        return ()
    metadata = dict(_agent_metadata(directory, cache))
    by_call: dict[object, list[str]] = {}
    for agent_id, meta in metadata.items():
        if isinstance(tool_use_id := meta.get("toolUseId"), str):
            by_call.setdefault(tool_use_id, []).append(agent_id)
    rows = []
    for call_id, call in turn.calls.items():
        started = call.tool.timestamp
        if started is None or (call.result is not None and call.result.is_error):
            continue
        reference = call.reference
        explicit_id = reference.agent_id if reference else call.launched_id
        candidates = [explicit_id] if explicit_id else by_call.get(call_id, [])
        if len(candidates) != 1 or (agent_id := candidates[0]) not in metadata:
            continue
        ended = turn.completions.get(agent_id)
        resumed = turn.resumptions.get(agent_id)
        if resumed is not None and resumed > started:
            started = resumed
            if ended is not None and ended < started:
                ended = None
        elif call.result is not None and not call.background:
            ended = call.result.timestamp or ended
            if ended is None:
                continue
        if (
            ended is None
            and not call.background
            and resumed is None
            and (
                (turn.latest_user is not None and started < turn.latest_user)
                or (turn.last_turn_end is not None and started < turn.last_turn_end)
            )
        ):
            continue
        if (
            (call.background or resumed is not None)
            and ended is None
            and turn.last_zero_pending is not None
            and started <= turn.last_zero_pending
        ):
            continue  # zero proves it is no longer pending, not when or how it ended
        if ended is None and (call.background or resumed is not None):
            child = directory / f"agent-{agent_id}.jsonl"
            try:
                info = child.lstat()
                signature = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
                cached = time_cache.get(child)
                if cached is None or cached[0] != signature:
                    cached = (signature, _last_transcript_time(child))
                    time_cache[child] = cached
                time_cache.move_to_end(child)
                while len(time_cache) > 1024:
                    time_cache.popitem(last=False)
                last_activity = cached[1]
            except OSError:
                time_cache.pop(child, None)
                last_activity = None
            last_activity = last_activity or turn.last_activity
            if resumed is not None and (last_activity is None or resumed > last_activity):
                last_activity = resumed
            if (
                last_activity is not None
                and datetime.now(UTC) - last_activity > BACKGROUND_STALE_AFTER
            ):
                continue
        if ended is not None and turn.latest_user is not None and ended <= turn.latest_user:
            continue
        meta = metadata[agent_id]
        rows.append(
            SubagentActivity(
                agent_id=agent_id,
                agent_type=_string(call.tool.input.get("subagent_type"))
                or _string(meta.get("agentType"))
                or (reference.agent_type if reference else None)
                or "general-purpose",
                description=_string(call.tool.input.get("description"))
                or _string(meta.get("description"))
                or (reference.description if reference else None)
                or "",
                started_at=started,
                ended_at=ended,
            )
        )
    return tuple(sorted(rows, key=lambda row: row.ended_at is not None))


_SHELL_TOOLS = ("Bash", "Monitor")
_STOP_TOOLS = ("TaskStop", "KillShell")  # KillShell is the legacy name
_SUMMARY_EXIT = re.compile(r"\bexit code (\d{1,3})\b|\(exit (\d{1,3})\)")
_RESULT_EXIT = re.compile(r"\A\s*Exit code (\d{1,3})\b")


@dataclass
class _Shell:
    tool_use_id: str
    kind: ShellKind
    description: str
    command: str
    started_at: datetime
    task_id: str | None = None
    answered: bool = False
    """Its tool result arrived (started in the background, or finished)."""
    ended_at: datetime | None = None
    outcome: ShellOutcome | None = None
    exit_code: int | None = None
    deadline: datetime | None = None
    """When a non-persistent monitor times out; set only from its start result."""

    def end(self, when: datetime, outcome: ShellOutcome, exit_code: int | None = None) -> None:
        if self.ended_at is None:  # the first end wins over a repeated notification
            self.ended_at, self.outcome, self.exit_code = when, outcome, exit_code


def _exit_code(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    if match is None:
        return None
    return int(next(group for group in match.groups() if group is not None))


@dataclass
class _ShellTurn:
    """Shell starts, results, stops and completions of one main transcript."""

    last_activity: datetime | None = None
    shells: dict[str, _Shell] = field(default_factory=dict)
    by_task: dict[str, str] = field(default_factory=dict)
    stops: dict[str, str] = field(default_factory=dict)
    latest_user: datetime | None = None
    last_turn_end: datetime | None = None

    def ingest(self, record: dict[str, object], offset: int) -> None:
        when = _timestamp(record)
        if when is not None:
            self.last_activity = when
        if record.get("isSidechain") is True:
            return
        kind = record.get("type")
        if kind == "system" and record.get("subtype") == "turn_duration":
            self.last_turn_end = when or self.last_turn_end
            return
        if kind in ("user", "attachment", "queue-operation") and (
            notice := _task_notification(record)
        ):
            if when is not None:
                for task in notice.task_ids:
                    self._complete(notice, task, when)
            return
        if kind == "assistant":
            self._calls(record, when)
        elif kind == "user":
            self._results(record, offset)

    def _complete(self, notice: _TaskNotice, task: str, when: datetime) -> None:
        shell = self.shells.get(self.by_task.get(task, ""))
        call = notice.tool_use_id
        if shell is None and call is not None and len(notice.task_ids) == 1:
            # Only a shell call whose task id is not known otherwise; an Agent
            # call is never in `shells`.
            candidate = self.shells.get(call)
            if candidate is not None and candidate.task_id in (None, task):
                shell = candidate
        if shell is None:
            return
        status = notice.status
        if status is None and not (shell.kind == "monitor" and notice.monitor_expired):
            return  # an ordinary Monitor event, or expiry text naming no monitor
        outcome: ShellOutcome = (
            "failed"
            if status == "failed"
            else "killed"
            if status in ("killed", "stopped")
            else "ended"
            if shell.kind == "monitor"
            else "completed"
        )
        shell.end(when, outcome, _exit_code(_SUMMARY_EXIT, notice.summary))

    def _calls(self, record: dict[str, object], when: datetime | None) -> None:
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list) or when is None:
            return
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name, call_id, tool_input = block.get("name"), block.get("id"), block.get("input")
            if not isinstance(call_id, str) or not isinstance(tool_input, dict):
                continue
            if name in _SHELL_TOOLS:
                self.shells.setdefault(
                    call_id,
                    _Shell(
                        tool_use_id=call_id,
                        kind="monitor"
                        if name == "Monitor"
                        else "background"
                        if tool_input.get("run_in_background") is True
                        else "foreground",
                        description=_string(tool_input.get("description")),
                        command=_string(tool_input.get("command")),
                        started_at=when,
                    ),
                )
            elif name in _STOP_TOOLS:
                target = tool_input.get("task_id") or tool_input.get("shell_id")
                if isinstance(target, str):
                    self.stops[call_id] = target

    def _results(self, record: dict[str, object], offset: int) -> None:
        for entry in _entries(record, f"@{offset}", offset):
            if isinstance(entry, ToolResult):
                if shell := self.shells.get(entry.call_id):
                    self._answer(shell, entry, record.get("toolUseResult"))
                elif (target := self.stops.get(entry.call_id)) is not None:
                    stopped = self.shells.get(self.by_task.get(target, ""))
                    if stopped is not None and not entry.is_error and entry.timestamp is not None:
                        stopped.end(entry.timestamp, "killed")
            elif isinstance(entry, UserMessage) and (
                not entry.meta
                and entry.timestamp is not None
                and _origin_kind(record) in (None, "human")
                and (entry.image is not None or not is_meta_wrapper(entry.text))
            ):
                self.latest_user = entry.timestamp

    def _answer(self, shell: _Shell, result: ToolResult, outcome: object) -> None:
        if shell.answered:
            return
        shell.answered = True
        when = result.timestamp or shell.started_at
        if result.is_error:
            shell.end(when, "failed", _exit_code(_RESULT_EXIT, result.text))
            return
        details = outcome if isinstance(outcome, dict) else {}
        task = details.get("taskId" if shell.kind == "monitor" else "backgroundTaskId")
        if isinstance(task, str) and _TASK_ID.fullmatch(task):
            shell.task_id = task
            self.by_task[task] = shell.tool_use_id
            if shell.kind == "foreground":
                shell.kind = "background"  # moved to the background on its timeout
            timeout = details.get("timeoutMs")
            if (
                shell.kind == "monitor"
                and details.get("persistent") is False
                and isinstance(timeout, int)
                and not isinstance(timeout, bool)
                and timeout > 0
            ):
                shell.deadline = shell.started_at + timedelta(milliseconds=timeout)
            return
        shell.end(when, "killed" if details.get("interrupted") is True else "completed")


def _shell_rows(turn: _ShellTurn) -> tuple[ShellActivity, ...]:
    now = datetime.now(UTC)
    stale = turn.last_activity is not None and now - turn.last_activity > BACKGROUND_STALE_AFTER
    rows = []
    for shell in turn.shells.values():
        ended_at, outcome = shell.ended_at, shell.outcome
        if shell.deadline is not None and now >= shell.deadline:
            shell.end(shell.deadline, "ended")  # the first end wins over a later expiry notice
            ended_at, outcome = shell.ended_at, shell.outcome
        if ended_at is None:
            if stale:
                continue
            if not shell.answered and any(
                boundary is not None and shell.started_at < boundary
                for boundary in (turn.latest_user, turn.last_turn_end)
            ):
                continue  # interrupted before its result: nothing runs any more
        elif turn.latest_user is not None and ended_at <= turn.latest_user:
            continue
        rows.append(
            ShellActivity(
                task_id=shell.task_id or shell.tool_use_id,
                tool_use_id=shell.tool_use_id,
                kind=shell.kind,
                description=shell.description,
                command=shell.command,
                started_at=shell.started_at,
                ended_at=ended_at,
                outcome=outcome,
                exit_code=shell.exit_code,
            )
        )
    return tuple(sorted(rows, key=lambda row: (row.ended_at is not None, row.started_at)))


_MCP_TASK = re.compile(
    r"moved to the background as task ([\x21-\x7e]{1,128}?)\.?(?=\s|$)"
    r"|started server-side task ([\x21-\x7e]{1,128}?)(?=[.,]?(?:\s|$))"
)
"""How Claude Code 2.1.358 words an MCP call that goes on without its turn."""


@dataclass
class _OtherTasks:
    """Work a main transcript says was launched that is no shell and no local subagent.

    Read from the strings of Claude Code 2.1.358 (`remote_launched`,
    `teammate_spawned`, the MCP texts), never from a live session: an unknown
    launch status counts too, and only a final notification ends an entry.
    """

    calls: dict[str, str] = field(default_factory=dict)
    running: dict[str, tuple[str, frozenset[str]]] = field(default_factory=dict)

    def ingest(self, record: dict[str, object], offset: int) -> None:
        if record.get("isSidechain") is True:
            return
        kind = record.get("type")
        if kind in ("user", "attachment", "queue-operation") and (
            notice := _task_notification(record)
        ):
            if notice.status is not None:
                for call, (_, names) in list(self.running.items()):
                    if call == notice.tool_use_id or names.intersection(notice.task_ids):
                        del self.running[call]
            return
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if kind == "assistant" and block.get("type") == "tool_use":
                self.calls[_string(block.get("id"))] = _string(block.get("name"))
            elif kind == "user" and block.get("type") == "tool_result":
                call = _string(block.get("tool_use_id"))
                self._answer(call, self.calls.pop(call, ""), block, record.get("toolUseResult"))

    def _answer(self, call: str, tool: str, block: dict[str, object], outcome: object) -> None:
        if block.get("is_error") is True:
            return
        if tool.startswith("mcp__"):
            if match := _MCP_TASK.search(_result_text(block.get("content"))):
                self.running[call] = ("MCP task", frozenset({match[1] or match[2]}))
            return
        details = outcome if isinstance(outcome, dict) else {}
        status = _string(details.get("status"))
        if not status.endswith(("_launched", "_spawned")) or (
            # A local subagent or workflow: the turn end counts those.
            status == "async_launched" and tool in ("Agent", "Task", "Workflow")
        ):
            return
        what = "remote task" if status == "remote_launched" else f"unrecognised task ({status})"
        names = frozenset(v for k, v in details.items() if k.endswith(("Id", "_id")) and v)
        self.running[call] = (what, frozenset(n for n in names if isinstance(n, str)))


class ScanError(Exception):
    """A transcript could not be scanned: what runs beside the prompt is unknown."""


class _Scanned(Protocol):
    def ingest(self, record: dict[str, object], offset: int) -> None: ...


def _scan[S: _Scanned](
    path: Path,
    scans: OrderedDict[Path, tuple[os.stat_result, int, S]],
    fresh: Callable[[], S],
) -> S | None:
    """Feed what `path` gained since the cached scan into its state; the
    caller holds the lock guarding `scans`. None when the file is unreadable."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        offset, state = 0, fresh()
        if cached := scans.get(path):
            previous, previous_end, held = cached
            if (info.st_dev, info.st_ino) == (previous.st_dev, previous.st_ino) and (
                info.st_size > previous.st_size
                or (info.st_size == previous.st_size and info.st_mtime_ns == previous.st_mtime_ns)
            ):
                offset, state = previous_end, held
        for end, line in _lines(fd, offset, info.st_size, complete_only=True):
            if (record := _record(line)) is not None:
                state.ingest(record, offset)
            offset = end
        scans[path] = (info, offset, state)
        scans.move_to_end(path)
        while len(scans) > 16:
            scans.popitem(last=False)
        return state
    except OSError:
        scans.pop(path, None)
        return None
    finally:
        os.close(fd)


class ClaudeSource:
    """`TranscriptSource` for Claude Code."""

    name = "claude"

    def __init__(self) -> None:
        self._queue_cache: _QueueCache = OrderedDict()
        self._queue_lock = threading.Lock()
        self._subagent_scans: OrderedDict[Path, tuple[os.stat_result, int, _SubagentTurn]] = (
            OrderedDict()
        )
        self._subagent_lock = threading.Lock()
        self._shell_scans: OrderedDict[Path, tuple[os.stat_result, int, _ShellTurn]] = OrderedDict()
        self._shell_lock = threading.Lock()
        self._other_scans: OrderedDict[Path, tuple[os.stat_result, int, _OtherTasks]] = (
            OrderedDict()
        )
        self._other_lock = threading.Lock()
        self._metadata_cache: OrderedDict[
            Path, tuple[tuple[int, int, int, int], dict[str, object]]
        ] = OrderedDict()
        self._time_cache: OrderedDict[Path, tuple[tuple[int, int, int, int], datetime | None]] = (
            OrderedDict()
        )

    def subagent_activity(self, path: Path) -> tuple[SubagentActivity, ...]:
        directory = _agent_transcript_directory(path)
        if directory is None or not directory.is_dir():
            return ()
        with self._subagent_lock:
            turn = _scan(path, self._subagent_scans, _SubagentTurn)
            if turn is None:
                return ()
            return _subagent_rows(turn, directory, self._metadata_cache, self._time_cache)

    def shell_activity(self, path: Path, *, strict: bool = False) -> tuple[ShellActivity, ...]:
        """An unreadable transcript shows no shells, unless `strict` raises `ScanError`."""
        # Unlike subagents, shells need no `<session>/subagents/` directory.
        with self._shell_lock:
            turn = _scan(path, self._shell_scans, _ShellTurn)
            if turn is None and strict:
                raise ScanError(path)
            return () if turn is None else _shell_rows(turn)

    def shell_task_ids(self, path: Path, *, strict: bool = False) -> frozenset[str]:
        """Every background command and Monitor on record there, running or not.

        `strict` as for `shell_activity`.
        """
        with self._shell_lock:
            turn = _scan(path, self._shell_scans, _ShellTurn)
            if turn is None and strict:
                raise ScanError(path)
            return frozenset() if turn is None else frozenset(turn.by_task)

    def other_tasks(self, path: Path, *, strict: bool = False) -> tuple[str, ...]:
        """What else still runs that this main transcript launched, e.g. ``remote task``.

        `strict` as for `shell_activity`.
        """
        with self._other_lock:
            turn = _scan(path, self._other_scans, _OtherTasks)
            if turn is None and strict:
                raise ScanError(path)
            return () if turn is None else tuple(what for what, _ in turn.running.values())

    def locate(self, config_home: Path, session_id: str) -> SessionFiles | None:
        paths = locate(config_home, session_id)
        if paths is None:
            return None
        subagents: dict[str, Path] = {}
        directory = _subagents_dir(config_home, session_id)
        try:
            names = sorted(os.listdir(directory)) if directory is not None else []
        except OSError:
            names = []
        for name in names:
            agent_id = name.removeprefix("agent-").removesuffix(".jsonl")
            if f"agent-{agent_id}.jsonl" == name and AGENT_ID.fullmatch(agent_id):
                candidate = paths.subagents / name
                if _is_regular(candidate):
                    subagents[agent_id] = candidate
        return SessionFiles(paths.transcript, subagents)

    def list_sessions(
        self,
        config_home: Path,
        cache: SessionInfoCache | None = None,
        cwds: Collection[str] | None = None,
    ) -> list[SessionInfo]:
        sessions = [
            info
            for session_id, path, exact in _session_files(config_home, cwds)
            if (info := _cached_info(session_id, path, cache)) is not None
            and _wanted(info, exact, cwds)
        ]
        oldest = datetime.min.replace(tzinfo=UTC)
        return sorted(sessions, key=lambda s: s.last_activity or oldest, reverse=True)

    def session_info(
        self, session_id: str, path: Path, cache: SessionInfoCache | None = None
    ) -> SessionInfo | None:
        return _cached_info(session_id, path, cache)

    def subagent_transcript(self, config_home: Path, session_id: str, agent_id: str) -> Path | None:
        if AGENT_ID.fullmatch(agent_id) is None:
            return None
        directory = _subagents_dir(config_home, session_id)
        if directory is None:
            return None
        candidate = directory / f"agent-{agent_id}.jsonl"
        return candidate if _is_regular(candidate) else None

    def read(self, path: Path) -> ReadResult:
        return self.read_from(path, 0)

    def read_from(self, path: Path, offset: int) -> ReadResult:
        with self._queue_lock:
            return self._read_from(path, offset)

    def _read_from(self, path: Path, offset: int) -> ReadResult:
        read = _read_bytes(path, offset, self._queue_cache)
        if read is None:
            return ReadResult((), offset, offset)
        offset, data, history, state, info = read
        complete = data[: data.rfind(b"\n") + 1]
        end = offset + len(complete)
        if offset and state is None and not history:
            return ReadResult(tuple(_parse(complete, offset)), end, offset)
        if state is None:
            state = _queue_state(history, offset) if offset else _QueueState()
        previous = _visible_queue(state)
        state = _queue_state(complete, end, state, offset)
        pending = _visible_queue(state)
        key = (path, info.st_dev, info.st_ino, end)
        self._queue_cache[key] = (info.st_size, info.st_mtime_ns, state)
        self._queue_cache.move_to_end(key)
        while len(self._queue_cache) > 64:
            self._queue_cache.popitem(last=False)
        current_ids = {item.id for item in pending}
        removed = [replace(item, removed=True) for item in previous if item.id not in current_ids]
        entries = _parse(complete, offset)
        entries.extend(removed)
        entries.extend(pending)
        return ReadResult(tuple(entries), end, offset)


register(ClaudeSource(), "claude-jb")
