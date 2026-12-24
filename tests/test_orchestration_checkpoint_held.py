"""A void permission is gone at once; the note about it waits for a silent ending."""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee.orchestration import checkpoint_messages, labels, outbox, socket_ops
from jailbee.orchestration.actions import Outcome
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_socket_send import (
    CompactWatch,
    _advance,
    _checkpoint_policy,
    _message,
    _new_work,
    _notes,
    _requests,
)
from tests.transcript_turns import append

both_roles = pytest.mark.parametrize("self_target", [False, True])


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def _boundary(watch: CompactWatch) -> None:
    append(
        watch.transcript,
        [watch.turn.system(watch.now, "compact_boundary", compactMetadata={"trigger": "manual"})],
    )


def _events(watch: CompactWatch) -> list[dict[str, object]]:
    return [e for e in watch.events() if str(e["kind"]).startswith("checkpoint")]


def _send_done(watch: CompactWatch) -> None:
    rig = watch.rig
    rig.dispatch.side_effect = None
    rig.dispatch.return_value = Outcome("done", "accepted")
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_message("finished", kind="done"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )


@both_roles
def test_queued_compaction_is_silent_from_its_dequeue_to_its_boundary(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    append(watch.transcript, [watch.turn.queue(watch.now, "enqueue", "/compact ")])
    _advance(watch)
    append(watch.transcript, [watch.turn.queue(watch.now, "dequeue")])
    watch.end_turn()
    for _ in range(20):
        _advance(watch, 4)
    watch.sample()
    assert _notes(watch) == []
    _boundary(watch)
    watch.state("idle")
    for _ in range(3):
        _advance(watch, 200)
    assert (watch.turns, _notes(watch), _events(watch)) == ([], [], [])


@both_roles
def test_compaction_that_outlasts_the_limit_is_silent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """`/compact` typed right after the turn: the session is busy and nothing says why."""
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.end_turn()
    for _ in range(50):
        _advance(watch, 4)
    watch.sample()
    assert (_notes(watch), _events(watch)) == ([], [])
    _boundary(watch)
    watch.state("idle")
    for _ in range(3):
        _advance(watch, 200)
        watch.sample()
    assert (watch.turns, _notes(watch), _events(watch)) == ([], [], [])


@both_roles
def test_busy_session_is_waited_for_at_most_five_minutes(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.end_turn()
    _advance(watch, 60)
    _advance(watch, 299)
    assert _notes(watch) == []
    _advance(watch, 1)
    (note,) = _notes(watch)
    assert "timed out" in note
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-failed", "checkpoint-requested"]
    _advance(watch, 10)
    assert len(_notes(watch)) == 1


@both_roles
def test_a_session_that_settles_without_a_compaction_is_told_soon(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.end_turn()
    _advance(watch, 60)
    request = _requests(rig, watch.target_uuid)[-1]
    _advance(watch, 40)
    watch.state("idle")  # Exactly what the permission waited for, but too late.
    _advance(watch, 1)
    late = watch.send_checkpoint("again", "Old note.", request=request)
    assert "it was cancelled: timed out" in str(late["detail"])
    _advance(watch, 4)
    assert _notes(watch) == []
    _advance(watch, 1)
    assert len(_notes(watch)) == 1
    assert watch.turns == []


def test_newer_record_explains_the_busy_session(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.end_turn()
    _advance(watch, 60)
    append(watch.transcript, [watch.turn.user(watch.now, "Do this instead.")])
    _advance(watch, 1)
    _advance(watch, 4)
    assert _notes(watch) == []
    _advance(watch, 1)
    assert len(_notes(watch)) == 1


def test_running_subagent_explains_the_busy_session(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.in_turn = False
    records = watch.turn.end(watch.now)
    end = next(record for record in records if record.get("subtype") == "turn_duration")
    end["pendingBackgroundAgentCount"] = 1
    append(watch.transcript, records)
    _advance(watch, 60)
    (note,) = _notes(watch)
    assert "timed out" in note


@pytest.mark.parametrize("arrives", [True, False])
def test_done_right_after_the_checkpoint_is_silent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, arrives: bool
) -> None:
    """Claude records the command before the broker receives the `done` it sends."""
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    command = "jailbee inbox send message --kind done --text x"
    append(watch.transcript, [watch.turn.bash(watch.now, command, "toolu_done")])
    _advance(watch)
    assert _notes(watch) == []
    if arrives:
        _send_done(watch)
    watch.state("idle")
    for _ in range(10):
        _advance(watch, 1)
    assert watch.turns == []
    assert len(_notes(watch)) == (0 if arrives else 1)
    assert ("checkpoint-failed" in [e["kind"] for e in _events(watch)]) is not arrives


@both_roles
def test_compaction_after_newer_work_is_silent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    _new_work(watch, "message")
    _advance(watch)
    watch.mono += 1
    _boundary(watch)
    for _ in range(4):
        _advance(watch, 3)
    watch.sample()
    assert (watch.turns, _notes(watch), _events(watch)) == ([], [], [])


@both_roles
@pytest.mark.parametrize("newer_work", [True, False])
def test_held_note_keeps_no_permission(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, newer_work: bool
) -> None:
    """Even evidence that would allow the action now cannot revive it."""
    from jailbee.accounts.adapters.claude import ClaudeAdapter
    from jailbee.accounts.models import OfferedTurn

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.end_turn()
    if newer_work:
        _new_work(watch, "message")
    _advance(watch, 1 if newer_work else 60)
    monkeypatch.setattr(ClaudeAdapter, "offered_turn", lambda *a, **k: OfferedTurn("ended"))
    watch.state("idle")
    for _ in range(4):
        _advance(watch, 1)
        watch.sample()
    assert _notes(watch) == [] and watch.turns == []
    for _ in range(4):
        _advance(watch, 1)
        watch.sample()
    assert len(_notes(watch)) == 1 and watch.turns == []


def test_holding_a_note_voids_the_permission() -> None:
    from datetime import UTC, datetime

    from jailbee.orchestration.checkpoint_actions import Offer, PendingAction
    from jailbee.orchestration.checkpoint_cycle import Cycle
    from jailbee.orchestration.checkpoint_held import after_newer_work

    offer = Offer("ck-1", "claude", datetime(2026, 12, 24, tzinfo=UTC), "m1", 0)
    pending = PendingAction("Note.", offer, deadline=60, completion_seconds=60)
    cycle = Cycle(None, "compact", "compact", pending=pending)
    cycle.hold(after_newer_work(offer, "newer work", mono=1))
    assert cycle.pending is None
    assert cycle.owes_note()


@both_roles
@pytest.mark.parametrize("change", ["off", "none", "ambiguous", "ungranted"])
def test_held_note_is_not_lost_when_the_negotiation_ends(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    _new_work(watch, "message")
    _advance(watch)
    assert _notes(watch) == []
    if change == "ungranted":
        del watch.orch["config"][labels.GRANT]
    elif change == "ambiguous":
        monkeypatch.setattr(rig.memory.child_contexts, "ambiguous", lambda node: True)
    else:
        key = "self_action" if self_target else "action"
        _checkpoint_policy(rig, **{"action": "off", key: change})
    watch.sample()
    assert len(_notes(watch)) == 1
    for _ in range(3):
        _advance(watch, 10)
        watch.sample()
    assert len(_notes(watch)) == 1
    assert watch.turns == []


def test_held_note_is_sent_again_after_a_failed_delivery(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    _new_work(watch, "message")
    _advance(watch)
    deliver, failures = outbox.deliver, [OSError("disk full")]

    def failing(*args: object, **kwargs: object) -> object:
        if failures:
            raise failures.pop()
        return deliver(*args, **kwargs)  # type: ignore[arg-type]  # forwards the real call

    monkeypatch.setattr(checkpoint_messages.outbox, "deliver", failing)
    _advance(watch, 5)
    assert failures == [] and _notes(watch) == [] and _events(watch) == []
    _advance(watch, 1)
    assert len(_notes(watch)) == 1
    assert "checkpoint-failed" in [e["kind"] for e in _events(watch)]


def test_child_that_finishes_gets_no_held_note(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    _new_work(watch, "message")
    _advance(watch)
    watch.child["config"][labels.STATE] = labels.STATE_DONE
    watch.sample()
    for _ in range(3):
        _advance(watch, 10)
    assert _notes(watch) == []
