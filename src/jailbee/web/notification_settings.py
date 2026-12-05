"""Per-login notification preferences, shared by browser delivery and Web Push.

The key is WebSession.id, never the bearer secret. The table and the trigger
that deletes a login's row with the login are part of the versioned schema
(`jailbee.db.models.WebNotificationSettingsRow`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Table, select

from jailbee.db.models import WebNotificationSettingsRow
from jailbee.notification_types import (
    DEFAULT_NOTIFICATION_TYPES,
    NOTIFICATION_TYPES,
    NotificationType,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


DEFAULT_TOAST_TYPES: tuple[NotificationType, ...] = (
    "questions",
    "waiting",
    "action_failed",
    "agent",
)


class NotificationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    browser_enabled: bool = False
    enabled_types: list[NotificationType] = Field(
        default_factory=lambda: list(DEFAULT_NOTIFICATION_TYPES),
        max_length=len(NOTIFICATION_TYPES),
    )
    toast_types: list[NotificationType] = Field(
        default_factory=lambda: list(DEFAULT_TOAST_TYPES),
        max_length=len(NOTIFICATION_TYPES),
    )


class NotificationSettingsStore:
    """Read/write preferences by login DB identity; callers authenticate first.

    An absent row means defaults. Consumers (including push) can call get(id)
    without ever holding or storing a session token. Anonymous identity 0 is
    deliberately unsupported, rather than sharing preferences across devices.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        # SQLModel creates the SQLAlchemy table at runtime.
        self._table: Table = WebNotificationSettingsRow.__table__  # type: ignore[attr-defined]

    def get(self, session_id: int) -> NotificationSettings:
        if session_id <= 0:
            raise ValueError("A stored login session is required")
        with self._engine.connect() as conn:
            raw = conn.execute(
                select(self._table.c.settings_json).where(self._table.c.session_id == session_id)
            ).scalar_one_or_none()
        return NotificationSettings.model_validate_json(raw) if raw else NotificationSettings()

    def put(self, session_id: int, settings: NotificationSettings) -> NotificationSettings:
        if session_id <= 0:
            raise ValueError("A stored login session is required")
        from sqlalchemy.dialects.sqlite import insert

        statement = insert(self._table).values(
            session_id=session_id, settings_json=settings.model_dump_json()
        )
        with self._engine.begin() as conn:
            conn.execute(
                statement.on_conflict_do_update(
                    index_elements=["session_id"],
                    set_={"settings_json": statement.excluded.settings_json},
                )
            )
        return settings.model_copy(deep=True)
