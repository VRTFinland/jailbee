"""Quota observations are bounded data, never paths or credentials."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jailbee import quota_records

SID = "569e3205-9e79-44d7-8aea-f91ebd716f8c"


def test_absent_windows_preserve_a_prior_observation(tmp_path: Path) -> None:
    data = {
        "session_id": SID,
        "rate_limits": {
            "five_hour": {"used_percentage": 91, "resets_at": 1999999999},
        },
    }
    quota_records.write_record(tmp_path, data, grant_fingerprint="a" * 64)
    path = quota_records.quota_path(tmp_path, SID)
    assert path is not None
    known = quota_records.read_record(path)
    assert known is not None and len(known.windows) == 1

    quota_records.write_record(
        tmp_path, {"session_id": SID, "rate_limits": {}}, grant_fingerprint="a" * 64
    )

    unknown = quota_records.read_record(path)
    assert unknown is not None
    assert unknown == known


def test_unchanged_windows_keep_their_observation_time(tmp_path: Path, mocker) -> None:
    clock = mocker.patch("jailbee.quota_records.datetime")
    clock.now.return_value = datetime(2026, 12, 1, tzinfo=UTC)
    clock.fromisoformat.side_effect = datetime.fromisoformat
    clock.fromtimestamp.side_effect = datetime.fromtimestamp
    data = {
        "session_id": SID,
        "rate_limits": {"five_hour": {"used_percentage": 60, "resets_at": 1999999999}},
    }
    quota_records.write_record(tmp_path, data, grant_fingerprint="a" * 64)
    path = quota_records.quota_path(tmp_path, SID)
    assert path is not None
    first = quota_records.read_record(path)
    assert first is not None
    clock.now.return_value = datetime(2026, 12, 3, tzinfo=UTC)
    quota_records.write_record(tmp_path, data, grant_fingerprint="a" * 64)
    assert quota_records.read_record(path) == first

    data["rate_limits"]["five_hour"]["used_percentage"] = 70
    quota_records.write_record(tmp_path, data, grant_fingerprint="a" * 64)
    changed = quota_records.read_record(path)
    assert changed is not None
    assert changed.observed_at == datetime(2026, 12, 3, tzinfo=UTC)
    assert changed.windows[0].used_percentage == 70


@pytest.mark.parametrize("value", [True, False, "91", None, float("nan"), float("inf"), -1, 101])
def test_invalid_percentages_are_not_recorded(value: object, tmp_path: Path) -> None:
    quota_records.write_record(
        tmp_path,
        {
            "session_id": SID,
            "rate_limits": {"five_hour": {"used_percentage": value, "resets_at": 1999999999}},
        },
        grant_fingerprint="a" * 64,
    )
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.parametrize("field", ["observed_at", "used_percentage", "resets_at"])
def test_record_reader_rejects_unrepresentable_numbers(field: str, tmp_path: Path) -> None:
    record = {
        "session_id": SID,
        "observed_at": "2026-12-03T00:00:00+00:00",
        "grant_fingerprint": "a" * 64,
        "windows": [{"name": "five_hour", "used_percentage": 91, "resets_at": 1999999999}],
    }
    if field == "observed_at":
        record[field] = 10**400
    else:
        record["windows"][0][field] = 10**400
    path = tmp_path / "huge.json"
    path.write_text(json.dumps(record))
    assert quota_records.read_record(path) is None


def test_reader_rejects_symlink_without_reading_its_target(tmp_path: Path) -> None:
    target = tmp_path / "other.json"
    target.write_text(
        json.dumps(
            {
                "session_id": SID,
                "observed_at": datetime(2026, 12, 3, tzinfo=UTC).isoformat(),
                "grant_fingerprint": "a" * 64,
                "windows": [],
            }
        )
    )
    assert quota_records.read_record(target) is not None
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    assert quota_records.read_record(link) is None
