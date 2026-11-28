"""A live tab reloads a new build without losing unsent work."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import Page, WebSocketRoute, expect

from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_status import AgentSummary
from jailbee.config import Config, resolve_agents_raw
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import SESSION, TITLE, record


def test_new_build_waits_for_composer_and_reloads_once(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    (project / f"{SESSION}.jsonl").write_text(record(0, "user", TITLE))
    live = tmp_path / "live" / "sessions"
    live.mkdir(parents=True)
    (live / "session.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SESSION})
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live.parent)
    cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
    monkeypatch.setattr("jailbee.web.chat.load_repo_config", lambda path: cfg)
    incus = Mock()
    incus.list_containers.return_value = [{"name": "work-1", "status": "Running"}]

    def execute(name: str, command: list[str]) -> str:
        cmd = " ".join(command)
        if "python3" in cmd:
            return "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n"
        if "list-panes" in cmd:
            return "%1 10\n"
        if "capture-pane" in cmd:
            return "--------\n> \n--------\n"
        return ""

    incus.exec.side_effect = execute
    server = make_server(
        agent_chat=True, incus_factory=lambda: incus, agent_homes={"work": [("claude", home)]}.get
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    links: list[tuple[WebSocketRoute, WebSocketRoute]] = []
    stale = False

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        links.append((route, upstream))

        def forward(message: str | bytes) -> None:
            payload = json.loads(message)
            if stale and payload["type"] == "hello":
                payload["build_id"] = "different-build"
            route.send(json.dumps(payload))

        route.on_message(upstream.send)
        upstream.on_message(forward)
        upstream.on_close(lambda code, reason: route.close(code=code, reason=reason))

    page.route_web_socket("**/api/ws", connect)
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    page.wait_for_function("() => document.querySelector('meta[name=jailbee-build]')")
    composer = page.get_by_role("textbox", name="Message agent")
    composer.fill("unsent text")
    page.evaluate("window.testPageIdentity = Math.random()")
    stale = True
    route, upstream = links[-1]
    upstream.close(code=1012, reason="restart")
    route.close(code=1012, reason="restart")
    expect(page.get_by_role("status").filter(has_text="A new version is ready")).to_be_visible()
    expect(composer).to_have_value("unsent text")
    assert page.evaluate("typeof window.testPageIdentity") == "number"
    composer.press("Enter")
    page.wait_for_function("() => typeof window.testPageIdentity === 'undefined'")
    expect(page.get_by_text("This page is out of date; reload.")).to_be_visible()


def test_new_build_waits_for_answer_draft(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    links: list[tuple[WebSocketRoute, WebSocketRoute]] = []
    stale = False

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        links.append((route, upstream))

        def forward(message: str | bytes) -> None:
            payload = json.loads(message)
            if stale and payload["type"] == "hello":
                payload["build_id"] = "different-build"
            route.send(json.dumps(payload))

        route.on_message(upstream.send)
        upstream.on_message(forward)
        upstream.on_close(lambda code, reason: route.close(code=code, reason=reason))

    page.route_web_socket("**/api/ws", connect)
    page.reload()
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer").fill("unsent answer")
    page.evaluate("window.testPageIdentity = 1")
    stale = True
    route, upstream = links[-1]
    upstream.close(code=1012, reason="restart")
    route.close(code=1012, reason="restart")
    expect(page.get_by_role("status").filter(has_text="A new version is ready")).to_be_visible()
    assert page.evaluate("window.testPageIdentity") == 1
    expect(panel.get_by_role("textbox", name="Answer")).to_have_value("unsent answer")
    panel.get_by_role("textbox", name="Answer").fill("")
    # Clearing the answer via the deliberate discard action ends the draft.
    panel.get_by_role("button", name="Discard answers").click()
    panel.get_by_role("button", name="Confirm discard answers", exact=True).click()
    page.wait_for_function("() => typeof window.testPageIdentity === 'undefined'")
