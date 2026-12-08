"""Translate dashboard action lifecycle events into user notifications."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from jailbee.state_service.notifications import source_key
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, UserNotification


def action_key(entry_id: int) -> str:
    return source_key("action", str(entry_id))


def action_notification(entry: ActionEntry) -> UserNotification:
    success = entry.state == "done"
    outcome = (
        "succeeded"
        if success
        else "cancelled"
        if entry.state == "cancelled" or entry.cancelled
        else "failed"
    )
    return UserNotification(
        key=action_key(entry.entry_id),
        type="action_succeeded" if success else "action_failed",
        container=entry.target,
        session=None,
        title=f"Action {outcome}: {' '.join(entry.argv)}",
        body=entry.error or entry.refused,
        created_at=entry.finished_at or datetime.now(UTC),
        prefix=entry.prefix,
        repo_root=entry.repo_root or None,
    )


def action_entry_id(key: str) -> int | None:
    """The entry id an action notice key (``action_key``) names, or None."""
    if not key.startswith('["action",'):
        return None
    try:
        _, entry = json.loads(key)
        return int(entry)
    except (TypeError, ValueError):
        return None


def command_question_id(key: str) -> tuple[int, int] | None:
    if not key.startswith('["command_question",'):
        return None
    try:
        _, entry, question = json.loads(key)
        return int(entry), int(question)
    except (TypeError, ValueError):
        return None


def command_question_key(question: ActionQuestion) -> str:
    return source_key("command_question", str(question.entry_id), str(question.question_id))


def command_question_notification(entry: ActionEntry, question: ActionQuestion) -> UserNotification:
    # Only the question text: prompt details, options, defaults and answers
    # can contain data not meant for a lock screen.
    return UserNotification(
        key=command_question_key(question),
        type="questions",
        container=entry.target if entry.repo_root else "",
        session=None,
        title=f"jailbee {' '.join(entry.argv)}"[:120],
        body=question.prompt.question[:200],
        created_at=datetime.now(UTC),
        prefix=entry.prefix,
        repo_root=entry.repo_root or None,
    )
