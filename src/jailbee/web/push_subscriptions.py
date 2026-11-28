"""Validated push addresses and additive per-login storage (never bearer tokens)."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Column, Integer, MetaData, Table, Text, select, text
from sqlalchemy.dialects.sqlite import insert

from jailbee.db.models import WebSession
from jailbee.web.auth import SESSION_TTL

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.engine import Engine


def validate_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    allowed = host in {
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "web.push.apple.com",
    }
    allowed = allowed or (host.endswith(".push.apple.com") and host != "push.apple.com")
    if (
        parsed.scheme != "https"
        or not allowed
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.fragment
        or not parsed.path
        or any(ord(c) <= 32 for c in value)
    ):
        raise ValueError("Expected a trusted HTTPS push provider endpoint")
    return value


def decode_key(value: str, size: int) -> bytes:
    decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if len(decoded) != size:
        raise ValueError("Invalid push key length")
    return decoded


class PushKeys(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    p256dh: str = Field(max_length=128)
    auth: str = Field(max_length=32)

    @field_validator("p256dh")
    @classmethod
    def public_point(cls, value: str) -> str:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(value, 65))
        return value

    @field_validator("auth")
    @classmethod
    def auth_secret(cls, value: str) -> str:
        decode_key(value, 16)
        return value


class PushSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    endpoint: str = Field(max_length=4096)
    keys: PushKeys
    expiration_time: int | float | None = Field(default=None, alias="expirationTime")

    @field_validator("endpoint")
    @classmethod
    def trusted_endpoint(cls, value: str) -> str:
        return validate_endpoint(value)


class PushTarget(NamedTuple):
    """One live login's device. ``login`` is the login's stored token hash: unlike
    the row id, which SQLite reuses, it never names a later login."""

    session_id: int
    login: str
    subscription: PushSubscription


class PushSubscriptionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        metadata = MetaData()
        self._table = Table(
            "web_push_subscriptions",
            metadata,
            Column("session_id", Integer, primary_key=True),
            Column("subscription_json", Text, nullable=False),
        )
        # Which tags each device was pushed, so a resolution closes exactly those.
        self._receipts = Table(
            "web_push_receipts",
            metadata,
            Column("session_id", Integer, primary_key=True),
            Column("endpoint", Text, primary_key=True),
            Column("tag", Text, primary_key=True),
        )
        metadata.create_all(engine, checkfirst=True)
        # SQLite can reuse deleted session ids: revoke must erase device secrets
        # and receipts, and a removed subscription takes its receipts along.
        with engine.begin() as conn:
            for statement in (
                "CREATE TRIGGER IF NOT EXISTS web_push_session_delete "
                "AFTER DELETE ON web_session BEGIN "
                "DELETE FROM web_push_subscriptions WHERE session_id = OLD.id; END",
                "CREATE TRIGGER IF NOT EXISTS web_push_receipts_session_delete "
                "AFTER DELETE ON web_session BEGIN "
                "DELETE FROM web_push_receipts WHERE session_id = OLD.id; END",
                "CREATE TRIGGER IF NOT EXISTS web_push_receipts_subscription_delete "
                "AFTER DELETE ON web_push_subscriptions BEGIN "
                "DELETE FROM web_push_receipts WHERE session_id = OLD.session_id; END",
            ):
                conn.execute(text(statement))

    def get(self, session_id: int) -> PushSubscription | None:
        with self._engine.connect() as conn:
            raw = conn.execute(
                select(self._table.c.subscription_json).where(
                    self._table.c.session_id == session_id
                )
            ).scalar_one_or_none()
        return PushSubscription.model_validate_json(raw) if raw else None

    def put(self, session_id: int, value: PushSubscription) -> None:
        if session_id <= 0:
            raise ValueError("A stored login session is required")
        statement = insert(self._table).values(
            session_id=session_id, subscription_json=value.model_dump_json(by_alias=True)
        )
        with self._engine.begin() as conn:
            # The same browser subscription must not survive under an old login.
            rows = conn.execute(
                select(self._table.c.session_id, self._table.c.subscription_json)
            ).all()
            for owner, raw in rows:
                if PushSubscription.model_validate_json(raw).endpoint == value.endpoint:
                    conn.execute(self._table.delete().where(self._table.c.session_id == owner))
            conn.execute(
                statement.on_conflict_do_update(
                    index_elements=["session_id"],
                    set_={"subscription_json": statement.excluded.subscription_json},
                )
            )

    def delete(self, session_id: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(self._table.delete().where(self._table.c.session_id == session_id))

    def remove(self, session_id: int, endpoint: str) -> None:
        """Drop a subscription the push service reported gone, unless the device
        has meanwhile enrolled a different endpoint."""
        current = self.get(session_id)
        if current is None or current.endpoint != endpoint:
            return
        with self._engine.begin() as conn:
            conn.execute(
                self._table.delete().where(
                    self._table.c.session_id == session_id,
                    self._table.c.subscription_json == current.model_dump_json(by_alias=True),
                )
            )

    def active(self, now: datetime) -> list[PushTarget]:
        """Only live logins; never slide expiry because a device received push."""
        table = WebSession.__table__  # type: ignore[attr-defined]  # SQLModel creates the SQLAlchemy table at runtime.
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(
                    self._table.c.session_id, table.c.token_hash, self._table.c.subscription_json
                )
                .join(table, self._table.c.session_id == table.c.id)
                .where(table.c.last_used_at >= now - SESSION_TTL)
            ).all()
        return [
            PushTarget(owner, login, PushSubscription.model_validate_json(raw))
            for owner, login, raw in rows
        ]

    def is_current(self, target: PushTarget, now: datetime) -> bool:
        """Whether ``target`` still names a live login with the same device, so a
        delayed retry never reaches a revoked, expired or replaced subscription."""
        return any(
            live.login == target.login
            and live.subscription.endpoint == target.subscription.endpoint
            for live in self.active(now)
            if live.session_id == target.session_id
        )

    def mark_shown(self, target: PushTarget, tag: str) -> None:
        statement = insert(self._receipts).values(
            session_id=target.session_id, endpoint=target.subscription.endpoint, tag=tag
        )
        with self._engine.begin() as conn:
            conn.execute(statement.on_conflict_do_nothing())

    def was_shown(self, target: PushTarget, tag: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(self._receipts.c.tag).where(
                    self._receipts.c.session_id == target.session_id,
                    self._receipts.c.endpoint == target.subscription.endpoint,
                    self._receipts.c.tag == tag,
                )
            ).first()
        return row is not None

    def forget(self, tag: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(self._receipts.delete().where(self._receipts.c.tag == tag))
