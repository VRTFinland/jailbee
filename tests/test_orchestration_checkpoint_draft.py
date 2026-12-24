"""A checkpoint's action leaves alone what the user has typed but not sent.

Counted at the agent's pane and its inbox; the screens are captured ones
(docs/manual-testing.md, "What the input box shows").
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from jailbee import agent_input
from jailbee.accounts.adapters.claude_prompt import DRAFT, STASHED, SUBAGENT_VIEW, UNKNOWN
from jailbee.accounts.adapters.claude_turn import TAKEN_BACK
from tests.claude_screens import EMPTY
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_actions import _self_fresh
from tests.test_orchestration_socket_send import (
    CompactWatch,
    _advance,
    _fresh_child,
    _notes,
)
from tests.transcript_turns import append

both_roles = pytest.mark.parametrize("self_target", [False, True])
BLOCKED = {
    "draft": DRAFT,
    "typed-lines": DRAFT,
    "stashed": STASHED,
    "subagent-view": SUBAGENT_VIEW,
    "transcript-view": UNKNOWN,
}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


@both_roles
@pytest.mark.parametrize("box", BLOCKED)
def test_compact_waits_for_an_empty_input_box(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, box: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    watch.box = box
    _advance(watch)
    assert watch.turns == [] and _notes(watch) == []
    watch.box = EMPTY
    _advance(watch, 5)
    assert watch.turns == ["/compact"]


@both_roles
@pytest.mark.parametrize("box", BLOCKED)
def test_a_draft_that_stays_is_named_as_the_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, box: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    watch.box = box
    for _ in range(8):
        _advance(watch, 10)
    assert watch.turns == []
    (note,) = _notes(watch)
    assert BLOCKED[box] in note


@both_roles
def test_a_draft_that_returns_after_the_compaction_holds_back_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    _advance(watch)
    watch.box = "stash-restored"
    watch.complete()
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.box = EMPTY
    _advance(watch, 5)
    assert len(watch.turns) == 2 and "Continue the tests." in watch.turns[1]


@pytest.mark.parametrize("box", BLOCKED)
def test_fresh_does_not_close_a_child_with_a_draft(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, box: str
) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    watch.box = box
    for _ in range(8):
        _advance(watch, 10)
    assert done == []
    (note,) = _notes(watch)
    assert BLOCKED[box] in note


def test_fresh_goes_ahead_once_the_draft_is_gone(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    watch.box = "draft"
    _advance(watch)
    assert done == []
    watch.box = EMPTY
    _advance(watch, 5)
    assert done == ["kill", "launch"]


def test_the_orchestrators_own_restart_waits_for_its_draft(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    restart = agent_input.restart_session
    drafted = agent_input.RestartOutcome(agent_input.INPUT_BLOCKED, DRAFT)
    monkeypatch.setattr(agent_input, "restart_session", lambda *a, **k: drafted)
    _advance(watch)
    assert done == [] and _notes(watch) == []
    monkeypatch.setattr(agent_input, "restart_session", restart)
    _advance(watch, 5)
    assert done == ["restart"]


@pytest.mark.parametrize("action", ["compact", "compact self", "fresh", "fresh self"])
def test_input_taken_back_before_the_checkpoint_blocks_either_action(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    if action == "fresh":
        watch, kills, _ = _fresh_child(rig, monkeypatch)
        done: list[object] = [kills]
    elif action == "fresh self":
        watch, restarts = _self_fresh(rig, monkeypatch)
        done = [restarts]
    else:
        watch = CompactWatch(rig, monkeypatch, self_target=action.endswith("self"))
        watch.checkpoint()
        watch.state("idle")
        done = [watch.turns]
    # Taken back in the turn before the one that sent the checkpoint.
    former_end, *offering = watch.transcript.read_text().splitlines(keepends=True)
    before = watch.now - timedelta(minutes=1)
    watch.transcript.write_text(former_end)
    append(watch.transcript, [watch.turn.queue(before, "enqueue", "And this.")])
    append(watch.transcript, [watch.turn.queue(before, "popAll")])
    with watch.transcript.open("a") as stream:
        stream.writelines(offering)
    for _ in range(8):
        _advance(watch, 10)
    assert done == [[]]
    (note,) = _notes(watch)
    assert TAKEN_BACK in note
