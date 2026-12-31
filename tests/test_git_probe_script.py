"""The in-container git probe, run by bash against real repositories."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from jailbee.git_status import GitStatus, probe_container_git
from jailbee.incus import IncusError

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.test",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "protocol.file.allow",
    "GIT_CONFIG_VALUE_0": "always",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        env={**os.environ, **GIT_ENV},
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def new_repo(path: Path, content: str = "a\nb\nc\n") -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    (path / "file").write_text(content)
    git(path, "add", ".")
    git(path, "commit", "-qm", "first")
    return path


class LocalExec:
    """`Incus.exec` that runs the script here, optionally with commands shadowed on PATH."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def exec(self, name: str, cmd: list[str], *, env: dict[str, str], **_: Any) -> str:
        search = os.environ["PATH"] if self._path is None else f"{self._path}:{os.environ['PATH']}"
        done = subprocess.run(
            cmd,
            env={**os.environ, **GIT_ENV, **env, "PATH": search},
            capture_output=True,
            text=True,
            timeout=60,
        )
        if done.returncode:
            raise IncusError(done.stderr)
        return done.stdout


def probe(repo: Path, bin_dir: Path | None = None) -> GitStatus:
    return probe_container_git(
        LocalExec(bin_dir),  # type: ignore[arg-type]  # only `exec` is used
        "alpha-one",
        str(repo),
        "main",
        "main",
    )


@pytest.fixture
def with_submodule(tmp_path: Path) -> Path:
    inner = new_repo(tmp_path / "inner")
    middle = new_repo(tmp_path / "middle")
    git(middle, "submodule", "add", "-q", str(inner), "nested")
    git(middle, "commit", "-qm", "nest")
    outer = new_repo(tmp_path / "outer")
    git(outer, "submodule", "add", "-q", str(middle), "sub")
    git(outer, "submodule", "update", "--init", "--recursive", "-q")
    git(outer, "commit", "-qm", "sub")
    return outer


def failing_git(tmp_path: Path, pattern: str) -> Path:
    """A `git` that fails the calls whose arguments match the shell ``pattern``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    script = bin_dir / "git"
    script.write_text(f'#!/bin/bash\ncase "$*" in {pattern}) exit 128 ;; esac\nexec {real} "$@"\n')
    script.chmod(0o755)
    return bin_dir


def test_a_clean_tree_is_clean(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").touch()
    (repo / "untracked").write_text("x\n")
    assert probe(repo).wt == "clean"


def test_unstaged_changes_are_counted_once(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").write_text("a\nb\nc\nd\n")
    assert probe(repo).wt == "+1 -0"


def test_staged_changes_are_counted_once(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", ".")
    assert probe(repo).wt == "+2 -0"


def test_a_change_staged_and_undone_leaves_the_tree_as_committed(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").write_text("a\nb\nc\nd\n")
    git(repo, "add", ".")
    (repo / "file").write_text("a\nb\nc\n")
    assert probe(repo).wt == "clean"


def test_a_partly_staged_change_counts_against_head(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").write_text("a\nb\nc\nd\n")
    git(repo, "add", ".")
    (repo / "file").write_text("a\nb\nc\nd\ne\nf\n")
    assert probe(repo).wt == "+3 -0"


def test_submodule_work_is_added_at_every_depth_without_repetition(with_submodule: Path) -> None:
    assert probe(with_submodule).wt == "clean"
    (with_submodule / "file").write_text("a\nb\nc\nd\n")
    (with_submodule / "sub" / "file").write_text("a\nb\nc\nd\ne\n")
    (with_submodule / "sub" / "nested" / "file").write_text("")
    status = probe(with_submodule)
    assert status.wt == "+3 -3"
    assert [(s.path, s.wt_ins, s.wt_del) for s in status.submodules] == [
        ("sub", 2, 0),
        ("sub/nested", 0, 3),
    ]


def test_a_failed_worktree_diff_is_unknown_not_clean(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo")
    (repo / "file").write_text("changed\n")
    assert probe(repo, failing_git(tmp_path, "diff-index*")).wt == "?"


def test_an_unborn_head_is_unknown_not_clean(tmp_path: Path) -> None:
    repo = tmp_path / "empty"
    repo.mkdir()
    git(repo, "init", "-q")
    assert probe(repo).wt == "?"


def test_a_failed_submodule_diff_makes_the_total_unknown(with_submodule: Path) -> None:
    (with_submodule / "file").write_text("a\nb\nc\nd\n")
    git(with_submodule / "sub", "update-ref", "--no-deref", "HEAD", "HEAD")
    # The submodule's own HEAD names a commit its object store does not have.
    (with_submodule / ".git" / "modules" / "sub" / "HEAD").write_text("1" * 40 + "\n")
    status = probe(with_submodule)
    assert status.wt == "?"
    (sub,) = [s for s in status.submodules if s.path == "sub"]
    assert (sub.wt_ins, sub.wt_del) == (None, None)


@pytest.mark.parametrize("call", ["'ls-files --stage'*", "*.gitmodules*"])
def test_a_failed_submodule_listing_makes_the_total_unknown(
    with_submodule: Path, tmp_path: Path, call: str
) -> None:
    assert probe(with_submodule, failing_git(tmp_path, call)).wt == "?"


@pytest.mark.parametrize("name", ["aaa", "zzz"])
def test_a_gitlink_that_gitmodules_does_not_name_leaves_the_rest_counted(
    with_submodule: Path, name: str
) -> None:
    """A repository committed inside another one: Git itself cannot call it a submodule."""
    stray = new_repo(with_submodule / name)
    git(with_submodule, "add", name)
    git(with_submodule, "commit", "-qm", "stray")
    assert probe(with_submodule).wt == "clean"
    (stray / "file").write_text("not counted\n")
    (with_submodule / "file").write_text("a\nb\nc\nd\n")
    (with_submodule / "sub" / "nested" / "file").write_text("a\nb\nc\nd\ne\n")
    status = probe(with_submodule)
    assert status.wt == "+3 -0"
    assert [s.path for s in status.submodules] == ["sub/nested"]


def test_a_submodule_that_is_not_checked_out_or_not_linked_is_not_probed(
    with_submodule: Path,
) -> None:
    git(with_submodule, "submodule", "deinit", "-q", "-f", "sub")
    git(with_submodule, "config", "-f", ".gitmodules", "submodule.gone.path", "gone")
    git(with_submodule, "commit", "-qam", "names a path without a gitlink")
    new_repo(with_submodule / "gone")
    (with_submodule / "file").write_text("a\nb\nc\nd\n")
    assert probe(with_submodule).wt == "+1 -0"


def test_a_submodule_path_with_spaces_and_letters_beyond_ascii_is_counted(tmp_path: Path) -> None:
    inner = new_repo(tmp_path / "inner")
    outer = new_repo(tmp_path / "outer")
    git(outer, "submodule", "add", "-q", str(inner), "libs/työ kalu")
    git(outer, "commit", "-qm", "sub")
    (outer / "libs" / "työ kalu" / "file").write_text("a\nb\nc\nd\n")
    status = probe(outer)
    assert (status.wt, [s.path for s in status.submodules]) == ("+1 -0", ["libs/työ kalu"])


def test_a_missing_repository_is_unknown(tmp_path: Path) -> None:
    assert probe(tmp_path / "nowhere").wt == "?"


def conflicted(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "repo")
    git(repo, "checkout", "-qb", "side")
    (repo / "file").write_text("side\n")
    git(repo, "commit", "-qam", "side")
    git(repo, "checkout", "-q", "main")
    (repo / "file").write_text("main\n")
    git(repo, "commit", "-qam", "main")
    subprocess.run(
        ["git", "-C", str(repo), "merge", "side"],
        env={**os.environ, **GIT_ENV},
        capture_output=True,
    )
    return repo


def test_an_open_merge_reports_its_unmerged_files(tmp_path: Path) -> None:
    status = probe(conflicted(tmp_path))
    assert (status.unmerged, status.in_progress) == (1, "merge")
    clean = probe(new_repo(tmp_path / "clean"))
    assert (clean.unmerged, clean.in_progress) == (0, "")


def test_a_failed_conflict_listing_is_unknown_not_none(tmp_path: Path) -> None:
    repo = conflicted(tmp_path)
    assert probe(repo, failing_git(tmp_path, "'ls-files --unmerged'")).unmerged is None
