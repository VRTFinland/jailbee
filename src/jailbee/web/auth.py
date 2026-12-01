"""Web dashboard login: the one-time PIN, session tokens and the guess limit.

Ported from codereader's `auth.py` (ADR 0005) and adapted: no module state
(the PIN lives in a `PinHolder` the app is given), an injected clock, and
sessions in JailBee's own database (`db.models.WebSession`), stored as token
hashes with a device name.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from sqlalchemy import case, update
from sqlmodel import Session, col, delete, select

from jailbee.db.models import WebSession

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

SESSION_TTL = timedelta(days=30)
"""How long a session lives after its last use (sliding)."""

Clock = Callable[[], datetime]
"""Returns the current time, timezone-aware UTC."""

RotationReason = Literal["login", "wrong guess"]


def utcnow() -> datetime:
    return datetime.now(UTC)


def random_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


class PinHolder:
    """The current one-time PIN.

    A PIN is spent by any attempt: a correct one logs in, a wrong one is
    refused. Either way a new PIN replaces it and ``on_rotate`` announces it
    (the server prints it), so a guesser never gets a second try at the same
    PIN. Thread-safe: login requests run in a thread pool.
    """

    def __init__(
        self,
        *,
        generate: Callable[[], str] = random_pin,
        on_rotate: Callable[[str, RotationReason], None] | None = None,
    ) -> None:
        self._generate = generate
        self._on_rotate = on_rotate
        self._lock = threading.Lock()
        self._current = generate()

    @property
    def current(self) -> str:
        with self._lock:
            return self._current

    def attempt(self, guess: str) -> bool:
        """Spend the PIN on ``guess``; True when it matched."""
        with self._lock:
            ok = secrets.compare_digest(guess.encode(), self._current.encode())
            new = self._generate()
            while new == self._current:
                new = self._generate()
            self._current = new
        if self._on_rotate is not None:
            self._on_rotate(new, "login" if ok else "wrong guess")
        return ok


@dataclass(frozen=True)
class SessionInfo:
    """A logged-in device, as the API shows it. Never carries the token."""

    id: int
    device_name: str
    created_at: datetime
    last_used_at: datetime
    lock_idle_seconds: int | None = None
    """The session's screen lock idle time (#206); None when it has no lock."""


def token_hash(token: str) -> str:
    """The stored form of a bearer secret (session token, login link): its SHA-256 hex digest."""
    return hashlib.sha256(token.encode()).hexdigest()


def _info(row: WebSession) -> SessionInfo:
    assert row.id is not None
    return SessionInfo(row.id, row.device_name, row.created_at, row.last_used_at)


class SessionStore:
    """Session tokens in the state database, 30 days from last use."""

    def __init__(self, engine: Engine, clock: Clock, ttl: timedelta = SESSION_TTL) -> None:
        self._engine = engine
        self._clock = clock
        self._ttl = ttl

    def create(self, device_name: str) -> str:
        """A new session for ``device_name``; returns its bearer token."""
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with Session(self._engine) as s:
            s.add(
                WebSession(
                    token_hash=token_hash(token),
                    device_name=device_name,
                    created_at=now,
                    last_used_at=now,
                )
            )
            s.commit()
        return token

    def validate(self, token: str) -> SessionInfo | None:
        """The session ``token`` names, its expiry slid forward; None if none.

        An expired session is deleted, so it stays dead even if the clock
        moves back.
        """
        if not token:
            return None
        now = self._clock()
        cutoff = now - self._ttl
        hashed = token_hash(token)
        with Session(self._engine) as s:
            # Authorize and slide expiry in one statement. A concurrent revoke
            # yields no row, never an ORM write/refresh of a deleted credential.
            row = s.execute(
                update(WebSession)
                .where(col(WebSession.token_hash) == hashed, col(WebSession.last_used_at) >= cutoff)
                .values(
                    last_used_at=case(
                        (col(WebSession.last_used_at) < now, now),
                        else_=col(WebSession.last_used_at),
                    )
                )
                .returning(WebSession)
            ).scalar_one_or_none()
            info = _info(row) if row is not None else None
            if row is None:
                s.exec(
                    delete(WebSession).where(
                        col(WebSession.token_hash) == hashed, col(WebSession.last_used_at) < cutoff
                    )
                )
            s.commit()
            return info

    def rename(self, token: str, device_name: str) -> SessionInfo | None:
        """Give the session ``token`` names a new ``device_name``; None if there is none."""
        with Session(self._engine) as s:
            row = s.exec(
                select(WebSession).where(WebSession.token_hash == token_hash(token))
            ).first()
            if row is None:
                return None
            row.device_name = device_name
            s.add(row)
            s.commit()
            s.refresh(row)
            return _info(row)

    def is_active(self, token: str) -> bool:
        """Whether ``token`` still names a live session, without sliding its expiry.

        An open WebSocket asks this before each send, so a session revoked
        from the CLI (another process) stops receiving data.
        """
        cutoff = self._clock() - self._ttl
        with Session(self._engine) as s:
            row = s.exec(
                select(WebSession).where(WebSession.token_hash == token_hash(token))
            ).first()
            return row is not None and row.last_used_at >= cutoff

    def revoke(self, token: str) -> None:
        with Session(self._engine) as s:
            s.exec(delete(WebSession).where(col(WebSession.token_hash) == token_hash(token)))
            s.commit()

    def purge_expired(self) -> None:
        cutoff = self._clock() - self._ttl
        with Session(self._engine) as s:
            s.exec(delete(WebSession).where(col(WebSession.last_used_at) < cutoff))
            s.commit()


BACKOFF_THRESHOLD = 5
"""Consecutive failures of one method before a wait is imposed."""

BACKOFF_BASE = 2.0
"""The wait after the ``BACKOFF_THRESHOLD``-th failure, in seconds; each further one doubles it."""

BACKOFF_CAP = 1800.0
"""The longest wait between attempts, in seconds (30 minutes)."""


@dataclass
class _Bucket:
    attempts: deque[float]
    failures: int = 0
    blocked_until: float = 0.0
    in_flight: int = 0
    """Admitted attempts not yet settled by `failed` or `reset`."""


class RateLimiter:
    """Login attempt limits per bucket (a login method): a window and a backoff.

    At most ``max_attempts`` attempts per sliding ``window`` seconds. On top of
    that, from the ``backoff_threshold``-th consecutive failure on, the next
    attempt waits ``backoff_base`` seconds, doubling with each further failure
    up to ``backoff_cap``; a login success by any method resets every
    bucket's backoff (`reset`). Attempts refused by either
    limit are not counted and must not be checked, so they buy no guesses.
    An admitted attempt holds the bucket for the wait its failure would earn
    until ``failed`` or ``reset`` settles it, so parallel requests cannot
    share one opening.

    Each bucket counts failures on its own, so a few typos on one method cost
    another nothing. Rotation already makes each PIN guess a one-in-a-million shot;
    this bounds how many such shots a month allows. State lives in memory: a
    server restart (an upgrade, under systemd) starts every bucket afresh.
    """

    def __init__(
        self,
        monotonic: Callable[[], float],
        *,
        max_attempts: int = 5,
        window: float = 60.0,
        backoff_threshold: int = BACKOFF_THRESHOLD,
        backoff_base: float = BACKOFF_BASE,
        backoff_cap: float = BACKOFF_CAP,
    ) -> None:
        self._monotonic = monotonic
        self._max = max_attempts
        self._window = window
        self._threshold = backoff_threshold
        self._base = backoff_base
        self._cap = backoff_cap
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def _bucket(self, bucket: str) -> _Bucket:
        return self._buckets.setdefault(bucket, _Bucket(deque()))

    def check(self, bucket: str = "") -> float:
        """Admit an attempt (0.0, and counts it) or the seconds to wait before one may come."""
        now = self._monotonic()
        with self._lock:
            b = self._bucket(bucket)
            attempts = b.attempts
            while attempts and attempts[0] <= now - self._window:
                attempts.popleft()
            wait = b.blocked_until - now
            if len(attempts) >= self._max:
                wait = max(wait, attempts[0] + self._window - now)
            if wait > 0:
                return wait
            attempts.append(now)
            b.in_flight += 1
            # Charge the wait this attempt would earn by failing up front, so
            # a parallel attempt cannot slip in while this one is checked.
            b.blocked_until = now + self._wait_after(b.failures + 1)
            return 0.0

    def _wait_after(self, failures: int) -> float:
        if failures < self._threshold:
            return 0.0
        doublings = min(failures - self._threshold, 64)  # past the cap anyway; no overflow
        return float(min(self._base * 2**doublings, self._cap))

    def failed(self, bucket: str = "") -> float | None:
        """Record a failed attempt; the new wait when it lengthened the backoff, else None."""
        now = self._monotonic()
        with self._lock:
            b = self._bucket(bucket)
            b.failures += 1
            b.in_flight = max(0, b.in_flight - 1)
            wait = self._wait_after(b.failures)
            if wait > 0:
                b.blocked_until = now + wait
            return wait if wait > self._wait_after(b.failures - 1) else None

    def reset(self, settled: str | None = None) -> None:
        """A login succeeded, by any method: every bucket's backoff starts afresh.

        ``settled`` is the bucket of the attempt that just succeeded, if it
        has one (links and security keys have none). Buckets are global, not
        per source, so a guesser can hold every method at its cap; a success
        the owner can still make must therefore lift them all. Only the
        failure count and the backoff are cleared: the per-minute window still
        applies, and a bucket with another attempt still being checked keeps
        the hold that attempt earned, so a parallel guess cannot slip in.
        """
        with self._lock:
            if settled is not None:
                b = self._bucket(settled)
                b.in_flight = max(0, b.in_flight - 1)
            for b in self._buckets.values():
                b.failures = 0
                if b.in_flight == 0:
                    b.blocked_until = 0.0

    def wait(self, bucket: str = "") -> float:
        """The seconds before ``bucket`` admits its next attempt; counts nothing."""
        now = self._monotonic()
        with self._lock:
            b = self._buckets.get(bucket)
            if b is None:
                return 0.0
            wait = b.blocked_until - now
            if len(b.attempts) >= self._max:
                wait = max(wait, b.attempts[0] + self._window - now)
            return max(wait, 0.0)

    def settle(self, bucket: str) -> None:
        """An attempt in ``bucket`` succeeded: that bucket alone starts afresh.

        For buckets that each guard their own secret (a session's lock PIN),
        unlike `reset`. A parallel attempt still being checked keeps its hold.
        """
        with self._lock:
            b = self._buckets.get(bucket)
            if b is None:
                return
            b.in_flight = max(0, b.in_flight - 1)
            b.failures = 0
            if b.in_flight == 0:
                b.blocked_until = 0.0

    def forget(self, bucket: str) -> None:
        """Drop ``bucket``: what it guarded is gone."""
        with self._lock:
            self._buckets.pop(bucket, None)
