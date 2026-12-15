"""Schema and migration tests for jailbee.db."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from jailbee.db import CURRENT_SCHEMA_VERSION


def test_pool_ip_composite_primary_key() -> None:
    from jailbee.db.models import PoolIP

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 5, 19, 17, 0, 0, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            PoolIP(
                container_prefix="SampleApp",
                hostname="github.com",
                ip="140.82.121.3",
                first_seen=now,
                last_seen=now,
            )
        )
        s.add(
            PoolIP(
                container_prefix="SampleApp",
                hostname="github.com",
                ip="140.82.121.4",
                first_seen=now,
                last_seen=now,
            )
        )
        s.commit()
        rows = s.exec(select(PoolIP)).all()
    assert len(rows) == 2


def test_refresh_state_primary_key_is_container_prefix() -> None:
    from jailbee.db.models import RefreshState

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime.now(UTC)
    with Session(engine) as s:
        s.add(
            RefreshState(
                container_prefix="SampleApp",
                last_refresh_at=now,
                last_refresh_status="ok",
            )
        )
        s.commit()
        got = s.get(RefreshState, "SampleApp")
    assert got is not None
    assert got.last_refresh_status == "ok"


def test_registered_repo_holds_path_and_prefix() -> None:
    from jailbee.db.models import RegisteredRepo

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime.now(UTC)
    with Session(engine) as s:
        s.add(
            RegisteredRepo(
                container_prefix="SampleApp",
                repo_root="/home/u/dev/SampleApp",
                registered_at=now,
            )
        )
        s.commit()
        got = s.get(RegisteredRepo, "SampleApp")
    assert got is not None
    assert got.repo_root == "/home/u/dev/SampleApp"
    assert got.last_refresh_at is None


def test_get_engine_creates_db_and_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    from jailbee.db import get_engine
    from jailbee.db.models import SchemaMeta

    engine = get_engine()
    assert (tmp_path / "jailbee" / "state.sqlite").exists()

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
    assert meta is not None
    assert meta.version == CURRENT_SCHEMA_VERSION


def test_schema_mismatch_drops_and_recreates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    from jailbee.db import _ensure_schema, get_engine
    from jailbee.db.models import PoolIP, SchemaMeta

    engine = get_engine()
    now = datetime(2026, 5, 19, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            PoolIP(
                container_prefix="X",
                hostname="h",
                ip="1.2.3.4",
                first_seen=now,
                last_seen=now,
            )
        )
        s.commit()
        # Simulate old schema version on disk
        meta = s.get(SchemaMeta, 1)
        assert meta is not None
        meta.version = 0
        s.add(meta)
        s.commit()

    # Re-bootstrap should detect mismatch and wipe
    _ensure_schema(engine)
    with Session(engine) as s:
        rows = s.exec(select(PoolIP)).all()
        meta = s.get(SchemaMeta, 1)
    assert rows == []
    assert meta is not None
    assert meta.version == CURRENT_SCHEMA_VERSION


def _register(engine, prefix: str = "alpha") -> None:
    from jailbee.db.models import RegisteredRepo

    with Session(engine) as s:
        s.add(
            RegisteredRepo(
                container_prefix=prefix,
                repo_root=f"/home/u/{prefix}",
                registered_at=datetime(2026, 5, 19, tzinfo=UTC),
            )
        )
        s.commit()


def _set_version(engine, version: int) -> None:
    from jailbee.db.models import SchemaMeta

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        assert meta is not None
        meta.version = version
        s.add(meta)
        s.commit()


def test_a_newer_schema_is_used_as_is_never_wiped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Running an older jailbee against a newer DB must not destroy state.

    This is the everyday case for anyone who switches branches or rolls a
    release back, and the registry it used to drop is not regenerable: the
    dashboard then files every repo but the current directory's under a
    view-only "(orphan)" group, and the refresh timer stops refreshing them,
    with nothing said. Migrations are additive, so a newer schema is a
    superset this version can read and write.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    from jailbee.db import CURRENT_SCHEMA_VERSION, _ensure_schema, get_engine
    from jailbee.db.models import RegisteredRepo, SchemaMeta

    engine = get_engine()
    _register(engine)
    _set_version(engine, CURRENT_SCHEMA_VERSION + 1)

    _ensure_schema(engine)

    with Session(engine) as s:
        assert [r.container_prefix for r in s.exec(select(RegisteredRepo)).all()] == ["alpha"]
        meta = s.get(SchemaMeta, 1)
    assert meta is not None
    assert meta.version == CURRENT_SCHEMA_VERSION + 1, "the newer version must not be walked back"


def test_unreachable_version_keeps_a_backup_of_the_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reset stays for a version no migration chain can reach, but it may
    not be the end of the data: a copy is kept next to the database."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    from jailbee.db import _ensure_schema, get_engine
    from jailbee.db.models import RegisteredRepo

    engine = get_engine()
    _register(engine)
    _set_version(engine, 0)  # below the first migration step: unreachable

    _ensure_schema(engine)

    with Session(engine) as s:
        assert s.exec(select(RegisteredRepo)).all() == []

    (backup,) = list((tmp_path / "jailbee").glob("state.sqlite.bak-v*"))
    saved = create_engine(f"sqlite:///{backup}")
    with Session(saved) as s:
        assert [r.container_prefix for r in s.exec(select(RegisteredRepo)).all()] == ["alpha"]


def test_a_second_reset_does_not_clobber_the_first_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    from jailbee.db import _ensure_schema, get_engine

    engine = get_engine()
    _register(engine, "alpha")
    _set_version(engine, 0)
    _ensure_schema(engine)

    _register(engine, "beta")
    _set_version(engine, 0)
    _ensure_schema(engine)

    backups = sorted((tmp_path / "jailbee").glob("state.sqlite.bak-v*"))
    assert len(backups) == 2, f"expected both backups kept, got {backups}"


def test_get_engine_is_cached_so_the_schema_check_runs_once_per_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker,
) -> None:
    """A long-running process must not re-bootstrap the schema forever.

    `dashboard.registered_repo_roots` calls `get_engine` on every refresh
    tick, so an unbounded re-check meant a dashboard left open across an
    upgrade kept applying its own (older) idea of the schema to a database a
    newer jailbee had already migrated — the loop that emptied the repo
    registry. One check per process also drops a `create_all` round-trip from
    every tick.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    import jailbee.db as db

    spy = mocker.spy(db, "_ensure_schema")
    first = db.get_engine()
    second = db.get_engine()

    assert first is second
    assert spy.call_count == 1


def test_get_engine_caches_per_database_not_globally(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two state dirs are two databases — the cache is keyed by path."""
    import jailbee.db as db

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "a"))
    first = db.get_engine()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "b"))
    second = db.get_engine()

    assert first is not second
    assert (tmp_path / "a" / "jailbee" / "state.sqlite").exists()
    assert (tmp_path / "b" / "jailbee" / "state.sqlite").exists()


def test_state_dir_respects_xdg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "custom"))

    from jailbee.db import state_dir

    assert state_dir() == tmp_path / "custom" / "jailbee"


def test_state_dir_default_when_xdg_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    from jailbee.db import state_dir

    assert state_dir() == tmp_path / ".local" / "state" / "jailbee"


def test_state_dir_uses_jailbee_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    from jailbee.db import state_dir

    assert state_dir() == tmp_path / "jailbee"


def test_background_op_kind_defaults_to_create() -> None:
    from jailbee.db.models import JOB_CREATE, JOB_DESTROY, BackgroundJob

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 6, 4, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            BackgroundJob(
                container_name="sampleapp-a",
                container_prefix="sampleapp",
                phase="starting",
                pid=1,
                log_path="/l",
                started_at=now,
                updated_at=now,
            )
        )
        s.add(
            BackgroundJob(
                container_name="sampleapp-b",
                container_prefix="sampleapp",
                phase="stopping",
                pid=2,
                log_path="/l",
                op_kind=JOB_DESTROY,
                started_at=now,
                updated_at=now,
            )
        )
        s.commit()
        a = s.get(BackgroundJob, "sampleapp-a")
        b = s.get(BackgroundJob, "sampleapp-b")
    assert a is not None and a.op_kind == JOB_CREATE
    assert b is not None and b.op_kind == JOB_DESTROY
    assert (JOB_CREATE, JOB_DESTROY) == ("create", "destroy")


def test_v1_db_migrates_to_current_preserving_data() -> None:
    """An existing v1 DB (background_op without op_kind) is migrated in
    place straight to the current schema version: op_kind is added,
    existing rows keep their data, and unrelated tables (registered_repo)
    survive."""
    from sqlalchemy import text

    from jailbee.db import _ensure_schema
    from jailbee.db.models import RegisteredRepo, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 6, 4, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=1))
        s.add(
            RegisteredRepo(
                container_prefix="sampleapp",
                repo_root="/r",
                registered_at=now,
            )
        )
        s.commit()
    # Simulate the v1 table shape: drop the op_kind column.
    # Pass timestamps as ISO strings — sqlite3's default datetime adapter is
    # deprecated in Python 3.12+, and the test only reads op_kind back.
    iso = now.isoformat()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE background_op DROP COLUMN op_kind")
        conn.exec_driver_sql(
            "INSERT INTO background_op "
            "(container_name, container_prefix, phase, pid, log_path, "
            " started_at, updated_at) "
            "VALUES ('sampleapp-old', 'sampleapp', 'creating', 5, '/l', :n, :n)",
            {"n": iso},
        )

    _ensure_schema(engine)

    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(background_op)")}
        kind = conn.execute(
            text("SELECT op_kind FROM background_op WHERE container_name='sampleapp-old'")
        ).scalar_one()
    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "sampleapp")
    assert "op_kind" in cols
    assert kind == "create"  # back-filled default
    # v1 -> current: _ensure_schema always migrates to CURRENT_SCHEMA_VERSION,
    # not just the next version, so this lands on 6 (v2's op_kind step, v3's
    # no-op gui_state guard, v4's card_style/collapsed_repos columns, v5's
    # no-op repo_upgrade_state guard, and v6's view_prefs copy step), not 2.
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
    assert repo is not None  # unrelated data preserved (non-destructive)


def test_migrate_to_v2_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v2

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)  # op_kind already present
    with engine.begin() as conn:
        _migrate_to_v2(conn)  # must not raise on an already-migrated table
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(background_op)")}
    assert "op_kind" in cols


def test_repo_upgrade_state_primary_key_is_container_prefix() -> None:
    from jailbee.db.models import RepoUpgradeState

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 8, 25, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            RepoUpgradeState(
                container_prefix="sampleapp",
                base_build_version="1.0.0",
                base_build_observed=False,
                apply_version="1.0.0",
                apply_observed=True,
                updated_at=now,
            )
        )
        s.commit()
        got = s.get(RepoUpgradeState, "sampleapp")
    assert got is not None
    assert got.base_build_observed is False
    assert got.apply_observed is True
    assert got.updated_at == now


def test_v4_db_migrates_to_current_adding_repo_upgrade_state() -> None:
    """An existing v4 DB gains the new table and lands on the current version
    without losing unrelated data. `create_all` makes the table;
    `_migrate_to_v5` only lets the version bump — the same shape as v3's
    gui_state step."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import RegisteredRepo, RepoUpgradeState, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 8, 25, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=4))
        s.add(RegisteredRepo(container_prefix="sampleapp", repo_root="/r", registered_at=now))
        s.commit()
    # Simulate the v4 shape: the table did not exist yet.
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE repo_upgrade_state")

    _ensure_schema(engine)

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "sampleapp")
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
        assert repo is not None, "unrelated data preserved (non-destructive)"
        s.add(
            RepoUpgradeState(
                container_prefix="sampleapp",
                base_build_version="1.0.0",
                base_build_observed=True,
                apply_version="1.0.0",
                apply_observed=True,
                updated_at=now,
            )
        )
        s.commit()


def test_migrate_to_v5_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v5

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)  # table already present
    with engine.begin() as conn:
        _migrate_to_v5(conn)  # must not raise on an already-migrated DB
        sql = "SELECT name FROM sqlite_master WHERE type='table'"
        names = {row[0] for row in conn.exec_driver_sql(sql)}
    assert "repo_upgrade_state" in names


def test_view_prefs_rows_are_independent_per_frontend() -> None:
    from jailbee.db.models import ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(ViewPrefs(frontend="tui", columns='["name","state"]'))
        s.add(ViewPrefs(frontend="web", columns='["name","ip"]'))
        s.commit()
        tui = s.get(ViewPrefs, "tui")
        web = s.get(ViewPrefs, "web")
    assert tui is not None and tui.columns == '["name","state"]'
    assert web is not None and web.columns == '["name","ip"]'


def test_host_setup_state_is_a_singleton_with_empty_timestamps() -> None:
    """A fresh row owes both the hint and the setup run — neither has happened."""
    from jailbee.db.models import HostSetupState

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    with Session(engine) as s:
        s.add(HostSetupState(id=1))
        s.commit()
        row = s.get(HostSetupState, 1)

    assert row is not None
    assert row.setup_at is None
    assert row.setup_version is None
    assert row.hint_shown_at is None


def test_host_setup_state_keeps_utc_timestamps() -> None:
    from jailbee.db.models import HostSetupState

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 8, 26, 9, 30, tzinfo=UTC)
    with Session(engine) as s:
        s.add(HostSetupState(id=1, setup_at=now, setup_version="1.2.0", hint_shown_at=now))
        s.commit()
        row = s.get(HostSetupState, 1)

    assert row is not None
    assert row.setup_at == now
    assert row.hint_shown_at == now


def test_v6_db_migrates_to_current_adding_host_setup_state() -> None:
    """An existing v6 DB gains the new table and lands on the current version
    without losing unrelated data. `create_all` makes the table;
    `_migrate_to_v7` only lets the version bump — the same shape as v5."""
    from jailbee.db import CURRENT_SCHEMA_VERSION, _ensure_schema
    from jailbee.db.models import HostSetupState, RegisteredRepo, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 8, 26, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=6))
        s.add(RegisteredRepo(container_prefix="sampleapp", repo_root="/r", registered_at=now))
        s.commit()
    # Simulate the v6 shape: the table did not exist yet.
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE host_setup_state")

    _ensure_schema(engine)

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "sampleapp")
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
        assert repo is not None, "unrelated data preserved (non-destructive)"
        s.add(HostSetupState(id=1, setup_version="1.2.0", setup_at=now))
        s.commit()


def test_migrate_to_v7_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v7

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)  # table already present
    with engine.begin() as conn:
        _migrate_to_v7(conn)  # must not raise on an already-migrated DB
        sql = "SELECT name FROM sqlite_master WHERE type='table'"
        names = {row[0] for row in conn.exec_driver_sql(sql)}
    assert "host_setup_state" in names


def test_v7_db_migrates_to_current_adding_egress_override() -> None:
    """An existing v7 DB gains the new table and lands on the current version
    without losing unrelated data. `create_all` makes the table;
    `_migrate_to_v8` only lets the version bump — the same shape as v7.

    v7 was claimed by two branches at once (`host_setup_state` here,
    `egress_override` on the egress-override branch); a DB stamped v7 by
    either of them converges on the same schema, because both steps are
    no-op guards and `create_all` supplies whichever table is missing.
    """
    from jailbee.db import CURRENT_SCHEMA_VERSION, _ensure_schema
    from jailbee.db.models import EgressOverride, RegisteredRepo, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 8, 26, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=7))
        s.add(RegisteredRepo(container_prefix="sampleapp", repo_root="/r", registered_at=now))
        s.commit()
    # Simulate the v7 shape written by the *other* branch: the table is absent.
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE egress_override")

    _ensure_schema(engine)

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "sampleapp")
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
        assert repo is not None, "unrelated data preserved (non-destructive)"
        s.add(EgressOverride(container_prefix="sampleapp", entry="nexus.corp:443", added_at=now))
        s.commit()


def test_migrate_to_v8_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v8

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)  # table already present
    with engine.begin() as conn:
        _migrate_to_v8(conn)  # must not raise on an already-migrated DB
        sql = "SELECT name FROM sqlite_master WHERE type='table'"
        names = {row[0] for row in conn.exec_driver_sql(sql)}
    assert "egress_override" in names


def test_v9_db_migrates_to_v10_adding_synthetic_config() -> None:
    """An existing v9 DB (registered_repo without synthetic_config) is
    migrated in place straight to the current version: v10 adds the column,
    a pre-existing row is back-filled to false — every repo registered
    before v10 had a config file — and unrelated data (the row itself)
    survives. Re-running the bootstrap is a no-op."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import RegisteredRepo, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 9, 4, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=9))
        s.commit()
    # Simulate the v9 registered_repo shape: drop synthetic_config, then
    # insert a row the way a v9-era app would have written it (no
    # synthetic_config column at all).
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE registered_repo DROP COLUMN synthetic_config")
        conn.exec_driver_sql(
            "INSERT INTO registered_repo "
            "(container_prefix, repo_root, registered_at, last_refresh_at) "
            "VALUES ('myrepo', '/tmp/myrepo', :n, NULL)",
            {"n": now.isoformat()},
        )

    _ensure_schema(engine)

    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(registered_repo)")}
    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "myrepo")
    assert "synthetic_config" in cols
    assert repo is not None
    assert repo.synthetic_config is False  # back-filled default
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION

    # Idempotency: re-running the bootstrap must not error or change state.
    _ensure_schema(engine)
    with Session(engine) as s:
        meta2 = s.get(SchemaMeta, 1)
    assert meta2 is not None and meta2.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v10_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v10

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    # Restore the pre-v10 physical shape so the guard is actually exercised,
    # the same way test_migrate_to_v4_is_idempotent restores collapsed_repos.
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE registered_repo DROP COLUMN synthetic_config")
        _migrate_to_v10(conn)
        _migrate_to_v10(conn)  # must not raise on an already-migrated table
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(registered_repo)")}
    assert "synthetic_config" in cols


def test_dismissed_notice_composite_primary_key() -> None:
    """One key may be dismissed in several scopes: `legacy-chrome-block` can
    apply to the global config and to a repo's own file at the same time, and
    they are two separate decisions."""
    from jailbee.db.models import DismissedNotice

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 9, 17, 12, 0, 0, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            DismissedNotice(
                scope="/home/u/.config/jailbee/global.yaml",
                key="legacy-chrome-block",
                fingerprint="",
                version="1.3.2",
                dismissed_at=now,
            )
        )
        s.add(
            DismissedNotice(
                scope="/home/u/proj/.jailbee/config.yaml",
                key="legacy-chrome-block",
                fingerprint="",
                version="1.3.2",
                dismissed_at=now,
            )
        )
        s.commit()
        rows = s.exec(select(DismissedNotice)).all()
    assert len(rows) == 2


def test_dismissed_notice_round_trips_utc() -> None:
    """`dismissed_at` is what doctor reports; SQLite drops tzinfo without the
    TypeDecorator, and a naive datetime would break any later comparison."""
    from jailbee.db.models import DismissedNotice

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)

    now = datetime(2026, 9, 17, 12, 0, 0, tzinfo=UTC)
    with Session(engine) as s:
        s.add(
            DismissedNotice(
                scope="myrepo",
                key="apply",
                fingerprint="1.3.2",
                version="1.3.2",
                dismissed_at=now,
            )
        )
        s.commit()
    with Session(engine) as s:
        row = s.get(DismissedNotice, ("myrepo", "apply"))
    assert row is not None
    assert row.dismissed_at == now
    assert row.dismissed_at.tzinfo is not None


def test_v10_db_migrates_to_v11_adding_dismissed_notice() -> None:
    """An existing v10 DB (no `dismissed_notice` table) is migrated in place.
    The table is new, so `create_all` makes it and `_migrate_to_v11` only lets
    the version advance; unrelated data survives."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import RegisteredRepo, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 9, 17, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=10))
        s.add(
            RegisteredRepo(
                container_prefix="myrepo",
                repo_root="/tmp/myrepo",
                registered_at=now,
                last_refresh_at=None,
            )
        )
        s.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE dismissed_notice")

    _ensure_schema(engine)

    with engine.connect() as conn:
        tables = {
            row[0]
            for row in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")
        }
    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        repo = s.get(RegisteredRepo, "myrepo")
    assert "dismissed_notice" in tables
    assert repo is not None  # unrelated data survived
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v11_is_idempotent() -> None:
    """A no-op version guard must stay a no-op when the chain is replayed."""
    from jailbee.db import _migrate_to_v11

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v11(conn)
        _migrate_to_v11(conn)


def test_v13_db_migrates_view_prefs_and_preserves_existing_values() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=13))
        session.add(ViewPrefs(frontend="tui", columns='["name"]', folded_repos='["alpha"]'))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN hidden_repos")
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN show_empty_repos")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.columns == '["name"]'
    assert row.folded_repos == '["alpha"]'
    assert row.show_empty_repos is True
    assert row.hidden_repos is None
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None and row.columns == '["name"]'
    assert row.folded_repos == '["alpha"]'
    assert row.show_empty_repos is True and row.hidden_repos is None
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v14_db_gains_show_details_defaulting_true() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=14))
        session.add(ViewPrefs(frontend="tui", columns='["name"]', show_empty_repos=False))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN show_details")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.show_details is True
    assert row.columns == '["name"]' and row.show_empty_repos is False
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v15_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v15

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v15(conn)
        _migrate_to_v15(conn)


def test_v15_db_gains_columns_version_defaulting_zero() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=15))
        session.add(ViewPrefs(frontend="web", columns='["name", "mem"]', show_details=False))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN columns_version")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.columns_version == 0
    assert row.columns == '["name", "mem"]' and row.show_details is False
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v16_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v16

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v16(conn)
        _migrate_to_v16(conn)


def test_v16_db_gains_the_sort_columns() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=16))
        session.add(ViewPrefs(frontend="tui", columns='["name", "state"]', columns_version=1))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN sort_field")
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN sort_desc")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.sort_field is None and row.sort_desc is False
    assert row.columns == '["name", "state"]' and row.columns_version == 1
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v17_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v17

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v17(conn)
        _migrate_to_v17(conn)


def test_v17_db_gains_show_system_defaulting_true() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=17))
        session.add(ViewPrefs(frontend="tui", columns='["name"]', show_details=False))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN show_system")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.show_system is True
    assert row.columns == '["name"]' and row.show_details is False
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v18_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v18

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v18(conn)
        _migrate_to_v18(conn)


def test_v18_db_gains_details_rows_unset() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=18))
        session.add(ViewPrefs(frontend="tui", columns='["name"]', show_details=False))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN details_rows")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert row.details_rows is None
    assert row.columns == '["name"]' and row.show_details is False
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_migrate_to_v19_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v19

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v19(conn)
        _migrate_to_v19(conn)


def test_migrate_to_v20_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v20

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v20(conn)
        _migrate_to_v20(conn)


def test_v20_database_migrates_to_v21_with_seed_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import GoldenSeedState, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=20))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE golden_seed_state")

    _ensure_schema(engine)

    with Session(engine) as session:
        meta = session.get(SchemaMeta, 1)
        state = GoldenSeedState(
            alias="sampleapp--golden",
            container_prefix="sampleapp",
            seeded_at=datetime(2026, 11, 6, tzinfo=UTC),
            source="seed-container",
            outcome="seeded",
            image_count=3,
            size_bytes=4096,
        )
        session.add(state)
        session.commit()
        loaded = session.get(GoldenSeedState, "sampleapp--golden")
        version = meta.version if meta is not None else None

    assert version == CURRENT_SCHEMA_VERSION
    assert loaded is not None
    assert loaded.seeded_at == datetime(2026, 11, 6, tzinfo=UTC)


def test_v21_db_drops_the_retired_sent_record_table_and_keeps_other_rows() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=21))
        session.add(ViewPrefs(frontend="tui", columns='["name"]'))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE sent_record (id INTEGER PRIMARY KEY, url TEXT)")
        conn.exec_driver_sql("INSERT INTO sent_record (url) VALUES ('https://x')")

    _ensure_schema(engine)
    with engine.begin() as conn:
        tables = {
            row[0]
            for row in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")
        }
    with Session(engine) as session:
        meta = session.get(SchemaMeta, 1)
        prefs = session.get(ViewPrefs, "tui")
    assert "sent_record" not in tables
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
    assert prefs is not None and prefs.columns == '["name"]'


def test_migrate_to_v22_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v22

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        _migrate_to_v22(conn)
        _migrate_to_v22(conn)  # no table left to drop: must not raise


def test_v22_database_migrates_to_v23_with_the_web_session_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, WebSession

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=22))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE web_session")

    _ensure_schema(engine)

    stamp = datetime(2026, 11, 21, tzinfo=UTC)
    with Session(engine) as session:
        session.add(
            WebSession(token_hash="h", device_name="boox", created_at=stamp, last_used_at=stamp)
        )
        session.commit()
        meta = session.get(SchemaMeta, 1)
        row = session.exec(select(WebSession)).one()
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
    assert row.device_name == "boox"


def test_v23_database_migrates_to_v24_with_the_web_auth_tables() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, WebAuthEvent, WebAuthSetting, WebTotpKey

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=23))
        session.commit()
    with engine.begin() as conn:
        for table in ("web_auth_setting", "web_totp_key", "web_auth_event"):
            conn.exec_driver_sql(f"DROP TABLE {table}")

    _ensure_schema(engine)

    stamp = datetime(2026, 11, 21, tzinfo=UTC)
    with Session(engine) as session:
        session.add(WebAuthSetting(key="pin_enabled", value="false"))
        session.add(WebTotpKey(name="phone", secret="S", created_at=stamp))
        session.add(WebAuthEvent(at=stamp, event="login", method="pin", device_name="boox"))
        session.commit()
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
        assert session.exec(select(WebTotpKey)).one().name == "phone"
        assert session.exec(select(WebAuthEvent)).one().at == stamp


def test_v24_database_migrates_to_v25_with_the_container_session_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import ContainerSession, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=24))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE container_session")

    _ensure_schema(engine)

    stamp = datetime(2026, 11, 21, tzinfo=UTC)
    with Session(engine) as session:
        session.add(
            ContainerSession(
                container_name="alpha-1",
                container_uuid="u-1",
                agent="claude",
                session_id="s-1",
                first_seen=stamp,
                last_seen=stamp,
            )
        )
        session.commit()
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
        assert session.exec(select(ContainerSession)).one().last_seen == stamp


def test_v25_database_migrates_to_v26_with_the_login_link_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, WebLoginLink

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=25))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE web_login_link")

    _ensure_schema(engine)

    with Session(engine) as session:
        session.add(WebLoginLink(token_hash="h", expires_at=datetime(2026, 11, 21, tzinfo=UTC)))
        session.commit()
        assert session.exec(select(WebLoginLink)).one().token_hash == "h"


def test_v26_database_migrates_to_v27_with_the_fido2_key_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, WebFido2Key

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=26))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE web_fido2_key")

    _ensure_schema(engine)

    with Session(engine) as session:
        session.add(
            WebFido2Key(
                name="yubikey",
                credential_id=b"id",
                credential_data=b"data",
                rp_id="jb.example.com",
                created_at=datetime(2026, 11, 21, tzinfo=UTC),
            )
        )
        session.commit()
        assert session.exec(select(WebFido2Key)).one().rp_id == "jb.example.com"
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v27_database_migrates_to_v28_with_the_session_info_cache_table() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, SessionInfoRow

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=27))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE session_info_cache")

    _ensure_schema(engine)

    with Session(engine) as session:
        session.add(
            SessionInfoRow(
                path="/h/projects/-p/s.jsonl",
                size=10,
                mtime_ns=2**62,
                format=1,
                session_id="s",
                title="t",
            )
        )
        session.commit()
        assert session.exec(select(SessionInfoRow)).one().mtime_ns == 2**62
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v29_database_migrates_background_spawned_by() -> None:
    from jailbee.db import _ensure_schema, _migrate_to_v30
    from jailbee.db.models import BackgroundJob, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=29))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE background_op DROP COLUMN spawned_by")

    _ensure_schema(engine)
    with engine.begin() as conn:
        _migrate_to_v30(conn)
        _migrate_to_v30(conn)

    with Session(engine) as session:
        job = BackgroundJob(
            container_name="alpha-child",
            container_prefix="alpha",
            phase="starting",
            pid=1,
            log_path="/tmp/job.log",
            started_at=datetime(2026, 11, 24, tzinfo=UTC),
            updated_at=datetime(2026, 11, 24, tzinfo=UTC),
            spawned_by="alpha-parent",
        )
        session.add(job)
        session.commit()
        assert session.get(BackgroundJob, "alpha-child").spawned_by == "alpha-parent"
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v28_database_migrates_to_v29_with_where_each_session_started() -> None:
    from jailbee.db import _ensure_schema, _migrate_to_v29
    from jailbee.db.models import SchemaMeta, SessionInfoRow

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=28))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE session_info_cache DROP COLUMN cwd")
        conn.exec_driver_sql("ALTER TABLE session_info_cache DROP COLUMN git_branch")

    _ensure_schema(engine)
    with engine.begin() as conn:
        _migrate_to_v29(conn)  # the step itself is idempotent
        _migrate_to_v29(conn)

    with Session(engine) as session:
        session.add(
            SessionInfoRow(
                path="/h/projects/-p/s.jsonl",
                size=10,
                mtime_ns=1,
                format=2,
                session_id="s",
                title="t",
                cwd="/p",
                git_branch="main",
            )
        )
        session.commit()
        row = session.exec(select(SessionInfoRow)).one()
        assert (row.cwd, row.git_branch) == ("/p", "main")
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v30_database_preserves_existing_data_and_adds_action_entries() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=30))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS action_entry")
        conn.exec_driver_sql("CREATE TABLE preserved (value TEXT)")
        conn.exec_driver_sql("INSERT INTO preserved VALUES ('kept')")
    _ensure_schema(engine)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT value FROM preserved").scalar_one() == "kept"
        assert conn.exec_driver_sql("SELECT count(*) FROM action_entry").scalar_one() == 0
    with Session(engine) as session:
        assert session.get(SchemaMeta, 1).version == CURRENT_SCHEMA_VERSION


_WEB_NOTIFICATION_TABLES = (
    "web_notification_settings",
    "web_push_subscriptions",
    "web_push_receipts",
)


def _web_notification_rows(engine) -> dict[str, int]:  # type: ignore[no-untyped-def]
    with engine.connect() as conn:
        return {
            table: conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
            for table in _WEB_NOTIFICATION_TABLES
        }


def _add_login_with_notification_state(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO web_session (id, token_hash, device_name, created_at, last_used_at) "
            "VALUES (7, 'h', 'phone', '2026-11-28 00:00:00', '2026-11-28 00:00:00')"
        )
        conn.exec_driver_sql("INSERT INTO web_notification_settings VALUES (7, '{}')")
        conn.exec_driver_sql("INSERT INTO web_push_subscriptions VALUES (7, '{}')")
        conn.exec_driver_sql("INSERT INTO web_push_receipts VALUES (7, 'https://e', 'tag')")


@pytest.mark.parametrize("start", ["fresh", 35])
def test_schema_owns_web_notification_tables_and_login_cleanup(start) -> None:  # type: ignore[no-untyped-def]
    """The stores create no schema: the versioned schema does, triggers included."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    if start != "fresh":
        SQLModel.metadata.create_all(engine)
        with engine.begin() as conn:
            for table in _WEB_NOTIFICATION_TABLES:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
            for trigger in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            ).scalars():
                conn.exec_driver_sql(f"DROP TRIGGER {trigger}")
        with Session(engine) as session:
            session.add(SchemaMeta(id=1, version=start))
            session.commit()
    _ensure_schema(engine)
    _add_login_with_notification_state(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM web_session WHERE id = 7")
    assert _web_notification_rows(engine) == dict.fromkeys(_WEB_NOTIFICATION_TABLES, 0)
    with Session(engine) as session:
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION >= 36


def test_removing_a_push_subscription_removes_its_receipts() -> None:
    from jailbee.db import _ensure_schema

    engine = create_engine("sqlite:///:memory:")
    _ensure_schema(engine)
    _add_login_with_notification_state(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM web_push_subscriptions WHERE session_id = 7")
    assert _web_notification_rows(engine)["web_push_receipts"] == 0


def _tables(conn) -> set[str]:
    sql = "SELECT name FROM sqlite_master WHERE type='table'"
    return {row[0] for row in conn.exec_driver_sql(sql)}


def test_v37_database_drops_gui_state_and_qt_view_prefs() -> None:
    """The Qt dashboard's window state is gone: the table and the `qt` view
    preferences are removed, the terminal's and the web's are untouched."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import RegisteredRepo, SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    now = datetime(2026, 11, 30, tzinfo=UTC)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=37))
        s.add(RegisteredRepo(container_prefix="p", repo_root="/r", registered_at=now))
        s.add(ViewPrefs(frontend="tui", columns='["name","state"]', folded_repos='["a"]'))
        s.add(ViewPrefs(frontend="qt", columns='["name","ip"]', folded_repos='["b"]'))
        s.add(ViewPrefs(frontend="web", columns='["name"]'))
        s.commit()
    # The 1.x shape: the table existed and held the Qt window's row.
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE gui_state (id INTEGER PRIMARY KEY, layout VARCHAR, "
            "card_style VARCHAR, collapsed_repos VARCHAR)"
        )
        conn.exec_driver_sql("INSERT INTO gui_state VALUES (1, 'table', 'compact', NULL)")

    _ensure_schema(engine)

    with engine.connect() as conn:
        assert "gui_state" not in _tables(conn)
    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
        frontends = {row.frontend for row in s.exec(select(ViewPrefs)).all()}
        tui = s.get(ViewPrefs, "tui")
        repo = s.get(RegisteredRepo, "p")
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION
    assert frontends == {"tui", "web"}
    assert tui is not None
    assert tui.columns == '["name","state"]'
    assert tui.folded_repos == '["a"]'
    assert repo is not None

    _ensure_schema(engine)  # replaying the chain is a no-op
    with engine.connect() as conn:
        assert "gui_state" not in _tables(conn)


def test_a_v2_database_without_gui_state_still_migrates_to_current() -> None:
    """The v3/v4/v6 steps once built and filled `gui_state`; with the table
    gone from the models, replaying them on an old database must not fail."""
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(SchemaMeta(id=1, version=2))
        s.commit()

    _ensure_schema(engine)

    with Session(engine) as s:
        meta = s.get(SchemaMeta, 1)
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v39_database_gains_the_session_lock_columns_and_keeps_its_sessions() -> None:
    from jailbee.db import _ensure_schema, _migrate_to_v40
    from jailbee.db.models import SchemaMeta, WebSession

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        for name in (
            "lock_pin_hash",
            "lock_idle_seconds",
            "lock_last_activity_at",
            "lock_forced_at",
            "lock_failures",
        ):
            conn.exec_driver_sql(f"ALTER TABLE web_session DROP COLUMN {name}")
        conn.exec_driver_sql(
            "INSERT INTO web_session (token_hash, device_name, created_at, last_used_at) "
            "VALUES ('h', 'tablet', '2026-11-24 00:00:00', '2026-11-24 00:00:00')"
        )
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=39))
        session.commit()

    _ensure_schema(engine)
    with engine.begin() as conn:
        _migrate_to_v40(conn)

    with Session(engine) as session:
        row = session.exec(select(WebSession)).one()
        assert row.device_name == "tablet"
        assert row.lock_pin_hash is None and row.lock_idle_seconds is None
        assert row.lock_forced_at is None and row.lock_last_activity_at is None
        assert row.lock_failures is None
        row.lock_forced_at = datetime(2026, 11, 24, tzinfo=UTC)
        row.lock_failures = 2
        session.add(row)
        session.commit()
        session.refresh(row)
        assert row.lock_forced_at == datetime(2026, 11, 24, tzinfo=UTC)
        meta = session.get(SchemaMeta, 1)
        assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION


def test_v40_database_gains_pid_start_and_keeps_its_jobs() -> None:
    """#210: existing job rows survive with no recorded start (never read as reused)."""
    from jailbee.db import _ensure_schema, _migrate_to_v41
    from jailbee.db.models import BackgroundJob, SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE background_op DROP COLUMN pid_start")
        conn.exec_driver_sql(
            "INSERT INTO background_op (container_name, container_prefix, phase, pid, "
            "log_path, op_kind, started_at, updated_at) VALUES ('app-a', 'app', 'starting', "
            "4242, '/tmp/a.log', 'create', '2026-11-24 00:00:00', '2026-11-24 00:00:00')"
        )
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=40))
        session.commit()

    _ensure_schema(engine)
    with engine.begin() as conn:
        _migrate_to_v41(conn)  # idempotent

    with Session(engine) as session:
        row = session.exec(select(BackgroundJob)).one()
        assert row.pid == 4242 and row.pid_start is None
        row.pid_start = 123
        session.add(row)
        session.commit()
        session.refresh(row)
        assert row.pid_start == 123


def test_v43_database_gains_display_modes_and_keeps_preferences() -> None:
    from jailbee.db import CURRENT_SCHEMA_VERSION, _ensure_schema
    from jailbee.db.models import SchemaMeta
    from jailbee.db.view_prefs import load_view_state

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN display_modes")
        conn.exec_driver_sql(
            "INSERT INTO view_prefs (frontend, columns) VALUES ('web', '[\"name\"]')"
        )
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=43))
        session.commit()
    _ensure_schema(engine)
    state = load_view_state(engine, "web")
    assert state.columns == ("name",)
    assert state.display_modes == ()
    with Session(engine) as session:
        assert session.get(SchemaMeta, 1).version == CURRENT_SCHEMA_VERSION


@pytest.mark.parametrize("version", [44, None], ids=["upgraded", "fresh"])
def test_session_info_fallback_column_defaults_for_older_writers(version: int | None) -> None:
    from jailbee.db import CURRENT_SCHEMA_VERSION, _ensure_schema
    from jailbee.db.models import SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    insert = """
        INSERT INTO session_info_cache (path, size, mtime_ns, format, session_id, title, models)
        VALUES (?, 42, 123, 3, 'session', 'Old title', '[]')
    """
    if version is not None:
        SQLModel.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE session_info_cache DROP COLUMN title_is_fallback")
            conn.exec_driver_sql(insert, ("/before.jsonl",))
        with Session(engine) as session:
            session.add(SchemaMeta(id=1, version=version))
            session.commit()

    _ensure_schema(engine)
    with engine.begin() as conn:
        cols = {
            row[1]: row for row in conn.exec_driver_sql("PRAGMA table_info(session_info_cache)")
        }
        assert "title_is_fallback" in cols
        assert cols["title_is_fallback"][2:5] == ("BOOLEAN", 1, "0")
        conn.exec_driver_sql(insert, ("/after.jsonl",))
        rows = list(
            conn.exec_driver_sql(
                "SELECT path, title, title_is_fallback FROM session_info_cache ORDER BY path"
            )
        )
        assert rows == [("/after.jsonl", "Old title", 0)] + (
            [("/before.jsonl", "Old title", 0)] if version is not None else []
        )
    with Session(engine) as session:
        assert session.get(SchemaMeta, 1).version == CURRENT_SCHEMA_VERSION


def test_v45_db_gains_the_details_side_as_bottom_and_no_chosen_width() -> None:
    from jailbee.db import _ensure_schema
    from jailbee.db.models import SchemaMeta, ViewPrefs

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=45))
        session.add(ViewPrefs(frontend="tui", columns='["name"]', details_rows=7))
        session.commit()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN details_side")
        conn.exec_driver_sql("ALTER TABLE view_prefs DROP COLUMN details_cols")

    _ensure_schema(engine)
    with Session(engine) as session:
        row = session.get(ViewPrefs, "tui")
        meta = session.get(SchemaMeta, 1)
    assert row is not None
    assert (row.details_side, row.details_cols) == ("bottom", None)
    assert row.columns == '["name"]' and row.details_rows == 7
    assert meta is not None and meta.version == CURRENT_SCHEMA_VERSION == 47


def test_migrate_to_v46_is_idempotent() -> None:
    from jailbee.db import _migrate_to_v46

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _migrate_to_v46(conn)
        _migrate_to_v46(conn)
