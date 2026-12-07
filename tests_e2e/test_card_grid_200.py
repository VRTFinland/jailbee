"""Auto-fill card grid and orchestrator emphasis in a real browser (#200 ticket 04)."""

from __future__ import annotations

from dataclasses import replace

from playwright.sync_api import Page, expect

from jailbee.orchestration.view import GrantView
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import show_container_cards
from tests_e2e.server import E2EServer


def _push(server: E2EServer) -> None:
    names = [f"work-task-{i}" for i in range(8)]
    orch = replace(
        container("work-ork", "work", grant=GrantView(4, (), (), False, ())),
    )
    server.push(snapshot_of(repo_group("work", orch, *(container(n, "work") for n in names))))


def _columns(page: Page) -> int:
    cards = page.locator('[data-repo="work"] [data-container]')
    return len({round(cards.nth(i).bounding_box()["x"]) for i in range(cards.count())})  # type: ignore[index]


def test_grid_fills_wide_screens_and_is_one_column_on_a_phone(
    server: E2EServer, logged_in: Page
) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    expect(logged_in.locator('[data-repo="work"] [data-container]')).to_have_count(9)
    assert _columns(logged_in) > 2
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    assert min(cards.nth(i).bounding_box()["width"] for i in range(9)) >= 300  # type: ignore[index]
    logged_in.set_viewport_size({"width": 390, "height": 900})
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_only_the_orchestrator_card_is_emphasised(server: E2EServer, logged_in: Page) -> None:
    _push(server)
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    orchestrator = logged_in.locator('[data-container="work-ork"]')
    plain = logged_in.locator('[data-container="work-task-0"]')
    expect(orchestrator).to_contain_text("⎈")
    expect(plain).not_to_contain_text("⎈")
    border = "el => getComputedStyle(el).borderTopColor"
    primary = logged_in.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--md-primary')"
    ).strip()
    assert orchestrator.evaluate(border) != plain.evaluate(border)
    assert primary
    # The open card has a primary border alone, so the orchestrator also carries a tint of its own.
    fill = "el => getComputedStyle(el).backgroundColor"
    assert orchestrator.evaluate(fill) != plain.evaluate(fill)
