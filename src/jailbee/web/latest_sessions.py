"""Each container's most recent ended agent session, for its card's title line.

Resolved off the event loop and cached per container instance: a page is
built from what the last look found and never waits for the database or a
transcript. Only sessions the state service recorded live in this very
instance count; nothing is inferred from a working directory. The caller
passes the groups the repository scope allows, so an excluded repository's
sessions are never looked up.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from jailbee.state_service.session_log import ended_sessions
from jailbee.transcripts.base import is_generic_title

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.dashboard.model import RepoGroup
    from jailbee.web.repo_sessions import RepoSessions

log = logging.getLogger(__name__)

REFRESH_SECONDS = 60.0
"""How long a look answers while no session starts or ends."""

CANDIDATES = 8
"""Recorded sessions looked at per container: seen last is nearly always active last."""


@dataclass(frozen=True)
class EndedSession:
    prefix: str
    agent: str
    session_id: str
    title: str
    title_is_fallback: bool
    title_is_generic: bool
    last_activity: datetime


@dataclass(frozen=True)
class _Wanted:
    prefix: str
    uuid: str
    live: frozenset[tuple[str, str]]


class LatestSessions:
    """The ended session each visible container was last active in, by instance uuid."""

    def __init__(
        self,
        engine: Engine,
        sessions: RepoSessions,
        monotonic: Callable[[], float],
        on_change: Callable[[], None],
    ) -> None:
        self._engine = engine
        self._sessions = sessions
        self._monotonic = monotonic
        self._on_change = on_change
        self._found: dict[str, EndedSession] = {}
        self._asked: frozenset[_Wanted] | None = None
        self._asked_at = 0.0
        self._task: asyncio.Task[None] | None = None
        self.revision = 0
        """Grows whenever `current` answers differently."""

    @property
    def found(self) -> Mapping[str, EndedSession]:
        """What the last look found, without starting one: for a single container's reply."""
        return self._found

    def current(self, groups: Sequence[RepoGroup]) -> Mapping[str, EndedSession]:
        """What the last look found; starts a new one when it is due.

        Called on the event loop, which owns every field here.
        """
        wanted = frozenset(
            _Wanted(
                group.prefix,
                info.uuid,
                frozenset(
                    (summary.agent, sid)
                    for summary in info.agent_status
                    for sid in summary.session_ids
                ),
            )
            for group in groups
            for info in group.containers
            if info.uuid
        )
        due = wanted != self._asked or self._monotonic() - self._asked_at >= REFRESH_SECONDS
        if due and (self._task is None or self._task.done()):
            self._asked, self._asked_at = wanted, self._monotonic()
            self._task = asyncio.create_task(self._refresh(wanted))
        return self._found

    async def aclose(self) -> None:
        """Wait for a look in flight: its thread uses the database."""
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def _refresh(self, wanted: frozenset[_Wanted]) -> None:
        try:
            found = await asyncio.to_thread(self._look, wanted)
        except Exception:
            # The title line is a convenience: keep the last answer and retry when due.
            log.warning("could not read the latest sessions", exc_info=True)
            return
        if found != self._found:
            self._found = found
            self.revision += 1
            self._on_change()

    def _look(self, wanted: frozenset[_Wanted]) -> dict[str, EndedSession]:
        recorded = ended_sessions(
            self._engine, {want.uuid: want.live for want in wanted}, limit=CANDIDATES
        )
        found: dict[str, EndedSession] = {}
        for want in wanted:
            rows = self._sessions.rows(want.prefix, recorded.get(want.uuid, ()))
            best = max(
                (
                    (row.last_activity, row)
                    for row in rows.values()
                    if row.last_activity is not None
                ),
                key=lambda pair: pair[0],
                default=None,
            )
            if best is not None:
                at, row = best
                found[want.uuid] = EndedSession(
                    want.prefix,
                    row.agent,
                    row.session_id,
                    row.title,
                    row.title_is_fallback,
                    is_generic_title(row.title, fallback=row.title_is_fallback),
                    at,
                )
        return found
