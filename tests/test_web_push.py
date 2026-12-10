"""Push delivery through authenticated HTTP and the shared state-service feed.

Every test forbids provider network access; delivery uses an injected transport.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder, token_hash
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence


@pytest.fixture(autouse=True)
def no_provider_network(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests.sessions

    def denied(*args: object, **kwargs: object) -> None:
        pytest.fail("Push tests must never contact a provider")

    monkeypatch.setattr(requests.sessions.Session, "send", denied)


def test_vapid_key_is_private_stable_and_authenticated(tmp_path: Path) -> None:
    key = tmp_path / "config" / "web-push-vapid.pem"
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        push_key_path=key,
    )
    app = create_app(deps)
    with TestClient(app) as client:
        assert client.get("/api/push/key").status_code == 401
        assert not key.exists()
        token = app.state.web.sessions.create("phone")
        headers = {"Authorization": f"Bearer {token}"}
        response = client.get("/api/push/key", headers=headers)
        assert response.status_code == 200
        public = response.json()["public_key"]
        assert len(base64.urlsafe_b64decode(public + "==")) == 65
        assert key.stat().st_mode & 0o777 == 0o600
        private = key.read_bytes()
        assert "PRIVATE" not in response.text
        assert client.get("/api/push/key", headers=headers).json() == response.json()
        assert key.read_bytes() == private
        assert response.headers["Cache-Control"] == "no-store"
    with TestClient(create_app(deps)) as client:
        assert client.get("/api/push/key", headers=headers).json()["public_key"] == public


def subscription(endpoint: str = "https://fcm.googleapis.com/fcm/send/test") -> dict[str, object]:
    # Real P-256 point, generated locally; no push enrollment occurs.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    point = (
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    )
    return {
        "endpoint": endpoint,
        "expirationTime": None,
        "keys": {
            "p256dh": base64.urlsafe_b64encode(point).rstrip(b"=").decode(),
            "auth": "AAAAAAAAAAAAAAAAAAAAAA",
        },
    }


def test_subscriptions_persist_per_login_and_delete_only_this_login(tmp_path: Path) -> None:
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        push_key_path=tmp_path / "key",
    )
    app = create_app(deps)
    one = app.state.web.sessions.create("one")
    two = app.state.web.sessions.create("two")
    headers = {"Authorization": f"Bearer {one}"}
    other = {"Authorization": f"Bearer {two}"}
    with TestClient(app) as client:
        assert client.put("/api/push/subscription", json=subscription()).status_code == 401
        assert (
            client.put("/api/push/subscription", json=subscription(), headers=headers).status_code
            == 200
        )
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": True}
        assert client.get("/api/push/subscription", headers=other).json() == {"subscribed": False}
    with TestClient(create_app(deps)) as client:
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": True}
        assert client.delete("/api/push/subscription", headers=other).status_code == 200
        assert client.get("/api/push/subscription", headers=headers).json() == {"subscribed": True}
        assert client.delete("/api/push/subscription", headers=headers).json() == {
            "subscribed": False
        }


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/send/a",
        "https://fcm.googleapis.com:8443/send/a",
        "https://user:secret@fcm.googleapis.com/send/a",
        "https://127.0.0.1/a",
        "https://fcm.googleapis.com.evil.example/a",
        "https://localhost/a",
        "https://example.com/a",
        "https://fcm.googleapis.com/a#fragment",
    ],
)
def test_untrusted_push_endpoints_are_rejected(tmp_path: Path, endpoint: str) -> None:
    app = create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            pin=PinHolder(generate=pin_sequence()),
            push_key_path=tmp_path / "key",
        )
    )
    token = app.state.web.sessions.create("phone")
    with TestClient(app) as client:
        response = client.put(
            "/api/push/subscription",
            json=subscription(endpoint),
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 422


def test_anonymous_device_cannot_enroll(tmp_path: Path) -> None:
    app = create_app(
        WebDeps(
            snapshot_source=FakeSourceFactory(),
            engine=get_engine(),
            pin=PinHolder(generate=pin_sequence()),
            auth_enabled=False,
            push_key_path=tmp_path / "key",
        )
    )
    with TestClient(app, base_url="http://localhost") as client:
        assert client.put("/api/push/subscription", json=subscription()).status_code == 403


def test_push_delivers_without_tabs_and_filters_replay_settings_and_visibility(
    tmp_path: Path,
) -> None:
    import asyncio
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.protocol import PROTOCOL_VERSION
    from tests.web_fakes import START, snapshot, wait_until

    sent: list[tuple[object, dict[str, object]]] = []
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    notice = UserNotification(
        "waiting:s",
        "waiting",
        "alpha-one",
        "s",
        "Needs input",
        "Please help",
        START,
        prefix="alpha",
        agent="claude",
    )
    # Replay includes old unresolved history: it is the baseline, not a new event.
    original = factory.__class__.__call__

    class HistoryFactory(FakeSourceFactory):
        def __call__(self, callback):
            source = original(self, callback)
            source.notification_generation = None
            return source

    factory = HistoryFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        clock=FakeClock(),
        pin=PinHolder(generate=pin_sequence()),
        push_key_path=tmp_path / "key",
        push_send=lambda sub, payload, keys, headers: sent.append((sub, payload)),
    )
    app = create_app(deps)
    token = app.state.web.sessions.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        client.put("/api/push/subscription", headers=headers, json=subscription())
        wait_until(lambda: len(factory.made) == 1)
        assert factory.only.started and not factory.only.closed
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": ["waiting"]},
        )
        factory.only.on_update()  # Actions synced but Notifications replay has not arrived.
        client.portal.call(asyncio.sleep, 0.1)
        factory.only.user_notifications[notice.key] = notice
        factory.only.notification_generation = 1
        factory.only.on_update()
        client.portal.call(asyncio.sleep, 0.1)
        assert sent == []
        updated = replace(
            notice, title="Needs Bash permission", created_at=START + timedelta(seconds=1)
        )
        factory.only.user_notifications[notice.key] = updated
        factory.only.on_update()
        wait_until(lambda: len(sent) == 1)
        assert len(str(sent[0][1].pop("dismiss"))) == 64
        assert sent[0][1] == {
            "kind": "notification",
            "tag": "waiting:s",
            "title": "Needs Bash permission",
            "created_at": updated.created_at.isoformat(),
            "body": "Please help",
            "url": "./#/repos/alpha/sessions/claude/s",
        }
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": token})
            ws.receive_json()
            ws.send_json(
                {"type": "notification_visibility", "v": PROTOCOL_VERSION, "visible": True}
            )
            # Messages are handled in order: this reply means visibility is in.
            ws.send_json({"type": "get_card_settings", "v": PROTOCOL_VERSION})
            while ws.receive_json()["type"] not in ("card_settings", "card_settings_error"):
                pass
            factory.only.user_notifications[notice.key] = replace(
                updated, title="Visible: do not push"
            )
            factory.only.on_update()
            client.portal.call(asyncio.sleep, 0.1)
        assert len(sent) == 1
        attempts = iter(range(1000))

        def pushed_once_the_tab_is_gone() -> bool:
            # Each change is delivered once: keep changing until the closed
            # tab's presence is gone and a push goes out.
            title = f"Hidden: push again {next(attempts)}"
            factory.only.user_notifications[notice.key] = replace(updated, title=title)
            factory.only.on_update()
            client.portal.call(asyncio.sleep, 0.05)
            return len(sent) == 2

        wait_until(pushed_once_the_tab_is_gone)
        factory.only.user_notifications["success"] = replace(
            notice, key="success", type="action_succeeded"
        )
        factory.only.on_update()
        client.portal.call(asyncio.sleep, 0.1)
        assert len(sent) == 2
        client.put("/api/session/notifications", headers=headers, json={"browser_enabled": False})
        factory.only.user_notifications[notice.key] = replace(updated, title="Disabled: no push")
        factory.only.on_update()
        client.portal.call(asyncio.sleep, 0.1)
        assert len(sent) == 2, [payload["title"] for _, payload in sent]
    assert factory.only.closed


def test_transport_encrypts_and_never_follows_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import requests

    from jailbee.web.push_keys import VapidKeys
    from jailbee.web.push_subscriptions import PushSubscription
    from jailbee.web.push_transport import PushDeliveryError, send_push

    captured = []

    def local_response(self, request, **kwargs):
        captured.append((request, kwargs))
        response = requests.Response()
        response.status_code = 307
        response.headers["Location"] = "http://127.0.0.1/private"
        response._content = b"redirect"
        response.request = request
        return response

    monkeypatch.setattr(requests.Session, "send", local_response)
    value = PushSubscription.model_validate(subscription())
    with pytest.raises(PushDeliveryError) as error:
        send_push(
            value,
            {"title": "private message"},
            VapidKeys(tmp_path / "key"),
            {"Topic": "opaque-topic", "Urgency": "high"},
        )
    assert error.value.status == 307
    assert len(captured) == 1
    request, options = captured[0]
    assert options["allow_redirects"] is False
    assert options["timeout"] == 10
    assert request.headers["Topic"] == "opaque-topic"
    assert request.headers["Urgency"] == "high"
    assert request.headers["Content-Encoding"] == "aes128gcm"
    assert b"private message" not in request.body
    assert request.headers["Authorization"].startswith("vapid ")


def _payload_url(**changes: object) -> str:
    from dataclasses import replace

    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.push_delivery import notification_payload
    from tests.web_fakes import START

    notice = UserNotification(
        '["agent","x"]', "waiting", "alpha-one", None, "T", None, START, prefix="alpha"
    )
    return str(notification_payload(replace(notice, **changes))["url"])


def test_one_shot_push_urls_carry_their_notice_key_for_the_app_to_resolve() -> None:
    key = "%5B%22agent%22%2C%22x%22%5D"
    assert _payload_url(type="agent", session="s", agent="claude").endswith(
        f"/#/repos/alpha/sessions/claude/s?notice={key}"
    )
    assert _payload_url(type="child").endswith(f"/#/containers/alpha-one?notice={key}")
    assert _payload_url(type="action_failed").endswith(f"/#/containers/alpha-one?notice={key}")
    assert _payload_url(type="waiting", session="s", agent="claude").endswith(
        "/#/repos/alpha/sessions/claude/s"
    )
    assert _payload_url(type="questions", session="s", agent="claude").endswith("?answers=1")


def test_a_repo_free_action_notice_clicks_through_to_the_dashboard_root() -> None:
    url = _payload_url(type="action_succeeded", container="", prefix="")
    assert url.split("?")[0].endswith("/#/")
    assert "containers" not in url


def test_push_urls_are_relative_to_the_worker_scope_for_sub_path_proxies() -> None:
    for changes in (
        {"type": "waiting", "session": "s", "agent": "claude"},
        {"type": "child"},
        {"type": "action_failed", "container": ""},
    ):
        assert _payload_url(**changes).startswith("./#/")


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644])
def test_a_vapid_key_others_can_read_is_refused_and_never_signs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int
) -> None:
    import requests

    from jailbee.web.push_keys import VapidKeys
    from jailbee.web.push_subscriptions import PushSubscription
    from jailbee.web.push_transport import send_push

    keys = VapidKeys(tmp_path / "key")
    keys.public_key()  # a valid, private key
    keys.path.chmod(mode)
    sent: list[object] = []
    monkeypatch.setattr(requests.Session, "send", lambda self, request, **kw: sent.append(request))
    with pytest.raises(ValueError, match="private"):
        keys.public_key()
    with pytest.raises(ValueError, match="private"):
        send_push(PushSubscription.model_validate(subscription()), {"title": "t"}, keys)
    assert sent == []


def _lock_push_rig(
    tmp_path: Path,
) -> tuple[Any, list[tuple[str, dict[str, object]]], dict[str, str], Any]:
    """Four push-enrolled sessions: locked (Lock now), idle (idle-locked),
    open (a lock, unlocked) and plain (no lock); and a notice to deliver."""
    from datetime import timedelta

    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.notification_settings import NotificationSettings
    from jailbee.web.push_subscriptions import PushSubscription
    from tests.web_fakes import START

    sent: list[tuple[str, dict[str, object]]] = []
    clock = FakeClock()
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        clock=clock,
        pin=PinHolder(generate=pin_sequence()),
        push_key_path=tmp_path / "key",
        push_send=lambda sub, payload, keys, headers: sent.append((sub.endpoint, payload)),
    )
    ctx = create_app(deps).state.web
    tokens = {name: ctx.sessions.create(name) for name in ("locked", "idle", "open", "plain")}
    ctx.session_lock.configure(tokens["locked"], "2468")
    ctx.session_lock.lock_now(tokens["locked"])
    ctx.session_lock.configure(tokens["idle"], "2468", idle_seconds=60)
    ctx.session_lock.configure(tokens["open"], "2468")
    clock.advance(timedelta(seconds=120))
    ctx.session_lock.touch(tokens["open"])
    for name, token in tokens.items():
        row = ctx.sessions.validate(token)
        assert row is not None
        ctx.push_subscriptions.put(
            row.id,
            PushSubscription.model_validate(
                subscription(f"https://fcm.googleapis.com/fcm/send/{name}")
            ),
        )
        ctx.notification_settings.put(
            row.id, NotificationSettings(browser_enabled=True, enabled_types=["waiting"])
        )
    notice = UserNotification(
        "waiting:s",
        "waiting",
        "alpha-one",
        "s",
        "Needs input",
        "Secret body",
        START,
        prefix="alpha",
        agent="claude",
    )

    return ctx, sent, tokens, notice


def test_a_locked_session_gets_a_content_free_push_and_others_the_normal_one(
    tmp_path: Path,
) -> None:
    import asyncio

    ctx, sent, _tokens, notice = _lock_push_rig(tmp_path)

    asyncio.run(ctx.push_delivery.deliver(notice))

    by_name = {endpoint.rsplit("/", 1)[1]: payload for endpoint, payload in sent}
    for name in ("locked", "idle"):
        tag = by_name[name]["tag"]
        assert len(str(by_name[name].pop("dismiss"))) == 64
        assert by_name[name] == {
            "kind": "notification",
            "tag": tag,
            "title": "JailBee: new notification",
            "body": "",
            "url": "./#/",
        }, f"{name} must get the content-free push"
        assert tag != "waiting:s"
        for secret in ("alpha", "claude", "waiting", ":s"):
            assert secret not in str(tag), "the locked tag leaks no key part"
    assert by_name["locked"]["tag"] == by_name["idle"]["tag"], "stable for the same key"
    assert by_name["open"]["tag"] == "waiting:s", "the normal payload keeps its tag"
    for name in ("open", "plain"):
        assert by_name[name]["title"] == "Needs input"
        assert by_name[name]["body"] == "Secret body"
        assert by_name[name]["url"] == "./#/repos/alpha/sessions/claude/s"
    assert len(sent) == 4


def test_locked_cooling_push_has_only_expiry_metadata(tmp_path: Path) -> None:
    import asyncio
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.web.notification_settings import NotificationSettings

    ctx, sent, _tokens, notice = _lock_push_rig(tmp_path)
    expiry = notice.created_at + timedelta(minutes=5)
    cooling = replace(notice, type="cache_cooling", stale_after=expiry)
    for token in _tokens.values():
        session = ctx.sessions.validate(token)
        assert session is not None
        ctx.notification_settings.put(
            session.id, NotificationSettings(browser_enabled=True, enabled_types=["cache_cooling"])
        )
    asyncio.run(ctx.push_delivery.deliver(cooling))
    locked = next(p for endpoint, p in sent if endpoint.endswith("/locked"))
    assert locked["stale_after"] == 1795262700000
    assert "created_at" not in locked
    assert "type" not in locked
    assert locked["title"] == "JailBee: new notification"


def test_a_locked_device_that_was_visible_when_it_locked_still_gets_the_push(
    tmp_path: Path,
) -> None:
    """Visibility reported before the lock is stale: the locked screen shows
    nothing, so the content-free push goes out regardless."""
    import asyncio

    ctx, sent, tokens, notice = _lock_push_rig(tmp_path)
    for token in tokens.values():
        row = ctx.sessions.validate(token)
        assert row is not None
        ctx.push_delivery.set_visible(object(), row.id, True, login=token_hash(token))

    asyncio.run(ctx.push_delivery.deliver(notice))

    by_name = {endpoint.rsplit("/", 1)[1]: payload for endpoint, payload in sent}
    assert sorted(by_name) == ["idle", "locked"], "visible unlocked devices are skipped"
    for name in ("locked", "idle"):
        assert by_name[name]["body"] == ""
        assert by_name[name]["title"] == "JailBee: new notification"


def test_a_close_also_names_the_opaque_tag_so_a_locked_push_is_closed(tmp_path: Path) -> None:
    """A notification pushed while locked carries the opaque tag; the later close
    must match it as well as the raw tag of one pushed while unlocked."""
    import asyncio
    from dataclasses import replace

    ctx, sent, _tokens, notice = _lock_push_rig(tmp_path)
    asyncio.run(ctx.push_delivery.deliver(notice))
    shown_tag = next(p["tag"] for e, p in sent if e.endswith("/locked"))
    sent.clear()

    asyncio.run(ctx.push_delivery.deliver(replace(notice, resolved=True)))

    closes = {e.rsplit("/", 1)[1]: p for e, p in sent}
    assert closes["locked"]["kind"] == "close"
    assert shown_tag in {closes["locked"]["tag"], *closes["locked"].get("also", [])}
    assert "waiting:s" in {closes["plain"]["tag"], *closes["plain"].get("also", [])}


def test_notification_and_close_share_private_topic_and_high_urgency(tmp_path: Path) -> None:
    import asyncio
    import re
    from dataclasses import replace

    ctx, _sent, _tokens, notice = _lock_push_rig(tmp_path)
    messages = []
    ctx.push_delivery.send = lambda sub, payload, keys, headers: messages.append(
        (sub.endpoint, payload, headers)
    )
    asyncio.run(ctx.push_delivery.deliver(notice))
    asyncio.run(ctx.push_delivery.deliver(replace(notice, resolved=True)))
    assert len(messages) == 8
    for endpoint in {m[0] for m in messages}:
        pair = [m for m in messages if m[0] == endpoint]
        assert [m[1]["kind"] for m in pair] == ["notification", "close"]
        assert all("Topic" in m[2] and "Urgency" in m[2] for m in pair)
        topic = pair[0][2]["Topic"]
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", topic)
        assert notice.key not in topic
        assert pair[1][2]["Topic"] == topic
        assert all(m[2]["Urgency"] == "high" for m in pair)

    original_topic = messages[0][2]["Topic"]
    messages.clear()
    asyncio.run(ctx.push_delivery.deliver(replace(notice, key="another-notice")))
    assert len(messages) == 4
    assert all(m[2]["Topic"] != original_topic for m in messages)


def test_push_topic_depends_on_vapid_identity_and_is_separate_from_locked_tag(
    tmp_path: Path,
) -> None:
    import asyncio
    import base64

    def locked_delivery(key_home: Path) -> tuple[str, str, str]:
        ctx, _sent, _tokens, notice = _lock_push_rig(key_home)
        deliveries = []
        ctx.push_delivery.send = lambda sub, payload, keys, headers: deliveries.append(
            (sub.endpoint, payload, headers)
        )
        asyncio.run(ctx.push_delivery.deliver(notice))
        locked = [(p, h) for endpoint, p, h in deliveries if endpoint.endswith("/locked")]
        assert len(locked) == 1
        payload, headers = locked[0]
        return notice.key, headers["Topic"], payload["tag"]

    key, topic, locked_tag = locked_delivery(tmp_path / "first")
    other_key, other_topic, _ = locked_delivery(tmp_path / "second")
    assert key == other_key
    assert topic != other_topic
    assert not base64.urlsafe_b64decode(topic).hex().startswith(locked_tag)


def test_close_reaches_device_after_unacknowledged_send(tmp_path: Path) -> None:
    import asyncio
    from dataclasses import replace

    from jailbee.web.push_transport import PushDeliveryError

    ctx, _sent, _tokens, notice = _lock_push_rig(tmp_path)
    messages = []

    def send(sub, payload, keys, headers):
        messages.append((sub.endpoint, payload["kind"]))
        if payload["kind"] == "notification":
            raise PushDeliveryError()  # Provider may have queued the request.

    ctx.push_delivery.send = send
    asyncio.run(ctx.push_delivery.deliver(notice))
    asyncio.run(ctx.push_delivery.deliver(replace(notice, resolved=True)))
    endpoints = {endpoint for endpoint, kind in messages if kind == "notification"}
    assert len(endpoints) == 4
    assert {endpoint for endpoint, kind in messages if kind == "close"} == endpoints
