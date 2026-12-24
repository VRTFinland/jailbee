"""Host-visible per-instance notification spools and bounded, untrusted reads."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from jailbee.notify import (
    BODY_LIMIT,
    CONTAINER_SPOOL,
    MAX_ENTRY_BYTES,
    TITLE_LIMIT,
    plain_text,
    queue_notify,
)
from jailbee.state_service.notifications import source_key
from jailbee.state_service.protocol import Snapshot, UserNotification

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.incus import Incus
    from jailbee.lifecycle import ContainerInfo

log = logging.getLogger(__name__)
DEVICE = "notification-spool"
MAX_ENTRIES = 100
"""Entries read (opened and parsed) per container per gather."""
SCAN_LIMIT = 1000
"""Directory entries looked at, and filesystem objects removed, per container per gather."""
TEMP_GRACE_SECONDS = 60.0
"""A writer's ``.<name>.tmp`` younger than this may still be renamed into place."""
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def spool_root() -> Path:
    from jailbee.db import state_dir

    return state_dir() / "notification-spool"


def instance_directory(root: Path, identity: str) -> Path:
    if not _ID.fullmatch(identity):
        raise ValueError("invalid notification spool instance identity")
    return root / identity


def host_spool_root(root: Path) -> Path:
    """Where the host queues its own notices, beside the spools that containers can write to."""
    return root.with_name(root.name + "-host")


def queue_host_notice(identity: str, title: str, body: str, name: str | None = None) -> None:
    """Queue a notice of the host's own about an instance.

    No container can write there, so the notice needs no rate limit, and an agent's own
    `jailbee notify` calls never fold it away. One queued again under the same ``name`` is
    the same notice, also after it was read.
    """
    if name is not None and not _ID.fullmatch(name):
        raise ValueError("invalid notice name")
    directory = instance_directory(host_spool_root(spool_root()), identity)
    directory.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.mkdir(exist_ok=True, mode=0o700)
    queue_notify(title, body, spool=directory, name=name)


def ensure_mount(incus: Incus, name: str, *, root: Path | None = None) -> Path | None:
    """Reconcile the writable mount of this instance only, including copied devices."""
    identity = incus.config_get(name, "volatile.uuid")
    if not isinstance(identity, str) or not identity:
        return None
    directory = instance_directory(spool_root() if root is None else root, identity)
    directory.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.mkdir(exist_ok=True, mode=0o700)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    props = {"source": str(directory), "path": str(CONTAINER_SPOOL)}
    if all(
        incus.config_device_get(name, DEVICE, key) == value for key, value in props.items()
    ) and incus.config_device_get(name, DEVICE, "readonly") in (None, "", "false"):
        return directory
    incus.config_device_remove(name, DEVICE, missing_ok=True)
    incus.config_device_add(name, DEVICE, "disk", props)
    return directory


def cleanup_spool(identity: str) -> None:
    """Delete only the destroyed instance; fd-safe rmtree never follows symlinks."""
    root = spool_root()
    for directory in (
        instance_directory(root, identity),
        instance_directory(host_spool_root(root), identity),
    ):
        if directory.is_symlink():
            directory.unlink()
        elif directory.exists():
            shutil.rmtree(directory)


FOLD_UPDATE_SECONDS = 60.0
"""A container's "+N more" notice changes (and so re-notifies) at most this often."""
FOLD_QUIET_SECONDS = 3600.0
"""A fold with no excess for this long is finished; later excess starts a new one."""


@dataclass
class _Rate:
    accepted: deque[float] = field(default_factory=deque)
    folded: int = 0
    shown: int = 0
    shown_at: float | None = None
    last_excess: float = 0.0
    fold: UserNotification | None = None


class SpoolReader:
    """Read at most 100 small files per container per gather, never following links.

    A verified hook entry (its session belongs to the container) skips the
    notice rate limit so a waiting notice can still be refined right after an
    agent message; the producer only ever refines with it, never publishes it
    as a notice of its own. Hook refinements have their own limit with the
    same 10 s / 20 per hour shape, and excess wording is dropped rather than
    folded, since it can never be a notice. An unverified hook becomes an
    ordinary message and is limited like one.
    """

    def __init__(
        self, *, root: Path | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._root = root
        self._clock = clock
        self._rates: dict[str, _Rate] = {}
        self._hook_rates: dict[str, _Rate] = {}

    def read(self, snapshot: Snapshot) -> list[UserNotification]:
        root = spool_root() if self._root is None else self._root
        out: list[UserNotification] = []
        live: set[str] = set()
        for group in snapshot.groups:
            for container in group.containers:
                identity = container.uuid
                if not identity or identity in live:
                    continue
                live.add(identity)
                out.extend(self._host_notices(root, snapshot, group, container))
                sessions = {
                    session.session_id: summary.agent
                    for summary in container.agent_status
                    for session in summary.sessions
                    if session.session_id
                }
                try:
                    directory = instance_directory(root, identity)
                    records = self._read_directory(directory)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):
                    log.warning("notification spool directory rejected for %s", container.name)
                    continue
                for record in records:
                    session = record["session"]
                    owned = isinstance(session, str) and session in sessions
                    source = record["source"]
                    hook = source == "hook" and owned
                    refinement = hook and record["hook_kind"] != "push_notification"
                    entry = UserNotification(
                        key=source_key("agent", identity, uuid.uuid4().hex),
                        type="agent",
                        container=container.name,
                        session=session if owned else None,
                        title=f"{container.name}: {record['title']}",
                        body=record["body"],
                        created_at=snapshot.gathered_at,
                        prefix=group.prefix,
                        repo_root=str(group.repo_root) if group.repo_root else None,
                        agent=sessions.get(session) if owned and session is not None else None,
                        source=f"hook:{record['hook_kind'] or 'notification'}"
                        if refinement
                        else "notify",
                    )
                    if refinement:
                        if self._admit(self._hook_rates.setdefault(identity, _Rate())):
                            out.append(entry)
                    elif (limited := self._limit(identity, entry)) is not None:
                        out.append(limited)
                # A count held back by the update interval goes out once it is due.
                rate = self._rates.get(identity)
                if rate is not None and (due := self._fold_due(rate)) is not None:
                    out.append(due)
        self._rates = {key: rate for key, rate in self._rates.items() if key in live}
        self._hook_rates = {key: rate for key, rate in self._hook_rates.items() if key in live}
        # Multiple excess files in this pass update the same folded notice once.
        return list({entry.key: entry for entry in out}.values())

    def _host_notices(
        self, root: Path, snapshot: Snapshot, group: RepoGroup, container: ContainerInfo
    ) -> list[UserNotification]:
        """What `queue_host_notice` left for this container: every one, whatever the rate."""
        assert container.uuid is not None
        try:
            directory = instance_directory(host_spool_root(root), container.uuid)
            records = self._read_directory(directory)
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.warning("host notices could not be read for %s", container.name)
            return []
        return [
            UserNotification(
                key=source_key("agent", container.uuid, record["name"] or uuid.uuid4().hex),
                type="agent",
                container=container.name,
                session=None,
                title=f"{container.name}: {record['title']}",
                body=record["body"],
                created_at=snapshot.gathered_at,
                prefix=group.prefix,
                repo_root=str(group.repo_root) if group.repo_root else None,
                source="notify",
            )
            for record in records
        ]

    def _admit(self, rate: _Rate) -> bool:
        """At most one per 10 seconds and 20 per hour; records an admission."""
        now = self._clock()
        while rate.accepted and rate.accepted[0] <= now - 3600:
            rate.accepted.popleft()
        if len(rate.accepted) < 20 and (not rate.accepted or now - rate.accepted[-1] >= 10):
            rate.accepted.append(now)
            return True
        return False

    def _limit(self, identity: str, entry: UserNotification) -> UserNotification | None:
        """``entry`` if admitted; else it is counted into the container's one
        "+N more" notice, which is returned only when that notice is due to change."""
        rate = self._rates.setdefault(identity, _Rate())
        if self._admit(rate):
            return entry
        now = self._clock()
        if rate.fold is None or now - rate.last_excess >= FOLD_QUIET_SECONDS:
            rate.fold = replace(
                entry,
                key=source_key("agent-fold", identity, uuid.uuid4().hex),
                body=None,
                session=None,
                agent=None,
            )
            rate.folded = rate.shown = 0
            rate.shown_at = None
        rate.folded += 1
        rate.last_excess = now
        return self._fold_due(rate)

    def _fold_due(self, rate: _Rate) -> UserNotification | None:
        """The fold with its current count, at most once per ``FOLD_UPDATE_SECONDS``,
        so a runaway container cannot cause a delivery on every gather."""
        now = self._clock()
        if rate.fold is None or rate.folded == rate.shown:
            return None
        if rate.shown_at is not None and now - rate.shown_at < FOLD_UPDATE_SECONDS:
            return None
        rate.shown, rate.shown_at = rate.folded, now
        return replace(rate.fold, title=f"{rate.fold.container}: +{rate.folded} more")

    def _read_directory(self, directory: Path) -> list[dict[str, str | None]]:
        """Read up to ``MAX_ENTRIES`` entries and remove everything else looked at.

        Junk (dotfiles, non-JSON names, directories, FIFOs, symlinks) is
        removed without spending the read budget, so it never starves real
        entries; the scan and the removals share one bound, so a flood only
        takes a few gathers to drain. Only a writer's fresh temporary file is
        left alone.
        """
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        records: list[dict[str, str | None]] = []
        budget = [SCAN_LIMIT]
        read = 0
        try:
            with os.scandir(fd) as scan:
                # Bound enumeration too: never materialise a container-controlled listing.
                names = [entry.name for entry in islice(scan, SCAN_LIMIT)]
            for name in names:
                if not name.startswith(".") and name.endswith(".json"):
                    if read >= MAX_ENTRIES:
                        continue  # left for the next gather
                    read += 1
                    try:
                        record = self._read_entry(fd, name)
                        records.append({**record, "name": name.removesuffix(".json")})
                    except (OSError, ValueError, UnicodeError, RecursionError):
                        log.warning("malformed notification spool entry dropped")
                    finally:
                        # A file read is unlinked outside the budget: never read twice.
                        try:
                            os.unlink(name, dir_fd=fd)
                        except IsADirectoryError:
                            _remove(fd, name, budget)
                        except OSError:
                            pass
                elif not _writing(fd, name):
                    _remove(fd, name, budget)
        finally:
            os.close(fd)
        return records

    @staticmethod
    def _read_entry(directory_fd: int, name: str) -> dict[str, str | None]:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > MAX_ENTRY_BYTES
            ):
                raise ValueError("not a small regular notification file")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(MAX_ENTRY_BYTES + 1)
            if len(raw) > MAX_ENTRY_BYTES:
                raise ValueError("notification file exceeds size limit")
        finally:
            os.close(fd)
        entry = json.loads(raw)
        if not isinstance(entry, dict) or set(entry) - {
            "title",
            "body",
            "session",
            "source",
            "hook_kind",
        }:
            raise ValueError("invalid notification fields")
        # Over-long text is cut, as `jailbee notify` does; anything else invalid is dropped.
        title = plain_text(entry.get("title"), TITLE_LIMIT, required=True, truncate=True)
        body = entry.get("body")
        if body is not None:
            body = plain_text(body, BODY_LIMIT, truncate=True)
        session = entry.get("session")
        if session is not None:
            session = plain_text(session, 200, required=True)
        source = entry.get("source", "notify")
        if source not in ("notify", "hook"):
            raise ValueError("invalid notification source")
        kind = entry.get("hook_kind")
        if kind is not None:
            kind = plain_text(kind, 80, required=True)
        return {
            "title": title,
            "body": body,
            "session": session,
            "source": source,
            "hook_kind": kind,
        }


def _writing(directory_fd: int, name: str) -> bool:
    """True for a regular ``.<name>.tmp`` still young enough to be a write in progress."""
    if not (name.startswith(".") and name.endswith(".tmp")):
        return False
    try:
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime < TEMP_GRACE_SECONDS


def _remove(top_fd: int, name: str, budget: list[int], parent_fd: int | None = None) -> None:
    """Remove one entry of ``parent_fd`` (default: the spool) without following links.

    A directory is emptied one level only: its subdirectories are moved up to
    the spool under a junk name and removed on a later pass. No recursion, so
    a deep or wide hostile tree costs at most ``budget`` operations per gather.
    """
    parent = top_fd if parent_fd is None else parent_fd
    if budget[0] <= 0:
        return
    budget[0] -= 1
    try:
        os.unlink(name, dir_fd=parent)
        return
    except IsADirectoryError:
        pass
    except OSError:
        return
    try:
        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        return
    try:
        with os.scandir(child) as scan:
            inner = [
                (entry.name, entry.is_dir(follow_symlinks=False))
                for entry in islice(scan, max(budget[0], 0))
            ]
        for sub, is_dir in inner:
            if budget[0] <= 0:
                break
            if is_dir:
                budget[0] -= 1
                try:
                    os.rename(sub, f".junk-{uuid.uuid4().hex}", src_dir_fd=child, dst_dir_fd=top_fd)
                except OSError:
                    pass
            else:
                _remove(top_fd, sub, budget, child)
    finally:
        os.close(child)
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError:
        pass  # not yet empty: the next pass continues
