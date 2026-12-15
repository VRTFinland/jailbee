"""The terminal dashboard's state and behaviour, independent of how it is drawn.

One :class:`DashboardSession` per open dashboard: the snapshot it shows, the
selection, the open overlay, and everything a key does. It never touches the
terminal itself — a frontend implements :class:`Terminal` (its width and how
to hand the terminal to a child) and renders :meth:`DashboardSession.view`.
Container state is read ONLY through the shared state service.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from jailbee.accounts.groups import RESERVED_GROUP_NAMES
from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard import accounts as da
from jailbee.dashboard import actions as dact
from jailbee.dashboard import advisories as dadv
from jailbee.dashboard import orchestration_editor
from jailbee.dashboard import outbox as dob
from jailbee.dashboard.bulk import (
    BULK_KEYS,
    DETACHED_MENU_VERBS,
    MOUNTS_ENTRY,
    MOUNTS_KEY,
    BulkAction,
    BulkBatch,
    BulkMount,
    bulk_actions,
    bulk_argv,
    bulk_loose_default,
    bulk_mounts,
    confirm_detail,
    confirm_question,
    destroy_risk_lines,
    foreground_runs,
    mount_confirm_question,
    needs_confirm,
    nothing_to_do,
    plan_bulk,
    plan_bulk_mount,
    ttl_entries,
)
from jailbee.dashboard.columns import (
    all_column_names,
    clamp_column_offset,
    default_columns,
    nonempty_columns,
    normalize_columns,
    optimize_column_widths,
    seed_view_state,
    settings_repo_prefixes,
)
from jailbee.dashboard.commands import (
    Transport,
    check_dashboard_command,
    command_argv,
    completion_candidates,
    dashboard_action_argv,
    insert_options_before_separator,
    permitted,
    remote_unlocks,
)
from jailbee.dashboard.create import start_create
from jailbee.dashboard.desktop_notifications import TerminalNotifier
from jailbee.dashboard.dispatch import (
    DispatchStyle,
    _dispatch_action,
    _run_cli_foreground,
    _wait_for_return,
    action_cli_argv,
    action_style,
    command_line_style,
    command_needs_pause,
    dispatch_style,
)
from jailbee.dashboard.egress import (
    EgressState,
    egress_argv,
    removable_entry,
)
from jailbee.dashboard.egress_data import load_egress_rows
from jailbee.dashboard.hit import Hit
from jailbee.dashboard.jobs import JobResult, JobRunner
from jailbee.dashboard.menus import (
    APPS_RUN_PREFIX,
    ATTACH_VERBS,
    ORPHAN_VERB_PREFIX,
    REMOTE_CONFIG_EDIT_NOTE,
    actions_for_container,
    config_edit_reject_note_for_prefix,
    fork_container_argv,
    global_action_argv,
    host_branches,
    new_container_argv,
    new_container_base_default,
    new_container_reject_note,
    new_container_target,
    new_pr_container_argv,
    rename_argv,
    terminal_config_edit_available,
    view_only_note,
)
from jailbee.dashboard.model import (
    NOTHING_TO_SHOW,
    STARTUP_TIMEOUT_SECONDS,
    RepoGroup,
    RepoTarget,
    Row,
    _find_group,
    collect_repo_roots,
    container_of,
    dashboard_config_migration_notice,
    fold_target,
    global_config_or_defaults,
    move_selection,
    present,
    prompt_target_kind,
    reconcile_selection,
    selectable_rows,
    target_group,
    toggle_folded,
)
from jailbee.dashboard.notifications import (
    JobRow,
    NotificationQueue,
    QueueEntry,
    job_rows,
)
from jailbee.dashboard.outbox import OutboxState
from jailbee.dashboard.outbox_flow import LOADING as OUTBOX_LOADING
from jailbee.dashboard.outbox_flow import Intent as OutboxIntent
from jailbee.dashboard.outbox_flow import OutboxController
from jailbee.dashboard.overlays import (
    Picker,
    PickerEntry,
    TextPrompt,
    parse_pr_number,
    validate_answer,
)
from jailbee.dashboard.questions import QuestionRouter
from jailbee.dashboard.runner import (
    OUTPUT_DROPPED_MARKER,
    OUTPUT_KEEP_CHARS,
    ActionOutcome,
    ActionRun,
    RunProgress,
    RunResult,
    is_attach_style,
)
from jailbee.dashboard.settings import (
    SettingsState,
    Tab,
    enabled_names,
    move_field,
    open_settings,
    toggle_setting,
)
from jailbee.dashboard.sorting import (
    SortSpec,
    click_sort,
    cycle_sort,
    invert_sort,
    sort_groups,
    sort_notice,
)
from jailbee.dashboard.tui.frame import DashboardView
from jailbee.dashboard.tui.layout import (
    DETAILS_COLS_STEP,
    MAX_PANEL_COLS,
    MIN_DETAILS_ROWS,
    MIN_PANEL_COLS,
)
from jailbee.dashboard.tui.menu_state import (
    GlobalMenuState,
    MenuState,
    RepoMenuState,
    menu_nodes,
    menu_title,
    open_global_menu,
    open_menu,
    open_repo_menu,
    table_letter_target,
)
from jailbee.dashboard.tui.outbox_wiring import SessionOutboxRunner
from jailbee.dashboard.tui.overlay import (
    CommandState,
    MenuPicker,
    Overlay,
    _egress_panel,
    _with_egress_panel,
    overlay_key,
)
from jailbee.dashboard.tui.terminal import terminal_title
from jailbee.dashboard.visibility import visible_repo_groups
from jailbee.db.view_prefs import (
    DETAILS_SIDES,
    FRONTEND_TUI,
    DetailsSide,
    ViewState,
    save_view_state,
)
from jailbee.lifecycle import ContainerInfo
from jailbee.remote_ssh import router as ssh_router
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.remote_ssh.router import RouteError
from jailbee.remote_ssh.session import host_restricted
from jailbee.state_service import StateServiceUnavailable
from jailbee.tui import error
from jailbee.update_check import dismiss as dismiss_update

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.egress_scope import EntryRow
    from jailbee.incus import Incus
    from jailbee.orchestration.view import GrantView
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.client import StateClient


def _normalised(grant: GrantView | None) -> GrantView | None:
    """``grant`` as the CLI stores it: operations, mounts and egress sorted and de-duplicated."""
    if grant is None:
        return None
    return replace(
        grant,
        operations=tuple(sorted(set(grant.operations))),
        mounts=tuple(sorted(set(grant.mounts))),
        egress=tuple(sorted(set(grant.egress))),
        publish_issues=tuple(sorted(set(grant.publish_issues))),
        publish_foreign_repos=tuple(sorted(set(grant.publish_foreign_repos))),
        publish_foreign_actions=tuple(sorted(set(grant.publish_foreign_actions))),
        publish_projects=tuple(
            sorted(
                (board, tuple(sorted(set(actions)))) for board, actions in grant.publish_projects
            )
        ),
    )


def _with_grant(
    groups: list[RepoGroup], container: str, grant: GrantView | None
) -> list[RepoGroup]:
    """``groups`` with ``container``'s grant replaced; other groups are shared."""
    return [
        replace(
            g,
            containers=[
                replace(c, grant=grant) if c.name == container else c for c in g.containers
            ],
        )
        if any(c.name == container for c in g.containers)
        else g
        for g in groups
    ]


@dataclass(frozen=True)
class _GrantPatch:
    """A grant edit shown before the snapshot has it (``grant`` None: revoked)."""

    grant: GrantView | None
    expires: float


log = logging.getLogger(__name__)

# the grant editor's rows, shared with the web dashboard's editor
_TOGGLE_OPERATIONS = orchestration_editor.TOGGLE_OPERATIONS
_PUBLISH_ISSUE_KINDS = orchestration_editor.PUBLISH_ISSUE_KINDS
GRANT_PATCH_SECONDS = 15.0  # how long a local grant edit outlasts a snapshot that lacks it
NOTICE_SECONDS = 2.5  # how long a transient subtitle message stays up
FAILURE_NOTICE_SECONDS = 8.0  # a refused account command's reason, long enough to read
RUNNING_NOTICE_SECONDS = 3600.0  # an action in flight: replaced the moment it ends
STARTUP_NOTICE_SECONDS = 10.0  # a config-migration notice shown at launch

Outcome = Literal["quit", "toggle-mouse"] | None

# Hits whose second click of a double-click means Enter there. Any other hit
# already acted on the first click (a menu entry ran, a fold toggled).
DOUBLE_CLICK_KINDS: frozenset[str] = frozenset({"row", "repo"})

# With a native overlay open, only these keys are the dashboard's own; every
# other key belongs to the overlay (see `DashboardApp._route_key`).
OVERLAY_GLOBAL_TOKENS: frozenset[str] = frozenset(
    {"quit", "help", "settings", "interrupt", "queue"}
)


MERGE_PICK_KEYS = "space mark · enter merge · esc cancel"


@dataclass(frozen=True)
class MergePick:
    """The table's merge-target mode: ``sources`` merge into the rows picked here.

    A mode of the table rather than an overlay, so every column stays in
    view while the targets are chosen. ``targets`` is its own set, apart
    from the bulk marks; those wait in ``saved_marks`` until the mode ends.
    """

    prefix: str  # the one repo all sources belong to
    sources: tuple[str, ...]  # full names, listing order
    targets: frozenset[str] = frozenset()
    saved_marks: frozenset[str] = frozenset()  # bulk marks to restore on Esc


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _last_line(text: str) -> str:
    """``": <last output line>"`` for a failed action: why it failed, at a glance."""
    lines = [line.strip() for line in _ANSI.sub("", text).splitlines() if line.strip()]
    if not lines:
        return ""
    line = lines[-1]
    return ": " + (line if len(line) <= 100 else line[:99] + "…")


QUEUE_DISMISS_FINISHED = "\x00dismiss-finished"


def _dismissable_notice(notice: Any) -> bool:
    """A notice "Dismiss finished" puts away: still attention (neither resolved
    nor archived) and not a question or waiting agent, which wait for an answer."""
    return not (notice.resolved or notice.archived) and notice.type not in (
        "waiting",
        "questions",
    )


QUEUE_JOB_PREFIX = "\x00job:"
QUEUE_ARCHIVE = "\x00archive"
# The list's `d` on a row: dismiss that entry (archive, acknowledge or remove).
QUEUE_DISMISS_PREFIX = "dismiss:"
QUEUE_TAIL_LINES = 3
# What an expanded entry shows before its action has printed anything.
QUEUE_NO_OUTPUT_YET = "(no output yet)"
QUEUE_ROW_TAIL_CHARS = 60

_QUEUE_ICONS = {
    "running": "⟳",
    "awaiting": "?",
    "done": "✓",
    "failed": "✗",
    "interrupted": "✗",
    "cancelled": "-",
}


def _queue_state(entry: QueueEntry) -> str:
    if entry.state == "running":
        return "running"
    if entry.state == "awaiting":
        return "awaiting answer"
    if entry.state in ("interrupted", "cancelled"):
        return entry.state
    return f"{entry.state} (exit {entry.status})"


def _queue_label(entry: QueueEntry) -> str:
    """One line of the queue list: icon, target, command, state, a live entry's last line."""
    label = f"{_QUEUE_ICONS[entry.state]} {entry.target}: {entry.command} · {_queue_state(entry)}"
    if not entry.finished:
        last = _tail(entry.output)[-1:]
        if last:
            line = last[0].strip()
            if len(line) > QUEUE_ROW_TAIL_CHARS:
                line = line[: QUEUE_ROW_TAIL_CHARS - 1] + "…"
            label += f" — {line}"
    return label


def _job_label(job: JobRow) -> str:
    """One line of the queue list for a snapshot job."""
    return f"{'✗' if job.failed else '⟳'} {job.target}: {job.phase} · job"


def _tail(text: str) -> tuple[str, ...]:
    """The last non-blank lines of ``text``, for an entry's detail."""
    lines = [line.rstrip() for line in _ANSI.sub("", text).splitlines() if line.strip()]
    return tuple(lines[-QUEUE_TAIL_LINES:])


def _now() -> datetime:
    return datetime.now().astimezone()


def open_state_client(
    cwd_root: Path | None, *, excluded_prefixes: Sequence[str] = ()
) -> StateClient:
    """A started `StateClient` for this dashboard (the tests' seam)."""
    from jailbee.state_service.client import StateClient

    client = StateClient(
        cwd_root,
        dashboard_id=uuid.uuid4().hex,
        excluded_prefixes=excluded_prefixes,
    )
    client.start()
    return client


def _interactive() -> bool:
    """Whether the dashboard has a terminal to draw on and read from.

    stderr too: Textual draws on it, so a redirected stderr would receive the
    whole screen.
    """
    return sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()


class Terminal(Protocol):
    """What a session needs from the frontend drawing it."""

    @property
    def table_width(self) -> int:
        """Cells the table has, scrollbar excluded."""
        ...

    def hand_off(self, fn: Callable[[], int]) -> int:
        """Give the real terminal to ``fn`` (a child command), take it back, return its result."""
        ...

    def run_actions(
        self,
        runs: Sequence[ActionRun],
        done: Callable[[ActionOutcome], None],
        progress: RunProgress | None = None,
    ) -> None:
        """Run each action through the action runner without taking the terminal.

        The child's questions are asked by the frontend itself. Returns at once;
        ``done`` and every ``progress`` call are made on the frontend's own thread.
        """
        ...

    def show_output(
        self,
        title: str,
        text: str,
        *,
        failed: bool,
        live: bool = False,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        """Show an action's captured ``text`` until the user dismisses it.

        ``live``: :meth:`update_output` may replace the text while it stays open.
        ``on_close`` is called whenever the screen goes away.
        """
        ...

    def show_question(self, entry_id: int) -> None:
        """Open the pending question of the selected queue entry."""
        ...

    def update_output(self, text: str, failed: bool = False) -> None:
        """Replace the text of the live output screen, if still open; ``failed`` styles it so."""
        ...


@dataclass(frozen=True)
class Startup:
    """What :func:`open_dashboard` resolved before any screen is taken."""

    engine: Engine
    client: StateClient
    view_state: ViewState
    notice: str | None
    mouse: bool = True


def open_dashboard(cwd_root: Path | None, *, scope: RemoteRepoScope | None = None) -> Startup | int:
    """Everything that happens before the dashboard takes the screen; an int is an exit code.

    The first snapshot is waited for here, so the first frame is already
    populated — and "the state service is unreachable" is said on the
    user's own terminal rather than by taking the screen only to hand it back.
    """
    if not _interactive():
        error("jailbee dashboard requires an interactive terminal.")
        return 1
    # Launch-time guard only; the state service re-resolves the list per gather.
    roots = (
        collect_repo_roots(cwd_root) if scope is None else collect_repo_roots(cwd_root, scope=scope)
    )
    if not roots:
        error(NOTHING_TO_SHOW)
        return 1

    from jailbee.db import get_engine

    # Resolved once for the whole run — a live-refreshing dashboard must not
    # re-merge config on every frame.
    engine = get_engine()
    column_notices: list[str] = []
    view_state = seed_view_state(engine, FRONTEND_TUI, on_migration=column_notices.append)
    column_notice = "; ".join(column_notices) if column_notices else None
    config_notice = dashboard_config_migration_notice()
    if config_notice:
        column_notice = "; ".join(filter(None, (column_notice, config_notice)))

    client = open_state_client(cwd_root, excluded_prefixes=sorted(scope.excluded) if scope else ())
    try:
        client.wait_first_snapshot(STARTUP_TIMEOUT_SECONDS)
    except StateServiceUnavailable as exc:
        client.close()
        error(f"dashboard refresh failed: {exc}")
        return 1
    return Startup(
        engine, client, view_state, column_notice, mouse=global_config_or_defaults().dashboard.mouse
    )


# A picker's risk lines never outgrow the room left for its entries.
DETAILS_PAGE = 5  # rows PgUp/PgDn scroll the details panel
MAX_DETAIL_LINES = 4


def _cap_detail(lines: tuple[str, ...]) -> tuple[str, ...]:
    """The first lines, then one "…and k more" line when there are too many."""
    if len(lines) <= MAX_DETAIL_LINES:
        return lines
    return (*lines[:MAX_DETAIL_LINES], f"…and {len(lines) - MAX_DETAIL_LINES} more")


class _EntryProgress:
    """The runner's live word for a batch, routed to the queue entries of its runs."""

    def __init__(self, session: DashboardSession, ids: Sequence[int]) -> None:
        self._session = session
        self._ids = ids

    def entry_id(self, index: int) -> int:
        return self._ids[index]

    def output(self, index: int, chunk: str) -> None:
        self._session._entry_output(self._ids[index], chunk)

    def replace_output(self, index: int, text: str) -> None:
        entry_id = self._ids[index]
        self._session.queue.replace_output(entry_id, text)
        self._session.queue_changed()
        if entry_id == self._session._following:
            self._session.terminal.update_output(text)

    def question(self, index: int, asking: bool) -> None:
        self._session._entry_question(self._ids[index], asking)


class DashboardSession:
    """One open terminal dashboard (see the module docstring).

    ``remote`` is a remote SSH session, whose user may reach containers and
    the repos' git bridge but not the host itself. Everything here that runs
    on the host beyond that is withheld: the config editor (a config decides
    host mounts and the SSH policy itself), the pager (which can start a
    shell) and GUI app launches (which open on the host's display).
    """

    def __init__(
        self,
        startup: Startup,
        *,
        incus: Incus,
        cwd_root: Path | None,
        terminal: Terminal,
        remote: bool = False,
        transport: Transport = "none",
        ssh_policy: RemotePolicy | None = None,
        scope: RemoteRepoScope | None = None,
        auto_optimize: bool = True,
    ) -> None:
        self.incus = incus
        self.cwd_root = cwd_root
        self.terminal = terminal
        self.remote = remote
        self.transport: Transport = transport
        self.ssh_policy = ssh_policy
        self.scope = scope
        self.engine = startup.engine
        self.client = startup.client
        self._notices_primed = False
        self._toast_seen: set[str] = set()
        self.toast: Callable[[str], object] | None = None
        self.desktop_notifier = TerminalNotifier(
            settings=global_config_or_defaults().dashboard.notifications,
            remote=self.remote or self.transport != "none",
        )
        self.jobs = JobRunner()
        self._services_relist_queued: set[str] = set()
        # Bumped whenever a container's service list is opened afresh, so a
        # listing that started before it can tell it is older than what shows.
        self._services_generation: dict[str, int] = {}
        view_state = startup.view_state
        self.enabled: tuple[str, ...] | None = view_state.columns
        self.folded: frozenset[str] = view_state.folded
        self.show_empty_repos = view_state.show_empty_repos
        self.hidden_repos = view_state.hidden_repos
        self.show_details = view_state.show_details
        self.details_rows = view_state.details_rows
        self.details_side: DetailsSide = view_state.details_side
        self.details_cols = view_state.details_cols
        # What `auto` resolves to at the last paint's width (the app copies it from the frame).
        self.details_auto_side: Literal["bottom", "right"] = "bottom"
        # Whether a chosen `right` fits at that width; if not, the panel shows at the bottom.
        self.details_right_fits = True
        self.show_system = view_state.show_system
        self.sort = SortSpec(view_state.sort_field, view_state.sort_desc)
        self.column_widths: dict[str, int] | None = None
        # The snapshot the startup widths were fitted to: the next one fits them
        # once more (a first gather can still be settling), then they hold.
        self._auto_optimize_seq: int | None = None
        self.column_offset = 0
        self.selected: Row | None = None
        self.sel_index = 0
        # Container names marked for a bulk action; pruned to the listed ones each tick.
        self.marked: frozenset[str] = frozenset()
        # The merge-target mode, while it is on (see `begin_merge_pick`).
        self.merge_pick: MergePick | None = None
        self.bulk_batches: list[BulkBatch] = []
        self.overlay: Overlay | None = None
        self.queue_parent: Overlay | None = None
        # Every action started through the action runner, until dismissed.
        self.queue = NotificationQueue()
        self._clearing_entries: set[int] = set()
        self._clearing_jobs: set[str] = set()
        self.questions = QuestionRouter(self.queue)
        self._queue_frame = 0
        self._following: int | None = None  # the entry whose output screen follows it live
        self._handed_off = False
        # Grant edits made here, shown until the gathered snapshot catches up (see _patch_grant).
        self._grant_patches: dict[str, _GrantPatch] = {}
        self._grant_pending: dict[str, float] = {}
        # Containers whose grant command is still running in the state service.
        self._grant_running: set[str] = set()
        # Containers whose re-granted (profile or defaults) grant has not been gathered yet:
        # the grants it may still show, and until when. No edit computes from those.
        self._grant_awaiting: dict[str, tuple[frozenset[GrantView | None], float]] = {}
        # Each container's grant as last gathered, before local patches.
        self._gathered_grants: dict[str, GrantView | None] = {}
        self.egress_parent: MenuState | RepoMenuState | None = None
        self.notice: str | None = startup.notice
        self.notice_until = time.monotonic() + STARTUP_NOTICE_SECONDS if startup.notice else 0.0
        # The open Outbox box's controller and the menu its Esc returns to.
        self.outbox: OutboxController | None = None
        # Retain busy controllers across close/reopen, including visits to another box.
        self._outbox_running: dict[str, OutboxController] = {}
        # Marks of a closed Outbox box, per container, for the next box of that container.
        self._outbox_marks: dict[str, tuple[frozenset[dob.RowKey], dict[str, str]]] = {}
        # Opens a URL in the desktop's browser; the app sets it (Textual's `App.open_url`).
        self.url_opener: Callable[[str], object] | None = None
        self.outbox_parent: MenuState | RepoMenuState | None = None
        # The snapshot an open menu's entries were last checked against.
        self._menu_seq: int | None = None  # set from the first snapshot below
        snapshot = self.client.latest()
        assert snapshot is not None  # `wait_first_snapshot` returned
        self._menu_seq = snapshot.seq
        # The scoped, unsorted snapshot: a sort change re-sorts it without a refresh.
        # Advisories dismissed here whose snapshot has not caught up yet: hidden at once.
        self._dismissed: set[tuple[str, str]] = set()
        # The details panel's scroll, reset with the selection; the app reports
        # how far it can go after each paint.
        self.details_scroll = 0
        self.details_furthest = 0
        # What the frame last drew: the panel's rows (0: none) and the most it could have had.
        self.details_shown = 0
        self.details_room = 0
        # The right panel's width as drawn (0: not on the right) and the widest it may be.
        self.details_cols_shown = 0
        self.details_cols_room = 0
        self._details_row: Row | None = None
        self.presented: list[RepoGroup] = present(snapshot.groups, cwd_root, scope)
        self.all_groups: list[RepoGroup] = list(self.presented)
        self.git_enabled = snapshot.git_enabled
        self.update = None if transport != "none" else snapshot.update
        self.system = snapshot.system
        self.resumable_repos = snapshot.resumable_repos
        self.groups: list[RepoGroup] = visible_repo_groups(
            self.all_groups, show_empty_repos=self.show_empty_repos, hidden_repos=self.hidden_repos
        )
        self.rows: list[Row] = selectable_rows(self.groups, self.folded)
        # Row order does not change which columns are shown, so shown comes first:
        # the sort applies only to a column that is on screen.
        self.shown_columns = nonempty_columns(
            self.groups, now=_now(), enabled=self.enabled, folded=self.folded
        )
        self.all_groups = self._sorted(self.presented)
        self.groups = visible_repo_groups(
            self.all_groups, show_empty_repos=self.show_empty_repos, hidden_repos=self.hidden_repos
        )
        self.rows = selectable_rows(self.groups, self.folded)
        if auto_optimize:
            self._optimize_widths()
            self._auto_optimize_seq = snapshot.seq

    def tick(self, *, spin: bool = False) -> None:
        """One refresh: finished jobs, the latest snapshot, overlays and cursor kept honest.

        The queue spinner steps only when ``spin`` (the periodic timer), so
        hover, keys and resizes do not speed it up.
        """
        self.jobs.poll()
        if self.client.notification_connection() is not None:
            notices = self.client.notifications()
            if self._notices_primed:
                self.desktop_notifier.update(notices)
                queue_open = isinstance(self.overlay, Picker) and self.overlay.purpose.startswith(
                    "queue"
                )
                for notice in notices.values():
                    if (
                        notice.key not in self._toast_seen
                        and not notice.resolved
                        and not notice.archived
                        and not queue_open
                        and notice.type in {"questions", "waiting", "action_failed", "agent"}
                        and self.toast is not None
                    ):
                        self.toast(self._display_container_names(notice.title))
            else:
                self.desktop_notifier.prime(notices)
                self._notices_primed = True
            self._toast_seen.update(notices)
        self._sync_shared_actions()
        snapshot = self.client.latest()
        assert snapshot is not None  # `wait_first_snapshot` returned
        self.presented = self._without_dismissed(
            present(snapshot.groups, self.cwd_root, self.scope)
        )
        self._apply_grant_patches()
        self.all_groups = self._sorted(self.presented)
        self.git_enabled = snapshot.git_enabled
        self.update = None if (self.transport != "none") else snapshot.update
        self.system = snapshot.system
        self.resumable_repos = snapshot.resumable_repos
        self.groups = visible_repo_groups(
            self.all_groups, show_empty_repos=self.show_empty_repos, hidden_repos=self.hidden_repos
        )
        self.rows = selectable_rows(self.groups, self.folded)
        # Job rows come from what the table shows: a hidden repo's jobs are not
        # dispatchable (`dispatchable` looks the target up in `self.groups`).
        from jailbee.state_service.dismissed_jobs import fingerprint

        hidden_jobs = {
            c.name
            for g in self.groups
            for c in g.containers
            if fingerprint(c) in snapshot.dismissed_jobs
        }
        jobs = tuple(
            job
            for job in job_rows(self.groups)
            if job.target not in hidden_jobs and job.target not in self._clearing_jobs
        )
        if jobs != self.queue.jobs:
            self.queue.set_jobs(jobs)
            self.queue_changed()
        # Every refresh: a column appears once it has content (a mount attached,
        # a container turned loose) and goes once it has none.
        self._recompute_shown()
        listed = {c.name for g in self.groups for c in g.containers}
        self.marked &= listed
        self._prune_merge_pick(listed)
        self._close_vanished_overlay()
        if snapshot.seq != self._menu_seq:
            self._menu_seq = snapshot.seq
            self._rebuild_open_menu()
        self._refresh_orchestration_picker()
        self._pin_selection()
        self._snap_merge_cursor()
        if self.selected != self._details_row:
            self._details_row, self.details_scroll = self.selected, 0
        if self.notice is not None and time.monotonic() >= self.notice_until:
            self.notice = None
        if self._auto_optimize_seq is not None and snapshot.seq != self._auto_optimize_seq:
            self._auto_optimize_seq = None
            self._optimize_widths()
        self.column_offset = self._clamped(self.column_offset)
        if not self.queue.counts().running:
            self._queue_frame = 0
        elif spin:
            self._queue_frame = (self._queue_frame + 1) % 4

    def _sync_shared_actions(self) -> None:
        from jailbee.dashboard.notifications import archived_action_ids

        action_entries = getattr(self.client, "action_entries", None)
        if action_entries is None:
            return
        archived = archived_action_ids(getattr(self.client, "notifications", dict)().values())
        entries = []
        for item in action_entries().values():
            if item.entry_id in self._clearing_entries:
                continue
            if self.scope is not None and not self.scope.allows(item.prefix):
                continue
            entries.append(
                QueueEntry(
                    item.entry_id,
                    "jailbee " + " ".join(item.argv),
                    item.target,
                    state=item.state,
                    status=item.status,
                    output=item.output,
                    archived=item.entry_id
                    in (
                        archived.questions
                        if item.state == "awaiting"
                        else archived.acknowledged
                        if item.finished
                        else ()
                    ),
                )
            )
        self.queue.sync_shared(entries)
        self.queue_changed()

    def _without_dismissed(self, groups: list[RepoGroup]) -> list[RepoGroup]:
        """``groups`` minus the advisories dismissed since the snapshot was gathered.

        A dismissal reaches the snapshot only after the state service gathers
        again; until then the block would stay on screen and the click look
        lost. An entry is forgotten once the snapshot has stopped listing it.
        """
        if not self._dismissed:
            return groups
        listed = {(g.prefix, a.key) for g in groups for a in g.advisories}
        self._dismissed &= listed
        if not self._dismissed:
            return groups
        return [
            replace(
                g,
                advisories=tuple(
                    a for a in g.advisories if (g.prefix, a.key) not in self._dismissed
                ),
            )
            if any((g.prefix, a.key) in self._dismissed for a in g.advisories)
            else g
            for g in groups
        ]

    def view(self, hover: Hit | None = None) -> DashboardView:
        """What to draw now: whole-second clock, subsecond spinner only while running."""
        # A refusal or a service failure may carry a remedy and wraps when long;
        # running jobs are a status line that stays on the border. What is off
        # about one repo or container lives in its own details panel.
        notice = self.notice or self.client.status()
        notice_wraps = notice is not None
        notice = notice or "; ".join(self.jobs.active()) or None
        marked = self.marked
        sources: frozenset[str] = frozenset()
        ineligible: frozenset[str] = frozenset()
        pick = self.merge_pick
        if pick is not None:
            # The mode's line is shown throughout; a notice raised while it
            # is on (a refused Enter) is put in front of it, not in its place.
            line = self._merge_pick_line(pick)
            notice = line if self.notice is None else f"{self.notice} · {line}"
            notice_wraps = True
            marked = pick.targets
            sources = frozenset(pick.sources)
            ineligible = frozenset(
                c.name
                for g in self.groups
                for c in g.containers
                if c.name not in sources and not self._merge_eligible(pick, c.name)
            )
        now = _now()
        counts = None if self.queue.empty else self.queue.counts()
        return DashboardView(
            groups=self.groups,
            all_groups=self.all_groups,
            selected=self.selected,
            now=now.replace(microsecond=0),
            git_enabled=self.git_enabled,
            enabled=self.enabled,
            overlay=self.overlay,
            queue_parent=self.queue_parent,
            notice=self._display_container_names(notice) if notice else notice,
            notice_wraps=notice_wraps,
            update=self.update,
            folded=self.folded,
            column_offset=self.column_offset,
            hidden_by_preferences=bool(self.all_groups) and not self.groups,
            show_details=self.show_details,
            details_rows=self.details_rows,
            details_side=self.details_side,
            details_cols=self.details_cols,
            system=self.system,
            show_system=self.show_system,
            details_scroll=self.details_scroll,
            column_widths=self.column_widths,
            shown_columns=self.shown_columns,
            sort=self.sort,
            hover=hover,
            marked=marked,
            running=self.bulk_running(),
            sources=sources,
            ineligible=ineligible,
            transport=self.transport,
            ssh_policy=self.ssh_policy,
            queue=counts,
            queue_frame=self._queue_frame if counts and counts.running else 0,
        )

    def title(self) -> str:
        """The terminal window title for the current selection."""
        return terminal_title(self.groups, self.selected)

    def save_view(self) -> None:
        """Persist the current view preferences (see :meth:`persist_view_state`)."""
        self.persist_view_state(
            ViewState(
                columns=self.enabled,
                folded=self.folded,
                show_empty_repos=self.show_empty_repos,
                hidden_repos=self.hidden_repos,
                show_details=self.show_details,
                details_rows=self.details_rows,
                details_side=self.details_side,
                details_cols=self.details_cols,
                show_system=self.show_system,
                sort_field=self.sort.field,
                sort_desc=self.sort.desc,
            )
        )

    def _sorted(self, groups: list[RepoGroup]) -> list[RepoGroup]:
        # Only a column on screen sorts: shown_columns drops the all-empty ones.
        return sort_groups(groups, self.sort, self.shown_columns, now=_now())

    def _recompute_shown(self) -> None:
        """Recompute the shown columns, then re-sort: the sort column may have come or gone."""
        self.shown_columns = nonempty_columns(
            self.groups, now=_now(), enabled=self.enabled, folded=self.folded
        )
        self.all_groups = self._sorted(self.presented)
        self.groups = visible_repo_groups(
            self.all_groups, show_empty_repos=self.show_empty_repos, hidden_repos=self.hidden_repos
        )
        self.rows = selectable_rows(self.groups, self.folded)

    def _optimize_widths(self) -> None:
        """Fit the column widths to the cells on screen now (the `o` key)."""
        self.column_widths = optimize_column_widths(
            self.groups, now=_now(), enabled=self.enabled, folded=self.folded
        )

    def set_sort(self, sort: SortSpec) -> None:
        """Sort by ``sort`` now (not on the next tick), keep the cursor's container, persist."""
        self.sort = sort
        self.all_groups = self._sorted(self.presented)
        self.groups = visible_repo_groups(
            self.all_groups, show_empty_repos=self.show_empty_repos, hidden_repos=self.hidden_repos
        )
        self.rows = selectable_rows(self.groups, self.folded)
        self._pin_selection()
        self.set_notice(sort_notice(sort))
        self.save_view()

    def set_notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:
        """Show ``text`` in the panel subtitle for ``seconds``.

        The dashboard owns the whole screen, so a rejected key or a view-only
        row has nowhere to print — but staying silent is indistinguishable
        from being broken, hence this. A failure worth reading (a refused
        account command) is kept up longer.
        """
        self.notice = text
        self.notice_until = time.monotonic() + seconds

    def persist_view_state(self, state: ViewState) -> None:
        """Write ``state`` to ``view_prefs``, degrading instead of crashing.

        The repo menu and settings overlay commit to SQLite straight from a
        keypress (fold and setting toggles). A write failure here (``database
        is locked`` against a concurrent background worker, a read-only state
        dir) would otherwise end the whole session with a traceback. The
        fold/toggle already took effect on screen by the time this runs —
        only persistence is lost.
        """
        try:
            save_view_state(self.engine, FRONTEND_TUI, state)
        except Exception:
            log.debug("failed to save dashboard view state", exc_info=True)
            self.set_notice("could not save view settings")

    def open_settings_overlay(self) -> SettingsState:
        """A fresh settings overlay over the current ``groups``/``folded``.

        A small closure rather than inlining twice: opening from the plain
        table and switching in from another overlay (see the `F2` handling
        below) both need it.
        """
        return open_settings(
            field_names=all_column_names(),
            enabled=normalize_columns(
                self.enabled if self.enabled is not None else default_columns()
            ),
            repo_prefixes=settings_repo_prefixes(self.all_groups, self.folded),
            folded=self.folded,
            visibility_repo_prefixes=tuple(dict.fromkeys(g.prefix for g in self.all_groups)),
            show_empty_repos=self.show_empty_repos,
            hidden_repos=self.hidden_repos,
            show_system=self.show_system,
            notifications=self.desktop_notifier.settings,
            notifications_editable=terminal_config_edit_available(
                remote=self.remote, transport=self.transport
            ),
        )

    def _report_vanished_repo(self, repo: RepoTarget) -> None:
        """Notice-and-refresh for an `OSError` from a repo-rooted dispatch.

        Shared by `dispatch` and `run_new_container`: both hand a real
        repo root to a child process as `cwd`, and both can have that
        directory vanish between a refresh and the keypress that
        dispatches — `subprocess`/`Popen` raise, not exit non-zero,
        for a missing `cwd`. Previously uncaught on either path, this
        took the whole TUI down.
        """
        self.set_notice(f"'{repo.repo_root}' no longer exists")
        self.client.refresh()

    def run_action(
        self,
        repo: RepoTarget,
        argv: list[str],
        *,
        style: DispatchStyle,
        label: str,
        then: Callable[[int | None], None] | None = None,
        target: str | None = None,
    ) -> int:
        """Run ``jailbee <argv>`` through the action runner, in the dashboard.

        Returns the id of the action's queue entry.

        ``argv`` is the command without the program name, already addressed at
        ``repo`` and policy-checked by the caller. Returns at once: the result
        is settled on the frontend's thread by :meth:`_settle_actions`, which
        then calls ``then`` with the exit code (None when nothing ran).
        ``target`` names the container or repo for its queue entry (default:
        the first listed container in ``argv``, else the repo).
        """
        (entry_id,) = self._start_actions(
            [ActionRun(argv, repo.cwd())],
            [repo],
            style,
            label,
            then,
            targets=None if target is None else [target],
        )
        return entry_id

    def _start_actions(
        self,
        runs: list[ActionRun],
        repos: list[RepoTarget],
        style: DispatchStyle,
        label: str,
        then: Callable[[int | None], None] | None,
        *,
        settled: Callable[[ActionOutcome], None] | None = None,
        commands: Sequence[str] | None = None,
        targets: Sequence[str] | None = None,
    ) -> list[int]:
        """Start ``runs``, one queue entry each (their ids returned); settle them at the end.

        ``commands``/``targets`` label each run's entry (default: ``label``
        and :meth:`_entry_target`).
        """
        self.set_notice(f"running 'jailbee {label}'…", RUNNING_NOTICE_SECONDS)
        ids = [
            self.queue.start(
                commands[i] if commands is not None else f"jailbee {label}",
                targets[i] if targets is not None else self._entry_target(run.argv, repos[i]),
            )
            for i, run in enumerate(runs)
        ]
        surface = f"outbox:{id(self.outbox)}" if isinstance(self.overlay, OutboxState) else None
        self.questions.dispatched(ids, surface=surface)
        self.queue_changed()

        def finished(outcome: ActionOutcome) -> None:
            self.notice_until = 0.0  # the running notice is over
            self._settle_entries(ids, outcome)
            if settled is not None:
                settled(outcome)
            else:
                rc = self._settle_actions(repos[0], label, style, outcome)
                if then is not None:
                    then(rc)

        self.terminal.run_actions(runs, finished, _EntryProgress(self, ids))
        return ids

    def _entry_target(self, argv: Sequence[str], repo: RepoTarget) -> str:
        """The container ``argv`` names (its first listed one), else ``repo``'s prefix."""
        listed = {c.name for g in self.groups for c in g.containers}
        named = next((word for word in argv if word in listed), None)
        if named is not None:
            return named
        group = next(
            (g for g in self.groups if g.repo_root and Path(g.repo_root) == repo.repo_root),
            None,
        )
        return group.prefix if group is not None else str(repo.repo_root)

    def _settle_entries(self, ids: Sequence[int], outcome: ActionOutcome) -> None:
        """Finish the entries of the runs that ran; drop those that never started."""
        for i, entry_id in enumerate(ids):
            self.questions.finished(entry_id)
            result = outcome.results[i] if i < len(outcome.results) else None
            output = outcome.outputs[i] if i < len(outcome.outputs) else ""
            if result is None or result.refused is not None:
                self.queue.drop(entry_id)
                continue
            if result.error is not None and not output:
                self.queue.drop(entry_id)  # never started
                continue
            # (An error with output: the run started and failed after; keep what it printed.)
            if result.cancelled:
                self.queue.cancel(entry_id, result.status, output)
            else:
                self.queue.finish(
                    entry_id, result.status if result.status is not None else 1, output
                )
            if entry_id == self._following:
                finished = self.queue.get(entry_id)  # the screen shows the whole of it
                failed = finished is not None and finished.state == "failed"
                self.terminal.update_output(output, failed=failed)
        if self._following is not None and (
            (found := self.queue.get(self._following)) is None or found.finished
        ):
            self._following = None
        self.queue_changed()

    def question_answered(self, entry_id: int) -> None:
        """Attend the follow-up questions of the entry the user just answered."""
        self.questions.answered(entry_id)

    def question_deferred(self, entry_id: int) -> None:
        """Stop opening the entry's questions by themselves (the user chose Later)."""
        self.questions.deferred(entry_id)

    def question_arrived(
        self, entry_id: int, prompt: Prompt, *, on_top: bool, queue_key: str
    ) -> bool:
        """Store a question and decide whether its action is visible to the user."""
        entry = self.queue.get(entry_id)
        if entry is None:
            return False
        show = self.questions.arrived(
            entry_id,
            prompt,
            on_top=on_top,
            overlay="none"
            if self.overlay is None
            else "queue"
            if isinstance(self.overlay, Picker) and self.overlay.purpose == "queue"
            else "other",
            suspended=self._handed_off,
            top_surface=(
                f"outbox:{id(self.outbox)}" if isinstance(self.overlay, OutboxState) else None
            ),
        )
        self.queue_changed()

        if not show:
            self.set_notice(f"Awaiting answer: '{entry.command}' · {queue_key}: queue")
        return show

    def _entry_output(self, entry_id: int, chunk: str) -> None:
        self.queue.append(entry_id, chunk)
        self.queue_changed()
        if entry_id == self._following:
            found = self.queue.get(entry_id)
            if found is not None:
                self.terminal.update_output(found.output)

    def _entry_question(self, entry_id: int, asking: bool) -> None:
        self.queue.set_awaiting(entry_id, asking)
        self.queue_changed()

    @property
    def handed_off(self) -> bool:
        return self._handed_off

    def begin_hand_off(self) -> None:
        """Defer all questions while the terminal is handed away."""
        self._handed_off = True

    def end_hand_off(self, attention_before: frozenset[tuple[str, str | int]]) -> None:
        self._handed_off = False
        self.after_hand_off(attention_before)

    def after_hand_off(self, attention_before: frozenset[tuple[str, str | int]]) -> None:
        """Back from a tmux hand-off: show the queue if something new waits on the user.

        ``attention_before`` is ``queue.attention_items()`` when the hand-off
        began: a failed job row lingers until `job clear`, so only an item
        that was not waiting then opens the queue (a count would miss one
        item replacing another).
        """
        if self.overlay is None and not self.queue.attention_items() <= attention_before:
            self.open_queue()

    def queue_changed(self) -> None:
        """Redraw an open queue list or entry from the queue as it is now."""
        overlay = self.overlay
        if not isinstance(overlay, Picker):
            return
        if overlay.purpose == "queue":
            self.overlay = self.queue_picker(start_index=overlay.start_index)
        elif overlay.purpose == "queue-archive":
            self.overlay = self.queue_archive_picker(start_index=overlay.start_index)
        elif overlay.purpose == "queue-entry":
            self.overlay = self.queue_entry_picker(int(overlay.carry[0]))
        elif overlay.purpose == "queue-job":
            self.overlay = self.queue_job_picker(overlay.carry[0])

    def queue_picker(self, *, start_index: int = 0) -> Picker:
        """The notification queue's list: one entry per action, then the clean-up."""
        entries = [
            PickerEntry(
                _job_label(job).replace(job.target, self._merge_display((job.target,)), 1),
                QUEUE_JOB_PREFIX + job.target,
                tone="error" if job.failed else None,
            )
            for job in self.queue.jobs
        ]
        entries += self._queue_rows(entry for entry in self.queue if not entry.archived)
        archived = sum(entry.archived for entry in self.queue)
        if archived:
            entries.append(PickerEntry(f"Archive ({archived})", QUEUE_ARCHIVE, "a"))
        notices: dict[str, Any] = getattr(self.client, "notifications", lambda: {})()
        if (
            any(entry.finished for entry in self.queue)
            or any(job.failed for job in self.queue.jobs)
            or any(_dismissable_notice(n) for n in notices.values())
        ):
            entries.append(PickerEntry("Dismiss finished", QUEUE_DISMISS_FINISHED, "D"))
        detail: tuple[str, ...] = (
            ("s: stop selected action",)
            if any(self._stoppable(entry.id) for entry in self.queue if not entry.finished)
            else ()
        )
        if detail and any(self._dismissable(e) for e in self.queue if not e.archived):
            # One hint line: the list must still fit a short terminal.
            detail = ("s: stop · d: dismiss selected action",)
        if not entries:
            detail = ("No background actions yet.",)
            entries.append(PickerEntry("Close", "close"))
        return Picker(
            "queue",
            "Notifications",
            tuple(entries),
            detail=detail,
            start_index=min(start_index, len(entries) - 1),
        )

    def _queue_rows(self, entries: Iterable[QueueEntry]) -> list[PickerEntry]:
        """One list row per entry, newest first."""
        return [
            PickerEntry(
                _queue_label(
                    replace(
                        entry,
                        target=self._merge_display((entry.target,)),
                        command=self._display_container_names(entry.command),
                    )
                ),
                str(entry.id),
                tone=None
                if entry.archived
                else "accent"
                if entry.state == "awaiting"
                else "error"
                if entry.failed
                else None,
            )
            for entry in reversed(list(entries))
        ]

    def queue_archive_picker(self, *, start_index: int = 0) -> Picker:
        """The queue's archive: archived questions (still answerable) and
        acknowledged finished work, none of them attention."""
        entries = self._queue_rows(entry for entry in self.queue if entry.archived)
        if not entries:
            return self.queue_picker()
        return Picker(
            "queue-archive",
            "Archive",
            tuple(entries),
            detail=("Put away: no longer counted as attention. d: dismiss selected",),
            back=self.queue_picker(),
            start_index=min(start_index, len(entries) - 1),
        )

    def _dismissable(self, entry: QueueEntry) -> bool:
        """Whether `d` does anything to ``entry``: a running command has only Stop."""
        if entry.finished:
            return True
        return (
            entry.state == "awaiting" and not entry.archived and bool(self._question_key(entry.id))
        )

    def _question_key(self, entry_id: int) -> str:
        """The pending command question notice of ``entry_id`` ('' without one)."""
        from jailbee.state_service.action_notifications import command_question_id

        notices: dict[str, Any] = getattr(self.client, "notifications", lambda: {})()
        return next(
            (
                key
                for key, notice in notices.items()
                if not notice.resolved
                and (question := command_question_id(key)) is not None
                and question[0] == entry_id
            ),
            "",
        )

    def _dismiss_entry(self, entry_id: int) -> None:
        """The dismiss model (#239): put an entry away without destroying work.

        A pending question is archived (still answerable); shared finished
        work (done, cancelled or failed) is acknowledged into the archive.
        Archived work, and a local entry the state service does not hold, is
        removed. A running command has no dismissal (Stop ends it).
        """
        from jailbee.state_service.action_notifications import action_key

        entry = self.queue.get(entry_id)
        if entry is None:
            return
        shared = entry_id in getattr(self.client, "action_entries", dict)()
        dismiss_notice = getattr(self.client, "dismiss_notification", None)
        key = ""
        if entry.state == "awaiting" and not entry.archived:
            key = self._question_key(entry_id)
        elif entry.finished and not entry.archived and shared:
            key = action_key(entry_id)
        if key and dismiss_notice is not None:

            def run() -> Any:
                try:
                    return dismiss_notice(key)
                except (RuntimeError, OSError, TimeoutError) as exc:
                    return exc

            def done(result: Any) -> None:
                if isinstance(result, Exception):
                    self.set_notice(str(result), FAILURE_NOTICE_SECONDS)
                elif not result:
                    self.set_notice("Notification unavailable", FAILURE_NOTICE_SECONDS)
                self._sync_shared_actions()

            self.jobs.call(f"dismiss:{key}", "Dismissing", run, done)
            return
        if not self.queue.dismiss(entry_id):
            self.set_notice("A running action cannot be dismissed")
            return
        dismiss = getattr(self.client, "dismiss_action", None)
        if dismiss is not None and shared:
            dismiss(entry_id)

    def queue_entry_picker(self, entry_id: int) -> Picker:
        """One entry's own actions, or the list again once it is gone."""
        entry = self.queue.get(entry_id)
        if entry is None:
            return self.queue_picker()
        entries = [PickerEntry("Show output", "output", "o")]
        if entry.finished:
            entries.append(PickerEntry("Dismiss", "dismiss", "d"))
        elif self._stoppable(entry_id):
            entries.append(PickerEntry("Stop", "stop", "s"))
        return Picker(
            "queue-entry",
            self._display_container_names(entry.command),
            tuple(entries),
            carry=(str(entry.id),),
            detail=(
                f"{self._merge_display((entry.target,))}: {_queue_state(entry)}",
                *_tail(entry.output),
            ),
            back=self.queue_picker(),
        )

    def _stoppable(self, entry_id: int) -> bool:
        """A running entry the state service runs, which it can therefore stop."""
        if getattr(self.client, "cancel_action", None) is None:
            return False
        shared = self.client.action_entries().get(entry_id)
        return shared is not None and not shared.finished

    def queue_job_picker(self, target: str) -> Picker:
        """A snapshot job's own actions, or the list again once it is gone.

        Its log always; "Cancel autostart…" for a live autostart run and
        "Clear job" for a failed or dead one, as the container menu offers them.
        """
        job = self.queue.job(target)
        if job is None:
            return self.queue_picker()
        # The way out of a stuck job (#210), offered exactly when the
        # container's own menu offers it: same liveness, same SSH policy.
        menu = open_menu(
            self.groups,
            job.target,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
        )
        verbs = {verb for _label, verb in menu.actions} if menu is not None else set()
        entries = [PickerEntry("Show job log", "log", "l")]
        if dact.AUTOSTART_CANCEL in verbs:
            entries.append(PickerEntry("Cancel autostart…", "cancel", "c"))
        if "job clear" in verbs:
            entries.append(PickerEntry("Clear job", "clear", "x"))
        return Picker(
            "queue-job",
            f"{self._merge_display((job.target,))}: {job.phase}",
            tuple(entries),
            carry=(job.target,),
            detail=("A background job; it goes when the job does.",),
            back=self.queue_picker(),
        )

    def open_queue(self) -> None:
        """Show the queue without losing the overlay it covers."""
        if not self._in_queue(self.overlay):
            self.queue_parent = self.overlay
        self.overlay = self.queue_picker()

    @staticmethod
    def _in_queue(overlay: Overlay | None) -> bool:
        return isinstance(overlay, Picker) and overlay.purpose in (
            "queue",
            "queue-archive",
            "queue-entry",
            "queue-job",
        )

    def _return_from_queue(self) -> None:
        self.overlay, self.queue_parent = self.queue_parent, None
        self._close_vanished_overlay()
        self._rebuild_open_menu()

    def _queue_chosen(self, picker: Picker, entry: PickerEntry) -> Overlay | None:
        if picker.purpose == "queue-stop-confirm":
            entry_id = int(picker.carry[0])
            if entry.value == "stop" and self._stoppable(entry_id):
                self.client.cancel_action(entry_id)
                self.set_notice("Stopping action")
            return self.queue_picker()
        if picker.purpose == "queue-job":
            target = picker.carry[0]
            job = self.queue.job(target)
            if job is None:
                return self.queue_picker()
            if entry.value == "cancel":
                return self.open_container_entry(target, dact.AUTOSTART_CANCEL)
            if entry.value == "clear":
                self.dispatch(target, "job clear")
                return self.queue_picker()
            self.dispatch(target, "job log --follow" if job.running else "job log")
            return self.queue_job_picker(target)
        if picker.purpose in ("queue", "queue-archive") and entry.value.startswith(
            QUEUE_DISMISS_PREFIX
        ):
            entry_id = int(entry.value.removeprefix(QUEUE_DISMISS_PREFIX))
            found = self.queue.get(entry_id)
            if found is not None and not self._dismissable(found):
                self.set_notice("A running action cannot be dismissed")
            elif found is not None:
                self._dismiss_entry(entry_id)
            if picker.purpose == "queue-archive":
                return self.queue_archive_picker(start_index=picker.start_index)
            return self.queue_picker(start_index=picker.start_index)
        if picker.purpose == "queue-archive":
            if not entry.value.isdigit():
                return self.queue_picker()
            selected = self.queue.get(int(entry.value))
            if selected is not None and selected.pending_question is not None:
                self.terminal.show_question(selected.id)
                return self.queue_archive_picker(start_index=picker.entries.index(entry))
            return replace(self.queue_entry_picker(int(entry.value)), back=picker)
        if picker.purpose == "queue":
            if entry.value == QUEUE_ARCHIVE:
                return self.queue_archive_picker()
            if entry.value.startswith("stop:"):
                entry_id = int(entry.value.removeprefix("stop:"))
                if not self._stoppable(entry_id):
                    return self.queue_picker()
                return self._queue_chosen(
                    self.queue_entry_picker(entry_id), PickerEntry("Stop", "stop")
                )
            if entry.value.startswith(QUEUE_JOB_PREFIX):
                return self.queue_job_picker(entry.value.removeprefix(QUEUE_JOB_PREFIX))
            if entry.value == QUEUE_DISMISS_FINISHED:
                entries: dict[int, Any] = getattr(self.client, "action_entries", lambda: {})()
                finished = [queued.id for queued in self.queue if queued.finished]
                shared = [entry_id for entry_id in finished if entry_id in entries]
                notices: dict[str, Any] = getattr(self.client, "notifications", lambda: {})()
                notice_keys = [
                    key for key, notice in notices.items() if _dismissable_notice(notice)
                ]
                job_targets = [job.target for job in self.queue.jobs if job.failed]
                batch = getattr(self.client, "dismiss_batch", None)
                if batch is not None and (shared or notice_keys or job_targets):
                    if self.jobs.busy("clear-finished"):
                        return self.queue_picker()
                    self._clearing_entries.update(shared)
                    self._clearing_jobs.update(job_targets)
                    self.queue.set_jobs(
                        tuple(job for job in self.queue.jobs if job.target not in job_targets)
                    )

                    def run_batch() -> Any:
                        try:
                            return batch(shared, notice_keys, job_targets)
                        except (RuntimeError, OSError, TimeoutError) as exc:
                            return exc

                    def finished_batch(result: Any) -> None:
                        self._clearing_entries.difference_update(shared)
                        self._clearing_jobs.difference_update(job_targets)
                        if isinstance(result, Exception):
                            self.set_notice(str(result), FAILURE_NOTICE_SECONDS)
                        else:
                            failures = [
                                *result.entry_rejections.values(),
                                *result.notice_rejections.values(),
                                *result.job_rejections.values(),
                            ]
                            if failures:
                                self.set_notice(failures[0], FAILURE_NOTICE_SECONDS)
                        self.queue_changed()

                    self.jobs.call("clear-finished", "Clearing finished", run_batch, finished_batch)
                for entry_id in finished:
                    self.queue.dismiss(entry_id)
                return self.queue_picker()
            if entry.value == "close" or not entry.value.isdigit():
                return None
            selected = self.queue.get(int(entry.value))
            if selected is not None and selected.pending_question is not None:
                self.terminal.show_question(selected.id)
                return self.queue_picker(start_index=picker.entries.index(entry))
            return self.queue_entry_picker(int(entry.value))
        entry_id = int(picker.carry[0])
        found = self.queue.get(entry_id)
        if found is None:
            return self.queue_picker()
        if entry.value == "output":
            text = found.output or (QUEUE_NO_OUTPUT_YET if not found.finished else "")
            self._following = None if found.finished else entry_id
            self.terminal.show_output(
                found.command,
                text,
                failed=found.failed,
                live=not found.finished,
            )
            return self.queue_entry_picker(entry_id)
        if entry.value == "stop":
            if not self._stoppable(entry_id):
                return self.queue_picker()
            return Picker(
                "queue-stop-confirm",
                f"Stop {found.command}?",
                (PickerEntry("Keep running", "keep", "n"), PickerEntry("Stop", "stop", "s")),
                carry=(str(entry_id),),
                back=self.queue_entry_picker(entry_id),
            )
        if entry.value == "dismiss":
            if not self._dismissable(found):
                self.set_notice("A running action cannot be dismissed")
                return self.queue_entry_picker(entry_id)
            self._dismiss_entry(entry_id)
            return self.queue_picker()
        return None

    def _settle_actions(
        self, repo: RepoTarget, label: str, style: DispatchStyle, outcome: ActionOutcome
    ) -> int | None:
        """Notice how one action ended and present its output; return its exit code."""
        result = outcome.results[-1] if outcome.results else RunResult(error="nothing ran")
        if result.cancelled:
            self.set_notice(f"'jailbee {label}' cancelled · Q: queue")
            return result.status
        if result.refused is not None:
            self.set_notice(result.refused, FAILURE_NOTICE_SECONDS)
            return None
        if result.error is not None:
            if not repo.repo_root.is_dir():
                self._report_vanished_repo(repo)
            else:
                self.set_notice(
                    f"could not start 'jailbee {label}': {result.error}", FAILURE_NOTICE_SECONDS
                )
            return None
        rc = result.status if result.status is not None else 1
        # Every action is a queue entry. A verb that runs *for* its output (diff,
        # logs, listings, doctor, the command line) also opens it right away;
        # the rest stay quiet and point at the queue.
        if rc != 0:
            self.set_notice(f"'jailbee {label}' exited {rc}{_last_line(outcome.output)} · Q: queue")
        else:
            self.set_notice(f"'jailbee {label}' done · Q: queue")
        if style in ("paged", "output") and outcome.output:
            self.terminal.show_output(f"jailbee {label}", outcome.output, failed=rc != 0)
        self.client.refresh()  # an action likely changed state — refresh ASAP
        return rc

    def dispatchable(self, target: str, verb: str) -> RepoTarget | None:
        """The repo to run ``verb`` on ``target`` in, or None after noticing why not.

        The SSH policy and the action's current availability, checked
        before anything is shown or run.
        """
        group = _find_group(self.groups, target)
        if group is None:
            return None
        repo = RepoTarget.of(group)
        if repo is None:
            if not verb.startswith(ORPHAN_VERB_PREFIX):
                return None  # an orphan group: no repo root to address a child at
            repo = RepoTarget.orphan()
        try:
            check_dashboard_command(
                dashboard_action_argv(
                    verb,
                    target,
                    force=verb in ATTACH_VERBS or verb.startswith(APPS_RUN_PREFIX),
                ),
                self.ssh_policy,
                transport=self.transport,
            )
        except RouteError as exc:
            self.set_notice(str(exc))
            return None
        if verb not in {
            current_verb
            for _label, current_verb in actions_for_container(
                self.groups,
                target,
                remote=self.remote,
                ssh_policy=self.ssh_policy,
                transport=self.transport,
                orphans=True,
            )
        }:
            self.set_notice(f"Action '{verb}' is no longer available for '{target}'")
            return None
        return repo

    def dispatch(self, target: str, verb: str) -> None:
        repo = self.dispatchable(target, verb)
        if repo is None:
            return
        if not is_attach_style([*verb.split(), target]) and not verb.endswith("--follow"):
            # (`--follow` streams until Ctrl-C: it keeps the terminal, as before.)
            style = action_style(
                verb, remote=self.remote, transport=self.transport, ssh_policy=self.ssh_policy
            )
            argv = action_cli_argv(repo, verb, target, transport=self.transport)
            if style == "paged":
                argv.append("--color")  # the output screen renders it; a pipe would turn it off
            self.run_action(repo, argv, style=style, label=f"{verb} {target}", target=target)
            return
        try:
            rc = self.terminal.hand_off(
                lambda: _dispatch_action(
                    repo,
                    verb,
                    target,
                    remote=self.remote,
                    transport=self.transport,
                    ssh_policy=self.ssh_policy,
                )
            )
        except RouteError as exc:
            self.set_notice(str(exc))
            return
        except OSError:
            self._report_vanished_repo(repo)
            return
        if is_attach_style([*verb.split(), target]):
            self.record_use([target])
        if rc != 0:
            self.set_notice(f"'jailbee {verb} {target}' exited {rc}")
        elif dispatch_style(verb) == "report":
            # A clean run returns without a pause, so this is all that says it ran.
            self.set_notice(f"'jailbee {verb} {target}' done")
        self.client.refresh()  # an action likely changed state — refresh ASAP

    def record_use(self, words: Sequence[str]) -> None:
        """Count a terminal hand-off as use of the container ``words`` name.

        Called once a hand-off (shell, tmux, an app) has run to its end
        without being refused or failing to start; the exit code does not
        matter, as a shell's is its last command's. Hand-offs stay local to
        this frontend, so it reports them itself. Best effort, like every
        visit; words naming no listed container record nothing.
        """
        for word in words:
            group = _find_group(self.groups, word)
            if group is not None:
                self.client.visit(group.prefix, word)
                return

    def open_egress(self, prefix: str, container: str | None) -> EgressState | None:
        """Load one scoped view after checking the read permission."""
        group = next((item for item in self.groups if item.prefix == prefix), None)
        if group is None or RepoTarget.of(group) is None:
            self.set_notice(f"'{prefix}' is no longer listed or has no repo directory")
            return None
        if container is not None and not any(c.name == container for c in group.containers):
            self.set_notice(f"'{container}' is no longer listed")
            return None
        argv = ["net", "egress", "ls", *([container] if container else ["--repo"])]
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
            rows = load_egress_rows(Path(group.repo_root or ""), self.incus, container)
        except Exception as exc:
            self.set_notice(f"could not load egress entries: {exc}")
            return None
        state = EgressState(prefix, container, rows)
        return replace(
            state,
            can_add=self.egress_permitted(state, "add"),
            can_rm=self.egress_permitted(state, "rm"),
        )

    def egress_permitted(self, state: EgressState, action: Literal["add", "rm"]) -> bool:
        """Check the current remote policy for the scoped mutation."""
        try:
            check_dashboard_command(
                egress_argv(state, action, "example.com"),
                self.ssh_policy,
                transport=self.transport,
            )
        except RouteError:
            return False
        return True

    def egress_target(self, state: EgressState) -> RepoTarget | None:
        """The panel's repo, or None once it or its container is gone."""
        group = next((item for item in self.groups if item.prefix == state.prefix), None)
        target = RepoTarget.of(group) if group is not None else None
        if (
            group is None
            or target is None
            or (
                state.container is not None
                and not any(c.name == state.container for c in group.containers)
            )
        ):
            return None
        return target

    def begin_egress_add(self, state: EgressState) -> TextPrompt | EgressState | None:
        """Open the destination question, or explain why not."""
        if self.egress_target(state) is None:
            self.set_notice("Egress target is no longer available")
            return None
        if not self.egress_permitted(state, "add"):
            self.set_notice("net egress add is not permitted by the SSH policy")
            return state
        return TextPrompt(
            "egress-add",
            "Add egress override",
            "Destination (host, host:port, *.domain, IPv4, or CIDR)",
            target=state.prefix,
            back=state,
        )

    def egress_add(self, index: int) -> None:
        """`a` on the Egress panel: the destination question; Esc lands back on row ``index``."""
        state = self.overlay
        assert isinstance(state, EgressState)
        self.overlay = self.begin_egress_add(replace(state, start_index=index))

    def egress_remove(self, row: EntryRow) -> None:
        """`r` on the Egress panel: remove ``row``'s override at this scope."""
        state = self.overlay
        assert isinstance(state, EgressState)
        self.overlay = self.mutate_egress(state, "rm", row=row)

    def mutate_egress(
        self,
        state: EgressState,
        action: Literal["add", "rm"],
        entry: str | None = None,
        *,
        row: EntryRow | None = None,
    ) -> EgressState | None:
        """Reauthorize and start one scoped mutation, detached.

        ``add`` takes its destination from the inline prompt
        (:func:`begin_egress_add`); ``rm`` acts on the selected row.
        The panel stays up while the change runs. When it ends,
        ``finish`` closes the panel *and* the menu it was opened from
        after a success; a failure keeps the panel up, reloaded, for
        a retry.
        """
        target = self.egress_target(state)
        if target is None:
            self.set_notice("Egress target is no longer available")
            return None
        if action == "rm":
            entry = removable_entry(state, row) if row is not None else None
            if not entry:
                self.set_notice("Select a removable override first")
                return state
        assert entry, "add needs the destination from the inline prompt"
        # Rechecked at submit: the policy may have changed while the
        # destination question was open.
        if not self.egress_permitted(state, action):
            self.set_notice(f"net egress {action} is not permitted by the SSH policy")
            return state
        argv = [
            *egress_argv(state, action, entry),
            *(target.flags() if self.transport == "none" else []),
        ]
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc))
            return state

        key = f"egress:{state.prefix}:{state.container or ''}"
        if self.jobs.busy(key):
            self.set_notice("An egress change is still running here")
            return state

        def finish(result: JobResult) -> None:
            """Report the change and refresh the panel, if it is still open."""
            if result.returncode != 0:
                reason = result.failure_line() or f"exited {result.returncode}"
                self.set_notice(
                    f"net egress {action} {entry} failed: {reason}",
                    seconds=FAILURE_NOTICE_SECONDS,
                )
            else:
                self.client.refresh()
                self.set_notice(f"net egress {action} {entry}: done")
            panel = _egress_panel(self.overlay)
            if panel is None or (panel.prefix, panel.container) != (
                state.prefix,
                state.container,
            ):
                return
            if result.returncode == 0:
                # Done is done: the panel and the menu it was opened
                # from close, as every other menu action does.
                self.overlay = None
                return
            try:
                rows = load_egress_rows(target.repo_root, self.incus, state.container)
            except Exception as exc:
                self.set_notice(f"could not refresh egress entries: {exc}")
                return
            self.overlay = _with_egress_panel(self.overlay, replace(panel, rows=rows))

        try:
            self.jobs.start(
                key,
                f"egress {action} {entry}…",
                ["jailbee", *argv],
                target.cwd(),
                finish,
            )
        except OSError:
            self._report_vanished_repo(target)
            return None
        return state

    def start_new_container(self, *, from_pr: bool = False) -> TextPrompt | None:
        """Open the first question of `jailbee new`, or explain why not.

        The questions are inline overlays. The final `jailbee new` runs
        detached (`JobRunner`), so the dashboard stays usable through
        its foreground pre-flight (egress DNS, fetch, ref resolution).
        `jailbee new` asks its own questions: confirming reuse of an
        existing branch, and the branch-autostart escalation gate.
        The argv carries `--background`, which does not avoid those
        questions — the escalation question is asked by the foreground
        parent before it detaches (`lifecycle._autostart_approved`) —
        and a detached run has no terminal to ask on. When it stops
        for that reason the shared create runner retries through the prompt
        channel, asking in dashboard modals rather than releasing the terminal.
        It never adds `--yes`, which would accept unseen branch config.
        """
        try:
            check_dashboard_command(["new"], self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc))
            return None
        note = new_container_reject_note(self.groups, self.selected)
        if note is not None:
            self.set_notice(note)
            return None
        group = new_container_target(self.groups, self.selected)
        assert group is not None  # guaranteed by the note being None
        if from_pr:
            return TextPrompt("new-pr", "New container from a PR", "PR number", target=group.prefix)
        base_default = new_container_base_default(group.repo_root)
        return TextPrompt(
            "new-branch",
            "New container",
            "New branch",
            target=group.prefix,
            carry=(base_default or "",),
        )

    def run_new_container(
        self, prefix: str, what: str, build_argv: Callable[[RepoTarget], list[str]]
    ) -> None:
        """Re-resolve the repo (it may have vanished while the prompt was open) and run."""
        group = next((g for g in self.groups if g.prefix == prefix), None)
        repo = RepoTarget.of(group) if group is not None else None
        if repo is None:
            self.set_notice(f"'{prefix}' is no longer listed")
            return
        argv = build_argv(repo)
        try:
            check_dashboard_command(argv[1:], self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc))
            return

        def finished(notice: str | None) -> None:
            if notice is not None:
                self.set_notice(f"{notice} · Q: queue", seconds=FAILURE_NOTICE_SECONDS)
            self.client.refresh()

        try:
            start_create(
                self.jobs,
                self.queue,
                key=f"new:{prefix}:{what}",
                label=f"creating {what}…",
                argv=argv,
                cwd=repo.cwd(),
                target=what,
                run_questions=self.terminal.run_actions,
                changed=self.queue_changed,
                done=finished,
                dismiss_shared=getattr(self.client, "dismiss_action", None),
            )
        except ValueError:
            self.set_notice("That container is already being created")

    def run_dashboard_command(
        self,
        target: str,
        kind: Literal["repo", "container"],
        argv: list[str],
        *,
        style: DispatchStyle = "plain",
        diagnostic_path: Path | None = None,
        allow_orphan: bool = False,
        then: Callable[[int | None], None] | None = None,
        foreground: bool = False,
    ) -> int | None:
        """Run one dashboard-built `jailbee` command; notice a failure.

        Runs through the action runner: returns None at once, and the exit
        code (None when nothing ran) goes to ``then`` when it ends. With
        ``foreground`` (or a ``diagnostic_path``) it instead hands the real
        terminal to the command and returns its exit code, or None when it
        was not run: the outbox flow needs the answer synchronously.

        ``target`` is re-resolved here because the row may have vanished
        while a picker was open. The policy is checked before `foreground`
        blanks the screen, and again by `_run_cli_foreground` right
        before the spawn.
        """
        repo = self.repo_for(target, kind)
        if allow_orphan and target_group(self.groups, target, kind) is not None:
            if repo is None or not repo.repo_root.is_dir():
                repo = RepoTarget.orphan()
        if repo is None:
            self.set_notice(f"'{target}' is gone")
            return None
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc), seconds=FAILURE_NOTICE_SECONDS)
            return None
        if not foreground and diagnostic_path is None and not is_attach_style(argv):
            self.run_action(
                repo,
                dact.addressed(argv, repo.flags(), transport=self.transport),
                style=style,
                label=dact.command_label(argv),
                then=then,
                target=target,
            )
            return None
        try:
            rc = self.terminal.hand_off(
                lambda: _run_cli_foreground(
                    repo,
                    argv,
                    style=style,
                    remote=self.remote,
                    transport=self.transport,
                    ssh_policy=self.ssh_policy,
                    **({"diagnostic_path": diagnostic_path} if diagnostic_path is not None else {}),
                )
            )
        except RouteError as exc:
            self.set_notice(str(exc), seconds=FAILURE_NOTICE_SECONDS)
            return None
        except OSError:
            self._report_vanished_repo(repo)
            return None
        if rc != 0:
            self.set_notice(f"'jailbee {dact.command_label(argv)}' exited {rc}")
        self.client.refresh()  # the command likely changed state: refresh now
        if then is not None:
            then(rc)
        return rc

    def open_container_entry(self, container: str, verb: str) -> Overlay | None:
        """The first step of a terminal-only container entry; None once it has run."""
        if verb == dact.AUTOSTART_RERUN:
            return self.open_autostart_rerun(container)
        if verb == dact.AUTOSTART_STATUS:
            self.run_dashboard_command(
                container, "container", dact.autostart_status_argv(container), style="output"
            )
            return None
        if verb == dact.AUTOSTART_CANCEL:
            return dact.autostart_cancel_picker(container)
        if verb == dact.SNAPSHOTS:
            return self.open_snapshots(container)
        if verb == dact.MOUNTS:
            return self.open_mount_picker(container)
        if verb == dact.SERVICES:
            return self.open_services(container)
        if verb == dact.ORCHESTRATION:
            return self.open_orchestration(container)
        if verb == dact.CONTAINER_AGENT:
            # The command's own questions are the picker (prompt channel).
            self.run_dashboard_command(container, "container", dact.container_agent_argv(container))
            return None
        if verb == dact.AGENT_WINDOW:
            self.run_dashboard_command(container, "container", dact.agent_window_argv(container))
            return None
        if verb == dact.AGENT_RESTART_AS:
            self.run_dashboard_command(
                container, "container", [*dact.agent_restart_argv(container), "--choose"]
            )
            return None
        if verb == dact.AGENT_RESTART:
            self.run_dashboard_command(container, "container", dact.agent_restart_argv(container))
            return None
        if verb == dact.AGENT_CLOSE:
            # The command's own questions are the picker and the confirmation.
            self.run_dashboard_command(container, "container", dact.agent_close_argv(container))
            return None
        return None

    def open_orchestration(self, container: str, start_index: int = 0) -> Picker | None:
        """Grant (by profile or defaults), re-apply a profile, or revoke; None with a notice."""
        found = self._listed_container(container)
        if found is None or self.repo_for(container, "container") is None:
            self.set_notice(f"'{container}' is gone")
            return None
        group, info = found
        if not dact.orchestration_offered(
            info, self.ssh_policy, transport=self.transport, rows=group.containers
        ):
            self.set_notice("Orchestration is not available for this container")
            return None
        from jailbee.dashboard.details import orchestration_summary

        entries: list[PickerEntry] = []
        revoke_ok = permitted(
            dact.orchestrate_revoke_argv(container), self.ssh_policy, transport=self.transport
        )
        if not dact.orchestration_grant_permitted(info, self.ssh_policy, transport=self.transport):
            try:
                check_dashboard_command(
                    dact.orchestrate_grant_argv(container),
                    self.ssh_policy,
                    transport=self.transport,
                )
            except RouteError as exc:
                entries.append(PickerEntry(f"Grant edits unavailable: {exc}", "grant-unavailable"))
            # Grant edits are unavailable; independently permitted actions follow below.
        elif info.grant is not None:
            grant = info.grant
            kinds = info.configured_mounts or group.optional_mounts
            bound = None
            if (self.transport != "none") and self.ssh_policy is not None:
                from jailbee.remote_ssh.orchestration_policy import grant_bound, rights_from_info

                bound = grant_bound(self.ssh_policy, kinds, rights_from_info(info))
            entries.append(PickerEntry(f"Children limit: {grant.limit}…", "limit"))
            for op in _TOGGLE_OPERATIONS:
                state = "on" if op in grant.operations else "off"
                entries.append(PickerEntry(f"Allow {op}: {state}", f"op:{op}"))
            # a toggle that turns a field off narrows the grant, so it is always offered
            if grant.loose or bound is None or bound.loose:
                entries.append(
                    PickerEntry(f"Children may be loose: {'yes' if grant.loose else 'no'}", "loose")
                )
            for kind in kinds:
                if kind not in grant.mounts and bound is not None and kind not in bound.mounts:
                    continue
                state = "on" if kind in grant.mounts else "off"
                entries.append(PickerEntry(f"Grant mount {kind}: {state}", f"mount:{kind}"))
            listed = ", ".join(grant.egress) or "—"
            entries.append(PickerEntry(f"Egress for children: {listed}…", "egress"))
            inherited = group.default_runner or "agent default"
            if group.default_runner_source:
                inherited += f" from {group.default_runner_source}"
            runner_label = grant.default_runner or f"inherit ({inherited})"
            entries.append(PickerEntry(f"Default runner: {runner_label}…", "runner"))
            for target, row in orchestration_editor.checkpoint_rows(group, grant).items():
                entries.append(
                    PickerEntry(
                        f"Checkpoint {target}: {row['effective']} ({row['source']})…",
                        f"checkpoint:{target}",
                    )
                )
            entries.extend(self._publish_entries(container, grant))
            for p in group.orchestration_profiles:
                entries.append(PickerEntry(f"Re-apply profile '{p}'", f"profile:{p}"))
        elif self._grant_pending.get(container, 0.0) > time.monotonic():
            entries.append(PickerEntry("Granted — waiting for refresh…", "pending"))
        else:
            for p in group.orchestration_profiles:
                entries.append(PickerEntry(f"Grant profile '{p}'", f"profile:{p}"))
            entries.append(PickerEntry("Grant with defaults", "defaults"))
        if info.grant is not None:
            if permitted(
                dact.orchestrate_profile_save_argv(container, "x"),
                self.ssh_policy,
                transport=self.transport,
            ):
                entries.append(PickerEntry("Save as profile…", "save-profile"))
            if revoke_ok:
                entries.append(PickerEntry("Revoke…", "revoke"))
            candidates = dact.adoptable_rows(group.containers, container)
            children = [
                r for r in group.containers if r.child and r.child.orchestrator == container
            ]
            if candidates and permitted(
                dact.orchestrate_adopt_argv(container, candidates[0].name),
                self.ssh_policy,
                transport=self.transport,
            ):
                entries.append(PickerEntry("Adopt container…", "adopt"))
            if children and permitted(
                dact.orchestrate_release_argv(children[0].name),
                self.ssh_policy,
                transport=self.transport,
            ):
                entries.append(PickerEntry("Release child…", "release"))
        picker = Picker(
            "container-orchestration",
            f"Orchestration for '{info.display_name}'",
            tuple(entries),
            target=container,
            detail=orchestration_summary(info),
            start_index=start_index,
        )
        previous = self.overlay
        while isinstance(previous, (Picker, TextPrompt)):
            if (
                isinstance(previous, MenuPicker)
                and previous.purpose == picker.purpose
                and previous.target == container
            ):
                return replace(
                    previous, entries=picker.entries, detail=picker.detail, start_index=start_index
                )
            previous = previous.back
        return picker

    def submit_orchestration(
        self, picker: Picker, entry: PickerEntry
    ) -> Picker | TextPrompt | None:
        """Run the chosen grant, or ask before a revoke."""
        container = picker.target
        if entry.value == "grant-unavailable":
            return self.open_orchestration(container)
        if picker.purpose == "container-orchestration-revoke":
            if entry.value != "yes":
                self.set_notice("Cancelled")
                return None
            # Not `dispatchable`: that resolves a shared-menu verb, and this entry is terminal-only.
            repo = self.repo_for(container, "container")
            if repo is None:
                self.set_notice(f"'{container}' is gone")
                return None

            def revoked() -> None:
                self._grant_pending.pop(container, None)
                self._patch_grant(container, None)

            return self._grant_edit(
                container,
                repo,
                dact.orchestrate_revoke_argv(container),
                apply=revoked,
                then=lambda: None,
            )
        if entry.value == "revoke":
            return Picker(
                "container-orchestration-revoke",
                f"Revoke orchestration for '{container}'?",
                (PickerEntry("No", "no", "n"), PickerEntry("Yes, revoke", "yes", "y")),
                target=container,
            )
        repo = self.repo_for(container, "container")
        if repo is None:
            self.set_notice(f"'{container}' is gone")
            return None
        found = self._listed_container(container)
        if found is None:
            self.set_notice("Orchestration is not available for this container")
            return None
        group, info = found
        if picker.purpose in ("container-orchestration-adopt", "container-orchestration-release"):
            argv = (
                dact.orchestrate_adopt_argv(container, entry.value)
                if picker.purpose.endswith("adopt")
                else dact.orchestrate_release_argv(entry.value)
            )
            if permitted(argv, self.ssh_policy, transport=self.transport):
                return self._grant_edit(
                    container,
                    repo,
                    argv,
                    then=lambda: self.open_orchestration(container),
                    on_failure=lambda: self.open_orchestration(container),
                )
            return self.open_orchestration(container)
        if entry.value in ("adopt", "release") and info.grant is not None:
            rows = (
                dact.adoptable_rows(group.containers, container)
                if entry.value == "adopt"
                else [r for r in group.containers if r.child and r.child.orchestrator == container]
            )
            rows = [
                r
                for r in rows
                if permitted(
                    dact.orchestrate_adopt_argv(container, r.name)
                    if entry.value == "adopt"
                    else dact.orchestrate_release_argv(r.name),
                    self.ssh_policy,
                    transport=self.transport,
                )
            ]
            if not rows:
                return self.open_orchestration(container)
            return Picker(
                "container-orchestration-" + entry.value,
                "Choose a container" if entry.value == "adopt" else "Choose a child",
                tuple(PickerEntry(r.display_name, r.name) for r in rows),
                target=container,
                back=self.open_orchestration(container),
            )
        if picker.purpose == "container-orchestration-overwrite-profile":
            if not entry.value.startswith("yes:"):
                self.set_notice("Cancelled")
                return self._reopen_orchestration(container, "save-profile")
            return self._save_orchestration_profile(container, entry.value[4:], force=True)
        if entry.value == "save-profile":
            if found[1].grant is None or not permitted(
                dact.orchestrate_profile_save_argv(container, "x"),
                self.ssh_policy,
                transport=self.transport,
            ):
                self.set_notice("Orchestration is not available for this container")
                return None
            return TextPrompt(
                "container-orchestration-save-profile",
                f"Orchestration for '{found[1].display_name}'",
                "Save grant as profile (lowercase letters, digits, dashes)",
                target=container,
                back=self.open_orchestration(container),
            )
        if not self._orchestration_editable(info):
            self.set_notice("Orchestration is not available for this container")
            return None
        if entry.value == "pending":
            return self._reopen_orchestration(container, "pending")
        if picker.purpose == "container-orchestration-projects":
            if entry.value == "add":
                granted = dict(info.grant.publish_projects) if info.grant else {}
                default = found[0].default_project or ""
                return TextPrompt(
                    "container-orchestration-project-add",
                    "Add project board",
                    "owner/number",
                    initial=default if default.casefold() not in granted else "",
                    target=container,
                    back=picker,
                )
            return self._project_actions_picker(container, entry.value)
        if picker.purpose == "container-orchestration-project-actions":
            return self._change_project_action(container, picker.carry[0], entry.value)
        if picker.purpose == "container-orchestration-checkpoint":
            target = picker.carry[0]
            if (
                target not in ("children", "self")
                or entry.value not in ("inherit", "fresh", "compact", "none", "off")
                or info.grant is None
            ):
                return None
            from typing import cast

            from jailbee.orchestration.grant import CheckpointAction

            action = None if entry.value == "inherit" else cast(CheckpointAction, entry.value)
            if target == "children":
                argv = dact.orchestrate_checkpoint_argv(container, "children", action)
                patched = replace(info.grant, checkpoint_action=action)
            else:
                argv = dact.orchestrate_checkpoint_argv(container, "self", action)
                patched = replace(info.grant, checkpoint_self_action=action)
            return self._grant_edit(
                container,
                repo,
                argv,
                apply=lambda: self._patch_grant(container, patched),
                then=lambda: self._reopen_orchestration(container, f"checkpoint:{target}"),
            )
        if entry.value in ("checkpoint:children", "checkpoint:self") and info.grant is not None:
            target = entry.value.split(":", 1)[1]
            return Picker(
                "container-orchestration-checkpoint",
                f"Checkpoint {target}",
                tuple(
                    PickerEntry(value.title(), value)
                    for value in ("inherit", "fresh", "compact", "none", "off")
                ),
                target=container,
                carry=(target,),
                back=self.open_orchestration(container),
            )
        if picker.purpose == "container-orchestration-runner":
            return self._submit_runner(container, entry.value)
        if picker.purpose == "container-orchestration-publish-issues":
            return self._toggle_publish_issue(container, entry.value)
        if entry.value == "runner":
            return self._runner_picker(container)
        if entry.value == "publish-issues":
            return self._publish_issues_picker(container)
        if entry.value == "publish-projects":
            return self._publish_projects_picker(container)
        if entry.value in ("limit", "egress", "publish-rate", "publish-foreign"):
            return self._orchestration_prompt(container, found[1], entry.value)
        if entry.value.startswith(("op:", "mount:", "publish:")) or entry.value == "loose":
            return self._orchestration_choice(container, entry.value)
        if entry.value.startswith("profile:"):
            argv = dact.orchestrate_grant_argv(container, profile=entry.value[len("profile:") :])
        else:
            argv = dact.orchestrate_grant_argv(container)
        value = entry.value

        def regranted() -> None:
            # The new grant is unknown here: drop any local edit and let the snapshot
            # show it; until it does, no edit may compute from the old grant.
            self._grant_patches.pop(container, None)
            if found[1].grant is None:
                self._grant_pending[container] = time.monotonic() + GRANT_PATCH_SECONDS
            else:
                self._grant_awaiting[container] = (
                    frozenset({_normalised(found[1].grant), self._gathered_grants.get(container)}),
                    time.monotonic() + GRANT_PATCH_SECONDS,
                )

        return self._grant_edit(
            container,
            repo,
            argv,
            apply=regranted,
            then=lambda: self._reopen_orchestration(container, value),
        )

    def _runner_picker(self, container: str) -> Picker | None:
        from jailbee.orchestration.runner_model import RUNNER_TIERS

        found = self._listed_container(container)
        if found is None or found[1].grant is None or not self._orchestration_editable(found[1]):
            self.set_notice("Orchestration is not available for this container")
            return None
        group, info = found
        inherited = group.default_runner or "agent default"
        if group.default_runner_source:
            inherited += f" from {group.default_runner_source}"
        entries = [
            PickerEntry(f"Inherit ({inherited})", "inherit"),
            PickerEntry("claude (agent default)", "claude::"),
        ]
        entries.extend(PickerEntry(f"claude {tier}", f"claude::{tier}") for tier in RUNNER_TIERS)
        for profile in group.runner_profiles:
            entries.append(
                PickerEntry(f"claude-jb -P {profile} (profile default)", f"claude-jb:{profile}:")
            )
            entries.extend(
                PickerEntry(f"claude-jb -P {profile} {tier}", f"claude-jb:{profile}:{tier}")
                for tier in RUNNER_TIERS
            )
        return Picker(
            "container-orchestration-runner",
            f"Default runner for '{info.display_name}'",
            tuple(entries),
            target=container,
            back=self.open_orchestration(container),
        )

    def _submit_runner(self, container: str, value: str) -> Picker | None:
        from jailbee.orchestration.runner_model import Runner

        found = self._listed_container(container)
        repo = self.repo_for(container, "container")
        if (
            found is None
            or repo is None
            or found[1].grant is None
            or not self._orchestration_editable(found[1])
        ):
            self.set_notice("Orchestration is not available for this container")
            return None
        runner = None
        if value != "inherit":
            agent, profile, model = value.split(":")
            runner = Runner.model_validate(
                {"agent": agent, "profile": profile or None, "model": model or None}
            )
        argv = dact.orchestrate_grant_argv(container, runner=runner, clear_runner=runner is None)
        patched = replace(found[1].grant, default_runner=runner.describe() if runner else None)
        return self._grant_edit(
            container,
            repo,
            argv,
            apply=lambda: self._patch_grant(container, patched),
            then=lambda: self._reopen_orchestration(container, "runner"),
        )

    def _publish_widening_permitted(self, container: str, right: str) -> bool:
        """Whether this session may add publish ``right`` (`orchestration_editor`)."""
        return orchestration_editor.publish_widening_permitted(
            container, right, self.ssh_policy, transport=self.transport
        )

    def _publish_rate_raise_permitted(self, container: str, grant: GrantView) -> bool:
        """Whether a higher rate passes the CLI's remote check: every held right is publishable."""
        return orchestration_editor.publish_rate_raise_permitted(
            container, grant, self.ssh_policy, transport=self.transport
        )

    def _publish_entries(self, container: str, grant: GrantView) -> list[PickerEntry]:
        """The publish rows of the Orchestration menu; turning a right off is always offered."""
        entries: list[PickerEntry] = []
        issues_ok = self._publish_widening_permitted(container, "issues")
        if grant.publish_issues or issues_ok:
            listed = ", ".join(grant.publish_issues) or "none"
            entries.append(PickerEntry(f"Publish issues: {listed}…", "publish-issues"))
        if grant.publish_projects or issues_ok:
            projects = (
                ", ".join(
                    f"{board} ({', '.join(actions)})" for board, actions in grant.publish_projects
                )
                or "none"
            )
            entries.append(PickerEntry(f"Publish projects: {projects}…", "publish-projects"))
        if grant.publish_foreign_repos or issues_ok:
            foreign = "none"
            if grant.publish_foreign_repos and grant.publish_foreign_actions:
                foreign = (
                    f"{', '.join(grant.publish_foreign_repos)}"
                    f" ({', '.join(grant.publish_foreign_actions)})"
                )
            entries.append(PickerEntry(f"Publish foreign issues: {foreign}…", "publish-foreign"))
        if grant.publish_prs or self._publish_widening_permitted(container, "prs"):
            state = "on" if grant.publish_prs else "off"
            entries.append(PickerEntry(f"Publish PRs: {state}", "publish:prs"))
        if grant.publish_pr_reviews or self._publish_widening_permitted(container, "reviews"):
            state = "on" if grant.publish_pr_reviews else "off"
            entries.append(PickerEntry(f"Publish PR reviews: {state}", "publish:pr-reviews"))
        if grant.publish_pr_comment_edits or (
            grant.publish_pr_reviews and self._publish_widening_permitted(container, "reviews")
        ):
            state = "on" if grant.publish_pr_comment_edits else "off"
            entries.append(
                PickerEntry(f"Publish PR comment edits: {state}", "publish:pr-comment-edits")
            )
        entries.append(PickerEntry(f"Publish rate: {grant.publish_rate}/hour…", "publish-rate"))
        return entries

    def _publish_projects_picker(self, container: str) -> Picker | None:
        found = self._listed_container(container)
        if found is None or found[1].grant is None or not self._orchestration_editable(found[1]):
            self.set_notice("Orchestration is not available for this container")
            return None
        entries = dact.scoped_rights_entries(
            found[1].grant.publish_projects,
            add_label="+ Add board…",
            widen=self._publish_widening_permitted(container, "issues"),
        )
        return Picker(
            "container-orchestration-projects",
            "Publish projects",
            tuple(entries),
            target=container,
            back=self.open_orchestration(container),
        )

    def _project_actions_picker(self, container: str, board: str) -> Picker | None:
        found = self._listed_container(container)
        if found is None or found[1].grant is None:
            return None
        rights = dict(found[1].grant.publish_projects).get(board)
        if rights is None:
            return self._publish_projects_picker(container)
        entries = dact.scoped_action_entries(
            rights,
            ("add", "set", "remove"),
            widen=self._publish_widening_permitted(container, "issues"),
            implications={"add": "set"},
            remove_label="Remove board",
        )
        return Picker(
            "container-orchestration-project-actions",
            f"Project {board}",
            tuple(entries),
            target=container,
            carry=(board,),
            back=self._publish_projects_picker(container),
        )

    def _change_project_action(self, container: str, board: str, action: str) -> Picker | None:
        found = self._listed_container(container)
        if found is None or found[1].grant is None:
            return None
        rights = set(dict(found[1].grant.publish_projects).get(board, ()))
        if action == "delete":
            return self._set_project_actions(container, board, (), show_actions=False)
        if action not in ("add", "set", "remove"):
            return self._project_actions_picker(container, board)
        if action == "add" and action not in rights and "set" in rights:
            self.set_notice("add is implied by set; turn set off first")
            return self._project_actions_picker(container, board)
        if action not in rights and not self._publish_widening_permitted(container, "issues"):
            self.set_notice("Adding project rights needs issue publish permission")
            return self._project_actions_picker(container, board)
        rights.symmetric_difference_update({action})
        return self._set_project_actions(container, board, tuple(sorted(rights)), show_actions=True)

    def _set_project_actions(
        self, container: str, board: str, actions: tuple[str, ...], *, show_actions: bool
    ) -> Picker | None:
        found = self._listed_container(container)
        repo = self.repo_for(container, "container")
        if found is None or repo is None or found[1].grant is None:
            self.set_notice(f"'{container}' is gone")
            return None
        grant = found[1].grant
        argv = dact.orchestrate_grant_argv(container, publish_project=(board, actions))
        projects = dict(grant.publish_projects)
        if actions:
            projects[board] = actions
        else:
            projects.pop(board, None)
        patched = replace(grant, publish_projects=tuple(sorted(projects.items())))
        return self._grant_edit(
            container,
            repo,
            argv,
            apply=lambda: self._patch_grant(container, patched),
            then=lambda: (
                self._project_actions_picker(container, board)
                if show_actions and actions
                else self._publish_projects_picker(container)
            ),
        )

    def _publish_issues_picker(self, container: str, start_index: int = 0) -> Picker | None:
        found = self._listed_container(container)
        if found is None or found[1].grant is None or not self._orchestration_editable(found[1]):
            self.set_notice("Orchestration is not available for this container")
            return None
        info = found[1]
        granted = found[1].grant.publish_issues
        widen = self._publish_widening_permitted(container, "issues")
        entries: list[PickerEntry] = []
        for kind in _PUBLISH_ISSUE_KINDS:
            if kind not in granted and not widen:
                continue
            state = "on" if kind in granted else "off"
            if kind == "assign_self" and kind not in granted and "assign" in granted:
                state = "on (via assign)"
            entries.append(PickerEntry(f"{kind}: {state}", f"issue:{kind}"))
        return Picker(
            "container-orchestration-publish-issues",
            f"Issue actions '{info.display_name}' may publish",
            tuple(entries),
            target=container,
            back=self.open_orchestration(container),
            start_index=start_index,
        )

    def _toggle_publish_issue(self, container: str, value: str) -> Picker | None:
        found = self._listed_container(container)
        repo = self.repo_for(container, "container")
        if found is None or repo is None or found[1].grant is None:
            self.set_notice(f"'{container}' is gone")
            return None
        grant = found[1].grant
        kind = value.removeprefix("issue:")
        current = set(grant.publish_issues)
        if kind == "assign_self" and kind not in current and "assign" in current:
            self.set_notice("assign_self is implied by assign; turn assign off first")
            self.overlay = self._publish_issues_picker(
                container, start_index=_PUBLISH_ISSUE_KINDS.index(kind)
            )
            return self.overlay if isinstance(self.overlay, Picker) else None
        new = tuple(sorted(current - {kind} if kind in current else current | {kind}))
        argv = dact.orchestrate_grant_argv(container, publish_issues=new)

        def issues_picker() -> Picker | None:
            before = self._publish_issues_picker(container)
            index = (
                next((i for i, e in enumerate(before.entries) if e.value == value), 0)
                if before
                else 0
            )
            self.overlay = self._publish_issues_picker(container, start_index=index)
            return self.overlay if isinstance(self.overlay, Picker) else None

        return self._grant_edit(
            container,
            repo,
            argv,
            apply=lambda: self._patch_grant(container, replace(grant, publish_issues=new)),
            then=issues_picker,
        )

    def _orchestration_editable(self, info: ContainerInfo) -> bool:
        """Whether the menu applies to ``info`` and `orchestrate grant` may run for it."""
        return dact.orchestration_offered(
            info, self.ssh_policy, transport=self.transport
        ) and dact.orchestration_grant_permitted(info, self.ssh_policy, transport=self.transport)

    def _orchestration_prompt(
        self, container: str, info: ContainerInfo, value: str
    ) -> TextPrompt | None:
        grant = info.grant
        if grant is None:
            self.set_notice("Orchestration is not granted for this container")
            return None
        if value == "limit":
            return TextPrompt(
                "container-orchestration-limit",
                f"Orchestration for '{info.display_name}'",
                "Children limit (1-64)",
                initial=str(grant.limit),
                target=container,
            )
        if value == "publish-rate":
            return TextPrompt(
                "container-orchestration-publish-rate",
                f"Orchestration for '{info.display_name}'",
                "Publish actions per hour (1-500)",
                initial=str(grant.publish_rate),
                target=container,
                back=self.open_orchestration(container),
            )
        if value == "publish-foreign":
            initial = ""
            if grant.publish_foreign_repos:
                initial = (
                    f"{', '.join(grant.publish_foreign_repos)}: "
                    f"{', '.join(grant.publish_foreign_actions)}"
                )
            return TextPrompt(
                "container-orchestration-publish-foreign",
                f"Orchestration for '{info.display_name}'",
                "Foreign issue rights (owner/name, …: kind, …; * for any repo; empty clears)",
                initial=initial,
                target=container,
                back=self.open_orchestration(container),
            )
        return TextPrompt(
            "container-orchestration-egress",
            f"Orchestration for '{info.display_name}'",
            "Egress hosts for children (comma or space separated; empty clears)",
            initial=", ".join(grant.egress),
            target=container,
        )

    def _orchestration_choice(self, container: str, value: str) -> Picker | None:
        """Run one grant edit chosen in the picker, then reopen the picker."""
        found = self._listed_container(container)
        repo = self.repo_for(container, "container")
        if found is None or repo is None or found[1].grant is None:
            self.set_notice(f"'{container}' is gone")
            return None
        info = found[1]
        grant = info.grant
        assert grant is not None
        argv: list[str] | None = None
        new_mounts: tuple[str, ...] = ()
        if value.startswith("op:"):
            op = value[len("op:") :]
            argv = (
                dact.orchestrate_grant_argv(container, deny=(op,))
                if op in grant.operations
                else dact.orchestrate_grant_argv(container, allow=(op,))
            )
        elif value == "loose":
            argv = dact.orchestrate_grant_argv(container, loose=not grant.loose)
        elif value.startswith("mount:"):
            kind = value[len("mount:") :]
            current = list(grant.mounts)
            new = [m for m in current if m != kind] if kind in current else [*current, kind]
            new_mounts = tuple(new)
            argv = dact.orchestrate_grant_argv(container, mounts=new_mounts)
        elif value == "publish:prs":
            argv = dact.orchestrate_grant_argv(container, publish_prs=not grant.publish_prs)
        elif value == "publish:pr-reviews":
            argv = dact.orchestrate_grant_argv(
                container, publish_pr_reviews=not grant.publish_pr_reviews
            )
        elif value == "publish:pr-comment-edits":
            argv = dact.orchestrate_grant_argv(
                container, publish_pr_comment_edits=not grant.publish_pr_comment_edits
            )
        patched = replace(grant)
        if value.startswith("op:"):
            op = value[len("op:") :]
            ops = tuple(o for o in grant.operations if o != op)
            patched = replace(grant, operations=ops if op in grant.operations else (*ops, op))
        elif value == "loose":
            patched = replace(grant, loose=not grant.loose)
        elif value.startswith("mount:"):
            patched = replace(grant, mounts=new_mounts)
        elif value == "publish:prs":
            patched = replace(grant, publish_prs=not grant.publish_prs)
        elif value == "publish:pr-reviews":
            reviews = not grant.publish_pr_reviews
            patched = replace(
                grant,
                publish_pr_reviews=reviews,
                publish_pr_comment_edits=grant.publish_pr_comment_edits and reviews,
            )
        elif value == "publish:pr-comment-edits":
            patched = replace(grant, publish_pr_comment_edits=not grant.publish_pr_comment_edits)
        if argv is None:
            return self._close_after_failure()
        return self._grant_edit(
            container,
            repo,
            argv,
            apply=lambda: self._patch_grant(container, patched),
            then=lambda: self._reopen_orchestration(container, value),
        )

    def _reopen_orchestration(self, container: str, value: str) -> Picker | None:
        """Show the picker again with the cursor on the entry just edited."""
        before = self.open_orchestration(container)
        index = (
            next((i for i, e in enumerate(before.entries) if e.value == value), 0) if before else 0
        )
        self.overlay = self.open_orchestration(container, start_index=index)
        return self.overlay if isinstance(self.overlay, Picker) else None

    def _save_orchestration_profile(
        self, container: str, name: str, *, force: bool = False
    ) -> Picker | None:
        repo = self.repo_for(container, "container")
        found = self._listed_container(container)
        if repo is None or found is None or found[1].grant is None:
            self.set_notice("Orchestration is not available for this container")
            return None
        argv = dact.orchestrate_profile_save_argv(container, name, force=force)
        if not permitted(argv, self.ssh_policy, transport=self.transport):
            self.set_notice("Orchestration is not available for this container")
            return None
        return self._grant_edit(
            container,
            repo,
            argv,
            then=lambda: self._reopen_orchestration(container, "save-profile"),
        )

    def _submit_orchestration_text(self, prompt: TextPrompt, answer: str) -> Picker | None:
        container = prompt.target
        repo = self.repo_for(container, "container")
        found = self._listed_container(container)
        if repo is None or found is None:
            self.set_notice(f"'{container}' is gone")
            return None
        grant = found[1].grant
        if grant is None:
            self.set_notice("Orchestration is not available for this container")
            return None
        if prompt.purpose == "container-orchestration-save-profile":
            from jailbee.config.models_orchestration import PROFILE_NAME_RE

            if not PROFILE_NAME_RE.fullmatch(answer):
                self.set_notice(
                    f"invalid profile name '{answer}': use lowercase letters, digits and dashes, "
                    "starting with a letter"
                )
                return self._reopen_orchestration(container, "save-profile")
            if answer in found[0].orchestration_profiles:
                return Picker(
                    "container-orchestration-overwrite-profile",
                    f"Replace profile '{answer}'?",
                    (
                        PickerEntry("No", "no", "n"),
                        PickerEntry("Yes, replace", f"yes:{answer}", "y"),
                    ),
                    target=container,
                    back=self.open_orchestration(container),
                )
            return self._save_orchestration_profile(container, answer)
        if not self._orchestration_editable(found[1]):
            self.set_notice("Orchestration is not available for this container")
            return None
        if prompt.purpose == "container-orchestration-project-add":
            from jailbee.issue_manifest import valid_project

            if not valid_project(answer):
                self.set_notice("Project must be a valid owner/number")
                return self._publish_projects_picker(container)
            answer = answer.casefold()
            if answer in dict(grant.publish_projects):
                self.set_notice("Project board is already granted")
                return self._publish_projects_picker(container)
            if not self._publish_widening_permitted(container, "issues"):
                self.set_notice("Adding project rights needs issue publish permission")
                return self._publish_projects_picker(container)
            return self._set_project_actions(container, answer, ("set",), show_actions=False)
        if prompt.purpose == "container-orchestration-limit":
            limit = int(answer)
            argv = dact.orchestrate_grant_argv(container, children=limit)
            patched = replace(grant, limit=limit)
            value = "limit"
        elif prompt.purpose == "container-orchestration-publish-rate":
            rate = int(answer)
            if rate > grant.publish_rate and not self._publish_rate_raise_permitted(
                container, grant
            ):
                self.set_notice(
                    "Raising the publish rate needs manual publish permission in this session"
                )
                return self._reopen_orchestration(container, "publish-rate")
            argv = dact.orchestrate_grant_argv(container, publish_rate=rate)
            patched = replace(grant, publish_rate=rate)
            value = "publish-rate"
        elif prompt.purpose == "container-orchestration-publish-foreign":
            try:
                repos, kinds = dact.parse_foreign_issue_answer(answer)
            except ValueError as e:
                self.set_notice(str(e))
                return self._reopen_orchestration(container, "publish-foreign")
            argv = dact.orchestrate_grant_argv(container, publish_foreign=(repos, kinds))
            patched = replace(grant, publish_foreign_repos=repos, publish_foreign_actions=kinds)
            value = "publish-foreign"
        else:
            hosts = tuple(answer.replace(",", " ").split())
            argv = dact.orchestrate_grant_argv(container, egress=hosts)
            patched = replace(grant, egress=hosts)
            value = "egress"
        return self._grant_edit(
            container,
            repo,
            argv,
            apply=lambda: self._patch_grant(container, patched),
            then=lambda: self._reopen_orchestration(container, value),
        )

    def run_grant_cli(
        self, repo: RepoTarget, argv: list[str], target: str, done: Callable[[bool], None]
    ) -> None:
        """Run one `orchestrate` command as a dashboard action; ``done(ok)`` when it ends.

        Through the state service's runner, not `run_quiet_cli`: the change is a
        queue entry every dashboard (terminal or web) sees, with its notice.
        ``done`` may run before this returns (a refusal, or a synchronous runner).
        """
        full = dact.addressed(argv, repo.flags(), transport=self.transport)
        try:
            check_dashboard_command(full, self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc), seconds=FAILURE_NOTICE_SECONDS)
            done(False)
            return
        self.run_action(
            repo,
            full,
            style="plain",
            label=dact.command_label(argv),
            then=lambda rc: done(rc == 0),
            target=target,
        )

    def _showing_orchestration(self, container: str) -> bool:
        overlay = self.overlay
        return (
            isinstance(overlay, (Picker, TextPrompt))
            and overlay.purpose.startswith("container-orchestration")
            and overlay.target == container
        )

    def _grant_edit(
        self,
        container: str,
        repo: RepoTarget,
        argv: list[str],
        *,
        then: Callable[[], Picker | None],
        apply: Callable[[], None] | None = None,
        on_failure: Callable[[], Picker | None] | None = None,
    ) -> Picker | None:
        """Run one grant command; on success ``apply`` it and show ``then()``.

        Returns the overlay to show now. While the command runs that is
        ``then()`` on the unchanged grant; when it finishes later, the result
        replaces the overlay only if the user is still in this container's
        Orchestration menu. ``apply`` (patching the shown grant) always runs on
        success. A failure closes the menu (``on_failure`` overrides), so its
        notice is readable.
        """
        if container in self._grant_running:
            self.set_notice(f"A grant change for '{container}' is still running")
            return then()
        if container in self._grant_awaiting:
            self.set_notice(f"The new grant for '{container}' has not reached the dashboard yet")
            return then()
        settled: list[Picker | None] = []
        inline = True

        def done(ok: bool) -> None:
            self._grant_running.discard(container)
            if ok and apply is not None:
                apply()
            if not inline and not self._showing_orchestration(container):
                return
            if ok:
                following = then()
            elif on_failure is not None:
                following = on_failure()
            else:
                following = self._close_after_failure()
            if inline:
                settled.append(following)
            else:
                self.overlay = following

        self._grant_running.add(container)
        self.run_grant_cli(repo, argv, container, done)
        inline = False
        if settled:
            return settled[0]
        return then()

    def _close_after_failure(self) -> Picker | None:
        """Close the overlay so the failure notice is readable (a reopened picker would hide it)."""
        self.overlay = None
        return None

    def _patch_grant(self, container: str, grant: GrantView | None) -> None:
        """Show ``grant`` (None: revoked) for ``container`` until the snapshot has caught up.

        ``run_quiet_cli`` only asks for a refresh; the snapshot that answers it
        arrives later, so without this the reopened picker (and the next edit,
        which computes from the grant) would use the pre-edit grant. The patch
        is dropped once the snapshot's grant equals the patched one (the real
        state has arrived), or after a timeout. A snapshot that is neither the
        old grant nor the patch (a gather racing a later edit) keeps it.
        """
        self._grant_patches[container] = _GrantPatch(
            _normalised(grant), time.monotonic() + GRANT_PATCH_SECONDS
        )
        # the lists already hold earlier patches, so no snapshot comparison here; every
        # list a rebuild starts from changes too (_recompute_shown re-sorts `presented`)
        patched = self._grant_patches[container].grant
        self.presented = _with_grant(self.presented, container, patched)
        self.all_groups = _with_grant(self.all_groups, container, patched)
        self.groups = _with_grant(self.groups, container, patched)

    def _apply_grant_patches(self) -> None:
        """Overlay the held patches on the freshly gathered ``self.presented`` (tick only)."""
        now = time.monotonic()
        listed_grants = {c.name: c.grant for g in self.presented for c in g.containers}
        self._gathered_grants = {name: _normalised(g) for name, g in listed_grants.items()}
        self._grant_awaiting = {
            name: (stale, expires)
            for name, (stale, expires) in self._grant_awaiting.items()
            if name in listed_grants and self._gathered_grants[name] in stale and now < expires
        }
        self._grant_pending = {
            name: expires
            for name, expires in self._grant_pending.items()
            if name in listed_grants and listed_grants[name] is None and now < expires
        }
        if not self._grant_patches:
            return
        for group in self.presented:
            for info in group.containers:
                held = self._grant_patches.get(info.name)
                if held is not None and (
                    _normalised(info.grant) == held.grant or now >= held.expires
                ):
                    del self._grant_patches[info.name]
        # prune against the unfiltered list: a filtered-out container keeps its patch
        listed = {c.name for g in self.presented for c in g.containers}
        self._grant_patches = {n: h for n, h in self._grant_patches.items() if n in listed}
        for name, held in self._grant_patches.items():
            self.presented = _with_grant(self.presented, name, held.grant)

    def _refresh_orchestration_picker(self) -> None:
        """Rebuild an open Orchestration picker from the new snapshot, keeping its cursor."""
        overlay = self.overlay
        if isinstance(overlay, Picker) and overlay.purpose == "container-orchestration":
            fresh = self.open_orchestration(overlay.target, start_index=overlay.start_index)
            self.overlay = (
                replace(overlay, entries=fresh.entries, detail=fresh.detail)
                if isinstance(overlay, MenuPicker) and fresh is not None
                else fresh
            )

    def open_memory_picker(self, container: str) -> Picker | None:
        """Offer the same memory choices as the CLI, using the current host snapshot."""
        if self.dispatchable(container, "mem") is None:
            return None
        found = self._listed_container(container)
        if found is None:
            self.set_notice(f"'{container}' is gone")
            return None
        from jailbee.memory_limit import size_options

        group, info = found
        options = size_options(
            current=info.memory_limit,
            override=info.memory_override,
            default=group.memory_default,
            host_total=self.system.memory.total if self.system and self.system.memory else None,
        )
        return Picker(
            "container-memory",
            f"Memory for '{info.display_name}'",
            tuple(
                PickerEntry(row.label + (" *" if row.current else ""), row.value) for row in options
            ),
            target=container,
        )

    def change_memory(
        self, container: str, size: str, *, force: bool = False, confirmed_target: str | None = None
    ) -> Picker | None:
        """Re-resolve the target and require consent before a potentially unsafe cap."""
        repo = self.dispatchable(container, "mem")
        found = self._listed_container(container)
        if repo is None or found is None:
            return None
        from jailbee.incus import IncusError
        from jailbee.memory_limit import (
            DEFAULT_WORD,
            below_usage,
            inherited_limit,
            same_size,
            validate_size,
        )

        _, info = found
        try:
            target = inherited_limit(self.incus, container) if size == DEFAULT_WORD else size
        except (IncusError, ValueError) as exc:
            self.set_notice(str(exc))
            return None
        if target is None:
            self.set_notice(
                "Cannot clear memory override without an inherited cap; run `jb apply` first."
            )
            return None
        if confirmed_target is not None and not same_size(target, confirmed_target):
            self.set_notice("Memory target changed; select it again.")
            return None
        if error := validate_size(target):
            self.set_notice(error)
            return None
        if not force and below_usage(target, info.memory_usage):
            return Picker(
                "container-memory-confirm",
                f"Set memory to {target}?",
                (PickerEntry("No", "no", "n"), PickerEntry("Yes", "yes", "y")),
                target=container,
                carry=(size, target),
                detail=(
                    "The limit is below current usage; the kernel will reclaim memory",
                    "and may OOM-kill processes.",
                ),
            )
        argv = dact.mem_argv(container, size, force=force)
        if confirmed_target is not None:
            # The CLI rechecks after this action-time read, before granting force.
            argv[1:1] = ["--confirmed-target", confirmed_target]
        self.run_quiet_cli(repo, argv)
        return None

    def open_retarget(self, container: str) -> TextPrompt | None:
        """Ask for the new base inline; the CLI's own picker would blank the screen."""
        if self.dispatchable(container, "git retarget") is None:
            return None
        group = _find_group(self.groups, container)
        info = (
            next((c for c in group.containers if c.name == container), None)
            if group is not None
            else None
        )
        if group is None or info is None:
            self.set_notice(f"'{container}' is gone")
            return None
        current = info.base_branch
        return TextPrompt(
            "container-retarget",
            f"Retarget '{info.display_name}' (base: {current or 'unset'})",
            "Base branch",
            target=container,
            suggestions=host_branches(group.repo_root, exclude=current),
            require_suggestion=True,
        )

    def open_fork(self, container: str) -> TextPrompt | None:
        """Ask for the fork's name inline; the CLI would ask on a blanked screen."""
        if self.dispatchable(container, "fork") is None:
            return None
        found = self._listed_container(container)
        shown = found[1].display_name if found is not None else container
        return TextPrompt(
            "container-fork",
            f"Fork '{shown}'",
            "New container name",
            target=container,
        )

    def open_rename(self, container: str) -> TextPrompt | None:
        """Ask for the alias, starting on the current one; empty clears it."""
        if self.dispatchable(container, "rename") is None:
            return None
        group = _find_group(self.groups, container)
        info = (
            next((c for c in group.containers if c.name == container), None)
            if group is not None
            else None
        )
        if info is None:
            self.set_notice(f"'{container}' is gone")
            return None
        return TextPrompt(
            "container-rename",
            f"Rename '{info.display_name}' (Ctrl-R clears the name)",
            "Alias",
            # The short name, not empty: a new name is usually built on it.
            initial=info.alias or info.display_name,
            target=container,
        )

    def open_mount_picker(self, container: str) -> Picker | None:
        """Every optional mount of the container, attached or not, or a notice."""
        group = _find_group(self.groups, container)
        info = (
            next((c for c in group.containers if c.name == container), None)
            if group is not None
            else None
        )
        if group is None or info is None:
            self.set_notice(f"'{container}' is gone")
            return None
        entries = dact.mount_entries(
            info,
            group.optional_mounts,
            self.ssh_policy,
            transport=self.transport,
            remote_mountable=group.remote_mountable,
        )
        if not entries:
            self.set_notice("No optional mount to add or remove")
            return None
        return dact.mounts_picker(container, entries)

    def _service_ls(self, container: str) -> Callable[[], tuple[dact.ServiceRow, ...] | str] | None:
        """The blocking `service ls` of ``container``, ready to run on any thread.

        Resolved here, on the UI thread (a notice and None when the container
        is gone); the returned call touches no session state and gives the rows,
        or the failure as a string.
        """
        repo = self.repo_for(container, "container")
        found = self._listed_container(container)
        if repo is None or found is None or found[1].state != "Running":
            self.set_notice(f"'{container}' is gone or not running")
            return None
        argv = dact.addressed(
            dact.service_ls_argv(container), repo.flags(), transport=self.transport
        )
        policy, transport, cwd = self.ssh_policy, self.transport, repo.cwd()

        def ls() -> tuple[dact.ServiceRow, ...] | str:
            try:
                check_dashboard_command(argv, policy, transport=transport)
                result = da.run_cli_quiet(argv, cwd=cwd)
                if not result.ok:
                    raise ValueError(result.message)
                return dact.parse_service_rows(result.stdout)
            except Exception as exc:  # a job thread must never die with its busy mark set
                return str(exc)

        return ls

    def open_services(self, container: str) -> Picker | None:
        ls = self._service_ls(container)
        if ls is None:
            return None
        rows = ls()
        if isinstance(rows, str):
            self.set_notice(f"could not list services: {rows}", seconds=FAILURE_NOTICE_SECONDS)
            return None
        if not rows:
            self.set_notice(f"No services in '{container}'")
            return None
        self._services_generation[container] = self._services_generation.get(container, 0) + 1
        return dact.services_picker(container, rows)

    def _services_overlay(self, container: str) -> tuple[Picker, Picker] | None:
        """The open overlay and the service list it shows, if they are container's."""
        overlay = self.overlay
        if not isinstance(overlay, Picker) or overlay.target != container:
            return None
        shown = overlay.back if overlay.purpose == "container-service-action" else overlay
        if not isinstance(shown, Picker) or shown.purpose != "container-services":
            return None
        return overlay, shown

    def _refresh_services(self, container: str) -> None:
        """Re-list ``container``'s services into an open service picker, if one is showing.

        Runs when a service operation ends. The cursor stays on the same row;
        an action picker keeps its place and gets the fresh list as its back.
        `service ls` can take up to 60 s, so it runs on a job thread; actions
        ending while one is in flight only queue a single further re-list.
        """
        if self._services_overlay(container) is None:
            return
        key = f"services:{container}"
        if self.jobs.busy(key):
            self._services_relist_queued.add(container)
            return
        ls = self._service_ls(container)
        if ls is None:
            return
        generation = self._services_generation.get(container, 0)
        self.jobs.call(
            key,
            "refreshing services…",
            ls,
            lambda rows: self._apply_refreshed_services(container, rows, generation),
        )

    def _apply_refreshed_services(
        self, container: str, rows: tuple[dact.ServiceRow, ...] | str, generation: int
    ) -> None:
        queued = container in self._services_relist_queued
        self._services_relist_queued.discard(container)
        # The user may have moved on while the listing ran: look again now.
        current = self._services_overlay(container)
        if generation != self._services_generation.get(container, 0):
            current = None  # a fresher list was opened meanwhile; this one is older
        if current is not None and isinstance(rows, str):
            if not queued:  # a queued re-run reports its own outcome
                self.set_notice(f"could not list services: {rows}", seconds=FAILURE_NOTICE_SECONDS)
        elif current is not None and not isinstance(rows, str) and rows:
            overlay, shown = current
            fresh = dact.services_picker(container, rows)
            start = max(0, min(shown.start_index, len(fresh.entries) - 1))
            fresh = (
                replace(shown, entries=fresh.entries, carry=fresh.carry, start_index=start)
                if isinstance(shown, MenuPicker)
                else replace(fresh, start_index=start)
            )
            if shown is overlay:
                self.overlay = fresh
            else:
                self.overlay = replace(overlay, back=fresh)
        if queued:
            self._refresh_services(container)

    def open_autostart_rerun(self, container: str) -> Picker | None:
        """Capture the public listing; no worker or config probes in the frontend."""
        repo = self.repo_for(container, "container")
        if repo is None:
            self.set_notice(f"'{container}' is gone")
            return None
        argv = dact.addressed(
            dact.autostart_list_argv(container), repo.flags(), transport=self.transport
        )
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
            result = da.run_cli_quiet(argv, cwd=repo.cwd())
            if not result.ok:
                raise dact.RerunLoadError(result.message)
            picker = dact.rerun_picker(container, dact.parse_rerun_rows(result.stdout))
        except (RouteError, dact.RerunLoadError) as exc:
            self.set_notice(f"could not list autostart: {exc}", seconds=FAILURE_NOTICE_SECONDS)
            return None
        choices = [
            (entry, command)
            for entry, command in zip(picker.entries, picker.carry, strict=True)
            if permitted(json.loads(command), self.ssh_policy, transport=self.transport)
        ]
        if not choices:
            self.set_notice(f"No re-runnable autostart steps of '{container}' are permitted")
            return None
        return replace(
            picker, entries=tuple(e for e, _ in choices), carry=tuple(c for _, c in choices)
        )

    def open_snapshots(self, container: str) -> Picker | None:
        """List the container's snapshots quietly and offer them, or notice why not.

        Each entry is gated on its own argv: over SSH an allowlist may
        permit the listing and not the create.
        """
        repo = self.repo_for(container, "container")
        if repo is None:
            self.set_notice(f"'{container}' is gone")
            return None
        argv = dact.addressed(
            dact.snapshot_ls_argv(container), repo.flags(), transport=self.transport
        )
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
            result = da.run_cli_quiet(argv, cwd=repo.cwd())
            if not result.ok:
                raise dact.SnapshotLoadError(result.message)
            rows = dact.parse_snapshot_rows(result.stdout)
        except (RouteError, dact.SnapshotLoadError) as exc:
            self.set_notice(f"could not list snapshots: {exc}", seconds=FAILURE_NOTICE_SECONDS)
            return None
        picker = dact.snapshot_picker(
            container,
            rows,
            can_create=permitted(
                dact.snapshot_create_argv(container, None),
                self.ssh_policy,
                transport=self.transport,
            ),
        )
        if not picker.entries:
            self.set_notice(f"No snapshots of '{container}'")
            return None
        return picker

    def open_outbox(self, container: str) -> OutboxState | None:
        """The Outbox box of ``container``, listing in the background, or None after a notice.

        The box opens at once and fills when `outbox ls` returns. An
        unavailable container still opens: `outbox ls` exits 2 for it but
        prints the listing, whose header row says why, and the box offers
        nothing that changes it. A listing the session may not run is a
        notice; one that fails to read is the box's status line.
        """
        repo = self.repo_for(container, "container")
        if repo is None:
            self.set_notice(f"'{container}' is gone")
            return None
        group = _find_group(self.groups, container)
        runner = SessionOutboxRunner(self, container)
        refusal = runner.refusal(dob.outbox_ls_argv(container))
        if refusal is not None:
            self.set_notice(f"could not list the outbox: {refusal}", seconds=FAILURE_NOTICE_SECONDS)
            return None
        active = self._outbox_running.get(container)
        if active is not None and active.state.busy is not None:
            self._remember_outbox_marks()
            self.outbox = active
            return active.state
        controller = OutboxController(
            runner,
            title=container,
            container=container,
            prefix=group.prefix if group is not None else "",
            standalone=False,
            on_change=lambda _state: None,  # nothing is on screen yet
            run_publish=runner.publish,
        )
        prefix = group.prefix if group is not None else ""

        def read() -> tuple[dob.SentItem, ...]:
            # Read on demand (the snapshot only counts), each time from the current
            # container: its incarnation uuid, as the gatherer keys it.
            info = next((c for g in self.groups for c in g.containers if c.name == container), None)
            uuid = info.uuid if info is not None else None
            return dob.read_sent(prefix, instance=container, uuid=uuid, scope=self.scope)

        controller.sent_loader = read
        controller.load_sent()
        controller.on_change = self._outbox_listener(controller)
        self._remember_outbox_marks()
        saved = self._outbox_marks.get(container)
        if saved is not None and saved[0]:
            controller.restore_marks(*saved)
        self.outbox = controller
        controller.load_later()
        return controller.state

    def _remember_outbox_marks(self) -> None:
        """Keep the marks of the box being replaced or closed, for its container's next box."""
        old = self.outbox
        if old is not None and old.container is not None and not old.sent_only:
            self._outbox_marks[old.container] = (old.state.marks, old.revisions())
        # A destroyed container's marks go with it.
        # (An empty listing is "not loaded yet", not "everything destroyed".)
        # Judged against every repo, hidden ones included: hiding a repo is not destroying it.
        if self.all_groups:
            live = {c.name for g in self.all_groups for c in g.containers}
            for name in [n for n in self._outbox_marks if n not in live]:
                del self._outbox_marks[name]

    def open_sent(self, prefix: str) -> OutboxState | None:
        """The repo's Sent timeline (all containers, destroyed ones too); None after a notice."""
        group = target_group(self.groups, prefix, "repo")
        if group is None:
            self.set_notice(f"'{prefix}' is gone")
            return None

        def read() -> tuple[dob.SentItem, ...]:
            # The containers that exist now, re-read with the rows (`r` follows a recreate).
            now = target_group(self.groups, prefix, "repo")
            live = {c.name: c.uuid for c in (now.containers if now is not None else ())}
            return dob.read_sent(prefix, live=live, scope=self.scope)

        controller = OutboxController(
            SessionOutboxRunner(self, ""),
            title=prefix,
            container=None,
            prefix=prefix,
            standalone=False,
            on_change=lambda _state: None,  # nothing is on screen yet
            sent_loader=read,
            sent_only=True,
        )
        controller.load_sent()
        controller.on_change = self._outbox_listener(controller)
        self._remember_outbox_marks()
        self.outbox = controller
        return controller.state

    def open_sent_url(self, row: dob.RowKey | None) -> None:
        """`o` on a Sent row: the browser on a local desktop, else the URL as a notice."""
        state = self.overlay
        item = dob.find_sent(state, row) if isinstance(state, OutboxState) else None
        if item is None:
            return
        url = item.row.url
        if not url:
            self.set_notice("This record has no URL")
            return
        local = self.transport == "none" and bool(
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        )
        if local and self.url_opener is not None:
            self.url_opener(url)
            self.set_notice(f"Opening {url}")
        else:
            self.set_notice(url, seconds=FAILURE_NOTICE_SECONDS)

    def _outbox_listener(self, controller: OutboxController) -> Callable[[OutboxState], None]:
        """``controller``'s `on_change`: the box while it is open, else a notice."""
        seen = [controller.state.status]

        def changed(state: OutboxState) -> None:
            previous, seen[0] = seen[0], state.status
            self._outbox_changed(controller, state, previous)

        controller.shown = lambda: self._outbox_shown(controller, controller.state)
        return changed

    def _outbox_changed(
        self, controller: OutboxController, state: OutboxState, previous: tuple[str, ...]
    ) -> None:
        """Show ``state`` in the open box; a result for a closed box becomes a notice.

        A job (a plan, a publish, a clear) can finish after its box was closed
        or replaced by a new one for the same container: its outcome must
        neither reopen the box nor overwrite the new one's state.
        """
        if controller.container is not None and not controller.sent_only:
            if controller.mutation_running:
                self._outbox_running[controller.container] = controller
            elif self._outbox_running.get(controller.container) is controller:
                del self._outbox_running[controller.container]
        if self._outbox_shown(controller, state):
            self.overlay = state
        elif controller is self.outbox and overlay_key(self.queue_parent) == overlay_key(state):
            self.queue_parent = state
        elif state.status and state.status != previous:
            self.set_notice(state.status[-1], seconds=FAILURE_NOTICE_SECONDS)

    def _outbox_shown(self, controller: OutboxController, state: OutboxState) -> bool:
        """Whether the open box is ``controller``'s (showing ``state``)."""
        return controller is self.outbox and overlay_key(self.overlay) == overlay_key(state)

    def outbox_intent(
        self, name: OutboxIntent, row: dob.RowKey | None, value: str | None = None
    ) -> None:
        """A key or click in the Outbox box; Esc with no question goes back to the menu."""
        state, controller = self.overlay, self.outbox
        if not isinstance(state, OutboxState) or controller is None:
            return
        if name == "cancel" and state.question is None:
            self.overlay_cancel()
            return
        if name == "open":
            self.open_sent_url(row)
            return
        controller.intent(name, row, value)

    def submit_snapshot_picker(self, picker: Picker, entry: PickerEntry) -> Overlay | None:
        """The `container-snapshot*` steps. Every change runs in the terminal.

        Not quietly: `run_cli_quiet` kills its child after 60 s, and an
        `incus snapshot` of a large container can outlast that.
        """
        container = picker.target
        if picker.purpose == "container-snapshots":
            if entry.value == dact.CREATE_TIMESTAMP:
                self.run_dashboard_command(
                    container, "container", dact.snapshot_create_argv(container, None)
                )
                return None
            if entry.value == dact.CREATE_NAMED:
                prompt = dact.snapshot_tag_prompt(container)
                if isinstance(picker, MenuPicker):
                    prompt = replace(
                        prompt, back=replace(picker, start_index=picker.entries.index(entry))
                    )
                return prompt
            tag = dact.snapshot_tag(entry.value)
            if tag is None:
                return None
            # Each verb is gated on its own argv: over SSH an allowlist
            # may permit a restore and not a delete, or the reverse.
            actions = dact.snapshot_action_picker(
                container,
                tag,
                can_restore=permitted(
                    dact.snapshot_restore_argv(container, tag),
                    self.ssh_policy,
                    transport=self.transport,
                ),
                can_delete=permitted(
                    dact.snapshot_delete_argv(container, tag),
                    self.ssh_policy,
                    transport=self.transport,
                ),
            )
            if not actions.entries:
                self.set_notice(f"No change to snapshot {tag} is permitted here")
                return None
            if isinstance(picker, MenuPicker):
                actions = replace(
                    actions, back=replace(picker, start_index=picker.entries.index(entry))
                )
            return actions
        if picker.purpose == "container-snapshot-action":
            if entry.value not in (dact.RESTORE, dact.DELETE):
                return None
            confirm = dact.snapshot_confirm_picker(container, entry.value, picker.carry[0])
            return replace(confirm, back=picker) if isinstance(picker.back, MenuPicker) else confirm
        if picker.purpose == "container-snapshot-confirm":
            if entry.value != "yes":
                self.set_notice("Cancelled")
                return None
            action, tag = picker.carry
            if action == dact.RESTORE:
                build = dact.snapshot_restore_argv
            elif action == dact.DELETE:
                build = dact.snapshot_delete_argv
            else:
                return None  # never default to a destructive verb
            # Foreground, like the create: an incus restore can outlast
            # the 60 s cutoff of the quiet runner.
            self.run_dashboard_command(container, "container", build(container, tag))
            return None
        return None

    def repo_for(
        self, target: str, kind: Literal["repo", "container"] = "repo"
    ) -> RepoTarget | None:
        """The listed repo of a prefix, or of a container name with ``kind``."""
        group = target_group(self.groups, target, kind)
        return RepoTarget.of(group) if group is not None else None

    def run_quiet_cli(self, repo: RepoTarget, argv: list[str]) -> bool:
        """Run one short `jailbee` change off-screen (an account or a mount).

        The outcome is reported as a notice.

        Quiet rather than `foreground`: the command asks nothing, so
        handing it the terminal would only blank the dashboard. A
        refusal — typically an agent still running, which the CLI's
        own message answers with `--force` — stays up long enough to
        read. There is no automatic retry with `--force`.
        """
        full = dact.addressed(argv, repo.flags(), transport=self.transport)
        try:
            check_dashboard_command(full, self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc), seconds=FAILURE_NOTICE_SECONDS)
            return False
        result = da.run_cli_quiet(full, cwd=repo.cwd())
        self.set_notice(
            result.message,
            seconds=NOTICE_SECONDS if result.ok else FAILURE_NOTICE_SECONDS,
        )
        self.client.refresh()  # a group or mount change shows in the next gather
        return result.ok

    def load_listing(
        self, repo: RepoTarget, listing_argv: list[str], what: str
    ) -> tuple[da.AccountRow, ...] | None:
        """Rows of one `jailbee account … ls`, or None after noticing why not."""
        argv = [*listing_argv, *(repo.flags() if self.transport == "none" else [])]
        try:
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
            result = da.run_cli_quiet(argv, cwd=repo.cwd())
            if not result.ok:
                raise da.AccountLoadError(result.message)
            return da.parse_account_rows(result.stdout)
        except (RouteError, da.AccountLoadError) as exc:
            self.set_notice(f"could not list {what}: {exc}", seconds=FAILURE_NOTICE_SECONDS)
            return None

    def load_group_rows(self, repo: RepoTarget) -> tuple[da.AccountRow, ...] | None:
        """The host's credential groups, or None after noticing why not."""
        return self.load_listing(repo, da.group_ls_argv(), "credential groups")

    def group_picker(
        self,
        purpose: Literal["repo-group", "container-group"],
        target: str,
        rows: Sequence[da.AccountRow],
    ) -> Picker:
        """The groups to choose from, plus the choices that are not a group.

        Those are always offered, so a host with no group yet can
        still opt out or create the first one. A legacy group named
        like a reserved word (`none`) is left out: choosing it would
        send the very word that means "no group".
        """
        owner = "repo" if purpose == "repo-group" else "container"
        fallback = (
            PickerEntry("Use the host default", "__unset__")
            if purpose == "repo-group"
            else PickerEntry("Follow the repo's group", "__reset__")
        )
        entries = (
            *(
                PickerEntry(name, name)
                for name in da.group_names(rows)
                if name not in RESERVED_GROUP_NAMES
            ),
            PickerEntry(f"none (this {owner} keeps its own login)", "none"),
            fallback,
            PickerEntry("New group…", "__new__"),
        )
        return Picker(purpose, f"Credential group — {target}", entries, target=target)

    def autostart_choice_picker(self, target: str, carry: tuple[str, ...]) -> Picker | None:
        """Resolve the flow's owner without confusing a container with a repo prefix."""
        kind: Literal["repo", "container"] = "container" if carry[0] == "restart" else "repo"
        group = target_group(self.groups, target, kind)
        if group is None or RepoTarget.of(group) is None:
            self.set_notice(f"'{target}' is no longer listed")
            return None
        return Picker(
            "restart-autostart" if kind == "container" else "new-autostart",
            f"Autostart — {target}",
            dact.autostart_choice_entries(group),
            target=target,
            carry=carry,
        )

    def autostart_services_picker(
        self, choice: Picker, checked: tuple[str, ...] = (), *, start_index: int = 0
    ) -> Picker | None:
        group = target_group(
            self.groups, choice.target, prompt_target_kind(choice.purpose, choice.carry)
        )
        if group is None:
            self.set_notice(f"'{choice.target}' is gone")
            return None
        return Picker(
            "autostart-services",
            f"Custom services — {choice.target}",
            dact.autostart_service_entries(group, checked),
            target=choice.target,
            carry=(*choice.carry, *checked),
            back=choice,
            start_index=start_index,
        )

    def restart_with_available(self, target: str) -> bool:
        """Recheck the terminal-only action without widening shared restart eligibility."""
        if target in self.bulk_running():
            self.set_notice(f"'{target}' is busy")
            return False
        menu = open_menu(
            self.groups,
            target,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
        )
        if menu is None or not any(verb == "restart-with" for _, verb in menu.actions):
            self.set_notice(f"Action 'restart-with' is no longer available for '{target}'")
            return False
        return True

    def run_autostart_choice(
        self, picker: Picker, *, profile: str | None, services: Sequence[str] | None
    ) -> None:
        flow, first, second = picker.carry[:3]
        group = target_group(
            self.groups, picker.target, "container" if flow == "restart" else "repo"
        )
        if group is None:
            self.set_notice(f"'{picker.target}' is gone")
            return
        extra = dact.autostart_choice_args(
            group, profile=profile, services=services, creating=flow != "restart"
        )
        if flow == "restart":
            if self.restart_with_available(picker.target):
                self.run_bulk(BulkAction("restart", (picker.target,)), extra)
            return

        def build(repo: RepoTarget) -> list[str]:
            if flow == "pr":
                if self.transport != "none":
                    return ["jailbee", "new", "--background", "--pr", first, *extra]
                return new_pr_container_argv(repo, int(first), extra)
            if self.transport != "none":
                return ["jailbee", "new", "--background", *extra, "--", first, second]
            return new_container_argv(repo, first, second, extra)

        self.run_new_container(picker.target, f"PR #{first}" if flow == "pr" else first, build)

    def open_autostart_profile_picker(self, target: str) -> Picker | None:
        group = _find_group(self.groups, target)
        if group is None or not group.autostart_profiles:
            self.set_notice(f"'{target}' is no longer listed or has no autostart profiles")
            return None
        container = next((c for c in group.containers if c.name == target), None)
        if container is None:
            return None
        current = container.autostart_profile
        if current not in group.autostart_profiles:
            current = group.autostart_default_profile
        entries = tuple(
            PickerEntry(name + (" (current)" if name == current else ""), name)
            for name in group.autostart_profiles
        )
        return Picker(
            "container-autostart-profile", f"Autostart profile — {target}", entries, target=target
        )

    def open_group_picker(
        self, purpose: Literal["repo-group", "container-group"], target: str
    ) -> Picker | None:
        """List the groups for ``target``'s repo and offer them, or notice why not."""
        repo = self.repo_for(target, prompt_target_kind(purpose))
        if repo is None:
            self.set_notice(f"'{target}' is no longer listed")
            return None
        rows = self.load_group_rows(repo)
        return self.group_picker(purpose, target, rows) if rows is not None else None

    def change_group(self, overlay: TextPrompt | Picker, argv: list[str]) -> None:
        """Re-resolve the overlay's target (it may have vanished) and run one change."""
        target = overlay.target
        repo = self.repo_for(target, prompt_target_kind(overlay.purpose))
        if repo is None:
            self.set_notice(f"'{target}' is gone")
            return
        self.run_quiet_cli(repo, argv)

    def accounts_target(self) -> str | None:
        """The repo prefix the Accounts panel runs its `jailbee account …` in.

        The listing is host-wide, so any real repo would answer it; the
        selected row's repo is preferred because that is the config a
        user expects `--config` to name. Falls back to the first repo
        with a root, so `A` also works from an orphan row.
        """
        prefix = fold_target(self.groups, self.selected)
        if prefix is not None and self.repo_for(prefix) is not None:
            return prefix
        return next((g.prefix for g in self.groups if RepoTarget.of(g) is not None), None)

    def load_accounts(self, prefix: str) -> da.AccountsState | None:
        """The Accounts panel for ``prefix``'s repo."""
        repo = self.repo_for(prefix)
        if repo is None:
            self.set_notice(f"'{prefix}' is gone", seconds=FAILURE_NOTICE_SECONDS)
            return None
        rows = self.load_listing(repo, da.account_ls_argv(), "accounts")
        if rows is None:
            return None
        return da.AccountsState(rows, 0, prefix)

    def open_accounts(self) -> da.AccountsState | None:
        """Open the Accounts panel, or notice why not."""
        prefix = self.accounts_target()
        if prefix is None:
            self.set_notice("No repo to address account commands at")
            return None
        return self.load_accounts(prefix)

    def account_chosen(self, row: da.AccountRow, index: int) -> None:
        """Enter on an Accounts row: what can be done with it; a cancel lands back on ``index``."""
        state = self.overlay
        assert isinstance(state, da.AccountsState)
        self.overlay = self.account_actions_picker(replace(state, start_index=index), row)

    def account_new_group(self, index: int) -> None:
        """`n` on the Accounts panel: ask for the new group's name."""
        state = self.overlay
        assert isinstance(state, da.AccountsState)
        self.overlay = TextPrompt(
            "acct-group-new",
            "New credential group",
            "Group name",
            target=state.prefix,
            back=replace(state, start_index=index),
        )

    def account_actions_picker(self, state: da.AccountsState, row: da.AccountRow) -> Overlay:
        """What can be done with ``row``, or the panel with a notice."""
        actions = da.account_actions(row, state.rows)
        if not actions:
            self.set_notice("No actions for this row")
            return state
        title = (
            f"Login {row.account} ({row.agent})"
            if row.state == "parked"
            else f"Group {row.group} ({row.agent})"
        )
        return Picker(
            "acct-action",
            title,
            tuple(PickerEntry(label, action) for label, action in actions),
            target=state.prefix,
            carry=(row.agent, row.group or "", row.account or ""),
            back=state,
        )

    def run_account_change(self, state: da.AccountsState, argv: list[str]) -> Overlay | None:
        """Run one change from the panel; a change that worked closes it.

        Done is done: the CLI's own message stays up as the notice, so
        there is nothing left to Esc out of. The repo is re-resolved
        first — it may have vanished while a picker was open. A refused
        change keeps the listing up under its notice, for a retry.
        """
        repo = self.repo_for(state.prefix)
        if repo is None:
            self.set_notice(f"'{state.prefix}' is gone", seconds=FAILURE_NOTICE_SECONDS)
            return None
        return None if self.run_quiet_cli(repo, argv) else state

    def submit_account_picker(
        self, picker: Picker, entry: PickerEntry, state: da.AccountsState
    ) -> Overlay | None:
        """The `acct-*` steps: a cancel or a refusal lands back on the panel ``state``."""
        if picker.purpose == "acct-action":
            agent, group, ref = picker.carry
            if entry.value == "use":
                logins = da.parked_for(state.rows, agent)
                return Picker(
                    "acct-use",
                    "Use which login?",
                    tuple(
                        PickerEntry(r.account, r.account) for r in logins if r.account is not None
                    ),
                    target=picker.target,
                    carry=picker.carry,
                    back=state,
                )
            if entry.value == "park":
                return self.run_account_change(state, da.park_argv(agent, group or None))
            if entry.value == "use-in":
                return Picker(
                    "acct-use-in",
                    "Use in which group?",
                    tuple(PickerEntry(name, name) for name in da.group_names(state.rows)),
                    target=picker.target,
                    carry=(agent, "", ref),
                    back=state,
                )
            if entry.value in ("delete", "group-rm"):
                question = (
                    f"Really delete login {ref}?"
                    if entry.value == "delete"
                    else f"Really remove group {group}?"
                )
                # "No" first: a stray Enter must not delete anything.
                return Picker(
                    "acct-confirm",
                    question,
                    (PickerEntry("No", "no"), PickerEntry("Yes, delete", "yes")),
                    target=picker.target,
                    carry=(entry.value, agent, group, ref),
                    back=state,
                )
            return state
        if picker.purpose == "acct-use":
            agent, group, _ref = picker.carry
            return self.run_account_change(state, da.use_argv(agent, group or None, entry.value))
        if picker.purpose == "acct-use-in":
            agent, _group, ref = picker.carry
            return self.run_account_change(state, da.use_argv(agent, entry.value, ref))
        if picker.purpose == "acct-confirm":
            if entry.value != "yes":
                return state
            action, agent, group, ref = picker.carry
            return self.run_account_change(
                state,
                da.rm_login_argv(agent, ref) if action == "delete" else da.group_rm_argv(group),
            )
        return state

    def submit_prompt(self, prompt: TextPrompt, text: str) -> Overlay | None:
        """Act on a confirmed answer; return the overlay to show next.

        None closes the overlay. Every purpose returns explicitly: the
        caller shows exactly what this returns, with no fallback.
        """
        answer = text.strip()
        if prompt.purpose == "new-pr":
            number = parse_pr_number(answer)
            assert number is not None  # validate_answer guaranteed it

            return self.autostart_choice_picker(prompt.target, ("pr", str(number), ""))
        if prompt.purpose == "new-branch":
            return TextPrompt(
                "new-base",
                prompt.title,
                "Base branch",
                initial=prompt.carry[0],
                target=prompt.target,
                carry=(answer,),
                suggestions=host_branches(
                    repo.repo_root
                    if (repo := target_group(self.groups, prompt.target, "repo"))
                    else None,
                ),
            )
        if prompt.purpose == "new-base":
            return self.autostart_choice_picker(prompt.target, ("branch", prompt.carry[0], answer))
        if prompt.purpose == "container-memory-other":
            return self.change_memory(prompt.target, answer)
        if prompt.purpose in (
            "container-orchestration-limit",
            "container-orchestration-egress",
            "container-orchestration-save-profile",
            "container-orchestration-publish-rate",
            "container-orchestration-publish-foreign",
            "container-orchestration-project-add",
        ):
            return self._submit_orchestration_text(prompt, answer)
        if prompt.purpose == "container-retarget":
            self.run_dashboard_command(
                prompt.target, "container", dact.retarget_argv(prompt.target, answer)
            )
            return None
        if prompt.purpose == "container-fork":
            group = _find_group(self.groups, prompt.target)
            if group is None:
                self.set_notice(f"'{prompt.target}' is gone")
                return None

            def fork_argv(repo: RepoTarget) -> list[str]:
                if self.transport != "none":
                    return ["jailbee", "fork", "--background", "--", prompt.target, answer]
                return fork_container_argv(repo, prompt.target, answer)

            self.run_new_container(group.prefix, f"fork {answer}", fork_argv)
            return None
        if prompt.purpose == "container-rename":
            # "report": a refused alias explains itself on the blanked screen,
            # and only a pause keeps that reason readable.
            self.run_dashboard_command(
                prompt.target, "container", rename_argv(prompt.target, answer), style="report"
            )
            return None
        if prompt.purpose == "egress-add":
            # begin_egress_add always sets it
            assert isinstance(prompt.back, EgressState)
            return self.mutate_egress(prompt.back, "add", answer)
        if prompt.purpose == "repo-group-name":
            self.change_group(prompt, da.repo_group_set_argv(answer))
            return None
        if prompt.purpose == "container-group-name":
            self.change_group(prompt, da.container_group_use_argv(answer, prompt.target))
            return None
        if prompt.purpose == "container-snapshot-tag":
            self.run_dashboard_command(
                prompt.target, "container", dact.snapshot_create_argv(prompt.target, answer)
            )
            return None
        if prompt.purpose == "acct-group-new":
            # asked only from the Accounts panel, which it returns to
            assert isinstance(prompt.back, da.AccountsState)
            return self.run_account_change(prompt.back, da.group_create_argv(answer))
        return None

    def submit_picker(self, picker: Picker, entry: PickerEntry) -> Overlay | None:
        """Act on a chosen entry; return the overlay to show next.

        None closes the overlay, as in :func:`submit_prompt`.
        """
        if picker.purpose in (
            "queue",
            "queue-archive",
            "queue-entry",
            "queue-job",
            "queue-stop-confirm",
        ):
            return self._queue_chosen(picker, entry)
        if picker.purpose == "container-services":
            try:
                name, state = json.loads(picker.carry[int(entry.value)])
            except (ValueError, IndexError, TypeError):
                return None
            actions = dact.service_action_picker(picker.target, name, state)
            entries = tuple(
                e
                for e in actions.entries
                if permitted(
                    dact.service_logs_argv(picker.target, name)
                    if e.value == "logs"
                    else dact.service_op_argv(e.value, picker.target, name),
                    self.ssh_policy,
                    transport=self.transport,
                )
            )
            if not entries:
                self.set_notice("No service actions are permitted here")
                return None
            return replace(
                actions, entries=entries, back=replace(picker, start_index=int(entry.value))
            )
        if picker.purpose == "container-service-action":
            if entry.value not in {"start", "stop", "restart", "refresh", "logs"}:
                return None
            name = picker.carry[0]
            argv = (
                dact.service_logs_argv(picker.target, name)
                if entry.value == "logs"
                else dact.service_op_argv(entry.value, picker.target, name)
            )
            if entry.value == "logs" or picker.back is None:
                self.run_dashboard_command(picker.target, "container", argv)
                return None
            # An operation runs on in the background (its queue entry holds the
            # output); the user lands back on the service list, refreshed when it ends.
            target = picker.target
            self.run_dashboard_command(
                target, "container", argv, then=lambda _rc: self._refresh_services(target)
            )
            return picker.back

        if picker.purpose in ("new-autostart", "restart-autostart"):
            if entry.value == dact.CUSTOM_SERVICES:
                return self.autostart_services_picker(
                    replace(picker, start_index=picker.entries.index(entry))
                )
            self.run_autostart_choice(picker, profile=entry.value, services=None)
            return None
        if picker.purpose == "autostart-services":
            assert isinstance(picker.back, Picker)
            checked = picker.carry[3:]
            if entry.value == "\x00done":
                self.run_autostart_choice(picker, profile=None, services=checked)
                return None
            checked_set = set(checked) ^ {entry.value}
            checked = tuple(e.value for e in picker.entries[1:] if e.value in checked_set)
            return self.autostart_services_picker(
                picker.back, checked, start_index=picker.entries.index(entry)
            )
        if picker.purpose == "container-autostart-profile":
            self.run_dashboard_command(
                picker.target, "container", ["autostart", "profile", picker.target, entry.value]
            )
            return None
        if picker.purpose == "container-memory":
            from jailbee.memory_limit import OTHER_VALUE

            if entry.value == OTHER_VALUE:
                return TextPrompt(
                    "container-memory-other", picker.title, "Memory size", target=picker.target
                )
            return self.change_memory(picker.target, entry.value)
        if picker.purpose == "container-memory-confirm":
            if entry.value == "yes":
                return self.change_memory(
                    picker.target, picker.carry[0], force=True, confirmed_target=picker.carry[1]
                )
            self.set_notice("Cancelled")
            return None
        if picker.purpose == "repo-group":
            if entry.value == "__new__":
                return TextPrompt(
                    "repo-group-name", picker.title, "Group name", target=picker.target
                )
            self.change_group(
                picker,
                da.repo_group_unset_argv()
                if entry.value == "__unset__"
                else da.repo_group_set_argv(entry.value),
            )
            return None
        if picker.purpose == "container-group":
            if entry.value == "__new__":
                return TextPrompt(
                    "container-group-name",
                    picker.title,
                    "Group name",
                    target=picker.target,
                )
            self.change_group(
                picker,
                da.container_group_reset_argv(picker.target)
                if entry.value == "__reset__"
                else da.container_group_use_argv(entry.value, picker.target),
            )
            return None
        if picker.purpose == "repo-apply":
            self.run_dashboard_command(
                picker.target,
                "repo",
                dact.apply_argv(no_restart=entry.value == dact.APPLY_NO_RESTART),
            )
            return None
        if picker.purpose == "repo-upgrade-all":
            if entry.value == "yes":
                self.run_dashboard_command(picker.target, "repo", dact.upgrade_all_argv())
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "repo-dismiss-advisory":
            self.dismiss_advisory(picker.target, entry.value)
            return None
        if picker.purpose == "container-autostart-rerun":
            if entry not in picker.entries:
                return None
            index = picker.entries.index(entry)
            argv = json.loads(picker.carry[index])
            if not permitted(argv, self.ssh_policy, transport=self.transport):
                self.set_notice("Autostart re-run is not permitted")
                return None
            return dact.rerun_confirm_picker(picker.target, entry.label, argv)
        if picker.purpose == "container-autostart-rerun-confirm":
            if entry in picker.entries and entry.value == "yes":
                self.run_dashboard_command(picker.target, "container", list(picker.carry))
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "container-autostart-cancel":
            if entry.value == "yes":
                self.run_dashboard_command(
                    picker.target, "container", dact.autostart_cancel_argv(picker.target)
                )
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose.startswith("container-snapshot"):
            return self.submit_snapshot_picker(picker, entry)
        if picker.purpose in ("container-outbox-clear-confirm", "bulk-outbox-clear-confirm"):
            if entry.value == "yes":
                self._run_clear_approved(picker.carry)
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "outbox-clear-preparing":
            self.set_notice("Cancelled")
            return None
        if picker.purpose in (
            "container-orchestration",
            "container-orchestration-revoke",
            "container-orchestration-runner",
            "container-orchestration-checkpoint",
            "container-orchestration-publish-issues",
            "container-orchestration-projects",
            "container-orchestration-project-actions",
            "container-orchestration-overwrite-profile",
            "container-orchestration-adopt",
            "container-orchestration-release",
        ):
            return self.submit_orchestration(picker, entry)
        if picker.purpose == "container-mounts":
            repo = self.repo_for(picker.target, "container")
            if repo is None:
                self.set_notice(f"'{picker.target}' is gone")
                return None
            kind, remove = dact.mount_choice(entry.value)
            if remove:
                self.run_quiet_cli(repo, dact.unmount_argv(kind, picker.target))
                return None
            group = _find_group(self.groups, picker.target)
            default = group.mount_ttl_defaults.get(kind) if group is not None else None
            if default is None:
                self.run_quiet_cli(repo, dact.mount_argv(kind, picker.target))
                return None
            return Picker(
                "container-mount-ttl",
                f"Keep '{kind}' mounted in {picker.target} for how long?",
                ttl_entries(default),
                target=picker.target,
                carry=(kind,),
                back=replace(picker, start_index=picker.entries.index(entry))
                if isinstance(picker, MenuPicker)
                else None,
            )
        if picker.purpose == "container-mount-ttl":
            repo = self.repo_for(picker.target, "container")
            if repo is None:
                self.set_notice(f"'{picker.target}' is gone")
            else:
                kind = picker.carry[0]
                self.run_quiet_cli(repo, dact.mount_argv(kind, picker.target, entry.value))
            return None
        if picker.purpose.startswith("acct-"):
            # every account picker is opened from the Accounts panel
            assert isinstance(picker.back, da.AccountsState)
            return self.submit_account_picker(picker, entry, picker.back)
        if picker.purpose == "bulk-action":
            if entry.value == MOUNTS_ENTRY:
                return self.bulk_mount_menu()
            return self.begin_bulk(entry.value)
        if picker.purpose == "bulk-mounts":
            return self.begin_bulk_mount(entry.value)
        if picker.purpose == "bulk-mount-confirm":
            if entry.value == "yes":
                return self.begin_bulk_mount(picker.carry[0], confirmed=True)
            self.set_notice("Cancelled")
            return None
        if picker.purpose == "bulk-mount-ttl":
            plan = self._plan_mount(picker.carry[0])
            if plan.eligible:
                self._run_mount(plan, entry.value)
            else:
                self.set_notice(self._mount_nothing_to_do(plan))
            return None
        if picker.purpose == "bulk-confirm":
            if entry.value == "yes":
                return self.begin_bulk(picker.carry[0], confirmed=True)
            self.set_notice("Cancelled")
            return None
        if picker.purpose == "bulk-destroy-confirm":
            if entry.value == "yes":
                self._run_planned(picker.carry[0])
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "container-destroy-confirm":
            if entry.value == "yes":
                self._run_destroy(picker.target)
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "merge-confirm":
            pick = self.merge_pick
            if entry.value == "yes" and pick is not None:
                self._run_merge(pick, list(picker.carry))
            else:
                self.set_notice("Cancelled")
            return None
        if picker.purpose == "bulk-loose-ttl":
            self._run_planned("net loose", ("--for", entry.value))
            return None
        if picker.purpose == "container-loose-ttl":
            # Re-planned: the container may have gone or got busy while asked.
            action = self._plan_one("net loose", picker.target)
            if action.eligible:
                self.run_bulk(action, ("--for", entry.value))
            else:
                self.set_notice(nothing_to_do(action))
            return None
        return picker.back

    def edit_config(self, *, global_layer: bool) -> None:
        """Hand the terminal to `jailbee config edit` for the selected repo.

        A foreground dispatch, not a detached spawn: it is a full-screen
        TUI and needs the real terminal, exactly like `shell` and `tmux`.

        The global layer needs a repo too — `config_edit.layers.validate`
        loads the repo config even for a global-layer edit, because a
        global change only means anything through its effect on some
        repo's merged config.
        """
        prefix = fold_target(self.groups, self.selected) or ""
        note = config_edit_reject_note_for_prefix(self.groups, prefix, global_layer=global_layer)
        if note is not None:
            self.set_notice(note)
            return
        group = next(g for g in self.groups if g.prefix == prefix)
        repo = RepoTarget.of(group)
        assert repo is not None  # the note rejects a rootless group
        argv = ["jailbee", "config", "edit", *repo.flags()]
        if global_layer:
            argv.append("--global")
        try:
            rc = self.terminal.hand_off(
                lambda: subprocess.run(argv, check=False, cwd=repo.cwd()).returncode
            )
        except OSError:
            self._report_vanished_repo(repo)
            return
        if rc != 0:
            self.set_notice(f"'jailbee config edit' exited {rc}")
        self.client.refresh()  # config may have changed under every row

    def run_command(self, text: str) -> None:
        """Authorize and run the edited argv in the selected repo."""
        name = container_of(self.selected)
        if self.selected is None:
            self.set_notice("Select a repo or a container first")
            return
        group = (
            _find_group(self.groups, name)
            if name is not None
            else next((g for g in self.groups if g.prefix == self.selected.key), None)
        )
        if group is None:
            self.set_notice("Selected repo is no longer listed")
            return
        repo = RepoTarget.of(group)
        if repo is None:
            self.set_notice(
                view_only_note(self.groups, name)
                or f"No repo found for '{group.prefix}' — this row is view-only"
            )
            return
        try:
            argv = command_argv(text, name)
            if self.transport == "none":
                argv = insert_options_before_separator(argv, repo.flags())
            check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
        except (ValueError, RouteError) as exc:
            self.set_notice(str(exc))
            return
        if not is_attach_style(argv):
            try:
                path = ssh_router.command_path(argv)
            except RouteError:
                path = ""  # Let the CLI handle root options and unknown commands.
            style = command_line_style(path, argv)
            self.run_action(repo, argv, style=style, label=" ".join(argv))
            return
        try:

            def execute_command() -> int:
                result = subprocess.run(["jailbee", *argv], cwd=repo.cwd(), check=False)
                try:
                    typed, _leaf = ssh_router.command_leaf(argv)
                except RouteError:
                    typed = ""
                if command_needs_pause(typed):
                    _wait_for_return()
                return result.returncode

            rc = self.terminal.hand_off(execute_command)
        except OSError:
            self._report_vanished_repo(repo)
            return
        self.record_use(argv)
        if rc != 0:
            self.set_notice(f"'jailbee {' '.join(argv)}' exited {rc}")
        self.client.refresh()

    def _clamped(self, offset: int) -> int:
        return clamp_column_offset(
            self.groups,
            offset,
            now=_now(),
            enabled=self.enabled,
            folded=self.folded,
            column_widths=self.column_widths,
            shown_columns=self.shown_columns,
            sort=self.sort,
            available=self.terminal.table_width,
        )

    def _rebuild_open_menu(self) -> None:
        """Re-derive an open container menu's entries from the new snapshot.

        The entries depend on live facts (the outbox counts, the container's
        state), and a menu opened on a stale snapshot would otherwise miss an
        entry until it is reopened. An unchanged list keeps the very same
        object, so a box on screen is not touched; the box keeps its own
        cursor (`MenuBox.show`).
        """
        menu = self.overlay
        if isinstance(menu, GlobalMenuState):
            fresh_global = open_global_menu(
                policy=self.ssh_policy,
                transport=self.transport,
                remote=self.remote,
                resumable_repos=self.resumable_repos,
                notifications_enabled=self.desktop_notifier.enabled,
            )
            if fresh_global.tree != menu.tree:
                self.overlay = replace(menu, actions=fresh_global.actions, tree=fresh_global.tree)
            return
        if not isinstance(menu, MenuState):
            return
        fresh = open_menu(
            self.groups,
            menu.container,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            folded=self.folded,
            all_groups=self.all_groups,
            resumable_repos=self.resumable_repos,
        )
        if fresh is None or fresh.tree == menu.tree:
            return
        self.overlay = replace(
            fresh, start_group=menu.start_group, start_index=menu.start_index, direct=menu.direct
        )

    def _close_vanished_overlay(self) -> None:
        """Close an overlay whose repo or container left the snapshot."""

        if (
            isinstance(self.overlay, MenuState)
            and Row("container", self.overlay.container) not in self.rows
        ):
            # The menu's container vanished under it (destroyed, or its
            # repo dropped out of the registry) — close rather than
            # dispatch at a name that is no longer there.
            self.set_notice(f"'{self.overlay.container}' is gone — menu closed")
            self.overlay = None
        if (
            isinstance(self.overlay, RepoMenuState)
            and Row("repo", self.overlay.repo) not in self.rows
        ):
            self.set_notice(f"'{self.overlay.repo}' is gone — menu closed")
            self.overlay = None
        if isinstance(self.overlay, EgressState) and (
            not any(g.prefix == self.overlay.prefix for g in self.groups)
            or (
                self.overlay.container is not None
                and not any(
                    c.name == self.overlay.container
                    for g in self.groups
                    if g.prefix == self.overlay.prefix
                    for c in g.containers
                )
            )
        ):
            self.set_notice("Egress target is gone — panel closed")
            self.overlay = None
        if (
            isinstance(self.overlay, OutboxState)
            and self.overlay.scope_name is not None
            and self.repo_for(self.overlay.scope_name, "container") is None
        ):
            self.set_notice(f"'{self.overlay.scope_name}' is gone — outbox closed")
            self.overlay = None
        if (
            isinstance(self.overlay, da.AccountsState)
            and self.repo_for(self.overlay.prefix) is None
        ):
            # The repo its account commands run in is gone; a reopen
            # (`A`) picks another one.
            self.set_notice(f"'{self.overlay.prefix}' is gone — accounts closed")
            self.overlay = None
        if (
            isinstance(self.overlay, (TextPrompt, Picker))
            and self.overlay.target
            and target_group(
                self.groups,
                self.overlay.target,
                prompt_target_kind(self.overlay.purpose, self.overlay.carry),
            )
            is None
        ):
            # The prompt's repo or container vanished while it was
            # open — close rather than ask a question about nothing.
            self.set_notice(f"'{self.overlay.target}' is gone — prompt closed")
            self.overlay = None

    def _pin_selection(self) -> None:
        """Keep the cursor honest: pinned while an overlay is about a row, else reconciled."""

        # The Egress panel on screen, itself or behind its question.
        egress_panel = (
            self.overlay
            if isinstance(self.overlay, EgressState)
            else self.overlay.back
            if isinstance(self.overlay, (TextPrompt, Picker))
            and isinstance(self.overlay.back, EgressState)
            else None
        )
        if egress_panel is None and _egress_panel(self.queue_parent) is None:
            # The menu an Egress panel's Esc returns to outlives the
            # panel only while it (or its question) is open — however
            # it closed: a vanished target, a failed change, `q`.
            self.egress_parent = None
        if isinstance(self.overlay, MenuState):
            self.selected = Row(
                "container", self.overlay.container
            )  # pinned while the menu is open
        elif isinstance(self.overlay, RepoMenuState):
            self.selected = Row("repo", self.overlay.repo)
        elif isinstance(self.overlay, OutboxState) and self.overlay.scope_name is not None:
            self.selected = Row("container", self.overlay.scope_name)
        elif isinstance(self.overlay, OutboxState) and self.overlay.sent_repo:
            self.selected = Row("repo", self.overlay.prefix)
        elif egress_panel is not None:
            # A question asked from the Egress panel keeps the panel's
            # row, so the cursor does not jump to the repo header.
            self.selected = (
                Row("container", egress_panel.container)
                if egress_panel.container is not None
                else Row("repo", egress_panel.prefix)
            )
        elif isinstance(self.overlay, da.AccountsState) or (
            isinstance(self.overlay, (TextPrompt, Picker))
            and isinstance(self.overlay.back, da.AccountsState)
        ):
            # Host-wide: its questions target a repo only to run the
            # CLI there, so the cursor stays where `A` was pressed
            # instead of jumping to that repo's header.
            self.selected = reconcile_selection(self.rows, self.selected, self.sel_index)
        elif (
            isinstance(self.overlay, (TextPrompt, Picker))
            and not self.overlay.purpose.startswith("new-")
            and not (
                self.overlay.purpose == "autostart-services" and self.overlay.carry[0] != "restart"
            )
            and target_group(
                self.groups,
                self.overlay.target,
                prompt_target_kind(self.overlay.purpose, self.overlay.carry),
            )
            is not None
        ):
            # A question about one repo or container keeps its row,
            # like its menu does. `n`'s questions are left out: they
            # ask about the highlighted row's repo, and pinning its
            # header would strand the cursor there after Esc.
            self.selected = Row(
                prompt_target_kind(self.overlay.purpose, self.overlay.carry), self.overlay.target
            )
        else:
            self.selected = reconcile_selection(self.rows, self.selected, self.sel_index)
        if self.selected in self.rows:
            self.sel_index = self.rows.index(self.selected)

    def handle_key(self, token: str) -> Outcome:
        """A dashboard key (a :func:`parse_key` token); ``"quit"`` ends the dashboard."""
        if token == "interrupt":
            return "quit"
        if self.overlay is not None:
            return None  # a native box is open; the app routes its keys to the box
        if token == "quit":
            return "quit"
        return self._table_key(token)

    def command_candidates(self, text: str) -> tuple[str, ...]:
        """Completions for the `!` line's ``text``, filtered by this session's SSH policy."""
        selected_group = (
            _find_group(self.groups, container_of(self.selected))
            if container_of(self.selected) is not None
            else next(
                (
                    group
                    for group in self.groups
                    if self.selected and group.prefix == self.selected.key
                ),
                None,
            )
        )
        allowed_paths: frozenset[str] | None = None
        if self.transport != "none":
            if self.ssh_policy is None:
                allowed_paths = frozenset()
            else:
                allowed_paths = ssh_router.allowed_command_paths(
                    self.ssh_policy.commands,
                    restrict_host=self.ssh_policy.restrict_host,
                    scope=self.scope,
                    unlocks=remote_unlocks(self.ssh_policy, self.transport),
                )
        return completion_candidates(
            text,
            tuple(c.name for c in selected_group.containers) if selected_group is not None else (),
            allowed_paths,
            restrict_host=bool(
                (self.transport != "none")
                and self.ssh_policy is not None
                and host_restricted(self.ssh_policy.restrict_host)
            ),
            unlocks=remote_unlocks(self.ssh_policy, self.transport),
        )

    def command_submitted(self, text: str) -> None:
        """Enter on the `!` line: close it and run ``text``."""
        self.overlay = None
        self.run_command(text)

    def prompt_submitted(self, text: str) -> str | None:
        """Enter on the prompt: why ``text`` cannot answer it, or None once it was acted on.

        The check runs here, not in the box, so it sees the session's current
        prompt; the box shows a refusal until the text changes.
        """
        prompt = self.overlay
        assert isinstance(prompt, TextPrompt)
        error = validate_answer(prompt, text)
        if error is not None:
            return error
        self.overlay = self.submit_prompt(prompt, text)
        return None

    def picker_chosen(self, entry: PickerEntry) -> None:
        """A picker entry was chosen: run its step and show what comes next."""
        picker = self.overlay
        assert isinstance(picker, Picker)
        self.overlay = picker.back
        following = self.submit_picker(picker, entry)
        if isinstance(picker, MenuPicker) and picker.purpose == "container-orchestration":
            if isinstance(following, Picker) and following.purpose == picker.purpose:
                following = MenuPicker.from_picker(
                    replace(following, title=picker.title), picker.parent, picker.path
                )
            elif isinstance(following, (Picker, TextPrompt)) and (
                following.back is None
                or (isinstance(following.back, Picker) and following.back.purpose == picker.purpose)
            ):
                following = replace(following, back=picker)
        self.overlay = following
        if self._in_queue(picker) and not self._in_queue(self.overlay):
            if picker.purpose == "queue" and entry.value == "close":
                self._return_from_queue()
            else:
                self.queue_parent = None

    def overlay_cancel(self) -> None:
        """Esc on the open overlay: one level back, or closed."""
        overlay = self.overlay
        if isinstance(overlay, EgressState):
            self.overlay = self.egress_parent
            self.egress_parent = None
        elif isinstance(overlay, OutboxState):
            self._remember_outbox_marks()
            self.overlay = self.outbox_parent
            self.outbox_parent = None
        elif isinstance(overlay, Picker) and overlay.purpose == "queue":
            self._return_from_queue()
        elif isinstance(overlay, MenuPicker):
            self.overlay = overlay.parent
            self._close_vanished_overlay()
            self._rebuild_open_menu()
        elif isinstance(overlay, Picker):
            self.overlay = overlay.back
            self.set_notice("Cancelled")
        elif isinstance(overlay, TextPrompt):
            # Esc/Ctrl-C answer the prompt, never the dashboard.
            self.overlay = overlay.back
            self.set_notice(
                "Egress change cancelled" if overlay.purpose == "egress-add" else "Cancelled"
            )
        else:
            self.overlay = None

    def close_overlay(self) -> None:
        """Close the overlay and everything behind it (a click outside it)."""
        if isinstance(self.overlay, OutboxState):
            self._remember_outbox_marks()
        self.overlay = None
        self.queue_parent = None
        self.egress_parent = None
        self.outbox_parent = None

    def overlay_global_key(self, token: str) -> Outcome:
        """A dashboard-wide key (:data:`OVERLAY_GLOBAL_TOKENS`) while a native overlay is open.

        `Q` opens Notifications over the current overlay. Ctrl-C quits, `q`
        closes the overlay and everything behind it, `h` toggles help and
        F2/`S` settings. A
        picker answers Ctrl-C and `q` itself (they cancel the step), so they
        never get here from one.
        """
        if token == "interrupt":
            return "quit"
        if token == "quit":
            self.close_overlay()
        elif token == "queue":
            self.open_queue()
        elif token == "help":
            self.queue_parent = None
            self.overlay = None if self.overlay == "help" else "help"
        elif token == "settings":
            self.queue_parent = None
            self.overlay = (
                None if isinstance(self.overlay, SettingsState) else self.open_settings_overlay()
            )
        return None

    def menu_chosen(self, verb: str, group: str | None, index: int) -> Outcome:
        """A menu leaf was chosen at ``group``/``index``: a panel, a question, or a verb to run."""
        menu = self.overlay
        repo_ancestor = isinstance(menu, MenuState) and bool(
            group and group.split(" / ")[0] == "Repository ▸"
        )
        if isinstance(menu, GlobalMenuState) or verb.startswith("global-"):
            self.overlay = None
            if verb in ("global-stop-all", "global-resume"):
                argv = global_action_argv(verb)
                assert argv is not None
                try:
                    check_dashboard_command(argv, self.ssh_policy, transport=self.transport)
                except RouteError as exc:
                    self.set_notice(str(exc))
                else:
                    self.run_action(
                        RepoTarget(Path.home(), None),
                        argv,
                        style="output",
                        label=" ".join(argv),
                        target="Host",
                    )
                return None
            return self.handle_key(verb.removeprefix("global-"))
        assert isinstance(menu, (MenuState, RepoMenuState))
        # Where the menu reopens if the panel this opens is backed out of.
        parent = replace(menu, start_group=group, start_index=index)
        if isinstance(menu, RepoMenuState) or repo_ancestor:
            if isinstance(menu, RepoMenuState):
                target = menu.repo
            else:
                owner = _find_group(self.groups, menu.container)
                if owner is None:
                    return None
                target = owner.prefix
            repo_parent = parent
            self.overlay = None
            if verb == "new":
                self.overlay = self.start_new_container()
            elif verb == "new-pr":
                self.overlay = self.start_new_container(from_pr=True)
            elif verb == "credential-group":
                self.overlay = self.open_group_picker("repo-group", target)
            elif verb == "accounts":
                self.overlay = self.load_accounts(target)
            elif verb == dact.REPO_APPLY:
                self.overlay = dact.apply_picker(target)
            elif verb == dact.REPO_AGENT:
                # The command's own two questions are the picker (prompt channel).
                self.run_dashboard_command(target, "repo", dact.agent_use_argv())
            elif verb == dact.REPO_BASE_BUILD:
                self.run_dashboard_command(target, "repo", dact.base_build_argv())
            elif verb == dact.REPO_DISMISS_ADVISORIES:
                self.overlay = self.open_dismiss_picker(target)
            elif verb == dact.REPO_UPGRADE_ALL:
                self.overlay = dact.upgrade_all_picker(
                    target, *dadv.upgrade_counts(self.all_groups)
                )
            elif verb == dact.REPO_DOCTOR:
                self.run_dashboard_command(target, "repo", dact.doctor_argv(), style="paged")
            elif verb == dact.REPO_DISK_USAGE:
                self.run_dashboard_command(target, "repo", dact.disk_usage_argv(), style="output")
            elif verb == dact.REPO_PRUNE:
                self.run_dashboard_command(target, "repo", dact.prune_argv())
            elif verb == dact.REPO_REMOVE:
                self.run_dashboard_command(
                    target, "repo", dact.repo_remove_argv(target), allow_orphan=True
                )
            elif verb == "fold":
                self.folded = toggle_folded(self.folded, target)
                self._recompute_shown()
                self.save_view()
            elif verb == "net egress ls":
                self.egress_parent = repo_parent
                self.overlay = self.open_egress(target, None)
        else:
            target = menu.container
            assert isinstance(parent, MenuState)
            container_parent = parent
            self.overlay = None
            if verb == "net egress ls":
                owner = _find_group(self.groups, target)
                self.egress_parent = container_parent
                self.overlay = self.open_egress(owner.prefix, target) if owner else None
            elif verb == "restart-with":
                if self.restart_with_available(target):
                    self.overlay = self.autostart_choice_picker(target, ("restart", "", ""))
            elif verb == "autostart-profile":
                self.overlay = self.open_autostart_profile_picker(target)
            elif verb == "credential-group":
                # Handled here: it is not a CLI verb to dispatch.
                self.overlay = self.open_group_picker("container-group", target)
            elif verb in dact.CONTAINER_VERBS:
                node = next((node for node in menu_nodes(menu, group) if node.verb == verb), None)
                step = self.open_container_entry(target, verb)
                if node is not None and node.dynamic:
                    if isinstance(step, Picker):
                        path = f"{group} / {node.label}" if group else node.label
                        step = MenuPicker.from_picker(
                            replace(step, title=menu_title(menu, path)),
                            None if menu.direct else container_parent,
                            path,
                        )
                    elif step is None and not menu.direct:
                        step = container_parent
                self.overlay = step
            elif verb == "outbox browse":
                self.outbox_parent = container_parent
                self.overlay = self.open_outbox(target)
            elif verb == "git retarget":
                self.overlay = self.open_retarget(target)
            elif verb == "fork":
                self.overlay = self.open_fork(target)
            elif verb == "mem":
                self.overlay = self.open_memory_picker(target)
            elif verb == "rename":
                self.overlay = self.open_rename(target)
            elif verb == "merge":
                # The targets are picked in the table, not in the CLI's picker.
                if self.dispatchable(target, verb) is not None:
                    self.begin_merge_pick([target])
            elif verb == "destroy":
                # Asked here, as a bulk destroy is, not in the CLI on a blanked screen.
                self.overlay = self.begin_destroy(target)
            elif verb == "outbox clear":
                self.overlay = self.begin_outbox_clear(target)
            elif verb in DETACHED_MENU_VERBS or verb == "net strict":
                # Detached, as a bulk run of one: the dashboard stays usable
                # through a shutdown, an autostart run or a network switch.
                self._run_planned_one(verb, target)
            elif verb == "net loose":
                self.overlay = self.begin_loose(target)
            else:
                self.dispatch(target, verb)
        return None

    def setting_toggled(self, tab: Tab, key: str) -> None:
        """A settings row was toggled: apply it to the view and persist it."""
        overlay = self.overlay
        assert isinstance(overlay, SettingsState)
        previous = overlay
        overlay = toggle_setting(overlay, tab, key)
        if tab == "notifications":
            if not overlay.notifications_editable and key != "remote.enabled":
                self.set_notice(REMOTE_CONFIG_EDIT_NOTE)
                return
            if overlay.notifications != previous.notifications:
                from jailbee.config_writer import YamlChange, patch_file
                from jailbee.global_config import default_global_config_path

                field = "types" if key.startswith("type:") else key.split(":")[0]
                path = ("dashboard", "notifications", *field.split("."))
                value = (
                    overlay.notifications.remote.enabled
                    if key == "remote.enabled"
                    else overlay.notifications.model_dump(mode="json")[field]
                )
                try:
                    patch_file(default_global_config_path(), [YamlChange(path, value)])
                except Exception:
                    log.debug("failed to save desktop notification settings", exc_info=True)
                    self.set_notice("could not save notification settings")
                    return
                self.desktop_notifier.settings = overlay.notifications
            self.overlay = overlay
            return
        self.overlay = overlay
        self.enabled = enabled_names(overlay)
        self.all_groups = self._sorted(self.presented)
        self.folded = overlay.folded
        self.show_empty_repos = overlay.show_empty_repos
        self.hidden_repos = overlay.hidden_repos
        self.show_system = overlay.show_system
        self.groups = visible_repo_groups(
            self.all_groups,
            show_empty_repos=self.show_empty_repos,
            hidden_repos=self.hidden_repos,
        )
        self._recompute_shown()
        self.column_widths = None
        self._auto_optimize_seq = None
        self.column_offset = 0
        self.save_view()

    def setting_moved(self, key: str, step: int) -> None:
        """An enabled column was moved in the Fields tab: apply it and persist it."""
        overlay = self.overlay
        assert isinstance(overlay, SettingsState)
        moved = move_field(overlay, key, step)
        if moved == overlay:
            return
        self.overlay = moved
        self.enabled = enabled_names(moved)
        self._recompute_shown()
        self.column_widths = None
        self._auto_optimize_seq = None
        self.column_offset = 0
        self.save_view()

    def _table_key(self, key: str) -> Outcome:
        """A key with no overlay open; ``"toggle-mouse"`` asks the frontend to flip the mouse."""
        if self.merge_pick is not None:
            self._merge_pick_key(key)
            return None
        if key in ("up", "down"):
            self.move(-1 if key == "up" else 1)
        elif key in ("scroll-left", "scroll-right"):
            if not self._fold_repo(fold=key == "scroll-left"):
                self.scroll_columns(1 if key == "scroll-right" else -1)
        elif key == "enter":
            self.activate()
        elif key == "help":
            self.overlay = "help"
        elif key == "global-menu":
            self.overlay = open_global_menu(
                policy=self.ssh_policy,
                transport=self.transport,
                remote=self.remote,
                resumable_repos=self.resumable_repos,
                notifications_enabled=self.desktop_notifier.enabled,
            )
        elif key == "toggle-notifications":
            previous = self.overlay
            was_enabled = self.desktop_notifier.enabled
            self.overlay = self.open_settings_overlay()
            self.setting_toggled(
                "notifications", "remote.enabled" if self.desktop_notifier.remote else "enabled"
            )
            self.overlay = previous
            if self.desktop_notifier.enabled != was_enabled:
                location = "remote SSH" if self.desktop_notifier.remote else "local"
                state = "on" if self.desktop_notifier.enabled else "off"
                self.set_notice(f"Desktop notifications ({location}): {state}")
        elif key == "command":
            self.overlay = CommandState()
        elif key == "settings":
            self.overlay = self.open_settings_overlay()
        elif key == "new":
            self.overlay = self.start_new_container()
        elif key == "accounts":
            self.overlay = self.open_accounts()
        elif key == "queue":
            self.open_queue()
        elif key in ("config-edit", "config-edit-global") and not terminal_config_edit_available(
            remote=self.remote, transport=self.transport
        ):
            self.set_notice(REMOTE_CONFIG_EDIT_NOTE)
        elif key in ("config-edit", "config-edit-global"):
            self.edit_config(global_layer=key == "config-edit-global")
        elif key == "optimize":
            self._auto_optimize_seq = None
            self._recompute_shown()
            self._optimize_widths()
            self.column_offset = 0
        elif key == "refresh":
            self.client.refresh()
        elif key == "details":
            self.show_details = not self.show_details
            self.save_view()
        elif key in ("details-grow", "details-shrink"):
            self.resize_details(1 if key == "details-grow" else -1)
        elif key == "details-reset":
            if self.details_cols_shown:
                self.set_details_cols(None)
            else:
                self.set_details_rows(None)
        elif key == "details-side":
            self.cycle_details_side()
        elif key == "mouse":
            return "toggle-mouse"
        elif key in ("sort-prev", "sort-next"):
            step = -1 if key == "sort-prev" else 1
            self.set_sort(cycle_sort(self.sort, self.shown_columns, step, now=_now()))
        elif key == "sort-invert":
            self.set_sort(invert_sort(self.sort))
        elif key == "space":
            if self.selected is not None and self.selected.kind == "container":
                self.toggle_mark(self.selected.key)
            else:
                self.toggle_fold()
        elif key in ("details-up", "details-down"):
            self.scroll_details(-DETAILS_PAGE if key == "details-up" else DETAILS_PAGE)
        elif key in ("extend-up", "extend-down"):
            self.extend_marks(-1 if key == "extend-up" else 1)
        elif key == "cancel":
            if self.marked:
                self.marked = frozenset()
                self.set_notice("Marks cleared")
        return None

    def _marked_in_order(self) -> list[str]:
        """The marked containers in listing order (repo by repo, as the table shows them).

        A mark no longer listed (pruned at the next tick) follows, sorted.
        """
        listed = [c.name for g in self.groups for c in g.containers if c.name in self.marked]
        return [*listed, *sorted(self.marked.difference(listed))]

    def _plan(self, verb: str) -> BulkAction:
        return plan_bulk(
            self.groups,
            self._marked_in_order(),
            verb,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
            orphans=True,
        )

    def _run_planned(self, verb: str, extra: Sequence[str] = ()) -> None:
        """Plan ``verb`` over the marks as they are now and run it, or say there is nothing."""
        action = self._plan(verb)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return
        self.run_bulk(action, extra)

    def bulk_menu(self) -> Picker | None:
        """The "N selected" list, or None after saying why it is empty."""
        names = self._marked_in_order()
        actions = bulk_actions(
            self.groups,
            names,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
            orphans=True,
        )
        entries = [PickerEntry(a.label, a.verb, BULK_KEYS[a.verb]) for a in actions]
        if self._bulk_mounts(names):
            # Before Destroy…, which stays last.
            at = len(entries) - (bool(entries) and entries[-1].value == "destroy")
            entries.insert(at, PickerEntry("Mounts…", MOUNTS_ENTRY, MOUNTS_KEY))
        if not entries:
            noun = "container" if len(names) == 1 else "containers"
            self.set_notice(f"No action applies to the {len(names)} marked {noun}")
            return None
        return Picker("bulk-action", f"{len(names)} selected", tuple(entries))

    def _bulk_mounts(self, names: Sequence[str]) -> list[BulkMount]:
        return bulk_mounts(
            self.groups,
            names,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
        )

    def bulk_mount_menu(self) -> Picker | None:
        """Each optional-mount kind and direction the marked containers take, with counts."""
        names = self._marked_in_order()
        plans = self._bulk_mounts(names)
        if not plans:
            self.set_notice("No optional mount to add or remove")
            return None
        return Picker(
            "bulk-mounts",
            f"Mounts — {len(names)} selected",
            tuple(PickerEntry(p.label, p.value) for p in plans),
        )

    def _plan_mount(self, value: str) -> BulkMount:
        """A bulk mount list entry planned again from the marks as they are now."""
        kind, remove = dact.mount_choice(value)
        return plan_bulk_mount(
            self.groups,
            self._marked_in_order(),
            kind,
            remove=remove,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
        )

    @staticmethod
    def _mount_nothing_to_do(plan: BulkMount) -> str:
        reasons = "; ".join(f"{name}: {reason}" for name, reason in plan.skipped)
        action = "Unmount" if plan.remove else "Mount"
        return f"{action} '{plan.kind}': nothing to do ({reasons})"

    def begin_bulk_mount(self, value: str, *, confirmed: bool = False) -> Overlay | None:
        """Start a bulk mount list entry: the several-containers question, the TTL, or the run."""
        plan = self._plan_mount(value)
        if not plan.eligible:
            self.set_notice(self._mount_nothing_to_do(plan))
            return None
        if not confirmed and len(plan.eligible) >= 2:
            return Picker(
                "bulk-mount-confirm",
                mount_confirm_question(plan),
                (PickerEntry("No", "no"), PickerEntry(f"Yes, {len(plan.eligible)}", "yes")),
                carry=(value,),
                detail=_cap_detail(tuple(f"skipped {n}: {r}" for n, r in plan.skipped)),
            )
        default = plan.ttl_default(self.groups)
        if default is not None:
            return Picker(
                "bulk-mount-ttl",
                f"Keep '{plan.kind}' mounted in {len(plan.eligible)} for how long?",
                ttl_entries(default),
                carry=(value,),
            )
        self._run_mount(plan, None)
        return None

    def _run_mount(self, plan: BulkMount, ttl: str | None) -> None:
        self._run_parallel(plan.as_action(), (), argv_for=lambda name: plan.argv(name, ttl))

    def begin_bulk(self, verb: str, *, confirmed: bool = False) -> Overlay | None:
        """Start ``verb`` on the marked containers: its question, or the run itself.

        Planned again from the marks as they are now: a container may have
        changed state since the menu was drawn. ``confirmed`` is the "yes" to
        the several-containers question, which comes back through here.
        """
        action = self._plan(verb)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return None
        if not confirmed and needs_confirm(action):
            return Picker(
                "bulk-confirm",
                confirm_question(action),
                (PickerEntry("No", "no"), PickerEntry(f"Yes, {len(action.eligible)}", "yes")),
                carry=(verb,),
                detail=_cap_detail(confirm_detail(action)),
            )
        if verb == "merge":
            self.begin_merge_pick(action.eligible)
            return None
        if verb in ("destroy", "orphan destroy"):
            n = len(action.eligible)
            return Picker(
                "bulk-destroy-confirm",
                f"Destroy {n} {'orphan ' if verb == 'orphan destroy' else ''}"
                f"container{'s' if n != 1 else ''}: {', '.join(action.eligible)}?",
                (PickerEntry("No", "no"), PickerEntry(f"Yes, destroy {n}", "yes")),
                carry=(verb,),
                detail=_cap_detail(destroy_risk_lines(self.groups, action.eligible)),
            )
        if verb == "outbox clear":
            return self._prepare_outbox_clear(action, single=False)
        if verb == "net loose":
            default = bulk_loose_default(self.groups, action.eligible)
            if default is not None:
                return Picker(
                    "bulk-loose-ttl",
                    f"Keep {len(action.eligible)} in loose for how long?",
                    ttl_entries(default),
                )
        self.run_bulk(action)
        return None

    def _plan_one(self, verb: str, name: str) -> BulkAction:
        return plan_bulk(
            self.groups,
            [name],
            verb,
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
            orphans=True,
        )

    def begin_loose(self, name: str) -> Picker | None:
        """Ask the loose TTL in the dashboard, then switch detached; None once it runs.

        As the bulk path does: the CLI would otherwise ask on a blanked
        screen and hold the dashboard for the whole switch.
        """
        action = self._plan_one("net loose", name)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return None
        default = bulk_loose_default(self.groups, action.eligible)
        if default is None:
            self.run_bulk(action)
            return None
        return Picker(
            "container-loose-ttl",
            f"Keep {name} in loose for how long?",
            ttl_entries(default),
            target=name,
        )

    def begin_outbox_clear(self, name: str) -> Picker | None:
        """Ask before clearing one container's outbox, with manifest counts."""
        action = self._plan_one("outbox clear", name)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return None
        return self._prepare_outbox_clear(action, single=True)

    def _prepare_outbox_clear(self, action: BulkAction, *, single: bool) -> Picker:
        """Read actual revisions in detached children, then ask once on the UI thread."""
        from jailbee.outbox.clear_snapshot import decode_snapshot
        from jailbee.outbox.delete import clear_plan_lines
        from jailbee.outbox.models import OutboxError

        preparing = Picker(
            "outbox-clear-preparing",
            "Reading outbox revisions…",
            (PickerEntry("Cancel", "cancel"),),
        )
        pending = set(action.eligible)
        tokens: dict[str, str] = {}
        errors = [f"skipped {n}: {r}" for n, r in action.skipped]

        def finish(name: str, result: JobResult) -> None:
            pending.discard(name)
            if result.returncode:
                errors.append(f"{name}: {result.failure_line() or 'snapshot failed'}")
            else:
                try:
                    plans = decode_snapshot(result.stdout)
                    if tuple(p.name for p in plans) != (name,):
                        raise OutboxError("snapshot target mismatch")
                    tokens[name] = result.stdout.strip()
                except OutboxError as exc:
                    errors.append(f"{name}: {exc}")
            if pending or self.overlay is not preparing:
                return
            if not tokens:
                self.overlay = None
                self.set_notice("; ".join(errors) or "No outbox snapshot available")
                return
            ordered = tuple(tokens[n] for n in action.eligible if n in tokens)
            plans = tuple(p for token in ordered for p in decode_snapshot(token))
            count = sum(bool(p.delete) for p in plans)
            self.overlay = Picker(
                "container-outbox-clear-confirm" if single else "bulk-outbox-clear-confirm",
                f"Clear the outbox of {len(plans)} container{'s' if len(plans) != 1 else ''}: "
                f"{', '.join(p.name for p in plans)}?",
                (PickerEntry("No", "no"), PickerEntry(f"Yes, clear {count}", "yes")),
                target=plans[0].name if single else "",
                carry=ordered,
                detail=_cap_detail((*clear_plan_lines(plans), *errors)),
            )

        for name in action.eligible:
            repo = self.repo_for(name, "container")
            canonical = ["outbox", "clear", name, "--prepare-snapshot"]
            try:
                if repo is None:
                    raise ValueError("repository unavailable")
                check_dashboard_command(canonical, self.ssh_policy, transport=self.transport)
                argv = [
                    "jailbee",
                    *dact.addressed(canonical, repo.flags(), transport=self.transport),
                ]
                self.jobs.start(
                    f"clear-snapshot:{name}",
                    f"reading outbox {name}…",
                    argv,
                    repo.cwd(),
                    partial(finish, name),
                    capture_stdout=True,
                )
            except (OSError, ValueError, RouteError) as exc:
                finish(name, JobResult(1, str(exc)))
        # Synchronous spawn failures have no poll callback to close this overlay.
        if not pending:
            self.set_notice("; ".join(errors) or "No outbox snapshot available")
            return Picker(
                "outbox-clear-preparing", "Snapshot unavailable", (PickerEntry("Close", "cancel"),)
            )
        return preparing

    def _run_clear_approved(self, tokens: Sequence[str]) -> None:
        from dataclasses import replace

        from jailbee.outbox.clear_snapshot import decode_snapshot

        approved = {decode_snapshot(token)[0].name: token for token in tokens}
        # Fresh eligibility can only shrink the original set, never add current marks.
        action = plan_bulk(
            self.groups,
            list(approved),
            "outbox clear",
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            busy=self.bulk_running(),
        )
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return
        self._run_parallel(
            replace(action, eligible=tuple(n for n in action.eligible if n in approved)),
            (),
            argv_for=lambda name: [
                "outbox",
                "clear",
                name,
                "-y",
                "--approved-snapshot",
                approved[name],
            ],
        )

    def begin_destroy(self, name: str) -> Picker | None:
        """The destroy question for one container: its risk summary, "No" first."""
        action = self._plan_one("destroy", name)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return None
        return Picker(
            "container-destroy-confirm",
            f"Destroy container '{self._merge_display([name])}'?",
            (PickerEntry("No", "no"), PickerEntry("Yes, destroy", "yes")),
            target=name,
            detail=_cap_detail(destroy_risk_lines(self.groups, action.eligible)),
        )

    def _run_destroy(self, name: str) -> None:
        """Destroy ``name`` once confirmed, planned again: it may have changed meanwhile."""
        self._run_planned_one("destroy", name)

    def _run_planned_one(self, verb: str, name: str) -> None:
        """Run ``verb`` on ``name`` alone as a detached child, or say why not."""
        action = self._plan_one(verb, name)
        if not action.eligible:
            self.set_notice(nothing_to_do(action))
            return
        self.run_bulk(action)

    def bulk_running(self) -> frozenset[str]:
        """Containers with a bulk child still running."""
        return frozenset(name for batch in self.bulk_batches for name in batch.pending)

    def run_bulk(self, action: BulkAction, extra: Sequence[str] = ()) -> None:
        """Run ``action`` over its eligible containers; ``extra`` are collected answers."""
        if action.mode == "parallel":
            self._run_parallel(action, extra)
        else:
            self._run_foreground(action)

    def _run_parallel(
        self,
        action: BulkAction,
        extra: Sequence[str],
        *,
        argv_for: Callable[[str], list[str]] | None = None,
    ) -> None:
        """One detached child per container; one notice when the last one ends.

        Nothing is suspended: each child's output is captured into its queue
        entry (none for a ``--background`` child, whose job row is its
        progress), and these verbs ask nothing the dashboard has not already
        answered (``bulk_argv``, or ``argv_for`` when each child's argv is built elsewhere).
        """
        batch = BulkBatch(action.verb, skipped=dict(action.skipped))
        self.bulk_batches.append(batch)
        for name in action.eligible:
            group = _find_group(self.groups, name)
            target = RepoTarget.of(group) if group is not None else None
            if target is None and group is not None and action.verb.startswith(ORPHAN_VERB_PREFIX):
                target = RepoTarget.orphan()
            if target is None:
                batch.skipped[name] = "gone"
                continue
            canonical = (
                argv_for(name) if argv_for is not None else bulk_argv(action.verb, name, extra)
            )
            try:
                check_dashboard_command(canonical, self.ssh_policy, transport=self.transport)
            except RouteError as exc:
                batch.failed[name] = str(exc)
                continue
            argv = ["jailbee", *dact.addressed(canonical, target.flags(), transport=self.transport)]
            batch.pending.add(name)
            # A tracked verb (``--background``) exits at once: its progress is a
            # lifecycle job row, so it gets no queue entry of its own.
            entry_id = (
                None
                if "--background" in canonical
                else self.queue.start(f"jailbee {' '.join(canonical)}", name)
            )
            try:
                self.jobs.start(
                    f"bulk:{action.verb}:{name}",
                    f"{action.verb} {name}…",
                    argv,
                    target.cwd(),
                    partial(self._bulk_child_done, batch, name, entry_id),
                    capture_stdout=True,
                )
            except (ValueError, OSError) as exc:
                self._drop_bulk_entry(entry_id)
                batch.pending.discard(name)
                if isinstance(exc, ValueError):
                    batch.skipped[name] = f"a bulk {action.verb} is already running"
                else:
                    batch.failed[name] = str(exc) or f"'{target.repo_root}' no longer exists"
            except BaseException:
                self._drop_bulk_entry(entry_id)
                batch.pending.discard(name)
                raise
        self.queue_changed()
        self._settle(batch)

    def _bulk_child_done(
        self, batch: BulkBatch, name: str, entry_id: int | None, result: JobResult
    ) -> None:
        if entry_id is not None:
            output = result.stdout + result.stderr  # success lines go to stdout
            if len(output) > OUTPUT_KEEP_CHARS:
                output = OUTPUT_DROPPED_MARKER + output[-OUTPUT_KEEP_CHARS:]
            self.queue.finish(entry_id, result.returncode, output)
            self.queue_changed()
        batch.finish(name, result)
        self.client.refresh()
        self._settle(batch)

    def _drop_bulk_entry(self, entry_id: int | None) -> None:
        if entry_id is not None:
            self.queue.drop(entry_id)

    def _settle(self, batch: BulkBatch) -> None:
        """Report a batch whose children have all ended; unmark what succeeded."""
        if not batch.done or batch not in self.bulk_batches:
            return
        self.bulk_batches.remove(batch)
        self.marked -= frozenset(batch.ok)
        if self.merge_pick is not None:
            # The bulk marks are parked while targets are picked: unmark there.
            self.merge_pick = replace(
                self.merge_pick, saved_marks=self.merge_pick.saved_marks - frozenset(batch.ok)
            )
        self.set_notice(batch.summary(), FAILURE_NOTICE_SECONDS if batch.failed else NOTICE_SECONDS)

    def _run_foreground(self, action: BulkAction) -> None:
        """One terminal hand-off running the CLI's own multi-target form per repo.

        Its questions (push source and action, merge targets) and its roll-up
        are the CLI's. A repo whose run exits 0 has its names unmarked.
        """
        runs = foreground_runs(self.groups, action)
        try:
            for run in runs:
                check_dashboard_command(list(run.argv), self.ssh_policy, transport=self.transport)
        except RouteError as exc:
            self.set_notice(str(exc))
            return
        full = [
            ActionRun(
                dact.addressed(list(run.argv), run.target.flags(), transport=self.transport),
                run.target.cwd(),
            )
            for run in runs
        ]

        def settled(outcome: ActionOutcome) -> None:
            codes = [r.status if r.status is not None else 1 for r in outcome.results]
            failed: dict[str, str] = {}
            # A run that could not start or was refused ends the sequence; the
            # runs before it did finish: honour them.
            last = outcome.results[-1] if outcome.results else None
            if last is not None and (last.error is not None or last.refused is not None):
                codes.pop()
                if len(codes) < len(runs):
                    failed[runs[len(codes)].prefix] = last.error or last.refused or "not run"
            ok = [n for run, c in zip(runs, codes, strict=False) if c == 0 for n in run.names]
            failed.update({r.prefix: f"exited {c}" for r, c in zip(runs, codes, strict=False) if c})
            self.marked -= frozenset(ok)
            batch = BulkBatch(action.verb, ok=ok, failed=failed, skipped=dict(action.skipped))
            self.set_notice(batch.summary(), FAILURE_NOTICE_SECONDS if failed else NOTICE_SECONDS)
            self.client.refresh()

        self._start_actions(
            full,
            [r.target for r in runs],
            "output",
            action.verb,
            None,
            settled=settled,
            commands=[f"jailbee {dact.command_label(list(run.argv))}" for run in runs],
            targets=[run.prefix for run in runs],
        )

    def toggle_mark(self, name: str) -> None:
        """Mark ``name`` for a bulk action, or unmark it."""
        self.marked = self.marked ^ {name}

    def extend_marks(self, step: int) -> None:
        """Shift+up/down: mark the row left and the row reached; headers are passed over."""
        if (name := container_of(self.selected)) is not None:
            self.marked |= {name}
        self.move(step)
        if (name := container_of(self.selected)) is not None:
            self.marked |= {name}

    def select(self, row: Row) -> None:
        """Put the cursor on ``row`` if it is on screen."""
        if row in self.rows:
            self.selected = row
            self.sel_index = self.rows.index(row)

    def move(self, step: int) -> None:
        """Move the cursor ``step`` rows."""
        self.selected = move_selection(self.rows, self.selected, step)
        if self.selected in self.rows:
            self.sel_index = self.rows.index(self.selected)

    def scroll_columns(self, step: int) -> None:
        """Scroll the columns after the first by ``step``."""
        # Clamp before stepping too: a resize since the last frame
        # may have reduced the scrollable range.
        self.column_offset = self._clamped(self._clamped(self.column_offset) + step)

    def activate(self) -> None:
        """Enter on the selected row: its repo menu or its container menu."""
        if self.selected is not None and self.selected.kind == "repo":
            self.overlay = self._selection_menu()
        else:
            if self.marked:
                self.overlay = self.bulk_menu()
                return
            self.overlay = self._selection_menu()
            container = container_of(self.selected)
            if self.overlay is None and container is not None:
                note = view_only_note(self.groups, container)
                self.set_notice(note or f"No actions available for '{container}'")

    def _selection_menu(self) -> MenuState | RepoMenuState | None:
        """The menu Enter would open on the selected row (None: nothing to show)."""
        if self.selected is not None and self.selected.kind == "repo":
            return open_repo_menu(
                self.groups,
                self.selected.key,
                self.folded,
                ssh_policy=self.ssh_policy,
                transport=self.transport,
                all_groups=self.all_groups,
                remote=self.remote,
                resumable_repos=self.resumable_repos,
            )
        return open_menu(
            self.groups,
            container_of(self.selected),
            remote=self.remote,
            ssh_policy=self.ssh_policy,
            transport=self.transport,
            folded=self.folded,
            all_groups=self.all_groups,
            resumable_repos=self.resumable_repos,
        )

    def open_menu_for_letter(self, char: str) -> bool:
        """Open the selected row's menu when ``char`` is one of its entries' own letters.

        A menu letter typed in the table is Enter plus that letter, so the menu
        is the one place that knows what a row offers. Marked container rows
        offer the bulk list. Silent when nothing owns the letter.
        """
        if self.overlay is not None or self.merge_pick is not None:
            return False
        if self.marked and self.selected is not None and self.selected.kind != "repo":
            if char not in BULK_KEYS.values() and char != MOUNTS_KEY:
                return False
            picker = self.bulk_menu()
            if picker is None or char not in (e.key for e in picker.entries):
                return False
            self.overlay = picker
            return True
        if self.marked:
            return False
        menu = self._selection_menu()
        target = table_letter_target(menu, char) if menu is not None else None
        if menu is None or target is None:
            return False
        menu.start_group, menu.start_index = target
        menu.direct = True
        self.overlay = menu
        return True

    def click(
        self,
        hit: Hit | None,
        *,
        double: bool = False,
        right: bool = False,
        toggle: bool = False,
    ) -> None:
        """A click on ``hit`` (None: on nothing clickable). See the module's mouse rules.

        Ctrl+click (``toggle``) marks or unmarks a container row while nothing is open.
        """
        if hit is not None and hit.kind == "dismiss-update":
            self.dismiss_update_notice()
            return
        if hit is not None and hit.kind == "details-scroll":
            self.scroll_details(int(hit.args[0]), absolute=True)  # view state only: any mode
            return
        if self.merge_pick is not None:
            self._merge_pick_click(hit, toggle=toggle)
            return
        overlay = self.overlay
        if isinstance(overlay, OutboxState):
            if overlay.question is not None or (
                overlay.busy is not None and overlay.busy != OUTBOX_LOADING
            ):
                return  # a question or a running publish keeps the focus
        elif overlay is not None and not (
            isinstance(overlay, (MenuState, RepoMenuState, GlobalMenuState, Picker))
            or overlay == "help"
        ):
            return  # a prompt, the command line, settings, egress or accounts keep the focus
        if hit is not None and hit.kind == "global-menu":
            self.close_overlay()
            self.handle_key("global-menu")
            return
        if hit is not None and hit.kind == "queue":
            self.open_queue()
            return
        if hit is not None and hit.kind not in ("scroll", "sort") and not self._listed(hit):
            return  # stale: the row or repo left the listing since the frame was painted
        if hit is not None and hit.kind in ("advisory-run", "advisory-dismiss", "upgrade-all"):
            if overlay is not None:
                self.close_overlay()
            self._advisory_click(hit)
            return
        if toggle and overlay is None and hit is not None and hit.kind == "row":
            name = str(hit.args[0])
            self.toggle_mark(name)
            self.select(Row("container", name))
            return
        if overlay is not None:
            self.close_overlay()
        if hit is None:
            return
        if hit.kind == "scroll":
            if overlay is None:
                self.scroll_columns(int(hit.args[0]))
        elif hit.kind == "sort":
            if overlay is None:
                self.set_sort(click_sort(self.sort, str(hit.args[0]), now=_now()))
        elif hit.kind == "fold":
            if overlay is None:
                self.toggle_fold(str(hit.args[0]))
            else:
                self.select(Row("repo", str(hit.args[0])))
        else:
            self.select(Row("container" if hit.kind == "row" else "repo", str(hit.args[0])))
            if double or right:
                self.activate()

    def _advisory_click(self, hit: Hit) -> None:
        """A link on a repo's advisory block: run its action, dismiss it, or upgrade all."""
        prefix = str(hit.args[0])
        key = str(hit.args[1]) if len(hit.args) > 1 else ""
        if hit.kind == "advisory-dismiss":
            self.dismiss_advisory(prefix, key)
        elif hit.kind == "upgrade-all":
            self.overlay = dact.upgrade_all_picker(prefix, *dadv.upgrade_counts(self.all_groups))
        elif key == "apply":
            self.overlay = dact.apply_picker(prefix)
        elif key == "base-build":
            self.run_dashboard_command(prefix, "repo", dact.base_build_argv())

    def open_dismiss_picker(self, prefix: str) -> Picker | None:
        """The notices of ``prefix`` to choose from; None (with a notice) when it has none."""
        group = next((g for g in self.groups if g.prefix == prefix), None)
        if group is None or not group.advisories:
            self.set_notice("No notices to dismiss")
            return None
        return dact.dismiss_picker(prefix, group.advisories)

    def dismiss_advisory(self, prefix: str, key: str) -> None:
        """Mark the advisory the user saw read, as `jb dismiss` would.

        Dismissal writes the local state DB and is not a ``jb`` command, so
        `check_dashboard_command` does not gate it: refuse it over SSH here.
        """
        if self.transport != "none":
            return
        advisory = next(
            (a for g in self.groups if g.prefix == prefix for a in g.advisories if a.key == key),
            None,
        )
        if advisory is None:
            return
        try:
            dadv.dismiss_advisory(advisory)
        except Exception as exc:  # a locked state DB must not take the dashboard down
            self.set_notice(f"could not dismiss: {exc}")
            return
        self._dismissed.add((prefix, key))  # hidden on the next tick, not the next snapshot
        self.client.refresh()  # the next snapshot drops the block for every client

    def set_details_rows(self, rows: int | None) -> None:
        """Choose the details panel's height (``None``: the built-in one), kept in range."""
        if rows is not None:
            rows = max(MIN_DETAILS_ROWS, min(rows, max(self.details_room, MIN_DETAILS_ROWS)))
        if rows == self.details_rows:
            return
        self.details_rows = rows
        self.save_view()

    def cycle_details_side(self) -> None:
        """Move the details panel to the next side (bottom, right, auto), say where, persist."""
        index = DETAILS_SIDES.index(self.details_side)
        self.details_side = DETAILS_SIDES[(index + 1) % len(DETAILS_SIDES)]
        shown: str = self.details_side
        if shown == "auto":
            shown = f"{self.details_auto_side} (auto)"
        elif shown == "right" and not self.details_right_fits:
            shown = "right (too narrow, shown at the bottom)"
        self.set_notice(f"Details: {shown}")
        self.save_view()

    def set_details_cols(self, cols: int | None) -> None:
        """Choose the right panel's width (``None``: the built-in one), kept in range.

        The saved width is the user's intent; the frame clamps it to the room
        beside the table only when drawing. ``+``, ``-`` and a border drag ask
        for a width relative to the drawn one, so a request that reaches the
        room (``details_cols_room``) keeps a wider saved width, else saves the
        room: a narrow terminal never lowers a preference by itself. A request
        below the room is an explicit shrink and is saved as asked; ``=``
        (``None``) returns to the built-in width.
        """
        if cols is not None:
            room = max(self.details_cols_room, MIN_PANEL_COLS)
            cols = max(MIN_PANEL_COLS, min(cols, MAX_PANEL_COLS))
            if cols >= room:
                cols = max(room, self.details_cols or 0)
        if cols == self.details_cols:
            return
        self.details_cols = cols
        self.save_view()

    def resize_details(self, step: int) -> None:
        """Make the panel ``step`` bigger, from what it shows now; no panel, no change.

        On the right a step is :data:`DETAILS_COLS_STEP` columns, at the bottom a row.
        """
        if self.details_cols_shown:
            self.set_details_cols(self.details_cols_shown + step * DETAILS_COLS_STEP)
        elif self.details_shown:
            self.set_details_rows(self.details_shown + step)

    def scroll_details(self, step: int, *, absolute: bool = False) -> None:
        """Scroll the details panel ``step`` rows (``absolute``: to row ``step``), kept in range."""
        target = step if absolute else self.details_scroll + step
        self.details_scroll = max(0, min(target, self.details_furthest))

    def dismiss_update_notice(self) -> None:
        """Dismiss the advertised release, as `jb dismiss update` would.

        Works in any mode, an overlay or the merge-target pick included: the
        row sits outside the table, and a click on it is never a table click.
        """
        notice = self.update
        if notice is None:
            return
        try:
            dismiss_update(notice)
        except Exception as exc:  # a locked state DB must not take the dashboard down
            self.set_notice(f"could not dismiss the update notice: {exc}")
            return
        self.update = None
        self.client.refresh()  # the next snapshot drops the row for every client

    def _listed(self, hit: Hit) -> bool:
        """Whether a row, heading or fold marker still names something on screen."""
        name = str(hit.args[0]) if hit.args else ""
        if hit.kind == "row":
            return Row("container", name) in self.rows
        return any(group.prefix == name for group in self.groups)

    def wheel_columns(self, step: int) -> None:
        """Shift+wheel or a sideways wheel over the table: columns, while no overlay is open."""
        if self.overlay is None:
            self.scroll_columns(step)

    def toggle_fold(self, prefix: str | None = None) -> None:
        """Fold or unfold ``prefix`` (default: the selected repo) and park the cursor on it."""
        prefix = prefix if prefix is not None else fold_target(self.groups, self.selected)
        if prefix is None:
            return
        self.folded = toggle_folded(self.folded, prefix)
        self._recompute_shown()
        # The container rows just vanished under the cursor; park it on the
        # header rather than letting reconcile_selection pick a neighbour repo.
        self.selected = Row("repo", prefix)
        self.save_view()

    def _fold_repo(self, *, fold: bool) -> bool:
        """Fold (``fold``) or unfold the repo header under the cursor; False if nothing changed."""
        if self.selected is None or self.selected.kind != "repo":
            return False
        if fold and self.column_offset > 0:
            return False  # scrolled right: ← first scrolls back
        prefix = fold_target(self.groups, self.selected)
        if prefix is None or (prefix in self.folded) == fold:
            return False
        self.toggle_fold(prefix)
        return True

    # -- merge-target mode ------------------------------------------------

    def _listed_container(self, name: str) -> tuple[RepoGroup, ContainerInfo] | None:
        return next(
            ((g, c) for g in self.groups for c in g.containers if c.name == name),
            None,
        )

    def _listed_names(self) -> list[str]:
        return [c.name for g in self.groups for c in g.containers]

    def _merge_eligible(self, pick: MergePick, name: str) -> bool:
        """Whether ``name`` can be a target of ``pick``.

        The CLI's rule (`cli._eligible_merge_containers`: running, not mount
        mode), narrowed to the sources' repo and never a source itself.
        """
        if name in pick.sources:
            return False
        found = self._listed_container(name)
        if found is None:
            return False
        group, info = found
        return group.prefix == pick.prefix and info.state == "Running" and info.mode != "mount"

    def merge_target_eligible(self, name: str) -> bool:
        """Whether ``name`` can be picked as a merge target now (False outside the mode)."""
        return self.merge_pick is not None and self._merge_eligible(self.merge_pick, name)

    def begin_merge_pick(self, sources: Sequence[str]) -> None:
        """Enter the merge-target mode for ``sources``, or notice why it cannot start.

        The bulk marks are parked until the mode ends; keep the cursor's
        position, moving to a nearby eligible row only when necessary.
        """
        found = [self._listed_container(name) for name in sources]
        infos = [item for item in found if item is not None]
        if not infos or len(infos) != len(found):
            self.set_notice("Merge source is gone")
            return
        prefixes = {group.prefix for group, _info in infos}
        if len(prefixes) != 1:
            self.set_notice("Merge sources must be in one repo")
            return
        wanted = set(sources)
        pick = MergePick(
            prefixes.pop(),
            tuple(name for name in self._listed_names() if name in wanted),
            saved_marks=self.marked,
        )
        eligible = [name for name in self._listed_names() if self._merge_eligible(pick, name)]
        if not eligible:
            self.set_notice("No running clone-mode container to merge into")
            return
        on_screen = [name for name in eligible if Row("container", name) in self.rows]
        if not on_screen:
            self.set_notice(f"Unfold '{pick.prefix}' to pick a merge target")
            return
        self.merge_pick = pick
        self.marked = frozenset()
        self.notice = None  # the mode's own line takes the notice slot
        self._snap_merge_cursor()

    def _display_container_names(self, text: str) -> str:
        """Convert standalone identity tokens once, preserving paths and aliases."""
        repos: dict[str, set[str]] = {}
        for group in self.groups:
            for container in group.containers:
                repos.setdefault(container.display_name, set()).add(group.prefix)
        names = {
            c.name: f"{group.prefix}/{c.shown_name}"
            if len(repos[c.display_name]) > 1
            else c.shown_name
            for group in self.groups
            for c in group.containers
        }

        def display(match: re.Match[str]) -> str:
            token = match.group()
            word = token.rstrip(".:")
            return names.get(word, word) + token[len(word) :]

        return re.sub(
            r"(['\"])(?:jailbee|jb)\s+.*?\1|[\w./\\:@%+~-]+",
            lambda match: match.group() if match.group(1) else display(match),
            text,
        )

    def _merge_display(self, names: Sequence[str]) -> str:
        """``names`` as the table shows them, comma-separated."""

        def short(name: str) -> str:
            found = self._listed_container(name)
            return found[1].shown_name if found is not None else name

        return ", ".join(short(n) for n in names)

    def _merge_pick_line(self, pick: MergePick) -> str:
        targets = [name for name in self._listed_names() if name in pick.targets]
        return (
            f"Merge {self._merge_display(pick.sources)} into: "
            f"{self._merge_display(targets) or '—'}   {MERGE_PICK_KEYS}"
        )

    def _merge_pick_key(self, key: str) -> None:
        """A key while picking merge targets; anything not listed here is ignored."""
        pick = self.merge_pick
        assert pick is not None
        if key in ("up", "down"):
            self._merge_move(-1 if key == "up" else 1)
        elif key == "space":
            name = container_of(self.selected)
            if name is not None and self._merge_eligible(pick, name):
                self.merge_pick = replace(pick, targets=pick.targets ^ {name})
        elif key == "enter":
            self._finish_merge_pick()
        elif key == "cancel":
            self.merge_pick = None
            self.marked = pick.saved_marks
            self.set_notice("Merge cancelled")
        elif key in ("scroll-left", "scroll-right"):
            self.scroll_columns(1 if key == "scroll-right" else -1)
        elif key == "refresh":
            self.client.refresh()

    def _merge_move(self, step: int) -> None:
        """Move to the next target-eligible row ``step``'s way; stay put when there is none."""
        index = self.rows.index(self.selected) if self.selected in self.rows else self.sel_index
        index += step
        while 0 <= index < len(self.rows):
            row = self.rows[index]
            if row.kind == "container" and self.merge_target_eligible(row.key):
                self.select(row)
                return
            index += step

    def _snap_merge_cursor(self) -> None:
        """Keep an eligible cursor, otherwise try the next target row, then the previous."""
        if self.merge_pick is None:
            return
        name = container_of(self.selected)
        if name is not None and self.merge_target_eligible(name):
            return
        before = self.selected
        self._merge_move(1)
        if self.selected == before:
            self._merge_move(-1)

    def _merge_pick_click(self, hit: Hit | None, *, toggle: bool) -> None:
        """A click while picking: a target row is selected (Ctrl: toggled), nothing opens."""
        if hit is None:
            return
        if hit.kind == "scroll":
            self.scroll_columns(int(hit.args[0]))
            return
        if hit.kind != "row" or not self._listed(hit):
            return
        name = str(hit.args[0])
        pick = self.merge_pick
        if pick is None or not self._merge_eligible(pick, name):
            return
        self.select(Row("container", name))
        if toggle:
            self.merge_pick = replace(pick, targets=pick.targets ^ {name})

    def _finish_merge_pick(self) -> None:
        """Enter: merge into the marked targets, or the cursor row when none is marked."""
        pick = self.merge_pick
        assert pick is not None
        targets = pick.targets
        if not targets:
            name = container_of(self.selected)
            if name is None or not self._merge_eligible(pick, name):
                self.set_notice("No merge target is highlighted")
                return
            targets = frozenset({name})
        ordered = [name for name in self._listed_names() if name in targets]
        question = f"Merge {self._merge_display(pick.sources)} into {self._merge_display(ordered)}?"
        argv = [
            "merge",
            *pick.sources,
            *[a for t in ordered for a in ("--into", t)],
            "--no-confirm",
        ]
        # The mode stays up behind the question, so "No" goes back to picking.
        self.overlay = Picker(
            "merge-confirm",
            question,
            (PickerEntry("No", "no"), PickerEntry("Yes, merge", "yes")),
            carry=tuple(argv),
        )

    def _run_merge(self, pick: MergePick, argv: list[str]) -> None:
        """Run the confirmed merge and leave the mode."""
        ordered = [a for prev, a in pairwise(argv) if prev == "--into"]
        self.merge_pick = None
        self.marked = pick.saved_marks
        # "report": a clean merge returns straight to the table, so the notice
        # is what says it happened; a warning or failure keeps the output up.

        def merged(rc: int | None) -> None:
            if rc == 0:
                # As a foreground bulk run does: what succeeded is unmarked.
                self.marked -= frozenset(pick.sources)
                self.set_notice(
                    f"Merged {self._merge_display(pick.sources)} into "
                    f"{self._merge_display(ordered)}"
                )

        self.run_dashboard_command(pick.sources[0], "container", argv, style="report", then=merged)

    def _prune_merge_pick(self, listed: set[str]) -> None:
        """After a refresh: drop vanished sources and targets, or end the mode with none left."""
        pick = self.merge_pick
        if pick is None:
            return
        sources = tuple(name for name in pick.sources if name in listed)
        saved = pick.saved_marks & listed
        if not sources:
            self.merge_pick = None
            self.marked = saved
            self.set_notice("Merge cancelled: source is gone")
            return
        pick = replace(pick, sources=sources, saved_marks=saved)
        self.merge_pick = replace(
            pick,
            targets=frozenset(name for name in pick.targets if self._merge_eligible(pick, name)),
        )
