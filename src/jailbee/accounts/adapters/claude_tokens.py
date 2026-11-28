"""Incremental, session-scoped Claude transcript usage accounting."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from jailbee.accounts.models import ActivityPaths


@dataclass
class _File:
    identity: tuple[int, int]
    offset: int = 0
    mtime_ns: int = 0
    pending: bytes = b""
    messages: dict[str, tuple[int, int]] = field(default_factory=dict)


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
        values = [value for state in self._files.values() for value in state.messages.values()]
        return (sum(v[0] for v in values), sum(v[1] for v in values)) if values else (None, None)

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
                chunk = os.read(fd, min(65536, info.st_size - state.offset))
                if not chunk:
                    break
                state.offset += len(chunk)
                lines = (state.pending + chunk).split(b"\n")
                state.pending = lines.pop()
                for line in lines:
                    self._record(state, line, subagent=directory is not None)
        except OSError:
            self._files.pop(path, None)
        finally:
            os.close(fd)

    @staticmethod
    def _record(state: _File, line: bytes, *, subagent: bool) -> None:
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
            state.messages[message["id"]] = (sum(values[:3]), values[3])
        except (ValueError, RecursionError, TypeError):
            return
