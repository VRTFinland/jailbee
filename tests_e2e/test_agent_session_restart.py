"""Restart through both reader menus, the real socket and the action runner boundary."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID

NEW_SESSION = "22222222-2222-4222-8222-222222222222"


@pytest.mark.parametrize("surface", ["reader", "session", "container"])
def test_restart_replaces_the_session_and_reader_follows(
    make_server: Callable[..., E2EServer],
    page: Page,
    tmp_path: Path,
    surface: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.actions import BrowserActions

    original = BrowserActions.start_command

    def slow_start(self: BrowserActions, *args: Any, **kwargs: Any) -> Any:
        time.sleep(7)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(BrowserActions, "start_command", slow_start)
    home = tmp_path / "claude"
    project = home / "projects" / "-repo"
    project.mkdir(parents=True)
    (project / f"{SESSION_ID}.jsonl").write_text(
        json.dumps(
            {
                "uuid": "old-prompt",
                "sessionId": SESSION_ID,
                "type": "user",
                "cwd": "/repo",
                "timestamp": "2026-12-04T12:00:00Z",
                "message": {"role": "user", "content": "Original session"},
            }
        )
        + "\n"
    )
    server = make_server(
        agent_homes={"work": [("claude", home)]}.get,
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
    )

    def publish(session_id: str) -> None:
        live = AgentSummary(
            "claude",
            "idle",
            None,
            None,
            1,
            session_ids=(session_id,),
            sessions=(SessionMark("idle", session_id=session_id),),
        )
        server.push(
            snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
        )

    publish(SESSION_ID)
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    expect(page.get_by_role("heading", name="Original session", exact=True)).to_be_visible()
    if surface == "reader":
        page.get_by_role("banner").locator('button[aria-haspopup="dialog"]').filter(
            has=page.locator(".status-chip")
        ).click()
        panel = page.get_by_role("dialog", name="Quick settings", exact=True)
        panel.get_by_role("button", name="Restart session", exact=True).click()
    elif surface == "container":
        page.get_by_role("navigation", name="Breadcrumb").get_by_role(
            "button", name="main", exact=True
        ).click()
        # The popup has no action rows: the container card's menu holds them.
        card = page.get_by_role("dialog", name="main", exact=True).locator(
            '[data-container="work-main"]'
        )
        card.get_by_role("button", name="Actions for main", exact=True).click()
        page.get_by_role("menuitem", name="Agent", exact=True).click()
        page.get_by_role("menuitem", name="Restart session", exact=True).click()
    else:
        page.get_by_role("navigation", name="Breadcrumb").get_by_role(
            "button", name="Original session", exact=True
        ).click()
        page.get_by_role("dialog", name="Original session", exact=True).get_by_role(
            "button", name="Restart session", exact=True
        ).click()
    preparing = page.get_by_role("dialog", name="Command question", exact=True)
    expect(preparing).to_contain_text("Preparing")
    wait_until(lambda: bool(server.snapshots.only.runs), timeout=12)
    source = server.snapshots.only
    [run] = source.runs
    assert run.argv == [
        "agent",
        "restart",
        "work-main",
        SESSION_ID,
    ]
    entry = ActionEntry(
        run.entry_id,
        run.argv,
        run.cwd,
        run.target,
        run.origin,
        "web",
        run.repo_root,
        run.prefix,
        owner_id=source.dashboard_id,
        state="awaiting",
    )
    source.entries[run.entry_id] = entry
    source.questions[run.entry_id] = ActionQuestion(
        run.entry_id, 1, Prompt(1, "confirm", "Restart session?", default=False), True
    )
    publish(SESSION_ID)
    question = page.get_by_role("dialog", name="Command question", exact=True)
    expect(question).to_contain_text("Restart session?")
    question.get_by_role("button", name="Yes", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (run.entry_id, 1, True)
    # The runner reports the exact replacement identity. Another session or the
    # old transcript must not be mistaken for this fresh, empty session.
    (project / f"{NEW_SESSION}.jsonl").write_text(
        json.dumps(
            {
                "type": "system",
                "subtype": "init",
                "sessionId": NEW_SESSION,
                "cwd": "/repo",
                "timestamp": "2026-12-04T12:01:00Z",
            }
        )
        + "\n"
    )
    source.questions.clear()
    source.entries[run.entry_id] = replace(
        entry,
        finished=True,
        state="done",
        status=0,
        output=json.dumps(
            {"jailbee_agent_restart": {"container": "work-main", "session_id": NEW_SESSION}}
        ),
    )
    publish(NEW_SESSION)
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions/claude/{NEW_SESSION}")
    expect(page.locator(".transcript .entry.user")).to_have_count(0)
    expect(page.get_by_role("heading", name="Original session", exact=True)).to_have_count(0)
