"""Exercise related-test selection through its command-line boundary."""

import subprocess
import sys
from pathlib import Path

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
    assert result.stdout.splitlines() == ["tests_e2e/test_cards.py", "tests_e2e/test_changed.py"]


def test_shared_change_selects_full_tier(tmp_path: Path) -> None:
    result = run(tmp_path, "frontend/src/components/ui/Button.vue")
    assert result.stdout.strip() == "FULL"


def test_missing_upstream_fails_explicitly(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "set BASE explicitly" in result.stderr


def test_docs_change_selects_nothing(tmp_path: Path) -> None:
    result = run(tmp_path, "docs/guide.md")
    assert result.returncode == 0
    assert result.stdout == ""
    assert "no" in result.stderr.lower()
