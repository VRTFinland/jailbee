"""Recent use over `/api/ws`: a view visit reaches the state service, scoped (#239)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of
from tests.load_env import scaled


def send(ws, kind, **fields):
    ws.send_json({"v": PROTOCOL_VERSION, "type": kind, **fields})


def until(ws, kind):
    while (message := ws.receive_json())["type"] != kind:
        pass
    return message


def settled(ws):
    """Every earlier message handled: the receive loop answers in order."""
    send(ws, "get_card_settings")
    until(ws, "card_settings")


@pytest.fixture
def factory() -> FakeSourceFactory:
    base = snapshot_of(
        repo_group("alpha", container("alpha-one"), container("alpha-two")),
        repo_group("secret", container("secret-one")),
    )
    return FakeSourceFactory(
        initial=replace(
            base,
            recent_repositories=["secret", "alpha"],
            recent_containers={"secret": ["secret-one"], "alpha": ["alpha-two"]},
        )
    )


@pytest.fixture
def ws(factory):
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "disabled"}),
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
        front_page_refresh_seconds=None,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as socket:
        send(socket, "auth", token="")
        until(socket, "hello")
        yield socket


def test_a_view_visit_reaches_the_state_service(ws, factory):
    from tests.web_fakes import wait_until

    send(ws, "visit", prefix="alpha", container="alpha-one")
    send(ws, "visit", prefix="alpha")
    wait_until(lambda: len(factory.only.visits) == 2)
    assert factory.only.visits == [("alpha", "alpha-one"), ("alpha", None)]


def test_a_slow_visit_does_not_hold_up_the_socket(ws, factory):
    """The state service call waits on a socket: it runs off the receive loop."""
    import threading

    source = factory.only
    answered = threading.Event()
    seen_while_blocked: list[bool] = []
    done = threading.Event()

    def slow_visit(prefix, container=None):
        seen_while_blocked.append(answered.wait(scaled(3)))
        done.set()

    source.visit = slow_visit
    send(ws, "visit", prefix="alpha")
    settled(ws)  # answered while the visit is still in flight
    answered.set()
    assert done.wait(5)
    assert seen_while_blocked == [True]


def test_a_visit_to_an_excluded_repository_is_dropped(ws, factory):
    from tests.web_fakes import wait_until

    send(ws, "visit", prefix="secret", container="secret-one")
    send(ws, "visit", prefix="alpha")  # visits run in order: this one shows last
    wait_until(lambda: ("alpha", None) in factory.only.visits)
    assert factory.only.visits == [("alpha", None)]


def test_the_front_page_carries_the_scoped_recent_use_order(ws):
    view = until(ws, "front_page")["view"]
    assert view["recent_repositories"] == ["alpha"]
    assert view["recent_containers"] == {"alpha": ["alpha-two"]}


@pytest.mark.parametrize(
    "fields",
    [
        {"prefix": "a" * 10_000},
        {"prefix": "alpha", "container": "c" * 10_000},
    ],
)
def test_an_oversized_visit_is_refused_before_the_state_service(ws, factory, fields):
    from starlette.websockets import WebSocketDisconnect

    send(ws, "visit", **fields)
    with pytest.raises(WebSocketDisconnect) as closed:
        settled(ws)
    assert (closed.value.code, closed.value.reason) == (4400, "Bad message")
    assert factory.only.visits == []
