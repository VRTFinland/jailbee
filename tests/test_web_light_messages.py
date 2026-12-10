"""Light socket messages never wait for heavy work; a run is acknowledged at once (#226)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.load_env import scaled
from tests.web_fakes import START, FakeSourceFactory, flat_items, snapshot, wait_until


def send(ws, kind, **fields):
    ws.send_json({"v": PROTOCOL_VERSION, "type": kind, **fields})


HOLD_SECONDS = 6.0
"""How long a held call waits at most: a reply arriving later shows it waited."""


_unread: dict[int, list[dict]] = {}


def until(ws, kind, *, within=HOLD_SECONDS * 2):
    """The next ``kind`` (later messages stay unread for the next call).

    Each wait is bounded by marker requests (`get_card_settings`, answered in
    a lane of its own), so a missing reply fails by assertion, never by hanging.
    """
    buffer = _unread.setdefault(id(ws), [])
    deadline = time.monotonic() + within
    while True:
        for index, message in enumerate(buffer):
            if message["type"] == kind:
                del buffer[: index + 1]
                return message
        assert time.monotonic() < deadline, f"no {kind} within {within} s"
        send(ws, "get_card_settings")
        while (message := ws.receive_json())["type"] != "card_settings":
            buffer.append(message)
        time.sleep(0.02)


@pytest.fixture(autouse=True)
def _fresh_reads():
    yield
    _unread.clear()


def promptly(ws, kind, within=3.0):
    """The next ``kind``, which must arrive well before any held call lets go."""
    return until(ws, kind, within=within)


def deps(factory):
    return WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
        front_page_refresh_seconds=None,
    )


class Hold:
    """Holds every call of a method in its worker thread until released."""

    def __init__(self, mocker, owner, name):
        self.entered = threading.Event()
        self.released = threading.Event()
        original = getattr(owner, name)

        def held(*args, **kwargs):
            self.entered.set()
            self.released.wait(HOLD_SECONDS)
            return original(*args, **kwargs)

        mocker.patch.object(owner, name, held)


def restart_item(menus):
    return next(i for i in flat_items(menus["containers"]["alpha-one"]) if i["label"] == "Restart")


def test_run_dismiss_resolve_and_details_are_answered_while_heavy_work_is_held(mocker):
    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.actions import BrowserActions

    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        send(ws, "get_action_menus")
        item = restart_item(until(ws, "action_menus"))
        notice = UserNotification(
            key="n-1",
            type="action_failed",
            container="alpha-one",
            session=None,
            title="restart failed",
            body=None,
            created_at=START,
            prefix="alpha",
        )
        factory.only.user_notifications["n-1"] = notice
        menus = Hold(mocker, BrowserActions, "menus")
        bulk = Hold(mocker, BrowserActions, "bulk_menu")
        factory.push(snapshot("alpha-one", "alpha-two", seq=2))
        assert menus.entered.wait(5)
        send(ws, "get_bulk_actions", request_id="bulk", targets=["alpha-one"])
        assert bulk.entered.wait(5)
        # Both kinds of heavy work are held now; every light message still gets through.
        send(ws, "run_menu_item", request_id="run", item_id=item["id"])
        assert promptly(ws, "action_accepted")["request_id"] == "run"
        assert promptly(ws, "action_started")["request_id"] == "run"
        send(ws, "dismiss_actions", request_id="dismiss", entry_id=999)
        dismissal = promptly(ws, "dismiss_result")
        assert dismissal["request_id"] == "dismiss"
        assert dismissal["removed"] == [999]
        assert dismissal["refused"] == {}
        send(ws, "container_details", request_id="details", name="alpha-one")
        assert promptly(ws, "container_details")["request_id"] == "details"
        send(ws, "resolve_notification", request_id="resolve", key="n-1")
        resolution = promptly(ws, "resolve_result")
        assert resolution["request_id"] == "resolve"
        assert resolution["removed"] == ["n-1"]
        assert resolution["refused"] == {}
        wait_until(lambda: factory.only.user_notifications["n-1"].resolved, timeout=scaled(3.0))
        send(ws, "resolve_notification", request_id="again", key="n-1")
        again = promptly(ws, "resolve_result")
        assert again["removed"] == ["n-1"]
        assert again["refused"] == {}
        menus.released.set()
        bulk.released.set()
        assert until(ws, "bulk_actions")["request_id"] == "bulk"


def test_dismiss_and_resolve_unexpected_failure_still_reply(mocker):
    from jailbee.state_service.protocol import ActionEntry, UserNotification

    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with TestClient(create_app(deps(factory))) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        factory.only.entries[1] = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        factory.only.user_notifications["n"] = UserNotification(
            key="n",
            type="action_failed",
            container="alpha-one",
            session=None,
            title="failed",
            body=None,
            created_at=START,
            prefix="alpha",
        )
        mocker.patch.object(factory.only, "dismiss_batch", side_effect=ValueError("unexpected"))
        mocker.patch.object(
            factory.only, "resolve_notification", side_effect=ValueError("unexpected")
        )
        send(ws, "dismiss_actions", request_id="d", entry_id=1)
        assert "1" in promptly(ws, "dismiss_result")["refused"]
        send(ws, "resolve_notification", request_id="r", key="n")
        assert "n" in promptly(ws, "resolve_result")["refused"]


def test_dismissal_source_and_audit_errors_still_reply(mocker):
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.web.actions import BrowserActions

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with TestClient(create_app(deps(factory))) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        read_error = mocker.patch.object(
            factory.only, "action_entries", side_effect=ValueError("read")
        )
        send(ws, "dismiss_actions", request_id="read", entry_id=1)
        assert "1" in promptly(ws, "dismiss_result")["refused"]
        mocker.stop(read_error)
        notice_error = mocker.patch.object(
            factory.only, "notifications", side_effect=ValueError("read")
        )
        send(ws, "resolve_notification", request_id="notice", key="n")
        assert "n" in promptly(ws, "resolve_result")["refused"]
        mocker.stop(notice_error)
        factory.only.entries[1] = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        mocker.patch.object(BrowserActions, "audit", side_effect=ValueError("audit"))
        send(ws, "dismiss_actions", request_id="audit", entry_id=1)
        result = promptly(ws, "dismiss_result")
        assert result["request_id"] == "audit"
        assert result["removed"] == [1]
        assert result["refused"] == {}


def test_a_run_is_accepted_at_once_while_the_state_service_is_slow_then_started(mocker):
    from tests.web_fakes import FakeSnapshotSource

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        send(ws, "get_action_menus")
        item = restart_item(until(ws, "action_menus"))
        slow = Hold(mocker, FakeSnapshotSource, "run_action")
        send(ws, "run_menu_item", request_id="first", item_id=item["id"])
        assert promptly(ws, "action_accepted")["request_id"] == "first"
        assert slow.entered.wait(5)
        # Still held: a second request is acknowledged as promptly, an
        # unknown item refused as promptly, both ahead of the first's start.
        send(ws, "run_menu_item", request_id="unknown", item_id="no-such-item")
        refusal = promptly(ws, "action_rejected")
        assert refusal["request_id"] == "unknown"
        assert "stale" in refusal["reason"]
        send(ws, "run_menu_item", request_id="second", item_id=item["id"])
        assert promptly(ws, "action_accepted")["request_id"] == "second"
        slow.released.set()
        started = [until(ws, "action_started")["request_id"] for _ in range(2)]
        assert started == ["first", "second"]


def test_an_accepted_run_the_policy_refuses_is_rejected_after_its_acceptance(mocker):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        send(ws, "get_action_menus")
        item = restart_item(until(ws, "action_menus"))
        from jailbee.remote_ssh.router import RouteError

        mocker.patch(
            "jailbee.web.actions.check_dashboard_command",
            side_effect=RouteError("restart is not allowed"),
        )
        send(ws, "run_menu_item", request_id="run", item_id=item["id"])
        until(ws, "action_accepted")
        assert "not allowed" in until(ws, "action_rejected")["reason"]
        assert factory.only.runs == []


def test_an_accepted_run_that_fails_unexpectedly_is_still_answered(mocker):
    from jailbee.web.actions import BrowserActions

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        send(ws, "get_action_menus")
        item = restart_item(until(ws, "action_menus"))
        mocker.patch.object(BrowserActions, "run", side_effect=KeyError("boom"))
        send(ws, "run_menu_item", request_id="run", item_id=item["id"])
        assert promptly(ws, "action_accepted")["request_id"] == "run"
        refusal = promptly(ws, "action_rejected")
        assert refusal["request_id"] == "run"
        assert "Action failed" in refusal["reason"]


def test_concurrent_details_keep_both_request_ids(mocker):
    from tests.web_fakes import FakeSnapshotSource

    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    with TestClient(create_app(deps(factory))) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        until(ws, "front_page")
        held = Hold(mocker, FakeSnapshotSource, "container_details")
        send(ws, "container_details", request_id="first", name="alpha-one")
        assert held.entered.wait(scaled(3))
        send(ws, "container_details", request_id="second", name="alpha-two")
        held.released.set()
        replies = [until(ws, "container_details"), until(ws, "container_details")]
        assert {reply["request_id"]: reply["details"]["name"] for reply in replies} == {
            "first": "alpha-one",
            "second": "alpha-two",
        }


@pytest.mark.parametrize("error", [RuntimeError("state service gone"), ValueError("bug")])
def test_a_lane_request_that_fails_unexpectedly_closes_the_socket(mocker, error):
    """No request is left unanswered (finding 226/08-4): the browser reconnects
    and resyncs, as before the lanes."""
    from starlette.websockets import WebSocketDisconnect

    from jailbee.web.actions import BrowserActions
    from jailbee.web.app import WebDeps, create_app
    from tests.test_web_ws_lock import Reader

    # Session routes have their own refusal guard; bulk menu resolution does not.
    mocker.patch.object(BrowserActions, "bulk_menu", side_effect=error)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one")),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        reader = Reader(ws)
        assert reader.next_type() == "hello"
        send(ws, "get_bulk_actions", request_id="bulk", targets=["alpha-one"])
        deadline = time.monotonic() + scaled(5)
        while True:
            remaining = deadline - time.monotonic()
            assert remaining > 0, "socket did not close after a failed request"
            frame = reader.next(timeout=remaining)
            if isinstance(frame, WebSocketDisconnect):
                assert frame.code == 1011
                break


def _plain_deps(factory):
    return WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )


def test_a_notice_another_device_resolved_first_is_removed_not_refused(mocker):
    """Finding 226/08-12: the service says False for "already resolved" too."""
    from dataclasses import replace

    from jailbee.state_service.protocol import UserNotification

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    notice = UserNotification(
        "waiting:s", "waiting", "alpha-one", "s", "Waits", None, START, prefix="alpha"
    )
    with (
        TestClient(create_app(_plain_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        source = factory.only
        source.user_notifications["waiting:s"] = notice

        def first_elsewhere(key):
            # The other device's resolution lands first: this one finds it done.
            source.user_notifications[key] = replace(notice, resolved=True)
            return False

        mocker.patch.object(source, "resolve_notification", side_effect=first_elsewhere)
        send(ws, "resolve_notification", request_id="r", key="waiting:s")
        result = until(ws, "resolve_result")
        assert result["removed"] == ["waiting:s"]
        assert result["refused"] == {}


def test_an_entry_removed_by_a_racing_dismissal_is_removed_not_refused(mocker):
    from jailbee.state_service.protocol import ActionEntry, DismissBatchReply

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_plain_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        source = factory.only
        source.entries[7] = ActionEntry(
            7,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )

        def raced(entry_ids, notice_keys, job_targets=None, **kwargs):
            source.entries.pop(7)  # the replayed original won
            return DismissBatchReply(
                request_id="",
                entry_rejections={7: "action not found or not finished"},
                notice_rejections={},
                job_rejections={},
            )

        mocker.patch.object(source, "dismiss_batch", side_effect=raced)
        send(ws, "dismiss_actions", request_id="d", entry_id=7)
        result = until(ws, "dismiss_result")
        assert result["removed"] == [7]
        assert result["refused"] == {}


def test_a_notice_still_unresolved_after_a_failed_resolution_is_refused(mocker):
    """The removed-on-race rule never hides a notice the service did not resolve."""
    from jailbee.state_service.protocol import UserNotification

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    notice = UserNotification(
        "waiting:s", "waiting", "alpha-one", "s", "Waits", None, START, prefix="alpha"
    )
    with (
        TestClient(create_app(_plain_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        source = factory.only
        source.user_notifications["waiting:s"] = notice
        mocker.patch.object(source, "resolve_notification", return_value=False)
        send(ws, "resolve_notification", request_id="r", key="waiting:s")
        result = until(ws, "resolve_result")
        assert result["removed"] == []
        assert result["refused"] == {"waiting:s": "Notice already resolved or unavailable"}


def test_an_entry_the_service_refused_and_still_holds_is_refused(mocker):
    from jailbee.state_service.protocol import ActionEntry, DismissBatchReply

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_plain_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        source = factory.only
        source.entries[7] = ActionEntry(
            7,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        mocker.patch.object(
            source,
            "dismiss_batch",
            return_value=DismissBatchReply(
                request_id="",
                entry_rejections={7: "action is outside the dashboard scope"},
                notice_rejections={},
            ),
        )
        send(ws, "dismiss_actions", request_id="d", entry_id=7)
        result = until(ws, "dismiss_result")
        assert result["removed"] == []
        assert result["refused"] == {"7": "action is outside the dashboard scope"}
