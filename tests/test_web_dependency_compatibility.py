"""Exercise the installed FastAPI/OpenTelemetry stack, not a mocked ASGI app."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry import _logs

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, commands_disabled_web_config, snapshot


class LocalLoggerProvider(_logs.LoggerProvider):
    """Enable native logging without an SDK or an external telemetry exporter."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def get_logger(self, name: str, *args: Any, **kwargs: Any) -> _logs.Logger:
        self.names.append(name)
        return _logs.NoOpLoggerProvider().get_logger(name)


def test_websocket_connects_through_native_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = LocalLoggerProvider()
    monkeypatch.setattr(_logs, "get_logger_provider", lambda: provider)
    # The public re-export and get_logger's defining module must see the same
    # provider; patching only the re-export leaves get_logger on the global proxy.
    monkeypatch.setattr(f"{_logs.get_logger.__module__}.get_logger_provider", lambda: provider)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one", seq=7)),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=commands_disabled_web_config(),
    )
    # Keep FastAPI's production telemetry defaults: bypassing its ASGI wrapper
    # hides incompatible get_logger signatures in unlocked dependency installs.
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["v"] == PROTOCOL_VERSION
        page = ws.receive_json()
        assert page["type"] == "front_page"
        assert page["view"]["seq"] == 7
        assert page["view"]["repos"][0]["containers"][0]["name"] == "alpha-one"
    assert "fastapi" in provider.names, "the WebSocket must exercise native telemetry logging"
