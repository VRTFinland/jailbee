"""The user notification types, defined once.

Standard library only: the host config models, the web settings, the terminal
dashboard and the state-service protocol all import it.
"""

from __future__ import annotations

from typing import Literal, get_args

NotificationType = Literal[
    "waiting", "questions", "child", "action_failed", "action_succeeded", "agent", "cache_cooling"
]
NOTIFICATION_TYPES: tuple[NotificationType, ...] = get_args(NotificationType)

DEFAULT_NOTIFICATION_TYPES: tuple[NotificationType, ...] = (
    "waiting",
    "questions",
    "child",
    "action_failed",
    "agent",
)
"""Enabled unless a device or the host config says otherwise.

Successful actions and cache cooling are opt-in.
"""

ARCHIVE_NOTICE_TYPES: frozenset[NotificationType] = frozenset(
    {"agent", "child", "action_succeeded", "cache_cooling"}
)

ONE_SHOT_TYPES: frozenset[NotificationType] = frozenset(
    {"agent", "child", "action_succeeded", "action_failed"}
)
"""Notices with no ongoing cause: they resolve when the user opens the item."""
