"""Device lifecycle at HTTP/state-service/provider seams; no external enrollment."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.state_service.protocol import UserNotification
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_push import subscription
from tests.web_fakes import START, FakeClock, FakeSourceFactory, pin_sequence


@pytest.fixture(autouse=True)
def deny_provider_network(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests.sessions
    import socket

    def denied(*args: object, **kwargs: object) -> None:
        pytest.fail("Lifecycle tests must never contact a push provider")

    monkeypatch.setattr(requests.sessions.Session, "send", denied)
    monkeypatch.setattr(socket, "create_connection", denied)


def test_resolution_closes_only_previously_notified_devices_despite_filters(tmp_path: Path) -> None:
    sent: list[tuple[Any, dict[str, Any]]] = []
    app = create_app(WebDeps(
        snapshot_source=FakeSourceFactory(), engine=get_engine(), clock=FakeClock(),
        pin=PinHolder(generate=pin_sequence()), push_key_path=tmp_path / "key",
        push_send=lambda sub, payload, keys: sent.append((sub, payload)),
    ))
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    notice = UserNotification("waiting:s", "waiting", "alpha-one", "s", "Needs input", "Help", START)
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put("/api/session/notifications", headers=headers,
                   json={"browser_enabled": True, "enabled_types": ["waiting"]})
        client.portal.call(ctx.push_delivery.deliver, notice)
        assert len(sent) == 1
        # Another device enrolled later must not receive an unsolicited close.
        second = ctx.sessions.create("other")
        client.put("/api/push/subscription", headers={"Authorization": f"Bearer {second}"},
                   json=subscription("https://fcm.googleapis.com/fcm/send/other"))
        session_id = ctx.sessions.validate(token).id
        ctx.push_delivery.set_visible("tab", session_id, True)
        client.put("/api/session/notifications", headers=headers,
                   json={"browser_enabled": True, "enabled_types": []})
        client.portal.call(ctx.push_delivery.deliver, replace(notice, resolved=True))
        assert [payload for _, payload in sent] == [
            {"kind": "notification", "tag": "waiting:s", "title": "Needs input", "body": "Help",
             "url": "/#/containers/alpha-one"},
            {"kind": "close", "tag": "waiting:s"},
        ]
        client.portal.call(ctx.push_delivery.deliver, replace(notice, resolved=True))
        assert len(sent) == 2


@pytest.mark.parametrize("status", [404, 410])
def test_gone_provider_deletes_subscription_without_retry(tmp_path: Path, status: int) -> None:
    from jailbee.web.push_transport import PushDeliveryError

    attempts: list[str] = []

    def send(sub: Any, payload: dict[str, Any], keys: Any) -> None:
        attempts.append(sub.endpoint)
        raise PushDeliveryError(status)

    app = create_app(WebDeps(
        snapshot_source=FakeSourceFactory(), engine=get_engine(), clock=FakeClock(),
        pin=PinHolder(generate=pin_sequence()), push_key_path=tmp_path / "key", push_send=send,
    ))
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    notice = UserNotification("waiting:s", "waiting", "alpha-one", "s", "Needs input", None, START)
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put("/api/session/notifications", headers=headers,
                   json={"browser_enabled": True, "enabled_types": ["waiting"]})
        client.portal.call(ctx.push_delivery.deliver, notice)
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": False}
        client.portal.call(ctx.push_delivery.deliver, replace(notice, title="Needs Bash"))
        assert len(attempts) == 1


def test_turning_notifications_off_removes_only_this_device_subscription(tmp_path: Path) -> None:
    app = create_app(WebDeps(snapshot_source=FakeSourceFactory(), engine=get_engine(),
                            pin=PinHolder(generate=pin_sequence()), push_key_path=tmp_path / "key"))
    first = app.state.web.sessions.create("phone")
    second = app.state.web.sessions.create("desktop")
    headers = {"Authorization": f"Bearer {first}"}
    other = {"Authorization": f"Bearer {second}"}
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put("/api/push/subscription", headers=other,
                   json=subscription("https://fcm.googleapis.com/fcm/send/desktop"))
        assert client.put("/api/session/notifications", headers=headers,
                          json={"browser_enabled": False}).status_code == 200
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": False}
        assert client.get("/api/push/subscription", headers=other).json() == {"subscribed": True}
