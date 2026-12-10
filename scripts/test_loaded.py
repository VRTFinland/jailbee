"""Run a command under CPU contention; never start a load generator in CI."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.load_env import SCALE, resolve

# Each process group has a supervisor. Losing the driver's pipe also stops
# grandchildren, which do not inherit a parent-death signal.
_WATCHDOG = """
import os, select, signal, subprocess, sys
signal.signal(signal.SIGTERM, lambda *_: None)
child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)
while (status := child.poll()) is None:
    if select.select([0], [], [], 0.1)[0] and not os.read(0, 1):
        os.killpg(os.getpgrp(), signal.SIGKILL)
# The driver reaps any remaining descendants on normal exit.
sys.exit(status if status >= 0 else 128 - status)
"""


def start(command: list[str], env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-c", _WATCHDOG, *command],
        stdin=subprocess.PIPE,
        start_new_session=True,
        env=env,
    )


def pressure_total() -> int | None:
    try:
        line = next(
            line
            for line in Path("/sys/fs/cgroup/cpu.pressure").read_text().splitlines()
            if line.startswith("some ")
        )
        return int(next(item[6:] for item in line.split() if item.startswith("total=")))
    except (OSError, StopIteration, ValueError):
        return None


def stop(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass
    # The leader may have exited while descendants remain.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def main() -> int:
    env = os.environ.copy()
    suite = env.get("LOADED_SUITE", "").strip()
    if suite and all(c.isalnum() or c in "_-" for c in suite) and "-" in suite:
        suite = "make " + suite
    if env.get("CI", "").lower() not in ("", "0", "false"):
        return subprocess.call(suite or "uv run pytest -rfE", shell=True, env=env)

    allowed = sorted(os.sched_getaffinity(0))
    try:
        count = int(env.get("LOADED_CPUS") or len(allowed))
        if count < 1 or count > len(allowed):
            raise ValueError
    except ValueError:
        print(f"LOADED_CPUS must be between 1 and {len(allowed)}", file=sys.stderr)
        return 2
    os.sched_setaffinity(0, set(allowed[:count]))
    baseline = pressure_total()
    stress = shutil.which("stress-ng")
    commands = (
        [[stress, "--cpu", str(count)]]
        if stress
        else [[sys.executable, "-c", "while True: pass"]] * count
    )
    hogs: list[subprocess.Popen[bytes]] = []
    child = None
    interrupted_by: int | None = None
    starting = True

    def interrupted(signum: int, _frame: object) -> None:
        nonlocal interrupted_by
        if interrupted_by is None:
            interrupted_by = signum
            if not starting:
                raise KeyboardInterrupt(signum)

    def check_interrupt() -> None:
        if interrupted_by is not None:
            raise KeyboardInterrupt(interrupted_by)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        # A child can start before Popen returns. Record it before honoring
        # an interrupt so it cannot escape the cleanup list.
        for command in commands:
            hogs.append(start(command))
            check_interrupt()
        starting = False
        check_interrupt()
        deadline = time.monotonic() + 30
        while baseline is not None:
            if any(hog.poll() is not None for hog in hogs):
                raise RuntimeError("CPU load generator exited during warmup")
            # The rolling average can fall when the previous suite was busier.
            # Use cumulative stall time to detect contention; resolve the scale
            # from the rolling average only after the load generator is running.
            current = pressure_total()
            if current is not None and current > baseline:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("CPU pressure did not increase during warmup")
            time.sleep(0.1)
        settings = resolve()
        env[SCALE] = str(settings.scale)
        print(
            f"loaded: scale={settings.scale:g} ({settings.scale_source}), CPUs={count}", flush=True
        )
        # Preserve a caller-provided worker override, but do not export an
        # automatically computed pytest count to nested browser invocations.
        if not env.get("LOADED_SUITE", "").strip():
            suite = f"uv run pytest -rfE -n {settings.workers}"
        starting = True
        check_interrupt()
        child = start(["/bin/sh", "-c", suite], env)
        starting = False
        check_interrupt()
        status = child.wait()
        if any(hog.poll() is not None for hog in hogs):
            raise RuntimeError(
                f"CPU load generator exited before the suite finished (exit {status})"
            )
        return status
    except KeyboardInterrupt as exc:
        return 128 + int(exc.args[0])
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"test-loaded: {exc}", file=sys.stderr)
        return 1
    finally:
        if child is not None:
            stop(child)
        for hog in hogs:
            stop(hog)


if __name__ == "__main__":
    sys.exit(main())
