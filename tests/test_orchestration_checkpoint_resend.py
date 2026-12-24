"""A broker that crashes around an input or a restart of its own, and starts again.

Traces of the action decide, and tmux marks an input that was submitted. Only where a crash
leaves neither is it repeated, and once.
Counted at the pane: inputs, submissions, buffers left behind, and restarts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from jailbee import agent_input, tmux
from jailbee.incus import IncusError
from jailbee.orchestration import agent_watch, checkpoint_advance, checkpoint_compact, labels
from jailbee.orchestration.checkpoint_replacement import agent_now
from jailbee.orchestration.checkpoint_state import FreshResult
from jailbee.orchestration.store import BrokerStore, StoreError
from jailbee.orchestration.watch import load_watch
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_continuation import NOTE, _said, _submitted
from tests.test_orchestration_checkpoint_endings import _limit_grant
from tests.test_orchestration_checkpoint_held import _boundary
from tests.test_orchestration_checkpoint_restart import Crash, Power, _documents, _restart, power
from tests.test_orchestration_checkpoint_routing import Audience, rig
from tests.test_orchestration_compact_background import ReplayWatch
from tests.test_orchestration_socket_send import (
    CompactWatch,
    _advance,
    _checkpoint_policy,
    _fresh_child,
    _new_work,
)
from tests.transcript_turns import append

__all__ = ["power", "rig"]

both_roles = pytest.mark.parametrize("self_target", [False, True])
OTHER_SESSION = "00000002-0000-4000-8000-000000000002"

LOAD, SUBMIT, DELETE = "load-buffer", "paste-buffer", "delete-buffer"
POINTS = {
    "before anything": (LOAD, False),
    "loaded": (LOAD, True),
    "before the paste": (SUBMIT, False),
    "entered": (SUBMIT, True),
    "before the clean-up": (DELETE, False),
    "cleaned up": (DELETE, True),
}
# Nothing was typed up to the first ones; from the others on, the input is known to be submitted.
UNTYPED, TYPED = tuple(POINTS)[:3], tuple(POINTS)[3:]


class Pane:
    """What reaches the terminal; the broker can crash before or after any tmux command."""

    def __init__(self, watch: CompactWatch, power: Power) -> None:
        self.watch, self.power = watch, power
        self.pasted: list[str] = []
        self.buffers: dict[str, str] = {}
        self.crash: tuple[str, bool] | None = None
        self.dead = False
        # The answer to a submission is lost: whether tmux had carried it out.
        self.unanswered: bool | None = None
        incus = watch.rig.incus
        incus.exec.side_effect = lambda *a, **k: self.run(watch.execute, *a, **k)
        incus.exec_with_input.side_effect = lambda *a, **k: self.run(self.load, *a, **k)

    def load(self, container: str, cmd: list[str], text: str, **kwargs: object) -> str:
        self.buffers[cmd[-1].split(" -b ")[1].split()[0]] = text
        return ""

    def run(
        self, real: Callable[..., str], container: str, cmd: list[str], *a: Any, **k: Any
    ) -> str:
        if self.dead:
            raise Crash
        mark = next((m for m in (LOAD, SUBMIT, DELETE) if m in cmd[-1]), None)
        at, after = self.crash or (None, False)
        if mark is not None and mark == at and not after:
            self.die()
        if mark == SUBMIT and self.unanswered is False:
            raise IncusError("timed out")
        reply = real(container, cmd, *a, **k)
        if mark in (SUBMIT, DELETE):
            name = cmd[-1].split(" -b ")[1].split()[0]
            if mark == SUBMIT:
                assert "send-keys -t %1 Enter" in cmd[-1]  # Never the text without it.
                self.pasted.append(self.buffers[name])
                self.buffers[name] = "typed"
            else:
                self.buffers.pop(name, None)
        if mark == SUBMIT and self.unanswered:
            raise IncusError("timed out")
        if "tmux list-buffers" in cmd[-1]:
            return "".join(f"{name} {text[:50]}\n" for name, text in self.buffers.items())
        if mark is not None and mark == at:
            self.die()
        return reply

    def die(self) -> None:
        self.crash, self.dead = None, True
        self.power.patch.setattr(BrokerStore, "_tx", self.power.fail)
        raise Crash

    def crash_at(self, point: str) -> None:
        """Let the next check act, and crash there."""
        self.crash = POINTS[point]
        with pytest.raises(Crash):
            _advance(self.watch)
        assert self.dead
        self.dead = False
        self.power.on()

    @property
    def commands(self) -> int:
        return self.pasted.count("/compact")

    @property
    def continuations(self) -> int:
        return sum(f"«{NOTE}»" in text for text in self.pasted)


def _accepted(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> tuple[ReplayWatch, Pane, Audience]:
    """At rest, with an accepted checkpoint: the next check types `/compact`."""
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
    watch.checkpoint(NOTE)
    watch.rest()
    return watch, Pane(watch, power), Audience(watch)


def _compacted(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> tuple[ReplayWatch, Pane, Audience]:
    """Its compaction is complete: the next check types the continuation."""
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    return watch, Pane(watch, power), Audience(watch)


def _go_on(watch: CompactWatch, rounds: int = 3, seconds: float = 3, tokens: int = 180_000) -> None:
    for _ in range(rounds):
        _advance(watch, seconds)
        watch.sample(tokens)


def _silent(audience: Audience) -> bool:
    """Whether nobody heard anything besides the message of a peer."""
    lines, notices = audience.heard()
    return notices == [] and all(line.startswith("peer ") for line in lines)


def _message(watch: CompactWatch) -> None:
    """Another agent writes to its inbox."""
    item = {
        "version": 1,
        "id": "h-task",
        "type": "message",
        "from": "peer",
        "kind": "note",
        "body": "Task.",
    }
    watch.rig.store.insert_item(watch.target_uuid, watch.target, item, now=watch.now.timestamp())


def _settled(watch: CompactWatch, pane: Pane) -> None:
    """Two more restarts and every deadline: nothing is typed and nothing is said."""
    before = (list(pane.pasted), len(watch.alerts()))
    for _ in range(2):
        _restart(watch)
        _go_on(watch, 4, 20)
    assert (pane.pasted, len(watch.alerts())) == before
    assert pane.buffers == {}


def _reported(audience: Audience, self_target: bool, *parts: str) -> None:
    """The user, and a child's orchestrator, hear of it once, without the note."""
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == (0 if self_target else 1, 1)
    for text in (*lines, notices[0][1]):
        assert all(part in text for part in parts) and NOTE not in text


# -- the command ----------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("point", UNTYPED)
def test_command_without_a_trace_is_typed_once_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    _restart(watch)
    _advance(watch, 4)
    assert pane.commands == 0  # Its traces may still arrive.
    _advance(watch, 1)
    assert pane.commands == 1
    _restart(watch)  # Now it is known to be submitted.
    watch.compact()
    _go_on(watch)
    assert (pane.commands, pane.continuations) == (1, 1)
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("busy", [False, True])
def test_command_that_left_a_trace_is_not_typed_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, busy: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    if busy:  # A compaction leaves no record until it ends.
        watch.state("busy")
        _restart(watch)
        _go_on(watch, 5)
        assert pane.commands == 1
    watch.compact()
    watch.state("shell")
    _restart(watch, times=2)
    _go_on(watch)
    assert (pane.commands, pane.continuations) == (1, 1)
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("point", TYPED)
def test_command_known_to_be_submitted_is_not_typed_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    _restart(watch)
    _go_on(watch, 4)
    assert pane.commands == 1  # Not even without a trace.
    watch.compact()
    _go_on(watch)
    assert (pane.commands, pane.continuations) == (1, 1)
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
def test_command_known_to_be_submitted_keeps_its_completion_deadline(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    """45 seconds from the submission, whatever the restarts."""
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _restart(watch, down=10, times=2)
    _advance(watch, 24)
    assert audience.heard() == ([], [])
    _advance(watch, 1)
    _reported(audience, self_target, "compaction not confirmed", "timed out")
    assert pane.commands == 1
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("compacted", [False, True])
def test_input_is_never_repeated_while_its_mark_is_unread(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, compacted: bool
) -> None:
    """tmux answers no question about it, and nothing else tells either."""
    watch, pane, audience = (_compacted if compacted else _accepted)(
        rig, monkeypatch, power, self_target
    )
    pane.crash_at("entered")
    typed = list(pane.pasted)
    _tmux_is_mute(monkeypatch)
    _restart(watch)
    for _ in range(3):
        _advance(watch, 10)
    assert pane.pasted == typed and audience.heard() == ([], [])  # The answer may still come.
    _advance(watch, 15)
    step = "the continuation is uncertain" if compacted else "start uncertain"
    _reported(audience, self_target, step, "the broker restarted while")
    _go_on(watch, 3, 20)
    assert pane.pasted == typed
    assert audience.lines() == [] and len(audience.notices()) == 1


@both_roles
@pytest.mark.parametrize("compacted", [False, True])
@pytest.mark.parametrize("refused", [False, True])
def test_mark_that_is_read_late_settles_the_input(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    compacted: bool,
    refused: bool,
) -> None:
    """One question to tmux takes as long as the whole wait for traces.

    `refused`: the grant is lost right before a repetition would be typed.
    """
    watch, pane, audience = (_compacted if compacted else _accepted)(
        rig, monkeypatch, power, self_target
    )
    pane.crash_at("entered")
    typed = list(pane.pasted)
    ask, asked = agent_input.was_typed, []

    def slow(*args: Any) -> bool:
        asked.append(True)
        if len(asked) > 1:
            return ask(*args)
        watch.mono += 15
        raise IncusError("timed out")

    with monkeypatch.context() as patch:
        patch.setattr(agent_input, "was_typed", slow)
        if refused:
            _before_typing(patch, lambda: _limit_grant(rig))
        _restart(watch)
        _advance(watch)
    assert pane.pasted == typed and len(asked) > 1
    assert audience.heard() == ([], [])
    if not compacted:
        watch.compact()
        _advance(watch)
    assert pane.continuations == 1
    assert "compact: done" in audience.history()[-1]
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("compacted", [False, True])
@pytest.mark.parametrize("place", ["check", "send"])
def test_repetition_that_failed_before_it_was_typed_is_still_there(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    compacted: bool,
    place: str,
) -> None:
    """Its own buffer says nothing about the input that the crash cut off."""
    watch, pane, audience = (_compacted if compacted else _accepted)(
        rig, monkeypatch, power, self_target
    )
    pane.crash_at("before the paste")
    _restart(watch)
    failed: list[bool] = []

    def fail(*args: object, **kwargs: object) -> Any:
        failed.append(True)
        raise IncusError("no answer")

    with monkeypatch.context() as patch:
        if place == "check":
            _before_typing(
                patch, lambda: patch.setattr(checkpoint_compact, "read_restart_context", fail)
            )
        else:
            patch.setattr(agent_input, "send", fail)
        _advance(watch, 5)
    assert failed and pane.pasted == []
    _advance(watch)
    assert len(pane.pasted) == 1
    if not compacted:
        watch.compact()
        _go_on(watch)
        assert pane.commands == 1
    assert pane.continuations == 1
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("point", TYPED[1:])
@pytest.mark.parametrize("compacted", [False, True])
def test_second_crash_does_not_lose_the_proof_of_the_submission(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    point: str,
    compacted: bool,
) -> None:
    """The recovery stores what the mark says before it removes the mark."""
    start = _compacted if compacted else _accepted
    watch, pane, audience = start(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    typed = list(pane.pasted)
    pane.crash = POINTS[point]
    with pytest.raises(Crash):
        _restart(watch)
    pane.dead = False
    power.on()
    pane.buffers.clear()
    _restart(watch)
    _go_on(watch, 4)
    assert pane.pasted == typed
    if not compacted:
        watch.compact()
        _go_on(watch)
        assert pane.commands == 1
    assert pane.continuations == 1
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("compacted", [False, True])
def test_submission_whose_answer_was_lost_is_found_by_its_mark(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, compacted: bool
) -> None:
    """The call times out without a crash, after tmux had carried it out."""
    start = _compacted if compacted else _accepted
    watch, pane, audience = start(rig, monkeypatch, power, self_target)
    pane.unanswered = True
    _advance(watch)
    assert len(pane.pasted) == 1 and pane.buffers == {}
    pane.unanswered = None
    _advance(watch, 5)
    if not compacted:
        assert audience.heard() == ([], [])
        watch.compact()
        _advance(watch)
        assert pane.commands == 1
    assert pane.continuations == 1
    assert "compact: done" in audience.history()[-1]
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("compacted", [False, True])
@pytest.mark.parametrize("mute", [False, True])
def test_submission_without_an_answer_or_a_mark_is_uncertain(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    compacted: bool,
    mute: bool,
) -> None:
    start = _compacted if compacted else _accepted
    watch, pane, audience = start(rig, monkeypatch, power, self_target)
    pane.unanswered = mute
    if mute:
        _tmux_is_mute(monkeypatch)
    _advance(watch)
    step = "the continuation is uncertain" if compacted else "start uncertain"
    _reported(audience, self_target, step, "not confirmed")
    assert len(pane.pasted) == mute
    pane.unanswered = None
    _settled(watch, pane)


@both_roles
def test_lost_answer_leaves_the_completion_deadline_as_it_was(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.unanswered = True
    _advance(watch)
    _advance(watch, 44)
    assert audience.heard() == ([], [])
    _advance(watch, 1)
    _reported(audience, self_target, "compaction not confirmed", "timed out")
    assert pane.commands == 1


@both_roles
@pytest.mark.parametrize("point", UNTYPED)
def test_command_is_repeated_only_once_across_all_restarts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch, down=5)
    watch.mono += 4
    pane.crash_at(point)
    _restart(watch)
    _go_on(watch)
    _reported(audience, self_target, "start uncertain", "the broker restarted while")
    (note,) = _said(watch)
    assert "It is not known whether" in note and f"«{NOTE}»" in note
    _settled(watch, pane)
    assert pane.pasted == []
    assert audience.lines() == [] and len(audience.notices()) == 1


@both_roles
@pytest.mark.parametrize("change", ["process", "deadline", "compacting", "dialog", "grant"])
def test_command_is_not_repeated_if_a_guard_objects(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, change: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    if change == "process":
        watch.state("shell", start=456)
    elif change == "compacting":
        watch.state("busy")
    elif change == "dialog":
        watch.state("waiting")
    elif change == "grant":
        _limit_grant(rig)
    _restart(watch, down=60 if change == "deadline" else 0)
    _go_on(watch, 5, 12)
    assert pane.commands == 0
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == (0 if self_target else 1, 1)
    # Another agent is not told what a former one waited for.
    assert len(_said(watch)) == (change != "process")
    _settled(watch, pane)


def _before_typing(monkeypatch: pytest.MonkeyPatch, happen: Callable[[], None]) -> None:
    """Let it happen once the pane is locked, before the last checks."""
    lock = agent_input._pane_lock

    def locked(*args: Any, **kwargs: Any) -> object:
        monkeypatch.setattr(agent_input, "_pane_lock", lock)
        happen()
        return lock(*args, **kwargs)

    monkeypatch.setattr(agent_input, "_pane_lock", locked)


@both_roles
@pytest.mark.parametrize("kind", ["message", "queued", "inbox", "foreign"])
@pytest.mark.parametrize("late", [False, True])
def test_newer_work_or_a_foreign_compaction_ends_the_recovery_silently(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    kind: str,
    late: bool,
) -> None:
    """`late`: it arrives right before the repetition is typed."""
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)

    def happen() -> None:
        if kind == "foreign":
            append(
                watch.transcript,
                [
                    watch.turn.system(
                        watch.now, "compact_boundary", compactMetadata={"trigger": "auto"}
                    )
                ],
            )
        elif kind == "inbox":
            _message(watch)
        else:
            _new_work(watch, kind)

    if late:
        _before_typing(monkeypatch, happen)
    else:
        happen()
    _go_on(watch, 4)
    assert pane.pasted == [] and _silent(audience) and _said(watch) == []
    _settled(watch, pane)


def test_command_is_not_repeated_in_another_session(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, False)
    pane.crash_at("before the paste")
    _restart(watch)
    watch.session_id = OTHER_SESSION
    watch.state("shell")
    _go_on(watch, 4)
    assert pane.pasted == [] and _said(watch) == []
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == (1, 1)


@both_roles
def test_command_is_not_repeated_in_an_agent_that_took_over_during_the_look(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, _ = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)
    submit = checkpoint_compact._submit

    def replaced(step: Any) -> object:
        watch.state("shell", start=456)
        return submit(step)

    monkeypatch.setattr(checkpoint_compact, "_submit", replaced)
    _advance(watch, 5)
    assert watch.start == 456 and pane.pasted == []


@both_roles
def test_command_whose_permission_was_refused_at_the_last_look_is_void(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    """The intent was stored, but the broker knows that it typed nothing."""
    from jailbee.orchestration.checkpoint_store import Ledger

    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    intend = Ledger.intend

    def interrupted(ledger: Ledger) -> None:
        intend(ledger)
        _new_work(watch, "message")

    with monkeypatch.context() as patch:
        patch.setattr(Ledger, "intend", interrupted)
        _advance(watch)
    _restart(watch)
    _go_on(watch, 4)
    assert pane.pasted == [] and audience.heard() == ([], [])
    (note,) = [n for n in (str(a["body"]) for a in watch.alerts()) if "not applied" in n]
    assert NOTE not in note


@both_roles
def test_repetition_that_cannot_be_recorded_is_not_typed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    from jailbee.orchestration.checkpoint_store import Ledger

    watch, pane, _ = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)

    def fail(ledger: object) -> None:
        raise StoreError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Ledger, "intend", fail)
        _advance(watch, 5)
        _advance(watch)
        assert pane.pasted == []
    _advance(watch)  # Nothing was typed, so the repetition is still there.
    assert pane.pasted == ["/compact"]


@both_roles
def test_compaction_beyond_the_command_of_the_broker_is_somebody_elses(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    """Whoever compacted last decides how the session goes on."""
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)
    _advance(watch, 5)
    assert pane.commands == 1
    watch.compact()
    watch.mono += 2
    watch.compact()
    _go_on(watch, 5, 12)
    assert pane.continuations == 0
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
def test_repetition_that_claude_refuses_does_not_stop_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    pane.buffers.clear()  # Somebody deleted the mark.
    _restart(watch)
    _advance(watch, 5)
    assert pane.commands == 2
    watch.compact()
    watch.mono += 1
    said = "Not enough messages to compact."
    append(watch.transcript, watch.turn.local_command(watch.now, "/compact", said, refused=True))
    _go_on(watch, 5, 12)
    assert pane.continuations == 1 and audience.heard() == ([], [])


@both_roles
@pytest.mark.parametrize("point", ["before anything", "loaded", "before the paste"])
@pytest.mark.parametrize("after", [1, 25])
def test_users_own_compact_while_the_broker_is_down_is_not_continued(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    point: str,
    after: float,
) -> None:
    """The input buffer shows that the broker had typed nothing, however close it was."""
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    watch.mono += after
    watch.compact()
    _restart(watch, times=2)
    _go_on(watch, 4)
    assert pane.pasted == []
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


def _tmux_is_mute(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> Any:
        raise IncusError("no answer")

    monkeypatch.setattr(agent_input, "was_typed", fail)


@both_roles
def test_compact_of_unknown_origin_gets_a_note_and_no_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _tmux_is_mute(monkeypatch)
    watch.compact()
    _restart(watch)
    _go_on(watch, 2)
    assert audience.heard() == ([], [])  # The answer may still come.
    _go_on(watch, 4, 12)
    assert (pane.commands, pane.continuations) == (1, 0)
    _reported(audience, self_target, "start uncertain", "the broker restarted while")
    (note,) = _said(watch)
    assert "It is not known whether" in note and f"«{NOTE}»" in note
    assert "Otherwise continue the work in this session" in note


@both_roles
def test_compact_of_unknown_origin_that_came_too_late_is_the_users(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _tmux_is_mute(monkeypatch)
    watch.mono += 61
    watch.compact()
    _restart(watch)
    _go_on(watch, 5, 12)
    assert pane.pasted == []
    assert audience.heard() == ([], []) and _said(watch) == []


# -- the wait for the compaction --------------------------------------------------------


@both_roles
def test_submitted_command_waits_on_under_its_own_deadline(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    """An ordinary timeout: no crash left it open, so nothing is repeated."""
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    pane, audience = Pane(watch, power), Audience(watch)
    _restart(watch, down=10, times=2)
    _advance(watch, 24)
    assert audience.heard() == ([], [])
    _advance(watch, 1)
    _reported(audience, self_target, "compaction not confirmed", "timed out")
    assert len(_said(watch)) == 1 and pane.pasted == []
    _settled(watch, pane)


@both_roles
def test_compaction_that_ended_while_the_broker_was_down_is_continued(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    _restart(watch)
    _advance(watch)
    assert pane.continuations == 1 and len(pane.pasted) == 1
    assert audience.heard() == ([], [])
    _settled(watch, pane)


@pytest.mark.parametrize("how", ["stopped", "adopted", "grant"])
@pytest.mark.parametrize("submitted", [False, True])
def test_begun_compact_of_a_lost_child_is_reported_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, how: str, submitted: bool
) -> None:
    if submitted:
        watch = _submitted(rig, monkeypatch, self_target=False)
        pane, audience = Pane(watch, power), Audience(watch)
    else:
        watch, pane, audience = _accepted(rig, monkeypatch, power, False)
        pane.crash_at("entered")
    typed = list(pane.pasted)
    if how == "stopped":
        watch.child["status"] = "Stopped"
    elif how == "adopted":
        watch.child["config"][labels.SPAWNED_BY] = "proj-other"
    else:
        del watch.orch["config"][labels.GRANT]
    _restart(watch, times=2)
    if how == "grant":  # Nobody follows any more: the user hears of it.
        assert len(audience.notices()) == 1
        (note,) = _said(watch)
        assert f"«{NOTE}»" in note
    else:
        (line,) = audience.lines()
        assert ("compaction not confirmed" if submitted else "start uncertain") in line
        assert len(audience.notices()) == (how == "adopted") and _said(watch) == []
    assert pane.pasted == typed


# -- the continuation ---------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("point", UNTYPED)
def test_continuation_without_a_trace_is_typed_once_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    _restart(watch)
    _advance(watch, 4)
    assert pane.continuations == 0
    _advance(watch, 1)
    assert pane.continuations == 1 and pane.commands == 0
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("point", TYPED)
@pytest.mark.parametrize("high", [False, True])
def test_continuation_known_to_be_submitted_is_finished_at_once(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    point: str,
    high: bool,
) -> None:
    """Not even a trace of it is needed; the result of the compaction still counts."""
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    monkeypatch.setattr(checkpoint_compact, "context_level", lambda *args: "high" if high else "ok")
    pane.crash_at(point)
    _restart(watch)
    assert "compact: done" in audience.history()[-1]
    assert audience.heard() == ([], []) and _said(watch) == []
    kinds = [event["kind"] for event in audience.raw]
    assert "checkpoint-applied" in kinds and ("checkpoint-ineffective" in kinds) == high
    _settled(watch, pane)
    assert pane.continuations == 1


@pytest.mark.parametrize("how", ["stopped", "adopted", "grant"])
def test_lost_child_with_a_delivered_continuation_is_not_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, how: str
) -> None:
    """The recovery stored the proof and crashed again, before it could finish."""
    watch, pane, audience = _compacted(rig, monkeypatch, power, False)
    pane.crash_at("entered")
    pane.crash = POINTS["cleaned up"]
    with pytest.raises(Crash):
        _restart(watch)
    pane.dead = False
    power.on()
    if how == "stopped":
        watch.child["status"] = "Stopped"
    elif how == "adopted":
        watch.child["config"][labels.SPAWNED_BY] = "proj-other"
    else:
        del watch.orch["config"][labels.GRANT]
    _restart(watch, times=2)
    assert audience.heard() == ([], []) and _said(watch) == []
    assert pane.continuations == 1


def _wrapped(text: str) -> str:
    """How Claude Code records a paste of several lines."""
    return f'\n\n<pasted_content id="a1f3">\n{text}\n</pasted_content id="a1f3">'


@both_roles
@pytest.mark.parametrize("wrapped", [False, True])
def test_recorded_continuation_is_finished_without_its_mark(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, wrapped: bool
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _tmux_is_mute(monkeypatch)
    text = _wrapped(pane.pasted[0]) if wrapped else pane.pasted[0]
    append(watch.transcript, [watch.turn.user(watch.now, text)])
    _restart(watch)
    _go_on(watch, 4)
    assert pane.continuations == 1
    assert audience.heard() == ([], []) and _said(watch) == []
    assert "compact: done" in audience.history()[-1]


@both_roles
@pytest.mark.parametrize("point", UNTYPED)
def test_continuation_is_repeated_only_once_across_all_restarts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)
    watch.mono += 4
    pane.crash_at(point)
    _restart(watch)
    _go_on(watch)
    _reported(audience, self_target, "the continuation is uncertain", "the broker restarted while")
    # It may have arrived: it is not sent by another way either.
    assert _said(watch) == [] and pane.pasted == []
    _settled(watch, pane)
    assert audience.lines() == [] and len(audience.notices()) == 1


@both_roles
def test_command_and_continuation_have_one_repetition_each(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    _restart(watch)
    _advance(watch, 5)
    watch.compact()
    pane.crash_at("before the paste")
    _restart(watch)
    _advance(watch, 5)
    assert (pane.commands, pane.continuations) == (1, 1)
    assert audience.heard() == ([], [])
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("change", ["process", "deadline", "dialog", "grant"])
def test_continuation_is_not_repeated_if_a_guard_objects(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, change: str
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    if change == "process":
        watch.state("shell", start=456)
    elif change == "dialog":
        watch.state("waiting")
    elif change == "grant":
        _limit_grant(rig)
    _restart(watch, down=60 if change == "deadline" else 0)
    _go_on(watch, 5, 12)
    assert pane.continuations == 0 and _said(watch) == []
    reason = {
        "process": "agent session changed",
        "deadline": "timed out before",
        "dialog": "timed out before",
        "grant": "restart is not in the current grant",
    }[change]
    _reported(audience, self_target, "the continuation is uncertain", reason)
    _settled(watch, pane)


@pytest.mark.parametrize("change", ["done", "adopted"])
@pytest.mark.parametrize("compacted", [False, True])
def test_repetition_is_not_typed_into_a_child_that_is_nobodys_business_any_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, change: str, compacted: bool
) -> None:
    """It changes at the last moment, before the checks with the pane locked."""
    start = _compacted if compacted else _accepted
    watch, pane, _ = start(rig, monkeypatch, power, False)
    pane.crash_at("before the paste")
    _restart(watch)
    config = watch.child["config"]
    key, value = (
        (labels.STATE, labels.STATE_DONE) if change == "done" else (labels.SPAWNED_BY, "proj-other")
    )
    _before_typing(monkeypatch, lambda: config.__setitem__(key, value))
    _advance(watch, 5)
    assert config[key] == value and pane.pasted == [] and _said(watch) == []


def test_child_stopped_after_a_crash_at_the_continuation_may_have_received_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, False)
    pane.crash_at("before the paste")
    _restart(watch)
    watch.child["status"] = "Stopped"
    rig.tick(now=watch.now)
    lines, _ = audience.heard()
    assert len(lines) == 1 and "the continuation is uncertain" in lines[0]


@both_roles
@pytest.mark.parametrize("late", [False, True])
def test_continuation_is_not_repeated_after_its_original_limit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, late: bool
) -> None:
    """`late`: the limit passes during the last checks."""
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("before the paste")
    document: Any = rig.store.kv_get(_documents(rig)[0])
    left = document["cycle"]["pending"]["deadline"] - watch.mono
    _restart(watch, down=left - 6)
    if late:
        _before_typing(monkeypatch, lambda: setattr(watch, "mono", watch.mono + 1))
        _advance(watch, 5)
    else:
        _advance(watch, 7)
    assert pane.pasted == []
    _go_on(watch)
    assert pane.pasted == []
    _reported(audience, self_target, "the continuation is uncertain")


# -- a restart ------------------------------------------------------------------------------


class Agents:
    """The agent of a `fresh`: what was closed and started, and who runs now."""

    def __init__(
        self, rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
    ) -> None:
        self.monkeypatch, self.power, self.self_target = monkeypatch, power, self_target
        self.done: list[str]
        if self_target:
            self.watch = CompactWatch(rig, monkeypatch, self_target=True)
            _checkpoint_policy(rig, action="off", self_action="fresh", timeout="45s")
            self.done = []
            monkeypatch.setattr(agent_input, "restart_session", self.restart)
            self.watch.checkpoint("Resume the tests.")
            self.watch.state("idle")
        else:
            self.watch, self.done, _ = _fresh_child(rig, monkeypatch)
        self.gone = False
        rig.incus.exec.side_effect = self.execute
        self.audience = Audience(self.watch)

    def restart(
        self, *args: object, before_restart: Callable[[], Any], new_session: str, **kwargs: object
    ) -> object:
        if (refusal := before_restart()) is not None:
            return agent_input.RestartOutcome(refusal.code, refusal.message)
        self.respawn(new_session)
        return agent_input.RestartOutcome("restarted", "restarted", new_session)

    def respawn(self, new_session: str) -> None:
        self.done.append("restart")
        self.new_session = new_session

    def execute(self, container: str, cmd: list[str], **kwargs: object) -> str:
        if self.gone:
            if cmd[-1].startswith("import os"):
                return ""
            if cmd[0] == "python3":
                # Its wrapper left the exit status of the hangup.
                return json.dumps({"alive": False, "agent": "claude", "rc": 129})
        elif cmd[0] == "python3" and cmd[-1] == agent_watch.AGENT_EXIT_PATH:
            cmd = [*cmd, "--background"]  # The same probe, with less detail.
        return self.watch.execute(container, cmd, **kwargs)

    def crash(self, when: str) -> None:
        """Before the old agent is closed, between that and the start, or after the start."""
        if self.self_target:
            self.power.crash_at(self, "respawn", after=when == "started")
        elif when == "before":
            self.power.crash_at(tmux, "kill_window")
        elif when == "closed":
            self.power.crash_at(tmux, "ensure_session")
        else:
            self.power.crash_at(tmux, "launch_step", after=True)
        with pytest.raises(Crash):
            _advance(self.watch)
        self.power.on()
        if when == "closed":
            self.gone = True
        elif when == "started":
            self.replace(self.new_session if self.self_target else OTHER_SESSION)

    def replace(self, session_id: str) -> None:
        self.watch.session_id = session_id
        self.watch.state("busy", start=456)

    @property
    def closed(self) -> int:
        return self.done.count("restart" if self.self_target else "kill")

    @property
    def started(self) -> int:
        return self.done.count("restart" if self.self_target else "launch")

    def settle(self) -> None:
        """Two more restarts change nothing."""
        before = (list(self.done), len(self.watch.alerts()))
        for _ in range(2):
            _restart(self.watch)
            _go_on(self.watch, 3, 60, tokens=10_000)
        assert (self.done, len(self.watch.alerts())) == before
        assert self.audience.lines() == []


@pytest.fixture
def agents(rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power) -> Callable[[bool], Agents]:
    return lambda self_target: Agents(rig, monkeypatch, power, self_target)


@both_roles
def test_agent_that_was_not_closed_is_restarted_once_more(
    agents: Callable[[bool], Agents], self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("before")
    assert fresh.done == []
    _restart(fresh.watch)
    _advance(fresh.watch, 4)
    assert fresh.done == []
    _advance(fresh.watch, 1)
    assert (fresh.closed, fresh.started) == (1, 1)
    assert fresh.audience.heard() == ([], []) and len(fresh.watch.alerts()) == 1
    fresh.replace(fresh.new_session if self_target else OTHER_SESSION)
    fresh.settle()


@both_roles
def test_replacement_is_never_restarted(
    agents: Callable[[bool], Agents], self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("started")
    fresh.watch.state("idle", start=456)  # Even if it would pass every idle check.
    _restart(fresh.watch, times=2)
    _go_on(fresh.watch, 4, tokens=10_000)
    assert (fresh.closed, fresh.started) == (1, 1)
    assert fresh.audience.heard() == ([], []) and len(fresh.watch.alerts()) == 1
    assert "fresh: done" in fresh.audience.history()[-1]
    fresh.settle()


@both_roles
def test_restart_is_repeated_only_once_across_all_restarts(
    agents: Callable[[bool], Agents], self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("before")
    _restart(fresh.watch)
    fresh.watch.mono += 4
    fresh.crash("before")
    _restart(fresh.watch)
    _go_on(fresh.watch, 4)
    # The old agent runs and was never closed: its permission is void, nothing is uncertain.
    assert fresh.done == [] and fresh.audience.heard() == ([], [])
    (told,) = [str(a["body"]) for a in fresh.watch.alerts() if "not applied" in str(a["body"])]
    assert "the broker restarted before the action began" in told


@both_roles
@pytest.mark.parametrize("change", ["work", "busy", "deadline", "inbox"])
def test_restart_is_not_repeated_if_a_guard_objects(
    agents: Callable[[bool], Agents], self_target: bool, change: str
) -> None:
    fresh = agents(self_target)
    fresh.crash("before")
    if change == "busy":
        fresh.watch.state("busy")
    elif change == "inbox":
        _message(fresh.watch)
    elif change == "work":
        _new_work(fresh.watch, "message")
    _restart(fresh.watch, down=60 if change == "deadline" else 0)
    _go_on(fresh.watch, 4)
    assert fresh.done == [] and _silent(fresh.audience)
    assert sum("not applied" in str(a["body"]) for a in fresh.watch.alerts()) == 1


@both_roles
def test_restart_of_a_compacted_session_is_dropped_silently(
    agents: Callable[[bool], Agents], self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("before")
    fresh.watch.mono += 1
    _boundary(fresh.watch)
    _restart(fresh.watch)
    _advance(fresh.watch, 5)
    _advance(fresh.watch, 5)
    assert fresh.done == [] and fresh.audience.heard() == ([], [])
    assert len(fresh.watch.alerts()) == 1


def test_child_without_any_agent_is_reported_with_its_note_and_not_started(
    agents: Callable[[bool], Agents], rig: Rig
) -> None:
    fresh = agents(False)
    fresh.crash("closed")
    assert (fresh.closed, fresh.started) == (1, 0)
    _restart(fresh.watch)
    assert fresh.audience.heard() == ([], [])
    _advance(fresh.watch, 5)
    (line,), ((_, notice),) = fresh.audience.heard()
    assert "no new one runs" in line and "«Resume the tests.»" in line
    assert "Resume the tests." not in notice
    # In the inbox for whichever agent comes next.
    (note,) = [str(a["body"]) for a in fresh.watch.alerts() if "not known whether" in str(a)]
    assert "«Resume the tests.»" in note
    # Like a failed restart: the report is the one message about it.
    assert not any(load_watch(rig.root).values())
    fresh.settle()
    assert fresh.started == 0


@both_roles
def test_unknown_agent_is_waited_for_and_then_reported(
    agents: Callable[[bool], Agents], monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("started")

    def fail(*args: object, **kwargs: object) -> Any:
        raise IncusError("not now")

    monkeypatch.setattr(agent_input, "live_sessions", fail)
    _restart(fresh.watch)
    for _ in range(11):
        _advance(fresh.watch, 10)
    assert fresh.audience.heard() == ([], [])
    _advance(fresh.watch, 10)
    lines, notices = fresh.audience.heard()
    assert (len(lines), len(notices)) == (0 if self_target else 1, 1)
    assert "start uncertain" in str(lines or notices) and fresh.started == 1


@pytest.fixture
def replies(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[Any]]:
    """What the supervision of started agents tells the orchestrator."""
    monkeypatch.setattr("jailbee.orchestration.watch.read_jobs", lambda: {})
    return lambda: [call.args[3] for call in rig.deliver.call_args_list]


def test_dead_child_is_reported_by_its_recovery_alone(
    agents: Callable[[bool], Agents], replies: Callable[[], list[Any]]
) -> None:
    """The new watch, registered before the crash, would find it dead as well."""
    fresh = agents(False)
    fresh.crash("closed")
    _restart(fresh.watch)
    _go_on(fresh.watch, 6)
    assert len(fresh.audience.lines()) == 1 and replies() == []


def test_replacement_is_supervised_after_its_recovery(
    agents: Callable[[bool], Agents], replies: Callable[[], list[Any]]
) -> None:
    fresh = agents(False)
    fresh.crash("started")
    _restart(fresh.watch)
    _go_on(fresh.watch, 4, tokens=10_000)
    assert ["agent is alive" in item.detail for item in replies()] == [True]


def test_agent_that_was_never_closed_is_not_reported_as_restarted(
    agents: Callable[[bool], Agents], rig: Rig, replies: Callable[[], list[Any]]
) -> None:
    fresh = agents(False)
    fresh.crash("before")
    fresh.watch.state("busy")
    _restart(fresh.watch)
    _go_on(fresh.watch, 6)
    assert fresh.done == [] and replies() == []
    ((entry,),) = load_watch(rig.root).values()
    assert entry.confirmed and entry.child_full == "proj-kid"  # Still supervised.


@both_roles
def test_refused_repetition_of_a_restart_costs_one_attempt(
    agents: Callable[[bool], Agents], rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    fresh = agents(self_target)
    fresh.crash("before")
    limits = {"timeout": "45s", "max_attempts": 1}
    policy = {"action": "off", "self_action": "fresh"} if self_target else {"action": "fresh"}
    _checkpoint_policy(rig, **policy, **limits)
    _restart(fresh.watch)
    name = "apply_fresh_self" if self_target else "apply_fresh"
    refused = FreshResult("fresh", "refused", "not this time")
    monkeypatch.setattr(checkpoint_advance, name, lambda *a, **k: refused)
    _advance(fresh.watch, 5)
    fresh.watch.sample()
    lines, notices = fresh.audience.heard()
    heard = [*lines, *(text for _, text in notices)]
    assert fresh.done == [] and len(heard) == 1
    assert "no action after 1 attempt: (1) not this time" in heard[0]
    assert "not applied (not this time)" in str(fresh.watch.alerts()[-1]["body"])


def test_adopted_child_gets_no_note_of_its_former_orchestrator(
    agents: Callable[[bool], Agents],
) -> None:
    fresh = agents(False)
    fresh.crash("closed")
    _restart(fresh.watch)
    fresh.watch.child["config"][labels.SPAWNED_BY] = "proj-other"
    _advance(fresh.watch, 5)
    assert not any("not known whether" in str(a["body"]) for a in fresh.watch.alerts())


@both_roles
def test_restart_refused_after_its_intent_was_stored_has_not_begun(
    agents: Callable[[bool], Agents], monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """New work arrives while the intent is written: nothing was closed, nothing is uncertain."""
    from jailbee.orchestration.checkpoint_store import Ledger

    fresh = agents(self_target)
    intend = Ledger.intend

    def interrupted(ledger: Ledger) -> None:
        intend(ledger)
        monkeypatch.setattr(Ledger, "intend", intend)
        _message(fresh.watch)

    monkeypatch.setattr(Ledger, "intend", interrupted)
    _advance(fresh.watch)
    assert Ledger.intend is intend
    checkpoints = fresh.watch.rig.memory.checkpoints
    owners = checkpoints._self if self_target else checkpoints._owners
    (cycle,) = owners["orch-uuid"].cycles.values()
    assert cycle.pending is None or not cycle.pending.underway()
    for _ in range(3):
        _advance(fresh.watch, 5)
    assert fresh.done == []
    said = [str(alert["body"]) for alert in fresh.watch.alerts()]
    assert any("not applied" in body for body in said)
    assert not any("not known whether" in body for body in said) and _silent(fresh.audience)


@both_roles
def test_waiting_restart_does_not_write_at_every_look(
    agents: Callable[[bool], Agents], monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    from jailbee.orchestration.checkpoint_store import Ledger

    fresh = agents(self_target)
    if not self_target:
        fresh.watch.state("busy")
    else:
        waiting = agent_input.RestartOutcome("pane_busy", "Another turn is being submitted")
        monkeypatch.setattr(agent_input, "restart_session", lambda *a, **k: waiting)
    _advance(fresh.watch)
    writes: list[object] = []
    written = Ledger.written
    monkeypatch.setattr(Ledger, "written", lambda *a: writes.append(a[1]) or written(*a))
    for _ in range(5):
        _advance(fresh.watch)
    assert fresh.done == [] and writes == []


OLD, NEW = (42, 123), (42, 456)
ALIVE, DEAD = True, False


@pytest.mark.parametrize(
    ("self_target", "sessions", "wrapper", "window", "found"),
    [
        (False, {OLD: "old"}, (ALIVE, OLD), True, "old"),
        (False, {OLD: "old"}, None, True, "old"),
        (False, {}, (ALIVE, OLD), True, "old"),  # Its record can be unreadable for a moment.
        (False, {NEW: "any"}, (ALIVE, NEW), True, "replaced"),
        (False, {}, (ALIVE, NEW), True, "replaced"),
        (False, {}, (DEAD, None), False, "none"),
        (False, {}, (DEAD, None), True, "unknown"),  # It may be starting.
        (False, {NEW: "any"}, (DEAD, None), False, "unknown"),  # Started by hand.
        (False, {}, None, False, "unknown"),
        (True, {OLD: "old"}, None, True, "old"),
        (True, {NEW: "planned"}, None, True, "replaced"),
        (True, {NEW: "any"}, None, True, "unknown"),
        (True, {NEW: "any", (7, 8): "planned"}, None, True, "replaced"),
        (True, {}, None, False, "unknown"),
        (True, None, None, False, "unknown"),
    ],
)
def test_which_agent_runs_after_an_interrupted_restart(
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    sessions: dict[tuple[int, int], str] | None,
    wrapper: tuple[bool, tuple[int, int] | None] | None,
    window: bool,
    found: str,
) -> None:
    def live(*args: object) -> list[Any]:
        if sessions is None:
            raise IncusError("no answer")
        return [
            SimpleNamespace(pid=pid, proc_start=start, session_id=name)
            for (pid, start), name in sessions.items()
        ]

    def probe(*args: object, **kwargs: object) -> object:
        if wrapper is None:
            return None
        alive, process = wrapper
        pid, start = process or (None, None)
        return agent_watch.AgentStatus(alive, "claude", pid=pid, proc_start=start)

    monkeypatch.setattr(agent_input, "live_sessions", live)
    monkeypatch.setattr(agent_watch, "probe", probe)
    monkeypatch.setattr(tmux, "has_window", lambda *a: window)
    node = SimpleNamespace(full="proj-kid", config={labels.RUNNER: "claude"})
    party: Any = SimpleNamespace(ctx=MagicMock(), node=node, self_target=self_target)
    pending: Any = SimpleNamespace(intent=SimpleNamespace(process=OLD), replacement="planned")
    assert agent_now(party, pending) == found


def test_window_without_a_known_agent_is_not_no_agent(
    agents: Callable[[bool], Agents], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new agent may be starting: only a person may start another one."""
    fresh = agents(False)
    fresh.crash("closed")
    monkeypatch.setattr(tmux, "has_window", lambda *a: True)
    _restart(fresh.watch)
    _go_on(fresh.watch, 4)
    assert fresh.audience.heard() == ([], [])
    fresh.gone = False
    fresh.replace(OTHER_SESSION)
    _go_on(fresh.watch, 1)
    assert fresh.audience.heard() == ([], []) and fresh.started == 0


def test_nothing_is_kept_of_a_finished_recovery(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power
) -> None:
    watch, pane, _ = _accepted(rig, monkeypatch, power, False)
    pane.crash_at("before the paste")
    (key,) = _documents(rig)
    stored = str(rig.store.kv_get(key))
    assert NOTE in stored and next(iter(pane.buffers)) in stored
    _restart(watch)
    _advance(watch, 5)
    watch.compact()
    _advance(watch)
    (key,) = _documents(rig)
    assert NOTE not in str(rig.store.kv_get(key))
