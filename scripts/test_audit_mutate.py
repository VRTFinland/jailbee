#!/usr/bin/env python3
"""Bounded AST mutation audit using existing coverage.py per-test contexts.

Run from the repository root (coverage is an optional audit dependency)::

    uv run --with coverage python scripts/test_audit_mutate.py plan \\
      --coverage .local/test-audit/mutation/cov/combined \\
      --output .local/test-audit/mutation/plan.json --count 12
    uv run --group e2e --with coverage python scripts/test_audit_mutate.py run \\
      --plan .local/test-audit/mutation/plan.json --module inbox/waiting.py \\
      --output .local/test-audit/mutation/waiting.json

Each run is sequential and foreground. Run one module per shell call. The first
pass runs at most 40 covering nodes, prioritizing the module's own test file.
Survivors are confirmed against every file in the line's coverage contexts.
Never-kill observations apply only to executed tests and sampled mutants, not
tests omitted by this bound. Resource-limit failures are inconclusive, not kills.
The original bytes are restored in finally, never through git. Source caches are
purged before every test process, and bytecode writes are disabled. Results
include exact diffs, covering tests, failing test ids, and full-file confirmation.
A score describes only this deterministic sample, not the whole module. Run with
--ids to replay named mutants after strengthening tests; preserve baseline JSON.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

MODULES = (
    "egress.py",
    "config/models_net.py",
    "inbox/waiting.py",
    "orchestration/child_status.py",
    "lifecycle.py",
    "host_teardown.py",
    "egress_scope.py",
    "cli.py",
)
COMPARE = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.LtE: ast.Gt,
    ast.Gt: ast.LtE,
    ast.GtE: ast.Lt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}


def candidates(source: str) -> list[dict[str, Any]]:
    """Produce executable expression edits, never annotations or docstrings."""
    tree = ast.parse(source)
    lines = source.encode().splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    out: list[dict[str, Any]] = []

    def emit(node: ast.expr, replacement: str, kind: str, function: str) -> None:
        start = offsets[node.lineno - 1] + node.col_offset
        end = offsets[(node.end_lineno or node.lineno) - 1] + (node.end_col_offset or 0)
        before = source.encode()[start:end].decode()
        if before == replacement:
            return
        out.append(
            dict(
                line=node.lineno,
                start=start,
                end=end,
                before=before,
                after=replacement,
                kind=kind,
                function=function,
            )
        )

    def walk(node: ast.AST, function: str = "") -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for statement in node.body:
                walk(statement, node.name)
            return
        if not function:
            for child in ast.iter_child_nodes(node):
                walk(child)
            return
        if isinstance(node, ast.AnnAssign):
            if node.value is not None:
                walk(node.value, function)
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return
        if isinstance(node, ast.Compare):
            for index, op in enumerate(node.ops):
                if type(op) in COMPARE:
                    changed = ast.parse(ast.unparse(node), mode="eval").body
                    assert isinstance(changed, ast.Compare)
                    changed.ops[index] = COMPARE[type(op)]()
                    emit(node, ast.unparse(changed), "comparison", function)
        if isinstance(node, ast.BoolOp):
            op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            emit(node, ast.unparse(ast.BoolOp(op=op, values=node.values)), "boolean", function)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            emit(node, ast.unparse(node.operand), "not", function)
        if isinstance(node, ast.Constant) and type(node.value) in (int, bool):
            value = not node.value if type(node.value) is bool else node.value + 1
            emit(node, repr(value), "constant", function)
        if isinstance(node, ast.Return) and node.value is not None:
            emit(node.value, "None", "return-none", function)
        if isinstance(node, ast.If):
            emit(node.test, "False", "guard", function)
        if isinstance(node, ast.Call) and len(node.args) == 2:
            if not any(isinstance(arg, ast.Starred) for arg in node.args):
                changed = ast.Call(func=node.func, args=node.args[::-1], keywords=node.keywords)
                emit(node, ast.unparse(changed), "argument-swap", function)
        for child in ast.iter_child_nodes(node):
            walk(child, function)

    walk(tree)
    return out


def make_plan(coverage_file: Path, count: int) -> list[dict[str, Any]]:
    from coverage import CoverageData  # optional dependency, via uv --with

    data = CoverageData(basename=str(coverage_file))
    data.read()
    plan: list[dict[str, Any]] = []
    for module in MODULES:
        path = Path("src/jailbee") / module
        raw_source = path.read_bytes()
        source = raw_source.decode("utf-8")
        contexts = data.contexts_by_lineno(str(path.resolve()))
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edit in candidates(source):
            if module == "cli.py" and edit["function"] not in (
                "_switch",
                "net_strict",
                "net_loose",
            ):
                continue
            if module == "lifecycle.py" and edit["function"] not in (
                "destroy_container",
                "_destroy_container_locked",
                "current_network_mode",
            ):
                continue
            tests = sorted(
                {
                    c.removesuffix("|run")
                    for c in contexts.get(edit["line"], [])
                    if c.endswith("|run")
                }
            )
            if not tests:
                continue
            edit.update(
                module=module, tests=tests, sha256=hashlib.sha256(raw_source).hexdigest()
            )
            buckets[edit["kind"]].append(edit)
        # Spread each operator across functions and lines before round-robin sampling.
        for values in buckets.values():
            values.sort(
                key=lambda e: hashlib.sha256(
                    f"{module}:{e['line']}:{e['after']}".encode()
                ).hexdigest()
            )
        selected: list[dict[str, Any]] = []
        used: set[tuple[int, str]] = set()
        while len(selected) < count and any(buckets.values()):
            for kind in sorted(buckets):
                if not buckets[kind] or len(selected) >= count:
                    continue
                edit = buckets[kind].pop(0)
                key = (edit["line"], edit["after"])
                if key not in used:
                    used.add(key)
                    edit["id"] = f"{module}:{edit['line']}:{kind}:{len(selected) + 1}"
                    selected.append(edit)
        plan.extend(selected)
    return plan


def purge() -> None:
    for path in Path("src/jailbee").rglob("__pycache__"):
        shutil.rmtree(path)


def run_tests(nodes: list[str], log: Path) -> dict[str, Any]:
    purge()
    xml = log.with_suffix(".xml")
    command = [
        sys.executable,
        "-m",
        "pytest",
        *nodes,
        "-q",
        "--tb=short",
        "--timeout=20",
        "-p",
        "no:cacheprovider",
        f"--junitxml={xml}",
    ]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", JAILBEE_NO_UPDATE_CHECK="1")
    xml.unlink(missing_ok=True)

    # A removed type guard can make YAML consume an unbounded MagicMock.
    # Limit only the test process, never this controller or a later suite.
    def limits() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))

    with log.open("w") as stream:
        process = subprocess.Popen(
            command,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            preexec_fn=limits,
        )
        try:
            returncode = process.wait(timeout=120)
        except subprocess.TimeoutExpired:
            return dict(status="timeout", failed=[], log=str(log))
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
    failed = []
    if xml.exists():
        try:
            root = ET.parse(xml).getroot()
        except ET.ParseError:
            return dict(status="error", failed=[], log=str(log), returncode=returncode)
        for case in root.iter("testcase"):
            if case.find("error") is not None:
                return dict(status="error", failed=[], log=str(log), returncode=returncode)
            if case.find("failure") is not None:
                failed.append(f"{case.get('classname')}::{case.get('name')}")
    text = log.read_text()
    status = "survived" if returncode == 0 else "killed" if returncode == 1 and failed else "error"
    if "Timeout >" in text or "MemoryError" in text:
        status = "timeout" if "Timeout >" in text else "resource-limit"
    return dict(status=status, failed=failed, log=str(log), returncode=returncode)


def run(plan: list[dict[str, Any]], output: Path) -> None:
    """Restore sources when interrupted, then restore the caller's signal policy."""
    def interrupted(signum: int, frame: object) -> None:
        # Do not let a second termination interrupt the source restoration.
        for termination in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(termination, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    previous = {termination: signal.getsignal(termination)
                for termination in (signal.SIGTERM, signal.SIGHUP)}
    try:
        for termination in previous:
            signal.signal(termination, interrupted)
        _run(plan, output)
    finally:
        for termination, handler in previous.items():
            signal.signal(termination, handler)


def _run(plan: list[dict[str, Any]], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory(prefix="jb-mutation-") as temporary:
        logs = output.parent / (output.stem + "-logs")
        logs.mkdir(exist_ok=True)
        for index, edit in enumerate(plan):
            path = Path("src/jailbee") / edit["module"]
            original = path.read_bytes()
            if hashlib.sha256(original).hexdigest() != edit["sha256"]:
                raise ValueError(f"Source changed since planning: {path}")
            backup = Path(temporary) / "original"
            backup.write_bytes(original)
            # Keep a content-addressed recovery copy even after SIGHUP/SIGKILL.
            durable = output.parent / "originals" / edit["sha256"]
            durable.parent.mkdir(exist_ok=True)
            if not durable.exists():
                durable.write_bytes(original)
            if durable.read_bytes() != original:
                raise ValueError(f"Invalid recovery copy: {durable}")
            mutated = original[: edit["start"]] + edit["after"].encode() + original[edit["end"] :]
            ast.parse(mutated)
            entry = dict(edit)
            entry["diff"] = "".join(
                difflib.unified_diff(
                    original.decode().splitlines(True),
                    mutated.decode().splitlines(True),
                    fromfile=str(path),
                    tofile=str(path),
                )
            )
            # Bound the first pass; a survivor's confirmation includes every covering file.
            # Prefer the module's own file, then narrow tests, over broad UI boots.
            own_file = "tests/test_" + Path(edit["module"]).stem + ".py"
            if edit["module"].startswith("orchestration/"):
                own_file = "tests/test_orchestration_" + Path(edit["module"]).stem + ".py"
            ordered = sorted(
                edit["tests"], key=lambda t: (not t.startswith(own_file + "::"), len(t), t)
            )
            nodes = list(
                dict.fromkeys(t.split("[", 1)[0] if len(t) > 4000 else t for t in ordered[:40])
            )
            baseline_nodes = nodes
            try:
                path.write_bytes(mutated)
                entry["selected"] = run_tests(nodes, logs / f"{index + 1}-selected.log")
                if entry["selected"]["status"] == "survived":
                    files = sorted({t.split("::")[0] for t in edit["tests"]})
                    baseline_nodes = files
                    entry["confirmation"] = run_tests(files, logs / f"{index + 1}-confirmation.log")
                entry["status"] = entry.get("confirmation", entry["selected"])["status"]
            finally:
                shutil.copyfile(backup, path)
                purge()
            # Verify precisely the broadest scope used to classify this edit.
            entry["restored"] = run_tests(baseline_nodes, logs / f"{index + 1}-restored.log")
            if entry["restored"]["status"] != "survived":
                entry["status"] = "baseline-error"
            results.append(entry)
            output.write_text(json.dumps(results, indent=2) + "\n")
            print(f"{edit['id']}: {entry['status']}", flush=True)
            if entry["status"] == "baseline-error":
                raise RuntimeError(f"Restored baseline failed; inspect {entry['restored']['log']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run"))
    parser.add_argument("--coverage", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--module", choices=MODULES)
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()
    if args.action == "plan":
        if args.coverage is None or args.count < 1:
            parser.error("plan requires --coverage and a positive --count")
        plan = make_plan(args.coverage, args.count)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(plan, indent=2) + "\n")
        print(f"Planned {len(plan)} mutants")
    else:
        if args.plan is None:
            parser.error("run requires --plan")
        plan = json.loads(args.plan.read_text())
        if args.module:
            plan = [e for e in plan if e["module"] == args.module]
        if args.ids is not None:
            plan = [e for e in plan if e["id"] in args.ids]
        if not plan:
            parser.error("no mutants selected")
        run(plan, args.output)


if __name__ == "__main__":
    main()
