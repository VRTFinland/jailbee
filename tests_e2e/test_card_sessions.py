"""Opening agent sessions from a container card: one, several, none, and changing ones."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect
from sqlmodel import Session

from jailbee.agent_status import AgentSummary, ModelRoute, SessionMark
from jailbee.db.models import ContainerSession
from jailbee.git_status import GitStatus
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import card_body, log_in_with_pin, show_container_cards, tab_to
from tests_e2e.server import E2EServer

IDS = {
    name: f"{digit * 8}-1111-4111-8111-111111111111"
    for name, digit in (("fix", "a"), ("review", "b"), ("index", "c"), ("docs", "d"))
}
TITLES = {
    "fix": "Fix the login redirect",
    "review": "Review the API changes",
    "index": "Rebuild the search index",
    "docs": "Update the release notes",
}
MINUTES = {"fix": 2, "review": 14, "index": 30, "docs": 5}


@pytest.fixture
def cards(page: Page, make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    """A dashboard whose sessions have real transcripts to open."""
    project = tmp_path / "home" / "projects" / "-work-repo"
    project.mkdir(parents=True)
    for name, session_id in IDS.items():
        entry = {
            "uuid": name,
            "sessionId": session_id,
            "timestamp": "2026-11-02T10:00:00.000Z",
            "type": "user",
            "message": {"role": "user", "content": TITLES[name]},
        }
        (project / f"{session_id}.jsonl").write_text(json.dumps(entry) + "\n")
    server = make_server(agent_homes={"work": [("claude", tmp_path / "home")]}.get)
    server.push(snapshot_of(repo_group("work")))
    log_in_with_pin(page, server.url, server.pin.current)
    return server


def _push(server: E2EServer, *sessions: tuple[str | None, str], also: str | None = None) -> None:
    """Give `work-main` these (session, state) pairs; `also` is live in a second container too."""
    now = server.deps.clock()
    marks = tuple(
        SessionMark(
            state,
            now - timedelta(minutes=MINUTES.get(name or "", 1)),
            session_id=IDS[name] if name else None,
            title=TITLES[name] if name else "",
        )
        for name, state in sessions
    )

    def summary(own: tuple[SessionMark, ...]) -> tuple[AgentSummary, ...]:
        if not own:
            return ()
        ids = tuple(mark.session_id for mark in own if mark.session_id)
        return (
            AgentSummary(
                "claude", own[0].state, own[0].since, None, len(own), session_ids=ids, sessions=own
            ),
        )

    rows = [container("work-main", "work", agent_status=summary(marks))]
    if also:
        twin = SessionMark("busy", now, session_id=IDS[also], title=TITLES[also])
        rows.append(container("work-twin", "work", agent_status=summary((twin,))))
    server.push(snapshot_of(repo_group("work", *rows)))


def _card(page: Page) -> Locator:
    show_container_cards(page)
    card = page.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    return card


def _pill(card: Locator) -> Locator:
    return card.locator("[data-agent-pill]")


def _open(card: Locator, part: str) -> None:
    if part == "pill":
        _pill(card).click()
    else:
        card.click(position=card_body(card))


@pytest.mark.parametrize("part", ["surface", "pill"])
def test_one_session_opens_its_own_transcript(cards: E2EServer, page: Page, part: str) -> None:
    _push(cards, ("fix", "busy"))
    card = _card(page)
    _open(card, part)
    expect(page.get_by_role("heading", name=TITLES["fix"], exact=True)).to_be_visible()
    expect(page).to_have_url(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")


@pytest.mark.parametrize("part", ["surface", "pill"])
def test_modified_and_middle_clicks_open_the_transcript_in_a_new_tab(
    cards: E2EServer, page: Page, part: str
) -> None:
    _push(cards, ("fix", "busy"))
    card = _card(page)
    url = page.url
    target = _pill(card) if part == "pill" else card
    position = None if part == "pill" else card_body(card)
    for click in ({"modifiers": ["ControlOrMeta"]}, {"button": "middle"}):
        with page.context.expect_page() as opened:
            target.click(position=position, **click)
        expect(opened.value).to_have_url(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")
        opened.value.close()
        assert page.url == url


def test_a_figure_that_only_explains_itself_opens_what_the_card_does(
    cards: E2EServer, page: Page
) -> None:
    _push(cards, ("fix", "busy"))
    card = _card(page)
    figure = card.locator("span[data-context-meter]")
    transcript = f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}"
    url = page.url
    for click in ({"modifiers": ["ControlOrMeta"]}, {"button": "middle"}):
        with page.context.expect_page() as opened:
            figure.click(**click)
        expect(opened.value).to_have_url(transcript)
        opened.value.close()
        assert page.url == url
        expect(page.locator("[data-selection-mark]")).to_have_count(0)
    figure.click()
    expect(page).to_have_url(transcript)


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_a_tap_on_such_a_figure_opens_the_card_and_a_held_one_explains(
    cards: E2EServer, page: Page
) -> None:
    _push(cards, ("fix", "busy"))
    figure = _card(page).locator("span[data-context-meter]")
    url = page.url
    figure.scroll_into_view_if_needed()
    box = figure.bounding_box()
    assert box is not None
    point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    session = page.context.new_cdp_session(page)
    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    expect(page.get_by_role("tooltip")).to_be_visible()
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    assert page.url == url
    page.keyboard.press("Escape")
    expect(page.get_by_role("tooltip")).to_have_count(0)
    figure.tap()
    expect(page).to_have_url(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")


def test_the_name_opens_the_container_whatever_the_sessions(cards: E2EServer, page: Page) -> None:
    _push(cards, ("fix", "busy"))
    _card(page).get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(f"{cards.url}/#/containers/work-main")


def test_no_session_is_a_dim_pill_and_opens_the_container(cards: E2EServer, page: Page) -> None:
    _push(cards)
    card = _card(page)
    expect(_pill(card)).to_have_accessible_name("No live session")
    expect(_pill(card).locator(".ui-pill")).to_have_css("border-style", "dashed")
    _open(card, "pill")
    expect(page).to_have_url(f"{cards.url}/#/containers/work-main")


@pytest.mark.parametrize("part", ["surface", "pill"])
def test_several_sessions_open_one_chooser_of_all(cards: E2EServer, page: Page, part: str) -> None:
    _push(cards, ("index", "idle"), ("fix", "busy"), ("review", "waiting"), ("docs", "shell"))
    card = _card(page)
    pill = _pill(card)
    expect(pill).to_have_text(re.compile(r"◆\s*●\s*◐\s*\+1"))
    url = page.url
    _open(card, part)
    chooser = page.get_by_role("dialog", name="main · 4 live")
    expect(chooser).to_be_visible()
    expect(pill).to_have_attribute("aria-expanded", "true")
    assert page.url == url
    expect(chooser.get_by_role("listitem")).to_have_text(
        [
            re.compile(rf"14m\s*{TITLES['review']}\s*claude · waiting for you"),
            re.compile(rf"2m\s*{TITLES['fix']}\s*claude · working"),
            re.compile(rf"5m\s*{TITLES['docs']}\s*claude · shell"),
            re.compile(rf"30m\s*{TITLES['index']}\s*claude · idle"),
            "Session history",
        ]
    )
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(pill).to_be_focused()
    expect(page.get_by_role("tooltip")).to_have_count(0)

    _open(card, part)
    chooser.get_by_role("link", name=TITLES["index"]).click()
    expect(page.get_by_role("heading", name=TITLES["index"], exact=True)).to_be_visible()
    expect(page).to_have_url(f"{cards.url}/#/repos/work/sessions/claude/{IDS['index']}")


def test_shift_enter_on_the_card_opens_its_session_or_the_chooser(
    cards: E2EServer, page: Page
) -> None:
    _push(cards, ("fix", "busy"), ("review", "waiting"))
    card = _card(page)
    card.focus()
    page.keyboard.press("Shift+Enter")
    chooser = page.get_by_role("dialog", name="main · 2 live")
    expect(chooser).to_be_visible()
    page.keyboard.press("Escape")
    expect(chooser).to_have_count(0)
    # Back to where the key was pressed, not to the pill the chooser hangs from.
    expect(card).to_be_focused()
    _push(cards, ("fix", "busy"))
    expect(card.locator("a[data-card-surface]")).to_have_count(1)
    page.keyboard.press("Shift+Enter")
    expect(page).to_have_url(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")


def test_the_chooser_works_from_the_keyboard_and_leads_to_the_history(
    cards: E2EServer, page: Page
) -> None:
    _push(cards, ("fix", "busy"), ("review", "waiting"))
    pill = _pill(_card(page))
    tab_to(pill)
    page.keyboard.press("Enter")
    chooser = page.get_by_role("dialog", name="main · 2 live")
    expect(chooser).to_be_visible()
    chooser.get_by_role("button", name="Close sessions").press("Enter")
    expect(chooser).to_have_count(0)
    expect(pill).to_be_focused()
    page.keyboard.press("Enter")
    chooser.get_by_role("link", name="Session history").press("Enter")
    expect(page).to_have_url(f"{cards.url}/#/repos/work/sessions")


@pytest.mark.parametrize("identity", ["missing", "ambiguous"])
@pytest.mark.parametrize("part", ["surface", "pill"])
def test_a_session_without_a_sure_identity_never_navigates(
    cards: E2EServer, page: Page, identity: str, part: str
) -> None:
    if identity == "missing":
        _push(cards, (None, "busy"))
    else:
        _push(cards, ("fix", "busy"), also="fix")
    reason = "has not reported this session's id" if identity == "missing" else "several containers"
    card = _card(page)
    url = page.url
    expect(_pill(card)).to_have_accessible_description(re.compile(reason))
    _open(card, part)
    chooser = page.get_by_role("dialog", name="main · 1 live")
    expect(chooser.get_by_role("listitem").first).to_contain_text(reason)
    expect(chooser.get_by_role("link")).to_have_text(["Session history"])
    chooser.get_by_role("listitem").first.click()
    expect(chooser).to_be_visible()
    assert page.url == url


@pytest.mark.parametrize("part", ["surface", "pill"])
@pytest.mark.parametrize(
    "after",
    [(), (("review", "waiting"),), (("fix", "busy"), ("review", "waiting"))],
    ids=["ended", "replaced", "joined"],
)
def test_a_session_change_during_a_press_does_not_redirect_it(
    cards: E2EServer, page: Page, part: str, after: tuple[tuple[str, str], ...]
) -> None:
    _push(cards, ("fix", "busy"))
    card = _card(page)
    url = page.url
    if part == "pill":
        _pill(card).hover()
    else:
        card.hover(position=card_body(card))
    page.mouse.down()
    _push(cards, *after)
    expect(_pill(card)).not_to_have_accessible_name(re.compile("^claude: working"))
    page.mouse.up()
    page.wait_for_timeout(200)  # timing-policy: Observe that the release opens nothing.
    assert page.url == url
    expect(page.get_by_role("dialog")).to_have_count(0)
    # The next click acts on what the card shows now.
    _open(card, part)
    if len(after) > 1:
        expect(page.get_by_role("dialog", name="main · 2 live")).to_be_visible()
    elif after:
        expect(page).to_have_url(re.compile(IDS["review"]))
    else:
        expect(page).to_have_url(f"{cards.url}/#/containers/work-main")


def test_an_open_chooser_holds_its_rows_while_sessions_change(cards: E2EServer, page: Page) -> None:
    _push(cards, ("fix", "busy"), ("index", "idle"))
    card = _card(page)
    _pill(card).click()
    chooser = page.get_by_role("dialog", name=re.compile("^main · "))
    row = chooser.get_by_role("link", name=TITLES["index"])
    before = row.bounding_box()
    _push(cards, ("review", "waiting"), ("index", "waiting"))
    expect(chooser.get_by_role("listitem")).to_have_count(4)
    expect(chooser.get_by_role("listitem").first).to_contain_text("ended")
    assert row.bounding_box() == before
    chooser.get_by_role("link", name=TITLES["fix"]).click()
    expect(page.get_by_role("heading", name=TITLES["fix"], exact=True)).to_be_visible()


def test_nothing_in_the_header_moves_as_sessions_and_ages_change(
    cards: E2EServer, page: Page
) -> None:
    boxes = """el => ['[data-card-name]', '[data-agent-pill]'].map(part =>
        el.querySelector(part).getBoundingClientRect().toJSON())
        .concat(el.getBoundingClientRect().toJSON())"""
    _push(cards)
    card = _card(page)
    before = card.evaluate(boxes)
    symbols = []
    for sessions in (
        (("fix", "busy"),),
        (("index", "idle"),),
        (("fix", "busy"), ("review", "waiting"), ("index", "idle"), ("docs", "shell")),
        ((None, "error:quota"),),
    ):
        _push(cards, *sessions)
        expect(_pill(card).locator("[data-state]")).to_have_count(min(3, len(sessions)))
        assert card.evaluate(boxes) == before
        if len(sessions) == 1:
            symbols.append(_pill(card).locator(".symbol").bounding_box())
    assert symbols[0] == symbols[1] == symbols[2]


def test_selection_mode_only_toggles(cards: E2EServer, page: Page) -> None:
    for sessions in ((), (("fix", "busy"),), (("fix", "busy"), ("review", "waiting"))):
        _push(cards, *sessions)
        card = _card(page)
        url = page.url
        card.hover(position=card_body(card))
        page.mouse.down()
        page.wait_for_timeout(800)  # timing-policy: Hold past the long-press marking threshold.
        page.mouse.up()
        toolbar = page.get_by_role("toolbar", name="Selected containers")
        expect(toolbar).to_be_visible()
        for part, mark in (("surface", "empty"), ("pill", "checked")):
            _open(card, part)
            expect(card.locator("[data-selection-mark]")).to_have_attribute(
                "data-selection-mark", mark
            )
            assert page.url == url
            expect(page.get_by_role("dialog")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(toolbar).to_have_count(0)


# How far the current row's mark ends from the row's right edge.
_END_INSET = """row => {
    const mark = row.querySelector('.list-row-trailing svg').getBoundingClientRect();
    const zoom = parseFloat(getComputedStyle(document.documentElement).zoom);
    return (row.getBoundingClientRect().right - mark.right) / zoom;
}"""


@pytest.mark.parametrize("width", [390, 1280])
def test_an_ended_current_rows_mark_keeps_a_rows_end_inset(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.get_by_role("button", name="Open session chooser", exact=True).first.click()
    row = page.get_by_role("dialog").get_by_role("listitem").filter(has_text="ended · Current")
    # An ordinary row's end inset: 16 px and the border.
    assert 16 <= row.evaluate(_END_INSET) <= 17.5


def test_a_current_rows_mark_stays_when_its_session_ends(cards: E2EServer, page: Page) -> None:
    _push(cards, ("fix", "busy"), ("review", "waiting"))
    page.goto(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")
    page.locator("[data-session-container-card] [data-agent-pill]").click()
    row = page.get_by_role("dialog").get_by_role("listitem").filter(has_text="Current")
    expect(row).to_contain_text("working")
    live = row.evaluate(_END_INSET)
    assert 16 <= live <= 17.5
    _push(cards, ("review", "waiting"))
    expect(row).to_contain_text("ended")
    assert row.evaluate(_END_INSET) == live


def test_the_chooser_opens_from_a_card_inside_a_menu(cards: E2EServer, page: Page) -> None:
    _push(cards, ("fix", "busy"), ("review", "waiting"))
    page.goto(f"{cards.url}/#/repos/work/sessions/claude/{IDS['fix']}")
    expect(page.get_by_role("heading", name=TITLES["fix"], exact=True)).to_be_visible()
    # The container breadcrumb's submenu pins the full card above its rows.
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    breadcrumb.get_by_role("button", name=re.compile("^(work-)?main$")).click()
    popup = page.get_by_role("dialog").first
    popup.get_by_role("button", name="main", exact=True).click()
    pinned = popup.locator('.ui-menu-card-header [data-container="work-main"]')
    _pill(pinned).click()
    chooser = page.get_by_role("dialog", name="main · 2 live")
    expect(chooser).to_be_visible()
    expect(chooser.get_by_role("link", name=TITLES["fix"])).to_have_attribute(
        "aria-current", "true"
    )
    expect(chooser.get_by_role("listitem").nth(1)).to_contain_text("Current")
    page.keyboard.press("Escape")
    expect(chooser).to_have_count(0)
    expect(_pill(pinned)).to_be_focused()
    _pill(pinned).click()
    chooser.get_by_role("link", name=TITLES["review"]).click()
    expect(page.get_by_role("heading", name=TITLES["review"], exact=True)).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)


def test_the_pill_names_the_model_beside_a_symbol_that_never_moves(
    cards: E2EServer, page: Page
) -> None:
    def show(age: int, model: str | None, route: ModelRoute | None) -> Locator:
        now = cards.deps.clock()
        mark = SessionMark(
            "busy",
            now - timedelta(seconds=age),
            session_id=IDS["fix"],
            title=TITLES["fix"],
            last_event_at=now - timedelta(seconds=5),
            model=model,
            route=route,
        )
        summary = AgentSummary("claude", "busy", mark.since, None, 1, sessions=(mark,))
        row = replace(container("work-main", "work"), agent_status=(summary,))
        cards.push(snapshot_of(repo_group("work", row)))
        return _pill(_card(page))

    page.goto(cards.url)
    show_container_cards(page)
    fixed = []
    long_key = "review-gateway-with-a-long-name-medium"
    for age, model, route, label in (
        (5, None, None, "?"),
        (59, "claude-opus-5-5", ModelRoute("native"), "Opus"),
        (7200, "jb.sol-high", ModelRoute("route", "sol-high", builtin=True), "sol-h"),
        (93600, "jb.long", ModelRoute("route", long_key), long_key),
    ):
        pill = show(age, model, route)
        expect(pill.locator("[data-pill-model]")).to_have_text(label)
        box = pill.evaluate(
            """el => {
                const rect = part => el.querySelector(part).getBoundingClientRect();
                const text = part => { const r = document.createRange();
                    r.selectNodeContents(el.querySelector(part));
                    return r.getBoundingClientRect(); };
                const size = part => parseFloat(getComputedStyle(el.querySelector(part)).fontSize)
                    * getComputedStyle(document.documentElement).zoom;
                const age = rect('[data-pill-age]'), model = rect('[data-pill-model]');
                const symbol = rect('.symbol'), cell = el.getBoundingClientRect();
                return {symbol: symbol.toJSON(), cell: cell.toJSON(),
                    right: [text('[data-pill-age]').right, model.right],
                    ordered: age.bottom <= model.top + 1 && model.right <= symbol.left + 0.1,
                    inside: model.left >= cell.left && model.bottom <= cell.bottom,
                    sizes: [size('[data-pill-age]'), size('[data-pill-model]')]}; }"""
        )
        assert box["ordered"] and box["inside"], box
        assert box["right"][0] == pytest.approx(box["right"][1], abs=0.6)
        assert box["sizes"] == pytest.approx([11, 9], abs=0.1)
        fixed.append((box["symbol"], box["cell"], round(box["right"][1], 1)))
    assert all(each == fixed[0] for each in fixed), fixed
    # Only the display is cut: the key is whole in the inspection.
    pill.hover()
    tooltip = page.get_by_role("tooltip")
    expect(tooltip).to_contain_text(f"Route named by that model: {long_key}")
    expect(tooltip).to_contain_text(TITLES["fix"])
    pill.click()
    expect(page.get_by_role("heading", name=TITLES["fix"], exact=True)).to_be_visible()


def test_a_current_mapping_is_worded_as_todays_configuration(cards: E2EServer, page: Page) -> None:
    now = cards.deps.clock()
    marks = tuple(
        SessionMark("busy", now, session_id=IDS[name], title=TITLES[name], model=model, route=route)
        for name, model, route in (
            (
                "fix",
                "jb.codex.standard",
                ModelRoute("current_mapping", "terra-medium", "codex", builtin=True),
            ),
            ("review", "jb.gone.capable", ModelRoute("unresolved")),
        )
    )
    page.goto(cards.url)
    show_container_cards(page)
    for shown, label, evidence in (
        (marks[:1], "terra-m", "Current mapping in profile codex: terra-medium"),
        (marks[1:], "?", "Route unknown in the current configuration"),
    ):
        summary = AgentSummary("claude", "busy", now, None, 1, sessions=shown)
        cards.push(
            snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
        )
        pill = _pill(_card(page))
        expect(pill.locator("[data-pill-model]")).to_have_text(label)
        expect(pill).to_have_attribute("aria-description", re.compile(re.escape(evidence)))
    summary = AgentSummary("claude", "busy", now, None, 2, sessions=marks)
    cards.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    expect(_pill(_card(page)).locator("[data-state]")).to_have_count(2)
    _pill(_card(page)).click()
    items = page.get_by_role("dialog").get_by_role("listitem")
    expect(items.filter(has_text=TITLES["fix"])).to_contain_text("terra-m")
    expect(items.filter(has_text=TITLES["review"])).not_to_contain_text("?")


LONG = "Restore the checkout validation and move every one of its tests to the shared builders"


def _transcript(home: Path, name: str, title: str) -> None:
    """A session the agent gave a title of its own, after an opening prompt."""
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True, exist_ok=True)
    prompt = {
        "uuid": name,
        "sessionId": IDS[name],
        "timestamp": "2026-11-02T10:00:00.000Z",
        "type": "user",
        "message": {"role": "user", "content": "please look at this"},
    }
    named = {"type": "ai-title", "aiTitle": title, "sessionId": IDS[name]}
    (project / f"{IDS[name]}.jsonl").write_text(f"{json.dumps(prompt)}\n{json.dumps(named)}\n")


def _ran(server: E2EServer, name: str, session: str) -> None:
    """What the state service records while ``session`` runs in container ``name``."""
    at = server.deps.clock() - timedelta(hours=1)
    with Session(server.engine) as db:
        db.add(
            ContainerSession(
                container_name=name,
                container_uuid=f"uuid-{name}",
                agent="claude",
                session_id=IDS[session],
                first_seen=at,
                last_seen=at,
            )
        )
        db.commit()


def _titled(name: str, repo: str, server: E2EServer, live: str | None = None, **fields: Any) -> Any:
    now = server.deps.clock()
    status: tuple[AgentSummary, ...] = ()
    if live:
        mark = SessionMark("busy", now, session_id=IDS[live], title=TITLES[live], last_event_at=now)
        status = (
            AgentSummary(
                "claude", "busy", now, None, 1, session_ids=(IDS[live],), sessions=(mark,)
            ),
        )
    return container(name, repo, uuid=f"uuid-{name}", agent_status=status, **fields)


def _readable(prefix: str, *rows: Any) -> Any:
    """A repository whose agents could all be read, so an absent session has ended."""
    group = repo_group(prefix, *rows)
    group.agent_state_complete = True
    return group


@pytest.fixture
def titled(page: Page, make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    """Two repositories, each with an ended session; both homes hold a file of the second one."""
    homes = {prefix: tmp_path / prefix for prefix in ("work", "other")}
    _transcript(homes["work"], "index", LONG)
    _transcript(homes["work"], "fix", TITLES["fix"])
    _transcript(homes["work"], "docs", "Another repository's title")
    _transcript(homes["other"], "docs", "Write the migration")
    server = make_server(
        agent_homes=lambda prefix: [("claude", homes[prefix])], front_page_refresh_seconds=None
    )
    _ran(server, "work-main", "index")
    _ran(server, "other-main", "docs")
    server.push(
        snapshot_of(
            _readable("work", _titled("work-main", "work", server)),
            _readable("other", _titled("other-main", "other", server)),
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    return server


def test_an_ended_sessions_title_fills_the_free_footer_and_opens_it(
    titled: E2EServer, page: Page
) -> None:
    card = _card(page)
    title = card.locator("[data-latest-session]")
    expect(title).to_have_accessible_name(LONG)
    expect(title).to_have_css("font-style", "italic")
    found = title.evaluate(
        """el => {
            const text = el.querySelector('.title'), r = text.getBoundingClientRect();
            const footer = el.closest('[role=group]').getBoundingClientRect();
            const line = parseFloat(getComputedStyle(text).lineHeight);
            return {cut: text.scrollWidth > text.clientWidth, lines: Math.round(r.height / line),
                inside: r.left >= footer.left && r.right <= footer.right
                    && r.top >= footer.top - 0.5 && r.bottom <= footer.bottom + 0.5};
        }"""
    )
    assert found == {"cut": True, "lines": 1, "inside": True}
    title.hover()
    tooltip = page.get_by_role("tooltip")
    expect(tooltip).to_contain_text(LONG)
    expect(tooltip).to_contain_text("ended")
    other = page.locator('[data-container="other-main"] [data-latest-session]')
    expect(other).to_have_text("Write the migration")
    other.click()
    expect(page).to_have_url(f"{titled.url}/#/repos/other/sessions/claude/{IDS['docs']}")
    page.go_back()
    title.click()
    expect(page).to_have_url(f"{titled.url}/#/repos/work/sessions/claude/{IDS['index']}")
    expect(page.get_by_role("heading", name=LONG, exact=True)).to_be_visible()


def test_the_title_yields_its_span_and_never_redirects_a_press(
    titled: E2EServer, page: Page
) -> None:
    card = _card(page)
    title, url, size = card.locator("[data-latest-session]"), page.url, card.bounding_box()

    read = GitStatus("clean", "clean", "0", "ok", unmerged=0)

    def push(live: str | None = None, **fields: Any) -> None:
        fields = {"git_status": read, **fields}
        titled.push(
            snapshot_of(_readable("work", _titled("work-main", "work", titled, live, **fields)))
        )

    expect(title).to_have_text(LONG)
    # Half is enough in one stretch: a pull request and an inbox leave 52%.
    push(pr_number=7, pr_state="open", inbox_unread=2)
    inbox = card.locator("[data-inbox]")
    expect(inbox).to_be_visible()
    expect(title).to_have_text(LONG)
    place, own = inbox.bounding_box(), title.bounding_box()
    assert place and own and own["x"] + own["width"] <= place["x"] + 0.5
    # A conflict and the outbox split the rest into smaller pieces.
    push(inbox_unread=2, outbox_pr=1, git_status=GitStatus("clean", "clean", "0", "conflict"))
    expect(card.locator("[data-conflict]")).to_be_visible()
    expect(title).to_have_count(0)
    assert inbox.bounding_box() == place
    push(inbox_unread=2)
    expect(title).to_have_text(LONG)
    # Another session becomes the latest between press and release.
    title.hover()
    page.mouse.down()
    push("fix", inbox_unread=2)
    expect(title).to_have_text(TITLES["fix"])
    page.mouse.up()
    expect(title).to_have_css("font-style", "normal")
    assert page.url == url
    assert card.bounding_box() == size
    title.click()
    expect(page).to_have_url(f"{titled.url}/#/repos/work/sessions/claude/{IDS['fix']}")
