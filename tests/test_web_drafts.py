"""Shared message drafts over `/api/ws`: relayed, scoped, never echoed.

Two browser connections on one web server, the state service's draft store
standing in through the fake source (the real `DraftStore`), and transcripts
in a temporary config home so the connections can follow sessions.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import DraftKey, DraftUpdate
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


def write(ws: WebSocketTestSession, content: str, revision: int, **target: Any) -> None:
    ws.send_json(
        {
            "type": "draft_update",
            "v": PROTOCOL_VERSION,
            "key": key(**target),
            "content": content,
            "client_revision": revision,
        }
    )


def next_of(ws: WebSocketTestSession, *types: str) -> dict[str, Any]:
    """The next message of one of ``types``, skipping pages, appends and the like."""
    while (message := ws.receive_json())["type"] not in types:
        pass
    return message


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
        assert next_of(phone, "draft_ack", "draft") == {
            "type": "draft_ack",
            "v": PROTOCOL_VERSION,
            "key": key(),
            "client_revision": 1,
        }
        assert draft(desk) == (key(), "half a thought")
        write(desk, "half a thought, finished", 1)
        assert next_of(desk, "draft_ack", "draft")["type"] == "draft_ack"
        # Pushes are ordered per connection: an echo of the phone's own write
        # would have come before the desk's newer one.
        assert draft(phone) == (key(), "half a thought, finished")
        write(phone, "", 2)
        assert next_of(phone, "draft_ack", "draft")["client_revision"] == 2
        assert draft(desk) == (key(), "")


@pytest.mark.timeout(10)
def test_a_reconnecting_device_gets_the_current_draft(client, factory) -> None:
    with connect(client) as phone:
        subscribe(phone)
        draft(phone)
        write(phone, "keep me", 1)
        next_of(phone, "draft_ack")
    with connect(client) as desk:
        subscribe(desk)
        message = next_of(desk, "draft")
        assert (message["content"], message["revision"]) == ("keep me", 1)


@pytest.mark.timeout(10)
def test_a_device_on_another_session_does_not_receive_the_draft(client) -> None:
    with connect(client) as phone, connect(client) as desk:
        subscribe(phone)
        subscribe(desk, OTHER)
        assert draft(desk) == (key(OTHER), "")
        write(phone, "for this session only", 1)
        next_of(phone, "draft_ack")
        write(phone, "for the other session", 1, session=OTHER)
        next_of(phone, "draft_ack")
        assert draft(desk) == (key(OTHER), "for the other session")


@pytest.mark.timeout(10)
def test_a_draft_for_a_hidden_repository_is_refused(client, factory) -> None:
    with connect(client) as phone:
        write(phone, "smuggled", 1, prefix="secret")
        write(phone, "allowed", 2)
        next_of(phone, "draft_ack")
        assert [update.content for update in factory.drafts.updates] == ["allowed"]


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
        factory.only.drafts_down = True
        write(phone, "offline at the service", 1)
        wait_until(lambda: factory.only.refused_drafts == 1)
        factory.only.drafts_down = False
        factory.push(snapshot("alpha-one"))
        wait_until(
            lambda: [u.content for u in factory.drafts.updates] == ["offline at the service"]
        )
        assert next_of(phone, "draft_ack")["client_revision"] == 1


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
        assert draft(desk) == (key(message="m-12"), ANSWERS)
        # Submitting (or discarding) on the desk is an empty update: the phone hears the clear.
        write(desk, "", 1, message="m-12")
        assert next_of(desk, "draft_ack", "draft")["type"] == "draft_ack"
        assert draft(phone) == (key(message="m-12"), "")


@pytest.mark.timeout(10)
def test_a_message_draft_and_an_answer_session_of_one_session_are_separate(
    client, factory
) -> None:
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

    def update_draft(update: DraftUpdate) -> None:
        storing.set()
        release.wait(5)
        stored.append(update.content)

    source = SimpleNamespace(
        update_draft=update_draft, drafts=lambda: {}, draft_ack=lambda key, origin: None
    )
    ctx = SimpleNamespace(
        hub=SimpleNamespace(connected=True, source=source),
        scope=SimpleNamespace(allows=lambda prefix: True),
    )
    follows = SimpleNamespace(sessions=lambda: set())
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
