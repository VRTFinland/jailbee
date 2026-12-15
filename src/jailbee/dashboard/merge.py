"""The merge-target rules every dashboard frontend shares.

Frontend-agnostic like `jailbee.dashboard.bulk`: the terminal dashboard's
merge-target mode and the web server's bulk actions both decide here which
sources may start a merge, which rows may take it, and what runs. Pure
functions over plain rows (name, repo prefix, state, mode, listing order);
the frontends keep their own interaction (cursor, marks, picker).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup

SOURCE_GONE = "Merge source is gone"
SOURCES_IN_TWO_REPOS = "Merge sources must be in one repo"
NO_TARGET = "No running clone-mode container to merge into"


@dataclass(frozen=True)
class MergeRow:
    """One listed container, as far as merging is concerned."""

    name: str
    prefix: str  # the repo it belongs to
    state: str
    mode: str


@dataclass(frozen=True)
class MergeStart:
    """A merge that may start: ``sources`` (listing order) all in repo ``prefix``."""

    prefix: str
    sources: tuple[str, ...]


def rows_of(groups: Iterable[RepoGroup]) -> list[MergeRow]:
    """The listed containers of ``groups`` as merge rows, in listing order."""
    return [
        MergeRow(c.name, group.prefix, c.state, c.mode)
        for group in groups
        for c in group.containers
    ]


def is_eligible(rows: Sequence[MergeRow], pick: MergeStart, name: str) -> bool:
    """Whether ``name`` can be a target of ``pick``.

    The CLI's rule (`cli._eligible_merge_containers`: running, not mount
    mode), narrowed to the sources' repo and never a source itself.
    """
    row = next((r for r in rows if r.name == name), None)
    return row is not None and _takes(row, pick)


def _takes(row: MergeRow, pick: MergeStart) -> bool:
    return (
        row.name not in pick.sources
        and row.prefix == pick.prefix
        and row.state == "Running"
        and row.mode != "mount"
    )


def eligible_targets(rows: Sequence[MergeRow], pick: MergeStart) -> tuple[str, ...]:
    """Every row ``pick`` can merge into, in listing order."""
    return tuple(r.name for r in rows if _takes(r, pick))


def start(rows: Sequence[MergeRow], sources: Sequence[str]) -> MergeStart | str:
    """The merge ``sources`` can start, or the message saying why it cannot."""
    found = {r.name: r for r in rows if r.name in set(sources)}
    if not sources or any(name not in found for name in sources):
        return SOURCE_GONE
    prefixes = {found[name].prefix for name in sources}
    if len(prefixes) != 1:
        return SOURCES_IN_TWO_REPOS
    pick = MergeStart(prefixes.pop(), tuple(r.name for r in rows if r.name in found))
    if not eligible_targets(rows, pick):
        return NO_TARGET
    return pick


def order_targets(rows: Sequence[MergeRow], targets: Collection[str]) -> list[str]:
    """``targets`` in listing order: the order they are merged into."""
    return [r.name for r in rows if r.name in targets]


def merge_argv(sources: Sequence[str], targets: Sequence[str], *, no_confirm: bool) -> list[str]:
    """``merge S… --into T…``.

    ``no_confirm`` when the frontend asked already (the terminal dashboard's
    picker); otherwise ``--confirm``, so the CLI asks its own "Merge X into Y?"
    (the web dashboard, through the prompt channel: ADR 0003).
    """
    return [
        "merge",
        *sources,
        *[a for t in targets for a in ("--into", t)],
        "--no-confirm" if no_confirm else "--confirm",
    ]


def merge_question(sources: Sequence[str], targets: Sequence[str]) -> str:
    """The confirmation, given the names as the frontend shows them."""
    return f"Merge {', '.join(sources)} into {', '.join(targets)}?"


def prune(
    rows: Sequence[MergeRow], pick: MergeStart, targets: frozenset[str]
) -> tuple[MergeStart, frozenset[str]] | None:
    """After a refresh: drop vanished sources and ineligible targets; None with no source left."""
    listed = {r.name for r in rows}
    sources = tuple(name for name in pick.sources if name in listed)
    if not sources:
        return None
    kept = MergeStart(pick.prefix, sources)
    return kept, frozenset(name for name in targets if is_eligible(rows, kept, name))
