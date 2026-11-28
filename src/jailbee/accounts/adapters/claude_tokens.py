"""Incremental, session-scoped Claude transcript usage accounting."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from jailbee.accounts.models import ActivityPaths

READ_BYTES = 64 * 1024
MAX_LINE_BYTES = 256 * 1024
# Usage records beyond this per-line bound are skipped through their newline;
# the complete initial file scan and subsequent append offsets remain intact.
# Skipping potentially valid usage makes totals unknown until the file resets.


@dataclass
class _File:
    identity: tuple[int, int]
    offset: int = 0
    mtime_ns: int = 0
    pending: bytearray = field(default_factory=bytearray)
    discarding: bool = False
    incomplete: bool = False
    messages: dict[str, tuple[int, int]] = field(default_factory=dict)
    fresh: int = 0
    cached: int = 0


class TokenReader:
    def __init__(self) -> None:
        self._files: dict[Path, _File] = {}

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
                    if not state.discarding:
                        if len(state.pending) + len(part) > MAX_LINE_BYTES:
                            state.pending.clear()
                            state.discarding = True
                            state.incomplete = True
                        else:
                            state.pending.extend(part)
                    if complete:
                        if not state.discarding:
                            self._record(state, state.pending, subagent=directory is not None)
                        state.pending.clear()
                        state.discarding = False
        except OSError:
            self._files.pop(path, None)
        finally:
            os.close(fd)

    @staticmethod
    def _record(state: _File, line: bytes | bytearray, *, subagent: bool) -> None:
        try:
            record = json.loads(line)
            if (
                not isinstance(record, dict)
                or record.get("type") != "assistant"
                or (record.get("isSidechain") and not subagent)
            ):
                return
            message = record.get("message")
            if (
                not isinstance(message, dict)
                or not isinstance(message.get("id"), str)
                or not message["id"]
            ):
                return
            usage = message.get("usage")
            if not isinstance(usage, dict):
                return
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
                    return
                values.append(value)
            fresh, cached = sum(values[:3]), values[3]
            previous_fresh, previous_cached = state.messages.get(message["id"], (0, 0))
            state.fresh += fresh - previous_fresh
            state.cached += cached - previous_cached
            state.messages[message["id"]] = (fresh, cached)
        except (ValueError, RecursionError, TypeError):
            return
