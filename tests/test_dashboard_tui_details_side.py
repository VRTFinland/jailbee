"""The details panel's side: `L` cycles it, the view state keeps it, the frame draws it."""

from __future__ import annotations

from dataclasses import replace

import pytest

from jailbee.dashboard.tui import keys as tkeys
from jailbee.dashboard.tui.layout import FRAME_INSET_COLS, MIN_TABLE_COLS
from jailbee.db.view_prefs import ViewState
from tests.dashboard_fixtures import named_rows_group
from tests.dashboard_pilot import Resize, bare_session, drive


def test_capital_l_parses_to_the_side_key():
    assert tkeys.parse_key("L") == "details-side"
    assert tkeys.parse_key("l") != "details-side"  # lowercase stays a menu letter


def test_l_is_no_menu_letter_the_table_would_shadow(mocker, tmp_path):
    from jailbee.dashboard import model as dmodel
    from tests.dashboard_fixtures import ci

    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    assert not session.open_menu_for_letter("L")  # the repo heading's menu
    session.handle_key("down")
    assert not session.open_menu_for_letter("L")  # the container's menu


def test_the_help_lists_the_side_key():
    from jailbee.dashboard.tui.frame import help_lines

    text = "\n".join(help_lines())
    assert "cycle the details panel side: bottom, right, auto" in text
    assert "make the details panel bigger/smaller" in text


def _panels(app):
    """Which details panel is drawn: ``bottom``, ``right`` or None."""
    bottom = app.query_one("#details")
    right = app.query_one("#side-details")
    assert not (bottom.display and right.display), "both panels drawn"
    return "bottom" if bottom.display else "right" if right.display else None


def _run(mocker, tmp_path, keys, *, size=(200, 50), view_state=None, extra=()):
    from jailbee.dashboard.tui import session as tsession

    saved = mocker.patch.object(tsession, "save_view_state")
    seen: list[tuple[str, str | None, str | None]] = []

    def note(app):
        seen.append((app.session.details_side, _panels(app), app.session.notice))

    steps: list[object] = ["j", note]
    for key in keys:
        steps += [key, note]
    steps += list(extra)
    run = drive(
        mocker,
        steps,
        [named_rows_group(tmp_path, 3)],
        view_state=view_state or ViewState(show_details=True),
        size=size,
    )
    run.seen = seen
    run.saved = [call.args[2].details_side for call in saved.call_args_list]
    return run


def test_l_cycles_bottom_right_auto_and_saves_each(mocker, tmp_path):
    run = _run(mocker, tmp_path, ["L", "L", "L"])

    assert [side for side, _, _ in run.seen] == ["bottom", "right", "auto", "bottom"]
    assert run.saved == ["right", "auto", "bottom"]


def test_the_notice_names_the_side_and_what_auto_chose(mocker, tmp_path):
    wide = _run(mocker, tmp_path, ["L", "L", "L"])
    assert [notice for _, _, notice in wide.seen[1:]] == [
        "Details: right",
        "Details: right (auto)",
        "Details: bottom",
    ]
    narrow = _run(mocker, tmp_path, ["L", "L"], size=(60, 50))
    assert narrow.seen[-1][2] == "Details: bottom (auto)"


def test_the_notice_says_when_right_is_too_narrow_and_shown_at_the_bottom(mocker, tmp_path):
    run = _run(mocker, tmp_path, ["L"], size=(60, 50))
    assert run.seen[-1][:2] == ("right", "bottom")
    assert run.seen[-1][2] == "Details: right (too narrow, shown at the bottom)"


def test_the_panel_moves_to_the_side_in_effect(mocker, tmp_path):
    run = _run(mocker, tmp_path, ["L", "L", "L"])
    assert [panel for _, panel, _ in run.seen] == ["bottom", "right", "right", "bottom"]


def test_right_puts_the_panel_beside_the_table(mocker, tmp_path):
    from jailbee.dashboard.tui.widgets import FleetTable

    regions = []

    def measure(app):
        table = app.query_one(FleetTable).region
        panel = app.query_one("#side-details").region
        regions.append((table, panel))

    _run(mocker, tmp_path, [], view_state=ViewState(details_side="right"), extra=[measure])
    table, panel = regions[0]
    assert panel.x >= table.right  # beside, not below
    assert panel.y == table.y
    assert panel.width == 196 // 3 == 65  # a third of the inner width


def test_auto_follows_a_terminal_resize(mocker, tmp_path):
    shown = []
    run = _run(
        mocker,
        tmp_path,
        [],
        view_state=ViewState(details_side="auto"),
        extra=[
            lambda app: shown.append(_panels(app)),
            Resize(60, 50),
            lambda app: shown.append(_panels(app)),
            Resize(200, 50),
            lambda app: shown.append(_panels(app)),
        ],
    )
    assert run.seen[0][1] == "right"
    assert shown == ["right", "bottom", "right"]


def test_v_hides_the_right_panel_and_gives_the_table_the_width_back(mocker, tmp_path):
    from jailbee.dashboard.tui.widgets import FleetTable

    widths = []
    run = _run(
        mocker,
        tmp_path,
        ["v"],
        view_state=ViewState(details_side="right"),
        extra=[lambda app: widths.append(app.query_one(FleetTable).region.width)],
    )
    assert [panel for _, panel, _ in run.seen] == ["right", None]
    assert widths == [196]  # the whole inner width


@pytest.mark.parametrize("side", ["bottom", "right", "auto"])
def test_a_stored_side_is_used_on_the_next_start(mocker, tmp_path, side):
    run = _run(mocker, tmp_path, [], view_state=ViewState(details_side=side))
    assert run.seen[0][0] == side


def _regions(app):
    from jailbee.dashboard.tui.widgets import FleetTable

    box = app.frame.native_box
    return {
        "table": app.query_one(FleetTable).region,
        "box": box.region if box is not None and box.display else None,
        "host": box.parent.id if box is not None and box.parent is not None else None,
        "details": app.query_one("#side-details").region
        if app.query_one("#side-details").display
        else None,
        "bottom": app.query_one("#details").display,
    }


def test_a_menu_opens_in_the_right_column_above_the_details(mocker, tmp_path):
    seen = []
    _run(
        mocker,
        tmp_path,
        [],
        view_state=ViewState(details_side="right"),
        extra=["enter", lambda app: seen.append(_regions(app))],
    )
    got = seen[0]
    assert got["host"] == "side"
    table, box, details = got["table"], got["box"], got["details"]
    assert box.y == table.y  # at the top of the column
    assert box.x >= table.right and box.x == details.x
    assert details.y >= box.bottom  # the details below the menu
    assert not got["bottom"]


def test_a_bottom_side_menu_stays_in_the_bottom_area(mocker, tmp_path):
    seen = []
    _run(mocker, tmp_path, [], extra=["enter", lambda app: seen.append(_regions(app))])
    assert seen[0]["host"] == "bottom"
    assert seen[0]["box"].y > seen[0]["table"].bottom - 1


def test_a_menu_wider_than_the_panel_widens_the_right_column(mocker, tmp_path):
    seen = []

    def note(app):
        seen.append((app.frame.native_box.natural_width(), app.query_one("#side").region.width))

    _run(
        mocker,
        tmp_path,
        [],
        view_state=ViewState(details_side="right", details_cols=40),
        extra=[lambda app: seen.append((0, app.query_one("#side").region.width)), "enter", note],
    )
    (_, before), (natural, after) = seen
    assert before == 40
    assert natural > 40  # the test's premise: this menu is wider than the panel
    assert after == natural


def test_an_open_menu_follows_an_auto_flip(mocker, tmp_path):
    from jailbee.dashboard.tui.native import OverlayBox

    hosts = []

    def note(app):
        boxes = list(app.query(OverlayBox))
        hosts.append((_regions(app)["host"], len(boxes)))

    _run(
        mocker,
        tmp_path,
        [],
        view_state=ViewState(details_side="auto"),
        extra=["enter", note, Resize(60, 50), note, Resize(200, 50), note, "down", note],
    )
    assert hosts == [("side", 1), ("bottom", 1), ("side", 1), ("side", 1)]


@pytest.mark.parametrize("side", ["right", "auto"])
def test_with_no_containers_the_placeholder_gets_the_full_width(mocker, side):
    from jailbee.dashboard.tui.widgets import FleetTable

    seen = []

    def measure(app):
        seen.append((app.query_one(FleetTable).region.width, app.query_one("#side").display))

    drive(mocker, [measure], [], view_state=ViewState(details_side=side), size=(200, 50))
    assert seen == [(196, False)]  # no blank right column beside the placeholder


def _full_width(mocker, groups):
    from jailbee.dashboard.tui import fleet

    got: list[int] = []

    def measure(app):
        view = app.session.view()
        got.append(
            fleet.full_width(
                view.groups,
                now=view.now,
                enabled=view.enabled,
                folded=view.folded,
                column_widths=view.column_widths,
                shown_columns=view.shown_columns,
                sort=view.sort,
            )[0]
        )

    drive(mocker, [measure], groups, view_state=_ALL_COLUMNS, size=(200, 50))
    return got[0]


def _all_columns() -> ViewState:
    from jailbee.dashboard.columns import all_column_names

    return ViewState(columns=all_column_names())


_ALL_COLUMNS = _all_columns()
PANEL_COLS = 50  # the right panel's width in the threshold test


@pytest.mark.parametrize(
    ("rows", "extra", "expected"), [(3, 0, "right"), (60, 0, "bottom"), (60, 1, "right")]
)
def test_auto_at_the_threshold_counts_a_tall_table_s_scrollbar(
    mocker, tmp_path, rows, extra, expected
):
    # The table plus a PANEL_COLS panel fill the inner width exactly; a table taller
    # than its rows is drawn beside a one-column scrollbar and would scroll sideways.
    # Every column is shown, so the table is wider than the right split's own floor.
    groups = [named_rows_group(tmp_path, rows)]
    full = _full_width(mocker, groups)
    assert full > MIN_TABLE_COLS + 40  # the premise: only the threshold decides
    width = full + PANEL_COLS + FRAME_INSET_COLS + extra
    seen = []
    drive(
        mocker,
        [lambda app: seen.append((_panels(app), app.session.details_auto_side))],
        groups,
        view_state=replace(_ALL_COLUMNS, details_side="auto", details_cols=PANEL_COLS),
        size=(width, 30),
    )
    assert seen == [(expected, expected)]
