"""The details panel's side: the auto rule and the right-hand column split."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    ("inner", "expected"),
    [(90, 40), (120, 40), (150, 50), (240, 80), (300, 80)],
)
def test_the_built_in_panel_width_is_a_third_within_forty_and_eighty(inner, expected):
    from jailbee.dashboard.tui.layout import panel_cols

    assert panel_cols(inner) == expected


@pytest.mark.parametrize(("chosen", "expected"), [(10, 40), (55, 55), (200, 80)])
def test_a_chosen_panel_width_is_kept_within_the_same_bounds(chosen, expected):
    from jailbee.dashboard.tui.layout import panel_cols

    assert panel_cols(150, chosen) == expected


@pytest.mark.parametrize("side", ["bottom", "right"])
def test_an_explicit_side_is_kept_whatever_the_width(side):
    from jailbee.dashboard.tui.layout import resolve_details_side

    assert resolve_details_side(side, inner_width=50, table_full_width=500, panel_width=40) == side
    assert resolve_details_side(side, inner_width=500, table_full_width=10, panel_width=40) == side


def test_auto_goes_right_exactly_when_the_full_table_and_the_panel_fit():
    from jailbee.dashboard.tui.layout import resolve_details_side

    assert (
        resolve_details_side("auto", inner_width=160, table_full_width=110, panel_width=50)
        == "right"
    )
    assert (
        resolve_details_side("auto", inner_width=159, table_full_width=110, panel_width=50)
        == "bottom"
    )


def test_the_right_split_gives_the_panel_its_width_and_the_table_the_rest():
    from jailbee.dashboard.tui.layout import ColumnSplit, right_split

    assert right_split(inner_width=150, frozen_cols=20) == ColumnSplit(
        table_cols=100, panel_cols=50
    )
    assert right_split(inner_width=150, frozen_cols=20, details_cols=70) == ColumnSplit(80, 70)


def test_the_table_keeps_its_frozen_column_and_twenty_more():
    from jailbee.dashboard.tui.layout import ColumnSplit, right_split

    # 150 // 3 = 50 would leave the table 100; it needs 30 + 20 = 50, the panel may take 100 → 80.
    assert right_split(inner_width=150, frozen_cols=30, details_cols=80) == ColumnSplit(70, 80)
    assert right_split(inner_width=150, frozen_cols=60, details_cols=80) == ColumnSplit(80, 70)
    # Exactly the minimum panel is still a split; one column less is not.
    assert right_split(inner_width=100, frozen_cols=40) == ColumnSplit(60, 40)
    assert right_split(inner_width=99, frozen_cols=40) is None


def _menu(lines: int):
    def bottom(list_rows: int, details_rows: int | None) -> int:
        assert details_rows is None, "a right panel is never in the bottom area"
        return min(lines, list_rows + 2) if lines else 0

    return bottom


def _right(*, height=40, table_lines=10, want=8, shown=True, menu=0, notice=0, hint=0):
    from jailbee.dashboard.tui.layout import ColumnSplit, frame_layout

    return frame_layout(
        height=height,
        table_lines=table_lines,
        notice_lines=notice,
        hint_lines=hint,
        has_bottom=menu > 0,
        details_cap=want,
        details_want=want,
        details_fit=shown,
        bottom_lines=_menu(menu),
        details_pref=3,  # a bottom panel's height; the right column ignores it
        split=ColumnSplit(100, 50),
    )


def test_a_right_panel_takes_no_bottom_rows_and_carries_the_split():
    from jailbee.dashboard.tui.layout import ColumnSplit

    layout = _right(want=8)
    assert (layout.table_rows, layout.details_rows) == (10, 8)
    assert (layout.bottom_rows, layout.gap, layout.crop_top) == (0, False, 0)
    assert layout.split == ColumnSplit(100, 50)
    assert layout.details_room == 40 - 2


def test_bottom_mode_carries_no_split():
    from jailbee.dashboard.tui.layout import frame_layout

    layout = frame_layout(
        height=23,
        table_lines=10,
        notice_lines=0,
        hint_lines=0,
        has_bottom=False,
        details_cap=8,
        details_want=8,
        details_fit=True,
        bottom_lines=lambda _l, _d: 0,
    )
    assert layout.split is None


def test_a_short_table_row_grows_to_the_right_panels_height():
    layout = _right(table_lines=3, want=12)
    assert (layout.table_rows, layout.details_rows) == (14, 12)


def test_a_right_panel_stops_at_the_column_height():
    layout = _right(height=20, table_lines=60, want=30, notice=1, hint=1)
    assert (layout.table_rows, layout.details_rows) == (18, 16)


def test_a_bottom_menu_shortens_the_right_column():
    layout = _right(height=30, table_lines=60, want=30, menu=8)
    assert (layout.bottom_rows, layout.gap) == (8, True)
    assert (layout.table_rows, layout.details_rows) == (21, 19)  # 30 - menu 8 - gap 1


def test_a_right_panel_with_fewer_than_two_rows_is_dropped():
    assert _right(height=4, table_lines=60, want=8).details_rows == 2
    assert _right(height=3, table_lines=60, want=8).details_rows is None


def test_a_right_panel_not_drawn_leaves_the_table_its_own_lines():
    layout = _right(table_lines=3, want=12, shown=False)
    assert (layout.table_rows, layout.details_rows) == (3, None)


def test_details_split_is_the_right_split_only_for_the_side_in_effect():
    from jailbee.dashboard.tui.layout import ColumnSplit, details_split

    kw = {"table_full_width": 110, "frozen_cols": 20}
    assert details_split("bottom", inner_width=160, **kw) is None
    assert details_split("right", inner_width=120, **kw) == ColumnSplit(80, 40)
    assert details_split("auto", inner_width=160, details_cols=50, **kw) == ColumnSplit(110, 50)
    assert details_split("auto", inner_width=159, details_cols=50, **kw) is None
    # The built-in width counts: a third of 164 is 54, and 110 + 54 fits exactly.
    assert details_split("auto", inner_width=164, **kw) == ColumnSplit(110, 54)
    assert details_split("auto", inner_width=163, **kw) is None
    # A narrow table fits beside the panel, but not with its frozen column plus twenty.
    assert details_split("auto", inner_width=64, table_full_width=24, frozen_cols=20) is None
    assert details_split("auto", inner_width=80, table_full_width=24, frozen_cols=20) == (
        ColumnSplit(40, 40)
    )


def test_auto_counts_a_tall_table_s_vertical_scrollbar():
    from jailbee.dashboard.tui.layout import ColumnSplit, details_split

    kw = {"table_full_width": 110, "frozen_cols": 20, "details_cols": 50}
    # The table is drawn a column narrower beside its scrollbar: 160 no longer fits.
    assert details_split("auto", inner_width=160, scrollbar_cols=1, **kw) is None
    assert details_split("auto", inner_width=161, scrollbar_cols=1, **kw) == ColumnSplit(111, 50)


def test_an_open_menu_widens_the_right_column_to_its_natural_width():
    from jailbee.dashboard.tui.layout import ColumnSplit, details_split

    kw = {"inner_width": 150, "table_full_width": 110, "frozen_cols": 20}
    assert details_split("right", menu_width=70, **kw) == ColumnSplit(80, 70)
    assert details_split("right", menu_width=51, **kw) == ColumnSplit(99, 51)
    # A menu narrower than the panel leaves the column as it is.
    assert details_split("right", menu_width=30, **kw) == ColumnSplit(100, 50)
    # Past the table's floor the table scrolls; only its frozen column is kept.
    assert details_split("right", menu_width=120, **kw) == ColumnSplit(30, 120)
    assert details_split("right", menu_width=140, **kw) == ColumnSplit(20, 130)


def test_a_wide_menu_does_not_change_what_auto_resolves_to():
    from jailbee.dashboard.tui.layout import ColumnSplit, details_split

    kw = {"table_full_width": 110, "frozen_cols": 20, "menu_width": 70}
    assert details_split("auto", inner_width=164, **kw) == ColumnSplit(94, 70)
    assert details_split("auto", inner_width=163, **kw) is None


def _column(*, height=40, table_lines=10, want=8, content=10, notice=0, hint=0, shown=True):
    """A right-mode frame with a menu of ``content`` rows (and a two-row border) in the column."""
    from jailbee.dashboard.tui.layout import ColumnSplit, frame_layout

    def side_box(list_rows: int) -> int:
        return min(content, list_rows) + 2

    return frame_layout(
        height=height,
        table_lines=table_lines,
        notice_lines=notice,
        hint_lines=hint,
        has_bottom=False,
        details_cap=want,
        details_want=want,
        details_fit=shown,
        bottom_lines=_menu(0),
        split=ColumnSplit(100, 50),
        side_box=side_box,
    )


def test_a_menu_stacks_over_the_details_in_the_right_column():
    layout = _column(height=40, table_lines=10, want=8, content=10)
    assert (layout.side_box_rows, layout.details_rows) == (12, 8)
    assert layout.table_rows == 12 + 8 + 2  # the row grows to hold the stack
    assert (layout.bottom_rows, layout.gap) == (0, False)


def test_the_details_shrink_under_a_tall_menu():
    layout = _column(height=21, table_lines=60, want=8, content=12, notice=1)
    assert (layout.table_rows, layout.side_box_rows, layout.details_rows) == (20, 14, 4)


def test_details_below_two_rows_under_a_menu_are_omitted():
    assert _column(height=18, table_lines=60, content=12).details_rows == 2
    assert _column(height=17, table_lines=60, content=12).details_rows is None


def test_a_menu_taller_than_the_column_is_held_to_it():
    layout = _column(height=10, table_lines=60, content=30, hint=1)
    assert (layout.table_rows, layout.side_box_rows, layout.details_rows) == (9, 9, None)
    assert layout.list_rows == 7


def test_without_a_menu_the_column_has_no_box():
    assert _right().side_box_rows == 0
