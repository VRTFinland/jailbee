"""Host quota snapshots from Claude's statusline records."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from jailbee import quota_records
from jailbee import cli_context
from jailbee.container_cli import container_app
from typer.testing import CliRunner

SID = "569e3205-9e79-44d7-8aea-f91ebd716f8c"


def test_host_quota_cli_lists_current_account_windows(mocker) -> None:
    from jailbee.cli import app
    from jailbee.quota import AccountQuota

    instant = datetime(2026, 12, 3, tzinfo=UTC)
    mocker.patch("jailbee.cli._load_or_exit", return_value=object())
    mocker.patch("jailbee.cli._load_global", return_value=object())
    mocker.patch(
        "jailbee.quota.collect",
        return_value=[
            AccountQuota(
                "claude",
                "dev@example.test",
                "work",
                ("repo",),
                ("repo-feature",),
                instant,
                (quota_records.QuotaWindow("five_hour", 91, instant),),
            )
        ],
    )
    mocker.patch("jailbee.incus.Incus")

    result = CliRunner().invoke(app, ["quota"])

    assert result.exit_code == 0, result.output
    assert "claude dev@example.test (observed 2026-12-03 00:00 UTC)" in result.output
    assert "five_hour: 91% used" in result.output


def test_container_command_rejects_host_quota(mocker) -> None:
    from jailbee.cli_context import HOST_COMMANDS

    error = cli_context.wrong_side_message("quota", "container")

    assert error == "`jailbee quota` runs on the host, not inside a container."
    assert "quota" in HOST_COMMANDS


def test_parse_record_converts_epoch_resets_and_keeps_unknown_window_absent() -> None:
    record = quota_records.parse_record(
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "grant_fingerprint": "a" * 64,
                "windows": [
                    {
                        "name": "five_hour",
                        "used_percentage": 91,
                        "resets_at": 1795948800,
                    }
                ],
                "extra": "ignored",
            }
        )
    )

    assert record is not None
    assert record.session_id == SID
    assert record.observed_at == datetime(2026, 12, 3, tzinfo=UTC)
    assert record.grant_fingerprint == "a" * 64
    assert record.windows == (
        quota_records.QuotaWindow(
            "five_hour", 91.0, datetime(2026, 11, 29, 10, 40, tzinfo=UTC)
        ),
    )


def test_parse_record_refuses_unsafe_or_malformed_records() -> None:
    for value in (
        b"{",
        b"[]",
        json.dumps({"session_id": "../../etc", "windows": []}),
        json.dumps({"session_id": SID, "observed_at": "2026-12-03T00:00:00", "windows": []}),
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "grant_fingerprint": "secret",
                "windows": [],
            }
        ),
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "windows": [{"name": "five_hour", "used_percentage": 101, "resets_at": 1}],
            }
        ),
    ):
        assert quota_records.parse_record(value) is None
