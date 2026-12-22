"""Session titles and agent markup through a real browser and fixture home."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import Page, Route, expect

from jailbee.accounts.models import AgentSession
from jailbee.agent_activity import ActivityReader
from jailbee.agent_status import AgentSummary, SessionMark, summarize
from jailbee.state_service.protocol import UserNotification
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, wait_for_browser_event
from tests_e2e.server import E2EServer

SESSION = "11111111-1111-4111-8111-111111111111"


def test_command_only_session_has_the_same_fallback_in_the_list_reader_and_breadcrumb(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    record = {
        "type": "user",
        "uuid": "clear",
        "message": {"content": "<command-name>/clear</command-name>"},
    }
    (project / f"{SESSION}.jsonl").write_text(json.dumps(record) + "\n")
    server = make_server(
        agent_homes=lambda prefix: [("claude", home)] if prefix == "work" else None
    )
    live = AgentSummary(
        "claude",
        "idle",
        START,
        None,
        1,
        session_ids=(SESSION,),
        sessions=(SessionMark("idle", START, SESSION, latest_task="Recent task, not the title"),),
    )
    server.push(snapshot_of(repo_group("work", container("work-main", agent_status=(live,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions")
    page.get_by_role("link", name="Claude session", exact=False).click()
    expect(page.get_by_role("heading", name="Claude session", exact=True)).to_be_visible()
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    breadcrumb.get_by_role("button", name="Claude session", exact=True).click()
    popup = page.get_by_role("dialog", name="Claude session", exact=True)
    expect(popup.get_by_role("link", name="Claude session")).to_be_visible()
    expect(popup.get_by_text("Recent task, not the title")).to_have_count(0)


def test_session_titles_by_the_typed_prompt_and_transcript_marks_clear_as_meta(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    wrapper = "<command-name>/clear</command-name><command-args></command-args>"
    prompt = "Fix the session titles"
    records = [
        {"type": "user", "uuid": "clear", "message": {"content": wrapper}},
        {"type": "user", "uuid": "prompt", "message": {"content": prompt}},
    ]
    (project / f"{SESSION}.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in records)
    )
    server = make_server(
        agent_homes=lambda prefix: [("claude", home)] if prefix == "work" else None
    )
    log_in_with_pin(page, server.url, server.pin.current)

    # The repository view lists no sessions; open the transcript by its URL.
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    expect(page.get_by_role("heading", name=prompt, exact=True)).to_be_visible()
    expect(page).to_have_title(f"{prompt} - work - JailBee")
    # A typed slash command is a label line in every Agent context mode.
    expect(page.locator(".entry.user.meta")).to_have_text("Command: /clear")
    expect(page.locator(".entry.user:not(.meta)")).to_have_text(prompt)


def test_open_session_tab_adopts_live_title_changes_without_losing_badge(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    transcript = project / f"{SESSION}.jsonl"
    transcript.write_text("")
    server = make_server(
        agent_homes=lambda prefix: [("claude", home)] if prefix == "work" else None
    )
    session = AgentSession("claude", 10, 500, "idle", None, START, None, SESSION)
    tick = 0
    lookup = ActivityReader(monotonic=lambda: tick).lookup_for(
        {("work-main", "claude"): home}, lambda _: {}
    )

    def push() -> None:
        nonlocal tick
        tick += 60  # Advance past the host's session title reread interval.
        activity = lookup("work-main", session, 10)
        summaries = summarize([session], session_activity={(10, 500): activity} if activity else {})
        server.push(snapshot_of(repo_group("work", container("work-main", agent_status=summaries))))

    def append(record: dict[str, object]) -> None:
        with transcript.open("a") as stream:
            stream.write(json.dumps({"sessionId": SESSION, "cwd": "/work/repo", **record}) + "\n")
        push()

    push()
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="work-main"]')).to_be_visible()
    source = server.snapshots.only
    notice = UserNotification(
        key="failed:another-task",
        type="action_failed",
        container="work-main",
        session=None,
        title="Another task failed",
        body=None,
        created_at=datetime.now(UTC),
        prefix="work",
    )
    source.user_notifications = {notice.key: notice}
    push()
    expect(page).to_have_title("(1) JailBee")
    page.evaluate("path => { location.hash = path }", f"/repos/work/sessions/claude/{SESSION}")
    expect(page).to_have_title("(1) Claude session - work-main - work - JailBee")

    append(
        {
            "type": "user",
            "uuid": "first",
            "message": {"role": "user", "content": "First typed title"},
        }
    )
    expect(page).to_have_title("(1) First typed title - work-main - work - JailBee")
    append({"type": "custom-title", "customTitle": "Renamed in tmux"})
    expect(page).to_have_title("(1) Renamed in tmux - work-main - work - JailBee")

    source.user_notifications = {}
    push()
    expect(page).to_have_title("Renamed in tmux - work-main - work - JailBee")
    held: list[Route] = []
    page.route(
        f"**/sessions/claude/{SESSION}/summary?background=true", lambda route: held.append(route)
    )
    append({"type": "custom-title", "customTitle": "No longer the current route"})
    wait_for_browser_event(page, lambda: bool(held), "live title lookup")
    page.evaluate("() => { location.hash = '/settings' }")
    expect(page).to_have_title("Settings - JailBee")
    held[0].continue_()
    expect(page).to_have_title("Settings - JailBee")


def test_a_mixed_user_record_titles_by_the_typed_text_and_shows_the_reminder_as_meta(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    reminder = "<system-reminder>Injected context</system-reminder>"
    typed = "Fix the mixed title"
    record = {"type": "user", "uuid": "mixed", "message": {"content": f"{reminder}\n{typed}"}}
    (project / f"{SESSION}.jsonl").write_text(json.dumps(record) + "\n")
    server = make_server(
        agent_homes=lambda prefix: [("claude", home)] if prefix == "work" else None
    )
    log_in_with_pin(page, server.url, server.pin.current)
    # Reminders are hidden by default; showing agent context renders them as meta.
    page.evaluate("localStorage.setItem('jailbee.agentContext', 'shown')")

    # A hash-only goto right after a reload can race the app's router; load
    # the repository's URL afresh instead, as test_agent_context does.
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    page.reload()
    expect(page.get_by_role("heading", name=typed, exact=True)).to_be_visible()
    expect(page.locator(".entry.user.meta pre.meta")).to_have_text(reminder)
    expect(page.locator(".entry.user:not(.meta)")).to_have_text(typed)
