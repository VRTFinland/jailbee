"""Commit rendering executes the same isolated script as in a container."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from jailbee.web.commits import CommitError, render_commit


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


class LocalIncus:
    def exec_capped_bytes(self, _name: str, cmd: list[str], **_kwargs: object) -> bytes:
        return subprocess.check_output([sys.executable, *cmd[1:]])


def test_render_real_root_and_changed_files(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "old name.txt").write_text("hello\n")
    (tmp_path / "deleted.txt").write_text("gone\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Initial")
    root = render_commit(LocalIncus(), "c", str(tmp_path), "HEAD", uid=os.getuid(), gid=os.getgid())
    assert root["subject"] == "Initial"
    assert len(root["files"]) == 2
    git(tmp_path, "mv", "old name.txt", "new name.txt")
    (tmp_path / "deleted.txt").unlink()
    (tmp_path / "added.py").write_text("print('new')\n")
    (tmp_path / "image.bin").write_bytes(b"\x00\x01binary")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "Second")
    result = render_commit(
        LocalIncus(), "c", str(tmp_path), "HEAD", uid=os.getuid(), gid=os.getgid()
    )
    assert result["subject"] == "Second"
    files = {f["path"]: f for f in result["files"]}
    assert files["new name.txt"]["status"] == "R"
    assert files["deleted.txt"]["status"] == "D"
    assert files["added.py"]["added"] == 1
    assert "print" in files["added.py"]["diff_html"]
    assert files["image.bin"]["binary"] is True
    with pytest.raises(CommitError, match="not_found"):
        render_commit(
            LocalIncus(), "c", str(tmp_path), "nonexistent", uid=os.getuid(), gid=os.getgid()
        )


def test_range_lists_commits_and_compares_endpoints(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "value.txt").write_text("original\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Base")
    base = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "value.txt").write_text("intermediate\n")
    git(tmp_path, "commit", "-qam", "First change")
    first = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "value.txt").write_text("final\n")
    git(tmp_path, "commit", "-qam", "Second change")
    result = render_commit(
        LocalIncus(), "c", str(tmp_path), f"{base}..HEAD", uid=os.getuid(), gid=os.getgid()
    )
    assert [c["subject"] for c in result["commits"]] == ["Second change", "First change"]
    assert result["commits"][1]["sha"] == first
    assert result["commits"][0]["author"] == "Tester"
    assert result["commits"][0]["time"]
    patch = result["files"][0]["diff_html"]
    assert "original" in patch and "final" in patch
    assert "intermediate" not in patch


def test_invalid_revision_is_refused_before_execution() -> None:
    with pytest.raises(CommitError, match="invalid_revision"):
        render_commit(LocalIncus(), "c", "/tmp", "--help", uid=1, gid=1)
