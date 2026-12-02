"""Device preferences, e-ink reading, phone layout and installable app assets."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import open_settings, pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.sessions import (
    SESSION_ID,
    SESSION_TITLE,
    append_entry,
    open_session,
    session_path,
)


@pytest.fixture(autouse=True)
def session_list_preferences(page: Page) -> None:
    """Keep these list/reader regression cases in their explicit all-sessions mode.

    Default live filtering is a Vitest case (RepoView, ContainerView).
    """
    page.add_init_script("localStorage.setItem('jailbee.liveSessionsOnly', '0')")


@pytest.fixture
def agent_home(tmp_path: Path) -> Path:
    home = tmp_path / "claude"
    fixtures = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"
    shutil.copytree(fixtures, home)
    return home


@pytest.fixture
def server(make_server: Callable[..., E2EServer], agent_home: Path) -> E2EServer:
    server = make_server(agent_homes={"work": [("claude", agent_home)]}.get)
    live = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_ID,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    return server


def test_themes_and_font_sizes_apply_and_survive_reload(logged_in: Page) -> None:
    page = logged_in
    open_settings(page)
    theme = page.get_by_role("group", name="Theme", exact=True)
    sample = page.get_by_text("The quick brown fox", exact=False)
    code = sample.locator("code")
    body_size = page.get_by_role("slider", name="Body:")
    code_size = page.get_by_role("slider", name="Code:")
    body_size.focus()
    body_size.press("Home")
    body_size.press("ArrowRight")
    code_size.focus()
    code_size.press("End")
    code_size.press("ArrowLeft")
    expect(sample).to_have_css("font-size", "13px")
    expect(code).to_have_css("font-size", "27px")

    for label, background, text in [
        ("Light", "rgb(247, 243, 234)", "rgb(35, 32, 26)"),
        ("Dark", "rgb(11, 12, 14)", "rgb(232, 230, 227)"),
    ]:
        theme.get_by_role("radio", name=label, exact=True).check()
        expect(page.locator("body")).to_have_css("background-color", background)
        expect(sample).to_have_css("color", text)
        page.reload()
        expect(theme.get_by_role("radio", name=label, exact=True)).to_be_checked()
        expect(page.locator("body")).to_have_css("background-color", background)
        expect(sample).to_have_css("color", text)
        expect(sample).to_have_css("font-size", "13px")
        expect(code).to_have_css("font-size", "27px")
        expect(body_size).to_have_value("13")
        expect(code_size).to_have_value("27")


def test_eink_mode_restores_theme_after_reload(logged_in: Page) -> None:
    page = logged_in
    open_settings(page)
    page.get_by_role("radio", name="Dark", exact=True).check()
    toggle = page.get_by_role("switch", name="E-ink mode")
    toggle.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "eink")
    expect(page.locator("html")).to_have_attribute("data-profile", "eink")
    expect(page.get_by_role("group", name="Theme", exact=True)).to_have_count(0)
    page.reload()
    expect(toggle).to_have_attribute("aria-checked", "true")
    expect(page.locator("html")).to_have_attribute("data-profile", "eink")
    toggle.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("html")).to_have_attribute("data-profile", "normal")


def test_eink_page_turns_hold_new_messages_and_refresh_snapshot(
    logged_in: Page, server: E2EServer, agent_home: Path
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 800, "height": 600})
    open_settings(page)
    page.get_by_role("switch", name="E-ink mode").click()
    page.get_by_role("link", name="JailBee", exact=False).last.click()

    # A real websocket frame is the delivery barrier; no timer or store access.
    with page.expect_websocket() as connection:
        page.reload()
    socket = connection.value
    expect(page.get_by_role("link", name="main", exact=True)).to_be_visible()
    with socket.expect_event(
        "framereceived", predicate=lambda frame: json.loads(frame).get("type") == "front_page"
    ):
        server.push(snapshot_of(repo_group("work", container("work-updated", "work"))))
    expect(page.get_by_role("link", name="updated", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Refresh", exact=True).click()
    expect(page.get_by_role("link", name="updated", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="main", exact=True)).to_have_count(0)

    path = session_path(agent_home)
    append_entry(server, path, "\n\n".join(f"Reading paragraph {n}." for n in range(40)))
    # The repository view lists no sessions; open the transcript by its URL.
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    page.reload()
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    expect(page.get_by_text("Loading…", exact=True)).to_have_count(0)
    # The reader opens on its last page. Start this page-turn exercise at the top.
    pause_reader_follow(page)
    expect(page.locator(".page-indicator")).to_have_count(0)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_function("() => window.scrollY === 0")
    start = page.evaluate("window.scrollY")
    page.locator(".tap-zone.forward").click(position={"x": 5, "y": 150})
    page.wait_for_function("previous => window.scrollY > previous", arg=start)
    forward_step = page.evaluate("window.scrollY") - start
    assert forward_step > 0
    page.locator(".tap-zone.back").click(position={"x": 5, "y": 150})
    page.wait_for_function("previous => window.scrollY === previous", arg=start)

    turns = 0
    for _ in range(50):
        before = page.evaluate("window.scrollY")
        page.locator(".tap-zone.forward").click(position={"x": 5, "y": 150})
        # Let the browser deliver scroll/layout events before measuring again.
        page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
        if page.evaluate("window.scrollY") == before:
            break
        turns += 1
    assert turns > 1
    expect(page.get_by_text("Reading paragraph 39.", exact=True)).to_be_in_viewport()
    # Page up moves by the same step as page down, so from the short last page it
    # lands between grid lines, and the walk back still ends at the top without
    # skipping content.
    previous = page.evaluate("window.scrollY")
    for _ in range(turns + 1):
        page.locator(".tap-zone.back").click(position={"x": 5, "y": 150})
        page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
        now = page.evaluate("window.scrollY")
        # Equal offsets in both directions; only the move that reaches the top may be shorter.
        assert previous - now == forward_step or now == start
        previous = now
        if now == start:
            break
    assert page.evaluate("window.scrollY") == start

    append_entry(server, path, "Held reply one.")
    expect(
        page.get_by_role("button", name="Jump to end, following paused, 1 new message", exact=True)
    ).to_be_visible()
    expect(page.get_by_text("Held reply one.", exact=True)).to_have_count(0)
    append_entry(server, path, "Held reply two.")
    held = page.get_by_role(
        "button", name="Jump to end, following paused, 2 new messages", exact=True
    )
    expect(held).to_be_visible()
    expect(page.get_by_text("Held reply two.", exact=True)).to_have_count(0)
    assert page.evaluate("window.scrollY") == start
    held.click()
    expect(held).to_have_count(0)
    expect(page.get_by_text("Held reply one.", exact=True)).to_have_count(1)
    expect(page.get_by_text("Held reply two.", exact=True)).to_have_count(1)
    expect(page.get_by_text("Held reply two.", exact=True)).to_be_in_viewport()


@pytest.mark.parametrize("profile", ["Normal", "E-ink"], ids=["normal", "eink"])
def test_phone_pages_have_no_horizontal_scroll(
    logged_in: Page, server: E2EServer, agent_home: Path, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    open_settings(page)
    if profile == "E-ink":
        page.get_by_role("switch", name="E-ink mode").click()
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("link", name="JailBee", exact=False).last.click()
    expect(page.get_by_role("heading", name="JailBee", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("link", name="work", exact=True).click()
    expect(page.get_by_role("heading", name="work", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("link", name="main", exact=True).click()
    panel = page.get_by_role("dialog", name="main")
    expect(panel).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    panel.get_by_role("button", name="Open container view").click()
    expect(page.get_by_role("heading", name="work-main", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    append_entry(server, session_path(agent_home), "```text\n" + "wide_code_" * 30 + "\n```")
    open_session(page)
    expect(page.locator("pre code")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_pwa_manifest_and_linked_icons_are_served(logged_in: Page) -> None:
    page = logged_in
    manifest_link = page.locator('link[rel="manifest"]')
    expect(manifest_link).to_have_count(1)
    manifest_url = manifest_link.evaluate("el => el.href")
    response = page.request.get(manifest_url)
    assert response.status == 200
    assert response.headers["content-type"].split(";")[0] == "application/manifest+json"
    manifest = response.json()
    assert manifest["name"] == "JailBee"
    assert manifest["display"] == "standalone"
    assert urljoin(manifest_url, manifest["start_url"]) == page.url.split("#")[0]
    assert urljoin(manifest_url, manifest["scope"]) == page.url.split("#")[0]
    assert {icon["sizes"] for icon in manifest["icons"]} == {"192x192", "512x512"}
    for icon in manifest["icons"]:
        icon_url = urljoin(manifest_url, icon["src"])
        image_response = page.request.get(icon_url)
        assert image_response.status == 200
        assert image_response.headers["content-type"] == "image/png"
        # Decode the image in Chrome: a 200 SPA fallback is not a valid icon.
        dimensions = page.evaluate(
            """async url => {
                const image = new Image();
                image.src = url;
                await image.decode();
                return `${image.naturalWidth}x${image.naturalHeight}`;
            }""",
            icon_url,
        )
        assert dimensions == icon["sizes"]
    for relation in ("icon", "apple-touch-icon"):
        link = page.locator(f'link[rel="{relation}"]')
        expect(link).to_have_count(1)
        assert link.evaluate("el => el.href") in {
            urljoin(manifest_url, icon["src"]) for icon in manifest["icons"]
        }
