"""Open-tab notifications over the real authenticated websocket, no push network."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.state_service.protocol import UserNotification
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, open_notifications
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("width", [390, 1280])
def test_quick_menu_dismiss_all_clears_archive_but_keeps_questions(
    make_server: Callable[..., E2EServer], page: Page, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    server = make_server()
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    base = UserNotification(
        key="question:archive-test",
        type="questions",
        container="alpha-one",
        session="s1",
        title="Review deployment?",
        body="An unanswered question must stay.",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    notices = [
        base,
        replace(base, key="message:archive-test", type="agent", title="Build report"),
        replace(base, key="done:archive-test", type="action_succeeded", title="Build complete"),
        replace(base, key="failed:archive-test", type="action_failed", title="Deploy failed"),
    ]
    source = server.snapshots.only
    source.user_notifications = {notice.key: notice for notice in notices}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    trigger = page.get_by_role("button", name="Quick settings", exact=False)
    expect(page).to_have_title("(2) JailBee")
    trigger.click()
    menu = page.get_by_role("dialog", name="Quick settings", exact=True)
    rows = menu.locator(".summary-row")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Review deployment?")
    expect(rows.nth(1)).to_contain_text("Deploy failed")
    expect(menu).not_to_contain_text("Build report")
    expect(menu).not_to_contain_text("Build complete")
    expect(menu.get_by_role("button", name="All notifications (4) →")).to_be_visible()
    dismiss = menu.get_by_role("button", name="Dismiss all (3)", exact=True)
    expect(dismiss).to_have_attribute("title", "Dismiss all (3)")
    expect(dismiss).to_have_text("")
    expect(dismiss.locator("svg")).to_be_visible()
    dismiss.focus()
    dismiss.press("Enter")
    expect(menu.get_by_role("button", name="All notifications (1) →")).to_be_focused()
    # No confirmation or undo surface: the authenticated batch resolves only safe rows.
    expect(page.get_by_role("dialog")).to_have_count(1)
    expect(menu.locator(".summary-row")).to_have_count(1)
    expect(menu.locator(".summary-row")).to_contain_text("Review deployment?")
    expect(menu.get_by_role("button", name="All notifications (1) →")).to_be_visible()
    menu.get_by_role("button", name="All notifications (1) →").click()
    sheet = page.get_by_role("dialog", name="Notifications", exact=True)
    expect(sheet.locator(".notification-row")).to_have_count(1)
    expect(sheet).to_contain_text("Review deployment?")
    expect(sheet.get_by_role("button", name="Archive", exact=False)).to_have_count(0)
    assert source.user_notifications[base.key].resolved is False
    assert all(source.user_notifications[notice.key].resolved for notice in notices[1:])


@pytest.mark.parametrize("width", [390, 1280])
def test_quick_menu_notification_opens_target_without_notification_sheet(
    make_server: Callable[..., E2EServer], page: Page, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    server = make_server()
    snapshot = snapshot_of(repo_group("alpha", container("alpha-one")))
    server.push(snapshot)
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    notice = UserNotification(
        key="failed:quick-direct",
        type="action_failed",
        container="alpha-one",
        session=None,
        title="Review failed deployment",
        body="Inspect the container",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    page.get_by_role("button", name="Quick settings", exact=False).click()
    menu = page.get_by_role("dialog", name="Quick settings", exact=True)
    menu.locator(".summary-row").filter(has_text=notice.title).get_by_role("button").click()
    expect(page).to_have_url(f"{server.url}/#/containers/alpha-one")
    expect(menu).to_have_count(0)
    expect(page.get_by_role("dialog", name="Notifications", exact=True)).to_have_count(0)


def test_long_notification_detail_is_clamped_with_full_tooltip(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server()
    detail = "A long notification detail that must remain available in full. " * 20
    notice = UserNotification(
        key="waiting:alpha-one:s1",
        type="waiting",
        container="alpha-one",
        session="s1",
        title="Long notification",
        body=detail,
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    sheet = open_notifications(page)
    secondary = (
        sheet.locator(".notification-row")
        .filter(has_text="Long notification")
        .locator(".list-row-secondary")
    )
    expect(secondary).to_have_attribute("title", detail)
    assert secondary.evaluate("""el => {
        const style = getComputedStyle(el);
        return style.webkitLineClamp === '2' && el.scrollHeight > el.clientHeight &&
            el.clientHeight <= parseFloat(style.lineHeight) * 2 + 1;
    }""")


def test_attention_toast_opens_notification_target(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server()
    snapshot = snapshot_of(repo_group("alpha", container("alpha-one")))
    server.push(snapshot)
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    notice = UserNotification(
        key="agent:toast-test",
        type="agent",
        container="alpha-one",
        session=None,
        title="Agent message",
        body="Ready for review",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    toast = page.locator(".toast").filter(has_text="Agent message")
    expect(toast).to_be_visible()
    toast.get_by_role("button", name="Open", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/alpha-one")


@pytest.mark.parametrize("interaction", ["hover", "focus"])
def test_toast_expires_after_five_seconds_paused_during_interaction(
    make_server: Callable[..., E2EServer], page: Page, interaction: str
) -> None:
    server = make_server()
    snapshot = snapshot_of(repo_group("alpha", container("alpha-one")))
    server.push(snapshot)
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    page.clock.install()
    notice = UserNotification(
        key="agent:timed-toast",
        type="agent",
        container="alpha-one",
        session=None,
        title="Timed agent message",
        body="Still available in Notifications",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    toast = page.locator(".toast").filter(has_text="Timed agent message")
    expect(toast).to_be_visible()
    page.clock.run_for(2_000)
    if interaction == "hover":
        toast.hover()
    else:
        toast.get_by_role("button", name="Open", exact=True).focus()
    page.clock.run_for(10_000)
    expect(toast).to_be_visible()
    if interaction == "hover":
        page.mouse.move(0, 0)
    else:
        page.get_by_role("button", name="Quick settings", exact=False).focus()
    # Pointer/focus actions also advance real time; leave margin around the 5 s edge.
    page.clock.run_for(2_500)
    expect(toast).to_be_visible()
    page.clock.run_for(1_000)
    expect(toast).to_have_count(0)
    sheet = open_notifications(page)
    sheet.get_by_role("button", name="Archive (1)", exact=True).click()
    expect(
        sheet.locator(".notification-row").filter(has_text="Timed agent message")
    ).to_be_visible()
    assert server.snapshots.only.user_notifications[notice.key].resolved is False


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("scale", [80, 120])
def test_repository_toast_is_above_safe_area_without_a_bottom_guard(
    make_server: Callable[..., E2EServer], page: Page, width: int, scale: int
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    page.add_init_script(f"localStorage.setItem('jailbee.interfaceScale', '{scale}')")
    page.context.new_cdp_session(page).send(
        "Emulation.setSafeAreaInsetsOverride", {"insets": {"bottom": 34}}
    )
    server = make_server()
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/alpha")
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    notice = UserNotification(
        key="agent:repository-toast",
        type="agent",
        container="alpha-one",
        session=None,
        title="Repository agent message",
        body="Fully visible without a composer",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    toast = page.locator(".toast").filter(has_text="Repository agent message")
    expect(toast).to_be_visible()
    expect(page.locator(".bottom-guard")).to_have_count(0)
    box = toast.bounding_box()
    assert box is not None
    assert box["y"] >= 0
    assert box["y"] + box["height"] <= 844 - 34 - 16 * scale / 100 + 1
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= width


def test_toast_type_choice_persists_without_enabling_desktop_notifications(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server()
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/settings")
    toast_switch = page.get_by_role("switch", name="Agent messages Toast", exact=True)
    desktop_switch = page.get_by_role("switch", name="Agent messages Desktop", exact=True)
    expect(toast_switch).to_have_attribute("aria-checked", "true")
    expect(desktop_switch).to_be_disabled()
    toast_switch.click()
    expect(toast_switch).to_have_attribute("aria-checked", "false")
    page.reload()
    expect(toast_switch).to_have_attribute("aria-checked", "false")
    page.goto(f"{server.url}/#/")
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    notice = UserNotification(
        key="agent:disabled-toast",
        type="agent",
        container="alpha-one",
        session=None,
        title="Toast disabled message",
        body="History is independent of delivery choices",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    server.snapshots.only.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    expect(page.get_by_role("button", name="Quick settings", exact=False)).to_have_accessible_name(
        "Quick settings, 1 message"
    )
    expect(page.locator("button.quick-trigger .menu-button-dot")).to_have_count(0)
    expect(page).to_have_title("JailBee")
    expect(page.locator(".toast").filter(has_text=notice.title)).to_have_count(0)
    sheet = open_notifications(page)
    sheet.get_by_role("button", name="Archive (1)", exact=True).click()
    expect(sheet.locator(".notification-row").filter(has_text=notice.title)).to_be_visible()
    expect(page.locator(".toast").filter(has_text=notice.title)).to_have_count(0)
    page.keyboard.press("Escape")
    expect(sheet).not_to_be_visible()
    page.goto(f"{server.url}/#/settings")
    page.get_by_role("switch", name="Agent messages Toast", exact=True).click()
    expect(page.get_by_role("switch", name="Agent messages Toast", exact=True)).to_have_attribute(
        "aria-checked", "true"
    )
    page.goto(f"{server.url}/#/")
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    enabled_notice = replace(notice, key="agent:enabled-toast", title="Toast enabled message")
    server.snapshots.only.user_notifications[enabled_notice.key] = enabled_notice
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    expect(page.locator(".toast").filter(has_text=enabled_notice.title)).to_be_visible()


def test_hidden_waiting_notification_click_opens_session_and_resolution_closes_it(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    session_id = "33333333-3333-4333-8333-333333333333"
    home = tmp_path / "agent-home"
    project = home / "projects" / "-repos-alpha"
    project.mkdir(parents=True)
    (project / f"{session_id}.jsonl").write_text(
        json.dumps(
            {
                "uuid": "prompt-1",
                "sessionId": session_id,
                "timestamp": "2026-11-28T00:00:00Z",
                "type": "user",
                "message": {"role": "user", "content": "Waiting notification target"},
            }
        )
        + "\n"
    )
    homes = {"alpha": [("claude", home)]}
    server = make_server(agent_homes=homes.get)
    page.context.grant_permissions(["notifications"], origin=server.url)
    # Capture OS dispatch at the public browser boundary; permission remains real.
    # Headless Chrome has no desktop notification tray to inspect or click.
    page.add_init_script("""(() => {
        // This case covers native open-tab fallback, never push enrollment.
        Object.defineProperty(window, 'PushManager', {value: undefined, configurable: true});
        const NativeNotification = window.Notification;
        window.__notices = [];
        window.Notification = class extends NativeNotification {
            constructor(title, options) {
                super(title, options);
                this.testTitle = title; this.testOptions = options; this.testClosed = false;
                window.__notices.push(this);
            }
            close() { this.testClosed = true; super.close(); }
        };
    })()""")
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("() => { location.hash = '/settings' }")
    enable = page.get_by_role("switch", name="Browser notifications", exact=True)
    expect(enable).to_be_enabled()
    enable.click()
    expect(enable).to_have_attribute("aria-checked", "true")
    page.evaluate("() => { location.hash = '/' }")
    page.wait_for_function("() => document.title === 'JailBee'")
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    # Headless Chrome keeps all pages visible even after bring_to_front.
    # Drive the standard Page Visibility API seam, not application internals;
    # websocket delivery, browser permission and OS dispatch stay real.
    page.evaluate("""() => {
        Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
        Object.defineProperty(document, 'visibilityState', {
            configurable: true, get: () => 'hidden'
        });
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    notice = UserNotification(
        key="waiting:alpha-one:s1",
        type="waiting",
        container="alpha-one",
        session=session_id,
        title="alpha-one needs attention",
        body="Needs permission",
        created_at=datetime.now(UTC),
        prefix="alpha",
        agent="claude",
    )
    source = server.snapshots.only
    source.user_notifications = {notice.key: notice}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    page.wait_for_function("() => window.__notices.length === 1")
    assert page.evaluate("() => window.__notices[0].testOptions.tag") == "waiting:alpha-one:s1"
    assert page.evaluate("() => window.__notices[0].testTitle") == "one needs attention"
    assert page.evaluate("() => window.__notices[0].testClosed") is False
    source.resolve_notification(notice.key)
    page.wait_for_function("() => window.__notices[0].testClosed")
    # A later waiting episode with the same tag can notify again. Click that
    # live notification only after proving server resolution closed the first.
    source.user_notifications = {notice.key: replace(notice, created_at=datetime.now(UTC))}
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    page.wait_for_function("() => window.__notices.length === 2")
    page.evaluate("() => window.__notices[1].onclick(new Event('click'))")
    expect(page).to_have_url(f"{server.url}/#/repos/alpha/sessions/claude/{session_id}")
    expect(
        page.get_by_role("heading", name="Waiting notification target", exact=True)
    ).to_be_visible()
    # Waiting notices are cause-resolved, never acknowledged just by opening.
    assert source.user_notifications[notice.key].resolved is False
    page.goto(f"{server.url}/#/")
    page.evaluate(
        "() => { Object.defineProperty(document, 'hidden', "
        "{configurable: true, get: () => false}); }"
    )
    sheet = open_notifications(page)
    row = sheet.locator(".notification-row").filter(has_text="one needs attention")
    primary = row.locator("button.list-row-link")
    expect(primary).to_have_accessible_name("Open: one needs attention")
    expect(primary).to_be_visible()
    primary.click()
    expect(page).to_have_url(f"{server.url}/#/repos/alpha/sessions/claude/{session_id}")
