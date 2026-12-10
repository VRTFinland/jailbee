#!/usr/bin/env python3
"""Run gallery snapshots as serial, individually bounded pytest batches."""

import argparse
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.load_env import time_scale  # noqa: E402

TARGET = "tests_e2e/test_gallery_snapshots.py::test_gallery_snapshot"
# Overlays already contain several captures. Keep that batch on its own.
BATCH_SIZE = 8


def batches(groups: list[str]) -> list[list[str]]:
    ordinary = [group for group in dict.fromkeys(groups) if group != "overlays"]
    chunks = [ordinary[i : i + BATCH_SIZE] for i in range(0, len(ordinary), BATCH_SIZE)]
    return [*chunks, ["overlays"]] if "overlays" in groups else chunks


def images() -> dict[str, str]:
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (ROOT / "tests_e2e" / "snapshots").glob("*.png")
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=os.environ.get("E2E_OUTPUT", "_build/e2e-results"))
    parser.add_argument("--groups", default=os.environ.get("GALLERY_GROUPS", ""))
    parser.add_argument("--update", action="store_true", default=os.environ.get("UPDATE") == "1")
    parser.add_argument("--pytest", default="uv run --group e2e pytest")
    args = parser.parse_args()
    scale = time_scale()
    env = {**os.environ, "JAILBEE_TEST_TIME_SCALE": str(scale)}
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / f"gallery-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
    command = shlex.split(args.pytest)
    print(f"Log: {log_path}", flush=True)
    timeout = 660 * scale

    with log_path.open("a", encoding="utf-8") as log:

        def run(arguments: list[str]) -> tuple[int, str, bool]:
            cmd = [*command, *arguments]
            log.write(f"$ {shlex.join(cmd)}\n")
            log.flush()
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
                cwd=ROOT,
                start_new_session=True,
            )
            try:
                text, _ = process.communicate(timeout=timeout)
                code, timed_out = process.returncode, False
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                text, _ = process.communicate()
                code, timed_out = 1, True
                text += "\nRunner timeout\n"
            except BaseException:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                raise
            log.write(text + "\n")
            log.flush()
            return code, text, timed_out

        code, text, _ = run([TARGET, "--collect-only", "-rfE", "-q"])
        cases = [line.strip() for line in text.splitlines() if line.startswith(TARGET + "[")]
        if code or not cases:
            print("Gallery collection failed; see log", file=sys.stderr)
            return 1
        code, text, _ = run(
            [
                cases[0],
                "-q",
                "-s",
                "-rfE",
                "--list-gallery-groups",
                "--output",
                str(output / "discovery"),
            ]
        )
        match = re.search(r"^GALLERY_GROUPS=(.+)$", text, re.MULTILINE)
        if code or not match:
            print("Gallery discovery failed; see log", file=sys.stderr)
            return 1
        discovered = match.group(1).split(",")
        groups = (
            [
                re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
                for name in args.groups.split(",")
                if name.strip()
            ]
            if args.groups
            else discovered
        )
        unknown = set(groups) - set(discovered)
        if unknown or not groups:
            print(f"Unknown or empty gallery groups: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        before = images()
        counts = {"passed": 0, "failed": 0, "timed out": 0}
        expected_by_case: dict[str, set[str]] = {}
        metadata: dict[str, dict[str, object]] = {}
        complete = True
        for batch_index, batch in enumerate(batches(groups), start=1):
            group = ",".join(batch)
            for case_index, case in enumerate(cases):
                artifact_dir = output / log_path.stem / str(batch_index) / str(case_index)
                flags = [
                    case,
                    "-q",
                    "-rfE",
                    "--timeout",
                    "600",
                    "--gallery-groups",
                    group,
                    "--output",
                    str(artifact_dir),
                ]
                if args.update:
                    flags.append("--update-gallery-snapshots")
                # pytest-playwright clears --output at the start of the session.
                export = artifact_dir.with_suffix(".expected.json")
                export.parent.mkdir(parents=True, exist_ok=True)
                env["JAILBEE_GALLERY_EXPECTED"] = str(export)
                code, text, expired = run(flags)
                if not args.groups:
                    if export.exists():
                        data = json.loads(export.read_text())
                        expected_by_case.setdefault(case, set()).update(data["expected"])
                        metadata[case] = data
                    else:
                        complete = False
                timed_out = expired or (
                    code != 0
                    and bool(
                        re.search(
                            r"(?im)\+{3,} Timeout \+{3,}$|"
                            r"^E\s+Failed: Timeout \(|"
                            r"^E\s+.*(?:TimeoutError|Timeout .* exceeded)",
                            text,
                        )
                    )
                )
                status = "timed out" if timed_out else "failed" if code else "passed"
                counts[status] += 1
                print(f"{group} {case}: {status}", flush=True)
        if not args.groups and complete:
            references = ROOT / "tests_e2e" / "snapshots"
            for case, expected in expected_by_case.items():
                data = metadata[case]
                stem, width, theme, profile = (
                    data[key] for key in ("stem", "width", "theme", "profile")
                )
                candidates = set(references.glob(f"{stem}-*.png"))
                candidates |= set(references.glob(f"{width}-{theme}-{profile}-*.png"))
                candidates |= set(references.glob(f"{width}-blue-{theme}-{profile}-*.png"))
                for orphan in sorted(candidates - {references / name for name in expected}):
                    if args.update:
                        orphan.unlink()
                    else:
                        print(f"No gallery group for reference {orphan.name}; delete it.")
                        counts["failed"] += 1
        elif not args.groups:
            print("Gallery reference export incomplete; orphan check skipped", file=sys.stderr)
            counts["failed"] += 1
        after = images()
        changed = sum(before.get(name) != after.get(name) for name in before.keys() | after.keys())
        print("\nResult       Count")
        for name, count in counts.items():
            print(f"{name:12} {count}")
        print(f"{'changed images':12} {changed}")
        return int(bool(counts["failed"] or counts["timed out"]))


if __name__ == "__main__":
    raise SystemExit(main())
