"""Dashboard-only cell and header presentation over canonical ls fields."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from rich.markup import escape

from jailbee import background
from jailbee.agent_status import fullest_context
from jailbee.dashboard.context_usage import context_cell
from jailbee.github_repo import is_github_slug
from jailbee.hyperlinks import hyperlinks_enabled
from jailbee.lifecycle import (
    AGENT_COMPACT_MAX_CELLS,
    DOING_MAX_NAMES,
    agent_compact_cell,
    format_duration_short,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from jailbee.lifecycle import ContainerInfo
    from jailbee.table_format import FieldSpec


_HEADER_LABELS = {
    "state": "ST",
    "network": "LOOSE",
    "mounts": "MOUNT",
    "created": "AGE",
    "full_name": "FULL",
    "memory_limit": "LIMIT",
    "mem_used": "USED",
    "loose_until": "UNTIL",
    "agent_compact": "AI",
    "issues": "ISS",
    "target_diff": "DIFF",
    "local_diff": "L DIFF",
    "git_status": "GIT",
}
_STATE_GLYPHS = {"Running": "▶", "Stopped": "■", "Frozen": "Ⅱ"}


def transition_glyph(container: ContainerInfo) -> str | None:
    """The state a live job is taking ``container`` to, as a yellow glyph; None if none.

    Incus reports Running for the whole of a clean shutdown and Stopped until
    a boot's `incus start` returns, so the state alone lags the action by as
    long as the action takes. A live job row is what knows better.
    """
    if container.job_phase is None or container.job_pid is None:
        return None
    if background.clearable(container.job_phase, container.job_pid, live=container.job_live):
        return None
    if container.job_phase == background.PHASE_STOPPING:
        return "[yellow]■[/yellow]"
    if (
        container.job_kind == background.JOB_BOOT
        and container.job_phase == background.PHASE_STARTING
    ):
        return "[yellow]▶[/yellow]"
    return None


def autostart_failed(container: ContainerInfo) -> bool:
    """Whether the container's autostart run ended in failure (or its worker died)."""
    if container.job_kind != background.JOB_AUTOSTART or container.job_phase is None:
        return False
    if container.job_pid is None:
        return container.job_phase in background.TERMINAL_PHASES
    return background.clearable(container.job_phase, container.job_pid, live=container.job_live)


def merge_in_progress(container: ContainerInfo) -> bool:
    """Whether the container's tree is stopped mid-merge (a conflict left it open).

    The probe's live state (``git_status.in_progress`` / ``unmerged``), never
    the ``conflict`` prediction; it clears at the next gather once the merge
    is concluded or aborted. Unknown (``?``) or no probe counts as no merge.
    """
    status = container.git_status
    if status is None:
        return False
    return status.in_progress == "merge" or bool(status.unmerged)


MERGE_MARK_GLYPH = "⑂"
MERGE_MARK = f"[bold white on red]{MERGE_MARK_GLYPH}[/bold white on red]"
"""An unfinished merge's flag after the container name.

White on red carries its own background, so it reads on light, dark and
monochrome terminals alike, and no row phase colour (foreground only) matches it.
"""

ROW_PHASE_STYLES = {
    "booting": "orange3",
    "autostart": "dark_cyan",
    "job": "magenta",
    "failed": "red",
}
"""Row colour per non-normal phase (Rich names), shared by terminal-dashboard code.

Hues are picked to stay legible on both dark and light terminal backgrounds,
so no plain ``yellow`` or ``cyan`` (near-invisible on white).
"""


def row_phase(container: ContainerInfo) -> str | None:
    """The non-normal phase a container's row is in, a key of :data:`ROW_PHASE_STYLES`.

    ``failed`` is a dead job or a failed autostart; a live job is ``booting``,
    ``autostart`` or (any other kind) ``job``; None for a container at rest.
    """
    if container.job_phase is None:
        dead = False
    elif container.job_pid is None:
        dead = container.job_phase in background.TERMINAL_PHASES
    else:
        dead = background.clearable(container.job_phase, container.job_pid, live=container.job_live)
    old_failure = (
        container.autostart_failed
        and not container.job_live
        and container.state != "Stopped"  # the outcomes file survives a stop
    )
    if dead or old_failure:
        return "failed"
    if container.job_phase is None:
        return None
    # Boot and create jobs sit in the autostart phase before being re-kinded.
    if (
        container.job_kind == background.JOB_AUTOSTART
        or container.job_phase == background.PHASE_AUTOSTART
    ):
        return "autostart"
    if container.job_kind == background.JOB_BOOT:
        return "booting"
    return "job"


def state_label(state: str) -> str:
    """The state as the details panel words it: glyph and name, escaped."""
    glyph = _STATE_GLYPHS.get(state)
    return f"{glyph} {escape(state)}" if glyph else escape(state)


_MEM_SEPARATOR_RE = re.compile(r"\s*/\s*")

RECENT_IDLE = timedelta(minutes=30)
"""An idle agent with a real event younger than this is highlighted in AI."""

# One flag for "on, and for how long": LOOSE and MOUNT both lead with it.
_ON_MARK = "[red]●[/red]"


def dashboard_header(field: FieldSpec[ContainerInfo]) -> str:
    """Compact selected dashboard labels without changing canonical specs."""
    return _HEADER_LABELS.get(field.name, field.header)


def _age(created_at: datetime | None, now: datetime) -> str:
    if created_at is None:
        return "—"
    seconds = max(0, int((now - created_at).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _loose(container: ContainerInfo, now: datetime) -> str:
    """LOOSE: empty when strict, a red ● and the remaining TTL when loose."""
    if container.network == "strict":
        return ""
    if container.network != "loose":
        return escape(container.network or "-")
    if container.loose_until is None:
        return f"{_ON_MARK} ∞"
    compact = format_duration_short(container.loose_until - now).replace(" ", "")
    return f"{_ON_MARK} {compact}"


def card_network(container: ContainerInfo, now: datetime) -> str:
    """Network label for cards: the table's LOOSE cell."""
    return _loose(container, now)


MountLevel = Literal["off", "short", "hour", "hours", "long", "unbounded"]
"""A mount kind's state by the time it has left: off, a TTL bucket, or no expiry."""

# Time left, bucketed by how long the credential stays exposed: the first
# bucket whose limit exceeds the remainder wins. Anything longer is "long".
_MOUNT_BUCKETS: tuple[tuple[timedelta, MountLevel], ...] = (
    (timedelta(minutes=15), "short"),
    (timedelta(hours=1), "hour"),
    (timedelta(hours=4), "hours"),
)
_MOUNT_STYLES: dict[MountLevel, str] = {
    "off": "dim",
    "short": "bold cyan",
    "hour": "bold green",
    "hours": "bold yellow",
    "long": "bold dark_orange",
    "unbounded": "bold red",
}


@dataclass(frozen=True)
class MountState:
    """One mount kind as both dashboards show it (the MOUNT column's facts)."""

    kind: str
    letter: str
    attached: bool
    configured: bool
    left: timedelta | None
    """Time left while attached with a deadline; None when off or unbounded."""
    level: MountLevel


def _mount_kinds(container: ContainerInfo) -> tuple[str, ...]:
    """The repo's configured kinds in config order, then attached kinds it lacks."""
    extra = tuple(k for k in container.optional_mounts if k not in container.configured_mounts)
    return container.configured_mounts + extra


def _mount_letters(kinds: Sequence[str]) -> list[str]:
    """One upper-case letter per kind: its first letter not already taken by an earlier one."""
    taken: set[str] = set()
    letters: list[str] = []
    for kind in kinds:
        pool = [ch.upper() for ch in kind if ch.isalnum()] or ["?"]
        letter = next((ch for ch in pool if ch not in taken), pool[0])
        taken.add(letter)
        letters.append(letter)
    return letters


def mount_states(container: ContainerInfo, now: datetime) -> list[MountState]:
    """Every mount kind in MOUNT order with its letter and its state by time left.

    The one place the letters and TTL buckets are decided: the terminal's
    MOUNT column and the web card both render from it.
    """
    kinds = _mount_kinds(container)
    states = []
    for kind, letter in zip(kinds, _mount_letters(kinds), strict=True):
        attached = kind in container.optional_mounts
        until = container.mount_until.get(kind) if attached else None
        left = None if until is None else until - now
        level: MountLevel
        if not attached:
            level = "off"
        elif left is None:
            level = "unbounded"
        else:
            level = next((lvl for limit, lvl in _MOUNT_BUCKETS if left < limit), "long")
        states.append(
            MountState(kind, letter, attached, kind in container.configured_mounts, left, level)
        )
    return states


def _mounts(container: ContainerInfo, now: datetime) -> str:
    """One letter per mount kind, dim when off, else coloured by the time left."""
    cells = []
    for state in mount_states(container, now):
        style = _MOUNT_STYLES[state.level]
        cells.append(f"[{style}]{state.letter}[/{style}]")
    return "".join(cells)


def mount_names_markup(container: ContainerInfo, now: datetime) -> str:
    """Every mount kind by name in the MOUNT colours; attached ones carry their time left."""
    parts = []
    for state in mount_states(container, now):
        style = _MOUNT_STYLES[state.level]
        if state.attached:
            rest = "∞" if state.left is None else format_duration_short(state.left).replace(" ", "")
            label = f"{escape(state.kind)} {rest}"
        else:
            label = escape(state.kind)
        parts.append(f"[{style}]{label}[/{style}]")
    return ", ".join(parts)


def doing_cell(container: ContainerInfo) -> str:
    """The busy processes as compact markup, ``""`` when there are none."""
    if not container.activity:
        return ""
    names = [
        escape(p.comm) if p.count == 1 else f"{escape(p.comm)}×{p.count}"  # noqa: RUF001 - intentional multiplication sign
        for p in container.activity[:DOING_MAX_NAMES]
    ]
    hidden = len(container.activity) - len(names)
    if hidden:
        names.append(f"[dim]+{hidden}[/dim]")
    return ",".join(names)


def pr_url(container: ContainerInfo) -> str | None:
    """The bound PR's GitHub URL, from the repo slug only; None when unknown."""
    slug = container.pr_slug
    if container.pr_number is None or slug is None or not is_github_slug(slug):
        return None
    return f"https://github.com/{slug}/pull/{container.pr_number}"


def pr_markup(container: ContainerInfo) -> str:
    """The PR number (``#N``, ``#N↓`` for a review) as markup, linked when possible."""
    if container.pr_number is None:
        return ""
    label = f"#{container.pr_number}"
    url = pr_url(container) if hyperlinks_enabled() else None
    if url is not None:
        label = f"[link={url}]{label}[/link]"
    return label if container.pr_author else f"{label}↓"


def dashboard_cell(field: FieldSpec[ContainerInfo], container: ContainerInfo, now: datetime) -> str:
    """Return a dashboard-specific value, keeping unknown text safely renderable."""
    if field.name == "job" and container.autostart_failed and not container.job_live:
        return f"[red]autostart ✗{container.autostart_failed}[/red]"
    value = field.cell(container)
    if field.name == "state":
        return transition_glyph(container) or _STATE_GLYPHS.get(
            container.state, escape(container.state)
        )
    if field.name == "network":
        return _loose(container, now)
    if field.name == "mounts":
        return _mounts(container, now)
    if field.name == "role":
        if value == "child!":
            return "[red]child![/red]"
        if value == "orch":
            return "[bold]orch[/bold]"
        return value
    if field.name == "pr":
        # The outbox count lives in OUTBOX; `jailbee ls` keeps it in PR.
        return pr_markup(container)
    if field.name == "agent_compact":
        return agent_compact_cell(
            container.agent_status,
            now,
            recent_idle=RECENT_IDLE,
            activity_age=True,
            max_cells=AGENT_COMPACT_MAX_CELLS,
        )
    if field.name == "context":
        mark = fullest_context(container.agent_status)
        return context_cell(mark.context, value) if mark and mark.context else value
    if field.name == "created":
        return _age(container.created_at, now)
    if field.name == "base":
        base = escape(container.base_branch or "—")
        tracking = (
            container.base_branch
            and container.git_status
            and container.git_status.base_source == "tracking"
        )
        return f"{base} ↗" if tracking else base
    if field.name == "mode":
        return {"clone": "cln", "mount": "mnt"}.get(container.mode, escape(container.mode))
    if field.name == "job":
        if container.job_phase is None:
            return ""
        label = background.job_label_or_empty(
            container.job_phase, container.job_pid, kind=container.job_kind, live=container.job_live
        )
        phase, suffix = (
            (label[: -len(background.DEAD_SUFFIX)], background.DEAD_SUFFIX)
            if label.endswith(background.DEAD_SUFFIX)
            else (label, "")
        )
        if phase.startswith("autostart:"):
            phase = "auto:" + phase[len("autostart:") :]
        else:
            phase = {
                "starting": "start",
                "creating": "create",
                "cloning": "clone",
                "warming": "warm",
                "stopping": "stop",
                "deleting": "delete",
                "destroying": "destroy",
            }.get(phase, phase)
        dead = (
            background.clearable(container.job_phase, container.job_pid, live=container.job_live)
            if container.job_pid is not None
            else container.job_phase in background.TERMINAL_PHASES
        )
        colour = "red" if dead else "yellow"
        return f"[{colour}]{escape(phase + suffix)}[/{colour}]"
    if field.name == "doing" and container.activity:
        return doing_cell(container)
    if field.name == "sync" and container.git_status is not None:
        return value.replace("[dim]clean[/dim]", "[dim]✓[/dim]")
    if field.name in ("wt", "target_diff", "local_diff") and container.git_status is not None:
        if getattr(container.git_status, field.name) == "clean":
            return "[dim]✓[/dim]"
    if field.name == "ttl":
        return value.replace(" ", "")
    if field.name == "mem":
        return _MEM_SEPARATOR_RE.sub("/", value)
    return value
