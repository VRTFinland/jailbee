"""Service requests settle through the public state client, without hanging."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from jailbee.dashboard.model import RepoGroup
from jailbee.dashboard.runner import OUTPUT_DROPPED_MARKER, OUTPUT_KEEP_CHARS, ActionRun
from jailbee.dashboard.service_actions import run_actions
from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from jailbee.state_service.server import StateServer
from tests.load_env import scaled
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, reap_servers, track_server  # noqa: F401


def test_rejected_request_settles_instead_of_waiting_forever(runtime_dir, tmp_path):
    class Child:
        stdout = None

        def __init__(self, sock):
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
    client = StateClient(None, dashboard_id="origin", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(55, ["ls"], str(tmp_path), "target", "origin", "none", str(tmp_path), "repo")
        )
        _until(
            lambda: bool(client.action_entries().get(55) and client.action_entries()[55].finished)
        )

        class Progress:
            def entry_id(self, index):
                return 55

            def output(self, index, chunk):
                pass

            def question(self, index, asking):
                pass

        with ThreadPoolExecutor() as pool:
            pending = pool.submit(
                run_actions,
                client,
                [ActionRun(["ls"], tmp_path)],
                Progress(),
                groups=[],
                transport="none",
            )
            try:
                outcome = pending.result(scaled(2))
                assert "duplicate" in outcome.results[0].error
            finally:
                client.close()
    finally:
        client.close()


def test_capped_service_tail_replaces_local_output_instead_of_appending_old_text(tmp_path):
    from jailbee.state_service.protocol import ActionEntry

    first = "x" * OUTPUT_KEEP_CHARS
    final = OUTPUT_DROPPED_MARKER + "x" * (OUTPUT_KEEP_CHARS - 5) + "final"

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def __init__(self):
            self.sent = False
            self.reads = 0

        def run_action(self, request):
            self.sent = True

        def action_connection(self):
            return 1

        def status(self):
            return None

        def action_rejection(self, entry_id):
            return None

        def action_entries(self):
            if not self.sent:
                return {}
            self.reads += 1
            entry = ActionEntry(
                91,
                ["ls"],
                str(tmp_path),
                "repo",
                "origin",
                "none",
                str(tmp_path),
                "repo",
                output=first,
            )
            if self.reads >= 2:
                entry = replace(entry, output=final, finished=True, status=0)
            return {91: entry}

    class Progress:
        text = ""

        def entry_id(self, index):
            return 91

        def output(self, index, chunk):
            self.text += chunk

        def replace_output(self, index, text):
            self.text = text

        def question(self, index, asking):
            pass

    progress = Progress()
    outcome = run_actions(
        Client(),
        [ActionRun(["ls"], tmp_path)],
        progress,
        groups=[RepoGroup("repo", str(tmp_path), None, [])],
        transport="none",
    )
    assert progress.text == final
    assert outcome.outputs == [final]
    assert outcome.output == final


def test_batch_resumes_after_disconnect_without_resubmitting_accepted_action(tmp_path, monkeypatch):
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr("jailbee.dashboard.service_actions.POLL_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def __init__(self):
            self.entries = {}
            self.sent = []
            self.polls = 0

        def action_connection(self):
            self.polls += 1
            return None if 3 <= self.polls <= 5 else 1 if self.polls < 3 else 2

        def status(self):
            return None

        def action_rejection(self, entry_id):
            return None

        def action_entries(self):
            return self.entries.copy()

        def run_action_batch(self, batch):
            for request in batch.requests:
                self.sent.append(request.entry_id)
                self.entries[request.entry_id] = ActionEntry(
                    request.entry_id,
                    request.argv,
                    request.cwd,
                    request.target,
                    request.origin,
                    request.transport,
                    request.repo_root,
                    request.prefix,
                    finished=True,
                    status=0,
                    output="ok",
                )
            raise BrokenPipeError("ambiguous send")

    class Progress:
        def entry_id(self, index):
            return index + 1

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    client = Client()
    outcome = run_actions(
        client, [ActionRun(["ls"], tmp_path)] * 2, Progress(), groups=[], transport="none"
    )
    assert client.sent == [1, 2]
    assert [result.status for result in outcome.results] == [0, 0]


def test_batch_retries_if_successful_send_was_not_accepted(tmp_path, monkeypatch):
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr("jailbee.dashboard.service_actions.POLL_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def __init__(self):
            self.calls = 0
            self.generation = 1
            self.entries = {}

        def action_connection(self):
            return self.generation

        def status(self):
            return None

        def action_rejection(self, entry_id):
            return None

        def action_entries(self):
            return self.entries.copy()

        def run_action_batch(self, batch):
            self.calls += 1
            if self.calls == 1:
                self.generation = 2
                return
            for request in batch.requests:
                self.entries[request.entry_id] = ActionEntry(
                    request.entry_id,
                    request.argv,
                    request.cwd,
                    request.target,
                    request.origin,
                    request.transport,
                    request.repo_root,
                    request.prefix,
                    finished=True,
                    status=0,
                )

    class Progress:
        def entry_id(self, index):
            return index + 1

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    client = Client()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            run_actions,
            client,
            [ActionRun(["ls"], tmp_path)] * 2,
            Progress(),
            groups=[],
            transport="none",
        )
        try:
            outcome = future.result(timeout=scaled(3))
        finally:
            if not future.done():
                client.generation = None
                monkeypatch.setattr(
                    "jailbee.dashboard.service_actions.RECONNECT_TIMEOUT_SECONDS", 0
                )
    assert client.calls == 2
    assert [result.status for result in outcome.results] == [0, 0]


def test_batch_does_not_resubmit_when_only_later_entry_replays(tmp_path, monkeypatch):
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr("jailbee.dashboard.service_actions.POLL_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def __init__(self):
            self.calls = 0
            self.generation = 1
            self.entries = {}

        def action_connection(self):
            return self.generation

        def status(self):
            return None

        def action_rejection(self, entry_id):
            return None

        def action_entries(self):
            return self.entries.copy()

        def run_action_batch(self, batch):
            self.calls += 1
            request = batch.requests[1]
            self.entries[request.entry_id] = ActionEntry(
                request.entry_id,
                request.argv,
                request.cwd,
                request.target,
                request.origin,
                request.transport,
                request.repo_root,
                request.prefix,
            )
            self.generation = 2
            raise BrokenPipeError("ambiguous send")

    class Progress:
        def entry_id(self, index):
            return index + 1

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    client = Client()
    outcome = run_actions(
        client, [ActionRun(["ls"], tmp_path)] * 2, Progress(), groups=[], transport="none"
    )
    assert client.calls == 1
    assert outcome.results[0].error == "action missing after state service reconnect"


def test_disconnect_timeout_returns_partial_output(tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.dashboard.service_actions.RECONNECT_TIMEOUT_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def action_connection(self):
            return None

        def action_entries(self):
            return {}

        def action_rejection(self, entry_id):
            return None

        def status(self):
            return "offline"

        def run_action(self, request):
            raise AssertionError("must not send while disconnected")

    outcome = run_actions(Client(), [ActionRun(["ls"], tmp_path)], groups=[], transport="none")
    assert outcome.results[0].error == "offline"
    assert outcome.outputs == [""]


def test_real_service_replays_accepted_action_and_continues_batch(runtime_dir, tmp_path):
    import socket

    started = threading.Event()
    release = threading.Event()
    spawns = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()
            spawns.append(1)
            started.set()

        def wait(self):
            assert release.wait(5)
            return 0

        def kill(self):
            release.set()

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
    client = StateClient(
        None, dashboard_id="origin", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()

    class DisconnectAfterAcceptance:
        dashboard_id = "origin"

        def __getattr__(self, name):
            return getattr(client, name)

        def run_action_batch(self, request):
            client.run_action_batch(request)
            assert started.wait(scaled(3))
            generation = client.action_connection()
            client._sock.shutdown(socket.SHUT_RDWR)
            _until(lambda: client.action_connection() not in (None, generation))
            assert 101 in client.action_entries()
            release.set()
            raise BrokenPipeError("send outcome unknown")

    class Progress:
        def entry_id(self, index):
            return 101 + index

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    try:
        client.wait_first_snapshot(scaled(3))
        with ThreadPoolExecutor() as pool:
            future = pool.submit(
                run_actions,
                DisconnectAfterAcceptance(),
                [ActionRun(["ls"], tmp_path)] * 2,
                Progress(),
                groups=[],
                transport="none",
            )
            outcome = future.result(timeout=8)
        assert [result.status for result in outcome.results] == [0, 0]
        assert len(spawns) == 2
        assert set(client.action_entries()) == {101, 102}
    finally:
        release.set()
        client.close()


def test_acknowledged_action_missing_from_replay_fails_without_resubmitting(tmp_path, monkeypatch):
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr("jailbee.dashboard.service_actions.POLL_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()
        calls = 0
        sends = 0

        def action_connection(self):
            self.calls += 1
            if self.calls > 10:
                raise AssertionError("action did not settle")
            return 1 if self.calls <= 2 else 2

        def action_entries(self):
            if self.sends and self.calls == 2:
                return {
                    1: ActionEntry(
                        1,
                        ["ls"],
                        str(tmp_path),
                        "x",
                        "origin",
                        "none",
                        str(tmp_path),
                        "repo",
                        output="partial",
                    )
                }
            return {}

        def action_rejection(self, entry_id):
            return None

        def status(self):
            return None

        def run_action(self, request):
            self.sends += 1

    class Progress:
        def entry_id(self, index):
            return 1

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    client = Client()
    outcome = run_actions(
        client, [ActionRun(["ls"], tmp_path)], Progress(), groups=[], transport="none"
    )
    assert client.sends == 1
    assert outcome.results[0].error
    assert outcome.outputs == ["partial"]


def test_finished_snapshot_settles_while_disconnected(tmp_path, monkeypatch):
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr("jailbee.dashboard.service_actions.RECONNECT_TIMEOUT_SECONDS", 0)

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()
        sent = False

        def action_connection(self):
            return None if self.sent else 1

        def action_entries(self):
            if not self.sent:
                return {}
            return {
                1: ActionEntry(
                    1,
                    ["ls"],
                    str(tmp_path),
                    "x",
                    "origin",
                    "none",
                    str(tmp_path),
                    "repo",
                    output="done",
                    finished=True,
                    status=0,
                )
            }

        def action_rejection(self, entry_id):
            return None

        def status(self):
            return "offline"

        def run_action(self, request):
            self.sent = True

    class Progress:
        def entry_id(self, index):
            return 1

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    outcome = run_actions(
        Client(), [ActionRun(["ls"], tmp_path)], Progress(), groups=[], transport="none"
    )
    assert outcome.results[0].status == 0
    assert outcome.output == "done"


def _asking_server(release):
    """A state service whose every action asks one question, then waits."""
    from jailbee.prompt_channel import CommandEnd, Prompt

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                try:
                    CommandEnd(sock).ask(lambda n: Prompt(n, "text", "Remove?"))
                except (OSError, EOFError, ValueError):
                    pass

            threading.Thread(target=ask, daemon=True).start()

            def close_channel():
                release.wait(scaled(10))
                sock.shutdown(2)
                sock.close()

            self.closer = threading.Thread(target=close_channel, daemon=True)
            self.closer.start()

        def wait(self):
            self.closer.join(timeout=scaled(10))
            return 0

        def kill(self):
            release.set()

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
    return server


def test_action_on_another_repo_reaches_the_dashboard_that_started_it(runtime_dir, tmp_path):
    """A terminal dashboard started in repo A acting on registered repo B
    sees its own action and its question, instead of polling forever."""
    from jailbee.state_service.action_notifications import action_key, command_question_key

    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    release = threading.Event()
    _asking_server(release)
    client = StateClient(repo_a, dashboard_id="one", version="v1", spawn=lambda: None)
    client.start()

    def notices():
        return client.notifications()

    class Progress:
        def entry_id(self, index):
            return 71

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    try:
        client.wait_first_snapshot(scaled(3))
        outcomes = []
        # A daemon thread, not an executor: on the bug run_actions polls
        # forever, and the test must fail by assertion rather than hang.
        threading.Thread(
            target=lambda: outcomes.append(
                run_actions(
                    client,
                    [ActionRun(["repo", "rm", "b"], repo_b)],
                    Progress(),
                    groups=[RepoGroup("b", str(repo_b), None, [])],
                    transport="none",
                )
            ),
            daemon=True,
        ).start()
        try:
            _until(lambda: 71 in client.action_entries())
            _until(lambda: 71 in client.action_questions())
            assert client.action_questions()[71].can_answer
            # The stored notices are the action's too, not repo B's alone.
            _until(lambda: command_question_key(client.action_questions()[71]) in notices())
        finally:
            release.set()
        _until(lambda: bool(outcomes))
        assert outcomes[0].results[0].error is None
        _until(lambda: action_key(71) in notices())
    finally:
        release.set()
        client.close()


def test_owner_sees_its_action_outside_its_cwd_scope(runtime_dir, tmp_path):
    """Even a request without ``cwd_root`` reaches the dashboard that owns it."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    release = threading.Event()
    _asking_server(release)
    owner = StateClient(repo_a, dashboard_id="one", version="v1", spawn=lambda: None)
    other = StateClient(repo_a, dashboard_id="two", version="v1", spawn=lambda: None)
    owner.start()
    other.start()
    try:
        owner.wait_first_snapshot(scaled(3))
        other.wait_first_snapshot(scaled(3))
        owner.run_action(RunAction(72, ["ls"], str(repo_b), "b", "one", "none", str(repo_b), "b"))
        _until(lambda: 72 in owner.action_entries())
        _until(lambda: 72 in owner.action_questions())
        # A barrier: the service sends each connection its messages in order,
        # so once `other` sees its own later action it would have seen 72.
        other.run_action(RunAction(73, ["ls"], str(repo_a), "a", "two", "none", str(repo_a), "a"))
        _until(lambda: 73 in other.action_entries())
        assert 72 not in other.action_entries()
        assert 72 not in other.action_questions()
    finally:
        release.set()
        owner.close()
        other.close()


def test_unacknowledged_action_settles_with_an_error_instead_of_polling_forever(
    tmp_path, monkeypatch
):
    """A connected service that never publishes the entry (it is out of this
    dashboard's view) ends the wait with a clear error."""
    from jailbee.dashboard import service_actions

    clock = [0.0]

    class FakeTime:
        @staticmethod
        def monotonic():
            return clock[0]

        @staticmethod
        def sleep(seconds):
            clock[0] += seconds
            assert clock[0] < 600, "run_actions kept polling an unacknowledged action"

    monkeypatch.setattr(service_actions, "time", FakeTime)
    sent = []

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def action_connection(self):
            return 1

        def action_entries(self):
            return {}

        def action_rejection(self, entry_id):
            return None

        def status(self):
            return None

        def run_action(self, request):
            sent.append(request)

    outcome = run_actions(Client(), [ActionRun(["ls"], tmp_path)], groups=[], transport="none")
    assert len(sent) == 1
    assert "did not acknowledge" in outcome.results[0].error
    assert clock[0] >= service_actions.ACK_TIMEOUT_SECONDS


def test_time_spent_disconnected_does_not_count_against_the_ack_window(tmp_path, monkeypatch):
    from jailbee.dashboard import service_actions
    from jailbee.state_service.protocol import ActionEntry

    monkeypatch.setattr(service_actions, "RECONNECT_TIMEOUT_SECONDS", 100.0)
    clock = [0.0]

    class FakeTime:
        @staticmethod
        def monotonic():
            return clock[0]

        @staticmethod
        def sleep(seconds):
            clock[0] += seconds
            assert clock[0] < 600, "run_actions kept polling"

    monkeypatch.setattr(service_actions, "time", FakeTime)
    gap = service_actions.ACK_TIMEOUT_SECONDS + 5
    sent = []

    class Client:
        dashboard_id = "origin"
        excluded_prefixes = ()

        def action_connection(self):
            # Down right after the send, back (same connection) after `gap`.
            return None if sent and 0 < clock[0] < gap else 1

        def action_entries(self):
            if clock[0] < gap + 1:
                return {}
            entry = ActionEntry(5, ["ls"], str(tmp_path), "t", "origin", "none", str(tmp_path), "r")
            return {5: replace(entry, finished=True, status=0)}

        def action_rejection(self, entry_id):
            return None

        def status(self):
            return None

        def run_action(self, request):
            sent.append(request)
            clock[0] += 0.01

    class Progress:
        def entry_id(self, index):
            return 5

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    outcome = run_actions(
        Client(), [ActionRun(["ls"], tmp_path)], Progress(), groups=[], transport="none"
    )
    assert len(sent) == 1
    assert outcome.results[0].error is None
    assert outcome.results[0].status == 0


def test_non_owner_dashboard_in_the_target_repo_still_sees_an_action_started_elsewhere(
    runtime_dir, tmp_path
):
    """The entry is scoped to the repository it acts on, not to the directory
    its owner was started in, so a dashboard started in that repository sees it."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    release = threading.Event()
    _asking_server(release)
    owner = StateClient(repo_a, dashboard_id="one", version="v1", spawn=lambda: None)
    other = StateClient(repo_b, dashboard_id="two", version="v1", spawn=lambda: None)
    owner.start()
    other.start()

    class Progress:
        def entry_id(self, index):
            return 74

        def output(self, index, chunk):
            pass

        def question(self, index, asking):
            pass

    try:
        owner.wait_first_snapshot(scaled(3))
        other.wait_first_snapshot(scaled(3))
        # A daemon thread: a regression must fail by assertion, not by hanging.
        threading.Thread(
            target=lambda: run_actions(
                owner,
                [ActionRun(["repo", "rm", "b"], repo_b)],
                Progress(),
                groups=[RepoGroup("b", str(repo_b), None, [])],
                transport="none",
            ),
            daemon=True,
        ).start()
        _until(lambda: 74 in other.action_entries())
        assert other.action_entries()[74].cwd_root == str(repo_b.resolve())
        _until(lambda: 74 in other.action_questions())
    finally:
        release.set()
        owner.close()
        other.close()


def test_remote_client_presenting_the_owners_dashboard_id_does_not_bypass_scope(tmp_path):
    """Ownership is a local-dashboard exception: a web or ssh connection that
    merely claims the owner's id stays under scope and remote policy."""
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.state_service.server import _Client

    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    entry = ActionEntry(
        75,
        ["ls"],
        str(repo_b),
        "b",
        "one",
        "none",
        str(repo_b),
        "b",
        cwd_root=str(repo_b),
        owner_id="one",
    )
    server = StateServer(FakeGatherer(), version="v1")
    local = _Client(None, repo_a, dashboard_id="one")  # type: ignore[arg-type]  # writer unused
    assert server._in_scope(entry, local)
    for transport in ("web", "ssh"):
        remote = _Client(None, repo_a, dashboard_id="one", transport=transport)  # type: ignore[arg-type,call-overload]  # writer unused
        assert not server._in_scope(entry, remote)
