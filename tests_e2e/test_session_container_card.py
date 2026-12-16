"""The optional container card in the conversation's right gutter (#269)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript, wait_for_scroll_settled

CARD = "[data-session-container-card]"


def open_with_container(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    *,
    width: int = 1800,
    setting: bool | None = None,
    content_width: str | None = None,
) -> E2EServer:
    page.set_viewport_size({"width": width, "height": 800})

    def with_actions(**kwargs: object) -> E2EServer:
        return make_server(
            action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")), **kwargs
        )

    server, _ = open_transcript(page, with_actions, tmp_path)
    since = server.deps.clock()
    summary = AgentSummary(
        "claude",
        "busy",
        since,
        None,
        1,
        session_ids=(SESSION,),
        sessions=(SessionMark("busy", since=since, session_id=SESSION),),
    )
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    page.evaluate(
        """([on, cw]) => {
            if (on !== null) localStorage.setItem('jailbee.sessionContainerCard', on ? '1' : '0');
            if (cw) localStorage.setItem('jailbee.contentWidth', cw);
        }""",
        [setting, content_width],
    )
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    return server


def test_minimized_card_leaves_the_transcript_beside_it_clickable(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=390)
    card = page.locator(CARD)
    restore = card.get_by_role("button", name="Restore container card", exact=False)
    expect(restore).to_be_visible(timeout=5000)
    box = restore.bounding_box()
    assert box is not None
    overlay = card.bounding_box()
    assert overlay is not None
    assert overlay["width"] < 3 * box["width"]
    assert page.evaluate(
        "([x, y]) => !document.elementFromPoint(x, y)?.closest('[data-session-container-card]')",
        [195, box["y"] + box["height"] / 2],
    )


def test_card_stays_at_the_top_right_when_the_transcript_scrolls(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path)
    card = page.locator(CARD)
    expect(card).to_be_visible()
    box = card.bounding_box()
    page_box = page.locator(".page").bounding_box()
    assert box and page_box
    assert box["x"] >= page_box["x"] + page_box["width"] - 1
    assert box["x"] + box["width"] <= 1800
    top = box["y"]
    page.evaluate("window.scrollTo(0, 1500)")
    wait_for_scroll_settled(page)
    moved = card.bounding_box()
    assert moved and abs(moved["y"] - top) < 2
    expect(card).to_be_visible()
    url = page.url
    card.get_by_role("button", name="Collapse container card").click()
    expect(card.get_by_role("button", name="Restore container card", exact=False)).to_be_visible()
    assert page.url == url
    page.reload()
    expect(card.get_by_role("button", name="Restore container card", exact=False)).to_be_visible()
    card.get_by_role("button", name="Restore container card", exact=False).click()
    expect(card.get_by_role("button", name="Collapse container card")).to_be_visible()


def test_phone_and_desktop_remember_separate_preferences_even_at_full_width(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=390, content_width="full")
    card = page.locator(CARD)
    restore = card.get_by_role("button", name=re.compile(r"^Restore container card: .+, running$"))
    collapse = card.get_by_role("button", name="Collapse container card")
    expect(restore).to_be_visible()
    restore.click()
    expect(collapse).to_be_focused()
    page.reload()
    expect(collapse).to_be_visible()
    page.set_viewport_size({"width": 720, "height": 800})
    expect(collapse).to_be_visible()
    collapse.click()
    expect(restore).to_be_focused()
    page.set_viewport_size({"width": 390, "height": 800})
    expect(collapse).to_be_visible()
    page.set_viewport_size({"width": 720, "height": 800})
    expect(restore).to_be_visible()


@pytest.mark.parametrize("expanded", [True, False])
def test_card_menu_executes_for_the_current_container(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, expanded: bool
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=720 if expanded else 390)
    card = page.locator(CARD)
    trigger = card.locator("[data-row-menu]")
    expect(trigger).to_be_visible()
    expect(
        page.locator("header").get_by_role("button", name=re.compile("^Container actions"))
    ).to_have_count(0)
    if expanded:
        # Activate non-interactive space on the card, not the title or menu button.
        card.click(position={"x": 20, "y": 8})
    else:
        trigger.click()
    menu = page.get_by_role("menu", name=re.compile("^Actions for "))
    expect(menu).to_be_visible(timeout=5000)
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    page.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[-1].argv == ["restart", "work-1"]


def test_opt_out_keeps_title_actions_and_removing_the_container_closes_them(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server = open_with_container(page, make_server, tmp_path, setting=False)
    title_trigger = page.locator("header").get_by_role(
        "button", name=re.compile("^Container actions for ")
    )
    expect(title_trigger).to_be_enabled()
    expect(page.locator(CARD)).to_have_count(0)
    title_trigger.click()
    menu = page.get_by_role("menu", name=re.compile("^Actions for "))
    expect(menu).to_be_visible()
    server.push(snapshot_of(repo_group("work", container("work-other"))))
    expect(menu).to_have_count(0)
    expect(title_trigger).to_have_count(0)
    assert not server.snapshots.only.runs


def test_inner_resource_link_navigates_without_opening_the_card_menu(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=720)
    card = page.locator(CARD)
    card.get_by_role("link", name=re.compile(r"^CPU .+Open resource history")).click()
    expect(page).to_have_url(re.compile(r"#/containers/work-1\?section=activity$"))
    expect(page.get_by_role("menu")).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_card_stays_clear_of_growing_composer_without_changing_the_reader(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, profile: str
) -> None:
    open_with_container(page, make_server, tmp_path, width=630, content_width="full")
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    page.set_viewport_size({"width": 630, "height": 320})
    edit = page.get_by_role("button", name="Message agent", exact=True)
    edit.click()
    field = page.get_by_role("textbox", name="Message agent")
    draft = "\n".join(f"Line {i}" for i in range(10))
    field.fill(draft)
    card = page.locator(CARD)
    collapse = card.get_by_role("button", name="Collapse container card")
    expect(collapse).to_be_visible()
    wait_for_scroll_settled(page)
    box = card.bounding_box()
    composer = page.locator(".agent-composer").bounding_box()
    header = page.locator(".title-bar").bounding_box()
    assert box and composer and header
    assert box["y"] >= header["y"] + header["height"]
    assert box["y"] + box["height"] <= composer["y"]
    before = page.evaluate("window.scrollY")
    follow = page.get_by_role("button", name=re.compile("^Jump to end")).first
    follow_label = follow.get_attribute("aria-label")
    collapse.click()
    card.get_by_role("button", name="Restore container card", exact=False).click()
    expect(field).to_have_value(draft)
    expect(follow).to_have_attribute("aria-label", follow_label or "")
    assert page.evaluate("window.scrollY") == before
