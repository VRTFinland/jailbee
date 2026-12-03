"""The managed Claude statusline wrapper: record the live window, then run the user's line.

The wrapper replaces this process with the user's own command, so it is
executed in a child interpreter, never through `CliRunner`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "claude_statusline_payload.json"
"""A payload Claude Code 2.1.332 sent its statusline (`--model opus`, a 1M
session), with paths made generic, usage raised to 197k and one unknown field
added."""
SID = "569e3205-9e79-44d7-8aea-f91ebd716f8c"


def run_hook(
    tmp_path: Path, payload: bytes, *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    """`jailbee hook statusline` in a child interpreter, HOME and config home in `tmp_path`."""
    base = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "home" / ".claude"),
    }
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from jailbee.container_cli import container_app; "
            "container_app(['hook', 'statusline'], prog_name='jailbee')",
        ],
        input=payload,
        capture_output=True,
        env={**base, **(env or {})},
        cwd=tmp_path,
        timeout=30,
        check=False,
    )


def payload(project: Path | None = None) -> bytes:
    data = json.loads(FIXTURE.read_text())
    if project is not None:
        data["cwd"] = data["workspace"]["current_dir"] = str(project)
        data["workspace"]["project_dir"] = str(project)
    return json.dumps(data).encode()


def user_line(path: Path, command: str, **extra: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"statusLine": {"type": "command", "command": command, **extra}}))


def test_records_the_window_and_runs_the_users_own_line_with_the_same_input(
    tmp_path: Path,
) -> None:
    from jailbee.accounts.adapters.claude_activity import recorded_window
    from jailbee.quota_records import quota_path

    seen = tmp_path / "seen.json"
    user_line(
        tmp_path / "home" / ".claude" / "settings.json",
        f"cat > {seen}; echo user-line",
        refreshInterval=5,
    )
    sent = payload()

    result = run_hook(tmp_path, sent)

    assert result.returncode == 0, result.stderr
    assert result.stdout == b"user-line\n"
    assert seen.read_bytes() == sent
    home = tmp_path / "home" / ".claude"
    assert recorded_window(home, SID) == 1_000_000
    record_path = quota_path(home, SID)
    assert record_path is not None
    recorded = json.loads(record_path.read_text())
    assert recorded["session_id"] == SID
    assert recorded["grant_fingerprint"] is None
    assert recorded["windows"] == [
        {
            "name": "five_hour",
            "used_percentage": 16.0,
            "resets_at": "2026-11-29T10:40:00+00:00",
        },
        {
            "name": "seven_day",
            "used_percentage": 56.0,
            "resets_at": "2026-12-01T19:00:00+00:00",
        },
    ]
    assert recorded["observed_at"]


def test_records_independently_present_quota_windows(tmp_path: Path) -> None:
    from jailbee.quota_records import quota_path

    data = json.loads(payload())
    del data["rate_limits"]["seven_day"]
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo still")

    result = run_hook(tmp_path, json.dumps(data).encode())

    assert (result.returncode, result.stdout) == (0, b"still\n")
    path = quota_path(tmp_path / "home" / ".claude", SID)
    assert path is not None
    record = json.loads(path.read_text())
    assert [window["name"] for window in record["windows"]] == ["five_hour"]


def test_quota_refreshes_even_when_context_window_is_unchanged(tmp_path: Path) -> None:
    import hashlib

    from jailbee.quota_records import quota_path, read_record

    secure_home = tmp_path / "credentials"
    secure_home.mkdir()
    credential = secure_home / ".credentials.json"
    credential.write_text(json.dumps({"claudeAiOauth": {"refreshToken": "first-login"}}))
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo still")
    env = {"CLAUDE_SECURESTORAGE_CONFIG_DIR": str(secure_home)}
    data = json.loads(payload())
    assert run_hook(tmp_path, json.dumps(data).encode(), env=env).stdout == b"still\n"
    path = quota_path(tmp_path / "home" / ".claude", SID)
    assert path is not None
    first = read_record(path)
    assert first is not None
    assert first.grant_fingerprint == hashlib.sha256(b"first-login").hexdigest()
    assert "first-login" not in path.read_text()

    data["rate_limits"]["five_hour"]["used_percentage"] = 92
    credential.write_text(json.dumps({"claudeAiOauth": {"refreshToken": "second-login"}}))
    result = run_hook(tmp_path, json.dumps(data).encode(), env=env)

    assert (result.returncode, result.stdout) == (0, b"still\n")
    second = read_record(path)
    assert second is not None
    assert second.windows[0].used_percentage == 92
    assert second.grant_fingerprint == hashlib.sha256(b"second-login").hexdigest()
    assert second.observed_at >= first.observed_at


def test_project_settings_override_user_and_local_overrides_project(tmp_path: Path) -> None:
    project = tmp_path / "repo"
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo user")
    user_line(project / ".claude" / "settings.json", "echo project")
    assert run_hook(tmp_path, payload(project)).stdout == b"project\n"
    user_line(project / ".claude" / "settings.local.json", "echo local")
    assert run_hook(tmp_path, payload(project)).stdout == b"local\n"


def test_without_a_user_line_it_prints_a_default_line_and_still_records(
    tmp_path: Path,
) -> None:
    from jailbee.accounts.adapters.claude_activity import recorded_window

    result = run_hook(tmp_path, payload())

    assert (result.returncode, result.stdout) == (0, "Opus 5.5 · 197k/1M\n".encode())
    assert recorded_window(tmp_path / "home" / ".claude", SID) == 1_000_000


def test_a_user_line_that_is_the_wrapper_itself_is_not_run_again(tmp_path: Path) -> None:
    user_line(tmp_path / "home" / ".claude" / "settings.json", "jailbee hook statusline")
    calls = tmp_path / "calls"
    shim = tmp_path / "bin" / "jailbee"
    shim.parent.mkdir()
    shim.write_text(f"#!/bin/sh\necho called >> {calls}\nexec {sys.executable} -c 'pass'\n")
    shim.chmod(0o755)

    result = run_hook(tmp_path, payload(), env={"PATH": f"{shim.parent}:{os.environ['PATH']}"})

    assert (result.returncode, result.stdout) == (0, "Opus 5.5 · 197k/1M\n".encode())
    assert not calls.exists()


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b"[]",
        b"{}",
        json.dumps({"session_id": "../../etc", "context_window": {"context_window_size": 5}}),
        json.dumps({"session_id": SID, "context_window": {"context_window_size": "1000000"}}),
        json.dumps({"session_id": SID, "context_window": {"context_window_size": True}}),
        json.dumps({"session_id": SID, "context_window": {"context_window_size": 0}}),
        json.dumps({"session_id": SID, "context_window": None}),
    ],
)
def test_bad_input_records_nothing_and_still_runs_the_users_line(
    tmp_path: Path, raw: bytes | str
) -> None:
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo still")
    data = raw.encode() if isinstance(raw, str) else raw

    result = run_hook(tmp_path, data)

    assert (result.returncode, result.stdout) == (0, b"still\n")
    assert not (tmp_path / "home" / ".claude" / "jailbee").exists()


def test_a_broken_settings_file_is_skipped(tmp_path: Path) -> None:
    project = tmp_path / "repo"
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo user")
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "settings.json").write_text("{not json")
    assert run_hook(tmp_path, payload(project)).stdout == b"user\n"


def test_the_wrapper_imports_no_heavy_dependencies() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import jailbee.claude_statusline; import sys; "
            "print(sorted(m for m in sys.modules "
            "if m.split('.')[0] in {'typer', 'pydantic', 'rich', 'yaml', 'click'}))",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "[]"


def _transcript(directory: Path, tokens: int) -> None:
    """A transcript tail as Claude 2.1.332 writes it: interleaved records, one
    unknown type, a sidechain turn and a trailing partial line."""
    directory.mkdir(parents=True)

    def assistant(total: int, **extra: object) -> dict[str, object]:
        return {
            "type": "assistant",
            "sessionId": SID,
            "requestedModel": "claude-opus-5-5",
            "message": {
                "id": f"msg_{total}",
                "model": "claude-opus-5-5",
                "role": "assistant",
                "content": [{"type": "text", "text": "Working on it."}],
                "usage": {
                    "input_tokens": 3,
                    "cache_creation_input_tokens": 1210,
                    "cache_read_input_tokens": total - 1213,
                    "output_tokens": 412,
                },
            },
            **extra,
        }

    records: list[dict[str, object]] = [
        {"type": "permission-mode", "permissionMode": "bypassPermissions", "sessionId": SID},
        {"type": "user", "sessionId": SID, "message": {"role": "user", "content": "go"}},
        assistant(150_000),
        {"type": "api-request-shape", "sessionId": SID, "shape": {}, "version": "2.1.332"},
        assistant(900_000, isSidechain=True),
        assistant(tokens),
        {"type": "ai-title", "aiTitle": "Fix", "sessionId": SID},
    ]
    text = "".join(json.dumps(r) + "\n" for r in records) + '{"type": "assist'
    (directory / f"{SID}.jsonl").write_text(text)


def test_a_1m_session_on_a_plain_alias_shows_the_window_claude_reported(
    tmp_path: Path,
) -> None:
    """The reported bug: `--model opus` resolved to 1M, the bar said 197k/200k."""
    from jailbee import agent_activity as aa
    from jailbee.accounts.models import AgentSession

    home = tmp_path / "home" / ".claude"
    _transcript(home / "projects" / "-home-dev-repo", 197_412)
    assert run_hook(tmp_path, payload()).returncode == 0
    args = ("claude", "--settings", "/etc/claude-code/managed-settings.d/50-jailbee.json")
    args += ("--model", "opus")
    session = AgentSession("claude", 10, 500, "busy", None, None, None, session_id=SID)

    lookup = aa.ActivityReader().lookup_for(
        {("c", "claude"): home}, lambda _: {}, cmdline=lambda _: args
    )
    activity = lookup("c", session, 1010)

    assert activity is not None
    assert (activity.context_tokens, activity.context_window) == (197_412, 1_000_000)


def test_without_a_recorded_window_the_alias_falls_back_to_200k(tmp_path: Path) -> None:
    from jailbee import agent_activity as aa
    from jailbee.accounts.models import AgentSession

    home = tmp_path / "home" / ".claude"
    _transcript(home / "projects" / "-home-dev-repo", 197_412)
    session = AgentSession("claude", 10, 500, "busy", None, None, None, session_id=SID)
    lookup = aa.ActivityReader().lookup_for(
        {("c", "claude"): home}, lambda _: {}, cmdline=lambda _: ("claude", "--model", "opus")
    )
    activity = lookup("c", session, 1010)
    assert activity is not None and activity.context_window == 200_000


@pytest.mark.parametrize(
    ("tokens", "recorded", "window"),
    [
        (197_412, 1_000_000, 1_000_000),
        (150_000, 200_000, 200_000),
        (250_000, 200_000, 1_000_000),  # stale: the session switched model since
        (100_000, None, 200_000),
    ],
)
def test_a_recorded_window_wins_unless_usage_proves_it_stale(
    tokens: int, recorded: int | None, window: int
) -> None:
    from jailbee.accounts.adapters.claude_activity import context_window

    assert context_window(tokens, ("claude", "--model", "opus"), recorded) == window


@pytest.mark.parametrize(
    "content", ["", "{", "[]", '{"context_window_size": "1000000"}', '{"context_window_size": -1}']
)
def test_a_garbled_record_is_no_window(tmp_path: Path, content: str) -> None:
    from jailbee.accounts.adapters.claude_activity import recorded_window
    from jailbee.claude_statusline import window_path

    path = window_path(tmp_path, SID)
    assert path is not None
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert recorded_window(tmp_path, SID) is None


def test_a_symlinked_record_is_not_followed(tmp_path: Path) -> None:
    from jailbee.accounts.adapters.claude_activity import recorded_window
    from jailbee.claude_statusline import window_path

    path = window_path(tmp_path, SID)
    assert path is not None
    path.parent.mkdir(parents=True)
    real = tmp_path / "real.json"
    real.write_text('{"context_window_size": 1000000}')
    path.symlink_to(real)
    assert recorded_window(tmp_path, SID) is None
    assert recorded_window(tmp_path, "../real") is None


def test_an_oversized_payload_records_nothing_and_still_runs_the_users_line(
    tmp_path: Path,
) -> None:
    seen = tmp_path / "seen.json"
    user_line(tmp_path / "home" / ".claude" / "settings.json", f"cat > {seen}; echo still")
    data = json.loads(payload())
    data["padding"] = "x" * (300 * 1024)
    sent = json.dumps(data).encode()

    result = run_hook(tmp_path, sent)

    assert (result.returncode, result.stdout) == (0, b"still\n")
    assert seen.read_bytes() == sent
    assert not (tmp_path / "home" / ".claude" / "jailbee").exists()


@pytest.mark.parametrize(
    "content", [b"\xff\xfe\x00garbage", b"[" * 100_000], ids=["binary", "nested"]
)
def test_garbage_on_disk_never_breaks_the_users_line(tmp_path: Path, content: bytes) -> None:
    from jailbee.claude_statusline import window_path

    home = tmp_path / "home" / ".claude"
    target = window_path(home, SID)
    assert target is not None
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    (tmp_path / "repo" / ".claude").mkdir(parents=True)
    (tmp_path / "repo" / ".claude" / "settings.local.json").write_bytes(content)
    user_line(home / "settings.json", "echo still")

    result = run_hook(tmp_path, payload(tmp_path / "repo"))

    assert (result.returncode, result.stdout, result.stderr) == (0, b"still\n", b"")


def test_a_deeply_nested_payload_still_runs_the_users_line(tmp_path: Path) -> None:
    user_line(tmp_path / "home" / ".claude" / "settings.json", "echo still")
    result = run_hook(tmp_path, b"[" * 100_000)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"still\n", b"")


@pytest.mark.parametrize(
    ("data", "line"),
    [
        ({"model": {"display_name": "Opus 5.5"}}, "Opus 5.5"),
        (
            {
                "model": {"display_name": "Sonnet 5.5"},
                "context_window": {"total_input_tokens": 0, "context_window_size": 200_000},
            },
            "Sonnet 5.5 · 0/200k",
        ),
        (
            {
                "model": {"display_name": "Opus 5.5"},
                "context_window": {"total_input_tokens": 4321, "context_window_size": 1_000_000},
            },
            "Opus 5.5 · 4.3k/1M",
        ),
        (
            {"context_window": {"total_input_tokens": 1500, "context_window_size": 200_000}},
            "1.5k/200k",
        ),
        ({"model": {"display_name": "bad\u001b[31mname"}}, "bad[31mname"),
        ({}, ""),
    ],
)
def test_the_default_line_shows_model_and_context(data: dict[str, object], line: str) -> None:
    from jailbee.claude_statusline import default_line

    assert default_line(data) == line


def test_the_users_line_runs_in_sh_with_claudes_cwd_and_environment(tmp_path: Path) -> None:
    user_line(tmp_path / "home" / ".claude" / "settings.json", 'echo "$0|$(pwd)|$JB_PROBE"')
    result = run_hook(tmp_path, payload(), env={"JB_PROBE": "probe"})
    assert result.stdout == f"/bin/sh|{tmp_path}|probe\n".encode()


def test_managed_settings_under_jailbees_drop_in_take_precedence(tmp_path: Path) -> None:
    from jailbee.claude_statusline import user_command

    managed = tmp_path / "etc"
    project = tmp_path / "repo"
    home = tmp_path / "home" / ".claude"
    data = json.loads(payload(project))
    user_line(home / "settings.json", "echo user")
    user_line(project / ".claude" / "settings.local.json", "echo local")
    user_line(managed / "managed-settings.d" / "50-jailbee.json", "jailbee hook statusline")
    user_line(managed / "managed-settings.d" / "90-later.json", "echo later")
    assert user_command(data, home, managed) == "echo local"
    user_line(managed / "managed-settings.json", "echo managed")
    assert user_command(data, home, managed) == "echo managed"
    user_line(managed / "managed-settings.d" / "10-first.json", "echo first")
    assert user_command(data, home, managed) == "echo first"
    user_line(managed / "managed-settings.d" / "20-second.json", "echo second")
    assert user_command(data, home, managed) == "echo second"


def test_the_container_entry_runs_the_wrapper_without_the_typer_tree(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "sys.argv = ['jailbee', 'hook', 'statusline']\n"
        "from jailbee import container_main\n"
        "try:\n"
        "    container_main.main()\n"
        "except SystemExit as exit:\n"
        "    print(exit.code, sorted(m for m in sys.modules if m.split('.')[0] in "
        "{'typer', 'click', 'rich', 'pydantic', 'yaml'}))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=payload(),
        capture_output=True,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CLAUDE_CONFIG_DIR": str(tmp_path)},
        cwd=tmp_path,
        timeout=30,
        check=False,
    )
    assert result.stdout.decode() == "Opus 5.5 · 197k/1M\n0 []\n", result.stderr
