"""Unit tests for the host-side /proc reader behind the CPU/DOING columns.

Every test drives the module against a fake filesystem root under
`tmp_path` — nothing here reads the real /proc.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee import procstat


def write_stat(
    proc_root: Path,
    pid: int,
    *,
    comm: str = "claude",
    utime: int = 0,
    stime: int = 0,
    starttime: int = 1000,
    ppid: int = 1,
    rss: int = 0,
) -> None:
    """Write a /proc/<pid>/stat line with the fields the reader parses.

    Field numbering follows proc(5): 1 pid, 2 comm, 3 state, 4 ppid, 14 utime,
    15 stime, 22 starttime, 24 rss. The filler keeps every parsed field at its real
    offset, which is the whole point — an off-by-one here would make the
    tests agree with a broken parser.
    """
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    before = ["S", str(ppid), "1", "0", "-1", "4194304", "0", "0", "0", "0", "0"]  # fields 3-13
    middle = ["0", "0", "20", "0", "1", "0"]  # fields 16-21
    parts = [*before, str(utime), str(stime), *middle, str(starttime), "0", str(rss)]
    (d / "stat").write_text(f"{pid} ({comm}) " + " ".join(parts) + "\n")


def test_strict_container_pids_distinguishes_unreadable_and_empty(tmp_path):
    proc = tmp_path / "proc"
    cgroups = tmp_path / "cgroups"
    with pytest.raises(OSError):
        procstat.read_container_pids(10, "box", proc_root=proc, cgroup_root=cgroups, strict=True)
    (proc / "10").mkdir(parents=True)
    (proc / "10" / "cgroup").write_text("0::/lxc.payload.box/init.scope\n")
    (cgroups / "lxc.payload.box").mkdir(parents=True)
    assert (
        procstat.read_container_pids(10, "box", proc_root=proc, cgroup_root=cgroups, strict=True)
        == []
    )


def test_strict_process_read_rejects_malformed_data(tmp_path):
    (tmp_path / "9").mkdir()
    (tmp_path / "9" / "stat").write_text("bad")
    with pytest.raises(OSError):
        procstat.read_process(9, proc_root=tmp_path, strict=True)
    (tmp_path / "9" / "status").write_text("bad")
    with pytest.raises(OSError):
        procstat.read_nspid(9, proc_root=tmp_path, strict=True)
    assert procstat.read_process(99, proc_root=tmp_path, strict=True) is None


def test_sampler_completeness_tracks_partial_reads_and_resets(tmp_path):
    proc, cgroups = tmp_path / "proc", tmp_path / "cgroups"
    write_stat(proc, 10)
    write_stat(proc, 11)
    (proc / "10" / "cgroup").write_text("0::/lxc.payload.box/init.scope\n")
    root = cgroups / "lxc.payload.box"
    root.mkdir(parents=True)
    (root / "cgroup.procs").write_text("10\n11\n")
    (proc / "10" / "status").write_text("NSpid:\t10\n")
    (proc / "11" / "status").write_text("NSpid:\t11\n")
    sampler = procstat.ActivitySampler(proc_root=proc, cgroup_root=cgroups)
    item = procstat.SampleInput("box", 10, None)
    sampler.sample([item])
    assert sampler.nspid(10) == 10
    assert sampler.complete("box") is True
    (proc / "11" / "status").unlink()
    assert sampler.nspid(11) is None
    assert sampler.complete("box") is False
    sampler.sample([item])
    assert sampler.complete("box") is True
    (proc / "11" / "stat").unlink()
    sampler.sample([item])
    assert 10 in sampler.processes("box")
    assert sampler.complete("box") is False


def test_read_process_returns_summed_cpu_ticks(tmp_path):
    write_stat(tmp_path, 42, comm="pytest", utime=700, stime=300, starttime=99)

    sample = procstat.read_process(42, proc_root=tmp_path)

    assert sample is not None
    assert sample.comm == "pytest"
    assert sample.ticks == 1000  # utime + stime, not either alone
    assert sample.starttime == 99


def test_read_process_survives_a_comm_containing_parens_and_spaces(tmp_path):
    """`comm` is the one free-form field in stat. Splitting on whitespace,
    or on the FIRST ')', shifts every field after it — so a process named
    ") evil (" would silently poison utime, stime and starttime."""
    write_stat(tmp_path, 7, comm="wat) ( wat", utime=5, stime=5, starttime=3)

    sample = procstat.read_process(7, proc_root=tmp_path)

    assert sample is not None
    assert sample.comm == "wat) ( wat"
    assert sample.ticks == 10
    assert sample.starttime == 3


def test_read_process_returns_none_for_a_pid_that_is_gone(tmp_path):
    assert procstat.read_process(1234, proc_root=tmp_path) is None


def test_read_process_returns_none_for_a_truncated_stat_line(tmp_path):
    d = tmp_path / "8"
    d.mkdir()
    (d / "stat").write_text("8 (claude) S 1 1\n")

    assert procstat.read_process(8, proc_root=tmp_path) is None


def test_read_process_reads_the_parent_pid(tmp_path):
    write_stat(tmp_path, 42, comm="bash", ppid=7)

    sample = procstat.read_process(42, proc_root=tmp_path)

    assert sample is not None
    assert sample.ppid == 7


def test_count_children_counts_direct_shell_children_only():
    procs = {
        10: procstat.ProcSample("claude", 0, 1, ppid=1),
        11: procstat.ProcSample("bash", 0, 2, ppid=10),
        12: procstat.ProcSample("bash", 0, 3, ppid=10),
        13: procstat.ProcSample("node", 0, 4, ppid=10),  # a child, not a shell
        14: procstat.ProcSample("bash", 0, 5, ppid=11),  # a grandchild
        15: procstat.ProcSample("bash", 0, 6, ppid=99),  # another claude's
    }

    assert procstat.count_children(procs, 10) == 2


def test_count_children_with_no_children_is_zero():
    assert procstat.count_children({}, 10) == 0


def write_cgroup(proc_root: Path, pid: int, path: str) -> None:
    """Write a cgroup v2 line for `pid` (``0::<path>``)."""
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "cgroup").write_text(f"0::{path}\n")


def write_cgroup_procs(cgroup_root: Path, path: str, pids: list[int]) -> None:
    d = cgroup_root / path.lstrip("/")
    d.mkdir(parents=True, exist_ok=True)
    (d / "cgroup.procs").write_text("".join(f"{p}\n" for p in pids))


def test_read_container_pids_walks_the_whole_subtree(tmp_path):
    """A systemd container keeps almost nothing in its root cgroup: pid 1 is
    in init.scope and the real work is under system.slice/user.slice.
    Reading only the root's cgroup.procs reports an empty container, which
    looks exactly like the feature not working."""
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/lxc.payload.gie-demo/init.scope")
    write_cgroup_procs(cg, "/lxc.payload.gie-demo", [])
    write_cgroup_procs(cg, "/lxc.payload.gie-demo/init.scope", [500])
    write_cgroup_procs(cg, "/lxc.payload.gie-demo/system.slice/ssh.service", [610])
    write_cgroup_procs(cg, "/lxc.payload.gie-demo/user.slice/session.scope", [700, 701])

    pids = procstat.read_container_pids(500, "gie-demo", proc_root=proc, cgroup_root=cg)

    assert sorted(pids) == [500, 610, 700, 701]


def test_read_container_pids_survives_a_cgroup_path_that_is_not_utf8(tmp_path):
    """A container can mkdir a cgroup with any bytes; strict decoding raised
    UnicodeDecodeError (a ValueError) out of the sampler."""
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    (proc / "500").mkdir(parents=True)
    (proc / "500" / "cgroup").write_bytes(b"0::/lxc.payload.p-a/\xff\n")
    write_cgroup_procs(cg, "/lxc.payload.p-a", [500, 610])

    pids = procstat.read_container_pids(500, "p-a", proc_root=proc, cgroup_root=cg)

    assert sorted(pids) == [500, 610]


def test_read_container_pids_climbs_out_of_init_scope(tmp_path):
    """init's own cgroup is a CHILD of the container's. Using it as the base
    would return pid 1 and nothing else."""
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/lxc.payload.gie-demo/init.scope")
    write_cgroup_procs(cg, "/lxc.payload.gie-demo/init.scope", [500])
    write_cgroup_procs(cg, "/lxc.payload.gie-demo/system.slice/work.service", [900])

    pids = procstat.read_container_pids(500, "gie-demo", proc_root=proc, cgroup_root=cg)

    assert 900 in pids


def test_read_container_pids_falls_back_to_the_first_component(tmp_path):
    """The container's name is the cut marker, but a cgroup layout that does
    not carry it must still yield a base rather than nothing."""
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/some.scope/deeper")
    write_cgroup_procs(cg, "/some.scope/deeper", [501])

    assert procstat.read_container_pids(500, "gie-demo", proc_root=proc, cgroup_root=cg) == [501]


def test_read_container_pids_is_empty_when_the_cgroup_is_unreadable(tmp_path):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/lxc.payload.gie-demo")

    assert procstat.read_container_pids(500, "gie-demo", proc_root=proc, cgroup_root=cg) == []


def test_read_container_pids_is_empty_without_a_cgroup_file(tmp_path):
    assert (
        procstat.read_container_pids(
            500, "gie-demo", proc_root=tmp_path / "proc", cgroup_root=tmp_path / "cgroup"
        )
        == []
    )


def make_sampler(tmp_path, ticks):
    """A sampler on a fake filesystem, with a scripted monotonic clock."""
    clock = iter(ticks)
    return procstat.ActivitySampler(
        proc_root=tmp_path / "proc",
        cgroup_root=tmp_path / "cgroup",
        clock=lambda: next(clock),
    )


def stage_container(tmp_path, *, name="gie-demo", init_pid=500, pids=()):
    """Put a container's init cgroup and one busy cgroup in place."""
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, init_pid, f"/lxc.payload.{name}/init.scope")
    write_cgroup_procs(cg, f"/lxc.payload.{name}/system.slice/work.service", list(pids))


def test_first_sample_primes_and_reports_nothing(tmp_path):
    """A delta needs two readings. The first call must not invent one."""
    stage_container(tmp_path, pids=[600])
    write_stat(tmp_path / "proc", 600, comm="claude", utime=100, stime=0)
    sampler = make_sampler(tmp_path, [10.0])

    out = sampler.sample([procstat.SampleInput("gie-demo", 500, 1_000_000_000)])

    assert out["gie-demo"].cpu_percent is None
    assert out["gie-demo"].processes == ()


def test_container_percent_comes_from_the_usage_delta(tmp_path):
    """1.82 s of CPU time burned over 1 s of wall time is 182% of one core."""
    stage_container(tmp_path, pids=[])
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item_before = procstat.SampleInput("gie-demo", 500, 5_000_000_000)
    item_after = procstat.SampleInput("gie-demo", 500, 6_820_000_000)

    sampler.sample([item_before])
    out = sampler.sample([item_after])

    assert out["gie-demo"].cpu_percent == pytest.approx(182.0)


def test_processes_are_aggregated_by_name_with_a_count(tmp_path):
    """Eight pytest workers are one answer to "what is it doing", not eight."""
    stage_container(tmp_path, pids=[600, 601, 602])
    proc = tmp_path / "proc"
    for pid in (600, 601, 602):
        write_stat(proc, pid, comm="pytest", utime=0, stime=0, starttime=5)
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item = procstat.SampleInput("gie-demo", 500, None)
    sampler.sample([item])
    for pid in (600, 601, 602):
        # 50 ticks over 1 s is 50% of one core each, at the usual 100 Hz.
        write_stat(proc, pid, comm="pytest", utime=procstat.CLOCK_TICKS // 2, stime=0, starttime=5)

    out = sampler.sample([item])

    assert [(p.comm, p.count) for p in out["gie-demo"].processes] == [("pytest", 3)]
    assert out["gie-demo"].processes[0].percent == pytest.approx(150.0)


def test_an_idling_process_is_below_the_threshold(tmp_path):
    """The threshold IS the feature: "working, not idling"."""
    stage_container(tmp_path, pids=[600])
    proc = tmp_path / "proc"
    write_stat(proc, 600, comm="sshd", utime=0, stime=0, starttime=5)
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item = procstat.SampleInput("gie-demo", 500, None)
    sampler.sample([item])
    write_stat(proc, 600, comm="sshd", utime=1, stime=0, starttime=5)  # ~1% of a core

    assert sampler.sample([item])["gie-demo"].processes == ()


def test_a_recycled_pid_is_not_credited_with_the_old_counter(tmp_path):
    """Same pid, different starttime: a different process. Without the guard
    it inherits the dead process's cumulative ticks and renders an absurd
    percentage."""
    stage_container(tmp_path, pids=[600])
    proc = tmp_path / "proc"
    write_stat(proc, 600, comm="claude", utime=10_000, stime=0, starttime=5)
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item = procstat.SampleInput("gie-demo", 500, None)
    sampler.sample([item])
    write_stat(proc, 600, comm="bash", utime=0, stime=0, starttime=9999)

    assert sampler.sample([item])["gie-demo"].processes == ()


def test_a_restarted_container_does_not_report_negative_cpu(tmp_path):
    """A restart zeroes the container's cumulative usage."""
    stage_container(tmp_path, pids=[])
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    sampler.sample([procstat.SampleInput("gie-demo", 500, 9_000_000_000)])

    out = sampler.sample([procstat.SampleInput("gie-demo", 500, 1_000_000)])

    assert out["gie-demo"].cpu_percent is None


def test_container_percent_survives_an_unreadable_cgroup(tmp_path):
    """The two halves are deliberately independent: CPU comes from Incus's
    own usage counter, so a host whose cgroup files cannot be read still
    gets a working CPU column — only DOING goes dark."""
    sampler = make_sampler(tmp_path, [10.0, 11.0])  # nothing staged: no /proc, no cgroups
    sampler.sample([procstat.SampleInput("gie-demo", 500, 1_000_000_000)])

    out = sampler.sample([procstat.SampleInput("gie-demo", 500, 2_000_000_000)])

    assert out["gie-demo"].cpu_percent == pytest.approx(100.0)
    assert out["gie-demo"].processes == ()


def test_a_stopped_container_is_reported_empty(tmp_path):
    """No init pid, no usage — and no file reads attempted."""
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item = procstat.SampleInput("gie-stopped", None, None)
    sampler.sample([item])

    out = sampler.sample([item])

    assert out["gie-stopped"].cpu_percent is None
    assert out["gie-stopped"].processes == ()


def test_read_process_survives_a_comm_that_is_not_utf8(tmp_path):
    """`comm` is whatever bytes the process set (prctl PR_SET_NAME). Decoding
    it strictly raised UnicodeDecodeError out of the sampler, and with it the
    dashboard's refresh tick, for every container on the screen."""
    d = tmp_path / "7"
    d.mkdir()
    fields = "S 1 1 0 -1 4194304 0 0 0 0 0 5 5 0 0 20 0 1 0 3"
    (d / "stat").write_bytes(b"7 (\xff\xfe) " + fields.encode() + b"\n")

    sample = procstat.read_process(7, proc_root=tmp_path)

    assert sample is not None
    assert sample.ticks == 10
    assert sample.starttime == 3


def write_status(proc_root: Path, pid: int, nspid: str | None, *, name: bytes = b"claude") -> None:
    """A /proc/<pid>/status with a `Name:` line and, optionally, an `NSpid:` line."""
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    lines = [b"Name:\t" + name, b"State:\tS (sleeping)"]
    if nspid is not None:
        lines.append(b"NSpid:\t" + nspid.encode())
    (d / "status").write_bytes(b"\n".join(lines) + b"\n")


def test_read_nspid_is_the_innermost_namespace_pid(tmp_path):
    """From the host, a container's process lists its host pid first and the
    pid it sees itself as last. The agent wrote the last one into its file."""
    write_status(tmp_path, 48213, "48213\t3679")

    assert procstat.read_nspid(48213, proc_root=tmp_path) == 3679


def test_read_nspid_without_a_nested_namespace_is_the_pid_itself(tmp_path):
    write_status(tmp_path, 42, "42")

    assert procstat.read_nspid(42, proc_root=tmp_path) == 42


@pytest.mark.parametrize("nspid", [None, "", "abc"])
def test_read_nspid_is_none_for_a_missing_or_garbled_line(tmp_path, nspid):
    """A kernel older than 4.1 has no NSpid line at all."""
    write_status(tmp_path, 42, nspid)

    assert procstat.read_nspid(42, proc_root=tmp_path) is None


def test_read_nspid_is_none_for_a_pid_that_is_gone(tmp_path):
    assert procstat.read_nspid(42, proc_root=tmp_path) is None


def test_read_nspid_survives_a_name_that_is_not_utf8(tmp_path):
    write_status(tmp_path, 42, "42\t7", name=b"\xff\xfe")

    assert procstat.read_nspid(42, proc_root=tmp_path) == 7


def test_processes_exposes_the_latest_reading_from_the_first_sample(tmp_path):
    """A state needs no rate, so the AGENT column must not wait for priming."""
    stage_container(tmp_path, pids=[600])
    write_stat(tmp_path / "proc", 600, comm="claude", starttime=557381979)
    sampler = make_sampler(tmp_path, [10.0])

    sampler.sample([procstat.SampleInput("gie-demo", 500, None)])

    procs = sampler.processes("gie-demo")
    assert set(procs) == {600}
    assert procs[600].starttime == 557381979


def test_processes_is_empty_for_a_container_the_reading_did_not_include(tmp_path):
    sampler = make_sampler(tmp_path, [10.0])
    sampler.sample([])

    assert sampler.processes("gie-demo") == {}


def test_sampler_nspid_reads_its_own_proc_root(tmp_path):
    """Not the host's real /proc: a test sampler must stay on its fake tree."""
    write_status(tmp_path / "proc", 48213, "48213\t3679")
    sampler = make_sampler(tmp_path, [])

    assert sampler.nspid(48213) == 3679


def test_read_process_reads_rss_pages(tmp_path):
    write_stat(tmp_path, 42, comm="pytest", rss=250)

    sample = procstat.read_process(42, proc_root=tmp_path)

    assert sample is not None
    assert sample.rss_pages == 250


def test_top_mem_groups_by_comm_on_first_reading(tmp_path):
    """Memory is a level, not a rate: it needs no previous reading."""
    stage_container(tmp_path, pids=[600, 601, 602, 603])
    proc = tmp_path / "proc"
    for pid in (600, 601, 602):
        write_stat(proc, pid, comm="qemu", rss=100)
    write_stat(proc, 603, comm="node", rss=50)
    sampler = make_sampler(tmp_path, [10.0])

    out = sampler.sample([procstat.SampleInput("gie-demo", 500, None)])["gie-demo"]

    assert out.top_mem == (
        procstat.ProcessMemory("qemu", 300 * procstat.PAGE_SIZE, 3),
        procstat.ProcessMemory("node", 50 * procstat.PAGE_SIZE, 1),
    )
    assert out.top_cpu == ()
    assert out.cpu_percent is None


def test_top_cpu_has_no_threshold_and_caps_at_three(tmp_path):
    stage_container(tmp_path, pids=[600, 601, 602, 603, 604])
    proc = tmp_path / "proc"
    comms = {600: "a", 601: "b", 602: "c", 603: "d", 604: "e"}
    for pid, comm in comms.items():
        write_stat(proc, pid, comm=comm, starttime=5)
    sampler = make_sampler(tmp_path, [10.0, 11.0])
    item = procstat.SampleInput("gie-demo", 500, None)
    sampler.sample([item])
    # Over 1 s, ticks == percent of one core at the usual 100 Hz.
    burn = {600: 1, 601: 2, 602: 3, 603: 40, 604: 0}
    for pid, comm in comms.items():
        ticks = burn[pid] * procstat.CLOCK_TICKS // 100
        write_stat(proc, pid, comm=comm, utime=ticks, starttime=5)

    out = sampler.sample([item])["gie-demo"]

    assert [(p.comm, round(p.percent)) for p in out.top_cpu] == [("d", 40), ("c", 3), ("b", 2)]
    assert [p.comm for p in out.processes] == ["d"]


def test_top_mem_caps_at_three(tmp_path):
    stage_container(tmp_path, pids=[600, 601, 602, 603, 604])
    proc = tmp_path / "proc"
    for pid, comm in zip((600, 601, 602, 603, 604), "abcde", strict=True):
        write_stat(proc, pid, comm=comm, rss=10 * (pid - 599))
    sampler = make_sampler(tmp_path, [10.0])

    out = sampler.sample([procstat.SampleInput("gie-demo", 500, None)])["gie-demo"]

    assert [m.comm for m in out.top_mem] == ["e", "d", "c"]


def _write_memory_stat(cg: Path, rel: str, text: str) -> None:
    d = cg / rel.lstrip("/")
    d.mkdir(parents=True, exist_ok=True)
    (d / "memory.stat").write_text(text)


def test_read_container_cache_is_inactive_file_plus_reclaimable_slab(tmp_path):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/lxc.payload.gie-demo/init.scope")
    _write_memory_stat(
        cg,
        "/lxc.payload.gie-demo",
        "anon 100\nfile 1000\ninactive_file 600\nslab_reclaimable 100\nshmem 300\n",
    )

    cache = procstat.read_container_cache(500, "gie-demo", proc_root=proc, cgroup_root=cg)

    assert cache == 700


def test_read_container_cache_is_none_when_unreadable(tmp_path):
    proc, cg = tmp_path / "proc", tmp_path / "cgroup"
    write_cgroup(proc, 500, "/lxc.payload.gie-demo/init.scope")

    assert procstat.read_container_cache(500, "gie-demo", proc_root=proc, cgroup_root=cg) is None
    _write_memory_stat(cg, "/lxc.payload.gie-demo", "anon 100\n")
    assert procstat.read_container_cache(500, "gie-demo", proc_root=proc, cgroup_root=cg) is None


# --- what runs under an agent: the inbox-follower check ---------------------


def test_descendants_walks_every_depth_and_skips_other_branches():
    procs = {
        10: procstat.ProcSample("claude", 0, 1, ppid=1),
        11: procstat.ProcSample("bash", 0, 1, ppid=10),
        12: procstat.ProcSample("python", 0, 1, ppid=11),
        13: procstat.ProcSample("sleep", 0, 1, ppid=12),
        20: procstat.ProcSample("other", 0, 1, ppid=1),
        21: procstat.ProcSample("child", 0, 1, ppid=20),
    }

    assert sorted(procstat.descendants(procs, 10)) == [11, 12, 13]
    assert procstat.descendants(procs, 13) == []


def test_descendants_survives_a_ppid_cycle():
    procs = {
        1: procstat.ProcSample("a", 0, 1, ppid=2),
        2: procstat.ProcSample("b", 0, 1, ppid=1),
    }

    assert procstat.descendants(procs, 1) == [2]


def test_read_cmdline_splits_on_nul(tmp_path):
    d = tmp_path / "proc" / "42"
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"jailbee\0inbox\0follow\0")

    assert procstat.read_cmdline(42, proc_root=tmp_path / "proc") == ("jailbee", "inbox", "follow")


def test_read_cmdline_of_a_kernel_thread_is_empty_and_a_gone_pid_none(tmp_path):
    d = tmp_path / "proc" / "42"
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"")

    assert procstat.read_cmdline(42, proc_root=tmp_path / "proc") == ()
    assert procstat.read_cmdline(43, proc_root=tmp_path / "proc") is None


def test_read_cmdline_survives_non_utf8_bytes(tmp_path):
    d = tmp_path / "proc" / "42"
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"x\xff\0y\0")

    assert procstat.read_cmdline(42, proc_root=tmp_path / "proc") == ("x�", "y")


def test_sampler_cmdline_reads_its_own_proc_root(tmp_path):
    d = tmp_path / "proc" / "42"
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"sleep\x00600\x00")

    assert make_sampler(tmp_path, [0.0]).cmdline(42) == ("sleep", "600")
