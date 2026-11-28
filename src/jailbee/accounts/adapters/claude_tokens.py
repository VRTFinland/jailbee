"""Incremental, session-scoped Claude transcript usage accounting."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from jailbee.accounts.adapters.claude_activity import SYNTHETIC_MODEL
from jailbee.accounts.models import ActivityPaths

READ_BYTES = 64 * 1024
MAX_LINE_BYTES = 256 * 1024
HEAD_BYTES = 4 * 1024
TAIL_BYTES = 16 * 1024
# Large message content is discarded, but Claude's metadata before and after it
# is retained. Escaped JSON-looking text in content must never become metadata.
_KEY = re.compile(r'(?<!\\)"(type|id|usage|isSidechain|model|isApiErrorMessage)"\s*:\s*')


@dataclass
class _File:
    identity: tuple[int, int]
    offset: int = 0
    mtime_ns: int = 0
    pending: bytearray = field(default_factory=bytearray)
    oversized: bool = False
    head: bytes = b""
    incomplete: bool = False
    messages: dict[str, tuple[int, int]] = field(default_factory=dict)
    fresh: int = 0
    cached: int = 0
    context_tokens: int | None = None


class TokenReader:
    def __init__(self) -> None:
        self._files: dict[Path, _File] = {}

    def context_tokens(self, paths: ActivityPaths) -> int | None:
        """Latest real main-session context from the last incremental read."""
        state = self._files.get(paths.transcript)
        return state.context_tokens if state else None

    def read(self, paths: ActivityPaths) -> tuple[int | None, int | None]:
        active = {paths.transcript}
        # Open each untrusted subdirectory separately, without following links.
        try:
            parent = os.open(paths.subagents.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                directory = os.open(
                    paths.subagents.name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=parent,
                )
                try:
                    for name in os.listdir(directory):
                        if name.startswith("agent-") and name.endswith(".jsonl"):
                            path = paths.subagents / name
                            active.add(path)
                            self._read_file(path, directory, name)
                finally:
                    os.close(directory)
            finally:
                os.close(parent)
        except OSError:
            pass
        self._read_file(paths.transcript)
        self._files = {path: state for path, state in self._files.items() if path in active}
        if any(state.incomplete for state in self._files.values()):
            return None, None
        known = [state for state in self._files.values() if state.messages]
        return (
            (sum(state.fresh for state in known), sum(state.cached for state in known))
            if known
            else (None, None)
        )

    def _read_file(self, path: Path, directory: int | None = None, name: str | None = None) -> None:
        try:
            fd = os.open(
                name if name is not None else path,
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=directory,
            )
        except OSError:
            self._files.pop(path, None)
            return
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                self._files.pop(path, None)
                return
            state = self._files.get(path)
            identity = (info.st_dev, info.st_ino)
            if (
                state is None
                or state.identity != identity
                or info.st_size < state.offset
                or (info.st_size == state.offset and state.mtime_ns != info.st_mtime_ns)
            ):
                state = _File(identity)
                self._files[path] = state
            state.mtime_ns = info.st_mtime_ns
            os.lseek(fd, state.offset, os.SEEK_SET)
            while state.offset < info.st_size:
                chunk = os.read(fd, min(READ_BYTES, info.st_size - state.offset))
                if not chunk:
                    break
                state.offset += len(chunk)
                parts = chunk.split(b"\n")
                for index, part in enumerate(parts):
                    complete = index < len(parts) - 1
                    if not state.oversized and len(state.pending) + len(part) > MAX_LINE_BYTES:
                        state.head = bytes(state.pending[:HEAD_BYTES])
                        state.oversized = True
                    state.pending.extend(part)
                    if state.oversized:
                        del state.pending[:-TAIL_BYTES]
                    if complete:
                        if state.oversized:
                            self._large_record(state, subagent=directory is not None)
                        else:
                            self._record(state, state.pending, subagent=directory is not None)
                        state.pending.clear()
                        state.head = b""
                        state.oversized = False
        except OSError:
            self._files.pop(path, None)
        finally:
            os.close(fd)

    @staticmethod
    def _large_record(state: _File, *, subagent: bool) -> None:
        decoder = json.JSONDecoder()

        def fields(data: bytes | bytearray, *, reverse: bool = False) -> dict[str, object]:
            text = data.decode("utf-8", errors="replace")
            matches = {match.start(): match for match in _KEY.finditer(text)}
            found: dict[str, object] = {}
            depth, quoted = 0, False
            positions = range(len(text) - 1, -1, -1) if reverse else range(len(text))
            # The head starts at the root; the tail ends at it. Walking inwards
            # recovers nesting without needing the discarded string content.
            for index in positions:
                char = text[index]
                if char == '"':
                    before = index - 1
                    while before >= 0 and text[before] == "\\":
                        before -= 1
                    if (index - before - 1) % 2 == 0:
                        quoted = not quoted
                if not quoted and char in "{}[]":
                    depth += (1 if char in "}]" else -1) if reverse else (1 if char in "{[" else -1)
                match = matches.get(index)
                if match is None:
                    continue
                expected = 1 if match[1] in ("type", "isSidechain", "isApiErrorMessage") else 2
                if depth != expected or (match[1] in found and not reverse):
                    continue
                try:
                    value, _ = decoder.raw_decode(text, match.end())
                    found[match[1]] = value
                except (ValueError, RecursionError):
                    continue
            return found

        head, tail = fields(state.head), fields(state.pending, reverse=True)
        kind = tail.get("type", head.get("type"))
        if kind is not None and kind != "assistant":
            return
        if head.get("isSidechain") and not subagent:
            return
        mid, usage = head.get("id"), tail.get("usage")
        if kind != "assistant" or not isinstance(mid, str) or not isinstance(usage, dict):
            state.incomplete = True
            return
        record = {
            "type": "assistant",
            "isApiErrorMessage": tail.get("isApiErrorMessage", head.get("isApiErrorMessage")),
            "message": {"id": mid, "usage": usage, "model": head.get("model")},
        }
        if not TokenReader._record(state, json.dumps(record).encode(), subagent=subagent):
            state.incomplete = True

    @staticmethod
    def _record(state: _File, line: bytes | bytearray, *, subagent: bool) -> bool:
        try:
            record = json.loads(line)
            if (
                not isinstance(record, dict)
                or record.get("type") != "assistant"
                or (record.get("isSidechain") and not subagent)
            ):
                return False
            message = record.get("message")
            if (
                not isinstance(message, dict)
                or not isinstance(message.get("id"), str)
                or not message["id"]
            ):
                return False
            usage = message.get("usage")
            if not isinstance(usage, dict):
                return False
            keys = (
                "input_tokens",
                "cache_creation_input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
            )
            values: list[int] = []
            for key in keys:
                value = usage.get(key)
                if type(value) is not int or value < 0:
                    return False
                values.append(value)
            if (
                not subagent
                and record.get("isApiErrorMessage") is not True
                and message.get("model") != SYNTHETIC_MODEL
            ):
                state.context_tokens = values[0] + values[1] + values[3]
            fresh, cached = sum(values[:3]), values[3]
            previous_fresh, previous_cached = state.messages.get(message["id"], (0, 0))
            state.fresh += fresh - previous_fresh
            state.cached += cached - previous_cached
            state.messages[message["id"]] = (fresh, cached)
            return True
        except (ValueError, RecursionError, TypeError):
            return False
