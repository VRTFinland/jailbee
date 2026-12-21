"""Action hosting over a real state service connection."""

import asyncio
import json
import os
import threading
import time
from pathlib import Path

import pytest

from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from jailbee.state_service.server import StateServer
from tests.load_env import scaled
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, reap_servers, track_server  # noqa: F401


def test_resolve_missing_notification_receives_reply(runtime_dir):
    from jailbee.state_service import paths
    from tests.test_state_server import Running

    paths.ensure_runtime_dir()
    from datetime import UTC, datetime

    from jailbee.state_service.protocol import UserNotification

    running = Running(FakeGatherer(), paths.socket_path())
    running.server.notifications.entries["present"] = UserNotification(
        key="present",
        type="action_failed",
        container="",
        session=None,
        title="failed",
        body=None,
        created_at=datetime.now(UTC),
        resolved=True,
    )
    client = StateClient(None, version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        assert client.resolve_notification("present") is False
        assert client.resolve_notification("missing") is False
    finally:
        client.close()


def test_resolve_notification_checks_current_episode(runtime_dir):
    from datetime import UTC, datetime, timedelta

    from jailbee.state_service import paths
    from jailbee.state_service.protocol import UserNotification
    from tests.test_state_server import Running

    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path())
    current = datetime.now(UTC)
    running.server.notifications.entries["present"] = UserNotification(
        "present", "action_failed", "", None, "Failed", None, current
    )
    client = StateClient(None, version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        assert not client.resolve_notification("present", created_at=current - timedelta(seconds=1))
        assert client.resolve_notification("present", created_at=current)
    finally:
        client.close()


def test_slow_view_does_not_block_another_view_on_same_connection(runtime_dir, monkeypatch):
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import ActionViewReply
    from tests.test_state_server import Running

    entered = threading.Event()
    release = threading.Event()

    def read_view(self, client, query):
        if query.name == "slow":
            entered.set()
            release.wait(5)
        return ActionViewReply(query.request_id, [{"name": query.name}])

    monkeypatch.setattr(StateServer, "_read_action_view", read_view)
    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path())
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.05,))
    client.start()
    client.wait_first_snapshot(scaled(3))
    slow = threading.Thread(
        target=lambda: client.action_view("accounts", "slow", timeout=scaled(4))
    )
    slow.start()
    try:
        assert entered.wait(scaled(2))
        reply = client.action_view("accounts", "fast", timeout=scaled(1))
        assert reply.rows == [{"name": "fast"}]
    finally:
        release.set()
        slow.join(5)
        client.close()


def test_job_dismissal_survives_restart_and_not_new_job(runtime_dir, tmp_path):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.state_service import paths
    from jailbee.state_service.dismissed_jobs import fingerprint
    from tests.test_state_server import Running
    from tests.web_fakes import snapshot

    started = datetime.now(UTC)
    initial = snapshot("alpha-one")
    info = initial.groups[0].containers[0]
    info.uuid = "incarnation-1"
    info.job_kind = "create"
    info.job_phase = "failed"
    info.job_started_at = started
    info.job_pid = 25
    initial.groups[0].repo_root = str(tmp_path)

    class Gatherer(FakeGatherer):
        def tick(self, **kw):
            return initial

    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    running = Running(Gatherer(), paths.socket_path(), engine=engine)
    client = StateClient(None, version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        reply = client.dismiss_batch([], [], ["alpha-one", "missing"])
        assert reply.job_rejections == {"missing": "Job unavailable, running or missing identity"}
        _until(lambda: fingerprint(info) in client.latest().dismissed_jobs)
        from jailbee.state_service.dismissed_jobs import load

        assert fingerprint(info) in load(engine)
        assert fingerprint(
            replace(info, job_started_at=started + timedelta(seconds=1))
        ) not in load(engine)
        assert fingerprint(replace(info, uuid="incarnation-2")) not in load(engine)
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(5)
    assert not running.thread.is_alive()
    initial.groups[0].containers[0] = replace(info, uuid="incarnation-2")
    Running(Gatherer(), paths.socket_path(), engine=engine)
    restarted = StateClient(None, version="v1", spawn=lambda: None)
    restarted.start()
    try:
        restarted.wait_first_snapshot(scaled(3))
        replay = restarted.latest()
        assert fingerprint(info) in replay.dismissed_jobs
        assert fingerprint(replay.groups[0].containers[0]) not in replay.dismissed_jobs
    finally:
        restarted.close()


def test_job_dismissal_rejects_stale_identity(runtime_dir, tmp_path):
    from dataclasses import replace
    from datetime import UTC, datetime

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.state_service import paths
    from jailbee.state_service.dismissed_jobs import fingerprint, load
    from tests.test_state_server import Running
    from tests.web_fakes import snapshot

    initial = snapshot("alpha-one")
    initial.groups[0].repo_root = str(tmp_path)
    info = initial.groups[0].containers[0]
    info.uuid = "new-incarnation"
    info.job_kind = "create"
    info.job_phase = "failed"
    info.job_started_at = datetime.now(UTC)
    info.job_pid = 25
    old_identity = fingerprint(replace(info, uuid="old-incarnation"))
    new_identity = fingerprint(info)
    assert old_identity and new_identity and old_identity != new_identity

    class Gatherer(FakeGatherer):
        def tick(self, **kw):
            return initial

    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    Running(Gatherer(), paths.socket_path(), engine=engine)
    client = StateClient(None, version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        stale = client.dismiss_batch(
            [], [], ["alpha-one"], job_identities={"alpha-one": old_identity}
        )
        assert stale.job_rejections == {"alpha-one": "Job changed; review the new job"}
        assert new_identity not in load(engine)
        # A browser that knew no identity is told so, not that the job changed.
        unknown = client.dismiss_batch([], [], ["alpha-one"], job_identities={"alpha-one": ""})
        assert unknown.job_rejections == {"alpha-one": "Job unavailable or missing identity"}
        current = client.dismiss_batch(
            [], [], ["alpha-one"], job_identities={"alpha-one": new_identity}
        )
        assert not current.job_rejections
        assert new_identity in load(engine)
    finally:
        client.close()


def test_remote_job_dismissal_rechecks_policy_and_registry(runtime_dir, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from jailbee import global_config
    from jailbee.remote_ssh import repo_scope
    from jailbee.state_service import paths
    from tests.test_state_server import Running
    from tests.web_fakes import snapshot

    initial = snapshot("alpha-one")
    group = initial.groups[0]
    group.repo_root = str(tmp_path)
    info = group.containers[0]
    info.job_kind = "create"
    info.job_phase = "failed"
    info.job_started_at = datetime.now(UTC)
    info.job_pid = 25
    config = global_config.GlobalConfig()
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    registered = [repo_scope.RepoChoice(group.prefix, tmp_path)]
    monkeypatch.setattr(repo_scope, "registered_repos", lambda **kw: registered)

    class Gatherer(FakeGatherer):
        def tick(self, **kw):
            return initial

    paths.ensure_runtime_dir()
    Running(Gatherer(), paths.socket_path())
    client = StateClient(None, transport="ssh", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        config.remote.ssh.excluded_repos = [group.prefix]
        assert "alpha-one" in client.dismiss_batch([], [], ["alpha-one"]).job_rejections
        config.remote.ssh.excluded_repos = []
        registered.clear()
        assert "alpha-one" in client.dismiss_batch([], [], ["alpha-one"]).job_rejections
        registered.append(repo_scope.RepoChoice(group.prefix, tmp_path))
        assert not client.dismiss_batch([], [], ["alpha-one"]).job_rejections
    finally:
        client.close()


def test_scoped_account_query_rechecks_policy_and_filters_shared_group_usage(
    runtime_dir, tmp_path, monkeypatch, make_cfg
):
    from jailbee.accounts.models import AgentActivity, AgentApiError, Slot
    from jailbee.accounts.overview import Overview, Row
    from jailbee.agent_status import AgentSummary
    from jailbee.dashboard.model import RepoGroup
    from jailbee.global_config import GlobalConfig
    from jailbee.remote_ssh.repo_scope import RepoChoice
    from tests.test_state_server import Running
    from tests.web_fakes import container, snapshot

    alpha = tmp_path / "alpha"
    hidden = tmp_path / "hidden"
    alpha.mkdir()
    hidden.mkdir()
    initial = snapshot("alpha-one")
    initial.groups[0].repo_root = str(alpha)
    initial.groups[0].containers[0].agent_status = (
        AgentSummary(
            "claude",
            "error:quota",
            None,
            None,
            1,
            AgentActivity(None, None, api_error=AgentApiError("quota", None, 429, "Limit reached")),
        ),
    )
    initial.groups.append(
        RepoGroup("hidden", str(hidden), None, [container("hidden-secret", repo="hidden")])
    )

    class Gatherer(FakeGatherer):
        def take_notifications(self):  # no notification spool
            return []

        def tick(self, **kw):
            return initial

    policy = GlobalConfig(
        remote={"web": {"commands": {"mode": "full"}, "excluded_repos": ["hidden"]}}
    )
    monkeypatch.setattr("jailbee.global_config.load_global_config", lambda *a: (policy, None))
    monkeypatch.setattr(
        "jailbee.remote_ssh.repo_scope.registered_repos",
        lambda **kw: [RepoChoice("alpha", alpha), RepoChoice("hidden", hidden)],
    )
    cfg = make_cfg(tmp_path)
    monkeypatch.setattr("jailbee.config.load_repo_config", lambda root: cfg)
    from jailbee.accounts.adapters.base import get_adapter

    monkeypatch.setattr(
        "jailbee.accounts.adapters.base.pooled_adapters", lambda cfg: [get_adapter("claude")]
    )
    monkeypatch.setattr(
        "jailbee.accounts.overview.build",
        lambda *a, **kw: Overview(
            (
                Row(
                    "claude",
                    Slot("work@example.test", tmp_path / "secret.json", True),
                    "shared",
                    None,
                    None,
                    ("alpha", "hidden"),
                    ("alpha-one", "hidden-secret"),
                ),
                Row("claude", None, "private", None, None, ("hidden",), ("hidden-secret",)),
            ),
            (),
            True,
        ),
    )
    from jailbee.state_service import paths

    paths.ensure_runtime_dir()
    sock_path = paths.socket_path()
    Running(Gatherer(), sock_path, view_incus=object())
    client = StateClient(None, version="v1", transport="web", spawn=lambda: None, backoff=(0.05,))
    client.start()
    client.wait_first_snapshot(scaled(3))

    def query():
        return client.action_view("accounts")

    reply = query()
    assert reply.error is None
    assert len(reply.rows) == 1
    assert reply.rows[0]["group"] == "shared"
    assert reply.rows[0]["account"] == "work@example.test"
    assert reply.rows[0]["quota"] == [
        {"container": "alpha-one", "kind": "quota", "detail": "Limit reached", "resets_at": None}
    ]
    assert "secret.json" not in json.dumps(reply.rows)
    assert reply.rows[0]["repos"] == ["alpha"]
    assert reply.rows[0]["containers"] == ["alpha-one"]
    assert "hidden" not in json.dumps(reply.rows)
    from datetime import UTC, datetime, timedelta

    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow

    instant = datetime.now(UTC)
    observed = AccountQuota(
        "codex",
        "shared",
        None,
        ("alpha", "hidden"),
        ("alpha-one", "hidden-secret"),
        instant,
        (QuotaWindow("five_hour", 42, instant + timedelta(hours=1)),),
    )
    calls = []

    def read_quota(groups, incus, *, probe_codex):
        calls.append(([g.prefix for g in groups], probe_codex))
        from dataclasses import replace

        return [
            observed,
            replace(observed, agent="claude", account="alex@example.com#11111111"),
            replace(observed, agent="claude", account="alex@other.com#22222222"),
        ]

    monkeypatch.setattr("jailbee.state_service.gatherer._collect_quota", read_quota)
    quota_reply = client.action_view("quota")
    assert quota_reply.error is None
    assert calls == [(["alpha"], True)]
    assert len(quota_reply.rows) == 3
    assert [row.get("display_label") for row in quota_reply.rows] == [
        "shared",
        "alex@example.com",
        "alex@other.com",
    ]
    assert quota_reply.rows[0]["windows"][0]["used_percentage"] == 42
    assert quota_reply.rows[0]["repos"] == ["alpha"]
    assert quota_reply.rows[0]["containers"] == ["alpha-one"]
    assert "hidden" not in json.dumps(quota_reply.rows)
    policy.remote.web.excluded_repos.append("alpha")
    assert query().rows == []
    policy.remote.web.commands.mode = "disabled"
    denied = query()
    assert denied.error and denied.rows == []
    client.close()


def test_outbox_plan_receives_all_remote_exclusions(runtime_dir, tmp_path, monkeypatch):
    from jailbee.global_config import GlobalConfig
    from jailbee.remote_ssh.repo_scope import RepoChoice
    from jailbee.state_service import paths
    from tests.test_state_server import Running
    from tests.web_fakes import snapshot

    initial = snapshot("alpha-one")
    initial.groups[0].repo_root = str(tmp_path)

    class Gatherer(FakeGatherer):
        def take_notifications(self):
            return []

        def tick(self, **kw):
            return initial

    policy = GlobalConfig(
        remote={"web": {"commands": {"mode": "full"}, "excluded_repos": ["policy"]}}
    )
    monkeypatch.setattr("jailbee.global_config.load_global_config", lambda *a: (policy, []))
    monkeypatch.setattr(
        "jailbee.remote_ssh.repo_scope.registered_repos",
        lambda **kw: [RepoChoice("alpha", tmp_path)],
    )
    captured = []

    def rows(*args, **kwargs):
        captured.append(kwargs["excluded_prefixes"])
        return []

    monkeypatch.setattr("jailbee.state_service.action_views.outbox_rows", rows)
    paths.ensure_runtime_dir()
    Running(Gatherer(), paths.socket_path(), view_incus=object())
    client = StateClient(
        None,
        version="v1",
        transport="web",
        excluded_prefixes=("client",),
        spawn=lambda: None,
        backoff=(0.05,),
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        reply = client.action_view("outbox", "alpha-one", ["request"], argv=["outbox", "apply"])
        assert reply.error is None
        assert captured == [["client", "policy", "request"]]
    finally:
        client.close()


def test_egress_read_uses_current_registered_scope_and_rechecks_after_domain_read(
    runtime_dir, tmp_path, monkeypatch
):
    from jailbee.egress_scope import EntryRow
    from jailbee.global_config import GlobalConfig
    from jailbee.remote_ssh.repo_scope import RepoChoice
    from jailbee.state_service import paths
    from tests.test_state_server import Running
    from tests.web_fakes import snapshot

    initial = snapshot("alpha-one")
    initial.groups[0].repo_root = str(tmp_path)

    class Gatherer(FakeGatherer):
        def take_notifications(self):  # no notification spool
            return []

        def tick(self, **kw):
            return initial

    policy = GlobalConfig(remote={"web": {"commands": {"mode": "full"}}})
    monkeypatch.setattr("jailbee.global_config.load_global_config", lambda *a: (policy, []))
    monkeypatch.setattr(
        "jailbee.remote_ssh.repo_scope.registered_repos",
        lambda **kw: [RepoChoice("alpha", tmp_path)],
    )

    def rows(*a):
        return (EntryRow("repo.example", "repo"), EntryRow("extra.example", "container"))

    monkeypatch.setattr("jailbee.dashboard.egress_data.load_egress_rows", rows)
    paths.ensure_runtime_dir()
    Running(Gatherer(), paths.socket_path(), view_incus=object())
    client = StateClient(None, version="v1", transport="web", spawn=lambda: None, backoff=(0.05,))
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        reply = client.action_view("egress", "alpha-one")
        assert reply.error is None
        assert [row["source"] for row in reply.rows] == ["repo", "container"]
        repo_reply = client.action_view("egress", "repo:alpha")
        assert repo_reply.error is None
        assert [row["source"] for row in repo_reply.rows] == ["repo"]
        assert client.action_view("egress", "repo:hidden").error
        assert client.action_view("egress", "repo:alpha", ["alpha"]).error
        assert client.action_view("egress", "hidden-secret").error
        assert client.action_view("egress", "alpha-one", ["alpha"]).error

        def revoke(*a):
            policy.remote.web.excluded_repos.append("alpha")
            return rows()

        monkeypatch.setattr("jailbee.dashboard.egress_data.load_egress_rows", revoke)
        denied = client.action_view("egress", "alpha-one")
        assert denied.error and denied.rows == []
        policy.remote.web.excluded_repos.clear()
        policy.remote.web.commands.mode = "disabled"
        assert client.action_view("egress", "alpha-one").error
    finally:
        client.close()


def test_running_action_keeps_server_alive_until_idle_after_completion(runtime_dir, tmp_path):
    from jailbee.state_service import paths

    started = threading.Event()
    finish = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()
            started.set()

        def wait(self):
            finish.wait(scaled(3))
            return 0

        def kill(self):
            finish.set()

    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        idle_timeout=0.3,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    client.wait_first_snapshot(scaled(3))
    try:
        client.run_action(
            RunAction(42, ["ls"], str(tmp_path), "t", "one", "none", str(tmp_path), "repo")
        )
        assert started.wait(scaled(2))
        client.close()
        time.sleep(0.6)
        assert thread.is_alive()
        finish.set()
        time.sleep(0.1)
        assert thread.is_alive()
        thread.join(scaled(2))
        assert not thread.is_alive()
    finally:
        finish.set()
        client.close()


def test_question_survives_last_disconnect(runtime_dir, tmp_path):
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        idle_timeout=0.3,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    first = StateClient(None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,))
    first.start()
    first.wait_first_snapshot(scaled(3))
    first.run_action(
        RunAction(43, ["ls"], str(tmp_path), "t", "one", "none", str(tmp_path), "repo")
    )
    _until(lambda: 43 in first.action_questions())
    first.close()
    time.sleep(0.6)
    assert thread.is_alive()
    second = StateClient(
        None, dashboard_id="two", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    second.start()
    try:
        second.wait_first_snapshot(scaled(3))
        _until(lambda: 43 in second.action_questions())
        second.answer_action_question(43, second.action_questions()[43].question_id, True)
        _until(lambda: bool(answers))
        assert answers[0].value is True
    finally:
        second.close()


def test_shutdown_kills_verbose_child_and_persists_interrupted(runtime_dir, tmp_path):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import load
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import Shutdown
    from tests.test_state_server import Conn

    children = []

    class Child:
        def __init__(self, sock):
            self.sock = sock
            self.stopped = threading.Event()
            read, self.write = os.pipe()
            self.stdout = os.fdopen(read, "rb")

            def work():
                try:
                    os.write(self.write, b"x" * 4096)
                    command = CommandEnd(sock)
                    command.ask(lambda n: Prompt(n, "confirm", "Proceed?"))
                    command.close()
                except (OSError, EOFError):
                    pass
                finally:
                    os.close(self.write)
                    self.stopped.set()

            self.thread = threading.Thread(target=work)
            self.thread.start()
            children.append(self)

        def wait(self):
            self.thread.join(scaled(3))
            return -9

        def kill(self):
            self.sock.shutdown(2)

    paths.ensure_runtime_dir()
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    client.wait_first_snapshot(scaled(3))
    try:
        client.run_action(
            RunAction(44, ["ls"], str(tmp_path), "t", "one", "none", str(tmp_path), "repo")
        )
        _until(lambda: 44 in client.action_questions())
        conn = Conn(paths.socket_path(), version="v0")
        conn.send(Shutdown())
        thread.join(scaled(4))
        assert not thread.is_alive()
        assert children[0].stopped.is_set()
        assert load(engine)[0].state == "interrupted"
        conn.sock.close()
    finally:
        client.close()
        engine.dispose()


def test_service_action_uses_request_environment_not_server_environment(
    runtime_dir, tmp_path, monkeypatch
):
    captured = {}

    class Child:
        stdout = None

        def __init__(self, prompt_sock):
            prompt_sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(_argv, *, cwd, env, prompt_sock):
        captured.update(env)
        return Child(prompt_sock)

    monkeypatch.setenv("JAILBEE_REMOTE_SESSION", "1")
    monkeypatch.setenv("JAILBEE_REMOTE_TRANSPORT", "ssh")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/service/agent.sock")
    monkeypatch.setenv("DISPLAY", ":service")

    from jailbee.state_service import paths

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", transport="none", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                777,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
                environment={"PATH": "/request/bin", "DISPLAY": ":request"},
                excluded_prefixes=["secret-repo"],
            )
        )
        _until(
            lambda: (
                client.action_entries().get(777, None) is not None
                and client.action_entries()[777].finished
            )
        )
        assert captured["PATH"] == "/request/bin"
        assert captured["DISPLAY"] == ":request"
        assert "SSH_AUTH_SOCK" not in captured
        assert "JAILBEE_REMOTE_SESSION" not in captured
        assert "JAILBEE_REMOTE_TRANSPORT" not in captured
        assert client.action_entries()[777].excluded_prefixes == ["secret-repo"]
    finally:
        client.close()


@pytest.mark.parametrize(
    "argv, policy, reason",
    [
        (["restart", "x"], {"commands": {"mode": "disabled"}}, "disabled"),
        (["mount", "--", "aws", "x"], {"commands": {"mode": "full"}}, "host"),
        (["orchestrate", "grant", "x"], {"orchestration": "off"}, "orchestration is off"),
        (["account", "group", "create", "shared"], {"commands": {"mode": "full"}}, "host"),
        (["net", "egress", "add", "--container", "x"], {"commands": {"mode": "full"}}, "host"),
        (
            ["net", "egress", "rm", "repo.example", "--repo"],
            {"commands": {"mode": "full"}, "network": True},
            "may not set --repo",
        ),
    ],
)
def test_web_policy_refuses_actions_before_spawn(
    runtime_dir, tmp_path, monkeypatch, argv, policy, reason
):
    from jailbee import global_config
    from jailbee.state_service import paths

    monkeypatch.setattr(
        global_config,
        "load_global_config",
        lambda path: (global_config.GlobalConfig(remote={"web": policy}), []),
    )
    spawned = []
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: spawned.append(True)
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                111, argv, str(tmp_path), "x", "web", "web", str(tmp_path), "repo", owner_id="web"
            )
        )
        _until(lambda: client.action_rejection(111) is not None)
        assert reason in client.action_rejection(111)
        assert not spawned
        assert 111 not in client.action_entries()
    finally:
        client.close()


def test_web_outbox_approval_reaches_the_runner_only_on_the_internal_path(
    runtime_dir, tmp_path, monkeypatch
):
    from jailbee import global_config
    from jailbee.remote_ssh import repo_scope
    from jailbee.state_service import paths
    from tests.test_state_server import Running

    config = global_config.GlobalConfig(remote={"web": {"commands": {"mode": "full"}}})
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kw: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    spawned = []

    class Child:
        stdout = None

        def wait(self):
            return 0

    def spawn(argv, *, cwd, env, prompt_sock):
        spawned.append(argv)
        prompt_sock.close()
        return Child()

    paths.ensure_runtime_dir()
    running = Running(FakeGatherer(), paths.socket_path())
    running.server._action_spawn = spawn  # subprocess boundary, not the policy under test
    client = StateClient(
        None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        argv = ["outbox", "apply", "repo-x", "issue/a.json", "--revision", "r1", "-y"]
        root = str(tmp_path)
        client.run_action(
            RunAction(111, argv, root, "repo-x", "Phone", "web", root, "repo", owner_id="web")
        )
        _until(lambda: client.action_rejection(111) is not None)
        assert "may not set --yes" in client.action_rejection(111)
        assert not spawned

        client.run_action(
            RunAction(
                112,
                argv,
                root,
                "repo-x",
                "Phone",
                "web",
                root,
                "repo",
                owner_id="web",
                approved_outbox=True,
            )
        )
        _until(
            lambda: (
                client.action_rejection(112) is not None
                or (112 in client.action_entries() and client.action_entries()[112].finished)
            )
        )
        assert client.action_rejection(112) is None
        assert client.action_entries()[112].status == 0
        assert len(spawned) == 1 and spawned[0][-len(argv) :] == argv
    finally:
        client.close()


def test_remote_refusal_precedes_spawn_and_local_is_unaffected(runtime_dir, tmp_path, monkeypatch):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="disabled")
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    spawned = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(*args, **kwargs):
        spawned.append(True)
        return Child(kwargs["prompt_sock"])

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local = StateClient(
        None, dashboard_id="local", transport="none", version="v1", spawn=lambda: None
    )
    remote.start()
    local.start()
    try:
        remote.wait_first_snapshot(scaled(3))
        local.wait_first_snapshot(scaled(3))
        remote.run_action(
            RunAction(
                111,
                ["destroy", "x"],
                str(tmp_path),
                "x",
                "remote",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: remote.action_rejection(111) is not None)
        assert not spawned
        assert 111 not in remote.action_entries()
        local.run_action(
            RunAction(
                112,
                ["destroy", "x"],
                str(tmp_path),
                "x",
                "local",
                "ssh",
                str(tmp_path),
                "repo",
            )
        )
        _until(
            lambda: (
                local.action_entries().get(112) is not None and local.action_entries()[112].finished
            )
        )
        assert spawned == [True]
    finally:
        remote.close()
        local.close()


@pytest.mark.parametrize("answer", [True, None])
def test_remote_cannot_answer_or_abort_local_question(runtime_dir, tmp_path, monkeypatch, answer):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="disabled")
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    from jailbee.remote_ssh import repo_scope

    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kwargs: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                channel = CommandEnd(sock)
                answers.append(channel.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                channel.close()

            self.thread = threading.Thread(target=ask, daemon=True)
            self.thread.start()

        def wait(self):
            self.thread.join(5)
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
    local = StateClient(
        None, dashboard_id="local", transport="none", version="v1", spawn=lambda: None
    )
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local.start()
    remote.start()
    try:
        local.wait_first_snapshot(scaled(3))
        remote.wait_first_snapshot(scaled(3))
        local.run_action(
            RunAction(
                113,
                ["destroy", "x"],
                str(tmp_path),
                "x",
                "local",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 113 in remote.action_questions())
        question = remote.action_questions()[113]
        assert not question.can_answer
        assert question.reason == "answer in a local dashboard"
        remote.answer_action_question(113, question.question_id, answer)
        _until(lambda: remote.action_rejection(113) is not None)
        assert not answers
        assert 113 in local.action_questions()
        local.answer_action_question(113, question.question_id, True)
        _until(lambda: bool(answers))
        assert answers[0].value is True
    finally:
        local.close()
        remote.close()


def test_allowed_ssh_action_ignores_service_environment(runtime_dir, tmp_path, monkeypatch):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    from jailbee.remote_ssh import repo_scope

    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kwargs: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    monkeypatch.setenv("JAILBEE_REMOTE_SESSION", "1")
    monkeypatch.setenv("JAILBEE_REMOTE_TRANSPORT", "ssh")
    monkeypatch.delenv("JAILBEE_REMOTE_EXCLUDED_REPOS", raising=False)
    spawned = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(*args, **kwargs):
        spawned.append(kwargs["env"])
        return Child(kwargs["prompt_sock"])

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                114,
                ["ls"],
                str(tmp_path),
                "x",
                "remote",
                "none",
                str(tmp_path),
                "repo",
                environment={"PATH": "/bin"},
            )
        )
        _until(lambda: 114 in client.action_entries() and client.action_entries()[114].finished)
        assert client.action_entries()[114].status == 0
        assert len(spawned) == 1
    finally:
        client.close()


def test_global_restricted_remote_sees_orphan_question_read_only(
    runtime_dir, tmp_path, monkeypatch
):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="full")
    config.remote.ssh.restrict_host = True
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                channel = CommandEnd(sock)
                answers.append(channel.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                channel.close()

            self.thread = threading.Thread(target=ask, daemon=True)
            self.thread.start()

        def wait(self):
            self.thread.join(5)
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
    local = StateClient(
        None, dashboard_id="local", transport="none", version="v1", spawn=lambda: None
    )
    remote = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    local.start()
    remote.start()
    try:
        local.wait_first_snapshot(scaled(3))
        remote.wait_first_snapshot(scaled(3))
        local.run_action(
            RunAction(
                118,
                ["orphan", "destroy", "x"],
                str(tmp_path),
                "x",
                "local",
                "none",
                str(tmp_path),
                "",
            )
        )
        _until(lambda: 118 in remote.action_questions())
        question = remote.action_questions()[118]
        assert not question.can_answer
        assert question.reason == "answer in a local dashboard"
        remote.answer_action_question(118, question.question_id, None)
        _until(lambda: remote.action_rejection(118) is not None)
        assert not answers
        local.answer_action_question(118, question.question_id, True)
        _until(lambda: bool(answers))
    finally:
        local.close()
        remote.close()


def test_unrestricted_remote_orphan_runs_from_home(runtime_dir, tmp_path, monkeypatch):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="allowlist", allow=["orphan destroy"])
    config.remote.ssh.restrict_host = False
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    spawned = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(*args, **kwargs):
        spawned.append(kwargs["cwd"])
        return Child(kwargs["prompt_sock"])

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                117,
                ["orphan", "destroy", "x"],
                str(tmp_path),
                "x",
                "remote",
                "none",
                str(tmp_path),
                "arbitrary",
                environment={"PATH": "/bin"},
            )
        )
        _until(
            lambda: (
                client.action_rejection(117) is not None
                or (117 in client.action_entries() and client.action_entries()[117].finished)
            )
        )
        assert client.action_rejection(117) is None
        assert spawned == [tmp_path]
    finally:
        client.close()


def test_remote_orphan_policy_is_checked_before_repo_scope(runtime_dir, tmp_path, monkeypatch):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.remote_ssh import repo_scope
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="allowlist", allow=["orphan destroy"])
    config.remote.ssh.restrict_host = True
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kwargs: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    spawned = []
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: spawned.append(True)
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                116,
                ["orphan", "destroy", "x"],
                str(tmp_path),
                "x",
                "remote",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: client.action_rejection(116) is not None)
        assert not spawned
        assert 116 not in client.action_entries()
    finally:
        client.close()


def test_remote_cannot_spoof_registered_repo_scope(runtime_dir, tmp_path, monkeypatch):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.remote_ssh import repo_scope
    from jailbee.state_service import paths

    public = tmp_path / "public"
    private = tmp_path / "private"
    public.mkdir()
    private.mkdir()
    config = global_config.GlobalConfig()
    config.remote.ssh.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
    config.remote.ssh.excluded_repos = ["private"]
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope,
        "registered_repos",
        lambda **kwargs: [
            repo_scope.RepoChoice("public", public),
            repo_scope.RepoChoice("private", private),
        ],
    )
    spawned = []
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: spawned.append(True)
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="remote", transport="ssh", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                115,
                ["ls"],
                str(private),
                "x",
                "remote",
                "none",
                str(public),
                "public",
                environment={"PATH": "/bin"},
            )
        )
        _until(lambda: client.action_rejection(115) is not None)
        assert not spawned
        assert 115 not in client.action_entries()
    finally:
        client.close()


def test_sequential_batch_timestamps_follow_launch(runtime_dir, tmp_path, monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from jailbee.state_service import paths
    from jailbee.state_service import server as server_module
    from jailbee.state_service.protocol import RunActionBatch

    class Clock(datetime):
        current = datetime.now(UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(server_module, "datetime", Clock)

    class TimedGatherer(FakeGatherer):
        gathered_at = None

        def tick(self, **kwargs):
            snapshot = super().tick(**kwargs)
            if snapshot is not None and self.gathered_at is not None:
                return replace(snapshot, gathered_at=self.gathered_at)
            return snapshot

    gatherer = TimedGatherer()

    started = threading.Event()
    release = threading.Event()
    second = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock, first):
            sock.close()
            self.first = first
            (started if first else second).set()

        def wait(self):
            if self.first:
                assert release.wait(10)
            return 0

        def kill(self):
            release.set()

    paths.ensure_runtime_dir()
    server = StateServer(
        gatherer,
        version="v1",
        action_spawn=lambda argv, **kw: Child(kw["prompt_sock"], "first" in argv),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        requests = [
            RunAction(
                i,
                [name],
                str(tmp_path),
                "x",
                "one",
                "none",
                str(tmp_path),
                "repo",
                batch_id=99,
                batch_members=[name],
            )
            for i, name in [(101, "first"), (102, "second")]
        ]
        client.run_action_batch(RunActionBatch(requests))
        assert started.wait(10)
        _until(
            lambda: (
                set(client.action_entries()) >= {101, 102}
                and client.action_entries()[101].started_at is not None
            )
        )
        assert client.action_entries()[101].started_at is not None
        assert client.action_entries()[102].started_at is None
        assert client.action_entries()[101].batch_id == 99
        assert client.action_entries()[102].batch_members == ["second"]
        assert not second.is_set()
        future = Clock.current + server.notifications.archive_expiry + timedelta(seconds=1)
        gatherer.gathered_at = future
        client.refresh()
        _until(lambda: client.latest() is not None and client.latest().gathered_at == future)
        assert set(client.action_entries()) >= {101, 102}
        Clock.current = future
        gatherer.gathered_at = None
        client.refresh()
        _until(lambda: client.latest() is not None and client.latest().gathered_at != future)
        release.set()
        assert second.wait(10)
        _until(lambda: client.action_entries()[102].finished)
        first, later = (client.action_entries()[i] for i in (101, 102))
        gatherer.gathered_at = future
        client.refresh()
        _until(lambda: client.latest() is not None and client.latest().gathered_at == future)
        assert 102 in client.action_entries()
        assert first.finished_at is not None
        assert later.started_at is not None
        assert later.started_at >= first.finished_at
    finally:
        release.set()
        client.close()


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_batch_continues_after_origin_dashboard_closes(runtime_dir, tmp_path, mode):
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import RunActionBatch

    started = threading.Event()
    release = threading.Event()
    second = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock, first):
            sock.close()
            self.first = first
            (started if first else second).set()

        def wait(self):
            if self.first:
                assert release.wait(10)
            return 0

        def kill(self):
            release.set()

    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        action_spawn=lambda argv, **kw: Child(kw["prompt_sock"], "first" in argv),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        requests = [
            RunAction(i, [name], str(tmp_path), "x", "one", "none", str(tmp_path), "repo")
            for i, name in [(101, "first"), (102, "second")]
        ]
        client.run_action_batch(RunActionBatch(requests, mode=mode))
        assert started.wait(10)
        _until(lambda: set(client.action_entries()) >= {101, 102})
        if mode == "parallel":
            assert second.wait(scaled(3)), "second child must start while first is blocked"
        else:
            assert not second.is_set()
        client.close()
        release.set()
        assert second.wait(10)
    finally:
        release.set()
        client.close()


def test_batch_shutdown_never_starts_pending_action(runtime_dir, tmp_path):
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import RunActionBatch, Shutdown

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
            assert release.wait(10)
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
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        requests = [
            RunAction(i, ["ls"], str(tmp_path), "x", "one", "none", str(tmp_path), "repo")
            for i in (101, 102)
        ]
        client.run_action_batch(RunActionBatch(requests))
        assert started.wait(10)
        client._send(Shutdown())
        thread.join(10)
        assert not thread.is_alive()
        assert len(spawns) == 1
    finally:
        release.set()
        client.close()


def test_batch_continues_after_nonzero_exit(runtime_dir, tmp_path):
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import RunActionBatch

    spawns = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()
            spawns.append(1)
            self.status = 7 if len(spawns) == 1 else 0

        def wait(self):
            return self.status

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
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        requests = [
            RunAction(i, ["ls"], str(tmp_path), "x", "one", "none", str(tmp_path), "repo")
            for i in (101, 102)
        ]
        client.run_action_batch(RunActionBatch(requests))
        _until(
            lambda: bool(client.action_entries().get(102) and client.action_entries()[102].finished)
        )
        assert [client.action_entries()[i].status for i in (101, 102)] == [7, 0]
    finally:
        client.close()


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_batch_rejects_duplicate_ids_without_starting_any_action(runtime_dir, tmp_path, mode):
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import RunActionBatch

    spawned = []
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: spawned.append(1)
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        request = RunAction(101, ["ls"], str(tmp_path), "x", "one", "none", str(tmp_path), "repo")
        client.run_action_batch(RunActionBatch([request, request], mode=mode))
        _until(lambda: client.action_rejection(101) is not None)
        assert not spawned
        assert not client.action_entries()
    finally:
        client.close()


def test_action_streams_output_and_result(runtime_dir, tmp_path):
    class Child:
        def __init__(self, prompt_sock):
            prompt_sock.close()
            read, write = os.pipe()
            os.write(write, b"hello\n")
            os.close(write)
            self.stdout = os.fdopen(read, "rb")

        def wait(self):
            return 7

        def kill(self):
            pass

    from jailbee.state_service import paths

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
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                123,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(
            lambda: bool(client.action_entries().get(123) and client.action_entries()[123].finished)
        )
        assert client.action_entries()[123].status == 7
        assert client.action_entries()[123].output == "hello\n"
        entry = client.action_entries()[123]
        assert entry.started_at is not None
        assert entry.started_at.utcoffset() is not None
        assert entry.finished_at is not None
        assert entry.started_at <= entry.finished_at
    finally:
        client.close()


def test_member_output_and_state_are_replayed_without_shared_output(
    runtime_dir, tmp_path, monkeypatch
):
    import sys

    from jailbee.dashboard import runner
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import RunActionBatch
    from tests.test_state_server import Running

    code = """
from jailbee.dashboard.member_progress import member_output
print('plan')
with member_output('first'):
    print('first output')
with member_output('second') as member:
    print('second output')
    member.fail()
print('summary')
raise SystemExit(1)
"""
    monkeypatch.setattr(runner, "cli_argv", lambda _: [sys.executable, "-c", code])
    paths.ensure_runtime_dir()
    Running(FakeGatherer(), paths.socket_path())
    request = RunAction(
        123,
        ["git", "pull", "first", "second", "third"],
        str(tmp_path),
        "first, second, third",
        "dashboard",
        "none",
        str(tmp_path),
        "repo",
        batch_id=9,
        batch_members=["first", "second", "third"],
    )
    client = StateClient(None, dashboard_id="dashboard", version="v1", spawn=lambda: None)
    observer = StateClient(None, dashboard_id="observer", version="v1", spawn=lambda: None)
    client.start()
    try:
        assert client.wait_first_snapshot(scaled(3))
        client.run_action_batch(RunActionBatch([request]))
        _until(lambda: bool((entry := client.action_entries().get(123)) and entry.finished))
        entry = client.action_entries()[123]
        assert entry.output == "plan\nfirst output\nsecond output\nsummary\n"
        assert {name: (p.state, p.output) for name, p in entry.member_progress.items()} == {
            "first": ("done", "first output\n"),
            "second": ("failed", "second output\n"),
            "third": ("queued", ""),
        }
        observer.start()
        _until(
            lambda: (replay := observer.action_entries().get(123)) is not None and replay.finished
        )
        assert observer.action_entries()[123].member_progress == entry.member_progress
    finally:
        observer.close()
        client.close()


def test_action_events_are_broadcast_to_same_scope_clients(runtime_dir, tmp_path):
    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    from jailbee.state_service import paths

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

    def connect(identity):
        client = StateClient(
            tmp_path, dashboard_id=identity, version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    first, second = connect("one"), connect("two")
    try:
        first.run_action(
            RunAction(
                123,
                ["ls"],
                str(tmp_path),
                "target",
                "one",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 123 in first.action_entries() and 123 in second.action_entries())
        _until(
            lambda: first.action_entries()[123].finished and second.action_entries()[123].finished
        )
        assert first.action_entries()[123].output == second.action_entries()[123].output
    finally:
        first.close()
        second.close()


def test_late_client_gets_finished_action_and_can_dismiss_for_all(runtime_dir, tmp_path):
    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    from jailbee.state_service import paths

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

    def connect(identity):
        client = StateClient(
            tmp_path, dashboard_id=identity, version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    first = connect("one")
    first.run_action(
        RunAction(321, ["ls"], str(tmp_path), "target", "one", "none", str(tmp_path), "repo")
    )
    _until(
        lambda: first.action_entries().get(321) is not None and first.action_entries()[321].finished
    )
    late = connect("late")
    try:
        _until(lambda: 321 in late.action_entries() and late.action_entries()[321].finished)
        assert late.action_entries()[321].output == first.action_entries()[321].output
        late.dismiss_action(321)
        _until(lambda: 321 not in first.action_entries() and 321 not in late.action_entries())
    finally:
        first.close()
        late.close()


def test_wire_action_messages_round_trip():
    from jailbee.state_service.protocol import (
        ActionEntry,
        ActionFinish,
        ActionOutput,
        ActionRejected,
        decode,
        encode,
    )

    messages = [
        RunAction(1, ["ls"], "/repo", "a", "dashboard", "none", "/repo", "r"),
        ActionEntry(1, ["ls"], "/repo", "a", "dashboard", "none", "/repo", "r"),
        ActionOutput(1, "text"),
        ActionFinish(1, 0),
        ActionRejected(1, "duplicate"),
    ]
    for message in messages:
        wire = encode(message)
        if isinstance(message, (RunAction, ActionEntry)):
            assert "critical" not in json.loads(wire)
        assert decode(wire) == message


@pytest.mark.parametrize("value", [True, None])
def test_question_is_answered_by_first_dashboard_over_real_channel(runtime_dir, tmp_path, value):
    from jailbee.prompt_channel import Cancel, CommandEnd, Prompt
    from jailbee.state_service import paths

    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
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
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    second = StateClient(
        None, dashboard_id="second", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    second.start()
    outsider = StateClient(
        None,
        dashboard_id="outside",
        excluded_prefixes=("repo",),
        version="v1",
        spawn=lambda: None,
        backoff=(0.05,),
    )
    outsider.start()
    try:
        client.wait_first_snapshot(scaled(3))
        second.wait_first_snapshot(scaled(3))
        outsider.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                17,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 17 in client.action_questions() and 17 in second.action_questions())
        question = second.action_questions()[17]
        assert client.action_entries()[17].state == "awaiting"
        assert question.prompt.question == "Proceed?"
        notice_key = f'["command_question","17","{question.question_id}"]'
        _until(lambda: notice_key in second.notifications())
        notice = second.notifications()[notice_key]
        assert (notice.type, notice.title, notice.body, notice.resolved) == (
            "questions",
            "jailbee ls",
            "Proceed?",
            False,
        )
        assert notice_key not in outsider.notifications()
        assert not second.resolve_notification(notice_key)
        assert second.action_questions()[17] == question
        late = StateClient(
            None, dashboard_id="late", version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        late.start()
        try:
            late.wait_first_snapshot(scaled(3))
            _until(lambda: 17 in late.action_questions())
            assert late.action_questions()[17] == question
        finally:
            late.close()
        assert 17 not in outsider.action_questions()
        outsider.answer_action_question(17, question.question_id, False)
        second.answer_action_question(17, question.question_id + 1, False)
        second.answer_action_question(17, question.question_id, value)
        second.answer_action_question(17, question.question_id, False)
        _until(lambda: bool(answers))
        if value is None:
            assert isinstance(answers[0], Cancel)
        else:
            assert answers[0].value is True
        _until(lambda: 17 not in client.action_questions() and 17 not in second.action_questions())
    finally:
        client.close()
        second.close()
        outsider.close()


def test_declining_merge_marks_all_targets_not_run_without_failure_notice(runtime_dir, tmp_path):
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths
    from jailbee.state_service.action_notifications import action_key

    class Child:
        stdout = None

        def __init__(self, sock):
            self.command = CommandEnd(sock)

            def ask():
                try:
                    self.command.ask(lambda n: Prompt(n, "confirm", "Merge now?"))
                finally:
                    self.command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(scaled(3))
            return 1

        def kill(self):
            self.command.close()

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
    client = StateClient(None, dashboard_id="dashboard", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                17,
                ["merge", "source", "--into", "one", "--into", "two", "--confirm"],
                str(tmp_path),
                "source",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
                batch_id=17,
                batch_members=["one", "two"],
            )
        )
        _until(lambda: 17 in client.action_questions())
        client.answer_action_question(17, client.action_questions()[17].question_id, False)
        _until(lambda: client.action_entries()[17].finished)
        entry = client.action_entries()[17]
        assert entry.state == "cancelled" and entry.cancelled and entry.declined
        assert {name: member.state for name, member in entry.member_progress.items()} == {
            "one": "queued",
            "two": "queued",
        }
        assert action_key(17) not in client.notifications()
    finally:
        client.close()


def test_stopping_waiting_action_cancels_question_and_interrupts(runtime_dir, tmp_path):
    from jailbee.prompt_channel import Cancel, CommandEnd, Prompt
    from jailbee.state_service import paths

    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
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
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    second = StateClient(
        None, dashboard_id="second", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    second.start()
    outsider = StateClient(
        None,
        dashboard_id="outside",
        excluded_prefixes=("repo",),
        version="v1",
        spawn=lambda: None,
        backoff=(0.05,),
    )
    outsider.start()
    try:
        client.wait_first_snapshot(scaled(3))
        second.wait_first_snapshot(scaled(3))
        outsider.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                17,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 17 in client.action_questions() and 17 in second.action_questions())
        second.cancel_action(17)
        _until(lambda: bool(answers))
        assert isinstance(answers[0], Cancel)
        _until(lambda: client.action_entries()[17].finished)
        assert client.action_entries()[17].state == "interrupted"
        _until(lambda: 17 not in client.action_questions() and 17 not in second.action_questions())
    finally:
        client.close()
        second.close()
        outsider.close()


def test_prompt_channel_eof_clears_question(runtime_dir, tmp_path):
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    release = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock):
            self.sock = sock

            def ask():
                command = CommandEnd(sock)
                try:
                    command.ask(lambda n: Prompt(n, "text", "Name?"))
                except (OSError, EOFError, ValueError):
                    pass

            self.thread = threading.Thread(target=ask, daemon=True)
            self.thread.start()

            def close_channel():
                release.wait(5)
                sock.shutdown(2)
                sock.close()

            threading.Thread(target=close_channel, daemon=True).start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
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
    client = StateClient(
        None, dashboard_id="origin", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(19, ["ls"], str(tmp_path), "target", "origin", "none", str(tmp_path), "repo")
        )
        _until(lambda: 19 in client.action_questions())
        release.set()
        _until(lambda: 19 not in client.action_questions())
        _until(lambda: client.action_entries()[19].finished)
        assert not client.action_entries()[19].cancelled
        assert client.action_entries()[19].state == "failed"
        assert any(n.type == "action_failed" for n in server.notifications.entries.values())
    finally:
        release.set()
        client.close()


def test_reconnect_replays_entries_in_repository_scope_and_rejects_duplicate(runtime_dir, tmp_path):
    from jailbee.state_service import paths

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

    def connect(identity, cwd_root=None):
        client = StateClient(
            cwd_root, dashboard_id=identity, version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    first = connect("one")
    request = RunAction(
        55,
        ["ls"],
        str(tmp_path),
        "target",
        "one",
        "none",
        str(tmp_path),
        "repo",
        request_id="tab-a-restart-uuid",
    )
    first.run_action(request)
    _until(
        lambda: first.action_entries().get(55) is not None and first.action_entries()[55].finished
    )
    first.close()
    other = connect("other", tmp_path / "another-repo")
    again = connect("one")
    try:
        _until(lambda: 55 in again.action_entries())
        assert 55 not in other.action_entries()
        assert again.action_entries()[55].finished
        assert again.action_entries()[55].request_id == "tab-a-restart-uuid"
        again.run_action(request)
        _until(lambda: again.action_rejection(55) is not None)
        assert again.action_entries()[55].status == 0
    finally:
        other.close()
        again.close()


def test_large_escaped_output_is_bounded_and_replayed(runtime_dir, tmp_path):
    from jailbee.dashboard.runner import OUTPUT_DROPPED_MARKER, OUTPUT_KEEP_CHARS
    from jailbee.state_service import paths

    text = ('\x01\n\\"' * (OUTPUT_KEEP_CHARS // 2)) + "THE END"
    output_file = tmp_path / "output"
    output_file.write_bytes(text.encode())

    class Child:
        def __init__(self, sock):
            sock.close()
            self.stdout = output_file.open("rb")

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

    def connect():
        client = StateClient(
            None, dashboard_id="large", version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    client = connect()
    try:
        client.run_action(
            RunAction(
                99,
                ["ls", "\x01" * 12000],
                str(tmp_path),
                "target",
                "large",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(
            lambda: (
                client.action_entries().get(99) is not None and client.action_entries()[99].finished
            )
        )
        expected = OUTPUT_DROPPED_MARKER + text[-OUTPUT_KEEP_CHARS:]
        assert client.action_entries()[99].output == expected
    finally:
        client.close()
    again = connect()
    try:
        _until(lambda: 99 in again.action_entries())
        assert again.action_entries()[99].output == expected
    finally:
        again.close()


def test_slow_action_reader_is_dropped_without_blocking_other_client(
    runtime_dir, tmp_path, monkeypatch
):
    import socket

    from jailbee.state_service import paths
    from jailbee.state_service import server as server_module
    from jailbee.state_service.protocol import PROTOCOL, Hello, encode

    monkeypatch.setattr(server_module, "MAX_ACTION_BUFFER_BYTES", 32768, raising=False)
    source = tmp_path / "large-output"
    source.write_bytes(b"a" * (8 * 1024 * 1024))

    class Child:
        def __init__(self, sock):
            sock.close()
            self.stdout = source.open("rb")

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
    slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    slow.settimeout(5)
    slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    healthy = StateClient(
        None, dashboard_id="healthy", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    healthy.start()
    try:
        # A completed handshake proves the service listens; the socket path alone does not.
        healthy.wait_first_snapshot(scaled(3))
        slow.connect(str(paths.socket_path()))
        slow.sendall(encode(Hello(PROTOCOL, "v1", None, "slow")))
        with slow.makefile("rb") as reader:
            assert reader.readline()
            slow.sendall(
                encode(
                    RunAction(
                        441,
                        ["ls"],
                        str(tmp_path),
                        "target",
                        "slow",
                        "none",
                        str(tmp_path),
                        "repo",
                    )
                )
            )
            # Wait until output has saturated the receiver without consuming it.
            _until(lambda: server._actions.get(441) is not None and server._actions[441].finished)
            healthy.refresh()
            assert healthy.latest() is not None
            total = 0
            while chunk := reader.read(65536):
                total += len(chunk)
                assert total < 2 * 1024 * 1024
    finally:
        healthy.close()
        slow.close()


def test_finished_history_is_bounded_and_evictions_reach_connected_clients(runtime_dir, tmp_path):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.state_service import paths

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        for entry_id in range(1, 103):
            client.run_action(
                RunAction(
                    entry_id,
                    ["true"],
                    str(tmp_path),
                    "target",
                    "dashboard",
                    "none",
                    str(tmp_path),
                    "repo",
                )
            )
            _until(
                lambda entry_id=entry_id: (
                    client.action_entries().get(entry_id, None) is not None
                    and client.action_entries()[entry_id].finished
                )
            )
        _until(lambda: len(client.action_entries()) == 100)
        assert 1 not in client.action_entries()
        assert 101 in client.action_entries()
    finally:
        client.close()
        server._stopping = True
        thread.join(timeout=30)
        assert not thread.is_alive(), "the old server must finish draining persistence"

    paths.socket_path().unlink(missing_ok=True)
    restarted = StateServer(FakeGatherer(), version="v1", engine=engine)
    thread = threading.Thread(
        target=lambda: asyncio.run(restarted.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(restarted, thread)
    _until(paths.socket_path().exists)
    recovered = StateClient(
        None, dashboard_id="recovered", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    recovered.start()
    try:
        recovered.wait_first_snapshot(scaled(3))
        _until(lambda: recovered.action_connection() is not None)
        assert len(recovered.action_entries()) == 100
        assert 1 not in recovered.action_entries()
        assert 102 in recovered.action_entries()
    finally:
        recovered.close()
        restarted._stopping = True
        thread.join(timeout=5)


def test_failed_actions_survive_history_limits_and_restart(runtime_dir, tmp_path):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import ActionEntry
    from tests.test_state_server import Running, wait_until

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    now = datetime.now(UTC)
    for entry_id in range(100):
        timestamp = now - timedelta(days=8) if entry_id == 0 else now
        save(
            engine,
            ActionEntry(
                entry_id,
                ["false"],
                str(tmp_path),
                "target",
                "web",
                "none",
                str(tmp_path),
                "repo",
                finished=True,
                state="failed",
                status=1,
                started_at=timestamp,
                finished_at=timestamp,
            ),
        )

    class CurrentGatherer(FakeGatherer):
        def tick(self, **kwargs):
            snapshot = super().tick(**kwargs)
            return replace(snapshot, gathered_at=now) if snapshot is not None else None

    paths.ensure_runtime_dir()
    running = Running(CurrentGatherer(), paths.socket_path(), engine=engine)
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.05,))
    client.start()
    try:
        assert client.wait_first_snapshot(scaled(3))
        wait_until(lambda: client.action_connection() is not None, "failure replay")
        assert set(client.action_entries()) == set(range(100))
        client.dismiss_action(0)
        wait_until(lambda: 0 not in client.action_entries(), "dismissed failure")
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    paths.socket_path().unlink(missing_ok=True)
    Running(CurrentGatherer(), paths.socket_path(), engine=engine)
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.05,))
    client.start()
    try:
        assert client.wait_first_snapshot(scaled(3))
        wait_until(lambda: client.action_connection() is not None, "failure replay after restart")
        assert set(client.action_entries()) == set(range(1, 100))
    finally:
        client.close()


def test_finished_action_survives_server_restart(runtime_dir, tmp_path):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.state_service import paths

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 7

        def kill(self):
            pass

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()

    def start_server():
        server = StateServer(
            FakeGatherer(),
            version="v1",
            engine=engine,
            action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
        )
        thread = threading.Thread(
            target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
        )
        thread.start()
        track_server(server, thread)
        _until(paths.socket_path().exists)
        return server, thread

    def start_client():
        client = StateClient(
            None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    server, thread = start_server()
    client = start_client()
    client.run_action(
        RunAction(123, ["ls"], str(tmp_path), "target", "dashboard", "none", str(tmp_path), "repo")
    )
    _until(lambda: 123 in client.action_entries() and client.action_entries()[123].finished)
    original = client.action_entries()[123]
    assert original.started_at is not None
    assert original.finished_at is not None
    client.close()
    server._stopping = True
    thread.join(timeout=5)
    assert not thread.is_alive()
    paths.socket_path().unlink(missing_ok=True)
    server, thread = start_server()
    client = start_client()
    try:
        _until(lambda: 123 in client.action_entries())
        assert client.action_entries()[123].status == 7
        assert client.action_entries()[123].started_at == original.started_at
        assert client.action_entries()[123].finished_at == original.finished_at
        client.dismiss_action(123)
        _until(lambda: 123 not in client.action_entries())
    finally:
        client.close()
    server._stopping = True
    thread.join(timeout=5)
    assert not thread.is_alive()
    paths.socket_path().unlink(missing_ok=True)
    start_server()
    client = start_client()
    try:
        assert 123 not in client.action_entries()
    finally:
        client.close()


def test_action_does_not_starve_gatherer(runtime_dir, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from jailbee.state_service import paths

    started = threading.Event()
    release = threading.Event()
    gathered_after_start = threading.Event()

    class Gatherer(FakeGatherer):
        def take_notifications(self):  # no notification spool
            return []

        def tick(self, **kwargs):
            if started.is_set():
                gathered_after_start.set()
            return super().tick(**kwargs)

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            started.set()
            release.wait(5)
            return 0

        def kill(self):
            release.set()

    paths.ensure_runtime_dir()
    server = StateServer(
        Gatherer(), version="v1", action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
    )

    def serve():
        async def run():
            asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
            await server.serve(paths.socket_path())

        asyncio.run(run())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                123,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        assert started.wait(scaled(3))
        client.refresh()
        assert gathered_after_start.wait(scaled(2))
    finally:
        release.set()
        client.close()


def test_slow_persistence_does_not_block_action_finish(runtime_dir, tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema, actions
    from jailbee.state_service import paths

    saving = threading.Event()
    release = threading.Event()
    finish_child = threading.Event()
    original_save = actions.save

    def slow_save(engine, entry):
        saving.set()
        release.wait(5)
        original_save(engine, entry)

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            finish_child.wait(5)
            return 0

        def kill(self):
            finish_child.set()

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    monkeypatch.setattr(actions, "save", slow_save)
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                123,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        assert saving.wait(scaled(3))
        finish_child.set()
        _until(lambda: 123 in client.action_entries() and client.action_entries()[123].finished)
    finally:
        release.set()
        finish_child.set()
        client.close()


def test_save_failure_does_not_prevent_action_completion(runtime_dir, tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema, actions
    from jailbee.state_service import paths

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)

    def fail_save(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(actions, "save", fail_save)
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                123,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 123 in client.action_entries() and client.action_entries()[123].finished)
        assert client.action_entries()[123].status == 0
    finally:
        client.close()


def test_corrupt_persisted_action_does_not_prevent_service_start(tmp_path, caplog):
    from sqlalchemy import create_engine
    from sqlmodel import Session

    from jailbee.db import _ensure_schema
    from jailbee.db.models import ActionEntryRow

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    with Session(engine) as session:
        session.add(ActionEntryRow(entry_id=123, state="done", payload="not json"))
        session.commit()

    StateServer(FakeGatherer(), version="v1", engine=engine)
    assert "123" in caplog.text


def test_running_action_is_interrupted_after_restart(runtime_dir, tmp_path):
    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.state_service import paths

    release = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            release.wait(5)
            return 0

        def kill(self):
            release.set()

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    stopped = threading.Event()
    leaked_tasks = []

    def run_server():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(server.serve(paths.socket_path()))
            stopped.set()
            release.wait(5)
            loop.run_until_complete(asyncio.gather(*server._action_tasks))
            leaked_tasks.extend(task for task in asyncio.all_tasks(loop) if not task.done())
        finally:
            loop.close()

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                345,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 345 in client.action_entries())
        client.close()
        server._stopping = True
        assert stopped.wait(5), "original server did not stop"
        paths.socket_path().unlink(missing_ok=True)
        replacement = StateServer(FakeGatherer(), version="v1", engine=engine)
        replacement_thread = threading.Thread(
            target=lambda: asyncio.run(replacement.serve(paths.socket_path())), daemon=True
        )
        replacement_thread.start()
        track_server(replacement, replacement_thread)
        _until(paths.socket_path().exists)
        client = StateClient(
            None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        _until(lambda: 345 in client.action_entries())
        entry = client.action_entries()[345]
        assert entry.state == "interrupted"
        assert entry.finished
    finally:
        release.set()
        client.close()
        thread.join(5)
        assert not thread.is_alive()
        assert not leaked_tasks


def test_connected_client_sees_finished_action_expire_without_new_commands(runtime_dir, tmp_path):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import ActionEntry

    now = datetime.now(UTC)
    current = [now]

    class TimedGatherer(FakeGatherer):
        def tick(self, **kwargs):
            snapshot = super().tick(**kwargs)
            return replace(snapshot, gathered_at=current[0]) if snapshot is not None else None

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    save(
        engine,
        ActionEntry(
            123,
            ["ls"],
            str(tmp_path),
            "target",
            "dashboard",
            "none",
            str(tmp_path),
            "repo",
            finished=True,
            state="done",
            finished_at=now,
        ),
    )
    paths.ensure_runtime_dir()
    server = StateServer(
        TimedGatherer(), version="v1", engine=engine, archive_expiry=timedelta(hours=1)
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        _until(lambda: 123 in client.action_entries())
        current[0] = now + timedelta(hours=1, seconds=1)
        _until(lambda: 123 not in client.action_entries())
    finally:
        client.close()


def test_naive_persisted_timestamp_does_not_prevent_service_start(runtime_dir, tmp_path):
    from datetime import UTC, datetime

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import ActionEntry

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    for entry_id, timestamp in [(123, datetime(2026, 1, 1)), (124, datetime.now(UTC))]:
        save(
            engine,
            ActionEntry(
                entry_id,
                ["ls"],
                str(tmp_path),
                "target",
                "dashboard",
                "none",
                str(tmp_path),
                "repo",
                finished=True,
                state="done",
                finished_at=timestamp,
            ),
        )
    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", engine=engine)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        _until(lambda: 124 in client.action_entries())
        assert 123 not in client.action_entries()
    finally:
        client.close()


@pytest.mark.parametrize("stored", [[], ["private"], ["private", "extra"]])
@pytest.mark.parametrize("live", [False, True])
def test_global_action_replay_and_answers_require_receivers_full_scope(
    runtime_dir, monkeypatch, stored, live
):
    from pathlib import Path

    from jailbee.global_config import GlobalConfig
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths
    from tests.test_state_server import Running

    config = GlobalConfig(remote={"web": {"commands": {"mode": "full"}}})
    monkeypatch.setattr("jailbee.global_config.load_global_config", lambda *a: (config, []))
    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                channel = CommandEnd(sock)
                answers.append(channel.ask(lambda n: Prompt(n, "confirm", "Stop private-one?")))
                channel.close()

            self.thread = threading.Thread(target=ask, daemon=True)
            self.thread.start()

        def wait(self):
            self.thread.join(10)
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    Running(
        FakeGatherer(),
        paths.socket_path(),
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    local = StateClient(None, dashboard_id="local", version="v1", spawn=lambda: None)
    remote = StateClient(
        None,
        dashboard_id="web",
        transport="web",
        excluded_prefixes=("private",),
        version="v1",
        spawn=lambda: None,
    )
    local.start()
    try:
        local.wait_first_snapshot(scaled(3))
        if live:
            remote.start()
            remote.wait_first_snapshot(scaled(3))
            _until(lambda: remote.action_connection() is not None)
        home = str(Path.home().resolve())
        local.run_action(
            RunAction(
                191,
                ["stop", "--all"],
                home,
                "Host",
                "local",
                "none",
                home,
                "",
                excluded_prefixes=stored,
            )
        )
        _until(lambda: 191 in local.action_questions())
        if not live:
            remote.start()
            remote.wait_first_snapshot(scaled(3))
            _until(lambda: remote.action_connection() is not None)
        remote.action_view("accounts")  # Drain live broadcasts before checking visibility.
        question = local.action_questions()[191]
        if "private" in stored:
            assert 191 in remote.action_entries()
            assert remote.action_questions()[191].can_answer
            # Writes must revalidate a policy narrowed after a permitted replay.
            config.remote.web.excluded_repos = ["newly-private"]
        else:
            assert 191 not in remote.action_entries()
            assert not remote.action_questions()
        remote.answer_action_question(191, question.question_id, True)
        remote.action_view("accounts")  # Ordered socket boundary after the answer attempt.
        assert not answers
        assert 191 in local.action_questions()
        local.answer_action_question(191, question.question_id, True)
        _until(lambda: bool(answers))
        _until(lambda: local.action_entries()[191].finished)
        remote.dismiss_action(191)
        remote.action_view("accounts")
        assert 191 in local.action_entries()
    finally:
        pending = local.action_questions().get(191)
        if pending:
            local.answer_action_question(191, pending.question_id, True)
        local.close()
        remote.close()


@pytest.mark.parametrize("argv", [["stop", "--all"], ["resume"]])
def test_web_global_action_is_repo_free_and_retains_excluded_scope(
    runtime_dir, tmp_path, monkeypatch, argv
):
    from pathlib import Path

    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.web.commands = RemoteCommandPolicy(mode="full")
    config.remote.web.excluded_repos = ["private"]
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    spawned = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(*args, **kwargs):
        spawned.append(kwargs)
        return Child(kwargs["prompt_sock"])

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                116,
                argv,
                "/untrusted/cwd",
                "Host",
                "Phone",
                "web",
                "/not-a-repo",
                "private",
                owner_id="web",
                excluded_prefixes=["hidden"],
            )
        )
        _until(
            lambda: (
                client.action_rejection(116) is not None
                or (116 in client.action_entries() and client.action_entries()[116].finished)
            )
        )
        assert client.action_rejection(116) is None
        entry = client.action_entries()[116]
        assert entry.prefix == ""
        assert entry.cwd == str(Path.home().resolve())
        import json

        assert set(json.loads(spawned[0]["env"]["JAILBEE_REMOTE_EXCLUDED_REPOS"])) == {
            "private",
            "hidden",
        }
    finally:
        client.close()


def test_web_origin_names_device_but_owner_must_match_connection(
    runtime_dir, tmp_path, monkeypatch
):
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.state_service import paths

    config = global_config.GlobalConfig()
    config.remote.web.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    from jailbee.remote_ssh import repo_scope

    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kwargs: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    monkeypatch.setenv("JAILBEE_REMOTE_SESSION", "1")
    monkeypatch.setenv("JAILBEE_REMOTE_TRANSPORT", "ssh")
    monkeypatch.delenv("JAILBEE_REMOTE_EXCLUDED_REPOS", raising=False)
    spawned = []

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    def spawn(*args, **kwargs):
        spawned.append(kwargs["env"])
        return Child(kwargs["prompt_sock"])

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="remote", transport="web", version="v1", spawn=lambda: None
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                114,
                ["ls"],
                str(tmp_path),
                "x",
                "Phone",
                "web",
                str(tmp_path),
                "repo",
                environment={"PATH": "/bin"},
                owner_id="remote",
                excluded_prefixes=["hidden"],
            )
        )
        _until(lambda: 114 in client.action_entries() and client.action_entries()[114].finished)
        assert client.action_entries()[114].status == 0
        assert client.action_entries()[114].origin == "Phone"
        assert client.action_entries()[114].transport == "web"
        import json

        assert json.loads(spawned[0]["JAILBEE_REMOTE_EXCLUDED_REPOS"]) == ["hidden"]
        client.run_action(
            RunAction(
                115,
                ["ls"],
                str(tmp_path),
                "x",
                "Phone",
                "web",
                str(tmp_path),
                "repo",
                owner_id="other-tab",
            )
        )
        _until(lambda: client.action_rejection(115) is not None)
        assert "identity mismatch" in client.action_rejection(115)
        assert len(spawned) == 1
    finally:
        client.close()


def test_notification_and_action_writes_never_overlap_and_both_survive_restart(
    runtime_dir, tmp_path, monkeypatch
):
    """SQLite takes one writer: a slow notification save must not race an action save."""
    import time

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db import actions as action_db
    from jailbee.db import notifications as notification_db
    from jailbee.state_service import paths

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    writing = threading.Lock()
    overlaps: list[str] = []

    def exclusive(name, write, pause):
        def wrapped(*args, **kwargs):
            if not writing.acquire(blocking=False):
                overlaps.append(name)
                with writing:
                    return write(*args, **kwargs)
            try:
                time.sleep(pause)
                return write(*args, **kwargs)
            finally:
                writing.release()

        return wrapped

    monkeypatch.setattr(
        notification_db, "save", exclusive("notifications", notification_db.save, 0.3)
    )
    monkeypatch.setattr(action_db, "save", exclusive("action", action_db.save, 0.05))
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        for entry_id in (1, 2, 3):
            client.run_action(
                RunAction(
                    entry_id, ["true"], str(tmp_path), "t", "dashboard", "none", str(tmp_path), "r"
                )
            )
            _until(
                lambda entry_id=entry_id: (
                    entry_id in client.action_entries()
                    and client.action_entries()[entry_id].finished
                )
            )
    finally:
        client.close()
        server._stopping = True
        thread.join(timeout=5)
    assert not thread.is_alive()

    assert overlaps == []
    # Shutdown drained both queues: every action and its notice reached the database.
    assert {entry.entry_id for entry in action_db.load(engine)} == {1, 2, 3}
    assert len(notification_db.load(engine)) == 3


def _finished_action_notice_server(tmp_path):
    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    from jailbee.state_service import paths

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
        tmp_path, dashboard_id="one", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    client.wait_first_snapshot(scaled(3))
    for entry_id in (401, 402, 403):
        client.run_action(
            RunAction(
                entry_id, ["ls"], str(tmp_path), "target", "one", "none", str(tmp_path), "repo"
            )
        )
    _until(
        lambda: all(
            e is not None and e.finished
            for e in (client.action_entries().get(i) for i in (401, 402, 403))
        )
    )
    _until(lambda: sum(not n.resolved for n in client.notifications().values()) == 3)
    return client


def _unresolved(client):
    return {n.key for n in client.notifications().values() if not n.resolved}


def test_dismissing_one_action_resolves_only_its_notification(runtime_dir, tmp_path):
    from jailbee.state_service.action_notifications import action_key

    client = _finished_action_notice_server(tmp_path)
    try:
        client.dismiss_action(401)
        _until(lambda: action_key(401) not in _unresolved(client))
        assert _unresolved(client) == {action_key(402), action_key(403)}
    finally:
        client.close()


def test_dismissing_every_finished_action_resolves_all_their_notifications(runtime_dir, tmp_path):
    client = _finished_action_notice_server(tmp_path)
    try:
        for entry_id in list(client.action_entries()):
            client.dismiss_action(entry_id)
        _until(lambda: not _unresolved(client))
    finally:
        client.close()


class _StuckChild:
    """A run that never ends on its own: it keeps the channel open and only a
    kill releases ``wait`` — what a command whose descendant holds the
    prompt channel looks like from the service (#210)."""

    stdout = None

    def __init__(self, sock):
        self.sock = sock
        self.killed = threading.Event()

    def wait(self):
        self.killed.wait(10)
        return -2 if self.killed.is_set() else 0

    def kill(self):
        self.killed.set()
        self.sock.close()


def _stuck_server(tmp_path):
    from jailbee.state_service import paths

    children: list[_StuckChild] = []

    def spawn(*_a, **kw):
        children.append(_StuckChild(kw["prompt_sock"]))
        return children[-1]

    paths.ensure_runtime_dir()
    server = StateServer(FakeGatherer(), version="v1", action_spawn=spawn)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)

    def connect(identity):
        client = StateClient(
            tmp_path, dashboard_id=identity, version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        client.start()
        client.wait_first_snapshot(scaled(3))
        return client

    return connect, children


def test_a_running_action_can_be_stopped_from_any_dashboard(runtime_dir, tmp_path):
    connect, children = _stuck_server(tmp_path)
    first, second = connect("one"), connect("two")
    try:
        first.run_action(
            RunAction(77, ["ls"], str(tmp_path), "target", "one", "none", str(tmp_path), "repo")
        )
        _until(lambda: 77 in second.action_entries() and len(children) == 1)
        assert not second.action_entries()[77].finished

        second.cancel_action(77)

        _until(lambda: first.action_entries()[77].finished)
        assert children[0].killed.is_set()
        assert first.action_entries()[77].state == "interrupted"
        # Finished now, so the ordinary dismissal clears it everywhere.
        second.dismiss_action(77)
        _until(lambda: 77 not in first.action_entries() and 77 not in second.action_entries())
    finally:
        first.close()
        second.close()


def test_preparing_cancel_records_cancelled(runtime_dir, tmp_path):
    connect, children = _stuck_server(tmp_path)
    client = connect("one")
    try:
        client.run_action(
            RunAction(80, ["ls"], str(tmp_path), "target", "one", "none", str(tmp_path), "repo")
        )
        _until(lambda: len(children) == 1)
        client.cancel_action(80, cancelled=True)
        _until(lambda: client.action_entries()[80].finished)
        assert client.action_entries()[80].state == "cancelled"
    finally:
        client.close()


@pytest.mark.parametrize("approved", [False, True])
def test_web_cancellation_rechecks_only_the_recorded_outbox_approval(
    runtime_dir, tmp_path, monkeypatch, mocker, approved
):
    from jailbee import global_config
    from jailbee.remote_ssh import repo_scope

    config = global_config.GlobalConfig(remote={"web": {"commands": {"mode": "full"}}})
    monkeypatch.setattr(global_config, "load_global_config", lambda path: (config, []))
    monkeypatch.setattr(
        repo_scope, "registered_repos", lambda **kw: [repo_scope.RepoChoice("repo", tmp_path)]
    )
    checks = mocker.spy(StateServer, "_check_policy")
    _, children = _stuck_server(tmp_path)
    client = StateClient(
        None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None
    )
    client.start()
    root = str(tmp_path)
    argv = (
        ["outbox", "apply", "repo-x", "issue/a.json", "--revision", "r1", "-y"]
        if approved
        else ["ls"]
    )
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                81,
                argv,
                root,
                "repo-x",
                "Phone",
                "web",
                root,
                "repo",
                owner_id="web",
                approved_outbox=approved,
            )
        )
        _until(lambda: len(children) == 1 and 81 in client.action_entries())
        client.cancel_action(81)
        _until(lambda: client.action_entries()[81].finished)
        assert client.action_entries()[81].state == "interrupted"
        assert checks.call_args.kwargs["approved_outbox"] is approved
        assert client.action_entries()[81].approved_outbox is approved
    finally:
        for child in children:
            child.kill()
        client.close()


def test_stopping_a_finished_action_changes_nothing(runtime_dir, tmp_path):
    connect, children = _stuck_server(tmp_path)
    client = connect("one")
    try:
        client.run_action(
            RunAction(78, ["ls"], str(tmp_path), "target", "one", "none", str(tmp_path), "repo")
        )
        _until(lambda: len(children) == 1)
        children[0].kill()
        _until(lambda: 78 in client.action_entries() and client.action_entries()[78].finished)
        state = client.action_entries()[78].state

        client.cancel_action(78)
        client.cancel_action(999)  # unknown: ignored
        time.sleep(0.3)

        assert client.action_entries()[78].state == state
    finally:
        client.close()


@pytest.mark.parametrize(
    ("mode", "in_scope", "stopped"),
    [
        pytest.param("full", True, True, id="control-allowed"),
        pytest.param("full", False, False, id="refused-by-scope"),
        pytest.param("disabled", True, False, id="refused-by-policy"),
    ],
)
def test_a_remote_dashboard_stops_an_action_only_in_scope_and_under_policy(
    runtime_dir, tmp_path, monkeypatch, mode, in_scope, stopped
):
    """The checks a dismissal takes, each on its own: a web client may stop a
    run only when it may see it (a repo-free `account ls` started from home is
    in every scope; from a repo it is not) and its command policy allows it."""
    from jailbee import global_config

    monkeypatch.setattr(
        global_config,
        "load_global_config",
        lambda path: (
            global_config.GlobalConfig(remote={"web": {"commands": {"mode": mode}}}),
            [],
        ),
    )
    connect, children = _stuck_server(tmp_path)
    local = connect("one")
    web = StateClient(None, dashboard_id="web", transport="web", version="v1", spawn=lambda: None)
    web.start()
    cwd = str(Path.home()) if in_scope else str(tmp_path)
    try:
        web.wait_first_snapshot(scaled(3))
        local.run_action(RunAction(79, ["account", "ls"], cwd, "", "one", "none", cwd, ""))
        _until(lambda: len(children) == 1)

        web.cancel_action(79)
        if stopped:
            _until(lambda: children[0].killed.is_set())
            return
        if mode == "disabled":
            _until(lambda: web.action_rejection(79) is not None)
        else:
            time.sleep(0.5)  # an out-of-scope refusal is silence
        assert not children[0].killed.is_set()
    finally:
        children[0].kill()
        local.close()
        web.close()


def test_answer_policy_does_not_block_other_clients(runtime_dir, tmp_path, monkeypatch):
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    entered, release = threading.Event(), threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock):
            self.thread = threading.Thread(
                target=lambda: CommandEnd(sock).ask(lambda n: Prompt(n, "confirm", "Proceed?")),
                daemon=True,
            )
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=5)
            return 0

        def kill(self):
            pass

    paths.ensure_runtime_dir()
    server = StateServer(
        FakeGatherer(), version="v1", action_spawn=lambda *a, **kw: Child(kw["prompt_sock"])
    )
    loops = []

    async def serve():
        loops.append(asyncio.get_running_loop())
        await server.serve(paths.socket_path())

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(
        None, dashboard_id="origin", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(99, ["ls"], str(tmp_path), "target", "origin", "none", str(tmp_path), "repo")
        )
        _until(lambda: 99 in client.action_questions())
        original = server._check_policy

        def slow_policy(*args):
            entered.set()
            release.wait(5)
            return original(*args)

        monkeypatch.setattr(server, "_check_policy", slow_policy)
        client.answer_action_question(99, client.action_questions()[99].question_id, True)
        assert entered.wait(scaled(2))
        tick = threading.Event()
        loops[0].call_soon_threadsafe(tick.set)
        assert tick.wait(scaled(2)), "event loop blocked by answer policy"
    finally:
        release.set()
        client.close()


def test_batch_dismiss_persists_and_broadcasts_notifications_once(
    runtime_dir, tmp_path, monkeypatch
):
    from datetime import UTC, datetime

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema
    from jailbee.db import actions as action_db
    from jailbee.db import notifications as notification_db
    from jailbee.state_service import paths
    from jailbee.state_service.action_notifications import action_key

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    paths.ensure_runtime_dir()
    from tests.web_fakes import snapshot

    initial = snapshot("alpha-one")
    initial.groups[0].repo_root = str(tmp_path)
    job = initial.groups[0].containers[0]
    job.uuid = "job-1"
    job.job_kind = "create"
    job.job_phase = "failed"
    job.job_started_at = datetime.now(UTC)
    job.job_pid = 25

    class Gatherer(FakeGatherer):
        def tick(self, **kw):
            return initial

    server = StateServer(
        Gatherer(),
        version="v1",
        engine=engine,
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    track_server(server, thread)
    _until(paths.socket_path().exists)
    client = StateClient(None, dashboard_id="one", version="v1", spawn=lambda: None)
    client.start()
    try:
        client.wait_first_snapshot(scaled(3))
        for entry_id in (501, 502):
            client.run_action(
                RunAction(
                    entry_id, ["ls"], str(tmp_path), "t", "one", "none", str(tmp_path), "repo"
                )
            )
        _until(
            lambda: all(
                client.action_entries().get(i) and client.action_entries()[i].finished
                for i in (501, 502)
            )
        )
        _until(lambda: all(action_key(i) in _unresolved(client) for i in (501, 502)))
        _until(lambda: len(action_db.load(engine)) == 2)
        from jailbee.state_service import dismissed_jobs

        writes = []
        original = dismissed_jobs.save_batch

        def save(*args, **kwargs):
            writes.append(1)
            return original(*args, **kwargs)

        monkeypatch.setattr(dismissed_jobs, "save_batch", save)
        _until(lambda: server._persist_task is None or server._persist_task.done())

        def fail(*args, **kwargs):
            raise OSError("disk failed")

        monkeypatch.setattr(dismissed_jobs, "save_batch", fail)
        failed = client.dismiss_batch([501, 502], [action_key(501), action_key(502)], ["alpha-one"])
        assert failed.job_rejections == {"alpha-one": "Could not save job dismissal"}
        assert not dismissed_jobs.load(engine)
        assert set(failed.entry_rejections) == {501, 502}
        assert set(failed.notice_rejections) == {action_key(501), action_key(502)}
        assert len(action_db.load(engine)) == 2
        assert all(
            not n.resolved
            for n in notification_db.load(engine)
            if n.key in {action_key(501), action_key(502)}
        )
        from jailbee.state_service.protocol import ActionDismissed, Notifications, Snapshot

        publications = []
        send = server._send_action

        def observe(recipient, message):
            if isinstance(message, (Notifications, ActionDismissed, Snapshot)):
                publications.append(message)
            return send(recipient, message)

        monkeypatch.setattr(server, "_send_action", observe)
        monkeypatch.setattr(dismissed_jobs, "save_batch", save)
        reply = client.dismiss_batch([501, 502], [action_key(501), action_key(502)], ["alpha-one"])
        assert (
            not reply.entry_rejections and not reply.notice_rejections and not reply.job_rejections
        )
        assert writes == [1]
        assert len(publications) == 1
        assert isinstance(publications[0], Notifications)
        assert set(publications[0].dismissed_actions) == {501, 502}
        assert dismissed_jobs.fingerprint(job) in publications[0].dismissed_jobs
        assert dismissed_jobs.fingerprint(job) in dismissed_jobs.load(engine)
        assert not action_db.load(engine)
        _until(lambda: not _unresolved(client))
    finally:
        client.close()


def test_clear_finished_stays_dismissed_after_concurrent_notice_publish_and_restart(
    runtime_dir, tmp_path, monkeypatch
):
    from datetime import UTC, datetime

    from sqlalchemy import create_engine

    from jailbee.db import _ensure_schema, actions, notifications
    from jailbee.state_service import dismissed_jobs, paths
    from jailbee.state_service.action_notifications import action_notification
    from jailbee.state_service.protocol import ActionEntry, UserNotification
    from tests.test_state_server import Running, wait_until

    now = datetime.now(UTC)
    root = str(tmp_path)
    action = ActionEntry(
        503,
        ["agent", "restart", "alpha-one"],
        root,
        "alpha-one",
        "web",
        "web",
        root,
        "alpha",
        error="Cannot safely recover this session's runner profile",
        status=1,
        finished=True,
        state="failed",
        started_at=now,
        finished_at=now,
    )
    failure = action_notification(action)
    unrelated = UserNotification(
        "agent-message", "agent", "alpha-one", None, "Agent message", None, now
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    actions.save(engine, action)
    notifications.save(engine, [failure])

    batch_saving = threading.Event()
    publish_queued = threading.Event()
    save_batch = dismissed_jobs.save_batch

    def blocked_save_batch(*args, **kwargs):
        batch_saving.set()
        assert publish_queued.wait(scaled(5)), "gather did not queue its notification write"
        save_batch(*args, **kwargs)

    class Gatherer(FakeGatherer):
        emitted = False

        def take_notifications(self):
            if not batch_saving.is_set() or self.emitted:
                return []
            self.emitted = True
            # The scheduler ingests and starts publishing before yielding to this
            # callback. The batch still holds the DB lock when publish reaches it.
            asyncio.get_running_loop().call_soon(publish_queued.set)
            return [unrelated]

    monkeypatch.setattr(dismissed_jobs, "save_batch", blocked_save_batch)
    paths.ensure_runtime_dir()
    socket_path = paths.socket_path()

    def connect():
        client = StateClient(None, dashboard_id="one", version="v1", spawn=lambda: None)
        client.start()
        return client

    running = Running(Gatherer(), socket_path, engine=engine)
    client = connect()
    try:
        assert client.wait_first_snapshot(scaled(5))
        wait_until(lambda: client.notification_connection() is not None, "notice replay")
        assert client.action_entries()[action.entry_id].state == "failed"
        assert _unresolved(client) == {failure.key}

        reply = client.dismiss_batch([action.entry_id], [], timeout=scaled(10))
        assert not reply.entry_rejections and not reply.notice_rejections
        assert action.entry_id not in client.action_entries()
        assert _unresolved(client) == {unrelated.key}
    finally:
        client.close()
        running.server._stopping = True
        running.thread.join(scaled(5))
        assert not running.thread.is_alive()

    socket_path.unlink(missing_ok=True)
    Running(FakeGatherer(), socket_path, engine=engine)
    restarted = connect()
    try:
        assert restarted.wait_first_snapshot(scaled(5))
        wait_until(lambda: restarted.notification_connection() is not None, "notice replay")
        assert action.entry_id not in restarted.action_entries()
        assert _unresolved(restarted) == {unrelated.key}
    finally:
        restarted.close()


def test_merge_target_choice_is_shared_and_replayed(runtime_dir, tmp_path):
    from jailbee.prompt_channel import CommandEnd, Prompt, WireContext, WireOption
    from jailbee.state_service import paths

    release = threading.Event()

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                command.ask(
                    lambda n: Prompt(
                        n,
                        "choose_many",
                        "Choose",
                        options=(WireOption("0", "row", "dest"),),
                        context=WireContext(purpose="merge_targets"),
                    )
                )
                release.wait(5)
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(6)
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
    clients = [
        StateClient(None, dashboard_id=name, version="v1", spawn=lambda: None, backoff=(0.05,))
        for name in ("one", "two")
    ]
    for client in clients:
        client.start()
        client.wait_first_snapshot(scaled(3))
    try:
        clients[0].run_action(
            RunAction(
                991,
                ["merge", "source"],
                str(tmp_path),
                "source",
                "one",
                "none",
                str(tmp_path),
                "repo",
            )
        )
        _until(lambda: 991 in clients[0].action_questions())
        question = clients[0].action_questions()[991]
        clients[0].answer_action_question(991, question.question_id, ["0"])
        _until(
            lambda: (
                clients[1].action_entries().get(991) is not None
                and clients[1].action_entries()[991].state == "running"
            )
        )
        assert clients[1].action_entries()[991].merge_targets == ["dest"]
        late = StateClient(
            None, dashboard_id="late", version="v1", spawn=lambda: None, backoff=(0.05,)
        )
        late.start()
        try:
            late.wait_first_snapshot(scaled(3))
            _until(lambda: 991 in late.action_entries())
            assert late.action_entries()[991].merge_targets == ["dest"]
        finally:
            late.close()
    finally:
        release.set()
        for client in clients:
            client.close()


def test_local_dashboard_owns_the_question_of_the_action_it_started(runtime_dir, tmp_path):
    """The TUI opens a shared question when ``(owner_id or origin) == dashboard_id``.

    A terminal dashboard's action built by ``service_actions.run_actions`` and
    hosted by the real state service must carry that dashboard's identity, or
    every question it asks would be queued instead of opened.
    """
    from jailbee.dashboard.runner import ActionRun
    from jailbee.dashboard.service_actions import run_actions
    from jailbee.prompt_channel import CommandEnd, Prompt
    from jailbee.state_service import paths

    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Create the PR?")))
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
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
    client = StateClient(
        None, dashboard_id="tui-dashboard", version="v1", spawn=lambda: None, backoff=(0.05,)
    )
    client.start()
    outcome = []
    try:
        client.wait_first_snapshot(scaled(3))
        runner = threading.Thread(
            target=lambda: outcome.append(
                run_actions(
                    client,
                    [ActionRun(["pr", "push", "alpha-a"], tmp_path)],
                    groups=[],
                    transport="none",
                )
            ),
            daemon=True,
        )
        runner.start()
        _until(lambda: bool(client.action_questions()))
        ((entry_id, question),) = client.action_questions().items()
        item = client.action_entries()[entry_id]
        assert item.owner_id == client.dashboard_id
        assert item.origin == client.dashboard_id
        client.answer_action_question(entry_id, question.question_id, True)
        runner.join(scaled(5))
        assert answers and answers[0].value is True
    finally:
        client.close()
