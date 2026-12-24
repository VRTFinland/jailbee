"""Commands that Claude Code ran by itself, without a model turn, as its transcript shows them.

Such a command (`/model`, `/context`) is known by its records, not by its name: the command
and an output linked to it. A command that prompts the model has no such output, and its
own turn follows. Seen on Claude Code 2.1.353 to 2.1.358.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from jailbee.accounts.adapters.claude_activity import record_kind, record_time, user_content

CAVEAT = "<local-command-caveat>"
COMMAND = "<command-name>"
OUTPUTS = ("<local-command-stdout>", "<local-command-stderr>")

_COMMAND = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_TAGS = re.compile(r"</?local-command-\w+>|\x1b\[[0-9;]*m")


def local_text(record: dict[str, Any]) -> str | None:
    """The text of a record that can belong to a local command."""
    if record_kind(record) == "system/local_command":
        content = record.get("content")
        return content if isinstance(content, str) else None
    return user_content(record)


@dataclass(frozen=True)
class LocalCommand:
    """A command and the output that ended it; both are always written together."""

    record: dict[str, Any]
    output: dict[str, Any]

    @property
    def at(self) -> datetime | None:
        return record_time(self.record, None)

    @property
    def line(self) -> tuple[str, str]:
        """The command's name and its arguments."""
        text = local_text(self.record) or ""
        name, arguments = _COMMAND.search(text), _ARGS.search(text)
        return name[1].strip() if name else "", arguments[1].strip() if arguments else ""

    @property
    def said(self) -> str:
        return _TAGS.sub("", local_text(self.output) or "").strip()

    @property
    def refused(self) -> bool:
        """Whether a `/compact` ended like this without a compaction.

        Seen for "Not enough messages to compact", a cancelled one and an API error. The
        output of a completed one is a `user` record behind the boundary.
        """
        return record_kind(self.output) == "system/local_command"


def local_commands(records: Sequence[dict[str, Any]]) -> tuple[dict[int, LocalCommand], bool]:
    """The finished local commands by the position of their output; whether one has none yet."""
    open_: dict[object, dict[str, Any]] = {}
    found: dict[int, LocalCommand] = {}
    for position, record in enumerate(records):
        text = local_text(record)
        if text is None:
            continue
        if text.startswith(COMMAND) and isinstance(record.get("uuid"), str):
            open_[record["uuid"]] = record
        elif text.startswith(OUTPUTS):
            command = open_.pop(record.get("parentUuid"), None)
            if command is not None:
                found[position] = LocalCommand(command, record)
    return found, bool(open_)


@dataclass
class _Queued:
    at: datetime | None
    # Ordinary input. Otherwise it may be a command: the text is missing or starts with "/".
    prompt: bool
    taken: bool = False


class QueuedInput:
    """Input that was queued behind the last turn end, until its own records show what it was."""

    def __init__(self) -> None:
        self._items: list[_Queued] = []
        self.taken_back = False

    def follow(self, record: dict[str, Any]) -> None:
        operation, text = record.get("operation"), record.get("content")
        if operation == "enqueue":
            prompt = isinstance(text, str) and not text.startswith("/")
            self._items.append(_Queued(record_time(record, None), prompt))
        elif operation == "dequeue":
            item = next((item for item in self._items if not item.taken), None)
            if item is not None:
                item.taken = True
        elif operation == "popAll":
            # Back in the input box, where the user may still edit and send it.
            kept = [item for item in self._items if item.taken]
            self.taken_back = self.taken_back or len(kept) < len(self._items)
            self._items = kept

    def settle(self, command: LocalCommand) -> None:
        """A local command ran: that was the first input taken from the queue, if it is newer."""
        if (at := command.at) is None:
            return
        for item in self._items:
            if item.taken and not item.prompt and item.at is not None and item.at <= at:
                self._items.remove(item)
                return

    @property
    def prompted(self) -> bool:
        return any(item.prompt for item in self._items)

    @property
    def unclear(self) -> str | None:
        if any(not item.prompt for item in self._items):
            return "unidentified input was queued"
        return "queued input was taken back for editing" if self.taken_back else None


def without_local_commands(raw: bytes) -> bytes:
    """`raw` without the local commands that ran during or after the last compaction.

    They leave the session at rest, but hide its turn end or the finished compaction from
    the parsers of a safe prompt. Only complete ones go, and their queue records only
    when nothing else was queued. Without a compaction behind the last turn end, `raw`
    stays as it is.
    """
    lines = raw.splitlines(keepends=True)
    start = 0
    for position in range(len(lines) - 1, -1, -1):
        if b"turn_duration" in lines[position]:
            record = _parsed(lines[position])
            if (
                record_kind(record) == "system/turn_duration"
                and record.get("isSidechain") is not True
            ):
                start = position + 1
                break
    if not any(b"compact_boundary" in line for line in lines[start:]):
        return raw
    records = [_parsed(line) for line in lines[start:]]
    commands, _ = local_commands(records)
    queue = QueuedInput()
    summaries = {r.get("uuid") for r in records if r.get("isCompactSummary") is True}
    caveats = {
        r.get("uuid"): r
        for r in records
        if r.get("isMeta") is True and (local_text(r) or "").startswith(CAVEAT)
    }
    dropped: set[object] = set()
    outputs: set[object] = set()
    for position, record in enumerate(records):
        if record.get("type") == "queue-operation":
            queue.follow(record)
        elif (command := commands.get(position)) is not None:
            queue.settle(command)
            caveat = caveats.get(command.record.get("parentUuid"))
            if caveat is not None:
                if caveat.get("parentUuid") in summaries:
                    continue  # The compaction's own command.
                dropped.add(caveat.get("uuid"))
            dropped |= {command.record.get("uuid"), record.get("uuid")}
            outputs.add(record.get("uuid"))
    settled = not queue.prompted and queue.unclear is None

    def goes(record: dict[str, Any]) -> bool:
        if record.get("type") == "queue-operation":
            return settled
        if record.get("type") == "file-history-snapshot":
            return record.get("messageId") in dropped
        # What a command adds for the model's next turn, e.g. the usage that `/context` shows.
        added = record.get("isMeta") is True and record.get("parentUuid") in outputs
        return (record.get("uuid") is not None and record.get("uuid") in dropped) or (
            added and record.get("uuid") not in caveats
        )

    kept = [line for line, r in zip(lines[start:], records, strict=True) if not goes(r)]
    return b"".join([*lines[:start], *kept])


def _parsed(line: bytes) -> dict[str, Any]:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return record if isinstance(record, dict) else {}
