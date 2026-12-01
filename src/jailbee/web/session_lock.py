"""The per-session screen lock (#206): a PIN and an idle time on one web session.

`SessionLock` owns every lock rule; `SessionStore` (token lifetime) knows
nothing of it. The lock lives in nullable ``lock_*`` columns of the session's
own `WebSession` row, so revoking or expiring the session removes its lock.
Locked is derived from the row on each ask, never set by a timer.

The PIN is stored only as a salted scrypt hash and compared in constant time.
No result, error or log line carries it.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from sqlmodel import Session, select

from jailbee.db.models import WebSession
from jailbee.web.auth import Clock, token_hash

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

LockState = Literal["none", "unlocked", "locked"]
"""``none``: the session has no lock. ``locked``: only unlock, log out and
lock status may be used."""

PIN_MIN_DIGITS = 4
PIN_MAX_DIGITS = 12

IDLE_CHOICES = (60, 300, 600, 1800, 3600)
"""The idle times a lock may have, in seconds (1, 5, 10, 30, 60 minutes)."""

DEFAULT_IDLE_SECONDS = 600

MAX_FAILURES = 5
"""Consecutive wrong PINs that end the session (#206 ticket 02)."""

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_HASH_BYTES = 32


class LockError(Exception):
    """A lock request this session cannot make. Never carries a PIN."""


class InvalidPinError(LockError):
    """The PIN is not 4-12 digits."""


class InvalidIdleError(LockError):
    """The idle time is not one of `IDLE_CHOICES`."""


class LockConflictError(LockError):
    """The session has a lock where none may be, or none where one must be."""


class NoSessionError(LockError):
    """The token names no session."""


@dataclass(frozen=True)
class LockStatus:
    """What the session's owner may know about its lock."""

    state: LockState
    idle_seconds: int | None
    forced: bool
    """Locked by Lock now rather than by idle time."""


@dataclass(frozen=True)
class PinResult:
    """The outcome of a PIN-checking call (`unlock`; later `change`, `clear`).

    ``attempts_remaining`` and ``retry_after`` (seconds) are what the UI shows
    after a wrong PIN; None and 0.0 when they do not apply.
    """

    ok: bool
    attempts_remaining: int | None = None
    retry_after: float = 0.0


def validate_pin(pin: str) -> None:
    """Raise `InvalidPinError` unless ``pin`` is 4-12 ASCII digits."""
    if not (PIN_MIN_DIGITS <= len(pin) <= PIN_MAX_DIGITS) or not all(
        c in "0123456789" for c in pin
    ):
        raise InvalidPinError(f"The PIN must be {PIN_MIN_DIGITS}-{PIN_MAX_DIGITS} digits.")


def validate_idle(idle_seconds: int) -> None:
    if idle_seconds not in IDLE_CHOICES:
        raise InvalidIdleError("The idle time must be 1, 5, 10, 30 or 60 minutes.")


def hash_pin(pin: str) -> str:
    """``scrypt$n$r$p$salt$hash`` (hex) of ``pin`` with a fresh random salt."""
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        pin.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_HASH_BYTES
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def pin_matches(pin: str, stored: str) -> bool:
    """Whether ``pin`` hashes to ``stored``; compared in constant time."""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest)
        actual = hashlib.scrypt(
            pin.encode(),
            salt=bytes.fromhex(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


def _has_lock(row: WebSession) -> bool:
    return row.lock_pin_hash is not None


class SessionLock:
    """Screen locks of web sessions, in the state database."""

    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    def _row_by_hash(self, s: Session, login: str) -> WebSession | None:
        if not login:
            return None
        return s.exec(select(WebSession).where(WebSession.token_hash == login)).first()

    def _row(self, s: Session, token: str) -> WebSession | None:
        return self._row_by_hash(s, token_hash(token)) if token else None

    def _locked(self, row: WebSession) -> bool:
        """Locked by Lock now, or idle for longer than the idle time."""
        if row.lock_forced_at is not None:
            return True
        if row.lock_idle_seconds is None or row.lock_last_activity_at is None:
            return False
        idle = timedelta(seconds=row.lock_idle_seconds)
        return self._clock() - row.lock_last_activity_at > idle

    def _state_of(self, row: WebSession | None) -> LockState:
        if row is None or not _has_lock(row):
            return "none"
        return "locked" if self._locked(row) else "unlocked"

    def status(self, token: str) -> LockStatus | None:
        """The lock of the session ``token`` names; None if there is no such session."""
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                return None
            if not _has_lock(row):
                return LockStatus("none", None, forced=False)
            return LockStatus(
                self._state_of(row),
                row.lock_idle_seconds,
                forced=row.lock_forced_at is not None,
            )

    def state(self, token: str) -> LockState:
        """``none`` also for a token that names no session: the caller authenticates."""
        return self.state_of_login(token_hash(token)) if token else "none"

    def state_of_login(self, login: str) -> LockState:
        """``state`` for a stored token hash (what a push target carries); ``none``
        for a hash that names no session. The one derivation of locked."""
        with Session(self._engine) as s:
            return self._state_of(self._row_by_hash(s, login))

    def touch(self, token: str) -> None:
        """Record human activity, restarting the idle time. Ignored while
        locked (only a right PIN unlocks) and for a session with no lock."""
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                raise NoSessionError("No such session.")
            if self._state_of(row) != "unlocked":
                return
            row.lock_last_activity_at = self._clock()
            s.add(row)
            s.commit()

    def configure(self, token: str, pin: str, idle_seconds: int = DEFAULT_IDLE_SECONDS) -> None:
        """Turn the lock on, unlocked, for a session that has none."""
        validate_pin(pin)
        validate_idle(idle_seconds)
        hashed = hash_pin(pin)
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                raise NoSessionError("No such session.")
            if _has_lock(row):
                raise LockConflictError("This session already has a lock.")
            row.lock_pin_hash = hashed
            row.lock_idle_seconds = idle_seconds
            row.lock_last_activity_at = self._clock()
            row.lock_forced_at = None
            row.lock_failures = 0
            s.add(row)
            s.commit()

    def lock_now(self, token: str) -> None:
        """Lock the session at once; it needs a lock."""
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                raise NoSessionError("No such session.")
            if not _has_lock(row):
                raise LockConflictError("This session has no lock.")
            if row.lock_forced_at is None:
                row.lock_forced_at = self._clock()
                s.add(row)
                s.commit()

    def unlock(self, token: str, pin: str) -> PinResult:
        """Open the session with its PIN. A right PIN also restarts the idle time."""
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                raise NoSessionError("No such session.")
            if row.lock_pin_hash is None:
                raise LockConflictError("This session has no lock.")
            stored = row.lock_pin_hash
        if not pin_matches(pin, stored):
            return PinResult(ok=False)
        with Session(self._engine) as s:
            row = self._row(s, token)
            if row is None:
                raise NoSessionError("No such session.")
            row.lock_forced_at = None
            row.lock_last_activity_at = self._clock()
            row.lock_failures = 0
            s.add(row)
            s.commit()
        return PinResult(ok=True)
