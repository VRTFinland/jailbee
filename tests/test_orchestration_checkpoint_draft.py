"""An accepted checkpoint acts without a look at the input box, and tells how it ended.

A draft that is there after all goes out with the command, as Claude Code 2.1.358 did
(docs/manual-testing.md, "Text that joins a draft").
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from jailbee.accounts.adapters.claude_turn import TAKEN_BACK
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
NAME = "fix the import of empty sections " * 3
PROMPT = "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT}"
SCREENS = {
    # #288: a long session name takes the place of the box's upper border.
    "long session name": f"1 2 1\n {NAME}… ─\n{PROMPT}\xa0\n{'─' * 111}\n",
    "unknown": "1 0 0\nsomething else\n",
}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def _show(watch: CompactWatch, screen: str) -> None:
    """What the agent's terminal answers to whoever looks at it."""

    def execute(container: str, cmd: list[str], **kwargs: object) -> str:
        if "capture-pane" in cmd[-1]:
            return SCREENS[screen]
        return watch.execute(container, cmd, **kwargs)

    watch.rig.incus.exec.side_effect = execute


@both_roles
@pytest.mark.parametrize("screen", SCREENS)
def test_compact_starts_whatever_the_screen_shows(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, screen: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    _show(watch, screen)
    watch.checkpoint()
    watch.state("idle")
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.complete()
    _advance(watch)
    assert len(watch.turns) == 2 and "Continue the tests." in watch.turns[1]


@pytest.mark.parametrize("screen", SCREENS)
def test_fresh_restarts_a_child_whatever_its_screen_shows(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, screen: str
) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    _show(watch, screen)
    _advance(watch)
    assert done == ["kill", "launch"]


@both_roles
def test_a_command_that_joined_a_draft_ends_as_an_unconfirmed_compaction(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.events()

    # The agent answers the message that they became, and is at rest again.
    append(watch.transcript, [watch.turn.user(watch.now, "please do not del/compact")])
    append(watch.transcript, watch.turn.request(watch.now))
    watch.in_turn = True
    watch.state("busy")
    _advance(watch)
    watch.state("idle")
    for _ in range(8):
        _advance(watch, 10)

    assert watch.turns == ["/compact"]
    (ended,) = [e for e in watch.events() if str(e["kind"]).startswith("checkpoint")]
    assert (ended["kind"], ended["stage"], ended["uncertain"]) == (
        "checkpoint-failed",
        "completion",
        True,
    )
    assert "timed out waiting for compaction to finish" in str(ended["detail"])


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
