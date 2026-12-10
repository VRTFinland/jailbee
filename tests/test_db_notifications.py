"""The notification producer's durable state: atomic replace, cheap when unchanged."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event

from jailbee.db import _ensure_schema
from jailbee.db.notifications import load, load_cursors, save
from jailbee.state_service.protocol import UserNotification


def notice(key: str, title: str = "Needs attention") -> UserNotification:
    return UserNotification(
        key=key,
        type="waiting",
        container="alpha-one",
        session=None,
        title=title,
        body=None,
        created_at=datetime(2026, 11, 28, tzinfo=UTC),
    )


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    return engine


def test_save_replaces_entries_and_cursors(engine):
    save(engine, [notice("a"), notice("b")], {"spool": 1})
    save(engine, [notice("b", "Changed"), notice("c")], {"spool": 2})

    assert sorted((entry.key, entry.title) for entry in load(engine)) == [
        ("b", "Changed"),
        ("c", "Needs attention"),
    ]
    assert load_cursors(engine) == {"spool": 2}


def test_cooling_expiry_survives_persistence_and_state_wire(engine):
    from jailbee.state_service.protocol import Notifications, decode, encode

    expiry = datetime(2026, 11, 28, 12, 5, tzinfo=UTC)
    cooling = replace(notice("cool"), type="cache_cooling", stale_after=expiry)
    save(engine, [cooling])
    restored = load(engine)
    assert restored[0].stale_after == expiry
    assert decode(encode(Notifications(restored))).entries[0].stale_after == expiry


def test_saving_one_change_among_many_writes_only_that_row(engine):
    entries = [notice(f"n{i}") for i in range(50)]
    save(engine, entries, {"spool": 1})
    writes: list[str] = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_: (
            writes.append(statement)
            if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
            else None
        ),
    )

    save(engine, [replace(entries[0], resolved=True), *entries[1:]], {"spool": 1})

    assert len(writes) == 1
    assert next(entry for entry in load(engine) if entry.key == "n0").resolved is True
