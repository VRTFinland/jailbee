"""Reduce runner output on both sides of the state service connection."""

from dataclasses import replace

from jailbee.dashboard.runner import OUTPUT_DROPPED_MARKER, OUTPUT_KEEP_CHARS
from jailbee.state_service.protocol import ActionEntry, ActionOutput


def _append(output: str, chunk: str, limit: int) -> str:
    text = output + chunk
    return OUTPUT_DROPPED_MARKER + text[-limit:] if len(text) > limit else text


def apply_output(entry: ActionEntry, message: ActionOutput) -> ActionEntry:
    if message.member is None:
        return replace(entry, output=_append(entry.output, message.chunk, OUTPUT_KEEP_CHARS))
    member = entry.member_progress.get(message.member)
    if member is None:
        return entry
    # Bound total retained member text independently of selection size.
    limit = OUTPUT_KEEP_CHARS // len(entry.member_progress)
    output = (
        _append(member.output, message.chunk, limit) if message.chunk and limit else member.output
    )
    return replace(
        entry,
        member_progress={
            **entry.member_progress,
            message.member: replace(
                member, state=message.member_state or member.state, output=output
            ),
        },
    )


def finish_members(entry: ActionEntry) -> ActionEntry:
    """An interrupted member is failed; members never started remain queued."""
    if not any(member.state == "running" for member in entry.member_progress.values()):
        return entry
    return replace(
        entry,
        member_progress={
            name: replace(member, state="failed") if member.state == "running" else member
            for name, member in entry.member_progress.items()
        },
    )
