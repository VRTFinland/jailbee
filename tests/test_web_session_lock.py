"""The per-session screen lock (#206 tickets 01, 02): `SessionLock` against
the real state database with a fake clock."""

from __future__ import annotations

from datetime import timedelta

import pytest

pytest.importorskip("fastapi")

from sqlalchemy.engine import Engine

from jailbee.db import get_engine
from jailbee.web.auth import SessionStore
from jailbee.web.auth_admin import recent_events
from jailbee.web.session_lock import (
    InvalidIdleError,
    InvalidPinError,
    LockConflictError,
    NoSessionError,
    PinResult,
    SessionLock,
    lock_limiter,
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
    return SessionLock(engine, clock, lock_limiter(clock.monotonic))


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


# --- wrong PINs (#206 ticket 02) ------------------------------------------


def locked(sessions: SessionStore, lock: SessionLock, device: str = "tablet") -> str:
    token = sessions.create(device)
    lock.configure(token, "2468", idle_seconds=600)
    lock.lock_now(token)
    return token


def wrong(lock: SessionLock, token: str, clock: FakeClock) -> PinResult:
    """A wrong PIN once any backoff has passed."""
    result = lock.unlock(token, "1357")
    clock.advance(timedelta(seconds=result.retry_after + 1))
    return result


def test_each_wrong_pin_reports_fewer_attempts_remaining(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = locked(sessions, lock)

    remaining = [wrong(lock, token, clock).attempts_remaining for _ in range(4)]

    assert remaining == [4, 3, 2, 1]
    assert lock.state(token) == "locked"


def test_repeated_wrong_pins_impose_a_growing_wait_that_even_the_right_pin_must_honour(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = locked(sessions, lock)
    assert lock.unlock(token, "1357").retry_after == 0.0, "one typo costs no wait"

    second = lock.unlock(token, "1357")
    assert second.retry_after > 0

    refused = lock.unlock(token, "2468")
    assert (refused.ok, refused.checked) == (False, False)
    assert refused.attempts_remaining == 3, "a refused try is not counted"
    assert 0 < refused.retry_after <= second.retry_after
    assert lock.state(token) == "locked"

    clock.advance(timedelta(seconds=second.retry_after))
    third = lock.unlock(token, "1357")
    assert third.retry_after > second.retry_after


def test_the_fifth_wrong_pin_revokes_the_session_and_is_audited(
    engine: Engine, sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = locked(sessions, lock, device="stolen phone")
    for _ in range(4):
        wrong(lock, token, clock)
    assert sessions.validate(token) is not None

    fifth = lock.unlock(token, "1357")

    assert (fifth.ok, fifth.revoked, fifth.attempts_remaining) == (False, True, 0)
    assert sessions.validate(token) is None
    assert lock.status(token) is None
    events = [(e.event, e.device_name) for e in recent_events(engine)]
    assert events == [("lock_revoke", "stolen phone")]


def test_a_right_pin_resets_the_count(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = locked(sessions, lock)
    for _ in range(3):
        wrong(lock, token, clock)

    assert lock.unlock(token, "2468").ok is True
    lock.lock_now(token)

    first_again = lock.unlock(token, "1357")
    assert (first_again.attempts_remaining, first_again.retry_after) == (4, 0.0)


def test_the_count_survives_a_restart(
    engine: Engine, sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = locked(sessions, lock)
    for _ in range(3):
        wrong(lock, token, clock)

    restarted = SessionLock(engine, clock, lock_limiter(clock.monotonic))

    assert restarted.unlock(token, "1357").attempts_remaining == 1
    clock.advance(timedelta(minutes=5))
    assert restarted.unlock(token, "1357").revoked is True
    assert sessions.validate(token) is None


def test_each_session_counts_its_own_wrong_pins(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    guessed = locked(sessions, lock, device="tablet")
    mine = locked(sessions, lock, device="laptop")
    lock.unlock(guessed, "1357")
    assert lock.unlock(guessed, "1357").retry_after > 0

    first = lock.unlock(mine, "1357")
    assert (first.attempts_remaining, first.retry_after) == (4, 0.0)
    assert lock.unlock(mine, "2468").ok is True


def test_the_lockout_takes_the_push_subscription_with_the_session(
    engine: Engine, sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    from jailbee.web.push_subscriptions import PushSubscription, PushSubscriptionStore
    from tests.test_web_push import subscription

    token = locked(sessions, lock)
    info = sessions.validate(token)
    assert info is not None
    push = PushSubscriptionStore(engine)
    push.put(info.id, PushSubscription.model_validate(subscription()))
    for _ in range(5):
        wrong(lock, token, clock)

    assert push.get(info.id) is None


def test_idle_locks_only_after_exactly_the_idle_time_has_passed(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=300)

    clock.advance(timedelta(seconds=300))
    assert lock.state(token) == "unlocked"

    clock.advance(timedelta(microseconds=1))
    assert lock.state(token) == "locked"
    status = lock.status(token)
    assert status is not None
    assert (status.state, status.forced) == ("locked", False)


def test_touch_restarts_the_idle_time(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=300)

    clock.advance(timedelta(seconds=250))
    lock.touch(token)
    clock.advance(timedelta(seconds=250))

    assert lock.state(token) == "unlocked"
    clock.advance(timedelta(seconds=51))
    assert lock.state(token) == "locked"


def test_touch_does_not_unlock_an_idle_locked_session(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=60)
    clock.advance(timedelta(seconds=61))

    lock.touch(token)

    assert lock.state(token) == "locked"
    clock.advance(timedelta(seconds=1))
    assert lock.state(token) == "locked"


def test_touch_does_not_unlock_a_lock_now_session(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=60)
    lock.lock_now(token)

    lock.touch(token)

    assert lock.state(token) == "locked"


def test_touch_on_a_session_without_a_lock_changes_nothing(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")

    lock.touch(token)

    assert lock.state(token) == "none"


def test_touch_with_an_unknown_token_is_refused(lock: SessionLock) -> None:
    with pytest.raises(NoSessionError):
        lock.touch("no-such-token")


def test_the_right_pin_unlocks_an_idle_locked_session_and_restarts_the_idle_time(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = sessions.create("tablet")
    lock.configure(token, "2468", idle_seconds=60)
    clock.advance(timedelta(seconds=500))
    assert lock.state(token) == "locked"

    assert lock.unlock(token, "2468").ok is True

    assert lock.state(token) == "unlocked"
    clock.advance(timedelta(seconds=60))
    assert lock.state(token) == "unlocked"
    clock.advance(timedelta(seconds=1))
    assert lock.state(token) == "locked"


def test_an_idle_lock_survives_a_restart(
    engine: Engine, sessions: SessionStore, clock: FakeClock
) -> None:
    token = sessions.create("tablet")
    SessionLock(engine, clock).configure(token, "2468", idle_seconds=60)
    clock.advance(timedelta(seconds=61))

    assert SessionLock(engine, clock).state(token) == "locked"


def test_state_of_login_agrees_with_state_for_idle_and_forced_locks(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    from jailbee.web.auth import token_hash

    idle = sessions.create("idle")
    forced = sessions.create("forced")
    open_ = sessions.create("open")
    plain = sessions.create("plain")
    lock.configure(idle, "2468", idle_seconds=60)
    lock.configure(forced, "2468", idle_seconds=3600)
    lock.lock_now(forced)
    lock.configure(open_, "2468", idle_seconds=3600)
    clock.advance(timedelta(seconds=61))

    for token, expected in (
        (idle, "locked"),
        (forced, "locked"),
        (open_, "unlocked"),
        (plain, "none"),
    ):
        assert lock.state(token) == expected
        assert lock.state_of_login(token_hash(token)) == expected
    assert lock.state_of_login("0" * 64) == "none"
