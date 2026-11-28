"""Quick settings at the browser boundary, including short e-ink menu pages."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import (
    open_quick_settings,
    open_settings_overlay,
)
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript, record


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_floating_trigger_has_opaque_surface_and_panel_tracks_its_target_size(
    logged_in: Page, theme: str
) -> None:
    page = logged_in
    page.evaluate(
        """theme => {
        localStorage.setItem('jailbee.showTitleBar', '0');
        localStorage.setItem('jailbee.theme', theme);
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""",
        theme,
    )
    page.reload()
    trigger = page.get_by_role("button", name="Quick settings", exact=True)
    expect(trigger).to_be_visible()
    assert trigger.evaluate("el => getComputedStyle(el).backgroundColor") not in {
        "transparent",
        "rgba(0, 0, 0, 0)",
    }
    if theme == "eink":
        expect(trigger).to_have_css("background-color", "rgb(255, 255, 255)")
        expect(trigger).to_have_css("border-top-color", "rgb(0, 0, 0)")
        expect(trigger).to_have_css("border-top-style", "solid")
        expect(trigger).to_have_css("border-top-width", "1px")
    # The popover follows the primitive's actual hit-target token, even when enlarged.
    page.evaluate("document.documentElement.style.setProperty('--md-target-min', '64px')")
    trigger.click()
    panel = page.get_by_role("dialog", name="Quick settings")
    expect(panel).to_be_visible()
    # The open modal deliberately hides its trigger from the accessibility tree.
    button_box = page.get_by_role(
        "button", name="Quick settings", exact=True, include_hidden=True
    ).bounding_box()
    panel_box = panel.bounding_box()
    assert button_box and panel_box
    assert button_box["height"] == 64
    assert 0 <= panel_box["y"] - (button_box["y"] + button_box["height"]) <= 8


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_menu_is_at_right_edge_and_does_not_overlap_title(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 600})
    icon = page.get_by_role("button", name="Quick settings", exact=True)
    heading = page.get_by_role("heading", name="JailBee", exact=True)
    expect(icon).to_be_visible()
    icon_box = icon.bounding_box()
    heading_box = heading.bounding_box()
    assert icon_box is not None and heading_box is not None
    assert icon_box["x"] + icon_box["width"] <= width
    assert heading_box["x"] + heading_box["width"] <= icon_box["x"]
    bar_box = page.locator(".title-bar").bounding_box()
    assert bar_box is not None
    assert bar_box["height"] <= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    panel_box = panel.bounding_box()
    assert panel_box is not None
    assert abs(panel_box["x"] + panel_box["width"] - icon_box["x"] - icon_box["width"]) < 1
    assert panel_box["x"] + panel_box["width"] <= width


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_lean_menu_fits_and_preserves_filters(logged_in: Page, profile: str) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 320})
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    assert panel.evaluate("""el => el.getBoundingClientRect().bottom <=
        document.querySelector('.bottom-guard').getBoundingClientRect().top + 1""")
    for name in ("Log out", "Theme: Auto", "Increase body font size"):
        expect(panel.get_by_role("button", name=name, exact=True)).to_have_count(0)
    if profile == "normal":
        expect(panel.get_by_role("button", name="Next settings page")).to_be_hidden()
        assert panel.evaluate("el => el.scrollHeight > el.clientHeight")
        panel.get_by_role("button", name="Settings", exact=True).scroll_into_view_if_needed()
    else:
        next_page = panel.get_by_role("button", name="Next settings page")
        expect(next_page).to_be_visible()
        while next_page.is_visible() and next_page.is_enabled():
            next_page.click()
        expect(panel.get_by_role("button", name="Settings", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    open_settings_overlay(page)
    expect(page.get_by_role("slider", name="Body:")).to_be_visible()
    expect(page.get_by_role("switch", name="Show thinking")).to_be_visible()


def test_recent_session_navigates_to_live_transcript(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = open_transcript(page, make_server, tmp_path)
    other = "44444444-4444-4444-8444-444444444444"
    title = "A second live transcript"
    reply = "A reply in the second session."
    transcript.with_name(f"{other}.jsonl").write_text(
        (record(0, "user", title) + record(1, "assistant", reply)).replace(SESSION, other)
    )
    summary = AgentSummary(
        "claude",
        "waiting",
        None,
        None,
        2,
        session_ids=(SESSION, other),
        sessions=(
            SessionMark("idle", session_id=SESSION),
            SessionMark("waiting", session_id=other),
        ),
    )
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    expect(panel.get_by_text("1 waiting")).to_be_visible()
    row = panel.get_by_role("button", name="claude work-1 · waiting for you")
    expect(row).to_be_visible()
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container(
                    "work-1",
                    agent_status=(
                        AgentSummary(
                            "claude",
                            "idle",
                            None,
                            None,
                            1,
                            session_ids=(SESSION,),
                            sessions=(SessionMark("idle", session_id=SESSION),),
                        ),
                    ),
                ),
            ),
            seq=2,
        )
    )
    expect(row).to_have_count(0)
    server.push(
        snapshot_of(repo_group("work", container("work-1", agent_status=(summary,))), seq=3)
    )
    expect(row).to_be_visible()
    row.click()
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions/claude/{other}")
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    expect(page.get_by_text(reply, exact=True)).to_be_visible()


@pytest.mark.parametrize("public_page", ["login", "setup"])
def test_public_page_content_has_no_quick_settings_overlap(
    page: Page, make_server: Callable[..., E2EServer], public_page: str
) -> None:
    server = make_server(setup=public_page == "setup")
    page.set_viewport_size({"width": 320, "height": 320})
    page.add_init_script(
        "localStorage.setItem('jailbee.bodyFontSize', '24'); "
        "localStorage.setItem('jailbee.displayProfile', 'eink')"
    )
    page.goto(f"{server.url}/#/{public_page}")
    # Simulate a larger touch target and verify that content tracks its actual size.
    page.evaluate("""() => {
        document.documentElement.style.setProperty('--quick-trigger-size', '6rem');
    }""")
    heading = "JailBee" if public_page == "login" else "Register a security key"
    expect(page.get_by_role("heading", name=heading)).to_be_visible()
    expect(page.locator("main input").first).to_be_visible()
    page.evaluate("window.scrollTo(0, 0)")

    expect(page.locator(".quick-trigger")).to_have_count(0)
    overlaps = page.evaluate("""() => {
        const trigger = document.querySelector('.quick-trigger');
        if (!trigger) return false;
        const icon = trigger.getBoundingClientRect();
        return [...document.querySelectorAll('main h1, main input, main button')].some(element => {
            const rect = element.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0
                && icon.left < rect.right && icon.right > rect.left
                && icon.top < rect.bottom && icon.bottom > rect.top;
        });
    }""")
    assert not overlaps


def test_escape_on_trigger_closes_open_menu(logged_in: Page) -> None:
    page = logged_in
    open_quick_settings(page)
    icon = page.get_by_role("button", name="Quick settings", exact=True, include_hidden=True)
    icon.focus()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog", name="Quick settings")).to_have_count(0)
    expect(icon).to_be_focused()
