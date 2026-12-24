"""Whether Claude Code may be told to `/compact`, and whether it has finished one.

Both are read from its transcript, with the session at rest.

A compaction stays in the same process and session, so background work can go on
through it, unlike through a restart. Only the kinds of work seen to survive in an
experiment are allowed (docs/manual-testing.md, "Background work across /compact").
It ran on one version; later patch releases of it are trusted, not tested: see
`VERIFIED_VERSION`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from jailbee.accounts.adapters.claude_activity import (
    BACKGROUND_AGENTS,
    COMPACTION_TAIL_BYTES,
    TRAILING_METADATA_TYPES,
    TurnEnd,
    compact_command_id,
    find_turn_end,
    input_pending,
    read_last_turn,
    read_tail,
    record_kind,
    record_time,
    turn_end_pending_counts,
    without_subagent_snapshots,
)
from jailbee.accounts.adapters.claude_commands import without_local_commands
from jailbee.accounts.adapters.claude_running import unknown_work
from jailbee.accounts.models import ActivityPaths, CommandShell, Compaction, CompactPrompt

VERIFIED_VERSION = (2, 1, 357)
"""The Claude Code version the experiment ran on.

Later 2.1 releases are trusted to behave the same: they come out almost daily,
and a transcript they write differently is unknown here and refuses. An older
release, or another minor version, gets the restart check instead."""

NO_TURN_END = "the main agent's turn has not ended, or something newer followed it"
INPUT_PENDING = "input queued for the main agent has not run yet"
TURN_TOO_LONG = "the last turn is too long to tell whether input was queued in it"

_PENDING_WORK = {"pendingWorkflowCount": "workflow"}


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


def compact_prompt(
    paths: ActivityPaths, *, shells: Sequence[CommandShell] | None
) -> CompactPrompt | None:
    """What keeps the main agent from a safe prompt; see `AccountAdapter.compact_prompt`."""
    tail = read_last_turn(paths.transcript)
    if tail is None or not _verified(_writer_version(tail.raw)):
        return None
    raw = without_local_commands(without_subagent_snapshots(tail.raw))
    end = find_turn_end(raw)
    if not isinstance(end, TurnEnd):
        return CompactPrompt(NO_TURN_END)
    if input_pending(raw, compacted=end.compacted):
        return CompactPrompt(INPUT_PENDING)
    if not tail.whole_turn:
        return CompactPrompt(TURN_TOO_LONG)
    counts = turn_end_pending_counts(end.record)
    if counts is None:
        return CompactPrompt("the background work of the last turn is unreadable")
    subagents = counts.pop(BACKGROUND_AGENTS, 0)
    for key, count in counts.items():
        if count:
            work = _PENDING_WORK.get(key, f"unrecognised background work ({key})")
            return CompactPrompt(f"{work} still running ({count})")
    blocker = unknown_work(paths, shells, subagents=subagents)
    return CompactPrompt(blocker, busy=subagents > 0)


def latest_compaction(
    paths: ActivityPaths, session_id: str, *, now: float, window: int | None
) -> Compaction | None:
    """A manual compact boundary, not the command echo or an arbitrary idle turn."""
    tail = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
    if tail is None:
        return None
    after_boundary: list[dict[str, object]] = []
    rest = without_local_commands(without_subagent_snapshots(tail))
    for line in reversed(rest.splitlines()):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(record, dict):
            return None
        kind = record_kind(record)
        if kind in TRAILING_METADATA_TYPES:
            continue
        if kind != "system/compact_boundary":
            if kind not in ("user", "attachment"):
                return None
            after_boundary.append(record)
            continue
        metadata = record.get("compactMetadata")
        at = record_time(record, now)
        if (
            at is None
            or record.get("sessionId") != session_id
            or not isinstance(metadata, dict)
            or compact_command_id(record, after_boundary) is None
        ):
            return None
        tokens = metadata.get("postTokens")
        return Compaction(at, tokens if type(tokens) is int and tokens >= 0 else None, window)
    return None
