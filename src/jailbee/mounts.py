"""Optional bind mounts (e.g. ``~/.aws``) added/removed on demand."""

from __future__ import annotations

import fcntl
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from jailbee.config import Config
from jailbee.db import state_dir
from jailbee.incus import Incus, IncusError

if TYPE_CHECKING:
    from jailbee.remote_ssh.mount_policy import MountGrant

DEVICE_NAME_PREFIX = "optional-"
MOUNT_UNTIL_PREFIX = "user.jailbee.mount_until."

type MountMode = Literal["ro", "rw"]


@contextmanager
def mount_lock() -> Iterator[None]:
    """Serialize JailBee optional-mount transactions across host processes."""
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "optional-mounts.lock").open("a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def until_key(kind: str) -> str:
    """The instance label holding ``kind``'s auto-unmount deadline."""
    return f"{MOUNT_UNTIL_PREFIX}{kind}"


def mount_until(config: Mapping[str, object]) -> dict[str, datetime]:
    """Deadlines by kind from an instance's config; malformed labels are skipped."""
    out: dict[str, datetime] = {}
    for key, raw in config.items():
        if not key.startswith(MOUNT_UNTIL_PREFIX) or not isinstance(raw, str) or not raw:
            continue
        try:
            deadline = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if deadline.tzinfo is None or deadline.utcoffset() is None:
            continue
        out[key.removeprefix(MOUNT_UNTIL_PREFIX)] = deadline
    return out


def unreadable_deadlines(config: Mapping[str, object]) -> tuple[str, ...]:
    """The kinds whose deadline label is set but unusable: they may expire, nobody knows when."""
    known = mount_until(config)
    return tuple(
        sorted(
            kind
            for key, raw in config.items()
            if key.startswith(MOUNT_UNTIL_PREFIX)
            and raw
            and (kind := key.removeprefix(MOUNT_UNTIL_PREFIX)) not in known
        )
    )


@dataclass(frozen=True)
class PermanentMount:
    """A host mount the container always has. Carries no host path and no device
    name: JailBee derives `host-*` device names from the host path."""

    path: str
    """Where it appears in the container."""
    label: str
    mode: MountMode | None


_REPOSITORY_DEVICES = {
    "host-source": "Repository source",
    "host-repo-rw": "Repository checkout",
    "jailbee-metadata": "JailBee metadata",
}
_NOT_HOST_SOURCES = ("tmpfs:", "tmpfs-overlay:", "agent:", "cloud-init:")


def mount_mode(device: object) -> MountMode | None:
    """Whether the disk ``device`` is read-only, from its own ``readonly``; None when unreadable.

    Incus mounts a disk read-write unless the key is set, and reads the key as a boolean.
    """
    if not isinstance(device, dict) or device.get("type") != "disk":
        return None
    raw = str(device.get("readonly") or "false").lower()
    if raw in {"true", "1", "yes", "on"}:
        return "ro"
    return "rw" if raw in {"false", "0", "no", "off"} else None


def mount_modes(devices: Mapping[str, object]) -> dict[str, MountMode]:
    """Each attached optional kind's mode; a kind whose device is unreadable is absent."""
    return {
        name.removeprefix(DEVICE_NAME_PREFIX): mode
        for name, device in sorted(devices.items())
        if name.startswith(DEVICE_NAME_PREFIX) and (mode := mount_mode(device)) is not None
    }


def permanent_mounts(devices: Mapping[str, object]) -> tuple[PermanentMount, ...]:
    """The host disks among a container's expanded devices that no optional mount put there."""
    found = []
    for name, device in devices.items():
        if name.startswith(DEVICE_NAME_PREFIX) or not isinstance(device, dict):
            continue
        path, source = device.get("path"), str(device.get("source") or "")
        if (
            device.get("type") != "disk"
            or not isinstance(path, str)
            or path == "/"
            or source.startswith(_NOT_HOST_SOURCES)
        ):
            continue
        label = _REPOSITORY_DEVICES.get(name) or (
            "Shared storage" if device.get("pool") else "Host mount"
        )
        found.append(PermanentMount(path, label, mount_mode(device)))
    return tuple(sorted(found, key=lambda mount: mount.path))


def is_attached(incus: Incus, container: str, kind: str) -> bool:
    """True when the container already carries ``kind``'s device."""
    return incus.config_device_get(container, f"{DEVICE_NAME_PREFIX}{kind}", "source") is not None


def add_optional_mount(
    cfg: Config, incus: Incus, container: str, kind: str, grant: MountGrant | None = None
) -> None:
    """Add an optional bind mount to the container.

    ``grant`` (a restricted remote session's, `remote_ssh.mount_policy`)
    replaces the configured host path and readonly flag.
    """
    if kind not in cfg.optional_mounts:
        raise ValueError(f"Unknown optional mount '{kind}'. Available: {list(cfg.optional_mounts)}")
    mount = cfg.optional_mounts[kind]
    source = str(mount.host) if grant is None else str(grant.source)
    readonly = mount.readonly if grant is None else grant.readonly
    props: dict[str, str] = {"source": source, "path": mount.container}
    if readonly:
        props["readonly"] = "true"
    incus.config_device_add(container, f"{DEVICE_NAME_PREFIX}{kind}", "disk", props)


def remove_optional_mount(cfg: Config, incus: Incus, container: str, kind: str) -> None:
    """Remove an optional bind mount from the container."""
    if kind not in cfg.optional_mounts:
        raise ValueError(f"Unknown optional mount '{kind}'")
    with mount_lock():
        incus.config_device_remove(container, f"{DEVICE_NAME_PREFIX}{kind}")
        incus.config_unset_checked(container, until_key(kind))


def attach(
    cfg: Config,
    incus: Incus,
    container: str,
    kind: str,
    until: datetime | None,
    grant: MountGrant | None = None,
) -> bool:
    """Attach ``kind`` if needed and set or clear its deadline label.

    Returns True when the device was added, or False when it was already
    attached and only its deadline changed.
    """
    if kind not in cfg.optional_mounts:
        raise ValueError(f"Unknown optional mount '{kind}'. Available: {list(cfg.optional_mounts)}")
    with mount_lock():
        added = not is_attached(incus, container, kind)
        if added:
            add_optional_mount(cfg, incus, container, kind, grant)
        try:
            if until is None:
                incus.config_unset_checked(container, until_key(kind))
            else:
                incus.config_set(container, until_key(kind), until.isoformat())
        except Exception as error:
            if added:
                try:
                    incus.config_device_remove(container, f"{DEVICE_NAME_PREFIX}{kind}")
                except Exception as rollback_error:
                    raise IncusError(
                        f"Mount deadline failed: {error}; rollback failed for "
                        f"{container}/{kind}: {rollback_error}"
                    ) from error
            raise
        return added


def attached_kinds(devices: Mapping[str, object]) -> tuple[str, ...]:
    """The optional-mount kinds among a container's devices."""
    return tuple(
        sorted(
            device.removeprefix(DEVICE_NAME_PREFIX)
            for device in devices
            if device.startswith(DEVICE_NAME_PREFIX)
        )
    )
