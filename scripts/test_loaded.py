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


def pressure() -> float | None:
    try:
        line = next(
            line
            for line in Path("/sys/fs/cgroup/cpu.pressure").read_text().splitlines()
            if line.startswith("some ")
        )
        return float(next(item[6:] for item in line.split() if item.startswith("avg60=")))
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
    if not suite:
        suite = f"uv run pytest -rfE -n {resolve().workers}"
    if env.get("CI", "").lower() not in ("", "0", "false"):
        return subprocess.call(suite, shell=True, env=env)

    allowed = sorted(os.sched_getaffinity(0))
    try:
        count = int(env.get("LOADED_CPUS", str(len(allowed))))
        if count < 1 or count > len(allowed):
            raise ValueError
    except ValueError:
        print(f"LOADED_CPUS must be between 1 and {len(allowed)}", file=sys.stderr)
        return 2
    os.sched_setaffinity(0, set(allowed[:count]))
    baseline = pressure()
    stress = shutil.which("stress-ng")
    if stress:
        command = [stress, "--cpu", str(count)]
    else:
        code = (
            "import os\nfor _ in range(%d - 1):\n if os.fork() == 0: break\nwhile True: pass"
            % count
        )
        command = [sys.executable, "-c", code]
    hog = None
    child = None

    def interrupted(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(signum)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        hog = subprocess.Popen(command, start_new_session=True)
        deadline = time.monotonic() + 30
        while True:
            if hog.poll() is not None:
                raise RuntimeError("CPU load generator exited during warmup")
            current = pressure()
            if baseline is not None and current is not None and current > baseline:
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
        child = subprocess.Popen(suite, shell=True, env=env, start_new_session=True)
        return child.wait()
    except KeyboardInterrupt as exc:
        return 128 + int(exc.args[0])
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"test-loaded: {exc}", file=sys.stderr)
        return 1
    finally:
        if child is not None:
            stop(child)
        if hog is not None:
            stop(hog)


if __name__ == "__main__":
    sys.exit(main())
