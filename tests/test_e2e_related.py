"""Exercise related-test selection through its command-line boundary."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/e2e_related.py"


def run(root: Path, *paths: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--paths", *paths],
        capture_output=True,
        text=True,
        check=False,
    )


def test_selects_component_and_changed_test(tmp_path: Path) -> None:
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_cards.py").write_text('"ContainerCard"')
    (tests / "test_changed.py").write_text("other")
    result = run(tmp_path, "frontend/src/ContainerCard.vue", "tests_e2e/test_changed.py")
    assert result.returncode == 0
    assert result.stdout.split() == ["tests_e2e/test_cards.py", "tests_e2e/test_changed.py"]
    assert len(result.stdout.splitlines()) == 1


@pytest.mark.parametrize("name", ["Button.vue", "useSubmenus.ts"])
def test_shared_change_selects_full_tier(tmp_path: Path, name: str) -> None:
    result = run(tmp_path, f"frontend/src/components/ui/{name}")
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["FULL"]


@pytest.mark.parametrize("suffix", [".test.ts", ".spec.ts"])
def test_shared_unit_test_change_does_not_select_full_tier(tmp_path: Path, suffix: str) -> None:
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_menus.py").write_text('"useSubmenus"')
    result = run(tmp_path, f"frontend/src/components/ui/useSubmenus{suffix}")
    assert result.returncode == 0
    assert result.stdout == ""
    assert "No related everyday e2e tests found" in result.stderr


@pytest.mark.parametrize("default_ref", ["dev", "main", "origin/HEAD"])
def test_no_upstream_uses_default_branch_merge_base(tmp_path: Path, default_ref: str) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-qb", "work")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_work.py").write_text("base")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "default-tip")
    (tests / "test_default.py").write_text("default only")
    git("add", ".")
    git("commit", "-qm", "advance default branch")
    git("checkout", "-q", "work")
    (tests / "test_work.py").write_text("work only")
    git("commit", "-qam", "change work branch")
    # Lower-priority refs point at work so a wrong choice hides the change.
    if default_ref != "origin/HEAD":
        git("branch", default_ref, "default-tip")
    if default_ref == "dev":
        git("branch", "main", "work")
    git(
        "update-ref",
        "refs/remotes/origin/trunk",
        "default-tip" if default_ref == "origin/HEAD" else "work",
    )
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["tests_e2e/test_work.py"]
    assert f"Base: {base}" in result.stderr

    explicit = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--base", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert explicit.returncode == 0, explicit.stderr
    assert explicit.stdout == ""
    assert "Base: HEAD" in explicit.stderr


def test_no_default_branch_fails_explicitly(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-qb", "work", str(tmp_path)], check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ],
        cwd=tmp_path,
        check=True,
    )
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "set BASE explicitly" in result.stderr
    assert "no upstream or default branch" in result.stderr


def test_docs_change_selects_nothing(tmp_path: Path) -> None:
    result = run(tmp_path, "docs/guide.md")
    assert result.returncode == 0
    assert result.stdout == ""
    assert "no" in result.stderr.lower()


def test_matching_normalizes_names_and_rejects_non_tests(tmp_path: Path) -> None:
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_container_card.py").write_text("unrelated")
    (tests / "test_labels.py").write_text('"Container card"')
    (tests / "test_gallery_snapshots.py").write_text('"ContainerCard"')
    (tests / "test_bad.txt").write_text('"ContainerCard"')
    result = run(
        tmp_path,
        "frontend/src/ContainerCard.vue",
        "tests_e2e/test_bad.txt",
        "tests_e2e/test_gallery_snapshots.py",
    )
    assert result.stdout.split() == ["tests_e2e/test_container_card.py", "tests_e2e/test_labels.py"]


def test_git_changes_include_untracked_and_upstream(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-qb", "work")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_first.py").write_text("first")
    (tmp_path / ".gitignore").write_text("test_ignored.py\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "upstream")
    (tests / "test_first.py").write_text("changed")
    (tests / "test_upstream.py").write_text("upstream")
    git("add", ".")
    git("commit", "-qm", "upstream change")
    git("checkout", "-q", "work")
    git("branch", "--set-upstream-to", "upstream")
    (tests / "test_first.py").write_text("changed")
    git("commit", "-qam", "work change")
    git("branch", "dev")
    (tests / "test_second.py").write_text("new")
    (tests / "test_ignored.py").write_text("ignored")
    for options, expected_base, expected_files in (
        ([], base, ["tests_e2e/test_first.py", "tests_e2e/test_second.py"]),
        (["--base", "upstream"], "upstream", ["tests_e2e/test_second.py"]),
    ):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(tmp_path), *options],
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stdout.split() == expected_files
        assert f"Base: {expected_base}" in result.stderr


def test_make_related_and_web_test_at_exec_boundary(tmp_path: Path) -> None:
    import os
    import shlex
    import shutil

    root = Path(__file__).resolve().parents[1]
    shutil.copy(root / "Makefile", tmp_path / "Makefile")
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts/e2e_related.py")
    (tmp_path / "tests").mkdir()
    for name in ("__init__.py", "load_env.py"):
        shutil.copy(root / "tests" / name, tmp_path / "tests" / name)
    (tmp_path / "frontend").mkdir()
    (tmp_path / "tests_e2e").mkdir()
    (tmp_path / "tests_e2e/test_a.py").write_text("a")
    (tmp_path / "tests_e2e/test_b.py").write_text("b")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls"
    for name in ("npm", "uv"):
        stub = bindir / name
        stub.write_text(
            '#!/bin/bash\nprintf "%s|%s|%s|%s\\n" "'
            + name
            + '" "$*" "$JAILBEE_TEST_WORKERS" "$JAILBEE_TEST_TIME_SCALE" >> "$LOG"\n'
            'printf "arg=<%s>\\n" "$@" >> "$LOG"\n'
        )
        stub.chmod(0o755)
    python = bindir / "python3"
    python.write_text(
        '#!/bin/bash\nif [[ "$1" == -m ]]; then printf "python|%s\\n" "$*" >> "$LOG"; fi\n'
        f'exec {shlex.quote(sys.executable)} "$@"\n'
    )
    python.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "LOG": str(log),
        "CI": "false",
        "JAILBEE_TEST_WORKERS": "02",
        "JAILBEE_TEST_TIME_SCALE": "3.0",
    }

    def make(*args: str) -> str:
        log.unlink(missing_ok=True)
        subprocess.run(
            ["make", *args], cwd=tmp_path, env=env, check=True, capture_output=True, text=True
        )
        return log.read_text() if log.exists() else ""

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("add", ".")
    git("commit", "-qm", "base")
    (tmp_path / "tests_e2e/test_a.py").write_text("changed")
    (tmp_path / "tests_e2e/test_b.py").write_text("changed")
    result = make("web-e2e-related", "BASE=HEAD", "E2E_MARK=custom", "E2E_FILES=wrong")
    assert "pytest tests_e2e/test_a.py tests_e2e/test_b.py" in result
    assert "arg=<-m>\narg=<not snapshots>\n" in result
    (tmp_path / "tests_e2e/test_a.py").write_text("a")
    (tmp_path / "tests_e2e/test_b.py").write_text("b")
    assert make("web-e2e-related", "BASE=HEAD") == ""
    (tmp_path / "frontend/src/styles").mkdir(parents=True)
    (tmp_path / "frontend/src/styles/shared.css").write_text("shared")
    result = make("web-e2e-related", "BASE=HEAD", "E2E_MARK=custom", "E2E_FILES=wrong")
    assert "pytest tests_e2e -rfE" in result
    assert "arg=<-m>\narg=<not snapshots>\n" in result
    result = make("web-test")
    assert "python|-m tests.load_env --kind vitest" in result
    assert "npm|test -- --maxWorkers 2|2|3" in result


@pytest.mark.parametrize(
    "path",
    [
        "src/jailbee/dashboard/system.py",
        "src/jailbee/dashboard/system_bar.py",
        "src/jailbee/state_service/host_history.py",
    ],
)
def test_backend_change_alone_selects_host_bar(path: str) -> None:
    # The real tree, so a renamed source or browser test cannot go unnoticed.
    root = SCRIPT.parents[1]
    assert (root / path).is_file()
    result = run(root, path)
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["tests_e2e/test_host_bar.py"]
    assert f"tests_e2e/test_host_bar.py: mapped from {path}" in result.stderr


def test_backend_mapping_combines_with_other_matches_once(tmp_path: Path) -> None:
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_host_bar.py").write_text('"HostBar"')
    (tests / "test_cards.py").write_text('"ContainerCard"')
    result = run(
        tmp_path,
        "src/jailbee/dashboard/system.py",
        "src/jailbee/state_service/host_history.py",
        "frontend/src/HostBar.vue",
        "frontend/src/ContainerCard.vue",
        "tests_e2e/test_host_bar.py",
    )
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["tests_e2e/test_cards.py tests_e2e/test_host_bar.py"]


def test_full_tier_wins_over_backend_mapping(tmp_path: Path) -> None:
    tests = tmp_path / "tests_e2e"
    tests.mkdir()
    (tests / "test_host_bar.py").write_text("host")
    result = run(tmp_path, "src/jailbee/dashboard/system.py", "src/jailbee/web/app.py")
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["FULL"]


def test_backend_mapping_needs_its_browser_test(tmp_path: Path) -> None:
    result = run(tmp_path, "src/jailbee/dashboard/system.py")
    assert result.returncode == 0
    assert result.stdout == ""
    assert "No related everyday e2e tests found" in result.stderr
