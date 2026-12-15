"""The dashboard's notification queue: one entry per action it started.

Frontend-agnostic and in memory only: the terminal dashboard keeps one queue
per session, and a future web frontend can hold the same model. An entry is
created when an action starts and finishes with its exit status and output;
it stays until the user dismisses it. Alongside them the queue lists the
background lifecycle jobs of the latest snapshot (:class:`JobRow`): read-only,
never dismissed, gone when the job is. Actions that were refused or never
started are normally not entries: :meth:`NotificationQueue.drop` takes such
an entry back out without a trace. Creation is the exception: its shared runner
retains pre-worker failures, including spawn errors, since no job can report them.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from jailbee import background

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import UserNotification

from jailbee.dashboard.runner import OUTPUT_DROPPED_MARKER, OUTPUT_KEEP_CHARS

EntryState = Literal["running", "awaiting", "done", "failed", "interrupted", "cancelled"]

# Entry ids reach browsers as JSON numbers: keep them exact in JavaScript
# (below 2**53). The web pairs an entry with its notice (`["action", "<id>"]`)
# by the id it is sent, so the id must never need a browser-side alias.
ENTRY_ID_LIMIT = 2**52


def new_entry_id() -> int:
    """A random shared action id, the same range every dashboard uses."""
    return secrets.randbelow(ENTRY_ID_LIMIT - 1) + 1


# How long an automatically opened question modal ignores key presses (#270).
# A question now opens the moment it arrives, so a keystroke meant for the
# table could otherwise answer it; mouse and touch need aim and are not guarded,
# nor is a modal the user opened from the queue. The web dashboard mirrors this
# value as ``QUESTION_KEY_GUARD_MS`` in ``frontend/src/dashboard.ts``.
QUESTION_KEY_GUARD_SECONDS = 0.5


def should_show_question(
    *,
    attending: bool,
    on_top: bool,
    overlay: Literal["none", "queue", "other"],
    suspended: bool,
    origin_surface: str | None = None,
    top_surface: str | None = None,
) -> bool:
    """Whether a question may open now, without changing its queue or UI state.

    ``attending`` says this dashboard started the action or answered one of
    its questions here, and has not since put one aside (Later/Background);
    otherwise the question only waits in the queue. ``on_top`` reports whether
    this action's question surface is unobstructed (the dashboard). The queue
    overlay obstructs nothing; any other overlay does, except that an action
    started from an outbox asks over that same outbox (``origin_surface``).
    Input since dispatch does not defer a question: the modal's key guard
    (:data:`QUESTION_KEY_GUARD_SECONDS`) keeps a stray keystroke from answering it.
    """
    if not attending or suspended or not on_top:
        return False
    if origin_surface is not None:
        return origin_surface == top_surface
    return overlay != "other"


@dataclass(frozen=True)
class QueueEntry:
    """One started action: what ran, on what, and how it went."""

    id: int
    command: str  # "jailbee merge alpha-a" — what the user would have typed
    target: str  # the container or repo it ran on
    state: EntryState = "running"
    pending_question: Prompt | None = None
    status: int | None = None  # the exit status once finished
    output: str = ""
    archived: bool = False
    """Dismissed into the archive (#239): a pending question the user put away
    (still answerable) or acknowledged finished work (done, cancelled or
    failed). Never attention."""

    @property
    def finished(self) -> bool:
        return self.state not in ("running", "awaiting")

    @property
    def failed(self) -> bool:
        return self.state in ("failed", "interrupted")

    @property
    def needs_attention(self) -> bool:
        """Failed, or blocked on a question the user has not answered or archived."""
        return not self.archived and (self.failed or self.state == "awaiting")


# The background jobs the queue lists: those that move a container to being
# usable, and a background destroy (a failed one stays visible); stop and
# refresh are quick or already the user's own action.
LIFECYCLE_JOB_KINDS = frozenset(
    {background.JOB_CREATE, background.JOB_BOOT, background.JOB_AUTOSTART, background.JOB_DESTROY}
)


@dataclass(frozen=True)
class JobRow:
    """One background lifecycle job from the snapshot, as the queue lists it."""

    target: str  # the container
    phase: str  # the phase label the JOB column shows, e.g. "create"
    failed: bool  # the job ended in failure or its worker died

    @property
    def running(self) -> bool:
        """A live job: its log can be followed."""
        return not self.failed


def job_row(c: ContainerInfo) -> JobRow | None:
    """``c``'s lifecycle job as both dashboards list it, or None without one."""
    if c.job_phase is None or c.job_kind not in LIFECYCLE_JOB_KINDS:
        return None
    # Dead = a terminal phase, or a worker that vanished mid-phase.
    if c.job_pid is None:
        failed = c.job_phase in background.TERMINAL_PHASES
    else:
        failed = background.clearable(c.job_phase, c.job_pid, live=c.job_live)
    label = background.job_label_or_empty(c.job_phase, c.job_pid, kind=c.job_kind, live=c.job_live)
    return JobRow(c.name, label or c.job_phase, failed)


def job_rows(groups: Iterable[RepoGroup]) -> tuple[JobRow, ...]:
    """The lifecycle jobs ``groups`` show, in listing order."""
    return tuple(row for g in groups for c in g.containers if (row := job_row(c)) is not None)


@dataclass(frozen=True)
class ArchivedActions:
    """Shared action entries the user dismissed into the archive."""

    questions: frozenset[int]  # awaiting entries whose current question is archived
    acknowledged: frozenset[int]  # finished entries whose action notice is acknowledged


def archived_action_ids(notices: Iterable[UserNotification]) -> ArchivedActions:
    """Which shared entries the state service's notices put in the archive.

    A command question's notice (``["command_question", entry, question]``)
    is archived while pending; finished work's (``["action", entry]``) is
    acknowledged once resolved.
    """
    from jailbee.state_service.action_notifications import action_entry_id, command_question_id

    questions: set[int] = set()
    acknowledged: set[int] = set()
    for notice in notices:
        if (question := command_question_id(notice.key)) is not None:
            if notice.archived and not notice.resolved:
                questions.add(question[0])
        elif (entry_id := action_entry_id(notice.key)) is not None and notice.resolved:
            acknowledged.add(entry_id)
    return ArchivedActions(frozenset(questions), frozenset(acknowledged))


@dataclass(frozen=True)
class QueueCounts:
    """What the badge shows."""

    running: int
    pending: int = 0
    failed: int = 0


class NotificationQueue:
    """The entries of one dashboard session, oldest first."""

    def __init__(self) -> None:
        self._entries: dict[int, QueueEntry] = {}
        self._shared_ids: set[int] = set()
        self.jobs: tuple[JobRow, ...] = ()

    def job(self, target: str) -> JobRow | None:
        return next((j for j in self.jobs if j.target == target), None)

    def set_jobs(self, jobs: tuple[JobRow, ...]) -> None:
        """Replace the snapshot's job rows; a job the snapshot dropped is gone."""
        self.jobs = jobs

    @property
    def empty(self) -> bool:
        return not self._entries and not self.jobs

    def __iter__(self) -> Iterator[QueueEntry]:
        return iter(self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, entry_id: int) -> QueueEntry | None:
        return self._entries.get(entry_id)

    def sync_shared(self, entries: Iterable[QueueEntry]) -> None:
        """Replace entries mirrored from the state service, preserving local question state."""
        shared = {entry.id: entry for entry in entries}
        for entry_id in self._shared_ids - shared.keys():
            self._entries.pop(entry_id, None)
        for entry_id, entry in shared.items():
            local = self._entries.get(entry_id)
            self._entries[entry_id] = replace(
                entry,
                command=local.command if local is not None else entry.command,
                state=(
                    local.state
                    if local is not None and local.pending_question is not None
                    else entry.state
                ),
                pending_question=local.pending_question if local is not None else None,
            )
        self._shared_ids = set(shared)

    def start(self, command: str, target: str) -> int:
        """A new running entry; returns its id."""
        entry_id = new_entry_id()
        while entry_id in self._entries:
            entry_id = new_entry_id()
        self._entries[entry_id] = QueueEntry(entry_id, command, target)
        return entry_id

    def append(self, entry_id: int, chunk: str) -> None:
        """Output of a running action arrived; kept to the same tail cap as a finished one."""
        entry = self._entries.get(entry_id)
        if entry is None or entry.finished:
            return
        text = entry.output + chunk
        if len(text) > OUTPUT_KEEP_CHARS + len(OUTPUT_DROPPED_MARKER):
            body = text.removeprefix(OUTPUT_DROPPED_MARKER)
            text = OUTPUT_DROPPED_MARKER + body[-OUTPUT_KEEP_CHARS:]
        self._entries[entry_id] = replace(entry, output=text)

    def replace_output(self, entry_id: int, text: str) -> None:
        """Mirror the service's authoritative capped output without appending it twice."""
        entry = self._entries.get(entry_id)
        if entry is not None:
            self._entries[entry_id] = replace(entry, output=text)

    def set_awaiting(self, entry_id: int, awaiting: bool) -> None:
        """A prompt-channel question opened (``awaiting``) or was answered."""
        entry = self._entries.get(entry_id)
        if entry is None or entry.finished:
            return
        self._entries[entry_id] = replace(
            entry,
            state="awaiting" if awaiting else "running",
            pending_question=entry.pending_question if awaiting else None,
        )

    def set_question(self, entry_id: int, prompt: Prompt) -> None:
        """Keep the received question until its waiting command gets an answer."""
        entry = self._entries.get(entry_id)
        if entry is not None and not entry.finished:
            self._entries[entry_id] = replace(entry, state="awaiting", pending_question=prompt)

    def cancel(self, entry_id: int, status: int | None, output: str) -> None:
        """Record an explicitly cancelled action without marking it failed."""
        entry = self._entries.get(entry_id)
        if entry is not None:
            self._entries[entry_id] = replace(
                entry, state="cancelled", status=status, output=output, pending_question=None
            )

    def finish(self, entry_id: int, status: int, output: str) -> None:
        """The action ended with exit ``status`` after printing ``output``."""
        entry = self._entries.get(entry_id)
        if entry is None:
            return
        self._entries[entry_id] = replace(
            entry,
            state="done" if status == 0 else "failed",
            status=status,
            output=output,
            pending_question=None,
        )

    def drop(self, entry_id: int) -> None:
        """Forget an entry whose action never started (refused, could not start)."""
        self._entries.pop(entry_id, None)

    def dismiss(self, entry_id: int) -> bool:
        """Remove a finished entry; False (and nothing removed) for a running one."""
        entry = self._entries.get(entry_id)
        if entry is None or not entry.finished:
            return False
        del self._entries[entry_id]
        return True

    def dismiss_finished(self) -> int:
        """Remove every finished entry; returns how many went."""
        gone = [e.id for e in self._entries.values() if e.finished]
        for entry_id in gone:
            del self._entries[entry_id]
        return len(gone)

    def attention_items(self) -> frozenset[tuple[str, str | int]]:
        """What waits on the user, by identity: failed job targets and entry ids."""
        items: set[tuple[str, str | int]] = {("job", j.target) for j in self.jobs if j.failed}
        items |= {("entry", e.id) for e in self._entries.values() if e.needs_attention}
        return frozenset(items)

    def counts(self) -> QueueCounts:
        entries = self._entries.values()
        return QueueCounts(
            running=sum(e.state == "running" for e in entries)
            + sum(not j.failed for j in self.jobs),
            pending=sum(e.state == "awaiting" and not e.archived for e in entries),
            failed=sum(e.failed and not e.archived for e in entries)
            + sum(j.failed for j in self.jobs),
        )
