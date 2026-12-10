"""A terminal dashboard's action reaches a browser through the shared state service."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.load_env import scaled
from tests.test_state_server import FakeGatherer, Running, reap_servers  # noqa: F401


@pytest.mark.parametrize("ids", ["queue", "direct"])
def test_terminal_pr_push_reaches_the_browser_queue_paired_with_its_notice(
    runtime_dir, tmp_path, monkeypatch, ids
):
    """The browser pairs an entry with its notice by `["action", "<entry_id>"]`
    (`actionNoticeKey`): the id it is sent must be the one the service keys the
    notice by, or a finished terminal action is listed twice and dismissing it
    hides the wrong row."""
    from jailbee import global_config
    from jailbee.config.models_remote import RemoteCommandPolicy
    from jailbee.dashboard import service_actions
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.notifications import NotificationQueue
    from jailbee.dashboard.outbox_publish import _Progress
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
    Running(
        FakeGatherer(),
        paths.socket_path(),
        action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]),
    )

    def factory(on_update):
        return StateClient(
            None,
            on_update=on_update,
            dashboard_id="web-x",
            transport="web",
            version="v1",
            spawn=lambda: None,
        )

    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    terminal = StateClient(repo, dashboard_id="terminal", version="v1", spawn=lambda: None)
    terminal.start()
    terminal.wait_first_snapshot(scaled(3))
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        for _ in range(10):
            if ws.receive_json()["type"] == "hello":
                break
        group = RepoGroup(
            "alpha", str(repo), repo / ".jailbee/config.yaml", [container("alpha-one")]
        )
        argv = ["pr", "push", "alpha-one", "--config", str(repo / ".jailbee/config.yaml")]
        progress = None
        if ids == "queue":  # the terminal dashboard's own queue ids (`DashboardSession`)
            queue = NotificationQueue()
            progress = _Progress(queue, queue.start("jailbee pr push", "alpha-one"), lambda: None)
        outcome = service_actions.run_actions(
            terminal,
            [ActionRun(argv, Path(repo))],
            progress,
            groups=[group],
            transport="none",
        )
        assert outcome.results[0].status == 0
        states, entry, notices = [], None, []
        for _ in range(60):
            m = ws.receive_json()
            states.append(m["type"])
            if m["type"] == "action_state" and m["entries"]:
                (entry,) = m["entries"]
            if m["type"] == "notifications":
                notices = [n["key"] for n in m["entries"] if n["type"] == "action_succeeded"]
            if entry is not None and entry["finished"] and notices:
                break
        else:
            raise AssertionError(states)
        assert entry["argv"] == argv
        assert entry["origin"] == "terminal" and entry["transport"] == "none"
        assert entry["entry_id"] <= 2**53 - 1  # exact in JavaScript
        paired = json.dumps(["action", str(entry["entry_id"])], separators=(",", ":"))
        assert notices == [paired]
    terminal.close()
