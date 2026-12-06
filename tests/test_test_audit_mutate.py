"""Behavioral tests for the mutation audit's public boundaries."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "test_audit_mutate.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("test_audit_mutate", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_audit_mutate"] = mod
    spec.loader.exec_module(mod)
    return mod


audit = _load()


def test_candidates_apply_byte_offsets_after_unicode() -> None:
    source = 'def f(x):\n    label = "ä🐝"; return x == 2\n'
    edits = audit.candidates(source)
    comparison = next(e for e in edits if e["kind"] == "comparison")
    raw = source.encode()
    assert raw[comparison["start"] : comparison["end"]].decode() == "x == 2"
    changed = raw[: comparison["start"]] + comparison["after"].encode() + raw[comparison["end"] :]
    namespace: dict = {}
    exec(changed, namespace)
    assert namespace["f"](2) is False
    assert namespace["f"](3) is True
    assert '"ä🐝"' in changed.decode()


def test_candidates_exclude_annotations_and_docstrings() -> None:
    source = '''\ndef f(x: list[2]) -> tuple[3]:
    """The number 9 is documentation."""
    y: list[4] = 5
    return y
'''
    edits = audit.candidates(source)
    assert not any(e["line"] in (2, 3) for e in edits)
    assert not any(e["before"] == "4" for e in edits)
    assert any(e["before"] == "5" for e in edits)


@pytest.mark.parametrize(
    ("source", "kind", "before", "after"),
    [
        ("return x == y", "comparison", "x == y", "x != y"),
        ("return x and y", "boolean", "x and y", "x or y"),
        ("return not x", "not", "not x", "x"),
        ("return 2", "constant", "2", "3"),
        ("return x", "return-none", "x", "None"),
        ("if x:\n        return 1", "guard", "x", "False"),
        ("return pair(x, y)", "argument-swap", "pair(x, y)", "pair(y, x)"),
    ],
)
def test_candidates_generate_each_operator(source: str, kind: str, before: str, after: str) -> None:
    edits = audit.candidates(f"def f(x, y):\n    {source}\n")
    assert any(e["kind"] == kind and e["before"] == before and e["after"] == after for e in edits)


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_make_plan_only_includes_run_contexts_on_covered_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newline: bytes
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    raw = b"def f(x):\n    a = 1\n    return x == 2\n".replace(b"\n", newline)
    path.write_bytes(raw)
    monkeypatch.setattr(audit, "MODULES", ("sample.py",))

    class CoverageData:
        def __init__(self, basename: str) -> None:
            assert basename == "coverage-data"

        def read(self) -> None:
            pass

        def contexts_by_lineno(self, filename: str) -> dict:
            assert filename == str(path)
            return {2: ["tests/test_a.py::test_setup|setup"], 3: ["tests/test_a.py::test_a|run"]}

    monkeypatch.setitem(sys.modules, "coverage", SimpleNamespace(CoverageData=CoverageData))
    plan = audit.make_plan(Path("coverage-data"), 20)
    assert plan
    assert {e["line"] for e in plan} == {3}
    assert all(e["tests"] == ["tests/test_a.py::test_a"] for e in plan)
    assert all(e["sha256"] == hashlib.sha256(raw).hexdigest() for e in plan)
    for edit in plan:
        assert raw[edit["start"] : edit["end"]].decode() == edit["before"]
    monkeypatch.setattr(audit, "run_tests", lambda *args: {"status": "survived", "failed": []})
    output = tmp_path / "result.json"
    audit.run(plan[:1], output)
    assert json.loads(output.read_text())[0]["status"] == "survived"
    assert path.read_bytes() == raw


def _fake_pytest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    package = tmp_path / "fake/pytest"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(code)
    monkeypatch.setenv("PYTHONPATH", str(package.parent))
    monkeypatch.chdir(tmp_path)


def test_test_run_purges_cache_disables_bytecode_and_captures_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_pytest(
        tmp_path,
        monkeypatch,
        """\nimport os, pathlib, sys
assert os.environ.get("PYTHONDONTWRITEBYTECODE") == "1"
assert not pathlib.Path("src/jailbee/pkg/__pycache__").exists()
xml = next(x.split("=", 1)[1] for x in sys.argv if x.startswith("--junitxml="))
pathlib.Path(xml).write_text(
    '<testsuite><testcase classname="tests.test_x.TestC" '
    'name="test_bad[param]"><failure/></testcase>'
    '<testcase classname="tests.test_x" name="test_other"><failure/></testcase>'
    '<testcase classname="tests.test_x" name="test_ok"/></testsuite>'
)
sys.exit(1)
""",
    )
    cache = tmp_path / "src/jailbee/pkg/__pycache__"
    cache.mkdir(parents=True)
    (cache / "stale.pyc").write_bytes(b"old")
    result = audit.run_tests(["tests/test_x.py"], tmp_path / "run.log")
    assert result["status"] == "killed"
    assert set(result["failed"]) == {
        "tests.test_x.TestC::test_bad[param]",
        "tests.test_x::test_other",
    }
    assert not cache.exists()


def test_test_run_no_tests_is_not_a_kill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_pytest(tmp_path, monkeypatch, "import sys\nsys.exit(5)\n")
    result = audit.run_tests(["tests/missing.py"], tmp_path / "run.log")
    assert result["status"] == "error"
    assert result["failed"] == []


def _plan_for(path: Path) -> list[dict]:
    original = path.read_bytes()
    return [
        {
            "module": "sample.py",
            "id": "sample:1",
            "start": original.index(b"1"),
            "end": original.index(b"1") + 1,
            "after": "2",
            "sha256": hashlib.sha256(original).hexdigest(),
            "tests": ["tests/test_sample.py::test_value"],
        }
    ]


def test_run_restores_exact_original_bytes_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    original = "# ä\r\nvalue = 1\r\n".encode()
    path.write_bytes(original)

    def fail(nodes: list[str], log: Path) -> dict:
        assert path.read_bytes() != original
        raise RuntimeError("test runner broke")

    monkeypatch.setattr(audit, "run_tests", fail)
    with pytest.raises(RuntimeError, match="test runner broke"):
        audit.run(_plan_for(path), tmp_path / "result.json")
    assert path.read_bytes() == original


def test_run_confirms_survivor_and_checks_restored_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    original = b"value = 1\n"
    path.write_bytes(original)
    calls: list[tuple[list[str], bytes]] = []

    def execute(nodes: list[str], log: Path) -> dict:
        calls.append((nodes, path.read_bytes()))
        return {"status": "survived", "failed": [], "log": str(log)}

    monkeypatch.setattr(audit, "run_tests", execute)
    output = tmp_path / "result.json"
    audit.run(_plan_for(path), output)
    result = json.loads(output.read_text())
    assert result[0]["status"] == "survived"
    assert calls == [
        (["tests/test_sample.py::test_value"], b"value = 2\n"),
        (["tests/test_sample.py"], b"value = 2\n"),
        (["tests/test_sample.py"], original),
    ]
    assert path.read_bytes() == original


def test_survivor_confirmation_includes_files_beyond_selected_node_limit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    path.write_text("value = 1\n")
    plan = _plan_for(path)
    plan[0]["tests"] = [f"tests/test_sample.py::test_case_{i}" for i in range(45)] + [
        "tests/test_other.py::test_broad_integration_catches_missing_behavior"
    ]
    calls = []

    def execute(nodes, log):
        calls.append(nodes)
        return {"status": "survived", "failed": [], "log": str(log)}

    monkeypatch.setattr(audit, "run_tests", execute)
    audit.run(plan, tmp_path / "result.json")
    assert len(calls[0]) == 40
    assert calls[1] == ["tests/test_other.py", "tests/test_sample.py"]
    assert calls[2] == calls[1]
    backup = tmp_path / "originals" / plan[0]["sha256"]
    assert backup.read_bytes() == b"value = 1\n"


def test_test_run_fixture_error_is_not_a_kill(tmp_path, monkeypatch):
    _fake_pytest(
        tmp_path,
        monkeypatch,
        """
import pathlib, sys
xml = next(x.split("=", 1)[1] for x in sys.argv if x.startswith("--junitxml="))
pathlib.Path(xml).write_text('<testsuite><testcase name="test_x"><error/></testcase></testsuite>')
sys.exit(1)
""",
    )
    result = audit.run_tests(["tests/test_x.py"], tmp_path / "run.log")
    assert result["status"] == "error"
    assert result["failed"] == []


def test_stale_plan_refuses_without_changing_source_or_running_tests(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"value = 1\n")
    plan = _plan_for(path)
    current = b"value = 3\n"
    path.write_bytes(current)
    calls = []
    monkeypatch.setattr(audit, "run_tests", lambda *args: calls.append(args))

    with pytest.raises(ValueError, match="Source changed since planning"):
        audit.run(plan, tmp_path / "result.json")

    assert path.read_bytes() == current
    assert calls == []


def test_failed_restored_baseline_is_recorded_and_aborts_remaining_mutants(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    original = b"value = 1\n"
    path.write_bytes(original)
    plan = _plan_for(path) * 2
    calls = []

    def execute(nodes, log):
        calls.append(nodes)
        return {"status": "killed", "failed": ["test_bad"], "log": str(log)}

    monkeypatch.setattr(audit, "run_tests", execute)
    output = tmp_path / "result.json"
    with pytest.raises(RuntimeError, match="Restored baseline failed"):
        audit.run(plan, output)

    assert json.loads(output.read_text())[0]["status"] == "baseline-error"
    assert len(calls) == 2
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("message", "returncode", "expected"),
    [
        ("Timeout >20.0s", 1, "timeout"),
        ("MemoryError", 1, "resource-limit"),
        ("assert False", 2, "error"),
    ],
)
def test_failure_xml_does_not_turn_timeout_resource_or_exit_error_into_kill(
    tmp_path, monkeypatch, message, returncode, expected
):
    _fake_pytest(
        tmp_path,
        monkeypatch,
        f"""
import pathlib, sys
xml = next(x.split("=", 1)[1] for x in sys.argv if x.startswith("--junitxml="))
pathlib.Path(xml).write_text(
    '<testsuite><testcase name="test_bad"><failure/></testcase></testsuite>'
)
print({message!r})
sys.exit({returncode})
""",
    )
    result = audit.run_tests(["tests/test_x.py"], tmp_path / "run.log")
    assert result["status"] == expected


def test_audit_script_is_not_collected_as_pytest_tests():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(SCRIPT), "--collect-only", "-q"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    assert result.returncode == 5, result.stdout + result.stderr
    assert "no tests collected" in result.stdout


@pytest.mark.parametrize("termination", [signal.SIGTERM, signal.SIGHUP])
def test_termination_restores_source_and_removes_cache(tmp_path, termination):
    import socket

    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    original = b"value = 1\n"
    path.write_bytes(original)
    ready, child = socket.socketpair()
    code = """
import importlib.util, os, pathlib, signal, socket, sys
spec = importlib.util.spec_from_file_location("audit", sys.argv[1])
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
sock = socket.socket(fileno=int(sys.argv[2]))
path = pathlib.Path("src/jailbee/sample.py")
def execute(nodes, log):
    cache = path.parent / "__pycache__"
    cache.mkdir(exist_ok=True)
    (cache / "stale.pyc").write_bytes(b"old")
    sock.sendall(b"mutated")
    signal.pause()
audit.run_tests = execute
audit.run(__import__("json").loads(sys.argv[3]), pathlib.Path("result.json"))
"""
    with ready, child:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                code,
                str(SCRIPT),
                str(child.fileno()),
                json.dumps(_plan_for(path)),
            ],
            cwd=tmp_path,
            pass_fds=(child.fileno(),),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        try:
            ready.settimeout(10)
            assert ready.recv(7) == b"mutated"
            assert path.read_bytes() == b"value = 2\n"
            process.send_signal(termination)
            process.communicate(timeout=10)
            assert process.returncode not in (0, -termination)
            assert path.read_bytes() == original
            assert not (path.parent / "__pycache__").exists()
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)


@pytest.mark.parametrize("termination", [signal.SIGTERM, signal.SIGHUP])
def test_termination_stops_real_test_process_before_restoring_source(tmp_path, termination):
    import select

    path = tmp_path / "src/jailbee/sample.py"
    path.parent.mkdir(parents=True)
    original = b"value = 1\n"
    path.write_bytes(original)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(_plan_for(path)))
    package = tmp_path / "fake/pytest"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text("""
import os, pathlib, signal
def bounded_exit(*args):
    pathlib.Path("test-process-not-killed").write_text("cleanup was skipped")
    os._exit(0)
signal.signal(signal.SIGALRM, bounded_exit)
signal.alarm(2)
pathlib.Path("pytest.pid").write_text(str(os.getpid()))
with open("ready.fifo", "w") as ready:
    ready.write("ready")
    ready.flush()
signal.pause()
""")
    fifo = tmp_path / "ready.fifo"
    os.mkfifo(fifo)
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    process = subprocess.Popen(
        [
            sys.executable,
            str(SCRIPT),
            "run",
            "--plan",
            str(plan),
            "--output",
            str(tmp_path / "result.json"),
        ],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, PYTHONPATH=str(package.parent), PYTHONDONTWRITEBYTECODE="1"),
    )
    child_pid = None
    try:
        assert select.select([fd], [], [], 10)[0], "pytest process never became ready"
        assert os.read(fd, 5) == b"ready"
        child_pid = int((tmp_path / "pytest.pid").read_text())
        assert path.read_bytes() == b"value = 2\n"
        process.send_signal(termination)
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("runner did not terminate its active test process and restore source")
        assert process.returncode == 128 + termination
        assert not (tmp_path / "test-process-not-killed").exists()
        assert path.read_bytes() == original
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)
    finally:
        os.close(fd)
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_test_run_truncated_xml_is_not_a_kill(tmp_path, monkeypatch):
    _fake_pytest(
        tmp_path,
        monkeypatch,
        """
import pathlib, sys
xml = next(x.split("=", 1)[1] for x in sys.argv if x.startswith("--junitxml="))
pathlib.Path(xml).write_text("<testsuite>")
sys.exit(1)
""",
    )
    result = audit.run_tests(["tests/test_x.py"], tmp_path / "run.log")
    assert result["status"] == "error"
    assert result["failed"] == []
