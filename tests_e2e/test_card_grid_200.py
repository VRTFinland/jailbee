"""Auto-fill card grid and orchestrator emphasis in a real browser (#200 ticket 04)."""

from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest
from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.git_status import GitStatus
from jailbee.orchestration.view import ChildView, GrantView
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import show_container_cards
from tests_e2e.server import E2EServer


def _push(server: E2EServer) -> None:
    names = [f"work-task-{i}" for i in range(8)]
    orch = replace(
        container("work-ork", "work", grant=GrantView(4, (), (), False, ())),
    )
    server.push(snapshot_of(repo_group("work", orch, *(container(n, "work") for n in names))))


def _columns(page: Page) -> int:
    cards = page.locator('[data-repo="work"] [data-container]')
    return len({round(cards.nth(i).bounding_box()["x"]) for i in range(cards.count())})  # type: ignore[index]


def test_grid_fills_wide_screens_and_is_one_column_on_a_phone(
    server: E2EServer, logged_in: Page
) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    assert logged_in.evaluate("matchMedia('(pointer: fine)').matches")
    assert float(logged_in.evaluate("getComputedStyle(document.documentElement).zoom")) == 0.9
    expect(logged_in.locator('[data-repo="work"] [data-container]')).to_have_count(9)
    assert _columns(logged_in) > 2
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None
        assert box["width"] == 377
        assert box["height"] == 124
    logged_in.set_viewport_size({"width": 390, "height": 900})
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_filtered_single_card_keeps_desktop_geometry(server: E2EServer, logged_in: Page) -> None:
    active = container(
        "work-active", "work", agent_status=(AgentSummary("claude", "busy", None, None, 1),)
    )
    server.push(snapshot_of(repo_group("work", active, container("work-idle", "work"))))
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.get_by_role("button", name="Container filter: All", exact=True).click()
    logged_in.get_by_role("menuitem", name="Active", exact=True).click()
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(1)
    box = cards.first.bounding_box()
    assert box is not None
    assert (box["width"], box["height"]) == (377, 124)


def test_settings_scale_changes_fine_card_proportionally(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1600, "height": 900})
    _push(server)
    sizes = []
    for scale in (80, 120):
        page.goto(f"{server.url}/#/settings")
        page.get_by_label("Interface scale").select_option(str(scale))
        page.goto(server.url)
        show_container_cards(page)
        card = page.locator('[data-repo="work"] [data-container]').first
        expect(card).to_be_visible()
        box = card.bounding_box()
        assert box
        sizes.append((box["width"], box["height"]))
    assert sizes[1][0] / sizes[0][0] == pytest.approx(1.5, abs=0.01)
    assert sizes[1][1] / sizes[0][1] == pytest.approx(1.5, abs=0.01)


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_narrow_scaled_pr_and_conflict_do_not_overlap(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 320, "height": 900})
    row = replace(
        container("work-active", "work"),
        pr_number=28491,
        pr_state="open",
        pr_slug="example/widgets",
        git_status=GitStatus("clean", "clean", "1", "conflict"),
    )
    server.push(snapshot_of(repo_group("work", row)))
    page.goto(f"{server.url}/#/settings")
    page.get_by_label("Interface scale").select_option("120")
    page.goto(server.url)
    show_container_cards(page)
    card = page.locator('[data-container="work-active"]')
    pr = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    conflict = card.get_by_role("img", name="Conflict", exact=True)
    expect(pr).to_have_text("#28491")
    expect(conflict).to_be_visible()
    assert pr.get_attribute("href") == "https://github.com/example/widgets/pull/28491"
    assert pr.evaluate(
        """el => {
            const p = el.parentElement.getBoundingClientRect(), r = el.getBoundingClientRect();
            const icon = el.querySelector('svg').getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(el);
            return r.right <= p.right + 0.1 && icon.left >= p.left &&
                [...range.getClientRects()].every(x =>
                    x.left >= p.left && x.right <= p.right + 0.1);
        }"""
    )
    assert conflict.evaluate(
        """el => {
            const r = el.getBoundingClientRect(), p = el.parentElement.getBoundingClientRect();
            const hit = document.elementFromPoint(r.x + r.width/2, r.y + r.height/2);
            const link = el.closest('[data-container]').querySelector('.list-row-link');
            return r.left >= p.left && r.right <= p.right && hit === link;
        }"""
    )
    assert pr.evaluate(
        """el => { const r = el.getBoundingClientRect();
            return [1, r.width/2, r.width-1].every(dx => {
                const hit = document.elementFromPoint(r.x+dx,r.y+r.height/2);
                return hit === el || el.contains(hit);
            });
        }"""
    )


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("font_size", [16, 17, 18, 19, 20, 22, 28])
def test_large_warning_icons_are_separate(
    server: E2EServer, logged_in: Page, font_size: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 320, "height": 900})
    row = replace(
        container("work-active", "work"),
        pr_number=28491,
        pr_state="open",
        pr_slug="example/widgets",
        git_status=GitStatus("clean", "clean", "1", "conflict", unread_inbox=128),
        job_kind="create",
        job_phase="failed",
        grant=GrantView(4, (), (), False, ()),
    )
    child = container("work-child", "work", child=ChildView(row.name, "working", (), False, ()))
    partial = replace(row, git_status=GitStatus("clean", "clean", "1", "conflict"), job_phase=None)
    empty = replace(partial, pr_number=None, pr_state=None, git_status=None)
    server.push(snapshot_of(repo_group("work", empty, child)))
    page.goto(server.url)
    page.evaluate(
        "n => { localStorage.setItem('jailbee.interfaceScale', '120'); "
        "localStorage.setItem('jailbee.bodyFontSize', String(n)); }",
        font_size,
    )
    page.reload()
    show_container_cards(page)
    assert page.evaluate(
        """size => screen.width === 320 && matchMedia('(pointer: coarse)').matches &&
        getComputedStyle(document.documentElement).getPropertyValue('--font-size-body').trim()
            === `${size}px` &&
        getComputedStyle(document.documentElement).zoom === '1.2'""",
        font_size,
    )
    card = page.locator('[data-container="work-active"]')
    footer = card.get_by_role("group", name="Card indicators", exact=True)
    empty_geometry = [card.bounding_box(), footer.bounding_box()]
    server.push(snapshot_of(repo_group("work", partial, child)))
    pr = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    conflict = card.get_by_role("img", name="Conflict", exact=True)
    expect(pr).to_be_visible()
    expect(conflict).to_be_visible()
    before = [pr.bounding_box(), conflict.bounding_box()]
    server.push(snapshot_of(repo_group("work", row, child)))
    failure = card.get_by_role("img", name="Failed job", exact=True)
    expect(failure).to_be_visible()
    assert [pr.bounding_box(), conflict.bounding_box()] == before
    assert [card.bounding_box(), footer.bounding_box()] == empty_geometry
    expect(card.get_by_label("0 active · 1 working", exact=True)).to_be_visible()
    inbox = card.get_by_label("128 unread inbox messages", exact=True)
    expect(inbox).to_have_text("99+")
    footer.scroll_into_view_if_needed()
    for indicator in (conflict, failure, card.locator("[data-child-count]"), inbox):
        assert indicator.evaluate("""el => {
            const r = el.getBoundingClientRect();
            const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            return hit === el.closest('[data-container]').querySelector('.list-row-link');
        }""")
    expect(conflict).to_be_visible()
    expect(failure).to_be_visible()
    a, b = conflict.bounding_box(), failure.bounding_box()
    assert a and b
    assert a["x"] + a["width"] <= b["x"] + 0.1
    for icon in (conflict, failure):
        ink = icon.evaluate("""svg => {
            const path = svg.querySelector('path'), b = path.getBBox(), m = path.getScreenCTM();
            return [b.width * m.a, b.height * m.d];
        }""")
        assert ink[0] >= (15.9 if font_size == 16 else 16) and ink[1] >= 14
    pr = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    expect(pr).to_have_text("#28491")
    assert pr.get_attribute("href") == "https://github.com/example/widgets/pull/28491"
    assert pr.evaluate("""el => { const r = el.getBoundingClientRect();
        const parent = el.parentElement.getBoundingClientRect();
        const range = document.createRange(); range.selectNodeContents(el);
        return [...range.getClientRects()].every(x => x.left >= parent.left - 0.1 &&
            x.right <= parent.right + 0.1) &&
            [1, r.width/2, r.width-1].every(dx => {
                const hit = document.elementFromPoint(r.x+dx,r.y+r.height/2);
                return hit === el || el.contains(hit);
            }); }""")
    footer = card.get_by_role("group", name="Card indicators", exact=True)
    measurements = footer.evaluate("""el => {
        const box = r => ({left:r.left, right:r.right, top:r.top, bottom:r.bottom});
        return {footer:box(el.getBoundingClientRect()),
            card:box(el.closest('[data-container]').getBoundingClientRect()),
            items:[...el.children].map(c => ({slot:box(c.getBoundingClientRect()),
                content:c.firstElementChild
                    ? box(c.firstElementChild.getBoundingClientRect()) : null,
                text:c.textContent, label:c.firstElementChild?.getAttribute('aria-label')})),
            scroll:[document.documentElement.scrollWidth, innerWidth]};
    }""")
    assert measurements["items"][-1]["slot"]["right"] > measurements["items"][-1]["slot"]["left"]
    assert all(
        item["slot"]["right"] <= measurements["footer"]["right"] + 0.1
        for item in measurements["items"]
    )
    for item in measurements["items"]:
        if item["content"]:
            assert item["content"]["left"] >= item["slot"]["left"] - 0.1
            assert item["content"]["right"] <= item["slot"]["right"] + 0.1
            assert item["content"]["top"] >= item["slot"]["top"] - 0.1
            assert item["content"]["bottom"] <= item["slot"]["bottom"] + 0.1
    assert page.evaluate(
        "screen.width === 320 && innerWidth === 320 && document.documentElement.scrollWidth <= 320"
    )

    stable = None
    for count in (1, 10, 64):
        children = [
            container(
                f"work-child-{i}",
                "work",
                child=ChildView(row.name, "working", (), False, ()),
                agent_status=(AgentSummary("claude", "busy", None, None, 1),),
            )
            for i in range(count)
        ]
        server.push(snapshot_of(repo_group("work", row, *children)))
        pill = card.locator("[data-child-count]")
        expect(pill).to_contain_text(f"{count}/{count}")
        footer.scroll_into_view_if_needed()
        metrics = pill.evaluate("""el => {
            const r = el.getBoundingClientRect(), p = el.parentElement.getBoundingClientRect();
            const range = document.createRange(); range.selectNodeContents(el);
            return {pill: [r.left, r.right], slot: [p.left, p.right],
                ink: [...range.getClientRects()].map(x => [x.left, x.right]),
                hits: [1, r.width / 2, r.width - 1].map(x =>
                    document.elementFromPoint(r.left + x, r.top + r.height / 2) ===
                    el.closest('[data-container]').querySelector('.list-row-link'))};
        }""")
        assert metrics["pill"][0] >= metrics["slot"][0] - 0.1, metrics
        assert metrics["pill"][1] <= metrics["slot"][1] + 0.1, metrics
        assert all(
            x[0] >= metrics["slot"][0] - 0.1 and x[1] <= metrics["slot"][1] + 0.1
            for x in metrics["ink"]
        ), metrics
        assert all(metrics["hits"]), metrics
        boxes = [
            card.bounding_box(),
            footer.bounding_box(),
            pr.bounding_box(),
            conflict.bounding_box(),
            failure.bounding_box(),
            inbox.bounding_box(),
            pill.bounding_box(),
        ]
        assert all(box is not None for box in boxes)
        present = [box for box in boxes if box is not None]
        origin = present[0]["y"]
        relative = [(box["x"], box["y"] - origin, box["width"], box["height"]) for box in present]
        if stable is None:
            stable = relative
        else:
            assert relative == stable


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("width", [294, 300, 310, 315, 320])
def test_narrow_touch_child_count_fits_its_slot(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 900})
    row = replace(
        container("work-active", "work"),
        pr_number=28491,
        pr_state="open",
        pr_slug="example/widgets",
        git_status=GitStatus("clean", "clean", "1", "conflict", unread_inbox=128),
        job_kind="create",
        job_phase="failed",
        grant=GrantView(4, (), (), False, ()),
    )
    children = [
        container(
            f"work-child-{i}",
            "work",
            child=ChildView(row.name, "working", (), False, ()),
            agent_status=(AgentSummary("claude", "busy", None, None, 1),),
        )
        for i in range(64)
    ]
    server.push(snapshot_of(repo_group("work", row, *children[:1])))
    page.goto(server.url)
    page.evaluate("""() => {
        localStorage.setItem('jailbee.interfaceScale', '120');
        localStorage.setItem('jailbee.bodyFontSize', '28');
    }""")
    page.reload()
    show_container_cards(page)
    assert page.evaluate(
        """width => innerWidth === width &&
        matchMedia('(pointer: coarse)').matches &&
        getComputedStyle(document.documentElement).zoom === '1.2' &&
        getComputedStyle(document.documentElement).getPropertyValue('--font-size-body').trim()
            === '28px'
    """,
        width,
    )
    card = page.locator('[data-container="work-active"]')
    footer = card.get_by_role("group", name="Card indicators", exact=True)
    pr = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    conflict = card.get_by_role("img", name="Conflict", exact=True)
    failure = card.get_by_role("img", name="Failed job", exact=True)
    inbox = card.get_by_label("128 unread inbox messages", exact=True)
    pill = card.locator("[data-child-count]")
    expect(pr).to_be_visible()
    expect(pr).to_have_text("#28491")
    expect(conflict).to_be_visible()
    expect(failure).to_be_visible()
    expect(inbox).to_have_text("99+")
    stable = None
    for count in (1, 10, 64):
        server.push(snapshot_of(repo_group("work", row, *children[:count])))
        expect(pill).to_have_text(f"⎈ {count}/{count}")
        expect(pill).to_have_attribute("aria-label", f"{count} active · {count} working")
        expect(pill).to_be_visible()
        footer.scroll_into_view_if_needed()
        metrics = footer.evaluate("""el => {
            const pill = el.querySelector('[data-child-count]');
            const inbox = el.querySelector('[aria-label="128 unread inbox messages"]');
            const box = r => [r.left, r.right, r.top, r.bottom];
            const range = document.createRange(); range.selectNodeContents(pill);
            return {pill: box(pill.getBoundingClientRect()),
                slot: box(pill.parentElement.getBoundingClientRect()),
                inbox: box(inbox.getBoundingClientRect()),
                ink: [...range.getClientRects()].map(box),
                rows: new Set([...el.children].map(c =>
                    Math.round(c.getBoundingClientRect().top))).size};
        }""")
        p, slot, other = metrics["pill"], metrics["slot"], metrics["inbox"]
        assert metrics["rows"] == 2, metrics
        assert p[0] >= slot[0] - 0.1 and p[1] <= slot[1] + 0.1, metrics
        assert p[2] >= slot[2] - 0.1 and p[3] <= slot[3] + 0.1, metrics
        assert (
            p[1] <= other[0] + 0.1
            or other[1] <= p[0] + 0.1
            or (p[3] <= other[2] + 0.1 or other[3] <= p[2] + 0.1)
        ), metrics
        assert metrics["ink"] and all(
            x[1] > x[0]
            and x[3] > x[2]
            and x[0] >= p[0] - 0.1
            and x[1] <= p[1] + 0.1
            and x[2] >= p[2] - 0.1
            and x[3] <= p[3] + 0.1
            for x in metrics["ink"]
        ), metrics
        boxes = [locator.bounding_box() for locator in (footer, pr, conflict, failure, inbox, pill)]
        assert all(box is not None for box in boxes)
        first_box = boxes[0]
        assert first_box is not None
        origin = first_box["y"]
        relative = [
            (box["x"], box["y"] - origin, box["width"], box["height"])
            for box in boxes
            if box is not None
        ]
        if stable is None:
            stable = relative
        else:
            assert relative == stable


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("font_size", [20, 28])
def test_context_reading_fits_when_tokens_are_hidden(
    server: E2EServer, logged_in: Page, font_size: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 320, "height": 900})
    mark = SessionMark(
        "busy",
        session_id="one",
        context_tokens=910001,
        context_window=1000000,
        fresh_tokens=9500000,
    )
    row = container(
        "work-active",
        "work",
        agent_status=(AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),),
    )
    server.push(snapshot_of(repo_group("work", row)))
    page.goto(server.url)
    page.evaluate(
        "n => { localStorage.setItem('jailbee.interfaceScale', '120'); "
        "localStorage.setItem('jailbee.bodyFontSize', String(n)); }",
        font_size,
    )
    page.reload()
    show_container_cards(page)
    assert page.evaluate(
        """size => innerWidth === 320 && matchMedia('(pointer: coarse)').matches &&
        getComputedStyle(document.documentElement).getPropertyValue('--font-size-body').trim()
            === `${size}px` &&
        getComputedStyle(document.documentElement).zoom === '1.2'""",
        font_size,
    )
    expect(page.locator('[data-container="work-active"] .fixed-tokens')).to_be_visible()
    page.goto(f"{server.url}/#/settings")
    switch = page.get_by_role("switch", name="Tokens on Card")
    if switch.get_attribute("aria-checked") == "true":
        switch.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    page.goto(server.url)
    show_container_cards(page)
    card = page.locator('[data-container="work-active"]')
    expect(card.locator(".fixed-tokens")).to_have_count(0)
    context = card.locator(".fixed-context")
    expect(context).to_contain_text("910k 91%")
    expect(context).to_contain_text("Pressure")
    target = card.locator('[data-session-action="context"]')
    expect(target).to_have_attribute(
        "aria-label",
        "Context 910k, 91 percent, Pressure: reached the 90% limit; the window is nearly full",
    )
    expect(target).to_have_attribute(
        "title",
        "Context 910k, 91 percent, Pressure: reached the 90% limit; the window is nearly full"
        " · 910001 / 1000000 tokens",
    )
    target.focus()
    tooltip = page.get_by_role("tooltip")
    expect(tooltip).to_contain_text("910001 / 1000000 tokens")
    target.hover()
    expect(tooltip).to_contain_text("910001 / 1000000 tokens")
    assert target.evaluate("""el => { const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return hit === el || el.contains(hit);
    }""")
    assert context.evaluate("""el => [...el.children].every(child => {
        const bounds = el.getBoundingClientRect();
        const range = document.createRange(); range.selectNodeContents(child);
        return [...range.getClientRects()].every(r => r.left >= bounds.left - 0.5 &&
            r.right <= bounds.right + 0.5 && r.top >= bounds.top - 0.5 &&
            r.bottom <= bounds.bottom + 0.5)
            && child.scrollWidth <= child.clientWidth + 1;
    })""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize("font_size", [20, 28])
def test_large_context_target_stays_put_when_tokens_arrive(
    server: E2EServer, logged_in: Page, font_size: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 320, "height": 900})
    mark = SessionMark("busy", session_id="one", context_tokens=910000, context_window=1000000)
    row = container(
        "work-active",
        "work",
        agent_status=(AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),),
    )
    server.push(snapshot_of(repo_group("work", row)))
    page.goto(server.url)
    page.evaluate(
        "n => { localStorage.setItem('jailbee.interfaceScale', '120'); "
        "localStorage.setItem('jailbee.bodyFontSize', String(n)); }",
        font_size,
    )
    page.reload()
    show_container_cards(page)
    assert page.evaluate(
        """size => innerWidth === 320 && matchMedia('(pointer: coarse)').matches &&
        getComputedStyle(document.documentElement).getPropertyValue('--font-size-body').trim()
            === `${size}px` && getComputedStyle(document.documentElement).zoom === '1.2'""",
        font_size,
    )
    card = page.locator('[data-container="work-active"]')
    target = card.locator('[data-session-action="context"]')
    expect(target).to_be_visible()
    expect(card.locator(".fixed-tokens")).to_have_count(0)
    before = target.bounding_box()
    assert before
    updated = replace(mark, fresh_tokens=9500000)
    server.push(
        snapshot_of(
            repo_group(
                "work",
                replace(
                    row,
                    agent_status=(
                        AgentSummary("claude", "busy", None, None, 1, sessions=(updated,)),
                    ),
                ),
            )
        )
    )
    expect(card.locator(".fixed-tokens")).to_be_visible()
    after = target.bounding_box()
    assert after
    assert [after[k] for k in ("x", "y", "width", "height")] == pytest.approx(
        [before[k] for k in ("x", "y", "width", "height")],
        abs=0.1,
    )
    assert target.evaluate("""el => { const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return hit === el || el.contains(hit);
    }""")


@pytest.mark.parametrize("width", [390, 1600])
def test_live_activity_and_tokens_keep_existing_targets(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 900})
    mark = SessionMark("busy", session_id="one", context_tokens=65000, context_window=200000)
    row = container(
        "work-active",
        "work",
        agent_status=(AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),),
    )
    server.push(snapshot_of(repo_group("work", row)))
    page.goto(server.url)
    show_container_cards(page)
    card = page.locator('[data-container="work-active"]')
    name = card.get_by_role("link", name="active", exact=True)
    context = card.locator('[data-session-action="context"]')
    expect(context).to_be_visible()

    def rect(locator: Locator) -> list[float]:
        return cast(
            list[float],
            locator.evaluate(
                """el => { const r = el.getBoundingClientRect();
                const c = el.closest('[data-container]').getBoundingClientRect();
                return [r.x-c.x, r.y-c.y, r.width, r.height];
            }"""
            ),
        )

    def hits(locator: Locator, point: list[float]) -> bool:
        return cast(
            bool,
            locator.evaluate(
                """(el, point) => {
                const card = el.closest('[data-container]').getBoundingClientRect();
                const hit = document.elementFromPoint(card.x + point[0], card.y + point[1]);
                return hit === el || el.contains(hit);
            }""",
                point,
            ),
        )

    visible_name = name.locator(".fixed-name")
    before_visible = rect(visible_name)
    before_name, before_context = rect(name), rect(context)
    name_point = [before_name[0] + before_name[2] / 2, before_name[1] + before_name[3] / 2]
    context_point = [
        before_context[0] + before_context[2] / 2,
        before_context[1] + before_context[3] / 2,
    ]
    assert hits(name, name_point) and hits(context, context_point)
    working = replace(row, job_kind="create", job_phase="cloning", job_live=True)
    server.push(snapshot_of(repo_group("work", working)))
    expect(card.get_by_text("Creating · cloning", exact=True)).to_be_visible()
    assert rect(name) == pytest.approx(before_name, abs=0.1)
    assert rect(visible_name) == pytest.approx(before_visible, abs=0.1)
    assert hits(name, name_point) and hits(context, context_point)
    server.push(snapshot_of(repo_group("work", row)))
    expect(card.get_by_text("Creating · cloning", exact=True)).to_have_count(0)
    assert rect(context) == pytest.approx(before_context, abs=0.1)
    assert hits(name, name_point) and hits(context, context_point)
    updated = replace(mark, fresh_tokens=9500000)
    server.push(
        snapshot_of(
            repo_group(
                "work",
                replace(
                    row,
                    agent_status=(
                        AgentSummary("claude", "busy", None, None, 1, sessions=(updated,)),
                    ),
                ),
            )
        )
    )
    expect(card.locator('[data-session-action="tokens"]')).to_be_visible()
    assert rect(context) == pytest.approx(before_context, abs=0.1)
    assert hits(name, name_point) and hits(context, context_point)


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_live_updates_keep_card_bounds_in_each_theme(
    server: E2EServer, logged_in: Page, theme: str
) -> None:
    logged_in.set_viewport_size({"width": 1600, "height": 900})
    _push(server)
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate("(el, theme) => { el.dataset.theme = theme }", theme)
    logged_in.emulate_media(reduced_motion="reduce")
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    before = {
        cards.nth(i).get_attribute("data-container"): cards.nth(i).bounding_box() for i in range(9)
    }
    long_name = "work-task-" + "long-name-" * 12
    updated = [
        container("work-task-0", "work", state="Stopped"),
        container(
            "work-task-1", "work", agent_status=(AgentSummary("claude", "busy", None, None, 1),)
        ),
        *(container(f"work-task-{i}", "work") for i in range(2, 8)),
        container("work-ork", "work", grant=GrantView(4, (), (), False, ())),
        container(long_name, "work"),
    ]
    server.push(snapshot_of(repo_group("work", *updated)))
    expect(cards).to_have_count(10)
    for name in before:
        box = logged_in.locator(f'[data-container="{name}"]').bounding_box()
        assert box is not None
        assert (box["width"], box["height"]) == (377, 124)
    boxes = [cards.nth(i).bounding_box() for i in range(10)]
    assert all(box is not None for box in boxes)
    for i, a in enumerate(boxes):
        assert a is not None
        for b in boxes[i + 1 :]:
            assert b is not None
            assert (
                a["x"] + a["width"] <= b["x"] + 0.1
                or b["x"] + b["width"] <= a["x"] + 0.1
                or a["y"] + a["height"] <= b["y"] + 0.1
                or b["y"] + b["height"] <= a["y"] + 0.1
            )


@pytest.mark.parametrize("zoom", [1, 1.25, 1.5])
def test_fine_pointer_narrow_grid_remains_usable(
    server: E2EServer, logged_in: Page, zoom: float
) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 390, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    logged_in.locator("html").evaluate("(el, zoom) => el.style.zoom = zoom", str(zoom))
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None and box["width"] > 0
        assert abs(box["height"] - 124 * zoom / 0.9) <= 2 * zoom


def test_narrow_fine_full_footer_fits(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 900})
    row = replace(
        container("work-active", "work"),
        pr_number=28491,
        pr_state="open",
        pr_slug="example/widgets",
        git_status=GitStatus("clean", "clean", "1", "conflict", unread_inbox=128),
        job_kind="create",
        job_phase="failed",
        grant=GrantView(4, (), (), False, ()),
    )
    child = container("work-child", "work", child=ChildView(row.name, "working", (), False, ()))
    server.push(snapshot_of(repo_group("work", row, child)))
    page.goto(server.url)
    show_container_cards(page)
    page.locator("html").evaluate("el => el.style.zoom = '1.5'")
    card = page.locator('[data-container="work-active"]')
    footer = card.get_by_role("group", name="Card indicators", exact=True)
    expect(card.get_by_label("128 unread inbox messages", exact=True)).to_have_text("99+")
    assert footer.evaluate("""el => {
        const f = el.getBoundingClientRect();
        const items = [...el.children].map(c => c.firstElementChild).filter(Boolean);
        return items.every((x, i) => {
            const r = x.getBoundingClientRect();
            return r.left >= f.left - 0.1 && r.right <= f.right + 0.1 &&
                items.slice(i + 1).every(y => {
                    const s = y.getBoundingClientRect();
                    return r.right <= s.left + 0.1 || s.right <= r.left + 0.1 ||
                        r.bottom <= s.top + 0.1 || s.bottom <= r.top + 0.1;
                });
        });
    }""")


@pytest.mark.parametrize("width", [226, 227, 390, 1600])
def test_child_count_fits_single_row_footer(server: E2EServer, logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 900})
    row = replace(
        container("work-active", "work"),
        grant=GrantView(4, (), (), False, ()),
        pr_number=28491,
        pr_state="open",
        pr_slug="example/widgets",
        git_status=GitStatus("clean", "clean", "1", "conflict", unread_inbox=128),
        job_kind="create",
        job_phase="failed",
    )
    children = [
        container(
            f"work-child-{i}",
            "work",
            child=ChildView(row.name, "working", (), False, ()),
            agent_status=(AgentSummary("claude", "busy", None, None, 1),),
        )
        for i in range(64)
    ]
    empty = replace(row, pr_number=None, pr_state=None, git_status=None, job_phase=None)
    partial = replace(row, git_status=GitStatus("clean", "clean", "1", "conflict"), job_phase=None)
    server.push(snapshot_of(repo_group("work", empty)))
    page.goto(server.url)
    show_container_cards(page)
    card = page.locator('[data-container="work-active"]')
    footer = card.get_by_role("group", name="Card indicators", exact=True)
    footer.scroll_into_view_if_needed()
    initial = footer.bounding_box()
    server.push(snapshot_of(repo_group("work", partial)))
    pr = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    expect(pr).to_be_visible()
    assert footer.bounding_box() == initial
    server.push(snapshot_of(repo_group("work", row, *children[:1])))
    pill = card.locator("[data-child-count]")
    expect(pill).to_contain_text("1/1")
    inbox = card.get_by_label("128 unread inbox messages", exact=True)
    expect(inbox).to_have_text("99+")
    current = footer.bounding_box()
    assert initial and current
    assert (initial["width"], initial["height"]) == (current["width"], current["height"])
    stable = None
    for count in (1, 10, 64):
        server.push(snapshot_of(repo_group("work", row, *children[:count])))
        expect(pill).to_contain_text(f"{count}/{count}")
        footer.scroll_into_view_if_needed()
        result = footer.evaluate("""el => {
            const children = [...el.children], pill = el.querySelector('[data-child-count]');
            const r = pill.getBoundingClientRect(), p = pill.parentElement.getBoundingClientRect();
            const range = document.createRange(); range.selectNodeContents(pill);
            const box = x => {const a = x.getBoundingClientRect(), b = el.getBoundingClientRect();
                return [a.left-b.left, a.top-b.top, a.width, a.height]};
            const items = children.map(c => c.firstElementChild).filter(Boolean);
            const rows = new Set(children.map(c => Math.round(c.getBoundingClientRect().top))).size;
            return {rows,
                fits: r.left >= p.left - .1 && r.right <= p.right + .1 &&
                    [...range.getClientRects()].every(x =>
                        x.left >= p.left - .1 && x.right <= p.right + .1),
                separated: items.every((x,i) => items.slice(i+1).every(y => {
                    const a=x.getBoundingClientRect(), b=y.getBoundingClientRect();
                    return a.right <= b.left+.1 || b.right <= a.left+.1 ||
                        a.bottom <= b.top+.1 || b.bottom <= a.top+.1;
                })),
                hits: items.map(x => {const a=x.getBoundingClientRect();
                    const hit=document.elementFromPoint(a.x+a.width/2,a.y+a.height/2);
                    return x.tagName === 'A' ? x.contains(hit) :
                        hit === el.closest('[data-container]').querySelector('.list-row-link');}),
                boxes: items.map(box)};
        }""")
        assert result["rows"] == (2 if width == 226 else 1), result
        assert result["fits"] and result["separated"] and all(result["hits"]), result
        if stable is None:
            stable = result["boxes"]
        else:
            assert result["boxes"] == stable
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_narrow_scaled_busy_card_keeps_readings_and_targets_separate(
    server: E2EServer, logged_in: Page
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 900})
    page.emulate_media(reduced_motion="reduce")
    short_name = "feature-" + "long-name-" * 5 + "tailend"
    name = f"work-{short_name}"
    pending = container(name, "work")
    server.push(snapshot_of(repo_group("work", pending)))
    page.goto(server.url)
    show_container_cards(page)
    page.locator("html").evaluate("el => el.style.zoom = '1.5'")
    card = page.locator(f'[data-container="{name}"]')
    name_link = card.get_by_role("link", name=short_name, exact=True)
    expect(name_link).to_be_visible()
    regions = [
        card.get_by_role("group", name=label, exact=True)
        for label in (
            "Access",
            "Git",
            "Usage",
            "Card indicators",
        )
    ]
    before = [locator.bounding_box() for locator in [card, name_link, *regions]]
    mark = SessionMark(
        "busy",
        session_id="one",
        context_tokens=910_000,
        context_window=1_000_000,
        fresh_tokens=9_500_000,
    )
    busy = replace(
        pending,
        agent_status=(AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),),
        git_status=GitStatus(
            "clean", "clean", "35", "ok", behind_count="6", target_diff="+124780 -8427"
        ),
        cpu_percent=587.2,
        memory_usage=37 * 1024**3,
    )
    server.push(snapshot_of(repo_group("work", busy)))
    _, git, usage, footer = regions
    expect(usage).to_contain_text("910k 91%")
    expect(usage).to_contain_text("Pressure")
    for value in ("+125k", "\N{MINUS SIGN}8.4k"):
        reading = git.get_by_text(value, exact=True)
        expect(reading).to_be_visible()
        assert reading.evaluate(
            "el => el.getBoundingClientRect().right <= "
            "el.closest('[role=group]').getBoundingClientRect().right + 1"
        )
    ends = name_link.locator(".name > span").evaluate_all(
        "ends => ends.map(el => [el.textContent, el.getBoundingClientRect().width, "
        "el.clientWidth, el.scrollWidth])"
    )
    assert ends[0][0].startswith("feature-") and ends[0][1] > 0 and ends[0][2] < ends[0][3]
    assert ends[1][0] == "tailend" and ends[1][1] > 0 and ends[1][2] == ends[1][3]
    after = [locator.bounding_box() for locator in [card, name_link, *regions]]
    assert before[0] and after[0]
    for old, new in zip(before, after, strict=True):
        assert old and new
        # Page chrome may change height when aggregate usage first arrives.
        assert [
            new["x"] - after[0]["x"],
            new["y"] - after[0]["y"],
            new["width"],
            new["height"],
        ] == pytest.approx(
            [old["x"] - before[0]["x"], old["y"] - before[0]["y"], old["width"], old["height"]],
            abs=1,
        )
    cpu = usage.get_by_role("link", name="CPU 587.2%:")
    memory = usage.get_by_role("link", name="Memory 37 GiB:")
    cpu_box, mem_box, footer_box = cpu.bounding_box(), memory.bounding_box(), footer.bounding_box()
    assert cpu_box and mem_box and footer_box
    assert cpu_box["x"] + cpu_box["width"] <= mem_box["x"] + 0.1
    assert cpu_box["y"] + cpu_box["height"] <= footer_box["y"] + 0.1
    cpu.click()
    expect(page).to_have_url(f"{server.url}/#/containers/{name}?section=activity")


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_coarse_phone_cards_have_stable_larger_targets(server: E2EServer, logged_in: Page) -> None:
    _push(server)
    logged_in.set_viewport_size({"width": 390, "height": 900})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    assert logged_in.evaluate("matchMedia('(pointer: coarse)').matches")
    assert float(logged_in.evaluate("getComputedStyle(document.documentElement).zoom")) == 1
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(9)
    heights = []
    for i in range(9):
        box = cards.nth(i).bounding_box()
        assert box is not None
        heights.append(box["height"])
    assert min(heights) == pytest.approx(184, abs=1)
    assert max(heights) - min(heights) < 1
    assert _columns(logged_in) == 1
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_only_the_orchestrator_card_is_emphasised(server: E2EServer, logged_in: Page) -> None:
    _push(server)
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    orchestrator = logged_in.locator('[data-container="work-ork"]')
    plain = logged_in.locator('[data-container="work-task-0"]')
    expect(orchestrator).to_contain_text("⎈")
    expect(plain).not_to_contain_text("⎈")
    border = "el => getComputedStyle(el).borderTopColor"
    primary = logged_in.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--md-primary')"
    ).strip()
    assert orchestrator.evaluate(border) != plain.evaluate(border)
    assert primary
    # The open card has a primary border alone, so the orchestrator also carries a tint of its own.
    fill = "el => getComputedStyle(el).backgroundColor"
    assert orchestrator.evaluate(fill) != plain.evaluate(fill)
