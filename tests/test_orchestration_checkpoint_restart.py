"""A broker that starts again on the store of a former one, in the middle of a negotiation.

The policy goes on, unused authority does not, and nothing is said twice. Counted where
agents, orchestrators and users look: inboxes, follower lines, notices and pane inputs.
"""

from __future__ import annotations

import stat
from collections.abc import Iterator
from typing import Any

import pytest

from jailbee import agent_input
from jailbee.notification_spool import SpoolReader
from jailbee.orchestration import (
    broker,
    broker_state,
    checkpoint_cycle,
    checkpoint_recovery,
    checkpoint_store,
    labels,
)
from jailbee.orchestration.checkpoint_messages import outbox
from jailbee.orchestration.store import BrokerStore, StoreError, store_path
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_attempts import MINUTE, Series
from tests.test_orchestration_checkpoint_endings import _limit_grant
from tests.test_orchestration_checkpoint_held import _boundary, _send_done
from tests.test_orchestration_checkpoint_routing import Audience, rig
from tests.test_orchestration_socket_send import (
    ContextWatch,
    _advance,
    _checkpoint_policy,
    _new_work,
)

__all__ = ["rig"]

both_roles = pytest.mark.parametrize("self_target", [False, True])
twice = pytest.mark.parametrize("restarts", [1, 2])
RESTARTED = "the broker restarted"


class Crash(BaseException):
    """The broker process is gone: whatever it was about to do does not happen."""


class Power:
    """Crashes the broker at a call; until it is started again it stores nothing."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.patch = monkeypatch
        self.real_tx = BrokerStore._tx

    def fail(self, *args: object, **kwargs: object) -> Any:
        raise Crash

    def crash_at(self, target: object, name: str, *, after: bool = False, skip: int = 0) -> None:
        real = getattr(target, name)
        left = [skip]

        def call(*args: Any, **kwargs: Any) -> object:
            if left[0]:
                left[0] -= 1
                return real(*args, **kwargs)
            if after:
                real(*args, **kwargs)
            self.patch.setattr(target, name, real)
            self.patch.setattr(BrokerStore, "_tx", self.fail)
            raise Crash

        self.patch.setattr(target, name, call)

    def on(self) -> None:
        self.patch.setattr(BrokerStore, "_tx", self.real_tx)


@pytest.fixture
def power(monkeypatch: pytest.MonkeyPatch) -> Iterator[Power]:
    power = Power(monkeypatch)
    yield power
    power.on()


def _restart(watch: ContextWatch, *, down: float = 0, times: int = 1) -> None:
    """A new broker process on the same store; its first round has no reading of any agent."""
    rig = watch.rig
    for _ in range(times):
        watch.mono += down
        clock, wall = rig.memory.clock, rig.memory.wall
        rig.memory = broker_state.BrokerMemory(clock=clock, wall=wall)
        assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
        rig.tick(now=watch.now)
        watch.follow()


def _reports(audience: Audience) -> tuple[list[str], list[str]]:
    """What was heard of checkpoints; without any, a follower hears of a high context itself."""
    lines, notices = audience.heard()
    return [line for line in lines if "has high context" not in line], [t for _, t in notices]


def _documents(rig: Rig) -> list[str]:
    return rig.store.kv_keys(checkpoint_store.PREFIX)


# -- an open request -------------------------------------------------------------------


@both_roles
@twice
def test_open_request_goes_on_under_a_new_id_without_a_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, restarts: int
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    (old,) = series.requests
    _restart(series.watch, down=10, times=restarts)
    series.round(5)
    assert series.counts == (1, 1, 0)
    refused = series.reply(request=old)
    detail = str(refused["detail"])
    assert refused["state"] == "refused" and RESTARTED in detail
    current = detail.partition("the current request is ")[2][:15]
    assert current.startswith("ck-") and current != old
    # The text only has to be sent again: it calls for nobody.
    assert audience.heard() == ([], [])
    assert series.reply(request=current)["state"] == "done"
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == ["/compact"]
    assert series.reply(request=old)["state"] == "refused"


@both_roles
def test_reply_deadline_neither_moves_nor_starts_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    (old,) = series.requests
    _restart(series.watch, down=30, times=2)
    series.round(59)
    assert series.counts == (1, 1, 0)
    series.round(1)
    assert series.counts == (2, 2, 0)
    assert f"request {old} was not answered in time" in series.last


@both_roles
def test_deadline_that_passed_while_the_broker_was_down_costs_its_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=2)
    (old,) = series.requests
    _restart(series.watch, down=3 * MINUTE)
    assert "deadline expired" in str(series.reply(request=old)["detail"])
    series.round(5)
    assert series.counts == (2, 2, 0)
    series.miss()
    assert series.counts == (2, 3, 0) and "continue working" in series.last


@both_roles
@pytest.mark.parametrize("change", ["compacted", "session", "action", "off", "done"])
@pytest.mark.parametrize("state", ["open", "deferred"])
def test_open_request_overtaken_while_the_broker_was_down_ends_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str, state: str
) -> None:
    if change == "done" and self_target:
        pytest.skip("only a child is ever done")
    series = Series(rig, monkeypatch, self_target)
    if state == "deferred":
        series.answer("defer")
    audience = Audience(series.watch)
    series.watch.mono += 5
    if change == "compacted":
        _boundary(series.watch)
    elif change == "session":
        series.watch.session_id = "00000002-0000-4000-8000-000000000002"
        series.tokens = 10_000
    elif change == "done":
        series.watch.child["config"][labels.STATE] = labels.STATE_DONE
    else:
        key = "self_action" if self_target else "action"
        policy = {"action": "off", key: "off" if change == "off" else "fresh"}
        _checkpoint_policy(rig, **policy, **series.policy)
    _restart(series.watch, times=2)
    for _ in range(3):
        series.round(3 * MINUTE)
        _advance(series.watch)
    assert series.counts == (1, 1, 0) and _reports(audience) == ([], [])


# -- decisions -------------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("decision", ["decline", "defer"])
def test_decision_and_its_growth_threshold_survive(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, decision: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer(decision)
    _restart(series.watch, down=60 * MINUTE, times=2)
    series.round(5, tokens=549_999)
    assert series.counts == (1, 1, 0)
    _restart(series.watch)
    series.round(5, tokens=549_999)
    assert series.counts == (1, 1, 0)
    series.round(5, tokens=550_000)
    assert series.counts == (2, 2, 0) and "has grown since the last request" in series.last
    assert audience.heard() == ([], [])


@both_roles
def test_deferred_agent_can_checkpoint_after_the_restart(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer("defer")
    (old,) = series.requests
    _restart(series.watch, down=60 * MINUTE)
    series.round(5)
    detail = str(series.reply(request=old)["detail"])
    assert RESTARTED in detail
    current = detail.partition("the current request is ")[2][:15]
    assert series.reply(request=current)["state"] == "done"
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == ["/compact"] and audience.heard() == ([], [])


def test_used_cooling_reminder_stays_used(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)

    def cool() -> int:
        """Idle since a minute, with a cache of 60 seconds that is at 80% of it."""
        watch = series.watch
        watch.mono += 100
        now = watch.mono
        watch.observe(
            500_000,
            session_id=watch.session_id,
            window=1_000_000,
            state="idle",
            event_at=now - 50,
            ttl=60,
        )
        return len(series.requests)

    series.answer("defer")
    assert cool() == 2 and "cache is about to expire" in series.last
    series.answer("defer")
    _restart(series.watch)
    assert cool() == 2


@both_roles
def test_pressure_that_was_announced_is_not_announced_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.round(5, tokens=910_000)
    assert "nearly full" in series.last
    series.answer("decline")
    _restart(series.watch)
    series.round(5, tokens=930_000)
    assert series.counts == (2, 2, 0)


@both_roles
def test_used_attempts_and_the_end_of_a_series_survive(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.miss()
    _restart(series.watch)
    series.round()
    series.miss()
    _restart(series.watch)
    series.round()
    series.miss()
    assert series.counts == (3, 4, 0)
    lines, notices = audience.heard()
    (report,) = [text for _, text in notices] if self_target else lines
    assert report.count("no reply in time") == 3
    _restart(series.watch, times=2)
    series.round(MINUTE, tokens=549_999)
    assert series.counts == (3, 4, 0)
    assert audience.lines() == [] and len(audience.notices()) == self_target
    series.round(5, tokens=550_000)
    assert series.counts == (4, 5, 0)


# -- a permission that was not used ----------------------------------------------------


@both_roles
@twice
@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_unused_permission_is_void_and_its_agent_is_asked_anew_in_one_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, restarts: int, action: str
) -> None:
    series = Series(rig, monkeypatch, self_target, action=action, attempts=2)
    audience = Audience(series.watch)
    series.answer()
    (old,) = series.requests
    _restart(series.watch, times=restarts)
    series.watch.state("idle")  # Exactly what the permission waited for.
    series.round(1)
    assert "it was cancelled" in str(series.reply(request=old)["detail"])
    series.watch.state("idle")
    _advance(series.watch, 5)
    assert series.counts == (2, 2, 0)
    assert "not applied (the broker restarted before the action began)" in series.last
    assert f"Answer request {series.requests[-1]} by " in series.last
    _restart(series.watch, times=2)
    _advance(series.watch, 10)
    series.round()
    assert series.counts == (2, 2, 0)
    series.miss()
    assert series.counts == (2, 3, 0)
    heard = [text for _, text in audience.notices()] if self_target else audience.lines()
    reports = [text for text in heard if "no action after 2 attempts" in text]
    assert len(reports) == 1
    assert "(1) the broker restarted before the action began" in reports[0]


@both_roles
@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_permissions_voided_by_restarts_use_up_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, action: str
) -> None:
    series = Series(rig, monkeypatch, self_target, action=action)
    for number in (1, 2, 3):
        assert series.counts == (number, number, 0)
        _restart(series.watch, times=2)  # An open request is only given another id.
        series.round(1)
        assert series.counts == (number, number, 0)
        detail = str(series.reply()["detail"])
        current = detail.partition("the current request is ")[2][:15]
        assert series.reply(request=current)["state"] == "done"
        _restart(series.watch)
        series.round(1)
        _advance(series.watch, 5)
    assert series.counts == (3, 4, 0)
    assert "Answer request" not in series.last and "continue working" in series.last


@both_roles
def test_agent_without_a_reading_is_released_promptly_and_asked_later(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    _restart(series.watch)
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0)
    assert "continue working" in series.last and RESTARTED in series.last
    _restart(series.watch, times=2)
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0)
    series.round(5)
    assert series.counts == (2, 3, 0)


@both_roles
def test_agent_whose_context_shrank_is_released_without_a_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    _restart(series.watch)
    series.round(1, tokens=10_000)
    _advance(series.watch, 5)
    series.round(5)
    assert series.counts == (1, 2, 0) and "continue working" in series.last


@both_roles
def test_attempt_that_was_over_before_the_restart_counts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1)
    audience = Audience(series.watch)
    series.answer()
    _new_work(series.watch, "message")
    _advance(series.watch)
    _restart(series.watch, times=2)
    series.round(1)
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0) and "newer work took over" in series.last
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == ((0, 1) if self_target else (1, 0))


@both_roles
@pytest.mark.parametrize("change", ["compacted", "done", "stopped", "rebooted"])
def test_waiting_agent_that_needs_nothing_any_more_is_told_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    if self_target and change in ("done", "stopped"):
        pytest.skip("only a child is done, and only a running orchestrator is served")
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer()
    target = series.watch.orch if self_target else series.watch.child
    series.watch.mono += 1
    if change == "compacted":
        _boundary(series.watch)
    elif change == "done":
        target["config"][labels.STATE] = labels.STATE_DONE
    elif change == "stopped":
        target["status"] = "Stopped"
    else:
        target["last_used_at"] = "2026-11-12T12:00:00Z"
    _restart(series.watch, times=2)
    for _ in range(3):
        _advance(series.watch, 5)
        series.round()
    assert [text for text in _bodies(series) if RESTARTED in text] == []
    assert series.watch.turns == [] and audience.heard() == ([], [])


def test_done_that_ended_a_wait_is_remembered(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    _send_done(series.watch)
    _restart(series.watch)
    _advance(series.watch, 5)
    assert series.counts == (1, 1, 0)


def _bodies(series: Series) -> list[str]:
    return [str(alert["body"]) for alert in series.watch.alerts()]


@both_roles
@pytest.mark.parametrize("change", ["session", "off"])
def test_waiting_agent_hears_once_of_a_change_found_at_the_start(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer()
    if change == "session":
        series.watch.session_id = "00000002-0000-4000-8000-000000000002"
        series.tokens = 10_000
    else:
        _checkpoint_policy(rig, action="off", self_action="off")
    _restart(series.watch, times=2)
    series.round(1)
    _restart(series.watch)
    for _ in range(3):
        _advance(series.watch, 5)
        series.round()
    # A new session is not told what a former one waited for.
    assert series.counts == (1, 1 if change == "session" else 2, 0)
    lines, notices = _reports(audience)
    assert len(lines) == (not self_target) and notices == []


@both_roles
def test_waiting_agents_of_a_former_orchestrator_are_released_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    del series.watch.orch["config"][labels.GRANT]
    for _ in range(2):
        _restart(series.watch)
    (told,) = [text for text in _bodies(series) if "not applied" in text]
    assert "orchestration has ended" in told and _documents(rig) == []


@pytest.mark.parametrize("down", [False, True])
@pytest.mark.parametrize("held", [False, True])
def test_waiting_child_of_a_destroyed_orchestrator_is_released_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, down: bool, held: bool
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    if held:
        _new_work(series.watch, "message")
        _advance(series.watch)
    rig.incus.list_containers.return_value = [series.watch.child]
    for _ in range(2):
        if down:
            _restart(series.watch)
        else:
            rig.tick(now=series.watch.now)
    told = [text for text in _bodies(series) if "not applied" in text]
    assert len(told) == 1 and "orchestration has ended" in told[0]
    assert "continue working" in told[0] and _documents(rig) == []


@pytest.mark.parametrize("before", ["open", "decline", "defer"])
def test_child_that_waits_for_nothing_is_told_nothing_of_a_destroyed_orchestrator(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    series = Series(rig, monkeypatch)
    if before != "open":
        series.answer(before)
    rig.incus.list_containers.return_value = [series.watch.child]
    rig.tick(now=series.watch.now)
    assert series.counts == (1, 1, 0) and _documents(rig) == []


def test_submitted_child_of_a_destroyed_orchestrator_gets_its_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == ["/compact"]
    rig.incus.list_containers.return_value = [series.watch.child]
    for _ in range(2):
        rig.tick(now=series.watch.now)
    told = [text for text in _bodies(series) if "orchestration has ended" in text]
    assert len(told) == 1 and "«Because.»" in told[0]


@pytest.mark.parametrize("failure", ["delivery", "configuration"])
def test_release_from_a_destroyed_orchestrator_is_tried_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    rig.incus.list_containers.return_value = [series.watch.child]
    with monkeypatch.context() as patch:
        if failure == "delivery":

            def fail(*args: object, **kwargs: object) -> None:
                raise OSError("disk full")

            patch.setattr(checkpoint_store, "hand_over", fail)
        else:
            configs = rig.configs.return_value
            rig.configs.return_value = {"proj": None}
        rig.tick(now=series.watch.now)
        assert series.counts == (1, 1, 0) and len(_documents(rig)) == 1
    if failure == "configuration":
        rig.configs.return_value = configs
    for _ in range(2):
        rig.tick(now=series.watch.now)
    assert series.counts == (1, 2, 0) and "orchestration has ended" in series.last
    assert _documents(rig) == []


def test_child_with_another_orchestrator_is_released_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    series.watch.child["config"][labels.SPAWNED_BY] = "proj-other"
    _restart(series.watch, times=2)
    (told,) = [text for text in _bodies(series) if "not applied" in text]
    assert "released from its orchestrator" in told and series.watch.turns == []


@both_roles
def test_lost_grant_found_at_the_start_allows_no_action(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    _limit_grant(rig)
    _restart(series.watch)
    series.watch.state("idle")
    series.round(1)
    _advance(series.watch, 5)
    assert "Effective follow-up action: none" in series.last
    series.answer()
    series.watch.state("idle")
    _advance(series.watch, 5)
    assert series.watch.turns == []


# -- an action that had begun ----------------------------------------------------------


@both_roles
def test_input_that_cannot_be_recorded_is_not_typed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")

    def fail(ledger: object) -> None:
        raise StoreError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(checkpoint_store.Ledger, "intend", fail)
        _advance(series.watch)
        assert series.watch.turns == []
    _restart(series.watch)
    series.round(1)
    _advance(series.watch, 5)
    assert "before the action began" in series.last and series.watch.turns == []


# -- a crash between storing and sending -----------------------------------------------


@both_roles
@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("message", ["request", "release", "final"])
def test_message_cut_off_by_a_crash_is_delivered_exactly_once(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    after: bool,
    message: str,
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1 if message == "final" else 3)
    audience = Audience(series.watch)
    if message == "release":
        series.answer()
        _new_work(series.watch, "message")
        _advance(series.watch)
        series.watch.mono += 5
    power.crash_at(outbox, "deliver", after=after)
    with pytest.raises(Crash):
        _advance(series.watch) if message == "release" else series.miss()
    power.on()
    expected = (1, 2, 0) if message == "final" else (2, 2, 0)
    for _ in range(3):
        _restart(series.watch)
        assert series.counts == expected
        series.round(1)
        _advance(series.watch)
    assert series.counts == expected
    assert len(audience.history()) == 1
    lines, notices = audience.heard()
    final = message == "final"
    assert len(lines) == (final and not self_target)
    assert len(notices) == (final and self_target)


@pytest.mark.parametrize("after", [False, True])
def test_users_notice_cut_off_by_a_crash_is_shown_exactly_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, after: bool
) -> None:
    from jailbee import notification_spool

    series = Series(rig, monkeypatch, True, attempts=1)
    audience = Audience(series.watch)
    power.crash_at(notification_spool, "queue_host_notice", after=after)
    with pytest.raises(Crash):
        series.miss()
    power.on()
    # The state service goes on without the broker, and may have read it already.
    assert len(audience.notices()) == after
    _restart(series.watch, times=2)
    assert len(audience.notices()) == 1
    audience.reader = SpoolReader()
    assert len(audience.notices()) == 1


@both_roles
@pytest.mark.parametrize("kind", ["checkpoint", "decline", "defer"])
@pytest.mark.parametrize("journalled", [False, True])
def test_reply_and_its_effect_are_stored_together(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    kind: str,
    journalled: bool,
) -> None:
    series = Series(rig, monkeypatch, self_target)
    watch = series.watch
    power.crash_at(BrokerStore, "record_request", after=journalled)
    with pytest.raises(Crash):
        watch.send_checkpoint("cut", "Because.", kind=kind)
    power.on()
    (old,) = series.requests
    _restart(watch)
    series.round(1)
    again = watch.send_checkpoint("cut", "Because.", kind=kind, request=old)
    if not journalled:  # Nothing had happened, and the request has a new id.
        assert again["state"] == "refused" and RESTARTED in str(again["detail"])
        current = str(again["detail"]).partition("the current request is ")[2][:15]
        assert series.reply(kind, request=current)["state"] == "done"
        return
    assert again["state"] == "done"
    kept = [r for r in rig.store.history("orch-uuid") if "Because." in str(r.item.get("body"))]
    # The text or the reason of a child, and an orchestrator's own reason, once.
    assert len(kept) == (not (self_target and kind == "checkpoint"))
    assert all(row.acked_at == row.created_at for row in kept)
    _advance(watch, 5)
    series.round(MINUTE)
    assert series.counts[0] == (2 if kind == "checkpoint" else 1)
    assert watch.turns == []


def test_repeated_relay_of_an_unjournalled_reply_adds_no_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power
) -> None:
    series = Series(rig, monkeypatch, action="none")
    power.crash_at(BrokerStore, "record_request")
    with pytest.raises(Crash):
        series.watch.send_checkpoint("cut", "Because.")
    power.on()
    _restart(series.watch)
    series.watch.send_checkpoint("cut", "Because.", request=series.requests[0])
    kept = [r for r in rig.store.history("orch-uuid") if r.from_name == "kid"]
    assert len(kept) == 1


# -- what is stored --------------------------------------------------------------------


def test_note_is_kept_like_a_message_and_only_while_it_is_needed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    series = Series(rig, monkeypatch)
    caplog.set_level("DEBUG")
    series.watch.send_checkpoint("secret", "The password is swordfish.")
    (key,) = _documents(rig)
    assert "swordfish" in str(rig.store.kv_get(key)) and "swordfish" not in key
    for path in rig.root.glob("broker.db*"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    _restart(series.watch)
    _advance(series.watch, 5)
    series.round(1)
    (key,) = _documents(rig)
    assert "swordfish" not in str(rig.store.kv_get(key))
    events = [e for e in series.watch.events() if str(e["kind"]).startswith("checkpoint")]
    assert events and "swordfish" not in str(events) and "swordfish" not in caplog.text


@pytest.mark.parametrize("damage", [[], {"clock": {}}, {"cycle": {"note": "swordfish"}}])
def test_unreadable_document_is_dropped_without_its_contents(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, damage: object
) -> None:
    series = Series(rig, monkeypatch)
    (key,) = _documents(rig)
    rig.store.kv_put(key, damage)
    _restart(series.watch)
    assert "unreadable checkpoint negotiation" in caplog.text and "swordfish" not in caplog.text
    assert _documents(rig) == []
    series.round(1)
    assert series.counts == (2, 2, 0)


def test_document_that_is_no_json_is_dropped(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    Series(rig, monkeypatch)
    with rig.store.transaction() as con:
        con.execute("UPDATE state SET value='{' WHERE key LIKE 'checkpoint:%'")
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    assert _documents(rig) == []


@both_roles
def test_nothing_is_negotiated_before_the_former_state_is_read(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """Else a first request would replace a stored decline that could not be read for a moment."""
    series = Series(rig, monkeypatch, self_target)
    series.answer("decline")
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    with monkeypatch.context() as patch:

        def locked(*args: object) -> object:
            raise StoreError("locked")

        patch.setattr(BrokerStore, "kv_keys", locked)
        assert not checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    series.round(5)
    assert series.counts == (1, 1, 0)
    assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    series.round(5, tokens=549_999)
    assert series.counts == (1, 1, 0)
    series.round(5, tokens=550_000)
    assert series.counts == (2, 2, 0)


def test_field_of_a_later_version_is_ignored(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)
    series.answer("decline")
    (key,) = _documents(rig)
    document: Any = rig.store.kv_get(key)
    document["cycle"]["resend"] = 1
    del document["cycle"]["cooling_used"]
    rig.store.kv_put(key, document)
    _restart(series.watch)
    series.round(1)
    assert series.counts == (1, 1, 0)


@pytest.mark.parametrize("gone", ["container", "run", "off"])
@pytest.mark.parametrize("down", [False, True])
def test_document_goes_with_what_it_describes(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, gone: str, down: bool
) -> None:
    series = Series(rig, monkeypatch)
    series.answer("decline")
    assert len(_documents(rig)) == 1
    if gone == "container":
        rig.incus.list_containers.return_value = [series.watch.orch]
    elif gone == "run":
        series.watch.child["last_used_at"] = "2026-11-12T12:00:00Z"
    else:
        _checkpoint_policy(rig, action="off", self_action="off")
    if down:
        _restart(series.watch)
    else:
        rig.tick(now=series.watch.now)
    assert _documents(rig) == []


def test_restarted_agent_keeps_its_own_negotiation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is told from the one before by the time of the agent's restart."""
    series = Series(rig, monkeypatch)
    rig.memory.child_contexts.restarted("kid-uuid", series.watch.now.timestamp())
    series.round(5)
    assert series.counts == (2, 2, 0)
    series.answer("decline")
    _restart(series.watch, times=2)
    series.round(5)
    assert series.counts == (2, 2, 0)


# -- the ids of a request --------------------------------------------------------------


def _current(detail: str) -> str:
    named = detail.partition("the current request is ")[2][:15]
    assert named.startswith("ck-"), detail
    return named


@both_roles
@pytest.mark.parametrize("restarts", [1, 2])
@pytest.mark.parametrize("end", ["missed", "missed for good", "grown", "declined", "used"])
def test_former_id_shares_the_fate_of_its_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, restarts: int, end: str
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1 if end == "missed for good" else 3)
    if end == "grown":
        series.answer("defer")
    (old,) = series.requests
    _restart(series.watch, down=10, times=restarts)
    if end == "grown":
        series.round(5, tokens=560_000)
    elif end.startswith("missed"):
        series.miss()
    else:
        current = _current(str(series.reply(request=old)["detail"]))
        kind = "decline" if end == "declined" else "checkpoint"
        assert series.reply(kind, request=current)["state"] == "done"
    asked_again = end in ("missed", "grown")
    assert len(series.requests) == 1 + asked_again
    for kind in ("defer", "checkpoint", "checkpoint"):
        detail = str(series.reply(kind, request=old)["detail"])
        assert RESTARTED not in detail
        assert ("the current request is" in detail) is asked_again
        if asked_again:
            assert _current(detail) == series.requests[-1]
        why = {
            "missed": "deadline expired",
            "grown": "replaced by a newer request",
            "declined": "it was declined",
            "used": "already used",
        }.get(end)
        assert why is None or why in detail
    assert len(series.requests) == 1 + asked_again  # Nor did any of that answer the new one.


@both_roles
@pytest.mark.parametrize("kind", ["checkpoint", "decline"])
def test_refusal_names_the_current_request_only_while_it_is_open(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    (current,) = series.requests
    unknown = "ck-000000000000"
    assert _current(str(series.reply(kind, request=unknown)["detail"])) == current
    series.watch.mono += 2 * MINUTE  # The next round has not looked at it yet.
    detail = str(series.reply(kind, request=unknown)["detail"])
    assert "not a request of this session" in detail and current not in detail


@pytest.mark.parametrize("ended", [False, True])
def test_late_text_under_a_former_id_reaches_the_orchestrator(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, ended: bool
) -> None:
    series = Series(rig, monkeypatch, attempts=1 if ended else 3)
    audience = Audience(series.watch)
    (old,) = series.requests
    _restart(series.watch, down=10)
    series.miss()
    audience.lines()
    series.watch.send_checkpoint("late", "swordfish", request=old)
    lines = audience.lines()
    assert len([line for line in lines if "swordfish" in line]) == 1
    assert any(event["kind"] == "checkpoint-late" for event in audience.raw)


def test_id_that_the_agent_knows_outlives_any_number_of_restarts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer("defer")
    (told,) = series.requests
    (key,) = _documents(rig)
    for _ in range(checkpoint_cycle.REMEMBERED + 20):
        rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
        assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    _restart(series.watch)
    detail = str(series.reply(request=told)["detail"])
    assert RESTARTED in detail and _current(detail) != told
    document: Any = rig.store.kv_get(key)
    assert len(document["cycle"]["aliases"]) == checkpoint_cycle.REMEMBERED
    series.round(5, tokens=560_000)
    assert "replaced by a newer request" in str(series.reply(request=told)["detail"])


@pytest.mark.parametrize("ending", ["no reply", "cancelled"])
def test_history_names_the_request_as_the_agent_knows_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    series = Series(rig, monkeypatch)
    audience = Audience(series.watch)
    (told,) = series.requests
    _restart(series.watch, times=2)
    if ending == "cancelled":
        current = _current(str(series.reply(request=told)["detail"]))
        assert series.reply(request=current)["state"] == "done"
        _restart(series.watch)
        _advance(series.watch, 5)
    else:
        series.miss()
    assert any(f"request {told}" in entry for entry in audience.history())


# -- a broker that has not read its state yet --------------------------------------------


@both_roles
@pytest.mark.parametrize("kind", ["checkpoint", "decline", "defer"])
def test_reply_before_the_former_state_is_read_has_to_be_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer("defer")
    (told,) = series.requests
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    with monkeypatch.context() as patch:

        def locked(*args: object) -> object:
            raise StoreError("locked")

        patch.setattr(BrokerStore, "kv_keys", locked)
        assert not checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    rig.tick(now=series.watch.now)
    refused = series.reply(kind, request=told)
    assert refused["state"] == "refused"
    assert str(refused["detail"]).endswith("the broker is still starting; send it again")
    assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    rig.tick(now=series.watch.now)
    assert RESTARTED in str(series.reply(kind, request=told)["detail"])


# -- a restart of the agent right before the crash ---------------------------------------


@both_roles
@pytest.mark.parametrize("read", [False, True])
@pytest.mark.parametrize("restarts", [1, 2])
def test_new_agent_does_not_get_the_note_of_the_one_before_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, read: bool, restarts: int
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    before = _bodies(series)
    series.watch.session_id = "00000002-0000-4000-8000-000000000002"
    uuid = series.watch.target_uuid
    rig.memory.child_contexts.restarted(uuid, series.watch.now.timestamp())
    _restart(series.watch, times=restarts)
    if read:
        series.round(1, tokens=10_000)
    for _ in range(3):
        _advance(series.watch, 5)
    assert _bodies(series) == before and _documents(rig) == []


def test_resumed_agent_still_gets_its_note(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    at = series.watch.now.timestamp()
    rig.memory.child_contexts.restarted("kid-uuid", at, resumed=True)
    _restart(series.watch)
    _advance(series.watch, 5)
    assert "before the action began" in series.last


# -- what cannot be stored or shown ------------------------------------------------------


@both_roles
def test_command_whose_result_cannot_be_stored_is_not_typed_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")
    save, submit = checkpoint_store.Ledger.save, agent_input._submit_at_once
    full: list[bool] = []

    def saving(ledger: checkpoint_store.Ledger) -> None:
        if full:
            raise StoreError("disk full")
        save(ledger)

    def submitting(*args: Any, **kwargs: Any) -> agent_input.Outcome:
        full.append(True)
        return submit(*args, **kwargs)

    monkeypatch.setattr(checkpoint_store.Ledger, "save", saving)
    monkeypatch.setattr(agent_input, "_submit_at_once", submitting)
    _advance(series.watch)
    assert series.watch.turns == ["/compact"]
    full.clear()
    for seconds in (1, 5):
        _advance(series.watch, seconds)
        assert series.watch.turns == ["/compact"]
        cache = rig.memory.checkpoints._self if self_target else rig.memory.checkpoints._owners
        ((cycle,),) = [list(owner.cycles.values()) for owner in cache.values() if owner.cycles]
        assert cycle.pending is not None and cycle.pending.underway()


@pytest.mark.parametrize("error", [OSError("full"), ValueError("bad name")])
def test_notice_that_cannot_be_queued_does_not_hold_up_the_negotiation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(*args: object) -> None:
        raise error

    series = Series(rig, monkeypatch, True, attempts=1)
    monkeypatch.setattr("jailbee.notification_spool.queue_host_notice", fail)
    series.miss()
    assert "continue working" in series.last and rig.memory.checkpoints._ledger.outgoing == []


def test_command_that_has_begun_is_no_unused_permission_in_an_ambiguous_session(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    series.watch.state("idle")
    power.crash_at(agent_input, "_submit_at_once", after=True)
    with pytest.raises(Crash):
        _advance(series.watch)
    power.on()
    _restart(series.watch)
    contexts = rig.memory.child_contexts
    run = contexts.identity(rig.memory.contexts["orch-uuid"].nodes["proj-kid"])
    rig.memory.checkpoints.in_doubt("orch-uuid", run, mono=series.watch.mono)
    cycle = rig.memory.checkpoints._owners["orch-uuid"].cycles[run]
    assert cycle.held is None and cycle.pending is not None


# -- the clocks ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("passed", "stepped", "left"),
    [
        (0, 0, 120),
        (50, 0, 70),
        (200, 0, 0),
        (50, 30, 40),  # The clock was set forward: less is left, never more.
        (50, -20, 90),
        (10, -20, 0),  # It reads less than before: how much time passed is unknown.
    ],
)
def test_deadline_after_a_reboot_is_never_extended_beyond_what_was_left(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    passed: float,
    stepped: float,
    left: float,
) -> None:
    """Only the host's clocks changed: a rebooted container has no negotiation to go on with."""
    series = Series(rig, monkeypatch)
    watch = series.watch
    monkeypatch.setattr(checkpoint_store, "boot_id", lambda: "another boot")
    watch.mono += passed + stepped  # The wall clock of the rig.
    base = watch.mono
    rig.memory.clock = lambda: watch.mono - base + 7.0  # The new boot is 7 seconds old.
    _restart(watch)
    if left:
        series.round(left - 1)
        assert series.counts == (1, 1, 0)
        series.round(1)
    else:
        series.round(3)
    assert series.counts[0] == 2


def test_wall_clock_step_without_a_reboot_changes_no_deadline(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    monkeypatch.setattr(checkpoint_store, "boot_id", lambda: "this boot")
    series.answer("decline")
    series.round(5, tokens=560_000)
    assert series.counts == (2, 2, 0)
    watch, base = series.watch, series.watch.mono
    watch.mono += 3600  # The wall clock of the rig jumps ahead.
    rig.memory.clock = lambda: watch.mono - 3600
    assert rig.memory.clock() == base
    _restart(watch)
    series.round(119)
    assert series.counts == (2, 2, 0)
    series.round(1)
    assert series.counts == (3, 3, 0)


def test_unknown_boot_counts_as_another_one(monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.orchestration.checkpoint_store import Moment, _translation

    clock = {"boot": "", "mono": 50.0, "wall": 1000.0}
    assert _translation(clock, "", Moment(5.0, 1010.0))(90.0) == 35.0


# -- the broker itself -----------------------------------------------------------------


def test_broker_restores_before_its_first_round_and_tries_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_orchestration_broker import _sigterm

    series = Series(rig, monkeypatch)
    series.answer("decline")
    monkeypatch.setattr(broker, "state_root", lambda: rig.root)
    monkeypatch.setattr(broker, "_stage_container_app", lambda memory: None)
    found: list[int] = []
    load = checkpoint_store.Ledger.load
    failures = [StoreError("locked")]

    def flaky(*args: Any, **kwargs: Any) -> object:
        if failures:
            raise failures.pop()
        return load(*args, **kwargs)

    def tick(*args: object, memory: broker_state.BrokerMemory, **kwargs: object) -> bool:
        found.append(len(memory.checkpoints.owners()))
        if len(found) == 3:
            _sigterm()
        return False

    monkeypatch.setattr(checkpoint_store.Ledger, "load", flaky)
    monkeypatch.setattr(broker, "tick", tick)
    monkeypatch.setattr("jailbee.orchestration.executor.serve_requests", lambda *a, **k: None)
    monkeypatch.setattr(broker, "_pause", lambda *a: None)
    assert broker.run_broker(rig.incus) == 0
    assert found == [0, 1, 1]


def test_store_path_is_the_message_database(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """An older broker opens it as before: no schema change, only documents it never reads."""
    Series(rig, monkeypatch)
    with BrokerStore(store_path(rig.root)).transaction(write=False) as con:
        (version,) = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    assert version == "6" and len(_documents(rig)) == 1
