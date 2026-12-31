"""Reading what live agent sessions are doing, and wording it.

`ActivityReader` is the one stateful piece: it remembers where each live
session's transcript is, so the directory search happens once per session and
not once per tick, and forgets a session the tick after it stops being live.
It is driven by `jailbee.dashboard.model.sample_activity` inside the state service's
`Gatherer`; the pure matching in `agent_status` only receives its `lookup_for`
callable.

The transcript itself is read every tick, bounded to its last 64 KiB: a
busy session changes it every tick anyway, and an idle one costs a single
small read.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from jailbee.accounts.adapters.claude_tokens import TokenReader
from jailbee.lifecycle import format_duration_short
from jailbee.procstat import count_children, read_cmdline

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from jailbee.accounts.models import ActivityEvent, ActivityPaths, AgentActivity, AgentSession
    from jailbee.agent_status import ActivityLookup, AgentSummary
    from jailbee.procstat import ProcSample

log = logging.getLogger(__name__)

_TITLE_REFRESH_SECONDS = 30.0


class ActivityReader:
    """Finds and reads live sessions' transcripts. Not thread-safe: one tick at a time."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._monotonic = monotonic
        self._paths: dict[tuple[str, str], ActivityPaths] = {}
        self._seen: set[tuple[str, str]] = set()
        self._tokens: dict[tuple[str, str], TokenReader] = {}
        self._titles: dict[tuple[str, str], tuple[Path, int, int, str, bool, float]] = {}

    @property
    def cached(self) -> int:
        """How many sessions' transcript locations are held."""
        return len(self._paths)

    def begin(self) -> None:
        """Start a tick: nothing has been seen live yet."""
        self._seen = set()

    def finish(self) -> None:
        """End a tick: forget every session that was not looked up in it."""
        self._paths = {key: paths for key, paths in self._paths.items() if key in self._seen}
        self._tokens = {key: reader for key, reader in self._tokens.items() if key in self._seen}
        self._titles = {key: title for key, title in self._titles.items() if key in self._seen}

    def lookup_for(
        self,
        config_homes: Mapping[tuple[str, str], Path],
        processes: Callable[[str], Mapping[int, ProcSample]],
        *,
        cmdline: Callable[[int], tuple[str, ...] | None] = read_cmdline,
    ) -> ActivityLookup:
        """An `ActivityLookup` over `config_homes` (container, agent → shared config home).

        `processes` answers a container's host pid → sample, for the shell
        count. The returned callable never raises: a transcript format that
        changed, or an agent with no adapter, is "no activity" for that
        session and nothing else.
        """

        def lookup(container: str, session: AgentSession, host_pid: int) -> AgentActivity | None:
            home = config_homes.get((container, session.agent))
            if home is None or session.session_id is None:
                return None
            key = (container, session.session_id)
            self._seen.add(key)
            try:
                activity = self._read(key, home, session)
                if activity is None:
                    return None
                window = None
                if session.agent == "claude" and activity.context_tokens is not None:
                    from jailbee.accounts.adapters.claude_activity import (
                        context_window,
                        recorded_window,
                    )

                    window = context_window(
                        activity.context_tokens,
                        cmdline(host_pid),
                        recorded_window(home, session.session_id),
                    )
                return replace(
                    activity,
                    shells=count_children(processes(container), host_pid),
                    context_window=window,
                )
            except Exception:  # an undocumented format: never fail the tick over it
                log.debug("reading %s activity failed", session.agent, exc_info=True)
                return None

        return lookup

    def _read(
        self, key: tuple[str, str], home: Path, session: AgentSession
    ) -> AgentActivity | None:
        from jailbee.accounts.adapters import base

        adapter = base.get_adapter(session.agent)
        paths = self._paths.get(key)
        if paths is None:
            paths = adapter.locate_activity(home, session)
            if paths is None:  # not cached: the transcript may appear on the next message
                return None
            self._paths[key] = paths
        activity = adapter.read_activity(paths, now=self._clock())
        if activity is None:  # the file may have moved or been rotated: locate it again
            del self._paths[key]
            self._tokens.pop(key, None)
        elif session.agent == "claude":
            reader = self._tokens.setdefault(key, TokenReader())
            fresh, cached = reader.read(paths)
            activity = replace(
                activity,
                fresh_tokens=fresh,
                cache_read_tokens=cached,
                context_tokens=(
                    reader.context_tokens(paths)
                    if reader.context_tokens(paths) is not None
                    else activity.context_tokens
                ),
            )
        if activity is not None:
            from jailbee.transcripts.base import get_source, session_display_title

            title_entry = self._titles.get(key)
            if title_entry is not None and title_entry[0] != paths.transcript:
                title_entry = None
            try:
                stat = paths.transcript.stat()
                stamp = (paths.transcript, stat.st_size, stat.st_mtime_ns)
                now = self._monotonic()
                if title_entry is None or (title_entry[:3] != stamp and now >= title_entry[5]):
                    info = get_source(session.agent).session_info(key[1], paths.transcript)
                    title_entry = (
                        *stamp,
                        info.title if info else "",
                        info.title_is_fallback if info else True,
                        now + _TITLE_REFRESH_SECONDS,
                    )
                    self._titles[key] = title_entry
            except Exception:
                log.debug("reading %s session title failed", session.agent, exc_info=True)
            if title_entry is not None:
                title = session_display_title(
                    session.agent, session.profile, title_entry[3], fallback=title_entry[4]
                )
                activity = replace(
                    activity,
                    session_title=title,
                    session_title_is_fallback=title_entry[4] or not title_entry[3],
                )
        return activity


TOOLTIP_MESSAGE_CHARS = 200
"""`lines()` cuts the message here, on one line: a tooltip does not wrap, and the
details panel, which renders it as Markdown, reads `message` itself."""


@dataclass(frozen=True)
class ActivityText:
    """The activity lines, as plain text. Renderers escape and style them."""

    head: str
    tool: str | None
    message: str | None
    recent: tuple[ActivityEvent, ...] = ()

    def lines(self) -> tuple[str, ...]:
        """Head, then the tool and (cut) message lines that exist."""
        out = [self.head]
        if self.tool is not None:
            out.append(f"↳ {self.tool}")
        if self.message is not None:
            message = " ".join(self.message.split())
            if len(message) > TOOLTIP_MESSAGE_CHARS:
                message = message[: TOOLTIP_MESSAGE_CHARS - 1] + "…"
            out.append(f"“{message}”")
        return tuple(out)


def _counted(count: int, noun: str, *, estimate: bool = False) -> str:
    return f"{'~' if estimate else ''}{count} {noun}{'' if count == 1 else 's'}"


def describe(summary: AgentSummary, now: datetime) -> ActivityText | None:
    """How `summary`'s activity reads, or None when it has none.

    A count of zero or unknown (`None`) is left out. Subagents carry a `~`:
    their liveness is an estimate.
    """
    activity = summary.activity
    if activity is None:
        return None
    if activity.api_error is not None:
        return _describe_api_error(activity, now)
    # A supplied state identifies the selected session, even when it has no date.
    state, since = (
        (summary.state, summary.since)
        if activity.state is None
        else (activity.state, activity.since)
    )
    stamp = activity.last_event_at
    age = format_duration_short(now - stamp) if stamp is not None and stamp <= now else None
    head = f"active {age} ago" if age is not None else "activity age unknown"
    if since is not None and since <= now:
        held = format_duration_short(now - since)
        # An idle agent has done nothing since its last event, so the same
        # duration twice is noise.
        if not (state == "idle" and held == age):
            head += f" ({state} for {held})"
    else:
        head += f" ({state})"
    if activity.subagents:
        head += f" · {_counted(activity.subagents, 'subagent', estimate=True)}"
    if activity.shells:
        head += f" · {_counted(activity.shells, 'shell')}"
    tool = None if state == "idle" else activity.last_tool
    return ActivityText(head, tool, activity.last_message, activity.recent)


def _describe_api_error(activity: AgentActivity, now: datetime) -> ActivityText:
    """The error's kind, age and reset time, and its short detail instead of the raw text."""
    error = activity.api_error
    assert error is not None
    head = f"stopped on an API error ({error.kind})"
    if error.at is not None and error.at <= now:
        head += f" {format_duration_short(now - error.at)} ago"
    resets = error.resets_text()
    if resets is not None:
        head += f" · resets {resets}"
    return ActivityText(head, None, error.detail or None, activity.recent)
