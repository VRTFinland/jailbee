"""Family card geometry and accessible long names in a real browser."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("width", [390, 1440])
def test_family_card_width_and_long_name(server: E2EServer, logged_in: Page, width: int) -> None:
    from jailbee.orchestration.view import ChildView

    long_name = "work-" + "extraordinary-container-name-" * 8
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work"),
                container(
                    "work-child", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
                container(
                    "work-child-b", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
                container("work-independent", "work"),
                container(long_name, "work"),
            )
        )
    )
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.goto(server.url)
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(5)
    expect(logged_in.locator("[data-family]")).to_contain_text("orchestrator")
    expect(logged_in.locator("[data-family]")).to_contain_text("2 children")
    boxes = [cards.nth(i).bounding_box() for i in range(5)]
    assert all(box is not None for box in boxes)
    widths = [box["width"] for box in boxes if box]
    assert max(widths) - min(widths) < 1
    if width == 390:
        assert len({round(box["x"]) for box in boxes if box}) == 1
    else:
        # The family's cards take the repository grid's columns: the orchestrator
        # starts the same column as the first card after the family.
        parent, first_after = boxes[0], boxes[3]
        assert parent and first_after
        assert abs(parent["x"] - first_after["x"]) < 1
    name = logged_in.locator(f'[data-container="{long_name}"] .name')
    expect(name).to_have_count(1)
    assert name.evaluate(
        "el => getComputedStyle(el).textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth"
    )
    expect(
        logged_in.get_by_role("link", name=long_name.removeprefix("work-"), exact=True)
    ).to_be_visible()
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
