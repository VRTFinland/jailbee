"""Resolve test timing and concurrency once at the boundary of a run."""

from __future__ import annotations

import argparse
import math
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

SCALE = "JAILBEE_TEST_TIME_SCALE"
WORKERS = "JAILBEE_TEST_WORKERS"
# Round up measured peaks: 1.21 GiB pytest RSS, 1.60 GiB Vitest RSS,
# and 2.71 GiB e2e process-tree PSS (including Playwright and Chrome).
_BUDGETS = {"pytest": 1.3, "vitest": 2.0, "e2e": 3.0}


@dataclass(frozen=True)
class Settings:
    scale: float
    scale_source: str
    workers: int
    worker_source: str


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _reclaimable_cache(cgroup: Path) -> int:
    # Clean file-backed LRU pages can be reclaimed; tmpfs is on the anonymous LRU.
    counters = {}
    for line in _read(cgroup / "memory.stat").splitlines():
        key, _, value = line.partition(" ")
        try:
            counters[key] = max(0, int(value))
        except ValueError:
            continue
    return max(
        0,
        counters.get("inactive_file", 0)
        + counters.get("active_file", 0)
        - counters.get("file_dirty", 0)
        - counters.get("file_writeback", 0),
    )


def _memory_headroom(cgroup: Path, proc: Path) -> int | None:
    try:
        maximum = int(_read(cgroup / "memory.max"))
        current = int(_read(cgroup / "memory.current"))
        return maximum - max(0, current - _reclaimable_cache(cgroup))
    except ValueError:
        pass

    if sys.platform == "darwin":
        # macOS does not expose a directly comparable MemAvailable estimate.
        try:
            size = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
            return size if size > 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    match = re.search(r"^MemAvailable:[ \t]+([0-9]+)[ \t]+kB$", _read(proc / "meminfo"), re.M)
    return int(match[1]) * 1024 if match else None


def _parse_scale(raw: str) -> float:
    # Match the decimal syntax accepted by the Vitest configuration.
    if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", raw.strip()):
        scale = float(raw)
        if 1 <= scale <= 8:
            return scale
    raise ValueError(f"{SCALE} must be a number from 1 to 8")


def resolve(
    *,
    kind: str = "pytest",
    cgroup: Path = Path("/sys/fs/cgroup"),
    proc: Path = Path("/proc"),
    environ: Mapping[str, str] | None = None,
    cpus: int | None = None,
) -> Settings:
    """Resolve settings; paths, environment and CPU affinity are injectable."""
    if kind not in _BUDGETS:
        raise ValueError(f"unknown worker kind: {kind}")
    env = os.environ if environ is None else environ
    if cpus is None:
        try:
            cpus = len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            cpus = os.cpu_count() or 1
    cpus = max(1, cpus)
    quota = _read(cgroup / "cpu.max").split()
    if len(quota) == 2 and quota[0] != "max":
        try:
            cpus = min(cpus, max(1, int(quota[0]) // int(quota[1])))
        except (ValueError, ZeroDivisionError):
            pass

    if SCALE in env:
        scale, scale_source = _parse_scale(env[SCALE]), "env"
    elif env.get("CI") == "true":
        scale, scale_source = 1.0, "ci"
    else:
        pressure = _read(cgroup / "cpu.pressure")
        try:
            line = next(line for line in pressure.splitlines() if line.startswith("some "))
            avg = next(part[6:] for part in line.split() if part.startswith("avg60="))
            value = float(avg)
            if not math.isfinite(value) or value < 0:
                raise ValueError
            scale = 1 + value / 25
            scale_source = "psi"
        except (StopIteration, ValueError):
            try:
                scale = float(_read(proc / "loadavg").split()[0]) / cpus
                if not math.isfinite(scale):
                    raise ValueError
            except (IndexError, ValueError):
                scale = 1
            scale_source = "loadavg"
        scale = max(1.0, min(4.0, scale))

    if WORKERS in env:
        try:
            count = int(env[WORKERS])
            if count < 1:
                raise ValueError
        except ValueError:
            raise ValueError(f"{WORKERS} must be a positive integer") from None
        return Settings(scale, scale_source, count, "env")

    limits = {"cpu": cpus}
    headroom = _memory_headroom(cgroup, proc)
    if headroom is not None:
        limits["memory"] = max(1, int(headroom / (_BUDGETS[kind] * 1024**3)))
    source = min(limits, key=limits.__getitem__)
    return Settings(scale, scale_source, limits[source], source)


def time_scale() -> float:
    if SCALE in os.environ:
        return _parse_scale(os.environ[SCALE])
    return resolve().scale


def scaled(seconds: float) -> float:
    return seconds * time_scale()


def workers(kind: str) -> int:
    return resolve(kind=kind).workers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=_BUDGETS, default="pytest")
    args = parser.parse_args()
    try:
        settings = resolve(kind=args.kind)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"{SCALE}={settings.scale:g} {WORKERS}={settings.workers}")
    print(f"scale: {settings.scale_source}; workers: {settings.worker_source}", file=sys.stderr)


if __name__ == "__main__":
    main()
