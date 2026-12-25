"""Host memory, load, storage pool and root filesystem status for the dashboards.

`SystemReader` is held by the gatherer. Memory, load and the root filesystem are
cheap local reads, taken on every call. Pool usage costs Incus calls, so it
is re-read at most once per ``interval`` (or when the set of pools in use
changes) and the last good reading is carried forward in between and when
Incus fails. Nothing here raises out of `read`.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml

from jailbee.sysstat import (
    PROC_ROOT,
    DiskStatus,
    LoadStatus,
    MemoryStatus,
    read_disk,
    read_load,
    read_memory,
    same_filesystem,
)

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.incus import Incus

log = logging.getLogger(__name__)

WARN_FREE = 0.15
CRIT_FREE = 0.05
WARN_LOAD = 0.7
CRIT_LOAD = 1.0


def load_level(load: LoadStatus) -> Literal["ok", "warn", "crit"]:
    """Severity of the one-minute load per CPU."""
    if load.per_cpu >= CRIT_LOAD:
        return "crit"
    if load.per_cpu >= WARN_LOAD:
        return "warn"
    return "ok"


def level(free_ratio: float) -> Literal["ok", "warn", "crit"]:
    """Severity of a free-space ratio; the boundaries themselves are not yet worse."""
    if free_ratio < CRIT_FREE:
        return "crit"
    if free_ratio < WARN_FREE:
        return "warn"
    return "ok"


@dataclass(frozen=True)
class PoolStatus:
    name: str
    disk: DiskStatus


@dataclass(frozen=True)
class SystemStatus:
    memory: MemoryStatus | None
    pools: tuple[PoolStatus, ...]
    # None when unreadable or when it shares a filesystem with a pool.
    root: DiskStatus | None
    load: LoadStatus | None = None


def pool_names(groups: Sequence[RepoGroup]) -> tuple[str, ...]:
    """Sorted distinct root pools of every container in `groups`."""
    return tuple(
        sorted({c.root_pool for g in groups for c in g.containers if c.root_pool is not None})
    )


class SystemReader:
    def __init__(
        self,
        *,
        interval: float,
        clock: Callable[[], float] = time.monotonic,
        proc_root: Path = Path(PROC_ROOT),
        root: Path = Path("/"),
    ) -> None:
        self._interval = interval
        self._clock = clock
        self._proc_root = proc_root
        self._root = root
        self._pools: tuple[PoolStatus, ...] = ()
        self._sources: tuple[str, ...] = ()
        self._names: tuple[str, ...] | None = None
        self._last: float | None = None
        self._default_pool: str | None = None
        self._history_cursor = 0
        self._history_inventory: dict[str, dict[str, Any]] | None = None

    def read(self, incus: Incus, pool_names: Sequence[str]) -> SystemStatus:
        names = tuple(sorted(set(pool_names)))
        now = self._clock()
        due = self._last is None or now - self._last >= self._interval or names != self._names
        if due:
            self._last = now
            self._names = names
            try:
                self._refresh(incus, names)
            except Exception as exc:
                log.debug("storage pool read failed: %s", exc)
        return SystemStatus(
            memory=read_memory(proc_root=self._proc_root),
            pools=self._pools,
            root=self._root_status(),
            load=read_load(proc_root=self._proc_root),
        )

    def read_history_disks(
        self, incus: Incus | None, names: Sequence[str]
    ) -> tuple[tuple[PoolStatus, ...], DiskStatus | None]:
        """Read fresh pools independently, retaining known sources for root deduplication."""
        pools: list[PoolStatus] = []
        self._sources = ()
        if incus is not None:
            # Bound each subprocess separately as well as the entire disk sample.
            deadline = time.monotonic() + 10.0

            def bounded() -> Incus:
                return incus.with_deadline(min(deadline, time.monotonic() + 1.0))

            try:
                wanted = tuple(sorted(set(names)))
                if not wanted:
                    try:
                        wanted = self._resolve_default_pool(bounded())
                    except Exception:
                        if self._default_pool is None:
                            raise
                        wanted = (self._default_pool,)
                listed: dict[str, dict[str, Any]] | None
                try:
                    listed = {str(p.get("name")): p for p in bounded().list_storage_pools()}
                    self._history_inventory = listed
                except Exception as exc:
                    log.debug("storage pool list failed: %s", exc)
                    listed = None
                # Resource errors do not reliably distinguish missing pools from outages;
                # retain cached sources for deduplication until a fresh inventory arrives.
                inventory = listed if listed is not None else (self._history_inventory or {})
                sources = [
                    source
                    for name in wanted
                    if isinstance(
                        source := ((inventory.get(name) or {}).get("config") or {}).get("source"),
                        str,
                    )
                ]
                self._sources = tuple(sources)
                eligible = tuple(name for name in wanted if listed is None or name in listed)
                start = self._history_cursor % len(eligible) if eligible else 0
                ordered = eligible[start:] + eligible[:start]
                attempted = 0
                for name in ordered:
                    if time.monotonic() >= deadline:
                        break
                    attempted += 1
                    try:
                        space = bounded().storage_pool_resources(name).get("space") or {}
                        total, used = space.get("total"), space.get("used")
                        if isinstance(total, int) and isinstance(used, int):
                            pools.append(
                                PoolStatus(name, DiskStatus(total=total, available=total - used))
                            )
                    except Exception as exc:
                        log.debug("storage pool %s read failed: %s", name, exc)
                self._history_cursor = start + attempted
            except Exception as exc:
                log.debug("storage pool list failed: %s", exc)
        return tuple(sorted(pools, key=lambda pool: pool.name)), self._root_status()

    def _refresh(self, incus: Incus, names: tuple[str, ...]) -> None:
        if names:
            wanted = names
        else:
            previous = self._default_pool
            try:
                wanted = self._resolve_default_pool(incus.with_deadline(time.monotonic() + 1.0))
            except Exception:
                if previous is None:
                    raise
                wanted = (previous,)
            if self._default_pool != previous or not wanted:
                self._pools = ()
                self._sources = ()
            if not wanted:
                return
        listed = {str(p.get("name")): p for p in incus.list_storage_pools()}
        if not names and wanted[0] not in listed:
            self._pools = ()
            self._sources = ()
            return
        pools: list[PoolStatus] = []
        sources: list[str] = []
        for name in wanted:
            space = incus.storage_pool_resources(name).get("space") or {}
            total, used = space.get("total"), space.get("used")
            if not isinstance(total, int) or not isinstance(used, int):
                raise ValueError(f"pool {name!r} reported no usable space")
            pools.append(
                PoolStatus(name=name, disk=DiskStatus(total=total, available=total - used))
            )
            source = ((listed.get(name) or {}).get("config") or {}).get("source")
            if isinstance(source, str):
                sources.append(source)
        self._pools = tuple(pools)
        self._sources = tuple(sources)

    def _resolve_default_pool(self, incus: Incus) -> tuple[str, ...]:
        profile: Any = yaml.safe_load(incus.profile_show("default")) or {}
        pool = ((profile.get("devices") or {}).get("root") or {}).get("pool")
        self._default_pool = pool if isinstance(pool, str) and pool else None
        return (self._default_pool,) if self._default_pool else ()

    def _root_status(self) -> DiskStatus | None:
        for source in self._sources:
            path = Path(source)
            if not path.is_absolute():
                continue  # a block device name or a zfs dataset is never the root's filesystem
            probe = _probe_path(path)
            if probe is not None and same_filesystem(probe, self._root):
                return None
        return read_disk(self._root)


def _probe_path(path: Path) -> Path | None:
    """`path`, or its nearest ancestor that can be stat'ed when `path` itself cannot.

    Incus keeps loop images in a root-only directory the unprivileged state
    service cannot enter; the directory above it decides the device just as
    well. None when `path` is missing or nothing above it can be stat'ed.
    """
    probe = path
    while True:
        try:
            os.stat(probe)
            return probe
        except PermissionError:
            if probe.parent == probe:
                return None
            probe = probe.parent
        except OSError:
            return None
