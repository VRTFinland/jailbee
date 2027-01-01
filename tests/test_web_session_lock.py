"""The per-session screen lock (#206 tickets 01, 02): `SessionLock` against
the real state database with a fake clock."""

from __future__ import annotations

import queue
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import QueuePool
from sqlmodel import Session

from jailbee.db import get_engine
from jailbee.web.auth import SessionStore
from jailbee.web.auth_admin import recent_events
from jailbee.web.session_lock import (
    InvalidIdleError,
    InvalidPinError,
    LockConflictError,
    LockStatus,
    NoSessionError,
    NothingToChangeError,
    PinResult,
    SessionLock,
    lock_limiter,
)
from tests.load_env import scaled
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


# --- change and clear (#206 ticket 05) ------------------------------------


def unlocked(sessions: SessionStore, lock: SessionLock, device: str = "tablet") -> str:
    token = sessions.create(device)
    lock.configure(token, "2468", idle_seconds=600)
    return token


def wrong_change(lock: SessionLock, token: str, clock: FakeClock) -> PinResult:
    result = lock.change(token, "1357", idle_seconds=300)
    clock.advance(timedelta(seconds=result.retry_after + 1))
    return result


def test_change_the_pin_only_keeps_the_idle_time(sessions: SessionStore, lock: SessionLock) -> None:
    token = unlocked(sessions, lock)

    assert lock.change(token, "2468", new_pin="9753").ok

    status = lock.status(token)
    assert status is not None and status.idle_seconds == 600
    lock.lock_now(token)
    assert not lock.unlock(token, "2468").ok
    assert lock.unlock(token, "9753").ok


def test_change_the_idle_time_only_keeps_the_pin(sessions: SessionStore, lock: SessionLock) -> None:
    token = unlocked(sessions, lock)

    assert lock.change(token, "2468", idle_seconds=3600).ok

    status = lock.status(token)
    assert status is not None and status.idle_seconds == 3600
    lock.lock_now(token)
    assert lock.unlock(token, "2468").ok


def test_change_both_at_once(sessions: SessionStore, lock: SessionLock) -> None:
    token = unlocked(sessions, lock)

    assert lock.change(token, "2468", new_pin="9753", idle_seconds=60).ok

    status = lock.status(token)
    assert status is not None and status.idle_seconds == 60
    lock.lock_now(token)
    assert lock.unlock(token, "9753").ok


def test_a_wrong_current_pin_changes_nothing_and_is_counted(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)

    result = lock.change(token, "1357", new_pin="9753", idle_seconds=60)

    assert (result.ok, result.attempts_remaining) == (False, 4)
    status = lock.status(token)
    assert status is not None and status.idle_seconds == 600
    lock.lock_now(token)
    assert lock.unlock(token, "9753").ok is False
    assert lock.unlock(token, "2468").checked is False, "the wait applies across calls"
    clock.advance(timedelta(seconds=30))
    assert lock.unlock(token, "2468").ok


def test_the_fifth_wrong_current_pin_in_a_change_revokes_the_session(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)
    for _ in range(4):
        wrong_change(lock, token, clock)

    fifth = lock.change(token, "1357", idle_seconds=300)

    assert (fifth.ok, fifth.revoked) == (False, True)
    assert sessions.validate(token) is None


def test_wrong_pins_across_unlock_change_and_clear_share_one_count(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)
    lock.lock_now(token)
    remaining: list[int | None] = []
    for attempt in (
        lambda: lock.unlock(token, "1357"),
        lambda: lock.change(token, "1357", idle_seconds=300),
        lambda: lock.clear(token, "1357"),
    ):
        result = attempt()
        remaining.append(result.attempts_remaining)
        clock.advance(timedelta(seconds=result.retry_after + 1))

    assert remaining == [4, 3, 2]


def test_a_wrong_current_pin_during_the_wait_is_not_checked_for_change_and_clear(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = unlocked(sessions, lock)
    lock.change(token, "1357", idle_seconds=300)
    lock.change(token, "1357", idle_seconds=300)

    early_change = lock.change(token, "2468", idle_seconds=300)
    early_clear = lock.clear(token, "2468")

    assert (early_change.checked, early_clear.checked) == (False, False)
    assert lock.state(token) == "unlocked"


def test_a_right_current_pin_resets_the_count_for_change(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)
    for _ in range(3):
        wrong_change(lock, token, clock)
    assert lock.change(token, "2468", idle_seconds=300).ok

    assert wrong_change(lock, token, clock).attempts_remaining == 4


def test_a_malformed_change_is_refused_without_costing_an_attempt(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = unlocked(sessions, lock)

    with pytest.raises(InvalidPinError):
        lock.change(token, "1357", new_pin="12")
    with pytest.raises(InvalidIdleError):
        lock.change(token, "1357", idle_seconds=7)
    with pytest.raises(NothingToChangeError):
        lock.change(token, "1357")

    assert lock.change(token, "1357", idle_seconds=300).attempts_remaining == 4


def test_change_and_clear_need_a_lock_and_a_session(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = sessions.create("tablet")

    with pytest.raises(LockConflictError):
        lock.change(token, "2468", idle_seconds=300)
    with pytest.raises(LockConflictError):
        lock.clear(token, "2468")
    with pytest.raises(NoSessionError):
        lock.clear("nope", "2468")


def test_clear_removes_the_lock_and_allows_a_new_one(
    sessions: SessionStore, lock: SessionLock
) -> None:
    token = unlocked(sessions, lock)
    lock.lock_now(token)
    assert lock.unlock(token, "2468").ok

    assert lock.clear(token, "2468").ok

    status = lock.status(token)
    assert status is not None and (status.state, status.idle_seconds) == ("none", None)
    assert lock.state(token) == "none"
    lock.configure(token, "1111", idle_seconds=60)
    assert lock.state(token) == "unlocked"


def test_clear_with_a_wrong_pin_keeps_the_lock_and_counts(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)

    result = lock.clear(token, "1357")

    assert (result.ok, result.attempts_remaining) == (False, 4)
    assert lock.state(token) == "unlocked"


def test_the_fifth_wrong_pin_on_clear_revokes_the_session(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    token = unlocked(sessions, lock)
    for _ in range(4):
        result = lock.clear(token, "1357")
        clock.advance(timedelta(seconds=result.retry_after + 1))

    assert lock.clear(token, "1357").revoked
    assert sessions.validate(token) is None


def test_a_parallel_burst_of_guesses_gets_at_most_five_comparisons(
    engine: Engine, sessions: SessionStore, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten wrong PINs at once, all inside the rate limiter's allowance: the
    persisted count is the gate, so no more than five are ever compared."""
    import threading
    import time

    from jailbee.web import session_lock

    lock = SessionLock(engine, clock, lock_limiter(clock.monotonic))
    token = locked(sessions, lock)
    compared: list[str] = []
    real = session_lock.pin_matches

    def slow_matches(pin: str, stored: str) -> bool:
        compared.append(pin)
        time.sleep(0.2)  # every guess is in flight at once
        return real(pin, stored)

    monkeypatch.setattr(session_lock, "pin_matches", slow_matches)
    results: list[PinResult | Exception] = []
    start = threading.Barrier(10)

    def guess() -> None:
        start.wait(timeout=5)
        try:
            results.append(lock.unlock(token, "1357"))
        except Exception as exc:  # NoSessionError once the session is revoked
            results.append(exc)

    threads = [threading.Thread(target=guess) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(results) == 10
    assert not [r for r in results if isinstance(r, Exception)], results
    assert len(compared) == 5, results
    assert sessions.validate(token) is None, results
    assert any(isinstance(r, PinResult) and r.revoked for r in results)


def test_each_unlock_is_counted_for_its_own_session_only(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock
) -> None:
    """#289: how a reader learns of a lock that came and went between two looks."""
    token, other = sessions.create("tablet"), sessions.create("phone")
    for each in (token, other):
        lock.configure(each, "2468", 60)
    before = lock.unlocks(token)

    lock.lock_now(token)
    lock.touch(token)
    lock.unlock(token, "1357")
    assert lock.unlocks(token) == before, "still locked"
    clock.advance(timedelta(seconds=30))
    assert lock.unlock(token, "2468").ok

    assert lock.unlocks(token) == before + 1
    status = lock.status(token)
    assert status is not None
    assert (status.state, status.unlocks) == ("unlocked", before + 1)
    assert lock.unlocks(other) == 0


@pytest.mark.parametrize("how", ["change", "clear"])
@pytest.mark.parametrize("idle", [False, True])
def test_a_change_or_removal_counts_as_an_unlock(
    sessions: SessionStore, lock: SessionLock, clock: FakeClock, how: str, idle: bool
) -> None:
    """The idle time may run out while the PIN is being checked (#289)."""
    token = sessions.create("tablet")
    lock.configure(token, "2468", 60)
    if idle:
        clock.advance(timedelta(seconds=61))

    if how == "change":
        assert lock.change(token, "2468", idle_seconds=300).ok
    else:
        assert lock.clear(token, "2468").ok

    assert lock.state(token) != "locked"
    assert lock.unlocks(token) == 1


# --- the unlock count beside the database (#289) ---------------------------


class Call[T]:
    """A call on its own thread, so one that never returns is an assertion, not a hang."""

    def __init__(self, call: Callable[[], T]) -> None:
        self._results: queue.Queue[T | BaseException] = queue.Queue()
        self.ended = threading.Event()
        threading.Thread(target=self._run, args=(call,), daemon=True).start()

    def _run(self, call: Callable[[], T]) -> None:
        try:
            self._results.put(call())
        except BaseException as error:
            self._results.put(error)
        self.ended.set()

    def result(self, why: str) -> T:
        try:
            result = self._results.get(timeout=scaled(10))
        except queue.Empty:
            raise AssertionError(why) from None
        if isinstance(result, BaseException):
            raise result
        return result


def test_an_unlock_waiting_for_the_database_holds_up_no_status(
    engine: Engine, sessions: SessionStore, clock: FakeClock
) -> None:
    """Every socket's every send asks `status`, whichever session it is of."""
    writer = sqlite3.connect(
        str(engine.url.database), isolation_level=None, check_same_thread=False
    )
    block = threading.Event()
    waiting = threading.Event()

    def now() -> datetime:
        # Asked between the PIN check and the write that ends the lock.
        if block.is_set():
            block.clear()
            writer.execute("BEGIN IMMEDIATE")
        return clock()

    def writing(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if writer.in_transaction and statement.startswith("UPDATE"):
            waiting.set()

    lock = SessionLock(engine, now, lock_limiter(clock.monotonic))
    token, other = locked(sessions, lock), sessions.create("phone")
    event.listen(engine, "before_cursor_execute", writing)
    try:
        block.set()
        unlocking = Call(lambda: lock.unlock(token, "2468"))
        assert waiting.wait(scaled(10)), "the unlock never wrote"

        status = Call(lambda: lock.status(other)).result("status waited for the other writer")

        assert status is not None and status.state == "none"
        assert not unlocking.ended.is_set(), "the writer still holds the database"
    finally:
        event.remove(engine, "before_cursor_execute", writing)
        if writer.in_transaction:
            writer.execute("ROLLBACK")
        writer.close()
    assert unlocking.result("the unlock never finished").ok
    assert (lock.state(token), lock.unlocks(token)) == ("unlocked", 1)


def test_a_status_waiting_for_a_connection_holds_up_no_unlock(
    engine: Engine, sessions: SessionStore, clock: FakeClock
) -> None:
    """The unlock has the pool's last connection: neither may wait for the other."""
    asked, written = threading.Event(), threading.Event()
    asking = threading.local()

    class Pool(QueuePool):
        def connect(self) -> Any:
            if getattr(asking, "status", False):
                asked.set()
            return super().connect()

    small = create_engine(
        engine.url,
        poolclass=Pool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=scaled(60),
        connect_args={"check_same_thread": False},
    )
    lock = SessionLock(small, clock, lock_limiter(clock.monotonic))
    token = locked(sessions, lock)

    def wrote(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("UPDATE") and "lock_forced_at" in statement:
            written.set()
            asked.wait(scaled(10))

    def read_status() -> LockStatus | None:
        asking.status = True
        return lock.status(token)

    event.listen(small, "after_cursor_execute", wrote)
    unlocking = Call(lambda: lock.unlock(token, "2468"))
    assert written.wait(scaled(10)), "the unlock never wrote"
    status = Call(read_status)

    assert unlocking.result("the unlock waited for the status, which waited for it").ok
    assert asked.is_set()
    found = status.result("the status never got its connection")
    assert found is not None and (found.state, found.unlocks) == ("unlocked", 1)
    small.dispose()


def test_a_removal_counts_the_lock_that_came_while_it_was_being_written(
    engine: Engine, sessions: SessionStore, lock: SessionLock
) -> None:
    """Lock now lands after the removal read the session as unlocked (#289)."""
    token = sessions.create("tablet")
    lock.configure(token, "2468", 60)
    seen: list[str] = []

    def removing(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("UPDATE") and "lock_pin_hash=" in statement:
            lock.lock_now(token)
            seen.append(lock.state(token))

    event.listen(engine, "before_cursor_execute", removing)
    try:
        assert lock.clear(token, "2468").ok
    finally:
        event.remove(engine, "before_cursor_execute", removing)

    assert seen == ["locked"]
    assert (lock.state(token), lock.unlocks(token)) == ("none", 1)


class _WatchedLock:
    """A lock that tells when somebody has to wait for it, and when it is
    about to be taken and has been given back."""

    def __init__(self, entering: Callable[[], None], left: Callable[[], None]) -> None:
        self._lock = threading.Lock()
        self._entering, self._left = entering, left
        self.waited_for = threading.Event()

    def __enter__(self) -> None:
        self._entering()
        if not self._lock.acquire(blocking=False):
            self.waited_for.set()
            self._lock.acquire()

    def __exit__(self, *_: object) -> None:
        self._lock.release()
        self._left()


@pytest.mark.parametrize("at", ["before the lock", "commit", "committed", "after the lock"])
def test_a_status_read_during_an_unlock_pairs_its_state_with_its_count(
    engine: Engine, sessions: SessionStore, lock: SessionLock, at: str
) -> None:
    """Locked with the new count, or unlocked with the old one, and the reader
    never learns of this unlock (#289)."""
    token = locked(sessions, lock)
    unlocker = threading.current_thread()
    written = False
    reads: list[Call[LockStatus | None]] = []

    def wrote(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        nonlocal written
        written = written or (statement.startswith("UPDATE") and "lock_forced_at=" in statement)

    def reached(point: str) -> None:
        """Read the status on another thread, and go on once it has answered or waits."""
        if point != at or not written or reads or threading.current_thread() is not unlocker:
            return
        read = Call(lambda: lock.status(token))
        reads.append(read)
        deadline = time.monotonic() + scaled(10)
        while not (read.ended.wait(scaled(0.01)) or watched.waited_for.is_set()):
            assert time.monotonic() < deadline, "the status neither answered nor waited"

    def committing(_: Any) -> None:
        reached("commit")

    def committed(_: Any) -> None:
        reached("committed")

    watched = _WatchedLock(lambda: reached("before the lock"), lambda: reached("after the lock"))
    lock._unlocks_lock = watched  # type: ignore[assignment]  # only used as a context manager
    event.listen(engine, "after_cursor_execute", wrote)
    event.listen(engine, "commit", committing)
    event.listen(Session, "after_commit", committed)
    try:
        assert lock.unlock(token, "2468").ok
    finally:
        event.remove(Session, "after_commit", committed)
        event.remove(engine, "commit", committing)
        event.remove(engine, "after_cursor_execute", wrote)

    (read,) = reads
    status = read.result("the status never answered")
    assert status is not None
    assert (status.state, status.unlocks) in {("locked", 0), ("unlocked", 1)}
