"""Transcript records of one turn, shaped like those Claude Code 2.1.353 writes."""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

type Record = dict[str, Any]

_ids = itertools.count(1)


class Turn:
    """Builds the records of one session, each with its own id and the given time."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id

    def _linked(self, kind: str, at: datetime, **fields: object) -> Record:
        return {
            "parentUuid": None,
            "isSidechain": False,
            "type": kind,
            "uuid": f"made-{next(_ids)}",  # Recorded sessions use `row-N`.
            "timestamp": at.isoformat(),
            "sessionId": self.session_id,
            "version": "2.1.353",
            "userType": "external",
            "entrypoint": "cli",
            **fields,
        }

    def assistant(self, at: datetime, *blocks: Record) -> Record:
        message = {
            "id": f"msg_{next(_ids)}",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": list(blocks),
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        return self._linked("assistant", at, message=message)

    def text(self, at: datetime, text: str = "Checkpoint sent.") -> Record:
        return self.assistant(at, {"type": "text", "text": text})

    def bash(self, at: datetime, command: str, call: str) -> Record:
        block = {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}
        return self.assistant(at, block)

    def started(self, at: datetime, command: str, call: str) -> Record:
        return {
            "type": "call-started",
            "sessionId": self.session_id,
            "timestamp": at.isoformat(),
            "toolUseId": call,
            "name": "Bash",
            "input": {"command": command},
        }

    def result(self, at: datetime, call: str, content: str = "ok") -> Record:
        block = {
            "tool_use_id": call,
            "type": "tool_result",
            "content": content,
            "is_error": False,
        }
        return self._linked("user", at, message={"role": "user", "content": [block]})

    def user(self, at: datetime, text: str) -> Record:
        return self._linked("user", at, message={"role": "user", "content": text})

    def local_command(
        self,
        at: datetime,
        name: str,
        output: str = "ok",
        *,
        stream: str = "stdout",
        refused: bool = False,
        queued: bool = False,
    ) -> list[Record]:
        """A command that starts no model turn, as 2.1.358 writes it.

        `refused` is for a `/compact` without a compaction, `queued` for a command from
        the queue: both have an output of another record type.
        """
        version = "2.1.358"
        name, _, args = name.partition(" ")
        command = (
            f"<command-name>{name}</command-name>\n            "
            f"<command-message>{name[1:]}</command-message>\n            "
            f"<command-args>{args}</command-args>"
        )
        said = f"<local-command-{stream}>{output}</local-command-{stream}>"

        def system(text: str, parent: object = None) -> Record:
            record = self.system(at, "local_command", content=text)
            return {**record, "version": version, "parentUuid": parent}

        if queued:
            typed = system(command)
            return [typed, system(said, typed["uuid"])]
        caveat = "<local-command-caveat>[redacted]</local-command-caveat>"
        before = {**self.user(at, caveat), "isMeta": True, "version": version}
        typed = {**self.user(at, command), "version": version, "parentUuid": before["uuid"]}
        answer = (
            system(said, typed["uuid"])
            if refused
            else {**self.user(at, said), "version": version, "parentUuid": typed["uuid"]}
        )
        snapshot = {
            "type": "file-history-snapshot",
            "messageId": typed["uuid"],
            "snapshot": {},
            "isSnapshotUpdate": False,
        }
        return [snapshot, before, typed, answer]

    def attachment(self, at: datetime, name: str, **fields: object) -> Record:
        return self._linked("attachment", at, attachment={"type": name, **fields})

    def queue(self, at: datetime, operation: str, content: str | None = None) -> Record:
        record: Record = {
            "type": "queue-operation",
            "operation": operation,
            "timestamp": at.isoformat(),
            "sessionId": self.session_id,
        }
        return record if content is None else {**record, "content": content}

    def system(self, at: datetime, subtype: str, **fields: object) -> Record:
        return self._linked("system", at, subtype=subtype, **fields)

    def request(self, at: datetime) -> list[Record]:
        session = {"sessionId": self.session_id}
        return [
            {"type": "api-request-blob", **session, "hash": "b0", "message": {"role": "system"}},
            {"type": "api-request", **session, "id": "r", "timestamp": at.isoformat()},
        ]

    def metadata(self) -> list[Record]:
        names = ("last-prompt", "ai-title", "mode", "permission-mode", "api-request-route")
        return [{"type": name, "sessionId": self.session_id} for name in names]

    def offering(self, at: datetime, request: str, call: str) -> list[Record]:
        """The command that sends a checkpoint, up to where its result is awaited."""
        command = (
            f"jailbee inbox send message --kind checkpoint --request {request} --wait "
            "--text 'Resume here.'"
        )
        return [
            self.assistant(at, {"type": "thinking", "thinking": "", "signature": "s"}),
            self.started(at, command, call),
            self.bash(at, command, call),
            *self.metadata(),
        ]

    def answered(self, at: datetime, call: str) -> list[Record]:
        """The command's result and the model call that follows it."""
        return [
            self.result(at, call, '{"type": "status", "state": "done"}'),
            self.attachment(at, "deferred_tools_delta", addedNames=[]),
            *self.request(at),
        ]

    def end(self, at: datetime) -> list[Record]:
        """Closing text, the stop hook, the turn end and the metadata behind it."""
        return [
            self.text(at),
            self.system(at, "stop_hook_summary", hookCount=1, preventedContinuation=False),
            self.system(at, "turn_duration", durationMs=1000, messageCount=4),
            *self.metadata(),
            {"type": "cost-state", "sessionId": self.session_id},
        ]


def append(path: Path, records: Iterable[Record]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.writelines(json.dumps(record) + "\n" for record in records)
