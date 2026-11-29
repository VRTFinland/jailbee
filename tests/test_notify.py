"""Container notification command at its file transport boundary."""

import json
import subprocess
import sys

import pytest
from typer.testing import CliRunner


def test_notify_queues_plain_text_and_truncates_with_warning(tmp_path, monkeypatch):
    from jailbee import notify
    from jailbee.container_cli import container_app

    monkeypatch.setattr(notify, "CONTAINER_SPOOL", tmp_path)
    result = CliRunner().invoke(
        container_app, ["notify", "x" * 81, "--body", "[literal](https://example.org) " + "b" * 300]
    )
    assert result.exit_code == 0, result.output
    entries = list(tmp_path.glob("*.json"))
    assert len(entries) == 1
    entry = json.loads(entries[0].read_text())
    assert entry["title"] == "x" * 80
    assert len(entry["body"]) == 300
    assert entry["body"].startswith("[literal](https://example.org)")
    assert "truncated" in result.stderr
    assert entry["source"] == "notify"
    assert entry["session"] is None
    assert list(tmp_path.iterdir()) == entries


@pytest.mark.parametrize("args", [["notify"], ["notify", "bad\u001btitle"], ["notify", "   "]])
def test_notify_missing_or_unsafe_text_is_an_actionable_error(tmp_path, monkeypatch, args):
    from jailbee import notify
    from jailbee.container_cli import container_app

    monkeypatch.setattr(notify, "CONTAINER_SPOOL", tmp_path)
    monkeypatch.setenv("JAILBEE_NONINTERACTIVE", "1")
    result = CliRunner().invoke(container_app, args)
    assert result.exit_code == 2, result.output
    assert list(tmp_path.iterdir()) == []


def test_notify_behaviour_imports_only_stdlib():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import jailbee.notify; import sys;"
            "print(sorted(m for m in sys.modules if m.split('.')[0] in "
            "{'typer','pydantic','rich','yaml','click'}))",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


def test_notify_refuses_while_the_spool_already_holds_its_cap(tmp_path, monkeypatch):
    """With no dashboard consuming it, a looping agent must not fill the host
    disk through the spool: a full spool refuses instead of growing."""
    from jailbee import notify
    from jailbee.container_cli import container_app

    monkeypatch.setattr(notify, "CONTAINER_SPOOL", tmp_path)
    for index in range(notify.MAX_QUEUED_ENTRIES - 1):
        (tmp_path / f"{index:032x}.json").write_text("{}\n")
    (tmp_path / ".writer.tmp").write_text("")  # a writer's temporary file counts too
    result = CliRunner().invoke(container_app, ["notify", "one too many"])
    assert result.exit_code == 2, result.output
    assert "full" in result.stderr
    assert len(list(tmp_path.iterdir())) == notify.MAX_QUEUED_ENTRIES

    (tmp_path / ".writer.tmp").unlink()
    result = CliRunner().invoke(container_app, ["notify", "fits"])
    assert result.exit_code == 0, result.output
    assert len(list(tmp_path.iterdir())) == notify.MAX_QUEUED_ENTRIES
