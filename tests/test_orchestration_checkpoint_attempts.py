"""One series of checkpoint requests: what costs an attempt, what does not, and how it ends."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from jailbee import agent_input
from jailbee.incus import IncusError
from jailbee.orchestration import (
    checkpoint_messages,
    checkpoint_series,
    checkpoint_store,
    labels,
    outbox,
)
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_held import _boundary, _send_done
from tests.test_orchestration_socket_send import (
    CompactWatch,
    _advance,
    _checkpoint_policy,
    _new_work,
    _requests,
)

both_roles = pytest.mark.parametrize("self_target", [False, True])
MINUTE = 60.0


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


class Series:
    """An agent at high context in a 1M window; 2 minutes to answer, 7 to complete."""

    def __init__(
        self,
        rig: Rig,
        monkeypatch: pytest.MonkeyPatch,
        self_target: bool = False,
        *,
        action: str = "compact",
        attempts: int = 3,
    ) -> None:
        self.rig = rig
        self.watch = CompactWatch(rig, monkeypatch, self_target=self_target)
        self.policy = {"response_timeout": "2m", "completion_timeout": "7m"}
        key = "self_action" if self_target else "action"
        _checkpoint_policy(
            rig, **{"action": "off", key: action}, **self.policy, max_attempts=attempts
        )
        self.sent = 0
        self.tokens = 500_000
        self.round()

    def round(self, seconds: float = 0, *, tokens: int | None = -1, age: float = 2) -> None:
        self.watch.mono += seconds
        if tokens is None or tokens > 0:
            self.tokens = tokens
        self.watch.observe(self.tokens, session_id=self.watch.session_id, window=1_000_000, age=age)

    @property
    def requests(self) -> list[str]:
        return _requests(self.rig, self.watch.target_uuid)

    @property
    def last(self) -> str:
        return str(self.watch.alerts()[-1]["body"])

    @property
    def counts(self) -> tuple[int, int, int]:
        """Requests made, messages from the broker, texts typed into the agent's pane."""
        return len(self.requests), len(self.watch.alerts()), len(self.watch.turns)

    def reply(self, kind: str = "checkpoint", request: str | None = None) -> dict[str, object]:
        self.sent += 1
        named = {"request": request} if request else {}
        return self.watch.send_checkpoint(f"r{self.sent}", "Because.", kind=kind, **named)

    def answer(self, kind: str = "checkpoint") -> None:
        reply = self.reply(kind)
        assert reply["state"] == "done", reply

    def events(self) -> list[str]:
        found = [str(e["kind"]) for e in self.watch.events()]
        return [kind for kind in found if kind.startswith("checkpoint")]

    # Three ways to lose an attempt.

    def miss(self) -> None:
        self.round(2 * MINUTE)

    def overtake(self) -> None:
        self.answer()
        _new_work(self.watch, "message")
        _advance(self.watch)
        _advance(self.watch, 5)
        self.end_work()

    def stay_busy(self) -> None:
        self.answer()
        _advance(self.watch, 59)
        before = self.counts
        _advance(self.watch, 1)
        assert self.counts != before
        self.end_work()

    def end_work(self) -> None:
        self.watch.in_turn = True
        self.watch.end_turn()


# -- one budget ------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize(
    "order",
    [
        ("miss", "overtake", "stay_busy"),
        ("stay_busy", "miss", "overtake"),
        ("overtake", "stay_busy", "miss"),
    ],
)
def test_every_kind_of_failure_costs_one_attempt_of_the_same_budget(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, order: tuple[str, ...]
) -> None:
    series = Series(rig, monkeypatch, self_target)
    reasons = {
        "miss": "was not answered in time",
        "overtake": "newer work took over",
        "stay_busy": "timed out waiting for the agent to become idle",
    }
    for number, failure in enumerate(order, 1):
        assert series.counts == (number, number, 0)
        asked = series.requests[-1]
        getattr(series, failure)()
        assert reasons[failure] in series.last
        if number < 3:  # The reason and the new request share one message.
            assert series.requests[-1] != asked
            assert f"Answer request {series.requests[-1]} by " in series.last
    assert series.counts == (3, 4, 0)
    assert "Answer request" not in series.last
    assert "continue working" in series.last
    for _ in range(5):
        series.round(24 * 60 * MINUTE)
        _advance(series.watch)
    assert series.counts == (3, 4, 0)


@both_roles
@pytest.mark.parametrize("attempts", [1, 2, 5])
def test_max_attempts_counts_the_first_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, attempts: int
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=attempts)
    for _ in range(attempts + 3):
        series.miss()
    assert series.counts == (attempts, attempts + 1, 0)


@both_roles
def test_next_attempt_can_still_succeed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    series.overtake()
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    series.watch.complete()
    _advance(series.watch, 5)
    assert series.watch.turns[0] == "/compact"
    assert series.counts == (3, 3, 2)


@both_roles
@pytest.mark.parametrize("seen_first", ["reply", "round"])
def test_late_reply_is_refused_and_costs_nothing_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, seen_first: str
) -> None:
    """Whether it comes before the broker's round or after the new request went out."""
    series = Series(rig, monkeypatch, self_target)
    (first,) = series.requests
    series.events()
    if seen_first == "reply":
        series.watch.mono += 2 * MINUTE
        assert "deadline expired" in str(series.reply()["detail"])
        assert series.events() == ["checkpoint-overdue", "checkpoint-late"]
        assert "deadline expired" in str(series.reply()["detail"])
        series.round()
        assert series.events() == ["checkpoint-late", "checkpoint-requested"]
    else:
        series.miss()
        assert series.events() == ["checkpoint-overdue", "checkpoint-requested"]
    assert series.counts == (2, 2, 0)
    late = series.reply(request=first)
    assert late["state"] == "refused"
    assert "deadline expired" in str(late["detail"]) and series.requests[-1] in str(late["detail"])
    assert series.events() == ["checkpoint-late"]
    series.miss()
    series.miss()
    assert series.counts == (3, 4, 0)


def test_second_crossing_does_not_refund_an_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.miss()
    series.round(5, tokens=10_000)
    series.round(5, tokens=500_000)  # The open request again, with its old deadline.
    assert series.counts == (3, 3, 0)
    series.round(109)
    assert series.counts == (3, 3, 0)
    series.round(1)
    assert series.counts == (4, 4, 0)
    series.miss()
    assert series.counts == (4, 5, 0)


# -- the three deadlines ---------------------------------------------------------


@both_roles
def test_reply_is_due_from_the_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    for _ in range(2):
        due = series.watch.now + timedelta(minutes=2)
        assert f" by {due:%Y-%m-%d %H:%M:%S} UTC:" in series.last
        before = series.counts
        series.round(2 * MINUTE - 1)
        assert series.counts == before
        series.round(1)
        assert series.counts == (before[0] + 1, before[1] + 1, 0)


@both_roles
def test_start_limit_counts_from_acceptance(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.round(2 * MINUTE - 1)
    series.answer()  # In the last second: the reply deadline no longer matters.
    _advance(series.watch, 59)
    assert series.counts == (1, 1, 0)
    _advance(series.watch, 1)
    assert series.counts == (2, 2, 0)


@both_roles
def test_command_that_provably_was_not_typed_by_the_limit_costs_an_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")

    def fail(*args: object, **kwargs: object) -> str:
        series.watch.mono += MINUTE
        raise IncusError("load-buffer failed")

    rig.incus.exec_with_input.side_effect = fail
    _advance(series.watch)
    assert series.counts == (2, 2, 0)
    assert "not applied" in series.last


@both_roles
@pytest.mark.parametrize("completes", [True, False])
def test_completion_is_due_from_the_submission_and_never_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, completes: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    series.answer()
    _advance(series.watch, 50)
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == ["/compact"]
    series.events()
    series.round(7 * MINUTE - 3)
    assert series.events() == []
    if completes:
        series.watch.complete()
        series.round()
        assert series.counts == (2, 2, 2)
        assert "checkpoint-applied" in series.events()
        return
    series.round(3)
    assert series.events() == ["checkpoint-failed"]
    for _ in range(5):
        series.round(10 * MINUTE)
    assert series.counts == (2, 3, 1)  # One note, but no second compact, request or note.
    assert "If your context was compacted" in str(series.watch.alerts()[-1]["body"])


@both_roles
def test_continuation_refused_under_the_pane_lock_is_no_failure_to_start(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    watch = series.watch
    series.answer()
    watch.state("idle")
    _advance(watch)
    watch.complete()
    probes = 0

    def busy_at_last(container: str, cmd: list[str], **kwargs: object) -> str:
        nonlocal probes
        if container == watch.target and cmd[-1] in ("--background", str(watch.start)):
            probes += 1
            if probes == 2:
                watch.mono += 7 * MINUTE
                watch.state("busy")
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = busy_at_last
    series.events()
    _advance(watch, 5)
    assert probes == 2
    assert series.events() == ["checkpoint-failed"]
    for _ in range(3):
        series.round(10 * MINUTE)
    assert series.counts == (1, 2, 1)
    assert "Your context was compacted" in series.last and "«Because.»" in series.last


# -- answers that are no failure -------------------------------------------------


@both_roles
def test_deferral_keeps_what_is_left_of_the_budget(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    for growth in (1, 2, 3):  # Each reminder is a new request, but no new attempt.
        series.answer("defer")
        series.round(60 * MINUTE)
        assert series.counts[0] == 1 + growth
        series.round(1, tokens=500_000 + growth * 50_000)
        assert series.counts == (2 + growth, 2 + growth, 0)
    series.stay_busy()
    assert series.counts == (6, 6, 0)
    series.answer("defer")
    series.stay_busy()  # The deferred request takes its checkpoint, which fails too.
    assert series.counts == (6, 7, 0)
    assert "Answer request" not in series.last


@both_roles
def test_growth_after_a_decline_has_a_budget_of_its_own(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    series.overtake()
    series.answer("decline")
    series.events()
    series.round(24 * 60 * MINUTE)
    assert series.counts == (3, 3, 0) and series.events() == []
    series.round(1, tokens=550_000)
    assert series.counts == (4, 4, 0)
    for _ in range(5):
        series.miss()
    assert series.counts == (6, 7, 0)


@both_roles
@pytest.mark.parametrize("phase", ["asked", "accepted", "held"])
def test_compaction_ends_a_later_attempt_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, phase: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    if phase != "asked":
        series.answer()
    if phase == "held":
        _new_work(series.watch, "message")
        _advance(series.watch)
    series.events()
    series.watch.mono += 1
    _boundary(series.watch)
    for _ in range(5):
        _advance(series.watch, 30)
        series.round(30)
    assert series.counts == (2, 2, 0)
    assert series.events() == []


def test_done_ends_a_later_attempt_silently(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)
    series.miss()
    series.answer()
    _new_work(series.watch, "message")
    _advance(series.watch)
    _send_done(series.watch)
    series.watch.child["config"][labels.STATE] = labels.STATE_DONE
    for _ in range(5):
        _advance(series.watch, 30)
        series.round(30)
    assert series.counts == (2, 2, 0)


# -- the context when an attempt ends --------------------------------------------


@both_roles
def test_drop_ends_the_series_and_the_next_crossing_starts_anew(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    series.round(2 * MINUTE, tokens=10_000)
    assert series.counts == (2, 2, 0)  # Nobody waits, and there is nothing to ask for.
    series.round(5, tokens=500_000)
    for _ in range(5):
        series.miss()
    assert series.counts == (5, 6, 0)


@both_roles
@pytest.mark.parametrize("failure", ["miss", "overtake"])
def test_series_goes_on_once_the_context_is_known_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, failure: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.round(1, age=0)
    snapshot = rig.memory.child_contexts.snapshot
    rig.memory.child_contexts.snapshot = lambda: None
    if failure == "miss":
        series.watch.mono += 2 * MINUTE
        rig.tick(now=series.watch.now)
        assert series.counts == (1, 1, 0)
    else:
        series.overtake()
        assert series.counts == (1, 2, 0)  # Its action is not coming: it must not wait.
        assert "not applied" in series.last
    rig.memory.child_contexts.snapshot = snapshot
    series.round(10)
    told = series.counts[1]
    assert series.counts[0] == 2
    assert ("not answered in time" if failure == "miss" else "newer work") in series.last
    series.miss()
    series.miss()
    assert series.counts == (3, told + 2, 0)


@both_roles
@pytest.mark.parametrize("dropped", ["before", "after"])
def test_drop_seen_around_an_unknown_context_starts_anew(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, dropped: str
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=2)
    if dropped == "before":
        series.round(5, tokens=10_000)
    snapshot = rig.memory.child_contexts.snapshot
    rig.memory.child_contexts.snapshot = lambda: None
    series.watch.mono += 2 * MINUTE
    rig.tick(now=series.watch.now)
    rig.memory.child_contexts.snapshot = snapshot
    if dropped == "after":
        series.round(5, tokens=10_000)
    assert series.counts == (1, 1, 0)
    series.round(5, tokens=500_000)
    assert series.counts == (2, 2, 0)
    assert "not answered in time" not in series.last
    for _ in range(5):
        series.miss()
    assert series.counts == (3, 4, 0)


@both_roles
def test_full_window_after_the_last_attempt_waits_for_growth(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.round(5, tokens=880_000)
    for _ in range(3):
        series.miss()
    assert series.counts == (3, 4, 0)
    for tokens in (900_000, 929_999):
        series.round(5, tokens=tokens)
        assert series.counts == (3, 4, 0)
    series.round(5, tokens=930_000)
    assert series.counts == (4, 5, 0)
    assert "has grown since the last request" in series.last and "nearly full" in series.last


@both_roles
def test_growth_into_a_full_window_starts_only_one_new_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    for _ in range(3):
        series.miss()
    assert series.counts == (3, 4, 0)
    series.round(5, tokens=900_000)
    assert series.counts == (4, 5, 0)
    assert "has grown since the last request" in series.last and "nearly full" in series.last
    for _ in range(5):
        series.miss()
    assert series.counts == (6, 8, 0)
    series.round(5, tokens=949_999)
    assert series.counts == (6, 8, 0)


@pytest.mark.parametrize("exhausted", [False, True])
def test_full_window_escalates_after_a_changed_action_unless_the_series_was_used_up(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, exhausted: bool
) -> None:
    series = Series(rig, monkeypatch, attempts=1)
    series.round(5, tokens=880_000)
    if exhausted:
        series.miss()
    _checkpoint_policy(rig, action="fresh", **series.policy, max_attempts=1)
    series.round(5)
    assert len(series.requests) == 1
    series.round(5, tokens=900_000)
    assert len(series.requests) == (1 if exhausted else 2)


def test_full_window_in_a_series_does_not_refund_an_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.miss()
    series.round(5, tokens=900_000)
    assert series.counts == (3, 3, 0)
    series.miss()
    series.miss()
    assert series.counts == (4, 5, 0)


# -- refusals before anything was typed or closed --------------------------------


@both_roles
def test_refused_restart_is_asked_for_again_with_its_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, action="fresh")
    target = (
        (agent_input, "restart_session")
        if self_target
        else ("jailbee.orchestration.actions.checkpoint_restart",)
    )
    from jailbee.orchestration.actions import refused

    restarts: list[object] = []

    def refuse(*args: object, **kwargs: object) -> object:
        restarts.append(args)
        reason = "the launcher is unknown"
        if self_target:
            return agent_input.RestartOutcome("unknown_launcher", reason)
        return refused(reason)

    monkeypatch.setattr(*target, refuse)
    for number in (1, 2, 3):
        assert series.counts == (number, number, 0)
        series.watch.state("busy")
        series.answer()
        series.events()
        series.watch.state("idle")
        _advance(series.watch, 5)
        assert "not applied (the launcher is unknown)" in series.last
        after = "checkpoint-requested" if number < 3 else "checkpoint-failed"
        assert series.events() == ["checkpoint-applied", after]
    assert series.counts == (3, 4, 0) and len(restarts) == 3


@both_roles
def test_lost_grant_ends_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """The same action would be refused again, so it is not asked for again."""
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")
    real = rig.incus.config_get_checked.side_effect
    limited = '{"max_running_children": 2, "operations": ["message", "spawn"]}'
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        limited if key == labels.GRANT else real(name, key)
    )
    for _ in range(5):
        _advance(series.watch, 5)
        series.round(5)
    assert series.counts == (1, 2, 0)
    assert "restart is not in the current grant" in series.last


def test_no_request_goes_to_a_session_that_may_be_another_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch, action="fresh")
    series.answer()
    series.watch.state("idle")
    sessions = agent_input.live_sessions
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: [])
    _advance(series.watch)
    assert series.counts == (1, 2, 0)
    series.round()  # Measured before the refusal: it says nothing about who is there now.
    assert series.counts == (1, 2, 0)
    monkeypatch.setattr(agent_input, "live_sessions", sessions)
    series.round(5)
    assert series.counts == (2, 3, 0)
    assert "session could not be identified" in series.last


# -- delivery --------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("attempts", [1, 3])
def test_failed_delivery_does_not_cost_another_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, attempts: int
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=attempts)
    series.events()
    deliver = outbox.deliver

    def fail(*args: object, **kwargs: object) -> object:
        raise OSError("disk full")

    monkeypatch.setattr(checkpoint_messages.outbox, "deliver", fail)
    for _ in range(4):
        series.round(2 * MINUTE)
    assert series.counts == (1, 1, 0) and series.events() == []
    monkeypatch.setattr(checkpoint_messages.outbox, "deliver", deliver)
    series.round(1)
    assert "checkpoint-overdue" in series.events()
    for _ in range(5):
        series.miss()
    assert series.counts == (attempts, attempts + 1, 0)


# -- an unknown reading is no reading --------------------------------------------


@both_roles
@pytest.mark.parametrize("failure", ["miss", "overtake"])
def test_reading_without_a_window_does_not_end_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, failure: str
) -> None:
    """180k is high only by its percentage, so without the window it says nothing."""
    series = Series(rig, monkeypatch, self_target)
    watch = series.watch
    series.round(1, tokens=10_000)
    watch.mono += 1
    watch.sample()  # 180k of 200k: the open request again.
    asked, told, _ = series.counts
    if failure == "overtake":
        series.answer()
        _new_work(watch, "message")
        _advance(watch)
    watch.mono += 2 * MINUTE if failure == "miss" else 5
    watch.observe(180_000, session_id=watch.session_id, window=None)
    waited = failure == "overtake"  # Only then the agent waits for an action.
    assert series.counts == (asked, told + waited, 0)
    if waited:
        assert "A new request may follow" in series.last
        assert "no further request" not in series.last
    watch.mono += 10
    watch.sample()
    assert series.counts == (asked + 1, told + waited + 1, 0)
    for _ in range(4):  # Two of three attempts were left, not a new budget.
        watch.mono += 2 * MINUTE
        watch.sample()
    assert series.counts == (asked + 2, told + waited + 3, 0)


@both_roles
def test_reply_from_an_ambiguous_session_costs_one_attempt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    real = agent_input.live_sessions
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: [])
    reply = series.reply()
    assert reply["state"] == "refused" and "ambiguous" in str(reply["detail"])
    monkeypatch.setattr(agent_input, "live_sessions", real)
    series.watch.state("idle")
    assert series.reply()["state"] == "refused"  # The request is spent, whatever comes later.
    _advance(series.watch, 5)
    assert series.watch.turns == []
    series.round(5)
    assert series.requests[1:] and "ambiguous" in series.last
    for _ in range(4):
        series.miss()
    assert len(series.requests) == 3 and series.watch.turns == []
    assert "Answer request" not in series.last


@both_roles
@pytest.mark.parametrize("phase", ["asked", "deferred", "accepted", "held", "declined"])
def test_ambiguous_round_does_not_end_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, phase: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.miss()
    contexts, watch = rig.memory.child_contexts, series.watch
    if phase in ("deferred", "declined"):
        series.answer({"deferred": "defer", "declined": "decline"}[phase])
    elif phase != "asked":
        series.answer()
    if phase == "held":
        _new_work(watch, "message")
        _advance(watch)
    watch.mono += 1
    with monkeypatch.context() as patch:
        patch.setattr(contexts, "ambiguous", lambda node: True)
        patch.setattr(contexts, "snapshot", lambda: None)
        rig.tick(now=watch.now)
        assert series.counts == (2, 2, 0)
        watch.state("idle")
        for _ in range(3):
            _advance(watch, 5)
            rig.tick(now=watch.now)
        assert watch.turns == []
        # Whoever waits for an action is released even if the session stays ambiguous.
        assert series.counts == (2, 3 if phase in ("accepted", "held") else 2, 0)
    if phase in ("asked", "deferred"):
        series.answer()  # The request is still good.
        _advance(watch)
        assert watch.turns == ["/compact"]
        return
    if phase == "declined":
        series.round(5)
        assert series.counts == (2, 2, 0)
        series.round(5, tokens=550_000)
        assert series.counts == (3, 3, 0)
        return
    series.round(5)
    assert series.counts == (3, 4, 0)
    series.miss()
    assert series.counts == (3, 5, 0)  # That was the last of three attempts.


@both_roles
def test_ambiguous_round_does_not_drop_a_submitted_compact(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    with monkeypatch.context() as patch:
        patch.setattr(rig.memory.child_contexts, "ambiguous", lambda node: True)
        series.round(5)
    series.watch.complete()
    _advance(series.watch, 5)
    assert series.counts == (1, 1, 2)


@both_roles
@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_limit_reached_without_seeing_the_session_asks_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, action: str
) -> None:
    series = Series(rig, monkeypatch, self_target, action=action)
    series.answer()
    series.watch.state("idle")
    real = agent_input.live_sessions
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: [])
    _advance(series.watch, 1)
    _advance(series.watch, 59)
    assert series.counts == (1, 2, 0), series.last
    monkeypatch.setattr(agent_input, "live_sessions", real)
    series.round(5)
    assert series.counts == (2, 3, 0)


def test_session_unseen_at_the_limit_is_still_in_doubt_after_a_busy_spell(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    series.watch.state("idle")
    series.watch.state("busy")  # Perhaps compacting: the note waits until it settles.
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: [])
    _advance(series.watch, 1)
    _advance(series.watch, 59)
    assert series.counts == (1, 1, 0)
    series.watch.state("idle")
    _advance(series.watch, 1)
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0), series.last


@both_roles
def test_session_replaced_between_rounds_gets_no_request_of_the_old_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    watch = series.watch
    series.answer()
    _new_work(watch, "message")
    _advance(watch)
    other = "00000002-0000-4000-8000-000000000002"
    with monkeypatch.context() as patch:
        patch.setattr(rig, "tick", lambda **kwargs: None)
        watch.observe(500_000, session_id=other, window=1_000_000)
    _advance(watch, 5)
    assert series.counts == (1, 2, 0)


@both_roles
def test_reading_without_a_session_does_not_continue_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    with monkeypatch.context() as patch:
        patch.setattr(rig.memory.child_contexts, "snapshot", lambda: None)
        series.watch.mono += 2 * MINUTE
        rig.tick(now=series.watch.now)
    series.watch.mono += 5
    series.watch.observe(500_000, session_id=None, window=1_000_000)
    assert series.counts == (1, 1, 0)
    series.round(5)
    assert series.counts == (2, 2, 0)


@both_roles
def test_compaction_ends_a_series_that_waits_for_a_reading(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    with monkeypatch.context() as patch:
        patch.setattr(rig.memory.child_contexts, "snapshot", lambda: None)
        series.watch.mono += 2 * MINUTE
        rig.tick(now=series.watch.now)
    series.watch.mono += 1
    _boundary(series.watch)
    for _ in range(3):
        series.round(5)
    assert series.counts == (1, 1, 0)


def test_missed_last_reply_after_a_drop_needs_no_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch, attempts=1)
    series.round(2 * MINUTE, tokens=10_000)
    assert series.counts == (1, 1, 0)


@both_roles
@pytest.mark.parametrize("kind", ["decline", "defer"])
def test_decision_exactly_at_the_deadline_is_late(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.watch.mono += 2 * MINUTE
    reply = series.reply(kind)
    assert reply["state"] == "refused" and "deadline expired" in str(reply["detail"])


# -- the action when an attempt ends ---------------------------------------------


@both_roles
@pytest.mark.parametrize("readable", [True, False])
def test_action_changed_while_a_note_is_held_is_not_offered_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, readable: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    _new_work(series.watch, "message")
    _advance(series.watch)
    configs = rig.configs.return_value
    key = "self_action" if self_target else "action"
    _checkpoint_policy(rig, **{"action": "off", key: "none"}, **series.policy)
    if not readable:
        rig.configs.return_value = {"proj": None}
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0)
    assert "not applied" in series.last and "Answer request" not in series.last
    if readable:
        series.round(5)
        assert series.counts == (1, 2, 0)
    else:  # Nothing was learned about the action, so the series goes on.
        rig.configs.return_value = configs
        series.round(5)
        assert series.counts == (2, 3, 0)


def test_child_action_changed_by_its_label_is_not_offered_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    _new_work(series.watch, "message")
    _advance(series.watch)
    series.watch.child["config"][labels.CHECKPOINT] = "fresh"
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 0)


def test_changed_action_ends_a_series_that_waits_for_a_reading(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(rig.memory.child_contexts, "snapshot", lambda: None)
        series.watch.mono += 2 * MINUTE
        rig.tick(now=series.watch.now)
    series.watch.child["config"][labels.CHECKPOINT] = "none"
    series.round(5)
    assert series.counts == (1, 1, 0)


@pytest.mark.parametrize("first", ["compact", "fallback"])
def test_fallback_is_reported_once_per_change(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    def fall_back() -> None:
        monkeypatch.setattr(checkpoint_series, "compact_command", lambda *args: None)

    if first == "fallback":
        fall_back()
    series = Series(rig, monkeypatch)
    assert ("checkpoint-fallback" in series.events()) == (first == "fallback")
    fall_back()
    series.miss()
    assert "action: fresh" in series.last
    assert ("checkpoint-fallback" in series.events()) == (first == "compact")


# -- actions that began ----------------------------------------------------------


@both_roles
def test_busy_pane_at_the_completion_deadline_is_no_failure_to_start(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    series.watch.complete()

    def busy(*args: object, **kwargs: object) -> agent_input.Outcome:
        series.watch.mono += 7 * MINUTE
        return agent_input.Outcome("pane_busy", "Another turn is being submitted")

    monkeypatch.setattr(agent_input, "send", busy)
    _advance(series.watch, 5)
    assert series.counts == (1, 2, 1), series.last
    assert "Another turn is being submitted" in series.last and "«Because.»" in series.last


@both_roles
def test_agent_is_released_when_the_orchestration_ends_after_the_submission(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == ["/compact"]
    del series.watch.orch["config"][labels.GRANT]
    series.watch.complete()
    for _ in range(3):
        series.round(60)
        _advance(series.watch, 60)
    assert series.counts == (1, 2, 1)
    assert "orchestration has ended" in series.last and "«Because.»" in series.last


@pytest.mark.parametrize("seen", ["sent", "label"])
@pytest.mark.parametrize("before", ["open", "decline", "checkpoint"])
def test_child_resumed_after_done_is_asked_again_after_growth(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, before: str, seen: str
) -> None:
    series = Series(rig, monkeypatch)
    if before != "open":
        series.answer(before)
    series.round(5, tokens=540_000)
    if seen == "sent":
        _send_done(series.watch)
    series.watch.child["config"][labels.STATE] = labels.STATE_DONE
    # Its last turn, and whatever else it does while it is done, calls for nothing.
    series.round(5, tokens=560_000)
    series.round(5, tokens=920_000)
    assert series.counts == (1, 1, 0)
    del series.watch.child["config"][labels.STATE]
    series.round(5)
    series.round(5, tokens=969_999)
    assert series.counts == (1, 1, 0)
    series.round(5, tokens=970_000)
    assert series.counts == (2, 2, 0)


def test_child_resumed_after_exhaustion_and_done_still_waits_for_growth(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.round(5, tokens=880_000)
    for _ in range(3):
        series.miss()
    assert series.counts == (3, 4, 0)
    series.watch.child["config"][labels.STATE] = labels.STATE_DONE
    series.round(5)
    del series.watch.child["config"][labels.STATE]
    series.round(5, tokens=929_999)  # Nearly full, without a growth step.
    assert series.counts == (3, 4, 0)
    series.round(5, tokens=930_000)
    assert series.counts == (4, 5, 0)


def test_child_that_stays_done_is_stored_once(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch)
    series.watch.child["config"][labels.STATE] = labels.STATE_DONE
    series.round(5)
    written: list[str] = []
    monkeypatch.setattr(
        checkpoint_store, "write_state", lambda con, key, value: written.append(key)
    )
    series.round(5)
    assert written == []
