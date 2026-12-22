from __future__ import annotations

import os
import selectors
import stat
import subprocess
import time
from pathlib import Path

import pytest

from tests.artifact_cli import artifact_command, publish_artifact


def test_revision_lock_uses_nofollow_and_rejects_nonregular_fd(monkeypatch):
    import fcntl

    from jailbee import artifact_storage

    opened = []
    closed = []

    def fake_open(path, flags, mode, *, dir_fd):
        opened.append((flags, dir_fd))
        return 987

    monkeypatch.setattr(artifact_storage.os, "open", fake_open)
    monkeypatch.setattr(
        artifact_storage.os, "fstat", lambda fd: os.stat_result((stat.S_IFDIR,) + (0,) * 9)
    )
    monkeypatch.setattr(artifact_storage.os, "close", closed.append)
    monkeypatch.setattr(fcntl, "flock", lambda *args: pytest.fail("must reject before locking"))
    with pytest.raises(artifact_storage.NotRegularFileError):
        artifact_storage.replace_revision(123, "index.html", lambda: pytest.fail("must not build"))
    assert opened[0][0] & os.O_NOFOLLOW
    assert opened[0][1] == 123
    assert closed == [987]


def test_publish_warns_but_succeeds_when_git_exclusion_fails(tmp_path):
    entry = tmp_path / "index.html"
    entry.write_text("<p>Hello</p>")
    args, env = artifact_command(
        entry,
        before_main=(
            "from jailbee import git\n"
            "def fail(_path):\n"
            "    raise PermissionError('exclude unavailable')\n"
            "git.exclude_artifact_sidecars = fail"
        ),
    )
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert f"(artifact:{entry})" in result.stdout
    assert "Warning: could not exclude artifact sidecars from Git" in result.stderr
    from jailbee.artifact_storage import revision_name

    assert (tmp_path / revision_name(entry.name)).is_file()


def test_concurrent_updates_wait_per_entry_and_report_busy(tmp_path: Path) -> None:
    first = tmp_path / "first.html"
    second = tmp_path / "second.html"
    first.write_text("<p>First</p>")
    second.write_text("<p>Second</p>")
    args, env = artifact_command(
        first,
        before_main=(
            "import sys\n"
            "def pause(event, args):\n"
            "    if event == 'os.rename' and str(args[1]).startswith('.jailbee-artifact-'):\n"
            "        print('staged', flush=True)\n"
            "        sys.stdin.buffer.read(1)\n"
            "sys.addaudithook(pause)"
        ),
    )
    with subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(writer.stdout, selectors.EVENT_READ)
                assert selector.select(10)
                assert writer.stdout.readline() == b"staged\n"
            assert publish_artifact(second).returncode == 0
            started = time.monotonic()
            busy = publish_artifact(first)
            elapsed = time.monotonic() - started
            assert busy.returncode != 0
            assert "busy" in busy.stderr.lower()
            assert 0.2 < elapsed < 8
            retry = subprocess.Popen(
                args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
            )
            try:
                time.sleep(0.2)
                assert retry.poll() is None
                writer.stdin.write(b"x")
                writer.stdin.flush()
                assert writer.wait(timeout=10) == 0
                assert retry.wait(timeout=10) == 0
            finally:
                if retry.poll() is None:
                    retry.kill()
                    retry.wait(timeout=10)
        finally:
            writer.kill()
            writer.wait(timeout=10)
    assert publish_artifact(first).returncode == 0


def test_git_add_does_not_stage_private_revision(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("secret.svg\n")
    entry = tmp_path / "index.html"
    entry.write_text('<img src="secret.svg">')
    (tmp_path / "secret.svg").write_text("<svg>private</svg>")
    result = publish_artifact(entry)
    assert result.returncode == 0, result.stderr
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    assert set(staged) == {".gitignore", "index.html"}
