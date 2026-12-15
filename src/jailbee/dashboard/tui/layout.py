"""The terminal dashboard's height budget, Textual- and Rich-free.

The table keeps five rows plus its header before the bottom area may grow.
Lists retain their minimum window; details with fewer than two content rows
are omitted. The table then takes every line it has; details grow from their
guaranteed rows into what is left. Overflow loses the table, notice and gap
first, then the top of the bottom area, preserving the hint and the frame's
bottom border.

The details panel sits under the table (``bottom``) or beside it (``right``);
``auto`` picks ``right`` when the table's full width and the panel both fit.
On the right the panel is a third of the inner width, 40 to 80 columns, and
the table keeps its frozen first column plus twenty more.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from jailbee.dashboard.overlays import MIN_LIST_ROWS

if TYPE_CHECKING:
    from jailbee.db.view_prefs import DetailsSide

MIN_TABLE_ROWS = 5
FRAME_INSET_COLS = 4  # the dashboard frame's border and padding, either side
BOX_INSET_COLS = 4  # an overlay box's border and padding, either side
OVERLAY_BORDER_ROWS = 2
MIN_DETAILS_ROWS = 2
MIN_PANEL_COLS = 40  # one label/value pair (DETAILS_PAIR_WIDTH) plus the box insets
MAX_PANEL_COLS = 80
MIN_TABLE_COLS = 20  # what the table keeps beside its frozen first column
DETAILS_COLS_STEP = 4  # columns a `+`/`-` press adds to or takes from a right panel


@dataclass(frozen=True)
class ColumnSplit:
    """The inner width shared between the table and a right-hand details panel."""

    table_cols: int
    panel_cols: int


def panel_cols(inner_width: int, details_cols: int | None = None) -> int:
    """The right panel's width: the chosen one, or a third of the inner width, clamped."""
    wanted = inner_width // 3 if details_cols is None else details_cols
    return max(MIN_PANEL_COLS, min(wanted, MAX_PANEL_COLS))


def resolve_details_side(
    side: DetailsSide,
    *,
    inner_width: int,
    table_full_width: int,
    panel_width: int,
    scrollbar_cols: int = 0,
) -> Literal["bottom", "right"]:
    """The side in effect: ``auto`` is ``right`` iff the unscrolled table and the panel fit.

    ``scrollbar_cols`` is the table's vertical scrollbar, drawn beside a table
    taller than its rows; the table needs its full width besides it.
    """
    if side != "auto":
        return side
    fits = table_full_width + scrollbar_cols + panel_width <= inner_width
    return "right" if fits else "bottom"


def right_split(
    *, inner_width: int, frozen_cols: int, details_cols: int | None = None, menu_width: int = 0
) -> ColumnSplit | None:
    """The columns for a right panel, or None when not even the narrowest one fits.

    An open menu (``menu_width``, its natural width) widens the column so it
    is not cut; the table then scrolls horizontally, keeping its frozen column.
    """
    panel = min(panel_cols(inner_width, details_cols), inner_width - frozen_cols - MIN_TABLE_COLS)
    if panel < MIN_PANEL_COLS:
        return None
    panel = max(panel, min(menu_width, inner_width - frozen_cols))
    return ColumnSplit(inner_width - panel, panel)


def details_split(
    side: DetailsSide,
    *,
    inner_width: int,
    table_full_width: int,
    frozen_cols: int,
    details_cols: int | None = None,
    menu_width: int = 0,
    scrollbar_cols: int = 0,
) -> ColumnSplit | None:
    """The column split for the side in effect; None puts the panel at the bottom.

    A ``right`` (chosen or resolved) that cannot keep the table its frozen
    column plus :data:`MIN_TABLE_COLS` beside the narrowest panel falls back to the bottom.
    ``auto`` is resolved at the panel's own width, counting a tall table's
    vertical scrollbar (``scrollbar_cols``); an open menu only widens the column.
    """
    resolved = resolve_details_side(
        side,
        inner_width=inner_width,
        table_full_width=table_full_width,
        panel_width=panel_cols(inner_width, details_cols),
        scrollbar_cols=scrollbar_cols,
    )
    if resolved != "right":
        return None
    return right_split(
        inner_width=inner_width,
        frozen_cols=frozen_cols,
        details_cols=details_cols,
        menu_width=menu_width,
    )


@dataclass(frozen=True)
class FrameLayout:
    table_rows: int
    """Table lines, including the header; zero hides it."""
    notice_rows: int
    gap: bool
    details_rows: int | None
    """Details content rows; None omits the panel."""
    list_rows: int
    """Maximum content rows for a menu or picker."""
    bottom_rows: int
    """Bottom area lines before cropping."""
    crop_top: int
    """Lines removed from the bottom area's top."""
    details_room: int = 0
    """The most details content rows this frame could give, whatever is asked for."""
    split: ColumnSplit | None = None
    """The table/panel columns when the details panel is on the right; None at the bottom."""
    side_box_rows: int = 0
    """Lines of the menu box stacked over a right panel, in the right column; 0 when none."""


def frame_layout(
    *,
    height: int,
    table_lines: int,
    notice_lines: int,
    hint_lines: int,
    has_bottom: bool,
    details_cap: int,
    details_want: int,
    details_fit: bool,
    bottom_lines: Callable[[int, int | None], int],
    details_pref: int | None = None,
    split: ColumnSplit | None = None,
    side_box: Callable[[int], int] | None = None,
) -> FrameLayout:
    """Budget the frame's inner height using a bottom-area line counter.

    ``details_cap`` is the rows the details panel is guaranteed, ``details_want``
    the rows it would use; it gets the difference only from rows the table
    does not need. ``details_pref``, the user's chosen height, replaces both,
    still within what the table's floor leaves.

    With ``split`` the details panel sits right of the table (see
    :func:`_right_layout`); without it the result is the bottom layout.
    ``side_box`` counts the lines of a menu open in that right column for at
    most the given content rows; the bottom layout ignores it.
    """
    if split is not None:
        return _right_layout(
            height=height,
            table_lines=table_lines,
            notice_lines=notice_lines,
            hint_lines=hint_lines,
            has_bottom=has_bottom,
            details_want=details_want,
            details_shown=details_fit,
            bottom_lines=bottom_lines,
            split=split,
            side_box=side_box,
        )
    rest = height - notice_lines - hint_lines
    if not has_bottom:
        table_rows = min(table_lines, max(0, rest))
        return _fit(height, table_rows, notice_lines, False, None, MIN_LIST_ROWS, 0, hint_lines)
    floor = min(table_lines, MIN_TABLE_ROWS + 1)
    room = max(0, rest - 1 - floor) - OVERLAY_BORDER_ROWS
    if details_pref is not None:
        details_cap = details_want = max(MIN_DETAILS_ROWS, details_pref)
    details_rows = min(details_cap, room)
    shown_details = details_rows if details_fit and details_rows >= MIN_DETAILS_ROWS else None
    list_rows = max(room, MIN_LIST_ROWS)
    bottom = bottom_lines(list_rows, shown_details)
    gap = bottom > 0
    table_rows = min(table_lines, max(0, rest - int(gap) - bottom))
    if shown_details is not None and details_want > shown_details:
        spare = rest - int(gap) - table_rows - bottom
        if spare > 0:
            shown_details = min(details_want, shown_details + spare)
            bottom = bottom_lines(list_rows, shown_details)
    return _fit(
        height,
        table_rows,
        notice_lines,
        gap,
        shown_details,
        list_rows,
        bottom,
        hint_lines,
        max(0, room),
    )


def _right_layout(
    *,
    height: int,
    table_lines: int,
    notice_lines: int,
    hint_lines: int,
    has_bottom: bool,
    details_want: int,
    details_shown: bool,
    bottom_lines: Callable[[int, int | None], int],
    split: ColumnSplit,
    side_box: Callable[[int], int] | None = None,
) -> FrameLayout:
    """The table row with the details panel beside it; only an overlay is in the bottom area.

    The panel takes the rows it wants up to the row's full height, which
    grows past a short table to fit it; ``table_rows`` is then the row's
    height. ``details_shown`` False leaves the panel out (an overlay covers it).
    A menu (``side_box``) sits at the top of the column, held to its height;
    the panel gets what the menu leaves, and is omitted below two rows.
    """
    rest = height - notice_lines - hint_lines
    list_rows = MIN_LIST_ROWS
    bottom = 0
    if has_bottom:
        floor = min(table_lines, MIN_TABLE_ROWS + 1)
        list_rows = max(max(0, rest - 1 - floor) - OVERLAY_BORDER_ROWS, MIN_LIST_ROWS)
        bottom = bottom_lines(list_rows, None)
    gap = bottom > 0
    column = max(0, rest - int(gap) - bottom)
    menu = 0
    if side_box is not None:
        list_rows = max(0, column - OVERLAY_BORDER_ROWS)
        menu = min(side_box(list_rows), column)
    room = max(0, column - OVERLAY_BORDER_ROWS)
    details = min(details_want, room - menu) if details_shown else None
    if details is not None and details < MIN_DETAILS_ROWS:
        details = None
    panel = 0 if details is None else details + OVERLAY_BORDER_ROWS
    table_rows = min(max(table_lines, menu + panel), column)
    layout = _fit(
        height, table_rows, notice_lines, gap, details, list_rows, bottom, hint_lines, room
    )
    if layout.table_rows < menu + panel:
        # Cropping took rows from the table's row; the panel, then the menu, shrinks with it.
        kept = layout.table_rows - menu - OVERLAY_BORDER_ROWS
        details = kept if details is not None and kept >= MIN_DETAILS_ROWS else None
        menu = min(menu, layout.table_rows)
    return replace(layout, details_rows=details, split=split, side_box_rows=menu)


def _fit(
    height: int,
    table_rows: int,
    notice_rows: int,
    gap: bool,
    details_rows: int | None,
    list_rows: int,
    bottom: int,
    hint_lines: int,
    details_room: int = 0,
) -> FrameLayout:
    """Lose lines from the top until everything fits."""
    over = table_rows + notice_rows + int(gap) + bottom + hint_lines - height
    cut = min(max(0, over), table_rows)
    table_rows -= cut
    over -= cut
    cut = min(max(0, over), notice_rows)
    notice_rows -= cut
    over -= cut
    if over > 0 and gap:
        gap = False
        over -= 1
    crop_top = min(max(0, over), bottom)
    return FrameLayout(
        table_rows, notice_rows, gap, details_rows, list_rows, bottom, crop_top, details_room
    )
