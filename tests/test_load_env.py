"""Load settings are resolved from injectable operating-system data."""

from pathlib import Path

import pytest

from tests import load_env


def test_pressure_scale_and_scaled_budget(tmp_path: Path) -> None:
    (tmp_path / "cpu.pressure").write_text("some avg10=9.00 avg60=50.00 avg300=0.00 total=1\n")
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert settings.scale == 3
    assert settings.scale_source == "psi"
    assert settings.workers == 2
    assert settings.worker_source == "pressure"


def test_fallback_quota_and_memory(tmp_path: Path) -> None:
    (tmp_path / "loadavg").write_text("12.0 0 0 1/1 1\n")
    (tmp_path / "cpu.max").write_text("400000 100000\n")
    (tmp_path / "memory.max").write_text(str(8 * 1024**3))
    (tmp_path / "memory.current").write_text(str(5 * 1024**3))
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.scale, settings.scale_source) == (3, "loadavg")
    assert (settings.workers, settings.worker_source) == (1, "pressure")
    (tmp_path / "loadavg").write_text("0 0 0 1/1 1\n")
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.workers, settings.worker_source) == (1, "memory")
    (tmp_path / "cpu.max").write_text("max 100000\n")
    (tmp_path / "memory.max").write_text("max\n")
    assert load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16).workers == 8


def test_e2e_pool_reserves_memory_for_the_browser_process_tree(tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text(str(12 * 1024**3))
    (tmp_path / "memory.current").write_text(str(4 * 1024**3))
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert (settings.workers, settings.worker_source) == (2, "memory")


def test_vitest_pool_accounts_for_peak_worker_memory(tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text(str(8 * 1024**3))
    (tmp_path / "memory.current").write_text(str(2 * 1024**3))
    settings = load_env.resolve(kind="vitest", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert (settings.workers, settings.worker_source) == (3, "memory")


def test_ci_keeps_unscaled_budgets_unless_explicitly_overridden(tmp_path: Path) -> None:
    (tmp_path / "cpu.pressure").write_text("some avg60=50.00\n")
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={"CI": "true"}, cpus=4)
    assert (settings.scale, settings.scale_source) == (1, "ci")
    settings = load_env.resolve(
        cgroup=tmp_path, proc=tmp_path, environ={"CI": "true", load_env.SCALE: "2"}, cpus=4
    )
    assert (settings.scale, settings.scale_source) == (2, "env")


def test_overrides_and_clamps(tmp_path: Path) -> None:
    (tmp_path / "cpu.pressure").write_text("some avg60=1000\n")
    assert load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8).scale == 4
    settings = load_env.resolve(
        cgroup=tmp_path,
        proc=tmp_path,
        environ={load_env.SCALE: "8", load_env.WORKERS: "12"},
        cpus=8,
    )
    assert (settings.scale, settings.workers, settings.scale_source, settings.worker_source) == (
        8,
        12,
        "env",
        "env",
    )


@pytest.mark.parametrize(
    "name,value",
    [
        (load_env.SCALE, "nan"),
        (load_env.SCALE, "0"),
        (load_env.SCALE, "9"),
        (load_env.WORKERS, "0"),
        (load_env.WORKERS, "1.5"),
    ],
)
def test_invalid_overrides_fail(tmp_path: Path, name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={name: value}, cpus=8)
