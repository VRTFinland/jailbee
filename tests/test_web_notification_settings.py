"""Notification preferences through the authenticated per-login HTTP seam."""

from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.web_fakes import FakeSourceFactory, pin_sequence


def test_notification_settings_persist_per_login_across_app_restarts() -> None:
    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(snapshot_source=FakeSourceFactory(), engine=engine, pin=pin)
    with TestClient(create_app(deps)) as client:
        first = client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()["token"]
        second = client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()[
            "token"
        ]
        headers = {"Authorization": f"Bearer {first}"}
        defaults = client.get("/api/session/notifications", headers=headers)
        assert defaults.status_code == 200
        assert defaults.json() == {
            "browser_enabled": False,
            "enabled_types": ["waiting", "questions", "child", "action_failed", "agent"],
            "toast_types": ["questions", "waiting", "action_failed", "agent"],
        }
        saved = client.put(
            "/api/session/notifications",
            headers=headers,
            json={
                "browser_enabled": True,
                "enabled_types": ["questions", "action_succeeded"],
                "toast_types": ["child", "cache_cooling"],
            },
        )
        assert saved.status_code == 200
        assert saved.json()["browser_enabled"] is True
        assert saved.json()["toast_types"] == ["child", "cache_cooling"]
        assert (
            client.put(
                "/api/session/notifications",
                headers=headers,
                json={"toast_types": ["unknown"]},
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/session/notifications", headers={"Authorization": f"Bearer {second}"}
            ).json()
            == defaults.json()
        )
    with TestClient(create_app(deps)) as restarted:
        assert restarted.get("/api/session/notifications", headers=headers).json() == saved.json()
        assert restarted.get("/api/session/notifications").status_code == 401
        assert (
            restarted.put(
                "/api/session/notifications",
                headers=headers,
                json={"browser_enabled": True, "enabled_types": ["unknown"]},
            ).status_code
            == 422
        )
        restarted.post("/api/logout", headers=headers)
        assert restarted.get("/api/session/notifications", headers=headers).status_code == 401


def test_legacy_stored_settings_default_toast_types() -> None:
    from sqlalchemy import insert

    from jailbee.db.models import WebNotificationSettingsRow

    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    app = create_app(WebDeps(snapshot_source=FakeSourceFactory(), engine=engine, pin=pin))
    with TestClient(app) as client:
        token = client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()["token"]
        session_id = app.state.web.sessions.validate(token).id
        with engine.begin() as conn:
            conn.execute(
                insert(WebNotificationSettingsRow).values(
                    session_id=session_id,
                    settings_json='{"browser_enabled":true,"enabled_types":["child"]}',
                )
            )
        prefs = client.get(
            "/api/session/notifications", headers={"Authorization": f"Bearer {token}"}
        )
        assert prefs.json()["enabled_types"] == ["child"]
        assert prefs.json()["toast_types"] == ["questions", "waiting", "action_failed", "agent"]


def test_revoked_login_preferences_are_not_inherited_by_a_later_device() -> None:
    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(snapshot_source=FakeSourceFactory(), engine=engine, pin=pin)
    with TestClient(create_app(deps)) as client:
        token = client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": []},
        )
        client.app.state.web.sessions.revoke(token)
        new = client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()["token"]
        prefs = client.get("/api/session/notifications", headers={"Authorization": f"Bearer {new}"})
        assert prefs.json()["browser_enabled"] is False
        assert "waiting" in prefs.json()["enabled_types"]


def test_notification_settings_require_a_stored_login_when_auth_is_disabled() -> None:
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
    )
    with TestClient(create_app(deps), base_url="http://localhost") as client:
        assert client.get("/api/session/notifications").status_code == 409
        assert (
            client.put(
                "/api/session/notifications", json={"browser_enabled": True, "enabled_types": []}
            ).status_code
            == 409
        )


def test_logout_clears_the_login_preferences() -> None:
    from jailbee.web.notification_settings import NotificationSettings

    pin = PinHolder(generate=pin_sequence())
    app = create_app(WebDeps(snapshot_source=FakeSourceFactory(), engine=get_engine(), pin=pin))
    ctx = app.state.web
    token = ctx.sessions.create("phone")
    session_id = ctx.sessions.validate(token).id
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        client.put(
            "/api/session/notifications",
            headers=headers,
            json={"browser_enabled": True, "enabled_types": ["child"]},
        )
        assert ctx.notification_settings.get(session_id).enabled_types == ["child"]
        assert client.post("/api/logout", headers=headers).status_code == 200
    assert ctx.notification_settings.get(session_id) == NotificationSettings()
