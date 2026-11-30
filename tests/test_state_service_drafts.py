"""Shared message drafts, through the state service's client seam and the store."""

from __future__ import annotations

import queue
from datetime import timedelta

from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.state_service.client import StateClient
from jailbee.state_service.drafts import (
    MAX_DRAFT_AGE,
    MAX_DRAFT_CHARS,
    MAX_DRAFTS,
    DraftOutcome,
    DraftStore,
)
from jailbee.state_service.protocol import DraftKey, DraftUpdate, Snapshot
from tests.test_state_server import T0, Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture

draft_socket = _socket_fixture

KEY = DraftKey("alpha", "claude", "session-1")
OTHER_SESSION = DraftKey("alpha", "claude", "session-2")
HIDDEN = DraftKey("secret", "claude", "session-1")


class Gathered:
    def __init__(self) -> None:
        self.pending: queue.Queue[Snapshot] = queue.Queue()
        self.seq = 0

    def take_notifications(self):
        return []

    def tick(self, **kwargs):
        try:
            return self.pending.get_nowait()
        except queue.Empty:
            return None

    def push(self, *prefixes: str, at=None) -> None:
        self.seq += 1
        self.pending.put(snapshot(*prefixes, at=at or T0 + timedelta(seconds=self.seq)))


def snapshot(*prefixes: str, at=T0) -> Snapshot:
    return Snapshot(1, at, True, [RepoGroup(prefix, None, None, []) for prefix in prefixes])


def connect(**kw) -> StateClient:
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.01,), **kw)
    client.start()
    return client


def update(key=KEY, content="hello", origin="tab-a", revision=1) -> DraftUpdate:
    return DraftUpdate(key, content, origin, revision)


def test_a_draft_reaches_every_client_with_its_writer_and_order(draft_socket):
    Running(Gathered(), draft_socket)
    one, two = connect(), connect()
    try:
        wait_until(lambda: one.drafts() == {} and two.drafts() == {}, "draft replays")
        one.update_draft(update(content="first", revision=3))
        wait_until(lambda: KEY in two.drafts(), "the draft at the other client")
        first = two.drafts()[KEY]
        assert (first.content, first.origin, first.client_revision) == ("first", "tab-a", 3)
        two.update_draft(update(content="second", origin="tab-b", revision=1))
        wait_until(lambda: one.drafts()[KEY].content == "second", "the newer write")
        assert one.drafts()[KEY].revision > first.revision
        # Each writer's own write is acknowledged, even once a later write replaced it.
        assert one.draft_view("tab-a").outcomes == {KEY: DraftOutcome(3)}
        assert one.draft_view("tab-b").outcomes == {KEY: DraftOutcome(1)}
        two.update_draft(update(content="", origin="tab-b", revision=2))
        wait_until(lambda: one.drafts()[KEY].content == "", "the clear")
        assert OTHER_SESSION not in one.drafts()
    finally:
        one.close()
        two.close()


def test_a_late_client_gets_the_current_drafts(draft_socket):
    Running(Gathered(), draft_socket)
    one = connect()
    try:
        wait_until(lambda: one.drafts() is not None, "draft replay")
        one.update_draft(update(content="kept"))
        wait_until(lambda: KEY in one.drafts(), "stored")
    finally:
        one.close()
    late = connect()
    try:
        wait_until(lambda: late.drafts() is not None, "late replay")
        assert late.drafts()[KEY].content == "kept"
    finally:
        late.close()


def test_drafts_survive_a_service_restart(draft_socket):
    running = Running(Gathered(), draft_socket, engine=get_engine())
    client = connect()
    try:
        wait_until(lambda: client.drafts() is not None, "draft replay")
        client.update_draft(update(content="persisted", revision=7))
        wait_until(lambda: KEY in client.drafts(), "stored")
        stored = client.drafts()[KEY]
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    draft_socket.unlink(missing_ok=True)
    Running(Gathered(), draft_socket, engine=get_engine())
    client = connect()
    try:
        wait_until(lambda: client.drafts() is not None, "replay after restart")
        assert client.drafts()[KEY] == stored
        # Write order continues after a restart: a new write is newer than the stored one.
        client.update_draft(update(content="after", revision=8))
        wait_until(lambda: client.drafts()[KEY].content == "after", "a write after restart")
        assert client.drafts()[KEY].revision > stored.revision
    finally:
        client.close()


def test_an_excluded_repository_neither_sees_nor_writes_drafts(draft_socket):
    Running(Gathered(), draft_socket)
    scoped = connect(excluded_prefixes=["secret"])
    full = connect()
    try:
        wait_until(lambda: scoped.drafts() is not None and full.drafts() is not None, "replays")
        scoped.update_draft(update(key=HIDDEN, content="refused"))
        full.update_draft(update(key=HIDDEN, content="hidden", origin="tab-b"))
        full.update_draft(update(content="visible", origin="tab-b"))
        wait_until(lambda: KEY in scoped.drafts(), "the visible draft")
        assert HIDDEN not in scoped.drafts()
        wait_until(lambda: KEY in full.drafts(), "the full client's drafts")
        assert full.drafts()[HIDDEN].content == "hidden"
        # The refused writer hears of it; no other client does.
        wait_until(lambda: HIDDEN in scoped.draft_view("tab-a").outcomes, "the refusal")
        assert scoped.draft_view("tab-a").outcomes[HIDDEN] == DraftOutcome(1, refused=True)
        assert full.draft_view("tab-a").outcomes == {}
    finally:
        scoped.close()
        full.close()


def test_an_invalid_write_is_refused_to_its_writer(draft_socket):
    Running(Gathered(), draft_socket)
    client = connect()
    try:
        wait_until(lambda: client.drafts() is not None, "draft replay")
        client.update_draft(update(content="x" * (MAX_DRAFT_CHARS + 1), revision=4))
        wait_until(lambda: KEY in client.draft_view("tab-a").outcomes, "the refusal")
        assert client.draft_view("tab-a").outcomes[KEY] == DraftOutcome(4, refused=True)
        assert KEY not in client.drafts()
        # A later valid write replaces the refusal as the writer's outcome.
        client.update_draft(update(content="fits", revision=5))
        wait_until(lambda: KEY in client.drafts(), "the valid write")
        assert client.draft_view("tab-a").outcomes[KEY] == DraftOutcome(5)
    finally:
        client.close()


def test_drafts_of_a_repository_gone_for_good_are_pruned_for_every_client(draft_socket):
    gathered = Gathered()
    Running(gathered, draft_socket)
    client = connect()
    try:
        wait_until(lambda: client.drafts() is not None, "draft replay")
        client.update_draft(update(content="doomed"))
        client.update_draft(update(key=DraftKey("beta", "claude", "s"), content="stays"))
        wait_until(lambda: len(client.drafts()) == 2, "stored")
        for minute in range(4):
            gathered.push("beta", at=T0 + timedelta(minutes=2 * minute))
        wait_until(lambda: KEY not in client.drafts(), "the pruned draft")
        assert DraftKey("beta", "claude", "s") in client.drafts()
    finally:
        client.close()


# ---- the store's rules ------------------------------------------------------


def test_a_brief_repository_gap_keeps_its_drafts() -> None:
    store = DraftStore()
    store.update(update(), T0)
    # Many gathers, but within minutes: a briefly unloadable repository.
    for second in range(10):
        assert store.observe(snapshot(at=T0 + timedelta(seconds=second))) == []
    # Long ago but only twice: a gather pause, not a removal.
    store2 = DraftStore()
    store2.update(update(), T0)
    store2.observe(snapshot(at=T0))
    assert store2.observe(snapshot(at=T0 + timedelta(hours=1))) == []
    assert store2.observe(snapshot(at=T0 + timedelta(hours=2))) == [KEY]
    # The repository back resets the count.
    store3 = DraftStore()
    store3.update(update(), T0)
    store3.observe(snapshot(at=T0))
    store3.observe(snapshot(at=T0 + timedelta(hours=1)))
    store3.observe(snapshot("alpha", at=T0 + timedelta(hours=1, minutes=1)))
    assert store3.observe(snapshot(at=T0 + timedelta(hours=2))) == []


def test_untouched_and_cleared_drafts_age_out() -> None:
    store = DraftStore()
    store.update(update(content="old"), T0)
    store.update(update(key=OTHER_SESSION, content=""), T0)
    assert store.observe(snapshot("alpha", at=T0 + timedelta(hours=23))) == []
    assert store.observe(snapshot("alpha", at=T0 + timedelta(days=1))) == [OTHER_SESSION]
    assert store.observe(snapshot("alpha", at=T0 + MAX_DRAFT_AGE - timedelta(seconds=1))) == []
    assert store.observe(snapshot("alpha", at=T0 + MAX_DRAFT_AGE)) == [KEY]


def test_writes_are_ordered_capped_and_bounded() -> None:
    store = DraftStore()
    first, _ = store.update(update(content="a"), T0)
    second, _ = store.update(update(content="b", origin="tab-b"), T0)
    assert first is not None and second is not None
    assert second.revision == first.revision + 1
    assert DraftStore([second]).update(update(), T0)[0].revision == second.revision + 1
    assert store.update(update(content="x" * (MAX_DRAFT_CHARS + 1)), T0) == (None, [])
    assert store.update(update(content="x" * MAX_DRAFT_CHARS), T0)[0] is not None
    assert store.update(update(origin=""), T0) == (None, [])
    assert store.update(update(key=DraftKey("", "claude", "s")), T0) == (None, [])
    for index in range(MAX_DRAFTS - 1):
        store.update(update(key=DraftKey("alpha", "claude", f"s{index}")), T0)
    assert len(store.entries) == MAX_DRAFTS
    _, evicted = store.update(update(key=DraftKey("alpha", "claude", "newest")), T0)
    assert evicted == [KEY]
    assert len(store.entries) == MAX_DRAFTS


def test_draft_messages_round_trip() -> None:
    from jailbee.state_service.protocol import Draft, DraftRefused, Drafts, decode, encode

    draft = Draft(DraftKey("alpha", "claude", "s", "m-1"), "{}", 4, "tab-a", 2, T0)
    refused = DraftRefused(KEY, "tab-a", 3)
    for message in (update(), Drafts([draft], [KEY], full=True), Drafts([]), refused):
        assert decode(encode(message)) == message
