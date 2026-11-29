"""With login off, the served web dashboard fails closed unless the policy says otherwise.

SSH has no unauthenticated mode, so the SSH-parity defaults (commands `full`,
orchestration `ssh`, chat following commands) must not reach anonymous
browsers. Driven through `server.serve`, the path the real server takes from
`remote.web` to its WebSocket and REST routes.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.web import server
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION_A = "11111111-1111-4111-8111-111111111111"
SESSION_URL = f"/api/repos/alpha/sessions/claude/{SESSION_A}"


def _receive(ws: Any, kind: str) -> dict[str, Any]:
    for _ in range(30):
        message = ws.receive_json()
        if message["type"] == kind:
            return dict(message)
    raise AssertionError(f"No {kind}")


def _serve(
    web: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check: Callable[[TestClient, FakeSourceFactory, Any], None],
    echo: Callable[[str], None] = lambda _: None,
) -> None:
    home = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, home)
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html>")
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    real_create_app = server.create_app

    def create_with_fakes(deps: Any) -> Any:
        return real_create_app(
            replace(
                deps,
                snapshot_source=factory,
                agent_homes=lambda prefix: [("claude", home)] if prefix == "alpha" else None,
                warm_session_cache=False,
            )
        )

    def run(http: Any) -> None:
        with TestClient(http.config.app, base_url="http://127.0.0.1") as client:
            check(client, factory, http.config.app.state.web.deps)

    monkeypatch.setattr(server, "create_app", create_with_fakes)
    monkeypatch.setattr(uvicorn.Server, "run", run)
    config = RemoteWebConfig.model_validate({"auth": {"enabled": False}, **web})
    server.serve(config, echo=echo, static_dir=static)


def _bulk_stop(client: TestClient) -> dict[str, Any]:
    with client.websocket_connect("ws://127.0.0.1/api/ws") as ws:
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        _receive(ws, "hello")
        ws.send_json(
            {
                "v": PROTOCOL_VERSION,
                "type": "run_bulk_action",
                "request_id": "stop",
                "targets": ["alpha-one"],
                "verb": "stop",
            }
        )
        reply = ws.receive_json()
        while reply["type"] not in {"action_rejected", "action_started"}:
            reply = ws.receive_json()
        return dict(reply)


def test_login_off_default_policy_refuses_commands_chat_and_orchestration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(client: TestClient, factory: FakeSourceFactory, deps: Any) -> None:
        assert _bulk_stop(client)["type"] == "action_rejected"
        assert factory.only.runs == []
        assert client.get(SESSION_URL).json()["chat"]["code"] == "permission_denied"
        posted = client.post(SESSION_URL + "/messages", json={"text": "hello"})
        assert posted.json()["code"] == "permission_denied"
        assert deps.action_policy.policy.orchestration == "off"

    _serve({}, tmp_path, monkeypatch, check)


def test_login_off_with_explicit_full_commands_allows_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(client: TestClient, factory: FakeSourceFactory, deps: Any) -> None:
        assert _bulk_stop(client)["type"] == "action_started"
        assert [run.argv for run in factory.only.runs] == [["stop", "alpha-one"]]
        # Chat follows the explicit command policy.
        assert client.get(SESSION_URL).json()["chat"]["code"] != "permission_denied"
        # Orchestration was not set explicitly, so it stays off without a login.
        assert deps.action_policy.policy.orchestration == "off"

    _serve({"commands": {"mode": "full"}}, tmp_path, monkeypatch, check)


def _warning(web: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    lines: list[str] = []
    _serve(web, tmp_path, monkeypatch, lambda *_: None, echo=lines.append)
    warnings = [line for line in lines if line.startswith("WARNING")]
    assert len(warnings) == 1, lines
    return warnings[0]


def test_login_off_warning_says_reading_only_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = _warning({}, tmp_path, monkeypatch)
    assert "can read every transcript" in text
    assert "Commands, agent chat and orchestration are off" in text


def test_login_off_warning_names_explicitly_enabled_rights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = _warning({"commands": {"mode": "full"}, "orchestration": "ssh"}, tmp_path, monkeypatch)
    assert "can read every transcript" in text
    assert "and run commands (full), message agents and orchestrate children" in text
    assert "are off" not in text
