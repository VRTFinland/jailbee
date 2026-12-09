"""The repository view is the front page scoped to one repository."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import show_container_cards
from tests_e2e.server import E2EServer


@pytest.fixture
def server(make_server: Callable[..., E2EServer]) -> E2EServer:
    server = make_server()
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work"), container("work-two", "work")),
            repo_group("play", container("play-main", "play")),
        )
    )
    return server


@pytest.mark.parametrize("width", [390, 1280])
def test_repo_view_shows_only_its_cards_in_the_front_page_look(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    show_container_cards(page)
    card = page.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    look = (
        "el => { const s = getComputedStyle(el); "
        "return [s.borderRadius, s.backgroundColor, s.color] }"
    )
    front_look = card.evaluate(look)

    page.get_by_role("link", name="work", exact=True).click()
    expect(page).to_have_url(server.url + "/#/repos/work")
    expect(page.locator("[data-container]")).to_have_count(2)
    expect(page.locator('[data-container="play-main"]')).to_have_count(0)
    assert page.locator('[data-container="work-main"]').evaluate(look) == front_look
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_repo_view_has_no_session_list_and_keeps_the_container_filter(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.goto(f"{server.url}/#/repos/work")
    expect(page.locator('[data-container="work-main"]')).to_be_visible()
    expect(page.get_by_role("heading", name="Sessions")).to_have_count(0)
    expect(page.get_by_role("switch")).to_have_count(0)
    expect(page.locator('header [aria-label^="Container filter"]')).to_be_visible()


def test_repo_view_for_an_unknown_repository_says_so(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{server.url}/#/repos/nope")
    expect(page.get_by_text("Repository not found.")).to_be_visible()
