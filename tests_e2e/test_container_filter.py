"""Container filters through shared-core snapshots and the real browser controls."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import timedelta

import pytest
from playwright.sync_api import Page, expect

from jailbee.accounts.models import AgentActivity
from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.orchestration.view import ChildView
from tests.web_fakes import START, FakeClock, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, reveal_setting, show_container_cards
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("width", [1280, 390])
def test_filters_keep_context_parent_and_quiet_counts_persist_and_follow_snapshots(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    show_container_cards(page)
    page.set_viewport_size({"width": width, "height": 800})
    parent = container("work-orch", repo="work", state="Stopped")
    child = container(
        "work-task",
        repo="work",
        agent_status=(AgentSummary("claude", "busy", None, None, 1),),
        child=ChildView(parent.name, "working", (), False, ()),
    )
    idle = container("work-idle", repo="work")
    stopped = container("other-stopped", repo="other", state="Stopped")
    server.push(snapshot_of(repo_group("work", parent, child, idle), repo_group("other", stopped)))
    rows = page.locator("li.row")
    expect(rows).to_have_count(4)
    trigger = page.get_by_role("button", name="Container filter: All", exact=True)
    expect(trigger).to_have_text("")
    expect(trigger.locator(".menu-button-dot")).to_have_count(0)
    trigger.click()
    page.get_by_role("menuitem", name="Running", exact=True).click()
    running_trigger = page.get_by_role("button", name="Container filter: Running")
    expect(running_trigger.locator(".menu-button-dot")).to_have_count(1)
    expect(running_trigger).to_be_visible()
    reveal_setting(page, "menuitem", "Running")
    page.get_by_role("menuitem", name="Running", exact=True).click()
    expect(page.get_by_role("button", name="Container filter: Running")).to_be_visible()
    expect(rows).to_have_count(3)
    other = page.locator('[data-repo="other"]')
    expect(other.locator("li.row")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(other).to_have_count(0)
    expect(page.locator("footer")).to_contain_text(
        "1 repository hidden · 1 quiet container · 1 stopped"
    )
    expect(page.locator(".filter-notice")).to_have_count(0)
    reveal_setting(page, "menuitem", "Active")
    active = page.get_by_role("menuitem", name="Active", exact=True)
    active.click()
    expect(rows).to_have_count(2)
    expect(rows.first).to_have_attribute("data-container", parent.name)
    expect(rows.first).to_have_attribute("data-context", "true")
    expect(rows.first).not_to_have_class(re.compile(r"\bfilter-context\b"))
    expect(rows.first).to_have_css("opacity", "1")
    family = page.locator('[data-family="work-orch"]')
    expect(family.locator("li.row")).to_have_count(2)
    expect(family.locator('[data-container="work-task"] .name')).not_to_contain_text("└")
    expect(page.locator(".filter-notice")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.locator(".filter-marker")).to_have_count(0)
    expect(page.get_by_role("button", name="Container filter: Active")).to_be_visible()
    page.reload()
    reveal_setting(page, "menuitem", "Active")
    expect(page.get_by_role("menuitem", name="Showing: Active")).to_be_visible()
    # Back out of the filter choice, then close the menu.
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    expect(rows).to_have_count(2)
    page.locator('[data-repo="work"] .repo-heading a').click()
    reveal_setting(page, "menuitem", "Active")
    expect(page.get_by_role("menuitem", name="Showing: Active")).to_be_visible()
    # Back out of the filter choice, then close the menu.
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    expect(rows).to_have_count(2)
    child.agent_status = ()
    server.push(snapshot_of(repo_group("work", parent, child, idle), repo_group("other", stopped)))
    expect(rows).to_have_count(0)
    # The repository view is the front page scoped to one repository: its quiet
    # footer counts this repository only and names no hidden repository.
    footer = page.locator("footer")
    expect(footer).to_have_text("3 quiet containers · 1 stopped · show all")
    expect(page.locator(".filter-notice")).to_have_count(0)
    footer.get_by_role("button", name="show all").click()
    expect(page.get_by_role("button", name="Container filter: All")).to_be_visible()
    expect(footer).to_have_count(0)
    expect(page.locator(".filter-marker")).to_have_count(0)
    expect(rows).to_have_count(3)
    expect(page.locator(".filter-context")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_live_create_remains_visible_under_active(server: E2EServer, logged_in: Page) -> None:
    show_container_cards(logged_in)
    creating = container(
        "work-new", "work", state="—", job_kind="create", job_phase="cloning", job_live=True
    )
    working = container(
        "work-working", "work", agent_status=(AgentSummary("claude", "busy", START, None, 1),)
    )
    server.push(snapshot_of(repo_group("work", working)))
    expect(logged_in.locator('[data-container="work-working"]')).to_be_visible()
    server.push(snapshot_of(repo_group("work", working, creating)))
    expect(logged_in.locator("[data-container]").first).to_have_attribute(
        "data-container", "work-new"
    )
    reveal_setting(logged_in, "menuitem", "Active")
    logged_in.get_by_role("menuitem", name="Active", exact=True).click()
    card = logged_in.locator('[data-container="work-new"]')
    expect(card).to_be_visible()
    expect(card.get_by_role("status")).to_contain_text("Creating · cloning")
    card.get_by_role("link", name="new", exact=True).click()
    expect(logged_in.locator('[data-container="work-new"]').get_by_role("status")).to_contain_text(
        "Creating · cloning"
    )
    logged_in.goto(server.url)
    creating.job_live = False
    creating.job_phase = "failed"
    server.push(snapshot_of(repo_group("work", working, creating)))
    expect(logged_in.locator('[data-container="work-new"]')).to_have_count(0)
    reveal_setting(logged_in, "menuitem", "All")
    logged_in.get_by_role("menuitem", name="All", exact=True).click()
    expect(logged_in.locator('[data-container="work-new"] [data-status="failed"]')).to_be_visible()


def test_quiet_footer_reveals_all(server: E2EServer, logged_in: Page) -> None:
    server.push(snapshot_of(repo_group("work", container("work-sleep", "work", state="Stopped"))))
    logged_in.evaluate("localStorage.setItem('jailbee.containerFilter', 'active')")
    logged_in.reload()
    footer = logged_in.locator("footer")
    expect(footer).to_contain_text("1 repository hidden · 1 quiet container · 1 stopped")
    expect(logged_in.get_by_role("link", name="sleep", exact=True)).to_have_count(0)
    footer.get_by_role("button", name="show all").click()
    expect(logged_in.get_by_role("link", name="sleep", exact=True)).to_be_visible()
    expect(footer).to_have_count(0)
    expect(logged_in.get_by_role("button", name="Container filter: All")).to_be_visible()


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_active_explains_recent_idle_in_a_crowded_session_cell(
    make_server: Callable[..., E2EServer], page: Page, profile: str
) -> None:
    clock = FakeClock()
    server = make_server(clock=clock, monotonic=clock.monotonic)
    parent = container("work-parent", repo="work", state="Stopped")
    children = [
        container(
            f"work-{suffix}", repo="work", child=ChildView(parent.name, "working", (), False, ())
        )
        for suffix in ("a", "b", "c")
    ]
    children[1].agent_status = (
        AgentSummary(
            "claude",
            "waiting",
            START,
            "permission",
            20,
            activity=AgentActivity(
                None, None, state="idle", last_event_at=START - timedelta(minutes=5)
            ),
            sessions=(
                SessionMark("waiting", START),
                SessionMark("idle", START - timedelta(hours=2)),
            ),
        ),
    )
    server.push(snapshot_of(repo_group("work", parent, *children)))
    log_in_with_pin(page, server.url, server.pin.current)
    page.set_viewport_size({"width": 390, "height": 844})
    if profile == "eink":
        page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
        page.reload()
    reveal_setting(page, "menuitem", "Active")
    page.get_by_role("menuitem", name="Active", exact=True).click()
    page.keyboard.press("Escape")
    expect(page.locator("li.row")).to_have_count(2)
    row = page.locator('[data-container="work-b"]')
    marks = row.locator("[data-agent-pill] [data-state]")
    expect(marks.first).to_have_attribute("data-state", "waiting")
    # The recent idle session is the bright idle mark; its age is in the inspection.
    expect(row.locator('[data-agent-pill] [data-recent="true"]')).to_have_text("○")
    expect(page.locator('[data-family="work-parent"] [data-container="work-b"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("link", name="work", exact=True).click()
    expect(marks.first).to_have_attribute("data-state", "waiting")
    expect(row.locator('[data-agent-pill] [data-recent="true"]')).to_have_text("○")
    expect(page.locator('[data-family="work-parent"] [data-container="work-b"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
