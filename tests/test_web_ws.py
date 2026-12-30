"""`/api/ws`: auth handshake, snapshot delivery and the state-service lifecycle.

Through the WebSocket seam (`TestClient.websocket_connect`) with a fake
snapshot source standing in for `StateClient`.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    commands_disabled_web_config,
    pin_sequence,
    snapshot,
    wait_until,
)


def make_client(factory: FakeSourceFactory, *, grace: float = 60.0) -> tuple[TestClient, str]:
    """A started client (one event loop for the whole test) and a session token."""
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        grace_seconds=grace,
    )
    client = TestClient(create_app(deps))
    client.__enter__()
    body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
    token: str = client.post("/api/auth", json=body).json()["token"]
    return client, token


@pytest.fixture
def factory() -> FakeSourceFactory:
    return FakeSourceFactory()


@pytest.fixture
def started(factory: FakeSourceFactory) -> Iterator[tuple[TestClient, str]]:
    client, token = make_client(factory)
    yield client, token
    client.__exit__(None, None, None)


def auth(token: str, v: int = PROTOCOL_VERSION) -> str:
    return json.dumps({"type": "auth", "v": v, "token": token})


def test_hello_build_id_tracks_entry_point(tmp_path, factory: FakeSourceFactory) -> None:
    from hashlib import sha256

    index = tmp_path / "index.html"
    index.write_text("first")
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        static_dir=tmp_path,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "test"}
        ).json()["token"]
        for content in ("first", "second"):
            index.write_text(content)
            with client.websocket_connect("/api/ws") as ws:
                ws.send_text(auth(token))
                assert ws.receive_json()["build_id"] == sha256(content.encode()).hexdigest()


def test_hello_names_the_device(started: tuple[TestClient, str]) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        assert ws.receive_json() == {
            "type": "hello",
            "v": PROTOCOL_VERSION,
            "device_name": "boox",
            "build_id": None,
            "view_timeout_seconds": 70,
            "uploads": {
                "enabled": True,
                "max_file_mib": 500,
                "max_files": 10,
                "max_request_mib": 1024,
            },
        }


@pytest.mark.parametrize(
    ("first", "code"),
    [
        (auth("not-a-token"), 4001),
        ("not json", 4400),
        (json.dumps({"type": "subscribe", "v": PROTOCOL_VERSION}), 4400),
    ],
)
def test_socket_without_a_valid_login_is_closed(
    started: tuple[TestClient, str], factory: FakeSourceFactory, first: str, code: int
) -> None:
    client, _ = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(first)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == code
    assert factory.made == [], "an unauthenticated socket never opens the state service"


def test_an_older_browser_app_is_told_to_reload(started: tuple[TestClient, str]) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token, v=PROTOCOL_VERSION + 1))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4002


def test_front_page_arrives_on_every_snapshot(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()  # hello

        factory.only.push(snapshot("alpha-one", "alpha-two", seq=1))
        first = ws.receive_json()
        factory.only.push(snapshot("alpha-two", seq=2))
        second = ws.receive_json()

    assert first["type"] == "front_page"
    assert first["v"] == PROTOCOL_VERSION
    assert [c["name"] for c in first["view"]["repos"][0]["containers"]] == [
        "alpha-one",
        "alpha-two",
    ]
    assert [c["name"] for c in second["view"]["repos"][0]["containers"]] == ["alpha-two"]


def test_settings_change_repushes_front_page(started, factory: FakeSourceFactory) -> None:
    from tests.test_web_ws_lock import Reader

    def names(page):
        view = page["view"]
        return (
            [column["name"] for column in view["columns"]],
            [row["name"] for row in view["repos"][0]["containers"]],
        )

    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        reader = Reader(ws)
        ws.send_text(auth(token))
        assert reader.next_type() == "hello"
        factory.only.push(snapshot("alpha-zulu", "alpha-able", seq=1))
        first = reader.next()
        assert first["type"] == "front_page"
        initial_columns, initial_rows = names(first)
        assert initial_columns == [
            "name",
            "state",
            "network",
            "mounts",
            "mem_used",
            "mem_pct",
            "cpu",
            "agent_compact",
            "wt",
            "sync",
            "conflict",
            "pr",
            "outbox",
            "inbox",
        ]
        assert initial_rows == ["alpha-zulu", "alpha-able"]
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["name"],
                "sort_field": "name",
                "sort_desc": False,
            }
        )
        assert reader.next_type() == "view_settings"
        page = reader.next()
        assert page["type"] == "front_page"
        assert page["view"]["seq"] == first["view"]["seq"]
        assert names(page) == (["name"], ["alpha-able", "alpha-zulu"])


def test_a_late_browser_gets_the_current_page_at_once() -> None:
    factory = FakeSourceFactory(initial=snapshot("alpha-one", seq=7))
    client, token = make_client(factory)
    try:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(auth(token))
            ws.receive_json()  # hello
            page = ws.receive_json()
        assert page["view"]["seq"] == 7
        assert len(page["view"]["repos"][0]["containers"][0]["card"]["history"]) == 1
        factory.push(snapshot("alpha-one", seq=8))
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(auth(token))
            ws.receive_json()
            page = ws.receive_json()
        assert len(page["view"]["repos"][0]["containers"][0]["card"]["history"]) == 1
    finally:
        client.__exit__(None, None, None)


def test_state_service_trouble_is_reported(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()  # hello
        source = factory.only
        source.push(snapshot("alpha-one"))
        assert ws.receive_json()["view"]["stale"] is False
        source.fail_gather("boom")
        status, page = ws.receive_json(), ws.receive_json()

    assert status == {
        "type": "status",
        "v": PROTOCOL_VERSION,
        "message": "refresh failed: boom",
    }
    # The page says it too: what it shows is only retained.
    assert page["type"] == "front_page"
    assert (page["view"]["stale"], page["view"]["stale_reason"]) == (True, "refresh failed: boom")


def test_trouble_that_comes_during_a_push_is_still_told_before_the_stale_page(
    started: tuple[TestClient, str], factory: FakeSourceFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()  # hello
        source = factory.only
        source.push(snapshot("alpha-one"))
        assert ws.receive_json()["view"]["stale"] is False

        def status_just_before_the_trouble() -> str | None:
            answer, source._status = source._status, "refresh failed: boom"
            return answer

        monkeypatch.setattr(source, "status", status_just_before_the_trouble)
        source.push(snapshot("alpha-one", "alpha-two", seq=2))
        first = ws.receive_json()
        assert (first["type"], first["view"]["stale"]) == ("front_page", False)
        source._wake()
        assert [ws.receive_json()["type"] for _ in range(2)] == ["status", "front_page"]


def test_state_service_opens_with_the_first_browser_only(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    assert factory.made == [], "no browser, no state-service connection"

    with client.websocket_connect("/api/ws") as one:
        one.send_text(auth(token))
        one.receive_json()
        assert factory.only.started
        with client.websocket_connect("/api/ws") as two:
            two.send_text(auth(token))
            two.receive_json()
        # The first browser is still there.
        assert not factory.only.closed

    assert len(factory.made) == 1


def test_state_service_closes_after_the_grace_period() -> None:
    factory = FakeSourceFactory()
    client, token = make_client(factory, grace=0.05)
    try:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(auth(token))
            ws.receive_json()
        wait_until(lambda: factory.only.closed)

        # The next browser opens a fresh connection.
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(auth(token))
            ws.receive_json()
        assert len(factory.made) == 2
        assert factory.made[1].started and not factory.made[1].closed
    finally:
        client.__exit__(None, None, None)


def test_a_reload_within_the_grace_period_keeps_the_connection(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    for _ in range(2):
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(auth(token))
            ws.receive_json()

    assert len(factory.made) == 1
    assert not factory.only.closed


def test_server_shutdown_closes_the_connection(factory: FakeSourceFactory) -> None:
    client, token = make_client(factory)
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()
    client.__exit__(None, None, None)

    assert factory.only.closed


PANEL_FIELDS = [
    "agent",
    "agent_timeline",
    "tokens",
    "context",
    "cpu",
    "memory",
    "git",
    "pr",
    "inbox",
    "warnings",
    "network",
    "metadata",
]
"""Every name a stored panel selection may hold; dropping one would reset saved choices."""


def _panel_exchange(ws: Any, message: dict[str, Any]) -> dict[str, Any]:
    ws.send_json({"v": PROTOCOL_VERSION, **message})
    reply: dict[str, Any] = ws.receive_json()
    assert reply["type"] == "card_settings"
    return reply


def _open(ws: Any, token: str) -> None:
    ws.send_text(auth(token))
    ws.receive_json()


def _store_web_prefs(card: str | None, popup: str | None, seen: str | None, sync: str | None):
    with get_engine().begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO view_prefs (frontend, card_fields, popup_fields, seen_card_fields, "
            "card_sync) VALUES (?, ?, ?, ?, ?)",
            ("web", card, popup, seen, sync),
        )


def _stored_web_prefs() -> tuple[Any, ...]:
    with get_engine().begin() as conn:
        return tuple(
            conn.exec_driver_sql(
                "SELECT card_fields, popup_fields, seen_card_fields, card_sync "
                "FROM view_prefs WHERE frontend = 'web'"
            ).one()
        )


def test_panel_settings_default_and_round_trip(started: tuple[TestClient, str]) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        default = _panel_exchange(ws, {"type": "get_card_settings"})
        assert default["popup"] is None
        assert [f["name"] for f in default["fields"]] == PANEL_FIELDS
        assert default["fields"][1] == {
            "name": "agent_timeline",
            "label": "Agent timeline",
            "popup_default": True,
        }
        # Nothing about the card is on the wire.
        assert set(default) == {"type", "v", "request_id", "fields", "popup"}
        saved = _panel_exchange(
            ws, {"type": "set_card_settings", "request_id": "r1", "popup": ["metadata", "cpu"]}
        )
        assert saved["request_id"] == "r1"
        assert saved["popup"] == ["cpu", "metadata"]
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        assert _panel_exchange(ws, {"type": "get_card_settings"})["popup"] == ["cpu", "metadata"]


@pytest.mark.parametrize(
    "old_field", [{"card": None}, {"card": ["cpu"]}, {"sync": "host"}, {"sync": None}]
)
def test_panel_settings_reject_retired_card_choices(old_field: dict[str, Any]) -> None:
    from pydantic import ValidationError

    from jailbee.web.protocol import SetCardSettings

    base = {"type": "set_card_settings", "v": PROTOCOL_VERSION, "popup": ["cpu"]}
    assert SetCardSettings.model_validate(base).popup == ["cpu"]
    with pytest.raises(ValidationError):
        SetCardSettings.model_validate({**base, **old_field})


@pytest.mark.parametrize(
    ("popup", "seen", "resolved"),
    [
        # Saved before seen tracking: the fields added since then appear once.
        ('["cpu"]', None, ["agent_timeline", "tokens", "context", "cpu"]),
        # An unreadable or unknown vocabulary counts as that legacy one.
        ('["cpu"]', '["gone"]', ["agent_timeline", "tokens", "context", "cpu"]),
        # A partial vocabulary: only what it does not name takes its default.
        (
            '["cpu"]',
            '["agent", "agent_timeline", "tokens", "context", "cpu", "memory", "git", "pr"]',
            ["cpu", "inbox", "warnings", "network", "metadata"],
        ),
        ('["cpu"]', json.dumps(PANEL_FIELDS), ["cpu"]),
        ("[]", json.dumps(PANEL_FIELDS), []),
        # No panel selection means the defaults, whatever the card had stored.
        (None, None, None),
        (None, json.dumps(PANEL_FIELDS), None),
        ('["cpu", "gone"]', json.dumps(PANEL_FIELDS), None),
    ],
)
def test_stored_panel_choices_survive_an_upgrade_and_an_unchanged_save(
    started: tuple[TestClient, str],
    popup: str | None,
    seen: str | None,
    resolved: list[str] | None,
) -> None:
    client, token = started
    # A card that hid agent, warnings and network and counted against the host branch.
    _store_web_prefs('["cpu", "memory"]', popup, seen, "host")
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        assert _panel_exchange(ws, {"type": "get_card_settings"})["popup"] == resolved
        # Reading changes nothing.
        assert _stored_web_prefs() == ('["cpu", "memory"]', popup, seen, "host")
        saved = _panel_exchange(ws, {"type": "set_card_settings", "popup": resolved})
        assert saved["popup"] == resolved
        assert _panel_exchange(ws, {"type": "get_card_settings"})["popup"] == resolved
    card, stored, stored_seen, sync = _stored_web_prefs()
    # The retired card choices are left alone, for a downgrade.
    assert (card, sync) == ('["cpu", "memory"]', "host")
    assert (json.loads(stored) if stored is not None else None) == resolved
    assert json.loads(stored_seen) == PANEL_FIELDS


def test_reset_panel_settings_stores_no_selection(started: tuple[TestClient, str]) -> None:
    client, token = started
    _store_web_prefs('["cpu"]', '["cpu"]', json.dumps(PANEL_FIELDS), None)
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        assert _panel_exchange(ws, {"type": "set_card_settings", "popup": None})["popup"] is None
    # Not the expanded default list, which would pin today's defaults.
    assert _stored_web_prefs()[1] is None


def test_an_unrelated_save_keeps_panel_choices(started: tuple[TestClient, str]) -> None:
    client, token = started
    _store_web_prefs('["cpu"]', '["cpu"]', '["cpu", "memory"]', "host")
    before = _stored_web_prefs()
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["name", "state"],
                "sort_field": None,
                "sort_desc": False,
            }
        )
        assert ws.receive_json()["type"] == "view_settings"
    assert _stored_web_prefs() == before


def test_new_panel_fields_take_their_default_once(started, monkeypatch) -> None:
    from jailbee.web import card_settings

    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        assert _panel_exchange(ws, {"type": "set_card_settings", "popup": []})["popup"] == []
        monkeypatch.setattr(
            card_settings,
            "FIELDS",
            (*card_settings.FIELDS, ("future", "Future", True), ("quiet", "Quiet", False)),
        )
        result = _panel_exchange(ws, {"type": "get_card_settings"})
        assert result["popup"] == ["future"]
        assert [f["popup_default"] for f in result["fields"][-2:]] == [True, False]
        assert _panel_exchange(ws, {"type": "set_card_settings", "popup": []})["popup"] == []
        assert _panel_exchange(ws, {"type": "get_card_settings"})["popup"] == []


def test_card_settings_broadcast_validation_and_last_write(started: tuple[TestClient, str]) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as a, client.websocket_connect("/api/ws") as b:
        for ws in (a, b):
            _open(ws, token)
        a.send_json({"type": "set_card_settings", "v": PROTOCOL_VERSION, "popup": ["bogus"]})
        assert a.receive_json()["type"] == "card_settings_error"
        assert _panel_exchange(a, {"type": "set_card_settings", "popup": ["cpu"]})["popup"] == [
            "cpu"
        ]
        assert b.receive_json()["popup"] == ["cpu"]
        assert _panel_exchange(b, {"type": "set_card_settings", "popup": []})["popup"] == []
        assert a.receive_json()["popup"] == []
        assert _panel_exchange(a, {"type": "get_card_settings"})["popup"] == []


def test_card_settings_database_work_runs_off_event_loop(started, monkeypatch):
    import threading

    from jailbee.web import card_settings

    calls = []
    original_load, original_save = card_settings.load, card_settings.save

    def load(*args):
        calls.append(("load", threading.current_thread().name))
        return original_load(*args)

    def save(*args):
        calls.append(("save", threading.current_thread().name))
        return original_save(*args)

    monkeypatch.setattr(card_settings, "load", load)
    monkeypatch.setattr(card_settings, "save", save)
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        _open(ws, token)
        saved = _panel_exchange(ws, {"type": "set_card_settings", "popup": ["cpu"]})
        assert saved["popup"] == ["cpu"]
        assert _panel_exchange(ws, {"type": "get_card_settings"})["popup"] == ["cpu"]
    assert [name for name, _ in calls] == ["save", "load", "load"]
    assert all("worker" in thread.lower() for _, thread in calls)


@pytest.mark.timeout(5)
def test_user_notifications_and_resolutions_are_forwarded_and_scoped(started, factory):
    from dataclasses import replace

    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.state_service.protocol import UserNotification
    from tests.web_fakes import START

    client, token = started
    client.app.state.web.deps = replace(
        client.app.state.web.deps, repo_scope=RemoteRepoScope(frozenset({"other"}))
    )
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        assert ws.receive_json()["type"] == "hello"
        factory.only.notification_generation = 1
        factory.only.user_notifications = {
            "wait": UserNotification(
                "wait",
                "waiting",
                "alpha-one",
                "session-1",
                "Needs input",
                None,
                START,
                prefix="alpha",
            ),
            "hidden": UserNotification(
                "hidden", "waiting", "other-one", "secret", "Hidden", None, START, prefix="other"
            ),
        }
        factory.only.push(snapshot("alpha-one"))

        def receive_notifications():
            while (message := ws.receive_json())["type"] != "notifications":
                pass
            return message

        notice = receive_notifications()
        assert [entry["key"] for entry in notice["entries"]] == ["wait"]
        ws.send_json({"type": "resolve_notification", "v": PROTOCOL_VERSION, "key": "hidden"})
        ws.send_json({"type": "resolve_notification", "v": PROTOCOL_VERSION, "key": "wait"})
        assert receive_notifications()["entries"][0]["resolved"] is True
        assert factory.only.user_notifications["hidden"].resolved is False


@pytest.mark.timeout(5)
def test_notification_replay_waits_for_the_service_and_is_sent_even_when_empty(started, factory):
    from jailbee.state_service.protocol import UserNotification
    from tests.web_fakes import START

    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        assert ws.receive_json()["type"] == "hello"
        factory.only.notification_generation = None
        factory.only.push(snapshot("alpha-one"))
        while (first := ws.receive_json())["type"] != "front_page":
            assert first["type"] != "notifications", "no replay before the service's"
        factory.only.notification_generation = 1
        factory.only.push(snapshot("alpha-one"))
        while (message := ws.receive_json())["type"] != "notifications":
            pass
        assert message["entries"] == []
        factory.only.user_notifications = {
            "new": UserNotification("new", "agent", "alpha-one", None, "Hi", None, START)
        }
        factory.only.push(snapshot("alpha-one"))
        while (message := ws.receive_json())["type"] != "notifications":
            pass
        assert [entry["key"] for entry in message["entries"]] == ["new"]


def test_rejects_known_nonsortable_field(started, monkeypatch):
    from dataclasses import replace

    from jailbee import lifecycle

    original = lifecycle.ls_field_specs

    def specs(*args, **kwargs):
        return [
            replace(spec, sort=None) if spec.name == "name" else spec
            for spec in original(*args, **kwargs)
        ]

    monkeypatch.setattr(lifecycle, "ls_field_specs", specs)
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["name"],
                "sort_field": "name",
                "request_id": "bad",
            }
        )
        error = ws.receive_json()
        assert error["type"] == "view_settings_error"
        assert error["request_id"] == "bad"


def test_web_view_settings_round_trip_and_reject_unknown(started):
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()
        ws.send_json({"type": "get_view_settings", "v": PROTOCOL_VERSION})
        default = ws.receive_json()
        assert default["type"] == "view_settings"
        assert default["columns"][0] == "name"
        assert not {"base", "role", "children"} & set(default["columns"])
        assert any(f["name"] == "name" and f["sortable"] for f in default["fields"])
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["name", "state"],
                "sort_field": "name",
                "sort_desc": True,
            }
        )
        saved = ws.receive_json()
        assert saved["columns"] == ["name", "state"]
        assert saved["sort_field"] == "name" and saved["sort_desc"] is True
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["name"],
                "sort_field": "state",
                "sort_desc": True,
            }
        )
        hidden = ws.receive_json()
        assert hidden["sort_field"] == "state" and hidden["sort_desc"] is True
        ws.send_json(
            {
                "type": "set_view_settings",
                "v": PROTOCOL_VERSION,
                "columns": ["bogus"],
                "sort_field": None,
                "sort_desc": False,
            }
        )
        assert ws.receive_json()["type"] == "view_settings_error"


def test_view_display_modes_filter_and_preserve(started):
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(auth(token))
        ws.receive_json()
        ws.send_json({"type": "get_view_settings", "v": PROTOCOL_VERSION})
        defaults = ws.receive_json()
        assert defaults["display_modes"] == {}
        assert {field["name"] for field in defaults["fields"] if field["resource_display"]} == {
            "cpu",
            "mem",
            "mem_used",
            "mem_pct",
            "context",
        }
        settings = {
            "type": "set_view_settings",
            "v": PROTOCOL_VERSION,
            "columns": ["name", "cpu", "state"],
            "sort_field": "cpu",
            "sort_desc": True,
        }
        ws.send_json(settings)
        original = ws.receive_json()
        ws.send_json(
            {
                **settings,
                "display_modes": {
                    "cpu": "bar",
                    "mem": "number",
                    "mem_used": "both",
                    "mem_pct": ["bar"],
                    "context": 42,
                    "name": "bar",
                    "future": "bar",
                },
            }
        )
        changed = ws.receive_json()
        ws.send_json(settings)
        preserved = ws.receive_json()
        for reply in (original, changed, preserved):
            assert reply["columns"] == ["name", "cpu", "state"]
            assert (reply["sort_field"], reply["sort_desc"]) == ("cpu", True)
        assert original["display_modes"] == {}
        assert (
            changed["display_modes"]
            == preserved["display_modes"]
            == {
                "cpu": "bar",
                "mem": "number",
                "mem_used": "both",
            }
        )


def test_view_display_modes_survive_fresh_web_deps(tmp_path):
    from sqlmodel import create_engine

    from jailbee.db import _ensure_schema

    engine = create_engine(
        f"sqlite:///{tmp_path / 'preferences.sqlite'}", connect_args={"check_same_thread": False}
    )
    _ensure_schema(engine)
    for saved in (False, True):
        clock = FakeClock()
        pin = PinHolder(generate=pin_sequence())
        deps = WebDeps(
            action_policy=commands_disabled_web_config(),
            snapshot_source=FakeSourceFactory(),
            engine=engine,
            clock=clock,
            monotonic=clock.monotonic,
            pin=pin,
        )
        with TestClient(create_app(deps)) as client:
            token = client.post(
                "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "test"}
            ).json()["token"]
            with client.websocket_connect("/api/ws") as ws:
                ws.send_text(auth(token))
                ws.receive_json()
                if not saved:
                    ws.send_json(
                        {
                            "type": "set_view_settings",
                            "v": PROTOCOL_VERSION,
                            "columns": ["name"],
                            "display_modes": {"context": "bar"},
                        }
                    )
                else:
                    ws.send_json({"type": "get_view_settings", "v": PROTOCOL_VERSION})
                assert ws.receive_json()["display_modes"] == {"context": "bar"}
