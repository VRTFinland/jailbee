"""Shared message drafts, through the state service's client seam and the store."""

from __future__ import annotations

import queue
from datetime import timedelta
from pathlib import Path

from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.state_service.client import StateClient
from jailbee.state_service.drafts import (
    MAX_CLEARED_AGE,
    MAX_DRAFT_AGE,
    MAX_DRAFT_CHARS,
    MAX_PREFIX_BYTES,
    MAX_PREFIX_DRAFTS,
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


def update(key=KEY, content="hello", origin="tab-a", revision=1, base=0, writer="") -> DraftUpdate:
    return DraftUpdate(key, content, origin, revision, base, writer)


def test_a_draft_reaches_every_client_with_its_writer_and_order(draft_socket):
    Running(Gathered(), draft_socket)
    one, two = connect(), connect()
    try:
        wait_until(lambda: one.drafts() == {} and two.drafts() == {}, "draft replays")
        one.update_draft(update(content="first", revision=3))
        wait_until(lambda: KEY in two.drafts(), "the draft at the other client")
        first = two.drafts()[KEY]
        assert (first.content, first.origin, first.client_revision) == ("first", "tab-a", 3)
        two.update_draft(update(content="second", origin="tab-b", revision=1, base=first.revision))
        wait_until(
            lambda: KEY in one.drafts() and one.drafts()[KEY].content == "second",
            "the newer write",
        )
        second = one.drafts()[KEY]
        assert second.revision > first.revision
        # Each writer's own write is acknowledged, even once a later write replaced it.
        assert one.draft_view("tab-a").outcomes == {KEY: DraftOutcome(3, revision=first.revision)}
        assert one.draft_view("tab-b").outcomes == {KEY: DraftOutcome(1, revision=second.revision)}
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
        stored = client.drafts()[KEY].revision
        assert client.draft_view("tab-a").outcomes[KEY] == DraftOutcome(5, revision=stored)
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


def test_writes_are_ordered_and_bounded() -> None:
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


def test_revisions_keep_increasing_after_a_restart_lost_the_newest() -> None:
    # The newest draft was pruned, then the service restarted with none stored:
    # a later write must still be newer than any revision a client was shown.
    shown, _ = DraftStore().update(update(content="shown"), T0)
    assert shown is not None
    later, _ = DraftStore().update(update(content="later"), T0 + timedelta(seconds=1))
    assert later is not None and later.revision > shown.revision
    assert later.revision < 2**53  # still exact in a browser


def test_a_repository_full_of_drafts_evicts_only_its_own() -> None:
    store = DraftStore()
    hidden, _ = store.update(update(key=HIDDEN, content="kept"), T0)
    for index in range(MAX_PREFIX_DRAFTS):
        store.update(update(key=DraftKey("alpha", "claude", "s", f"m{index}")), T0)
    assert len(store.entries) == MAX_PREFIX_DRAFTS + 1
    _, evicted = store.update(update(key=DraftKey("alpha", "claude", "s", "newest")), T0)
    assert evicted == [DraftKey("alpha", "claude", "s", "m0")]
    assert store.entries[HIDDEN] == hidden


def test_a_repository_s_drafts_stay_within_an_encoded_size_budget() -> None:
    from jailbee.state_service.protocol import Drafts, encode

    store = DraftStore()
    hidden, _ = store.update(update(key=HIDDEN, content="kept"), T0)
    # Astral characters escape to 12 bytes each on the wire.
    big = "\U0001f600" * (MAX_DRAFT_CHARS // 2)
    for index in range(MAX_PREFIX_BYTES // (6 * MAX_DRAFT_CHARS) + 3):
        store.update(update(key=DraftKey("alpha", "claude", f"s{index}"), content=big), T0)
    alpha = [d for d in store.entries.values() if d.key.prefix == "alpha"]
    assert len(encode(Drafts(alpha))) <= MAX_PREFIX_BYTES
    assert len(alpha) >= 2
    assert store.entries[HIDDEN] == hidden


def test_a_write_based_on_an_older_draft_than_another_writer_s_is_stale() -> None:
    store = DraftStore()
    assert not store.stale(update(content="new, nothing stored"), T0)
    stored, _ = store.update(update(content="phone", origin="phone"), T0)
    assert stored is not None
    offline = DraftUpdate(KEY, "desk, offline", "desk", 1, base_revision=stored.revision - 1)
    assert store.stale(offline, T0)
    based = DraftUpdate(KEY, "desk", "desk", 1, base_revision=stored.revision)
    assert not store.stale(based, T0)
    # The writer's own newer write never makes its next one stale.
    assert not store.stale(DraftUpdate(KEY, "phone 2", "phone", 2, base_revision=0), T0)


def test_a_tab_s_own_write_on_an_earlier_connection_does_not_make_it_stale() -> None:
    # Stored, but the connection dropped before the tab heard so: the tab's
    # next write, on a new connection, is still based on the revision before.
    store = DraftStore()
    before, _ = store.update(DraftUpdate(KEY, "a", "phone", 1, writer="tab-1"), T0)
    assert before is not None
    store.update(DraftUpdate(KEY, "ab", "phone", 2, before.revision, writer="tab-1"), T0)
    resent = DraftUpdate(KEY, "abc", "phone-again", 3, before.revision, writer="tab-1")
    assert not store.stale(resent, T0)
    other_tab = DraftUpdate(KEY, "xyz", "desk", 1, before.revision, writer="tab-2")
    assert store.stale(other_tab, T0)


def test_a_write_based_on_a_draft_since_cleared_and_pruned_is_stale() -> None:
    store = DraftStore()
    seen, _ = store.update(update(content="answers", origin="desk"), T0)
    cleared, _ = store.update(update(content="", origin="phone"), T0)
    assert seen is not None and cleared is not None
    later = T0 + MAX_CLEARED_AGE
    assert store.observe(snapshot("alpha", at=later)) == [KEY]
    resurrect = DraftUpdate(KEY, "answers", "desk-again", 3, base_revision=seen.revision)
    assert store.stale(resurrect, later)


def test_a_write_based_on_a_recent_draft_since_evicted_is_not_stale() -> None:
    # Gone within a clear's retention: evicted, not a pruned clear. The editor keeps its text.
    store = DraftStore()
    seen, _ = store.update(update(content="kept on screen", origin="desk"), T0)
    assert seen is not None
    del store.entries[KEY]
    typing = DraftUpdate(KEY, "kept on screen, more", "desk", 2, base_revision=seen.revision)
    assert not store.stale(typing, T0 + MAX_CLEARED_AGE - timedelta(minutes=1))
    assert store.stale(typing, T0 + MAX_CLEARED_AGE)


def test_draft_messages_round_trip() -> None:
    from jailbee.state_service.protocol import Draft, DraftRefused, Drafts, decode, encode

    draft = Draft(DraftKey("alpha", "claude", "s", "m-1"), "{}", 4, "tab-a", 2, T0)
    refused = DraftRefused(KEY, "tab-a", 3)
    stale = DraftRefused(KEY, "tab-a", 3, stale=True)
    replaying = Drafts([draft], full=True, more=True)
    conditional = update(base=7, writer="tab-1")
    for message in (
        update(),
        conditional,
        Drafts([draft], [KEY], full=True),
        replaying,
        Drafts([]),
        refused,
        stale,
    ):
        assert decode(encode(message)) == message


# ---- bounds, staleness and scope at the service ------------------------------


def rooted(*prefixes: str, at=T0) -> Snapshot:
    return Snapshot(
        1, at, True, [RepoGroup(prefix, f"/repos/{prefix}", None, []) for prefix in prefixes]
    )


def test_a_replay_larger_than_one_wire_line_reaches_a_late_client(draft_socket):
    from jailbee.state_service.protocol import MAX_WIRE_LINE_BYTES

    gathered = Gathered()
    gathered.push("alpha", "beta", "gamma")
    Running(gathered, draft_socket)
    writer = connect()
    big = "\U0001f600" * (MAX_DRAFT_CHARS // 2)  # 12 wire bytes per character
    keys = [
        DraftKey(prefix, "claude", f"s{index}")
        for prefix in ("alpha", "beta", "gamma")
        for index in range(MAX_PREFIX_BYTES // (6 * MAX_DRAFT_CHARS))
    ]
    try:
        wait_until(lambda: writer.drafts() is not None, "draft replay")
        wait_until(lambda: writer.latest() is not None, "the gathered repositories")
        for revision, key in enumerate(keys, start=1):
            writer.update_draft(update(key=key, content=big, revision=revision))
            wait_until(lambda k=key: k in writer.drafts(), "stored", timeout=10)
        assert len(keys) * 6 * MAX_DRAFT_CHARS > MAX_WIRE_LINE_BYTES
    finally:
        writer.close()
    late = connect()
    try:
        wait_until(lambda: late.drafts() is not None, "the replay", timeout=30)
        assert set(late.drafts()) == set(keys)
        assert all(draft.content == big for draft in late.drafts().values())
    finally:
        late.close()


def test_a_stale_write_is_refused_and_the_newer_draft_kept(draft_socket):
    Running(Gathered(), draft_socket)
    client = connect()
    try:
        wait_until(lambda: client.drafts() is not None, "draft replay")
        client.update_draft(update(content="phone", origin="phone", revision=1))
        wait_until(lambda: KEY in client.drafts(), "stored")
        newer = client.drafts()[KEY]
        assert client.draft_view("phone").outcomes[KEY] == DraftOutcome(1, revision=newer.revision)
        offline = DraftUpdate(KEY, "desk", "desk", 4, base_revision=newer.revision - 1)
        client.update_draft(offline)
        wait_until(lambda: KEY in client.draft_view("desk").outcomes, "the refusal")
        assert client.draft_view("desk").outcomes[KEY] == DraftOutcome(4, refused=True, stale=True)
        assert client.drafts()[KEY] == newer
    finally:
        client.close()


def test_a_write_to_a_repository_not_gathered_is_refused(draft_socket):
    gathered = Gathered()
    gathered.push("alpha")
    Running(gathered, draft_socket)
    client = connect()
    junk = DraftKey("no-such-repo", "claude", "s")
    try:
        wait_until(lambda: client.latest() is not None, "the gathered repositories")
        client.update_draft(update(key=junk, content="junk"))
        client.update_draft(update(content="real", revision=2))
        wait_until(lambda: KEY in client.drafts(), "the real draft")
        wait_until(lambda: junk in client.draft_view("tab-a").outcomes, "the refusal")
        assert client.draft_view("tab-a").outcomes[junk].refused
        assert junk not in client.drafts()
    finally:
        client.close()


def test_a_scoped_client_s_replay_holds_only_what_it_may_see(draft_socket):
    gathered = Gathered()
    gathered.pending.put(rooted("alpha", "secret"))
    Running(gathered, draft_socket)
    full = connect()
    try:
        wait_until(lambda: full.latest() is not None, "the gathered repositories")
        full.update_draft(update(content="visible"))
        full.update_draft(update(key=HIDDEN, content="hidden", revision=2))
        wait_until(lambda: len(full.drafts() or {}) == 2, "both stored")
    finally:
        full.close()
    excluded = connect(excluded_prefixes=["secret"])
    inside = StateClient(Path("/repos/alpha"), version="v1", spawn=lambda: None, backoff=(0.01,))
    inside.start()
    try:
        for client in (excluded, inside):
            wait_until(lambda c=client: c.drafts() is not None, "the replay")
            assert set(client.drafts()) == {KEY}
    finally:
        excluded.close()
        inside.close()


def test_a_directory_scoped_client_neither_sees_nor_writes_outside_it(draft_socket):
    gathered = Gathered()
    gathered.pending.put(rooted("alpha", "secret"))
    Running(gathered, draft_socket)
    full = connect()
    inside = StateClient(Path("/repos/alpha"), version="v1", spawn=lambda: None, backoff=(0.01,))
    inside.start()
    try:
        wait_until(lambda: inside.latest() is not None, "the gathered repositories")
        wait_until(lambda: full.drafts() is not None, "the replay")
        inside.update_draft(update(key=HIDDEN, content="refused"))
        full.update_draft(update(key=HIDDEN, content="hidden", origin="tab-b"))
        full.update_draft(update(content="visible", origin="tab-b"))
        wait_until(lambda: KEY in (inside.drafts() or {}), "the visible draft")
        assert HIDDEN not in inside.drafts()
        wait_until(lambda: HIDDEN in inside.draft_view("tab-a").outcomes, "the refusal")
        assert inside.draft_view("tab-a").outcomes[HIDDEN].refused
        assert full.drafts()[HIDDEN].content == "hidden"
    finally:
        full.close()
        inside.close()
