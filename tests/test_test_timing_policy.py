"""Keep real-time test synchronization scalable under CPU pressure."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Exceptions name the test boundary whose numeric argument is input data, not
# a deadline for the test runner. Each has a reason to keep the value literal.
FIXED = {
    "test_inbox_transport.py": (
        {"call", "call_send", "call_next"},
        "Fake transport clock and wire deadlines.",
    ),
    "test_inbox_transport_retry.py": ({"call"}, "Exercise the transport's retry budget itself."),
    "test_incus.py": (
        {"exec", "exec_capped", "snapshot_list", "list_containers", "TimeoutExpired"},
        "Mock Incus invocation or exception data.",
    ),
    "test_lifecycle.py": (
        {"list_containers", "assert_called_once_with"},
        "Mock command arguments.",
    ),
    "test_ports.py": ({"list_forwards", "assert_called_once_with"}, "Mock command arguments."),
    "test_completion_e2e.py": ({"assert_called_once_with"}, "Mock command arguments."),
    "test_services_local_proc.py": (
        {"assert_called_once_with", "assert_called_with", "run_shell", "run_probe"},
        "Timeout and subprocess arguments are under test.",
    ),
    "test_state_service_probe.py": (
        {"ServiceProbe"},
        "Exercise the probe's internal expiration policy.",
    ),
    "test_services_runtime.py": (
        {"wait", "wait_log"},
        "Fake service clock and product timeout behavior.",
    ),
    "test_tmux.py": ({"run_step"}, "Mock command arguments."),
    "test_webshots_frames.py": ({"wait"}, "Advance the recorder's logical frame clock."),
    "test_webshots_life.py": ({"wait"}, "Advance the seeded gallery clock."),
    "test_outbox_fidelity.py": (
        {"wait"},
        "Advance a fake clock or release a deliberately held operation.",
    ),
}


def name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return expr.id if isinstance(expr, ast.Name) else ""


def small(node: ast.expr) -> bool:
    # Zero is the nonblocking/disabled sentinel, not a time budget.
    return (
        isinstance(node, ast.Constant) and type(node.value) in (float, int) and 0 < node.value < 5
    )


def violations(source: str, exempt: set[str]) -> list[tuple[int, str]]:
    problems = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and (called := name(node.func)) not in exempt:
            index = 1 if called == "wait_for" else 0
            keyword_budget = any(k.arg == "timeout" and small(k.value) for k in node.keywords)
            positional_budget = (
                called in {"wait", "wait_for", "join", "result"}
                and len(node.args) > index
                and small(node.args[index])
            )
            if keyword_budget or positional_budget:
                problems.append((node.lineno, "use scaled() for literal timeout"))
        if (
            isinstance(node, ast.For)
            and isinstance(node.target, ast.Name)
            and node.target.id == "_"
            and isinstance(node.iter, ast.Call)
            and name(node.iter.func) == "range"
            and any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id in {"time", "asyncio"}
                and call.func.attr == "sleep"
                # sleep(0) yields to the scheduler; no elapsed time is measured.
                and not (
                    call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == 0
                )
                for statement in node.body
                for call in ast.walk(statement)
            )
        ):
            problems.append(
                (node.lineno, "poll to a deadline or condition, not an iteration count")
            )
    return problems


def test_real_waits_follow_timing_policy() -> None:
    failures = []
    for directory in (ROOT / "tests", ROOT / "tests_e2e"):
        for path in sorted(directory.rglob("*.py")):
            if path.name in {"load_env.py", Path(__file__).name}:
                continue
            exempt, reason = FIXED.get(path.name, (set(), ""))
            assert not exempt or reason.strip(), f"{path.name}: fixed timing requires a reason"
            failures.extend(
                f"{path.relative_to(ROOT)}:{line}: {problem}"
                for line, problem in violations(path.read_text(encoding="utf-8"), exempt)
            )
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize(
    "source",
    [
        "event.wait(0.1)",
        "future.result(timeout=2)",
        "asyncio.wait_for(event.wait(), 1)",
        "for _ in range(10):\n    time.sleep(0.1)",
    ],
)
def test_policy_catches_unscaled_waits_and_counted_polls(source: str) -> None:
    assert violations(source, set())
