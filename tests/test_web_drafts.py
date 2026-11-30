"""Shared message drafts over `/api/ws`: relayed, scoped, never echoed.

Two browser connections on one web server, the state service's draft store
standing in through the fake source (the real `DraftStore`), and transcripts
in a temporary config home so the connections can follow sessions.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.drafts import DraftOutcome, DraftView
from jailbee.state_service.protocol import Draft, DraftKey, DraftUpdate
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    FakeWatchFactory,
    commands_disabled_web_config,
    pin_sequence,
    snapshot,
    wait_until,
)

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION = "33333333-3333-4333-8333-333333333333"
OTHER = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def factory() -> FakeSourceFactory:
    return FakeSourceFactory(drafts_synced=True)


@pytest.fixture
def client(tmp_path: Path, factory: FakeSourceFactory) -> Iterator[tuple[TestClient, str]]:
    home = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, home)
    (home / "projects" / "-work-repo" / f"{SESSION}.jsonl").write_text(
        json.dumps(
            {
                "uuid": "r0000001-0000-4000-8000-000000000000",
                "timestamp": "2026-11-02T10:00:01.000Z",
                "sessionId": SESSION,
                "type": "user",
                "message": {"role": "user", "content": "Fix the login"},
            }
        )
        + "\n"
    )
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    homes = {"alpha": [("claude", home)], "secret": [("claude", home)]}
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
        agent_homes=homes.get,
        file_watch=FakeWatchFactory(),
        agent_chat=False,
    )
    with TestClient(create_app(deps)) as test_client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = test_client.post("/api/auth", json=body).json()["token"]
        yield test_client, token


@contextmanager
def connect(client: tuple[TestClient, str]) -> Iterator[WebSocketTestSession]:
    test_client, token = client
    with test_client.websocket_connect("/api/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
        assert ws.receive_json()["type"] == "hello"
        yield ws


def key(
    session: str = SESSION, prefix: str = "alpha", message: str | None = None
) -> dict[str, Any]:
    return {"prefix": prefix, "agent": "claude", "session_id": session, "message_id": message}


def subscribe(ws: WebSocketTestSession, session: str = SESSION) -> None:
    follow = {"prefix": "alpha", "agent": "claude", "session_id": session}
    ws.send_json({"type": "subscribe", "v": PROTOCOL_VERSION, "key": follow, "offset": 0})


def unsubscribe(ws: WebSocketTestSession, session: str = SESSION) -> None:
    follow = {"prefix": "alpha", "agent": "claude", "session_id": session}
    ws.send_json({"type": "unsubscribe", "v": PROTOCOL_VERSION, "key": follow})


def write(
    ws: WebSocketTestSession, content: str, revision: int, base: int = 0, **target: Any
) -> None:
    ws.send_json(
        {
            "type": "draft_update",
            "v": PROTOCOL_VERSION,
            "key": key(**target),
            "content": content,
            "client_revision": revision,
            "base_revision": base,
        }
    )


WAIT_SECONDS = 5.0


async def _receive_within(stream: Any, seconds: float) -> Any:
    with anyio.move_on_after(seconds):
        return await stream.receive()
    return None


def next_of(ws: WebSocketTestSession, *types: str, within: float = WAIT_SECONDS) -> dict[str, Any]:
    """The next message of one of ``types``, skipping pages, appends and the
    like; fails, naming what came instead, when none arrives ``within`` seconds."""
    deadline = time.monotonic() + within
    skipped: list[str] = []
    while True:
        remaining = deadline - time.monotonic()
        # The session's receive stream, read with a deadline: `receive_json` blocks forever.
        raw = ws.portal.call(_receive_within, ws._send_rx, max(remaining, 0.0))
        if raw is None:
            pytest.fail(f"no {' or '.join(types)} within {within}s; skipped {skipped}")
        assert raw["type"] == "websocket.send", f"socket closed waiting for {types}: {raw}"
        message: dict[str, Any] = json.loads(raw["text"])
        if message["type"] in types:
            return message
        skipped.append(message["type"])


def nothing_of(ws: WebSocketTestSession, *types: str, within: float = 0.5) -> None:
    """No message of ``types`` arrives within ``within`` seconds."""
    deadline = time.monotonic() + within
    while (remaining := deadline - time.monotonic()) > 0:
        raw = ws.portal.call(_receive_within, ws._send_rx, remaining)
        if raw is None:
            return
        message = json.loads(raw["text"])
        assert message["type"] not in types, f"unexpected {message}"


def draft(ws: WebSocketTestSession) -> tuple[dict[str, Any], str]:
    message = next_of(ws, "draft")
    return message["key"], message["content"]


@pytest.mark.timeout(10)
def test_a_draft_reaches_the_other_device_and_only_an_ack_its_writer(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        assert draft(phone) == (key(), "")
        assert draft(desk) == (key(), "")
        write(phone, "half a thought", 1)
        ack = next_of(phone, "draft_ack", "draft")
        assert ack == {
            "type": "draft_ack",
            "v": PROTOCOL_VERSION,
            "key": key(),
            "client_revision": 1,
            "refused": False,
            "revision": ack["revision"],
            "stale": False,
        }
        shown = next_of(desk, "draft")
        assert (shown["key"], shown["content"]) == (key(), "half a thought")
        assert shown["revision"] == ack["revision"] > 0
        write(desk, "half a thought, finished", 1, base=shown["revision"])
        assert next_of(desk, "draft_ack", "draft")["type"] == "draft_ack"
        # Pushes are ordered per connection: an echo of the phone's own write
        # would have come before the desk's newer one.
        finished = next_of(phone, "draft")
        assert (finished["key"], finished["content"]) == (key(), "half a thought, finished")
        write(phone, "", 2, base=finished["revision"])
        assert next_of(phone, "draft_ack", "draft")["client_revision"] == 2
        assert draft(desk) == (key(), "")


@pytest.mark.timeout(10)
def test_a_reconnecting_device_gets_the_current_draft(client, factory) -> None:
    with connect(client) as phone:
        subscribe(phone)
        draft(phone)
        write(phone, "keep me", 1)
        stored = next_of(phone, "draft_ack")["revision"]
    with connect(client) as desk:
        subscribe(desk)
        message = next_of(desk, "draft")
        assert (message["content"], message["revision"]) == ("keep me", stored)


@pytest.mark.timeout(10)
def test_a_device_on_another_session_does_not_receive_the_draft(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk, OTHER)
        subscribe(phone, OTHER)
        assert draft(desk) == (key(OTHER), "")
        write(phone, "for this session only", 1)
        next_of(phone, "draft_ack")
        write(phone, "for the other session", 1, session=OTHER)
        next_of(phone, "draft_ack")
        assert draft(desk) == (key(OTHER), "for the other session")


@pytest.mark.timeout(10)
def test_a_draft_for_a_hidden_repository_is_refused(client, factory) -> None:
    with connect(client) as phone:
        subscribe(phone)
        write(phone, "smuggled", 1, prefix="secret")
        refused = next_of(phone, "draft_ack")
        assert (refused["key"], refused["client_revision"], refused["refused"]) == (
            key(prefix="secret"),
            1,
            True,
        )
        write(phone, "allowed", 2)
        assert next_of(phone, "draft_ack")["refused"] is False
        assert [update.content for update in factory.drafts.updates] == ["allowed"]


@pytest.mark.timeout(10)
def test_a_draft_over_the_length_cap_is_refused_not_left_waiting(client, factory) -> None:
    from jailbee.state_service.drafts import MAX_DRAFT_CHARS

    with connect(client) as phone:
        write(phone, "x" * (MAX_DRAFT_CHARS + 1), 3)
        ack = next_of(phone, "draft_ack")
        assert (ack["client_revision"], ack["refused"]) == (3, True)
        assert factory.drafts.updates == []


@pytest.mark.timeout(10)
def test_a_write_the_service_refuses_is_refused_to_the_browser(client, factory) -> None:
    factory.drafts.refused_prefixes.add("alpha")
    with connect(client) as phone:
        subscribe(phone)
        write(phone, "not in the service's scope", 4)
        ack = next_of(phone, "draft_ack")
        assert (ack["key"], ack["client_revision"], ack["refused"]) == (key(), 4, True)


@pytest.mark.timeout(10)
def test_writes_waiting_on_the_service_are_bounded(client, factory, monkeypatch) -> None:
    monkeypatch.setattr("jailbee.web.ws_drafts.MAX_WAITING_WRITES", 2)
    with connect(client) as phone:
        wait_until(lambda: len(factory.made) == 1)
        factory.only.drafts_down = True
        write(phone, "one", 1)
        write(phone, "two", 2, session=OTHER)
        write(phone, "one, again", 3)  # replaces a waiting write: no more of them
        write(phone, "three", 4, message="m-1")
        ack = next_of(phone, "draft_ack")
        assert (ack["key"], ack["client_revision"], ack["refused"]) == (
            key(message="m-1"),
            4,
            True,
        )


@pytest.mark.timeout(10)
def test_a_write_lost_in_the_service_is_sent_again_after_it_reconnects(client, factory) -> None:
    with connect(client) as phone:
        wait_until(lambda: len(factory.made) == 1)
        subscribe(phone)
        factory.drafts.losing = True  # sent, then the service dies before storing it
        write(phone, "lost once", 1)
        factory.push(snapshot("alpha-one"))
        nothing_of(phone, "draft_ack")
        factory.drafts.losing = False
        factory.only.draft_connection += 1  # reconnected, its replay in
        factory.push(snapshot("alpha-one"))
        assert next_of(phone, "draft_ack")["client_revision"] == 1
        assert [update.content for update in factory.drafts.updates] == ["lost once"]


@pytest.mark.timeout(10)
def test_no_draft_is_shown_before_the_service_replay(client, factory) -> None:
    stored = DraftUpdate(DraftKey("alpha", "claude", SESSION), "stored", "elsewhere", 1)
    factory.drafts.store.update(stored, datetime.now(UTC))
    with connect(client) as desk:
        wait_until(lambda: len(factory.made) == 1)
        factory.only.drafts_synced = False
        subscribe(desk)
        next_of(desk, "append")
        factory.only.drafts_synced = True
        factory.push(snapshot("alpha-one"))
        # The first draft the desk hears is the stored one, never a premature empty one.
        assert draft(desk) == (key(), "stored")


@pytest.mark.timeout(10)
def test_a_write_the_service_could_not_take_is_retried(client, factory) -> None:
    with connect(client) as phone:
        wait_until(lambda: len(factory.made) == 1)
        subscribe(phone)
        factory.only.drafts_down = True
        write(phone, "offline at the service", 1)
        wait_until(lambda: factory.only.refused_drafts >= 1)
        factory.only.drafts_down = False
        factory.push(snapshot("alpha-one"))
        wait_until(
            lambda: [u.content for u in factory.drafts.updates] == ["offline at the service"]
        )
        assert next_of(phone, "draft_ack")["client_revision"] == 1


@pytest.mark.timeout(10)
def test_a_cleared_message_draft_reaches_the_other_device(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(phone)
        draft(desk)
        write(phone, "about to send", 1)
        assert draft(desk) == (key(), "about to send")
        write(phone, "", 2)  # sent: the message draft is cleared
        message = next_of(desk, "draft")
        assert (message["key"], message["content"]) == (key(), "")
        assert message["revision"] > 0  # a clear, not "nothing stored"


@pytest.mark.timeout(10)
def test_a_pruned_draft_reaches_a_browser_as_nothing_stored_not_a_clear(client, factory) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(desk)
        write(phone, ANSWERS, 1, message="m-12")
        assert draft(desk) == (key(message="m-12"), ANSWERS)
        stored = DraftKey("alpha", "claude", SESSION, "m-12")
        del factory.drafts.store.entries[stored]  # the service's retention dropped it
        factory.push(snapshot("alpha-one"))
        message = next_of(desk, "draft")
        assert (message["key"], message["content"], message["revision"]) == (
            key(message="m-12"),
            "",
            0,
        )


ANSWERS = json.dumps(
    {"sourceText": "Q12", "answers": [{"value": "a", "note": "canary first"}], "open": 12}
)


@pytest.mark.timeout(10)
def test_an_answer_session_reaches_the_other_device_and_a_submit_clears_both(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(phone)
        draft(desk)
        write(phone, ANSWERS, 1, message="m-12")
        assert next_of(phone, "draft_ack", "draft")["key"] == key(message="m-12")
        shown = next_of(desk, "draft")
        assert (shown["key"], shown["content"]) == (key(message="m-12"), ANSWERS)
        # Submitting (or discarding) on the desk is an empty update: the phone hears the clear.
        write(desk, "", 1, base=shown["revision"], message="m-12")
        assert next_of(desk, "draft_ack", "draft")["type"] == "draft_ack"
        assert draft(phone) == (key(message="m-12"), "")


@pytest.mark.timeout(10)
def test_a_message_draft_and_an_answer_session_of_one_session_are_separate(client, factory) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(desk)
        write(phone, "free text", 1)
        assert draft(desk) == (key(), "free text")
        write(phone, ANSWERS, 2, message="m-12")
        assert draft(desk) == (key(message="m-12"), ANSWERS)
        write(phone, "", 3, message="m-12")
        assert draft(desk) == (key(message="m-12"), "")
        # Each write stored once, though the receive and push tasks both flush.
        assert [update.content for update in factory.drafts.updates] == ["free text", ANSWERS, ""]
    with connect(client) as laptop:
        subscribe(laptop)
        shown = {json.dumps(k, sort_keys=True): c for k, c in (draft(laptop), draft(laptop))}
        assert shown == {
            json.dumps(key(), sort_keys=True): "free text",
            json.dumps(key(message="m-12"), sort_keys=True): "",
        }


@pytest.mark.timeout(10)
def test_resubscribing_without_a_push_in_between_shows_the_current_draft_again(
    client, factory
) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(phone)
        draft(desk)
        write(phone, "first", 1)
        assert draft(desk) == (key(), "first")
        # Pushes find nothing while the service is unsynced: A -> B -> A happens
        # within the connection with no draft push between the steps.
        factory.only.drafts_synced = False
        unsubscribe(desk)
        subscribe(desk, OTHER)
        unsubscribe(desk, OTHER)
        subscribe(desk)
        next_of(desk, "append")
        factory.only.drafts_synced = True
        factory.push(snapshot("alpha-one"))
        # The re-subscribed session's draft comes again, ahead of the first
        # front page the same wake sends.
        message = next_of(desk, "draft", "front_page")
        assert (message["type"], message.get("key"), message.get("content")) == (
            "draft",
            key(),
            "first",
        )


def test_a_write_is_stored_once_while_the_push_task_flushes_too() -> None:
    """The receive task's flush and the push task's flush overlap: the write
    the first one is still storing must not be stored again by the second."""
    import asyncio
    import threading
    from types import SimpleNamespace

    from jailbee.web.protocol import DraftUpdate as WireUpdate
    from jailbee.web.ws_drafts import ConnectionDrafts

    storing = threading.Event()
    release = threading.Event()
    stored: list[str] = []

    def update_draft(update: DraftUpdate) -> int:
        storing.set()
        release.wait(5)
        stored.append(update.content)
        return 1

    source = SimpleNamespace(
        update_draft=update_draft, draft_view=lambda origin: DraftView({}, {}, 1)
    )
    ctx = SimpleNamespace(
        hub=SimpleNamespace(connected=True, source=source),
        scope=SimpleNamespace(allows=lambda prefix: True),
    )
    from jailbee.web.ws_follow import SessionRef

    follows = SimpleNamespace(sessions=lambda: {SessionRef("alpha", "claude", SESSION)})
    subscriber = SimpleNamespace(notify=lambda: None)

    async def send(message: Any) -> None:
        pass

    async def scenario() -> None:
        # Duck-typed stand-ins for the web context, follows and subscriber.
        drafts = ConnectionDrafts(ctx, send, follows, subscriber)  # type: ignore[arg-type]
        message = WireUpdate.model_validate(
            {"key": key(), "content": "once", "client_revision": 1, "v": PROTOCOL_VERSION}
        )
        writing = asyncio.create_task(drafts.update(message))
        await asyncio.to_thread(storing.wait, 5)
        pushing = asyncio.create_task(drafts.push())
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.wait_for(asyncio.gather(writing, pushing), 5)

    asyncio.run(scenario())
    assert stored == ["once"]


def test_an_ack_never_comes_before_an_older_draft_its_write_replaced() -> None:
    """The connection's own write lands at the service just after a push read
    the drafts. The browser must not get that write's ack and then the older
    remote draft it replaced: having stopped waiting, it would show the older
    text over its newer one."""
    import asyncio
    from types import SimpleNamespace

    from jailbee.web.protocol import DraftAck, DraftState
    from jailbee.web.protocol import DraftUpdate as WireUpdate
    from jailbee.web.ws_drafts import ConnectionDrafts
    from jailbee.web.ws_follow import SessionRef

    stored = DraftKey("alpha", "claude", SESSION)
    at = datetime.now(UTC)
    older = Draft(stored, "older remote", 5, "other-tab", 9, at)
    views: list[DraftView] = [DraftView({stored: older}, {}, 1)]

    def draft_view(origin: str) -> DraftView:
        view = views[0]
        # The own write lands right after this read.
        mine = Draft(stored, "newer mine", 6, origin, 1, at)
        views[0] = DraftView({stored: mine}, {stored: DraftOutcome(1)}, 1)
        return view

    source = SimpleNamespace(update_draft=lambda update: 1, draft_view=draft_view)
    ctx = SimpleNamespace(
        hub=SimpleNamespace(connected=True, source=source),
        scope=SimpleNamespace(allows=lambda prefix: True),
    )
    follows = SimpleNamespace(sessions=lambda: {SessionRef("alpha", "claude", SESSION)})
    subscriber = SimpleNamespace(notify=lambda: None)
    sent: list[str] = []

    async def send(message: Any) -> None:
        if isinstance(message, DraftAck):
            sent.append(f"ack {message.client_revision}")
        elif isinstance(message, DraftState):
            sent.append(f"draft {message.content}")

    async def scenario() -> None:
        # Duck-typed stand-ins for the web context, follows and subscriber.
        drafts = ConnectionDrafts(ctx, send, follows, subscriber)  # type: ignore[arg-type]
        await drafts.update(
            WireUpdate.model_validate(
                {"key": key(), "content": "newer mine", "client_revision": 1, "v": PROTOCOL_VERSION}
            )
        )
        await drafts.push()
        await drafts.push()

    asyncio.run(scenario())
    # While the browser still waits for its write it ignores the older draft.
    assert sent == ["draft older remote", "ack 1"]


@pytest.mark.timeout(10)
def test_a_write_based_on_an_older_draft_is_stale_and_the_stored_copy_follows(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk)
        draft(phone)
        assert draft(desk) == (key(), "")
        write(phone, "newer, on the phone", 1)
        stored = next_of(phone, "draft_ack")["revision"]
        assert draft(desk) == (key(), "newer, on the phone")
        # The desk's edit was based on nothing stored (offline, say): it loses.
        write(desk, "older, on the desk", 1, base=0)
        ack = next_of(desk, "draft_ack")
        assert (ack["refused"], ack["stale"]) == (True, True)
        # Shown before, but the stored copy comes again for the desk to take.
        message = next_of(desk, "draft")
        assert (message["key"], message["content"], message["revision"]) == (
            key(),
            "newer, on the phone",
            stored,
        )
        nothing_of(phone, "draft")


@pytest.mark.timeout(10)
def test_a_write_before_its_session_is_followed_is_stored_once_it_is(client, factory) -> None:
    with connect(client) as phone:
        wait_until(lambda: len(factory.made) == 1)
        write(phone, "sent before the subscribe", 1)
        nothing_of(phone, "draft_ack")
        assert factory.drafts.updates == []
        subscribe(phone)
        ack = next_of(phone, "draft_ack")
        assert (ack["client_revision"], ack["refused"]) == (1, False)
        assert [u.content for u in factory.drafts.updates] == ["sent before the subscribe"]


@pytest.mark.timeout(10)
def test_a_write_to_a_session_never_followed_is_never_stored(client, factory) -> None:
    with connect(client) as phone:
        subscribe(phone)
        draft(phone)
        for revision, message in enumerate(("junk-1", "junk-2"), start=1):
            write(phone, "junk", revision, session=OTHER, message=message)
        factory.push(snapshot("alpha-one"))
        nothing_of(phone, "draft_ack")
        assert factory.drafts.updates == []


def test_a_followed_session_outside_the_scope_shows_no_draft() -> None:
    """Followed sessions are in scope today; the push filters on scope itself,
    so a session that leaves the scope is not shown its drafts."""
    import asyncio
    from types import SimpleNamespace

    from jailbee.web.protocol import DraftState
    from jailbee.web.ws_drafts import ConnectionDrafts
    from jailbee.web.ws_follow import SessionRef

    hidden = DraftKey("secret", "claude", SESSION)
    visible = DraftKey("alpha", "claude", SESSION)
    at = datetime.now(UTC)
    drafts_view = DraftView(
        {
            hidden: Draft(hidden, "hidden", 5, "other-tab", 1, at),
            visible: Draft(visible, "visible", 6, "other-tab", 1, at),
        },
        {},
        1,
    )
    source = SimpleNamespace(update_draft=lambda update: 1, draft_view=lambda origin: drafts_view)
    ctx = SimpleNamespace(
        hub=SimpleNamespace(connected=True, source=source),
        scope=SimpleNamespace(allows=lambda prefix: prefix != "secret"),
    )
    follows = SimpleNamespace(sessions=lambda: {SessionRef.of(hidden), SessionRef.of(visible)})
    sent: list[str] = []

    async def send(message: Any) -> None:
        if isinstance(message, DraftState):
            sent.append(message.content)

    async def scenario() -> None:
        # Duck-typed stand-ins for the web context, follows and subscriber.
        drafts = ConnectionDrafts(ctx, send, follows, SimpleNamespace(notify=lambda: None))  # type: ignore[arg-type]
        await drafts.push()

    asyncio.run(scenario())
    assert sent == ["visible"]


@pytest.mark.timeout(10)
def test_a_tab_s_write_stored_before_its_connection_dropped_does_not_make_it_stale(
    client,
) -> None:
    def tab_write(ws: WebSocketTestSession, content: str, revision: int, base: int) -> None:
        ws.send_json(
            {
                "type": "draft_update",
                "v": PROTOCOL_VERSION,
                "key": key(),
                "content": content,
                "client_revision": revision,
                "base_revision": base,
                "writer": "tab-1",
            }
        )

    with connect(client) as phone:
        subscribe(phone)
        draft(phone)
        tab_write(phone, "typed", 1, 0)
        next_of(phone, "draft_ack")  # the ack the tab never got
    with connect(client) as phone_again:
        subscribe(phone_again)
        tab_write(phone_again, "typed, and more offline", 2, 0)
        ack = next_of(phone_again, "draft_ack")
        assert (ack["refused"], ack["stale"]) == (False, False)


@pytest.mark.timeout(10)
def test_a_waiting_write_is_refused_when_its_session_cannot_be_followed(client, factory) -> None:
    gone = "99999999-9999-4999-8999-999999999999"
    with connect(client) as phone:
        write(phone, "for a session that ended", 1, session=gone)
        nothing_of(phone, "draft_ack")
        subscribe(phone, gone)
        assert next_of(phone, "subscribe_error")["type"] == "subscribe_error"
        ack = next_of(phone, "draft_ack")
        assert (ack["key"], ack["refused"]) == (key(gone), True)
        assert factory.drafts.updates == []
