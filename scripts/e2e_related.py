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
    "frontend/src/tokens.css",
    "frontend/src/overlays.css",
}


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
            base = args.base
            if not base:
                upstream = subprocess.check_output(
                    ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
                    cwd=root,
                    text=True,
                    stderr=subprocess.PIPE,
                ).strip()
                base = subprocess.check_output(
                    ["git", "merge-base", "HEAD", upstream],
                    cwd=root,
                    text=True,
                    stderr=subprocess.PIPE,
                ).strip()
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
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode() if isinstance(exc.stderr, bytes) else exc.stderr
            print(f"Cannot determine changed paths; set BASE explicitly: {detail}", file=sys.stderr)
            return 2
    for path in paths:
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
