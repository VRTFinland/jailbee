"""Best-effort selection of everyday browser tests for changed paths."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SHARED = ("frontend/src/components/ui/", "frontend/src/styles/", "src/jailbee/web/")
SHARED_FILES = {
    "frontend/src/protocol.ts",
    "frontend/src/dashboard.ts",
    "frontend/src/App.vue",
}
# Backend modules no name match can reach: matching covers frontend/src only.
BACKEND_TESTS = {
    "src/jailbee/dashboard/system.py": "tests_e2e/test_host_bar.py",
    "src/jailbee/dashboard/system_bar.py": "tests_e2e/test_host_bar.py",
    "src/jailbee/state_service/host_history.py": "tests_e2e/test_host_bar.py",
}


def default_base(root: Path) -> str:
    refs = ("@{upstream}", "refs/heads/dev", "refs/heads/main", "refs/remotes/origin/HEAD")
    for ref in refs:
        resolved = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if resolved.returncode == 0:
            return subprocess.check_output(
                ["git", "merge-base", "HEAD", resolved.stdout.strip()],
                cwd=root,
                text=True,
                stderr=subprocess.PIPE,
            ).strip()
    raise ValueError("no upstream or default branch (dev, main, origin/HEAD)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base")
    parser.add_argument("--paths", nargs="*")
    args = parser.parse_args()
    root = args.root
    paths = args.paths
    if paths is None:
        try:
            base = args.base or default_base(root)
            print(f"Base: {base}", file=sys.stderr)
            output = subprocess.check_output(
                ["git", "diff", "--name-only", "--no-renames", "-z", base, "--"],
                cwd=root,
                stderr=subprocess.PIPE,
            )
            output += subprocess.check_output(
                ["git", "ls-files", "--others", "--exclude-standard", "-z"],
                cwd=root,
                stderr=subprocess.PIPE,
            )
            paths = [p.decode() for p in output.split(b"\0") if p]
        except (subprocess.CalledProcessError, ValueError) as exc:
            detail = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            if isinstance(detail, bytes):
                detail = detail.decode()
            print(f"Cannot determine changed paths; set BASE explicitly: {detail}", file=sys.stderr)
            return 2
    for path in paths:
        if path.endswith((".test.ts", ".spec.ts")):
            continue
        if path.startswith(SHARED) or path in SHARED_FILES:
            print(f"Full everyday tier: shared path {path}", file=sys.stderr)
            print("FULL")
            return 0
    tests = root / "tests_e2e"
    candidates = sorted(p for p in tests.glob("test_*.py") if p.name != "test_gallery_snapshots.py")
    eligible = {str(p.relative_to(root)) for p in candidates}
    selected: dict[str, str] = {}
    for path in paths:
        if path in eligible:
            selected[path] = "changed test"
        if (mapped := BACKEND_TESTS.get(path)) in eligible:
            selected[mapped] = f"mapped from {path}"
        if not path.startswith("frontend/src/"):
            continue
        stem = Path(path).stem
        if len(stem) < 3:
            continue
        words = (
            re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", stem).replace("_", " ").replace("-", " ").lower()
        )
        for test in candidates:
            content = test.read_text(encoding="utf-8").lower()
            test_name = test.stem.lower().replace("_", " ").replace("-", " ")
            if stem.lower() in content or words in content or words in test_name:
                selected[str(test.relative_to(root))] = f"matches {path} (best effort)"
    if not selected:
        print("No related everyday e2e tests found (best effort).", file=sys.stderr)
    for path, reason in sorted(selected.items()):
        print(f"{path}: {reason}", file=sys.stderr)
    if selected:
        print(" ".join(sorted(selected)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
