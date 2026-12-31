"""The card grid as one keyboard widget, selection on cards and the held order."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.lifecycle import ContainerInfo
from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer

# Longer than the order hold's grace time.
SETTLE_MS = 700


def card(page: Page, name: str) -> Locator:
    return page.locator(f'li[data-container="{name}"]')


def order(page: Page) -> list[str]:
    names: list[str] = page.locator("li[data-container]").evaluate_all(
        "cards => cards.map(card => card.dataset.container)"
    )
    return names


def alpha(*names: str, stopped: tuple[str, ...] = ()) -> list[ContainerInfo]:
    return [
        container(f"alpha-{name}", "alpha", state="Stopped" if name in stopped else "Running")
        for name in names
    ]


def open_cards(
    page: Page, make_server: Callable[..., E2EServer], *groups: Any, width: int = 1280
) -> E2EServer:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot_of(*groups))
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(reduced_motion="reduce")
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    # Menus and marking arrive after the cards.
    expect(page.locator("li[data-container] [data-row-menu]").first).to_be_visible()
    return server


def press_each(page: Page, steps: list[tuple[str, str]]) -> None:
    for key, name in steps:
        page.keyboard.press(key)
        expect(card(page, name)).to_be_focused()


def test_arrows_follow_the_drawn_grid_and_letters_the_reading_order(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    beta = [container(f"beta-{name}", "beta") for name in ("a", "b", "c")]
    open_cards(
        page,
        make_server,
        repo_group("alpha", *alpha("a", "b", "c", "d", "e")),
        repo_group("beta", *beta),
    )
    columns = page.locator('li[data-container^="alpha-"]').evaluate_all(
        "cards => new Set(cards.map(card => Math.round(card.getBoundingClientRect().left))).size"
    )
    assert columns == 3
    card(page, "alpha-a").focus()
    press_each(
        page,
        [
            ("ArrowLeft", "alpha-a"),
            ("ArrowRight", "alpha-b"),
            ("ArrowRight", "alpha-c"),
            ("ArrowRight", "alpha-c"),
            ("ArrowDown", "alpha-e"),
        ],
    )
    page.keyboard.press("ArrowDown")
    expect(page.locator('[data-repo-heading="beta"]')).to_be_focused()
    # The column survives the short row and the heading, both ways.
    press_each(page, [("ArrowDown", "beta-c")])
    page.keyboard.press("ArrowUp")
    press_each(page, [("ArrowUp", "alpha-e"), ("ArrowUp", "alpha-c"), ("j", "alpha-d")])
    press_each(page, [("k", "alpha-c"), ("k", "alpha-b")])


def test_arrows_follow_the_drawn_cards_of_a_family(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    parent = container("alpha-orch", "alpha")
    children = [
        container(f"alpha-{name}", "alpha", child=ChildView(parent.name, "working", (), False, ()))
        for name in ("x", "y")
    ]
    open_cards(page, make_server, repo_group("alpha", parent, *children, *alpha("z")))
    card(page, "alpha-orch").focus()
    boxes = {name: card(page, name).bounding_box() for name in order(page)}
    assert all(boxes.values())
    for key, sign in (("ArrowRight", 1), ("ArrowLeft", -1)):
        before = page.evaluate("document.activeElement.dataset.container")
        page.keyboard.press(key)
        after = page.evaluate("document.activeElement.dataset.container")
        old, new = boxes[before], boxes[after]
        assert old is not None and new is not None
        assert after != before
        assert (new["x"] - old["x"]) * sign > 0
        assert abs(new["y"] - old["y"]) < old["height"]
    names = order(page)
    card(page, names[0]).focus()
    press_each(page, [("j", name) for name in names[1:]])


def test_tab_enters_only_the_focused_card_and_leaves_the_grid_after_it(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    open_cards(page, make_server, repo_group("alpha", *alpha("a", "b", "c")))
    card(page, "alpha-b").focus()
    inside = "document.activeElement.closest('li[data-container]')?.dataset.container ?? null"
    in_grid = "!!document.activeElement.closest('[data-list-keys]')"
    page.keyboard.press("Tab")
    assert page.evaluate(inside) == "alpha-b"
    expect(card(page, "alpha-b")).not_to_be_focused()
    page.keyboard.press("Escape")
    expect(card(page, "alpha-b")).to_be_focused()
    page.keyboard.press("Tab")
    for _ in range(40):
        if not page.evaluate(in_grid):
            break
        assert page.evaluate(inside) == "alpha-b"
        page.keyboard.press("Tab")
    assert not page.evaluate(in_grid)
    # From before the grid Tab lands on the remembered card itself.
    card(page, "alpha-b").focus()
    page.keyboard.press("Shift+Tab")
    assert not page.evaluate(in_grid)
    page.keyboard.press("Tab")
    expect(card(page, "alpha-b")).to_be_focused()


def test_shift_enter_opens_where_the_card_leads(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = open_cards(page, make_server, repo_group("alpha", *alpha("a", "b")))
    card(page, "alpha-b").focus()
    page.keyboard.press("Shift+Enter")
    expect(page).to_have_url(f"{server.url}/#/containers/alpha-b")
    page.go_back()
    card(page, "alpha-b").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Actions for b", exact=True)).to_be_visible()
    assert "/containers/" not in page.url


@pytest.mark.parametrize("modifier", [None, "Shift", "Control"])
def test_no_click_navigates_while_cards_are_selected(
    page: Page, make_server: Callable[..., E2EServer], modifier: Any
) -> None:
    open_cards(page, make_server, repo_group("alpha", *alpha("a", "b", "c")))
    card(page, "alpha-a").focus()
    page.keyboard.press("Space")
    expect(page.get_by_role("toolbar", name="Selected containers")).to_be_visible()
    url = page.url
    name = card(page, "alpha-b").get_by_role("link", name="b", exact=True)
    name.click(modifiers=[modifier] if modifier else [])
    expect(page.locator("li.card.selected")).to_have_count(2)
    name.click(button="middle")
    page.wait_for_timeout(200)  # timing-policy: Leave time for a wrong navigation.
    expect(page.locator("li.card.selected")).to_have_count(2)
    assert page.url == url
    assert len(page.context.pages) == 1
    page.keyboard.press("Escape")
    expect(page.locator("li.card.selected")).to_have_count(0)


@pytest.mark.parametrize("how", ["middle", "Control"])
def test_modified_clicks_on_a_card_link_stay_native_outside_selection(
    page: Page, make_server: Callable[..., E2EServer], how: str
) -> None:
    server = open_cards(page, make_server, repo_group("alpha", *alpha("a", "b")))
    name = card(page, "alpha-b").get_by_role("link", name="b", exact=True)
    with page.context.expect_page() as opened:
        if how == "middle":
            name.click(button="middle")
        else:
            name.click(modifiers=["Control"])
    expect(opened.value).to_have_url(f"{server.url}/#/containers/alpha-b")
    expect(page.locator("li.card.selected")).to_have_count(0)


def test_order_is_held_by_pointer_menu_and_focus_until_the_last_ends(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = open_cards(page, make_server, repo_group("alpha", *alpha("a", "b", "c")))
    first = ["alpha-a", "alpha-b", "alpha-c"]
    assert order(page) == first
    card(page, "alpha-a").hover()
    server.push(snapshot_of(repo_group("alpha", *alpha("a", "b", "c", stopped=("a",)))))
    expect(card(page, "alpha-a")).to_have_attribute("data-state", "Stopped")
    page.wait_for_timeout(SETTLE_MS)  # timing-policy: Outlast the hold's grace time.
    assert order(page) == first

    # The menu takes over from the pointer, and focus from the menu.
    card(page, "alpha-a").get_by_role("button", name="Actions for a").click()
    expect(page.get_by_role("menu")).to_be_visible()
    page.mouse.move(1, 890)
    page.wait_for_timeout(SETTLE_MS)  # timing-policy: Outlast the hold's grace time.
    assert order(page) == first
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    page.wait_for_timeout(SETTLE_MS)  # timing-policy: Outlast the hold's grace time.
    assert order(page) == first

    server.push(snapshot_of(repo_group("alpha", *alpha("a", "b", "c", stopped=("b",)))))
    expect(card(page, "alpha-b")).to_have_attribute("data-state", "Stopped")
    assert order(page) == first
    page.evaluate("document.activeElement.blur()")
    expect(page.locator("li[data-container]").last).to_have_attribute("data-container", "alpha-b")
    assert order(page) == ["alpha-a", "alpha-c", "alpha-b"]


@pytest.mark.parametrize("how", ["menu", "mark"])
def test_a_mouse_leaves_no_hold_behind(
    page: Page, make_server: Callable[..., E2EServer], how: str
) -> None:
    server = open_cards(page, make_server, repo_group("alpha", *alpha("a", "b", "c")))
    if how == "menu":
        page.keyboard.press("Tab")  # A key before the mouse makes no difference.
        card(page, "alpha-a").get_by_role("button", name="Actions for a").click()
        page.get_by_role("menuitem", name="Lifecycle").click()
        page.get_by_role("menuitem", name="Restart", exact=True).click()
        expect(card(page, "alpha-a").get_by_role("button", name="Actions for a")).to_be_focused()
    else:
        card(page, "alpha-a").locator("[data-row-menu]").click(modifiers=["Control"])
        expect(page.locator("li.card.selected")).to_have_count(1)
    page.mouse.move(1, 890)
    server.push(snapshot_of(repo_group("alpha", *alpha("a", "b", "c", stopped=("a",)))))
    expect(page.locator("li[data-container]").last).to_have_attribute("data-container", "alpha-a")
    # The keyboard holds the order again from the same place.
    page.keyboard.press("ArrowRight" if how == "mark" else "Escape")
    page.keyboard.press("k")
    held = order(page)
    server.push(snapshot_of(repo_group("alpha", *alpha("a", "b", "c", stopped=("b",)))))
    expect(card(page, "alpha-b")).to_have_attribute("data-state", "Stopped")
    page.wait_for_timeout(SETTLE_MS)  # timing-policy: Outlast the hold's grace time.
    assert order(page) == held


def test_focus_stays_on_the_card_when_work_takes_the_phase_place(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    open_cards(page, make_server, repo_group("alpha", *alpha("a", "b", "c")))
    card(page, "alpha-b").focus()
    page.keyboard.press("Tab")
    phase = card(page, "alpha-b").locator("[data-phase-target]")
    expect(phase).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menuitem", name="Restart", exact=True)).to_be_visible()
    page.keyboard.press("ArrowDown")
    page.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    expect(phase.locator(".spinner")).to_be_visible()
    expect(card(page, "alpha-b")).to_be_focused()
    page.wait_for_timeout(200)  # timing-policy: The closed menu may still move focus.
    press_each(page, [("ArrowRight", "alpha-c")])


def test_a_press_on_a_removed_card_acts_on_no_other(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = open_cards(page, make_server, repo_group("alpha", *alpha("a", "b")))
    url = page.url
    box = card(page, "alpha-a").bounding_box()
    assert box is not None
    card(page, "alpha-a").focus()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    server.push(snapshot_of(repo_group("alpha", *alpha("b"))))
    expect(card(page, "alpha-a")).to_have_count(0)
    page.mouse.up()
    page.wait_for_timeout(200)  # timing-policy: Leave time for a wrong navigation.
    assert page.url == url
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(card(page, "alpha-b")).not_to_be_focused()
