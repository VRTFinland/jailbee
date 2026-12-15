"""The right-hand details panel's width: `+`/`-`/`=` and its left border's drag."""

from __future__ import annotations

import asyncio

from jailbee.dashboard.tui.layout import (
    DETAILS_COLS_STEP,
    MAX_PANEL_COLS,
    MIN_PANEL_COLS,
    MIN_TABLE_COLS,
)
from jailbee.db.view_prefs import ViewState
from tests.dashboard_fixtures import named_rows_group
from tests.dashboard_pilot import drive, make_app


def _keys(mocker, tmp_path, keys, *, view_state, size=(200, 50)):
    from jailbee.dashboard.tui import session as tsession

    saved = mocker.patch.object(tsession, "save_view_state")
    shown: list[tuple[int | None, int, int | None]] = []

    def note(app):
        width = app.query_one("#side-details").region.width
        shown.append((app.session.details_cols, width, app.session.details_rows))

    steps: list[object] = ["j", note]
    for key in keys:
        steps += [key, note]
    drive(mocker, steps, [named_rows_group(tmp_path, 3)], view_state=view_state, size=size)
    return shown, [(c.args[2].details_cols, c.args[2].details_rows) for c in saved.call_args_list]


def test_plus_and_minus_resize_the_right_panel_by_columns_and_save_it(mocker, tmp_path):
    shown, saved = _keys(
        mocker, tmp_path, ["plus", "minus", "minus"], view_state=ViewState(details_side="right")
    )
    base = 196 // 3
    step = DETAILS_COLS_STEP
    assert [(cols, width) for cols, width, _ in shown] == [
        (None, base),
        (base + step, base + step),
        (base, base),
        (base - step, base - step),
    ]
    assert saved == [(base + step, None), (base, None), (base - step, None)]
    assert all(rows is None for _, _, rows in shown)  # the height is left alone


def test_equals_returns_the_right_panel_to_its_built_in_width(mocker, tmp_path):
    shown, saved = _keys(
        mocker,
        tmp_path,
        ["equals_sign"],
        view_state=ViewState(details_side="right", details_cols=50),
    )
    assert [(cols, width) for cols, width, _ in shown] == [(50, 50), (None, 196 // 3)]
    assert saved == [(None, None)]


def test_the_width_keys_stop_at_the_panel_bounds(mocker, tmp_path):
    wide, saved = _keys(
        mocker,
        tmp_path,
        ["plus"],
        view_state=ViewState(details_side="right", details_cols=MAX_PANEL_COLS),
    )
    assert wide[-1][:2] == (MAX_PANEL_COLS, MAX_PANEL_COLS)
    assert saved == []  # nothing changed, nothing saved
    narrow, _ = _keys(
        mocker,
        tmp_path,
        ["minus"],
        view_state=ViewState(details_side="right", details_cols=MIN_PANEL_COLS + 1),
    )
    assert narrow[-1][:2] == (MIN_PANEL_COLS, MIN_PANEL_COLS)


def test_the_width_keys_stop_where_the_table_keeps_its_floor(mocker, tmp_path):
    # 110 inner columns: the table's floor (frozen column + 20) caps the panel below 80.
    shown, _ = _keys(
        mocker, tmp_path, ["plus"] * 30, view_state=ViewState(details_side="right"), size=(114, 50)
    )
    cols, width, _ = shown[-1]
    assert cols == width < MAX_PANEL_COLS
    assert shown[-2][:2] == shown[-1][:2]  # settled
    frozen = _frozen_cols(mocker, tmp_path, size=(114, 50))
    assert width == 110 - frozen - MIN_TABLE_COLS


def _frozen_cols(mocker, tmp_path, *, size):
    """The frozen first column's width, as the table measures it unscrolled."""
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
            )[1]
        )

    drive(mocker, [measure], [named_rows_group(tmp_path, 3)], size=size)
    assert got and got[0] > 0
    return got[0]


def test_a_saved_width_the_terminal_cannot_draw_survives_plus(mocker, tmp_path):
    # 110 inner columns hold a panel narrower than 80: it is drawn at the room, but
    # `+` there must not overwrite the saved 80 a wider terminal would show.
    room = 110 - _frozen_cols(mocker, tmp_path, size=(114, 50)) - MIN_TABLE_COLS
    assert room < MAX_PANEL_COLS  # the premise: the room clamps the saved width
    shown, saved = _keys(
        mocker,
        tmp_path,
        ["plus", "plus"],
        view_state=ViewState(details_side="right", details_cols=MAX_PANEL_COLS),
        size=(114, 50),
    )
    assert [(cols, width) for cols, width, _ in shown] == [(MAX_PANEL_COLS, room)] * 3
    assert saved == []


def test_minus_under_a_clamped_saved_width_shrinks_from_the_drawn_width(mocker, tmp_path):
    room = 110 - _frozen_cols(mocker, tmp_path, size=(114, 50)) - MIN_TABLE_COLS
    shown, saved = _keys(
        mocker,
        tmp_path,
        ["minus"],
        view_state=ViewState(details_side="right", details_cols=MAX_PANEL_COLS),
        size=(114, 50),
    )
    step = DETAILS_COLS_STEP
    assert [(cols, width) for cols, width, _ in shown] == [
        (MAX_PANEL_COLS, room),
        (room - step, room - step),
    ]
    assert saved == [(room - step, None)]


def test_widening_a_drag_past_the_room_keeps_a_wider_saved_width(mocker, tmp_path):
    seen = _drag(
        mocker,
        tmp_path,
        offset_x=0,
        distance=6,
        view_state=ViewState(details_side="right", details_cols=MAX_PANEL_COLS),
        size=(114, 50),
    )
    assert seen["before"] == seen["after"] < MAX_PANEL_COLS
    assert seen["pref"] == MAX_PANEL_COLS


def test_at_the_bottom_plus_still_changes_rows_not_columns(mocker, tmp_path):
    shown, saved = _keys(mocker, tmp_path, ["plus"], view_state=ViewState(show_details=True))
    assert shown[-1][0] is None and shown[-1][2] is not None
    assert saved[0][0] is None


def _drag(mocker, tmp_path, *, offset_x, distance, view_state=None, size=(200, 50)):
    from jailbee.dashboard.tui import session as tsession
    from jailbee.dashboard.tui.widgets import DetailsPanel

    saved = mocker.patch.object(tsession, "save_view_state")
    app = make_app(
        mocker,
        [named_rows_group(tmp_path, 3)],
        view_state=view_state or ViewState(details_side="right"),
    )
    seen: dict[str, int | None] = {}

    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await pilot.press("j")
            await pilot.pause()
            panel = app.query_one("#side-details", DetailsPanel)
            seen["before"] = panel.region.width
            left, y = panel.region.x, panel.region.y + 2
            await pilot.mouse_down(panel, offset=(offset_x, 2))
            await pilot.hover(offset=(left + offset_x - distance, y))
            await pilot.pause()
            await pilot.mouse_up(offset=(left + offset_x - distance, y))
            await pilot.pause()
            seen["after"] = panel.region.width
            seen["pref"] = app.session.details_cols
            seen["rows"] = app.session.details_rows

    asyncio.run(go())
    seen["saved"] = saved.call_args_list[-1].args[2].details_cols if saved.call_args_list else None
    return seen


def test_dragging_the_left_border_left_widens_the_right_panel(mocker, tmp_path):
    seen = _drag(mocker, tmp_path, offset_x=0, distance=6)
    assert seen["after"] == seen["before"] + 6
    assert seen["pref"] == seen["saved"] == seen["after"]
    assert seen["rows"] is None


def test_dragging_the_left_border_right_narrows_it(mocker, tmp_path):
    seen = _drag(mocker, tmp_path, offset_x=0, distance=-5)
    assert seen["after"] == seen["before"] - 5


def test_dragging_inside_the_right_panel_does_not_resize_it(mocker, tmp_path):
    seen = _drag(mocker, tmp_path, offset_x=3, distance=6)
    assert seen["pref"] is None
    assert seen["after"] == seen["before"]


def test_a_border_drag_with_a_wide_menu_open_resizes_from_the_panel_s_own_width(mocker, tmp_path):
    # The open menu widens the right column; the drag must not save the menu's width.
    from jailbee.dashboard.tui import session as tsession
    from jailbee.dashboard.tui.widgets import DetailsPanel

    saved = mocker.patch.object(tsession, "save_view_state")
    app = make_app(
        mocker,
        [named_rows_group(tmp_path, 3)],
        view_state=ViewState(details_side="right", details_cols=MIN_PANEL_COLS),
    )
    seen: dict[str, int | None] = {}

    async def go():
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await pilot.press("j", "enter")
            await pilot.pause()
            panel = app.query_one("#side-details", DetailsPanel)
            seen["column"] = app.query_one("#side").region.width
            seen["shown"] = app.session.details_cols_shown
            left, y = panel.region.x, panel.region.y + 1
            await pilot.mouse_down(panel, offset=(0, 1))
            await pilot.hover(offset=(left - 2, y))
            await pilot.pause()
            await pilot.mouse_up(offset=(left - 2, y))
            await pilot.pause()
            seen["pref"] = app.session.details_cols

    asyncio.run(go())
    # The premise: the menu is wider than the panel.
    assert seen["column"] is not None and seen["column"] > MIN_PANEL_COLS + 2
    assert seen["shown"] == MIN_PANEL_COLS
    assert seen["pref"] == MIN_PANEL_COLS + 2
    assert saved.call_args_list[-1].args[2].details_cols == MIN_PANEL_COLS + 2
