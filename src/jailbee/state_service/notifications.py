"""State-service-owned user notification production; frontends only consume it."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime, timedelta

from jailbee.dashboard.prompt_cache import session_cache
from jailbee.notification_types import ARCHIVE_NOTICE_TYPES, ONE_SHOT_TYPES
from jailbee.state_service.protocol import Snapshot, UserNotification

MAX_RESOLVED = 100
MAX_RESOLVED_AGE = timedelta(days=7)

BOUNDED_ONE_SHOT_TYPES = ONE_SHOT_TYPES - {"action_failed"}

MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER = 20
MAX_UNRESOLVED_ONE_SHOT = 200
MAX_FAILED_NOTICES = 100
"""Bounds on live one-shot notices, oldest dropped first: nothing but the user
resolves one, so a runaway container could otherwise hold thousands, each
change persisted and shipped in full to every client."""


ORPHAN_QUESTIONS_AFTER = timedelta(minutes=5)
ORPHAN_QUESTIONS_SNAPSHOTS = 3
"""How long, and over how many gathers in a row, a question set's container
instance must be missing before the set is dropped as orphaned."""


def source_key(source: str, *identity: str) -> str:
    """Unambiguous stable identity, including the container incarnation and agent."""
    return json.dumps([source, *identity], separators=(",", ":"))


def _instance(key: str) -> tuple[str, str] | None:
    """The (container name, uuid) a session-sourced key names, or None."""
    try:
        parts = json.loads(key)
    except ValueError:
        return None
    if isinstance(parts, list) and len(parts) >= 3:
        return (str(parts[1]), str(parts[2]))
    return None


def _notice_title(container: str, message: str, title: str, count: int) -> str:
    label = " ".join(title.split()) if count > 1 else ""
    if len(label) > 24:
        words = label.split()
        prefix = ""
        for word in words:
            candidate = f"{prefix} {word}".strip()
            if len(candidate) > 23:
                break
            prefix = candidate
        label = (prefix or label[:23]) + "…"
    return f"{container}: {message}" + (f" ({label})" if label else "")


class NotificationProducer:
    def __init__(
        self,
        entries: Iterable[UserNotification] = (),
        *,
        archive_expiry: timedelta | None = timedelta(hours=1),
        retains_action: Callable[[str], bool] | None = None,
    ) -> None:
        self.archive_expiry = archive_expiry
        self.entries = {entry.key: entry for entry in entries}
        self._retains_action = retains_action or (lambda _key: False)
        self._initial_failure_prune = self._cap_failures()
        self._hook_bodies: dict[str, str] = {}
        self._pending_hooks: dict[str, tuple[datetime, str]] = {}
        self._session_keys: dict[tuple[str, str | None, str | None, str, str | None], str] = {}
        # Question sets whose container instance the last gathers did not list:
        # when the absence began and how many gathers in a row missed it.
        self._absent: dict[str, tuple[datetime, int]] = {}
        # Per session identity, the last event of its last ended cooling episode:
        # an ended episode leaves no record (it would only fill the resolved
        # history), so this keeps it from being published again.
        self._cooled: dict[tuple[str, ...], str] = {}
        # Waiting keys the last gather listed as waiting: one episode each. A
        # waiting notice the user resolved stays resolved while its episode
        # lasts; the session's next wait is a new episode and raises it anew.
        # Not persisted: after a restart a dismissed, still-waiting session is
        # raised once more rather than risk hiding a new wait.
        self._waiting: set[str] = set()

    def ingest(self, entry: UserNotification) -> bool:
        """Consume a host-validated spool entry without duplicating waiting notices."""
        if entry.source and entry.source.startswith("hook:"):
            # A hook only refines: it skipped the spool's notice rate limit for
            # that reason, so it must never become a notice of its own.
            identity = (entry.container, entry.session, entry.agent, entry.prefix, entry.repo_root)
            key = self._session_keys.get(identity)
            if key is None:
                return False
            body = entry.body or entry.title
            waiting = self.entries.get(key)
            if waiting is not None and not waiting.resolved:
                self._hook_bodies[key] = body
                return self.publish(replace(waiting, body=body))
            # Gathered waiting can lag the hook. Stale attention wording is not a new message.
            self._pending_hooks[key] = (entry.created_at + timedelta(seconds=30), body)
            return False
        return self.publish(entry)

    def publish(self, entry: UserNotification) -> bool:
        """Insert or refine a source; preserve the original creation time while pending."""
        held = self.entries.get(entry.key)
        if held is not None and not held.resolved and not entry.resolved:
            entry = replace(
                entry,
                created_at=held.created_at,
                title=held.title if entry.type in ("waiting", "questions") else entry.title,
                # An archived notice stays archived while its episode lasts.
                archived=held.archived or entry.archived,
            )
        if entry == held:
            return False
        self.entries[entry.key] = entry
        if held is None and entry.type in BOUNDED_ONE_SHOT_TYPES and not entry.resolved:
            self._cap_one_shot(entry.container)
        if entry.type == "action_failed":
            self._cap_failures()
        return True

    def _cap_failures(self) -> bool:
        failures = sorted(
            (
                entry
                for entry in self.entries.values()
                if entry.type == "action_failed"
                and not (entry.resolved and self._retains_action(entry.key))
            ),
            key=lambda entry: (entry.created_at, entry.key),
            reverse=True,
        )
        for entry in failures[MAX_FAILED_NOTICES:]:
            del self.entries[entry.key]
        return len(failures) > MAX_FAILED_NOTICES

    def _cap_one_shot(self, container: str) -> None:
        # Archived notices were already seen: they go before any unseen one,
        # oldest first within each.
        live = sorted(
            (
                e
                for e in self.entries.values()
                if e.type in BOUNDED_ONE_SHOT_TYPES and not e.resolved
            ),
            key=lambda e: (not e.archived, e.created_at),
        )
        mine = [e for e in live if e.container == container]
        for entry in mine[: max(0, len(mine) - MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER)]:
            del self.entries[entry.key]
            live.remove(entry)
        for entry in live[: max(0, len(live) - MAX_UNRESOLVED_ONE_SHOT)]:
            del self.entries[entry.key]

    def _end_cooling(self, key: str) -> None:
        """Drop a cooling episode's notice, remembering the episode as ended."""
        del self.entries[key]
        parts = json.loads(key)
        self._cooled[tuple(parts[1:-1])] = parts[-1]

    def resolve(self, key: str) -> bool:
        held = self.entries.get(key)
        if held is None or held.resolved:
            return False
        self.entries[key] = replace(held, resolved=True)
        self._hook_bodies.pop(key, None)
        return True

    def archive(self, key: str) -> bool:
        """Put a pending notice away without resolving it: it stays answerable."""
        held = self.entries.get(key)
        if held is None or held.resolved or held.archived:
            return False
        self.entries[key] = replace(held, archived=True)
        return True

    def _drop_orphan_questions(self, snapshot: Snapshot) -> bool:
        """Drop unanswered question sets whose container instance is gone.

        A question set ends only through its session, so once its container is
        destroyed nothing can answer it and it would hold the tab count for good.
        The instance is the key's (name, uuid): a same-name container made anew
        does not keep the old set alive. A gather can miss a live container (its
        repository briefly unloadable), so only an absence lasting
        ``ORPHAN_QUESTIONS_AFTER`` over ``ORPHAN_QUESTIONS_SNAPSHOTS`` gathers
        counts. A resolved set is never dropped here: it is the record that
        makes a discard final, and it ages out with the other resolved notices.
        """
        present = {
            (container.name, container.uuid or "")
            for group in snapshot.groups
            for container in group.containers
        }
        changed = False
        for key, entry in list(self.entries.items()):
            if (
                entry.type != "questions"
                or entry.session is None
                or entry.resolved
                or _instance(key) in present
            ):
                self._absent.pop(key, None)
                continue
            since, seen = self._absent.get(key, (snapshot.gathered_at, 0))
            self._absent[key] = (since, seen + 1)
            if (
                seen + 1 >= ORPHAN_QUESTIONS_SNAPSHOTS
                and snapshot.gathered_at - since >= ORPHAN_QUESTIONS_AFTER
            ):
                del self.entries[key]
                del self._absent[key]
                changed = True
        for key in self._absent.keys() - self.entries.keys():
            del self._absent[key]
        return changed

    def observe(self, snapshot: Snapshot) -> bool:
        # A failure acknowledgment rejoins ordinary history once its action is gone.
        failure_pruned = self._cap_failures()
        active: set[str] = set()
        # Question sets a session shows now: their discard record stays while
        # it does, or the next gather would republish a dismissed set.
        shown_questions: set[str] = set()
        cooling: set[str] = set()
        seen_sessions: set[tuple[str, ...]] = set()
        changed = self._initial_failure_prune or failure_pruned
        self._initial_failure_prune = False
        self._pending_hooks = {
            key: pending
            for key, pending in self._pending_hooks.items()
            if pending[0] > snapshot.gathered_at
        }
        self._session_keys.clear()
        for group in snapshot.groups:
            for container in group.containers:
                session_count = sum(summary.count for summary in container.agent_status)
                for summary in container.agent_status:
                    for session in summary.sessions:
                        if session.session_id is None:
                            continue
                        identity = (
                            container.name,
                            container.uuid or "",
                            summary.agent,
                            session.session_id,
                        )
                        waiting_key = source_key("waiting", *identity)
                        seen_sessions.add(identity)
                        self._session_keys[
                            (
                                container.name,
                                session.session_id,
                                summary.agent,
                                group.prefix,
                                str(group.repo_root) if group.repo_root else None,
                            )
                        ] = waiting_key
                        template = UserNotification(
                            key="",
                            type="waiting",
                            title="",
                            body=None,
                            container=container.name,
                            session=session.session_id,
                            created_at=snapshot.gathered_at,
                            prefix=group.prefix,
                            repo_root=str(group.repo_root) if group.repo_root else None,
                            agent=summary.agent,
                        )
                        held = self.entries.get(waiting_key)
                        if (
                            session.state == "waiting"
                            and waiting_key in self._waiting
                            and (held is None or held.resolved)
                        ):
                            active.add(waiting_key)  # dismissed in this episode
                        elif session.state == "waiting":
                            key = waiting_key
                            pending = self._pending_hooks.pop(key, None)
                            if pending is not None:
                                self._hook_bodies[key] = pending[1]
                            active.add(key)
                            task = session.latest_task
                            if task is None and held is not None and not held.resolved:
                                task = held.body  # A missed activity read is not a new notice.
                            changed |= self.publish(
                                replace(
                                    template,
                                    key=key,
                                    type="waiting",
                                    title=_notice_title(
                                        container.name, "is waiting", session.title, session_count
                                    ),
                                    body=self._hook_bodies.get(key, task),
                                )
                            )
                        reading = session_cache(session, snapshot.gathered_at)
                        if (
                            session.state in ("waiting", "idle")
                            and reading is not None
                            and reading.state == "cooling"
                        ):
                            # One notice per episode: the last event names it, so a
                            # resolved one is final and a new turn starts a new one.
                            episode = reading.last_event_at.isoformat()
                            key = source_key("cache_cooling", *identity, episode)
                            cooling.add(key)
                            if key not in self.entries and self._cooled.get(identity) != episode:
                                changed |= self.publish(
                                    replace(
                                        template,
                                        key=key,
                                        type="cache_cooling",
                                        stale_after=reading.expires_at,
                                        title=_notice_title(
                                            container.name,
                                            "prompt cache is cooling",
                                            session.title,
                                            session_count,
                                        ),
                                    )
                                )
                        if session.questions_known:
                            key = source_key("questions", *identity, session.question_source or "")
                            for held in list(self.entries.values()):
                                if (
                                    held.type == "questions"
                                    and held.container == container.name
                                    and held.session == session.session_id
                                    and held.agent == summary.agent
                                    and held.key != key
                                ):
                                    changed |= self.resolve(held.key)
                            if session.question_source:
                                shown_questions.add(key)
                                current = self.entries.get(key)
                                # A deliberate discard is final for that source message.
                                if current is None or not current.resolved:
                                    changed |= self.publish(
                                        replace(
                                            template,
                                            key=key,
                                            type="questions",
                                            title=_notice_title(
                                                container.name,
                                                "has questions",
                                                session.title,
                                                session_count,
                                            ),
                                            body=session.question_title,
                                            source=session.question_source,
                                        )
                                    )
        # (A dismissed notice the resolved-history bound dropped stays dismissed.)
        self._waiting = active
        for key, entry in list(self.entries.items()):
            if entry.type == "waiting" and key not in active:
                changed |= self.resolve(key)
            elif entry.type == "cache_cooling" and key not in cooling:
                # A dismissed episode stays (resolved) while it cools: that
                # record keeps it dismissed across a service restart.
                self._end_cooling(key)
                changed = True
        self._cooled = {
            identity: episode
            for identity, episode in self._cooled.items()
            if identity in seen_sessions
        }
        changed |= self._drop_orphan_questions(snapshot)
        if self.archive_expiry is not None:
            archive_cutoff = snapshot.gathered_at - self.archive_expiry
            for entry in list(self.entries.values()):
                if entry.type in ARCHIVE_NOTICE_TYPES and entry.created_at < archive_cutoff:
                    changed |= self.resolve(entry.key)
        cutoff = snapshot.gathered_at - MAX_RESOLVED_AGE
        resolved = sorted(
            (
                entry
                for entry in self.entries.values()
                if entry.resolved
                and entry.key not in shown_questions
                and not self._retains_action(entry.key)
                and entry.type != "cache_cooling"
            ),
            key=lambda entry: entry.created_at,
            reverse=True,
        )
        for index, entry in enumerate(resolved):
            if index >= MAX_RESOLVED or entry.created_at < cutoff:
                del self.entries[entry.key]
                changed = True
        return changed
