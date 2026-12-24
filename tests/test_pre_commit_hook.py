"""Exercise the opt-in Ruff hook at the Git commit boundary."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
Git = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def git_env() -> dict[str, str]:
    # Do not let a parent Git invocation redirect commands at its own index.
    return {
        **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "UV_PROJECT_ENVIRONMENT": sys.prefix,
    }


@pytest.fixture
def repo(tmp_path: Path, git_env: dict[str, str]) -> tuple[Path, Git]:
    root = tmp_path / "repo with spaces"
    root.mkdir()

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=root, env=git_env, text=True, capture_output=True, check=check
        )

    git("init", "-q")
    git("config", "user.name", "Hook Test")
    git("config", "user.email", "hook@example.invalid")
    shutil.copy(ROOT / "pyproject.toml", root)
    hooks = root / ".githooks"
    hooks.mkdir()
    shutil.copy2(ROOT / ".githooks/pre-commit", hooks)
    git("config", "--local", "core.hooksPath", ".githooks")
    return root, git


def test_unstaged_fix_does_not_hide_staged_lint(repo: tuple[Path, Git]) -> None:
    root, git = repo
    path = "src/with spaces.py"
    file = root / path
    file.parent.mkdir()
    git("commit", "--allow-empty", "-qm", "base")
    head = git("rev-parse", "HEAD").stdout
    file.write_text("import sys\n")
    git("add", "--", path)
    file.write_text("value = 1\n")

    result = git("commit", "-qm", "lint violation", check=False)

    assert result.returncode != 0, result.stdout + result.stderr
    assert "F401" in result.stdout + result.stderr
    assert path in result.stdout + result.stderr
    assert git("rev-parse", "HEAD").stdout == head
    assert git("show", f":{path}").stdout == "import sys\n"
    assert file.read_text() == "value = 1\n"


@pytest.mark.parametrize("suffix", ["py", "pyi"])
def test_first_commit_rejects_staged_bad_format(repo: tuple[Path, Git], suffix: str) -> None:
    root, git = repo
    path = f"tests_e2e/with spaces.{suffix}"
    file = root / path
    file.parent.mkdir()
    file.write_text("value=1\n")
    git("add", "--", path)
    file.write_text("value = 1\n")

    result = git("commit", "-qm", "format violation", check=False)

    assert result.returncode != 0, result.stdout + result.stderr
    assert "Ruff format check failed" in result.stderr
    assert path in result.stdout + result.stderr
    assert git("rev-parse", "--verify", "HEAD", check=False).returncode != 0
    assert git("show", f":{path}").stdout == "value=1\n"
    assert file.read_text() == "value = 1\n"


def test_clean_index_commits_without_touching_unrelated_work(repo: tuple[Path, Git]) -> None:
    root, git = repo
    kept = root / "tests/with spaces.pyi"
    removed = root / "tests/delete me.py"
    untracked = root / "tests/not staged.py"
    outside = root / "outside.py"
    kept.parent.mkdir()
    removed.write_text("value = 1\n")
    git("add", "--", str(removed))
    git("commit", "-qm", "base")
    git("rm", "-q", "--cached", "--", str(removed))
    removed.write_text("import sys\n")
    kept.write_text("value: int\n")
    outside.write_text("import sys\n")
    git("add", "--", str(kept), str(outside))
    kept.write_text("import sys\n")
    untracked.write_text("import sys\n")

    git("commit", "-qm", "clean staged Python")

    assert git("show", "HEAD:tests/with spaces.pyi").stdout == "value: int\n"
    assert git("show", "HEAD:outside.py").stdout == "import sys\n"
    assert git("ls-tree", "--name-only", "HEAD", "tests/delete me.py").stdout == ""
    assert kept.read_text() == "import sys\n"
    assert untracked.read_text() == "import sys\n"
    assert removed.read_text() == "import sys\n"


@pytest.mark.parametrize("replace_regular", [False, True])
def test_staged_symlink_is_skipped(repo: tuple[Path, Git], replace_regular: bool) -> None:
    root, git = repo
    name = "src/link.py"
    path = root / name
    path.parent.mkdir()
    if replace_regular:
        path.write_text("value = 1\n")
        git("add", "--", name)
        git("commit", "-qm", "regular Python file")
        path.unlink()
    path.symlink_to("not valid Python.py")
    git("add", "--", name)
    path.unlink()
    path.write_text("import sys\n")

    result = git("commit", "-qm", "stage Python symlink", check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert git("ls-tree", "HEAD", name).stdout.startswith("120000 blob ")
    assert git("show", f"HEAD:{name}").stdout == "not valid Python.py"
    assert path.read_text() == "import sys\n"


def test_staged_executable_replacing_symlink_is_checked(repo: tuple[Path, Git]) -> None:
    root, git = repo
    name = "src/link.py"
    path = root / name
    path.parent.mkdir()
    path.symlink_to("other.py")
    git("add", "--", name)
    git("commit", "-qm", "symlink")
    path.unlink()
    path.write_text("import sys\n")
    git("add", "--chmod=+x", "--", name)
    path.unlink()
    path.symlink_to("other.py")

    result = git("commit", "-qm", "stage executable Python", check=False)

    assert result.returncode != 0, result.stdout + result.stderr
    assert "F401" in result.stdout + result.stderr
    assert name in result.stdout + result.stderr
    assert git("ls-tree", "HEAD", name).stdout.startswith("120000 blob ")
    assert git("ls-files", "--stage", "--", name).stdout.startswith("100755 ")
    assert git("show", f":{name}").stdout == "import sys\n"
    assert path.readlink() == Path("other.py")


def test_hook_reports_index_read_failure(tmp_path: Path, git_env: dict[str, str]) -> None:
    # Running outside a Git repo makes the initial index query fail.
    result = subprocess.run(
        [str(ROOT / ".githooks/pre-commit")],
        cwd=tmp_path,
        env={**git_env, "GIT_CEILING_DIRECTORIES": str(tmp_path.parent.resolve())},
        text=True,
        capture_output=True,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "Could not list staged Python changes" in result.stderr


def test_hook_reports_unreadable_staged_blob(
    repo: tuple[Path, Git], git_env: dict[str, str]
) -> None:
    root, git = repo
    path = "tests/missing.py"
    # A missing loose object leaves the path in the diff but no data to lint.
    git("update-index", "--add", "--cacheinfo", f"100644,{'1' * 40},{path}")
    assert git("diff", "--cached", "--name-only").stdout == f"{path}\n"

    result = subprocess.run(
        [str(root / ".githooks/pre-commit")], cwd=root, env=git_env, text=True, capture_output=True
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert f"Could not read staged file: {path}" in result.stderr
