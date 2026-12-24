"""Stored checkpoint state that cannot be read costs one negotiation, not the broker."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from jailbee import agent_input
from jailbee.orchestration import (
    broker,
    broker_state,
    checkpoint_recovery,
    checkpoint_store,
)
from tests.test_orchestration_broker import Rig, _sigterm
from tests.test_orchestration_checkpoint_attempts import Series
from tests.test_orchestration_checkpoint_restart import (
    Crash,
    Power,
    _advance,
    _bodies,
    _documents,
    _restart,
    both_roles,
    power,
    rig,
)
from tests.test_orchestration_checkpoint_routing import Audience
from tests.test_orchestration_socket_send import _checkpoint_policy

__all__ = ["power", "rig"]

type Damage = Callable[[dict[str, Any]], object]


def _damage(rig: Rig, change: Damage) -> str:
    (key,) = [key for key in _documents(rig) if key != checkpoint_store.OUTGOING]
    document: Any = rig.store.kv_get(key)
    change(document)
    rig.store.kv_put(key, document)
    return key


def _cycle(**fields: object) -> Damage:
    return lambda document: document["cycle"].update(fields)


def _pending(**fields: object) -> Damage:
    return lambda document: document["cycle"]["pending"].update(fields)


SHAPES: dict[str, Damage] = {
    "retired is null": _cycle(retired=None),
    "retired is a list": _cycle(retired=[]),
    "aliases are no names": _cycle(aliases=[1]),
    "request": _cycle(request=5),
    "deadline": _cycle(deadline="soon"),
    "deadline is no number": _cycle(deadline=float("nan")),
    "deadline is missing": lambda document: document["cycle"].pop("deadline"),
    "tokens": _cycle(tokens="x"),
    "waiting": _cycle(waiting="for you"),
    "rearm_after": _cycle(rearm_after=None),
    "armed": _cycle(armed="no"),
    "failures": _cycle(failures="ab"),
    "cycle": lambda document: document.update(cycle="swordfish"),
    "run is a list": lambda document: document.update(run=[["swordfish"], None, None]),
    "run is short": lambda document: document.update(run=["kid-uuid"]),
    "owner": lambda document: document.update(owner=None),
    "own": lambda document: document.update(own="no"),
    "clock": lambda document: document.update(clock="swordfish"),
}


@both_roles
@pytest.mark.parametrize("shape", SHAPES)
def test_document_of_an_unexpected_shape_costs_only_its_own_negotiation(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    shape: str,
    self_target: bool,
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer("decline")
    (key,) = _documents(rig)
    healthy: Any = copy.deepcopy(rig.store.kv_get(key))
    healthy["run"][0] = "other-uuid"
    _damage(rig, SHAPES[shape])
    rig.store.kv_put("checkpoint:healthy", healthy)
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    cache = rig.memory.checkpoints._self if self_target else rig.memory.checkpoints._owners
    assert [run[0] for owner in cache.values() for run in owner.cycles] == ["other-uuid"]
    assert f"unreadable checkpoint negotiation: {key}" in caplog.text
    assert "swordfish" not in caplog.text and "Traceback" not in caplog.text
    # The decline is lost, so the agent is asked as if for the first time.
    series.round(1)
    assert series.counts == (2, 2, 0)
    series.answer("decline")
    _restart(series.watch)
    series.round(1)
    assert series.counts == (2, 2, 0)


def _restored(rig: Rig) -> bool:
    try:
        return checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    except RecursionError:
        return False


@both_roles
@pytest.mark.parametrize("damage", ["value", "deep", "blob", "key", "outgoing"])
def test_row_that_cannot_be_decoded_costs_only_its_own_negotiation(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    self_target: bool,
    damage: str,
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.answer("decline")
    (key,) = _documents(rig)
    healthy: Any = copy.deepcopy(rig.store.kv_get(key))
    healthy["run"][0] = "other-uuid"
    rig.store.kv_put("checkpoint:healthy", healthy)
    bad = b'{"swordfish": "\xff"}'
    with rig.store.transaction() as con:
        if damage == "key":
            con.execute("DELETE FROM state WHERE key=?", (key,))
            row = (b"checkpoint:\xff", b"{}")
            con.execute("INSERT INTO state VALUES (CAST(? AS TEXT), CAST(? AS TEXT))", row)
        elif damage == "outgoing":
            row = (checkpoint_store.OUTGOING, bad)
            con.execute("INSERT INTO state VALUES (?, CAST(? AS TEXT))", row)
        else:
            value = b"[" * 200_000 if damage == "deep" else bad
            kind = "BLOB" if damage == "blob" else "TEXT"
            con.execute(f"UPDATE state SET value=CAST(? AS {kind}) WHERE key=?", (value, key))
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    assert _restored(rig)
    kept = [found for found, _ in rig.store.kv_raw("checkpoint:") if b"other-uuid" in found]
    assert len(kept) == 1
    assert "unreadable checkpoint negotiation" in caplog.text
    assert "swordfish" not in caplog.text and "Traceback" not in caplog.text
    series.round(1)  # The negotiations are on again: only what could not be read is asked anew.
    asked = 1 if damage == "outgoing" else 2
    assert series.counts == (asked, asked, 0)


@pytest.mark.parametrize(
    "message",
    [
        "swordfish",
        {"uuid": "u", "full": "f", "id": "h-1", "item": "swordfish"},
        {"uuid": "", "full": "f", "id": "h-1", "item": {"id": "h-1", "body": "swordfish"}},
        {"uuid": "u", "full": "f", "id": "h-1", "item": {"type": "message", "body": "swordfish"}},
        {"uuid": "u", "full": "f", "id": 5, "title": "swordfish"},
        {"uuid": "u", "id": "h-1", "title": "swordfish"},
    ],
)
def test_unreadable_message_does_not_hold_up_the_others(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    power: Power,
    message: object,
) -> None:
    store = checkpoint_store
    power.crash_at(store, "hand_over")
    with pytest.raises(Crash):
        Series(rig, monkeypatch)
    power.on()
    document: Any = rig.store.kv_get(store.OUTGOING)
    document["messages"][0]["later"] = 1  # A field of a later version.
    document["messages"].insert(0, message)
    rig.store.kv_put(store.OUTGOING, document)
    rig.memory = broker_state.BrokerMemory(clock=rig.memory.clock, wall=rig.memory.wall)
    assert checkpoint_recovery.restore(rig.memory, rig.incus, rig.root)
    (stored,) = rig.store.history("kid-uuid")
    assert "Answer request" in str(stored.item["body"])
    assert "checkpoint message" in caplog.text and "swordfish" not in caplog.text
    assert store.OUTGOING not in _documents(rig)


def test_broker_starts_whatever_is_stored(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Also if something about a document fails that no check foresaw."""
    Series(rig, monkeypatch)
    monkeypatch.setattr(broker, "state_root", lambda: rig.root)
    monkeypatch.setattr(broker, "_stage_container_app", lambda memory: None)

    def fail(*args: object) -> None:
        raise RuntimeError("swordfish")

    def tick(*args: object, **kwargs: object) -> bool:
        _sigterm()
        return False

    monkeypatch.setattr(checkpoint_recovery, "take_over", fail)
    monkeypatch.setattr(broker, "tick", tick)
    monkeypatch.setattr("jailbee.orchestration.executor.serve_requests", lambda *a, **k: None)
    monkeypatch.setattr(broker, "_pause", lambda *a: None)
    assert broker.run_broker(rig.incus) == 0
    assert "unreadable checkpoint negotiation" in caplog.text and "swordfish" not in caplog.text
    assert _documents(rig) == []


# -- an agent that waits ---------------------------------------------------------------


UNUSED: dict[str, Damage] = {
    "another field": _cycle(retired=None),
    "the offer": _pending(offer="swordfish"),
    "the limit": _pending(deadline="soon"),
    "the clock": lambda document: document.pop("clock"),
}


@both_roles
@pytest.mark.parametrize("damage", UNUSED)
@pytest.mark.parametrize("held", [False, True])
def test_waiting_agent_is_released_although_its_document_is_damaged(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    self_target: bool,
    damage: str,
    held: bool,
) -> None:
    series = Series(rig, monkeypatch, self_target)
    series.watch.send_checkpoint("s", "swordfish")
    if held:
        _restart(series.watch)
        change = {
            "the offer": _cycle(held={"offer": "swordfish"}),
            "the limit": _cycle(held=5),
        }.get(damage, UNUSED[damage])
    else:
        change = UNUSED[damage]
    _damage(rig, change)
    _restart(series.watch)
    series.watch.state("idle")
    _advance(series.watch, 5)
    series.round(5)
    _advance(series.watch, 5)
    assert series.watch.turns == [] and "swordfish" not in caplog.text
    assert "unreadable checkpoint negotiation" in caplog.text
    released, asked = [body for body in _bodies(series) if "before the action began" in body]
    assert "continue working" in released and "Answer request" not in released
    assert f"Answer request {series.requests[-1]}" in asked


@both_roles
@pytest.mark.parametrize("action", ["compact", "fresh"])
@pytest.mark.parametrize("damage", ["intent", "begun", "offer", "note", "submitted"])
def test_agent_whose_action_may_have_begun_gets_a_note_that_fits_both_cases(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    power: Power,
    self_target: bool,
    action: str,
    damage: str,
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.watch.send_checkpoint("s", "swordfish")
    series.watch.state("idle")
    power.crash_at(agent_input, "_submit_at_once", after=True)
    with pytest.raises(Crash):
        _advance(series.watch)
    power.on()
    assert series.watch.turns == ["/compact"]

    def change(document: dict[str, Any]) -> None:
        if action == "fresh":
            key = "self_action" if self_target else "action"
            _checkpoint_policy(rig, **{"action": "off", key: "fresh"}, **series.policy)
            document["cycle"].update(action="fresh", configured="fresh")
        document["cycle"]["pending"][damage] = 5
        if damage == "submitted":
            document["cycle"]["pending"]["begun"] = False

    _damage(rig, change)
    _restart(series.watch, times=2)
    _advance(series.watch, 5)
    _advance(series.watch, 5)
    assert series.watch.turns == ["/compact"]
    said = [body for body in _bodies(series) if "It is not known whether" in body]
    assert len(said) == 1 and ("swordfish" in said[0]) is (damage != "note")
    lines, notices = audience.heard()
    assert len(notices) == 1 and len(lines) == (0 if self_target else 1)


def test_agent_of_an_unknown_session_is_not_spoken_to(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = Series(rig, monkeypatch)
    series.answer()
    _damage(rig, _cycle(session_id=None, retired=None))
    before = _bodies(series)
    _restart(series.watch)
    _advance(series.watch, 5)
    assert _bodies(series) == before and _documents(rig) == []
