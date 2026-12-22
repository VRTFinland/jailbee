"""Tests for git helpers."""

import subprocess
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from jailbee import git
from jailbee.git import (
    detect_default_branch,
    get_branch_tracking,
    get_remote_url,
)


def test_artifact_exclude_rejects_outside_common_dir(tmp_path, mocker):
    common = tmp_path / "common"
    common.mkdir()
    outside = tmp_path / "outside" / "info"
    outside.mkdir(parents=True)
    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = CompletedProcess([], 0, f"{common}\n{outside / 'exclude'}\n", "")
    with pytest.raises(OSError, match="Git exclusions outside common directory"):
        git.exclude_artifact_sidecars(tmp_path)
    assert not (outside / "exclude").exists()


def test_artifact_exclude_rejects_symlink(tmp_path, mocker):
    common = tmp_path / ".git"
    exclude = common / "info" / "exclude"
    exclude.parent.mkdir(parents=True)
    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = CompletedProcess([], 0, f"{common}\n{exclude}\n", "")
    target = tmp_path / "target"
    target.write_text("unchanged\n")
    exclude.symlink_to(target)
    with pytest.raises(OSError):
        git.exclude_artifact_sidecars(tmp_path)
    assert target.read_text() == "unchanged\n"


@pytest.mark.parametrize("branch", ["main", "(detached)"])
@pytest.mark.parametrize(
    "changes", ["", "1 .M N... 100644 100644 100644 a b src/file.py\n", "? new.py\n"]
)
def test_source_identity_one_bounded_lock_free_call(tmp_path, mocker, branch, changes):
    run = mocker.patch(
        "subprocess.run",
        return_value=CompletedProcess(
            [], 0, f"# branch.oid {'a' * 40}\n# branch.head {branch}\n{changes}", ""
        ),
    )
    assert git.source_identity(tmp_path) == {"commit": "a" * 40, "dirty": bool(changes)}
    run.assert_called_once()
    assert run.call_args.args[0] == [
        "git",
        "--no-optional-locks",
        "status",
        "--porcelain=v2",
        "--branch",
        "--untracked-files=normal",
    ]
    assert run.call_args.kwargs["cwd"] == tmp_path
    assert run.call_args.kwargs["timeout"] <= 1


def test_source_identity_ignores_foreign_repository_environment(tmp_path, monkeypatch, mocker):
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
    ):
        monkeypatch.setenv(name, "/foreign")
    monkeypatch.setenv("PATH", "/bin")
    run = mocker.patch(
        "subprocess.run", return_value=CompletedProcess([], 0, "# branch.oid " + "a" * 40, "")
    )
    assert git.source_identity(tmp_path) == {"commit": "a" * 40, "dirty": False}
    env = run.call_args.kwargs["env"]
    assert env["PATH"] == "/bin"
    assert not any(
        name in env
        for name in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_COMMON_DIR",
            "GIT_OBJECT_DIRECTORY",
        )
    )


@pytest.mark.parametrize(
    "failure", [FileNotFoundError(), subprocess.TimeoutExpired("git", 1), OSError(), UnicodeError()]
)
def test_source_identity_git_failure_returns_none(tmp_path, mocker, failure):
    mocker.patch("subprocess.run", side_effect=failure)
    assert git.source_identity(tmp_path) is None


@pytest.mark.parametrize(
    "output,returncode",
    [("fatal", 128), ("# branch.oid (initial)\n", 0), ("# branch.oid invalid\n", 0)],
)
def test_source_identity_unavailable_commit_returns_none(tmp_path, mocker, output, returncode):
    mocker.patch("subprocess.run", return_value=CompletedProcess([], returncode, output, ""))
    assert git.source_identity(tmp_path) is None


def test_delete_ref_checked_reports_failure(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=subprocess.CalledProcessError(1, ["git", "update-ref"]),
    )
    with pytest.raises(git.GitError, match="could not delete ref"):
        git.delete_ref_checked(tmp_path, "refs/jailbee/kid/HEAD")
    assert run.call_args.kwargs["check"] is True


def test_detect_default_branch_main(mocker, tmp_path):
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(
        args=[], returncode=0, stdout="origin/main\n", stderr=""
    )

    result = detect_default_branch(tmp_path, "origin")

    assert result == "main"
    mock_run.assert_called_once()
    call_args = mock_run.call_args
    assert call_args.args[0][:3] == ["git", "symbolic-ref", "--short"]
    assert call_args.kwargs["cwd"] == tmp_path


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "expected"),
    [
        pytest.param(0, "origin/dev\n", "", "dev", id="dev"),
        pytest.param(1, "", "fatal: ...", "main", id="nonzero-fallback"),
        pytest.param(0, "origin/feature/x\n", "", "feature/x", id="nested-branch"),
    ],
)
def test_detect_default_branch_remote_head_variants(
    mocker, tmp_path, returncode, stdout, stderr, expected
):
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )

    assert detect_default_branch(tmp_path, "origin") == expected


def test_detect_default_branch_fallback_on_oserror(mocker, tmp_path):
    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert detect_default_branch(tmp_path, "origin") == "main"


def test_detect_default_branch_unexpected_output(mocker, tmp_path):
    """If output doesn't start with 'origin/', fall back — here all the way to
    the literal, since the repo has no candidate ref and no current branch."""
    _fake_branch_git(mocker, remote_head=(0, "weird-output\n"))

    assert detect_default_branch(tmp_path, "origin") == "main"


def _fake_branch_git(mocker, *, remote_head=(1, ""), refs=(), current=(1, "")):
    """Answer each `git` call `detect_default_branch` makes, by call.

    The three layers are distinguishable by argv alone, which is what makes a
    single `return_value` (the older tests' shape) too blunt now: both branch
    probes are `symbolic-ref`, separated only by the ref they name.
    """

    def run(args, **_kwargs):
        if args[1] == "for-each-ref":
            return CompletedProcess(args=args, returncode=0, stdout="".join(f"{r}\n" for r in refs))
        code, out = current if args[-1] == "HEAD" else remote_head
        return CompletedProcess(args=args, returncode=code, stdout=out, stderr="")

    return mocker.patch("jailbee.git.subprocess.run", side_effect=run)


def test_detect_default_branch_uses_a_fetched_master_without_a_symref(mocker, tmp_path):
    """`refs/remotes/<remote>/HEAD` is set by `git clone`, not by `git fetch`,
    so a repo whose branches were fetched by hand has no symref to read — and
    the old blind `main` named a branch that does not exist there."""
    _fake_branch_git(mocker, refs=["refs/remotes/origin/master"])

    assert detect_default_branch(tmp_path, "origin") == "master"


def test_detect_default_branch_prefers_main_over_master(mocker, tmp_path):
    _fake_branch_git(mocker, refs=["refs/remotes/origin/master", "refs/remotes/origin/main"])

    assert detect_default_branch(tmp_path, "origin") == "main"


def test_detect_default_branch_prefers_the_remote_tracking_ref(mocker, tmp_path):
    """A remote-tracking branch outranks a local one of the *other* name: the
    remote is what the project agrees on, the local branch only what this
    checkout happens to hold."""
    _fake_branch_git(mocker, refs=["refs/heads/main", "refs/remotes/origin/master"])

    assert detect_default_branch(tmp_path, "origin") == "master"


def test_detect_default_branch_uses_a_local_branch_with_no_remote(mocker, tmp_path):
    """The reported case: `git init`, no remote, branch `master`. `jailbee new`
    refused to create any container because the guessed `main` existed
    nowhere."""
    _fake_branch_git(mocker, refs=["refs/heads/master"])

    assert detect_default_branch(tmp_path, "origin") == "master"


def test_detect_default_branch_falls_back_to_the_current_branch(mocker, tmp_path):
    """Neither convention exists: the branch actually checked out is the only
    evidence left, and beats a name nothing in the repo answers to."""
    _fake_branch_git(mocker, current=(0, "trunk\n"))

    assert detect_default_branch(tmp_path, "origin") == "trunk"


def test_detect_default_branch_is_the_literal_on_a_detached_head(mocker, tmp_path):
    """Nothing to read at any layer — a detached HEAD, or an empty repo with no
    commit yet. The historical literal is the last resort, not the first."""
    _fake_branch_git(mocker, current=(1, ""))

    assert detect_default_branch(tmp_path, "origin") == "main"


def test_detect_default_branch_reads_every_candidate_in_one_call(mocker, tmp_path):
    """Config load happens per registered repo on every dashboard refresh, so
    the candidate probe is one `for-each-ref` over all four, not four calls."""
    run = _fake_branch_git(mocker, refs=["refs/heads/main"])

    assert detect_default_branch(tmp_path, "origin") == "main"

    for_each_ref = [c for c in run.call_args_list if c.args[0][1] == "for-each-ref"]
    assert len(for_each_ref) == 1
    assert for_each_ref[0].args[0][-4:] == [
        "refs/remotes/origin/main",
        "refs/remotes/origin/master",
        "refs/heads/main",
        "refs/heads/master",
    ]
    # The current branch is never asked for once a candidate answered.
    assert not [c for c in run.call_args_list if c.args[0][-1] == "HEAD"]


def test_get_remote_url_returns_url(mocker, tmp_path):
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(
        args=[],
        returncode=0,
        stdout="git@github.com:example/example.git\n",
        stderr="",
    )

    assert get_remote_url(tmp_path, "origin") == "git@github.com:example/example.git"
    call_args = mock_run.call_args
    assert call_args.args[0] == ["git", "remote", "get-url", "origin"]
    assert call_args.kwargs["cwd"] == tmp_path


def test_get_remote_url_no_origin(mocker, tmp_path):
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(
        args=[],
        returncode=2,
        stdout="",
        stderr="error: No such remote 'origin'\n",
    )

    assert get_remote_url(tmp_path, "origin") is None


def test_get_remote_url_empty_output(mocker, tmp_path):
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="\n", stderr="")

    assert get_remote_url(tmp_path, "origin") is None


def test_get_remote_url_no_git_binary(mocker, tmp_path):
    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert get_remote_url(tmp_path, "origin") is None


def test_get_branch_tracking_configured(mocker, tmp_path):
    """branch.<br>.remote and branch.<br>.merge both set → return both."""
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="origin\n", stderr=""),
        CompletedProcess(args=[], returncode=0, stdout="refs/heads/main\n", stderr=""),
    ]

    result = get_branch_tracking(tmp_path, "main")

    assert result == ("origin", "refs/heads/main")
    assert mock_run.call_count == 2
    assert mock_run.call_args_list[0].args[0] == [
        "git",
        "config",
        "--get",
        "branch.main.remote",
    ]
    assert mock_run.call_args_list[1].args[0] == [
        "git",
        "config",
        "--get",
        "branch.main.merge",
    ]


def test_get_branch_tracking_no_remote_set(mocker, tmp_path):
    """branch exists but no upstream → both config keys absent → None."""
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=1, stdout="", stderr="")

    assert get_branch_tracking(tmp_path, "feature/new") is None


def test_get_branch_tracking_partial_config(mocker, tmp_path):
    """remote set but merge missing → treat as unconfigured."""
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="origin\n", stderr=""),
        CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    ]

    assert get_branch_tracking(tmp_path, "main") is None


def test_get_branch_tracking_no_git_binary(mocker, tmp_path):
    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert get_branch_tracking(tmp_path, "main") is None


def test_branch_exists_in_source_local_ref(mocker, tmp_path):
    from jailbee.git import branch_exists_in_source

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    assert branch_exists_in_source(tmp_path, "origin", "feat/x") is True
    # First call probes refs/heads/<branch>
    first_call_args = mock_run.call_args_list[0].args[0]
    assert first_call_args[:5] == ["git", "show-ref", "--verify", "--quiet", "refs/heads/feat/x"]
    assert mock_run.call_args_list[0].kwargs["cwd"] == tmp_path


def test_branch_exists_in_source_remote_ref(mocker, tmp_path):
    from jailbee.git import branch_exists_in_source

    # heads/<branch> fails (rc=1), remotes/origin/<branch> succeeds (rc=0)
    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.side_effect = [
        CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    ]

    assert branch_exists_in_source(tmp_path, "origin", "feat/x") is True
    assert mock_run.call_count == 2
    second_call_args = mock_run.call_args_list[1].args[0]
    assert second_call_args[4] == "refs/remotes/origin/feat/x"


def test_branch_exists_in_source_missing(mocker, tmp_path):
    from jailbee.git import branch_exists_in_source

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=1, stdout="", stderr="")

    assert branch_exists_in_source(tmp_path, "origin", "feat/missing") is False
    assert mock_run.call_count == 2  # tried both heads and remotes


def test_branch_exists_in_source_no_git_binary(mocker, tmp_path):
    from jailbee.git import branch_exists_in_source

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert branch_exists_in_source(tmp_path, "origin", "feat/x") is False


def test_branch_exists_locally_present(mocker, tmp_path):
    """refs/heads/<branch> exists → True; refs/remotes/origin/ is not consulted."""
    from jailbee.git import branch_exists_locally

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    assert branch_exists_locally(tmp_path, "feat/x") is True
    assert mock_run.call_count == 1
    call_args = mock_run.call_args_list[0].args[0]
    assert call_args == [
        "git",
        "show-ref",
        "--verify",
        "--quiet",
        "refs/heads/feat/x",
    ]
    assert mock_run.call_args_list[0].kwargs["cwd"] == tmp_path


def test_branch_exists_locally_origin_only_returns_false(mocker, tmp_path):
    """refs/heads missing → False even if refs/remotes/origin/<branch> exists."""
    from jailbee.git import branch_exists_locally

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=1, stdout="", stderr="")

    assert branch_exists_locally(tmp_path, "feat/x") is False
    assert mock_run.call_count == 1


def test_branch_exists_locally_no_git_binary(mocker, tmp_path):
    from jailbee.git import branch_exists_locally

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert branch_exists_locally(tmp_path, "feat/x") is False


def test_fetch_remote_ref_legacy_invokes_git_fetch(mocker, tmp_path):
    from jailbee.git import fetch_remote_ref

    mock_run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )

    fetch_remote_ref(tmp_path, "origin", "main")

    mock_run.assert_called_once()
    call = mock_run.call_args
    assert call.args[0] == ["git", "fetch", "origin", "main"]
    assert call.kwargs["cwd"] == tmp_path


def test_fetch_remote_ref_legacy_raises_on_nonzero(mocker, tmp_path):
    from jailbee.git import GitFetchError, fetch_remote_ref

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr="fatal: refusing"),
    )

    with pytest.raises(GitFetchError) as exc:
        fetch_remote_ref(tmp_path, "origin", "main")
    assert "fatal: refusing" in exc.value.stderr


def test_fetch_remote_ref_legacy_raises_when_git_missing(mocker, tmp_path):
    from jailbee.git import GitFetchError, fetch_remote_ref

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    with pytest.raises(GitFetchError, match="not on PATH"):
        fetch_remote_ref(tmp_path, "origin", "main")


def test_rev_parse_remote_legacy_returns_sha(mocker, tmp_path):
    from jailbee.git import rev_parse_remote

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="abc123def456\n", stderr=""),
    )
    assert rev_parse_remote(tmp_path, "origin", "main") == "abc123def456"


def test_rev_parse_remote_legacy_returns_none_when_missing(mocker, tmp_path):
    from jailbee.git import rev_parse_remote

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    )
    assert rev_parse_remote(tmp_path, "origin", "main") is None


def test_rev_parse_remote_legacy_returns_none_when_git_missing(mocker, tmp_path):
    from jailbee.git import rev_parse_remote

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )
    assert rev_parse_remote(tmp_path, "origin", "main") is None


def test_show_file_at_ref_returns_content(mocker, tmp_path):
    from jailbee.git import show_file_at_ref

    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout="autostart:\n  on_create: []\n", stderr=""),
    )
    result = show_file_at_ref(tmp_path, "refs/heads/feature", ".gie/config.yaml")

    assert result == "autostart:\n  on_create: []\n"
    args = run.call_args[0][0]
    assert args == ["git", "show", "refs/heads/feature:.gie/config.yaml"]
    assert run.call_args[1]["cwd"] == tmp_path
    assert run.call_args[1]["check"] is False


def test_show_file_at_ref_returns_none_when_missing(mocker, tmp_path):
    from jailbee.git import show_file_at_ref

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=128, stdout="", stderr="path does not exist"),
    )
    assert show_file_at_ref(tmp_path, "refs/heads/feature", ".gie/config.yaml") is None


def test_show_file_at_ref_returns_none_when_git_absent(mocker, tmp_path):
    from jailbee.git import show_file_at_ref

    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError)
    assert show_file_at_ref(tmp_path, "refs/heads/feature", ".gie/config.yaml") is None


def test_show_file_at_ref_empty_file_is_empty_string_not_none(mocker, tmp_path):
    """An empty committed config is a real state, distinct from "no such file"."""
    from jailbee.git import show_file_at_ref

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout="", stderr=""),
    )
    assert show_file_at_ref(tmp_path, "refs/heads/feature", ".gie/config.yaml") == ""


def test_get_current_branch_returns_branch_name(mocker, tmp_path):
    from jailbee.git import get_current_branch

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="feat/foo\n", stderr="")

    assert get_current_branch(tmp_path) == "feat/foo"
    call_args = mock_run.call_args
    assert call_args.args[0] == ["git", "symbolic-ref", "--short", "HEAD"]
    assert call_args.kwargs["cwd"] == tmp_path


def test_get_current_branch_returns_none_when_detached_head(mocker, tmp_path):
    """Detached HEAD → `git symbolic-ref` exits non-zero → None."""
    from jailbee.git import get_current_branch

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(
        args=[],
        returncode=128,
        stdout="",
        stderr="fatal: ref HEAD is not a symbolic ref\n",
    )

    assert get_current_branch(tmp_path) is None


def test_get_checkout_label_is_the_branch_name(mocker, tmp_path):
    from jailbee.git import get_checkout_label

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="main\n", stderr="")

    assert get_checkout_label(tmp_path) == "main"
    assert mock_run.call_count == 1


def test_get_checkout_label_is_the_short_sha_on_a_detached_head(mocker, tmp_path):
    from jailbee.git import get_checkout_label

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.side_effect = [
        CompletedProcess(args=[], returncode=128, stdout="", stderr="not a symbolic ref"),
        CompletedProcess(args=[], returncode=0, stdout="a1b2c3d\n", stderr=""),
    ]

    assert get_checkout_label(tmp_path) == "@a1b2c3d"
    assert mock_run.call_args.args[0] == ["git", "rev-parse", "--short", "HEAD"]


def test_get_checkout_label_is_none_when_git_cannot_say(mocker, tmp_path):
    from jailbee.git import get_checkout_label

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=128, stdout="", stderr="")

    assert get_checkout_label(tmp_path) is None


def test_get_current_branch_returns_none_when_no_git_binary(mocker, tmp_path):
    from jailbee.git import get_current_branch

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert get_current_branch(tmp_path) is None


def test_fetch_url_invokes_git_fetch_with_refspec(mocker, tmp_path):
    from jailbee.git import fetch_url

    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    fetch_url(tmp_path, "ext::echo hello", "+refs/heads/feat/foo:refs/jailbee/feat-foo/feat/foo")

    mock_call.assert_called_once()
    call = mock_call.call_args
    assert call.args[0] == [
        "git",
        "-c",
        "protocol.ext.allow=always",
        "fetch",
        "--no-recurse-submodules",
        "ext::echo hello",
        "+refs/heads/feat/foo:refs/jailbee/feat-foo/feat/foo",
    ]
    assert call.kwargs["cwd"] == tmp_path


def test_fetch_url_raises_on_nonzero(mocker, tmp_path):
    from jailbee.git import GitError, fetch_url

    mocker.patch("jailbee.git.subprocess.call", return_value=128)

    with pytest.raises(GitError, match=r"git fetch failed \(exit 128\)"):
        fetch_url(tmp_path, "ext::false", "+refs/heads/x:refs/y/x")


def test_rev_parse_returns_oid(mocker, tmp_path):
    from jailbee.git import rev_parse

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[], returncode=0, stdout="abcdef1234567890\n", stderr=""
        ),
    )
    assert rev_parse(tmp_path, "refs/jailbee/feat-foo/feat/foo") == "abcdef1234567890"


def test_rev_parse_returns_none_when_ref_missing(mocker, tmp_path):
    from jailbee.git import rev_parse

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[], returncode=128, stdout="", stderr="fatal: ambiguous"
        ),
    )
    assert rev_parse(tmp_path, "refs/missing/x") is None


def test_list_refs_returns_refs_under_prefix(mocker, tmp_path):
    from jailbee.git import list_refs

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[],
            returncode=0,
            stdout=("refs/jailbee/feat-foo/feat/foo\nrefs/jailbee/feat-foo/feat/bar\n"),
            stderr="",
        ),
    )
    assert list_refs(tmp_path, "refs/jailbee/feat-foo/") == [
        "refs/jailbee/feat-foo/feat/foo",
        "refs/jailbee/feat-foo/feat/bar",
    ]


def test_list_refs_returns_empty_on_no_matches(mocker, tmp_path):
    from jailbee.git import list_refs

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    assert list_refs(tmp_path, "refs/jailbee/none/") == []


def test_list_refs_returns_empty_on_nonzero(mocker, tmp_path):
    from jailbee.git import list_refs

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr="err"),
    )
    assert list_refs(tmp_path, "refs/jailbee/none/") == []


def test_delete_ref_invokes_update_ref_d(mocker, tmp_path):
    from jailbee.git import delete_ref

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    delete_ref(tmp_path, "refs/jailbee/feat-foo/feat/foo")
    assert mock_run.call_args.args[0] == [
        "git",
        "update-ref",
        "-d",
        "refs/jailbee/feat-foo/feat/foo",
    ]


def test_delete_ref_swallows_failure(mocker, tmp_path):
    """delete_ref must never raise — cleanup is best-effort."""
    from jailbee.git import delete_ref

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr="err"),
    )
    delete_ref(tmp_path, "refs/jailbee/x/y")


def test_log_oneline_returns_lines(mocker, tmp_path):
    from jailbee.git import log_oneline

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[],
            returncode=0,
            stdout="abc1234 Fix\ndef5678 Add tests\n",
            stderr="",
        ),
    )
    assert log_oneline(tmp_path, "abc..def") == [
        "abc1234 Fix",
        "def5678 Add tests",
    ]


def test_log_oneline_returns_empty_on_nonzero(mocker, tmp_path):
    from jailbee.git import log_oneline

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=128, stdout="", stderr="bad"),
    )
    assert log_oneline(tmp_path, "x..y") == []


def test_local_branch_exists_true(mocker, tmp_path):
    from jailbee.git import local_branch_exists

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    assert local_branch_exists(tmp_path, "feat/foo") is True
    assert mock_run.call_args.args[0] == [
        "git",
        "show-ref",
        "--verify",
        "--quiet",
        "refs/heads/feat/foo",
    ]


def test_local_branch_exists_false(mocker, tmp_path):
    from jailbee.git import local_branch_exists

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    )
    assert local_branch_exists(tmp_path, "feat/missing") is False


def test_remote_ref_exists_true(mocker, tmp_path):
    from jailbee.git import remote_ref_exists

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    assert remote_ref_exists(tmp_path, "origin", "feat/foo") is True
    assert mock_run.call_args.args[0] == [
        "git",
        "show-ref",
        "--verify",
        "--quiet",
        "refs/remotes/origin/feat/foo",
    ]


def test_remote_ref_exists_false(mocker, tmp_path):
    from jailbee.git import remote_ref_exists

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    )
    assert remote_ref_exists(tmp_path, "origin", "feat/missing") is False


def test_is_merged_into_true(mocker, tmp_path):
    from jailbee.git import is_merged_into

    mock_run = mocker.patch("jailbee.git.subprocess.run")
    mock_run.return_value = CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    assert is_merged_into(tmp_path, "feat/foo", "HEAD") is True
    assert mock_run.call_args.args[0] == [
        "git",
        "merge-base",
        "--is-ancestor",
        "refs/heads/feat/foo",
        "HEAD",
    ]


def test_is_merged_into_false(mocker, tmp_path):
    from jailbee.git import is_merged_into

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    )
    assert is_merged_into(tmp_path, "feat/foo", "HEAD") is False


def test_is_merged_into_handles_oserror(mocker, tmp_path):
    from jailbee.git import is_merged_into

    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError("git"))

    assert is_merged_into(tmp_path, "feat/foo", "HEAD") is False


def test_is_ancestor_distinguishes_false_from_execution_failure(mocker, tmp_path):
    from jailbee.git import is_ancestor

    run = mocker.patch("jailbee.git.subprocess.run")
    run.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=128, stdout="", stderr="fatal"),
    ]

    assert is_ancestor(tmp_path, "old", "new") is True
    assert is_ancestor(tmp_path, "old", "new") is False
    assert is_ancestor(tmp_path, "old", "new") is None


def test_is_ancestor_returns_none_when_git_cannot_execute(mocker, tmp_path):
    from jailbee.git import is_ancestor

    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError("git"))

    assert is_ancestor(tmp_path, "old", "new") is None


def test_checkout_branch_invokes_git_checkout(mocker, tmp_path):
    from jailbee.git import checkout_branch

    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    checkout_branch(tmp_path, "feat/foo")

    mock_call.assert_called_once()
    call = mock_call.call_args
    assert call.args[0] == ["git", "checkout", "feat/foo"]
    assert call.kwargs["cwd"] == tmp_path


def test_checkout_branch_raises_on_failure(mocker, tmp_path):
    from jailbee.git import GitError, checkout_branch

    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    with pytest.raises(GitError, match=r"git checkout failed \(exit 1\)"):
        checkout_branch(tmp_path, "feat/foo")


def test_merge_ref_ff_only(mocker, tmp_path):
    from jailbee.git import merge_ref

    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    merge_ref(tmp_path, "refs/jailbee/feat-foo/feat/foo", message=None, no_ff=False, ff_only=True)

    call = mock_call.call_args
    assert call.args[0] == ["git", "merge", "--ff-only", "refs/jailbee/feat-foo/feat/foo"]
    assert call.kwargs["cwd"] == tmp_path


def test_merge_ref_no_ff_with_message(mocker, tmp_path):
    from jailbee.git import merge_ref

    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    merge_ref(
        tmp_path,
        "refs/jailbee/feat-foo/feat/foo",
        message="Merge branch 'feat/foo' from container feat-foo",
        no_ff=True,
        ff_only=False,
    )

    assert mock_call.call_args.args[0] == [
        "git",
        "merge",
        "--no-ff",
        "-m",
        "Merge branch 'feat/foo' from container feat-foo",
        "refs/jailbee/feat-foo/feat/foo",
    ]


def test_merge_ref_raises_on_failure(mocker, tmp_path):
    from jailbee.git import GitError, merge_ref

    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    with pytest.raises(GitError, match=r"git merge failed \(exit 1\)"):
        merge_ref(tmp_path, "x", message=None, no_ff=False, ff_only=False)


def test_delete_branch_invokes_git_branch_d(mocker, tmp_path):
    from jailbee.git import delete_branch

    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    delete_branch(tmp_path, "feat/foo")

    call = mock_call.call_args
    assert call.args[0] == ["git", "branch", "-d", "feat/foo"]
    assert call.kwargs["cwd"] == tmp_path


def test_delete_branch_raises_on_failure(mocker, tmp_path):
    from jailbee.git import GitError, delete_branch

    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    with pytest.raises(GitError, match=r"git branch -d failed \(exit 1\)"):
        delete_branch(tmp_path, "feat/foo")


def test_push_url_invokes_git_with_protocol_ext_allowed(mocker, tmp_path):
    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.push_url(tmp_path, "ext::echo dummy", "+refs/heads/main:refs/jailbee/host/main")

    mock_call.assert_called_once()
    args, kwargs = mock_call.call_args
    assert args[0] == [
        "git",
        "-c",
        "protocol.ext.allow=always",
        "push",
        "--no-recurse-submodules",
        "ext::echo dummy",
        "+refs/heads/main:refs/jailbee/host/main",
    ]
    assert kwargs == {"cwd": tmp_path}


def test_push_url_quiet_discards_git_output(mocker, tmp_path):
    mock_call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.push_url(
        tmp_path,
        "ext::echo dummy",
        "refs/heads/main:refs/jailbee/base/main",
        quiet=True,
    )

    _, kwargs = mock_call.call_args
    assert kwargs == {
        "cwd": tmp_path,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }


def test_push_url_raises_git_error_on_non_zero_exit(mocker, tmp_path):
    mocker.patch("jailbee.git.subprocess.call", return_value=1)
    with pytest.raises(git.GitError) as excinfo:
        git.push_url(tmp_path, "ext::echo dummy", "+refs/heads/main:refs/jailbee/host/main")
    assert "exit 1" in str(excinfo.value)


def test_fast_forward_branch_returns_true_on_ff(mocker):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=0)
    ok = git.fast_forward_branch(Path("/repo"), "dev", "refs/jailbee/feat-x/feat/x")
    assert ok is True
    # the fetch refspec maps the source ref onto refs/heads/dev (no leading '+')
    called = run.call_args.args[0]
    assert called[:3] == ["git", "fetch", "."]
    assert "refs/jailbee/feat-x/feat/x:refs/heads/dev" in called


def test_fast_forward_branch_returns_false_on_non_ff(mocker):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=1)
    assert git.fast_forward_branch(Path("/repo"), "dev", "refs/x") is False


def test_update_ref_uses_the_compare_and_swap_form(mocker, tmp_path):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")

    assert git.update_ref(tmp_path, "refs/heads/x", "new", old_oid="old") is True
    args = run.call_args[0][0]
    assert args == ["git", "update-ref", "refs/heads/x", "new", "old"]


def test_update_ref_without_old_oid_omits_the_guard(mocker, tmp_path):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")

    assert git.update_ref(tmp_path, "refs/heads/x", "new") is True
    assert run.call_args[0][0] == ["git", "update-ref", "refs/heads/x", "new"]


def test_update_ref_returns_false_when_the_swap_loses(mocker, tmp_path):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.Mock(returncode=1, stdout="", stderr="ref changed")

    assert git.update_ref(tmp_path, "refs/heads/x", "new", old_oid="old") is False


def _place_branch_mocks(mocker, *, old_oid, ancestor=True, wrote=True, current="other"):
    """Mock every helper `place_branch` reaches, so no real git is invoked.

    `current` is the repo's checked-out branch; the default is deliberately
    not the branch the tests place, so only the tests that opt in reach the
    checked-out refusal.

    Returns the `update_ref` and `run_capture` mocks — the two the assertions
    care about.
    """
    mocker.patch("jailbee.git.rev_parse", return_value=old_oid)
    mocker.patch("jailbee.git.get_current_branch", return_value=current)
    run_capture = mocker.patch("jailbee.git.run_capture", return_value=(ancestor, ""))
    update_ref = mocker.patch("jailbee.git.update_ref", return_value=wrote)
    return update_ref, run_capture


def test_place_branch_creates_an_absent_ref(mocker, tmp_path):
    from jailbee import git

    update_ref, _ = _place_branch_mocks(mocker, old_oid=None)

    assert git.place_branch(tmp_path, "x", "new") == ("created", None)
    update_ref.assert_called_once_with(tmp_path, "refs/heads/x", "new", old_oid=None)


def test_place_branch_reports_up_to_date_without_writing(mocker, tmp_path):
    from jailbee import git

    update_ref, run_capture = _place_branch_mocks(mocker, old_oid="new")

    assert git.place_branch(tmp_path, "x", "new") == ("up-to-date", "new")
    update_ref.assert_not_called()
    # No point asking git whether a commit is its own ancestor.
    run_capture.assert_not_called()


def test_place_branch_fast_forwards_with_the_real_old_oid(mocker, tmp_path):
    from jailbee import git

    update_ref, run_capture = _place_branch_mocks(mocker, old_oid="old", ancestor=True)

    assert git.place_branch(tmp_path, "x", "new") == ("fast-forwarded", "old")
    # The compare-and-swap guard must carry the OID actually read, not None:
    # an `old_oid=None` here would silently turn the fast-forward — the common
    # production path — into an unconditional overwrite.
    update_ref.assert_called_once_with(tmp_path, "refs/heads/x", "new", old_oid="old")
    assert run_capture.call_args.args == (
        str(tmp_path),
        ["merge-base", "--is-ancestor", "old", "new"],
    )


def test_place_branch_leaves_a_diverged_ref_alone(mocker, tmp_path):
    from jailbee import git

    update_ref, _ = _place_branch_mocks(mocker, old_oid="old", ancestor=False)

    assert git.place_branch(tmp_path, "x", "new") == ("diverged", "old")
    update_ref.assert_not_called()


def test_place_branch_forces_over_divergence_unconditionally(mocker, tmp_path):
    from jailbee import git

    update_ref, _ = _place_branch_mocks(mocker, old_oid="old", ancestor=False)

    assert git.place_branch(tmp_path, "x", "new", force=True) == ("forced", "old")
    # A forced write cannot use the swap guard: the whole point is to move a
    # ref whose current value the caller has decided not to respect.
    update_ref.assert_called_once_with(tmp_path, "refs/heads/x", "new", old_oid=None)


def test_place_branch_refuses_to_move_the_checked_out_branch(mocker, tmp_path):
    from jailbee import git

    # A clean fast-forward — refused anyway, because "x" is checked out here.
    update_ref, run_capture = _place_branch_mocks(mocker, old_oid="old", ancestor=True, current="x")

    assert git.place_branch(tmp_path, "x", "new") == ("checked-out", "old")
    # Moving the ref would leave this repo's index and working tree describing
    # `old`, so `git status` would report `new`'s changes as uncommitted
    # reversions and a commit would revert them for real.
    update_ref.assert_not_called()
    # Whether it *would* have been a fast-forward is moot when no move is allowed.
    run_capture.assert_not_called()


def test_place_branch_refuses_the_checked_out_branch_even_under_force(mocker, tmp_path):
    from jailbee import git

    update_ref, _ = _place_branch_mocks(mocker, old_oid="old", ancestor=False, current="x")

    assert git.place_branch(tmp_path, "x", "new", force=True) == ("checked-out", "old")
    # `force` overrides divergence, never a live index.
    update_ref.assert_not_called()


def test_place_branch_creates_an_absent_ref_head_already_points_at(mocker, tmp_path):
    from jailbee import git

    # HEAD on an unborn "x": creating the ref is correct and must not be
    # mistaken for moving one out from under a checkout.
    update_ref, _ = _place_branch_mocks(mocker, old_oid=None, current="x")

    assert git.place_branch(tmp_path, "x", "new") == ("created", None)
    update_ref.assert_called_once_with(tmp_path, "refs/heads/x", "new", old_oid=None)


def test_place_branch_up_to_date_is_not_a_refusal_on_the_checked_out_branch(mocker, tmp_path):
    from jailbee import git

    update_ref, _ = _place_branch_mocks(mocker, old_oid="new", current="x")

    # A no-op is a no-op wherever HEAD is; only a *moving* write is refused.
    assert git.place_branch(tmp_path, "x", "new") == ("up-to-date", "new")
    update_ref.assert_not_called()


def test_place_branch_reports_failed_when_the_write_is_refused(mocker, tmp_path):
    from jailbee import git

    _place_branch_mocks(mocker, old_oid="old", ancestor=True, wrote=False)

    assert git.place_branch(tmp_path, "x", "new") == ("failed", "old")


def test_place_branch_reports_failed_when_the_create_is_refused(mocker, tmp_path):
    from jailbee import git

    _place_branch_mocks(mocker, old_oid=None, wrote=False)

    assert git.place_branch(tmp_path, "x", "new") == ("failed", None)


def test_host_tree_dirty_true_when_status_nonempty(mocker):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=0, stdout=" M file\n")
    assert git.host_tree_dirty(Path("/repo")) is True


def test_host_tree_dirty_false_when_clean(mocker):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=0, stdout="")
    assert git.host_tree_dirty(Path("/repo")) is False


def test_submodule_update_invokes_recursive_with_file_protocol(mocker, tmp_path):
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.submodule_update(tmp_path)

    args = call.call_args.args[0]
    assert "submodule" in args and "update" in args
    assert "--init" in args and "--recursive" in args
    assert "protocol.file.allow=always" in args


def test_submodule_update_forces_checkout_past_update_none(mocker, tmp_path):
    """`submodule.<name>.update = none` would skip the submodule on a pull;
    `--checkout` overrides it so the host sub-repo follows its gitlink."""
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.submodule_update(tmp_path)

    assert "--checkout" in call.call_args.args[0]


def test_submodule_update_raises_on_failure(mocker, tmp_path):
    from jailbee import git

    mocker.patch("jailbee.git.subprocess.call", return_value=1)
    with pytest.raises(git.GitError):
        git.submodule_update(tmp_path)


def test_submodule_absorb_gitdirs_runs_in_repo_root(mocker, tmp_path):
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    git.submodule_absorb_gitdirs(tmp_path)

    args, kwargs = call.call_args
    assert args[0] == ["git", "submodule", "absorbgitdirs"]
    assert kwargs["cwd"] == tmp_path


def test_submodule_absorb_gitdirs_swallows_failure(mocker, tmp_path):
    """Best-effort: the objects are already across and the legacy layout works."""
    from jailbee import git

    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    git.submodule_absorb_gitdirs(tmp_path)  # must not raise


def test_fetch_url_multi_passes_all_refspecs(mocker, tmp_path):
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.fetch_url_multi(tmp_path, "ext::url", ["+HEAD:refs/x/HEAD", "+refs/heads/*:refs/x/heads/*"])
    args = call.call_args.args[0]
    assert args[:6] == [
        "git",
        "-c",
        "protocol.ext.allow=always",
        "fetch",
        "--no-recurse-submodules",
        "ext::url",
    ]
    assert args[6:] == ["+HEAD:refs/x/HEAD", "+refs/heads/*:refs/x/heads/*"]


def test_push_url_multi_raises_on_failure(mocker, tmp_path):
    from jailbee import git

    mocker.patch("jailbee.git.subprocess.call", return_value=1)
    with pytest.raises(git.GitError):
        git.push_url_multi(tmp_path, "ext::url", ["+HEAD:refs/y/HEAD"])


def test_init_subrepo_gitdir_creates_non_bare_gitdir_with_origin(tmp_path, monkeypatch):
    from jailbee import git

    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "t")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "t@t")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    gitdir = tmp_path / ".git/modules/lib"
    git.init_subrepo_gitdir(gitdir, "https://example.invalid/lib.git")
    assert git.run_capture(str(gitdir), ["config", "--get", "core.bare"]) == (True, "false\n")
    assert git.get_remote_url(gitdir, "origin") == "https://example.invalid/lib.git"
    assert not (tmp_path / "lib").exists()


def test_submodule_status_paths_parses_recursive_output(mocker, tmp_path):
    from jailbee import git

    out = " 1111111 lib (v1)\n-2222222 lib/nested\n+3333333 other (heads/x)\n"
    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout=out),
    )
    assert git.submodule_status_paths(tmp_path) == ["lib", "lib/nested", "other"]


def test_submodule_status_paths_empty_when_no_submodules(mocker, tmp_path):
    from jailbee import git

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout=""),
    )
    assert git.submodule_status_paths(tmp_path) == []


def test_run_capture_success_returns_stdout(mocker):
    fake = mocker.Mock(returncode=0, stdout="deadbeef\n")
    run = mocker.patch("jailbee.git.subprocess.run", return_value=fake)

    ok, out = git.run_capture("/some/repo", ["rev-parse", "HEAD"])

    assert ok is True
    assert out == "deadbeef\n"
    run.assert_called_once_with(
        ["git", "rev-parse", "HEAD"],
        cwd="/some/repo",
        capture_output=True,
        text=True,
        check=False,
    )


def test_run_capture_nonzero_returns_false(mocker):
    fake = mocker.Mock(returncode=1, stdout="")
    mocker.patch("jailbee.git.subprocess.run", return_value=fake)

    assert git.run_capture("/some/repo", ["merge-base", "--is-ancestor", "a", "b"]) == (False, "")


def test_run_capture_oserror_returns_false(mocker):
    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError)

    assert git.run_capture("/missing", ["status", "--porcelain"]) == (False, "")


# ---------------------------------------------------------------------------
# push_to_remote
# ---------------------------------------------------------------------------


def test_push_to_remote_legacy_builds_refspec_and_inherits_output(mocker, tmp_path):
    from jailbee.git import push_to_remote

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    push_to_remote(tmp_path, "origin", "refs/jailbee/feat-foo/feat/foo", "feat/foo")

    call.assert_called_once_with(
        ["git", "push", "origin", "refs/jailbee/feat-foo/feat/foo:refs/heads/feat/foo"],
        cwd=tmp_path,
    )


def test_push_to_remote_legacy_never_passes_force(mocker, tmp_path):
    from jailbee.git import push_to_remote

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    push_to_remote(tmp_path, "origin", "refs/jailbee/x/main", "main")

    args = call.call_args.args[0]
    assert "--force" not in args
    assert "--force-with-lease" not in args
    assert not any(spec.startswith("+") for spec in args)


def test_push_to_remote_legacy_raises_git_error_on_failure(mocker, tmp_path):
    from jailbee.git import GitError, push_to_remote

    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    with pytest.raises(GitError, match="git push failed"):
        push_to_remote(tmp_path, "origin", "refs/jailbee/x/feat/y", "feat/y")


def test_push_to_remote_without_a_terminal_names_the_credential_remedy(
    mocker, tmp_path, monkeypatch
):
    """Run by a dashboard, git cannot prompt (GIT_TERMINAL_PROMPT=0): the error
    must say how to make the push work without one, not only the exit code."""
    from jailbee.git import GitError, push_to_remote

    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    mocker.patch("jailbee.git.subprocess.call", return_value=128)

    with pytest.raises(GitError) as raised:
        push_to_remote(tmp_path, "origin", "refs/jailbee/x/feat/y", "feat/y")

    message = str(raised.value)
    assert "git push failed (exit 128)" in message
    # Exit 128 covers every fatal error, not only a refused credential: the
    # hint must not claim the credentials are what is missing.
    assert "If the remote needs credentials" in message
    assert "cannot ask for credentials" not in message
    assert "terminal prompts are disabled" in message
    assert "gh auth setup-git" in message
    assert "ssh-agent" in message


def test_push_to_remote_at_a_terminal_adds_no_credential_hint(mocker, tmp_path, monkeypatch):
    from jailbee.git import GitError, push_to_remote

    monkeypatch.delenv("GIT_TERMINAL_PROMPT", raising=False)
    mocker.patch("jailbee.git.subprocess.call", return_value=128)

    with pytest.raises(GitError) as raised:
        push_to_remote(tmp_path, "origin", "refs/jailbee/x/feat/y", "feat/y")

    assert str(raised.value) == "git push failed (exit 128)"


def test_push_to_remote_rejected_non_fast_forward_adds_no_credential_hint(
    mocker, tmp_path, monkeypatch
):
    from jailbee.git import GitError, push_to_remote

    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    mocker.patch("jailbee.git.subprocess.call", return_value=1)

    with pytest.raises(GitError) as raised:
        push_to_remote(tmp_path, "origin", "refs/jailbee/x/feat/y", "feat/y")

    assert str(raised.value) == "git push failed (exit 1)"


def test_check_ref_format_valid(mocker):
    from jailbee.git import check_ref_format

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = CompletedProcess([], 0, "", "")
    assert check_ref_format("feat/foo") is True
    assert run.call_args.args[0] == ["git", "check-ref-format", "--branch", "feat/foo"]


def test_check_ref_format_invalid(mocker):
    from jailbee.git import check_ref_format

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess([], 1, "", "bad"),
    )
    assert check_ref_format("bad..name") is False


def test_remote_branch_sha_returns_sha(mocker, tmp_path):
    from jailbee.git import remote_branch_sha

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess([], 0, "deadbeef\trefs/heads/feat/foo\n", ""),
    )
    assert remote_branch_sha(tmp_path, "origin", "feat/foo") == "deadbeef"


def test_remote_branch_sha_none_when_absent(mocker, tmp_path):
    from jailbee.git import remote_branch_sha

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess([], 0, "", ""),
    )
    assert remote_branch_sha(tmp_path, "origin", "nope") is None


def test_rename_branch_builds_command(mocker, tmp_path):
    from jailbee.git import rename_branch

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    rename_branch(tmp_path, "dev-1", "user/nice")
    call.assert_called_once_with(["git", "branch", "-m", "dev-1", "user/nice"], cwd=tmp_path)


def test_rename_branch_raises_on_failure(mocker, tmp_path):
    import pytest

    from jailbee.git import GitError, rename_branch

    mocker.patch("jailbee.git.subprocess.call", return_value=1)
    with pytest.raises(GitError, match="git branch -m failed"):
        rename_branch(tmp_path, "a", "b")


def test_set_upstream_builds_command(mocker, tmp_path):
    from jailbee.git import set_upstream

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    set_upstream(tmp_path, "user/nice", "origin/user/nice")
    call.assert_called_once_with(
        ["git", "branch", "--set-upstream-to=origin/user/nice", "user/nice"], cwd=tmp_path
    )


def test_push_to_remote_legacy_force_with_lease(mocker, tmp_path):
    from jailbee.git import push_to_remote

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    push_to_remote(
        tmp_path, "origin", "refs/jailbee/x/dev-1", "user/nice", force_with_lease="deadbeef"
    )
    call.assert_called_once_with(
        [
            "git",
            "push",
            "--force-with-lease=refs/heads/user/nice:deadbeef",
            "origin",
            "refs/jailbee/x/dev-1:refs/heads/user/nice",
        ],
        cwd=tmp_path,
    )


# ---------------------------------------------------------------------------
# commit_subject
# ---------------------------------------------------------------------------


def test_commit_subject_returns_subject_line(mocker, tmp_path):
    from jailbee.git import commit_subject

    run = mocker.patch(
        "jailbee.git.run_capture",
        return_value=(True, "feat: add the thing\n"),
    )

    assert commit_subject(tmp_path, "refs/jailbee/feat-foo/feat/foo") == "feat: add the thing"
    run.assert_called_once_with(
        str(tmp_path), ["log", "-1", "--format=%s", "refs/jailbee/feat-foo/feat/foo"]
    )


def test_commit_subject_returns_none_on_failure(mocker, tmp_path):
    from jailbee.git import commit_subject

    mocker.patch("jailbee.git.run_capture", return_value=(False, ""))

    assert commit_subject(tmp_path, "refs/jailbee/x/y") is None


def test_commit_subject_returns_none_on_empty_output(mocker, tmp_path):
    from jailbee.git import commit_subject

    mocker.patch("jailbee.git.run_capture", return_value=(True, "\n"))

    assert commit_subject(tmp_path, "refs/jailbee/x/y") is None


def test_list_branches_returns_short_names(mocker, tmp_path):
    from jailbee.git import list_branches

    mock_run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[],
            returncode=0,
            stdout="main\nfeat/foo\nbugfix/bar\n",
            stderr="",
        ),
    )
    assert list_branches(tmp_path) == ["main", "feat/foo", "bugfix/bar"]
    assert mock_run.call_args.args[0] == [
        "git",
        "for-each-ref",
        "--format=%(refname:short)",
        "refs/heads/",
    ]


def test_list_branches_returns_empty_on_nonzero(mocker, tmp_path):
    from jailbee.git import list_branches

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=128, stdout="", stderr="not a repo"),
    )
    assert list_branches(tmp_path) == []


def test_list_branches_returns_empty_when_git_missing(mocker, tmp_path):
    """Shell completion calls this; a missing git binary must not raise."""
    from jailbee.git import list_branches

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git"),
    )
    assert list_branches(tmp_path) == []


def test_list_remote_branches_strips_remote_prefix_and_head(mocker, tmp_path):
    from jailbee.git import list_remote_branches

    mock_run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[],
            returncode=0,
            stdout=(
                "refs/remotes/origin/HEAD\nrefs/remotes/origin/main\n"
                "refs/remotes/origin/release/2.1\n"
            ),
            stderr="",
        ),
    )
    assert list_remote_branches(tmp_path, "origin") == ["main", "release/2.1"]
    assert mock_run.call_args.args[0] == [
        "git",
        "for-each-ref",
        "--format=%(refname)",
        "refs/remotes/origin/",
    ]


def test_list_remote_branches_returns_empty_on_failure(mocker, tmp_path):
    from jailbee.git import list_remote_branches

    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError("git"))
    assert list_remote_branches(tmp_path, "origin") == []
    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=128, stdout="", stderr=""),
    )
    assert list_remote_branches(tmp_path, "origin") == []


def test_list_base_candidates_puts_local_first_and_dedupes(mocker, tmp_path):
    from jailbee.git import list_base_candidates

    mocker.patch("jailbee.git.list_branches", return_value=["main", "feat/a"])
    mocker.patch("jailbee.git.detect_upstream_remote", return_value="up")
    rb = mocker.patch(
        "jailbee.git.list_remote_branches", return_value=["main", "release/2.1", "feat/a"]
    )
    assert list_base_candidates(tmp_path) == ["main", "feat/a", "release/2.1"]
    rb.assert_called_once_with(tmp_path, "up")


def test_list_base_candidates_falls_back_to_origin(mocker, tmp_path):
    from jailbee.git import list_base_candidates

    mocker.patch("jailbee.git.list_branches", return_value=[])
    mocker.patch("jailbee.git.detect_upstream_remote", return_value=None)
    rb = mocker.patch("jailbee.git.list_remote_branches", return_value=["release/2.1"])
    assert list_base_candidates(tmp_path) == ["release/2.1"]
    rb.assert_called_once_with(tmp_path, "origin")


# ---------------------------------------------------------------------------
# get_head_sha
# ---------------------------------------------------------------------------


def test_get_head_sha_returns_the_sha(tmp_path, mocker):
    from jailbee.git import get_head_sha

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="abc123\n", stderr="")

    assert get_head_sha(tmp_path) == "abc123"
    assert run.call_args.args[0] == ["git", "rev-parse", "HEAD"]


def test_get_head_sha_returns_none_on_failure(tmp_path, mocker):
    """A repo with no commits yet exits non-zero — not an error, just no head."""
    from jailbee.git import get_head_sha

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=128, stdout="", stderr="fatal: ..."),
    )

    assert get_head_sha(tmp_path) is None


def test_get_head_sha_returns_none_when_git_is_missing(tmp_path, mocker):
    from jailbee.git import get_head_sha

    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError)

    assert get_head_sha(tmp_path) is None


# ---------------------------------------------------------------------------
# has_commit
# ---------------------------------------------------------------------------


def test_has_commit_true_when_cat_file_succeeds(tmp_path, mocker):
    from jailbee.git import has_commit

    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout="", stderr=""),
    )

    assert has_commit(tmp_path, "abc123") is True
    assert run.call_args.args[0] == ["git", "cat-file", "-e", "abc123^{commit}"]


def test_has_commit_false_when_object_is_absent(tmp_path, mocker):
    from jailbee.git import has_commit

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=1, stdout="", stderr=""),
    )

    assert has_commit(tmp_path, "abc123") is False


def test_has_commit_false_for_an_empty_sha_without_running_git(tmp_path, mocker):
    """An unknown head is not a git question — never shell out for it."""
    from jailbee.git import has_commit

    run = mocker.patch("jailbee.git.subprocess.run")

    assert has_commit(tmp_path, "") is False
    run.assert_not_called()


# ---------------------------------------------------------------------------
# diff_shortstat_between
# ---------------------------------------------------------------------------


def test_diff_shortstat_between_returns_stdout(tmp_path, mocker):
    from jailbee.git import diff_shortstat_between

    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(
            returncode=0, stdout=" 2 files changed, 12 insertions(+), 3 deletions(-)\n", stderr=""
        ),
    )

    out = diff_shortstat_between(tmp_path, "HEAD", "abc123")

    assert out is not None
    assert "12 insertions" in out
    assert run.call_args.args[0] == [
        "git",
        "diff",
        "--shortstat",
        "--ignore-submodules=dirty",
        "HEAD...abc123",
    ]


def test_diff_shortstat_between_returns_empty_string_when_clean(tmp_path, mocker):
    """Empty stdout means 'no changes', which must not be confused with None
    ('could not compute') — the two render as `clean` and `?` respectively."""
    from jailbee.git import diff_shortstat_between

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout="", stderr=""),
    )

    assert diff_shortstat_between(tmp_path, "HEAD", "abc123") == ""


def test_diff_shortstat_between_returns_none_on_failure(tmp_path, mocker):
    from jailbee.git import diff_shortstat_between

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=128, stdout="", stderr="fatal: bad object"),
    )

    assert diff_shortstat_between(tmp_path, "HEAD", "abc123") is None


# ---------------------------------------------------------------------------
# count_commits_between
# ---------------------------------------------------------------------------


def test_count_commits_between_returns_the_count(tmp_path, mocker):
    from jailbee.git import count_commits_between

    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=0, stdout="3\n", stderr=""),
    )

    assert count_commits_between(tmp_path, "HEAD", "abc123") == "3"
    assert run.call_args.args[0] == ["git", "rev-list", "--count", "HEAD..abc123"]


def test_count_commits_between_returns_none_on_failure(tmp_path, mocker):
    from jailbee.git import count_commits_between

    mocker.patch("jailbee.git.subprocess.run", side_effect=OSError)

    assert count_commits_between(tmp_path, "HEAD", "abc123") is None


# ---------------------------------------------------------------------------
# detect_upstream_remote
# ---------------------------------------------------------------------------


def _fake_git(mocker, *, remotes, config=None, head_symrefs=(), current_branch=None):
    """Dispatch `jailbee.git.subprocess.run` on argv, modelling a real repo.

    `remotes` is the output of `git remote`, `config` a `git config --get` map,
    `head_symrefs` the remotes that have a `refs/remotes/<r>/HEAD` symref, and
    `current_branch` what `git rev-parse --abbrev-ref HEAD` reports (None for a
    detached HEAD).
    """
    config = config or {}

    def run(argv, **kwargs):
        if argv[:2] == ["git", "remote"] and len(argv) == 2:
            out = "".join(f"{r}\n" for r in remotes)
            return CompletedProcess(args=argv, returncode=0, stdout=out, stderr="")
        if argv[:3] == ["git", "config", "--get"]:
            value = config.get(argv[3])
            if value is None:
                return CompletedProcess(args=argv, returncode=1, stdout="", stderr="")
            return CompletedProcess(args=argv, returncode=0, stdout=f"{value}\n", stderr="")
        if argv[:2] == ["git", "symbolic-ref"]:
            ref = argv[-1]
            if ref == "HEAD":
                if current_branch is None:
                    return CompletedProcess(
                        args=argv,
                        returncode=1,
                        stdout="",
                        stderr="fatal: ref HEAD is not a symbolic ref",
                    )
                return CompletedProcess(
                    args=argv, returncode=0, stdout=f"{current_branch}\n", stderr=""
                )
            for remote in head_symrefs:
                if ref == f"refs/remotes/{remote}/HEAD":
                    return CompletedProcess(
                        args=argv, returncode=0, stdout=f"{remote}/main\n", stderr=""
                    )
            return CompletedProcess(args=argv, returncode=1, stdout="", stderr="fatal: no such ref")
        raise AssertionError(f"unexpected git call: {argv}")

    return mocker.patch("jailbee.git.subprocess.run", side_effect=run)


def test_detect_upstream_remote_prefers_origin_when_it_exists(mocker, tmp_path):
    """Any repo that has an `origin` keeps behaving exactly as it did before.

    Deliberately ahead of every other signal: a fork workflow (`origin`=fork,
    `upstream`=canonical) would otherwise start pushing container work to the
    canonical repo the moment a branch happened to track it.
    """
    _fake_git(
        mocker,
        remotes=["origin", "upstream"],
        config={"remote.pushDefault": "upstream", "branch.main.remote": "upstream"},
        head_symrefs=["upstream"],
        current_branch="main",
    )

    assert git.detect_upstream_remote(tmp_path) == "origin"


def test_detect_upstream_remote_uses_the_sole_remote_whatever_its_name(mocker, tmp_path):
    _fake_git(mocker, remotes=["public"], current_branch="main")

    assert git.detect_upstream_remote(tmp_path) == "public"


def test_detect_upstream_remote_honours_push_default(mocker, tmp_path):
    """`remote.pushDefault` is the git-native way to disambiguate; jailbee has no key of its own."""
    _fake_git(
        mocker,
        remotes=["public", "history"],
        config={"remote.pushDefault": "public"},
        current_branch="main",
    )

    assert git.detect_upstream_remote(tmp_path) == "public"


def test_detect_upstream_remote_falls_back_to_current_branch_tracking(mocker, tmp_path):
    _fake_git(
        mocker,
        remotes=["public", "history"],
        config={"branch.main.remote": "public"},
        current_branch="main",
    )

    assert git.detect_upstream_remote(tmp_path) == "public"


def test_detect_upstream_remote_uses_the_remote_that_has_a_head_symref(mocker, tmp_path):
    """The signal that survives `git remote rename` and an unpushed branch.

    A fresh local branch has no `branch.<b>.remote` at all, so tracking alone
    leaves a two-remote repo unresolved. `refs/remotes/<r>/HEAD` exists only
    for the remote the repo was cloned from, and `git remote rename` moves it.
    """
    _fake_git(
        mocker,
        remotes=["history", "public"],
        head_symrefs=["public"],
        current_branch="feature/x",
    )

    assert git.detect_upstream_remote(tmp_path) == "public"


def test_detect_upstream_remote_returns_none_when_genuinely_ambiguous(mocker, tmp_path):
    """Two remotes, no `origin`, no pushDefault, no tracking, no HEAD symref."""
    _fake_git(mocker, remotes=["history", "public"], current_branch="feature/x")

    assert git.detect_upstream_remote(tmp_path) is None


def test_detect_upstream_remote_returns_none_without_remotes(mocker, tmp_path):
    _fake_git(mocker, remotes=[])

    assert git.detect_upstream_remote(tmp_path) is None


def test_detect_upstream_remote_returns_none_without_git(mocker, tmp_path):
    mocker.patch("jailbee.git.subprocess.run", side_effect=FileNotFoundError("git not found"))

    assert git.detect_upstream_remote(tmp_path) is None


def test_detect_upstream_remote_ignores_signals_naming_a_missing_remote(mocker, tmp_path):
    """Stale config must not win: `remote.pushDefault` can outlive the remote."""
    _fake_git(
        mocker,
        remotes=["history", "public"],
        config={"remote.pushDefault": "deleted-remote"},
        head_symrefs=["public"],
        current_branch="feature/x",
    )

    assert git.detect_upstream_remote(tmp_path) == "public"


# ---------------------------------------------------------------------------
# host-side helpers honour a non-default remote name
# ---------------------------------------------------------------------------


def test_detect_default_branch_uses_the_given_remote(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="public/dev\n", stderr=""),
    )

    assert git.detect_default_branch(tmp_path, "public") == "dev"
    assert run.call_args.args[0] == [
        "git",
        "symbolic-ref",
        "--short",
        "refs/remotes/public/HEAD",
    ]


def test_get_remote_url_uses_the_given_remote(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(
            args=[], returncode=0, stdout="git@github.com:Acme/repo.git\n", stderr=""
        ),
    )

    assert git.get_remote_url(tmp_path, "public") == "git@github.com:Acme/repo.git"
    assert run.call_args.args[0] == ["git", "remote", "get-url", "public"]


def test_fetch_remote_ref_uses_the_given_remote(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )

    git.fetch_remote_ref(tmp_path, "public", "feat/x")

    assert run.call_args.args[0] == ["git", "fetch", "public", "feat/x"]


def test_fetch_remote_ref_names_the_remote_in_the_error(mocker, tmp_path):
    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr="boom"),
    )

    with pytest.raises(git.GitFetchError, match="git fetch public feat/x"):
        git.fetch_remote_ref(tmp_path, "public", "feat/x")


def test_rev_parse_remote_uses_the_given_remote(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=0, stdout="deadbeef\n", stderr=""),
    )

    assert git.rev_parse_remote(tmp_path, "public", "feat/x") == "deadbeef"
    assert run.call_args.args[0][-1] == "refs/remotes/public/feat/x"


def test_branch_exists_in_source_checks_the_given_remote(mocker, tmp_path):
    run = mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=""),
    )

    assert git.branch_exists_in_source(tmp_path, "public", "feat/x") is False
    checked = [call.args[0][-1] for call in run.call_args_list]
    assert checked == ["refs/heads/feat/x", "refs/remotes/public/feat/x"]


def test_push_to_remote_uses_the_given_remote(mocker, tmp_path):
    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    git.push_to_remote(tmp_path, "public", "refs/jailbee/x/feat", "feat")

    assert call.call_args.args[0] == [
        "git",
        "push",
        "public",
        "refs/jailbee/x/feat:refs/heads/feat",
    ]


def test_remove_origin_runs_git_remote_remove(mocker, tmp_path):
    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=0, stderr="")

    git.remove_origin(tmp_path)

    args, kwargs = run.call_args
    assert args[0] == ["git", "remote", "remove", "origin"]
    assert kwargs["cwd"] == tmp_path


def test_remove_origin_raises_on_failure(mocker, tmp_path):
    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.MagicMock(returncode=2, stderr="No such remote")

    with pytest.raises(git.GitError):
        git.remove_origin(tmp_path)


def test_tags_reachable_from_lists_both_tag_kinds(mocker, tmp_path):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="v1.0\nv1.1\n", stderr="")

    assert git.tags_reachable_from(tmp_path, "refs/heads/main") == ["v1.0", "v1.1"]
    assert run.call_args[0][0] == ["git", "tag", "--merged", "refs/heads/main"]


def test_tags_reachable_from_returns_empty_on_failure(mocker, tmp_path):
    from jailbee import git

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=1, stdout="", stderr="fatal: bad ref"),
    )
    assert git.tags_reachable_from(tmp_path, "refs/heads/nope") == []


def test_tags_reachable_from_no_git_binary(mocker, tmp_path):
    from jailbee import git

    mocker.patch(
        "jailbee.git.subprocess.run",
        side_effect=FileNotFoundError("git not found"),
    )

    assert git.tags_reachable_from(tmp_path, "refs/heads/main") == []


@pytest.mark.parametrize(
    ("policy", "expected_flag"),
    [("none", "--no-tags"), ("all", "--tags")],
)
def test_fetch_url_passes_the_tag_flag(mocker, tmp_path, policy, expected_flag):
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.fetch_url(tmp_path, "ext::x", "+refs/heads/a:refs/jailbee/s/a", tags=policy)
    assert expected_flag in call.call_args[0][0]


def test_fetch_url_reachable_passes_no_tag_flag(mocker, tmp_path):
    """git's own auto-follow already does exactly `reachable` — measured, see spec."""
    from jailbee import git

    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    git.fetch_url(tmp_path, "ext::x", "+refs/heads/a:refs/jailbee/s/a", tags="reachable")
    argv = call.call_args[0][0]
    assert "--tags" not in argv
    assert "--no-tags" not in argv


# A restricted remote SSH session never writes the host's checked-out tree.


_TREE_WRITERS = [
    ("checkout_branch", lambda: git.checkout_branch(Path("/repo"), "main")),
    (
        "merge_ref",
        lambda: git.merge_ref(Path("/repo"), "refs/x", message=None, no_ff=False, ff_only=True),
    ),
    ("submodule_update", lambda: git.submodule_update(Path("/repo"))),
    (
        "init_subrepo_gitdir",
        lambda: git.init_subrepo_gitdir(Path("/repo/.git/modules/sub"), "ext::x"),
    ),
]


@pytest.mark.parametrize(("name", "call"), _TREE_WRITERS)
def test_tree_writers_refuse_in_a_restricted_remote_session(mocker, monkeypatch, name, call):
    monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", "1")
    spawn = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    with pytest.raises(git.HostTreeWriteRefusedError, match="checked-out working tree"):
        call()

    spawn.assert_not_called()


@pytest.mark.parametrize(("name", "call"), _TREE_WRITERS)
def test_tree_writers_run_outside_a_remote_session(mocker, monkeypatch, name, call):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    spawn = mocker.patch("jailbee.git.subprocess.call", return_value=0)

    if name == "init_subrepo_gitdir":
        mocker.patch("pathlib.Path.mkdir")
        run = mocker.patch("jailbee.git.subprocess.run", return_value=mocker.Mock(returncode=0))
        call()
        assert run.call_count == 3
    else:
        call()
        spawn.assert_called_once()


@pytest.mark.parametrize(
    ("probe", "expected"),
    [
        (lambda root: git._remote_head_branch(root, "origin"), None),
        (lambda root: git._existing_refs(root, ["refs/heads/main"]), set()),
        (git.list_remotes, []),
        (lambda root: git._remote_has_head_symref(root, "origin"), False),
        (lambda root: git.config_get(root, "remote.pushDefault"), None),
        (git.get_current_branch, None),
        (git.detect_upstream_remote, None),
        (lambda root: git.detect_default_branch(root, "origin"), "main"),
    ],
)
def test_local_discovery_timeout_preserves_fallback(mocker, tmp_path, probe, expected):
    def expire(argv, **kwargs):
        assert 0 < (kwargs.get("timeout") or 0) <= 30
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    mocker.patch("jailbee.git.subprocess.run", side_effect=expire)
    assert probe(tmp_path) == expected


def test_network_fetch_retains_no_discovery_deadline(mocker, tmp_path):
    def run(argv, **kwargs):
        assert "timeout" not in kwargs
        return CompletedProcess(argv, 0, "", "")

    mocker.patch("jailbee.git.subprocess.run", side_effect=run)
    git.fetch_remote_ref(tmp_path, "origin", "main")


def test_the_refusal_is_a_git_error_every_caller_already_handles():
    assert issubclass(git.HostTreeWriteRefusedError, git.GitError)


@pytest.mark.parametrize(
    ("func", "extra", "op"),
    [
        ("fetch_url", ("+refs/heads/x:refs/y/x",), "fetch"),
        ("push_url", ("+refs/heads/x:refs/y/x",), "push"),
        ("fetch_url_multi", (["+HEAD:refs/x/HEAD"],), "fetch"),
        ("push_url_multi", (["+HEAD:refs/x/HEAD"],), "push"),
    ],
)
def test_url_transports_take_an_optional_timeout(mocker, tmp_path, func, extra, op):
    """The orchestration broker bounds a child-driven transport; on expiry the
    killed git surfaces as a GitError naming the timeout."""
    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    getattr(git, func)(tmp_path, "ext::url", *extra, timeout=30)
    assert call.call_args.kwargs["timeout"] == 30

    call.side_effect = subprocess.TimeoutExpired(["git"], 30)
    with pytest.raises(git.GitError, match=rf"git {op} timed out after 30s"):
        getattr(git, func)(tmp_path, "ext::url", *extra, timeout=30)


@pytest.mark.parametrize("func", ["fetch_url", "fetch_url_multi", "push_url_multi"])
def test_url_transports_pass_no_timeout_by_default(mocker, tmp_path, func):
    call = mocker.patch("jailbee.git.subprocess.call", return_value=0)
    refspec = "+HEAD:refs/x/HEAD"
    getattr(git, func)(tmp_path, "ext::url", [refspec] if "multi" in func else refspec)
    assert "timeout" not in call.call_args.kwargs


@pytest.mark.parametrize("returncode,stdout,raises", [(0, "", False), (1, "", True)])
def test_remote_branch_sha_strict_distinguishes_failure(
    mocker, tmp_path, returncode, stdout, raises
):
    from jailbee import git

    mocker.patch(
        "jailbee.git.subprocess.run",
        return_value=mocker.Mock(returncode=returncode, stdout=stdout, stderr="offline"),
    )
    if raises:
        with pytest.raises(git.GitError, match="offline"):
            git.remote_branch_sha_strict(tmp_path, "origin", "topic")
    else:
        assert git.remote_branch_sha_strict(tmp_path, "origin", "topic") is None


@pytest.mark.parametrize("status,expected", [(0, True), (1, False)])
def test_commit_object_exists_verifies_actual_commit(mocker, tmp_path, status, expected):
    from jailbee import git

    run = mocker.patch("jailbee.git.subprocess.run", return_value=mocker.Mock(returncode=status))
    assert git.commit_object_exists(tmp_path, "b" * 40) is expected
    assert run.call_args.args[0] == ["git", "cat-file", "-e", "b" * 40 + "^{commit}"]
