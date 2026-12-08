"""Global System actions in every context, and status chips as Lifecycle menus."""

from __future__ import annotations

import re
from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin, open_quick_settings, show_container_cards
from tests_e2e.server import E2EServer

POLICY = RemoteWebConfig(
    commands=RemoteCommandPolicy(
        mode="allowlist", allow=["stop", "start", "restart", "destroy", "resume"]
    )
)


def _stopped_server(make_server: Callable[..., E2EServer]) -> E2EServer:
    server = make_server(action_policy=POLICY)
    server.push(snapshot_of(repo_group("alpha", container("alpha-one", state="Stopped"))))
    return server


def test_system_group_is_global_inline_and_under_global_in_container_and_repo_views(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = _stopped_server(make_server)
    log_in_with_pin(page, server.url, server.pin.current)
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    expect(panel.get_by_role("button", name="Stop all…")).to_have_count(0)
    page.keyboard.press("Escape")
    page.get_by_role("button", name="JailBee").click()
    global_popup = page.get_by_role("dialog", name="JailBee")
    expect(global_popup.get_by_role("heading", name="Actions", exact=True)).to_be_visible()
    expect(global_popup.get_by_role("button", name="Stop all…")).to_be_visible()
    page.keyboard.press("Escape")

    for route in ("/containers/alpha-one", "/repos/alpha"):
        page.goto(f"{server.url}/#{route}")
        open_quick_settings(page)
        panel = page.get_by_role("dialog", name="Quick settings")
        expect(panel.get_by_text("System", exact=True)).to_have_count(0)
        expect(panel.get_by_role("button", name="Stop all…")).to_have_count(0)
        expect(panel.get_by_role("button", name="Global", exact=True)).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_role("button", name="JailBee", exact=True).click()
        global_popup = page.get_by_role("dialog", name="JailBee")
        expect(global_popup.get_by_role("heading", name="Actions", exact=True)).to_be_visible()
        expect(global_popup.get_by_role("button", name="Stop all…")).to_be_visible()
        expect(global_popup.get_by_role("button", name="Notifications", exact=True)).to_have_count(
            0
        )
        page.keyboard.press("Escape")
        expect(global_popup).not_to_be_visible()


def test_stopped_status_chip_opens_lifecycle_with_start_and_runs_it(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = _stopped_server(make_server)
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    page.get_by_role("button", name=re.compile("lifecycle of one")).click()
    menu = page.get_by_role("menu", name="Lifecycle of one")
    items = menu.get_by_role("menuitem")
    # The contextual Start, then the Lifecycle group's leaves.
    expect(items.first.locator(".ui-menu-label")).to_have_text("Start")
    expect(menu.get_by_role("menuitem", name="Destroy", exact=True)).to_be_visible()
    menu.get_by_role("menuitem", name="Start", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[0].argv == ["start", "alpha-one"]


def test_running_card_status_opens_lifecycle_with_stop_and_runs_it(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=POLICY)
    server.push(snapshot_of(repo_group("alpha", container("alpha-one", state="Running"))))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    page.get_by_role("button", name=re.compile("running, lifecycle of one")).click()
    menu = page.get_by_role("menu", name="Lifecycle of one")
    expect(menu.get_by_role("menuitem", name="Restart", exact=True)).to_be_visible()
    expect(menu.get_by_role("menuitem", name="Start", exact=True)).to_have_count(0)
    menu.get_by_role("menuitem", name="Stop", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[0].argv == ["stop", "alpha-one"]
