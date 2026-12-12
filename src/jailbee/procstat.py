"""Per-container CPU activity, read from the host's own /proc and cgroups.

The dashboards answer two questions about a container — how hard is it
working, and what is doing the work — and this module answers both without
running a single process. That is deliberate: the alternative,
``incus exec <name> -- top``, costs a process (and, for an instantaneous
rather than lifetime-average figure, a sampling delay) per container per
refresh tick.

It is sound only because the process running the dashboard always shares a
kernel with the containers: ``incus.py`` drives the local ``incus`` client
with no remote flags, and on macOS ``macos.maybe_delegate`` hands the whole
command to the Linux VM, where it runs locally.

The module imports nothing from ``jailbee`` and takes its filesystem roots
as parameters, so the tests drive it against ``tmp_path`` rather than the
host's real /proc.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

PROC_ROOT = Path("/proc")
CGROUP_ROOT = Path("/sys/fs/cgroup")

# Seconds between the two readings a delta needs. Short enough to be free
# next to an `incus list`, long enough that the tick counter has moved.
PRIME_INTERVAL_SECONDS = 0.2

# Below this share of one core a process is idling, not working — and
# without the cut the column fills with systemd, sshd and tmux.
ACTIVE_PROCESS_MIN_PERCENT = 5.0

try:
    CLOCK_TICKS = int(os.sysconf("SC_CLK_TCK"))
except (ValueError, OSError):  # pragma: no cover - every supported host has it
    CLOCK_TICKS = 100

try:
    PAGE_SIZE = int(os.sysconf("SC_PAGE_SIZE"))
except (ValueError, OSError):  # pragma: no cover - every supported host has it
    PAGE_SIZE = 4096

# How many programs the per-container top lists keep.
TOP_PROCESSES = 3


@dataclass(frozen=True)
class ProcSample:
    """One process's cumulative CPU time at one instant."""

    comm: str
    ticks: int  # utime + stime, in clock ticks
    # proc(5) field 22. Two readings of the same pid with different start
    # times are two different processes: the pid was recycled, and the
    # counter went backwards rather than forwards.
    starttime: int
    ppid: int = 0  # proc(5) field 4; 0 when unknown
    rss_pages: int = 0  # proc(5) field 24, resident set size in pages


SHELL_COMMS = frozenset({"bash", "sh", "dash", "zsh", "fish"})
"""Process names that count as a shell for `count_children`."""


def count_children(
    procs: Mapping[int, ProcSample], parent: int, comms: frozenset[str] = SHELL_COMMS
) -> int:
    """How many direct children of host pid `parent` are one of `comms`.

    A session's background commands and its running foreground command are
    shell children of the agent process; deeper descendants are not counted.
    """
    return sum(1 for sample in procs.values() if sample.ppid == parent and sample.comm in comms)


def descendants(procs: Mapping[int, ProcSample], parent: int) -> list[int]:
    """Every pid under host pid `parent`, at any depth; `parent` itself is never included."""
    children: dict[int, list[int]] = {}
    for pid, sample in procs.items():
        children.setdefault(sample.ppid, []).append(pid)
    found: list[int] = []
    seen = {parent}
    stack = [parent]
    while stack:
        for child in children.get(stack.pop(), ()):
            if child not in seen:
                seen.add(child)
                found.append(child)
                stack.append(child)
    return found


def read_cmdline(pid: int, *, proc_root: Path = PROC_ROOT) -> tuple[str, ...] | None:
    """A process's argv, or None if it is gone or unreadable.

    A kernel thread or a zombie has an empty argv. Undecodable bytes are
    replaced: argv is shown and classified, never executed.
    """
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return ()
    return tuple(raw.rstrip(b"\0").decode("utf-8", errors="replace").split("\0"))


def read_process(
    pid: int, *, proc_root: Path = PROC_ROOT, strict: bool = False
) -> ProcSample | None:
    """Read one process, or None if it is gone or unreadable.

    ``comm`` (field 2) is the one free-form field in ``stat``: it is wrapped
    in parentheses but may itself contain spaces and ``)``. Parsing
    therefore cuts at the *last* ``)``, never the first and never on
    whitespace — a process named ``) evil (`` would otherwise shift every
    later field.
    """
    try:
        # `errors="replace"`: comm is arbitrary bytes, and a strict decode
        # raised out of the whole sample. Only comm can be non-ASCII.
        raw = (proc_root / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    except OSError:
        if strict:
            raise
        return None
    open_at = raw.find("(")
    close_at = raw.rfind(")")
    if open_at < 0 or close_at < open_at:
        if strict:
            raise OSError(f"invalid process stat for {pid}")
        return None
    comm = raw[open_at + 1 : close_at]
    # `rest` starts at field 3, so field N sits at index N - 3:
    # ppid (4) -> 1, utime (14) -> 11, stime (15) -> 12, starttime (22) -> 19,
    # rss (24) -> 21.
    rest = raw[close_at + 2 :].split()
    try:
        # rss is read leniently: a stat line cut short after starttime still
        # yields a sample, with no memory figure.
        rss = max(0, int(rest[21])) if len(rest) > 21 else 0
        return ProcSample(
            comm=comm,
            ticks=int(rest[11]) + int(rest[12]),
            starttime=int(rest[19]),
            ppid=int(rest[1]),
            rss_pages=rss,
        )
    except (IndexError, ValueError) as exc:
        if strict:
            raise OSError(f"invalid process stat for {pid}") from exc
        return None


def read_nspid(pid: int, *, proc_root: Path = PROC_ROOT, strict: bool = False) -> int | None:
    """The pid `pid` has in its innermost pid namespace, or None.

    The `NSpid:` line of /proc/<pid>/status lists the process's pid in every
    namespace it is visible in, the reader's own first. The last field is
    therefore the pid the process sees itself as: the one an agent inside a
    container writes into its session file. A kernel older than 4.1 has no
    such line. Missing, unreadable or garbled all mean None.

    Read as bytes: the `Name:` line carries comm, which is arbitrary bytes.
    """
    try:
        raw = (proc_root / str(pid) / "status").read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        if strict:
            raise
        return None
    for line in raw.splitlines():
        if line.startswith(b"NSpid:"):
            fields = line.split()[1:]
            try:
                return int(fields[-1])
            except (IndexError, ValueError) as exc:
                if strict:
                    raise OSError(f"invalid namespace pid for {pid}") from exc
                return None
    if strict:
        raise OSError(f"missing namespace pid for {pid}")
    return None


def _unified_cgroup_path(raw: str) -> str:
    """The cgroup path from a /proc/<pid>/cgroup file.

    Prefers the v2 unified line (``0::<path>``) and falls back to the first
    v1 line, so a hybrid host still yields a usable path.
    """
    fallback = ""
    for line in raw.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        if parts[0] == "0" and parts[1] == "":
            return parts[2]
        if not fallback:
            fallback = parts[2]
    return fallback


def _container_cgroup(raw: str, container: str) -> str | None:
    """Cut init's cgroup path back to the container's own cgroup.

    systemd inside the container puts pid 1 in ``init.scope``, so init's
    path names a child of what we want. The cut is made after the first
    component carrying the container's name — which assumes only that Incus
    names the cgroup after the instance, not where it puts it — and falls
    back to the topmost component for a layout that does not.
    """
    parts = [p for p in _unified_cgroup_path(raw).split("/") if p]
    if not parts:
        return None
    for i, part in enumerate(parts):
        if container in part:
            return "/".join(parts[: i + 1])
    return parts[0]


def read_container_pids(
    init_pid: int,
    container: str,
    *,
    proc_root: Path = PROC_ROOT,
    cgroup_root: Path = CGROUP_ROOT,
    strict: bool = False,
) -> list[int]:
    """Every pid inside the container whose init process is ``init_pid``.

    Under cgroup v2 a ``cgroup.procs`` file lists only the processes sitting
    directly in that cgroup, and a systemd container spreads its work across
    ``system.slice/<unit>.service``, ``user.slice/…`` and more — so the
    whole subtree is walked and the pids unioned.

    Returns an empty list for anything unreadable: the caller renders a
    dash, and a gather must never fail over this.

    One assumption the caller must keep: ``/proc/<pid>/cgroup`` reports a
    path *relative to the reader's own cgroup namespace*. From the host
    (the root namespace) a container's init reads
    ``0::/lxc.payload.<name>/init.scope``; read from inside that container
    the very same process reads ``0::/init.scope``, and the cut below would
    land on nothing. jailbee only ever runs this on the host, which is why
    that is a note rather than a guard.
    """
    try:
        raw = (proc_root / str(init_pid) / "cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        if strict:
            raise
        return []
    rel = _container_cgroup(raw, container)
    if rel is None:
        if strict:
            raise OSError(f"cannot locate cgroup for {container}")
        return []
    base = cgroup_root / rel
    pids: list[int] = []
    if strict:

        def fail(exc: OSError) -> None:
            raise exc

        for directory, _, files in os.walk(base, onerror=fail):
            if "cgroup.procs" in files:
                text = (Path(directory) / "cgroup.procs").read_text()
                try:
                    pids.extend(int(token) for token in text.split())
                except ValueError as exc:
                    raise OSError("invalid cgroup process list") from exc
        return pids
    try:
        procs_files = sorted(base.rglob("cgroup.procs"))
    except OSError:
        return []
    for procs in procs_files:
        try:
            text = procs.read_text()
        except OSError:
            continue  # a cgroup can be torn down mid-walk
        for token in text.split():
            try:
                pids.append(int(token))
            except ValueError:
                continue
    return pids


def read_container_cache(
    init_pid: int,
    container: str,
    *,
    proc_root: Path = PROC_ROOT,
    cgroup_root: Path = CGROUP_ROOT,
) -> int | None:
    """Bytes of the container's memory the kernel frees before it OOM-kills.

    Incus reports ``memory.current`` as the container's usage, and that
    figure includes cache the kernel gives back under pressure. What is
    freed first is ``inactive_file`` plus ``slab_reclaimable`` in the
    container's ``memory.stat``; active file pages (running binaries and
    libraries) are kept in the usage, so it nears the limit only when an OOM
    kill is near. Shared memory (tmpfs) sits on the anon LRU, so it stays in
    the usage as well.

    None when the figure cannot be read; the caller then keeps what Incus said.
    Same host-side cgroup-namespace assumption as ``read_container_pids``.
    """
    try:
        raw = (proc_root / str(init_pid) / "cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rel = _container_cgroup(raw, container)
    if rel is None:
        return None
    try:
        text = (cgroup_root / rel / "memory.stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fields: dict[str, int] = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        try:
            fields[key] = int(value)
        except ValueError:
            continue
    if "inactive_file" not in fields:
        return None
    return fields["inactive_file"] + fields.get("slab_reclaimable", 0)


@dataclass(frozen=True)
class ProcessActivity:
    """One busy program inside a container, over the last sampling window."""

    comm: str
    percent: float  # of one core, so N cores saturated reads as N*100
    count: int  # processes of this name that actually burned CPU


@dataclass(frozen=True)
class ProcessMemory:
    """One program's resident memory inside a container, summed over its processes."""

    comm: str
    rss_bytes: int
    count: int  # processes of this name


@dataclass(frozen=True)
class ContainerActivity:
    """What one container was doing between two readings."""

    cpu_percent: float | None
    processes: tuple[ProcessActivity, ...] = ()
    # The top `TOP_PROCESSES` by CPU share, with no threshold and only
    # processes that burned any CPU; unlike `processes`, not a "busy" filter.
    top_cpu: tuple[ProcessActivity, ...] = ()
    # The top `TOP_PROCESSES` by summed RSS. A level, not a rate, so present
    # from the first reading on.
    top_mem: tuple[ProcessMemory, ...] = ()


@dataclass(frozen=True)
class SampleInput:
    """Everything the sampler needs about one container.

    Deliberately not ``ContainerInfo``: keeping jailbee's model out of this
    module is what lets the tests drive it from a fake filesystem.

    ``cpu_usage_ns`` comes from Incus's own ``state.cpu.usage``, not from the
    per-process deltas, so the CPU figure survives a host where the cgroup
    files cannot be read (the process list is then empty). Do not derive one
    from the other.
    """

    name: str
    init_pid: int | None
    cpu_usage_ns: int | None


@dataclass(frozen=True)
class _Reading:
    cpu_usage_ns: int | None
    processes: dict[int, ProcSample]
    complete: bool = False


class ActivitySampler:
    """Holds one reading so the next one can be a rate.

    One sampler per front-end, for the life of that front-end. Not
    thread-safe: every caller either samples from a single thread, or (the
    dashboards' pre-gather) samples before its worker thread starts.
    """

    def __init__(
        self,
        *,
        proc_root: Path = PROC_ROOT,
        cgroup_root: Path = CGROUP_ROOT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._proc_root = proc_root
        self._cgroup_root = cgroup_root
        self._clock = clock
        self._prev: dict[str, _Reading] = {}
        self._prev_at: float | None = None
        self._namespace_complete: dict[str, bool] = {}

    def sample(self, items: Sequence[SampleInput]) -> dict[str, ContainerActivity]:
        """Read every container now, and report rates against the last read.

        The first call on a fresh sampler returns empty results: it has
        primed, not failed. Callers that must render immediately therefore
        call this twice, ``PRIME_INTERVAL_SECONDS`` apart.
        """
        now = self._clock()
        elapsed = None if self._prev_at is None else now - self._prev_at
        readings: dict[str, _Reading] = {}
        out: dict[str, ContainerActivity] = {}
        for item in items:
            reading = self._read(item)
            readings[item.name] = reading
            out[item.name] = _diff(self._prev.get(item.name), reading, elapsed)
        self._prev = readings
        self._namespace_complete = {name: reading.complete for name, reading in readings.items()}
        self._prev_at = now
        return out

    def processes(self, name: str) -> Mapping[int, ProcSample]:
        """Host pid → sample for container `name`, from the latest reading.

        Unlike the rates `sample` returns, this needs no previous reading, so
        it is populated from the first call on. It is empty for a container
        the latest reading did not include or could not read.
        """
        reading = self._prev.get(name)
        return {} if reading is None else reading.processes

    def nspid(self, pid: int) -> int | None:
        """`read_nspid` against this sampler's own /proc root."""
        result = read_nspid(pid, proc_root=self._proc_root)
        if result is None:
            for name, reading in self._prev.items():
                if pid in reading.processes:
                    self._namespace_complete[name] = False
        return result

    def complete(self, name: str) -> bool:
        """Whether the latest process and namespace discovery was complete."""
        return self._namespace_complete.get(name, False)

    def cmdline(self, pid: int) -> tuple[str, ...] | None:
        """`read_cmdline` against this sampler's own /proc root.

        Read on demand, not per sample: only the processes under a session
        Claude reports as ``shell`` are ever asked about.
        """
        return read_cmdline(pid, proc_root=self._proc_root)

    def _read(self, item: SampleInput) -> _Reading:
        processes: dict[int, ProcSample] = {}
        complete = False
        if item.init_pid is not None:
            try:
                pids = read_container_pids(
                    item.init_pid,
                    item.name,
                    proc_root=self._proc_root,
                    cgroup_root=self._cgroup_root,
                    strict=True,
                )
            except OSError:
                pids = read_container_pids(
                    item.init_pid,
                    item.name,
                    proc_root=self._proc_root,
                    cgroup_root=self._cgroup_root,
                )
            else:
                complete = item.init_pid in pids
            for pid in pids:
                try:
                    sample = read_process(pid, proc_root=self._proc_root, strict=True)
                except OSError:
                    sample = None
                if sample is None:
                    complete = False
                else:
                    processes[pid] = sample
        return _Reading(cpu_usage_ns=item.cpu_usage_ns, processes=processes, complete=complete)


def _diff(prev: _Reading | None, cur: _Reading, elapsed: float | None) -> ContainerActivity:
    top_mem = _top_memory(cur.processes)
    if prev is None or elapsed is None or elapsed <= 0:
        return ContainerActivity(cpu_percent=None, top_mem=top_mem)
    active, top_cpu = _process_activity(prev.processes, cur.processes, elapsed)
    return ContainerActivity(
        cpu_percent=_cpu_percent(prev.cpu_usage_ns, cur.cpu_usage_ns, elapsed),
        processes=active,
        top_cpu=top_cpu,
        top_mem=top_mem,
    )


def _cpu_percent(prev_ns: int | None, cur_ns: int | None, elapsed: float) -> float | None:
    if prev_ns is None or cur_ns is None:
        return None
    delta = cur_ns - prev_ns
    if delta < 0:
        # The container restarted and its cumulative counter went back to
        # zero. "Unknown" is the honest answer; a negative rate is not.
        return None
    return delta / (elapsed * 1_000_000_000) * 100


def _process_activity(
    prev: dict[int, ProcSample], cur: dict[int, ProcSample], elapsed: float
) -> tuple[tuple[ProcessActivity, ...], tuple[ProcessActivity, ...]]:
    """Per-name CPU shares over the window, busiest first.

    Returns the thresholded list (DOING) and the unthresholded top
    `TOP_PROCESSES` (every name that burned CPU at all).

    Aggregated before the threshold is applied: eight pytest workers at 3%
    each are one program doing 24% of a core's work, and reporting them
    individually would both bury the answer and hide it under the cut.
    """
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for pid, sample in cur.items():
        before = prev.get(pid)
        if before is None or before.starttime != sample.starttime:
            continue  # new this window, or a recycled pid wearing an old counter
        delta = sample.ticks - before.ticks
        if delta <= 0:
            continue
        percent = delta / CLOCK_TICKS / elapsed * 100
        totals[sample.comm] = totals.get(sample.comm, 0.0) + percent
        counts[sample.comm] = counts.get(sample.comm, 0) + 1
    everyone = [
        ProcessActivity(comm=comm, percent=percent, count=counts[comm])
        for comm, percent in totals.items()
    ]
    everyone.sort(key=lambda p: (-p.percent, p.comm))
    active = tuple(p for p in everyone if p.percent >= ACTIVE_PROCESS_MIN_PERCENT)
    return active, tuple(everyone[:TOP_PROCESSES])


def _top_memory(cur: dict[int, ProcSample]) -> tuple[ProcessMemory, ...]:
    """The `TOP_PROCESSES` biggest names by summed RSS, largest first."""
    pages: dict[str, int] = {}
    counts: dict[str, int] = {}
    for sample in cur.values():
        pages[sample.comm] = pages.get(sample.comm, 0) + sample.rss_pages
        counts[sample.comm] = counts.get(sample.comm, 0) + 1
    ranked = [
        ProcessMemory(comm=comm, rss_bytes=n * PAGE_SIZE, count=counts[comm])
        for comm, n in pages.items()
        if n > 0
    ]
    ranked.sort(key=lambda m: (-m.rss_bytes, m.comm))
    return tuple(ranked[:TOP_PROCESSES])
