"""Dangling superproject gitlinks after a transport (#194), against real git.

A child rewrites (rebases/amends) a submodule commit that a superproject bump
already recorded. The transport only carries submodule *refs* (`HEAD` and
`refs/heads/*`, see `transport_submodules_to_host`), so the old commit never
reaches the host, and the bump commit's gitlink names an object no clone has.
The rig below reproduces that host state with the transport's own refspecs.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jailbee import submodules

SOURCE = "kid"
FETCHED = f"refs/jailbee/{SOURCE}/main"


@pytest.fixture(autouse=True)
def git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "t")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "t@t")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str, message: str) -> str:
    (repo / name).write_text(message + "\n")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _bump(child: Path, message: str) -> str:
    _git(child, "add", "sub")
    _git(child, "commit", "-q", "-m", message)
    return _git(child, "rev-parse", "HEAD")


@pytest.fixture
def rig(tmp_path: Path) -> tuple[Path, Path]:
    """`child` (the container's clone) and `host`, both with submodule `sub`."""
    upstream = tmp_path / "upstream-sub"
    upstream.mkdir()
    _git(upstream, "init", "-q", "-b", "main")
    _commit(upstream, "base.txt", "sub base")
    child = tmp_path / "child"
    child.mkdir()
    _git(child, "init", "-q", "-b", "main")
    _commit(child, "README", "super base")
    _git(child, "submodule", "add", "-q", str(upstream), "sub")
    _git(child, "commit", "-q", "-m", "add sub")
    host = tmp_path / "host"
    _git(tmp_path, "clone", "-q", str(child), str(host))
    _git(host, "submodule", "update", "-q", "--init")
    _git(child / "sub", "checkout", "-q", "-B", "work")
    return child, host


def _transport(child: Path, host: Path) -> None:
    """What fetch_from_container + transport_submodules_to_host leave on the host."""
    _git(host, "fetch", "-q", "--no-recurse-submodules", str(child), f"+main:{FETCHED}")
    _git(
        host / "sub",
        "fetch",
        "-q",
        str(child / "sub"),
        f"+HEAD:refs/jailbee-sub/{SOURCE}/sub/HEAD",
        f"+refs/heads/*:refs/jailbee-sub/{SOURCE}/sub/heads/*",
    )


def test_rebased_gitlinked_submodule_commit_is_reported_missing(
    rig: tuple[Path, Path],
) -> None:
    child, host = rig
    old = _commit(child / "sub", "a.txt", "sub A")
    first_bump = _bump(child, "Bump sub: A")
    _git(child / "sub", "commit", "-q", "--amend", "-m", "sub A rewritten")
    new = _git(child / "sub", "rev-parse", "HEAD")
    _bump(child, "Bump sub: A rewritten")
    _transport(child, host)

    found = submodules.find_dangling_gitlinks(host, FETCHED)

    assert found == [
        submodules.DanglingGitlink(
            commit=first_bump, subject="Bump sub: A", path="sub", gitlink=old, state="missing"
        )
    ]
    assert new != old


def test_gitlink_present_on_host_but_on_no_ref_is_reported_unreachable(
    rig: tuple[Path, Path],
) -> None:
    child, host = rig
    old = _commit(child / "sub", "a.txt", "sub A")
    first_bump = _bump(child, "Bump sub: A")
    _transport(child, host)  # an earlier fetch carried A on the work branch
    _git(child / "sub", "commit", "-q", "--amend", "-m", "sub A rewritten")
    _bump(child, "Bump sub: A rewritten")
    _transport(child, host)  # the forced ref update leaves A on no ref

    found = submodules.find_dangling_gitlinks(host, FETCHED)

    assert [(d.commit, d.gitlink, d.state) for d in found] == [(first_bump, old, "unreachable")]


def test_parallel_submodule_lines_joined_by_merge_are_clean(rig: tuple[Path, Path]) -> None:
    child, host = rig
    sub = child / "sub"
    _commit(sub, "a.txt", "sub A")
    _bump(child, "Bump sub: A")
    _git(sub, "checkout", "-q", "-b", "side", "HEAD~1")
    _commit(sub, "b.txt", "sub B")
    _git(sub, "checkout", "-q", "work")
    _git(sub, "merge", "-q", "--no-edit", "side")
    _bump(child, "Bump sub: merge side")
    _transport(child, host)

    assert submodules.find_dangling_gitlinks(host, FETCHED) == []


def test_gitlink_moved_by_a_merge_commit_is_checked(rig: tuple[Path, Path]) -> None:
    """A merge's own gitlink (vs its first parent) is incoming too."""
    child, host = rig
    sub = child / "sub"
    _git(child, "checkout", "-q", "-b", "side")
    _commit(child, "side.txt", "super side")
    _git(child, "checkout", "-q", "main")
    old = _commit(sub, "a.txt", "sub A")
    _git(child, "merge", "-q", "--no-ff", "--no-commit", "side")
    _git(child, "add", "sub")
    _git(child, "commit", "-q", "-m", "Merge side with a bump")
    merge = _git(child, "rev-parse", "HEAD")
    _git(sub, "commit", "-q", "--amend", "-m", "sub A rewritten")
    _bump(child, "Bump sub: A rewritten")
    _transport(child, host)

    found = submodules.find_dangling_gitlinks(host, FETCHED)

    assert [(d.commit, d.gitlink) for d in found] == [(merge, old)]


def test_commits_already_on_a_host_branch_are_not_rechecked(rig: tuple[Path, Path]) -> None:
    child, host = rig
    _commit(child / "sub", "a.txt", "sub A")
    _bump(child, "Bump sub: A")
    _git(child / "sub", "commit", "-q", "--amend", "-m", "sub A rewritten")
    _bump(child, "Bump sub: A rewritten")
    _transport(child, host)
    _git(host, "update-ref", "refs/heads/main", FETCHED)

    assert submodules.find_dangling_gitlinks(host, FETCHED) == []


def test_submodule_absent_on_host_is_skipped(rig: tuple[Path, Path], tmp_path: Path) -> None:
    child, _ = rig
    bare_host = tmp_path / "bare-host"
    _git(tmp_path, "clone", "-q", str(child), str(bare_host))  # no submodule init
    _commit(child / "sub", "a.txt", "sub A")
    _bump(child, "Bump sub: A")
    _git(bare_host, "fetch", "-q", "--no-recurse-submodules", str(child), f"+main:{FETCHED}")

    assert submodules.find_dangling_gitlinks(bare_host, FETCHED) == []


def test_warning_names_commit_submodule_gitlink_and_recovery() -> None:
    items = [
        submodules.DanglingGitlink(
            commit="1" * 40, subject="Bump sub: A", path="sub", gitlink="a" * 40, state="missing"
        ),
        submodules.DanglingGitlink(
            commit="2" * 40, subject="Bump lib", path="lib", gitlink="b" * 40, state="unreachable"
        ),
    ]

    text = submodules.format_dangling_gitlinks(items, source="kid")

    assert "2 superproject commit(s) from kid record submodule commits" in text
    assert '111111111111 "Bump sub: A": sub -> aaaaaaaaaaaa (not on the host)' in text
    assert '222222222222 "Bump lib": lib -> bbbbbbbbbbbb (on no host ref)' in text
    assert "rebased or amended" in text
    assert "git -C sub merge " + "a" * 40 in text
    assert "git -C sub branch keep/aaaaaaaaaaaa " + "a" * 40 in text
    assert "git -C lib merge " + "b" * 40 in text
    assert "git -C lib branch keep/bbbbbbbbbbbb " + "b" * 40 in text
    assert "sends a new `done`" in text
