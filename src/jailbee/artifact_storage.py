"""Descriptor-relative artifact storage, also run by the container read transport.

Keep this module standalone: the web reader sends its source to isolated Python.
"""

from __future__ import annotations

import errno
import os
import stat
import time
from contextlib import contextmanager, suppress
from hashlib import sha256
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def open_tree(directory: str, *, root: int | None = None) -> Iterator[int]:
    fd = os.open("/", _DIR_FLAGS) if root is None else os.dup(root)
    try:
        for part in directory.split("/"):
            if not part:
                continue
            if part in (".", ".."):
                raise OSError(errno.EINVAL, "Invalid directory component")
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


class NotRegularFileError(OSError):
    """The preview source or revision is not a regular file."""


@contextmanager
def open_regular(root: int, relative: str) -> Iterator[int]:
    parent, leaf = os.path.split(relative)
    if relative.startswith("/") or leaf in ("", ".", ".."):
        raise OSError(errno.EINVAL, "Invalid file path")
    with open_tree(parent, root=root) as directory:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(leaf, flags, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise NotRegularFileError("Expected a regular file")
            yield fd
        finally:
            os.close(fd)


def read_regular(root: int, relative: str, limit: int) -> bytes:
    with open_regular(root, relative) as fd, os.fdopen(fd, "rb", closefd=False) as stream:
        return stream.read(limit + 1)


def revision_name(entry: str) -> str:
    return ".jailbee-artifact-" + sha256(entry.encode()).hexdigest()


def replace_revision(directory: int, entry: str, build: Callable[[], bytes]) -> None:
    import fcntl

    name = revision_name(entry)
    staging = name + ".tmp"
    # Stable per-entry lock files are retained so waiting writers share one inode.
    lock_fd = os.open(
        name + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory
    )
    try:
        if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
            raise NotRegularFileError("Expected a regular lock file")
        deadline = time.monotonic() + 1.0
        while True:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(0.05, remaining))
        # A single staging name per entry bounds leftovers after a killed update.
        with suppress(FileNotFoundError):
            os.unlink(staging, dir_fd=directory)
        data = build()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(staging, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staging, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(staging, dir_fd=directory)
    finally:
        os.close(lock_fd)
