"""New session (and Resume) from the web: a dedicated, policy-checked request.

Through the authenticated WebSocket and REST boundaries with a fake state
service: the request names a container and optionally an agent (and a session
to resume); the server builds `jailbee agent open` itself, checks it against
`remote.web` exactly as menu actions are checked (ADR 0006), and hands it to
the dashboard action runner. The sessions list offers the control only where
the same check passes.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of

ALLOWED = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["agent open"]})
"""Only `agent open` is allowed."""
OTHER = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]})
DISABLED = RemoteWebConfig(commands={"mode": "disabled"})
NOT_ALLOWED = "Jailbee command is not allowed: agent open"
DISABLED_REASON = "remote Jailbee commands are disabled"


def _snapshot(*, runner: str | None = "claude/opus", profiles: tuple[str, ...] = ("grok",)):
    group = repo_group(
        "alpha",
        container("alpha-one", agent_runner=runner),
        container("alpha-off", state="Stopped"),
    )
    group.runner_profiles = profiles
    return snapshot_of(group)


@contextmanager
def opened(
    policy: RemoteWebConfig = ALLOWED,
    excluded: frozenset[str] = frozenset(),
    **snapshot: Any,
) -> Iterator[tuple[TestClient, Any, FakeSourceFactory, WebDeps]]:
    factory = FakeSourceFactory(initial=_snapshot(**snapshot))
    pin = PinHolder()
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=pin,
        action_policy=policy,
        repo_scope=RemoteRepoScope(excluded),
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "Phone"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        with client.websocket_connect("/api/ws") as ws:
            send(ws, "auth", token=token)
            receive(ws, "hello")
            yield client, ws, factory, deps


def _open(ws: Any, request_id: str = "new-1", **fields: Any) -> dict[str, Any]:
    send(ws, "open_agent_session", request_id=request_id, **fields)
    for _ in range(20):
        message: dict[str, Any] = ws.receive_json()
        if message["type"] in {"action_started", "action_rejected"}:
            assert message["request_id"] == request_id
            return message
    raise AssertionError("no answer to open_agent_session")


def test_new_session_runs_agent_open_through_the_action_runner() -> None:
    with opened() as (_, ws, factory, _deps):
        answer = _open(ws, container="alpha-one")
        assert answer["type"] == "action_started", answer
        [run] = factory.only.runs
        assert run.argv == ["agent", "open", "alpha-one"]
        assert run.transport == "web"
        assert run.origin == "Phone"
        assert run.cwd == run.repo_root == "/repos/alpha"
        assert run.entry_id == answer["entry_id"]


def test_new_session_with_an_agent_passes_it_on() -> None:
    with opened() as (_, ws, factory, _deps):
        assert _open(ws, container="alpha-one", agent="claude-jb")["type"] == "action_started"
        assert factory.only.runs[0].argv == ["agent", "open", "alpha-one", "--agent", "claude-jb"]


RES = ["claude"]
"""Session agents Resume reopens: those with resume arguments the server can open."""
UNAVAILABLE = "Container unavailable, stopped or outside repository scope"


@pytest.mark.parametrize(
    "fields,reason",
    [
        (
            {"container": "alpha-one", "agent": "codex"},
            "Unknown agent; choose from: claude, claude-jb",
        ),  # not a runner the web offers
        (
            {"container": "alpha-one", "agent": "--config=/etc"},
            "Unknown agent; choose from: claude, claude-jb",
        ),
        ({"container": "nope"}, UNAVAILABLE),  # unknown container
        ({"container": "alpha-off"}, UNAVAILABLE),  # not running
    ],
)
def test_invalid_new_session_requests_are_refused(fields: dict[str, Any], reason: str) -> None:
    with opened() as (_, ws, factory, _deps):
        answer = _open(ws, **fields)
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == reason
        assert factory.only.runs == []


@pytest.mark.parametrize(
    "policy,excluded,reason",
    [
        (OTHER, frozenset(), NOT_ALLOWED),  # the allowlist does not name `agent open`
        (DISABLED, frozenset(), DISABLED_REASON),  # commands disabled
        (ALLOWED, frozenset({"alpha"}), UNAVAILABLE),  # the repository is outside the web's scope
        (
            RemoteWebConfig(
                commands={"mode": "allowlist", "allow": ["agent open"]}, excluded_repos=["alpha"]
            ),
            frozenset(),
            UNAVAILABLE,
        ),  # excluded by the web action policy
    ],
)
def test_new_session_is_refused_where_the_web_policy_disallows_it(
    policy: RemoteWebConfig, excluded: frozenset[str], reason: str
) -> None:
    with opened(policy, excluded) as (_, ws, factory, deps):
        answer = _open(ws, container="alpha-one")
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == reason
        assert factory.only.runs == []
    from jailbee.web.auth_admin import recent_events

    assert any(row.event == "action_refused" for row in recent_events(deps.engine))


@pytest.mark.parametrize(
    "policy,expected",
    [
        (ALLOWED, {"effective": "claude", "agents": ["claude-jb"], "resumable": ["claude"]}),
        (OTHER, None),
    ],
)
def test_served_rows_obey_new_session_policy(policy: RemoteWebConfig, expected: Any) -> None:
    with opened(policy) as (_client, ws, _factory, _deps):
        page = receive(ws, "front_page")
        rows = page["view"]["repos"][0]["containers"]
        assert next(row for row in rows if row["name"] == "alpha-one")["new_session"] == expected


def test_the_sessions_list_offers_new_session_with_the_effective_agent_first() -> None:
    with opened() as (client, _ws, _factory, _deps):
        view = client.get("/api/containers/alpha-one/sessions").json()
        assert view["new_session"] == {
            "effective": "claude",
            "agents": ["claude-jb"],
            "resumable": ["claude"],
        }


@pytest.mark.parametrize(
    "runner,profiles,expected",
    [
        (
            "grok/sonnet",
            ("grok",),
            {"effective": "claude-jb", "agents": ["claude"], "resumable": RES},
        ),
        (
            "(grok)",
            ("grok",),
            {"effective": "claude-jb", "agents": ["claude"], "resumable": RES},
        ),  # litellm.autostart
        (
            "(claude)",
            (),
            {"effective": "claude", "agents": [], "resumable": RES},
        ),  # no LiteLLM, no claude-jb
        (
            "(codex)",
            ("grok",),
            {"effective": "codex", "agents": ["claude", "claude-jb"], "resumable": []},
        ),  # Resume reopens with the effective launch, and codex has no resume arguments
        (None, (), {"effective": None, "agents": ["claude"], "resumable": []}),
    ],
)
def test_new_session_names_the_containers_effective_agent(
    runner: str | None, profiles: tuple[str, ...], expected: dict[str, Any]
) -> None:
    with opened(runner=runner, profiles=profiles) as (client, _ws, _factory, _deps):
        assert client.get("/api/containers/alpha-one/sessions").json()["new_session"] == expected


@pytest.mark.parametrize("policy", [OTHER, DISABLED])
def test_the_sessions_list_offers_no_new_session_where_the_policy_disallows_it(
    policy: RemoteWebConfig,
) -> None:
    with opened(policy) as (client, _ws, _factory, _deps):
        assert client.get("/api/containers/alpha-one/sessions").json()["new_session"] is None


def test_a_stopped_container_offers_no_new_session() -> None:
    with opened() as (client, _ws, _factory, _deps):
        assert client.get("/api/containers/alpha-off/sessions").json()["new_session"] is None


RESUMED = "0b0e5a0c-6f1d-4c2a-9a59-7f3c2d1e4b5a"


def test_resume_runs_agent_open_with_the_session() -> None:
    with opened() as (_, ws, factory, _deps):
        answer = _open(ws, container="alpha-one", session_id=RESUMED)
        assert answer["type"] == "action_started", answer
        assert factory.only.runs[0].argv == ["agent", "open", "alpha-one", "--resume", RESUMED]


def test_resume_with_an_agent_passes_both_on() -> None:
    with opened() as (_, ws, factory, _deps):
        _open(ws, container="alpha-one", agent="claude-jb", session_id=RESUMED)
        assert factory.only.runs[0].argv == [
            "agent",
            "open",
            "alpha-one",
            "--agent",
            "claude-jb",
            "--resume",
            RESUMED,
        ]


@pytest.mark.parametrize("session_id", ["s-past", "--config=/etc/x", f"{RESUMED} --agent x", ""])
def test_resume_refuses_an_invalid_session_id(session_id: str) -> None:
    with opened() as (_, ws, factory, _deps):
        answer = _open(ws, container="alpha-one", agent="claude", session_id=session_id)
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == "Invalid session id"
        assert factory.only.runs == []


@pytest.mark.parametrize("policy,reason", [(OTHER, NOT_ALLOWED), (DISABLED, DISABLED_REASON)])
def test_resume_obeys_the_same_web_policy(policy: RemoteWebConfig, reason: str) -> None:
    with opened(policy) as (_, ws, factory, _deps):
        answer = _open(ws, container="alpha-one", agent="claude", session_id=RESUMED)
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == reason
        assert factory.only.runs == []
