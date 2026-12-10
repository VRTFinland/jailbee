"""Fixed card slots: same fact, same column, on every card (#195 ticket 07)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Page, WebSocketRoute, expect

from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import show_container_cards, wait_for_browser_event
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo

SLOTS = ("context", "tokens", "resources", "sync", "attention")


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
    expect(logged_in.get_by_label("Orchestrator", exact=True)).to_be_visible()
    expect(logged_in.get_by_label("Child of gone", exact=True)).to_be_visible()
    # Cards in one grid column compare by slot offset within the card.
    lefts: dict[str, set[int]] = {name: set() for name in SLOTS}
    rows: set[int] = set()
    for i in range(3):
        card = cards.nth(i)
        box = card.bounding_box()
        assert box
        names = card.locator("[data-slot]").evaluate_all("els => els.map(el => el.dataset.slot)")
        assert names == list(SLOTS)
        for name in SLOTS:
            slot = card.locator(f'[data-slot="{name}"]').bounding_box()
            assert slot
            lefts[name].add(round(slot["x"] - box["x"]))
            if i == 0:
                rows.add(round(slot["y"]))
    assert all(len(xs) == 1 for xs in lefts.values()), lefts
    stopped = cards.nth(2)
    # The PR is not a slot: only the card that has one shows it.
    expect(cards.nth(0).locator("a.pr")).to_have_text("#192")
    expect(cards.nth(0).locator("a.pr")).to_have_attribute(
        "href", "https://github.com/acme/widgets/pull/192"
    )
    expect(stopped.locator(".pr")).to_have_count(0)
    if width == 390:
        assert len(rows) > 1, "slots wrap onto further rows on a phone"
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Kept with pytest-playwright's output for review (`--output`).
    shots = Path(output_path)
    shots.mkdir(parents=True, exist_ok=True)
    logged_in.locator('[data-repo="work"]').screenshot(path=shots / f"card-slots-{width}.png")


@pytest.mark.parametrize(
    "exception,section", [("mounts", "mounts"), ("egress", "exceptions"), ("loose", "attention")]
)
def test_exception_link_scrolls_after_details_arrive(
    server: E2EServer, logged_in: Page, exception: str, section: str
) -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    mounted = container(
        "work-mounted",
        "work",
        network="loose",
        configured_mounts=("docs", "ssh"),
        optional_mounts=("docs",),
        mount_until={"docs": now + timedelta(minutes=42, seconds=30)},
        egress_extra=("pypi.org",),
    )
    server.push(snapshot_of(repo_group("work", mounted)))
    held: list[tuple[WebSocketRoute, str | bytes]] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()

        def receive(message: str | bytes) -> None:
            if json.loads(message).get("type") == "container_details":
                held.append((route, message))
            else:
                route.send(message)

        route.on_message(upstream.send)
        upstream.on_message(receive)

    logged_in.route_web_socket("**/api/ws", connect)
    logged_in.set_viewport_size({"width": 390, "height": 500})
    logged_in.goto(server.url)
    card = logged_in.locator('[data-container="work-mounted"]')
    letters = card.locator('[data-exception="mounts"]')
    expect(letters).to_have_text("DS")
    expect(letters.locator(".mount-letter").first).to_have_attribute(
        "title", "docs — attached, 42 min left"
    )
    card.locator(f'[data-exception="{exception}"]').click()
    expect(logged_in).to_have_url(f"{server.url}/#/containers/work-mounted?section={section}")
    wait_for_browser_event(logged_in, lambda: bool(held), "container details")
    assert held, "container details never arrived"
    target = logged_in.locator(f"#container-work-mounted-{section}")
    expect(target).to_have_count(0)
    for route, message in held:
        route.send(message)
    expect(target).to_contain_text(
        "docs — attached, 42 min left"
        if section == "mounts"
        else "Network: loose"
        if section == "attention"
        else "pypi.org"
    )
    expect(target).to_be_in_viewport()
    # The section heading must not hide underneath the sticky title bar.
    box = target.bounding_box()
    header = logged_in.locator(".title-bar").bounding_box()
    assert box and header
    assert box["y"] >= header["y"] + header["height"] - 1
    expect(logged_in.locator("[data-container-panel]")).to_have_count(0)
