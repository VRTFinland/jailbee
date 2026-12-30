"""Breadcrumb sibling switchers use the scoped shared snapshot at every level."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import show_container_cards, tab_to
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID, SESSION_TITLE


@pytest.mark.parametrize(
    "theme,profile", [("Light", "normal"), ("Dark", "normal"), ("E-ink", "e-ink")]
)
def test_gallery_breadcrumb_popups_keep_their_panel_theme(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Breadcrumb popups", exact=True)
    )
    for label in (
        "Logo breadcrumb",
        "Repository breadcrumb",
        "Container breadcrumb",
        "Session breadcrumb",
    ):
        trigger = group.get_by_role("button", name=label, exact=True)
        trigger.click()
        popup = page.get_by_role("dialog", name=label, exact=True)
        expect(popup).to_be_visible()
        expect(popup.get_by_role("link").first).to_be_visible()
        scope = popup.locator("..")
        expect(scope).to_have_attribute(
            "data-theme", {"Light": "light", "Dark": "dark", "E-ink": "eink"}[theme]
        )
        expect(scope).to_have_attribute("data-profile", "eink" if profile == "e-ink" else "normal")
        page.keyboard.press("Escape")
        expect(popup).not_to_be_visible()


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"
OTHER_ID = "22222222-2222-4222-8222-222222222222"
LONG_TITLE = (
    "Review the session list presentation and preserve every detail "
    "of this deliberately very long task title "
) * 4


@pytest.fixture
def server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "claude"
    shutil.copytree(FIXTURES, home)
    server = make_server(
        agent_homes={"work": [("claude", home)]}.get,
        clock=lambda: START,
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
    )
    summary = AgentSummary(
        "claude",
        "busy",
        START,
        None,
        3,
        session_ids=(SESSION_ID, OTHER_ID),
        sessions=(
            SessionMark("idle", START - timedelta(hours=2), OTHER_ID, title="hello there"),
            SessionMark("busy", START - timedelta(minutes=2), SESSION_ID, title=SESSION_TITLE),
            SessionMark("waiting", START, latest_task="No session id"),
        ),
    )
    recent = AgentSummary(
        "claude", "idle", START, None, 1, sessions=(SessionMark("idle", last_event_at=START),)
    )
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-stopped", "work", state="Stopped"),
                container("work-main", "work", agent_status=(summary,)),
                container("work-two", "work"),
            ),
            repo_group("other", container("other-main", "other", agent_status=(recent,))),
        )
    )
    return server


@pytest.mark.parametrize("view,hotkey", [("files", "F"), ("sessions", "e")])
def test_container_breadcrumb_hotkey_opens_its_view(
    page: Page,
    make_server: Callable[..., E2EServer],
    monkeypatch: pytest.MonkeyPatch,
    view: str,
    hotkey: str,
) -> None:
    from jailbee.config import Config
    from jailbee.web import files
    from tests_e2e.flows import log_in_with_pin

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            if cmd[3].endswith("# metadata"):
                return b"ok\x00/home/dev/repo\x00directory\x005\x001\x00"
            return b"ok\x001\x00directory\x00docs\x000\x001\x00\x001\x00"

    server = make_server(incus_factory=FileIncus)
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", repo_dir="/home/dev/repo")))
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/work-main")
    expect(
        page.get_by_role("button", name="Container actions for main", exact=True)
    ).to_be_enabled()
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="main", exact=True
    ).click()
    popup = page.get_by_role("dialog", name="main", exact=True)
    # The card's menu holds the action; its key still works from the popup.
    expect(popup.locator('[data-container="work-main"]')).to_be_visible()
    expect(popup.locator("[data-hotkey]")).to_have_count(0)
    page.keyboard.press(hotkey)
    expect(popup).not_to_be_visible()
    if view == "files":
        expect(page).to_have_url(f"{server.url}/#/containers/work-main/files/home/dev/repo")
        expect(page.get_by_role("link", name="Open docs", exact=True)).to_have_attribute(
            "href", "/#/containers/work-main/files/home/dev/repo/docs"
        )
    else:
        expect(page).to_have_url(f"{server.url}/#/containers/work-main")
        expect(page.get_by_role("heading", name="Sessions", exact=True)).to_be_visible()
    assert not server.snapshots.only.runs


def assert_own_context(popup: Locator, *, absent: tuple[str, ...]) -> None:
    for label in absent:
        expect(popup.get_by_role("button", name=label, exact=True)).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280])
def test_logo_and_repository_popups_list_sibling_repositories(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/containers/work-main")
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    breadcrumb.get_by_role("button", name="JailBee", exact=True).click()
    logo = page.get_by_role("dialog", name="JailBee", exact=True)
    # Off the front page the repository crumb lists the repositories, not the logo.
    expect(logo.get_by_role("link")).to_have_text(["Dashboard"])
    expect(logo.locator("[data-submenu]")).to_have_count(0)
    expect(logo.locator(".ui-menu-row-heading")).to_have_text(["Settings", "Actions"])
    expect(logo.get_by_role("button", name="Notifications", exact=True)).to_have_count(0)
    expect(logo.get_by_role("button", name="Settings", exact=True)).to_be_visible()
    assert_own_context(logo, absent=("Repository", "Global"))
    page.keyboard.press("Escape")
    trigger = breadcrumb.get_by_role("button", name="work", exact=True)
    trigger.click()
    popup = page.get_by_role("dialog", name="work", exact=True)
    expect(popup.get_by_role("link")).to_have_text(["Open repository view"])
    expect(popup.get_by_role("button", name="other", exact=True)).to_be_visible()
    expect(popup.get_by_role("button", name="work", exact=True)).to_have_attribute(
        "aria-current", "true"
    )
    expect(popup.get_by_role("link", name="Open repository view", exact=True)).to_be_focused()
    # The repository actions sit behind the Actions submenu.
    expect(popup.get_by_role("button", name="Session history", exact=True)).to_have_count(0)
    expect(popup.get_by_role("heading", name="Repositories", exact=True)).to_be_visible()
    # Recently used first: opening work-main's view was a visit to work, ahead of
    # other's more recent agent activity.
    expect(popup.locator("a[href], button, [role='heading']")).to_have_text(
        ["Open repository view", "Actions", "Repositories", "work", "other"]
    )
    assert_own_context(popup, absent=("Repository", "Global"))
    box = popup.bounding_box()
    assert box is not None and 0 <= box["x"] and box["x"] + box["width"] <= width
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.click()
    popup.get_by_role("button", name="other", exact=True).click()
    destination = popup.get_by_role("group", name="other", exact=True) if width == 1280 else popup
    destination.get_by_role("link", name="Open repository view", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/repos/other")
    expect(popup).not_to_be_visible()
    # The current repository title is a switcher too.
    breadcrumb.get_by_role("button", name="other", exact=True).click()
    other_popup = page.get_by_role("dialog", name="other", exact=True)
    other_popup.get_by_role("button", name="work", exact=True).click()
    destination = (
        other_popup.get_by_role("group", name="work", exact=True) if width == 1280 else other_popup
    )
    destination.get_by_role("link", name="Open repository view", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/repos/work")


def test_hovering_repository_card_keeps_repository_submenu_open(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.goto(f"{server.url}/#/")
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="JailBee", exact=True
    ).click()
    popup = page.get_by_role("dialog", name="JailBee", exact=True)
    popup.get_by_role("button", name="work", exact=True).click()
    group = popup.get_by_role("group", name="work", exact=True)
    group.locator('[data-container="work-main"]').get_by_role(
        "button", name="main", exact=True
    ).hover()
    page.wait_for_timeout(
        350
    )  # timing-policy: Observe that hovering a card keeps its submenu open.
    expect(group).to_be_visible()
    expect(popup.get_by_role("group", name="main", exact=True)).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280])
def test_logo_repository_submenu_opens_container(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 300})
    page.goto(f"{server.url}/#/")
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="JailBee", exact=True
    ).click()
    popup = page.get_by_role("dialog", name="JailBee", exact=True)
    origin = popup.get_by_role("button", name="work", exact=True)
    origin.click()
    expect(popup.get_by_role("link", name="Open repository view", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(origin).to_be_focused()
    origin.click()
    card = popup.locator('[data-container="work-main"]')
    button = card.get_by_role("button", name="main", exact=True)
    button.focus()
    page.keyboard.press("ArrowRight")
    submenu = popup.get_by_role("group", name="main", exact=True) if width == 1280 else popup
    files_action = submenu.get_by_role("button", name="Files · F", exact=True)
    expect(files_action).to_be_focused()
    header = submenu.locator(".ui-menu-card-header")
    scroll = header.locator("..")
    assert scroll.evaluate("el => el.scrollHeight - el.clientHeight") > 80
    # In-place submenus have a Back row before the header reaches the top.
    scroll.evaluate("el => { el.scrollTop = 60 }")
    top = header.evaluate("el => el.getBoundingClientRect().y")
    before = scroll.evaluate("el => el.scrollTop")
    scroll.evaluate("el => { el.scrollTop += 20 }")
    assert scroll.evaluate("el => el.scrollTop") - before >= 20
    assert abs(header.evaluate("el => el.getBoundingClientRect().y") - top) < 2
    page.keyboard.press("Escape")
    expect(button).to_be_focused()
    button.click()
    if width == 390:
        expect(popup.get_by_role("button", name="Back", exact=True)).to_be_visible()
    expect(files_action).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(submenu.get_by_role("link", name="main", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    expect(popup).not_to_be_visible()


def test_a_recent_visit_reorders_the_logo_menu_without_resorting_the_list(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.goto(f"{server.url}/#/")
    table = page.get_by_role("table", name="Containers")
    repos = table.get_by_role("rowheader").get_by_role("link")
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="JailBee", exact=True
    )
    popup = page.get_by_role("dialog", name="JailBee", exact=True)
    repo_switchers = popup.get_by_role("button", name=re.compile(r"^(work|other)$"))
    for first, second in [("work", "other"), ("other", "work")]:
        repos.get_by_text(first, exact=True).click()
        expect(page).to_have_url(f"{server.url}/#/repos/{first}")
        trigger.click()
        popup.get_by_role("link", name="Dashboard", exact=True).click()
        expect(table).to_be_visible()
        trigger.click()
        expect(repo_switchers).to_have_text([first, second])
        page.keyboard.press("Escape")
        expect(repos).to_have_text(["work", "other"])


def test_logo_dashboard_link_navigates_home_and_marks_current(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.goto(f"{server.url}/#/containers/work-main")
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="JailBee", exact=True
    )
    trigger.click()
    logo = page.get_by_role("dialog", name="JailBee", exact=True)
    home = logo.get_by_role("link", name="Dashboard", exact=True)
    expect(home).not_to_have_attribute("aria-current", "true")
    home.click()
    expect(page).to_have_url(f"{server.url}/#/")
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="JailBee", exact=True
    ).click()
    expect(
        page.get_by_role("dialog", name="JailBee", exact=True).get_by_role(
            "link", name="Dashboard", exact=True
        )
    ).to_have_attribute("aria-current", "true")


def test_short_container_name_preserves_identity_and_full_tooltip(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.goto(f"{server.url}/#/")
    show_container_cards(page)
    card = page.locator('[data-container="work-main"]')
    expect(card.locator(".name")).to_have_text("main")
    name = card.get_by_role("link", name="main", exact=True)
    expect(name).to_have_accessible_description(re.compile("^work-main"))
    tab_to(name)
    expect(page.get_by_role("tooltip")).to_contain_text("work-main")
    expect(card.get_by_role("button", name="Actions for main")).to_be_visible()
    card.get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    expect(
        page.get_by_role("navigation", name="Breadcrumb").get_by_role(
            "button", name="main", exact=True
        )
    ).to_be_visible()
    assert "work-main" not in page.title()


@pytest.mark.parametrize(
    ("width", "short_name"),
    [
        (375, "feature-long-navigation-name"),
        (390, "feature-long-navigation-name"),
        (430, "feature-long-navigation-name"),
        (375, "wide-" + "w" * 45),
    ],
)
def test_phone_breadcrumb_icons_keep_container_name_and_open_menus(
    server: E2EServer, logged_in: Page, width: int, short_name: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    summary = AgentSummary("claude", "busy", START, None, 1, session_ids=(SESSION_ID,))
    server.push(
        snapshot_of(
            repo_group("work", container(f"work-{short_name}", "work", agent_status=(summary,)))
        )
    )
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    repo = breadcrumb.get_by_role("button", name="work", exact=True)
    session = breadcrumb.get_by_role("button", name=SESSION_TITLE, exact=True)
    container_trigger = breadcrumb.get_by_role("button", name=short_name, exact=True)
    expect(session).to_be_visible()
    for trigger, label in ((repo, "work"), (session, SESSION_TITLE)):
        expect(trigger.locator("svg")).to_be_visible()
        expect(trigger.locator(".crumb-label")).not_to_be_visible()
        assert trigger.evaluate(
            "el => el.clientWidth >= "
            "parseFloat(getComputedStyle(el).getPropertyValue('--md-target-min'))"
        )
        trigger.click()
        expect(page.get_by_role("dialog", name=label, exact=True)).to_be_visible()
        page.keyboard.press("Escape")
        expect(trigger).to_be_focused()
    container_label = container_trigger.locator(".crumb-label")
    expect(container_label).to_be_visible()
    dimensions = container_label.evaluate(
        "el => [el.scrollWidth, el.clientWidth, el.getBoundingClientRect().height, "
        "el.closest('button').getBoundingClientRect().height]"
    )
    scroll_width, label_width, label_height, button_height = dimensions
    assert scroll_width <= label_width and label_height <= button_height, dimensions
    assert breadcrumb.evaluate("el => el.scrollWidth <= el.clientWidth")


@pytest.mark.parametrize("width", [390, 1280])
def test_container_popup_lists_sibling_containers_and_navigates(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    page.get_by_role("button", name="Quick settings").click()
    menu = page.get_by_role("dialog", name="Quick settings")
    expect(menu.get_by_role("group", name="Quick actions")).to_have_count(0)
    expect(menu.get_by_role("group", name="Display shortcuts")).to_be_visible()
    page.keyboard.press("Escape")
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="main", exact=True
    )
    trigger.click()
    popup = page.get_by_role("dialog", name="main", exact=True)
    expect(popup.get_by_role("link", name="Open container view", exact=True)).to_be_visible()
    current = popup.locator('[data-container="work-main"]')
    expect(current).to_be_visible()
    heading = popup.get_by_role("heading", name="Other containers", exact=True)
    expect(heading).to_be_visible()
    expect(popup.locator('[data-container="work-two"]')).to_be_visible()
    ordered = [
        popup.get_by_role("link", name="Open container view", exact=True),
        current,
        heading,
        popup.locator('[data-container="work-two"]'),
    ]
    for first, second in pairwise(ordered):
        assert first.evaluate(
            "(el, other) => !!(el.compareDocumentPosition(other)"
            " & Node.DOCUMENT_POSITION_FOLLOWING)",
            second.element_handle(),
        )
    expect(heading).to_have_attribute("data-section-start", "true")
    expect(popup.locator('[data-container="work-stopped"]')).to_be_visible()
    # No action rows: the current card's menu holds the container actions.
    expect(popup.get_by_role("group", name="Quick actions")).to_have_count(0)
    expect(popup.locator(".menu-row")).to_have_count(0)
    current.get_by_role("button", name="main", exact=True).click()
    expect(popup.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(popup).to_be_visible()
    assert_own_context(popup, absent=("Repository", "Global", "Session"))
    sibling = popup.locator('[data-container="work-two"]')
    sibling.get_by_role("button", name="two", exact=True).click()
    popup.get_by_role("button", name="Git & PR", exact=True).click()
    expect(popup.get_by_role("button", name="Merge main into two", exact=True)).to_be_visible()
    expect(popup.get_by_role("button", name="Merge two into main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    popup.get_by_role("link", name="two", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-two")
    expect(popup).not_to_be_visible()
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="two", exact=True
    ).click()
    popup = page.get_by_role("dialog", name="two", exact=True)
    page.keyboard.press("Escape")
    expect(popup).not_to_be_visible()


def test_visiting_a_container_moves_it_to_the_top_of_its_siblings(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in

    def expect_siblings(*names: str) -> None:
        page.get_by_role("navigation", name="Breadcrumb").get_by_role(
            "button", name="two", exact=True
        ).click()
        popup = page.get_by_role("dialog", name="two", exact=True)
        expect(popup.get_by_role("heading", name="Other containers", exact=True)).to_be_visible()
        # The current card first, then its siblings in the menu order.
        cards = popup.locator("[data-container]")
        expect(cards).to_have_count(1 + len(names))
        for index, name in enumerate(("work-two", *names)):
            expect(cards.nth(index)).to_have_attribute("data-container", name)
        page.keyboard.press("Escape")
        expect(popup).not_to_be_visible()

    page.goto(f"{server.url}/#/containers/work-two")
    # Nothing else used yet: agent activity first, then name.
    expect_siblings("work-main", "work-stopped")
    page.goto(f"{server.url}/#/containers/work-stopped")
    expect(page.get_by_role("heading", name="stopped", exact=True)).to_be_visible()
    page.goto(f"{server.url}/#/containers/work-two")
    expect_siblings("work-stopped", "work-main")
    assert ("work", "work-stopped") in server.snapshots.only.visits


@pytest.mark.parametrize("surface", ["breadcrumb", "recent"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_session_titles_clamp_to_two_lines_with_full_tooltips(
    server: E2EServer, logged_in: Page, surface: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    summary = AgentSummary(
        "claude",
        "busy",
        START,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(
            SessionMark("busy", START, SESSION_ID, title=LONG_TITLE),
            SessionMark("idle", START, OTHER_ID, title=LONG_TITLE),
        ),
    )
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    page.reload()
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name=SESSION_TITLE, exact=True
    ).click()
    if surface == "recent":
        page.get_by_role("dialog").get_by_role("button", name="Recent sessions", exact=True).click()
    title = (
        page.get_by_role("dialog").locator(".ui-session-title").filter(has_text=LONG_TITLE).first
    )
    expect(title).to_have_attribute("title", LONG_TITLE)
    dimensions = title.evaluate("""el => {
        const style = getComputedStyle(el);
        return {height: el.getBoundingClientRect().height, line: parseFloat(style.lineHeight),
                scroll: el.scrollHeight, clamp: style.webkitLineClamp};
    }""")
    assert dimensions["clamp"] == "2"
    assert dimensions["line"] < dimensions["height"] <= 2 * dimensions["line"] + 1
    assert dimensions["scroll"] > dimensions["height"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_close_session_from_the_session_breadcrumb(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name=SESSION_TITLE, exact=True
    ).click()
    menu = page.get_by_role("dialog", name=SESSION_TITLE, exact=True)
    expect(menu.get_by_role("button", name="Close session…", exact=True)).to_be_visible()
    labels = [
        "Restart session",
        "Restart as…",
        "Close session…",
        "Jump to…",
        "Jump to end",
        "Recent sessions",
    ]
    assert (
        menu.get_by_role("button").evaluate_all(
            """(buttons, labels) => buttons.map(el => {
        const copy = el.cloneNode(true);
        copy.querySelectorAll('kbd, [aria-hidden=true]').forEach(n => n.remove());
        return copy.textContent.trim();
    }).filter(label => labels.includes(label))""",
            labels,
        )
        == labels
    )
    menu.get_by_role("button", name="Close session…", exact=True).click()
    confirm = page.get_by_role("dialog", name="Quick settings")
    expect(confirm).to_contain_text("Close this session?")
    assert not server.snapshots.only.runs
    confirm.get_by_role("button", name="Close session", exact=True).click()
    from tests.web_fakes import wait_until

    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[-1].argv == ["agent", "close", "work-main", SESSION_ID]


@pytest.mark.parametrize("width", [390, 1280])
def test_session_popup_lists_sessions_and_supports_dismissal_and_keyboard_navigation(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name=SESSION_TITLE, exact=True
    )
    trigger.click()
    popup = page.get_by_role("dialog", name=SESSION_TITLE, exact=True)
    expect(popup.get_by_role("link")).to_have_count(2)
    current = popup.get_by_role("link", name=SESSION_TITLE + " claude: working, 2m")
    expect(current).to_have_attribute("aria-current", "true")
    expect(current.get_by_role("img", name="claude: working, 2m")).to_be_visible()
    sibling = popup.get_by_role("link", name="hello there claude: idle, 2h")
    expect(sibling).to_be_visible()
    expect(popup.get_by_text("No session id", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button", name="Recent sessions", exact=True)).to_be_visible()
    assert_own_context(popup, absent=("Repository", "Global", "Session"))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.click()
    page.locator(".ui-dialog-scrim").click(position={"x": width - 8, "y": 820})
    expect(popup).not_to_be_visible()
    trigger.click()
    sibling.focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions/claude/{OTHER_ID}")
    expect(page.get_by_role("heading", name="hello there", exact=True)).to_be_visible()
    expect(popup).not_to_be_visible()


@pytest.mark.parametrize("width", [390, 1280])
def test_repository_actions_open_one_level_and_return(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/repos/work")
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="work", exact=True
    )
    trigger.click()
    popup = page.get_by_role("dialog", name="work", exact=True)
    actions = popup.get_by_role("button", name="Actions", exact=True)
    actions.click()
    if width == 1280:
        level = popup.get_by_role("group", name="Actions", exact=True)
        expect(level).to_be_visible()
        expect(popup.get_by_role("link", name="Open repository view", exact=True)).to_be_visible()
        expect(actions).to_have_attribute("aria-expanded", "true")
    else:
        level = popup
        expect(popup.get_by_role("button", name="Back", exact=True)).to_be_visible()
        expect(popup.get_by_role("link", name="Open repository view", exact=True)).to_have_count(0)
    expect(level.get_by_role("heading", name="Create", exact=True)).to_be_visible()
    expect(level.get_by_role("button", name="Session history", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(popup).to_be_visible()
    expect(popup.get_by_role("button", name="Session history", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button", name="Actions", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(popup).not_to_be_visible()
