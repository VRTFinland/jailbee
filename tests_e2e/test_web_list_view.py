"""The web front page chooses a layout from the viewport until the user overrides it."""

import re

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer


def test_keyboard_opens_cursor_container(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    expect(page.locator('tr[data-container="work-main"]')).to_be_visible()
    page.keyboard.press("j")
    expect(page.locator('tr[data-container="work-main"]')).to_have_class(re.compile(r"\bcursor\b"))
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")


def test_clicked_row_opens_details(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(page.get_by_role("complementary", name="Container details")).to_contain_text("work-main")


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_front_page_chooses_layout_for_viewport(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()

    table = page.get_by_role("table", name="Containers")
    card = page.get_by_role("listitem").filter(
        has=page.get_by_role("link", name="main", exact=True)
    )
    if width == 1280:
        expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
        expect(card).to_have_count(0)
        expect(page.get_by_role("button", name="Show cards", exact=True)).to_be_visible()
    else:
        expect(card).to_be_visible()
        expect(table).to_have_count(0)
        expect(page.get_by_role("button", name="Show list", exact=True)).to_be_visible()


def test_automatic_layout_follows_resize_until_a_choice_is_saved(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.set_viewport_size({"width": 1280, "height": 844})
    table = page.get_by_role("table", name="Containers")
    expect(table).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(table).to_have_count(0)
    page.get_by_role("button", name="Show list", exact=True).click()
    expect(table).to_be_visible()
    page.reload()
    expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_header_sort_reverses_and_survives_reload(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-zulu", "work"), container("work-alpha", "work"))))
    table = page.get_by_role("table", name="Containers")
    name = table.get_by_role("button", name="NAME", exact=True)
    name.click()
    expect(table.locator("tbody tr").filter(has=page.get_by_role("link")).first).to_contain_text("alpha")
    expect(table.get_by_role("columnheader", name="NAME ▲")).to_have_attribute("aria-sort", "ascending")
    table.get_by_role("button", name="NAME ▲").click()
    expect(table.locator("tbody tr").filter(has=page.get_by_role("link")).first).to_contain_text("zulu")
    page.reload()
    expect(table.get_by_role("columnheader", name="NAME ▼")).to_have_attribute("aria-sort", "descending")
    expect(table.locator("tbody tr").filter(has=page.get_by_role("link")).first).to_contain_text("zulu")
