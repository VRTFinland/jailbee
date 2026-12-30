"""The card's direct actions, from the published menus to the started command."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import Snapshot
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, container, flat_items, repo_group, snapshot_of


def full(**fields: Any) -> RemoteWebConfig:
    return RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), **fields)


class Card:
    """A connected browser that picks quick actions by key."""

    def __init__(self, ws: Any, factory: FakeSourceFactory, deps: WebDeps) -> None:
        self.ws, self.factory, self.deps = ws, factory, deps
        self._requests = 0

    def menus(self) -> dict[str, Any]:
        send(self.ws, "get_action_menus")
        menus = receive(self.ws, "action_menus")
        assert isinstance(menus, dict)
        return menus

    def actions(self, name: str = "alpha-one") -> dict[str, dict[str, Any]]:
        return {item["quick"]: item for item in self.menus()["card"][name]}

    def push(self, snap: Snapshot) -> None:
        self.factory.push(snap)

    def run(self, item: dict[str, Any]) -> dict[str, Any]:
        self._requests += 1
        request = f"r{self._requests}"
        send(self.ws, "run_menu_item", request_id=request, item_id=item["id"])
        reply = receive(self.ws, ("action_started", "action_rejected"))
        assert reply["request_id"] == request
        assert isinstance(reply, dict)
        return reply

    @property
    def commands(self) -> list[list[str]]:
        return [run.argv for run in self.factory.only.runs]


@contextmanager
def browser(
    snap: Snapshot, policy: RemoteWebConfig, excluded: tuple[str, ...] = ()
) -> Iterator[Card]:
    factory = FakeSourceFactory(initial=snap)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=policy,
        repo_scope=RemoteRepoScope(frozenset(excluded)),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        yield Card(ws, factory, deps)


def one(**fields: Any) -> Snapshot:
    return snapshot_of(repo_group("alpha", container("alpha-one", **fields)))


# ---- network ----


@pytest.mark.parametrize(
    ("key", "argv"),
    [
        ("net-loose-15m", ["net", "loose", "--for", "15m", "alpha-one"]),
        ("net-loose-1h", ["net", "loose", "--for", "1h", "alpha-one"]),
        ("net-loose-never", ["net", "loose", "--for", "never", "alpha-one"]),
    ],
)
def test_a_timed_loose_choice_runs_the_servers_own_duration(key: str, argv: list[str]) -> None:
    with browser(one(), full(network=True)) as card:
        actions = card.actions()
        assert card.run(actions[key])["type"] == "action_started"
        assert card.commands == [argv]


def test_strict_runs_while_loose_and_explains_itself_while_strict() -> None:
    with browser(one(network="loose"), full()) as card:
        strict = card.actions()["net-strict"]
        assert "disabled" not in strict
        card.run(strict)
        assert card.commands == [["net", "strict", "alpha-one"]]
    with browser(one(network="strict"), full()) as card:
        strict = card.actions()["net-strict"]
        assert (strict["disabled"], strict["reason"]) == (True, "The network is already strict")
        assert card.run(strict)["reason"] == "The network is already strict"
        assert card.commands == []


def test_quick_network_choices_stay_out_of_every_ordinary_menu() -> None:
    from jailbee.dashboard.menus import container_actions_and_refusals

    snap = one()
    with browser(snap, full(network=True)) as card:
        menus = card.menus()
        quick = {item["id"] for item in menus["card"]["alpha-one"] if item["quick"][:4] == "net-"}
        assert len(quick) == 4
        ordinary = {
            item["id"]
            for menu in ("containers", "own_sessions")
            for item in flat_items(menus[menu]["alpha-one"])
        }
        assert not quick & ordinary
    terminal, _ = container_actions_and_refusals(snap.groups, "alpha-one")
    assert not [verb for _, verb in terminal if "--for" in verb or verb.startswith("quick:")]


def test_loose_is_refused_with_the_policys_reason_unless_the_network_is_unlocked() -> None:
    with browser(one(), full()) as card:
        actions = card.actions()
        for key in ("net-loose-15m", "net-loose-1h", "net-loose-never"):
            assert actions[key]["disabled"] is True
            assert "remote.web.network is off" in actions[key]["reason"]
            assert card.run(actions[key])["type"] == "action_rejected"
        assert card.commands == []


def test_permission_lost_between_opening_and_choosing_refuses_the_choice() -> None:
    policy = full(network=True)
    with browser(one(), policy) as card:
        loose = card.actions()["net-loose-1h"]
        assert "disabled" not in loose
        policy.network = False
        reply = card.run(loose)
        assert reply["type"] == "action_rejected"
        assert "remote.web.network is off" in reply["reason"]
        policy.network = True
        policy.commands = RemoteCommandPolicy(mode="disabled")
        assert card.run(loose)["type"] == "action_rejected"
        assert card.commands == []


def test_a_container_stopped_or_gone_since_the_menu_refuses_the_choice() -> None:
    with browser(one(), full(network=True)) as card:
        loose = card.actions()["net-loose-15m"]
        card.push(one(state="Stopped"))
        assert card.run(loose)["reason"] == "The container is not running"
        assert card.actions()["net-loose-15m"]["reason"] == "The container is not running"
        card.push(snapshot_of(repo_group("alpha")))
        assert card.run(loose)["type"] == "action_rejected"
        assert card.commands == []


def test_another_repositorys_actions_are_not_published_and_its_ids_are_refused() -> None:
    snap = snapshot_of(
        repo_group("alpha", container("alpha-one")),
        repo_group("beta", container("beta-one", "beta")),
        repo_group("secret", container("secret-one", "secret")),
    )
    policy = full(network=True)
    with browser(snap, policy, excluded=("secret",)) as card:
        assert set(card.menus()["card"]) == {"alpha-one", "beta-one"}
    with browser(snap, policy) as card:
        beta = card.actions("beta-one")["net-strict"]
        loose = card.actions("beta-one")["net-loose-15m"]
        object.__setattr__(card.deps, "repo_scope", RemoteRepoScope(frozenset({"beta"})))
        assert card.run(beta)["type"] == "action_rejected"
        assert card.run(loose)["reason"] == "Unknown or stale menu item"
        assert card.commands == []


def test_menu_backed_actions_share_the_menus_id_and_follow_the_state() -> None:
    with browser(one(), full()) as card:
        menus = card.menus()
        running = {item["quick"]: item for item in menus["card"]["alpha-one"]}
        by_id = {item["id"]: item for item in flat_items(menus["containers"]["alpha-one"])}
        for key in ("restart", "stop", "destroy", "egress", "git-push"):
            assert running[key]["id"] in by_id, key
        assert "start" not in running
        assert running["destroy"]["danger"] is True
        assert (running["egress"]["view"], running["mounts"]["view"]) == ("egress", "mounts")
        assert running["sessions"]["view"] == "sessions"
        card.push(one(state="Stopped"))
        stopped = card.actions()
        assert "start" in stopped and "stop" not in stopped
        card.run(stopped["start"])
        assert card.commands == [["start", "alpha-one"]]


def test_with_commands_disabled_every_command_says_so_and_only_views_remain() -> None:
    with browser(one(), RemoteWebConfig(commands=RemoteCommandPolicy(mode="disabled"))) as card:
        actions = card.actions()
        assert {k for k, item in actions.items() if not item.get("disabled")} == {"sessions"}
        for key, item in actions.items():
            if key != "sessions":
                assert "remote Jailbee commands are disabled" in item["reason"], key
                assert card.run(item)["type"] == "action_rejected", key
        assert card.commands == []
