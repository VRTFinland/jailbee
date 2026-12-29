"""Auto-fill card grid and orchestrator emphasis in a real browser (#200 ticket 04)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary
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
    logged_in.locator("html").evaluate("el => el.style.zoom = '1'")
    expect(logged_in.locator('[data-repo="work"] [data-container]')).to_have_count(9)
    assert _columns(logged_in) > 2
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None
        assert box["width"] == 377
        assert box["height"] == 124
    logged_in.set_viewport_size({"width": 390, "height": 900})
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_filtered_single_card_keeps_desktop_geometry(server: E2EServer, logged_in: Page) -> None:
    active = container(
        "work-active", "work", agent_status=(AgentSummary("claude", "busy", None, None, 1),)
    )
    server.push(snapshot_of(repo_group("work", active, container("work-idle", "work"))))
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate("el => el.style.zoom = '1'")
    logged_in.get_by_role("button", name="Container filter: All", exact=True).click()
    logged_in.get_by_role("menuitem", name="Active", exact=True).click()
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(1)
    box = cards.first.bounding_box()
    assert box is not None
    assert (box["width"], box["height"]) == (377, 124)


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_live_updates_keep_card_bounds_in_each_theme(
    server: E2EServer, logged_in: Page, theme: str
) -> None:
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    _push(server)
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate(
        "(el, theme) => { el.style.zoom = '1'; el.dataset.theme = theme }", theme
    )
    logged_in.emulate_media(reduced_motion="reduce")
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    before = {
        cards.nth(i).get_attribute("data-container"): cards.nth(i).bounding_box() for i in range(9)
    }
    long_name = "work-task-" + "long-name-" * 12
    updated = [
        container("work-task-0", "work", state="Stopped"),
        container(
            "work-task-1", "work", agent_status=(AgentSummary("claude", "busy", None, None, 1),)
        ),
        *(container(f"work-task-{i}", "work") for i in range(2, 8)),
        container("work-ork", "work", grant=GrantView(4, (), (), False, ())),
        container(long_name, "work"),
    ]
    server.push(snapshot_of(repo_group("work", *updated)))
    expect(cards).to_have_count(10)
    for name in before:
        box = logged_in.locator(f'[data-container="{name}"]').bounding_box()
        assert box is not None
        assert (box["width"], box["height"]) == (377, 124)
    boxes = [cards.nth(i).bounding_box() for i in range(10)]
    assert all(box is not None for box in boxes)
    for i, a in enumerate(boxes):
        assert a is not None
        for b in boxes[i + 1 :]:
            assert b is not None
            assert (
                a["x"] + a["width"] <= b["x"] + 0.1
                or b["x"] + b["width"] <= a["x"] + 0.1
                or a["y"] + a["height"] <= b["y"] + 0.1
                or b["y"] + b["height"] <= a["y"] + 0.1
            )


@pytest.mark.parametrize("zoom", [1, 1.25, 1.5])
def test_fine_pointer_narrow_grid_remains_usable(
    server: E2EServer, logged_in: Page, zoom: float
) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 390, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate("(el, zoom) => el.style.zoom = zoom", str(zoom))
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None and box["width"] > 0
        assert abs(box["height"] - 124 * zoom) <= zoom


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_coarse_phone_cards_have_stable_larger_targets(server: E2EServer, logged_in: Page) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 390, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate("el => el.style.zoom = '1'")
    assert logged_in.evaluate("matchMedia('(pointer: coarse)').matches")
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    heights = []
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None
        heights.append(box["height"])
    assert min(heights) > 124
    assert max(heights) - min(heights) < 1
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
