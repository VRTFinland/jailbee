"""`Incus.exec_output`: bounded streaming of a command's stdout, against real processes."""

from __future__ import annotations

import asyncio
import gc
import os
import threading
import time
import tracemalloc

import pytest

from jailbee.incus import ExecStop, IncusError, IncusTimeoutError
from tests.fake_incus import FakeIncusBinary
from tests.load_env import scaled


@pytest.fixture
def fake(tmp_path):
    return FakeIncusBinary(tmp_path)


def command(script: str) -> list[str]:
    return ["python3", "-I", "-c", script]


def stream(fake, script, stall=None):
    return fake.incus().exec_output(
        "c", command(script), uid=1000, gid=1001, init_groups=True, stall_timeout=stall or scaled(5)
    )


def test_reads_fields_then_content_as_the_container_user(fake):
    async def run():
        async with stream(
            fake, "import sys; sys.stdout.buffer.write(b'ok\\0name\\0\\xffbody')"
        ) as out:
            fields = [await out.read_field(), await out.read_field()]
            body = b""
            while chunk := await out.read(2):
                assert len(chunk) <= 2
                body += chunk
            return fields, body

    assert asyncio.run(run()) == ([b"ok", b"name"], b"\xffbody")
    assert "--reuid 1000 --regid 1001 --init-groups" in fake.calls[0]
    assert fake.unreaped() == []


@pytest.mark.parametrize("size", [20_000, 10_000_000])
def test_a_field_is_bounded(fake, size):
    async def run():
        async with stream(fake, f"print('x' * {size}, end=chr(0))") as out:
            await out.read_field()

    with pytest.raises(IncusError):
        asyncio.run(run())
    assert fake.unreaped() == []


def test_failed_command_is_an_error_at_the_end_of_output(fake):
    async def run():
        async with stream(fake, "import sys; print('partial', end=''); sys.exit(3)") as out:
            while await out.read(65536):
                pass

    with pytest.raises(IncusError, match="exit 3"):
        asyncio.run(run())


def test_backpressure_keeps_memory_bounded(fake):
    """A reader that pauses leaves the rest of a 200 MiB stream in the command."""
    size = 200 * 1048576
    script = (
        f"import sys\nfor _ in range({size // 1048576}): sys.stdout.buffer.write(b'z' * 1048576)"
    )

    async def run():
        async with stream(fake, script, scaled(20)) as out:
            await out.read(1)
            await asyncio.sleep(0.5)
            total = 1
            while chunk := await out.read(65536):
                total += len(chunk)
        return total, tracemalloc.get_traced_memory()[1]

    tracemalloc.start()
    try:
        total, peak = asyncio.run(run())
    finally:
        tracemalloc.stop()
    assert total == size
    assert peak < 8 * 1048576


def test_only_a_stall_times_out_not_a_long_transfer(fake):
    stall = scaled(0.6)
    script = (
        "import sys,time\n"
        f"for _ in range(6): time.sleep({stall / 3}); sys.stdout.buffer.write(b'x'); "
        "sys.stdout.flush()"
    )

    async def run():
        total = b""
        started = time.monotonic()
        async with stream(fake, script, stall) as out:
            while chunk := await out.read(10):
                total += chunk
        return total, time.monotonic() - started

    total, elapsed = asyncio.run(run())
    assert total == b"xxxxxx"
    assert elapsed > stall


def test_a_stalled_command_is_killed_and_reaped(fake):
    # Ignores SIGTERM: only a kill ends it.
    script = (
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print('x', end='', flush=True); time.sleep(600)"
    )

    async def run():
        async with stream(fake, script, 0.5) as out:
            assert await out.read(1) == b"x"
            await out.read(1)

    with pytest.raises(IncusTimeoutError):
        asyncio.run(asyncio.wait_for(run(), scaled(20)))
    assert len(fake.pids) == 1
    assert fake.unreaped() == []


def test_cancelling_the_reader_kills_a_command_blocked_on_a_full_pipe(fake):
    script = "import sys\nwhile True: sys.stdout.buffer.write(b'x' * 65536)"

    async def run():
        reading = asyncio.Event()

        async def read():
            async with stream(fake, script) as out:
                await out.read(1)
                reading.set()
                await asyncio.sleep(600)

        task = asyncio.create_task(read())
        await asyncio.wait_for(reading.wait(), scaled(20))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, scaled(20))

    asyncio.run(run())
    assert len(fake.pids) == 1
    assert fake.unreaped() == []


async def exited(out) -> None:
    """Let the command finish: everything it wrote fits in the pipe and the buffer."""
    async with asyncio.timeout(scaled(20)):
        while out._proc.returncode is None:
            await asyncio.sleep(0.01)


def test_a_client_that_exits_with_unread_output_leaves_no_pipe_open(fake):
    async def run():
        before = len(os.listdir("/proc/self/fd"))
        for _ in range(5):
            async with stream(fake, "print('x' * 180_000, end='')") as out:
                await out.read(1)
                await exited(out)
        return len(os.listdir("/proc/self/fd")) - before

    gc.disable()
    try:
        assert asyncio.run(run()) == 0
    finally:
        gc.enable()


def test_missing_binary_is_an_incus_error(tmp_path):
    from jailbee.incus import Incus

    async def run():
        async with Incus(binary=str(tmp_path / "none")).exec_output(
            "c", ["true"], uid=1, gid=1, stall_timeout=1
        ):
            raise AssertionError("must not start")

    with pytest.raises(IncusError):
        asyncio.run(run())


@pytest.mark.parametrize(
    "error", [PermissionError(13, "Permission denied"), OSError(24, "Too many")]
)
def test_a_client_that_cannot_be_started_is_an_incus_error(fake, monkeypatch, error):
    async def refuse(*args, **kwargs):
        raise error

    monkeypatch.setattr("jailbee.incus.asyncio.create_subprocess_exec", refuse)

    async def run():
        async with stream(fake, "pass"):
            pass

    with pytest.raises(IncusError, match=error.strerror):
        asyncio.run(run())


# --- Ending `Incus.exec_bytes` from another thread. ---


def test_a_stopped_call_ends_at_once_and_is_reaped(fake):
    stop = ExecStop()
    timer = threading.Timer(0.5, stop.stop)
    timer.start()
    began = time.monotonic()
    with pytest.raises(IncusError, match="stopped"):
        fake.incus().exec_bytes("c", command("import time; time.sleep(60)"), timeout=50, stop=stop)
    assert time.monotonic() - began < 30
    assert fake.unreaped() == []
    with pytest.raises(IncusError, match="stopped"):
        fake.incus().exec_bytes("c", command("import time; time.sleep(60)"), timeout=50, stop=stop)


def test_a_call_that_may_be_stopped_is_otherwise_an_ordinary_one(fake, tmp_path):
    source = tmp_path / "input"
    source.write_bytes(b"\x00data\xff")
    script = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.exit(3)"
    with source.open("rb") as file:
        result = fake.incus().exec_bytes("c", command(script), input_file=file, stop=ExecStop())
    assert (result.returncode, result.stdout) == (3, b"\x00data\xff")
    with pytest.raises(IncusTimeoutError):
        fake.incus().exec_bytes(
            "c", command("import time; time.sleep(60)"), timeout=scaled(1), stop=ExecStop()
        )
    assert fake.unreaped() == []


@pytest.mark.parametrize("new_session", [True, False])
def test_captured_commands_can_be_out_of_reach_of_the_callers_ctrl_c(fake, new_session):
    """A terminal signals the whole foreground process group, a child's included."""
    incus = fake.incus(new_session=new_session)
    script = command("import os; print(os.getpgrp() == os.getpid())")
    answers = [
        incus.exec("c", script),
        incus.with_deadline(time.monotonic() + scaled(30)).exec_with_input("c", script, ""),
        incus.exec_bytes("c", script).stdout.decode(),
        incus.exec_bytes("c", script, stop=ExecStop()).stdout.decode(),
    ]
    assert [answer.strip() for answer in answers] == [str(new_session)] * 4
