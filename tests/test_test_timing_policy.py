"""Keep test readiness waits bounded by scaled deadlines, not fixed sleeps."""

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_REASON = "timing-policy:"
_POSITION = dict.fromkeys(
    ("wait", "join", "result", "timeout", "settimeout", "wait_first_snapshot"), 0
)
_POSITION["wait_for"] = 1
# asyncio, sockets and subprocesses still use seconds inside browser tests.
_BROWSER_MS = re.compile(r"^(?:to_|not_to_|expect_|wait_for_|set_default_)")


def name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return expr.id if isinstance(expr, ast.Name) else ""


def small(node: ast.expr, limit: int = 5) -> bool:
    # Zero is the nonblocking/disabled sentinel, not a time budget.
    return (
        isinstance(node, ast.Constant)
        and type(node.value) in (float, int)
        and 0 < node.value < limit
    )


def pauses(body: list[ast.stmt]) -> bool:
    return any(
        isinstance(node, ast.Call)
        and name(node.func) in {"sleep", "wait", "wait_for_timeout"}
        and not (node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 0)
        for statement in body
        for node in ast.walk(statement)
    )


def counted(loop: ast.For | ast.While) -> bool:
    if isinstance(loop, ast.For):
        return isinstance(loop.iter, ast.Call) and name(loop.iter.func) == "range"
    if not isinstance(loop.test, ast.Compare):
        return False
    names = {node.id for node in ast.walk(loop.test) if isinstance(node, ast.Name)}
    return any(
        isinstance(node, ast.AugAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id in names
        for statement in loop.body
        for node in ast.walk(statement)
    )


def violations(source: str, *, browser: bool = False) -> list[tuple[int, str]]:
    reasons = {}
    if _REASON in source:
        reasons = {
            token.start[0]: token.string.partition(_REASON)[2].strip()
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT and _REASON in token.string
        }
    problems = [
        (line, "fixed timing requires a reason") for line, reason in reasons.items() if not reason
    ]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            if reasons.get(node.lineno) or reasons.get(node.end_lineno):
                continue
            called = name(node.func)
            ms = browser and (
                bool(_BROWSER_MS.match(called))
                or called
                in {
                    "goto",
                    "reload",
                    "click",
                    "hover",
                    "fill",
                    "screenshot",
                    "locator",
                    "press",
                    "bounding_box",
                    "scroll_into_view_if_needed",
                    "new_page",
                    "inner_text",
                    "text_content",
                    "element_handle",
                    "set_viewport_size",
                }
            )
            index = _POSITION.get(called, -1)
            if called == "wait_for_timeout":
                problems.append(
                    (node.lineno, "wait for readiness or document this observation window")
                )
            elif (
                called == "call"
                and isinstance(node.func, ast.Attribute)
                and name(node.func.value) == "portal"
                and len(node.args) >= 2
                and name(node.args[0]) == "sleep"
                and small(node.args[1])
            ):
                problems.append((node.lineno, "wait for readiness instead of sleeping in a portal"))
            elif any(
                k.arg == "timeout" and small(k.value, 5000 if ms else 5) for k in node.keywords
            ) or (0 <= index < len(node.args) and small(node.args[index])):
                problems.append((node.lineno, "use scaled() for literal timeout"))
        elif isinstance(node, (ast.For, ast.While)) and not reasons.get(node.lineno):
            if counted(node) and pauses(node.body):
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
            source = path.read_text(encoding="utf-8")
            if not any(word in source for word in ("timeout", "wait", "join", "result", "sleep")):
                continue
            failures.extend(
                f"{path.relative_to(ROOT)}:{line}: {problem}"
                for line, problem in violations(source, browser=directory.name == "tests_e2e")
            )
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize(
    "source",
    [
        "event.wait(0.1)",
        "future.result(timeout=2)",
        "asyncio.wait_for(event.wait(), 1)",
        "for _ in range(10):\n    time.sleep(0.1)",
        "asyncio.timeout(1)",
        "client.portal.call(asyncio.sleep, 0.1)",
        "sock.settimeout(1)",
        "wait_first_snapshot(1)",
        "page.wait_for_timeout(delay)",
        "for attempt in range(10):\n    event.wait(scaled(0.1))",
        "i = 0\nwhile i < attempts:\n    time.sleep(0.1)\n    i += 1",
    ],
)
def test_policy_catches_unscaled_waits_and_counted_polls(source: str) -> None:
    assert violations(source)


def test_playwright_uses_milliseconds_without_reinterpreting_python_timeouts() -> None:
    assert violations("expect(x).to_be_visible(timeout=2000)", browser=True)
    assert violations("page.wait_for_function(ready, timeout=1500)", browser=True)
    assert not violations("subprocess.run(cmd, timeout=30)", browser=True)


def test_reason_exempts_only_its_wait() -> None:
    assert violations("e.wait(.1) # timing-policy: Observe silence.\ne.wait(.1)") == [
        (2, "use scaled() for literal timeout")
    ]
    assert violations("e.wait(.1) # timing-policy:")
