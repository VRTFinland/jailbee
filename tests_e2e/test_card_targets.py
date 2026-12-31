"""The shared card target in a real browser: hit areas, clipping, focus and touch."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import gallery_group, show_container_cards, wait_for_scroll_settled
from tests_e2e.server import E2EServer


def _sample(page: Page, theme: str = "Light", profile: str = "normal") -> Locator:
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
    )
    sample = gallery_group(panel, "Card targets").locator(".card-target-sample")
    sample.scroll_into_view_if_needed()
    return sample


def _assert_inside_viewport(page: Page, tip: Locator) -> None:
    box, viewport = tip.bounding_box(), page.viewport_size
    assert box is not None and viewport is not None
    assert box["x"] >= 0 and box["y"] >= 0
    assert box["x"] + box["width"] <= viewport["width"]
    assert box["y"] + box["height"] <= viewport["height"]


def test_whole_cells_are_targets_and_nothing_moves(logged_in: Page) -> None:
    page = logged_in
    sample = _sample(page)
    boxes = """el => [...el.querySelectorAll('[data-card-target]')]
        .map(target => target.getBoundingClientRect().toJSON())"""
    before = sample.evaluate(boxes)
    assert len(before) == 6
    # The middle of every edge, two pixels in, reaches the cell (the card rounds its corners).
    assert sample.evaluate(
        """el => [...el.querySelectorAll('[data-card-target]')].every(target => {
            const r = target.getBoundingClientRect();
            const x = r.left + r.width / 2, y = r.top + r.height / 2;
            return [[r.left + 2, y], [r.right - 2, y], [x, r.top + 2], [x, r.bottom - 2], [x, y]]
                .every(([x, y]) =>
                    target.contains(document.elementFromPoint(x, y)));
        })"""
    )
    # Adjacent cells share an edge: there is no dead strip between them.
    assert abs(before[0]["right"] - before[1]["left"]) < 0.5
    assert abs(before[0]["bottom"] - before[3]["top"]) < 0.5
    target = sample.get_by_role("button", name="Conversation", exact=True)
    target.hover()
    expect(target).not_to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(sample).to_have_css("outline-style", "solid")
    assert sample.evaluate(boxes) == before
    tip = page.get_by_role("tooltip")
    expect(tip).to_contain_text("waiting for 14 min")
    _assert_inside_viewport(page, tip)
    # Moving to the next cell replaces the hint.
    sample.get_by_role("img", name="Children", exact=True).hover()
    expect(tip).to_contain_text("2 active of 5")
    expect(tip).to_have_count(1)


@pytest.mark.parametrize("theme,profile", [("Dark", "e-ink"), ("E-ink", "normal")])
def test_a_preview_keeps_its_theme_and_stays_in_a_narrow_viewport(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 340, "height": 420})
    sample = _sample(page, theme, profile)
    target = sample.get_by_role("button", name="CPU", exact=True)
    for block in ("start", "end"):
        page.mouse.move(0, 0)
        target.evaluate("(el, block) => el.scrollIntoView({block})", block)
        target.hover()
        tip = page.get_by_role("tooltip")
        expect(tip.locator("figure")).to_be_visible()
        expect(tip).to_have_attribute("data-theme", "eink" if theme == "E-ink" else "dark")
        expect(tip).to_have_attribute("data-profile", "eink" if profile == "e-ink" else "normal")
        _assert_inside_viewport(page, tip)


def test_keyboard_focus_inspects_even_when_it_scrolls_the_target_into_view(
    logged_in: Page,
) -> None:
    page = logged_in
    sample = _sample(page)
    first = sample.get_by_role("link", name="Open billing-session-refresh-api", exact=True)
    first.focus()
    page.mouse.wheel(0, 2500)
    expect(first).not_to_be_in_viewport()
    page.keyboard.press("Tab")
    target = sample.get_by_role("button", name="Conversation", exact=True)
    expect(target).to_be_focused()
    expect(target).to_be_in_viewport()
    page.wait_for_timeout(300)  # timing-policy: Outlast the scroll that focus itself causes.
    expect(target).to_have_accessible_description("Claude · waiting for 14 min Open the transcript")
    expect(page.get_by_role("tooltip")).to_be_visible()
    expect(target).to_have_css("outline-style", "solid")
    expect(target).to_have_css("outline-color", "rgb(128, 80, 0)")

    page.keyboard.press("Tab")
    mounts = sample.get_by_role("button", name="Mounts", exact=True)
    expect(mounts).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Mount actions")).to_be_visible()
    expect(page.get_by_role("tooltip")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(mounts).to_be_focused()
    expect(page.get_by_role("tooltip")).to_have_count(0)


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("theme", ["Light", "E-ink"])
def test_a_tapped_cell_keeps_no_hover_outline(logged_in: Page, theme: str) -> None:
    target = _sample(logged_in, theme).get_by_role("button", name="Conversation", exact=True)
    # Touch leaves :hover on the last tapped element.
    target.hover()
    assert target.evaluate("el => el.matches(':hover')")
    expect(target).to_have_css("outline-style", "none")


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_a_touch_long_press_inspects_and_a_tap_activates(logged_in: Page) -> None:
    page = logged_in
    sample = _sample(page)
    # Drawing the whole Gallery under touch emulation can hold back the press timer.
    sample.evaluate("""el => {
        for (const other of document.querySelectorAll('[data-group], [role="region"], section'))
            if (!other.contains(el) && !el.contains(other)) other.style.display = 'none';
    }""")
    target = sample.get_by_role("button", name="Mounts", exact=True)
    box = target.bounding_box()
    assert box is not None
    point = {"x": box["x"] + 8, "y": box["y"] + 8}
    session = page.context.new_cdp_session(page)
    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    tip = page.get_by_role("tooltip")
    expect(tip).to_contain_text("docker, 14 min left")
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(200)  # timing-policy: Leave time for a wrong activation.
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(tip).to_be_visible()
    page.touchscreen.tap(point["x"], point["y"])
    expect(page.get_by_role("menu", name="Mount actions")).to_be_visible()
    expect(tip).to_have_count(0)


def _busy_card(server: E2EServer, page: Page) -> Locator:
    sessions = tuple(
        SessionMark(
            state, START - timedelta(minutes=age), f"{age}" * 8 + "-1111-4111-8111-" + "1" * 12
        )
        for state, age in (("waiting", 6), ("busy", 2))
    )
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container(
                    "work-main",
                    "work",
                    cpu_percent=42.0,
                    memory_usage=200 * 1048576,
                    agent_status=(
                        AgentSummary("claude", "waiting", START, None, 2, sessions=sessions),
                    ),
                ),
            )
        )
    )
    show_container_cards(page)
    card = page.locator('[data-container="work-main"]')
    expect(card.get_by_role("button", name="Actions for main", exact=True)).to_be_visible()
    return card


CELLS = "[data-card-target]"


def test_a_real_card_has_no_dead_cells_and_lights_only_the_active_one(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    card = _busy_card(server, page)
    boxes = f"""el => [...el.querySelectorAll('{CELLS}')]
        .map(target => target.getBoundingClientRect().toJSON())"""
    before = card.evaluate(boxes)
    assert len(before) >= 10
    # Every header cell is as tall as the header itself.
    heights = card.locator(".card-header").evaluate(
        f"""el => [...el.querySelectorAll('{CELLS}')]
            .map(cell => el.getBoundingClientRect().height - cell.getBoundingClientRect().height)"""
    )
    assert heights == pytest.approx([0] * len(heights), abs=0.1)
    # Two pixels inside every edge, the cell itself takes the pointer.
    misses = card.evaluate(
        f"""el => [...el.querySelectorAll('{CELLS}')].filter(target => {{
            const r = target.getBoundingClientRect();
            const x = r.left + r.width / 2, y = r.top + r.height / 2;
            return ![[r.left + 2, y], [r.right - 2, y], [x, r.top + 2], [x, r.bottom - 2]]
                .every(([x, y]) => target.contains(document.elementFromPoint(x, y)));
        }}).map(target => target.getAttribute('aria-label'))"""
    )
    assert misses == []
    # Between the cells the card's own surface takes the pointer: nowhere is dead.
    stray = card.evaluate(
        """el => {
            const r = el.getBoundingClientRect(), stray = [];
            for (let x = r.left + 16; x < r.right - 16; x += 7)
                for (let y = r.top + 4; y < r.bottom - 4; y += 5) {
                    const hit = document.elementFromPoint(x, y);
                    if (!hit?.closest('[data-card-target], .list-row-link')) stray.push([x, y]);
                }
            return stray;
        }"""
    )
    assert stray == []
    cpu = card.get_by_role("link", name=re.compile("^CPU"))
    memory = card.get_by_role("link", name=re.compile("^Memory"))
    name = card.get_by_role("link", name="main", exact=True)
    clear = "rgba(0, 0, 0, 0)"
    cpu.hover()
    expect(cpu).not_to_have_css("background-color", clear)
    expect(card).to_have_css("outline-style", "solid")
    memory.hover()
    expect(memory).not_to_have_css("background-color", clear)
    expect(cpu).to_have_css("background-color", clear)
    name.hover()
    expect(name).to_have_css("text-decoration-line", "underline")
    expect(memory).to_have_css("background-color", clear)
    assert card.evaluate(boxes) == before


def test_the_card_body_explains_nothing_and_opens_the_session_chooser(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    card = _busy_card(server, page)
    box = card.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] - 14, box["y"] + box["height"] - 8)
    page.wait_for_timeout(900)  # timing-policy: Longer than any inspection delay.
    expect(page.get_by_role("tooltip")).to_have_count(0)
    page.mouse.down()
    page.mouse.up()
    expect(page.get_by_role("dialog", name="main · 2 live")).to_be_visible()


def test_keyboard_reaches_every_part_and_escape_returns_to_it(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    card = _busy_card(server, page)
    names = card.evaluate(
        f"el => [...el.querySelectorAll('{CELLS}')].map(cell => cell.getAttribute('aria-label'))"
    )
    first = card.locator(CELLS).first
    first.focus()
    seen = []
    for _ in names:
        seen.append(page.evaluate("document.activeElement.getAttribute('aria-label')"))
        page.keyboard.press("Tab")
    assert seen == names
    exact = card.get_by_role("button", name="Actions for main", exact=True)
    exact.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Actions for main")).to_be_visible()
    expect(page.get_by_role("tooltip")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(exact).to_be_focused()


@pytest.mark.browser_context_args(
    has_touch=True, is_mobile=True, viewport={"width": 390, "height": 500}
)
def test_touch_on_a_real_card_inspects_scrolls_or_opens_but_only_one_of_them(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    card = _busy_card(server, page)
    page.evaluate("document.body.style.paddingBottom = '1500px'")
    cpu = card.get_by_role("link", name=re.compile("^CPU"))
    box = cpu.bounding_box()
    assert box is not None and box["height"] >= 40
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    session = page.context.new_cdp_session(page)

    def touch(kind: str, *points: dict[str, float]) -> None:
        session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": list(points)})

    url = page.url
    touch("touchStart", {"x": x, "y": y})
    preview = page.locator('[data-metric-popover="cpu"]')
    expect(preview).to_be_visible()
    _assert_inside_viewport(page, page.get_by_role("tooltip"))
    touch("touchEnd")
    page.wait_for_timeout(200)  # timing-policy: Observe that the release opens nothing.
    assert page.url == url
    expect(page.get_by_role("toolbar", name="Selected containers")).to_have_count(0)

    touch("touchStart", {"x": x, "y": y})
    for step in range(1, 9):
        touch("touchMove", {"x": x, "y": y - 15 * step})
    touch("touchEnd")
    page.wait_for_function("window.scrollY > 0")
    expect(preview).to_have_count(0)
    assert page.url == url

    wait_for_scroll_settled(page)
    cpu.tap()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main?section=activity")
