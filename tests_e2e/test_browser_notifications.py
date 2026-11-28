"""Open-tab notifications over the real authenticated websocket, no push network."""

from datetime import UTC, datetime

from playwright.sync_api import Page, expect

from jailbee.state_service.protocol import UserNotification
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_hidden_waiting_notification_click_opens_session_and_resolution_closes_it(
    server: E2EServer, page: Page
) -> None:
    page.context.grant_permissions(["notifications"], origin=server.url)
    # Capture OS dispatch at the public browser boundary; permission remains real.
    # Headless Chrome has no desktop notification tray to inspect or click.
    page.add_init_script("""(() => {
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
    # Chrome focus emulation is deterministic headlessly and exercises the
    # browser's real visibility API (not a replaced document.hidden getter).
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
    other = page.context.new_page()
    other.goto("about:blank")
    other.bring_to_front()
    page.wait_for_function("() => document.hidden")
    notice = UserNotification(
        key="waiting:alpha-one:s1",
        type="waiting",
        container="alpha-one",
        session="s1",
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
    assert page.evaluate("() => window.__notices[0].testTitle") == "alpha-one needs attention"
    page.evaluate("() => window.__notices[0].onclick(new Event('click'))")
    expect(page).to_have_url(f"{server.url}/#/repos/alpha/sessions/claude/s1")
    # Waiting notices are cause-resolved, never acknowledged just by opening.
    assert source.user_notifications[notice.key].resolved is False
    source.resolve_notification(notice.key)
    page.wait_for_function("() => window.__notices[0].testClosed")
    other.close()
    cdp.detach()
