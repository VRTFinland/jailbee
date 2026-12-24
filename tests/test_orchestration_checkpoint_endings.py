"""Checkpoints that end outside the ordinary course: a lost child, a refused reply, a change.

Each ending is reported once, for the true reason, to whoever can act on it, and none of
them leaves an agent waiting or never asked again.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import pytest

from jailbee import agent_input
from jailbee.incus import IncusError, IncusTimeoutError
from jailbee.notification_spool import SpoolReader, instance_directory, spool_root
from jailbee.notify import queue_notify
from jailbee.orchestration import agent_session, checkpoint_report, labels, socket_ops
from jailbee.orchestration.actions import Outcome
from jailbee.orchestration.checkpoint_state import Reason
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_actions import _fresh_child
from tests.test_orchestration_checkpoint_attempts import MINUTE, Series
from tests.test_orchestration_checkpoint_continuation import NOTE, _said, _submitted
from tests.test_orchestration_checkpoint_held import _boundary
from tests.test_orchestration_checkpoint_routing import Audience, rig
from tests.test_orchestration_compact_background import ReplayWatch
from tests.test_orchestration_socket_send import (
    CompactWatch,
    ContextWatch,
    _advance,
    _checkpoint_policy,
    _message,
    _new_work,
)

__all__ = ["rig"]

both_roles = pytest.mark.parametrize("self_target", [False, True])


def _limit_grant(rig: Rig) -> Callable[[], None]:
    """The live grant loses `restart`; the result gives it back."""
    real = rig.incus.config_get_checked.side_effect
    limited = json.dumps({"max_running_children": 2, "operations": ["message", "spawn"]})
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        limited if key == labels.GRANT else real(name, key)
    )

    def restore() -> None:
        rig.incus.config_get_checked.side_effect = real

    return restore


def _settle(watch: ReplayWatch, rounds: int = 4) -> None:
    for _ in range(rounds):
        _advance(watch, 20)
        watch.sample()


# -- a submitted command whose agent is out of reach -------------------------------


def _reboot(watch: ContextWatch, monkeypatch: pytest.MonkeyPatch, *, agent: bool = False) -> None:
    contexts = watch.rig.memory.child_contexts
    real = contexts.identity
    monkeypatch.setattr(
        contexts,
        "identity",
        lambda node: (
            real(node)
            if node.key != watch.target_uuid
            else (node.key, real(node)[1] if agent else 999.0, 999.0 if agent else None)
        ),
    )


def _lose(watch: ReplayWatch, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    if how == "stopped":
        watch.child["status"] = "Stopped"
        if watch.child.get("state"):
            watch.child["state"] = {**watch.child["state"], "status": "Stopped"}
    elif how in ("rebooted", "agent"):
        _reboot(watch, monkeypatch, agent=how == "agent")
    elif how == "shared":
        watch.rig.memory.shared_uuids = {watch.target_uuid}
    elif how == "released":
        del watch.child["config"][labels.SPAWNED_BY]
    else:
        watch.child["config"][labels.SPAWNED_BY] = "proj-other"


LOST = {
    "stopped": ("the container was stopped", False),
    "rebooted": ("the container was restarted", True),
    "agent": ("the agent was restarted", False),
    "released": ("the child was released", True),
    "adopted": ("the child was released", True),
    "shared": ("another container has the same instance id", True),
}


@pytest.mark.parametrize("how", LOST)
def test_child_lost_after_the_command_is_reported_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    _lose(watch, monkeypatch, how)
    watch.sample()
    if how == "shared":
        rig.memory.shared_uuids = set()
    reason, stranded = LOST[how]
    lines, notices = audience.heard()
    (line,) = lines
    assert line.startswith("broker (checkpoint): Context checkpoint of kid: compact: ")
    assert "compaction not confirmed" in line and reason in line
    assert [container for container, _ in notices] == ["proj-kid"] * stranded
    assert all(reason in text for _, text in notices)
    # Only the agent of a shared id can still be told; it keeps its own note.
    told = _said(watch)
    assert len(told) == (how == "shared") and all(NOTE in text for text in told)
    _settle(watch)
    assert audience.lines() == [] and len(audience.notices()) == stranded
    assert watch.turns == ["/compact"]


def test_confirmed_compaction_of_a_stopped_child_is_reported_as_such(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    watch.compact()
    rig.incus.exec_with_input.side_effect = IncusError("not now")
    _advance(watch)
    _lose(watch, monkeypatch, "stopped")
    watch.sample()
    (line,) = audience.lines()
    assert "compacted, but the continuation was not sent: the container was stopped" in line


@pytest.mark.parametrize("how", LOST)
def test_child_that_worked_on_before_it_was_lost_needs_no_report(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    watch.compact()
    _new_work(watch, "message")
    _lose(watch, monkeypatch, how)
    watch.sample()
    assert audience.heard() == ([], []) and _said(watch) == []


@pytest.mark.parametrize("how", LOST)
def test_child_that_is_done_is_lost_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    watch.child["config"][labels.STATE] = labels.STATE_DONE
    _lose(watch, monkeypatch, how)
    _settle(watch, 2)
    assert audience.heard() == ([], []) and _said(watch) == []


def test_destroyed_child_is_lost_silently(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    rig.incus.list_containers.return_value = [watch.orch]
    for _ in range(2):
        rig.tick(now=watch.now)
    assert [line for line in audience.lines() if "heckpoint" in line] == []
    assert audience.notices() == []


@pytest.mark.parametrize("how", LOST)
def test_agent_of_a_child_lost_before_the_command_is_released(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Nothing had begun: only an agent that still waits must hear of it, and nobody else."""
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=False)
    watch.checkpoint(NOTE)
    audience = Audience(watch)
    _lose(watch, monkeypatch, how)
    watch.sample()
    told = [text for text in _said(watch) if "was not applied" in text]
    assert len(told) == (how in ("released", "adopted", "shared"))
    assert all(LOST[how][0] in text for text in told)
    assert audience.heard() == ([], []) and watch.turns == []


@pytest.mark.parametrize("how", ["rebooted", "shared"])
@pytest.mark.parametrize("submitted", [False, True])
def test_orchestrator_lost_to_its_own_checkpoint_is_reported_to_the_user(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str, submitted: bool
) -> None:
    if submitted:
        watch = _submitted(rig, monkeypatch, self_target=True)
    else:
        watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=True)
        watch.checkpoint(NOTE)
    audience = Audience(watch)
    _lose(watch, monkeypatch, how)
    _settle(watch, 2)
    lines, notices = audience.heard()
    assert lines == [] and [container for container, _ in notices] == ["proj-orch"] * submitted
    assert all(LOST[how][0] in text for _, text in notices)
    assert len(_said(watch)) == (how == "shared")


# -- the child's own text ------------------------------------------------------------


@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_checkpoint_the_broker_acts_on_is_history(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    series = Series(rig, monkeypatch, action=action)
    audience = Audience(series.watch)
    series.answer()
    assert audience.heard() == ([], [])
    (row,) = [r for r in rig.store.history("orch-uuid") if r.from_name == "kid"]
    assert (row.item["kind"], row.item["body"]) == ("checkpoint", "Because.")
    # Stored as read, so it does not count as new work for the orchestrator either.
    assert row.acked_at == row.created_at


def test_checkpoint_without_an_action_is_the_orchestrators_to_handle(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch, action="none")
    audience = Audience(series.watch)
    series.answer()
    assert audience.heard() == (["kid (checkpoint): Because."], [])


def test_checkpoint_that_cannot_be_relayed_is_refused_and_keeps_the_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("jailbee.orchestration.messages.deliver", fail)
        reply = series.reply()
    assert (reply["state"], reply["detail"]) == ("refused", "broker error")
    series.watch.state("idle")
    _advance(series.watch)
    assert series.watch.turns == []
    series.answer()


@pytest.mark.parametrize("how", ["compacted", "unreadable"])
@both_roles
def test_refused_reply_reaches_the_orchestrator_only_as_the_childs_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, how: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    if how == "compacted":
        series.watch.mono += 5
        _boundary(series.watch)
    else:

        def fail(*args: object) -> None:
            raise IncusError("no answer")

        monkeypatch.setattr(agent_input, "live_sessions", fail)
    reply = series.reply()
    expected = "compacted after the request" if how == "compacted" else "send it again"
    assert reply["state"] == "refused" and expected in str(reply["detail"])
    assert audience.heard() == ([] if self_target else ["kid (checkpoint): Because."], [])


# -- a reply after the grant or the action changed -------------------------------------


@both_roles
@pytest.mark.parametrize("change", ["grant", "action"])
def test_refused_reply_has_one_report_with_the_true_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    if change == "grant":
        _limit_grant(rig)
        reason = Reason.DEGRADED.text
    else:
        key = "self_action" if self_target else "action"
        policy = {"action": "off", key: "fresh", **series.policy}
        _checkpoint_policy(rig, **policy)
        # The configuration of the last round is what the reply is checked against.
        cfg = rig.configs.return_value["proj"]
        context = rig.memory.contexts["orch-uuid"]
        monkeypatch.setattr(context, "cfg", cfg)
        if self_target is False:
            monkeypatch.setattr(rig.memory.contexts["kid-uuid"], "cfg", cfg)
        reason = "the checkpoint action changed"
    reply = series.reply()
    assert reply["state"] == "refused" and reason in str(reply["detail"])
    for _ in range(3):
        series.round(5)
    lines, notices = audience.heard()
    if self_target:
        assert lines == []
        ((container, notice),) = notices
        assert container == "proj-orch" and reason in notice
    else:
        (report,) = lines  # One wake-up, with the text: a read message cannot be opened again.
        assert report.startswith("broker (checkpoint): ") and reason in report and notices == []
        (row,) = [r for r in rig.store.history("orch-uuid") if r.from_name == "kid"]
        assert row.item["body"] == "Because." and row.acked_at == row.created_at
        assert "its text: «Because.»" in report
    assert series.watch.turns == []


# -- changes that concern nobody ---------------------------------------------------------


OTHER_SESSION = "00000002-0000-4000-8000-000000000002"


@both_roles
@pytest.mark.parametrize("state", ["open", "deferred", "declined"])
@pytest.mark.parametrize("change", ["session", "action", "off"])
def test_change_while_no_agent_waits_alerts_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, state: str, change: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    if state != "open":
        series.answer("defer" if state == "deferred" else "decline")
    audience.lines()
    if change == "session":
        series.watch.observe(10_000, session_id=OTHER_SESSION, window=1_000_000)
    else:
        action = {"action": "off", "self_action" if self_target else "action": "off"}
        if change == "action":
            action["self_action" if self_target else "action"] = "fresh"
        _checkpoint_policy(rig, **action, **series.policy)
        series.round(5)
    lines, notices = audience.heard()
    assert [line for line in lines if "has high context" not in line] == [] and notices == []
    cancelled = [e for e in audience.raw if e.get("outcome") == "cancelled"]
    assert len(cancelled) == (state != "declined")


@both_roles
@pytest.mark.parametrize("change", ["session", "action"])
def test_change_while_an_agent_waits_is_reported_to_its_orchestrator(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer()
    if change == "session":
        series.watch.observe(500_000, session_id=OTHER_SESSION, window=1_000_000)
    else:
        key = "self_action" if self_target else "action"
        _checkpoint_policy(rig, **{"action": "off", key: "fresh"}, **series.policy)
        series.round(5)
    lines, notices = audience.heard()
    assert len(lines) == (not self_target) and notices == []
    assert all("compact: cancelled before it started: " in line for line in lines)
    assert len(audience.history()) == self_target


def test_fallback_is_announced_once_in_a_series(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jailbee.orchestration.checkpoint_series.compact_command", lambda *a: None)
    series = Series(rig, monkeypatch)
    audience = Audience(series.watch)
    lines = audience.lines()
    assert len(lines) == 1 and "fallback for child kid (fresh)" in lines[0]
    for tokens in (560_000, 620_000, 680_000):
        series.answer("defer")
        series.round(60, tokens=tokens)
    assert series.counts[0] == 4 and audience.heard() == ([], [])
    # A decline ends the series; the next one says it again.
    series.answer("decline")
    series.round(60, tokens=740_000)
    assert series.counts[0] == 5 and len(audience.lines()) == 1


# -- when the agent is asked again -----------------------------------------------------------


@both_roles
@pytest.mark.parametrize("ended", ["exhausted", "declined", "deferred", "open", "accepted"])
def test_changed_action_keeps_the_growth_wait(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, ended: str
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1)
    if ended == "exhausted":
        series.miss()
    elif ended != "open":
        kinds = {"declined": "decline", "deferred": "defer", "accepted": "checkpoint"}
        series.answer(kinds[ended])
    key = "self_action" if self_target else "action"
    _checkpoint_policy(rig, **{"action": "off", key: "fresh"}, **series.policy, max_attempts=1)
    series.round(5, tokens=540_000)
    asked = series.counts[0]
    series.round(60, tokens=549_999 if ended in ("exhausted", "declined", "deferred") else 540_001)
    assert series.counts[0] == asked == 1
    series.round(60, tokens=550_000)
    assert series.counts[0] == 2
    assert "Effective follow-up action: fresh" in series.last
    series.round(60, tokens=560_000)
    assert series.counts[0] == 2


def test_changed_action_keeps_a_drop_that_was_already_seen(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.round(5, tokens=290_000)
    _checkpoint_policy(rig, action="fresh", **series.policy)
    series.round(5, tokens=290_000, age=60)  # An old reading shows no drop of its own.
    series.round(5, tokens=310_000)  # A crossing, but not a growth step.
    assert series.counts[0] == 2


def test_deferral_of_a_request_that_is_void_gets_no_cooling_reminder(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    watch = series.watch

    def cool() -> None:
        """Idle since a moment ago, with a cache of 100 seconds of which 85 are over."""
        event = watch.mono + 10
        watch.mono += 95
        watch.observe(
            500_000,
            session_id=watch.session_id,
            window=1_000_000,
            state="idle",
            event_at=event,
            ttl=100,
        )

    series.answer("defer")
    cool()
    assert series.counts[0] == 2  # What a deferral normally brings.
    series.answer("defer")
    series.round(5, tokens=560_000)  # Growth allows another cooling reminder.
    series.answer("defer")
    _checkpoint_policy(rig, action="fresh", **series.policy)
    series.round(5, tokens=560_000)
    asked = series.counts[0]
    cool()
    assert series.counts[0] == asked


@both_roles
@pytest.mark.parametrize("where", ["reply", "start", "fresh", "pressure"])
def test_lost_grant_waits_for_growth_and_then_asks_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, where: str
) -> None:
    series = Series(
        rig, monkeypatch, self_target, action="fresh" if where == "fresh" else "compact"
    )
    if where == "pressure":
        series.round(5, tokens=910_000)
    if where == "reply":
        restore = _limit_grant(rig)
        assert series.reply()["state"] == "refused"
    else:
        series.answer()
        series.watch.state("idle")
        restore = _limit_grant(rig)
        for _ in range(2):
            _advance(series.watch, 5)
    restore()
    asked, high = series.counts[0], series.tokens or 0
    series.round(60, tokens=high + 49_999)
    assert series.counts[0] == asked
    series.round(60, tokens=high + 50_000)
    assert series.counts[0] == asked + 1
    series.round(60, tokens=high + 60_000)
    assert series.counts[0] == asked + 1
    assert series.watch.turns == []


def test_uncertain_restart_waits_for_growth(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch, _, _ = _fresh_child(rig, monkeypatch)

    def hang(*args: object, **kwargs: object) -> None:
        raise IncusTimeoutError("timed out after 120s")

    monkeypatch.setattr(agent_session.tmux, "kill_window", hang)
    for _ in range(3):
        _advance(watch, 5)
        watch.sample()
    told = len(watch.alerts())
    watch.mono += 60
    watch.observe(189_999, session_id=watch.session_id)  # From 180k, in a 200k window.
    assert len(watch.alerts()) == told
    watch.mono += 60
    watch.observe(190_000, session_id=watch.session_id)
    assert len(watch.alerts()) == told + 1


def test_growth_after_an_uncertain_action_counts_from_the_last_reading_before_its_end(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    _advance(series.watch, 7 * MINUTE)
    series.round(5, tokens=550_000)
    assert series.counts[0] == 2


def test_growth_after_an_exhaustion_in_doubt_counts_from_the_next_reading(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reading at hand may be another session's."""
    series = Series(rig, monkeypatch, attempts=1)
    with monkeypatch.context() as patch:
        patch.setattr(agent_input, "live_sessions", lambda *args: [])
        assert "ambiguous" in str(series.reply()["detail"])
        _advance(series.watch, 5)
    assert "no further request follows" in series.last
    series.round(5, tokens=540_000)
    series.round(60, tokens=589_999)
    assert series.counts[0] == 1
    series.round(60, tokens=590_000)
    assert series.counts[0] == 2


# -- the user's notice ----------------------------------------------------------------------


@both_roles
def test_agents_own_notices_never_fold_a_failure_away(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    if self_target:
        series = Series(rig, monkeypatch, True, attempts=1)
        watch: CompactWatch = series.watch
    else:
        watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    seconds = [0.0]
    audience.reader = SpoolReader(clock=lambda: seconds[0])
    for _ in range(3):
        queue_notify("build done", "x", spool=instance_directory(spool_root(), watch.target_uuid))
    assert any("more" in text for _, text in audience.notices())
    seconds[0] = 5
    if self_target:
        series.miss()
    else:
        _lose(watch, monkeypatch, "rebooted")
        watch.sample()
    reason = "no reply in time" if self_target else "the container was restarted"
    assert len([text for _, text in audience.notices() if reason in text]) == 1


# -- quiet by design ----------------------------------------------------------------------------


def test_fresh_restart_that_works_alerts_nobody(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch, action="fresh")
    audience = Audience(series.watch)
    started = Outcome("started", "restarted")
    monkeypatch.setattr("jailbee.orchestration.actions.checkpoint_restart", lambda *a, **k: started)
    series.answer()
    series.watch.state("idle")
    _advance(series.watch)
    assert audience.heard() == ([], [])
    assert [e["outcome"] for e in audience.raw if e["kind"] == "checkpoint-applied"] == ["started"]


def test_request_is_withdrawn_from_the_stream_after_an_outside_compaction(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    audience = Audience(series.watch)
    series.watch.mono += 5
    _boundary(series.watch)
    series.round(5)
    assert audience.heard() == ([], []) and audience.raw == []


def test_own_checkpoint_before_the_first_round_wakes_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    audience = Audience(watch)
    rig.tick(now=watch.now)
    rig.memory.checkpoints = type(rig.memory.checkpoints)()
    assert watch.send_checkpoint("early", "Me.", request="ck-1")["state"] == "refused"
    assert audience.heard() == ([], [])
    assert [e["kind"] for e in audience.raw] == ["checkpoint-not-used"]
    # Nor does anything later in its negotiation.
    _checkpoint_policy(rig, action="off", self_action="compact", timeout="45s", max_attempts=1)
    watch.sample()
    watch.mono += 45
    watch.sample()
    lines, notices = audience.heard()
    assert lines == [] and len(notices) == 1


@both_roles
def test_end_of_the_orchestration_names_whose_checkpoint_it_was(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    audience = Audience(watch)
    del watch.orch["config"][labels.GRANT]
    watch.sample()
    ((_, notice),) = audience.notices()
    title = "Self-checkpoint failed" if self_target else "Child checkpoint needs a look"
    assert title in notice


@both_roles
def test_history_that_cannot_be_written_does_not_stop_the_checkpoint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=2)
    audience = Audience(series.watch)

    def fail(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(checkpoint_report, "keep_in_history", fail)
    for _ in range(4):
        series.miss()
    assert series.counts == (2, 3, 0)
    lines, notices = audience.heard()
    (report,) = [text for _, text in notices] if self_target else lines
    assert "no action after 2 attempts" in report


# -- the action `none` ----------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("why", ["configured", "grant", "capability"])
def test_unanswered_request_without_an_action_is_not_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, why: str
) -> None:
    if why == "capability" and not self_target:
        pytest.skip("a child falls back to a restart")
    if why == "capability":
        name = "jailbee.orchestration.checkpoint_series.compact_command"
        monkeypatch.setattr(name, lambda *args: None)
    series = Series(
        rig, monkeypatch, self_target, action="none" if why == "configured" else "compact"
    )
    if why == "grant":
        _limit_grant(rig)
        series.miss()  # The first request still offered the action.
    asked = 2 if why == "grant" else 1
    assert series.counts == (asked, asked, 0)
    assert "Effective follow-up action: none." in series.last
    audience = Audience(series.watch)
    series.events()
    series.miss()
    assert series.events() == ["checkpoint-overdue"]
    for tokens in (500_000, 560_000, 700_000, 899_999):
        series.round(2 * MINUTE, tokens=tokens)
    assert series.counts == (asked, asked, 0) and series.events() == []
    assert audience.heard() == ([], [])
    assert "deadline expired" in str(series.reply()["detail"])
    # A drop and a new crossing ask again, as after any request.
    series.round(5, tokens=10_000)
    series.round(5, tokens=500_000)
    assert series.counts == (asked + 1, asked + 1, 0)


@both_roles
@pytest.mark.parametrize("attempts", [1, 3])
def test_action_that_is_possible_again_at_the_deadline_continues_the_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, attempts: int
) -> None:
    name = "jailbee.orchestration.checkpoint_series.live_restart_context"
    with monkeypatch.context() as unreadable:
        unreadable.setattr(name, lambda *args, **kwargs: None)
        series = Series(rig, monkeypatch, self_target, action="compact", attempts=attempts)
        assert "Effective follow-up action: none." in series.last
    audience = Audience(series.watch)
    series.miss()
    if attempts == 1:
        assert series.counts == (1, 2, 0)
        lines, notices = audience.heard()
        heard = [*lines, *(text for _, text in notices)]
        assert len([text for text in heard if "no action after 1 attempt" in text]) == 1
        return
    assert series.counts == (2, 2, 0)
    assert "Effective follow-up action: compact." in series.last


# -- the orchestrator's wake for a child's first message --------------------------------------


@pytest.mark.parametrize("before", ["decline", "defer", "checkpoint", "read note"])
def test_only_a_message_that_was_shown_is_the_childs_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    series = Series(rig, monkeypatch)
    watch = series.watch
    watch.child["last_used_at"] = "2026-01-02T12:00:00Z"  # Only its present run counts.
    series.round(5)

    def note(mid: str) -> None:
        sent = socket_ops.handle_send(
            rig.memory.contexts["kid-uuid"],
            rig.memory,
            rig.store,
            manifest={**_message(mid), "body": mid},
            body=None,
            wait=True,
            is_connected=lambda: True,
        )
        assert sent["state"] == "done"

    if before == "read note":
        note("quick")
        (row,) = [r for r in rig.store.history("orch-uuid") if r.from_name == "kid"]
        rig.store.ack("orch-uuid", row.id, now=time.time())
    else:
        series.answer(before)
    note("hello")
    waiters = rig.memory.waiters
    waiters.add(socket_ops.Waiter("orch-uuid", 2, frozenset({"done", "blocked"}), 0, 0, None))
    found = waiters.evaluate(rig.memory, rig.store, now=time.time(), mono=watch.mono)
    woken = [event for waiter, event in found if waiter.conn_id == 2]
    (shown,) = [r.id for r in rig.store.unacked("orch-uuid") if r.item.get("body") == "hello"]
    assert woken == ([] if before == "read note" else [{"kind": "message", "id": shown}])
