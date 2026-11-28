"""State-service-owned user notification production; frontends only consume it."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from datetime import timedelta

from jailbee.state_service.protocol import Snapshot, UserNotification

MAX_RESOLVED = 100
MAX_RESOLVED_AGE = timedelta(days=7)


def source_key(source: str, *identity: str) -> str:
    """Unambiguous stable identity, including the container incarnation and agent."""
    return json.dumps([source, *identity], separators=(",", ":"))


class NotificationProducer:
    def __init__(self, entries: Iterable[UserNotification] = ()) -> None:
        self.entries = {entry.key: entry for entry in entries}

    def publish(self, entry: UserNotification) -> bool:
        """Insert or refine a source; preserve the original creation time while pending."""
        held = self.entries.get(entry.key)
        if held is not None and not held.resolved and not entry.resolved:
            entry = replace(entry, created_at=held.created_at)
        if entry == held:
            return False
        self.entries[entry.key] = entry
        return True

    def resolve(self, key: str) -> bool:
        held = self.entries.get(key)
        if held is None or held.resolved:
            return False
        self.entries[key] = replace(held, resolved=True)
        return True

    def observe(self, snapshot: Snapshot) -> bool:
        active: set[str] = set()
        changed = False
        for group in snapshot.groups:
            for container in group.containers:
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
                        if session.state == "waiting":
                            key = source_key("waiting", *identity)
                            active.add(key)
                            changed |= self.publish(
                                replace(
                                    template,
                                    key=key,
                                    type="waiting",
                                    title=(
                                        f"{container.name}: session {session.session_id} is waiting"
                                    ),
                                    body=session.latest_task,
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
                                current = self.entries.get(key)
                                # A deliberate discard is final for that source message.
                                if current is None or not current.resolved:
                                    changed |= self.publish(
                                        replace(
                                            template,
                                            key=key,
                                            type="questions",
                                            title=(
                                                f"{container.name}: session "
                                                f"{session.session_id} has questions"
                                            ),
                                            body=session.question_title,
                                            source=session.question_source,
                                        )
                                    )
        for key, entry in list(self.entries.items()):
            if entry.type == "waiting" and key not in active:
                changed |= self.resolve(key)
        cutoff = snapshot.gathered_at - MAX_RESOLVED_AGE
        resolved = sorted(
            (entry for entry in self.entries.values() if entry.resolved),
            key=lambda entry: entry.created_at,
            reverse=True,
        )
        for index, entry in enumerate(resolved):
            if index >= MAX_RESOLVED or entry.created_at < cutoff:
                del self.entries[entry.key]
                changed = True
        return changed
