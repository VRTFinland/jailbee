"""Actions stream to every subscriber in scope, including a mid-run subscriber."""

import asyncio
import os
import threading

from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from jailbee.state_service.server import StateServer
from tests.load_env import scaled
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, reap_servers, track_server  # noqa: F401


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


class _VanishingRepoRig:
    """A terminal-owned `pr push` on repo `alpha` that a web client watches.

    The child prints a first line, waits for ``release``, then prints a last
    line and exits, so a test can unregister `alpha` mid-run, as `repo rm`
    does as its last step.
    """

    def __init__(self, tmp_path, monkeypatch):
        from jailbee import global_config
        from jailbee.config.models_remote import RemoteCommandPolicy
        from jailbee.remote_ssh import repo_scope
        from jailbee.state_service import server as server_module

        self.repo = tmp_path / "alpha"
        self.repo.mkdir()
        config = global_config.GlobalConfig()
        config.remote.web.commands = RemoteCommandPolicy(mode="full")
        self.config = config
        monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
        self.registered = [repo_scope.RepoChoice("alpha", self.repo)]
        monkeypatch.setattr(repo_scope, "registered_repos", lambda **kwargs: list(self.registered))
        # Every read-scope check re-resolves: the TTL cache never hides a revocation.
        monkeypatch.setattr(server_module, "ACTION_SCOPE_CACHE_SECONDS", 0.0)
        self.started = threading.Event()
        self.release = threading.Event()
        # With `ask`, the child puts one text question after its first line and
        # records the reply in `answered` (an Answer or Cancel).
        self.ask = False
        self.answered: list[object] = []
        rig = self

        class Child:
            def __init__(self, sock):
                read_fd, self.write_fd = os.pipe()
                self.stdout = os.fdopen(read_fd, "rb")
                self.sock = sock
                self.thread = threading.Thread(target=self.work)
                self.thread.start()

            def work(self):
                os.write(self.write_fd, b"removal plan\n")
                rig.started.set()
                if rig.ask:
                    from jailbee.prompt_channel import CommandEnd, Prompt

                    end = CommandEnd(self.sock)
                    rig.answered.append(end.ask(lambda i: Prompt(i, "text", "Name?")))
                rig.release.wait(scaled(5))
                os.write(self.write_fd, b"repository removed\n")
                os.close(self.write_fd)
                self.sock.close()

            def wait(self):
                self.thread.join(scaled(5))
                return 0

            def kill(self):
                rig.release.set()

        paths.ensure_runtime_dir()
        server = StateServer(
            FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
        )
        thread = threading.Thread(
            target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
        )
        thread.start()
        track_server(server, thread)
        self.server = server
        _until(paths.socket_path().exists)
        self.clients: list[StateClient] = []
        self.runner: threading.Thread | None = None

    def connect(self, dashboard_id, transport="web", root=None, excluded=()):
        client = StateClient(
            root,
            dashboard_id=dashboard_id,
            transport=transport,
            excluded_prefixes=excluded,
            version="v1",
            spawn=lambda: None,
        )
        client.start()
        self.clients.append(client)
        client.wait_first_snapshot(scaled(3))
        _until(lambda: client.action_connection() is not None)
        return client

    def start_action(self, terminal):
        from pathlib import Path

        from jailbee.dashboard import service_actions
        from jailbee.dashboard.model import RepoGroup
        from jailbee.dashboard.runner import ActionRun
        from tests.web_fakes import container

        group = RepoGroup(
            "alpha", str(self.repo), self.repo / ".jailbee/config.yaml", [container("alpha-one")]
        )
        argv = ["pr", "push", "alpha-one", "--config", str(self.repo / ".jailbee/config.yaml")]
        self.runner = threading.Thread(
            target=lambda: service_actions.run_actions(
                terminal, [ActionRun(argv, Path(self.repo))], groups=[group], transport="none"
            ),
            daemon=True,
        )
        self.runner.start()
        assert self.started.wait(scaled(5))

    def finish_after_repo_removed(self):
        self.registered.clear()
        self.release.set()
        assert self.runner is not None
        self.runner.join(scaled(5))
        assert not self.runner.is_alive()

    def close(self):
        self.release.set()
        for client in self.clients:
            client.close()


def _entry_id(client):
    (entry_id,) = client.action_entries()
    return entry_id


def test_admitted_web_client_sees_finish_after_the_repo_is_unregistered(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        web = rig.connect("web")
        rig.start_action(terminal)
        _until(lambda: "removal plan" in "".join(e.output for e in web.action_entries().values()))
        entry_id = _entry_id(web)
        rig.finish_after_repo_removed()
        _until(lambda: terminal.action_entries()[entry_id].finished)
        _until(lambda: web.action_entries()[entry_id].finished)
        assert web.action_entries()[entry_id].output == "removal plan\nrepository removed\n"
    finally:
        rig.close()


def test_admitted_web_client_dismisses_after_the_repo_is_unregistered(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        web = rig.connect("web")
        rig.start_action(terminal)
        _until(lambda: bool(web.action_entries()))
        entry_id = _entry_id(web)
        rig.finish_after_repo_removed()
        _until(lambda: terminal.action_entries()[entry_id].finished)
        reply = web.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {}
        _until(lambda: entry_id not in terminal.action_entries())
        _until(lambda: entry_id not in web.action_entries())
    finally:
        rig.close()


def test_admitted_web_dashboard_replays_the_entry_after_reconnecting(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        web = rig.connect("web")
        rig.start_action(terminal)
        _until(lambda: bool(web.action_entries()))
        entry_id = _entry_id(web)
        rig.finish_after_repo_removed()
        _until(lambda: terminal.action_entries()[entry_id].finished)
        web.close()
        # The web server's StateClient reconnects under its own dashboard id.
        again = rig.connect("web")
        _until(lambda: entry_id in again.action_entries())
        _until(lambda: again.action_entries()[entry_id].finished)
        assert again.action_entries()[entry_id].output == "removal plan\nrepository removed\n"
    finally:
        rig.close()


def test_unadmitted_web_dashboard_gets_nothing_once_the_repo_is_unregistered(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        excluded = StateClient(
            None,
            dashboard_id="excluded-web",
            transport="web",
            excluded_prefixes=("alpha",),
            version="v1",
            spawn=lambda: None,
        )
        excluded.start()
        rig.clients.append(excluded)
        excluded.wait_first_snapshot(scaled(3))
        rig.start_action(terminal)
        _until(lambda: bool(terminal.action_entries()))
        entry_id = _entry_id(terminal)
        rig.finish_after_repo_removed()
        _until(lambda: terminal.action_entries()[entry_id].finished)
        late = rig.connect("late-web")
        reply = late.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {entry_id: "action is outside the dashboard scope"}
        assert entry_id not in late.action_entries()
        assert entry_id not in excluded.action_entries()
        assert entry_id in terminal.action_entries()
    finally:
        rig.close()


def test_excluding_the_repo_still_revokes_an_admitted_web_dashboard(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        web = rig.connect("web")
        rig.start_action(terminal)
        _until(lambda: bool(web.action_entries()))
        entry_id = _entry_id(web)
        rig.config.remote.web.excluded_repos = ["alpha"]
        rig.finish_after_repo_removed()
        _until(lambda: terminal.action_entries()[entry_id].finished)
        reply = web.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {entry_id: "action is outside the dashboard scope"}
        assert not web.action_entries()[entry_id].finished
    finally:
        rig.close()


def test_admitted_web_client_cannot_answer_or_cancel_once_the_repo_is_unregistered(
    runtime_dir, tmp_path, monkeypatch
):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    rig.ask = True
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        web = rig.connect("web")
        rig.start_action(terminal)
        _until(lambda: bool(web.action_entries()) and bool(terminal.action_questions()))
        entry_id = _entry_id(web)
        question_id = terminal.action_questions()[entry_id].question_id
        rig.registered.clear()
        scope = "action is outside the dashboard scope"
        # The registry fallback still lets it watch the running entry.
        assert entry_id in web.action_entries()
        web.answer_action_question(entry_id, question_id, "nope")
        _until(lambda: web.action_rejection(entry_id) == scope)
        web.close()
        web = rig.connect("web")
        _until(lambda: entry_id in web.action_entries())
        web.cancel_action(entry_id)
        _until(lambda: web.action_rejection(entry_id) == scope)
        # Neither request took effect: the question is still pending and the
        # owner can answer it.
        assert rig.answered == []
        assert not web.action_entries()[entry_id].finished
        terminal.answer_action_question(entry_id, question_id, "yes")
        _until(lambda: len(rig.answered) == 1)
        assert rig.answered[0].value == "yes"
        rig.finish_after_repo_removed()
        _until(lambda: web.action_entries()[entry_id].finished)
        reply = web.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {}
        _until(lambda: entry_id not in web.action_entries())
    finally:
        rig.close()


def _admitted_then_finished(rig):
    terminal = rig.connect("terminal", transport="none", root=rig.repo)
    web = rig.connect("web")
    rig.start_action(terminal)
    _until(lambda: bool(web.action_entries()))
    entry_id = _entry_id(web)
    assert rig.server._admitted == {entry_id: {("web", "web")}}
    rig.finish_after_repo_removed()
    _until(lambda: terminal.action_entries()[entry_id].finished)
    return terminal, web, entry_id


def test_admission_is_per_transport_not_per_dashboard_id(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        ssh = rig.connect("web", transport="ssh")
        reply = ssh.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {entry_id: "action is outside the dashboard scope"}
        assert entry_id not in ssh.action_entries()
        assert entry_id in web.action_entries()
    finally:
        rig.close()


def test_admission_does_not_outlive_a_narrower_cwd_root(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        web.close()
        other = tmp_path / "elsewhere"
        other.mkdir()
        narrow = rig.connect("web", root=other)
        assert entry_id not in narrow.action_entries()
        reply = narrow.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {entry_id: "action is outside the dashboard scope"}
    finally:
        rig.close()


def test_admission_does_not_outlive_a_client_exclusion(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        web.close()
        excluding = rig.connect("web", excluded=("alpha",))
        assert entry_id not in excluding.action_entries()
        reply = excluding.dismiss_batch([entry_id], [], timeout=scaled(5))
        assert reply.entry_rejections == {entry_id: "action is outside the dashboard scope"}
    finally:
        rig.close()


def test_batch_dismissal_forgets_admissions(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        assert web.dismiss_batch([entry_id], [], timeout=scaled(5)).entry_rejections == {}
        _until(lambda: entry_id not in web.action_entries())
        assert rig.server._admitted == {}
    finally:
        rig.close()


def test_single_dismissal_forgets_admissions(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        web.dismiss_action(entry_id)
        _until(lambda: entry_id not in web.action_entries())
        assert rig.server._admitted == {}
    finally:
        rig.close()


def test_archive_expiry_forgets_admissions(runtime_dir, tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        rig.server.notifications.archive_expiry = timedelta(seconds=1)
        rig.server.expire_archive_actions(datetime.now(UTC) + timedelta(days=1))
        _until(lambda: entry_id not in web.action_entries())
        assert rig.server._admitted == {}
    finally:
        rig.close()


def test_pruning_forgets_admissions(runtime_dir, tmp_path, monkeypatch):
    from jailbee.db import actions

    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        _, web, entry_id = _admitted_then_finished(rig)
        monkeypatch.setattr(actions, "prune_finished", lambda entries, now: ([], [entry_id]))
        rig.server._prune_finished_actions()
        _until(lambda: entry_id not in web.action_entries())
        assert rig.server._admitted == {}
    finally:
        rig.close()


def test_local_clients_are_never_recorded_as_admitted(runtime_dir, tmp_path, monkeypatch):
    rig = _VanishingRepoRig(tmp_path, monkeypatch)
    try:
        terminal = rig.connect("terminal", transport="none", root=rig.repo)
        rig.start_action(terminal)
        _until(lambda: bool(terminal.action_entries()))
        assert rig.server._admitted == {}
    finally:
        rig.close()
