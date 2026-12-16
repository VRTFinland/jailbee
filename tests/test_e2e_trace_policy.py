"""Gallery pixel comparisons run without a Playwright trace.

A trace records a DOM snapshot and screenshot of the whole gallery for every
action; it roughly tripled each capture (~290 s to ~790 s at `-n 4`), so the
cases passed their timeout and pytest-timeout ended the xdist workers
("node down: Not properly terminated"). Their failure evidence is the
actual/diff PNGs, not a trace.
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests_e2e import trace_policy

ROOT = Path(__file__).resolve().parents[1]


def item(marked: bool, tracing: str = "retain-on-failure") -> SimpleNamespace:
    return SimpleNamespace(
        get_closest_marker=lambda name: object() if marked and name == "snapshots" else None,
        config=SimpleNamespace(option=SimpleNamespace(tracing=tracing)),
    )


def run(test: SimpleNamespace, fail: bool = False) -> list[str]:
    """The tracing option seen while the test runs, then after it."""
    seen = []
    hook = trace_policy.pytest_runtest_protocol(test, None)
    next(hook)
    seen.append(test.config.option.tracing)
    if fail:
        with pytest.raises(RuntimeError):
            hook.throw(RuntimeError("test protocol failed"))
    else:
        with pytest.raises(StopIteration):
            next(hook)
    seen.append(test.config.option.tracing)
    return seen


def test_a_snapshot_case_runs_untraced_and_restores_the_option() -> None:
    assert run(item(marked=True)) == ["off", "retain-on-failure"]
    assert run(item(marked=True, tracing="on")) == ["off", "on"]


def test_the_option_comes_back_when_the_protocol_raises() -> None:
    assert run(item(marked=True), fail=True) == ["off", "retain-on-failure"]


def test_other_browser_cases_keep_their_trace() -> None:
    assert run(item(marked=False)) == ["retain-on-failure", "retain-on-failure"]


def test_the_e2e_conftest_registers_the_hook() -> None:
    tree = ast.parse((ROOT / "tests_e2e" / "conftest.py").read_text())
    imported = {
        alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "tests_e2e.trace_policy"
        for alias in node.names
    }
    assert "pytest_runtest_protocol" in imported
