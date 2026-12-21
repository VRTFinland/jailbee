"""Read hand-written agent sessions through the real server in Chrome."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.state_service.protocol import ActionEntry
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import (
    log_in_with_pin,
    open_notifications,
    open_quick_settings,
    open_settings,
    pause_reader_follow,
)
from tests_e2e.server import E2EServer
from tests_e2e.sessions import (
    OTHER_TITLE,
    SESSION_ID,
    SESSION_TITLE,
    SUBAGENT_ID,
    append_entry,
    open_card,
    open_container_view,
    open_session,
    session_path,
)

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"


@pytest.fixture(autouse=True)
def session_list_preferences(page: Page) -> None:
    """Keep these list/reader regression cases in their explicit all-sessions mode.

    Default live filtering is a Vitest case (RepoView, ContainerView).
    """
    # Keep dashboard preferences out of the gallery's opaque-origin Mermaid frame.
    page.add_init_script(
        "if (window === window.top) localStorage.setItem('jailbee.liveSessionsOnly', '0')"
    )


@pytest.fixture
def agent_home(tmp_path: Path) -> Path:
    home = tmp_path / "claude"
    shutil.copytree(FIXTURES, home)
    return home


@pytest.fixture
def server(make_server: Callable[..., E2EServer], agent_home: Path) -> E2EServer:
    server = make_server(agent_homes={"work": [("claude", agent_home)]}.get)
    live = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_ID,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    return server


@pytest.fixture(
    params=[{"width": 1280, "height": 800}, {"width": 390, "height": 844}], ids=["desktop", "phone"]
)
def session_page(logged_in: Page, request: pytest.FixtureRequest) -> Page:
    logged_in.set_viewport_size(request.param)
    return logged_in


def assert_no_horizontal_scroll(page: Page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("history", [False, True], ids=["container", "repository"])
def test_long_session_titles_stay_on_one_line(
    session_page: Page, server: E2EServer, history: bool
) -> None:
    page = session_page
    title = "Investigate a very long session title with many detailed follow-up questions " * 4
    payload = {
        "container": "work-main",
        "repo": "work",
        "total": 0,
        "limit": 20,
        "offset": 0,
        "sessions": [
            {
                "session_id": SESSION_ID,
                "agent": "claude",
                "live": True,
                "title": title,
                "last_activity": None,
                "models": [],
            }
        ],
    }
    page.route("**/api/**/sessions", lambda route: route.fulfill(json=payload))
    page.route(
        "**/api/**/sessions/history?*",
        lambda route: route.fulfill(json={**payload, "sessions": []}),
    )
    path = "/repos/work/sessions" if history else "/containers/work-main"
    page.goto(f"{server.url}/#{path}")
    row = page.locator("li.session").first
    expect(row).to_be_visible()
    expect(row.locator(".title")).to_have_attribute("title", title)
    dimensions = row.locator(".list-row-title").evaluate("""el => {
        const style = getComputedStyle(el);
        return {height: el.getBoundingClientRect().height, line: parseFloat(style.lineHeight),
            overflow: style.textOverflow, width: el.clientWidth, full: el.scrollWidth};
    }""")
    assert dimensions["height"] <= dimensions["line"] + 1
    assert dimensions["overflow"] == "ellipsis"
    assert dimensions["full"] > dimensions["width"]
    assert_no_horizontal_scroll(page)


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_container_rows_search_and_paging_match_the_gallery(
    session_page: Page, server: E2EServer, tmp_path: Path, theme: str
) -> None:
    page = session_page
    page.evaluate("t => localStorage.setItem('jailbee.theme', t)", theme)
    page.goto(f"{server.url}/#/containers/work-main")
    page.reload()
    row = page.get_by_role("listitem").filter(has=page.get_by_role("link", name=SESSION_TITLE))
    expect(row).to_be_visible()
    chip = row.get_by_text("live", exact=True)
    expect(
        row.locator(".status-icon-normal" if theme != "eink" else ".status-icon-eink")
    ).to_be_visible()
    expect(
        row.locator(".status-icon-eink" if theme != "eink" else ".status-icon-normal")
    ).to_be_hidden()
    expect(row.get_by_role("link")).to_have_accessible_name(
        re.compile(r"Login bug fix live claude .+claude-opus-5-5")
    )
    search = page.get_by_role("searchbox", name="Search earlier sessions")
    expect(search).to_be_visible()
    previous = page.get_by_role("button", name="Previous earlier sessions", include_hidden=True)
    expect(previous).to_be_disabled()
    pager = page.get_by_role("navigation", name="Earlier sessions", exact=True)
    assert pager.evaluate("""el => {
        const row = el.getBoundingClientRect();
        const children = [...el.children].map(child => child.getBoundingClientRect());
        return Math.abs((children[0].left - row.left)
            - (row.right - children.at(-1).right)) <= 1;
    }""")
    for button in pager.get_by_role("button", include_hidden=True).all():
        expect(button).to_have_text("")
        expect(button.locator("svg")).to_be_visible()
    css = (
        "el => { const s = getComputedStyle(el); return [s.backgroundColor, s.color, "
        "s.borderRadius, s.borderColor, s.minHeight] }"
    )
    row_look = row.evaluate(css)
    chip_look = chip.locator("..").evaluate(css)
    field_look = search.evaluate(css)
    button_look = previous.evaluate(css)
    assert_no_horizontal_scroll(page)
    page.screenshot(path=tmp_path / f"container-{theme}.png", full_page=True)

    # The metadata is still part of the route's hit target, not just the title.
    meta, box = row.locator(".meta").bounding_box(), row.bounding_box()
    assert meta and box
    row.click(position={"x": meta["x"] - box["x"] + 4, "y": meta["y"] - box["y"] + 4})
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()

    page.goto(f"{server.url}/#/ui")
    label = {"light": "Light", "dark": "Dark", "eink": "E-ink"}[theme]
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {label} theme, normal profile", exact=True
    )
    reference_row = panel.get_by_role("listitem").filter(has_text="fix-issue-165")
    assert row_look == reference_row.evaluate(css)
    assert chip_look == panel.locator('[data-status="running"]').first.evaluate(css)
    assert field_look == panel.get_by_role("textbox", name="Container name", exact=True).evaluate(
        css
    )
    assert button_look == panel.get_by_role(
        "button", name="Previous earlier sessions", exact=True, include_hidden=True
    ).evaluate(css)
    panel.screenshot(path=tmp_path / f"gallery-{theme}.png")


def test_container_lists_its_sessions_and_the_repository_view_none(session_page: Page) -> None:
    page = session_page
    page.get_by_role("link", name="work", exact=True).click()
    # Sessions belong to the container view; the repository view lists none.
    expect(page.locator('[data-container="work-main"]')).to_be_visible()
    expect(page.locator("li.session")).to_have_count(0)
    expect(page.get_by_role("link", name=SESSION_TITLE)).to_have_count(0)
    assert_no_horizontal_scroll(page)

    open_card(page)
    expect(page.get_by_role("link", name=OTHER_TITLE)).to_have_count(0)
    expect(
        page.get_by_role("listitem").filter(has=page.get_by_role("link", name=SESSION_TITLE))
    ).to_contain_text("live")
    assert_no_horizontal_scroll(page)
    open_session(page)
    expect(page.get_by_text("I'll read the file.", exact=True)).to_be_visible()
    expect(page.get_by_text("Done.", exact=True)).to_be_visible()
    assert_no_horizontal_scroll(page)


@pytest.mark.browser_context_args(has_touch=True)
def test_activity_popover_follows_running_subagent(
    session_page: Page, server: E2EServer, agent_home: Path
) -> None:
    page = session_page
    phone = page.viewport_size == {"width": 390, "height": 844}
    if phone:
        page.set_viewport_size({"width": 320, "height": 700})
    live = AgentSummary(
        "claude",
        "waiting",
        None,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(
            SessionMark(
                "waiting", session_id=SESSION_ID, context_tokens=124_000, context_window=200_000
            ),
        ),
    )
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    path = session_path(agent_home)
    long_word = "x" * 180
    with path.open("a") as stream:
        turn = (agent_home / "follow-subagents" / "current-turn.jsonl").read_text()
        records = [line for line in turn.splitlines() if '"turn_duration"' not in line]
        stream.write(
            "\n".join(records).replace("Review the fixtures", f"Review the fixtures {long_word}")
            + "\n"
        )
    directory = path.with_suffix("") / "subagents"
    (directory / f"agent-{SUBAGENT_ID}.meta.json").write_text(
        json.dumps({"agentType": "Explore", "toolUseId": "toolu_reviewer", "isBuiltIn": True})
    )
    finished = directory / "agent-ab00000000000003"
    finished.with_suffix(".jsonl").touch()
    finished.with_suffix(".meta.json").write_text(json.dumps({"toolUseId": "toolu_finished"}))
    open_container_view(page)
    open_session(page)
    button = page.get_by_role("button", name=re.compile("waiting for you.*subagent.*running"))
    expect(button).to_be_visible()
    menu = page.get_by_role("menu", name="Subagents")
    row = menu.get_by_role("menuitem", name=re.compile("Review the fixtures"))
    done = menu.get_by_role("menuitem", name=re.compile("Check old tests"))
    button_box = button.bounding_box()
    dot_box = button.locator(".activity-dot").bounding_box()
    ring = button.locator(".subagent-ring")
    ring_box = ring.bounding_box()
    used = page.get_by_role("progressbar", name="Context usage").get_by_text("124k", exact=True)
    expect(used).to_be_visible()
    used_box = used.bounding_box()
    assert button_box and dot_box and ring_box and used_box
    assert ring_box == dot_box
    expect(ring).to_have_css("animation-name", "none")
    assert ring_box["x"] + ring_box["width"] < used_box["x"]
    if phone:
        button.tap()
    else:
        button.focus()
        button.press("Enter")
    expect(menu).to_be_visible()
    if not phone:
        expect(row).to_be_focused()
        completed = menu.get_by_role("menuitem", name="Completed (1)")
        expect(done).to_have_count(0)
        page.keyboard.press("ArrowDown")
        expect(completed).to_be_focused()
        page.keyboard.press("Enter")
        page.keyboard.press("ArrowDown")
        expect(done).to_be_focused()
        page.keyboard.press("Home")
        expect(row).to_be_focused()
        page.keyboard.press("Escape")
        expect(menu).to_have_count(0)
        expect(button).to_be_focused()
        expect(button).to_have_css("outline-width", "2px")
        page.keyboard.press("Space")
        expect(row).to_be_focused()

    menu_box = menu.bounding_box()
    assert menu_box is not None
    gap = button_box["y"] - (menu_box["y"] + menu_box["height"])
    assert 0 <= gap <= 8, f"Activity menu is {gap}px above the indicator"
    assert menu_box["x"] >= 0 and menu_box["x"] + menu_box["width"] <= page.evaluate("innerWidth")
    description = menu.get_by_text(long_word, exact=False)
    assert description.evaluate("node => getComputedStyle(node).textOverflow === 'ellipsis'")
    row_box = row.bounding_box()
    assert row_box is not None
    if page.evaluate("matchMedia('(pointer: fine)').matches"):
        assert 32 <= row_box["height"] <= 36
    else:
        assert row_box["height"] >= 44
    assert_no_horizontal_scroll(page)
    outside = page.touchscreen.tap if phone else page.mouse.click
    outside(10, 10)
    expect(menu).to_have_count(0)

    if phone:
        button.tap()
        row.tap()
    else:
        button.press("Enter")
        expect(row).to_be_focused()
        page.keyboard.press("Enter")
    expect(page.get_by_text("Review it.", exact=True)).to_be_visible()
    append_entry(server, directory / f"agent-{SUBAGENT_ID}.jsonl", "Popover live reply.")
    expect(page.get_by_text("Popover live reply.", exact=True)).to_be_visible()


def test_shell_activity_reveals_exact_call_from_any_composer_height(
    session_page: Page, agent_home: Path
) -> None:
    page = session_page
    records = (agent_home / "follow-shells" / "current-turn.jsonl").read_text().splitlines()
    with session_path(agent_home).open("a") as stream:
        for line in records[7:10]:
            record = json.loads(line)
            record.update(timestamp=datetime.now(UTC).isoformat(), sessionId=SESSION_ID)
            stream.write(json.dumps(record) + "\n")
    open_container_view(page)
    open_session(page)
    trigger = page.get_by_role("button", name=re.compile("1 shell running"))
    menu = page.get_by_role("menu", name="Shells")
    field = page.get_by_role("textbox", name="Message agent")
    show = page.get_by_role("button", name="Message agent", exact=True)
    expect(field.or_(show)).to_be_visible()
    if show.is_visible():
        show.click()
    expect(field).to_be_visible()
    expect(trigger).to_be_visible()
    call = page.get_by_role("button", name=re.compile("Run the full Python suite"))
    expect(call).to_have_attribute("aria-expanded", "false")
    for state in ("one line", "growing", "hidden"):
        if state == "growing":
            field.fill("one\ntwo\nthree\nfour\nfive")
        elif state == "hidden":
            page.get_by_role("button", name="Hide composer").click()
            expect(field).to_have_count(0)
        anchor = trigger.bounding_box()
        trigger.click()
        expect(menu).to_be_visible()
        popup = menu.bounding_box()
        assert anchor is not None and popup is not None
        gap = anchor["y"] - popup["y"] - popup["height"]
        assert 0 <= gap <= 8, f"Activity menu is {gap}px above the {state} composer indicator"
        assert popup["y"] >= 0
        if state != "hidden":
            page.keyboard.press("Escape")
            expect(menu).to_have_count(0)
    menu.get_by_role("menuitem", name=re.compile("Run the full Python suite")).click()
    expect(menu).to_have_count(0)
    expect(call).to_have_attribute("aria-expanded", "true")
    expect(call).to_be_in_viewport()


@pytest.mark.parametrize("available", [True, False], ids=["reveal", "inline-fallback"])
def test_shell_activity_in_compact_mode(
    session_page: Page, server: E2EServer, agent_home: Path, available: bool
) -> None:
    page = session_page
    page.emulate_media(reduced_motion="reduce")
    if available:
        append_entry(server, session_path(agent_home), "Earlier transcript paragraph.\n\n" * 40)
    records = (agent_home / "follow-shells" / "current-turn.jsonl").read_text().splitlines()
    with session_path(agent_home).open("a") as stream:
        for line in records[7:10]:
            record = json.loads(line)
            record.update(timestamp=datetime.now(UTC).isoformat(), sessionId=SESSION_ID)
            stream.write(json.dumps(record) + "\n")
    if not available:

        def omit_call(route: Route) -> None:
            response = route.fetch()
            payload = response.json()
            payload["entries"] = [
                entry for entry in payload["entries"] if entry.get("call_id") != "toolu_suite"
            ]
            route.fulfill(response=response, json=payload)

        page.route(f"**/sessions/claude/{SESSION_ID}?meta=*", omit_call)
    open_container_view(page)
    open_session(page)
    open_quick_settings(page)
    compact = page.get_by_role("button", name="Compact transcript", exact=True)
    compact.click()
    expect(compact).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")
    trigger = page.get_by_role("button", name=re.compile("1 shell running"))
    call = page.get_by_role("button", name=re.compile("Run the full Python suite"))
    if available:
        expect(call).to_have_attribute("aria-expanded", "false")
        pause_reader_follow(page, from_end=False)
        expect(call).not_to_be_in_viewport()
    else:
        expect(call).to_have_count(0)
    trigger.click()
    menu = page.get_by_role("menu", name="Shells")
    row = menu.get_by_role("menuitem", name=re.compile("Run the full Python suite"))
    row.click()
    if available:
        expect(menu).to_have_count(0)
        expect(call).to_have_attribute("aria-expanded", "true")
        expect(call).to_be_in_viewport()
    else:
        expect(menu).to_be_visible()
        expect(row).to_have_attribute("aria-expanded", "true")
        expect(menu.get_by_role("status")).to_contain_text("uv run pytest")
        page.keyboard.press("Escape")
    open_quick_settings(page)
    expect(page.get_by_role("button", name="Compact transcript", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    assert page.evaluate("localStorage.getItem('jailbee.compactTranscript')") == "1"


def test_markdown_code_folded_tools_and_subagent_transcript(
    session_page: Page, server: E2EServer, agent_home: Path
) -> None:
    page = session_page
    append_entry(
        server,
        session_path(agent_home),
        "## Result\n\nA **working** fix.\n\n```python\ndef verified():\n    return True\n```",
    )
    open_container_view(page)
    open_session(page)
    expect(page.get_by_role("heading", name="Result", exact=True)).to_be_visible()
    expect(page.locator("strong", has_text="working")).to_be_visible()
    expect(page.locator("pre code").filter(has_text="def verified():")).to_be_visible()
    read = page.get_by_role("button", name="Read /work/repo/auth.py", exact=True)
    expect(read).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_text("def login():", exact=False)).to_have_count(0)
    read.click()
    expect(read).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_text("def login():", exact=False)).to_be_visible()
    assert_no_horizontal_scroll(page)
    page.get_by_role("link", name="Subagent: Review auth", exact=True).click()
    expect(page.get_by_text("Review it.", exact=True)).to_be_visible()
    expect(page.get_by_text("Looks fine.", exact=True)).to_be_visible()
    path = session_path(agent_home)
    subagent_path = path.with_suffix("") / "subagents" / f"agent-{SUBAGENT_ID}.jsonl"
    append_entry(server, path, "Parent reply while reading the subagent.")
    # A positive message on the active subscription settles before absence is checked.
    append_entry(server, subagent_path, "Live subagent reply.")
    expect(page.get_by_text("Live subagent reply.", exact=True)).to_be_visible()
    expect(page.get_by_text("Parent reply while reading the subagent.", exact=True)).to_have_count(
        0
    )
    assert_no_horizontal_scroll(page)
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name=SESSION_TITLE, exact=True
    ).click()
    # The row also carries its pill's name ("No status" when not live).
    page.get_by_role("dialog", name=SESSION_TITLE, exact=True).get_by_role(
        "link", name=SESSION_TITLE
    ).click()
    expect(page.get_by_text("Done.", exact=True)).to_be_visible()
    expect(page.get_by_text("Parent reply while reading the subagent.", exact=True)).to_be_visible()
    append_entry(server, path, "Live parent reply after returning.")
    expect(page.get_by_text("Live parent reply after returning.", exact=True)).to_be_visible()


def test_live_append_and_latest_answer_jump(
    session_page: Page, server: E2EServer, agent_home: Path
) -> None:
    page = session_page
    path = session_path(agent_home)
    # A long prompt makes the newest answer genuinely outside the viewport.
    append_entry(
        server, path, "\n\n".join(f"Context paragraph {n}." for n in range(50)), role="user"
    )
    open_container_view(page)
    open_session(page)
    # The reader opens at the end; explicitly scroll up to exercise held updates.
    page.mouse.wheel(0, -1500)
    page.wait_for_function(
        "() => document.querySelector('.transcript').getBoundingClientRect().bottom "
        "> innerHeight + 500"
    )
    append_entry(server, path, "An initial live reply.")
    expect(page.get_by_text("An initial live reply.", exact=True)).to_have_count(1)
    append_entry(server, path, "The newest live reply.")
    reply = page.get_by_text("The newest live reply.", exact=True)
    expect(reply).to_have_count(1)
    expect(reply).not_to_be_in_viewport()
    page.get_by_role("button", name="Jump to end,", exact=False).click()
    expect(page.get_by_text("An initial live reply.", exact=True)).to_be_in_viewport()
    expect(reply).to_be_in_viewport()
    expect(page.get_by_role("button", name="Jump to end", exact=True)).to_be_visible()
    expect(page.get_by_text("Done.", exact=True)).not_to_be_in_viewport()
    assert_no_horizontal_scroll(page)


def test_manual_scroll_to_end_rearms_follow(
    session_page: Page, server: E2EServer, agent_home: Path
) -> None:
    page = session_page
    path = session_path(agent_home)
    append_entry(server, path, "\n\n".join(f"Old paragraph {n}." for n in range(50)))
    open_container_view(page)
    open_session(page)
    pause_reader_follow(page)
    page.mouse.wheel(0, 100000)
    expect(page.get_by_role("button", name="Jump to end", exact=True)).to_have_attribute(
        "data-variant", "text"
    )
    expect(page.locator(".jump-latest")).to_have_count(0)
    append_entry(server, path, "A reply after manual scrolling.")
    expect(page.get_by_text("A reply after manual scrolling.", exact=True)).to_be_in_viewport()
    expect(page.locator(".jump-latest")).to_have_count(0)


def test_thinking_is_hidden_until_enabled_in_settings(session_page: Page) -> None:
    page = session_page
    open_container_view(page)
    open_session(page)
    expect(page.get_by_text("Read auth.py first.", exact=True)).to_have_count(0)
    open_settings(page)
    page.get_by_role("switch", name="Show thinking").check()
    page.go_back()
    # Shown expanded, its text fetched without a click; the reader may collapse it.
    expect(page.get_by_text("Read auth.py first.", exact=True)).to_be_visible()
    page.locator(".entry.thinking").first.get_by_role("button", name="Thinking").click()
    expect(page.get_by_text("Read auth.py first.", exact=True)).to_have_count(0)
    expect(page.get_by_text("Done.", exact=True)).to_be_visible()
    assert_no_horizontal_scroll(page)


def test_follow_resumes_after_restart_without_losing_or_duplicating_entries(
    session_page: Page, server: E2EServer, agent_home: Path, browser_errors: BrowserErrors
) -> None:
    page = session_page
    path = session_path(agent_home)
    open_container_view(page)
    open_session(page)
    append_entry(server, path, "Reply before restart.")
    expect(page.get_by_text("Reply before restart.", exact=True)).to_have_count(1)

    refused = re.compile(
        rf"WebSocket connection to 'ws://127\.0\.0\.1:{server.port}/api/ws' failed: "
        r"Error in connection establishment: net::ERR_CONNECTION_REFUSED"
    )
    browser_errors.expect("console", refused, at_least=1)
    with page.expect_console_message(
        predicate=lambda message: refused.fullmatch(message.text) is not None
    ):
        server.stop()
    expect(page.get_by_text("Connecting…", exact=True)).to_be_visible()
    append_entry(server, path, "A new prompt while offline.", role="user")
    append_entry(server, path, "First reply while offline.")
    append_entry(server, path, "Second reply while offline.")
    server.start()

    expect(page.get_by_text("Second reply while offline.", exact=True)).to_have_count(1)
    expect(page.get_by_text("Connecting…", exact=True)).to_have_count(0)
    append_entry(server, path, "Reply after restart.")
    entries = page.locator("article.transcript .entry .prose")
    expect(entries).to_have_text(
        [
            "Fix the login bug in the auth module",
            "I'll read the file.",
            "Thanks, now add a test",
            "Done.",
            "Reply before restart.",
            "A new prompt while offline.",
            "First reply while offline.",
            "Second reply while offline.",
            "Reply after restart.",
        ]
    )
    page.get_by_text("Reply after restart.", exact=True).scroll_into_view_if_needed()
    expect(page.get_by_text("Reply after restart.", exact=True)).to_be_in_viewport()
    assert_no_horizontal_scroll(page)


def test_container_history_pages_and_searches_without_hiding_live_sessions(
    make_server: Callable[..., E2EServer], agent_home: Path, page: Page
) -> None:
    import json
    from datetime import UTC, datetime

    for n in range(25):
        sid = f"33333333-3333-4333-8333-{n:012d}"
        record = {
            "type": "user",
            "uuid": f"past-{n}",
            "timestamp": f"2026-11-{n + 1:02d}T09:00:00Z",
            "sessionId": sid,
            "cwd": "/work/repo",
            "gitBranch": "main",
            "message": {"role": "user", "content": f"Release task {n:02d}"},
        }
        (agent_home / "projects" / "-work-repo" / f"{sid}.jsonl").write_text(
            json.dumps(record) + "\n"
        )
    server = make_server(agent_homes={"work": [("claude", agent_home)]}.get)
    active = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_ID,))
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container(
                    "work-main",
                    "work",
                    branch="main",
                    repo_dir="/work/repo",
                    uuid="u-main",
                    created_at=datetime(2026, 11, 1, tzinfo=UTC),
                    agent_status=(active,),
                ),
            )
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("link", name="work", exact=True).click()
    page.get_by_role("link", name="main", exact=True).click()
    expect(page.get_by_text("Page 1 of 2", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(21)
    expect(page.locator("li.session .title").nth(1)).to_have_text("Release task 24")
    expect(
        page.get_by_role("button", name="Previous earlier sessions", include_hidden=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Next earlier sessions").click()
    expect(page.get_by_text("Page 2 of 2", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(6)
    expect(page.locator("li.session").first).to_contain_text(SESSION_TITLE)
    expect(page.locator("li.session .title").nth(1)).to_have_text("Release task 04")
    expect(
        page.get_by_role("button", name="Next earlier sessions", include_hidden=True)
    ).to_be_disabled()
    search = page.get_by_role("searchbox", name="Search earlier sessions")
    search.fill("RELEASE TASK 23")
    expect(page.get_by_text("Page 1 of 1", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(2)
    expect(page.get_by_role("link", name="Release task 23")).to_be_visible()
    search.fill("does not exist")
    expect(page.get_by_text("No matches.", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(1)
    expect(page.get_by_role("link", name=SESSION_TITLE)).to_be_visible()
    search.fill("")
    expect(page.locator("li.session")).to_have_count(21)
    page.get_by_role("button", name="Next earlier sessions").click()
    expect(page.get_by_text("Page 2 of 2", exact=True)).to_be_visible()
    page.get_by_role("button", name="Previous earlier sessions").click()
    expect(page.get_by_text("Page 1 of 2", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(21)
    expect(page.get_by_role("button", name="Next earlier sessions")).to_be_enabled()
    # The last page disappears between clicks. Refetch the remaining page rather
    # than showing an empty page beyond the end of the history.
    for n in range(5):
        sid = f"33333333-3333-4333-8333-{n:012d}"
        (agent_home / "projects" / "-work-repo" / f"{sid}.jsonl").unlink()
    page.get_by_role("button", name="Next earlier sessions").click()
    expect(page.get_by_text("Page 1 of 1", exact=True)).to_be_visible()
    expect(page.locator("li.session")).to_have_count(21)
    expect(page.locator("li.session .title").nth(1)).to_have_text("Release task 24")
    expect(
        page.get_by_role("button", name="Next earlier sessions", include_hidden=True)
    ).to_be_disabled()
    assert_no_horizontal_scroll(page)


def test_a_container_page_lists_a_past_session_the_recorder_never_saw(
    make_server: Callable[..., E2EServer], agent_home: Path, page: Page
) -> None:
    import json
    from datetime import UTC, datetime

    past_id = "33333333-3333-4333-8333-333333333333"
    record = {
        "type": "user",
        "uuid": "past-1",
        "timestamp": "2026-11-03T09:00:00.000Z",
        "sessionId": past_id,
        "cwd": "/work/repo",
        "gitBranch": "main",
        "message": {"role": "user", "content": "Tidy the release notes"},
    }
    (agent_home / "projects" / "-work-repo" / f"{past_id}.jsonl").write_text(
        json.dumps(record) + "\n"
    )
    server = make_server(agent_homes={"work": [("claude", agent_home)]}.get)
    work_main = container(
        "work-main",
        "work",
        branch="main",
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        repo_dir="/work/repo",
        uuid="u-main",
    )
    server.push(snapshot_of(repo_group("work", work_main)))
    log_in_with_pin(page, server.url, server.pin.current)

    page.get_by_role("link", name="work", exact=True).click()
    open_card(page)

    expect(page.get_by_role("link", name="Tidy the release notes")).to_be_visible()
    expect(page.get_by_role("link", name="Tidy the release notes")).not_to_contain_text("live")


def test_notifications_menu_stays_on_screen_on_the_dashboard_and_in_the_reader(
    make_server: Callable[..., E2EServer], agent_home: Path, page: Page
) -> None:
    server = make_server(
        agent_homes={"work": [("claude", agent_home)]}.get,
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
    )
    live = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_ID,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    page.set_viewport_size({"width": 1280, "height": 800})
    # At scale 100 the page's CSS pixels equal the viewport's.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="work-main"]')).to_be_visible()
    # The quick-settings menu lists the notifications (#239: no separate drawer).
    server.snapshots.only.entries[77] = ActionEntry(
        77,
        ["restart", "work-main"],
        "/repos/work",
        "work-main",
        "terminal",
        "none",
        "/repos/work",
        "work",
        state="running",
    )
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(live,))))
    )
    sheet = open_notifications(page)
    menu = page.get_by_role("dialog", name="Quick settings")
    expect(sheet.locator(".notification-row")).to_contain_text("restart")
    box = menu.bounding_box()
    assert box is not None
    assert box["y"] + box["height"] <= 800 + 1
    page.keyboard.press("Escape")
    expect(sheet).not_to_be_visible()

    open_container_view(page)
    open_session(page)
    composer = page.locator(".agent-composer")
    expect(composer).to_be_visible()
    sheet = open_notifications(page)
    expect(sheet.locator(".notification-row")).to_contain_text("restart")
    box = page.get_by_role("dialog", name="Quick settings").bounding_box()
    assert box is not None
    assert box["y"] + box["height"] <= 800 + 1
