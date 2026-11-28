"""Tracer: a real transcript Markdown link opens a plain-text file drawer."""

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


def test_transcript_file_link_opens_without_leaving_reader(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    cfg = Config()
    monkeypatch.setattr(files, "load_repo_config", lambda path: cfg)
    sid = "33333333-3333-4333-8333-333333333333"
    home = tmp_path / "agent-home"
    project = home / "projects" / "-home-dev-repo"
    project.mkdir(parents=True)
    records = [
        {"uuid": "u", "type": "user", "message": {"role": "user", "content": "Read the spec"}},
        {
            "uuid": "a",
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "[Open spec](docs/spec.md)"}],
            },
        },
    ]
    (project / f"{sid}.jsonl").write_text(
        "".join(
            json.dumps({**r, "sessionId": sid, "cwd": "/home/dev/repo"}) + "\n" for r in records
        )
    )

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            assert kwargs["uid"] != 0
            if cmd[3].endswith("# metadata"):
                return b"ok\x00/home/dev/repo/docs/spec.md\x00file\x0014\x001700000000\x00"
            return b"The spec text."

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
    page.get_by_role("link", name="Open spec").click()
    drawer = page.get_by_role("dialog", name="/home/dev/repo/docs/spec.md")
    expect(drawer).to_be_visible()
    expect(drawer).to_contain_text("The spec text.")
    assert "file=" in page.url
    drawer.get_by_role("button", name="Close dialog").click()
    expect(page.get_by_role("link", name="Open spec")).to_be_visible()
