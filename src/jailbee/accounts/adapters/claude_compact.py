"""Whether Claude Code may be told to `/compact`, read from its transcript.

A compaction stays in the same process and session, so background work can go on
through it, unlike through a restart. How Claude Code behaves then was tried on
one version only (docs/manual-testing.md, "Background work across /compact"),
so what is allowed here is what was seen there, and nothing else.
"""

from __future__ import annotations

import json
import re

from jailbee.accounts.adapters.claude_activity import (
    COMPACTION_TAIL_BYTES,
    TurnEnd,
    find_turn_end,
    input_pending,
    read_tail,
    turn_end_pending_counts,
)
from jailbee.accounts.models import ActivityPaths, CompactPrompt

VERIFIED_VERSION = (2, 1, 357)
"""The Claude Code version the experiment ran on.

Later 2.1 releases are trusted to behave the same: they come out almost daily,
and a transcript they write differently is unknown here and refuses. An older
release, or another minor version, gets the restart check instead."""

NO_TURN_END = "the main agent's turn has not ended, or something newer followed it"
INPUT_PENDING = "input queued for the main agent has not run yet"

_PENDING_WORK = {
    "pendingBackgroundAgentCount": "background subagent",
    "pendingWorkflowCount": "workflow",
}


def _verified(version: object) -> bool:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version) if isinstance(version, str) else None
    if match is None:
        return False
    major, minor, patch = map(int, match.groups())
    return (major, minor) == VERIFIED_VERSION[:2] and patch >= VERIFIED_VERSION[2]


def _writer_version(raw: bytes) -> object:
    """The version in the newest record that carries one."""
    for line in reversed(raw.splitlines()):
        if b'"version"' not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and "version" in record:
            return record["version"]
    return None


def compact_prompt(paths: ActivityPaths, *, commands: int) -> CompactPrompt | None:
    """What keeps the main agent from a safe prompt; see `AccountAdapter.compact_prompt`."""
    raw = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
    if raw is None or not _verified(_writer_version(raw)):
        return None
    end = find_turn_end(raw)
    if not isinstance(end, TurnEnd):
        return CompactPrompt(NO_TURN_END)
    if input_pending(raw, compacted=end.compacted):
        return CompactPrompt(INPUT_PENDING)
    counts = turn_end_pending_counts(end.record)
    if counts is None:
        return CompactPrompt("the background work of the last turn is unreadable")
    for key, count in counts.items():
        if count:
            work = _PENDING_WORK.get(key, f"unrecognised background work ({key})")
            return CompactPrompt(f"{work} still running ({count})")
    return CompactPrompt(_unknown_command(paths, commands) if commands else None)


def _unknown_command(paths: ActivityPaths, commands: int) -> str | None:
    """Why not all running command shells are ordinary background Bash commands, if so.

    A Monitor runs in the same kind of shell, and only the transcript tells the
    two apart. The process tree knows how many shells run: a task whose end was
    never recorded can make the transcript list more of them, never fewer.
    """
    from jailbee import inbox_waiters
    from jailbee.transcripts.base import ShellActivitySource, get_source

    source = get_source("claude")
    assert isinstance(source, ShellActivitySource)
    running = [s for s in source.shell_activity(paths.transcript) if s.ended_at is None]
    if any(s.kind == "monitor" and not inbox_waiters.plain_waiter(s.command) for s in running):
        return "a Monitor that is not the inbox monitor is running"
    if commands > sum(s.kind == "background" for s in running):
        return "a running background command is not a known background Bash command"
    return None
