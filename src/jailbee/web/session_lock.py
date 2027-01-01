"""The per-session screen lock (#206): a PIN and an idle time on one web session.

`SessionLock` owns every lock rule; `SessionStore` (token lifetime) knows
nothing of it. The lock lives in nullable ``lock_*`` columns of the session's
own `WebSession` row, so revoking or expiring the session removes its lock.
Locked is derived from the row on each ask, never set by a timer.

The PIN is stored only as a salted scrypt hash and compared in constant time.
No result, error or log line carries it.

Every PIN-checking call goes through `SessionLock._check_pin`: one failure
count per session, persisted on the row (it survives a restart) and backed by a
`RateLimiter` bucket per session (the wait between guesses, in memory). The
`MAX_FAILURES`-th consecutive wrong PIN revokes the session.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from sqlalchemy import func
from sqlmodel import Session, col, select, update

from jailbee.db.models import WebSession
from jailbee.web import auth_admin
from jailbee.web.auth import Clock, RateLimiter, token_hash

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

LOCK_BACKOFF_THRESHOLD = 2
"""The first typo costs no wait; from the second wrong PIN on, one is imposed."""

LOCK_BACKOFF_BASE = 2.0
"""The wait after the second wrong PIN, in seconds; each further one doubles it."""

LOCK_BACKOFF_CAP = 60.0

LOCK_MAX_ATTEMPTS = 10
"""PIN checks per session per minute, right or wrong."""


def lock_limiter(monotonic: Callable[[], float] = time.monotonic) -> RateLimiter:
    """The wait between PIN guesses, one bucket per session."""
    return RateLimiter(
        monotonic,
        max_attempts=LOCK_MAX_ATTEMPTS,
        window=60.0,
        backoff_threshold=LOCK_BACKOFF_THRESHOLD,
        backoff_base=LOCK_BACKOFF_BASE,
        backoff_cap=LOCK_BACKOFF_CAP,
    )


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


class NothingToChangeError(LockError):
    """A change asked for neither a new PIN nor a new idle time."""


class NoSessionError(LockError):
    """The token names no session."""


@dataclass(frozen=True)
class LockStatus:
    """What the session's owner may know about its lock."""

    state: LockState
    idle_seconds: int | None
    forced: bool
    """Locked by Lock now rather than by idle time."""
    unlocks: int = 0
    """How often the session has been unlocked in this server process, read
    together with ``state``. A reader that finds it changed may have missed a
    lock, even if it only ever saw the session unlocked (#289). An unlock of an
    unlocked session counts too: whoever gave the PIN was at a lock screen."""


@dataclass(frozen=True)
class PinResult:
    """The outcome of a PIN-checking call (`unlock`, `change`, `clear`).

    ``attempts_remaining`` and ``retry_after`` (seconds) are what the UI shows
    after a wrong PIN, or with a refused try during the wait (the PIN then was
    not checked); None and 0.0 when they do not apply. ``revoked``: this wrong
    PIN was the last allowed, and the session is gone. ``checked``: the PIN
    was compared; False for a try refused during the wait.
    """

    ok: bool
    attempts_remaining: int | None = None
    retry_after: float = 0.0
    revoked: bool = False
    checked: bool = True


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


def has_lock(row: WebSession) -> bool:
    """Whether the session has a screen lock: the one test of it."""
    return row.lock_pin_hash is not None


class SessionLock:
    """Screen locks of web sessions, in the state database."""

    def __init__(self, engine: Engine, clock: Clock, limiter: RateLimiter | None = None) -> None:
        self._engine = engine
        self._clock = clock
        self._limiter = limiter if limiter is not None else lock_limiter()
        self._reserve_lock = threading.Lock()
        # Unlocks per token hash. In memory: only this process unlocks, and its
        # restart ends every connection that compares them.
        self._unlocks: dict[str, int] = {}
        self._unlocks_lock = threading.Lock()

    def _row_by_hash(self, s: Session, login: str) -> WebSession | None:
        if not login:
            return None
        return s.exec(select(WebSession).where(WebSession.token_hash == login)).first()

    def _row(self, s: Session, token: str) -> WebSession | None:
        return self._row_by_hash(s, token_hash(token)) if token else None

    def _session_row(self, s: Session, token: str) -> WebSession:
        """The session's row; `NoSessionError` when the token names none."""
        row = self._row(s, token)
        if row is None:
            raise NoSessionError("No such session.")
        return row

    def _locked_row(self, s: Session, token: str) -> WebSession:
        """The row of a session that has a lock; `LockConflictError` without one."""
        row = self._session_row(s, token)
        if not has_lock(row):
            raise LockConflictError("This session has no lock.")
        return row

    def _locked(self, row: WebSession) -> bool:
        """Locked by Lock now, or idle for longer than the idle time."""
        if row.lock_forced_at is not None:
            return True
        if row.lock_idle_seconds is None or row.lock_last_activity_at is None:
            return False
        idle = timedelta(seconds=row.lock_idle_seconds)
        return self._clock() - row.lock_last_activity_at > idle

    def _state_of(self, row: WebSession | None) -> LockState:
        if row is None or not has_lock(row):
            return "none"
        return "locked" if self._locked(row) else "unlocked"

    def status(self, token: str) -> LockStatus | None:
        """The lock of the session ``token`` names; None if there is no such session."""
        with Session(self._engine) as s:
            # The connection first: an unlock waiting for the lock holds one of
            # the pool's, so waiting for the pool inside could be a deadlock.
            s.connection()
            with self._unlocks_lock:
                row = self._row(s, token)
                unlocks = self.unlocks(token)
            if row is None:
                return None
            if not has_lock(row):
                return LockStatus("none", None, forced=False, unlocks=unlocks)
            return LockStatus(
                self._state_of(row),
                row.lock_idle_seconds,
                forced=row.lock_forced_at is not None,
                unlocks=unlocks,
            )

    def unlocks(self, token: str) -> int:
        """`LockStatus.unlocks` alone: where a new reader starts comparing from."""
        return self._unlocks.get(token_hash(token), 0)

    def _commit_unlock(self, s: Session, token: str) -> None:
        """Commit the end of a lock and count it, as one step for `status`.

        Flushed first: that waits for SQLite's write lock, and `status` must not
        wait with it. Whoever then waits here holds the write lock, but never for
        a holder of ``_unlocks_lock`` that needs it: `status` only reads, and
        another unlock got here with its own write done."""
        login = token_hash(token)
        s.flush()
        with self._unlocks_lock:
            s.commit()
            self._unlocks[login] = self._unlocks.get(login, 0) + 1

    def _commit_change(self, s: Session, token: str, was_locked: bool) -> None:
        """Commit a change that restarts the idle time: it ends a lock only if
        that time ran out while the PIN was being checked."""
        if was_locked:
            self._commit_unlock(s, token)
        else:
            s.commit()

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
            row = self._session_row(s, token)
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
            row = self._session_row(s, token)
            if has_lock(row):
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
            row = self._locked_row(s, token)
            if row.lock_forced_at is None:
                row.lock_forced_at = self._clock()
                s.add(row)
                s.commit()

    def _check_pin(self, token: str, pin: str, *, source: str = "") -> PinResult:
        """Check the session's PIN, counting a wrong one toward `MAX_FAILURES`.

        The one PIN check every PIN-asking call shares. During the session's
        backoff the PIN is not checked at all and nothing is counted.
        Otherwise an attempt is reserved on the row first, in one guarded
        statement, and only then is the PIN compared: the persisted count is
        the gate, so even a parallel burst gets at most `MAX_FAILURES`
        comparisons. A right PIN resets the count; a wrong one keeps its
        reservation, and the one that reached `MAX_FAILURES` revokes the session
        (taking its lock and, by schema trigger, its push subscription) and
        records a ``lock_revoke`` audit event.
        """
        login = token_hash(token)
        with Session(self._engine) as s:
            stored = self._locked_row(s, token).lock_pin_hash
            assert stored is not None  # _locked_row refuses a session without a lock
        bucket = f"lock:{login}"
        wait = self._limiter.check(bucket)
        if wait > 0:
            return PinResult(False, self._remaining(login), wait, checked=False)
        failures = self._reserve_attempt(login)
        if failures is None:
            # Every allowed attempt is already being checked.
            return PinResult(False, 0, max(self._limiter.wait(bucket), 1.0), checked=False)
        if pin_matches(pin, stored):
            self._limiter.settle(bucket)
            self._set_failures(login, 0)
            return PinResult(ok=True)
        self._limiter.failed(bucket)
        if failures < MAX_FAILURES:
            return PinResult(False, MAX_FAILURES - failures, self._limiter.wait(bucket))
        self._revoke(login, source)
        self._limiter.forget(bucket)
        return PinResult(False, 0, revoked=True)

    def _reserve_attempt(self, login: str) -> int | None:
        """Count one attempt, unless `MAX_FAILURES` are counted already; the
        count it makes, or None when none was left.

        The guarded UPDATE is the gate. Reading the count back is serialised
        in-process: SQLite's RETURNING under concurrent writers proved
        unreliable (#206 review)."""
        failures = func.coalesce(WebSession.lock_failures, 0)
        with self._reserve_lock, Session(self._engine) as s:
            reserved = s.exec(
                update(WebSession)
                .where(col(WebSession.token_hash) == login, failures < MAX_FAILURES)
                .values(lock_failures=failures + 1)
            )
            s.commit()
            if reserved.rowcount != 1:
                return None
            row = self._row_by_hash(s, login)
            return None if row is None else row.lock_failures or 0

    def _set_failures(self, login: str, failures: int) -> None:
        with Session(self._engine) as s:
            s.exec(
                update(WebSession)
                .where(col(WebSession.token_hash) == login)
                .values(lock_failures=failures)
            )
            s.commit()

    def _remaining(self, login: str) -> int:
        with Session(self._engine) as s:
            row = self._row_by_hash(s, login)
            failures = (row.lock_failures or 0) if row is not None else MAX_FAILURES
        return max(MAX_FAILURES - failures, 0)

    def _revoke(self, login: str, source: str) -> None:
        """End the session after its last allowed wrong PIN, and audit it."""
        with Session(self._engine) as s:
            row = self._row_by_hash(s, login)
            if row is None:
                return
            device_name = row.device_name
            s.delete(row)
            s.commit()
        auth_admin.record_event(
            self._engine,
            "lock_revoke",
            clock=self._clock,
            method="pin",
            device_name=device_name,
            source=source,
        )

    def unlock(self, token: str, pin: str, *, source: str = "") -> PinResult:
        """Open the session with its PIN. A right PIN also restarts the idle time."""
        result = self._check_pin(token, pin, source=source)
        if not result.ok:
            return result
        with Session(self._engine) as s:
            row = self._session_row(s, token)
            row.lock_forced_at = None
            row.lock_last_activity_at = self._clock()
            s.add(row)
            self._commit_unlock(s, token)
        return result

    def change(
        self,
        token: str,
        current_pin: str,
        new_pin: str | None = None,
        idle_seconds: int | None = None,
        *,
        source: str = "",
    ) -> PinResult:
        """Change the PIN, the idle time or both, after the current PIN checks out.

        The new values are validated first, so a malformed request is refused
        without costing an attempt. A wrong current PIN is counted and may
        revoke the session exactly as in `unlock`; nothing is changed then.
        """
        if new_pin is None and idle_seconds is None:
            raise NothingToChangeError("Give a new PIN, a new idle time or both.")
        if new_pin is not None:
            validate_pin(new_pin)
        if idle_seconds is not None:
            validate_idle(idle_seconds)
        result = self._check_pin(token, current_pin, source=source)
        if not result.ok:
            return result
        hashed = hash_pin(new_pin) if new_pin is not None else None
        with Session(self._engine) as s:
            row = self._session_row(s, token)
            was_locked = self._locked(row)
            if hashed is not None:
                row.lock_pin_hash = hashed
            if idle_seconds is not None:
                row.lock_idle_seconds = idle_seconds
            row.lock_last_activity_at = self._clock()
            s.add(row)
            self._commit_change(s, token, was_locked)
        return result

    def clear(self, token: str, current_pin: str, *, source: str = "") -> PinResult:
        """Remove the lock, after the current PIN checks out."""
        result = self._check_pin(token, current_pin, source=source)
        if not result.ok:
            return result
        with Session(self._engine) as s:
            row = self._session_row(s, token)
            was_locked = self._locked(row)
            row.lock_pin_hash = None
            row.lock_idle_seconds = None
            row.lock_last_activity_at = None
            row.lock_forced_at = None
            row.lock_failures = 0
            s.add(row)
            self._commit_change(s, token, was_locked)
        return result
