"""The web front page chooses a layout from the viewport until the user overrides it."""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteMountRoot, RemoteWebConfig
from jailbee.git_status import GitStatus
from tests.load_env import scaled
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.fixture(scope="module")
def browser(launch_browser: Callable[..., Browser]) -> Iterator[Browser]:
    # The session browser may already have been launched by another module
    # with Playwright's default hidden scrollbars.
    with launch_browser(ignore_default_args=["--hide-scrollbars"]) as visible_scrollbars:
        yield visible_scrollbars


@pytest.mark.parametrize(
    "width,scale,eink", [(390, 100, False), (900, 120, False), (1280, 100, True)]
)
def test_list_viewport_geometry(
    server: E2EServer, logged_in: Page, width: int, scale: int, eink: bool
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 600})
    page.evaluate(
        """([scale, eink]) => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.detailsPaneOpen', '0');
        localStorage.setItem('jailbee.interfaceScale', String(scale));
        if (eink) localStorage.setItem('jailbee.einkMode', '1');
    }""",
        [scale, eink],
    )
    server.push(
        snapshot_of(repo_group("work", *[container(f"work-item-{i}", "work") for i in range(40)]))
    )
    page.reload()
    viewport = page.locator(".table-scroll")
    expect(viewport).to_be_visible()
    geometry = page.evaluate("""() => ({
        width: innerWidth, height: innerHeight,
        scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight,
        right: document.querySelector('.table-scroll').getBoundingClientRect().right,
        bottom: document.querySelector('.table-scroll').getBoundingClientRect().bottom,
    })""")
    assert geometry["scrollWidth"] <= geometry["width"]
    assert geometry["scrollHeight"] <= geometry["height"]
    assert geometry["right"] == pytest.approx(geometry["width"], abs=1)
    assert geometry["bottom"] == pytest.approx(geometry["height"], abs=1)


def test_list_geometry_with_notice_and_docked_pane(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 600})
    rows = [container(f"work-item-{i}", "work") for i in range(40)]
    server.push(snapshot_of(repo_group("work", *rows)))
    pane = page.get_by_role("complementary", name="Container details")
    expect(pane).to_be_visible()
    server.snapshots.only.fail_gather("Connection notice")
    notice = page.locator("[data-stale-notice]")
    expect(notice).to_contain_text("Connection notice")
    expect(notice).to_be_visible()
    box = notice.bounding_box()
    assert box is not None and box["x"] >= 16
    geometry = page.evaluate("""() => {
        const table = document.querySelector('.table-scroll').getBoundingClientRect();
        const pane = document.querySelector('.details-pane').getBoundingClientRect();
        return {tableRight: table.right, tableBottom: table.bottom, paneLeft: pane.left,
            paneBottom: pane.bottom, height: innerHeight,
            docHeight: document.documentElement.scrollHeight};
    }""")
    assert geometry["tableRight"] <= geometry["paneLeft"]
    assert geometry["tableBottom"] == pytest.approx(geometry["height"], abs=1)
    assert geometry["paneBottom"] == pytest.approx(geometry["height"], abs=1)
    assert geometry["docHeight"] <= geometry["height"]


def test_keyboard_enter_opens_cursor_menu_and_double_click_opens_container(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = page.locator('tr[data-container="work-main"]')
    expect(row.get_by_role("button", name="Actions for main")).to_be_attached()
    header = page.get_by_role("button", name="NAME", exact=True)
    header.click()
    expect(header).to_be_focused()
    page.keyboard.press("j")
    heading = page.locator('tr[data-repo-heading="work"]')
    expect(heading).to_have_class(re.compile(r"\bcursor\b"))
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Actions for repository work")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    page.keyboard.press("j")
    page.keyboard.press("ArrowRight")
    expect(row).to_have_class(re.compile(r"\bcursor\b"))
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name=re.compile(r"^Actions for main"))).to_be_visible()
    expect(page).to_have_url(re.compile(r"/#/$"))
    page.keyboard.press("Escape")
    row.locator("td").first.dblclick(position={"x": 2, "y": 2})
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")


def test_clicked_row_opens_details(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(page.get_by_role("complementary", name="Container details")).to_contain_text("main")


def test_name_link_click_then_arrows_move_the_cursor(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 600})
    page.evaluate("() => localStorage.setItem('jailbee.detailsPaneOpen', '0')")
    rows = [container(f"work-item-{i:02}", "work") for i in range(30)]
    server.push(snapshot_of(repo_group("work", *rows)))
    page.reload()
    first = page.locator('tr[data-container="work-item-00"]')
    first.locator("a[data-row-link]").click()
    pane = page.get_by_role("complementary", name="Container details")
    expect(pane).to_contain_text("item-00")
    expect(first).to_be_focused()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    second = page.locator('tr[data-container="work-item-02"]')
    expect(second).to_have_class(re.compile(r"\bcursor\b"))
    expect(second).to_be_focused()
    expect(pane).to_contain_text("item-02")
    assert page.evaluate("() => document.querySelector('.table-scroll').scrollTop") == 0
    assert page.evaluate("() => document.scrollingElement.scrollTop") == 0


def test_cell_click_expands_collapsed_pane_and_keys_follow(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.evaluate("() => localStorage.setItem('jailbee.detailsPaneOpen', '0')")
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work"), container("work-next", "work"))
        )
    )
    page.reload()
    pane = page.get_by_role("complementary", name="Container details")
    expect(page.locator('tr[data-container="work-next"]')).to_be_visible()
    page.keyboard.press("j")
    page.keyboard.press("j")
    expect(page.locator('tr[data-container="work-main"]')).to_have_class(re.compile(r"\bcursor\b"))
    expect(pane).to_have_count(0)
    row = page.locator('tr[data-container="work-next"]')
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(pane).to_contain_text("next")
    expect(row).to_be_focused()
    page.keyboard.press("k")
    expect(pane).to_contain_text("main")


def test_repository_route_is_the_scoped_table_with_details(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work")),
            repo_group("other", container("other-main", "other")),
        )
    )
    page.goto(server.url + "/#/repos/work")
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    expect(page.locator('tr[data-container="other-main"]')).to_have_count(0)
    expect(page.get_by_role("button", name="Show cards")).to_be_visible()
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(page.get_by_role("complementary", name="Container details")).to_contain_text("main")
    expect(page).to_have_url(f"{server.url}/#/repos/work")


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_front_page_chooses_layout_for_viewport(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()

    table = page.get_by_role("table", name="Containers")
    card = page.get_by_role("listitem").filter(
        has=page.get_by_role("link", name="main", exact=True)
    )
    if width == 1280:
        expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
        expect(card).to_have_count(0)
        expect(page.get_by_role("button", name="Show cards", exact=True)).to_be_visible()
    else:
        expect(card).to_be_visible()
        expect(table).to_have_count(0)
        expect(page.get_by_role("button", name="Show list", exact=True)).to_be_visible()


def test_automatic_layout_follows_resize_until_a_choice_is_saved(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.set_viewport_size({"width": 1280, "height": 844})
    table = page.get_by_role("table", name="Containers")
    expect(table).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(table).to_have_count(0)
    page.get_by_role("button", name="Show list", exact=True).click()
    expect(table).to_be_visible()
    page.reload()
    expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize(("width", "scale"), [(600, 100), (900, 120), (1000, 100), (1440, 100)])
def test_list_details_dock_and_leave_rows_usable(
    server: E2EServer, logged_in: Page, width: int, scale: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 600})
    page.evaluate(
        """scale => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.interfaceScale', String(scale));
    }""",
        scale,
    )
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work"), container("work-next", "work"))
        )
    )
    page.reload()
    table = page.get_by_role("table", name="Containers")
    pane = page.get_by_role("complementary", name="Container details")
    expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
    expect(pane).to_be_visible()
    expect(page.get_by_role("dialog", name="Container details")).to_have_count(0)
    scroller = page.locator(".table-scroll")
    viewport = scroller.bounding_box()
    details = pane.bounding_box()
    handle = pane.get_by_role("separator", name="Resize container details")
    assert details is not None
    assert details["width"] / (scale / 100) == pytest.approx(
        int(handle.get_attribute("aria-valuenow") or "0"), abs=1
    )
    assert viewport is not None and details is not None
    assert viewport["x"] + viewport["width"] <= details["x"] + 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    height, viewport_height = page.evaluate("[document.documentElement.scrollHeight, innerHeight]")
    assert height == viewport_height

    if scale != 100:
        handle.press("End")
        widest = int(handle.get_attribute("aria-valuemax") or "0")
        expect(handle).to_have_attribute("aria-valuenow", str(widest))
        assert pane.evaluate("el => el.getBoundingClientRect().width") == pytest.approx(
            widest * scale / 100, abs=1
        )
        handle.press("ArrowRight")
        expect(handle).to_have_attribute("aria-valuenow", str(widest - 16))
        assert pane.evaluate("el => el.getBoundingClientRect().width") == pytest.approx(
            (widest - 16) * scale / 100, abs=1
        )

    table.get_by_role("link", name="main", exact=True).click()
    expect(pane.get_by_role("link", name="main", exact=True)).to_be_visible()
    table.get_by_role("link", name="next", exact=True).click()
    expect(pane.get_by_role("link", name="next", exact=True)).to_be_visible()
    expect(page).to_have_url(f"{server.url}/#/")


@pytest.mark.parametrize(("width", "scale"), [(599, 100), (600, 120)])
def test_list_details_open_as_drawer_without_room_for_both_surfaces(
    server: E2EServer, logged_in: Page, width: int, scale: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 600})
    page.evaluate(
        """scale => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.interfaceScale', String(scale));
    }""",
        scale,
    )
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    drawer = page.get_by_role("dialog", name="Container details")
    expect(drawer).not_to_be_visible()
    # A plain row click opens the drawer when the pane cannot dock.
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(page.get_by_role("complementary", name="Container details")).to_have_count(0)
    expect(drawer.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).not_to_be_visible()
    page.get_by_role("button", name="Expand details", exact=True).click()
    expect(drawer.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).not_to_be_visible()


def _pane_space(page: Page) -> dict[str, float]:
    space: dict[str, float] = page.evaluate("""() => {
        const rect = el => document.querySelector(el).getBoundingClientRect();
        const table = rect('.table-scroll'), pane = rect('.details-pane');
        const work = rect('.workspace');
        return {tableRight: table.right, tableBottom: table.bottom, tableTop: table.top,
            paneLeft: pane.left, paneTop: pane.top, paneWidth: pane.width, paneHeight: pane.height,
            workWidth: work.width, workHeight: work.height,
            docHeight: document.documentElement.scrollHeight, height: innerHeight};
    }""")
    return space


def test_bottom_pane_switches_side_drags_and_keeps_its_height(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 900})
    page.evaluate("""() => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""")
    rows = [container(f"work-item-{i}", "work") for i in range(30)]
    server.push(snapshot_of(repo_group("work", *rows)))
    page.reload()
    expect(page.get_by_role("table", name="Containers")).to_be_visible()
    pane = page.get_by_role("complementary", name="Container details")
    handle = pane.get_by_role("separator", name="Resize container details")
    expect(handle).to_have_attribute("aria-orientation", "vertical")
    page.locator('tr[data-container="work-item-0"] td').first.click(position={"x": 2, "y": 2})
    expect(pane.get_by_role("button", name="Open container", exact=True)).to_be_visible()

    page.get_by_role("button", name="Details pane: Right", exact=True).click()
    page.get_by_role("menuitemradio", name="Bottom", exact=True).click()
    expect(handle).to_have_attribute("aria-orientation", "horizontal")
    space = _pane_space(page)
    assert space["tableBottom"] <= space["paneTop"] + 1
    assert space["paneWidth"] == pytest.approx(space["workWidth"], abs=1)
    start = int(handle.get_attribute("aria-valuenow") or "0")
    assert start == pytest.approx(space["workHeight"] * 0.4, abs=1)
    assert space["paneHeight"] == pytest.approx(start, abs=1)
    assert space["docHeight"] <= space["height"]

    box = handle.bounding_box()
    assert box is not None
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y - 60, steps=4)
    page.mouse.up()
    expect(handle).to_have_attribute("aria-valuenow", str(start + 60))
    assert page.evaluate("localStorage.getItem('jailbee.detailsPaneHeight')") == str(start + 60)

    page.reload()
    expect(page.get_by_role("table", name="Containers")).to_be_visible()
    expect(handle).to_have_attribute("aria-valuenow", str(start + 60))
    assert pane.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(
        start + 60, abs=1
    )
    handle.press("End")
    tallest = int(handle.get_attribute("aria-valuemax") or "0")
    expect(handle).to_have_attribute("aria-valuenow", str(tallest))
    space = _pane_space(page)
    # The table keeps its minimum: a header and five rows (22.5rem at the 16px root).
    assert space["paneTop"] - space["tableTop"] >= 360 - 1
    handle.press("ArrowDown")
    expect(handle).to_have_attribute("aria-valuenow", str(tallest - 16))
    # The handle stays on the pane's edge while its details scroll.
    page.locator('tr[data-container="work-item-0"] td').first.click(position={"x": 2, "y": 2})
    expect(pane.get_by_role("button", name="Open container", exact=True)).to_be_visible()
    handle.press("Home")
    expect(handle).to_have_attribute("aria-valuenow", "200")
    scrolled = pane.locator(".pane-body").evaluate(
        "el => { el.scrollTop = el.scrollHeight; return el.scrollTop }"
    )
    assert scrolled > 0
    handle_box = handle.bounding_box()
    pane_box = pane.bounding_box()
    assert handle_box is not None and pane_box is not None
    assert handle_box["y"] == pytest.approx(pane_box["y"], abs=2)


def test_auto_side_follows_the_window_and_narrow_windows_use_the_drawer(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("""() => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.detailsPaneSide', 'auto');
        localStorage.setItem('jailbee.detailsPaneWidth', '800');
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""")
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()
    row = page.locator('tr[data-container="work-main"]')
    row.locator("td").first.click(position={"x": 2, "y": 2})
    pane = page.get_by_role("complementary", name="Container details")
    handle = pane.get_by_role("separator", name="Resize container details")
    expect(handle).to_have_attribute("aria-orientation", "vertical")
    space = _pane_space(page)
    assert space["tableRight"] <= space["paneLeft"] + 1

    # The table minimum plus the chosen 800px pane no longer fits.
    page.set_viewport_size({"width": 1000, "height": 900})
    expect(handle).to_have_attribute("aria-orientation", "horizontal")
    space = _pane_space(page)
    assert space["tableBottom"] <= space["paneTop"] + 1
    expect(page.get_by_role("button", name="Details pane: Auto", exact=True)).to_be_visible()

    page.set_viewport_size({"width": 1000, "height": 480})
    expect(pane).to_have_count(0)
    page.get_by_role("button", name="Expand details", exact=True).click()
    drawer = page.get_by_role("dialog", name="Container details")
    expect(drawer.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")

    page.set_viewport_size({"width": 1440, "height": 900})
    expect(handle).to_have_attribute("aria-orientation", "vertical")
    page.evaluate("localStorage.setItem('jailbee.detailsPaneSide', 'bottom')")
    page.set_viewport_size({"width": 599, "height": 900})
    page.reload()
    expect(page.get_by_role("table", name="Containers")).to_be_visible()
    expect(pane).to_have_count(0)
    expect(page.get_by_role("button", name="Expand details", exact=True)).to_be_visible()


@pytest.mark.parametrize("side,width", [("bottom", 1440), ("right", 1440), ("bottom", 390)])
def test_details_card_is_capped(server: E2EServer, logged_in: Page, side: str, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 900})
    page.evaluate(
        """side => {
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.detailsPaneSide', side);
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""",
        side,
    )
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()
    page.locator('tr[data-container="work-main"] td').first.click(position={"x": 2, "y": 2})
    if width < 600:
        pane = page.get_by_role("dialog", name="Container details")
    else:
        pane = page.get_by_role("complementary", name="Container details")
    card = pane.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    box = card.bounding_box()
    assert box is not None and box["width"] <= 420
    assert card.get_by_role("link", name="main", exact=True).is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if side == "bottom" and width > 600:
        pane_box = pane.bounding_box()
        assert pane_box is not None and box["x"] - pane_box["x"] < 32


def test_floating_details_clears_selection_bar(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1000, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("button", name="Collapse details").click()
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    # A plain cell: a modified click on the name link stays the browser's.
    row.locator("td").nth(3).click(modifiers=["Control"])
    toolbar = page.get_by_role("toolbar")
    button = page.get_by_role("button", name="Expand details")
    expect(toolbar).to_be_visible()
    expect(button).to_be_visible()
    button_box = button.bounding_box()
    toolbar_box = toolbar.bounding_box()
    assert button_box is not None and toolbar_box is not None
    assert button_box["y"] + button_box["height"] <= toolbar_box["y"]


def test_eink_details_button_leaves_page_navigation_clear(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 600})
    page.evaluate("""() => {
        localStorage.setItem('jailbee.einkMode', '1');
        localStorage.setItem('jailbee.containerLayout', 'list');
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""")
    rows = [container(f"work-item-{i:02d}", "work") for i in range(40)]
    server.push(snapshot_of(repo_group("work", *rows)))
    page.reload()
    button = page.get_by_role("button", name="Expand details")
    next_page = page.get_by_role("button", name="Next page", exact=True)
    expect(button).to_be_visible()
    expect(next_page).to_be_visible()
    expect(page.locator("tr[data-container]")).to_have_count(40)
    page.wait_for_function(
        """([button, next]) => button.getBoundingClientRect().right
            <= next.getBoundingClientRect().left""",
        arg=[button.element_handle(), next_page.element_handle()],
        timeout=scaled(2000),
    )
    scroller = page.locator(".table-scroll")
    scrollbar_left = scroller.evaluate("el => el.getBoundingClientRect().left + el.clientWidth")
    assert scrollbar_left < 390
    zone = next_page.bounding_box()
    assert zone is not None
    assert zone["x"] + zone["width"] <= scrollbar_left + 0.5
    next_page.click()
    assert scroller.evaluate("el => el.scrollTop") > 0
    button.click()
    expect(page.get_by_role("dialog", name="Container details")).to_be_visible()


def test_very_narrow_list_scroll_keeps_container_name_visible(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-" + "long-name-" * 10, "work"))))
    page.get_by_role("button", name="Show list", exact=True).click()
    viewport = page.locator(".table-scroll")
    link = viewport.locator("[data-row-link]")
    expect(link).to_be_visible()
    left = link.evaluate("el => el.getBoundingClientRect().left")
    assert viewport.evaluate("el => { el.scrollLeft = el.scrollWidth; return el.scrollLeft }") > 0
    assert link.evaluate("el => el.getBoundingClientRect().left") == pytest.approx(left, abs=1)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_front_table_keeps_columns_and_full_width_rules(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1800, "height": 844})
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.evaluate("localStorage.setItem('jailbee.containerLayout', 'list')")
    page.evaluate("localStorage.setItem('jailbee.detailsPaneOpen', '0')")
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.reload()
    scroller = page.locator(".table-scroll")
    expect(scroller).to_be_visible()
    row = page.locator('tr[data-container="work-main"]')
    expect(row).to_be_visible()
    expect(row.get_by_role("button", name="Actions for main")).to_be_attached()
    wide = scroller.evaluate("""el => {
        const row = el.querySelector('tr[data-container]');
        const rect = node => node.getBoundingClientRect();
        return [rect(row).right, rect(el).left + el.clientWidth,
            rect(row.lastElementChild).width,
            rect(el.querySelector('thead th:last-child')).width];
    }""")
    assert wide[0] == pytest.approx(wide[1], abs=1)
    assert wide[2] == pytest.approx(wide[3], abs=1)
    assert wide[2] < 100  # Spare width belongs to the spacer, not the action control.
    enabled = scroller.locator("thead th[aria-label]").evaluate_all(
        "els => els.map(el => el.ariaLabel)"
    )
    page.set_viewport_size({"width": 390, "height": 844})
    geometry = scroller.evaluate("""el => {
        const table = el.querySelector('table');
        const heads = [...table.querySelector('thead tr').cells];
        const row = table.querySelector('tr[data-container]');
        const action = row.querySelector('.actions-cell button');
        const rect = node => node.getBoundingClientRect();
        const before = rect(row).right;
        const width = el.clientWidth;
        const overflow = el.scrollWidth > width;
        const heights = heads.map(head => rect(head).height);
        const opacity = action ? getComputedStyle(action.closest('.actions-cell')).opacity : null;
        el.scrollLeft = el.scrollWidth;
        return {before, after: rect(row).right, right: rect(el).left + width,
            overflow, heights, opacity, columns: heads.length, cells: row.cells.length,
            enabled: heads.map(head => head.ariaLabel).filter(Boolean)};
    }""")
    assert geometry["overflow"]
    assert geometry["columns"] == geometry["cells"]
    assert geometry["enabled"] == enabled
    assert geometry["heights"][0] == pytest.approx(32, abs=1)
    assert max(geometry["heights"]) == pytest.approx(min(geometry["heights"]), abs=1)
    assert geometry["before"] >= geometry["right"] - 1
    assert geometry["after"] == pytest.approx(geometry["right"], abs=1)
    assert geometry["opacity"] == "1"


def test_table_geometry_stays_visible_while_scrolling(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1000, "height": 600})
    rows = [container(f"work-item-{i:02d}", "work") for i in range(40)]
    server.push(snapshot_of(repo_group("work", *rows)))
    table = page.get_by_role("table", name="Containers")
    header = table.get_by_role("columnheader", name="NAME", exact=True)
    expect(header).to_be_visible()
    initial_top = header.evaluate("el => el.getBoundingClientRect().top")
    viewport = page.locator(".table-scroll")
    assert viewport.evaluate("el => { el.scrollTop = 500; return el.scrollTop }") > 0
    assert header.evaluate("el => el.getBoundingClientRect().top") == pytest.approx(
        initial_top, abs=2
    )

    page.set_viewport_size({"width": 280, "height": 600})
    page.get_by_role("button", name="Show list", exact=True).click()
    viewport = page.locator(".table-scroll")
    heading = table.locator(".repo-row .table-heading")
    left = heading.evaluate("el => el.getBoundingClientRect().left")
    assert viewport.evaluate("el => { el.scrollLeft = el.scrollWidth; return el.scrollLeft }") > 0
    assert heading.evaluate("el => el.getBoundingClientRect().left") == pytest.approx(left, abs=1)


def test_cursor_frame_and_selection_mark_cover_long_name(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1000, "height": 600})
    long_name = "work-" + "long-name-" * 10
    git = GitStatus("clean", "clean", "0", "conflict", unmerged=0)
    info = container(long_name, "work", git_status=git)
    server.push(snapshot_of(repo_group("work", info)))
    row = page.locator("tr[data-container]").first
    expect(row).to_be_visible()
    name = row.locator("[data-row-link]")
    warning = row.get_by_role("img", name="Predicted merge conflict", exact=True).first
    expect(warning).to_be_visible()
    assert name.evaluate("el => el.scrollWidth > el.clientWidth")
    assert warning.evaluate("el => el.getBoundingClientRect().width") > 0
    row.locator("td").first.click(position={"x": 2, "y": 2})
    expect(row).to_have_class(re.compile(r"\bcursor\b"))
    identity = row.locator("td").first
    assert identity.evaluate("el => getComputedStyle(el, '::after').borderTopWidth") != "0px"
    identity.click(position={"x": 2, "y": 2}, modifiers=["Control"])
    mark = row.get_by_role("img", name="Selected")
    expect(mark).to_be_visible()
    assert mark.evaluate("""el => {
        const probe = document.createElement('span');
        probe.style.cssText = 'position:absolute;width:var(--md-icon-small)';
        el.append(probe);
        const expected = probe.getBoundingClientRect().width;
        probe.remove();
        return Math.abs(el.getBoundingClientRect().width - expected) < 0.1;
    }""")


def test_context_menu_uses_pointer_and_then_button_anchor(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1000, "height": 700})
    page.emulate_media(reduced_motion="reduce")
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = page.locator('tr[data-container="work-main"]')
    trigger = row.get_by_role("button", name="Actions for main", exact=True)
    menu = page.get_by_role("menu", name="Actions for main", exact=True)
    link = row.get_by_role("link", name="main", exact=True)
    expect(trigger).to_be_attached()
    point = link.bounding_box()
    link.click(button="right")
    expect(menu).to_be_visible()
    box = menu.bounding_box()
    assert box is not None and point is not None
    assert box["x"] == pytest.approx(point["x"] + point["width"] / 2, abs=4)
    assert box["y"] == pytest.approx(point["y"] + point["height"] / 2, abs=4)
    page.keyboard.press("Escape")
    trigger.click(button="right")
    expect(menu).to_be_visible()
    edge = menu.bounding_box()
    assert edge is not None and edge["x"] >= 0 and edge["x"] + edge["width"] <= 1001
    page.keyboard.press("Escape")
    button_box = trigger.bounding_box()
    trigger.click()
    expect(menu).to_be_visible()
    anchor_box = menu.bounding_box()
    assert button_box is not None and anchor_box is not None
    # The menu can shift inward at the viewport edge but must stay by the trigger.
    button_right = button_box["x"] + button_box["width"]
    assert anchor_box["x"] + anchor_box["width"] == pytest.approx(
        button_right, abs=button_box["width"]
    )
    assert anchor_box["y"] == pytest.approx(button_box["y"] + button_box["height"], abs=6)


def test_list_keyboard_scroll_keeps_cursor_below_header(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 500})
    server.push(
        snapshot_of(repo_group("work", *(container(f"work-{i:02}", "work") for i in range(30))))
    )
    rows = page.locator("tr[data-container]")
    expect(rows).to_have_count(30)
    for _ in range(25):
        page.keyboard.press("j")
    viewport = page.locator(".table-scroll")
    assert viewport.evaluate("el => el.scrollTop") > 0
    for _ in range(10):
        page.keyboard.press("k")
    cursor = page.locator("tr.cursor")
    expect(cursor).to_have_count(1)
    header = page.get_by_role("columnheader", name="NAME", exact=True).bounding_box()
    row = cursor.bounding_box()
    assert header is not None and row is not None
    assert row["y"] >= header["y"] + header["height"] - 1
    assert page.evaluate("document.scrollingElement.scrollTop") == 0


@pytest.mark.parametrize("selecting", [False, True], ids=["normal", "selection"])
def test_list_scroll_stays_inside_page(server: E2EServer, logged_in: Page, selecting: bool) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 500})
    server.push(
        snapshot_of(repo_group("work", *(container(f"work-{i:02}", "work") for i in range(30))))
    )
    rows = page.locator("tr[data-container]")
    expect(rows).to_have_count(30)
    if selecting:
        # The snapshot can arrive before selection is enabled by the action menus.
        expect(rows.first.get_by_role("button", name="Actions for 00")).to_be_attached()
        page.keyboard.press("j")
        page.keyboard.press("j")
        page.keyboard.press("Space")
        expect(page.get_by_role("toolbar", name="Selected containers")).to_be_visible()
    viewport = page.locator(".table-scroll")
    viewport.hover()
    page.mouse.wheel(0, 2000)
    page.wait_for_function("(el) => el.scrollTop > 0", arg=viewport.element_handle())
    viewport.evaluate("el => { el.scrollTop = el.scrollHeight }")
    page.mouse.wheel(0, 2000)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert page.evaluate("document.scrollingElement.scrollTop") == 0
    header = page.get_by_role("columnheader", name="NAME", exact=True).bounding_box()
    title = page.locator(".title-bar").bounding_box()
    assert header is not None and title is not None
    assert header["y"] >= title["y"] + title["height"] - 1


def test_drag_header_reorders_columns_across_reload(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1440, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-one", "work"))))
    table = page.get_by_role("table", name="Containers")
    name = table.get_by_role("columnheader", name="NAME", exact=True)
    status = table.get_by_role("columnheader", name="ST", exact=True)
    cpu = table.get_by_role("columnheader", name="CPU", exact=True)
    expect(name).to_have_attribute("draggable", "false")
    cpu.drag_to(status, target_position={"x": 1, "y": 12})
    first_three = table.get_by_role("columnheader").filter(has_text=re.compile(r"^(NAME|ST|CPU)"))
    expect(first_three).to_have_text([re.compile(r"^NAME"), "CPU", "ST"])
    page.reload()
    expect(first_three).to_have_text([re.compile(r"^NAME"), "CPU", "ST"])


def test_header_menu_reveals_on_hover_and_focus(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-one", "work"))))
    status_header = page.get_by_role("columnheader", name="ST", exact=True)
    expect(status_header).to_be_visible()
    box = status_header.bounding_box()
    assert box is not None and box["width"] < 65
    header = page.get_by_role("columnheader", name="NAME", exact=True)
    menu = header.get_by_role("button", name="NAME column menu")
    expect(menu).to_have_css("opacity", "1")  # The parent controls visibility.
    holder = header.locator(".column-menu")
    expect(holder).to_have_css("opacity", "0")
    header.hover()
    expect(holder).to_have_css("opacity", "1")
    page.mouse.move(0, 0)
    menu.focus()
    expect(holder).to_have_css("opacity", "1")
    menu.press("Enter")
    expect(page.get_by_role("menuitem", name="Sort ascending")).to_be_focused()


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_header_menu_visible_on_touch(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("localStorage.setItem('jailbee.containerLayout', 'list')")
    server.push(snapshot_of(repo_group("work", container("work-one", "work"))))
    page.reload()
    menu = page.get_by_role("button", name="NAME column menu")
    expect(menu.locator("xpath=../..")).to_have_css("opacity", "1")
    target = menu.bounding_box()
    assert target is not None and target["width"] >= 44 and target["height"] >= 44
    menu.tap()
    page.get_by_role("menuitem", name="Columns…").tap()
    expect(page.get_by_role("dialog", name="Columns")).to_be_visible()
    expect(page.get_by_role("button", name="Choose columns")).to_have_count(0)
    dialog = page.get_by_role("dialog", name="Columns")
    box = dialog.bounding_box()
    assert box is not None and 0 <= box["x"] < 390
    dialog.get_by_role("button", name="Close dialog").tap()
    expect(menu).to_be_focused()


def test_header_adds_hidden_column_to_the_right_and_persists(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1440, "height": 844})
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.reload()
    server.push(snapshot_of(repo_group("work", container("work-one", "work"))))
    trigger = page.get_by_role("button", name="NAME column menu")
    trigger.hover()
    geometry = trigger.bounding_box()
    assert geometry is not None and (geometry["width"], geometry["height"]) == (18, 18)
    trigger.click()
    page.get_by_role("menuitem", name="Add column right", exact=True).click()
    page.get_by_role("menuitem", name="IP", exact=True).click()
    headings = page.get_by_role("table", name="Containers").get_by_role("columnheader")
    expect(headings.nth(1)).to_have_attribute("aria-label", "IP")
    page.reload()
    expect(headings.nth(1)).to_have_attribute("aria-label", "IP")


def test_header_resource_display_survives_reload(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1440, "height": 844})
    info = container("work-main", "work", cpu_percent=42.0, cpu_limit="2")
    server.push(snapshot_of(repo_group("work", info)))
    row = page.locator('tr[data-container="work-main"]')
    cpu = row.locator("[data-metric-trigger]").filter(has_text="42%")
    expect(cpu.locator("[data-resource-bar]")).to_have_count(1)
    menu = page.get_by_role("button", name="CPU column menu")
    menu.scroll_into_view_if_needed()
    menu.hover()
    menu.click()
    expect(page.get_by_role("menuitemradio", name="Both", checked=True)).to_be_visible()
    page.get_by_role("menuitemradio", name="Number").click()
    expect(cpu).to_be_visible()
    expect(cpu.locator("[data-resource-bar]")).to_have_count(0)
    page.reload()
    expect(cpu).to_be_visible()
    expect(cpu.locator("[data-resource-bar]")).to_have_count(0)


def test_header_sort_reverses_and_survives_reload(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(
        snapshot_of(
            repo_group("work", container("work-zulu", "work"), container("work-alpha", "work"))
        )
    )
    table = page.get_by_role("table", name="Containers")
    name = table.get_by_role("button", name="NAME", exact=True)
    name.click()
    expect(table.locator("tbody tr[data-container]").first).to_contain_text("alpha")
    expect(table.get_by_role("columnheader", name="NAME", exact=True)).to_have_attribute(
        "aria-sort", "ascending"
    )
    table.get_by_role("button", name="NAME", exact=True).click()
    expect(table.locator("tbody tr[data-container]").first).to_contain_text("zulu")
    page.reload()
    expect(table.get_by_role("columnheader", name="NAME", exact=True)).to_have_attribute(
        "aria-sort", "descending"
    )
    expect(table.locator("tbody tr[data-container]").first).to_contain_text("zulu")


def test_keyboard_opens_mounts_and_network_editors_without_opening_cursor_row(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"),
            network=True,
            mount_roots=[RemoteMountRoot(path=tmp_path)],
        )
    )
    repo = repo_group("work", container("work-one", "work", configured_mounts=("data",)))
    repo.optional_mounts = ("data",)
    repo.web_mountable = ("data",)
    server.push(snapshot_of(repo))
    page.set_viewport_size({"width": 1440, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    row = page.locator('tr[data-container="work-one"]')
    expect(row).to_be_visible()
    expect(row.get_by_role("button", name="Mounts for one", exact=True)).to_be_visible()
    server.snapshots.only.view_rows["mounts"] = [
        {"kind": "data", "description": "Work data", "path": "/data"},
    ]
    expect(row.get_by_role("button", name="Network for one", exact=True)).to_be_visible()
    page.keyboard.press("j")
    page.keyboard.press("j")
    expect(row).to_have_class(re.compile(r"\bcursor\b"))
    row.get_by_role("button", name="Mounts for one", exact=True).press("Enter")
    mounts = page.get_by_role("dialog", name="Mounts — one")
    expect(mounts.get_by_role("switch", name="Mount data")).not_to_be_checked()
    mounts.get_by_role("button", name="Close Mounts").click()
    row.get_by_role("button", name="Network for one", exact=True).press("Space")
    menu = page.get_by_role("menu", name="Network for one")
    expect(menu.get_by_role("menuitem", name=re.compile(r"^Network: loose"))).to_be_visible()
    menu.get_by_role("menuitem", name=re.compile(r"^Egress…")).click()
    expect(page.get_by_role("dialog", name="Egress for one")).to_be_visible()
    assert "/containers/" not in page.url


def test_menu_letter_on_heading_row_is_enter_plus_letter(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    heading = page.locator('tr[data-repo-heading="work"]')
    expect(heading.get_by_role("button", name="Actions for repository work")).to_be_attached()
    page.locator("body").click(position={"x": 1, "y": 1})
    page.keyboard.press("j")
    expect(heading).to_have_class(re.compile(r"\bcursor\b"))
    page.keyboard.press("Enter")
    menu = page.get_by_role("menu", name="Actions for repository work")
    letter = menu.get_by_role("menuitem", name=re.compile(r"^Session history")).get_attribute(
        "data-hotkey"
    )
    assert letter
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    heading.focus()
    page.keyboard.press(letter)
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions")


def test_ctrl_click_on_pr_link_opens_a_tab_and_does_not_select(
    server: E2EServer, logged_in: Page, browser_errors: BrowserErrors
) -> None:
    from dataclasses import replace

    # The opened tab tries to reach GitHub from an offline test environment.
    browser_errors.expect("console", "Failed to load resource", at_least=1)

    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 800})
    info = replace(
        container("work-main", "work", pr_number=42, pr_state="open"), pr_slug="acme/widgets"
    )
    server.push(snapshot_of(repo_group("work", info)))
    page.goto(server.url)
    page.evaluate("localStorage.setItem('jailbee.containerLayout', 'cards')")
    page.reload()
    card = page.locator('[data-container="work-main"]')
    link = card.get_by_role("link", name=re.compile("^Pull request"))
    expect(link).to_be_visible()
    # Offline, the new tab's own address is blank at first and the browser's error page soon after.
    expect(link).to_have_attribute("href", "https://github.com/acme/widgets/pull/42")
    before = page.url
    with page.context.expect_page():
        link.click(modifiers=["Control"])
    assert page.url == before
    expect(card).not_to_have_class(re.compile(r"\bselected\b"))
    expect(page.get_by_role("toolbar")).to_have_count(0)
