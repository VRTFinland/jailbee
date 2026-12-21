"""Quick settings at the browser boundary, including short e-ink menu pages."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.prompt_channel import Prompt
from jailbee.quota import AccountQuota
from jailbee.quota_records import QuotaWindow
from jailbee.state_service.protocol import ActionEntry, ActionQuestion
from tests.web_fakes import START, container, repo_group, snapshot, snapshot_of, wait_until
from tests_e2e.flows import (
    log_in_with_pin,
    open_quick_settings,
    open_settings_overlay,
)
from tests_e2e.server import E2EServer
from tests_e2e.sessions import OTHER_TITLE, SESSION_ID, SESSION_TITLE, append_entry, session_path


@pytest.fixture
def reader_server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "claude"
    shutil.copytree(Path(__file__).resolve().parents[1] / "tests/fixtures/transcripts/claude", home)
    server = make_server(agent_homes={"work": [("claude", home)]}.get, clock=lambda: START)
    summary = AgentSummary(
        "claude",
        "waiting",
        START,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(SessionMark("waiting", START, SESSION_ID, SESSION_TITLE),),
    )
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    return server


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_runner_hover_requests_quota_and_stays_within_zoomed_viewport(
    reader_server: E2EServer, page: Page, tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 700})
    append_entry(reader_server, session_path(tmp_path / "claude"), "Latest opus reply")
    now = datetime.now(UTC)
    row = AccountQuota(
        agent="codex",
        account="reader-work",
        group=None,
        repos=("work",),
        containers=(),
        observed_at=now,
        windows=(QuotaWindow("seven_day", 61, now + timedelta(days=2)),),
    )
    summary = AgentSummary(
        "claude",
        "waiting",
        START,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(
            SessionMark(
                "waiting",
                START,
                SESSION_ID,
                SESSION_TITLE,
                profile="claude",
                quota_account=("codex", "reader-work", None),
            ),
        ),
    )
    native = replace(
        row,
        agent="claude",
        account="build-automation.shared-account@example.test#12345678",
        containers=("work-main",),
    )

    def publish(mark: SessionMark, proxy: AccountQuota) -> None:
        live = replace(summary, sessions=(mark,))
        reader_server.push(
            replace(
                snapshot_of(
                    repo_group("work", container("work-main", "work", agent_status=(live,)))
                ),
                quota=[native, proxy],
            )
        )

    mark = summary.sessions[0]
    publish(mark, row)
    log_in_with_pin(page, reader_server.url, reader_server.pin.current)
    wait_until(lambda: bool(reader_server.snapshots.made))
    reader_server.snapshots.only.view_rows["quota"] = [
        {
            **asdict(row),
            "display_label": "reader-work",
            "observed_at": now.isoformat(),
            "windows": [
                {
                    "name": "seven_day",
                    "used_percentage": 73,
                    "resets_at": (now + timedelta(days=2)).isoformat(),
                }
            ],
        },
        {
            **asdict(row),
            "agent": "claude",
            "account": "build-automation.shared-account@example.test#12345678",
            "display_label": "build-automation.shared-account",
            "containers": ["work-main"],
            "observed_at": now.isoformat(),
            "windows": [
                {
                    "name": "seven_day",
                    "used_percentage": 93,
                    "resets_at": (now + timedelta(days=2)).isoformat(),
                }
            ],
        },
    ]
    page.goto(f"{reader_server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    runner = page.get_by_role("button", name="Account quota", exact=True)
    expect(runner).to_contain_text("7d 61 %")
    page.evaluate("document.documentElement.style.zoom = '1.5'")
    # The collapsed composer floats above this side of the strip. Open it to
    # measure the quota target where no separate control overlaps its extension.
    if width == 390:
        page.get_by_role("button", name="Message agent", exact=True).click()
    expect(page.get_by_role("button", name="Hide composer", exact=True)).to_be_visible()
    # The pointer can land on Send as the phone composer expands.
    page.mouse.move(0, 0)
    assert runner.evaluate("""el => {
        const box = el.getBoundingClientRect();
        const size = parseFloat(getComputedStyle(el).getPropertyValue('--md-target-min'))
            * el.currentCSSZoom;
        const hit = (x, y) => el.contains(document.elementFromPoint(x, y));
        return hit(box.right - size + 2, box.bottom - 2)
            && hit(box.right - 2, box.bottom - size + 2);
    }"""), "The quota target must reach up and left to the minimum hit size"
    assert not any(query[0] == "quota" for query in reader_server.snapshots.only.view_queries)
    runner.hover()
    tooltip = page.locator("[data-quota-tooltip]")
    expect(tooltip).to_be_visible()
    expect(tooltip).to_contain_text("7d 73%")
    expect(runner).to_contain_text("7d 73 %")
    expect(tooltip.get_by_role("meter", name="codex 7-day quota")).to_have_attribute(
        "aria-valuenow", "73"
    )
    expect(tooltip.get_by_role("meter", name="claude 7-day quota")).to_have_attribute(
        "aria-valuenow", "93"
    )
    expect(
        tooltip.locator('[aria-current="true"]').get_by_role("meter", name="codex 7-day quota")
    ).to_have_count(1)
    assert tooltip.evaluate("el => el.scrollWidth <= el.clientWidth"), (
        "quota rows must not overflow the popover"
    )
    expect(tooltip.get_by_role("img", name="Updating quota")).to_have_count(0)
    assert any(query[0] == "quota" for query in reader_server.snapshots.only.view_queries)
    box = tooltip.bounding_box()
    assert box is not None and box["x"] >= 0 and box["y"] >= 0
    assert box["x"] + box["width"] <= width
    assert box["y"] + box["height"] <= 700
    tooltip.hover()
    expect(tooltip).to_be_visible()
    # The next shared tick can still contain the old passive reading and no
    # default-runner membership for this account.
    publish(mark, row)
    expect(tooltip.get_by_role("meter", name="claude 7-day quota")).to_have_attribute(
        "aria-valuenow", "93"
    )
    expect(runner).to_contain_text("7d 73 %")
    page.keyboard.press("Escape")
    expect(tooltip).to_have_count(0)
    runner.dispatch_event("pointerdown", {"pointerType": "touch"})
    runner.dispatch_event("click")
    expect(tooltip).to_be_visible()
    page.locator("h1").click()
    expect(tooltip).to_have_count(0)
    page.keyboard.press("Escape")  # The outside click also opens the session breadcrumb.

    publish(replace(mark, quota_account=None), row)
    expect(runner).to_have_text("7d —")
    runner.focus()
    expect(tooltip.get_by_role("meter", name="claude 7-day quota")).to_be_visible()
    expect(tooltip.locator('[aria-current="true"]')).to_have_count(0)
    expect(runner).to_have_text("7d —")


def test_opens_another_session_from_recent_sessions(reader_server: E2EServer, page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    other = "22222222-2222-4222-8222-222222222222"
    summary = AgentSummary(
        "claude",
        "waiting",
        START,
        None,
        2,
        session_ids=(SESSION_ID, other),
        sessions=(
            SessionMark("waiting", START, SESSION_ID, title=SESSION_TITLE),
            SessionMark("idle", START, other, title=OTHER_TITLE),
        ),
    )
    reader_server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    log_in_with_pin(page, reader_server.url, reader_server.pin.current)
    page.goto(f"{reader_server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    open_quick_settings(page)
    menu = page.get_by_role("dialog", name="Quick settings")
    session = menu.get_by_role("button", name="Session", exact=True)
    expect(session).to_be_visible()
    session.click()
    recent = menu.get_by_role("button", name="Recent sessions", exact=True)
    expect(recent).to_be_visible()
    recent.press("ArrowRight")
    expect(menu.get_by_role("button", name="Back", exact=True)).to_be_visible()
    page.keyboard.press("ArrowLeft")
    expect(recent).to_be_focused()
    recent.click()
    row = menu.get_by_role("button", name=OTHER_TITLE, exact=False)
    expect(row).to_be_focused()
    expect(row.get_by_role("img", name="idle", exact=True)).to_be_visible()
    row.press("Enter")
    expect(menu).not_to_be_visible()
    expect(page.get_by_role("heading", name=OTHER_TITLE, exact=True)).to_be_visible()


@pytest.mark.parametrize("surface", ["reader", "container", "dashboard"])
def test_menu_structure_and_keyboard_order(
    reader_server: E2EServer, page: Page, surface: str
) -> None:
    log_in_with_pin(page, reader_server.url, reader_server.pin.current)
    path = {
        "reader": f"/repos/work/sessions/claude/{SESSION_ID}",
        "container": "/containers/work-main",
        "dashboard": "/",
    }[surface]
    page.goto(f"{reader_server.url}/#{path}")
    heading = {"reader": SESSION_TITLE, "container": "main", "dashboard": "JailBee"}[surface]
    expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
    open_quick_settings(page)
    menu = page.get_by_role("dialog", name="Quick settings")
    display = menu.get_by_role("group", name="Display shortcuts")
    width = menu.get_by_role("slider", name="Content width")
    notifications = menu.get_by_role("group", name="Notifications", exact=True)
    expect(menu.get_by_role("group", name="Quick actions")).to_have_count(0)
    expect(menu.get_by_role("button", name="Session", exact=True)).to_have_count(
        1 if surface == "reader" else 0
    )
    expect(display).to_be_visible()
    expect(width).to_have_count(0)
    # No container card (#239): container actions live in the breadcrumb and card menus.
    expect(menu.locator("[data-container]")).to_have_count(0)
    expect(menu.get_by_role("button", name="Actions for main", exact=False)).to_have_count(0)
    expect(notifications).to_be_visible()
    expect(notifications.get_by_text("No notifications.", exact=True)).to_be_visible()
    source = reader_server.snapshots.only
    source.entries[77] = ActionEntry(
        77,
        ["restart", "work-main"],
        "/repos/work",
        "work-main",
        "terminal-id",
        "none",
        "/repos/work",
        "work",
        state="running",
    )
    current = source.latest()
    assert current is not None
    reader_server.push(current)
    running = notifications.get_by_role("region", name="Running", exact=True)
    expect(running.locator(".notification-row")).to_contain_text("restart")
    groups = [display, notifications]
    for first, second in pairwise(groups):
        assert first.evaluate(
            "(el, other) => !!(el.compareDocumentPosition(other) & "
            "Node.DOCUMENT_POSITION_FOLLOWING)",
            second.element_handle(),
        )
    page.keyboard.press("Home")
    theme = display.get_by_role("button", name="Theme:", exact=False)
    expect(theme).to_be_focused()
    page.keyboard.press("Tab")
    expect(display.get_by_role("button", name="Decrease scale", exact=False)).to_be_focused()
    page.keyboard.press("Tab")
    expect(display.get_by_role("button", name="Increase scale", exact=False)).to_be_focused()
    page.keyboard.press("Tab")
    compact = display.get_by_role("button", name="Compact transcript", exact=True)
    if surface == "reader":
        expect(compact).to_be_focused()
        expect(compact).to_have_attribute("aria-pressed", "false")
        page.keyboard.press("Tab")
    else:
        expect(compact).to_have_count(0)
    settings = display.get_by_role("button", name="Settings", exact=True)
    expect(settings).to_be_focused()
    expect(settings).to_have_attribute("title", "Settings · F2")
    # On a reader, Session sits between Settings and the notifications.
    page.keyboard.press("ArrowDown")
    if surface == "reader":
        expect(menu.get_by_role("button", name="Session", exact=True)).to_be_focused()
        page.keyboard.press("ArrowDown")
    expect(running.locator(".list-row-link")).to_be_focused()
    page.keyboard.press("ArrowUp")
    if surface == "reader":
        page.keyboard.press("ArrowUp")
    expect(settings).to_be_focused()
    settings.click()
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_be_visible()


def test_quota_row_opens_accounts(server: E2EServer, logged_in: Page) -> None:
    now = datetime.now(UTC)
    row = AccountQuota(
        agent="claude",
        account="example@example.test",
        group="team",
        repos=("alpha",),
        containers=("alpha-one",),
        observed_at=now,
        windows=(QuotaWindow("five_hour", 91, now + timedelta(hours=2)),),
    )
    server.push(snapshot("alpha-one"))
    data = asdict(row)
    data["display_label"] = "example"
    data["observed_at"] = now.isoformat()
    data["windows"] = [
        {
            "name": "five_hour",
            "used_percentage": 91,
            "resets_at": (now + timedelta(hours=2)).isoformat(),
        }
    ]
    wait_until(lambda: bool(server.snapshots.made))
    server.snapshots.only.view_rows["quota"] = [data]
    open_quick_settings(logged_in)
    panel = logged_in.get_by_role("dialog", name="Quick settings")
    quota = panel.get_by_role("button", name="Quota for claude example@example.test")
    expect(quota).to_be_visible()
    expect(quota).to_contain_text("91%")
    quota.click()
    expect(logged_in.get_by_role("dialog", name="Accounts")).to_be_visible()


def test_quick_settings_number_keys_do_not_open_breadcrumbs(logged_in: Page) -> None:
    page = logged_in
    open_quick_settings(page)
    url = page.url
    quick = page.get_by_role("dialog", name="Quick settings", exact=True)
    for key in ("1", "2", "3", "4"):
        page.keyboard.press(key)
        expect(quick).to_be_visible()
        expect(page.get_by_role("dialog")).to_have_count(1)
        expect(page).to_have_url(url)


def test_repository_quota_shows_accounts_from_all_repositories(
    server: E2EServer, logged_in: Page
) -> None:
    now = datetime.now(UTC)
    other = AccountQuota(
        agent="claude",
        account="other",
        group=None,
        repos=("beta",),
        containers=("beta-one",),
        observed_at=now,
        windows=(),
    )
    local = replace(other, account="local", repos=("alpha",), containers=("alpha-one",))
    view = snapshot_of(
        repo_group("alpha", container("alpha-one")),
        repo_group("beta", container("beta-one", repo="beta")),
    )
    server.push(replace(view, quota=[other, local]))
    wait_until(lambda: bool(server.snapshots.made))
    server.snapshots.only.view_rows["quota"] = [
        {**asdict(row), "display_label": row.account, "observed_at": now.isoformat()}
        for row in (other, local)
    ]
    logged_in.goto(server.url + "/#/repos/alpha")
    open_quick_settings(logged_in)
    panel = logged_in.get_by_role("dialog", name="Quick settings")
    expect(panel.get_by_role("button", name="Quota for claude local")).to_be_visible()
    expect(panel.get_by_role("button", name="Quota for claude other")).to_be_visible()
    rows = panel.locator('[aria-label="Quota"] button')
    expect(rows.first).to_have_attribute("aria-label", "Quota for claude local")
    expect(rows.first).to_have_attribute("aria-current", "true")
    expect(rows.nth(1)).not_to_have_attribute("aria-current", "true")


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_title_bar_panel_tracks_its_trigger_target_size(logged_in: Page, theme: str) -> None:
    page = logged_in
    page.evaluate(
        """theme => {
        localStorage.setItem('jailbee.theme', theme);
        localStorage.setItem('jailbee.interfaceScale', '100');
    }""",
        theme,
    )
    page.reload()
    trigger = page.get_by_role("button", name="Quick settings", exact=True)
    expect(trigger).to_be_visible()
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
    # The sticky header is the 44px title row plus the 16px host row beneath it.
    assert bar_box["height"] <= 44 + 16
    row_box = page.locator(".title-bar .title-row").bounding_box()
    assert row_box is not None and row_box["height"] <= 44
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    panel_box = panel.bounding_box()
    assert panel_box is not None
    assert abs(panel_box["x"] + panel_box["width"] - icon_box["x"] - icon_box["width"]) < 1
    assert panel_box["x"] + panel_box["width"] <= width


@pytest.mark.parametrize("profile", ["normal", "eink"])
@pytest.mark.parametrize("width", [390, 1280])
def test_lean_menu_fits_and_opens_settings(logged_in: Page, profile: str, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 240})
    page.context.new_cdp_session(page).send(
        "Emulation.setSafeAreaInsetsOverride", {"insets": {"bottom": 34}}
    )
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    assert panel.evaluate("""el => el.getBoundingClientRect().bottom <=
        innerHeight - 34 + 1""")
    for name in ("Log out", "Theme: Auto", "Increase body font size"):
        expect(panel.get_by_role("button", name=name, exact=True)).to_have_count(0)
    if profile == "normal":
        expect(panel.get_by_role("button", name="Next settings page")).to_be_hidden()
        panel.get_by_role("button", name="Settings", exact=True).scroll_into_view_if_needed()
    else:
        next_page = panel.get_by_role("button", name="Next settings page")
        expect(next_page).to_be_visible()
        expect(panel.get_by_role("button", name="Settings", exact=True)).to_be_visible()
        expect(panel.get_by_role("button", name="Theme:", exact=False)).to_have_count(0)
        next_page.click()
        expect(panel.get_by_role("button", name="Previous settings page")).to_be_enabled()
    page.keyboard.press("Escape")
    open_settings_overlay(page)
    expect(page.get_by_role("slider", name="Body:")).to_be_visible()
    expect(page.get_by_role("switch", name="Show thinking")).to_be_visible()


def test_escape_on_trigger_closes_open_menu(logged_in: Page) -> None:
    page = logged_in
    open_quick_settings(page)
    icon = page.get_by_role("button", name="Quick settings", exact=True, include_hidden=True)
    icon.focus()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog", name="Quick settings")).to_have_count(0)
    expect(icon).to_be_focused()


@pytest.mark.parametrize("width", [390, 1280])
def test_long_notification_list_scrolls_under_pinned_controls_with_three_buttons_at_most(
    make_server: Callable[..., E2EServer], page: Page, width: int
) -> None:
    """#239: shortcuts, quota and the heading with Dismiss all stay; only the list scrolls."""
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 700})
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only

    def entry(entry_id: int, state: str, output: str = "") -> ActionEntry:
        return ActionEntry(
            entry_id,
            ["restart", f"alpha-one-{entry_id}"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            state=state,  # type: ignore[arg-type]  # callers pass literal states
            finished=state not in ("running", "awaiting"),
            output=output,
        )

    # A question with a log and Stop is the busiest row: Stop, ⋮ (Answer, Show log) and X.
    source.entries[1] = entry(1, "awaiting", "Checking\n")
    source.questions[1] = ActionQuestion(1, 1, Prompt(1, "confirm", "Merge alpha-one?"), True)
    source.entries[2] = entry(2, "running", "Working\n")
    for entry_id in range(3, 33):
        source.entries[entry_id] = entry(entry_id, "failed", "boom\n")
    server.push(snapshot("alpha-one"))
    open_quick_settings(page)
    menu = page.get_by_role("dialog", name="Quick settings")
    notifications = menu.get_by_role("group", name="Notifications", exact=True)
    rows = notifications.locator(".notification-row")
    expect(rows).to_have_count(32)
    dismiss_all = notifications.get_by_role("button", name="Dismiss all (31)", exact=True)
    shortcuts = menu.get_by_role("group", name="Display shortcuts")
    scroller = notifications.locator(".notification-scroll")
    assert scroller.evaluate("el => el.scrollHeight > el.clientHeight + 100")
    menu_box = menu.bounding_box()
    assert menu_box is not None and menu_box["y"] + menu_box["height"] <= 700 + 1
    rows.last.scroll_into_view_if_needed()
    expect(rows.last).to_be_in_viewport()
    assert scroller.evaluate("el => el.scrollTop") > 0
    expect(dismiss_all).to_be_in_viewport()
    expect(shortcuts).to_be_in_viewport()
    question = rows.filter(has_text="Merge one?")
    names = question.locator(".list-row-trailing button").evaluate_all(
        "buttons => buttons.map(b => b.getAttribute('aria-label'))"
    )
    assert names == ["Stop: Merge one?", "Actions for Merge one?", "Dismiss Merge one?"]
    counts = rows.evaluate_all(
        "rows => rows.map(r => r.querySelectorAll('.list-row-trailing button').length)"
    )
    assert max(counts) <= 3
    # Every row's controls fit inside the menu, at phone width too.
    overflow = rows.evaluate_all(
        "rows => rows.filter(r => r.scrollWidth > r.clientWidth + 1).length"
    )
    assert overflow == 0
