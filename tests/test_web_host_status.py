"""The web host bar's figures: the terminal bar's segments, classified server-side."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from jailbee.dashboard.system import PoolStatus, SystemStatus
from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus
from jailbee.web.view import host_status

GIB = 1024**3


def _memory(free_ratio: float, *, swap_total: int = 0, swap_free: int = 0) -> MemoryStatus:
    total = 100 * GIB
    return MemoryStatus(
        total=total,
        available=round(total * free_ratio),
        cache=0,
        swap_total=swap_total,
        swap_free=swap_free,
    )


def _disk(free_ratio: float) -> DiskStatus:
    total = 100 * GIB
    return DiskStatus(total=total, available=round(total * free_ratio))


def _levels(status: SystemStatus) -> dict[str, str]:
    host = host_status(status)
    assert host is not None
    return {s.kind: s.level for s in host.segments}


@pytest.mark.parametrize(
    ("free", "expected"),
    [(0.16, "ok"), (0.15, "ok"), (0.14, "warn"), (0.05, "warn"), (0.04, "crit")],
)
def test_memory_level_at_the_boundaries(free: float, expected: str) -> None:
    status = SystemStatus(memory=_memory(free), pools=(), root=None)
    assert _levels(status)["mem"] == expected


@pytest.mark.parametrize(
    ("free", "expected"),
    [(0.15, "ok"), (0.14, "warn"), (0.05, "warn"), (0.04, "crit")],
)
def test_swap_level_at_the_boundaries(free: float, expected: str) -> None:
    mem = _memory(0.9, swap_total=100 * GIB, swap_free=round(100 * GIB * free))
    assert _levels(SystemStatus(memory=mem, pools=(), root=None))["swap"] == expected


@pytest.mark.parametrize(
    ("load1", "expected"),
    [(2.7, "ok"), (2.8, "warn"), (3.9, "warn"), (4.0, "crit")],
)
def test_load_level_per_cpu_at_the_boundaries(load1: float, expected: str) -> None:
    status = SystemStatus(memory=None, pools=(), root=None, load=LoadStatus(load1, 4))
    assert _levels(status)["load"] == expected


@pytest.mark.parametrize(
    ("free", "expected"),
    [(0.15, "ok"), (0.14, "warn"), (0.05, "warn"), (0.04, "crit")],
)
def test_disk_and_pool_levels_at_the_boundaries(free: float, expected: str) -> None:
    status = SystemStatus(
        memory=None,
        pools=(PoolStatus("default", _disk(free)),),
        root=_disk(free),
    )
    assert _levels(status) == {"pool": expected, "root": expected}


def test_no_swap_means_no_swap_segment() -> None:
    status = SystemStatus(memory=_memory(0.5), pools=(), root=None)
    host = host_status(status)
    assert host is not None
    assert [s.kind for s in host.segments] == ["mem"]


def test_segments_follow_the_terminal_order_with_text_and_short_forms() -> None:
    status = SystemStatus(
        memory=_memory(0.5, swap_total=10 * GIB, swap_free=10 * GIB),
        pools=(PoolStatus("a", _disk(0.5)), PoolStatus("b", _disk(0.5))),
        root=_disk(0.75),
        load=LoadStatus(1.5, 8),
    )
    host = host_status(status)
    assert host is not None
    assert [(s.kind, s.label) for s in host.segments] == [
        ("mem", "Mem"),
        ("swap", "Swap"),
        ("load", "Load"),
        ("pool", "a"),
        ("pool", "b"),
        ("root", "/"),
    ]
    mem, _, load, _, _, root = host.segments
    assert (mem.short, mem.fraction, mem.text) == ("50%", 0.5, "50.0G/100.0G")
    assert (load.short, load.text, load.fraction) == ("1.50", "1.50 / 8 CPU", None)
    assert (root.short, root.fraction) == ("25%", 0.25)


def test_unreadable_host_has_no_bar() -> None:
    assert host_status(None) is None
    assert host_status(SystemStatus(memory=None, pools=(), root=None)) is None


def test_a_pool_named_like_a_memory_segment_is_still_a_pool() -> None:
    status = SystemStatus(
        memory=None,
        pools=(PoolStatus("Swap", _disk(0.5)), PoolStatus("Mem", _disk(0.5))),
        root=None,
    )
    host = host_status(status)
    assert host is not None
    assert [(s.kind, s.label) for s in host.segments] == [("pool", "Swap"), ("pool", "Mem")]


def test_a_scoped_session_sees_only_its_visible_containers_pools() -> None:
    from dataclasses import replace

    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.web.view import front_page_view
    from tests.web_fakes import START, container, repo_group, snapshot_of

    snap = replace(
        snapshot_of(
            repo_group("alpha", container("alpha-1", root_pool="fast")),
            repo_group("secret", container("secret-box", repo="secret", root_pool="vault")),
        ),
        system=SystemStatus(
            memory=_memory(0.5),
            pools=(PoolStatus("fast", _disk(0.5)), PoolStatus("vault", _disk(0.01))),
            root=_disk(0.5),
            load=LoadStatus(1.0, 4),
        ),
    )

    def segments(excluded: frozenset[str]) -> list[tuple[str, str, str]]:
        host = front_page_view(snap, RemoteRepoScope(excluded), START).host
        assert host is not None
        return [(s.kind, s.label, s.level) for s in host.segments]

    assert ("pool", "vault", "crit") in segments(frozenset())
    scoped = segments(frozenset({"secret"}))
    # Host-level figures stay; only the excluded repository's (crit) pool goes,
    # and the one pool left is labelled the terminal's way.
    assert [s for s in scoped if s[0] == "pool"] == [("pool", "Pool", "ok")]
    assert {"mem", "load", "root"} <= {kind for kind, _, _ in scoped}
