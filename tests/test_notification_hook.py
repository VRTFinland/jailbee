"""Claude Notification hook through the container command and spool boundary."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from jailbee.container_cli import container_app


@pytest.mark.parametrize(
    "payload",
    [
        "{",
        "[]",
        "{}",
        '{"message": 12}',
        '{"message": ""}',
        " " * 65537,
        '{"message": "bad\\u0000text"}',
    ],
)
def test_hook_swallows_bad_input_without_output_or_spool(payload, tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(container_app, ["hook", "notification"], input=payload)
    assert result.exit_code == 0
    assert result.output == ""
    assert list(tmp_path.iterdir()) == []


def test_hook_swallows_spool_errors(tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path / "missing")
    result = CliRunner().invoke(
        container_app, ["hook", "notification"], input='{"message":"Hello"}'
    )
    assert result.exit_code == 0
    assert result.output == ""


def test_hook_truncates_text_and_invalid_metadata_does_not_drop_message(tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(
        container_app,
        ["hook", "notification"],
        input=json.dumps(
            {
                "message": "x" * 400,
                "session_id": "x" * 300,
                "notification_type": "k" * 90,
            }
        ),
    )
    assert result.exit_code == 0
    assert result.output == ""
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    record = json.loads(files[0].read_text())
    assert record["body"] == "x" * 300
    assert record["session"] is None
    assert record["hook_kind"] == "k" * 80


def test_notification_hook_imports_only_stdlib():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import jailbee.notification_hook; import sys; "
            "print(sorted(m for m in sys.modules "
            "if m.split('.')[0] in {'typer', 'pydantic', 'rich', 'yaml', 'click'}))",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


def test_notification_hook_queues_claude_message_and_session(tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(
        container_app,
        ["hook", "notification"],
        input=json.dumps(
            {
                "message": "Claude needs your permission to use Bash",
                "session_id": "session-1",
                "notification_type": "permission_prompt",
            }
        ),
    )
    assert result.exit_code == 0
    assert result.output == ""
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text()) == {
        "title": "Claude notification",
        "body": "Claude needs your permission to use Bash",
        "session": "session-1",
        "source": "hook",
        "hook_kind": "permission_prompt",
    }


def test_push_notification_queues_tool_message(tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(
        container_app,
        ["hook", "push-notification"],
        input=json.dumps(
            {
                "hook_event_name": "PostToolUse",
                "session_id": "session-1",
                "tool_name": "PushNotification",
                "tool_input": {"message": "Build ready", "extra": 1},
                "tool_response": {"ok": True},
                "unknown": "ignored",
            }
        ),
    )
    assert result.exit_code == 0
    assert result.output == ""
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text()) == {
        "title": "Claude notification",
        "body": "Build ready",
        "session": "session-1",
        "source": "hook",
        "hook_kind": "push_notification",
    }


@pytest.mark.parametrize(
    "payload",
    ["{", "[]", "{}", '{"tool_input":null}', '{"tool_input":{"message":""}}', " " * 65537],
)
def test_push_hook_bad_input_is_silent(payload, tmp_path, monkeypatch):
    monkeypatch.setattr("jailbee.notify.CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(container_app, ["hook", "push-notification"], input=payload)
    assert result.exit_code == 0
    assert result.output == ""
    assert list(tmp_path.iterdir()) == []
