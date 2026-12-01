"""The web orchestration grant editor through the authenticated WebSocket."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.orchestration.view import GrantView
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of


def _deps(factory: FakeSourceFactory, **policy: Any) -> WebDeps:
    scope = policy.pop("scope", None)
    return WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            **{"commands": {"mode": "full"}, "orchestration": "ssh", **policy}
        ),
        **({"repo_scope": scope} if scope else {}),
    )


def _factory(grant: GrantView | None = None) -> FakeSourceFactory:
    group = repo_group("alpha", container("alpha-orch", grant=grant))
    group.optional_mounts = ("aws",)
    hidden = repo_group("hidden", container("hidden-orch", grant=grant))
    return FakeSourceFactory(initial=snapshot_of(group, hidden))


@contextmanager
def _socket(deps: WebDeps) -> Iterator[Any]:
    """An authenticated socket; a failing assertion closes it, so it never hangs teardown."""
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        yield ws


def test_the_editor_view_carries_the_grant_rows() -> None:
    factory = _factory(GrantView(4, ("import",), (), False, ("api.example",)))
    with _socket(_deps(factory)) as ws:
        send(ws, "get_action_view", request_id="o", view="orchestration", name="alpha-orch")
        reply = receive(ws, "action_view")
        assert reply["error"] is None
        editor = reply["editor"]
        assert editor["name"] == "alpha-orch" and editor["granted"] is True
        assert editor["grant"]["limit"] == 4
        assert editor["grant"]["egress"] == ["api.example"]
        # remote.web.network is off: no loose row, the egress bound is the grant's own
        assert editor["grant"]["loose"] is None
        assert editor["grant"]["mounts"] == []


def test_the_editor_is_refused_outside_scope_and_with_commands_disabled() -> None:
    factory = _factory(GrantView(4, (), (), False, ()))
    deps = _deps(factory, scope=RemoteRepoScope(frozenset({"hidden"})))
    with _socket(deps) as ws:
        send(ws, "get_action_view", request_id="h", view="orchestration", name="hidden-orch")
        assert receive(ws, "action_view")["error"]
        send(
            ws,
            "edit_orchestration",
            request_id="h",
            name="hidden-orch",
            edit={"kind": "revoke"},
        )
        assert receive(ws, "action_rejected")["request_id"] == "h"
        deps.action_policy.commands.mode = "disabled"
        send(ws, "get_action_view", request_id="d", view="orchestration", name="alpha-orch")
        reply = receive(ws, "action_view")
        assert reply["error"] == "Orchestration unavailable: commands disabled"
        assert reply["editor"] is None
        assert factory.only.runs == []


def test_a_grant_from_the_editor_runs_the_terminal_command_on_the_runner() -> None:
    factory = _factory()
    with _socket(_deps(factory)) as ws:
        send(ws, "get_action_view", request_id="o", view="orchestration", name="alpha-orch")
        editor = receive(ws, "action_view")["editor"]
        assert editor["granted"] is False and editor["grant"] is None
        send(ws, "edit_orchestration", request_id="g", name="alpha-orch", edit={"kind": "grant"})
        started = receive(ws, "action_started")
        run = factory.only.runs[-1]
        assert started["entry_id"] == run.entry_id
        assert run.argv == ["orchestrate", "grant", "--", "alpha-orch"]
        assert run.transport == "web" and run.cwd == "/repos/alpha" and run.prefix == "alpha"


@pytest.mark.parametrize("network", [False, True])
def test_widening_past_the_web_bound_is_refused_on_the_server(network: bool) -> None:
    factory = _factory(GrantView(4, (), (), False, ()))
    with _socket(_deps(factory, network=network)) as ws:
        for request_id, edit in (
            ("loose", {"kind": "loose", "on": True}),
            ("egress", {"kind": "egress", "items": ["evil.example"]}),
        ):
            send(ws, "edit_orchestration", request_id=request_id, name="alpha-orch", edit=edit)
            reply = ws.receive_json()
            while reply["type"] not in {"action_rejected", "action_started"}:
                reply = ws.receive_json()
            assert reply["request_id"] == request_id
            assert reply["type"] == ("action_started" if network else "action_rejected")
        assert len(factory.only.runs) == (2 if network else 0)


def test_a_malformed_change_is_refused() -> None:
    factory = _factory(GrantView(4, (), (), False, ()))
    with _socket(_deps(factory)) as ws:
        send(
            ws,
            "edit_orchestration",
            request_id="m",
            name="alpha-orch",
            edit={"kind": "limit", "value": 4, "argv": ["rm"]},
        )
        assert receive(ws, "action_rejected")["reason"] == "Malformed orchestration change"
        assert factory.only.runs == []
