"""A folder link opens a listing and browser Back returns to its parent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from jailbee.agent_status import AgentSummary
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer


def test_folder_navigation_and_back(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from jailbee.web import files
    from tests.conftest import make_config

    monkeypatch.setattr(files, "load_repo_config", lambda path: make_config(tmp_path))
    sid = "33333333-3333-4333-8333-333333333333"
    home = tmp_path / "agent-home"
    project = home / "projects" / "-home-dev-repo"
    project.mkdir(parents=True)
    record = {
        "uuid": "a",
        "sessionId": sid,
        "cwd": "/home/dev/repo",
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "[Folder](docs/)"}]},
    }
    (project / f"{sid}.jsonl").write_text(json.dumps(record) + "\n")

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            assert kwargs["uid"] != 0
            path = cmd[4]
            if cmd[3].endswith("# metadata"):
                return b"ok\x00" + path.encode() + b"\x00directory\x000\x001\x00"
            if path.endswith("/docs"):
                return b"ok\x001\x00directory\x00child\x000\x001\x00\x001\x00"
            return b"ok\x000\x00"

    server = make_server(
        agent_homes=lambda prefix: [("claude", home)], incus_factory=FileIncus, agent_chat=False
    )
    server.push(
        snapshot_of(
            repo_group(
                "alpha",
                container(
                    "alpha-c",
                    agent_status=(
                        AgentSummary("claude", "busy", None, None, 1, session_ids=(sid,)),
                    ),
                ),
            )
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/alpha/sessions/claude/{sid}")
    page.get_by_role("link", name="Folder").click()
    page.get_by_role("button", name="Open child").click()
    expect(page.get_by_role("navigation", name="Folder path")).to_contain_text("child")
    page.go_back()
    expect(page.get_by_role("button", name="Open child")).to_be_visible()
