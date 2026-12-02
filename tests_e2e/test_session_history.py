"""The repository's Session history page reaches transcripts of sessions whose container is gone."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer

SESSION = "22222222-2222-4222-8222-222222222222"
TITLE = "Investigate the flaky deploy"


@pytest.mark.parametrize("width", [390, 1280])
def test_session_history_opens_a_transcript_of_a_destroyed_container(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path, width: int
) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-gone-container-repo"
    project.mkdir(parents=True)
    record = {"type": "user", "uuid": "prompt", "message": {"content": TITLE}}
    (project / f"{SESSION}.jsonl").write_text(json.dumps(record) + "\n")
    server = make_server(
        agent_homes=lambda prefix: [("claude", home)] if prefix == "work" else None
    )
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.set_viewport_size({"width": width, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)

    page.get_by_role("link", name="work", exact=True).click()
    page.get_by_role("button", name="Actions for repository work").click()
    page.get_by_role("menuitem", name="Session history").click()
    expect(page.get_by_role("heading", name="Session history", exact=True)).to_be_visible()
    # Live-only is the saved default; the session's container is gone, so it is not live.
    page.get_by_role("button", name="Show all sessions").click()
    expect(page.locator("li.session .container")).to_have_text("unattributed")
    # The rows are drawn; the list has no horizontal scroll, also on a phone.
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )

    page.get_by_role("link", name=TITLE).click()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
