"""Commit rendering executes the same isolated script as in a container."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from jailbee.config.models_remote import RemoteWebFilesConfig
from jailbee.web.commits import CommitError, render_commit


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


class LocalIncus:
    def exec_capped_bytes(self, _name: str, cmd: list[str], **_kwargs: object) -> bytes:
        return subprocess.check_output([sys.executable, *cmd[1:]])


class RecordingIncus:
    def __init__(self, calls: Path) -> None:
        self.calls = calls

    def exec_capped_bytes(self, _name: str, cmd: list[str], **_kwargs: object) -> bytes:
        audit = (
            "import sys, json\n"
            "def audit(event, args):\n"
            "    if event == 'subprocess.Popen':\n"
            f"        with open({str(self.calls)!r}, 'a') as log:\n"
            "            log.write(json.dumps(args[1]) + '\\n')\n"
            "sys.addaudithook(audit)\n"
        )
        return subprocess.check_output([sys.executable, *cmd[1:3], audit + cmd[3], *cmd[4:]])

    def commands(self) -> list[list[str]]:
        return [json.loads(line) for line in self.calls.read_text().splitlines()]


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


def test_large_and_total_diff_limits_and_on_demand(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    for name in ("a.txt", "b.txt", "huge.txt"):
        (tmp_path / name).write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Base")
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("change\n" * 80000)
    (tmp_path / "huge.txt").write_text("enormous\n" * 300000)
    (tmp_path / "binary").write_bytes(b"\0binary")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Large change")
    limits = RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2)

    def read(**kwargs: object) -> dict:
        return render_commit(
            LocalIncus(),
            "c",
            str(tmp_path),
            "HEAD",
            uid=os.getuid(),
            gid=os.getgid(),
            limits=limits,
            **kwargs,
        )

    result = read()
    files = {f["path"]: f for f in result["files"]}
    assert files["a.txt"]["diff_html"]
    assert files["b.txt"]["deferred"] is True
    assert files["b.txt"]["diff_html"] == ""
    assert files["huge.txt"]["deferred"] is True
    assert files["binary"]["binary"] is True
    assert files["binary"]["diff_html"] == ""
    fetched = read(file="b.txt")
    assert len(fetched["files"]) == 1
    assert fetched["files"][0]["diff_html"]
    assert fetched["files"][0]["deferred"] is False
    with pytest.raises(CommitError, match="too_large"):
        read(file="huge.txt")
    with pytest.raises(CommitError, match="not_found"):
        read(file="not-changed")
    with pytest.raises(CommitError, match="invalid_path"):
        read(file="../not-changed")


def test_many_files_defer_without_spawning_after_diff_budget_is_spent(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    for index in range(64):
        (tmp_path / f"{index:03}.txt").write_text("change\n" * (200000 if index == 0 else 1))
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Many files")
    incus = RecordingIncus(tmp_path / "git-calls.jsonl")
    try:
        result = render_commit(
            incus,
            "c",
            str(tmp_path),
            "HEAD",
            uid=os.getuid(),
            gid=os.getgid(),
            limits=RemoteWebFilesConfig(max_view_mib=1),
        )
    finally:
        commands = incus.commands()
        assert commands
        for command in commands:
            assert ["-c", "core.fsmonitor=false"] == command[3:5]
            assert ["-c", "core.pager=cat"] == command[5:7]
            assert ["-c", "diff.external="] == command[7:9]
            if "diff" in command:
                assert "--no-ext-diff" in command
                assert "--no-textconv" in command
    assert len(result["files"]) == 64
    assert all(entry["deferred"] and not entry["diff_html"] for entry in result["files"])
    assert sum("diff" in command for command in commands) == 3  # raw, numstat, first patch


def test_long_range_is_refused_before_reading_commit_metadata(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "commit", "--allow-empty", "-qm", "Base")
    base = git(tmp_path, "rev-parse", "HEAD")
    tree = git(tmp_path, "rev-parse", "HEAD^{tree}")
    tip = base
    for index in range(101):
        tip = git(tmp_path, "commit-tree", tree, "-p", tip, "-m", f"Change {index}")
    incus = RecordingIncus(tmp_path / "git-calls.jsonl")
    with pytest.raises(CommitError, match="too_large") as error:
        render_commit(incus, "c", str(tmp_path), f"{base}..{tip}", uid=os.getuid(), gid=os.getgid())
    assert error.value.status == 413
    commands = incus.commands()
    listings = [command for command in commands if "rev-list" in command]
    assert len(listings) == 1
    assert "--max-count=101" in listings[0]
    assert not any("show" in command or "diff" in command for command in commands)


def test_undecodable_filename_does_not_hide_other_changed_files(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "readable.txt").write_text("visible change\n")
    (tmp_path / os.fsdecode(b"bad-\xff.txt")).write_text("undecodable path\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Mixed filenames")
    result = render_commit(
        LocalIncus(), "c", str(tmp_path), "HEAD", uid=os.getuid(), gid=os.getgid()
    )
    assert [entry["path"] for entry in result["files"]] == ["readable.txt"]
    assert "visible change" in result["files"][0]["diff_html"]


def test_merge_uses_first_parent_and_rename_stats_stay_per_file(tmp_path: Path) -> None:
    git(tmp_path, "init", "-qb", "main")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "old\tname.txt").write_text("kept\n" * 10)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Base")
    git(tmp_path, "checkout", "-qb", "feature")
    git(tmp_path, "mv", "old\tname.txt", "new name.txt")
    (tmp_path / "another\tfile.txt").write_text("replacement\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Rename and replace")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "main.txt").write_text("main only\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Main change")
    git(tmp_path, "merge", "--no-ff", "-qm", "Merge feature", "feature")
    result = render_commit(
        LocalIncus(), "c", str(tmp_path), "HEAD", uid=os.getuid(), gid=os.getgid()
    )
    files = {f["path"]: f for f in result["files"]}
    assert set(files) == {"another\tfile.txt", "new name.txt"}
    assert files["new name.txt"]["status"] == "R"
    assert files["new name.txt"]["added"] == files["new name.txt"]["removed"] == 0
    assert "replacement" not in files["new name.txt"]["diff_html"]
    assert "replacement" in files["another\tfile.txt"]["diff_html"]
    assert files["another\tfile.txt"]["added"] == 1
    assert files["another\tfile.txt"]["removed"] == 0


@pytest.mark.parametrize("driver", ["external", "textconv"])
def test_repository_diff_drivers_are_never_executed(tmp_path: Path, driver: str) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Tester")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    marker = tmp_path / "executed"
    key = "diff.external" if driver == "external" else "diff.unsafe.textconv"
    git(tmp_path, "config", key, f"touch {marker}")
    (tmp_path / ".gitattributes").write_text("*.txt diff=unsafe\n")
    (tmp_path / "value.txt").write_text("before\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Base")
    (tmp_path / "value.txt").write_text("after\n")
    git(tmp_path, "commit", "-qam", "Change")
    try:
        result = render_commit(
            LocalIncus(), "c", str(tmp_path), "HEAD", uid=os.getuid(), gid=os.getgid()
        )
    finally:
        assert not marker.exists()
    assert "after" in result["files"][0]["diff_html"]


def test_repository_signature_verifier_is_never_executed(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    tree = (
        subprocess.check_output(
            ["git", "-C", str(tmp_path), "hash-object", "-w", "-t", "tree", "--stdin"],
            input=b"",
        )
        .strip()
        .decode()
    )
    payload = (
        f"tree {tree}\n"
        "author Tester <test@example.invalid> 1700000000 +0000\n"
        "committer Tester <test@example.invalid> 1700000000 +0000\n"
        "gpgsig -----BEGIN PGP SIGNATURE-----\n"
        " \n iQEzBAABCAAdFiEEAAAAAAAAAAAAAAAAAAAAAAAAAAAFAlAAAAAACgkQ\n"
        " AAAAAAAAAAAA\n -----END PGP SIGNATURE-----\n\nSigned fixture\n"
    )
    sha = (
        subprocess.check_output(
            ["git", "-C", str(tmp_path), "hash-object", "-w", "-t", "commit", "--stdin"],
            input=payload.encode(),
        )
        .strip()
        .decode()
    )
    marker = tmp_path / "verifier-executed"
    verifier = tmp_path / "verify"
    verifier.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
    verifier.chmod(0o755)
    git(tmp_path, "config", "gpg.program", str(verifier))
    git(tmp_path, "config", "log.showSignature", "true")
    result = render_commit(LocalIncus(), "c", str(tmp_path), sha, uid=os.getuid(), gid=os.getgid())
    assert not marker.exists()
    assert result["subject"] == "Signed fixture"


@pytest.mark.parametrize("data", [b"null", b"[]", b"{}", b'{"sha":1}', b'{"error":"other"}'])
def test_invalid_container_output_fails_closed(data: bytes) -> None:
    class InvalidIncus:
        def exec_capped_bytes(self, *_args: object, **_kwargs: object) -> bytes:
            return data

    with pytest.raises(CommitError, match="read_error"):
        render_commit(InvalidIncus(), "c", "/repo", "HEAD", uid=1000, gid=1000)


@pytest.mark.parametrize("submodule", [False, True])
def test_commit_context_resolves_actual_nested_repository_root(
    tmp_path: Path, submodule: bool
) -> None:
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-qb", "main")
    git(outer, "config", "user.name", "Tester")
    git(outer, "config", "user.email", "test@example.invalid")
    (outer / "outer.txt").write_text("outer\n")
    git(outer, "add", ".")
    git(outer, "commit", "-qm", "Outer repository")
    nested = outer / "nested"
    nested.mkdir()
    git(nested, "init", "-qb", "main")
    git(nested, "config", "user.name", "Tester")
    git(nested, "config", "user.email", "test@example.invalid")
    (nested / "inner.txt").write_text("inner\n")
    git(nested, "add", ".")
    git(nested, "commit", "-qm", "Nested repository")
    sha = git(nested, "rev-parse", "HEAD")
    if submodule:
        git(outer, "-c", "protocol.file.allow=always", "submodule", "add", "./nested", "nested")
        git(outer, "submodule", "absorbgitdirs")
        assert (nested / ".git").is_file()
    cwd = nested / "docs" / "reports"
    cwd.mkdir(parents=True)
    result = render_commit(LocalIncus(), "c", str(cwd), "main", uid=os.getuid(), gid=os.getgid())
    assert result["sha"] == sha
    assert result["subject"] == "Nested repository"
    assert result["repo"] == str(nested)
    assert [entry["path"] for entry in result["files"]] == ["inner.txt"]
    with pytest.raises(CommitError, match="not_found"):
        render_commit(LocalIncus(), "c", str(outer), sha, uid=os.getuid(), gid=os.getgid())


def test_invalid_revision_is_refused_before_execution() -> None:
    with pytest.raises(CommitError, match="invalid_revision"):
        render_commit(LocalIncus(), "c", "/tmp", "--help", uid=1, gid=1)


def test_one_file_diff_stays_below_the_preview_ceiling_with_default_limits() -> None:
    """The diff is held in memory, so the 2048 MiB download default must not reach it."""
    seen: list[str] = []

    class Capture:
        def exec_capped_bytes(self, _name: str, cmd: list[str], **_kwargs: object) -> bytes:
            seen.extend(cmd)
            return b'{"error": "too_large"}'

    with pytest.raises(CommitError):
        render_commit(
            Capture(), "c", "/r", "HEAD", uid=1, gid=1, limits=RemoteWebFilesConfig(), file="a"
        )
    assert seen[-2] == str(50 * 1024 * 1024)
