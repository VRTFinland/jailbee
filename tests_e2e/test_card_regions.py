"""The card's own regions on the seeded dashboard: shortcuts, destinations and a full footer."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from jailbee.agent_status import AgentSummary
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from jailbee.orchestration.view import ChildView, GrantView
from jailbee.state_service.protocol import ActionEntry
from tests.web_fakes import START, container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo

MINUS = "\N{MINUS SIGN}"


def _policy(**extra: Any) -> RemoteWebConfig:
    return RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), **extra)


def _open(server: E2EServer, page: Page, *rows: ContainerInfo) -> Locator:
    group = repo_group("work", *rows)
    group.optional_mounts = ("docs", "ssh")
    group.web_mountable = ("docs", "ssh")
    server.push(snapshot_of(group))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    card = page.locator(f'[data-container="{rows[0].name}"]')
    expect(card).to_be_visible()
    return card


def _push(server: E2EServer, *rows: ContainerInfo) -> None:
    group = repo_group("work", *rows)
    group.optional_mounts = ("docs", "ssh")
    group.web_mountable = ("docs", "ssh")
    server.push(snapshot_of(group))


def _finish(
    server: E2EServer,
    status: int = 0,
    error: str | None = None,
    finished_at: datetime | None = None,
) -> None:
    source = server.snapshots.only
    request = source.runs[-1]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        finished=True,
        state="failed" if status else "done",
        status=status,
        error=error,
        finished_at=finished_at,
    )


def _later(minutes: int) -> datetime:
    """A deadline whose whole minutes still read as ``minutes`` for a while."""
    return datetime.now(UTC) + timedelta(minutes=minutes, seconds=50)


def _base(**fields: Any) -> ContainerInfo:
    return container("work-main", "work", configured_mounts=("docs", "ssh"), **fields)


MOUNT_ROWS = [
    {"kind": "docs", "description": "Documents", "path": "~/docs"},
    {"kind": "ssh", "description": "SSH agent", "path": "~/.ssh"},
]


@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "touch"])
def test_mount_cell_opens_shortcuts_and_shows_only_confirmed_changes(
    make_server: Callable[..., E2EServer], browser: Browser, touch: bool
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy(mounts=True))
    context = browser.new_context(
        has_touch=touch, is_mobile=touch, viewport={"width": 390 if touch else 1280, "height": 900}
    )
    try:
        page = context.new_page()
        row = _base()
        card = _open(server, page, row)
        cell = card.locator("[data-mounts]")
        expect(cell).to_have_accessible_name("0 of 2 optional mounts attached")
        # The cell is drawn anew as a button when the menus arrive.
        expect(card.locator("button[data-mounts]")).to_be_visible()
        before = cell.bounding_box()
        assert before
        source = server.snapshots.only
        source.view_rows["mounts"] = list(MOUNT_ROWS)
        cell.tap() if touch else cell.click()
        shortcuts = page.get_by_role("dialog", name="Mount shortcuts for main", exact=True)
        docs = shortcuts.get_by_role("switch", name="Mount docs", exact=True)
        expect(docs).not_to_be_checked()
        assert source.runs == []
        assert not page.url.endswith("/containers/work-main")
        docs.click()
        expect(shortcuts.get_by_label("Updating docs")).to_be_visible()
        wait_until(lambda: bool(source.runs))
        assert source.runs[-1].argv[:1] == ["mount"]
        # The command is done, but no gather has seen the mount yet.
        _finish(server)
        _push(server, row)
        expect(shortcuts.get_by_label("Updating docs")).to_be_visible()
        expect(card.locator('[data-mount="docs"] .mount-letter')).to_have_attribute(
            "data-level", "off"
        )
        until = {"docs": _later(42)}
        _push(server, _base(optional_mounts=("docs",), mount_until=until))
        expect(shortcuts.get_by_label("Updating docs")).to_have_count(0)
        expect(card.locator('[data-mount="docs"]')).to_have_text("D42m")
        expect(card.locator('[data-mount="ssh"]')).to_have_text("S")
        assert cell.bounding_box() == before
    finally:
        context.close()


def test_mount_letters_stay_plain_when_off_and_fit_their_cell(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy(mounts=True))
    kinds = ("aws", "bin", "cfg", "dat", "env", "foo", "gem", "hub", "ivy")
    page.add_init_script("localStorage.setItem('jailbee.theme', 'eink')")
    row = container(
        "work-main",
        "work",
        configured_mounts=kinds,
        optional_mounts=("aws", "hub"),
        mount_until={"aws": _later(9)},
    )
    card = _open(server, page, row)
    cell = card.locator("[data-mounts]")
    off = cell.locator('.mount-letter[data-level="off"]').first
    expect(off).to_have_css("text-decoration-line", "none")
    expect(cell.locator('.mount-letter[data-level="short"]')).to_have_css(
        "text-decoration-line", "underline"
    )
    expect(cell.locator("[data-mount-rest]")).to_have_text("+61 on")
    assert cell.evaluate(_INK_INSIDE)


def test_network_and_egress_have_their_own_targets(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy(network=True))
    row = _base(egress_extra=("pypi.org",))
    card = _open(server, page, row)
    network, egress = card.locator("[data-network]"), card.locator("[data-egress]")
    expect(network).to_have_accessible_name("Strict network")
    expect(network).to_have_text("")
    before = network.bounding_box()
    network.click()
    source = server.snapshots.only
    strict = page.get_by_role("menuitem", name=re.compile("^Strict"))
    expect(strict).to_contain_text("The network is already strict")
    expect(strict).to_be_disabled()
    assert source.runs == []
    page.get_by_role("menuitem", name="Loose for 15 minutes", exact=True).click()
    wait_until(lambda: bool(source.runs))
    assert source.runs[-1].argv == ["net", "loose", "--for", "15m", "work-main"]
    # Asking is not getting: the lock stays, with a busy mark, until a gather.
    expect(network).to_have_accessible_name("Strict network")
    expect(network.locator(".spinner")).to_be_visible()
    _finish(server, 1, "Refused by the host")
    _push(server, row)
    expect(network).to_have_accessible_description(re.compile("Refused by the host"))
    loose = replace(row, network="loose", loose_until=_later(15))
    _push(server, loose)
    expect(network).to_have_text("15m")
    assert network.bounding_box() == before
    egress.click()
    expect(page.get_by_role("dialog", name=re.compile("^Egress"))).to_be_visible()
    assert len(source.runs) == 1


def test_renewing_the_same_loose_time_is_no_failure(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy(network=True))

    def loose(**fields: Any) -> ContainerInfo:
        until = datetime.now(UTC) + timedelta(hours=1)
        return _base(network="loose", loose_until=until, **fields)

    network = _open(server, page, loose()).locator("[data-network]")
    network.click()
    page.get_by_role("menuitem", name="Loose for 1 hour", exact=True).click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    _finish(server, finished_at=START)
    # The snapshot of before the command, sent once more, proves nothing.
    _push(server, loose())
    expect(network.locator(".spinner")).to_be_visible()

    def gathered(seconds: int) -> None:
        group = repo_group("work", loose(inbox_unread=seconds))
        server.push(replace(snapshot_of(group), gathered_at=START + timedelta(seconds=seconds)))
        # Two readings in a row may reach the browser as one.
        expect(page.locator("[data-inbox]")).to_have_text(str(seconds))

    # Stamped after the command, but possibly begun before it ended.
    gathered(5)
    expect(network.locator(".spinner")).to_be_visible()
    gathered(6)
    expect(network.locator(".spinner")).to_have_count(0)
    expect(network).not_to_have_accessible_description(re.compile("Last change failed"))


def _sync(**fields: Any) -> GitStatus:
    return GitStatus(
        "+9 -2",
        "clean",
        "3",
        "ok",
        behind_count="1",
        target_diff="+124780 -8427",
        sync_target=SyncTarget("pr", "PR #42", "0" * 40, "pr"),
        **fields,
    )


def test_each_git_figure_opens_its_own_diff(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    card = _open(server, page, _base(git_status=_sync()))
    git = card.get_by_role("group", name="Git", exact=True)
    expect(git.locator('[data-diff="diff-target"]')).to_contain_text(f"+125k{MINUS}8.4k")
    source = server.snapshots.only
    cells = {
        "diff-target": ["git", "diff", "--against", "0" * 40, "work-main"],
        "diff-wt": ["git", "diff", "--wt", "work-main"],
    }
    boxes = []
    for index, (key, argv) in enumerate(cells.items(), 1):
        cell = git.locator(f'[data-diff="{key}"]')
        assert cell.evaluate(_INK_INSIDE), key
        boxes.append(cell.bounding_box())
        cell.click()

        def ran(count: int = index) -> bool:
            return len(source.runs) == count

        wait_until(ran)
        assert source.runs[-1].argv == argv
        _finish(server)
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
    first, second = boxes
    assert first and second
    assert first["x"] + first["width"] <= second["x"] + 0.1
    git.locator("[data-git]").click()
    expect(page.get_by_role("menuitem", name=re.compile("^Committed diff"))).to_be_visible()
    assert len(source.runs) == 2


def test_a_pull_request_click_is_left_to_the_browser(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    pull = replace(_base(pr_number=28491, pr_state="open"), pr_slug="acme/widgets")
    card = _open(server, page, pull)
    link = card.get_by_role("link", name="Pull request 28491: open", exact=True)
    expect(link).to_have_attribute("href", "https://github.com/acme/widgets/pull/28491")
    expect(link).to_have_attribute("target", "_blank")
    # Heard last, after the app: what it left alone the browser would open. Stopped
    # here, because the test must not reach GitHub.
    page.evaluate("""() => { window.left = []; window.addEventListener('click', event => {
        window.left.push([event.defaultPrevented, event.target.closest('a')?.href]);
        event.preventDefault();
    }); }""")
    here = page.url
    link.click()
    link.click(modifiers=["ControlOrMeta"])
    link.click(modifiers=["Shift"])
    assert page.evaluate("left") == [[False, "https://github.com/acme/widgets/pull/28491"]] * 3
    assert page.url == here
    expect(card).not_to_have_class(re.compile(r"\bselected\b"))


@pytest.mark.parametrize("theme", ["light", "eink"])
def test_open_and_predicted_conflicts_differ_in_shape(
    make_server: Callable[..., E2EServer], page: Page, theme: str
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    predicted = _base(git_status=replace(_sync(), conflict="conflict"))
    both = _base(git_status=replace(_sync(unmerged=2), conflict="conflict"))
    card = _open(server, page, predicted)
    # Set directly: the e-ink setting also holds back live updates.
    page.locator("html").evaluate("(el, theme) => { el.dataset.theme = theme }", theme)
    mark = card.locator("[data-conflict]")
    expect(mark).to_have_attribute("data-conflict", "predicted")
    shape = "el => el.querySelector('path').getAttribute('d')"
    warning, place = mark.evaluate(shape), mark.bounding_box()
    _push(server, both)
    expect(mark).to_have_attribute("data-conflict", "unresolved")
    assert mark.evaluate(shape) != warning
    assert mark.bounding_box() == place


# Whether every glyph and icon of a cell lies inside the cell.
_INK_INSIDE = """el => {
    const cell = el.getBoundingClientRect();
    const range = document.createRange(); range.selectNodeContents(el);
    const ink = [...range.getClientRects(),
        ...[...el.querySelectorAll('svg')].map(svg => svg.getBoundingClientRect())];
    return ink.length > 0 && ink.every(x => x.left >= cell.left - 0.1 && x.right <= cell.right + 0.1
        && x.top >= cell.top - 1 && x.bottom <= cell.bottom + 1);
}"""

_FOOTER = """el => {
    const box = r => [r.left, r.right, r.top, r.bottom].map(x => Math.round(x * 10) / 10);
    const footer = el.getBoundingClientRect();
    const cells = [...el.querySelectorAll('[data-card-target]')].map(target => {
        const r = target.getBoundingClientRect();
        const range = document.createRange(); range.selectNodeContents(target);
        const ink = [...range.getClientRects(),
            ...[...target.querySelectorAll('svg')].map(svg => svg.getBoundingClientRect())];
        const hit = [1, r.width / 2, r.width - 1].map(x =>
            target.contains(document.elementFromPoint(r.left + x, r.top + r.height / 2)));
        return {name: target.getAttribute('aria-label'), box: box(r), ink: ink.map(box), hit};
    });
    return {footer: box(footer), cells, page: [document.documentElement.scrollWidth, innerWidth],
        rows: new Set(cells.map(cell => cell.box[2])).size};
}"""


def _busy_footer(children: int) -> list[ContainerInfo]:
    row = replace(
        _base(
            pr_number=28491,
            pr_state="open",
            git_status=replace(_sync(), conflict="conflict"),
            job_kind="create",
            job_phase="failed",
            grant=GrantView(4, (), (), False, ()),
        ),
        pr_slug="acme/widgets",
        inbox_unread=128,
        outbox_pr=100,
        outbox_issue=28,
    )
    agent = (AgentSummary("claude", "busy", None, None, 1),)
    return [
        row,
        *(
            container(
                f"work-child-{i}",
                "work",
                child=ChildView(row.name, "working", (), False, ()),
                agent_status=agent,
            )
            for i in range(children)
        ),
    ]


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize(
    ("scale", "font", "rows"),
    [("120", "28", {294: 2, 310: 2, 340: 2, 390: 2}), ("100", "16", {294: 1, 320: 1, 390: 1})],
)
def test_a_full_footer_keeps_its_ink_and_targets_inside(
    server: E2EServer, logged_in: Page, scale: str, font: str, rows: dict[int, int]
) -> None:
    page = logged_in
    server.push(snapshot_of(repo_group("work", *_busy_footer(64))))
    page.goto(server.url)
    page.evaluate(
        """([scale, font]) => {
            localStorage.setItem('jailbee.interfaceScale', scale);
            localStorage.setItem('jailbee.bodyFontSize', font);
        }""",
        [scale, font],
    )
    page.reload()
    show_container_cards(page)
    footer = page.locator('[data-container="work-main"]').get_by_role(
        "group", name="Card indicators", exact=True
    )
    for width, expected in rows.items():
        page.set_viewport_size({"width": width, "height": 900})
        footer.scroll_into_view_if_needed()
        expect(footer.locator("[data-children]")).to_contain_text("64/64")
        expect(footer.locator("[data-outbox]")).to_have_text("99+")
        found = footer.evaluate(_FOOTER)
        assert len(found["cells"]) == 6, (width, found)
        assert found["rows"] == expected, (width, found)
        assert found["page"][0] <= found["page"][1], width
        left, right, top, bottom = found["footer"]
        for cell in found["cells"]:
            where = (width, cell)
            assert all(cell["hit"]), where
            x0, x1, y0, y1 = cell["box"]
            assert x0 >= left - 0.2 and x1 <= right + 0.2, where
            assert y0 >= top - 0.2 and y1 <= bottom + 0.2, where
            assert cell["ink"], where
            for ink in cell["ink"]:
                assert ink[0] >= x0 - 0.2 and ink[1] <= x1 + 0.2, where
        for i, a in enumerate(found["cells"]):
            for b in found["cells"][i + 1 :]:
                assert (
                    a["box"][1] <= b["box"][0] + 0.2
                    or b["box"][1] <= a["box"][0] + 0.2
                    or a["box"][3] <= b["box"][2] + 0.2
                    or b["box"][3] <= a["box"][2] + 0.2
                ), (width, a["name"], b["name"])


def test_footer_places_hold_through_refreshes_and_children_lead_to_their_section(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    rows = _busy_footer(3)
    card = _open(server, page, *rows)
    children = card.locator("[data-children]")
    expect(children).to_contain_text("3/3")
    before = children.bounding_box()
    quiet = _base(
        grant=GrantView(4, (), (), False, ()), git_status=_sync(unmerged=0), inbox_unread=0
    )
    _push(server, quiet, *rows[1:3])
    expect(children).to_contain_text("2/2")
    expect(card.locator("[data-inbox], [data-outbox], [data-conflict]")).to_have_count(0)
    assert children.bounding_box() == before
    children.click()
    expect(page).to_have_url(re.compile(r"/containers/work-main\?section=children$"))
    section = page.get_by_role("region", name="Children", exact=True).or_(
        page.locator('section[aria-label="Children"]')
    )
    expect(section.first.get_by_role("link", name="child-0", exact=True)).to_be_visible()


def test_what_could_not_be_read_is_unknown_not_absent(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    card = _open(server, page, _base(git_status=_sync(unmerged=0)))
    expect(card.locator("[data-agent-pill]")).to_have_text("—")
    expect(card.locator("[data-conflict]")).to_have_count(0)
    group = repo_group("work", _base())
    group.agent_state_complete = False
    server.push(snapshot_of(group))
    mark = card.locator("[data-conflict]")
    expect(mark).to_have_attribute("data-conflict", "unknown")
    expect(mark).to_have_accessible_name("Merge conflicts unknown")
    expect(card.locator("[data-agent-pill]")).to_have_text("?")
    expect(card.locator("[data-agent-pill]")).to_have_accessible_name(
        re.compile("Sessions unknown")
    )


def test_an_operation_takes_the_phase_place_and_opens_its_live_log(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(front_page_refresh_seconds=None, action_policy=_policy())
    idle = _base()
    card = _open(server, page, idle)
    place = card.locator("[data-phase-target]")
    name = card.get_by_role("link", name="main", exact=True)
    before = (place.bounding_box(), name.bounding_box(), card.bounding_box())
    working = _base(
        job_kind="autostart",
        job_phase="services",
        job_live=True,
        job_pid=4711,
        job_started_at=START,
    )
    _push(server, working)
    expect(place.locator(".spinner")).to_be_visible()
    expect(place).to_have_accessible_description(
        re.compile("Phase: services\\s+Open the live output")
    )
    assert (place.bounding_box(), name.bounding_box(), card.bounding_box()) == before
    place.click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    assert source.runs[-1].argv[:3] == ["job", "log", "--follow"]
    page.keyboard.press("Escape")
    _finish(server)
    _push(server, idle)
    expect(place.locator(".spinner")).to_have_count(0)
    expect(place).to_have_accessible_name("running, lifecycle of main")
