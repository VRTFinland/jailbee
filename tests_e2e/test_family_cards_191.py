"""Family card geometry and accessible long names in a real browser."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.orchestration.view import ChildView, GrantView
from jailbee.state_service.protocol import ActionEntry
from tests.web_fakes import START, container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import (
    card_body,
    long_press_card,
    show_container_cards,
)
from tests_e2e.server import E2EServer


def test_orchestrator_card_shows_child_activity(server: E2EServer, logged_in: Page) -> None:
    show_container_cards(logged_in)
    parent = container("work-parent", "work", grant=GrantView(4, (), (), False, ()))
    active = container(
        "work-active",
        "work",
        child=ChildView(parent.name, "working", (), False, ()),
        agent_status=(AgentSummary("claude", "busy", START, None, 1),),
    )
    done = container(
        "work-done",
        "work",
        child=ChildView(parent.name, "done", (), False, ()),
        agent_status=(AgentSummary("claude", "waiting", START, None, 2),),
    )
    group = repo_group("work", parent, active, done)
    group.agent_state_complete = True
    server.push(snapshot_of(group))
    chip = logged_in.locator('[data-container="work-parent"] [data-child-count]')
    expect(chip).to_have_text("⎈ 2/2◆1")
    parts = logged_in.locator('[data-container="work-parent"]')
    children = parts.get_by_role("link", name="2 of 2 children active", exact=True)
    expect(children).to_have_accessible_description(re.compile("1 working\\s1 done"))


def test_container_page_children_are_live_compact_cards_with_menus(
    server: E2EServer, logged_in: Page
) -> None:
    session = SessionMark("busy", START, "11111111-1111-4111-8111-111111111111", "Working")
    agent = AgentSummary("claude", "busy", START, None, 1, sessions=(session,))
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work"),
                container(
                    "work-child",
                    "work",
                    child=ChildView("work-parent", "working", (), False, (), runner="codex/opus"),
                    agent_status=(agent,),
                ),
                container(
                    "work-child-b",
                    "work",
                    child=ChildView("work-parent", "working", (), False, ()),
                    state="Stopped",
                ),
            )
        )
    )
    logged_in.goto(f"{server.url}/#/containers/work-parent")
    children = logged_in.get_by_role("region", name="Children")
    expect(children.get_by_role("button", name="Children (2)")).to_be_visible()
    live = children.locator('[data-container="work-child"]')
    stopped = children.locator('[data-container="work-child-b"]')
    expect(live.get_by_role("img", name="claude: working", exact=False)).to_be_visible()
    expect(stopped.get_by_role("img", name="stopped", exact=True).first).to_be_visible()
    expect(children.get_by_text("State: working · Runner: codex/opus", exact=True)).to_be_visible()
    expect(children.get_by_text("State: working", exact=True)).to_be_visible()
    for card, name, action, argv in (
        (live, "child", "Stop", ["stop", "work-child"]),
        (stopped, "child-b", "Start", ["start", "work-child-b"]),
    ):
        card.get_by_role("button", name=f"Actions for {name}").click()
        menu = logged_in.get_by_role("menu")
        expect(menu).to_be_visible()
        if not menu.get_by_role("menuitem", name=action, exact=True).count():
            menu.get_by_role("menuitem", name="Lifecycle", exact=True).click()
        menu.get_by_role("menuitem", name=action, exact=True).click()

        def completed(expected: list[str] = argv) -> bool:
            return (
                bool(server.snapshots.only.runs) and server.snapshots.only.runs[-1].argv == expected
            )

        wait_until(completed)
        request = server.snapshots.only.runs[-1]
        assert request.target == f"work-{name}"
        expect(menu).to_have_count(0)
        server.snapshots.only.entries[request.entry_id] = ActionEntry(
            request.entry_id,
            request.argv,
            request.cwd,
            request.target,
            request.origin,
            "web",
            request.repo_root,
            request.prefix,
        )
        server.snapshots.only.on_update()
        feedback = logged_in.get_by_label("Action feedback").locator(
            '.toast[data-kind="running"]', has_text=action
        )
        expect(feedback.get_by_role("button", name="Show output", exact=True)).to_be_visible()
        progress = logged_in.locator('[role="dialog"][data-command-surface]')
        expect(progress).to_have_count(0)
        feedback.get_by_role("button", name="Show output", exact=True).click()
        expect(progress).to_contain_text(f"$ jb {' '.join(argv)}")
        progress.get_by_role("button", name="Continue in background", exact=True).click()
        expect(progress).to_have_count(0)
    assert len(server.snapshots.only.runs) == 2


def test_compact_card_menu_matches_container_view(server: E2EServer, logged_in: Page) -> None:
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work"),
                container(
                    "work-child", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
            )
        )
    )
    logged_in.goto(f"{server.url}/#/containers/work-child")
    card = logged_in.locator('.container-card [data-container="work-child"].compact')
    card.get_by_role("button", name="Actions for child").click()
    menu = logged_in.get_by_role("menu", name="Actions for child", exact=True)
    expect(menu).to_be_visible()
    labels = menu.locator(".ui-menu-label").all_text_contents()
    quick = menu.locator(".ui-menu-quick-chip").evaluate_all(
        "els => els.map(el => el.getAttribute('aria-label'))"
    )
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    submenu = logged_in.get_by_role("menu", name="Lifecycle", exact=True)
    expect(submenu).to_be_visible()
    lifecycle = submenu.locator(".ui-menu-label").all_text_contents()
    logged_in.mouse.move(0, 0)
    logged_in.keyboard.press("Escape")
    expect(submenu).to_have_count(0)
    logged_in.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    logged_in.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="child", exact=True
    ).click()
    popup = logged_in.get_by_role("dialog", name="child", exact=True)
    popup.locator('[data-container="work-child"]').get_by_role(
        "button", name="child", exact=True
    ).click()
    breadcrumb_actions = popup.get_by_role("group", name="child", exact=True)
    expect(breadcrumb_actions).to_be_visible()
    expect(breadcrumb_actions.locator(".ui-menu-label")).to_have_text(labels)
    assert (
        breadcrumb_actions.locator(".ui-menu-quick-chip").evaluate_all(
            "els => els.map(el => el.getAttribute('aria-label'))"
        )
        == quick
    )
    breadcrumb_actions.get_by_role("button", name="Lifecycle", exact=True).click()
    breadcrumb_submenu = popup.get_by_role("group", name="Lifecycle", exact=True)
    expect(breadcrumb_submenu).to_be_visible()
    assert breadcrumb_submenu.locator(".ui-menu-label").all_text_contents() == lifecycle


@pytest.mark.parametrize("surface", ["breadcrumb", "menu"])
@pytest.mark.parametrize("width", [390, 1280])
def test_child_submenu_navigates_to_child(
    server: E2EServer, logged_in: Page, surface: str, width: int
) -> None:
    logged_in.set_viewport_size({"width": width, "height": 844})
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work"),
                container(
                    "work-child", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
            )
        )
    )
    logged_in.goto(f"{server.url}/#/containers/work-parent")
    if surface == "breadcrumb":
        logged_in.get_by_role("navigation", name="Breadcrumb").get_by_role(
            "button", name="parent", exact=True
        ).click()
        popup = logged_in.get_by_role("dialog", name="parent", exact=True)
        popup.locator('[data-container="work-parent"]').get_by_role(
            "button", name="parent", exact=True
        ).click()
        origin = popup.get_by_role("button", name="Child containers (1)", exact=True)
        origin.click()
        children = popup.locator("[data-submenu-level]").last
        trigger = children.locator('[data-container="work-child"]').get_by_role(
            "button", name="child", exact=True
        )
        expect(trigger).to_be_focused()
        logged_in.keyboard.press("Escape")
        expect(origin).to_be_focused()
        logged_in.keyboard.press("Enter")
        expect(trigger).to_be_focused()
        logged_in.keyboard.press("Enter")
        link = popup.locator(".ui-menu-card-header").get_by_role("link", name="child", exact=True)
        expect(link).to_be_visible()
        logged_in.keyboard.press("ArrowUp")
        expect(link).to_be_focused()
        logged_in.keyboard.press("Enter")
        expect(logged_in).to_have_url(f"{server.url}/#/containers/work-child")
        return
    parent = logged_in.locator('[data-container="work-parent"]').first
    parent.get_by_role("button", name="Actions for parent", exact=True).click()
    menu = logged_in.get_by_role("menu", name="Actions for parent", exact=True)
    origin = menu.get_by_role("menuitem", name="Child containers (1)", exact=True)
    origin.click()
    submenu = (
        logged_in.get_by_role("menu", name="Child containers (1)", exact=True)
        if width >= 768
        else menu
    )
    card = submenu.locator('[data-container="work-child"]')
    trigger = card.get_by_role("button", name="child", exact=True)
    expect(trigger).to_be_focused()
    logged_in.keyboard.press("Escape")
    expect(origin).to_be_focused()
    logged_in.keyboard.press("Enter")
    expect(trigger).to_be_focused()
    logged_in.keyboard.press("Enter")
    link = logged_in.locator(".ui-menu-card-header").get_by_role("link", name="child", exact=True)
    expect(link).to_be_visible()
    logged_in.keyboard.press("ArrowUp")
    expect(link).to_be_focused()
    logged_in.keyboard.press("Enter")
    expect(logged_in).to_have_url(f"{server.url}/#/containers/work-child")


def test_creation_pill_matches_session_pill_typography(server: E2EServer, logged_in: Page) -> None:
    show_container_cards(logged_in)
    from jailbee.agent_status import AgentSummary
    from tests.web_fakes import START

    server.push(
        snapshot_of(
            repo_group(
                "work",
                container(
                    "work-creating",
                    "work",
                    state="—",
                    job_kind="create",
                    job_phase="cloning",
                    job_live=True,
                ),
                container(
                    "work-working",
                    "work",
                    agent_status=(AgentSummary("claude", "busy", START, None, 1),),
                ),
            )
        )
    )
    logged_in.goto(server.url)
    busy = logged_in.locator('[data-container="work-creating"] [role="status"]')
    session = logged_in.locator('[data-container="work-working"] .session-pill')
    expect(busy).to_be_visible()
    expect(session).to_be_visible()
    typography = (
        "el => { const s = getComputedStyle(el); return [s.fontFamily, s.fontSize, s.lineHeight] }"
    )
    assert busy.evaluate(typography) == session.evaluate(typography)


def test_selection_marks_orchestrator_and_child_inside_family(
    server: E2EServer, logged_in: Page
) -> None:
    show_container_cards(logged_in)
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work", grant=GrantView(4, (), (), False, ())),
                container(
                    "work-child", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
                container(
                    "work-child-b", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
            )
        )
    )
    logged_in.goto(server.url)
    # Primitive outline geometry is specified in unscaled CSS pixels.
    logged_in.locator("html").evaluate("el => el.style.zoom = '1'")
    family = logged_in.locator('[data-family="work-parent"]')
    parent = family.locator('[data-container="work-parent"]')
    child = family.locator('[data-container="work-child"]')
    other = family.locator('[data-container="work-child-b"]')
    expect(parent.get_by_role("button", name="Actions for parent", exact=True)).to_be_visible()
    expect(parent.locator("[data-selection-mark]")).to_have_count(0)
    unselected_background = parent.evaluate("el => getComputedStyle(el).backgroundColor")
    # A modifier click on the card's covering link stays native; a long press marks.
    long_press_card(logged_in, "work-parent")
    expect(parent.locator('[data-selection-mark="checked"]')).to_be_visible()
    expect(child.locator('[data-selection-mark="empty"]')).to_be_visible()
    child.click(position=card_body(child))
    expect(child.locator('[data-selection-mark="checked"]')).to_be_visible()
    expect(other.locator('[data-selection-mark="empty"]')).to_be_visible()
    selected_background = parent.evaluate("el => getComputedStyle(el).backgroundColor")
    assert selected_background == child.evaluate("el => getComputedStyle(el).backgroundColor")
    assert selected_background != unselected_background
    for card in (parent, child):
        styles = card.evaluate("""el => {
            const s = getComputedStyle(el)
            const mark = getComputedStyle(el.querySelector('[data-selection-mark]'))
            return {width: s.outlineWidth, style: s.outlineStyle,
                color: s.outlineColor, fill: mark.backgroundColor}
        }""")
        assert styles["width"] == "2px", styles
        assert styles["style"] == "solid", styles
        assert styles["color"] == styles["fill"], styles
    logged_in.get_by_role("button", name="Close selection").click()
    expect(family.locator("[data-selection-mark]")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 550, 1440])
def test_family_card_width_and_long_name(server: E2EServer, logged_in: Page, width: int) -> None:
    show_container_cards(logged_in)
    long_name = "work-" + "extraordinary-container-name-" * 8
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent", "work"),
                container(
                    "work-child", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
                container(
                    "work-child-b", "work", child=ChildView("work-parent", "working", (), False, ())
                ),
                container("work-independent", "work"),
                container(long_name, "work"),
            )
        )
    )
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.goto(server.url)
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(5)
    expect(logged_in.locator("[data-family]")).to_contain_text("orchestrator")
    expect(logged_in.locator("[data-family]")).to_contain_text("2 children")
    boxes = [cards.nth(i).bounding_box() for i in range(5)]
    assert all(box is not None for box in boxes)
    widths = [box["width"] for box in boxes if box]
    assert max(widths) - min(widths) < 1
    assert max(widths) <= 26 * 16 + 1
    if width == 390:
        assert len({round(box["x"]) for box in boxes if box}) == 1
    else:
        # The family's cards take the repository grid's columns: the orchestrator
        # starts the same column as the first card after the family.
        parent, first_after = boxes[0], boxes[3]
        assert parent and first_after
        assert abs(parent["x"] - first_after["x"]) < 1
    name = logged_in.locator(f'[data-container="{long_name}"] .name')
    expect(name).to_have_count(1)
    assert name.locator("span").first.evaluate(
        "el => getComputedStyle(el).textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth"
    )
    expect(
        logged_in.get_by_role("link", name=long_name.removeprefix("work-"), exact=True)
    ).to_be_visible()
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
