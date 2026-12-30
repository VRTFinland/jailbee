"""Fixed card slots: same fact, same column, on every card (#195 ticket 07)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo

SLOTS = ("Access", "Git", "Usage", "Card indicators")


def _cards() -> list[ContainerInfo]:
    from jailbee.orchestration.view import ChildView, GrantView

    full = replace(
        container(
            "work-ork",
            "work",
            network="loose",
            pr_number=192,
            pr_state="open",
            grant=GrantView(4, (), (), False, ()),
        ),
        pr_slug="acme/widgets",
        inbox_unread=2,
        git_status=GitStatus(
            "clean",
            "clean",
            "4",
            "ok",
            behind_count="0",
            unread_inbox=2,
            target_diff="+210 -3",
            sync_target=SyncTarget("pr", "PR #192", "p", "pr"),
        ),
    )
    child = container("work-child", "work", child=ChildView("work-gone", "working", (), False, ()))
    stopped = container("work-review", "work", state="Stopped")
    return [full, child, stopped]


@pytest.mark.parametrize("width", [1440, 390])
def test_slots_share_columns_across_cards(
    server: E2EServer, logged_in: Page, width: int, output_path: str
) -> None:
    server.push(snapshot_of(repo_group("work", *_cards())))
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(3)
    expect(cards.nth(0).locator(".helm")).to_be_visible()
    expect(logged_in.get_by_role("link", name="child", exact=True)).to_have_accessible_description(
        re.compile("Child of gone")
    )
    # Cards in one grid column compare by slot offset within the card.
    lefts: dict[str, set[int]] = {name: set() for name in SLOTS}
    rows: set[int] = set()
    for i in range(3):
        card = cards.nth(i)
        box = card.bounding_box()
        assert box
        for name in SLOTS:
            slot = card.get_by_role("group", name=name, exact=True).bounding_box()
            assert slot
            lefts[name].add(round(slot["x"] - box["x"]))
            if i == 0:
                rows.add(round(slot["y"]))
    assert all(len(xs) == 1 for xs in lefts.values()), lefts
    stopped = cards.nth(2)
    # The PR is not a slot: only the card that has one shows it.
    pr = cards.nth(0).get_by_role("link", name=re.compile("^Pull request 192"))
    expect(pr).to_have_text("#192")
    expect(pr).to_have_attribute("href", "https://github.com/acme/widgets/pull/192")
    expect(stopped.locator(".pr")).to_have_count(0)
    if width == 390:
        assert len(rows) > 1, "footer remains below the data columns on a phone"
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Kept with pytest-playwright's output for review (`--output`).
    shots = Path(output_path)
    shots.mkdir(parents=True, exist_ok=True)
    logged_in.locator('[data-repo="work"]').screenshot(path=shots / f"card-slots-{width}.png")


def test_card_part_hover_shows_action_and_dims_body(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    from datetime import UTC, datetime, timedelta

    server = make_server(
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), mounts=True)
    )
    mounted = container(
        "work-mounted",
        "work",
        network="loose",
        configured_mounts=("docs",),
        optional_mounts=("docs",),
        mount_until={"docs": datetime.now(UTC) + timedelta(minutes=42)},
        egress_extra=("pypi.org",),
    )
    group = repo_group("work", mounted)
    group.optional_mounts = ("docs",)
    server.push(snapshot_of(group))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    card = page.locator('[data-container="work-mounted"]')
    # The access column retains the independently actionable exceptions control.
    icon = card.get_by_role("group", name="Access").locator("[data-exceptions]")
    expect(icon).to_have_text("3")
    icon.hover()
    expect(page.get_by_role("tooltip")).to_contain_text("Show exceptions")
    expect(page.get_by_role("dialog", name="Exceptions")).to_have_count(0)
    assert icon.evaluate("el => getComputedStyle(el).cursor") == "pointer"
    # Only the hovered cell lights up; the card around it gets a faint outline.
    clear = "rgba(0, 0, 0, 0)"
    expect(icon).not_to_have_css("background-color", clear)
    expect(card.locator("[data-row-menu]")).to_have_css("background-color", clear)
    expect(card).to_have_css("outline-style", "solid")
    icon.click()
    popover = page.get_by_role("dialog", name="Exceptions")
    part = popover.locator('[data-exception="mounts"]')
    expect(part).to_have_attribute("aria-label", "Edit mounts")
    part.hover()
    expect(page.get_by_role("tooltip")).to_have_text("Edit mounts")
    assert part.evaluate("el => getComputedStyle(el).cursor") == "pointer"
    assert float(part.evaluate("el => getComputedStyle(el, '::before').opacity")) > 0
