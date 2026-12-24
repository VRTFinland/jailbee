"""Which work runs beside Claude Code's prompt, each piece matched to its record.

A command shell is known by its task: the file its output goes to is named by the
id that the transcript records for the command. Work without a process is known
only from the record of its launch. Whatever matches nothing refuses.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from jailbee.accounts.adapters.claude_activity import read_tail
from jailbee.accounts.models import ActivityPaths, CommandShell

if TYPE_CHECKING:
    from jailbee.transcripts.claude import ClaudeSource

FINISHING = "a background subagent has finished and is about to report back"
UNKNOWN_SUBAGENTS = "the running subagents cannot be identified from the transcript"
UNKNOWN_COMMAND = "a running background command is not a known background Bash command"
SUBAGENT_COMMAND = "a subagent's own background command is running"
AMBIGUOUS_COMMANDS = "the transcripts do not tell which commands the running subagents wait for"
OTHER_MONITOR = "a Monitor that is not the inbox monitor is running"
UNREADABLE_WORK = "the other running work cannot be read from the transcript"


def unknown_work(
    paths: ActivityPaths, shells: Sequence[CommandShell] | None, *, subagents: int
) -> str | None:
    """Why not all running work is a background Bash or a working subagent, if so.

    `subagents` is how many the last turn end counted. Without `shells`, the
    command shells are not looked at.
    """
    from jailbee.transcripts.base import get_source
    from jailbee.transcripts.claude import ClaudeSource, ScanError

    source = get_source("claude")
    assert isinstance(source, ClaudeSource)
    try:
        return _match(source, paths, shells, subagents)
    except ScanError:
        return UNREADABLE_WORK


def _match(
    source: ClaudeSource,
    paths: ActivityPaths,
    shells: Sequence[CommandShell] | None,
    subagents: int,
) -> str | None:
    from jailbee import inbox_waiters

    shells_on_record = source.shell_activity(paths.transcript, strict=True)
    recorded = [s for s in shells_on_record if s.ended_at is None]
    monitors = [s for s in recorded if s.kind == "monitor"]
    if any(not s.command for s in monitors):
        return OTHER_MONITOR  # It has no process: a WebSocket.
    if others := source.other_tasks(paths.transcript, strict=True):
        return f"{others[0]} still running"
    logs: list[Path] = []
    if subagents:
        running = [s for s in source.subagent_activity(paths.transcript) if s.ended_at is None]
        if len(running) != subagents:
            return UNKNOWN_SUBAGENTS
        logs = [paths.subagents / f"agent-{s.agent_id}.jsonl" for s in running]
    waiting = 0
    for log in logs:
        calls = _open_calls(log)
        if isinstance(calls, str):
            return calls
        waiting += calls
    known = {s.task_id for s in recorded if s.kind == "background"}
    left = [s for s in shells or () if s.task not in known]
    inbox = sum(inbox_waiters.plain_waiter(s.command) for s in monitors)
    if sum(s.task is None and s.waiter for s in left) <= inbox:
        left = [s for s in left if s.task is not None or not s.waiter]
    if not left:
        return None
    if any(s.task is None for s in left):
        return OTHER_MONITOR if len(monitors) > inbox else UNKNOWN_COMMAND
    if not waiting:
        return UNKNOWN_COMMAND
    # A command that a subagent waits for is recorded without a task id. An id that is
    # on record belongs to one that somebody put in the background.
    tasks = {s.task for s in left if s.task is not None}
    if tasks & source.shell_task_ids(paths.transcript, strict=True):
        return UNKNOWN_COMMAND
    if any(_mentioned(log, tasks) for log in paths.subagents.glob("agent-*.jsonl")):
        return SUBAGENT_COMMAND
    return None if len(left) == waiting else AMBIGUOUS_COMMANDS


def _mentioned(log: Path, tasks: Collection[str]) -> bool:
    """Whether any of `tasks` is in this subagent's log, finished subagents included."""
    names = [task.encode() for task in tasks]
    # Written from the container, like every transcript: no links, no FIFOs.
    fd = os.open(log, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with open(fd, "rb") as lines:
        return any(name in line for line in lines for name in names)


def _open_calls(log: Path) -> int | str:
    """How many Bash calls a working subagent waits for, or why it may not be working."""
    waiting: set[object] = set()
    last: tuple[object, object, object] | None = None
    for line in (read_tail(log) or b"").splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        message = record.get("message") if isinstance(record, dict) else None
        if not isinstance(message, dict) or record.get("type") not in ("user", "assistant"):
            continue
        content = message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        for block in blocks:
            kind = block.get("type")
            if kind == "tool_use" and block.get("name") == "Bash":
                # One put in the background is not waited for: its shell must match nothing.
                if (block.get("input") or {}).get("run_in_background") is not True:
                    waiting.add(block.get("id"))
            elif kind == "tool_result":
                waiting.discard(block.get("tool_use_id"))
        last = (
            record["type"],
            message.get("stop_reason"),
            blocks[-1].get("type") if blocks else "",
        )
    if last is None:
        return UNKNOWN_SUBAGENTS
    # Its answer ends it. While it writes text that a tool call will follow, this
    # refuses for a moment too, unless the record already says so.
    author, stop, block_type = last
    if author == "assistant" and stop != "tool_use" and block_type not in ("tool_use", "thinking"):
        return FINISHING
    return len(waiting)
