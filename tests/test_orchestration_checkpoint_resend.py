"""A broker that crashes around an input or a restart of its own, and starts again.

Traces of the action decide. Only where a crash leaves none is it repeated, and once.
Counted at the pane: inputs, submissions, buffers left behind, and restarts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from jailbee import agent_input, tmux
from jailbee.incus import IncusError
from jailbee.orchestration import agent_watch, labels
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

LOAD, PASTE, ENTER, DELETE = "load-buffer", "paste-buffer", "send-keys", "delete-buffer"
POINTS = {
    "before anything": (LOAD, False),
    "loaded": (LOAD, True),
    "before the paste": (PASTE, False),
    "pasted": (PASTE, True),
    "before Enter": (ENTER, False),
    "entered": (ENTER, True),
    "before the clean-up": (DELETE, False),
    "cleaned up": (DELETE, True),
}


class Pane:
    """What reaches the terminal; the broker can crash before or after any tmux command."""

    def __init__(self, watch: CompactWatch, power: Power) -> None:
        self.watch, self.power = watch, power
        self.pasted: list[str] = []
        self.buffers: dict[str, str] = {}
        self.entered = 0
        self.crash: tuple[str, bool] | None = None
        self.dead = False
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
        mark = next((m for m in (LOAD, PASTE, ENTER, DELETE) if f"tmux {m}" in cmd[-1]), None)
        at, after = self.crash or (None, False)
        if mark is not None and mark == at and not after:
            self.die()
        reply = real(container, cmd, *a, **k)
        if mark in (PASTE, DELETE):
            name = cmd[-1].split(" -b ")[1].split()[0]
            if mark == PASTE:
                self.pasted.append(self.buffers[name])
            else:
                self.buffers.pop(name, None)
        self.entered += mark == ENTER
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
    before = (list(pane.pasted), pane.entered, len(watch.alerts()))
    for _ in range(2):
        _restart(watch)
        _go_on(watch, 4, 20)
    assert (pane.pasted, pane.entered, len(watch.alerts())) == before
    assert pane.buffers == {}


def _reported(audience: Audience, self_target: bool, *parts: str) -> None:
    """The user, and a child's orchestrator, hear of it once, without the note."""
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == (0 if self_target else 1, 1)
    for text in (*lines, notices[0][1]):
        assert all(part in text for part in parts) and NOTE not in text


# -- the command ----------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("point", POINTS)
def test_command_without_a_trace_is_typed_once_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    before = pane.commands
    _restart(watch)
    _advance(watch, 4)
    assert pane.commands == before  # Its traces may still arrive.
    _advance(watch, 1)
    assert pane.commands == before + 1
    _restart(watch)  # Now it is known to be submitted.
    watch.compact()
    _go_on(watch)
    assert (pane.commands, pane.continuations) == (before + 1, 1)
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
@pytest.mark.parametrize("point", POINTS)
def test_command_is_repeated_only_once_across_all_restarts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _restart(watch, down=5)
    watch.mono += 4
    pane.crash_at(point)
    typed = pane.commands
    assert typed == (1 if point in ("before anything", "loaded", "before the paste") else 2)
    _restart(watch)
    _go_on(watch)
    _reported(audience, self_target, "start uncertain", "the broker restarted while")
    (note,) = _said(watch)
    assert "It is not known whether" in note and f"«{NOTE}»" in note
    _settled(watch, pane)
    assert pane.commands == typed and pane.continuations == 0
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
def test_command_whose_trace_arrives_at_the_last_moment_is_not_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _accepted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _restart(watch)

    def fail() -> None:
        said = "Not enough messages to compact."
        records = watch.turn.local_command(watch.now, "/compact", said, refused=True)
        append(watch.transcript, records)

    _before_typing(monkeypatch, fail)
    _go_on(watch, 4)
    assert pane.commands == 1
    _reported(audience, self_target, "compaction failed", "Not enough messages")
    _settled(watch, pane)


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
@pytest.mark.parametrize("point", POINTS)
def test_continuation_without_a_trace_is_typed_once_more(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at(point)
    before = pane.continuations
    _restart(watch)
    _advance(watch, 4)
    assert pane.continuations == before
    _advance(watch, 1)
    assert pane.continuations == before + 1 and pane.commands == 0
    assert audience.heard() == ([], []) and _said(watch) == []
    _settled(watch, pane)


@both_roles
def test_continuation_that_arrived_is_finished(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    append(watch.transcript, [watch.turn.user(watch.now, pane.pasted[0])])
    watch.state("busy")
    _restart(watch)
    _go_on(watch, 4)
    assert pane.continuations == 1
    assert audience.heard() == ([], []) and _said(watch) == []
    assert "compact: done" in audience.history()[-1]
    _settled(watch, pane)


@both_roles
@pytest.mark.parametrize("point", POINTS)
def test_continuation_is_repeated_only_once_across_all_restarts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, power: Power, self_target: bool, point: str
) -> None:
    watch, pane, audience = _compacted(rig, monkeypatch, power, self_target)
    pane.crash_at("entered")
    _restart(watch)
    watch.mono += 4
    pane.crash_at(point)
    typed = pane.continuations
    _restart(watch)
    _go_on(watch)
    _reported(audience, self_target, "the continuation is uncertain", "the broker restarted while")
    # It may have arrived: it is not sent by another way either.
    assert _said(watch) == [] and pane.continuations == typed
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
    pane.crash_at("entered")
    if change == "process":
        watch.state("shell", start=456)
    elif change == "dialog":
        watch.state("waiting")
    elif change == "grant":
        _limit_grant(rig)
    _restart(watch, down=60 if change == "deadline" else 0)
    _go_on(watch, 5, 12)
    assert pane.continuations == 1 and _said(watch) == []
    _reported(audience, self_target, "the continuation is uncertain")
    _settled(watch, pane)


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
                return json.dumps({"alive": False, "agent": "claude"})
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
