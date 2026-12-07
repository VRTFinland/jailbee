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
    import socket

    import requests.sessions

    def denied(*args: object, **kwargs: object) -> None:
        pytest.fail("Lifecycle tests must never contact a push provider")

    monkeypatch.setattr(requests.sessions.Session, "send", denied)
    monkeypatch.setattr(socket, "create_connection", denied)


def test_resolution_closes_only_previously_notified_devices_despite_filters(tmp_path: Path) -> None:
    sent: list[tuple[Any, dict[str, Any]]] = []
    app = create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            clock=FakeClock(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
            push_send=lambda sub, payload, keys: sent.append((sub, payload)),
        )
    )
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    notice = UserNotification(
        "waiting:s", "waiting", "alpha-one", "s", "Needs input", "Help", START
    )
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": ["waiting"]},
        )
        client.portal.call(ctx.push_delivery.deliver, notice)
        assert len(sent) == 1
        # Another device enrolled later must not receive an unsolicited close.
        second = ctx.sessions.create("other")
        client.put(
            "/api/push/subscription",
            headers={"Authorization": f"Bearer {second}"},
            json=subscription("https://fcm.googleapis.com/fcm/send/other"),
        )
        session_id = ctx.sessions.validate(token).id
        ctx.push_delivery.set_visible("tab", session_id, True)
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": []},
        )
        client.portal.call(ctx.push_delivery.deliver, replace(notice, resolved=True))
        assert len(sent[0][1].pop("dismiss")) == 64
        assert [payload for _, payload in sent] == [
            {
                "kind": "notification",
                "tag": "waiting:s",
                "title": "Needs input",
                "body": "Help",
                "url": "./#/containers/alpha-one",
            },
            {"kind": "close", "tag": "waiting:s", "also": [sent[1][1]["also"][0]]},
        ]
        assert sent[1][1]["also"][0] not in ("", "waiting:s")
        client.portal.call(ctx.push_delivery.deliver, replace(notice, resolved=True))
        assert len(sent) == 2


@pytest.mark.parametrize("status", [404, 410])
def test_gone_provider_deletes_subscription_without_retry(tmp_path: Path, status: int) -> None:
    from jailbee.web.push_transport import PushDeliveryError

    attempts: list[str] = []

    def send(sub: Any, payload: dict[str, Any], keys: Any) -> None:
        attempts.append(sub.endpoint)
        raise PushDeliveryError(status)

    app = create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            clock=FakeClock(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
            push_send=send,
        )
    )
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    notice = UserNotification("waiting:s", "waiting", "alpha-one", "s", "Needs input", None, START)
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": ["waiting"]},
        )
        client.portal.call(ctx.push_delivery.deliver, notice)
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": False}
        client.portal.call(ctx.push_delivery.deliver, replace(notice, title="Needs Bash"))
        assert len(attempts) == 1


def test_turning_notifications_off_removes_only_this_device_subscription(tmp_path: Path) -> None:
    app = create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
        )
    )
    first = app.state.web.sessions.create("phone")
    second = app.state.web.sessions.create("desktop")
    headers = {"Authorization": f"Bearer {first}"}
    other = {"Authorization": f"Bearer {second}"}
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        client.put(
            "/api/push/subscription",
            headers=other,
            json=subscription("https://fcm.googleapis.com/fcm/send/desktop"),
        )
        assert (
            client.put(
                "/api/session/notifications", headers=headers, json={"browser_enabled": False}
            ).status_code
            == 200
        )
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": False}
        assert client.get("/api/push/subscription", headers=other).json() == {"subscribed": True}


def _app(tmp_path: Path, send: Any, clock: FakeClock | None = None) -> Any:
    return create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            clock=clock or FakeClock(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
            push_send=send,
        )
    )


def _enroll(client: TestClient, token: str, endpoint: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    client.put("/api/push/subscription", headers=headers, json=subscription(endpoint))
    client.put(
        "/api/session/notifications",
        headers=headers,
        json={"browser_enabled": True, "enabled_types": ["waiting"]},
    )
    return headers


NOTICE = UserNotification("waiting:s", "waiting", "alpha-one", "s", "Needs input", None, START)


def test_logout_and_expiry_stop_delivery_to_that_device_only(tmp_path: Path) -> None:
    from datetime import timedelta

    sent: list[str] = []
    clock = FakeClock()
    app = _app(tmp_path, lambda sub, payload, keys: sent.append(sub.endpoint), clock)
    ctx = app.state.web
    phone, desktop = ctx.sessions.create("phone"), ctx.sessions.create("desktop")
    with TestClient(app) as client:
        phone_headers = _enroll(client, phone, "https://fcm.googleapis.com/fcm/send/phone")
        _enroll(client, desktop, "https://fcm.googleapis.com/fcm/send/desktop")
        assert client.post("/api/logout", headers=phone_headers).status_code == 200
        client.portal.call(ctx.push_delivery.deliver, NOTICE)
        assert sent == ["https://fcm.googleapis.com/fcm/send/desktop"]
        clock.advance(timedelta(days=31))
        client.portal.call(ctx.push_delivery.deliver, replace(NOTICE, title="Later"))
        assert sent == ["https://fcm.googleapis.com/fcm/send/desktop"]


def test_retry_is_dropped_when_the_login_is_revoked_meanwhile(tmp_path: Path) -> None:
    from jailbee.web.push_transport import PushDeliveryError

    attempts: list[str] = []
    holder: dict[str, Any] = {}

    def send(sub: Any, payload: dict[str, Any], keys: Any) -> None:
        attempts.append(sub.endpoint)
        holder["ctx"].sessions.revoke(holder["token"])
        raise PushDeliveryError(503)

    app = _app(tmp_path, send)
    holder["ctx"] = app.state.web
    holder["token"] = app.state.web.sessions.create("phone")
    with TestClient(app) as client:
        _enroll(client, holder["token"], "https://fcm.googleapis.com/fcm/send/phone")
        client.portal.call(app.state.web.push_delivery.deliver, NOTICE)
    assert len(attempts) == 1


def test_reused_session_id_does_not_inherit_old_login_presence(tmp_path: Path) -> None:
    from jailbee.web.auth import token_hash

    sent: list[str] = []
    app = _app(tmp_path, lambda sub, payload, keys: sent.append(sub.endpoint))
    ctx = app.state.web
    old = ctx.sessions.create("old phone")
    with TestClient(app) as client:
        old_headers = _enroll(client, old, "https://fcm.googleapis.com/fcm/send/old")
        old_id = ctx.sessions.validate(old).id
        # The old login's tab is still registered as visible when it logs out.
        ctx.push_delivery.set_visible("old tab", old_id, True, login=token_hash(old))
        client.post("/api/logout", headers=old_headers)
        new = ctx.sessions.create("new phone")
        assert ctx.sessions.validate(new).id == old_id  # SQLite reused the id.
        _enroll(client, new, "https://fcm.googleapis.com/fcm/send/new")
        client.portal.call(ctx.push_delivery.deliver, NOTICE)
    assert sent == ["https://fcm.googleapis.com/fcm/send/new"]


@pytest.mark.parametrize("via_websocket", [False, True])
def test_shared_question_resolution_closes_all_notified_devices(
    tmp_path: Path, via_websocket: bool
) -> None:
    from jailbee.web.protocol import PROTOCOL_VERSION
    from tests.web_fakes import wait_until

    sent: list[tuple[str, dict[str, Any]]] = []
    app, factory = _replayed_app(
        tmp_path, [], push_send=lambda sub, payload, keys: sent.append((sub.endpoint, payload))
    )
    tokens = [app.state.web.sessions.create(name) for name in ("phone", "tablet")]
    endpoints = [f"https://fcm.googleapis.com/fcm/send/{name}" for name in ("phone", "tablet")]
    with TestClient(app) as client:
        for token, endpoint in zip(tokens, endpoints, strict=True):
            headers = _enroll(client, token, endpoint)
            client.put(
                "/api/session/notifications",
                headers=headers,
                json={"browser_enabled": True, "enabled_types": ["questions"]},
            )
        source = factory.only
        notice = replace(NOTICE, key="questions:s", type="questions", prefix="alpha")
        source.user_notifications[notice.key] = notice
        source.on_update()
        wait_until(lambda: len(sent) == 2)
        if via_websocket:
            with client.websocket_connect("/api/ws") as ws:
                ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": tokens[0]})
                assert ws.receive_json()["type"] == "hello"
                ws.send_json(
                    {
                        "type": "resolve_notification",
                        "v": PROTOCOL_VERSION,
                        "key": notice.key,
                        "request_id": "close-question",
                    }
                )
                while (reply := ws.receive_json()).get("request_id") != "close-question":
                    pass
                assert reply.get("removed") == [notice.key], reply
                wait_until(lambda: len(sent) == 4)
        else:
            # The terminal and agent-driven resolutions arrive via shared state.
            assert source.resolve_notification(notice.key)
            wait_until(lambda: len(sent) == 4)
    assert {endpoint for endpoint, _ in sent[2:]} == set(endpoints)
    for _, payload in sent[2:]:
        assert payload["kind"] == "close"
        assert payload["tag"] == notice.key
        assert len(payload["also"]) == 1 and payload["also"][0] != notice.key


def _replayed_app(tmp_path: Path, sent: list[dict[str, Any]], **deps: Any) -> tuple[Any, Any]:
    class ReplayedFactory(FakeSourceFactory):
        def __call__(self, callback):  # type: ignore[no-untyped-def]
            source = super().__call__(callback)
            source.notification_generation = 1  # the service's replay is in
            return source

    from tests.web_fakes import snapshot

    factory = ReplayedFactory(initial=snapshot("alpha-one"))
    send = deps.pop("push_send", lambda sub, payload, keys: sent.append(payload))
    app = create_app(
        WebDeps(
            snapshot_source=factory,
            engine=get_engine(),
            clock=FakeClock(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
            push_send=send,
            **deps,
        )
    )
    return app, factory


@pytest.mark.parametrize("kind", ["questions", "agent"])
def test_swipe_closes_other_devices_without_answering_a_question(tmp_path: Path, kind: str) -> None:
    from tests.web_fakes import wait_until

    sent: list[dict[str, Any]] = []
    recipients: list[tuple[str, str]] = []

    def send(sub, payload, keys):
        sent.append(payload)
        recipients.append((sub.endpoint.rsplit("/", 1)[1], payload["kind"]))

    app, factory = _replayed_app(tmp_path, sent, push_send=send)
    ctx = app.state.web
    with TestClient(app) as client:
        for name in ("phone", "desktop"):
            headers = _enroll(
                client, ctx.sessions.create(name), f"https://fcm.googleapis.com/fcm/send/{name}"
            )
            client.put(
                "/api/session/notifications",
                headers=headers,
                json={"browser_enabled": True, "enabled_types": [kind]},
            )
        source = factory.only
        notice = replace(NOTICE, type=kind, prefix="alpha")
        source.user_notifications[notice.key] = notice
        client.portal.call(ctx.push_delivery.deliver, notice)
        assert len(sent) == 2
        payload = sent[0]
        path = "/api/push/dismiss"
        assert (
            client.post(path, json={"tag": payload["tag"], "proof": "invalid"}).status_code == 403
        )
        result = client.post(
            path, json={"tag": payload["tag"], "proof": payload.get("dismiss", "")}
        )
        assert result.status_code == 204, result.text
        wait_until(lambda: any(p["kind"] == "close" for p in sent))
        assert recipients[2:] == [("desktop", "close")]
        assert source.user_notifications[notice.key].resolved is (kind == "agent")
        if kind == "questions":
            assert [p["kind"] for p in sent] == ["notification", "notification", "close"]
            client.portal.call(ctx.push_delivery.deliver, replace(notice, body="Edited"))
            assert len(sent) == 3


def test_a_notice_for_an_excluded_repo_is_never_pushed(tmp_path: Path) -> None:
    import asyncio

    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from tests.web_fakes import wait_until

    sent: list[dict[str, Any]] = []
    app, factory = _replayed_app(tmp_path, sent, repo_scope=RemoteRepoScope(frozenset({"secret"})))
    token = app.state.web.sessions.create("phone")
    with TestClient(app) as client:
        _enroll(client, token, "https://fcm.googleapis.com/fcm/send/phone")
        wait_until(lambda: len(factory.made) == 1)
        source = factory.only
        source.on_update()  # Baseline replay: nothing announced.
        source.user_notifications["hidden"] = replace(NOTICE, key="hidden", prefix="secret")
        source.on_update()
        source.user_notifications["shown"] = replace(NOTICE, key="shown", prefix="alpha")
        source.on_update()
        wait_until(lambda: len(sent) == 1)
        client.portal.call(asyncio.sleep, 0.1)
    assert [payload["tag"] for payload in sent] == ["shown"]


def test_a_failed_delivery_does_not_end_web_push(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio
    import sqlite3

    from tests.web_fakes import wait_until

    sent: list[dict[str, Any]] = []
    app, factory = _replayed_app(tmp_path, sent)
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    with TestClient(app) as client:
        _enroll(client, token, "https://fcm.googleapis.com/fcm/send/phone")
        wait_until(lambda: len(factory.made) == 1)
        source = factory.only
        source.on_update()  # Baseline replay: nothing announced.
        store = ctx.push_subscriptions
        active = store.active
        raised: list[Exception] = []

        def flaky(now):  # type: ignore[no-untyped-def]
            if not raised:
                raised.append(sqlite3.OperationalError("database is locked"))
                raise raised[0]
            return active(now)

        store.active = flaky
        source.user_notifications["first"] = replace(NOTICE, key="first", prefix="alpha")
        source.on_update()
        wait_until(lambda: bool(raised))
        client.portal.call(asyncio.sleep, 0.1)
        source.user_notifications["second"] = replace(NOTICE, key="second", prefix="alpha")
        source.on_update()
        wait_until(lambda: len(sent) == 1)
    assert [payload["tag"] for payload in sent] == ["second"]
    assert "Could not deliver" in caplog.text
    assert "fcm.googleapis.com" not in caplog.text
