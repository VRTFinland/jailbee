"""Action menus are pushed by the server, only when they change (#226)."""

from __future__ import annotations

import time
from datetime import timedelta

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, snapshot, wait_until


def send(ws, kind, **fields):
    ws.send_json({"v": PROTOCOL_VERSION, "type": kind, **fields})


def until(ws, kind, *, seen=None, limit=40):
    """Read messages up to the next ``kind``; record every type read in ``seen``."""
    for _ in range(limit):
        message = ws.receive_json()
        if seen is not None:
            seen.append(message["type"])
        if message["type"] == kind:
            return message
    raise AssertionError(f"No {kind}")


def collect(ws, kind, *, wait=2.0):
    """Every message read while waiting up to ``wait`` seconds for a ``kind``.

    Marker requests (`get_card_settings`) bound each read, so a missing message
    fails by assertion instead of blocking the test.
    """
    seen: list[dict] = []
    deadline = time.monotonic() + wait
    while True:
        send(ws, "get_card_settings")
        while (message := ws.receive_json())["type"] != "card_settings":
            seen.append(message)
        if any(m["type"] == kind for m in seen) or time.monotonic() > deadline:
            return seen
        time.sleep(0.02)


def menus_in(seen):
    return [m for m in seen if m["type"] == "action_menus"]


def deps(factory, **fields):
    return WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
        **{"front_page_refresh_seconds": None, **fields},
    )


def connect(ws, context=None):
    send(ws, "auth", token="")
    until(ws, "hello")
    send(ws, "get_action_menus", context_container=context)
    return until(ws, "action_menus")


def test_a_real_menu_change_is_pushed_once_without_a_request():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        assert set(connect(ws)["containers"]) == {"alpha-one"}
        factory.push(snapshot("alpha-one", "alpha-two", seq=2))
        seen = collect(ws, "action_menus")
        # A short settle finds no second push of the same menus.
        seen += collect(ws, "never", wait=0.3)
        pushed = menus_in(seen)
        assert len(pushed) == 1
        assert set(pushed[0]["containers"]) == {"alpha-one", "alpha-two"}


class Builds:
    """Counts menu builds, and can hold the next one until released."""

    def __init__(self, mocker):
        import threading

        from jailbee.web.actions import BrowserActions

        self.count = 0
        self.contexts: list[str | None] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()
        original = BrowserActions.menus

        def counted(actions):
            self.count += 1
            self.contexts.append(actions.context_container)
            self.started.set()
            assert self.release.wait(5), "menu build held too long"
            return original(actions)

        mocker.patch.object(BrowserActions, "menus", counted)

    def hold(self):
        self.started.clear()
        self.release.clear()


def test_a_front_page_with_only_new_card_ages_builds_and_pushes_no_menus(mocker):
    from jailbee.accounts.models import AgentActivity
    from jailbee.agent_status import AgentSummary
    from tests.web_fakes import START, FakeClock, container, repo_group, snapshot_of

    builds = Builds(mocker)
    clock = FakeClock()
    idle = AgentSummary(
        "claude",
        "idle",
        START,
        None,
        1,
        activity=AgentActivity(None, None, state="idle", last_event_at=START),
    )
    factory = FakeSourceFactory(
        initial=snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(idle,))))
    )
    app = create_app(deps(factory, front_page_refresh_seconds=0.02, clock=clock))
    with TestClient(app) as client, client.websocket_connect("/api/ws") as ws:
        connect(ws)
        before = builds.count
        ages = []
        clock.advance(timedelta(minutes=1))
        for _ in range(200):
            message = ws.receive_json()
            assert message["type"] != "action_menus"
            if message["type"] == "front_page":
                ages.append(message["view"]["repos"][0]["containers"][0]["agent_recent_idle"])
                clock.advance(timedelta(minutes=1))
                if len(ages) == 4:
                    break
        # Each periodic page is new (its card age moved on); the snapshot is not.
        assert len(set(ages)) == 4
        assert builds.count == before


def test_a_new_snapshot_with_the_same_menus_pushes_nothing(mocker):
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        connect(ws)
        before = builds.count
        factory.push(snapshot("alpha-one", seq=2))
        wait_until(lambda: builds.count > before)
        assert menus_in(collect(ws, "never", wait=0.3)) == []


def test_changes_during_a_build_coalesce_into_one_follow_up_that_keeps_the_last(mocker):
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        connect(ws)
        before = builds.count
        builds.hold()
        factory.push(snapshot("alpha-one", "alpha-two", seq=2))
        assert builds.started.wait(5)
        # Three more changes while that build is held: one follow-up covers them.
        factory.push(snapshot("alpha-one", "alpha-three", seq=3))
        factory.push(snapshot("alpha-one", "alpha-four", seq=4))
        factory.push(snapshot("alpha-one", "alpha-five", seq=5))
        # The server has taken in the last change (its front page) before the
        # held build lets go, so only coalescing can carry it into the menus.
        for _ in range(60):
            message = ws.receive_json()
            if message["type"] == "front_page" and message["view"]["seq"] == 5:
                break
        else:
            raise AssertionError("no front page for the last change")
        builds.release.set()
        seen = collect(ws, "never", wait=0.5)
        pushed = menus_in(seen)
        assert builds.count == before + 2
        assert set(pushed[-1]["containers"]) == {"alpha-one", "alpha-five"}
        assert len(pushed) <= 2


def test_several_tabs_share_one_build_per_menu_context(mocker):
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as one,
        client.websocket_connect("/api/ws") as two,
        client.websocket_connect("/api/ws") as three,
    ):
        first = connect(one)
        assert connect(two) == first  # served from the cache, ids included
        context = connect(three, context="alpha-two")
        assert context != first
        before = builds.count
        factory.push(snapshot("alpha-one", "alpha-two", "alpha-six", seq=2))
        for ws in (one, two, three):
            assert "alpha-six" in menus_in(collect(ws, "action_menus"))[0]["containers"]
        # One build per context for three tabs: none (dashboard) and alpha-two.
        assert builds.count == before + 2
        assert set(builds.contexts[before:]) == {"alpha-two", None}
