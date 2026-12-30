"""The optional container card in the conversation's right gutter (#269)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.load_env import scaled
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import hold_reader_frames, open_settings
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import SESSION, open_transcript, record, wait_for_scroll_settled

CARD = "[data-session-container-card]"


def push_working(server: E2EServer, name: str) -> None:
    """The transcript's session, working in a container of this name."""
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
    server.push(snapshot_of(repo_group("work", container(name, agent_status=(summary,)))))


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
    push_working(server, "work-1")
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


def set_card_size(page: Page, label: str) -> None:
    page.locator(CARD).locator("[data-row-menu]").click()
    page.get_by_role("menuitem", name=label, exact=True).click()


def test_minimized_card_leaves_the_transcript_beside_it_clickable(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=390)
    card = page.locator(CARD)
    restore = card.get_by_role("button", name="Expand card, work-1", exact=True)
    expect(restore).to_be_visible(timeout=5000)
    # The name, the agent's state and the menu are all it shows, at one touch target's height.
    expect(restore).to_contain_text("work-1")
    expect(restore.locator('[data-state="busy"]')).to_be_visible()
    expect(card.locator("[data-row-menu]")).to_be_visible()
    long = "feat-a-very-long-branch-name-for-the-reader"
    push_working(server, long)
    page.reload()  # The page keeps the container it was opened with.
    restore = card.get_by_role("button", name=f"Expand card, {long}", exact=True)
    expect(restore).to_contain_text("-reader")
    overlay = card.bounding_box()
    assert overlay is not None and overlay["height"] < 60 and overlay["width"] <= 13 * 16
    assert page.evaluate(
        "([x, y]) => !document.elementFromPoint(x, y)?.closest('[data-session-container-card]')",
        [170, overlay["y"] + overlay["height"] / 2],
    )


def test_one_click_minimizes_and_restores_without_moving_the_text(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=900)
    card = page.locator(CARD)
    expect(card).to_be_visible()
    column = """() => {
        const {left, width} = document.querySelector('.page').getBoundingClientRect();
        return [left, width];
    }"""
    text = page.evaluate(column)
    start = card.bounding_box()
    url = page.url
    card.get_by_role("button", name="Minimize card", exact=True).click()
    expect(card).to_have_attribute("data-minimized", "true")
    assert page.evaluate(column) == text
    small = card.bounding_box()
    assert small and start
    assert abs(small["x"] + small["width"] - start["x"] - start["width"]) < 1
    # The pointer left no focus behind, so the idle card is translucent again.
    page.mouse.move(5, 400)
    expect(card).to_have_css("opacity", "0.85")
    page.reload()
    expect(card).to_have_attribute("data-minimized", "true")
    card.get_by_role("button", name="Expand card, work-1", exact=True).click()
    expect(card).not_to_have_attribute("data-minimized", "true")
    assert card.bounding_box() == start
    assert page.evaluate(column) == text
    assert page.url == url
    expect(page.get_by_role("dialog")).to_have_count(0)
    # From the keyboard the focus stays on the control that undoes the change.
    minimize = card.get_by_role("button", name="Minimize card", exact=True)
    minimize.press("Enter")
    restore = card.get_by_role("button", name="Expand card, work-1", exact=True)
    expect(restore).to_be_focused()
    page.keyboard.press("Enter")
    expect(minimize).to_be_focused()
    page.evaluate("localStorage.setItem('jailbee.sessionContainerCard', '0')")
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    expect(card).to_have_count(0)
    assert page.evaluate(column) == text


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
    set_card_size(page, "Minimize card")
    expect(card).to_have_attribute("data-minimized", "true")
    assert page.url == url
    page.reload()
    expect(card).to_have_attribute("data-minimized", "true")
    set_card_size(page, "Expand card")
    expect(card).not_to_have_attribute("data-minimized", "true")


def test_phone_and_desktop_remember_separate_preferences_even_at_full_width(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=390, content_width="full")
    card = page.locator(CARD)
    trigger = card.locator("[data-row-menu]")
    expect(card).to_have_attribute("data-minimized", "true")
    set_card_size(page, "Expand card")
    expect(trigger).to_be_focused()
    page.reload()
    expect(trigger).to_be_visible()
    expect(card).not_to_have_attribute("data-minimized", "true")
    page.set_viewport_size({"width": 720, "height": 800})
    expect(card).not_to_have_attribute("data-minimized", "true")
    set_card_size(page, "Minimize card")
    expect(trigger).to_be_focused()
    page.set_viewport_size({"width": 390, "height": 800})
    expect(card).not_to_have_attribute("data-minimized", "true")
    page.set_viewport_size({"width": 720, "height": 800})
    expect(card).to_have_attribute("data-minimized", "true")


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
    trigger.click()
    menu = page.get_by_role("menu", name=re.compile("^Actions for "))
    expect(menu).to_be_visible(timeout=5000)
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    page.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[-1].argv == ["restart", "work-1"]


@pytest.mark.parametrize("card_enabled", [True, False], ids=["minimized", "card-off"])
def test_context_chord_opens_the_reader_container_actions(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, card_enabled: bool
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=390, setting=card_enabled)
    card = page.locator(CARD)
    title_trigger = page.get_by_role("button", name="Container actions for work-1", exact=True)
    if card_enabled:
        origin = card.locator("[data-row-menu]")
        trigger = card.locator("[data-row-menu]")
        expect(title_trigger).to_have_count(0)
    else:
        origin = page.get_by_role("button", name="Jump to end", exact=True)
        trigger = title_trigger
        expect(card).to_have_count(0)
    expect(trigger).to_be_enabled()
    origin.focus()
    page.keyboard.press("Control+k")
    menu = page.get_by_role("menu", name="Actions for work-1", exact=True)
    expect(menu).to_be_visible(timeout=5000)
    lifecycle = menu.get_by_role("menuitem", name="Lifecycle", exact=True)
    lifecycle.press("Enter")
    restart = menu.get_by_role("menuitem", name="Restart", exact=True)
    expect(restart).to_be_focused()
    page.keyboard.press("Enter")
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["restart", "work-1"]]


def test_drag_snaps_and_reset_from_the_keyboard_is_local(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=900)
    card = page.locator(CARD)
    trigger = card.locator("[data-row-menu]")
    expect(trigger).to_be_visible()
    start = card.bounding_box()
    assert start
    url = page.url
    menu = page.get_by_role("menu", name=re.compile("^Actions for "))
    chooser = page.get_by_role("dialog", name="work-1 · 1 live")
    # The surface still opens the chooser after movements below the drag threshold.
    page.mouse.move(start["x"] + 6, start["y"] + 8)
    page.mouse.down()
    page.mouse.move(start["x"] + 5, start["y"] + 10)
    page.mouse.up()
    expect(chooser.get_by_role("listitem").first).to_contain_text("Current")
    page.keyboard.press("Escape")
    expect(chooser).to_have_count(0)

    page.mouse.move(start["x"] + 6, start["y"] + 8)
    page.mouse.down()
    page.mouse.move(24, start["y"] + 20, steps=8)
    page.mouse.up()
    expect(chooser).to_have_count(0)
    moved = card.bounding_box()
    assert moved and moved["x"] < 20 and abs(moved["y"] - start["y"]) < 1
    assert page.url == url
    page.set_viewport_size({"width": 390, "height": 800})
    expect(card).to_have_attribute("data-minimized", "true")
    phone = card.bounding_box()
    assert phone and 370 < phone["x"] + phone["width"] < 390
    page.set_viewport_size({"width": 900, "height": 800})
    expect(card).not_to_have_attribute("data-minimized", "true")
    assert card.bounding_box() == moved
    page.reload()
    expect(trigger).to_be_visible()
    assert card.bounding_box() == moved

    trigger.press("Enter")
    reset = menu.get_by_role("menuitem", name="Reset card position")
    expect(reset).to_be_visible()
    reset.press("Enter")
    expect(menu).to_have_count(0)
    assert card.bounding_box() == start
    assert not server.snapshots.only.runs
    page.reload()
    expect(trigger).to_be_visible()
    assert card.bounding_box() == start


@pytest.mark.parametrize("part", ["CPU", "agents", "name", "menu", "phase", "minimize"])
def test_dragging_a_part_of_the_card_moves_the_card_and_opens_nothing(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, part: str
) -> None:
    open_with_container(page, make_server, tmp_path, width=900)
    card = page.locator(CARD)
    handle = {
        "CPU": card.get_by_role("link", name=re.compile("^CPU")),
        "agents": card.get_by_role("button", name=re.compile("^claude: working")),
        "name": card.locator("[data-card-name]"),
        "menu": card.locator("[data-row-menu]"),
        "phase": card.locator("[data-status-menu]"),
        "minimize": card.get_by_role("button", name="Minimize card", exact=True),
    }[part]
    expect(handle).to_be_visible()
    start, box = card.bounding_box(), handle.bounding_box()
    assert start and box
    url = page.url
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 150, y + 100, steps=8)
    page.mouse.up()
    moved = card.bounding_box()
    assert (
        moved and abs(moved["x"] - start["x"] + 150) < 2 and abs(moved["y"] - start["y"] - 100) < 2
    )
    assert page.url == url
    expect(card).not_to_have_attribute("data-minimized", "true")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("part", ["[data-agent-pill]", "[data-row-menu]", "[data-card-name]"])
def test_a_held_touch_drag_from_a_part_moves_the_card_and_opens_nothing(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, part: str
) -> None:
    open_with_container(page, make_server, tmp_path, width=390)
    card = page.locator(CARD)
    card.get_by_role("button", name="Expand card, work-1", exact=True).tap()
    handle = card.locator(part)
    expect(handle).to_be_visible()
    start, box = card.bounding_box(), handle.bounding_box()
    assert start and box
    url = page.url
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    cdp = page.context.new_cdp_session(page)

    def touch(kind: str, *points: tuple[float, float]) -> None:
        cdp.send(
            "Input.dispatchTouchEvent",
            {"type": kind, "touchPoints": [{"x": px, "y": py} for px, py in points]},
        )

    page.clock.install()
    touch("touchStart", (x, y))
    page.clock.run_for(400)
    touch("touchMove", (x, y + 40))
    touch("touchMove", (x, y + 200))
    touch("touchEnd")
    moved = card.bounding_box()
    assert moved and abs(moved["y"] - start["y"] - 200) < 2
    page.clock.run_for(1000)
    assert page.url == url
    expect(card).not_to_have_attribute("data-minimized", "true")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(page.get_by_role("dialog")).to_have_count(0)


def test_a_session_change_during_a_drag_neither_stops_nor_opens_anything(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=900)
    card = page.locator(CARD)
    start = card.bounding_box()
    assert start
    url = page.url
    page.mouse.move(start["x"] + 6, start["y"] + 8)
    page.mouse.down()
    # The surface turns from the chooser into a link to the container under the pointer.
    server.push(snapshot_of(repo_group("work", container("work-1"))))
    expect(card.get_by_role("img", name="No live session")).to_be_visible()
    page.mouse.move(start["x"] - 144, start["y"] + 108, steps=8)
    page.mouse.up()
    moved = card.bounding_box()
    assert moved and abs(moved["x"] - start["x"] + 150) < 2
    assert abs(moved["y"] - start["y"] - 100) < 2
    assert page.url == url


def test_wheeling_over_the_minimized_card_interrupts_transcript_follow(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.emulate_media(reduced_motion="no-preference")
    server = open_with_container(page, make_server, tmp_path, width=390)
    card = page.locator(CARD)
    expect(card).to_be_visible()
    following = page.get_by_role("button", name="Jump to end", exact=True)
    expect(following).to_have_attribute("data-variant", "text")
    wait_for_scroll_settled(page)
    transcript = server.watches.open[-1].path
    card.locator("[data-row-menu]").hover()

    with hold_reader_frames(page):
        start = page.evaluate("window.scrollY")
        with transcript.open("a") as stream:
            stream.write(record(25, "assistant", "A few more lines.\n\n" * 4 + "New live output."))
        server.watches.open[-1].fire()
        expect(page.get_by_text("New live output.", exact=True)).to_be_attached()
        assert page.evaluate("window.scrollY") == start
        page.evaluate("""() => {
            window.cardWheelScroll = new Promise(resolve => {
                const signal = AbortSignal.timeout(5000);
                signal.addEventListener('abort', () => resolve(null));
                addEventListener('scroll', () => resolve(window.scrollY), {once: true, signal});
            });
        }""")
        page.mouse.wheel(0, -600)
        manual_position = page.evaluate("window.cardWheelScroll")
        assert manual_position is not None and manual_position < start
        page.clock.run_for(1000)
        assert page.evaluate("window.scrollY") == manual_position
        assert page.get_by_role(
            "button", name=re.compile("^Jump to end, following paused")
        ).is_visible()


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_minimized_card_touch_pan_then_hold_drag(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=390)
    card = page.locator(CARD)
    trigger = card.locator("[data-row-menu]")
    expect(trigger).to_be_visible()
    start = card.bounding_box()
    assert start
    grip = card.get_by_role("button", name="Expand card, work-1", exact=True)
    grip_box = grip.bounding_box()
    assert grip_box
    x = grip_box["x"] + grip_box["width"] / 2
    y = grip_box["y"] + grip_box["height"] / 2
    cdp = page.context.new_cdp_session(page)

    def touch(kind: str, *points: tuple[float, float]) -> None:
        cdp.send(
            "Input.dispatchTouchEvent",
            {
                "type": kind,
                "touchPoints": [{"x": px, "y": py} for px, py in points],
            },
        )

    page.evaluate("window.scrollTo(0, 1000)")
    wait_for_scroll_settled(page)
    scroll = page.evaluate("window.scrollY")
    touch("touchStart", (x, y))
    touch("touchMove", (x, y + 35))
    touch("touchMove", (x, y + 95))
    touch("touchEnd")
    page.wait_for_function("(before) => window.scrollY < before", arg=scroll)
    wait_for_scroll_settled(page)
    assert card.bounding_box() == start

    page.clock.install()
    page.evaluate("window.scrollTo(0, 1000)")
    wait_for_scroll_settled(page)
    scroll = page.evaluate("window.scrollY")
    touch("touchStart", (x, y))
    page.clock.run_for(400)
    touch("touchMove", (x - 30, y + 20))
    touch("touchMove", (35, 430))
    touch("touchEnd")
    moved = card.bounding_box()
    assert moved and moved["x"] < 40 and moved["y"] > 320
    assert page.evaluate("window.scrollY") == scroll
    expect(card).to_have_attribute("data-minimized", "true")
    expect(page.get_by_role("menu")).to_have_count(0)

    trigger.tap()
    reset = page.get_by_role("menuitem", name="Reset card position")
    expect(reset).to_be_visible()
    reset.tap()
    assert card.bounding_box() == start


def test_bottom_preference_returns_when_the_answer_panel_closes(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 900, "height": 640})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("Retain this draft")
    card = page.locator(CARD)
    expect(card).to_be_visible()
    composer = page.locator(".agent-composer")
    start = card.bounding_box()
    assert start
    page.mouse.move(start["x"] + 6, start["y"] + 8)
    page.mouse.down()
    page.mouse.move(start["x"] + 6, 630, steps=8)
    page.mouse.up()
    expect(field).to_have_value("Retain this draft")
    bottom = card.bounding_box()
    assert bottom and bottom["y"] > 320

    page.get_by_role("button", name=re.compile("^Back to questions")).click()
    expect(panel).to_be_visible()
    page.wait_for_function("""() => {
        const box = document.querySelector('[data-session-container-card]').getBoundingClientRect();
        return box.bottom <= document.querySelector('.agent-composer').getBoundingClientRect().top;
    }""")
    constrained = card.bounding_box()
    assert constrained and constrained["y"] < bottom["y"] - 10
    collapse = card.locator("[data-row-menu]")
    assert collapse.evaluate("""button => {
        const rect = button.getBoundingClientRect();
        const center = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
        return button.contains(center);
    }""")
    panel.get_by_role("button", name="Write message").click()
    expect(field).to_have_value("Retain this draft")
    page.wait_for_function(
        """(top) => {
        const box = document.querySelector('[data-session-container-card]').getBoundingClientRect();
        return Math.abs(box.top - top) < 1;
    }""",
        arg=bottom["y"],
    )
    footer = composer.bounding_box()
    restored = card.bounding_box()
    assert footer and restored and restored["y"] + restored["height"] < footer["y"]


def test_card_opacity_follows_interaction_and_eink(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=900)
    card = page.locator(CARD)
    expect(card).to_have_css("opacity", "0.85")
    url = page.url
    open_settings(page)
    slider = page.get_by_role("slider", name="Container card opacity")
    expect(slider).to_have_value("85")
    slider.fill("30")
    page.goto(url)
    trigger = card.locator("[data-row-menu]")
    expect(card).to_have_css("opacity", "0.3")
    card.hover()
    expect(card).to_have_css("opacity", "1")
    page.mouse.move(5, 400)
    expect(card).to_have_css("opacity", "0.3")
    trigger.focus()
    expect(card).to_have_css("opacity", "1")
    trigger.press("Enter")
    menu = page.get_by_role("menu", name=re.compile("^Actions for "))
    expect(menu).to_have_css("opacity", "1")
    expect(card).to_have_css("opacity", "1")
    page.keyboard.press("Escape")
    trigger.evaluate("button => button.blur()")
    expect(card).to_have_css("opacity", "0.3")
    page.evaluate("localStorage.setItem('jailbee.einkMode', '1')")
    page.reload()
    expect(card).to_have_css("opacity", "1")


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
    card.get_by_role("link", name=re.compile(r"^CPU ")).click()
    expect(page).to_have_url(re.compile(r"#/containers/work-1\?section=activity$"))
    expect(page.get_by_role("menu")).to_have_count(0)


def test_short_viewport_uses_title_menu_until_the_card_fits_again(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server = open_with_container(page, make_server, tmp_path, width=630, content_width="full")
    card = page.locator(CARD)
    collapse = card.locator("[data-row-menu]")
    expect(collapse).to_be_visible()
    page.get_by_role("button", name="Message agent", exact=True).click()
    field = page.get_by_role("textbox", name="Message agent")
    draft = "\n".join(f"Line {i}" for i in range(10))
    field.fill(draft)
    page.set_viewport_size({"width": 630, "height": 180})
    expect(card).not_to_be_visible()
    trigger = page.get_by_role("button", name="Container actions for work-1", exact=True)
    expect(trigger).to_be_enabled(timeout=scaled(4000))
    header_button = trigger.bounding_box()
    composer = page.locator(".agent-composer").bounding_box()
    assert (
        header_button and composer and header_button["y"] + header_button["height"] <= composer["y"]
    )
    trigger.click()
    expect(page.get_by_role("menu", name="Actions for work-1", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 630, "height": 800})
    expect(trigger).to_have_count(0)
    expect(collapse).to_be_visible()
    expect(field).to_have_value(draft)
    assert not server.snapshots.only.runs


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
    collapse = card.locator("[data-row-menu]")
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
    set_card_size(page, "Minimize card")
    set_card_size(page, "Expand card")
    expect(field).to_have_value(draft)
    expect(follow).to_have_attribute("aria-label", follow_label or "")
    assert page.evaluate("window.scrollY") == before
