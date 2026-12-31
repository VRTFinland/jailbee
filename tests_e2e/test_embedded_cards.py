"""The full container card inside menus: its own context menu, scope and focus."""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def open_orchestrator(
    page: Page, make_server: Callable[..., E2EServer], child_state: str = "Running"
) -> E2EServer:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    parent = container("work-orch", "work")
    child = container(
        "work-task",
        "work",
        child=ChildView(parent.name, "working", (), False, ()),
        outbox_pr=1,
        state=child_state,
    )
    server.push(snapshot_of(repo_group("work", parent, child)))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/work-orch")
    expect(page.get_by_role("button", name="Container actions for orch")).to_be_enabled()
    return server


def pinned_in_breadcrumb(page: Page) -> tuple[Locator, Locator]:
    """The child's pinned card in the container breadcrumb, and the row it was opened from."""
    page.get_by_role("heading", name="orch").get_by_role("button", name="orch").click()
    popup = page.get_by_role("dialog", name="orch", exact=True)
    row = popup.locator('[data-container="work-task"]').get_by_role(
        "button", name="task", exact=True
    )
    row.click()
    return popup, row


def pinned_in_menu(page: Page) -> tuple[Locator, Locator]:
    """The child's pinned card in the title bar's container menu, and its opener."""
    page.get_by_role("button", name="Container actions for orch").click()
    popup = page.get_by_role("menu", name="Actions for orch", exact=True)
    popup.get_by_role("menuitem", name="Child containers", exact=False).click()
    row = popup.locator('[data-container="work-task"]').get_by_role(
        "button", name="task", exact=True
    )
    row.click()
    return popup, row


@pytest.mark.parametrize("opened", [pinned_in_breadcrumb, pinned_in_menu])
@pytest.mark.parametrize("width", [1280, 390])
def test_pinned_card_opens_its_own_full_menu_and_returns_focus_level_by_level(
    page: Page,
    make_server: Callable[..., E2EServer],
    opened: Callable[[Page], tuple[Locator, Locator]],
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    page.emulate_media(reduced_motion="reduce")
    server = open_orchestrator(page, make_server)
    popup, row = opened(page)
    pinned = popup.locator(".ui-menu-card-header")
    trigger = pinned.get_by_role("button", name="Actions for task", exact=True)
    trigger.click()
    own = page.get_by_role("menu", name="Actions for task", exact=True)
    expect(own).to_be_visible()
    # The whole tree, ancestors included, for the card's own container.
    expect(own.get_by_role("menuitem", name="Repository", exact=True)).to_be_visible()
    expect(own.get_by_role("menuitem", name="Global", exact=True)).to_be_visible()
    # The menu that holds the card stays open below it, hidden only from assistive technology.
    holder = page.locator(".ui-menu-card-header")
    expect(holder).to_be_visible()

    own.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    expect(own.get_by_role("menuitem", name="Restart", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(own.get_by_role("menuitem", name="Lifecycle", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(own).to_have_count(0)
    expect(trigger).to_be_focused()
    expect(pinned).to_be_visible()
    page.keyboard.press("Escape")
    expect(pinned).to_have_count(0)
    expect(row).to_be_focused()
    expect(popup).to_be_visible()

    row.click()
    trigger.click()
    own.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    own.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    expect(own).to_have_count(0)
    expect(holder).to_have_count(0)
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["restart", "work-task"]]


@pytest.mark.parametrize("opened", [pinned_in_breadcrumb, pinned_in_menu])
def test_a_view_opened_from_a_pinned_cards_own_menu_outlives_both_menus(
    page: Page,
    make_server: Callable[..., E2EServer],
    opened: Callable[[Page], tuple[Locator, Locator]],
) -> None:
    open_orchestrator(page, make_server)
    popup, _row = opened(page)
    popup.locator(".ui-menu-card-header").get_by_role(
        "button", name="Actions for task", exact=True
    ).click()
    own = page.get_by_role("menu", name="Actions for task", exact=True)
    expect(own).to_be_visible()
    page.keyboard.press("o")
    outbox = page.get_by_role("dialog", name="Outbox · work · 0 containers", exact=True)
    expect(outbox).to_be_visible()
    expect(page.get_by_role("menu", include_hidden=True)).to_have_count(0)
    expect(page.locator(".ui-menu-card-header")).to_have_count(0)
    # The dialog belongs to the page, not to the closed menu.
    expect(outbox).to_be_visible()


def test_a_stopped_child_starts_from_its_orchestrators_page(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = open_orchestrator(page, make_server, child_state="Stopped")
    card = page.get_by_role("region", name="Children").locator('[data-container="work-task"]')
    before = card.bounding_box()
    phase = card.get_by_role("button", name="stopped, lifecycle of task", exact=True)
    phase.click()
    lifecycle = page.get_by_role("menu", name="Lifecycle of task", exact=True)
    page.keyboard.press("Escape")
    expect(lifecycle).to_have_count(0)
    expect(phase).to_be_focused()
    assert server.snapshots.only.runs == []
    # A right click anywhere on the card is its whole menu, for the child and not the page.
    card.click(button="right")
    own = page.get_by_role("menu", name="Actions for task", exact=True)
    expect(own.get_by_role("menuitem", name="Repository", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(own).to_have_count(0)
    phase.click()
    lifecycle.get_by_role("menuitem", name="Start", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["start", "work-task"]]
    assert card.bounding_box() == before
    expect(page).to_have_url(re.compile(r"/containers/work-orch$"))


def test_a_menus_own_card_opens_its_parts_without_closing_the_menu(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    page.emulate_media(reduced_motion="reduce")
    server = open_orchestrator(page, make_server)
    page.get_by_role("button", name="Container actions for orch").click()
    card = page.locator('.ui-menu-summary-card[data-container="work-orch"]')
    phase = card.locator("[data-status-menu]")
    lifecycle = page.get_by_role("menu", name="Lifecycle of orch", exact=True)
    own = page.get_by_role("menu", name="Actions for orch", exact=True)

    phase.click()
    expect(lifecycle).to_be_visible()
    page.keyboard.press("Escape")
    expect(lifecycle).to_have_count(0)
    expect(card).to_be_visible()
    expect(phase).to_be_focused()

    card.click(button="right", position={"x": 4, "y": 4})
    expect(own.get_by_role("menuitem", name="Lifecycle", exact=True)).to_be_visible()
    expect(own.locator(".ui-menu-summary-card")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(own.locator(".ui-menu-summary-card")).to_be_visible()
    assert server.snapshots.only.runs == []

    phase.click()
    lifecycle.get_by_role("menuitem", name="Restart", exact=True).click()
    expect(page.get_by_role("menu", include_hidden=True)).to_have_count(0)
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["restart", "work-orch"]]
