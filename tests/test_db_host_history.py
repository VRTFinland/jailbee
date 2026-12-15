"""The host history store: metric-keyed samples, read by window, pruned at 24 h."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlmodel import SQLModel

from jailbee.db import _ensure_schema
from jailbee.db.host_history import RETENTION, prune, read_since, record

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "state.db"


@pytest.fixture
def engine(path):
    engine = create_engine(f"sqlite:///{path}")
    _ensure_schema(engine)
    return engine


def test_reads_the_window_in_time_order_without_other_metrics(engine):
    record(engine, T0 + timedelta(seconds=60), {"load1": 3.0, "cpus": 8})
    record(engine, T0, {"load1": 1.5, "cpus": 8})
    record(engine, T0 - timedelta(hours=1), {"load1": 9.0})
    record(engine, T0 + timedelta(seconds=30), {"mem": 42.0})

    assert read_since(engine, "load1", T0) == [
        (T0, 1.5),
        (T0 + timedelta(seconds=60), 3.0),
    ]
    assert [s.value for s in read_since(engine, "cpus", T0 - timedelta(days=1))] == [8, 8]


def test_read_orders_by_time_not_by_insertion_or_index(engine):
    # The (metric, ts) index happens to return rows in time order; without it
    # SQLite scans in insertion order, so only an explicit ORDER BY passes.
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP INDEX ix_host_history_metric_ts")
    for seconds, value in ((90, 4.0), (0, 1.0), (60, 3.0), (30, 2.0)):
        record(engine, T0 + timedelta(seconds=seconds), {"load1": value})

    samples = read_since(engine, "load1", T0)

    assert [s.at for s in samples] == sorted(s.at for s in samples)
    assert [s.value for s in samples] == [1.0, 2.0, 3.0, 4.0]


def test_prune_drops_samples_older_than_retention(engine):
    assert RETENTION == timedelta(hours=24)
    now = T0 + timedelta(days=2)
    record(engine, now - RETENTION - timedelta(seconds=1), {"load1": 1.0, "cpus": 4})
    record(engine, now - RETENTION + timedelta(seconds=1), {"load1": 2.0, "cpus": 4})

    prune(engine, now)

    since = now - timedelta(days=7)
    assert [s.value for s in read_since(engine, "load1", since)] == [2.0]
    assert [s.value for s in read_since(engine, "cpus", since)] == [4]


def test_samples_survive_a_reconnect(engine, path):
    record(engine, T0, {"load1": 0.5})
    engine.dispose()

    again = create_engine(f"sqlite:///{path}")
    _ensure_schema(again)
    assert read_since(again, "load1", T0 - timedelta(minutes=1)) == [(T0, 0.5)]


def test_invalid_rows_are_skipped_with_a_warning(engine, caplog):
    record(engine, T0, {"load1": 1.0})
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO host_history (metric, ts, value) VALUES ('load1', ?, 'busy')",
            ((T0 + timedelta(seconds=30)).timestamp(),),
        )
        conn.exec_driver_sql(
            "INSERT INTO host_history (metric, ts, value) VALUES ('load1', ?, 9e999)",
            ((T0 + timedelta(seconds=60)).timestamp(),),
        )

    assert read_since(engine, "load1", T0) == [(T0, 1.0)]
    assert "Skipping invalid host history" in caplog.text


def test_v45_database_gains_the_history_table():
    from sqlmodel import Session

    from jailbee.db import CURRENT_SCHEMA_VERSION
    from jailbee.db.models import SchemaMeta

    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE host_history")
    with Session(engine) as session:
        session.add(SchemaMeta(id=1, version=45))
        session.commit()

    _ensure_schema(engine)

    record(engine, T0, {"load1": 2.0})
    assert read_since(engine, "load1", T0) == [(T0, 2.0)]
    with engine.begin() as conn:
        indexes = [row[1] for row in conn.exec_driver_sql("PRAGMA index_list(host_history)")]
    assert any("metric" in name and "ts" in name for name in indexes)
    with Session(engine) as session:
        assert session.get(SchemaMeta, 1).version == CURRENT_SCHEMA_VERSION == 46
