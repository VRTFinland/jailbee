"""Recent use: visits in, the snapshot's recent-use order out (#239)."""

from __future__ import annotations

import queue
from datetime import timedelta

from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import Snapshot
from tests.load_env import scaled
from tests.test_state_server import T0, Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture
from tests.web_fakes import container, repo_group

recent_socket = _socket_fixture


class Gathered:
    """Gathers the latest pushed groups, once per push."""

    def __init__(self, *groups) -> None:
        self.pending: queue.Queue[Snapshot] = queue.Queue()
        self.seq = 0
        self.push(*groups)

    def take_notifications(self):
        return []

    def tick(self, **kwargs):
        try:
            return self.pending.get_nowait()
        except queue.Empty:
            return None

    def push(self, *groups, at=None) -> None:
        self.seq += 1
        self.pending.put(
            Snapshot(self.seq, at or T0 + timedelta(seconds=self.seq), True, list(groups))
        )


def two_repos():
    return (
        repo_group("alpha", container("alpha-one"), container("alpha-two")),
        repo_group("beta", container("beta-one")),
    )


def connect(**kw) -> StateClient:
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.01,), **kw)
    client.start()
    return client


def latest(client: StateClient) -> Snapshot:
    snapshot = client.latest()
    assert snapshot is not None
    return snapshot


def test_a_container_visit_lifts_the_container_and_its_repository(recent_socket):
    Running(Gathered(*two_repos()), recent_socket)
    client = connect()
    try:
        client.wait_first_snapshot(scaled(3))
        client.visit("beta")
        wait_until(lambda: latest(client).recent_repositories == ["beta"], "the repository visit")
        client.visit("alpha", "alpha-two")
        wait_until(
            lambda: latest(client).recent_repositories == ["alpha", "beta"], "the container visit"
        )
        assert latest(client).recent_containers == {"alpha": ["alpha-two"]}
        client.visit("alpha", "alpha-one")
        wait_until(
            lambda: latest(client).recent_containers == {"alpha": ["alpha-one", "alpha-two"]},
            "the newer container visit",
        )
    finally:
        client.close()


def test_a_visit_that_keeps_the_order_sends_no_snapshot(recent_socket):
    Running(Gathered(*two_repos()), recent_socket)
    seen: list[Snapshot] = []
    client: StateClient

    def collect() -> None:
        snapshot = client.latest()
        if snapshot is not None and all(snapshot is not s for s in seen):
            seen.append(snapshot)

    client = connect(on_update=collect)
    try:
        client.wait_first_snapshot(scaled(3))
        client.visit("alpha", "alpha-one")
        wait_until(lambda: latest(client).recent_repositories == ["alpha"], "the first visit")
        before = len(seen)
        for _ in range(3):
            client.visit("alpha", "alpha-one")  # already on top: the order stays
            client.visit("alpha")
        client.visit("beta")
        wait_until(lambda: latest(client).recent_repositories == ["beta", "alpha"], "the move")
        # Only beta's visit changed the order, so only it sent a snapshot.
        assert len(seen) - before == 1
    finally:
        client.close()


def test_the_order_survives_a_service_restart(recent_socket):
    from jailbee.db import get_engine

    running = Running(Gathered(*two_repos()), recent_socket, engine=get_engine())
    client = connect()
    try:
        client.wait_first_snapshot(scaled(3))
        client.visit("beta", "beta-one")
        client.visit("alpha")
        wait_until(lambda: latest(client).recent_repositories == ["alpha", "beta"], "the visits")
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    recent_socket.unlink(missing_ok=True)
    Running(Gathered(*two_repos()), recent_socket, engine=get_engine())
    client = connect()
    try:
        snapshot = client.wait_first_snapshot(scaled(3))
        assert snapshot.recent_repositories == ["alpha", "beta"]
        assert snapshot.recent_containers == {"beta": ["beta-one"]}
    finally:
        client.close()


def test_a_removed_container_and_repository_are_pruned(recent_socket):
    alpha, beta = two_repos()
    gathered = Gathered(alpha, beta)
    Running(gathered, recent_socket)
    client = connect()
    try:
        client.wait_first_snapshot(scaled(3))
        client.visit("alpha", "alpha-two")
        client.visit("beta", "beta-one")
        wait_until(lambda: latest(client).recent_repositories == ["beta", "alpha"], "the visits")
        # alpha-two destroyed, beta removed: gone for several gathers over minutes.
        survivor = repo_group("alpha", container("alpha-one"))
        for minute in range(4):
            gathered.push(survivor, at=T0 + timedelta(minutes=2 * (minute + 1)))
        wait_until(lambda: latest(client).recent_repositories == ["alpha"], "the pruned order")
        assert latest(client).recent_containers == {}
    finally:
        client.close()


def test_a_briefly_missing_repository_keeps_its_place() -> None:
    from jailbee.state_service.recent_use import RecentUse

    use = RecentUse()
    use.visit("alpha", "alpha-one", T0)
    # Many gathers within seconds: a briefly unloadable repository.
    for second in range(10):
        assert use.observe(Snapshot(1, T0 + timedelta(seconds=second), True, [])) == []
    assert use.repositories() == ["alpha"]


def test_a_visit_outside_the_client_s_scope_or_to_an_unknown_target_is_ignored(recent_socket):
    Running(Gathered(*two_repos()), recent_socket)
    scoped = connect(excluded_prefixes=["beta"])
    full = connect()
    try:
        scoped.wait_first_snapshot(scaled(3))
        full.wait_first_snapshot(scaled(3))
        scoped.visit("beta", "beta-one")
        scoped.visit("alpha", "alpha-two")  # marks the refused visit as handled
        full.visit("alpha", "beta-one")  # not alpha's container
        full.visit("gamma")  # not gathered
        full.visit("alpha", "alpha-one")
        # A connection's visits are handled in order: once both valid ones show,
        # the ignored ones before them were handled too.
        wait_until(
            lambda: (
                sorted(latest(full).recent_containers.get("alpha", []))
                == ["alpha-one", "alpha-two"]
            ),
            "the valid visits",
        )
        assert latest(full).recent_repositories == ["alpha"]
        assert {
            prefix: sorted(names) for prefix, names in latest(full).recent_containers.items()
        } == {"alpha": ["alpha-one", "alpha-two"]}
    finally:
        scoped.close()
        full.close()


def test_a_visit_before_the_first_gather_is_ignored(recent_socket):
    gathered = Gathered()
    gathered.pending.get_nowait()  # nothing gathered yet
    Running(gathered, recent_socket)
    client = connect()
    try:
        wait_until(lambda: client.notification_connection() is not None, "the connection")
        client.visit("gamma", "made-up")  # unknown: no gather has named any repository
        client.visit("beta")
        gathered.push(*two_repos())
        client.wait_first_snapshot(scaled(3))
        client.visit("alpha")
        wait_until(lambda: latest(client).recent_repositories[:1] == ["alpha"], "the visit")
        assert latest(client).recent_repositories == ["alpha"]
        assert latest(client).recent_containers == {}
    finally:
        client.close()


def test_a_scoped_client_sees_no_excluded_repository_in_the_order(recent_socket):
    Running(Gathered(*two_repos()), recent_socket)
    scoped = connect(excluded_prefixes=["beta"])
    full = connect()
    try:
        full.wait_first_snapshot(scaled(3))
        scoped.wait_first_snapshot(scaled(3))
        full.visit("beta", "beta-one")
        full.visit("alpha", "alpha-one")
        wait_until(lambda: latest(full).recent_repositories == ["alpha", "beta"], "the visits")
        wait_until(lambda: latest(scoped).recent_repositories == ["alpha"], "the scoped order")
        assert latest(scoped).recent_containers == {"alpha": ["alpha-one"]}
    finally:
        scoped.close()
        full.close()


class Child:
    stdout = None

    def __init__(self, sock):
        sock.close()

    def wait(self):
        return 0

    def kill(self):
        pass


def test_a_dashboard_action_on_a_container_or_repository_is_use(recent_socket, tmp_path):
    from jailbee.state_service.protocol import RunAction, RunActionBatch

    Running(
        Gathered(*two_repos()),
        recent_socket,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    client = connect(dashboard_id="tui")
    try:
        client.wait_first_snapshot(scaled(3))
        root = str(tmp_path)
        client.run_action(RunAction(1, ["ls"], root, "beta-one", "tui", "none", root, "beta"))
        wait_until(lambda: latest(client).recent_repositories == ["beta"], "the container action")
        assert latest(client).recent_containers == {"beta": ["beta-one"]}
        client.run_action_batch(
            RunActionBatch([RunAction(2, ["ls"], root, "alpha", "tui", "none", root, "alpha")])
        )
        wait_until(
            lambda: latest(client).recent_repositories == ["alpha", "beta"],
            "the repository action",
        )
        assert latest(client).recent_containers == {"beta": ["beta-one"]}
    finally:
        client.close()


def test_loading_skips_invalid_and_naive_timestamps(tmp_path):
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee.db import get_engine
    from jailbee.db.models import RecentUseRow
    from jailbee.db.recent_use import load

    engine = get_engine()
    good = datetime(2026, 12, 7, 12, tzinfo=UTC)
    with Session(engine) as session:
        session.add(RecentUseRow(prefix="alpha", container="", used_at=good.isoformat()))
        session.add(RecentUseRow(prefix="beta", container="", used_at="not a time"))
        session.add(RecentUseRow(prefix="gamma", container="", used_at="2026-12-07T12:00:00"))
        session.commit()
    uses = load(engine)
    assert [(use.prefix, use.container, use.used_at) for use in uses] == [("alpha", "", good)]
