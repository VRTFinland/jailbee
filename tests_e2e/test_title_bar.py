"""Browser acceptance tests for the shared signed-in title bar."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, open_settings_overlay
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID, SESSION_TITLE, SUBAGENT_ID

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"


@pytest.fixture
def chrome_server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "agent"
    shutil.copytree(FIXTURES, home)
    server = make_server(agent_homes={"work": [("claude", home)]}.get)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    return server


def test_new_session_from_breadcrumb(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
    from tests.web_fakes import wait_until

    home = tmp_path / "agent"
    shutil.copytree(FIXTURES, home)
    server = make_server(
        agent_homes={"work": [("claude", home)]}.get,
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
    )
    new_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

    def publish(*ids: str) -> None:
        live = AgentSummary(
            "claude",
            "idle",
            None,
            None,
            len(ids),
            session_ids=ids,
            sessions=tuple(SessionMark("idle", session_id=s) for s in ids),
        )
        server.push(
            snapshot_of(
                repo_group(
                    "work",
                    container(
                        "work-main",
                        "work",
                        agent_runner="claude/opus",
                        agent_status=(live,),
                    ),
                )
            )
        )

    publish(SESSION_ID)
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    page.route("**/api/containers/*/sessions", lambda route: route.abort())
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name=SESSION_TITLE, exact=True
    ).click()
    option = page.get_by_role("dialog", name=SESSION_TITLE).get_by_role(
        "button", name="New session (claude)", exact=True
    )
    assert option.count() == 1
    page.unroute_all()
    option.click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[-1].argv == ["agent", "open", "work-main"]
    publish(SESSION_ID, new_id)
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions/claude/{new_id}")
    expect(page.get_by_text("No messages yet.", exact=True)).to_be_visible()


def test_subagent_reader_settings_drawer_reaches_viewport_bottom(
    page: Page, chrome_server: E2EServer
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.goto(
        f"{chrome_server.url}/#/repos/work/sessions/claude/{SESSION_ID}/subagents/{SUBAGENT_ID}"
    )
    expect(page.get_by_role("heading", name="Review auth", exact=True)).to_be_visible()
    expect(page.locator(".agent-composer")).to_have_count(0)
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    page.wait_for_function(
        "() => document.querySelector('[role=dialog][aria-label=Settings]')"
        ".getAnimations().length === 0"
    )
    assert abs(dialog.evaluate("e => e.getBoundingClientRect().bottom") - 800) <= 1


@pytest.mark.parametrize("width", [390, 1280], ids=["phone", "desktop"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_title_bar_on_every_signed_in_view(
    page: Page, chrome_server: E2EServer, width: int, profile: str, theme: str
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.evaluate(
        "([p, t]) => { localStorage.setItem('jailbee.displayProfile', p); "
        "localStorage.setItem('jailbee.theme', t) }",
        [profile, theme],
    )
    paths = [
        ("/", "JailBee"),
        ("/repos/work", "work"),
        ("/containers/work-main", "main"),
        (f"/repos/work/sessions/claude/{SESSION_ID}", SESSION_TITLE),
        (f"/repos/work/sessions/claude/{SESSION_ID}/subagents/{SUBAGENT_ID}", "Review auth"),
        ("/settings", "Settings"),
    ]
    for path, title in paths:
        page.goto(f"{chrome_server.url}/#{path}")
        page.reload()
        bar = page.locator(".title-bar")
        # Scoped to the bar: the repository view also headlines its repository in the page.
        expect(bar.get_by_role("heading", name=title, exact=True)).to_be_visible()
        trigger = bar.get_by_role("button", name="Quick settings", exact=True)
        expect(trigger).to_be_visible()
        logo = bar.locator("button.logo img")
        expect(logo).to_be_visible()
        # The reload may still be fetching the image; settle on load or error.
        loaded = logo.evaluate(
            "img => img.complete ? img.naturalWidth : new Promise(resolve => {"
            " img.addEventListener('load', () => resolve(img.naturalWidth), {once: true});"
            " img.addEventListener('error', () => resolve(0), {once: true}); })"
        )
        assert loaded > 0
        bar_box = bar.bounding_box()
        trigger_box = trigger.bounding_box()
        assert bar_box is not None and trigger_box is not None
        # The sticky header is the 44px title row plus the 16px host row beneath it.
        assert bar_box["height"] <= 44 + 16
        row_box = page.locator(".title-bar .title-row").bounding_box()
        assert row_box is not None and row_box["height"] <= 44
        assert bar_box["x"] == 0 and bar_box["y"] == 0
        assert bar_box["width"] == width
        assert trigger_box["x"] + trigger_box["width"] >= width - 4
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_legacy_hidden_title_bar_preference_keeps_actions_reachable(
    page: Page, chrome_server: E2EServer
) -> None:
    chrome_server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work")),
            repo_group("other", container("other-main", "other")),
        )
    )
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.evaluate("localStorage.setItem('jailbee.showTitleBar', '0')")
    base = f"/repos/work/sessions/claude/{SESSION_ID}"
    for path in [
        "/",
        "/repos/work",
        "/containers/work-main",
        base,
        f"{base}/subagents/{SUBAGENT_ID}",
        "/settings",
    ]:
        page.goto(f"{chrome_server.url}/#{path}")
        page.reload()
        expect(page.locator(".title-bar")).to_be_visible()
        trigger = page.get_by_role("button", name="Quick settings")
        expect(trigger).to_be_visible()
        box = trigger.bounding_box()
        assert box is not None and box["x"] + box["width"] > 350
    for path, label, target in [
        (f"{base}/subagents/{SUBAGENT_ID}", SESSION_TITLE, base),
        (base, "work", "/repos/work"),
        ("/repos/other", "other", "/repos/work"),
    ]:
        page.goto(f"{chrome_server.url}/#{path}")
        page.get_by_role("button", name="Quick settings").click()
        expect(page.get_by_role("link", name=f"Back to {label}")).to_have_count(0)
        open_settings_overlay(page)
        expect(page.get_by_role("switch", name="Show title bar")).to_have_count(0)
        page.get_by_role("button", name="Close settings").click()
        breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
        if label == "work":
            breadcrumb.get_by_role("button", name=label, exact=True).click()
            page.get_by_role("dialog", name=label, exact=True).get_by_role(
                "link", name="Open repository view", exact=True
            ).click()
        elif label == "other":
            # The repository crumb, not the logo, lists repositories off the front page.
            breadcrumb.get_by_role("button", name=label, exact=True).click()
            popup = page.get_by_role("dialog", name=label, exact=True)
            popup.get_by_role("button", name="work", exact=True).click()
            popup.get_by_role("link", name="Open repository view", exact=True).click()
        else:
            breadcrumb.get_by_role("button", name=label, exact=True).click()
            # The row also carries its pill's name ("No status" when not live).
            page.get_by_role("dialog", name=label, exact=True).get_by_role(
                "link", name=label
            ).click()
        expect(page).to_have_url(f"{chrome_server.url}/#{target}")
        page.evaluate("localStorage.setItem('jailbee.showTitleBar', '0')")
        page.reload()
        # Let the reloaded app finish its first navigation, or it lands on top of the next goto.
        expect(page.locator(".title-bar")).to_be_visible()


@pytest.mark.parametrize("width", [390, 1280], ids=["phone", "desktop"])
@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_settings_overlay_header_stays_topmost_and_opaque_when_scrolled(
    page: Page, chrome_server: E2EServer, theme: str, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 500})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.evaluate("t => localStorage.setItem('jailbee.theme', t)", theme)
    page.reload()
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings")
    expect(dialog).to_be_visible()
    # The slide-in moves the header sideways; measure once it has settled.
    dialog.evaluate("el => Promise.all(el.getAnimations().map((a) => a.finished))")
    dialog.evaluate("el => { el.scrollTop = 600 }")
    assert dialog.evaluate("el => el.scrollTop") > 100
    result = dialog.evaluate(
        """el => {
        const header = el.querySelector('.ui-dialog-header');
        const box = header.getBoundingClientRect();
        const dialogBox = el.getBoundingClientRect();
        const ys = [box.top + 1, box.top + box.height / 2, box.bottom - 1];
        // Clear of rounded corners.
        const xs = [box.left + 24, box.left + box.width / 2, box.right - 24];
        const covered = ys.flatMap(y => xs.map(x => {
            const hit = document.elementFromPoint(x, y);
            return header.contains(hit) || hit === header;
        }));
        return {gap: box.top - dialogBox.top, covered};
    }"""
    )
    assert result["gap"] <= 1.5, result  # the dialog's own 1px border
    assert all(result["covered"]), result


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_settings_title_bar_stays_topmost_and_opaque_when_scrolled(
    page: Page, chrome_server: E2EServer, theme: str
) -> None:
    page.set_viewport_size({"width": 390, "height": 600})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.evaluate("t => localStorage.setItem('jailbee.theme', t)", theme)
    page.goto(f"{chrome_server.url}/#/settings")
    page.reload()
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    page.evaluate("window.scrollTo(0, 700)")
    page.wait_for_function("window.scrollY > 300")
    result = page.evaluate(
        """() => {
        const bar = document.querySelector('.title-bar');
        const box = bar.getBoundingClientRect();
        const probes = [box.left + 8, box.left + box.width / 2, box.right - 8].map(
            x => document.elementFromPoint(x, box.top + box.height / 2));
        const fill = getComputedStyle(bar).backgroundColor;
        return {top: box.top, topmost: probes.map(el => bar.contains(el)), fill};
    }"""
    )
    assert result["top"] == 0
    assert all(result["topmost"]), result
    assert not result["fill"].startswith("rgba(") or result["fill"].endswith(", 1)"), result


@pytest.mark.parametrize("width", [375, 430, 1280], ids=["narrow-phone", "wide-phone", "desktop"])
def test_container_actions_in_title_bar(page: Page, chrome_server: E2EServer, width: int) -> None:
    live = AgentSummary(
        "claude",
        "idle",
        None,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(SessionMark("idle", session_id=SESSION_ID),),
    )
    chrome_server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    page.set_viewport_size({"width": width, "height": 844})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.evaluate("localStorage.setItem('jailbee.sessionContainerCard', '0')")
    page.goto(f"{chrome_server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    page.reload()
    bar = page.locator(".title-bar")
    trigger = bar.get_by_role("button", name="Container actions for main")
    expect(trigger).to_be_enabled()
    expect(bar.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    assert bar.evaluate("el => el.scrollWidth <= el.clientWidth")
    follow = bar.get_by_role("button", name=re.compile(r"^Jump to end"))
    quick = bar.get_by_role("button", name="Quick settings", exact=True)
    expect(follow).to_be_in_viewport()
    expect(trigger).to_be_in_viewport()
    expect(quick).to_be_in_viewport()
    boxes = [button.bounding_box() for button in (follow, trigger, quick)]
    first, second, third = boxes
    assert first and second and third and first["x"] < second["x"] < third["x"]
    if width < 600:
        expect(trigger.locator(".chevron")).to_be_hidden()
    else:
        expect(trigger.locator(".chevron")).to_be_visible()
    trigger.click()
    menu = page.get_by_role("menu", name="Actions for main")
    expect(menu.locator('[data-container="work-main"]')).to_be_visible()
    expect(menu.get_by_role("menuitem").first).to_be_visible()
    page.keyboard.press("Escape")
    page.goto(f"{chrome_server.url}/#/settings")
    expect(
        page.locator(".title-bar").get_by_role("button", name="Container actions")
    ).to_have_count(0)
