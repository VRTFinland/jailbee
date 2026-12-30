"""Dashboard-wide context chord and card-focus navigation."""

import shutil
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID, SUBAGENT_ID
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import TITLE
from tests_e2e.test_title_bar import FIXTURES


def test_card_keys_context_chord_and_global_help(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one", "alpha-two"))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    page.locator("body").click(position={"x": 1, "y": 100})
    page.keyboard.press("j")
    # Repository headings are cursor rows too.
    expect(page.locator('[data-repo-heading="alpha"]')).to_be_focused()
    page.keyboard.press("j")
    expect(page.locator('[data-container="alpha-one"]')).to_be_focused()
    # The two cards share a row.
    page.keyboard.press("ArrowRight")
    expect(page.locator('[data-container="alpha-two"]')).to_be_focused()
    page.keyboard.press("k")
    expect(page.locator('[data-container="alpha-one"]')).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Actions for one", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_focused()
    page.keyboard.press("Control+k")
    expect(page.get_by_role("menu", name="Actions for one", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_focused()
    page.locator('[data-container="alpha-one"]').focus()
    page.keyboard.press("Escape")
    expect(page.locator('[data-container="alpha-one"]')).not_to_be_focused()
    page.keyboard.press("Control+k")
    quick = page.get_by_role("dialog", name="Quick settings", exact=True)
    expect(quick).to_be_visible()
    expect(quick.get_by_role("button", name="Stop all…", exact=True)).to_have_count(0)
    expect(quick.get_by_role("button", name="Global", exact=True)).to_have_count(0)
    page.keyboard.press("Escape")
    expect(quick).not_to_be_visible()
    page.get_by_role("button", name="JailBee", exact=True).click()
    global_popup = page.get_by_role("dialog", name="JailBee")
    expect(global_popup.get_by_role("button", name="Stop all…", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(global_popup).not_to_be_visible()
    page.keyboard.press("?")
    help_dialog = page.get_by_role("dialog", name="Keyboard shortcuts", exact=True)
    expect(help_dialog).to_contain_text("Ctrl+K / Cmd+K")
    page.keyboard.press("Escape")
    page.goto(f"{server.url}/#/repos/alpha")
    page.keyboard.press("Control+k")
    expect(quick).to_be_visible()
    expect(quick.get_by_role("button", name="New container…", exact=True)).to_have_count(0)
    expect(quick.get_by_role("button", name="Global", exact=True)).to_have_count(0)
    expect(quick.get_by_role("button", name="Repository", exact=True)).to_have_count(0)
    page.keyboard.press("2")
    expect(quick).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="alpha", exact=True).click()
    repo_popup = page.get_by_role("dialog", name="alpha")
    expect(repo_popup.get_by_role("button", name="New container…", exact=True)).to_have_count(0)
    repo_popup.get_by_role("button", name="Actions", exact=True).click()
    expect(repo_popup.get_by_role("button", name="New container…", exact=True)).to_be_visible()


def test_context_chord_leaves_bulk_selection_and_dialog_in_charge(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one", "alpha-two"))
    log_in_with_pin(page, server.url, server.pin.current)
    row = page.locator('tr[data-container="alpha-one"]')
    row.locator("td").nth(3).click(modifiers=["Control"])
    selection = page.get_by_role("toolbar", name="Selected containers")
    expect(selection).to_be_visible()
    row.focus()
    page.keyboard.press("Control+k")
    quick = page.get_by_role("dialog", name="Quick settings", exact=True)
    expect(quick).to_be_visible()
    page.keyboard.press("Control+k")
    expect(quick).to_be_visible()
    page.keyboard.press("Escape")
    expect(selection).to_be_visible()
    assert not server.snapshots.only.runs and not server.snapshots.only.batches


def test_card_descendant_enter_activates_only_its_focused_control(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    card = page.locator('[data-container="alpha-one"]')
    trigger = card.get_by_role("button", name="Actions for one", exact=True)
    trigger.focus()
    page.keyboard.press("Enter")
    menu = page.get_by_role("menu", name="Actions for one", exact=True)
    expect(menu).to_be_visible()
    # Wait across multiple animation frames to catch a delayed second activation.
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    # The portal can detach before the dropdown has restored keyboard focus.
    expect(trigger).to_be_focused()
    link = card.get_by_role("link", name="one", exact=True)
    link.focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{server.url}/#/containers/alpha-one")
    expect(page.get_by_role("menu")).to_have_count(0)


@pytest.mark.parametrize("chord", ["Control+k", "Meta+k"], ids=["ctrl", "cmd"])
def test_context_chord_opens_container_view_inline_actions(
    page: Page, make_server: Callable[..., E2EServer], chord: str
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-one")
    expect(page.get_by_role("button", name="Container actions for one")).to_be_enabled()
    page.keyboard.press(chord)
    expect(page.get_by_role("menu", name="Actions for one")).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("heading", name="one").get_by_role("button", name="one").click()
    popup = page.get_by_role("dialog", name="one", exact=True)
    # The card opens the action submenu; the root has only navigation and cards.
    expect(popup.get_by_role("link", name="Open container view", exact=True)).to_be_visible()
    expect(popup.get_by_role("button", name="Lifecycle", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button", name="Repository", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button", name="Global", exact=True)).to_have_count(0)
    card = popup.locator('[data-container="alpha-one"]').get_by_role(
        "button", name="one", exact=True
    )
    card.press("ArrowRight")
    expect(popup.get_by_role("button", name="Files · F", exact=True)).to_be_focused()
    expect(popup.get_by_role("link", name="Open one", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button", name="Lifecycle", exact=True)).to_be_visible()
    page.keyboard.press("ArrowUp")
    expect(popup.get_by_role("link", name="one", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(card).to_be_focused()
    page.keyboard.press("Escape")
    expect(popup).not_to_be_visible()


def test_context_chord_targets_the_focused_child_on_the_container_page(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    parent = container("work-orch", "work")
    child = container("work-task", "work", child=ChildView(parent.name, "working", (), False, ()))
    server.push(snapshot_of(repo_group("work", parent, child)))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/work-orch")
    expect(page.get_by_role("button", name="Container actions for orch")).to_be_enabled()
    link = page.get_by_role("region", name="Children").get_by_role("link", name="task", exact=True)
    link.focus()
    expect(link).to_be_focused()
    page.keyboard.press("Control+k")
    menu = page.get_by_role("menu", name="Actions for task", exact=True)
    expect(menu).to_be_visible(timeout=5000)
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    menu.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["restart", "work-task"]]


@pytest.mark.parametrize("route", ["subagent", "files", "commit"])
def test_context_chord_uses_the_container_on_scoped_reader_routes(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, route: str
) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of, wait_until

    home = tmp_path / "agent"
    shutil.copytree(FIXTURES, home)
    server = make_server(
        agent_homes={"work": [("claude", home)]}.get,
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
    )
    live = AgentSummary(
        "claude",
        "idle",
        None,
        None,
        1,
        session_ids=(SESSION_ID,),
        sessions=(SessionMark("idle", session_id=SESSION_ID),),
    )
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-other", "work"),
                container("work-main", "work", agent_status=(live,)),
            )
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.route(
        "**/api/containers/work-main/files/entry?*",
        lambda request: request.fulfill(
            json={
                "kind": "directory",
                "path": "/",
                "size": 0,
                "mtime": 0,
                "entries": [],
                "total": 0,
                "truncated": False,
            }
        ),
    )
    page.route(
        "**/api/containers/work-main/commits?*",
        lambda request: request.fulfill(
            json={
                "sha": "a" * 40,
                "subject": "Example change",
                "message": "",
                "author": "Test",
                "time": "2026-01-01",
                "files": [],
                "repo": "/work",
            }
        ),
    )
    path, trigger = {
        "subagent": (
            f"/repos/work/sessions/claude/{SESSION_ID}/subagents/{SUBAGENT_ID}",
            page.get_by_role("complementary", name="Container", exact=True).locator(
                "[data-row-menu]"
            ),
        ),
        "files": (
            "/containers/work-main/files",
            page.get_by_role("button", name="Container actions for main", exact=True),
        ),
        "commit": (
            "/containers/work-main/commits/HEAD",
            page.get_by_role("button", name="Container actions for main", exact=True),
        ),
    }[route]
    page.goto(f"{server.url}/#{path}")
    expect(trigger).to_be_enabled()
    page.keyboard.press("Control+k")
    menu = page.get_by_role("menu", name="Actions for main", exact=True)
    expect(menu).to_be_visible(timeout=5000)
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).press("Enter")
    menu.get_by_role("menuitem", name="Restart", exact=True).press("Enter")
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [run.argv for run in server.snapshots.only.runs] == [["restart", "work-main"]]


def test_reader_context_chord_opens_quick_settings_and_session_ancestors(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, _, _ = open_questions(
        page,
        partial(
            make_server,
            action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")),
        ),
        tmp_path,
        monkeypatch,
    )
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of
    from tests_e2e.test_session_reading import SESSION

    summary = AgentSummary(
        "claude",
        "busy",
        None,
        None,
        1,
        session_ids=(SESSION,),
        sessions=(SessionMark("busy", session_id=SESSION),),
    )
    work = replace(
        container("work-1", "work", pr_number=42, pr_state="open", agent_status=(summary,)),
        pr_slug="acme/widgets",
        outbox_pr=1,
    )
    page.get_by_role("button", name="Write message").click()
    draft = page.get_by_role("textbox", name="Message agent")
    expect(draft).to_be_visible()
    server.push(snapshot_of(repo_group("work", work)))
    draft.fill("hello draft")
    draft.evaluate("el => el.setSelectionRange(2, 7, 'backward')")
    page.keyboard.press("Control+k")
    menu = page.get_by_role("menu", name="Actions for 1", exact=True)
    expect(menu).to_be_visible()
    lifecycle = menu.get_by_role("menuitem", name="Lifecycle", exact=True)
    lifecycle.press("Enter")
    expect(menu.get_by_role("menuitem", name="Restart", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(lifecycle).to_be_focused()
    # Canvases, background tabs and loaded devices may defer painting. Closing
    # the menu should restore the draft even when there are no animation frames.
    page.evaluate("""() => {
        const frame = window.requestAnimationFrame;
        window.requestAnimationFrame = () => 0;
        window.addEventListener('keydown', () => {
            window.requestAnimationFrame = frame;
        }, {once: true});
    }""")
    page.keyboard.press("Escape")
    expect(draft).to_be_focused()
    expect(draft).to_have_value("hello draft")
    assert draft.evaluate("el => [el.selectionStart, el.selectionEnd, el.selectionDirection]") == [
        2,
        7,
        "backward",
    ]
    page.keyboard.press("Control+k")
    expect(menu).to_be_visible()
    page.keyboard.press("o")
    outbox = page.get_by_role("dialog", name="Outbox · work · 0 containers", exact=True)
    expect(outbox).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role(
        "heading",
        name=TITLE,
    ).get_by_role(
        "button",
        name=TITLE,
    ).click()
    reader_popup = page.get_by_role(
        "dialog",
        name=TITLE,
        exact=True,
    )
    expect(reader_popup.get_by_role("button", name="Jump to…", exact=True)).to_be_visible()
    expect(reader_popup.get_by_role("button", name="Recent sessions", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(reader_popup).not_to_be_visible()
    # The container's compact card now lives in its breadcrumb menu: its PR link and
    # its actions close that menu, as they closed the Quick settings menu before.
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    breadcrumb.get_by_role("button", name="1", exact=True).click()
    container_popup = page.get_by_role("dialog", name="1", exact=True)
    card = container_popup.locator('[data-container="work-1"]')
    card.get_by_role("button", name="1", exact=True).click()
    pinned = container_popup.locator(".ui-menu-card-header")
    pr = pinned.get_by_role("link", name="Pull request 42: open", exact=True)
    expect(pr).to_have_attribute("href", "https://github.com/acme/widgets/pull/42")
    original_url = page.url
    page.context.route(
        "https://github.com/acme/widgets/pull/42",
        lambda route: route.fulfill(status=200, body="PR"),
    )
    with page.expect_popup() as popup:
        pr.click()
    expect(container_popup).not_to_be_visible()
    assert page.url == original_url
    popup.value.close()
    breadcrumb.get_by_role("button", name="1", exact=True).click()
    expect(container_popup).to_be_visible()
    container_popup.locator('[data-container="work-1"]').get_by_role(
        "button", name="1", exact=True
    ).click()
    container_popup.get_by_role("button", name="Outbox (1 pending) · o", exact=True).click()
    expect(container_popup).not_to_be_visible()
    outbox = page.get_by_role("dialog", name="Outbox · work · 0 containers", exact=True)
    expect(outbox).to_be_visible()
    page.keyboard.press("Escape")
    expect(outbox).not_to_be_visible()


def test_card_menu_omits_ancestors_but_container_context_keeps_them(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    menu = page.get_by_role("menu", name="Actions for one")
    expect(menu.get_by_text("Repository", exact=True)).to_have_count(0)
    expect(menu.get_by_text("Global", exact=True)).to_have_count(0)
    page.keyboard.press("Escape")
    page.goto(f"{server.url}/#/containers/alpha-one")
    page.keyboard.press("Control+k")
    menu = page.get_by_role("menu", name="Actions for one")
    expect(menu.get_by_text("Repository", exact=True)).to_have_count(0)
    page.keyboard.press("Escape")
    page.get_by_role("heading", name="one").get_by_role("button", name="one").click()
    container_popup = page.get_by_role("dialog", name="one", exact=True)
    expect(container_popup.get_by_role("button", name="Repository", exact=True)).to_have_count(0)
    expect(container_popup.get_by_role("button", name="Global", exact=True)).to_have_count(0)


def test_menu_keycaps_share_right_edge(page: Page, make_server: Callable[..., E2EServer]) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)

    def assert_aligned(keys: Locator) -> None:
        assert keys.count() >= 2
        edges = []
        for i in range(keys.count()):
            box = keys.nth(i).bounding_box()
            assert box is not None
            edges.append(box["x"] + box["width"])
        assert max(edges) - min(edges) < 1

    page.get_by_role("button", name="Actions for one", exact=True).click()
    assert_aligned(page.get_by_role("menu", name="Actions for one").locator(".ui-menu-key kbd"))
    page.keyboard.press("Escape")
    page.goto(f"{server.url}/#/containers/alpha-one")
    page.get_by_role("button", name="Quick settings").click()
    assert (
        page.locator('[role="dialog"][aria-label="Quick settings"] .ui-menu-key kbd').count() == 0
    )
    page.keyboard.press("Escape")
    page.get_by_role("heading", name="one").get_by_role("button", name="one").click()
    container_popup = page.get_by_role("dialog", name="one", exact=True)
    expect(container_popup).to_be_visible()
    container_popup.locator('[data-container="alpha-one"]').get_by_role(
        "button", name="one", exact=True
    ).click()
    expect(container_popup.get_by_role("link", name="one", exact=True)).to_be_visible()
    assert_aligned(container_popup.locator(".ui-menu-key kbd"))
