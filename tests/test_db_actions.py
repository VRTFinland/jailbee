"""Compatibility of persisted action history across protocol upgrades."""

import json
from datetime import UTC, datetime

import pytest

from jailbee.db import actions
from jailbee.db.models import ActionEntryRow
from jailbee.state_service.protocol import ActionEntry


def test_merge_targets_survive_action_storage(db_engine):
    entry = ActionEntry(
        1,
        ["merge", "a"],
        "/repo",
        "a",
        "web",
        "web",
        "/repo",
        "r",
        merge_targets=["b"],
        request_id="tab-a-restart-uuid",
    )
    actions.save(db_engine, entry)
    saved = actions.load(db_engine)[0]
    assert saved.merge_targets == ["b"]
    assert saved.request_id == "tab-a-restart-uuid"


@pytest.mark.parametrize("version", [0, 1])
def test_load_preserves_legacy_critical_action_history(db_engine, db_session, version):
    finished_at = datetime.now(UTC)
    entry = {
        "entry_id": 42,
        "argv": ["merge", "alpha-a"],
        "cwd": "/repo/alpha",
        "target": "alpha-a",
        "critical": True,
        "origin": "old-dashboard",
        "transport": "none",
        "repo_root": "/repo/alpha",
        "prefix": "alpha",
        "output": "Merge completed\n",
        "status": 0,
        "finished": True,
        "state": "done",
        "finished_at": finished_at.isoformat(),
    }
    payload = {"type": "action_entry", **entry} if version == 0 else {"version": 1, "entry": entry}
    db_session.add(ActionEntryRow(entry_id=42, state="done", payload=json.dumps(payload)))
    db_session.commit()

    assert actions.load(db_engine) == [
        ActionEntry(
            entry_id=42,
            argv=["merge", "alpha-a"],
            cwd="/repo/alpha",
            target="alpha-a",
            origin="old-dashboard",
            transport="none",
            repo_root="/repo/alpha",
            prefix="alpha",
            output="Merge completed\n",
            status=0,
            finished=True,
            state="done",
            finished_at=finished_at,
        )
    ]
