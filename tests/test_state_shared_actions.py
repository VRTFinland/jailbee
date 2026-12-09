"""Actions stream to every subscriber in scope, including a mid-run subscriber."""

import asyncio
import os
import threading

from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from jailbee.state_service.server import StateServer
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, reap_servers, track_server  # noqa: F401
from tests.load_env import scaled


def test_live_stream_is_scoped_and_mid_run_client_gets_output_so_far(runtime_dir, tmp_path):
    ready = threading.Event()
    release = threading.Event()
    children = []

    class Child:
        def __init__(self, sock):
            read_fd, self.write_fd = os.pipe()
            self.stdout = os.fdopen(read_fd, "rb")
            self.sock = sock
            self.thread = threading.Thread(target=self.work)
            self.thread.start()

        def work(self):
            os.write(self.write_fd, b"first live line\n")
            ready.set()
            release.wait(5)
            os.write(self.write_fd, b"last live line\n")
            os.close(self.write_fd)
            self.sock.close()

        def wait(self):
            self.thread.join(5)
            return 0

        def kill(self):
            release.set()

    def spawn(*args, **kwargs):
        child = Child(kwargs["prompt_sock"])
        children.append(child)
        return child

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    clients = []

    def connect(identity, root=None, **kwargs):
        client = StateClient(
            root, dashboard_id=identity, version="v1", spawn=lambda: None, **kwargs
        )
        client.start()
        clients.append(client)
        client.wait_first_snapshot(scaled(3))
        return client

    repo = tmp_path / "repo"
    repo.mkdir()
    other_repo = tmp_path / "other"
    other_repo.mkdir()
    first = connect("origin", repo)
    second = connect("follower", repo)
    unrelated = connect("other", other_repo)
    excluded = connect("excluded", excluded_prefixes=["repo"])
    try:
        first.run_action(
            RunAction(71, ["ls"], str(repo), "repo-a", "origin", "none", str(repo), "repo")
        )
        assert ready.wait(scaled(3))
        _until(
            lambda: (
                second.action_entries().get(71) is not None
                and "first live" in second.action_entries()[71].output
            )
        )
        assert not second.action_entries()[71].finished
        late = connect("late", repo)
        _until(lambda: 71 in late.action_entries())
        assert late.action_entries()[71].output == "first live line\n"
        assert not late.action_entries()[71].finished
        assert 71 not in unrelated.action_entries()
        assert 71 not in excluded.action_entries()
        release.set()
        _until(
            lambda: all(
                c.action_entries().get(71) and c.action_entries()[71].finished
                for c in [first, second, late]
            )
        )
        for client in [first, second, late]:
            assert client.action_entries()[71].output == "first live line\nlast live line\n"
        second.dismiss_action(71)
        _until(lambda: all(71 not in c.action_entries() for c in [first, second, late]))
        assert not unrelated.action_entries()
        assert not excluded.action_entries()
    finally:
        release.set()
        for client in clients:
            client.close()


def test_terminal_started_action_reaches_a_web_client(runtime_dir, tmp_path, monkeypatch):
    """A terminal dashboard's `pr push` is published to a web client of the same service."""
    from pathlib import Path

    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.dashboard import service_actions
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.runner import ActionRun
    from jailbee.remote_ssh import repo_scope
    from tests.web_fakes import container

    repo = tmp_path / "alpha"
    repo.mkdir()
    config = global_config.GlobalConfig()
    config.remote.web.commands = RemoteCommandPolicy(mode="full")
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kwargs: [repo_scope.RepoChoice("alpha", repo)]
    )

    class Child:
        def __init__(self, sock):
            read_fd, write_fd = os.pipe()
            os.write(write_fd, b"pushed\n")
            os.close(write_fd)
            self.stdout = os.fdopen(read_fd, "rb")
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    terminal = StateClient(repo, dashboard_id="terminal", version="v1", spawn=lambda: None)
    web = StateClient(None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None)
    terminal.start()
    web.start()
    try:
        terminal.wait_first_snapshot(scaled(3))
        web.wait_first_snapshot(scaled(3))
        _until(lambda: web.action_connection() is not None)
        group = RepoGroup(
            "alpha", str(repo), repo / ".jailbee/config.yaml", [container("alpha-one")]
        )
        argv = ["pr", "push", "alpha-one", "--config", str(repo / ".jailbee/config.yaml")]
        outcome = service_actions.run_actions(
            terminal, [ActionRun(argv, Path(repo))], groups=[group], transport="none"
        )
        assert outcome.results[0].status == 0
        _until(lambda: any(e.finished for e in web.action_entries().values()))
        (entry,) = web.action_entries().values()
        assert entry.argv == argv
        assert entry.output == "pushed\n"
        _until(lambda: any(n.type == "action_succeeded" for n in web.notifications().values()))
    finally:
        terminal.close()
        web.close()
