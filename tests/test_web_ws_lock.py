"""`/api/ws` and the screen lock (#206 ticket 04): a locked session's socket
gets one `locked` and then nothing; unlock resumes data on the same connection;
revoking still closes it."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.orchestration.view import GrantView
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION, ClearFinishedResult
from tests.load_env import scaled
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    commands_disabled_web_config,
    container,
    pin_sequence,
    repo_group,
    snapshot,
    snapshot_of,
)

LOCK_PIN = "2468"


class Reader:
    """Reads a socket on a thread, so a message that never comes is an
    assertion, not a hang."""

    def __init__(self, ws: Any) -> None:
        self._items: queue.Queue[Any] = queue.Queue()
        threading.Thread(target=self._run, args=(ws,), daemon=True).start()

    def _run(self, ws: Any) -> None:
        while True:
            try:
                self._items.put(ws.receive_json())
            except WebSocketDisconnect as closed:
                self._items.put(closed)
                return
            except Exception:  # the test client was torn down
                return

    def next(self, timeout: float | None = None) -> Any:
        try:
            return self._items.get(timeout=scaled(5) if timeout is None else timeout)
        except queue.Empty:
            raise AssertionError("no message arrived in time") from None

    def next_type(self) -> str:
        item = self.next()
        assert isinstance(item, dict), f"socket closed: {item!r}"
        return str(item["type"])

    def assert_quiet(self, seconds: float = 0.3) -> None:
        time.sleep(seconds)
        assert self._items.empty(), f"unexpected message: {self._items.queue[0]!r}"


class Rig:
    def __init__(
        self,
        lock_poll_seconds: float = 0.02,
        *,
        factory: FakeSourceFactory | None = None,
        action_policy: RemoteWebConfig | None = None,
    ) -> None:
        self.clock = FakeClock()
        self.factory = factory or FakeSourceFactory(initial=snapshot("a", seq=1))
        pin = PinHolder(generate=pin_sequence())
        self.pin = pin
        deps = WebDeps(
            action_policy=action_policy or commands_disabled_web_config(),
            snapshot_source=self.factory,
            engine=get_engine(),
            clock=self.clock,
            monotonic=self.clock.monotonic,
            pin=pin,
            lock_poll_seconds=lock_poll_seconds,
            front_page_refresh_seconds=None,
        )
        self.client = TestClient(create_app(deps))
        self.client.__enter__()
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        self.token: str = self.client.post("/api/auth", json=body).json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        configured = self.client.post(
            "/api/session/lock", json={"pin": LOCK_PIN, "idle_seconds": 60}, headers=self.headers
        )
        assert configured.status_code == 200, configured.text

    def lock(self) -> None:
        assert self.client.post("/api/session/lock/now", headers=self.headers).status_code == 200

    def unlock(self) -> None:
        response = self.client.post(
            "/api/session/lock/unlock", json={"pin": LOCK_PIN}, headers=self.headers
        )
        assert response.status_code == 200, response.text

    def connect(self) -> Any:
        return self.client.websocket_connect("/api/ws")


@pytest.fixture
def rig() -> Iterator[Rig]:
    r = Rig()
    yield r
    r.client.__exit__(None, None, None)


@pytest.fixture
def unpolled() -> Iterator[Rig]:
    """A rig whose lock watcher never ticks after its first look: only the
    per-send state check can notice a lock."""
    r = Rig(lock_poll_seconds=3600)
    yield r
    r.client.__exit__(None, None, None)


def open_socket(rig: Rig, ws: Any) -> Reader:
    ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": rig.token}))
    return Reader(ws)


def test_lock_sends_one_locked_and_then_no_data(rig: Rig) -> None:
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"

        rig.lock()
        assert reader.next_type() == "locked"

        rig.factory.push(snapshot("a", "b", seq=2))
        rig.factory.push(snapshot("a", "b", "c", seq=3))
        reader.assert_quiet()


def test_unlock_resumes_data_on_the_same_connection(rig: Rig) -> None:
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"
        rig.lock()
        assert reader.next_type() == "locked"
        rig.factory.push(snapshot("a", "b", seq=2))
        reader.assert_quiet()

        rig.unlock()

        assert reader.next_type() == "unlocked"
        page = reader.next()
        assert page["type"] == "front_page", "what the lock swallowed is sent afresh"
        assert page["view"]["seq"] == 2
        rig.factory.push(snapshot("a", "b", "c", seq=3))
        assert reader.next()["view"]["seq"] == 3


def test_an_idle_lock_quietens_the_socket_too(rig: Rig) -> None:
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"

        rig.clock.advance(timedelta(seconds=61))

        assert reader.next_type() == "locked"


def test_a_socket_opened_while_locked_gets_locked_and_no_data(rig: Rig) -> None:
    rig.lock()
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "locked"
        rig.factory.push(snapshot("a", "b", seq=2))
        reader.assert_quiet()


def test_requests_on_a_locked_socket_get_no_answer(rig: Rig) -> None:
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"
        rig.lock()
        assert reader.next_type() == "locked"

        ws.send_text(json.dumps({"type": "get_card_settings", "v": PROTOCOL_VERSION}))
        reader.assert_quiet()

        rig.unlock()
        assert reader.next_type() == "unlocked"
        assert reader.next_type() == "front_page"
        ws.send_text(json.dumps({"type": "get_card_settings", "v": PROTOCOL_VERSION}))
        assert reader.next_type() == "card_settings"


def test_revoking_during_a_lock_check_closes_without_unlocking(rig: Rig, monkeypatch) -> None:
    sessions = rig.client.app.state.web.sessions  # type: ignore[attr-defined]  # test controls the lookup boundary
    looked_up = sessions.is_active
    revoke_on_next_lookup = threading.Event()

    def check(token):
        active = looked_up(token)
        if revoke_on_next_lookup.is_set():
            revoke_on_next_lookup.clear()
            sessions.revoke(token)
        return active

    monkeypatch.setattr(sessions, "is_active", check)
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"
        rig.lock()
        assert reader.next_type() == "locked"
        revoke_on_next_lookup.set()
        closed = reader.next()
        assert isinstance(closed, WebSocketDisconnect)
        assert closed.code == 4001


@pytest.mark.parametrize("locked", [False, True])
def test_revoking_still_closes_the_socket(rig: Rig, locked: bool) -> None:
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"
        if locked:
            rig.lock()
            assert reader.next_type() == "locked"

        rig.client.app.state.web.sessions.revoke(rig.token)  # type: ignore[attr-defined]  # test reaches into the app context
        closed = reader.next()

    assert isinstance(closed, WebSocketDisconnect)
    assert closed.code == 4001


def test_the_lock_follows_the_token_across_connections(rig: Rig) -> None:
    with rig.connect() as one, rig.connect() as two:
        first = open_socket(rig, one)
        second = open_socket(rig, two)
        for reader in (first, second):
            assert reader.next_type() == "hello"
            assert reader.next_type() == "front_page"

        rig.lock()
        assert first.next_type() == "locked"
        assert second.next_type() == "locked"

        rig.unlock()
        assert first.next_type() == "unlocked"
        assert second.next_type() == "unlocked"


def test_a_broadcast_from_another_session_is_not_sent_to_a_locked_socket(rig: Rig) -> None:
    """Card settings are pushed to every open socket; a locked one is skipped."""
    other = rig.client.post(
        "/api/auth", json={"method": "pin", "pin": rig.pin.current, "device_name": "phone"}
    ).json()["token"]
    with rig.connect() as locked_ws, rig.connect() as other_ws:
        locked = open_socket(rig, locked_ws)
        other_ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": other}))
        sender = Reader(other_ws)
        for reader in (locked, sender):
            assert reader.next_type() == "hello"
            assert reader.next_type() == "front_page"
        rig.lock()
        assert locked.next_type() == "locked"

        other_ws.send_text(
            json.dumps(
                {
                    "type": "set_card_settings",
                    "v": PROTOCOL_VERSION,
                    "request_id": "r1",
                    "popup": None,
                }
            )
        )

        assert sender.next_type() == "card_settings"
        locked.assert_quiet()


def test_a_push_after_a_lock_sends_locked_not_data_without_waiting_for_the_watcher(
    unpolled: Rig,
) -> None:
    rig = unpolled
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "front_page"

        rig.lock()
        rig.factory.push(snapshot("a", "b", seq=2))

        assert reader.next_type() == "locked"
        reader.assert_quiet()

        rig.unlock()
        rig.factory.push(snapshot("a", "b", "c", seq=3))
        assert reader.next_type() == "unlocked"
        page = reader.next()
        assert page["type"] == "front_page"
        assert page["view"]["seq"] == 3


def ask(ws: Any) -> None:
    """Make the server look at the session's state once, without new data."""
    ws.send_text(json.dumps({"type": "get_card_settings", "v": PROTOCOL_VERSION}))


def settled_socket(rig: Rig, ws: Any, token: str | None = None) -> Reader:
    """A connected socket past its first looks: on an `unpolled` rig nothing
    looks at the session again until the test makes it."""
    ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token or rig.token}))
    reader = Reader(ws)
    assert reader.next_type() == "hello"
    assert reader.next_type() == "front_page"
    ask(ws)
    assert reader.next_type() == "card_settings"
    return reader


@pytest.mark.parametrize("how", ["lock now", "idle"])
def test_a_lock_and_unlock_between_two_looks_still_sends_unlocked_and_all_data(
    unpolled: Rig, how: str
) -> None:
    """#289: a tab that locked itself waits for this `unlocked`, on every socket."""
    rig = unpolled
    with rig.connect() as one, rig.connect() as two:
        readers = [(ws, settled_socket(rig, ws)) for ws in (one, two)]

        if how == "idle":
            rig.clock.advance(timedelta(seconds=61))
        else:
            rig.lock()
        rig.unlock()

        for ws, reader in readers:
            ask(ws)
            assert reader.next_type() == "unlocked"
            answers = [reader.next(), reader.next()]
            assert sorted(a["type"] for a in answers) == ["card_settings", "front_page"]
            (page,) = (a for a in answers if a["type"] == "front_page")
            assert page["view"]["seq"] == 1, "the tab dropped its data: the same page again"
            ask(ws)
            assert reader.next_type() == "card_settings", "one unlock is told once"
            reader.assert_quiet()


@pytest.mark.parametrize("at", ["hello", "first look"])
def test_an_unlock_while_a_socket_connects_is_not_missed(
    unpolled: Rig, monkeypatch, at: str
) -> None:
    """#289: the socket connected while locked and was told nothing of it."""
    from jailbee.web.routes import ws_routes

    rig = unpolled
    web = rig.client.app.state.web  # type: ignore[attr-defined]  # test controls the lookup boundary
    looked_up = web.sessions.is_active
    unlock_on_next_look = threading.Event()

    def check(token: str) -> bool:
        if unlock_on_next_look.is_set():
            unlock_on_next_look.clear()
            assert web.session_lock.unlock(token, LOCK_PIN).ok
        return bool(looked_up(token))

    def encode_after_unlock(message: Any) -> str:
        assert web.session_lock.unlock(rig.token, LOCK_PIN).ok
        return encode(message)

    encode = ws_routes.encode
    rig.lock()
    if at == "hello":
        monkeypatch.setattr(ws_routes, "encode", encode_after_unlock)
    else:
        monkeypatch.setattr(web.sessions, "is_active", check)
        unlock_on_next_look.set()
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        assert reader.next_type() == "unlocked"
        assert reader.next_type() == "front_page"


def test_a_quick_unlock_says_nothing_to_another_session(unpolled: Rig) -> None:
    rig = unpolled
    other = rig.client.post(
        "/api/auth", json={"method": "pin", "pin": rig.pin.current, "device_name": "phone"}
    ).json()["token"]
    with rig.connect() as ws:
        reader = settled_socket(rig, ws, other)

        rig.lock()
        rig.unlock()

        ask(ws)
        assert reader.next_type() == "card_settings"
        reader.assert_quiet()


def test_a_relock_after_a_missed_unlock_sends_locked_and_no_data(unpolled: Rig) -> None:
    """#289: the missed unlock never lets data past the lock that followed it."""
    rig = unpolled
    with rig.connect() as ws:
        reader = settled_socket(rig, ws)

        rig.lock()
        rig.unlock()
        rig.lock()
        rig.factory.push(snapshot("a", "b", seq=2))

        assert reader.next_type() == "locked"
        ask(ws)
        reader.assert_quiet()

        rig.unlock()
        ask(ws)
        assert reader.next_type() == "unlocked"


def test_an_unlock_and_relock_behind_a_locked_socket_says_nothing(unpolled: Rig) -> None:
    rig = unpolled
    with rig.connect() as ws:
        reader = settled_socket(rig, ws)
        rig.lock()
        ask(ws)
        assert reader.next_type() == "locked"

        rig.unlock()
        rig.lock()
        ask(ws)

        reader.assert_quiet()


def test_a_side_effecting_request_from_a_locked_socket_has_no_effect(unpolled: Rig) -> None:
    """Set card settings is saved and broadcast to every socket; from a locked
    one it is neither, and the other session hears nothing."""
    rig = unpolled
    other = rig.client.post(
        "/api/auth", json={"method": "pin", "pin": rig.pin.current, "device_name": "phone"}
    ).json()["token"]
    engine = rig.client.app.state.web.deps.engine  # type: ignore[attr-defined]  # test reaches into the app context
    from jailbee.web import card_settings

    before = card_settings.load(engine)
    with rig.connect() as locked_ws, rig.connect() as other_ws:
        locked = open_socket(rig, locked_ws)
        other_ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": other}))
        listener = Reader(other_ws)
        for reader in (locked, listener):
            assert reader.next_type() == "hello"
            assert reader.next_type() == "front_page"
        rig.lock()

        locked_ws.send_text(
            json.dumps(
                {
                    "type": "set_card_settings",
                    "v": PROTOCOL_VERSION,
                    "request_id": "r1",
                    "popup": ["agent"],
                }
            )
        )

        assert locked.next_type() == "locked"
        listener.assert_quiet()
        locked.assert_quiet()
    assert card_settings.load(engine) == before


def test_the_outbox_itself_drops_everything_while_locked() -> None:
    """The guard in `_Outbox.send` is the last line: it must hold with no
    gate, push loop or receive path in front of it."""
    import asyncio

    from jailbee.web.protocol import Unlocked
    from jailbee.web.routes.ws_routes import _Outbox

    class FakeWs:
        def __init__(self) -> None:
            self.frames: list[str] = []

        async def send_text(self, text: str) -> None:
            self.frames.append(text)

    async def scenario() -> list[str]:
        ws = FakeWs()
        outbox = _Outbox(ws)  # type: ignore[arg-type]  # only send_text is used
        await outbox.send(Unlocked())
        await outbox.set_locked(True)
        await outbox.send(Unlocked())
        await outbox.send_quietly(Unlocked())
        await outbox.set_locked(False)
        await outbox.send(Unlocked())
        return ws.frames

    frames = asyncio.run(scenario())
    types = [json.loads(f)["type"] for f in frames]
    # data, Locked, (dropped, dropped), Unlocked from set_locked, data
    assert types == ["unlocked", "locked", "unlocked", "unlocked"]


def test_overlapping_session_observations_do_not_undo_a_newer_lock(mocker) -> None:
    import asyncio
    from types import SimpleNamespace

    from jailbee.web.routes import ws_routes

    async def scenario() -> None:
        read_started = asyncio.Event()
        release = asyncio.Event()
        next_started = asyncio.Event()
        frames: list[str] = []
        calls = 0

        async def lookup(_query):
            nonlocal calls
            calls += 1
            if calls == 1:
                read_started.set()
                await release.wait()
                return "active", 0
            return "locked", 0

        async def send_text(text: str) -> None:
            frames.append(json.loads(text)["type"])

        mocker.patch.object(ws_routes, "run_in_threadpool", side_effect=lookup)
        ws = SimpleNamespace(send_text=send_text)
        ctx = SimpleNamespace(deps=SimpleNamespace(auth_enabled=True))
        outbox = ws_routes._Outbox(ws)
        gate = ws_routes._SessionGate(ws, ctx, "test", outbox, mocker.Mock(), unlocks=0)

        async def second():
            next_started.set()
            return await gate.state()

        async with asyncio.timeout(scaled(5)), asyncio.TaskGroup() as group:
            earlier = group.create_task(gate.state())
            await read_started.wait()
            later = group.create_task(second())
            await next_started.wait()
            release.set()
        assert (earlier.result(), later.result()) == ("active", "locked")
        assert frames == ["locked"]
        assert outbox.locked

    asyncio.run(scenario())


class _GatedSocket:
    """Records the frames that went out; `stall` holds the next one back."""

    def __init__(self) -> None:
        self.frames: list[str] = []
        self.stalled = asyncio.Event()
        self._stall = False

    def stall(self) -> None:
        """Hold the next frame until its sender is cancelled."""
        self._stall = True

    async def send_text(self, text: str) -> None:
        if self._stall:
            self._stall = False
            self.stalled.set()
            await asyncio.Event().wait()
        self.frames.append(json.loads(text)["type"])


class _GateRig:
    """A `_SessionGate` whose next look sees what `sees` says."""

    def __init__(self, mocker: Any) -> None:
        from jailbee.web.routes import ws_routes

        self.sees: tuple[str, int] = ("active", 0)

        async def lookup(_query: Any) -> tuple[str, int]:
            return self.sees

        mocker.patch.object(ws_routes, "run_in_threadpool", side_effect=lookup)
        self.ws = _GatedSocket()
        self.subscriber = mocker.Mock()
        self.outbox = ws_routes._Outbox(self.ws)  # type: ignore[arg-type]  # only send_text is used
        ctx = SimpleNamespace(deps=SimpleNamespace(auth_enabled=True))
        self.gate = ws_routes._SessionGate(
            self.ws,  # type: ignore[arg-type]  # only send_text is used
            ctx,  # type: ignore[arg-type]  # only deps.auth_enabled is used
            "test",
            self.outbox,
            self.subscriber,
            unlocks=0,
        )

    async def data(self) -> None:
        await self.outbox.send(ClearFinishedResult(request_id="data"))

    async def look_and_be_cancelled(self, at: str) -> None:
        """One look at the session, by a task that is cancelled ``at`` its notice."""
        if at == "waiting to send":
            async with self.outbox._lock:  # as another send on its way holds it
                look = asyncio.create_task(self.gate.state())
                # Nothing but that lock can stop it: a few turns take it there.
                for _ in range(20):
                    await asyncio.sleep(0)
                await self._cancel(look)
        else:
            self.ws.stall()
            look = asyncio.create_task(self.gate.state())
            await self.ws.stalled.wait()
            await self._cancel(look)
        self.ws.frames.clear()

    async def _cancel(self, look: asyncio.Task[Any]) -> None:
        assert not look.done()
        look.cancel()
        with pytest.raises(asyncio.CancelledError):
            await look


CANCELLED_AT = ["waiting to send", "sending"]


@pytest.mark.parametrize("at", CANCELLED_AT)
@pytest.mark.parametrize("lock_seen", [True, False])
def test_an_unlock_first_seen_by_a_cancelled_task_is_told_by_the_next_look(
    mocker: Any, at: str, lock_seen: bool
) -> None:
    """A transcript follower is cancelled when its page is left (#289)."""

    async def scenario() -> None:
        rig = _GateRig(mocker)
        if lock_seen:
            rig.sees = ("locked", 0)
            await rig.gate.state()
        rig.sees = ("active", 1)
        await rig.look_and_be_cancelled(at)
        if lock_seen:
            await rig.data()
            assert rig.ws.frames == [], "the browser still takes itself for locked"

        assert await rig.gate.state() == "active"

        assert rig.ws.frames == ["unlocked"]
        assert rig.outbox.unlocked_since_push, "the push loop sends everything afresh"
        rig.subscriber.notify.assert_called()
        await rig.data()
        await rig.gate.state()
        assert rig.ws.frames == ["unlocked", "clear_finished_result"], "told once, then data"

    asyncio.run(asyncio.wait_for(scenario(), scaled(10)))


@pytest.mark.parametrize("at", CANCELLED_AT)
@pytest.mark.parametrize("unlocks", [0, 1])
def test_a_lock_first_seen_by_a_cancelled_task_lets_no_data_past(
    mocker: Any, at: str, unlocks: int
) -> None:
    async def scenario() -> None:
        rig = _GateRig(mocker)
        rig.sees = ("locked", unlocks)
        await rig.look_and_be_cancelled(at)

        await rig.data()
        assert rig.ws.frames == []
        assert await rig.gate.state() == "locked"
        await rig.data()
        await rig.gate.state()
        assert rig.ws.frames == ["locked"], "told once"

        rig.sees = ("active", unlocks + 1)
        await rig.gate.state()
        await rig.data()
        assert rig.ws.frames == ["locked", "unlocked", "clear_finished_result"]

    asyncio.run(asyncio.wait_for(scenario(), scaled(10)))


@pytest.mark.parametrize("at", CANCELLED_AT)
def test_a_lock_gone_again_after_a_cancelled_look_does_not_leave_the_socket_quiet(
    mocker: Any, at: str
) -> None:
    """Without an unlock to count: the wall clock went back over the idle time."""

    async def scenario() -> None:
        rig = _GateRig(mocker)
        rig.sees = ("locked", 0)
        await rig.look_and_be_cancelled(at)

        rig.sees = ("active", 0)
        await rig.gate.state()
        await rig.data()

        assert rig.ws.frames == ["unlocked", "clear_finished_result"]

    asyncio.run(asyncio.wait_for(scenario(), scaled(10)))


@pytest.mark.parametrize("at", CANCELLED_AT)
def test_a_relock_after_a_cancelled_unlock_lets_no_data_past(mocker: Any, at: str) -> None:
    async def scenario() -> None:
        rig = _GateRig(mocker)
        rig.sees = ("locked", 0)
        await rig.gate.state()
        rig.sees = ("active", 1)
        await rig.look_and_be_cancelled(at)

        rig.sees = ("locked", 1)
        await rig.gate.state()
        await rig.data()

        assert "clear_finished_result" not in rig.ws.frames

        rig.sees = ("active", 2)
        await rig.gate.state()
        assert rig.ws.frames[-1] == "unlocked"

    asyncio.run(asyncio.wait_for(scenario(), scaled(10)))


ACTING_REQUESTS = {
    "close_agent_session": {
        "container": "alpha-orch",
        "session_id": "0f9e8d7c-1234-4abc-9def-0123456789ab",
    },
    # a profile save: not held by the one-grant-change-at-a-time guard
    "edit_orchestration": {"name": "alpha-orch", "edit": {"kind": "save_profile", "name": "keep"}},
}


@pytest.fixture
def acting() -> Iterator[Rig]:
    """A rig whose policy lets the closing and grant-editing requests run.

    Its lock watcher never ticks after its first look, so only the receive
    path's own session check can stop a request.
    """
    group = repo_group("alpha", container("alpha-orch", grant=GrantView(4, (), (), False, ())))
    r = Rig(
        3600,
        factory=FakeSourceFactory(initial=snapshot_of(group)),
        action_policy=RemoteWebConfig(commands={"mode": "full"}, orchestration="ssh"),
    )
    yield r
    r.client.__exit__(None, None, None)


def _request(ws: Any, kind: str, request_id: str) -> None:
    ws.send_text(
        json.dumps(
            {"type": kind, "v": PROTOCOL_VERSION, "request_id": request_id, **ACTING_REQUESTS[kind]}
        )
    )


@pytest.mark.parametrize("kind", sorted(ACTING_REQUESTS))
@pytest.mark.parametrize("revoked", [False, True])
def test_closing_or_editing_from_a_locked_or_revoked_socket_runs_nothing(
    acting: Rig, kind: str, revoked: bool
) -> None:
    rig = acting
    with rig.connect() as ws:
        reader = open_socket(rig, ws)
        assert reader.next_type() == "hello"
        # Finish the initial view before testing the revoked socket's next response.
        while reader.next_type() != "front_page":
            pass
        # the request runs from an open socket: the refusal below is the lock's
        _request(ws, kind, "open")
        reply = reader.next()
        while reply["type"] not in {"action_started", "action_rejected"}:
            reply = reader.next()
        assert reply["type"] == "action_started", reply
        runs = len(rig.factory.only.runs)
        assert runs == 1
        rig.factory.only.runs.clear()

        if revoked:
            rig.client.app.state.web.sessions.revoke(rig.token)  # type: ignore[attr-defined]  # test reaches into the app context
        else:
            rig.lock()
        _request(ws, kind, "after")
        if revoked:
            closed = reader.next()
            assert isinstance(closed, WebSocketDisconnect), closed
            assert closed.code == 4001
        else:
            time.sleep(0.3)
            while True:
                try:
                    item = reader.next(timeout=scaled(0.1))
                except AssertionError:
                    break
                assert item["type"] not in {"action_started", "action_rejected"}, item
    assert rig.factory.only.runs == []
