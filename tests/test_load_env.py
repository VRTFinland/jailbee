"""Load settings are resolved from injectable operating-system data."""

from pathlib import Path

import pytest

from tests import load_env


@pytest.fixture(autouse=True)
def fake_platform(monkeypatch) -> None:
    # Fake proc/cgroup fixtures must not pick up the test machine's RAM.
    monkeypatch.setattr(load_env.sys, "platform", "linux")


@pytest.mark.parametrize("avg,scale", [(1.47, 1.0588), (50.0, 3.0)])
def test_pressure_scales_time_without_shrinking_the_pool(tmp_path: Path, avg, scale) -> None:
    (tmp_path / "cpu.pressure").write_text(f"some avg10=9.00 avg60={avg} avg300=0.00 total=1\n")
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert settings.scale == pytest.approx(scale)
    assert settings.scale_source == "psi"
    assert (settings.workers, settings.worker_source) == (8, "cpu")


def test_idle_pytest_keeps_eight_workers_with_reclaimable_cache(tmp_path: Path) -> None:
    gib = 1024**3
    (tmp_path / "memory.max").write_text(str(12 * gib))
    (tmp_path / "memory.current").write_text(str(5 * gib))
    # File cache includes tmpfs, which must not be mistaken for reclaimable cache.
    (tmp_path / "memory.stat").write_text(
        f"file {5 * gib}\nshmem {gib // 2}\ninactive_file {4 * gib}\n"
    )
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert settings.workers == 8
    (tmp_path / "memory.stat").write_text(f"file {5 * gib}\nshmem {5 * gib}\ninactive_file 0\n")
    assert load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8).workers == 5


def test_fallback_quota_and_memory(tmp_path: Path) -> None:
    (tmp_path / "loadavg").write_text("12.0 0 0 1/1 1\n")
    (tmp_path / "cpu.max").write_text("400000 100000\n")
    (tmp_path / "memory.max").write_text(str(8 * 1024**3))
    (tmp_path / "memory.current").write_text(str(5 * 1024**3))
    settings = load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.scale, settings.scale_source) == (3, "loadavg")
    assert (settings.workers, settings.worker_source) == (2, "memory")
    (tmp_path / "loadavg").write_text("0 0 0 1/1 1\n")
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.workers, settings.worker_source) == (1, "memory")
    (tmp_path / "cpu.max").write_text("max 100000\n")
    (tmp_path / "memory.max").write_text("max\n")
    assert load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16).workers == 16


@pytest.mark.parametrize("limit", [None, "max"])
def test_linux_without_memory_limit_uses_mem_available(tmp_path: Path, limit) -> None:
    if limit is not None:
        (tmp_path / "memory.max").write_text(limit)
    (tmp_path / "meminfo").write_text("MemTotal: 33554432 kB\nMemAvailable: 12582912 kB\n")
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.workers, settings.worker_source) == (4, "memory")


def test_mac_without_cgroup_uses_physical_memory(tmp_path: Path, monkeypatch, mocker) -> None:
    monkeypatch.setattr(load_env.sys, "platform", "darwin")
    run = mocker.patch("subprocess.check_output", return_value=str(16 * 1024**3))
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=16)
    assert (settings.workers, settings.worker_source) == (5, "memory")
    run.assert_called_once_with(  # timing-policy: Verify the sysctl probe's own timeout.
        ["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2
    )


@pytest.mark.parametrize("unreclaimable", ["file_dirty", "file_writeback"])
def test_active_cache_excludes_dirty_and_writeback_pages(tmp_path: Path, unreclaimable) -> None:
    gib = 1024**3
    (tmp_path / "memory.max").write_text(str(12 * gib))
    (tmp_path / "memory.current").write_text(str(8 * gib))
    stat = tmp_path / "memory.stat"
    stat.write_text(f"inactive_file {gib}\nactive_file {2 * gib}\n")
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert settings.workers == 2
    stat.write_text(f"inactive_file {gib}\nactive_file {2 * gib}\n{unreclaimable} {2 * gib}\n")
    settings = load_env.resolve(kind="e2e", cgroup=tmp_path, proc=tmp_path, environ={}, cpus=8)
    assert settings.workers == 1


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


def test_scaled_accepts_the_same_decimal_exponent_as_vitest(monkeypatch) -> None:
    monkeypatch.setenv(load_env.SCALE, " +2.5e0 ")
    assert load_env.scaled(4) == 10


@pytest.mark.parametrize(
    "name,value",
    [
        (load_env.SCALE, ""),
        (load_env.SCALE, "nan"),
        (load_env.SCALE, "0x2"),
        (load_env.SCALE, "0b1"),
        (load_env.SCALE, "2_0e-1"),
        (load_env.SCALE, "0"),
        (load_env.SCALE, "9"),
        (load_env.WORKERS, "0"),
        (load_env.WORKERS, "1.5"),
    ],
)
def test_invalid_overrides_fail(tmp_path: Path, name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        load_env.resolve(cgroup=tmp_path, proc=tmp_path, environ={name: value}, cpus=8)
