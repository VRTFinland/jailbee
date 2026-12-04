"""Close session from the web: a dedicated, policy-checked request.

The server builds `jailbee agent close` itself from a container and a session
id and checks it against `remote.web` exactly as menu actions are checked.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("fastapi")

from jailbee.config.models_remote import RemoteWebConfig
from tests.test_web_actions import receive, send
from tests.test_web_agent_session_open import DISABLED, DISABLED_REASON, OTHER, UNAVAILABLE, opened

ALLOWED = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["agent close"]})
NOT_ALLOWED = "Jailbee command is not allowed: agent close"
SESSION = "6f1c1a52-0000-4000-8000-000000000001"


def _close(ws: Any, request_id: str = "close-1", **fields: Any) -> dict[str, Any]:
    send(ws, "close_agent_session", request_id=request_id, **fields)
    for _ in range(20):
        message: dict[str, Any] = ws.receive_json()
        if message["type"] in {"action_started", "action_rejected"}:
            assert message["request_id"] == request_id
            return message
    raise AssertionError("no answer to close_agent_session")


def test_close_runs_agent_close_through_the_action_runner() -> None:
    with opened(ALLOWED) as (_, ws, factory, _deps):
        answer = _close(ws, container="alpha-one", session_id=SESSION)
        assert answer["type"] == "action_started", answer
        [run] = factory.only.runs
        assert run.argv == ["agent", "close", "alpha-one", SESSION]
        assert run.transport == "web"
        assert run.cwd == run.repo_root == "/repos/alpha"


@pytest.mark.parametrize(
    "fields,reason",
    [
        ({"container": "alpha-one", "session_id": "--config=/etc"}, "Invalid session id"),
        ({"container": "alpha-one", "session_id": "../x"}, "Invalid session id"),
        ({"container": "nope", "session_id": SESSION}, UNAVAILABLE),
        ({"container": "alpha-off", "session_id": SESSION}, UNAVAILABLE),
    ],
)
def test_invalid_close_requests_are_refused(fields: dict[str, Any], reason: str) -> None:
    with opened(ALLOWED) as (_, ws, factory, _deps):
        answer = _close(ws, **fields)
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == reason
        assert factory.only.runs == []


@pytest.mark.parametrize(
    "policy,excluded,reason",
    [
        (OTHER, frozenset(), NOT_ALLOWED),
        (DISABLED, frozenset(), DISABLED_REASON),
        (ALLOWED, frozenset({"alpha"}), UNAVAILABLE),
        (
            RemoteWebConfig(
                commands={"mode": "allowlist", "allow": ["agent close"]}, excluded_repos=["alpha"]
            ),
            frozenset(),
            UNAVAILABLE,
        ),
    ],
)
def test_close_is_refused_where_the_web_policy_disallows_it(
    policy: RemoteWebConfig, excluded: frozenset[str], reason: str
) -> None:
    with opened(policy, excluded) as (_, ws, factory, _deps):
        answer = _close(ws, container="alpha-one", session_id=SESSION)
        assert answer["type"] == "action_rejected"
        assert answer["reason"] == reason
        assert factory.only.runs == []


def test_restart_confirmation_gets_attention_after_selecting_from_an_overlay():
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionEntry, ActionQuestion

    allowed = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["agent restart"]})
    with opened(allowed) as (_, ws, factory, _deps):
        receive(ws, "action_questions")
        send(ws, "question_attention", overlay="other", suspended=False, on_top=True)
        send(
            ws,
            "restart_agent_session",
            request_id="restart-confirm",
            container="alpha-one",
            session_id=SESSION,
        )
        started = receive(ws, "action_started")
        entry_id = started["entry_id"]
        factory.only.entries[entry_id] = ActionEntry(
            entry_id,
            ["agent", "restart", "alpha-one", SESSION],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
            owner_id=factory.only.dashboard_id,
        )
        factory.only.questions[entry_id] = ActionQuestion(
            entry_id, 1, Prompt(1, "confirm", "Restart session?")
        )
        factory.only.on_update()
        questions = receive(ws, "action_questions")["questions"]
        assert len(questions) == 1
        assert questions[0]["show_now"] is True


@pytest.mark.parametrize(
    "kind,command",
    [
        ("open_agent_session", "agent open"),
        ("close_agent_session", "agent close"),
        ("restart_agent_session", "agent restart"),
    ],
)
def test_session_action_unexpected_error_is_refused(monkeypatch, kind, command):
    from jailbee.web.actions import BrowserActions

    def fail(*args, **kwargs):
        raise KeyError("unexpected")

    monkeypatch.setattr(BrowserActions, "start_command", fail)
    allowed = RemoteWebConfig(commands={"mode": "allowlist", "allow": [command]})
    with opened(allowed) as (_, ws, _factory, _deps):
        fields = {"container": "alpha-one", "session_id": SESSION}
        send(ws, kind, request_id="failed", **fields)
        send(ws, kind, request_id="sentinel", container="missing", session_id=SESSION)
        if kind == "restart_agent_session":
            accepted = receive(ws, ("action_accepted", "action_started", "action_rejected"))
            assert accepted["type"] == "action_accepted"
            assert accepted["request_id"] == "failed"
        answer = receive(ws, ("action_started", "action_rejected"))
        assert answer["request_id"] == "failed", answer
        assert answer["type"] == "action_rejected"
        assert "unexpected" in answer["reason"]


def test_restart_runs_policy_checked_command_through_action_runner():
    allowed = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["agent restart"]})
    with opened(allowed) as (_, ws, factory, _deps):
        send(
            ws,
            "restart_agent_session",
            request_id="restart-1",
            container="alpha-one",
            session_id=SESSION,
        )
        accepted = receive(ws, ("action_accepted", "action_started", "action_rejected"))
        assert accepted["type"] == "action_accepted"
        assert accepted["request_id"] == "restart-1"
        answer = receive(ws, "action_started")
        assert answer["request_id"] == "restart-1"
        [run] = factory.only.runs
        assert run.argv == ["agent", "restart", "alpha-one", SESSION]
        assert run.request_id == "restart-1"
        assert run.transport == "web"
    with opened(ALLOWED) as (_, ws, factory, _deps):
        send(
            ws,
            "restart_agent_session",
            request_id="restart-2",
            container="alpha-one",
            session_id=SESSION,
        )
        for _ in range(20):
            answer = ws.receive_json()
            if answer["type"] in {"action_started", "action_rejected"}:
                break
        assert answer["type"] == "action_rejected"
        assert "agent restart" in answer["reason"]
        assert factory.only.runs == []
