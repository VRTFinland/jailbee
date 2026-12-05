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


def test_load_preserves_old_finished_archive_actions(db_engine):
    from datetime import timedelta

    old = datetime.now(UTC) - timedelta(days=8)
    for i, state in enumerate(("done", "cancelled", "failed"), 1):
        actions.save(
            db_engine,
            ActionEntry(
                i,
                ["test"],
                "/",
                "target",
                "web",
                "none",
                "/repo",
                "repo",
                finished=True,
                state=state,
                finished_at=old,
            ),
        )
    assert {entry.entry_id for entry in actions.load(db_engine)} == {1, 2, 3}


def test_prune_caps_failures_separately_per_repo_without_age_cutoff():
    from dataclasses import replace
    from datetime import timedelta

    now = datetime.now(UTC)
    entries = [
        ActionEntry(
            i,
            ["test"],
            "/",
            "target",
            "web",
            "none",
            "/repo",
            "repo",
            finished=True,
            state="failed" if i % 2 else "interrupted",
            finished_at=now - timedelta(days=30, seconds=i),
        )
        for i in range(150)
    ]
    entries += [
        replace(entry, entry_id=entry.entry_id + 200, repo_root="/other") for entry in entries[:150]
    ]
    entries += [
        replace(entry, entry_id=entry.entry_id + 400, state="done") for entry in entries[:150]
    ]
    entries += [replace(entries[0], entry_id=600, state="running", finished=False)]
    kept, evicted = actions.prune_finished(entries, now=now)
    assert {e.entry_id for e in kept} == set(range(100)) | set(range(200, 300)) | set(
        range(400, 500)
    ) | {600}
    assert evicted == set(range(100, 150)) | set(range(300, 350)) | set(range(500, 550))


def test_prune_preserves_failed_and_interrupted_beyond_age_and_count():
    from datetime import timedelta

    now = datetime.now(UTC)

    def entry(i, state, age):
        return ActionEntry(
            i,
            ["test"],
            "/",
            "target",
            "web",
            "none",
            "/repo",
            "repo",
            finished=True,
            state=state,
            finished_at=now - age,
        )

    entries = [entry(i, "done", timedelta(seconds=i)) for i in range(101)]
    entries += [
        entry(200, "failed", timedelta(days=8)),
        entry(201, "interrupted", timedelta(days=8)),
        entry(202, "done", timedelta(days=8)),
    ]
    kept, evicted = actions.prune_finished(entries, now=now)
    assert {e.entry_id for e in kept} == set(range(100)) | {200, 201}
    assert evicted == {100, 202}
