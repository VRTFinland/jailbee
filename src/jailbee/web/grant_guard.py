"""One grant change at a time per orchestrator, across every browser tab.

A web grant edit names the wanted value of one field, but the command it runs
(`jailbee orchestrate grant --mounts ...`, `--egress ...`, the publish lists)
replaces a whole list computed from the grant the dashboard last gathered.
Two edits made within one gather would both start from that grant, so the
second would undo the first (turning mount `aws` off, then `docker` on, would
send `--mounts aws docker` and restore `aws`). The terminal dashboard guards
this per session (`tui.session`'s `_grant_running` / `_grant_awaiting`); this
is the web's equivalent, shared by every tab of one web server: an edit is
refused while the previous grant change for that container runs, and after it
succeeded until a gathered grant differs from the one it was computed from
(or :data:`SETTLE_SECONDS` pass, for a change that left the grant as it was).
A failed change frees the container at once.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from jailbee.orchestration.view import GrantView
    from jailbee.state_service.protocol import ActionEntry

SETTLE_SECONDS = 15.0
"""How long a finished change waits for a gather showing it (as `GRANT_PATCH_SECONDS`)."""
START_SECONDS = 30.0
"""How long a change the state service has not listed yet still counts as running."""


class GrantChangeBusyError(ValueError):
    """The container's previous grant change has not settled; the text says why."""


@dataclass
class _Change:
    entry_id: int
    grant: GrantView | None
    started: float
    seen: bool = False
    finished: float | None = None


class GrantEditGuard:
    """The grant changes in flight, by container; safe to use from worker threads."""

    def __init__(self, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._changes: dict[str, _Change] = {}

    @contextmanager
    def claim(
        self,
        name: str,
        grant: GrantView | None,
        entries: Mapping[int, ActionEntry],
        rejection: Callable[[int], str | None],
    ) -> Iterator[Callable[[int], None]]:
        """Hold ``name`` for one change computed from ``grant`` (the gathered one).

        Raises :class:`GrantChangeBusyError` when the previous change has not
        settled. Otherwise yields ``started``: call it with the new run's entry
        id once the command is dispatched. The check and the record happen
        under one lock, so two tabs cannot both pass.
        """
        with self._lock:
            self._check(name, grant, entries, rejection)
            started: list[int] = []
            yield started.append
            if started:
                self._changes[name] = _Change(started[0], grant, self._monotonic())

    def _check(
        self,
        name: str,
        grant: GrantView | None,
        entries: Mapping[int, ActionEntry],
        rejection: Callable[[int], str | None],
    ) -> None:
        change = self._changes.get(name)
        if change is None:
            return
        now = self._monotonic()
        if change.finished is None:
            entry = entries.get(change.entry_id)
            if entry is None:
                if change.seen:  # listed, then dismissed: it finished
                    change.finished = now
                elif (
                    rejection(change.entry_id) is not None or now - change.started >= START_SECONDS
                ):
                    del self._changes[name]
                    return
                else:
                    raise GrantChangeBusyError(f"A grant change for '{name}' is still running")
            elif not entry.finished:
                change.seen = True
                raise GrantChangeBusyError(f"A grant change for '{name}' is still running")
            elif entry.status != 0 or entry.refused or entry.error:
                del self._changes[name]
                return
            else:
                change.finished = now
        if grant == change.grant and now - change.finished < SETTLE_SECONDS:
            raise GrantChangeBusyError(
                f"The new grant for '{name}' has not reached the dashboard yet"
            )
        del self._changes[name]
