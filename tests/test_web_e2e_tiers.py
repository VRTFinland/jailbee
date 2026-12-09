"""The browser suite's two tiers: `make web-e2e` (everyday) and `make web-e2e-full`.

The gallery pixel comparisons are most of the suite's cost, so they carry the
`snapshots` marker and run only in the full tier, which CI and visual changes use.
"""

import ast
import os
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def pytest_command(target: str, *variables: str) -> list[str]:
    """The e2e pytest invocation `make <target> [VAR=value ...]` would run (a dry run)."""
    recipe = subprocess.run(
        ["make", "--no-print-directory", "-n", target, *variables],
        cwd=ROOT,
        # The tier variables may come from the environment; test the defaults.
        env={k: v for k, v in os.environ.items() if k not in {"E2E_MARK", "E2E_ARGS", "E2E_FILES"}},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.replace("\\\n", " ")
    runs = [line for line in recipe.splitlines() if "pytest tests_e2e" in line]
    assert len(runs) == 1, recipe
    invocation = runs[0].split("uv run --group e2e pytest ", 1)[1]
    return ["pytest", *shlex.split(invocation)]


def marker_option(argv: list[str]) -> str | None:
    values = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-m"]
    assert len(values) <= 1, argv
    return values[0] if values else None


def module_marks(path: Path) -> set[str]:
    """`pytest.mark.<name>` entries of a module's top-level `pytestmark`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            return {
                sub.attr
                for sub in ast.walk(node.value)
                if isinstance(sub, ast.Attribute)
                and isinstance(sub.value, ast.Attribute)
                and sub.value.attr == "mark"
            }
    return set()


def test_everyday_tier_skips_gallery_snapshots():
    argv = pytest_command("web-e2e")
    assert marker_option(argv) == "not snapshots"
    assert "snapshots" in module_marks(ROOT / "tests_e2e/test_gallery_snapshots.py")


def test_full_tier_runs_every_test():
    assert marker_option(pytest_command("web-e2e-full")) is None


def test_both_tiers_run_the_whole_suite_by_default():
    for target in ("web-e2e", "web-e2e-full"):
        argv = pytest_command(target)
        assert argv[argv.index("pytest") + 1] == "tests_e2e", target


def test_both_tiers_run_only_the_named_files():
    # A change runs only its related e2e files, in either tier.
    files = "tests_e2e/test_sessions.py tests_e2e/test_gallery_snapshots.py"
    for target in ("web-e2e", "web-e2e-full"):
        argv = pytest_command(target, f"E2E_FILES={files}")
        start = argv.index("pytest") + 1
        assert argv[start : start + 2] == files.split(), target
        assert "tests_e2e" not in argv, target


def test_both_tiers_let_idle_workers_steal_queued_tests():
    # `--dist load` once left 18 gallery cases queued on one worker for 55 min.
    for target in ("web-e2e", "web-e2e-full"):
        argv = pytest_command(target)
        assert argv[argv.index("--dist") + 1] == "worksteal", target


def test_only_the_gallery_module_is_in_the_snapshot_tier():
    marked = sorted(
        path.name
        for path in (ROOT / "tests_e2e").glob("test_*.py")
        if "snapshots" in module_marks(path)
    )
    assert marked == ["test_gallery_snapshots.py"]


def test_the_snapshot_marker_is_registered():
    markers = subprocess.run(
        [sys.executable, "-m", "pytest", "tests_e2e", "--markers", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "@pytest.mark.snapshots:" in markers


def test_web_ci_runs_the_full_tier():
    workflow = yaml.load(
        (ROOT / ".github/workflows/web.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader
    )
    commands = [step["run"] for step in workflow["jobs"]["test"]["steps"] if "run" in step]
    assert "make web-e2e-full" in commands
    assert "make web-e2e" not in commands
