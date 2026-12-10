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
from tests.load_env import scaled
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
    return switch(ws, context)


def switch(ws, context):
    """Ask for ``context``'s menus; bounded, so a lost reply fails by assertion."""
    send(ws, "get_action_menus", context_container=context)
    pushed = menus_in(collect(ws, "action_menus", wait=5.0))
    assert pushed, "no action_menus"
    return pushed[0]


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
        deadline = time.monotonic() + scaled(5)
        last_page = False
        while time.monotonic() < deadline and not last_page:
            messages = collect(ws, "front_page", wait=0.1)
            last_page = any(
                message["type"] == "front_page" and message["view"]["seq"] == 5
                for message in messages
            )
        assert last_page, "no front page for the last change"
        builds.release.set()
        seen = []
        deadline = time.monotonic() + scaled(5)
        while time.monotonic() < deadline:
            seen.extend(collect(ws, "action_menus", wait=0.1))
            pushed = menus_in(seen)
            if pushed and set(pushed[-1]["containers"]) == {"alpha-one", "alpha-five"}:
                break
        # Observe beyond the final menu: a redundant delayed build or push is a failure.
        seen += collect(ws, "never", wait=scaled(0.5))
        pushed = menus_in(seen)
        assert pushed, "no menus for the last change"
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


def merge_item(menus):
    from tests.web_fakes import flat_items

    return next(
        i
        for i in flat_items(menus["containers"]["alpha-two"])
        if i["label"] == "Merge one into two"
    )


def test_an_old_context_item_still_runs_right_after_a_context_switch(mocker):
    """The browser shows the old menus until the new ones arrive (finding 226/08-1).

    The merge row exists only in alpha-one's context: the run is checked
    against the item's own context, not the tab's new one (finding 6b).
    """
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        forward = merge_item(connect(ws, context="alpha-one"))
        builds.hold()  # the replacement menus are still being built
        send(ws, "get_action_menus", context_container=None)
        assert builds.started.wait(5)
        send(ws, "run_menu_item", request_id="merge", item_id=forward["id"])
        replies = collect(ws, "action_started", wait=5.0)
        builds.release.set()
        assert [m["type"] for m in replies if m.get("request_id") == "merge"] == [
            "action_accepted",
            "action_started",
        ]
        assert factory.only.runs[-1].argv[:2] == ["git", "merge"]


def test_an_unwatched_contexts_items_expire_after_the_grace(mocker):
    """Old ids stay valid for a grace only, then are stale (finding 6c)."""
    from tests.web_fakes import FakeClock

    clock = FakeClock()
    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    app = create_app(deps(factory, clock=clock, monotonic=clock.monotonic))
    with TestClient(app) as client, client.websocket_connect("/api/ws") as ws:
        forward = merge_item(connect(ws, context="alpha-one"))
        switch(ws, None)
        clock.advance(timedelta(minutes=5))
        send(ws, "run_menu_item", request_id="late", item_id=forward["id"])
        replies = [m for m in collect(ws, "action_rejected") if m.get("request_id") == "late"]
        assert [m["type"] for m in replies] == ["action_rejected"]
        assert "stale" in replies[0]["reason"]
        assert factory.only.runs == []


def test_a_returning_context_keeps_its_item_ids():
    """Switching back within the grace reuses the retired builder: same ids."""
    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        first = merge_item(connect(ws, context="alpha-one"))
        switch(ws, None)
        assert merge_item(switch(ws, "alpha-one"))["id"] == first["id"]


def test_old_menus_never_overtake_a_listener_that_moved_context(mocker):
    """A delivery queued for the old context is dropped once the tab moved (6a).

    Deliveries run in listener order, so the first listener's send moves the
    second one to another context before the second one's delivery runs.
    """
    import asyncio
    from types import SimpleNamespace

    from jailbee.web.actions import BrowserActions
    from jailbee.web.menu_push import MenuPublisher
    from jailbee.web.protocol import ActionMenus

    mocker.patch.object(
        BrowserActions,
        "menus",
        lambda actions: ActionMenus(
            disabled=False, sections=[{"c": str(actions.context_container)}]
        ),
    )
    latest = object()
    ctx = SimpleNamespace(
        hub=SimpleNamespace(latest=lambda: latest), deps=SimpleNamespace(monotonic=time.monotonic)
    )
    got: list[tuple[str, object]] = []

    async def scenario():
        publisher = MenuPublisher(ctx)  # type: ignore[arg-type]  # a stub context suffices
        first, second = object(), object()

        async def send_first(menus):
            got.append(("first", menus.sections))
            publisher.watch(second, "elsewhere", send_second)

        async def send_second(menus):
            got.append(("second", menus.sections))

        publisher.watch(first, None, send_first)
        publisher.watch(second, None, send_second)
        try:
            async with asyncio.timeout(scaled(2)):
                while not any(who == "second" for who, _ in got):
                    await asyncio.sleep(0.01)
        finally:
            await publisher.aclose()

    asyncio.run(scenario())
    assert ("first", [{"c": "None"}]) in got
    assert [sections for who, sections in got if who == "second"] == [[{"c": "elsewhere"}]]


def test_a_request_during_an_unchanged_rebuild_is_still_answered(mocker):
    """A waiting listener gets the next build even when its digest is unchanged (6d)."""
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as one,
        client.websocket_connect("/api/ws") as two,
    ):
        connect(one)
        send(two, "auth", token="")
        until(two, "hello")
        builds.hold()
        factory.push(snapshot("alpha-one", seq=2))  # same menus, new snapshot
        assert builds.started.wait(5)
        send(two, "get_action_menus", context_container=None)
        collect(two, "never", wait=0.2)  # the request is in before the build ends
        builds.release.set()
        pushed = menus_in(collect(two, "action_menus", wait=5.0))
        assert pushed, "the waiting request was never answered"
        assert set(pushed[0]["containers"]) == {"alpha-one"}


def test_a_locked_session_gets_no_menu_push(mocker):
    """A push is gate-checked like every other send (finding 226/08-2).

    The lock poll is slow here, so only the push's own gate check can see the
    lock before the menus go out.
    """
    builds = Builds(mocker)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    app = create_app(
        WebDeps(
            snapshot_source=factory,
            engine=get_engine(),
            pin=PinHolder(),
            action_policy=RemoteWebConfig(commands={"mode": "full"}),
            front_page_refresh_seconds=None,
            lock_poll_seconds=3600,
        )
    )
    ctx = app.state.web
    token, desk = ctx.sessions.create("phone"), ctx.sessions.create("desk")
    ctx.session_lock.configure(token, "2468")
    with (
        TestClient(app) as client,
        client.websocket_connect("/api/ws") as ws,
        client.websocket_connect("/api/ws") as other,
    ):
        send(ws, "auth", token=token)
        until(ws, "hello")
        switch(ws, None)
        # Another device's session stays open: its pushes drive the rebuild.
        send(other, "auth", token=desk)
        until(other, "hello")
        switch(other, None)
        builds.hold()
        factory.push(snapshot("alpha-one", "alpha-two", seq=2))
        assert builds.started.wait(5)
        # Locked after every push loop saw the new snapshot, before the build ends.
        collect(ws, "never", wait=0.2)
        ctx.session_lock.lock_now(token)
        builds.release.set()
        time.sleep(0.3)  # time for a (wrong) delivery to go out
        assert ctx.session_lock.unlock(token, "2468").ok
        seen = collect(ws, "never", wait=0.2)
        assert "action_menus" not in [m["type"] for m in seen]
        assert "action_menus" in [m["type"] for m in collect(other, "action_menus")]


def test_a_failed_menu_build_is_retried_for_a_waiting_tab(mocker):
    """Finding 226/08-3: a waiting listener is not left without menus."""
    from jailbee.web.actions import BrowserActions

    original = BrowserActions.menus
    calls = []

    def flaky(actions):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("state service hiccup")
        return original(actions)

    mocker.patch.object(BrowserActions, "menus", flaky)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        assert set(connect(ws)["containers"]) == {"alpha-one"}
        assert len(calls) >= 2  # the failure, then its retry (a refresh may add one)
