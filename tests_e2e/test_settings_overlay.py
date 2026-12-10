"""Settings preserve the live reader beneath a responsive overlay.

History (Back, Forward, one step to close) and focus return after the title
bar is toggled are App.test.ts cases.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, WebSocketRoute, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import open_settings_overlay
from tests_e2e.server import E2EServer
from tests_e2e.test_reading_position import assert_at_transcript_end
from tests_e2e.test_session_reading import (
    SESSION,
    TITLE,
    open_transcript,
    record,
    wait_for_scroll_settled,
)


def test_hide_unavailable_filters_all_menu_kinds(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    def intercept(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        route.on_message(upstream.send)

        def forward(message: str | bytes) -> None:
            data = json.loads(message)
            if data.get("type") == "action_menus":

                def entries(kind: str) -> list[dict[str, object]]:
                    return [
                        {
                            "id": f"{kind}-hidden",
                            "label": f"{kind} unavailable",
                            "section": "Hidden",
                            "danger": False,
                            "disabled": True,
                            "reason": "Unavailable here",
                        },
                        {
                            "id": f"{kind}-visible",
                            "label": f"{kind} available",
                            "section": "Visible",
                            "danger": False,
                        },
                        {
                            "id": f"{kind}-settings",
                            "label": "Settings",
                            "view": "settings",
                            "section": "Visible",
                            "danger": False,
                        },
                    ]

                data.update(
                    containers={"work-main": entries("Container")},
                    repositories={"work": entries("Repository")},
                    global_actions=entries("Global"),
                    sessions={"work-main": entries("Reader"), "repo:work": entries("Reader")},
                    own_sessions={"work-main": entries("Reader"), "repo:work": entries("Reader")},
                    sections=[
                        {"path": "Hidden", "label": "Hidden group", "kind": "group"},
                        {"path": "Visible", "label": "Visible group", "kind": "group"},
                    ],
                )
                message = json.dumps(data)
            route.send(message)

        upstream.on_message(forward)
        upstream.on_close(lambda code, reason: route.close(code=code, reason=reason))

    page.route_web_socket("**/api/ws", intercept)
    server, _ = open_transcript(page, make_server, tmp_path)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))

    def check(kind: str, enabled: bool, *, breadcrumb: bool = False) -> None:
        if breadcrumb:
            popup = page.get_by_role("dialog", name="main", exact=True)
        elif kind in ("Container", "Repository"):
            popup = page.get_by_role("menu")
        elif kind == "Global":
            popup = page.get_by_role("dialog", name="JailBee")
        else:
            popup = page.get_by_role(
                "dialog",
                name=TITLE,
            )
        expect(popup.get_by_text(f"{kind} available", exact=True)).to_be_visible()
        expect(popup.get_by_text(f"{kind} unavailable", exact=True)).to_have_count(
            0 if enabled else 1
        )
        expect(popup.get_by_text("Hidden group", exact=True)).to_have_count(0 if enabled else 1)
        if not enabled:
            unavailable = popup.get_by_role(
                "menuitem" if kind in ("Container", "Repository") and not breadcrumb else "button",
                name=f"{kind} unavailable",
                exact=True,
            )
            available = popup.get_by_role(
                "menuitem" if kind in ("Container", "Repository") and not breadcrumb else "button",
                name=f"{kind} available",
                exact=True,
            )
            available.focus()
            page.keyboard.press("ArrowUp")
            expect(unavailable).to_be_focused()
            expect(unavailable).to_have_accessible_description("Unavailable here")
            page.keyboard.press("Enter")
            expect(page.locator('.toast[data-kind="info"]')).to_contain_text("Unavailable here")
            expect(page.locator('.toast[data-kind="info"]')).to_be_visible()
            expect(popup).to_be_visible()
        page.keyboard.press("Escape")

    for enabled in (False, True):
        page.goto(f"{server.url}/#/")
        page.get_by_role("button", name="Quick settings", exact=True).click()
        quick = page.get_by_role("dialog", name="Quick settings")
        expect(quick.get_by_text("Global available", exact=True)).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_role("button", name="JailBee", exact=True).click()
        check("Global", enabled)
        page.get_by_role("button", name="Actions for repository work", exact=True).click()
        check("Repository", enabled)
        page.get_by_role("button", name="Actions for main", exact=True).click()
        check("Container", enabled)
        page.goto(f"{server.url}/#/containers/work-main")
        page.keyboard.press("Control+k")
        quick = page.get_by_role("dialog", name="Quick settings")
        expect(quick.get_by_text("Container available", exact=True)).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_role("heading", name="main").get_by_role("button", name="main").click()
        # The container breadcrumb menu holds no action rows; they live behind the card's menu.
        container_popup = page.get_by_role("dialog", name="main", exact=True)
        expect(container_popup).to_be_visible()
        expect(container_popup.get_by_text("Container available", exact=True)).to_have_count(0)
        page.keyboard.press("Escape")
        page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
        page.keyboard.press("Control+k")
        quick = page.get_by_role("dialog", name="Quick settings")
        expect(quick.get_by_text("Reader available", exact=True)).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_role(
            "heading",
            name=TITLE,
        ).get_by_role(
            "button",
            name=TITLE,
        ).click()
        check("Reader", enabled)
        if not enabled:
            open_settings_overlay(page)
            page.get_by_role("switch", name="Hide unavailable menu items").click()
            page.get_by_role("button", name="Close settings").click()


def test_hide_unavailable_setting_persists(logged_in: Page) -> None:
    page = logged_in
    open_settings_overlay(page)
    toggle = page.get_by_role("switch", name="Hide unavailable menu items")
    expect(toggle).not_to_be_checked()
    toggle.click()
    expect(toggle).to_be_checked()
    page.reload()
    open_settings_overlay(page)
    expect(page.get_by_role("switch", name="Hide unavailable menu items")).to_be_checked()


@pytest.mark.parametrize("scale", [80, 120])
@pytest.mark.parametrize("placement", ["drawer", "sheet"])
def test_phone_drawer_respects_physical_safe_area(
    logged_in: Page, scale: int, placement: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 800})
    page.evaluate("scale => localStorage.setItem('jailbee.interfaceScale', String(scale))", scale)
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    page.context.new_cdp_session(page).send(
        "Emulation.setSafeAreaInsetsOverride", {"insets": {"bottom": 34}}
    )
    page.get_by_role("button", name=f"Open resizable {placement}", exact=True).first.click()
    dialog = page.get_by_role("dialog", name=f"Resizable {placement}", exact=True)
    for mode in ("normal", "maximized", "minimized"):
        if mode == "maximized":
            dialog.get_by_role("button", name="Maximize dialog").click()
        elif mode == "minimized":
            dialog.get_by_role("button", name="Minimize dialog").click()
        page.wait_for_function(
            "el => el.getAnimations().every(a => a.playState !== 'running')",
            arg=dialog.element_handle(),
        )
        assert dialog.evaluate("el => el.getBoundingClientRect().bottom") <= 766.5


def test_settings_drawer_reaches_viewport_bottom_on_dashboard(logged_in: Page) -> None:
    logged_in.set_viewport_size({"width": 1280, "height": 800})
    open_settings_overlay(logged_in)
    dialog = logged_in.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog).to_be_visible()
    logged_in.wait_for_function(
        "() => document.querySelector('[role=dialog][aria-label=Settings]')"
        ".getAnimations().length === 0"
    )
    assert dialog.evaluate("e => e.getBoundingClientRect().bottom") == 800


def test_settings_drawer_reaches_bottom_on_container(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    server, _ = open_transcript(page, make_server, tmp_path)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.goto(f"{server.url}/#/containers/work-main")
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('[role=dialog][aria-label=Settings]')"
        ".getAnimations().length === 0"
    )
    assert abs(dialog.evaluate("e => e.getBoundingClientRect().bottom") - 800) <= 1


def test_settings_scrim_covers_title_bar_trigger_even_if_later_in_dom(
    logged_in: Page,
) -> None:
    page = logged_in
    open_settings_overlay(page)
    trigger = page.get_by_role("button", name="Quick settings", exact=True, include_hidden=True)
    page.evaluate("""() => {
        const floating = document.querySelector('.quick-settings');
        floating.style.pointerEvents = 'auto';
        document.body.append(floating);
    }""")
    assert trigger.evaluate("""el => {
        const trigger = el.getBoundingClientRect();
        const x = trigger.x + trigger.width / 2;
        const y = trigger.y + trigger.height / 2;
        const top = document.elementFromPoint(x, y);
        return !el.contains(top);
    }""")


def test_settings_keeps_active_follow_at_the_live_end(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = open_transcript(page, make_server, tmp_path)
    page.keyboard.press("j")
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="End", exact=True
    ).click()
    assert_at_transcript_end(page)
    open_settings_overlay(page)
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Live follow while settings are open.\n\n" * 40))
    server.watches.open[-1].fire()
    expect(
        page.get_by_text("Live follow while settings are open.", exact=True).first
    ).to_be_attached()
    assert_at_transcript_end(page)
    page.get_by_role("button", name="Close settings").click()
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_have_count(0)
    assert_at_transcript_end(page)


@pytest.mark.parametrize("width", [390, 1280])
def test_settings_preserves_reader_and_live_updates(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    # Interrupt the initial end jump with reader input, not a scrollTo that can
    # still be classified as part of the programmatic jump's settling frames.
    assert_at_transcript_end(page)
    page.mouse.wheel(0, -1500)
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_have_attribute("data-variant", "tonal")
    wait_for_scroll_settled(page)
    position = page.evaluate("window.scrollY")
    assert position > 0
    url = page.url
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    box = dialog.bounding_box()
    assert box is not None
    # The drawer supplies the inset; the embedded settings body adds none.
    expect(dialog.locator(".settings-panel")).to_have_css("padding", "0px")
    if width == 390:
        assert box["y"] > 0 and box["width"] == width
    else:
        assert box["y"] == 0 and box["x"] > 0
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Overlay live update"))
    server.watches.open[0].fire()
    expect(page.locator(".entry").get_by_text("Overlay live update")).to_be_attached()
    page.go_back()
    expect(dialog).to_have_count(0)
    assert page.url == url
    assert page.evaluate("window.scrollY") == position
    expect(page.get_by_role("button", name="Quick settings", exact=True)).to_be_focused()
    expect(
        page.get_by_role("button", name="Jump to end, following paused, 1 new message", exact=True)
    ).to_be_visible()
    open_settings_overlay(page)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert page.evaluate("window.scrollY") == position
    open_settings_overlay(page)
    page.get_by_role("button", name="Close settings").click()
    expect(dialog).to_have_count(0)
    assert page.evaluate("window.scrollY") == position


def test_eink_overlay_has_no_tint_or_motion(logged_in: Page) -> None:
    page = logged_in
    # Hairlines are unscaled CSS pixels; the scale has its own suite.
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.reload()
    page.set_viewport_size({"width": 1280, "height": 800})
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog).to_have_css("border-top-color", "rgb(216, 207, 189)")
    page.get_by_role("switch", name="E-ink mode", exact=True).check()
    expect(dialog).to_have_css("border-top-width", "1px")
    expect(dialog).to_have_css("border-top-style", "solid")
    expect(page.locator(".ui-dialog-scrim")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_have_css(
        "transition-duration", "0s"
    )
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_have_css(
        "box-shadow", "none"
    )
