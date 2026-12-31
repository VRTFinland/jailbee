"""The container card's drawn marks at every text size: nothing overlaps, and digits sit centred."""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import combinations, pairwise
from typing import TYPE_CHECKING, Any

import pytest
from PIL import Image
from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, ModelRoute, SessionMark
from jailbee.git_status import GitStatus
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards, wait_for_animations
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo


def _mark(state: str, digit: str, **fields: Any) -> SessionMark:
    return SessionMark(
        state,
        START - timedelta(days=120),
        session_id=f"{digit * 8}-1111-4111-8111-111111111111",
        title=f"Task {digit}",
        **fields,
    )


def _agents(*marks: SessionMark) -> tuple[AgentSummary, ...]:
    return (AgentSummary("claude", "waiting", START, None, len(marks), sessions=marks),)


def _rows() -> list[ContainerInfo]:
    git = GitStatus("+124780 -8427", "+124780 -8427", "3", "ok", behind_count="1")
    git = replace(git, target_diff="+124780 -8427")
    kinds = ("docs", "ssh", "aws", "gcloud", "npm", "cargo", "kube", "pip", "maven")
    common: dict[str, Any] = {
        "git_status": git,
        "configured_mounts": kinds,
        "optional_mounts": ("docs", "kube", "pip"),
    }
    route = ModelRoute("route", "sol-high", None, True)
    states = ("waiting", "busy", "idle", "error:api")
    many = [_mark(states[i % 4], f"{i:x}") for i in range(12)]
    return [
        container(
            "work-one-authentication-flow",
            "work",
            agent_status=_agents(_mark("waiting", "f", model="jb-default-sol-high", route=route)),
            **common,
        ),
        container("work-many-authentication-flow", "work", agent_status=_agents(*many), **common),
        container("work-none-authentication-flow", "work", **common),
    ]


SIZES = [
    (294, "100", "16"),
    (294, "120", "20"),
    (294, "120", "28"),
    (390, "100", "16"),
    (390, "120", "20"),
    (390, "120", "28"),
]

# The boxes of what the header draws, those of its cells, and whether the
# three controls answer at their middle and near both ends.
_HEADER = """card => {
    const box = r => [r.left, r.right, r.top, r.bottom];
    const shown = [...card.querySelectorAll('[data-phase-target] svg, [data-pill-age], '
        + '[data-pill-model], .ui-pill, [data-row-menu] svg')]
        .filter(el => el.getClientRects().length);
    const marks = shown.map(el => {
        const range = document.createRange(); range.selectNodeContents(el);
        const text = el.matches('[data-pill-age]') ? range.getBoundingClientRect() : null;
        return [el.className.baseVal ?? el.className, box(text ?? el.getBoundingClientRect())];
    });
    const name = card.querySelector('.split-name');
    marks.push(['name', box(name.getBoundingClientRect())]);
    const pill = card.querySelector('.ui-pill'), edge = pill.getBoundingClientRect();
    const inside = document.createRange(); inside.selectNodeContents(pill);
    const cells = Object.fromEntries(Object.entries({phase: '[data-phase-target]',
        name: '[data-card-name]', agent: '[data-agent-pill]', menu: '[data-row-menu]'})
        .map(([key, selector]) => [key, card.querySelector(selector)]));
    const hit = ['phase', 'agent', 'menu'].map(key => {
        const r = cells[key].getBoundingClientRect();
        return [2, r.width / 2, r.width - 2].every(x =>
            cells[key].contains(document.elementFromPoint(r.left + x, r.top + r.height / 2)));
    });
    return {marks, cells: Object.fromEntries(Object.entries(cells)
            .map(([key, el]) => [key, box(el.getBoundingClientRect())])),
        pill: box(edge), inside: [...inside.getClientRects()].filter(r => r.width).map(box),
        hit, end: (() => { const text = name.lastElementChild.firstElementChild.firstChild;
            const range = document.createRange(); range.selectNodeContents(text);
            const ink = range.getBoundingClientRect(), all = name.getBoundingClientRect();
            return [ink.right <= all.right + 0.5, ink.right > all.left]; })(),
        letters: name.clientWidth / (parseFloat(getComputedStyle(name).fontSize) * 0.602),
        age: !!card.querySelector('[data-pill-age]')?.getClientRects().length,
        model: !!card.querySelector('[data-pill-model]')?.getClientRects().length};
}"""

_CHANGES = """card => {
    const ink = el => { const range = document.createRange(); range.selectNodeContents(el);
        const r = range.getBoundingClientRect(); return [r.left, r.right]; };
    return [...card.querySelectorAll('[data-diff]')].map(cell => {
        const r = cell.getBoundingClientRect();
        return {cell: [r.left, r.right],
            ink: [...cell.querySelectorAll('.added, .removed')].map(ink)};
    });
}"""


# Whether a mount's note is one line inside the cell, clear of the note before it.
_ONE_LINE_INSIDE = """note => {
    const ink = el => { const range = document.createRange(); range.selectNodeContents(el);
        return [...range.getClientRects()]; };
    const lines = ink(note), cell = note.closest('[data-card-target]').getBoundingClientRect();
    const before = ink(note.closest('.kind').previousElementSibling.querySelector('small'));
    return lines.length === 1 && lines[0].right <= cell.right + 0.5
        && before.every(r => r.right <= lines[0].left);
}"""


def _resize(page: Page, width: int, scale: str, font: str) -> None:
    page.set_viewport_size({"width": width, "height": 900})
    page.evaluate(
        """([scale, font]) => {
            localStorage.setItem('jailbee.interfaceScale', scale);
            localStorage.setItem('jailbee.bodyFontSize', font);
        }""",
        [scale, font],
    )
    page.reload()
    show_container_cards(page)


def _card(page: Page, name: str) -> Locator:
    card = page.locator(f'[data-container="work-{name}-authentication-flow"]')
    card.scroll_into_view_if_needed()
    return card


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize(("width", "scale", "font"), SIZES)
def test_nothing_in_the_card_overlaps_at_any_text_size(
    server: E2EServer, logged_in: Page, width: int, scale: str, font: str
) -> None:
    page = logged_in
    server.push(snapshot_of(repo_group("work", *_rows())))
    _resize(page, width, scale, font)
    places = []
    for name in ("one", "many", "none"):
        card = _card(page, name)
        expect(card.locator(".ui-pill")).to_be_visible()
        found = card.evaluate(_HEADER)
        where = (name, found)
        assert found["hit"] == [True, True, True], where
        for (_, a), (_, b) in combinations(found["marks"], 2):
            apart = a[1] <= b[0] + 0.2 or b[1] <= a[0] + 0.2 or a[3] <= b[2] + 1 or b[3] <= a[2] + 1
            assert apart, where
        left, right, _, _ = found["pill"]
        assert found["cells"]["agent"][0] - 0.2 <= left, where
        assert right <= found["cells"]["agent"][1] + 0.2, where
        assert found["inside"], where
        for x0, x1, _, _ in found["inside"]:
            assert left - 0.2 <= x0 and x1 <= right + 0.2, where
        for key in ("phase", "agent", "menu"):
            x0, x1, y0, y1 = found["cells"][key]
            assert min(x1 - x0, y1 - y0) >= 43.9, where
        # The end of the name is what stays when room is short.
        assert found["letters"] >= 5.5, where
        assert found["end"] == [True, True], where
        places.append([[x0, x1] for x0, x1, _, _ in found["cells"].values()])
        # The model goes first, then the age; both only where the cell cannot hold them.
        if name == "one":
            assert (found["age"], found["model"]) == {
                (294, "16"): (True, True),
                (390, "16"): (True, True),
                (390, "20"): (True, False),
            }.get((width, font), (False, False))
            pill = card.locator("[data-agent-pill]")
            hint = pill.get_attribute("aria-description") or ""
            assert (card.locator("[data-pill-age]").text_content() or "?") in hint
            assert "sol-high" in hint
        changes = card.evaluate(_CHANGES)
        assert [len(cell["ink"]) for cell in changes] == [2, 2]
        for cell in changes:
            for x0, x1 in cell["ink"]:
                assert cell["cell"][0] + 0.5 <= x0 and x1 <= cell["cell"][1] - 0.5, cell
        rest = card.locator("[data-mount-rest] small")
        expect(rest).to_have_text("2 on")
        assert rest.evaluate(_ONE_LINE_INSIDE), name
    # Whatever the agents do, nothing in the header moves.
    assert places[0] == places[1] == places[2]


# What the access cells draw, each with the box it has to stay in: the network and
# egress targets, and the notes below the mount letters.
_ACCESS = """card => {
    const span = rects => [Math.min(...rects.map(r => r.left)),
        Math.max(...rects.map(r => r.right))];
    const ink = el => { const range = document.createRange(); range.selectNodeContents(el);
        return span([...range.getClientRects(),
            ...[...el.querySelectorAll('svg')].map(svg => svg.getBoundingClientRect())]
            .filter(r => r.width && r.height)); };
    const box = el => { const r = el.getBoundingClientRect(); return [r.left, r.right]; };
    const targets = ['network', 'egress'].map(key => card.querySelector(`[data-${key}]`));
    const mounts = card.querySelector('[data-mounts]');
    return {figures: targets.map(el => [ink(el), box(el)]),
        notes: [...mounts.querySelectorAll('small')].map(el => [ink(el), box(mounts)])};
}"""


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
@pytest.mark.parametrize(
    ("width", "scale", "font"), [*SIZES, (360, "90", "16"), (390, "90", "28"), (430, "100", "16")]
)
def test_the_access_figures_stay_in_their_cells(
    server: E2EServer, logged_in: Page, width: int, scale: str, font: str
) -> None:
    page = logged_in
    kinds = tuple("abcdefghijklm")
    until = datetime.now(UTC) + timedelta(hours=23, minutes=58, seconds=50)
    rows = [
        container(
            f"work-{entries}-authentication-flow",
            "work",
            network="loose",
            loose_until=until,
            egress_extra=tuple(f"host-{i}.example.com" for i in range(entries)),
            configured_mounts=kinds,
            optional_mounts=kinds,
            mount_until=dict.fromkeys(kinds, until),
        )
        for entries in (3, 12, 120)
    ]
    server.push(snapshot_of(repo_group("work", *rows)))
    _resize(page, width, scale, font)
    for entries in (3, 12, 120):
        card = _card(page, str(entries))
        expect(card.locator("[data-mount-rest] small")).to_have_text("10 on")
        network = card.locator("[data-network]")
        assert re.fullmatch(r"23h\s*", network.inner_text())
        expect(network).to_have_accessible_description(re.compile("23h 58m left"))
        found = card.evaluate(_ACCESS)
        for group in found.values():
            for (left, right), (start, end) in group:
                assert start - 0.5 <= left and right <= end + 0.5, f"{entries}: {found}"
            for (before, _), (after, _) in pairwise(group):
                assert before[1] <= after[0], f"{entries}: {found}"


def test_a_card_at_its_full_width_shows_the_exact_loose_time(
    server: E2EServer, logged_in: Page
) -> None:
    until = datetime.now(UTC) + timedelta(hours=23, minutes=58, seconds=50)
    row = container("work-main", "work", network="loose", loose_until=until)
    server.push(snapshot_of(repo_group("work", row)))
    show_container_cards(logged_in)
    card = logged_in.locator('[data-container="work-main"]')
    assert card.locator("[data-network]").inner_text() == "23h58m"
    box = card.bounding_box()
    assert box is not None
    assert (round(box["width"], 1), round(box["height"], 1)) == (377, 124)


# The first digit of a meter's figure and the bar around it.
_DIGIT = """meter => {
    const text = document.createTreeWalker(meter.querySelector('.value'), NodeFilter.SHOW_TEXT);
    while (text.nextNode() && !/^\\d/.test(text.currentNode.data));
    const range = document.createRange();
    range.setStart(text.currentNode, 0); range.setEnd(text.currentNode, 1);
    const digit = range.getBoundingClientRect(), bar = meter.getBoundingClientRect();
    return [digit.left, bar.top, digit.right, bar.bottom];
}"""


def _off_centre(page: Page, meter: Locator, ratio: int) -> float:
    """How far the digit's ink lies below the bar's middle, in CSS pixels, from the drawn pixels."""
    left, top, right, bottom = (edge * ratio for edge in meter.evaluate(_DIGIT))
    shot = Image.open(io.BytesIO(page.screenshot())).convert("L")
    first = round(top)
    box = shot.crop((round(left), first, round(right), round(bottom)))
    width, height = box.size
    pixels = [[int(box.getpixel((x, y))) for x in range(width)] for y in range(height)]  # type: ignore[arg-type]  # "L" pixels are numbers
    ground = Counter(value for row in pixels for value in row).most_common(1)[0][0]
    # The e-ink theme outlines the bar; that line is not a digit.
    edge = round(1.5 * ratio)
    drawn = [max(abs(value - ground) for value in row) for row in pixels]
    full = max(drawn[edge : height - edge])
    assert full > 90, "the digit was not found"
    ink = [y for y in range(edge, height - edge) if drawn[y] > full / 10]
    upper, lower = float(ink[0]), float(ink[-1] + 1)
    if ratio > 1:  # a pale first or last row is one that the digit covers in part
        upper += 1 - drawn[ink[0]] / full
        lower -= 1 - drawn[ink[-1]] / full
    return ((upper + lower) / 2 - height / 2) / ratio


# Browsers draw a line of text at a whole CSS pixel, so a bar between two pixels
# would add that rounding to the reading. This puts it on one.
_ON_A_PIXEL = """meter => {
    const top = meter.getBoundingClientRect().top;
    const zoom = parseFloat(getComputedStyle(document.documentElement).zoom);
    meter.style.position = 'relative'; meter.style.top = `${(Math.round(top) - top) / zoom}px`;
}"""


@pytest.mark.parametrize("scale", ["90", "120"])
def test_a_meters_digits_are_centred_on_its_bar(
    make_server: Callable[..., E2EServer],
    new_context: Callable[..., Any],
    browser_errors: Any,
    scale: str,
) -> None:
    server = make_server(front_page_refresh_seconds=None)
    row = replace(
        container("work-main", "work"),
        agent_status=_agents(_mark("waiting", "a", context_tokens=20000, context_window=200000)),
        cpu_percent=70,
        memory_usage=6 * 1024**3,
    )
    server.push(snapshot_of(repo_group("work", row)))
    for ratio in (1, 2, 4):
        context = new_context(device_scale_factor=ratio, viewport={"width": 1280, "height": 600})
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        page.evaluate("scale => localStorage.setItem('jailbee.interfaceScale', scale)", scale)
        page.reload()
        show_container_cards(page)
        meters = page.locator('[data-container="work-main"] .meter')
        expect(meters).to_have_count(3)
        for meter in meters.all():
            meter.evaluate(_ON_A_PIXEL)
        for theme in ("light", "dark", "eink"):
            page.evaluate("theme => { document.documentElement.dataset.theme = theme; }", theme)
            wait_for_animations(page.locator("html"))
            found = [_off_centre(page, meter, ratio) for meter in meters.all()]
            # A digit of odd height in a bar of even height is half a pixel off at best.
            assert all(abs(off) <= 0.55 for off in found), (ratio, theme, found)
        context.close()
