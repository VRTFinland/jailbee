"""Tests for the dashboard's host memory and storage pool reader."""

from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from jailbee.dashboard import system
from jailbee.dashboard.system import SystemReader, level, load_level, pool_names
from jailbee.incus import Incus, IncusError
from jailbee.sysstat import LoadStatus

MEMINFO = "MemTotal: 1000 kB\nMemAvailable: 400 kB\nCached: 100 kB\n"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    root.mkdir()
    (root / "meminfo").write_text(MEMINFO)
    (root / "loadavg").write_text("0.50 0.40 0.30 1/100 42\n")
    return root


def _incus(source: str = "/dev/nvme1n1", pools: list[str] | None = None) -> MagicMock:
    incus = MagicMock()
    incus.with_deadline.return_value = incus
    names = pools or ["fast"]
    incus.list_storage_pools.return_value = [
        {"name": n, "config": {"source": source}} for n in names
    ]
    incus.storage_pool_resources.return_value = {"space": {"used": 30, "total": 100}}
    incus.profile_show.return_value = (
        "devices:\n  root:\n    path: /\n    pool: dflt\n    type: disk\n"
    )
    return incus


def _reader(proc: Path, clock: Clock, root: Path, interval: float = 10) -> SystemReader:
    return SystemReader(interval=interval, clock=clock, proc_root=proc, root=root)


def test_reader_reports_load(proc: Path, tmp_path: Path) -> None:
    status = _reader(proc, Clock(), tmp_path).read(_incus(), ["fast"])
    assert status.load is not None and status.load.load1 == 0.5


def test_reader_without_loadavg_has_no_load(proc: Path, tmp_path: Path) -> None:
    (proc / "loadavg").unlink()
    assert _reader(proc, Clock(), tmp_path).read(_incus(), ["fast"]).load is None


def test_reader_rereads_load_each_call(proc: Path, tmp_path: Path) -> None:
    reader = _reader(proc, Clock(), tmp_path)
    reader.read(_incus(), ["fast"])
    (proc / "loadavg").write_text("2.00 0.40 0.30 1/100 42\n")
    status = reader.read(_incus(), ["fast"])
    assert status.load is not None and status.load.load1 == 2.0


def test_load_level_thresholds() -> None:
    assert load_level(LoadStatus(load1=0.69, cpus=1)) == "ok"
    assert load_level(LoadStatus(load1=2.8, cpus=4)) == "warn"
    assert load_level(LoadStatus(load1=0.99, cpus=1)) == "warn"
    assert load_level(LoadStatus(load1=4.0, cpus=4)) == "crit"


def test_level_thresholds() -> None:
    assert level(0.5) == "ok"
    assert level(0.15) == "ok"
    assert level(0.149) == "warn"
    assert level(0.05) == "warn"
    assert level(0.049) == "crit"


def test_pool_names_sorted_distinct() -> None:
    def c(p: str | None) -> SimpleNamespace:
        return SimpleNamespace(root_pool=p)

    groups = [
        SimpleNamespace(containers=[c("b"), c(None), c("a")]),
        SimpleNamespace(containers=[c("b")]),
    ]
    assert pool_names(groups) == ("a", "b")  # type: ignore[arg-type]  # duck-typed groups


def test_reader_reads_pools_once_per_interval(proc: Path, tmp_path: Path) -> None:
    clock, incus = Clock(), _incus()
    reader = _reader(proc, clock, tmp_path)
    reader.read(incus, ["fast"])
    clock.now = 1
    status = reader.read(incus, ["fast"])
    assert incus.storage_pool_resources.call_count == 1
    assert status.memory is not None and status.memory.total == 1000 * 1024
    clock.now = 11
    reader.read(incus, ["fast"])
    assert incus.storage_pool_resources.call_count == 2


def test_reader_rereads_when_pool_set_changes(proc: Path, tmp_path: Path) -> None:
    clock, incus = Clock(), _incus(pools=["fast", "slow"])
    reader = _reader(proc, clock, tmp_path)
    reader.read(incus, ["fast"])
    clock.now = 1
    status = reader.read(incus, ["fast", "slow"])
    assert [p.name for p in status.pools] == ["fast", "slow"]
    assert incus.list_storage_pools.call_count == 2


def test_reader_hides_root_for_dir_pool_on_same_fs(proc: Path, tmp_path: Path) -> None:
    incus = _incus(source=str(tmp_path))
    status = _reader(proc, Clock(), tmp_path).read(incus, ["fast"])
    assert status.root is None
    assert len(status.pools) == 1


def test_reader_shows_root_for_block_device_pool(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the source exists but is on another filesystem than the root
    monkeypatch.setattr(system, "same_filesystem", lambda a, b: False)
    device = tmp_path / "loop.img"
    device.write_text("")
    status = _reader(proc, Clock(), tmp_path).read(_incus(source=str(device)), ["fast"])
    assert status.root is not None


def test_reader_shows_root_for_zfs_dataset_source(proc: Path, tmp_path: Path) -> None:
    status = _reader(proc, Clock(), tmp_path).read(_incus(source="tank/incus"), ["fast"])
    assert status.root is not None


def test_reader_keeps_previous_pools_when_incus_fails(
    proc: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock, incus = Clock(), _incus()
    reader = _reader(proc, clock, tmp_path)
    first = reader.read(incus, ["fast"])
    clock.now = 11
    incus.storage_pool_resources.side_effect = IncusError("boom")
    with caplog.at_level(logging.DEBUG):
        second = reader.read(incus, ["fast"])
    assert second.pools == first.pools and first.pools
    assert second.memory is not None
    assert second.root is not None


def test_live_default_profile_lookup_has_finite_timeout(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeouts: list[float | None] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1:3] == ["profile", "show"]:
            timeouts.append(kwargs["timeout"])
            output = "devices:\n  root:\n    pool: alpha\n"
        elif cmd[1:3] == ["storage", "list"]:
            output = '[{"name": "alpha"}]'
        elif cmd[1:] == ["query", "/1.0/storage-pools/alpha/resources"]:
            output = '{"space": {"total": 100, "used": 40}}'
        else:
            raise AssertionError(f"unexpected command: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    clock = Clock()
    reader = _reader(proc, clock, tmp_path)
    incus = Incus()
    reader.read(incus, [])
    clock.now = 11
    reader.read(incus, [])
    assert len(timeouts) == 2
    for timeout in timeouts:
        assert timeout is not None and 0 < timeout <= 1.0


def test_live_profile_respects_shorter_incus_deadline(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeouts: list[float | None] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        timeouts.append(kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stdout="devices: {}", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    incus = Incus().with_deadline(time.monotonic() + 0.5)
    _reader(proc, Clock(), tmp_path).read(incus, [])
    assert len(timeouts) == 1
    assert timeouts[0] is not None and 0 < timeouts[0] <= 0.5


def test_live_profile_timeout_keeps_identity_and_refreshes_usage(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    reader = _reader(proc, clock, tmp_path)

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1:3] == ["profile", "show"]:
            if clock.now:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            output = "devices:\n  root:\n    pool: alpha\n"
        elif cmd[1:3] == ["storage", "list"]:
            output = '[{"name": "alpha", "config": {"source": "tank/alpha"}}]'
        elif cmd[1:] == ["query", "/1.0/storage-pools/alpha/resources"]:
            output = (
                '{"space": {"total": 100, "used": 70}}'
                if clock.now
                else ('{"space": {"total": 100, "used": 40}}')
            )
        else:
            raise AssertionError(f"unexpected command: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    incus = Incus()
    first = reader.read(incus, [])
    assert [(p.name, p.disk.available) for p in first.pools] == [("alpha", 60)]
    clock.now = 11
    second = reader.read(incus, [])
    assert [(p.name, p.disk.available) for p in second.pools] == [("alpha", 30)]


def test_reader_refreshes_default_only_when_due(proc: Path, tmp_path: Path) -> None:
    clock, incus = Clock(), _incus(pools=["dflt", "beta"])
    reader = _reader(proc, clock, tmp_path)
    assert [p.name for p in reader.read(incus, []).pools] == ["dflt"]
    incus.profile_show.return_value = "devices:\n  root:\n    pool: beta\n"
    clock.now = 1
    assert [p.name for p in reader.read(incus, []).pools] == ["dflt"]
    assert incus.profile_show.call_count == 1
    clock.now = 11
    assert [p.name for p in reader.read(incus, []).pools] == ["beta"]
    assert incus.profile_show.call_count == 2


@pytest.mark.parametrize(
    "replacement,error", [(None, "list"), ("beta", "list"), ("beta", "resource")]
)
def test_default_change_discards_live_observations_on_following_error(
    proc: Path, tmp_path: Path, replacement: str | None, error: str
) -> None:
    clock, incus = Clock(), _incus(source=str(tmp_path), pools=["dflt", "beta"])
    reader = _reader(proc, clock, tmp_path)
    first = reader.read(incus, [])
    assert first.pools and first.root is None
    incus.profile_show.return_value = (
        f"devices:\n  root:\n    pool: {replacement}\n" if replacement else "devices: {}\n"
    )
    if error == "list":
        incus.list_storage_pools.side_effect = TimeoutError()
    else:
        incus.storage_pool_resources.side_effect = TimeoutError()
    clock.now = 11
    status = reader.read(incus, [])
    assert not status.pools
    assert status.root is not None


def test_default_missing_from_inventory_discards_live_observations(
    proc: Path, tmp_path: Path
) -> None:
    clock, incus = Clock(), _incus(source=str(tmp_path), pools=["dflt"])
    reader = _reader(proc, clock, tmp_path)
    assert reader.read(incus, []).root is None
    incus.list_storage_pools.return_value = []
    clock.now = 11
    status = reader.read(incus, [])
    assert not status.pools
    assert status.root is not None


def _deny(denied: Path, real: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
    def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == denied:
            raise PermissionError(13, "denied", str(path))
        return real(path, *args, **kwargs)

    return stat


def test_reader_survives_source_in_root_only_directory(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Incus keeps loop images in a drwx------ root directory
    img = tmp_path / "disks" / "fast.img"
    img.parent.mkdir()
    img.write_text("")
    real_stat = os.stat
    denied = _deny(img, real_stat)
    monkeypatch.setattr(os, "stat", denied)
    monkeypatch.setattr(Path, "exists", lambda self: bool(denied(self)))
    status = _reader(proc, Clock(), tmp_path).read(_incus(source=str(img)), ["fast"])
    assert status.root is None  # the parent directory is on the root's filesystem
    assert status.memory is not None


def test_reader_shows_root_for_fully_unreadable_source(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_stat = os.stat

    def only_root(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == tmp_path:
            return real_stat(path, *args, **kwargs)
        raise PermissionError(13, "denied", str(path))

    monkeypatch.setattr(os, "stat", only_root)
    monkeypatch.setattr(Path, "exists", lambda self: bool(only_root(self)))
    status = _reader(proc, Clock(), tmp_path).read(
        _incus(source="/nonexistent/deep/fast.img"), ["fast"]
    )
    assert status.root is not None
