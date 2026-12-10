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
@pytest.mark.parametrize(
    "edit", [{"kind": "loose", "on": True}, {"kind": "egress", "items": ["evil.example"]}]
)
def test_widening_past_the_web_bound_is_refused_on_the_server(
    network: bool, edit: dict[str, Any]
) -> None:
    factory = _factory(GrantView(4, (), (), False, ()))
    with _socket(_deps(factory, network=network)) as ws:
        reply = _edit(ws, "widen", edit)
        assert reply["type"] == ("action_started" if network else "action_rejected")
        assert len(factory.only.runs) == (1 if network else 0)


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


def _mounts_factory(mounts: tuple[str, ...]) -> FakeSourceFactory:
    group = repo_group("alpha", container("alpha-orch", grant=GrantView(4, (), mounts, False, ())))
    group.optional_mounts = ("aws", "docker")
    return FakeSourceFactory(initial=snapshot_of(group))


def _edit(ws: Any, request_id: str, edit: dict[str, Any]) -> dict[str, Any]:
    send(ws, "edit_orchestration", request_id=request_id, name="alpha-orch", edit=edit)
    reply = ws.receive_json()
    while reply["type"] not in {"action_rejected", "action_started"}:
        reply = ws.receive_json()
    assert reply["request_id"] == request_id
    return dict(reply)


@pytest.mark.parametrize("value", ["off", None])
@pytest.mark.parametrize("policy", ["ssh", "off"])
def test_checkpoint_override_requires_grant_edit_permission(value: str | None, policy: str) -> None:
    factory = _factory(GrantView(4, (), (), False, ()))
    with _socket(_deps(factory, orchestration=policy)) as ws:
        reply = _edit(ws, "checkpoint", {"kind": "checkpoint", "name": "self", "checkpoint": value})
        if policy == "off":
            assert reply["type"] == "action_rejected"
            assert factory.only.runs == []
        else:
            assert reply["type"] == "action_started", reply
            assert factory.only.runs[-1].argv == [
                "orchestrate",
                "grant",
                "--checkpoint-self-action",
                value or "inherit",
                "--",
                "alpha-orch",
            ]


def _finish(
    factory: FakeSourceFactory, entry_id: int, status: int = 0, *, finished: bool = True
) -> None:
    """List the run as the state service would: finished with ``status``, or still running."""
    from jailbee.state_service.protocol import ActionEntry

    run = next(r for r in factory.only.runs if r.entry_id == entry_id)
    factory.only.entries[entry_id] = ActionEntry(
        entry_id=entry_id,
        argv=run.argv,
        cwd=run.cwd,
        target=run.target,
        origin=run.origin,
        transport="web",
        repo_root=run.repo_root,
        prefix=run.prefix,
        status=status if finished else None,
        finished=finished,
        state=("done" if status == 0 else "failed") if finished else "running",
    )


def test_quick_mount_edits_never_undo_each_other() -> None:
    """Turning `aws` off then `docker` on within one gather must not restore `aws`.

    Both edits would compute from the same gathered grant (`aws` on), so the
    second waits until the first has run and its grant reached the dashboard.
    """
    factory = _mounts_factory(("aws",))
    with _socket(_deps(factory, mounts=True)) as ws:
        first = _edit(ws, "aws-off", {"kind": "mount", "name": "aws", "on": False})
        assert first["type"] == "action_started"
        assert "aws" not in factory.only.runs[-1].argv
        running = _edit(ws, "docker-on", {"kind": "mount", "name": "docker", "on": True})
        assert running["type"] == "action_rejected"
        assert running["reason"] == "A grant change for 'alpha-orch' is still running"
        _finish(factory, first["entry_id"])
        stale = _edit(ws, "docker-on-2", {"kind": "mount", "name": "docker", "on": True})
        assert stale["type"] == "action_rejected"
        assert stale["reason"] == "The new grant for 'alpha-orch' has not reached the dashboard yet"
        assert len(factory.only.runs) == 1
        # the gather that shows `aws` off lets the next edit compute from it
        group = factory.initial.groups[0]  # type: ignore[union-attr]  # set by _mounts_factory
        group.containers[0].grant = GrantView(4, (), (), False, ())
        factory.push(snapshot_of(group, seq=2))
        last = _edit(ws, "docker-on-3", {"kind": "mount", "name": "docker", "on": True})
        assert last["type"] == "action_started"
        argv = factory.only.runs[-1].argv
        assert "docker" in argv and "aws" not in argv


def test_a_failed_grant_change_frees_the_editor_at_once() -> None:
    factory = _mounts_factory(("aws",))
    with _socket(_deps(factory, mounts=True)) as ws:
        first = _edit(ws, "aws-off", {"kind": "mount", "name": "aws", "on": False})
        _finish(factory, first["entry_id"], status=1)
        again = _edit(ws, "aws-off-2", {"kind": "mount", "name": "aws", "on": False})
        assert again["type"] == "action_started"


def test_the_guard_spans_browser_tabs() -> None:
    factory = _mounts_factory(("aws",))
    deps = _deps(factory, mounts=True)
    with TestClient(create_app(deps)) as client:
        with client.websocket_connect("/api/ws") as one, client.websocket_connect("/api/ws") as two:
            for ws in (one, two):
                send(ws, "auth", token="")
                receive(ws, "hello")
            assert _edit(one, "a", {"kind": "mount", "name": "aws", "on": False})["type"] == (
                "action_started"
            )
            other = _edit(two, "b", {"kind": "mount", "name": "docker", "on": True})
            assert other["type"] == "action_rejected"


def test_a_change_the_gather_never_shows_frees_the_editor_after_the_settle_time() -> None:
    from dataclasses import replace

    from jailbee.web.grant_guard import SETTLE_SECONDS

    now = [100.0]
    factory = _mounts_factory(("aws",))
    deps = replace(_deps(factory, mounts=True), monotonic=lambda: now[0])
    with _socket(deps) as ws:
        first = _edit(ws, "a", {"kind": "limit", "value": 4})
        _finish(factory, first["entry_id"])
        assert _edit(ws, "b", {"kind": "limit", "value": 5})["type"] == "action_rejected"
        now[0] += SETTLE_SECONDS - 1
        assert _edit(ws, "c", {"kind": "limit", "value": 5})["type"] == "action_rejected"
        now[0] += 1
        assert _edit(ws, "d", {"kind": "limit", "value": 5})["type"] == "action_started"


def test_profile_and_child_changes_are_not_held_by_a_running_grant_change() -> None:
    factory = _mounts_factory(("aws",))
    with _socket(_deps(factory, mounts=True)) as ws:
        assert _edit(ws, "a", {"kind": "mount", "name": "aws", "on": False})["type"] == (
            "action_started"
        )
        saved = _edit(ws, "p", {"kind": "save_profile", "name": "keep"})
        assert saved["type"] == "action_started"


def test_a_listed_running_change_holds_the_editor_and_its_dismissal_counts_as_finished() -> None:
    from dataclasses import replace

    from jailbee.web.grant_guard import START_SECONDS

    now = [100.0]
    factory = _mounts_factory(("aws",))
    deps = replace(_deps(factory, mounts=True), monotonic=lambda: now[0])
    with _socket(deps) as ws:
        first = _edit(ws, "a", {"kind": "mount", "name": "aws", "on": False})
        _finish(factory, first["entry_id"], finished=False)
        now[0] += START_SECONDS  # listed as running: no start-up timeout applies
        running = _edit(ws, "b", {"kind": "mount", "name": "docker", "on": True})
        assert running["reason"] == "A grant change for 'alpha-orch' is still running"
        # finished and cleared before this edit looked: still waits for the gather
        del factory.only.entries[first["entry_id"]]
        stale = _edit(ws, "c", {"kind": "mount", "name": "docker", "on": True})
        assert stale["reason"] == "The new grant for 'alpha-orch' has not reached the dashboard yet"


def test_an_unlisted_change_frees_the_editor_when_refused_or_never_listed() -> None:
    from dataclasses import replace

    from jailbee.web.grant_guard import START_SECONDS

    now = [100.0]
    factory = _mounts_factory(("aws",))
    deps = replace(_deps(factory, mounts=True), monotonic=lambda: now[0])
    with _socket(deps) as ws:
        first = _edit(ws, "a", {"kind": "limit", "value": 5})
        now[0] += START_SECONDS - 1
        assert _edit(ws, "b", {"kind": "limit", "value": 6})["type"] == "action_rejected"
        now[0] += 1
        second = _edit(ws, "c", {"kind": "limit", "value": 6})
        assert second["type"] == "action_started" and second["entry_id"] != first["entry_id"]
        factory.only.rejected[second["entry_id"]] = "runner refused"
        assert _edit(ws, "d", {"kind": "limit", "value": 7})["type"] == "action_started"
