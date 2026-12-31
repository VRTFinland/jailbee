"""The last known state on screen after the service or the server is lost."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.auth_admin import list_sessions, revoke_session
from tests.web_fakes import START, FakeClock, container, repo_group, snapshot_of, wait_until
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer
from tests_e2e.test_embedded_cards import open_orchestrator, pinned_in_breadcrumb, pinned_in_menu
from tests_e2e.test_session_container_card import open_with_container

if TYPE_CHECKING:
    from jailbee.state_service.protocol import Snapshot

FULL = RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), network=True)


def _state(**fields: Any) -> Snapshot:
    return snapshot_of(
        repo_group(
            "work", container("work-main", "work", **fields), container("work-next", "work")
        ),
        repo_group("secret", container("secret-one", "secret")),
    )


def _open(server: E2EServer, page: Page, snapshot: Snapshot) -> Locator:
    server.push(snapshot)
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    card = page.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    return card


def _notice(page: Page) -> Locator:
    return page.get_by_label("Action feedback").locator("[data-stale-notice]")


def _network(card: Locator) -> Locator:
    """The network menu, which the cell is only once the container's actions arrived."""
    return card.get_by_role("button", name="Strict network", exact=True)


def _layout(page: Page) -> Any:
    """Every card's place and size, in document order."""
    return page.locator("[data-container]").evaluate_all(
        "cards => cards.map(card => { const r = card.getBoundingClientRect();"
        " return [card.dataset.container, r.x, r.y, r.width, r.height] })"
    )


def _stop(server: E2EServer, page: Page, errors: BrowserErrors) -> None:
    """Take the server away and wait until the browser has failed to reach it."""
    refused = re.compile(
        rf"WebSocket connection to 'ws://127\.0\.0\.1:{server.port}/api/ws' failed: "
        r"Error in connection establishment: net::ERR_CONNECTION_REFUSED"
    )
    errors.expect("console", refused, at_least=1)
    with page.expect_console_message(lambda message: refused.fullmatch(message.text) is not None):
        server.stop()


@pytest.mark.parametrize("theme", ["light", "eink"])
def test_losing_the_service_under_an_open_menu_closes_its_runs_in_place(
    make_server: Callable[..., E2EServer], page: Page, theme: str
) -> None:
    server = make_server(action_policy=FULL)
    profile = "eink" if theme == "eink" else "normal"
    page.add_init_script(
        f"localStorage.setItem('jailbee.theme', '{theme}');"
        f"localStorage.setItem('jailbee.displayProfile', '{profile}')"
    )
    card = _open(server, page, _state())
    source = server.snapshots.only
    expect(card).to_have_css("border-top-style", "solid")
    before = _layout(page)
    _network(card).click()
    menu = page.get_by_role("menu")
    loose = page.get_by_role("menuitem", name="Loose for 15 minutes", exact=True)
    expect(loose).to_be_visible()
    loose.focus()
    place = loose.bounding_box()

    source.disconnect()
    expect(_notice(page)).to_contain_text("Showing the last known values")
    expect(loose).to_have_attribute("aria-disabled", "true")
    expect(loose).to_have_accessible_description(re.compile("state service"))
    expect(loose).to_be_focused()
    assert loose.bounding_box() == place
    page.keyboard.press("Enter")
    expect(page.get_by_label("Action feedback")).to_contain_text("Unavailable: ")
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(_network(card)).to_be_focused()
    expect(card).to_have_css("border-top-style", "dashed")
    assert _layout(page) == before

    # The service answers again, but its state is still the old one.
    source.reconnect()
    expect(_notice(page)).to_contain_text("waiting for current state")
    _network(card).click()
    expect(loose).to_have_attribute("aria-disabled", "true")

    server.push(_state())
    expect(_notice(page)).to_have_count(0)
    expect(loose).not_to_have_attribute("aria-disabled", "true")
    expect(card).to_have_css("border-top-style", "solid")
    assert _layout(page) == before
    assert source.runs == []
    loose.click()
    wait_until(lambda: bool(source.runs))
    assert source.runs[-1].argv[:2] == ["net", "loose"]


def test_older_ages_of_the_old_state_do_not_make_it_current(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    clock = FakeClock()
    server = make_server(action_policy=FULL, clock=clock, front_page_refresh_seconds=0.05)
    agent = (
        AgentSummary("claude", "busy", START, None, 1, sessions=(SessionMark("busy", START),)),
    )
    frames: list[dict[str, Any]] = []
    page.on(
        "websocket",
        lambda socket: socket.on("framereceived", lambda data: frames.append(json.loads(data))),
    )
    card = _open(server, page, _state(agent_status=agent))
    source = server.snapshots.only
    source.disconnect()
    source.reconnect()
    expect(_notice(page)).to_be_visible()
    before = _layout(page)
    for minutes in (2, 3):
        clock.advance(timedelta(minutes=1))

        def aged(minutes: int = minutes) -> bool:
            page.wait_for_timeout(20)  # timing-policy: Pump Playwright callbacks.
            pages = [frame["view"] for frame in frames if frame["type"] == "front_page"]
            return bool(
                pages
                and pages[-1]["stale"]
                and pages[-1]["repos"][0]["containers"][0]["card"]["sessions"][0][
                    "state_age_seconds"
                ]
                >= (minutes - 1) * 60
            )

        wait_until(aged)
        expect(_notice(page)).to_be_visible()
        assert _layout(page) == before
    # Reading and navigation go on: the card still leads to its container.
    _network(card).click()
    expect(page.get_by_role("menuitem", name="Loose for 15 minutes")).to_have_attribute(
        "aria-disabled", "true"
    )
    page.keyboard.press("Escape")
    card.get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(re.compile(r"/containers/work-main$"))
    expect(page.locator('.container-card [data-container="work-main"]')).to_have_css(
        "border-top-style", "dashed"
    )


def test_a_lost_server_keeps_the_cards_and_sends_nothing_when_it_returns(
    make_server: Callable[..., E2EServer], page: Page, browser_errors: BrowserErrors
) -> None:
    server = make_server(action_policy=FULL)
    card = _open(server, page, _state())
    before = _layout(page)
    actions = card.get_by_role("button", name="Actions for main", exact=True)
    actions.click()
    menu = page.get_by_role("menu", name="Actions for main")
    destroy = menu.get_by_role("menuitem", name=re.compile("^Destroy"))
    if destroy.count() == 0:
        menu.get_by_role("menuitem", name="Lifecycle").click()
    destroy = page.get_by_role("menuitem", name=re.compile("^Destroy"))
    destroy.click()
    question = page.get_by_role("dialog", name="Destroy main?").or_(
        page.get_by_role("dialog", name="Destroy work-main?")
    )
    confirm = question.get_by_role("button", name="Destroy", exact=True)
    expect(confirm).to_be_enabled()
    _stop(server, page, browser_errors)
    expect(confirm).to_be_disabled()
    expect(question).to_contain_text("Disconnected")
    expect(question).to_contain_text("Changes are disabled")
    server.start()
    expect(confirm).to_be_enabled()
    source = server.snapshots.made[-1]
    assert source.runs == []
    # The question was about the lost server's menu; the new one does not know its item.
    confirm.click()
    expect(question).to_have_count(0)
    expect(page.get_by_label("Action feedback")).to_contain_text("Unknown or stale menu item")
    assert source.runs == []
    expect(_notice(page)).to_have_count(0)
    assert _layout(page) == before


def test_a_new_sign_in_with_less_scope_sees_nothing_of_the_old_one(
    make_server: Callable[..., E2EServer], page: Page, browser_errors: BrowserErrors
) -> None:
    server = make_server(action_policy=FULL)
    _open(server, page, _state())
    expect(page.locator('[data-container="secret-one"]')).to_be_visible()
    (session,) = list_sessions(server.engine)
    _stop(server, page, browser_errors)
    expect(_notice(page)).to_contain_text("Disconnected")
    revoke_session(server.engine, session.id)
    server.overrides["repo_scope"] = RemoteRepoScope(frozenset({"secret"}))
    server.overrides["action_policy"] = FULL.model_copy(update={"network": False})
    server.start()
    expect(page.get_by_role("button", name="Log in", exact=True)).to_be_visible()
    expect(page.locator("[data-container]")).to_have_count(0)
    expect(page.locator("[data-stale-notice]")).to_have_count(0)

    # Whatever the next sign-in ever draws of the excluded repository is recorded.
    page.evaluate(
        """() => { window.__leaks = 0; new MutationObserver(() => {
            if (document.querySelector('[data-container="secret-one"]')) window.__leaks++
        }).observe(document.body, {childList: true, subtree: true}) }"""
    )
    page.get_by_label("PIN", exact=True).fill(server.pin.current)
    page.get_by_role("button", name="Log in", exact=True).click()
    card = page.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    expect(_notice(page)).to_have_count(0)
    _network(card).click()
    loose = page.get_by_role("menuitem", name="Loose for 15 minutes", exact=True)
    expect(loose).to_have_attribute("aria-disabled", "true")
    assert page.evaluate("window.__leaks") == 0
    assert server.snapshots.made[-1].runs == []


def test_grid_shortcuts_run_nothing_and_keep_the_marks_and_focus(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=FULL)
    card = _open(server, page, _state())
    source = server.snapshots.only
    expect(card.get_by_role("button", name="Actions for main", exact=True)).to_be_visible()
    card.focus()
    source.disconnect()
    expect(_notice(page)).to_be_visible()
    expect(card).to_be_focused()
    # Restart's letter belongs to the Lifecycle submenu: on a card it does nothing.
    page.keyboard.press("R")
    feedback = page.get_by_label("Action feedback")
    heading = page.locator('[data-repo-heading="work"]')
    heading.focus()
    expect(feedback).not_to_contain_text("Nothing was sent")
    # New container is at the root of the repository's menu.
    page.keyboard.press("n")
    expect(feedback).to_contain_text("Nothing was sent")
    expect(heading).to_be_focused()
    card.focus()
    page.keyboard.press("Space")
    bar = page.get_by_role("toolbar", name="Selected containers")
    expect(bar).to_contain_text("1")
    page.keyboard.press("ArrowRight")
    expect(page.locator('[data-container="work-next"]')).to_be_focused()
    source.reconnect()
    server.push(_state())
    expect(_notice(page)).to_have_count(0)
    expect(bar.get_by_role("button", name="Restart", exact=True)).to_be_enabled()
    source.disconnect()
    expect(bar.get_by_role("button", name="Restart", exact=True)).to_be_disabled()
    expect(bar).to_contain_text("1")
    assert source.runs == []


@pytest.mark.parametrize("opened", [pinned_in_breadcrumb, pinned_in_menu])
def test_an_embedded_card_goes_stale_in_the_open_menu(
    make_server: Callable[..., E2EServer], page: Page, opened: Callable[[Page], Any]
) -> None:
    server = open_orchestrator(page, make_server)
    source = server.snapshots.only
    popup, _row = opened(page)
    card = popup.locator('.ui-menu-card-header [data-container="work-task"]')
    expect(card).to_have_css("border-top-style", "solid")
    before = card.bounding_box()
    source.disconnect()
    expect(card).to_have_css("border-top-style", "dashed")
    assert card.bounding_box() == before
    card.get_by_role("button", name="Actions for task", exact=True).click()
    own = page.get_by_role("menu", name="Actions for task", exact=True)
    own.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    expect(page.get_by_role("menuitem", name="Restart", exact=True)).to_have_attribute(
        "aria-disabled", "true"
    )
    assert source.runs == []


@pytest.mark.parametrize("minimized", [False, True], ids=["full", "minimized"])
def test_the_reader_card_stays_in_its_place_while_the_server_is_away(
    make_server: Callable[..., E2EServer],
    page: Page,
    tmp_path: Path,
    browser_errors: BrowserErrors,
    minimized: bool,
) -> None:
    server = open_with_container(page, make_server, tmp_path)
    card = page.locator("[data-session-container-card]")
    if minimized:
        card.get_by_role("button", name="Minimize card", exact=True).click()
    frame = card.locator(".minimized" if minimized else ".card")
    expect(frame).to_have_css("border-top-style", "solid")
    before = card.bounding_box()
    _stop(server, page, browser_errors)
    expect(frame).to_have_css("border-top-style", "dashed")
    expect(_notice(page)).to_contain_text("Disconnected")
    assert card.bounding_box() == before
    server.start()
    expect(frame).to_have_css("border-top-style", "solid")
    assert card.bounding_box() == before
