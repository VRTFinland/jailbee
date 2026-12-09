"""Final action-host review regressions through the real service socket."""

import os
import threading
import time

import pytest

from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from tests.load_env import scaled
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, Running, reap_servers, track_server  # noqa: F401


def test_busy_repo_does_not_evict_another_repos_finished_history(runtime_dir, tmp_path):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save
    from jailbee.state_service.protocol import ActionEntry

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    now = datetime.now(UTC)
    for entry_id in range(1, 104):
        root = str(tmp_path / ("quiet" if entry_id == 1 else "busy"))
        save(
            engine,
            ActionEntry(
                entry_id,
                ["ls"],
                root,
                "t",
                "local",
                "none",
                root,
                "quiet" if entry_id == 1 else "busy",
                finished=True,
                state="done",
                finished_at=now - timedelta(seconds=104 - entry_id),
            ),
        )
    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path(), engine=engine)
    client = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        entries = client.action_entries()
        assert 1 in entries
        assert len(entries) == 101
        assert 2 not in entries
        assert 3 not in entries
        assert 103 in entries
    finally:
        client.close()
        running.server._stopping = True
        running.thread.join(5)
        engine.dispose()


def test_batch_remnant_is_interrupted_before_and_after_reconnect(runtime_dir, tmp_path):
    from jailbee.state_service.protocol import RunActionBatch

    def broken_spawn(*args, **kwargs):
        raise OSError("cannot start command")

    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path(), action_spawn=broken_spawn)
    client = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    client.start()
    later = StateClient(None, dashboard_id="later", version="v1", spawn=lambda: None)
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action_batch(
            RunActionBatch(
                [
                    RunAction(i, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
                    for i in (1, 2)
                ]
            )
        )
        _until(
            lambda: (
                client.action_entries().get(2) is not None and client.action_entries()[2].finished
            )
        )
        assert client.action_entries()[2].state == "interrupted"
        later.start()
        later.wait_first_snapshot(scaled(3))
        assert later.action_entries()[2].state == "interrupted"
    finally:
        client.close()
        later.close()


@pytest.mark.parametrize("allowed", [False, True])
def test_remote_dismiss_is_view_only(runtime_dir, tmp_path, monkeypatch, allowed):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.remote_ssh import repo_scope

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="disabled")
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kw: [repo_scope.RepoChoice("repo", tmp_path)]
    )

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    Running(
        FakeGatherer(), paths.socket_path(), action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
    )
    local = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local.start()
    remote.start()
    try:
        local.wait_first_snapshot(scaled(3))
        remote.wait_first_snapshot(scaled(3))
        local.run_action(
            RunAction(1, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
        )
        _until(
            lambda: (
                remote.action_entries().get(1) is not None and remote.action_entries()[1].finished
            )
        )
        if allowed:
            config.remote.ssh.commands = RemoteCommandPolicy(mode="full")
        remote.dismiss_action(1)
        _until(lambda: 1 not in local.action_entries())
    finally:
        local.close()
        remote.close()


@pytest.mark.parametrize("invalidate", ["refresh", "ttl"])
def test_remote_output_burst_reuses_scope_until_invalidation(
    runtime_dir, tmp_path, monkeypatch, invalidate
):
    from jailbee import global_config
    from jailbee.remote_ssh import repo_scope

    loads = []
    queries = []
    config = global_config.GlobalConfig()

    def load(_path):
        loads.append(True)
        return config, []

    def repos(**_kwargs):
        queries.append(True)
        return [repo_scope.RepoChoice("repo", tmp_path)]

    monkeypatch.setattr(global_config, "load_global_config", load)
    monkeypatch.setattr(repo_scope, "registered_repos", repos)
    children = []

    class Child:
        def __init__(self, sock):
            sock.close()
            read_fd, self.write_fd = os.pipe()
            self.stdout = os.fdopen(read_fd, "rb")
            self.release = threading.Event()
            children.append(self)

        def wait(self):
            self.release.wait(5)
            return 0

        def kill(self):
            self.release.set()

    paths.ensure_runtime_dir()
    clock = [0.0]
    Running(
        FakeGatherer(),
        paths.socket_path(),
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
        clock=lambda: clock[0],
    )
    local = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local.start()
    remote.start()
    try:
        local.wait_first_snapshot(scaled(3))
        remote.wait_first_snapshot(scaled(3))
        local.run_action(
            RunAction(1, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
        )
        _until(lambda: 1 in remote.action_entries() and bool(children))
        before = len(loads), len(queries)
        for index in range(10):
            text = f"chunk {index}\n"
            os.write(children[0].write_fd, text.encode())
            _until(lambda text=text: text in remote.action_entries()[1].output)
        assert (len(loads), len(queries)) == before

        config.remote.ssh.excluded_repos = ["repo"]
        if invalidate == "refresh":
            seq = remote.latest().seq
            remote.refresh()
            _until(lambda: remote.latest().seq > seq)
        else:
            clock[0] = 6.0
        os.write(children[0].write_fd, b"private output\n")
        _until(lambda: "private output" in local.action_entries()[1].output)
        _until(lambda: len(queries) > before[1])
        # The query starts inside the broadcast. Wait for a later reply on
        # the same socket before asserting that no output was delivered.
        remote.container_details("missing", timeout=scaled(5))
        assert "private output" not in remote.action_entries()[1].output
        assert len(queries) > before[1]
    finally:
        if children:
            os.close(children[0].write_fd)
            children[0].release.set()
        local.close()
        remote.close()


def test_batch_dismiss_returns_rejections_and_ignores_command_policy(
    runtime_dir, tmp_path, monkeypatch
):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.remote_ssh import repo_scope

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="disabled")
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kw: [repo_scope.RepoChoice("repo", tmp_path)]
    )

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    Running(
        FakeGatherer(), paths.socket_path(), action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
    )
    local = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local.start()
    remote.start()
    try:
        local.wait_first_snapshot(scaled(3))
        remote.wait_first_snapshot(scaled(3))
        local.run_action(
            RunAction(1, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
        )
        _until(
            lambda: (
                remote.action_entries().get(1) is not None and remote.action_entries()[1].finished
            )
        )
        reply = remote.dismiss_batch([1, 999], ["missing"])
        assert 1 not in reply.entry_rejections
        assert 999 in reply.entry_rejections
        assert "missing" in reply.notice_rejections
        _until(lambda: 1 not in local.action_entries())
    finally:
        local.close()
        remote.close()


def test_batch_dismiss_does_not_wait_for_streaming_action(runtime_dir, tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import load, save
    from jailbee.state_service.protocol import ActionEntry

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    save(
        engine,
        ActionEntry(
            1,
            ["ls"],
            str(tmp_path),
            "t",
            "local",
            "none",
            str(tmp_path),
            "repo",
            finished=True,
            state="done",
        ),
    )
    children = []
    from jailbee.db import actions as action_db

    def slow_save(*args):
        time.sleep(0.06)  # Output arrives while a real database write is in flight.
        return save(*args)

    monkeypatch.setattr(action_db, "save", slow_save)

    class Child:
        def __init__(self, sock):
            sock.close()
            read_fd, write_fd = os.pipe()
            self.stdout = os.fdopen(read_fd, "rb")
            self.release = threading.Event()

            def stream():
                # This is the fake producer's cadence, not a test deadline.
                chunk_interval = 0.03
                try:
                    while not self.release.wait(chunk_interval):
                        os.write(write_fd, b"working\n")
                finally:
                    os.close(write_fd)

            self.thread = threading.Thread(target=stream, daemon=True)
            self.thread.start()
            children.append(self)

        def wait(self):
            self.release.wait(10)
            self.release.set()
            self.thread.join(scaled(2))
            return 0

        def kill(self):
            self.release.set()

    paths.ensure_runtime_dir()
    Running(
        FakeGatherer(),
        paths.socket_path(),
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    client = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(2, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
        )
        _until(lambda: 2 in client.action_entries() and bool(client.action_entries()[2].output))
        reply = client.dismiss_batch([1], [], timeout=scaled(1))
        assert not reply.entry_rejections
        assert not children[0].release.is_set(), "dismissal must finish before the stream"
        assert 1 not in client.action_entries()
        children[0].kill()
        _until(lambda: client.action_entries()[2].finished)
        time.sleep(0.3)
        assert 1 not in {entry.entry_id for entry in load(engine)}
    finally:
        for child in children:
            child.kill()
        client.close()


def test_concurrent_batch_dismissals_reply_and_keep_connection_responsive(
    runtime_dir, tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save
    from jailbee.state_service import dismissed_jobs
    from jailbee.state_service.protocol import ActionEntry, ActionViewReply
    from jailbee.state_service.server import StateServer

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    save(
        engine,
        ActionEntry(
            1,
            ["ls"],
            str(tmp_path),
            "t",
            "local",
            "none",
            str(tmp_path),
            "repo",
            finished=True,
            state="done",
            finished_at=datetime.now(UTC),
        ),
    )
    entered, release, second_checked = (threading.Event() for _ in range(3))
    original_save = dismissed_jobs.save_batch

    def held_save(*args):
        entered.set()
        assert release.wait(5)
        return original_save(*args)

    original_scope = StateServer._resolve_action_scope

    def scope(self, entry, client):
        if client.dashboard_id == "second":
            second_checked.set()
        return original_scope(self, entry, client)

    monkeypatch.setattr(dismissed_jobs, "save_batch", held_save)
    monkeypatch.setattr(StateServer, "_resolve_action_scope", scope)
    monkeypatch.setattr(
        StateServer,
        "_read_action_view",
        lambda self, client, query: ActionViewReply(query.request_id, []),
    )
    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path(), engine=engine)
    first = StateClient(None, dashboard_id="first", version="v1", spawn=lambda: None)
    second = StateClient(None, dashboard_id="second", version="v1", spawn=lambda: None)
    first.start()
    second.start()
    pool = ThreadPoolExecutor(2)
    try:
        first.wait_first_snapshot(scaled(3))
        second.wait_first_snapshot(scaled(3))
        second_checked.clear()
        one = pool.submit(first.dismiss_batch, [1], [])
        assert entered.wait(scaled(2))
        # A held dismissal cannot block another message on the shared web client.
        assert first.action_view("accounts", timeout=scaled(0.5)).error is None
        two = pool.submit(second.dismiss_batch, [1], [])
        assert second_checked.wait(scaled(2))
        release.set()
        assert not one.result(scaled(3)).entry_rejections
        assert not two.result(scaled(3)).entry_rejections
        assert first.action_view("accounts", timeout=scaled(0.5)).error is None
        assert second.action_view("accounts", timeout=scaled(0.5)).error is None
        _until(lambda: 1 not in first.action_entries() and 1 not in second.action_entries())
    finally:
        release.set()
        pool.shutdown()
        first.close()
        second.close()


def test_batch_scope_checks_do_not_block_other_requests(runtime_dir, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from jailbee.state_service.protocol import ActionEntry, ActionViewReply
    from jailbee.state_service.server import StateServer

    entered, release = threading.Event(), threading.Event()
    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path())
    running.server._actions[1] = ActionEntry(
        1,
        ["ls"],
        str(tmp_path),
        "t",
        "local",
        "none",
        str(tmp_path),
        "repo",
        finished=True,
        state="done",
    )
    client = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    client.start()
    pool = ThreadPoolExecutor(1)
    original = StateServer._resolve_action_scope

    def held_scope(self, entry, recipient):
        entered.set()
        assert release.wait(5)
        return original(self, entry, recipient)

    monkeypatch.setattr(
        StateServer,
        "_read_action_view",
        lambda self, recipient, query: ActionViewReply(query.request_id, []),
    )
    try:
        client.wait_first_snapshot(scaled(3))
        monkeypatch.setattr(StateServer, "_resolve_action_scope", held_scope)
        dismissal = pool.submit(client.dismiss_batch, [1], [])
        assert entered.wait(scaled(2))
        assert client.action_view("accounts", timeout=scaled(0.5)).error is None
        release.set()
        assert not dismissal.result(scaled(3)).entry_rejections
    finally:
        release.set()
        pool.shutdown()
        client.close()


def test_batch_notice_scope_uses_snapshot_during_concurrent_publication(
    runtime_dir, tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime

    from jailbee.state_service.protocol import UserNotification
    from jailbee.state_service.server import StateServer

    entered, release = threading.Event(), threading.Event()
    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path())
    notice = UserNotification(
        "one", "agent", "t", None, "Done", None, datetime.now(UTC), prefix="repo"
    )
    running.server.notifications.publish(notice)
    client = StateClient(None, version="v1", spawn=lambda: None)
    client.start()
    pool = ThreadPoolExecutor(1)
    original = StateServer._action_notice_visible

    def held(self, entry, recipient, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(self, entry, recipient, **kwargs)

    try:
        client.wait_first_snapshot(scaled(3))
        monkeypatch.setattr(StateServer, "_action_notice_visible", held)
        result = pool.submit(client.dismiss_batch, [], ["one"], timeout=scaled(1))
        assert entered.wait(scaled(2))
        from dataclasses import replace

        running.server.notifications.publish(replace(notice, key="two"))
        release.set()
        assert not result.result(scaled(2)).notice_rejections
        assert running.server.notifications.entries["one"].resolved
        assert not running.server.notifications.entries["two"].resolved
    finally:
        release.set()
        pool.shutdown()
        client.close()


def test_failed_batch_dismiss_keeps_pending_finished_snapshot(runtime_dir, tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import load
    from jailbee.state_service import dismissed_jobs
    from jailbee.state_service.protocol import RunActionBatch

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)

    def no_spawn(*args, **kwargs):
        raise OSError("cannot start")

    def no_save(*args):
        raise OSError("dismissal write failed")

    monkeypatch.setattr(dismissed_jobs, "save_batch", no_save)
    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path(), engine=engine, action_spawn=no_spawn)
    client = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action_batch(
            RunActionBatch(
                [
                    RunAction(i, ["ls"], str(tmp_path), "t", "local", "none", str(tmp_path), "repo")
                    for i in (1, 2)
                ]
            )
        )
        _until(lambda: 2 in client.action_entries() and client.action_entries()[2].finished)
        result = client.dismiss_batch([2], [])
        assert 2 in result.entry_rejections
        running.server._stopping = True
        running.thread.join(5)
        assert not running.thread.is_alive()
        persisted = {entry.entry_id: entry for entry in load(engine)}
        assert 2 in persisted, "a refused dismissal must not discard the pending snapshot"
        assert persisted[2].finished and persisted[2].state == "interrupted"
    finally:
        client.close()


def test_batch_dismiss_enforces_scope(runtime_dir, tmp_path):
    from jailbee.state_service.action_notifications import action_key, action_notification
    from jailbee.state_service.protocol import ActionEntry

    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path())
    for number, root in ((1, allowed), (2, denied)):
        running.server._actions[number] = ActionEntry(
            number,
            ["ls"],
            str(root),
            "t",
            "local",
            "none",
            str(root),
            "allowed" if number == 1 else "denied",
            finished=True,
            state="done",
        )
        running.server.notifications.publish(action_notification(running.server._actions[number]))
    client = StateClient(
        None, excluded_prefixes=["denied"], dashboard_id="scoped", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        reply = client.dismiss_batch([1, 2], [action_key(1), action_key(2)])
        assert 1 not in reply.entry_rejections
        assert 2 in reply.entry_rejections
        assert action_key(2) in reply.notice_rejections
        assert not running.server.notifications.entries[action_key(2)].resolved
        assert 2 in running.server._actions
    finally:
        client.close()
