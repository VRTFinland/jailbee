"""Retained state is shown as stale and never acted on, over the WebSocket seam."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.db import get_engine
from jailbee.state_service.client import AWAITING_STATE, DISCONNECTED
from jailbee.state_service.protocol import Snapshot
from jailbee.web.actions import BrowserActions
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.load_env import scaled
from tests.test_web_actions import receive, send
from tests.test_web_quick_actions import Card, browser, full
from tests.web_fakes import (
    START,
    FakeClock,
    FakeSnapshotSource,
    FakeSourceFactory,
    container,
    flat_items,
    repo_group,
    snapshot_of,
    wait_until,
)

SESSION = "aaaaaaaa-1111-4111-8111-111111111111"


def _come_back(source: FakeSnapshotSource) -> None:
    source.disconnect()
    source.reconnect()


def rows(*names: str, **fields: Any) -> Snapshot:
    names = names or ("alpha-one", "alpha-two")
    group = repo_group("alpha", *(container(name, **fields) for name in names))
    group.optional_mounts = group.web_mountable = ("docs",)
    return snapshot_of(group)


def page(card: Card, stale: bool, wanted: Callable[[dict[str, Any]], bool] | None = None) -> Any:
    """The next front page with this staleness, or a failure when none comes.

    A request that is always answered bounds each read: a page that is never
    pushed fails here instead of blocking the test.
    """
    deadline = time.monotonic() + scaled(5)
    while time.monotonic() < deadline:
        send(card.ws, "get_card_settings")
        while (message := card.ws.receive_json())["type"] != "card_settings":
            view = message.get("view")
            if message["type"] == "front_page" and view["stale"] is stale:
                if wanted is None or wanted(view):
                    return view
        time.sleep(0.01)
    pytest.fail(f"no front page with stale={stale}")


@pytest.mark.parametrize(
    ("lose", "reason"),
    [
        pytest.param(FakeSnapshotSource.disconnect, DISCONNECTED, id="disconnected"),
        pytest.param(_come_back, AWAITING_STATE, id="connected_but_old"),
        pytest.param(
            FakeSnapshotSource.fail_gather, "refresh failed: incus is down", id="gather_failed"
        ),
    ],
)
def test_the_page_says_that_its_state_is_retained_and_why(
    lose: Callable[[FakeSnapshotSource], None], reason: str
) -> None:
    with browser(rows(), full()) as card:
        fresh = page(card, stale=False)
        assert fresh["stale_reason"] is None
        lose(card.factory.only)
        view = page(card, True, lambda view: view["stale_reason"] == reason)
        assert [r["name"] for r in view["repos"][0]["containers"]] == ["alpha-one", "alpha-two"]


def _age(view: dict[str, Any]) -> float:
    age = view["repos"][0]["containers"][0]["card"]["sessions"][0]["state_age_seconds"]
    return float(age)


def test_only_a_new_snapshot_makes_the_page_current_not_the_connection_or_advancing_ages() -> None:
    agent = (
        AgentSummary("claude", "busy", START, None, 1, sessions=(SessionMark("busy", START),)),
    )
    clock, factory = FakeClock(), FakeSourceFactory(initial=rows(agent_status=agent))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        clock=clock,
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=full(),
        front_page_refresh_seconds=0.02,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        card = Card(ws, factory, deps, client)
        page(card, stale=False)
        _come_back(factory.only)
        page(card, stale=True)
        for minutes in (1, 2):
            clock.advance(timedelta(minutes=1))
            view = page(card, True, lambda view, age=minutes * 60: _age(view) == age)  # type: ignore[misc]  # binds the loop value
            assert datetime.fromisoformat(view["gathered_at"]) == START
        # A visit makes the service send the old snapshot again, in a new order.
        factory.only.visit("alpha", "alpha-two")
        page(card, True, lambda view: bool(view["recent_containers"]))
        factory.push(rows("alpha-one"))
        view = page(card, stale=False)
        assert [r["name"] for r in view["repos"][0]["containers"]] == ["alpha-one"]


def _restart(card: Card) -> dict[str, Any]:
    items = flat_items(card.menus()["containers"]["alpha-one"])
    return next(item for item in items if item["label"] == "Restart")


def _menu_item(card: Card) -> dict[str, Any]:
    return {"type": "run_menu_item", "item_id": _restart(card)["id"]}


def _quick(card: Card) -> dict[str, Any]:
    return {"type": "run_menu_item", "item_id": card.actions()["net-loose-15m"]["id"]}


def _view(card: Card, view: str) -> dict[str, Any]:
    send(card.ws, "get_action_view", request_id="view", view=view, name="alpha-one")
    reply = receive(card.ws, "action_view")
    assert reply["error"] is None
    return dict(reply)


def _mount(card: Card) -> dict[str, Any]:
    card.factory.only.view_rows["mounts"] = [
        {"kind": "docs", "description": "Documents", "path": "~/docs"}
    ]
    row = _view(card, "mounts")["rows"][0]
    return {"type": "run_menu_item", "item_id": row["mount"]["id"]}


def _egress(card: Card) -> dict[str, Any]:
    return {"type": "run_menu_item", "item_id": _view(card, "egress")["add"]["id"]}


def _session(kind: str) -> Callable[[Card], dict[str, Any]]:
    fields = {"container": "alpha-one", "session_id": SESSION}
    if kind == "open_agent_session":
        fields["agent"] = "claude"
    return lambda _: {"type": kind, **fields}


ACTIONS: dict[str, Callable[[Card], dict[str, Any]]] = {
    "menu": _menu_item,
    "quick": _quick,
    "mounts": _mount,
    "egress": _egress,
    "bulk": lambda _: {"type": "run_bulk_action", "targets": ["alpha-one"], "verb": "stop"},
    "merge": lambda _: {
        "type": "run_merge",
        "sources": ["alpha-one"],
        "targets": ["alpha-two"],
    },
    "open": _session("open_agent_session"),
    "close": _session("close_agent_session"),
    "restart": _session("restart_agent_session"),
}


@pytest.mark.parametrize("name", ACTIONS)
def test_an_action_chosen_before_the_loss_is_refused_until_new_state_and_never_replayed(
    name: str,
) -> None:
    policy = full(network=True, mounts=True)
    with browser(rows(), policy) as card:
        page(card, stale=False)
        message = ACTIONS[name](card)
        source = card.factory.only
        _come_back(source)
        view = page(card, stale=True)
        assert view["stale_reason"]

        def ask(request: str) -> None:
            fields = {key: value for key, value in message.items() if key != "type"}
            send(card.ws, message["type"], request_id=request, **fields)

        ask("while-stale")
        refused = receive(card.ws, ("action_started", "action_rejected"))
        assert (refused["type"], refused["request_id"]) == ("action_rejected", "while-stale")
        assert AWAITING_STATE in refused["reason"]
        assert source.runs == source.batches == []

        card.push(replace(rows(), seq=2))
        page(card, stale=False)
        assert source.runs == []
        # The same choice works again: staleness was the only objection.
        ask("current")
        wait_until(lambda: len(source.runs) == 1)


@pytest.mark.parametrize("name", ["bulk", "merge", "open", "close", "restart", "orchestration"])
def test_without_any_state_the_refusal_says_so_instead_of_blaming_the_target(name: str) -> None:
    edit = {"type": "edit_orchestration", "name": "alpha-one", "edit": {"kind": "revoke"}}
    message = edit if name == "orchestration" else ACTIONS[name](None)  # type: ignore[arg-type]  # reads no card
    with browser(None, full()) as card:  # type: ignore[arg-type]  # the service has sent nothing yet
        fields = {key: value for key, value in message.items() if key != "type"}
        send(card.ws, message["type"], request_id="early", **fields)
        assert AWAITING_STATE in receive(card.ws, "action_rejected")["reason"]


@pytest.mark.parametrize("key", ["net-loose-15m", "restart"])
def test_a_choice_the_retained_state_rules_out_is_refused_for_its_age_not_its_target(
    key: str,
) -> None:
    """The container may run again by now: only current state can say that it does not."""
    with browser(rows(), full(network=True)) as card:
        choice = _restart(card) if key == "restart" else card.actions()[key]
        card.push(replace(rows(state="Stopped"), seq=2))
        page(card, False, lambda view: view["repos"][0]["containers"][0]["state"] == "Stopped")
        _come_back(card.factory.only)
        assert AWAITING_STATE in card.run(choice)["reason"]


def test_an_item_the_menus_no_longer_know_is_refused_for_the_states_age_while_it_is_old() -> None:
    with browser(rows(), full()) as card:
        assert card.run({"id": "dropped"})["reason"] == "Unknown or stale menu item"
        _come_back(card.factory.only)
        assert AWAITING_STATE in card.run({"id": "dropped"})["reason"]


def test_state_lost_after_an_action_was_resolved_still_refuses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = BrowserActions.start_command

    def lose_first(actions: BrowserActions, *args: Any, **kw: Any) -> Any:
        _come_back(actions.ctx.hub.source)  # type: ignore[arg-type]  # the fake source
        return start(actions, *args, **kw)

    monkeypatch.setattr(BrowserActions, "start_command", lose_first)
    with browser(rows(), full(network=True)) as card:
        assert AWAITING_STATE in card.run(card.actions()["net-loose-15m"])["reason"]
        assert card.commands == []


def test_permission_lost_during_the_outage_refuses_the_old_choice() -> None:
    with browser(rows(), full(network=True)) as card:
        old = card.actions()["net-loose-15m"]
        _come_back(card.factory.only)
        card.push(replace(rows(), seq=2))
        page(card, stale=False)
        card.deps.action_policy.network = False
        refused = card.run(old)
        assert refused["type"] == "action_rejected"
        assert "last known state" not in refused["reason"]
        assert card.commands == []


def test_a_container_that_left_during_the_outage_refuses_the_old_choice() -> None:
    with browser(rows(), full(network=True)) as card:
        old = card.actions("alpha-two")["net-loose-15m"]
        _come_back(card.factory.only)
        card.push(replace(rows("alpha-one"), seq=2))
        page(card, stale=False)
        assert card.run(old)["type"] == "action_rejected"
        assert card.commands == []


def test_the_stale_page_still_hides_an_excluded_repository() -> None:
    snap = snapshot_of(
        repo_group("alpha", container("alpha-one")),
        repo_group("secret", container("secret-one", "secret")),
    )
    with browser(snap, full(), excluded=("secret",)) as card:
        card.factory.only.disconnect()
        assert "secret" not in json.dumps(page(card, stale=True))


def test_a_new_container_is_not_created_from_retained_state() -> None:
    with browser(rows(), full()) as card:
        page(card, stale=False)
        _come_back(card.factory.only)
        page(card, stale=True)
        reply = card.http.post(
            "/api/repos/alpha/new-container", json={"branch": "topic", "base": "dev"}
        )
        assert reply.status_code == 503
        assert AWAITING_STATE in reply.json()["detail"]
        assert card.factory.only.runs == []


@pytest.mark.parametrize("intent", ["publish", "delete", "delete-this", "answer"])
def test_the_outbox_publishes_and_drops_nothing_from_retained_state(intent: str) -> None:
    with browser(rows(), full()) as card:
        page(card, stale=False)
        _come_back(card.factory.only)
        page(card, stale=True)
        ask = {"request_id": intent, "view": "outbox", "name": "alpha-one", "dialog_id": "d"}
        send(card.ws, "get_action_view", **ask, intent=intent)
        assert AWAITING_STATE in receive(card.ws, "action_view")["error"]
        # Reading the outbox and declining its question are not refused for it.
        for harmless in ({"intent": "state"}, {"intent": "answer", "value": "cancel"}):
            send(card.ws, "get_action_view", **ask, **harmless)
            assert AWAITING_STATE not in (receive(card.ws, "action_view")["error"] or "")
        assert card.factory.only.runs == []
