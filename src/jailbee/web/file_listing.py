"""Bounded one-level directory listings from a container."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, TypedDict

from jailbee.incus import IncusError
from jailbee.web.files import FileError

if TYPE_CHECKING:
    from jailbee.config.models_remote import RemoteWebFilesConfig
    from jailbee.incus import Incus


class ListingEntry(TypedDict):
    name: str
    type: str
    size: int
    mtime: float
    symlink_target: str | None
    navigable: bool


class Listing(TypedDict):
    entries: list[ListingEntry]
    total: int
    truncated: bool


_LISTING = r"""
import heapq, os, stat, sys
path, limit, hidden = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "1"
try:
    total = 0
    def records():
        global total
        with os.scandir(path) as scan:
            for entry in scan:
                if not hidden and entry.name.startswith('.'):
                    continue
                total += 1
                target = ''
                try:
                    target = os.readlink(entry.path) if entry.is_symlink() else ''
                    info = entry.stat(follow_symlinks=True)
                    kind = ('directory' if stat.S_ISDIR(info.st_mode) else
                            'file' if stat.S_ISREG(info.st_mode) else 'other')
                    yield (kind, entry.name, str(info.st_size), str(info.st_mtime), target)
                except OSError:
                    yield ('other', entry.name, '0', '0', target)
    # nsmallest consumes the scan but retains only limit records in its heap.
    entries = heapq.nsmallest(limit, records(), key=lambda row: (row[0] != 'directory', row[1]))
    out = sys.stdout.buffer
    def field(value):
        out.write(value.encode('utf-8', 'backslashreplace') + b'\0')
    field('ok')
    field(str(total))
    def safe(value):
        result = []
        for c in value:
            if 0xdc80 <= ord(c) <= 0xdcff:
                result.append('\\x%02x' % (ord(c) - 0xdc00))
            elif not c.isprintable():
                result.append(c.encode('unicode_escape').decode('ascii'))
            else:
                result.append(c)
        return ''.join(result)
    for kind, name, size, mtime, target in entries:
        entry_path = os.path.join(path, name)
        navigable = (all(c.isprintable() and not 0xdc80 <= ord(c) <= 0xdcff for c in name)
                     and len(os.fsencode(entry_path)) <= 4096
                     and (kind != 'file' or os.access(entry_path, os.R_OK, effective_ids=True)))
        for value in (kind, safe(name), size, mtime, safe(target), '1' if navigable else '0'):
            field(value)
except FileNotFoundError:
    sys.stdout.buffer.write(b'not_found\0')
except PermissionError:
    sys.stdout.buffer.write(b'permission_denied\0')
except OSError:
    sys.stdout.buffer.write(b'read_error\0')
# directory listing"""


def list_directory(
    incus: Incus,
    container: str,
    path: str,
    *,
    uid: int,
    gid: int,
    limits: RemoteWebFilesConfig,
    show_hidden: bool = False,
) -> Listing:
    """Return a strictly parsed, bounded directory listing."""
    if uid <= 0 or gid < 0:
        raise FileError("configuration_error")
    limit = limits.max_dir_entries
    # Linux names and symlink targets are bounded; allow UTF-8 escape expansion.
    cap = 128 + limit * 20000
    try:
        data = incus.exec_capped_bytes(
            container,
            ["python3", "-I", "-c", _LISTING, path, str(limit), "1" if show_hidden else "0"],
            uid=uid,
            gid=gid,
            init_groups=True,
            max_bytes=cap,
            timeout=10,
        )
    except IncusError as exc:
        raise FileError("read_error") from exc
    if len(data) > cap:
        raise FileError("invalid_output")
    try:
        fields = data.decode("utf-8", "strict").split("\0")
        if fields in (["not_found", ""], ["permission_denied", ""], ["read_error", ""]):
            raise FileError(
                fields[0], {"not_found": 404, "permission_denied": 403}.get(fields[0], 502)
            )
        if len(fields) < 3 or fields[0] != "ok" or fields[-1] or (len(fields) - 3) % 6:
            raise ValueError("listing shape")
        total = int(fields[1])
        count = (len(fields) - 3) // 6
        if total < 0 or count != min(total, limit):
            raise ValueError("listing count")
        entries: list[ListingEntry] = []
        for i in range(count):
            kind, name, size_text, mtime_text, target, navigable = fields[2 + i * 6 : 8 + i * 6]
            size, mtime = int(size_text), float(mtime_text)
            if (
                kind not in ("file", "directory", "other")
                or not name
                or "/" in name
                or name in (".", "..")
                or size < 0
                or not math.isfinite(mtime)
                or navigable not in ("0", "1")
                or not name.isprintable()
            ):
                raise ValueError("listing entry")
            if not show_hidden and name.startswith("."):
                # A truncated, inconsistent response cannot yield an accurate visible total.
                if total > count:
                    raise ValueError("unexpected hidden entry in truncated listing")
                total -= 1
                continue
            entries.append(
                {
                    "name": name,
                    "type": kind,
                    "size": size,
                    "mtime": mtime,
                    "symlink_target": target or None,
                    "navigable": navigable == "1",
                }
            )
        entries.sort(key=lambda entry: (entry["type"] != "directory", entry["name"]))
        return {"entries": entries, "total": total, "truncated": total > count}
    except (UnicodeError, ValueError, OverflowError) as exc:
        raise FileError("invalid_output") from exc
