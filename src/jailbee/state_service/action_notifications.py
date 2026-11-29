"""Translate completed dashboard actions into user notifications."""

from __future__ import annotations

from datetime import UTC, datetime

from jailbee.state_service.notifications import source_key
from jailbee.state_service.protocol import ActionEntry, UserNotification


def action_key(entry_id: int) -> str:
    return source_key("action", str(entry_id))


def action_notification(entry: ActionEntry) -> UserNotification:
    success = entry.state == "done"
    return UserNotification(
        key=action_key(entry.entry_id),
        type="action_succeeded" if success else "action_failed",
        container=entry.target,
        session=None,
        title=f"Action {'succeeded' if success else 'failed'}: {' '.join(entry.argv)}",
        body=entry.error or entry.refused,
        created_at=entry.finished_at or datetime.now(UTC),
        prefix=entry.prefix,
        repo_root=entry.repo_root or None,
    )
