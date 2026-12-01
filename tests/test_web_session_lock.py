"""The per-session screen lock (#206 ticket 01): `SessionLock` against the
real state database with a fake clock."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from sqlalchemy.engine import Engine

from jailbee.db import get_engine
from jailbee.web.auth import SessionStore
from jailbee.web.session_lock import (
    InvalidIdleError,
    InvalidPinError,
    LockConflictError,
    NoSessionError,
    SessionLock,
)
from tests.web_fakes import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def engine() -> Engine:
    return get_engine()


@pytest.fixture
def sessions(engine: Engine, clock: FakeClock) -> SessionStore:
    return SessionStore(engine, clock)


@pytest.fixture
def lock(engine: Engine, clock: FakeClock) -> SessionLock:
    return SessionLock(engine, clock)


def test_a_session_without_a_lock_reports_none(sessions: SessionStore, lock: SessionLock) -> None:
    token = sessions.create("tablet")

    assert lock.state(token) == "none"


def test_configure_turns_the_lock_on_unlocked_with_its_idle_time(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")

    lock.configure(token, "2468", idle_seconds=300)

    status = lock.status(token)
    assert status is not None
    assert (status.state, status.idle_seconds) == ("unlocked", 300)


def test_lock_now_locks_and_the_right_pin_unlocks(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=600)

    lock.lock_now(token)
    assert lock.state(token) == "locked"

    assert lock.unlock(token, "2468").ok is True
    assert lock.state(token) == "unlocked"


def test_a_wrong_pin_keeps_the_session_locked(sessions: SessionStore, lock: SessionLock) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=600)
    lock.lock_now(token)

    assert lock.unlock(token, "1357").ok is False
    assert lock.unlock(token, "24680").ok is False
    assert lock.state(token) == "locked"


def test_the_lock_belongs_to_one_session(sessions: SessionStore, lock: SessionLock) -> None:
    tablet = sessions.create("tablet")
    laptop = sessions.create("laptop")
    lock.configure(tablet, "2468", idle_seconds=600)

    lock.lock_now(tablet)

    assert lock.state(laptop) == "none"
    with pytest.raises(LockConflictError):
        lock.lock_now(laptop)


@pytest.mark.parametrize("pin", ["", "123", "1234567890123", "12a4", "12 34", "١٢٣٤", "-1234"])
def test_a_pin_must_be_four_to_twelve_digits(
    sessions: SessionStore, lock: SessionLock, pin: str
) -> None:
    token = sessions.create("tablet")

    with pytest.raises(InvalidPinError):
        lock.configure(token, pin, idle_seconds=600)
    assert lock.state(token) == "none"


@pytest.mark.parametrize("pin", ["1234", "123456789012"])
def test_four_and_twelve_digits_are_accepted(
    sessions: SessionStore, lock: SessionLock, pin: str
) -> None:
    token = sessions.create("tablet")

    lock.configure(token, pin, idle_seconds=600)

    assert lock.state(token) == "unlocked"


@pytest.mark.parametrize("idle", [0, 59, 120, 3601])
def test_the_idle_time_is_one_of_the_offered_choices(
    sessions: SessionStore, lock: SessionLock, idle: int
) -> None:
    token = sessions.create("tablet")

    with pytest.raises(InvalidIdleError):
        lock.configure(token, "2468", idle_seconds=idle)
    assert lock.state(token) == "none"


def test_a_lock_cannot_be_configured_twice(sessions: SessionStore, lock: SessionLock) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=600)

    with pytest.raises(LockConflictError):
        lock.configure(token, "1111", idle_seconds=60)
    lock.lock_now(token)
    assert lock.unlock(token, "1111").ok is False
    assert lock.unlock(token, "2468").ok is True


def test_the_lock_state_survives_a_new_instance(
    engine: Engine, clock: FakeClock, sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=600)
    lock.lock_now(token)

    restarted = SessionLock(engine, clock)

    assert restarted.state(token) == "locked"
    assert restarted.unlock(token, "2468").ok is True


def test_a_revoked_session_takes_its_lock_with_it(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=600)
    lock.lock_now(token)

    sessions.revoke(token)

    assert lock.status(token) is None
    with pytest.raises(NoSessionError):
        lock.unlock(token, "2468")


def test_the_stored_pin_is_a_salted_hash(engine: Engine, sessions: SessionStore) -> None:
    from sqlmodel import Session, select

    from jailbee.db.models import WebSession

    lock = SessionLock(engine, FakeClock())
    first = sessions.create("tablet")
    second = sessions.create("laptop")
    lock.configure(first, "24682468", idle_seconds=600)
    lock.configure(second, "24682468", idle_seconds=600)

    with Session(engine) as s:
        stored = [row.lock_pin_hash for row in s.exec(select(WebSession)).all()]
    assert all(h is not None and "24682468" not in h and h.startswith("scrypt$") for h in stored)
    assert stored[0] != stored[1], "each PIN hash has its own salt"
