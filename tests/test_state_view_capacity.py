"""View admission is bounded even after a requester disconnects."""

import threading
from concurrent.futures import ThreadPoolExecutor

from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import ActionViewReply
from jailbee.state_service.server import StateServer
from tests.load_env import scaled
from tests.test_state_server import FakeGatherer, Running, reap_servers  # noqa: F401


def test_dry_runs_do_not_starve_other_views(runtime_dir, monkeypatch):
    release = threading.Event()
    started = [threading.Event(), threading.Event()]
    lock = threading.Lock()
    count = 0

    def read(self, client, query):
        nonlocal count
        if query.view == "outbox":
            with lock:
                index = count
                count += 1
            started[index].set()
            assert release.wait(scaled(5))
        return ActionViewReply(query.request_id, [])

    monkeypatch.setattr(StateServer, "_read_action_view", read)
    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path())
    client = StateClient(None, version="v1", spawn=lambda: None)
    pool = ThreadPoolExecutor(2)
    futures = []
    try:
        client.start()
        client.wait_first_snapshot(scaled(3))
        for i in range(2):  # timing-policy: each iteration starts a distinct concurrent request
            futures.append(
                pool.submit(
                    client.action_view, "outbox", "alpha", argv=["outbox", "apply", "--dry-run"]
                )
            )
            assert started[i].wait(scaled(2))
        reply = client.action_view("mounts", "alpha", timeout=scaled(2))
        assert reply.error is None
    finally:
        release.set()
        for future in futures:
            future.result(scaled(5))
        pool.shutdown()
        client.close()


def test_view_workers_are_bounded_per_connection_and_globally(runtime_dir, monkeypatch):
    release = threading.Event()
    started = [threading.Event() for _ in range(4)]
    calls = []
    lock = threading.Lock()

    def read(self, client, query):
        with lock:
            index = len(calls)
            calls.append(query.name)
        if index < 4:
            started[index].set()
        assert release.wait(5)
        return ActionViewReply(query.request_id, [])

    monkeypatch.setattr(StateServer, "_read_action_view", read)
    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path())
    clients = [StateClient(None, version="v1", spawn=lambda: None) for _ in range(3)]
    pool = ThreadPoolExecutor(4)
    futures = []
    try:
        for client in clients:
            client.start()
            client.wait_first_snapshot(scaled(3))
        for index in range(2):  # timing-policy: each iteration starts a distinct concurrent request
            futures.append(pool.submit(clients[0].action_view, "accounts", str(index)))
            assert started[index].wait(scaled(2))
        reply = clients[0].action_view("accounts", "over-connection-limit", timeout=scaled(0.5))
        assert reply.error and "busy" in reply.error.lower()
        assert len(calls) == 2
        for index in range(2, 4):  # timing-policy: distinct requests
            futures.append(pool.submit(clients[1].action_view, "accounts", str(index)))
            assert started[index].wait(scaled(2))
        clients[0].close()
        # Disconnect cancels the waiter, not the underlying blocking reads.
        reply = clients[2].action_view("accounts", "over-global-limit", timeout=scaled(0.5))
        assert reply.error and "busy" in reply.error.lower()
        assert len(calls) == 4
    finally:
        release.set()
        for future in futures:
            try:
                future.result(5)
            except RuntimeError:
                pass  # The disconnected client has no reply.
        pool.shutdown()
        for client in clients:
            client.close()
