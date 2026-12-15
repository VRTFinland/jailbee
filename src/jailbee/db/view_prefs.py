"""Load/save of one dashboard front-end's persisted view state.

Kept separate from ``db/__init__.py`` (engine + schema) so every front-end
has one small, testable surface for the state they actually share a *shape*
with but never a *value*: each front-end keeps its own row.

Every decode here degrades rather than raises. View state is a personal
display preference; a corrupted or hand-edited value must never be able to
break the dashboard that reads it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session

from jailbee.db.models import ViewPrefs

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

FRONTEND_TUI = "tui"

DetailsSide = Literal["bottom", "right", "auto"]
DETAILS_SIDES: tuple[DetailsSide, ...] = ("bottom", "right", "auto")
"""The terminal details panel's sides, in the order the side key cycles them."""


@dataclass(frozen=True)
class ViewState:
    """One front-end's view state, decoded.

    ``columns`` is ``None`` when nothing is stored, meaning "use the built-in
    default set" — distinct from an empty selection, which is not a
    representable request (see :func:`decode_names`).
    ``show_details`` is whether the terminal dashboard draws the details panel under its table.
    ``details_rows`` is the details panel's chosen content height; ``None`` is the built-in one.
    ``details_side`` is where that panel goes: ``bottom``, ``right`` or ``auto``.
    ``details_cols`` is the right-hand panel's chosen width; ``None`` is the built-in one.
    ``columns_version`` is the newest dashboard column-set migration
    (``jailbee.dashboard.columns.COLUMNS_VERSION``) the stored ``columns``
    have been through. A save never lowers it.
    ``show_system`` is whether the terminal dashboard draws the system status row above its table.
    ``sort_field``/``sort_desc`` are the row sort; ``None`` is the default order.
    Unlike ``columns_version`` they are written as given — every save site must carry them.
    """

    columns: tuple[str, ...] | None = None
    folded: frozenset[str] = field(default_factory=frozenset)
    show_empty_repos: bool = True
    hidden_repos: frozenset[str] = field(default_factory=frozenset)
    show_details: bool = True
    details_rows: int | None = None
    details_side: DetailsSide = "bottom"
    details_cols: int | None = None
    columns_version: int = 0
    sort_field: str | None = None
    sort_desc: bool = False
    show_system: bool = True
    display_modes: tuple[tuple[str, str], ...] = ()


def decode_names(raw: str | None) -> tuple[str, ...] | None:
    """A stored JSON name list, or ``None`` if there is nothing usable.

    ``None`` covers absent, unparseable, not-a-list, and emptied-by-filtering:
    there is no such thing as a table with zero columns, so an empty list is
    presumed to be a mistake rather than a request.
    """
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        # RecursionError is raised by json.loads on deeply nested input and does
        # not descend from ValueError, so it must be named explicitly.
        return None
    if not isinstance(data, list):
        return None
    names = tuple(x for x in data if isinstance(x, str))
    return names or None


def _decode_folded(raw: str | None) -> frozenset[str]:
    """A stored JSON prefix list as a set; empty for anything unusable.

    Unlike :func:`decode_names`, an empty set is a perfectly ordinary value
    ("nothing folded"), so there is no None case to distinguish.
    """
    names = decode_names(raw)
    return frozenset(names) if names is not None else frozenset()


def decode_display_modes(data: object) -> tuple[tuple[str, str], ...]:
    """Decode known display modes without depending on a dashboard column registry."""
    if not isinstance(data, dict):
        return ()
    return tuple(
        (key, value)
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str) and value in {"number", "bar", "both"}
    )


def _decode_display_modes(raw: str | None) -> tuple[tuple[str, str], ...]:
    try:
        return decode_display_modes(json.loads(raw)) if raw else ()
    except (ValueError, TypeError, RecursionError):
        return ()


def _decode_side(raw: str | None) -> DetailsSide:
    for side in DETAILS_SIDES:
        if raw == side:
            return side
    return "bottom"


def load_view_state(engine: Engine, frontend: str) -> ViewState:
    """Return ``frontend``'s stored view state, or empty defaults if none."""
    with Session(engine) as session:
        row = session.get(ViewPrefs, frontend)
        if row is None:
            return ViewState()
        return ViewState(
            columns=decode_names(row.columns),
            folded=_decode_folded(row.folded_repos),
            show_empty_repos=row.show_empty_repos,
            hidden_repos=_decode_folded(row.hidden_repos),
            show_details=row.show_details,
            details_rows=row.details_rows,
            details_side=_decode_side(row.details_side),
            details_cols=row.details_cols,
            columns_version=row.columns_version,
            sort_field=row.sort_field,
            sort_desc=row.sort_desc,
            show_system=row.show_system,
            display_modes=_decode_display_modes(row.display_modes),
        )


def save_view_state(engine: Engine, frontend: str, state: ViewState) -> None:
    """Upsert ``frontend``'s row.

    ``folded`` is written sorted so the stored text is stable across saves
    that did not change anything — a set has no order, and churning the
    column on every write would make the row's history useless.
    """
    values = {
        "columns": None if state.columns is None else json.dumps(list(state.columns)),
        "folded_repos": json.dumps(sorted(state.folded)),
        "show_empty_repos": state.show_empty_repos,
        "hidden_repos": json.dumps(sorted(state.hidden_repos)),
        "show_details": state.show_details,
        "details_rows": state.details_rows,
        "details_side": state.details_side,
        "details_cols": state.details_cols,
        "sort_field": state.sort_field,
        "sort_desc": state.sort_desc,
        "show_system": state.show_system,
        "display_modes": json.dumps(dict(state.display_modes)),
        "columns_version": state.columns_version,
    }
    statement = insert(ViewPrefs).values(frontend=frontend, **values)
    # A routine save without a version must not re-arm a column migration.
    updates = {
        **values,
        "columns_version": func.max(ViewPrefs.columns_version, state.columns_version),
    }
    with engine.begin() as connection:
        connection.execute(
            statement.on_conflict_do_update(index_elements=["frontend"], set_=updates)
        )
