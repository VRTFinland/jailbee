"""Exercise the installed FastAPI/OpenTelemetry stack, not a mocked ASGI app."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry import _logs, metrics, trace

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import CLOSE_SETUP_MODE, PROTOCOL_VERSION
from jailbee.web.setup_app import SetupDeps, create_setup_app
from tests.web_fakes import FakeSourceFactory, commands_disabled_web_config, snapshot


class LocalLoggerProvider(_logs.LoggerProvider):
    """Enable native logging without an SDK or an external telemetry exporter."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def get_logger(self, name: str, *args: Any, **kwargs: Any) -> _logs.Logger:
        self.names.append(name)
        return _logs.NoOpLoggerProvider().get_logger(name)


@pytest.fixture
def logger_provider(monkeypatch: pytest.MonkeyPatch) -> LocalLoggerProvider:
    def unexpected_provider() -> None:
        raise AssertionError("JailBee must not consult native tracing or metrics providers")

    monkeypatch.setattr(trace, "get_tracer_provider", unexpected_provider)
    monkeypatch.setattr(metrics, "get_meter_provider", unexpected_provider)
    provider = LocalLoggerProvider()
    monkeypatch.setattr(_logs, "get_logger_provider", lambda: provider)
    # Patch both the public re-export and get_logger's defining module.
    monkeypatch.setattr(f"{_logs.get_logger.__module__}.get_logger_provider", lambda: provider)
    return provider


def test_dashboard_websocket_does_not_enable_telemetry(
    logger_provider: LocalLoggerProvider,
) -> None:
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one", seq=7)),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=commands_disabled_web_config(),
    )
    # Exercise the real ASGI stack with an available provider: JailBee must
    # opt out rather than depend on FastAPI recognising an unconfigured provider.
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["v"] == PROTOCOL_VERSION
        page = ws.receive_json()
        assert page["type"] == "front_page"
        assert page["view"]["seq"] == 7
        assert page["view"]["repos"][0]["containers"][0]["name"] == "alpha-one"
    assert logger_provider.names == [], "JailBee does not use native telemetry logging"


def test_setup_websocket_does_not_enable_telemetry(logger_provider: LocalLoggerProvider) -> None:
    deps = SetupDeps(engine=get_engine(), pin=PinHolder())
    with TestClient(create_setup_app(deps)) as client:
        assert client.get("/api/mode").json() == {"mode": "setup"}
        with client.websocket_connect("/api/ws") as ws:
            assert ws.receive() == {
                "type": "websocket.close",
                "code": CLOSE_SETUP_MODE,
                "reason": "Setup mode",
            }
    assert logger_provider.names == [], "setup does not use native telemetry logging"
