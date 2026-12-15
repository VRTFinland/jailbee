"""SQLite-backed runtime state for jailbee (pool, registered repos, refresh log).

The database lives at `${XDG_STATE_HOME:-~/.local/state}/jailbee/state.sqlite`.
Schema is bootstrapped on first connection. Forward migrations are applied in
place (non-destructive, bar v22's drop of the retired `sent_record` table). A
*newer* database than this version knows about is used as-is — migrations are
additive, so it is a superset (an older version recreates a dropped table
empty) — because the
alternative, resetting it, silently destroys state that cannot be rebuilt (see
`_ensure_schema`). Only a version no migration chain can reach still falls back
to a drop-and-recreate, and that one keeps a copy of the database first.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session, SQLModel, create_engine

from jailbee.db.models import HostNetworkDefault as HostNetworkDefault
from jailbee.db.models import SchemaMeta

log = logging.getLogger(__name__)

# Parallel branches that each add a migration tend to pick the same N. Git
# merges the constant cleanly (both wrote the same literal), so the lost
# `_MIGRATIONS` step is silent: keep one at N, renumber the other to N+1,
# bump this, and register the step.
CURRENT_SCHEMA_VERSION = 47


def state_dir() -> Path:
    """Return the jailbee state directory under XDG_STATE_HOME."""
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base) / "jailbee"
    return Path.home() / ".local" / "state" / "jailbee"


_ENGINES: dict[Path, Engine] = {}
_ENGINE_LOCK = threading.Lock()


def get_engine() -> Engine:
    """Return a SQLite engine for `state.sqlite`, bootstrapping it once.

    Cached per database path, for the lifetime of the process. Callers treat
    this as cheap — `jailbee.dashboard.model.registered_repo_roots` calls it on every
    refresh tick — and without the cache each of those calls opened a new
    connection pool *and* re-ran `_ensure_schema`, `create_all` included.

    Running the schema check once per process is also what keeps a stale
    process honest: a dashboard left open across an upgrade goes on serving
    the schema it started with instead of repeatedly re-asserting its own
    (older) idea of it over a database a newer jailbee has since migrated.
    Migrations are additive, so the rows and tables it did not create are
    simply invisible to it until it is restarted.

    Locked because both dashboards refresh from a worker thread while the
    UI thread reads the same database.
    """
    path = state_dir()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path = (path / "state.sqlite").resolve()
    with _ENGINE_LOCK:
        cached = _ENGINES.get(db_path)
        if cached is not None:
            return cached
        _make_private(path, db_path)
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"timeout": 30, "check_same_thread": False},
        )
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        _ensure_schema(engine)
        _ENGINES[db_path] = engine
        return engine


def _make_private(directory: Path, db_path: Path) -> None:
    """Make the state directory 0700 and the database files 0600, before first use.

    The database holds secrets (the web dashboard's TOTP keys), so no other
    local user may read it. Creates `db_path` empty if it is missing, so
    SQLite opens a file that is private from the start; SQLite gives the
    `-wal` and `-shm` files it creates later the database file's mode.
    Existing looser files, from before this rule, are tightened here.
    """
    directory.chmod(0o700)
    db_path.touch(mode=0o600, exist_ok=True)
    for name in (db_path.name, f"{db_path.name}-wal", f"{db_path.name}-shm"):
        sidecar = db_path.with_name(name)
        if sidecar.exists():
            sidecar.chmod(0o600)


def _migrate_to_v2(conn: Connection) -> None:
    """v1 -> v2: add background_op.op_kind, back-filling existing rows to
    'create'. Idempotent: a no-op if the column already exists."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(background_op)")}
    if "op_kind" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE background_op ADD COLUMN op_kind VARCHAR NOT NULL DEFAULT 'create'"
        )


def _migrate_to_v3(conn: Connection) -> None:
    """v2 -> v3: add the gui_state table. ``create_all`` (run before the
    migration loop in ``_ensure_schema``) already creates the new table, so
    this step is an idempotent no-op guard whose job is to let the version
    bump to 3, mirroring how fresh tables are handled elsewhere."""
    return None


def _migrate_to_v4(conn: Connection) -> None:
    """v3 -> v4: add gui_state.card_style and gui_state.collapsed_repos.
    Idempotent per-column: each ADD COLUMN is independently guarded by its
    own ``PRAGMA table_info`` check, so re-running is a no-op only where a
    column already exists — not a whole-step no-op if just one is missing."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(gui_state)")}
    if not cols:  # the table is gone from the models (see `_migrate_to_v38`)
        return
    if "card_style" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE gui_state ADD COLUMN card_style VARCHAR NOT NULL DEFAULT 'compact'"
        )
    if "collapsed_repos" not in cols:
        conn.exec_driver_sql("ALTER TABLE gui_state ADD COLUMN collapsed_repos VARCHAR")


def _migrate_to_v5(conn: Connection) -> None:
    """v4 -> v5: add the repo_upgrade_state table. ``create_all`` (run before
    the migration loop in ``_ensure_schema``) already creates the new table,
    so this step is an idempotent no-op guard whose job is to let the version
    bump to 5 — the same shape as ``_migrate_to_v3``."""
    return None


def _migrate_to_v6(conn: Connection) -> None:
    """v5 -> v6: move the Qt card view's folded set from
    ``gui_state.collapsed_repos`` into ``view_prefs('qt').folded_repos``.

    ``create_all`` (run before the migration loop in ``_ensure_schema``)
    already created ``view_prefs``, so this step only copies. It inserts
    only when no ``qt`` row exists: ``_ensure_schema`` re-runs the whole
    chain if the process dies before the version bump, and a second copy
    would revert folds the user has changed since. The physical
    ``gui_state.collapsed_repos`` column is deliberately left in place —
    SQLite column drops are avoidable here, and an unused nullable column
    is harmless.
    """
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(gui_state)")}
    if "collapsed_repos" not in cols:
        return
    conn.exec_driver_sql(
        "INSERT INTO view_prefs (frontend, columns, folded_repos) "
        "SELECT 'qt', NULL, collapsed_repos FROM gui_state "
        "WHERE id = 1 AND collapsed_repos IS NOT NULL "
        "  AND NOT EXISTS (SELECT 1 FROM view_prefs WHERE frontend = 'qt')"
    )


def _migrate_to_v7(conn: Connection) -> None:
    """v6 -> v7: add the host_setup_state table. ``create_all`` (run before
    the migration loop in ``_ensure_schema``) already creates the new table,
    so this step is an idempotent no-op guard whose job is to let the version
    bump to 7 — the same shape as ``_migrate_to_v5``."""
    return None


def _migrate_to_v8(conn: Connection) -> None:
    """v7 -> v8: add the egress_override table. ``create_all`` (run before the
    migration loop in ``_ensure_schema``) already creates the new table, so
    this step is an idempotent no-op guard whose job is to let the version
    bump to 8 — the same shape as ``_migrate_to_v7``.

    v7 was claimed independently by two branches (``host_setup_state`` and
    ``egress_override``); both steps are no-op guards, so a database already
    at v7 from either side converges here — ``create_all`` supplies whichever
    table it is missing.
    """
    return None


def _migrate_to_v9(conn: Connection) -> None:
    """v8 -> v9: added the claude_account_holding and claude_account_allow
    tables. Still a no-op guard whose only job is to let the version bump to 9.

    Both models were **removed** again before any release (the Claude account
    pool depended on `cswap` resolving its credential store the way Claude Code
    does, which it does not on the switch path — see
    `.local/superpowers/specs/2026-08-27-claude-shared-credentials-design.md`
    §9). ``create_all`` therefore no longer creates them, and a database that
    already has them keeps them as unused tables — the same choice
    ``_migrate_to_v6`` made for ``gui_state.collapsed_repos``. Dropping them
    would buy nothing and would have to be undone when the pool returns."""
    return None


def _migrate_to_v10(conn: Connection) -> None:
    """v9 -> v10: add `registered_repo.synthetic_config`.

    A real `ALTER TABLE`, not a no-op version guard like v7-v9: the column
    lands on a table that already exists, so `create_all` will not add it.
    Guarded by its own `PRAGMA table_info` check, like `_migrate_to_v4`, so
    replaying the chain is a no-op. Existing rows default to 0 — every repo
    registered before this version had a config file.
    """
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(registered_repo)")}
    if "synthetic_config" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE registered_repo ADD COLUMN synthetic_config BOOLEAN NOT NULL DEFAULT 0"
        )


def _migrate_to_v11(conn: Connection) -> None:
    """v10 -> v11: added the `dismissed_notice` table.

    A no-op version guard, like `_migrate_to_v7`-`v9` and unlike
    `_migrate_to_v10`: `_ensure_schema` runs `SQLModel.metadata.create_all`
    *before* the migration chain, so a table that is entirely new needs no DDL
    here. The entry exists only so the stored version can reach 11 through the
    chain — a gap no registered step can cross is what triggers the
    drop-and-recreate fallback, and that would cost the user their pool,
    registry and background-job state.
    """
    return None


def _migrate_to_v12(conn: Connection) -> None:
    """v11 -> v12: added the `update_check_state` table.

    Another no-op version guard, for the same reason as `_migrate_to_v11`:
    `create_all` has already made the table by the time the chain runs. Both
    branches that introduced these two tables numbered their step v11; the
    merge kept `dismissed_notice` at 11 and moved the update check to 12, so
    a database stamped at either version still walks an unbroken chain.
    """
    return None


def _migrate_to_v13(conn: Connection) -> None:
    """v12 -> v13 adds the host_network_default table via create_all."""
    return None


def _migrate_to_v14(conn: Connection) -> None:
    """v13 -> v14 adds per-front-end repository visibility preferences."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "show_empty_repos" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN show_empty_repos BOOLEAN NOT NULL DEFAULT 1"
        )
    if "hidden_repos" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN hidden_repos VARCHAR")


def _migrate_to_v15(conn: Connection) -> None:
    """v14 -> v15 adds the terminal dashboard's details-panel preference."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "show_details" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN show_details BOOLEAN NOT NULL DEFAULT 1"
        )


def _migrate_to_v16(conn: Connection) -> None:
    """v15 -> v16 adds the version of the dashboard column-set migrations a view has seen."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "columns_version" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN columns_version INTEGER NOT NULL DEFAULT 0"
        )


def _migrate_to_v17(conn: Connection) -> None:
    """v16 -> v17 adds the dashboards' row sort."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "sort_field" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN sort_field VARCHAR")
    if "sort_desc" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN sort_desc BOOLEAN NOT NULL DEFAULT 0"
        )


def _migrate_to_v18(conn: Connection) -> None:
    """v17 -> v18 adds the terminal dashboard's system-status-row preference."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "show_system" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN show_system BOOLEAN NOT NULL DEFAULT 1"
        )


def _migrate_to_v19(conn: Connection) -> None:
    """v18 -> v19 adds the terminal dashboard's chosen details-panel height."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "details_rows" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN details_rows INTEGER")


def _migrate_to_v20(conn: Connection) -> None:
    """v19 -> v20 adds the `sent_record` table (the outbox Sent log) via create_all."""
    return None


def _migrate_to_v21(conn: Connection) -> None:
    """v20 -> v21 adds `golden_seed_state` via create_all."""
    return None


def _migrate_to_v22(conn: Connection) -> None:
    """v21 -> v22 drops `sent_record`: the Sent log moved to the host outbox store.

    The one destructive step: its rows are not carried over (the upgrade note
    says so). An older jailbee on this database recreates the table empty via
    create_all and never reads what this one writes, so the drop stays safe
    across a downgrade.
    """
    conn.exec_driver_sql("DROP TABLE IF EXISTS sent_record")


def _migrate_to_v23(conn: Connection) -> None:
    """v22 -> v23 adds `web_session` (web dashboard logins) via create_all."""
    return None


def _migrate_to_v24(conn: Connection) -> None:
    """v23 -> v24 adds `web_auth_setting`, `web_totp_key` and `web_auth_event` via create_all."""
    return None


def _migrate_to_v25(conn: Connection) -> None:
    """v24 -> v25 adds `container_session` (agent sessions seen per container) via create_all."""
    return None


def _migrate_to_v26(conn: Connection) -> None:
    """v25 -> v26 adds `web_login_link` (one-time localhost login links) via create_all."""
    return None


def _migrate_to_v27(conn: Connection) -> None:
    """v26 -> v27 adds `web_fido2_key` (web dashboard security keys) via create_all."""
    return None


def _migrate_to_v28(conn: Connection) -> None:
    """v27 -> v28 adds `session_info_cache` (transcript list rows) via create_all."""
    return None


def _migrate_to_v30(conn: Connection) -> None:
    """v29 -> v30 adds the orchestrator reference to background create jobs."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(background_op)")}
    if "spawned_by" not in cols:
        conn.exec_driver_sql("ALTER TABLE background_op ADD COLUMN spawned_by VARCHAR")


def _migrate_to_v29(conn: Connection) -> None:
    """v28 -> v29 adds `session_info_cache.cwd` and `.git_branch`.

    Rows written before have neither; their `format` is older than the
    reader's, so they are read again anyway.
    """
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(session_info_cache)")}
    if "cwd" not in cols:
        conn.exec_driver_sql("ALTER TABLE session_info_cache ADD COLUMN cwd VARCHAR")
    if "git_branch" not in cols:
        conn.exec_driver_sql("ALTER TABLE session_info_cache ADD COLUMN git_branch VARCHAR")


def _migrate_to_v31(conn: Connection) -> None:
    """v30 -> v31 adds action_entry through create_all."""
    return None


def _migrate_to_v32(conn: Connection) -> None:
    """Add web card preferences without altering older frontends."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    for name in ("card_fields", "popup_fields"):
        if name not in cols:
            conn.exec_driver_sql(f"ALTER TABLE view_prefs ADD COLUMN {name} VARCHAR")


def _migrate_to_v33(conn: Connection) -> None:
    """Remember the card vocabulary used for saved web preferences."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "seen_card_fields" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN seen_card_fields VARCHAR")


def _migrate_to_v34(conn: Connection) -> None:
    """v33 -> v34 adds user_notification through create_all."""
    return None


def _migrate_to_v35(conn: Connection) -> None:
    """v34 -> v35 adds notification_source_cursor through create_all."""
    return None


def _migrate_to_v36(conn: Connection) -> None:
    """v35 -> v36 adds the web notification settings, push subscription and
    push receipt tables through create_all, and their login cleanup triggers.
    Idempotent: every trigger is ``IF NOT EXISTS``."""
    from jailbee.db.models import create_cleanup_triggers

    create_cleanup_triggers(conn)


def _migrate_to_v37(conn: Connection) -> None:
    """Add the web card sync variant; a missing value reads as the default."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "card_sync" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN card_sync VARCHAR")


def _migrate_to_v38(conn: Connection) -> None:
    """The Qt dashboard is gone: drop its ``gui_state`` table and its ``qt``
    view preferences. The terminal's and the web's rows are untouched; both
    statements are no-ops on a database that never had either."""
    conn.exec_driver_sql("DROP TABLE IF EXISTS gui_state")
    conn.exec_driver_sql("DELETE FROM view_prefs WHERE frontend = 'qt'")


def _migrate_to_v39(conn: Connection) -> None:
    """v38 -> v39 adds message_draft (shared web drafts) through create_all."""
    return None


WEB_SESSION_LOCK_COLUMNS = (
    ("lock_pin_hash", "VARCHAR"),
    ("lock_idle_seconds", "INTEGER"),
    ("lock_last_activity_at", "DATETIME"),
    ("lock_forced_at", "DATETIME"),
    ("lock_failures", "INTEGER"),
)


def _migrate_to_v40(conn: Connection) -> None:
    """v39 -> v40 adds the screen lock columns to ``web_session`` (#206), all
    nullable: an existing session has no lock. Idempotent: only missing
    columns are added."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(web_session)")}
    for name, sql_type in WEB_SESSION_LOCK_COLUMNS:
        if name not in cols:
            conn.exec_driver_sql(f"ALTER TABLE web_session ADD COLUMN {name} {sql_type}")


def _migrate_to_v41(conn: Connection) -> None:
    """v40 -> v41 adds ``background_op.pid_start`` (#210): the worker's kernel
    start time, so a recycled pid is told from the worker without a wall
    clock. Nullable: an existing row has none and is never read as reused.
    Idempotent."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(background_op)")}
    if cols and "pid_start" not in cols:
        conn.exec_driver_sql("ALTER TABLE background_op ADD COLUMN pid_start INTEGER")


def _migrate_to_v42(conn: Connection) -> None:
    """v41 -> v42 adds web_push_mutes through create_all."""


def _migrate_to_v43(conn: Connection) -> None:
    """v42 -> v43 adds recent_use (#239) through create_all."""


def _migrate_to_v44(conn: Connection) -> None:
    """v43 -> v44 adds web display mode preferences."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "display_modes" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN display_modes VARCHAR")


def _migrate_to_v45(conn: Connection) -> None:
    """Add the fallback marker to cached transcript metadata."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(session_info_cache)")}
    if "title_is_fallback" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE session_info_cache ADD COLUMN title_is_fallback BOOLEAN NOT NULL DEFAULT 0"
        )


def _migrate_to_v46(conn: Connection) -> None:
    """v45 -> v46 adds the terminal details panel's side and chosen width."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(view_prefs)")}
    if "details_side" not in cols:
        conn.exec_driver_sql(
            "ALTER TABLE view_prefs ADD COLUMN details_side VARCHAR NOT NULL DEFAULT 'bottom'"
        )
    if "details_cols" not in cols:
        conn.exec_driver_sql("ALTER TABLE view_prefs ADD COLUMN details_cols INTEGER")


def _migrate_to_v47(conn: Connection) -> None:
    """v46 -> v47 adds host_history (#271) through create_all."""


# target_version -> non-destructive migration step
_MIGRATIONS: dict[int, Callable[[Connection], None]] = {
    2: _migrate_to_v2,
    3: _migrate_to_v3,
    4: _migrate_to_v4,
    5: _migrate_to_v5,
    6: _migrate_to_v6,
    7: _migrate_to_v7,
    8: _migrate_to_v8,
    9: _migrate_to_v9,
    10: _migrate_to_v10,
    11: _migrate_to_v11,
    12: _migrate_to_v12,
    13: _migrate_to_v13,
    14: _migrate_to_v14,
    15: _migrate_to_v15,
    16: _migrate_to_v16,
    17: _migrate_to_v17,
    18: _migrate_to_v18,
    19: _migrate_to_v19,
    20: _migrate_to_v20,
    21: _migrate_to_v21,
    22: _migrate_to_v22,
    23: _migrate_to_v23,
    24: _migrate_to_v24,
    25: _migrate_to_v25,
    26: _migrate_to_v26,
    27: _migrate_to_v27,
    28: _migrate_to_v28,
    29: _migrate_to_v29,
    30: _migrate_to_v30,
    31: _migrate_to_v31,
    32: _migrate_to_v32,
    33: _migrate_to_v33,
    34: _migrate_to_v34,
    35: _migrate_to_v35,
    36: _migrate_to_v36,
    37: _migrate_to_v37,
    38: _migrate_to_v38,
    39: _migrate_to_v39,
    40: _migrate_to_v40,
    41: _migrate_to_v41,
    42: _migrate_to_v42,
    43: _migrate_to_v43,
    44: _migrate_to_v44,
    45: _migrate_to_v45,
    46: _migrate_to_v46,
    47: _migrate_to_v47,
}


def _backup_database(engine: Engine, from_version: int) -> Path | None:
    """Copy the database next to itself, returning the copy (None if in-memory).

    Uses SQLite's own backup API rather than `shutil.copy` because the
    database runs in WAL mode: copying the `.sqlite` file alone can leave
    committed rows behind in the `-wal` sidecar.

    Never overwrites an existing backup — a second reset from the same
    version would otherwise replace the copy holding the original data with
    a copy of the already-emptied one.
    """
    raw = engine.url.database
    if not raw or raw == ":memory:":
        return None
    src = Path(raw)
    if not src.exists():
        return None
    dest = src.with_name(f"{src.name}.bak-v{from_version}")
    n = 1
    while dest.exists():
        dest = src.with_name(f"{src.name}.bak-v{from_version}.{n}")
        n += 1
    source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    return dest


def _ensure_schema(engine: Engine) -> None:
    """Create missing tables; run forward migrations; reset only as a fallback.

    Fresh DBs get every table (with all current columns) from
    ``create_all``. An existing DB at an older version is migrated in place
    via ``_MIGRATIONS`` (non-destructive, except that v22 drops the retired
    `sent_record` table, whose Sent log moved to the host outbox store).

    A **newer** database is used exactly as it is. Every other migration is
    additive, and `create_all` recreates a dropped table, so a newer schema
    is a superset this version can read and write, and the version is
    deliberately left alone — walking it back would make the next newer
    jailbee re-run migrations over data that has already seen them.
    Resetting here used to be the behaviour, on the grounds that "pool data
    is regenerable from DNS"; that reasoning does not survive contact with
    the rest of the tables. `registered_repo` in particular is the
    dashboard's only way to map a container back to its repo and the
    refresh timer's only work list, and nothing rebuilds it: the loss shows
    up as every repo but the current directory's rendering as a view-only
    "(orphan)" group and as pools that quietly stop being refreshed, with
    no error anywhere. Downgrades are routine — a rollback, or a maintainer
    moving between branches — so this path must not be destructive.

    A version no chain of registered steps can reach (a gap) still falls
    back to the historical drop-and-recreate, but keeps a copy of the
    database first and says where it went.
    """
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        if meta is None:
            s.add(SchemaMeta(id=1, version=CURRENT_SCHEMA_VERSION))
            s.commit()
            return
        current = meta.version

    if current == CURRENT_SCHEMA_VERSION:
        return

    if current > CURRENT_SCHEMA_VERSION:
        log.warning(
            "db: %s is at schema v%d, newer than this jailbee (v%d) — using it as-is",
            engine.url.database,
            current,
            CURRENT_SCHEMA_VERSION,
        )
        return

    if current < CURRENT_SCHEMA_VERSION and all(
        v in _MIGRATIONS for v in range(current + 1, CURRENT_SCHEMA_VERSION + 1)
    ):
        # Each step in _MIGRATIONS MUST be idempotent: if the process
        # crashes between this block and the version-bump session below,
        # _ensure_schema re-runs all steps from `current` on next startup.
        with engine.begin() as conn:
            for v in range(current + 1, CURRENT_SCHEMA_VERSION + 1):
                _MIGRATIONS[v](conn)
        with Session(engine) as s:
            meta = s.get(SchemaMeta, 1)
            assert meta is not None
            meta.version = CURRENT_SCHEMA_VERSION
            s.add(meta)
            s.commit()
        return

    # Unreachable by forward migration (a gap in the chain): the historical
    # destructive reset, but not before a copy is put aside.
    backup = _backup_database(engine, current)
    log.warning(
        "db: schema v%d cannot be migrated to v%d — resetting the database%s",
        current,
        CURRENT_SCHEMA_VERSION,
        f"; previous contents saved to {backup}" if backup is not None else "",
    )
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=CURRENT_SCHEMA_VERSION))
        s.commit()
