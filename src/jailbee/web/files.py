"""Bounded, unprivileged reads of untrusted container files."""

from __future__ import annotations

import math
from dataclasses import dataclass
from inspect import getsource
from pathlib import Path
from typing import TYPE_CHECKING

from jailbee import artifact_storage
from jailbee.artifact_preview import MAX_ASSETS
from jailbee.artifact_revision import MAX_REVISION_BYTES
from jailbee.config import load_repo_config
from jailbee.incus import Incus, IncusError
from jailbee.web.file_links import valid_path

if TYPE_CHECKING:
    from jailbee.config.models_remote import RemoteWebFilesConfig

PREVIEW_MIB = 50
"""Previews (a PDF, a sent attachment, one file of a commit) are read into memory
whole, so they stay below this however large a download may be."""


def preview_limit(limits: RemoteWebFilesConfig) -> int:
    """The most bytes any preview may read."""
    return min(limits.max_download_mib, PREVIEW_MIB) * 1048576


# Python's isolated mode avoids imports from a hostile cwd or PYTHONPATH.
_METADATA = r"""
import os, pwd, stat, sys
try:
    path = sys.argv[1]
    if path.startswith("~/"):
        path = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, path[2:])
    path = os.path.realpath(path, strict=True)
    info = os.stat(path)
    if stat.S_ISDIR(info.st_mode):
        print("ok", path, "directory", info.st_size, info.st_mtime, sep="\0", end="\0")
    elif not stat.S_ISREG(info.st_mode):
        print("unsupported_type", end="\0")
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        os.close(fd)
        print("ok", path, "file", info.st_size, info.st_mtime, sep="\0", end="\0")
except FileNotFoundError:
    print("not_found", end="\0")
except PermissionError:
    print("permission_denied", end="\0")
except OSError:
    print("read_error", end="\0")
# metadata"""

_CONTENT = r"""
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK)
if not stat.S_ISREG(os.fstat(fd).st_mode):
    sys.exit(1)
left = int(sys.argv[2])
while left:
    data = os.read(fd, min(left, 65536))
    if not data:
        break
    sys.stdout.buffer.write(data)
    left -= len(data)
os.close(fd)
"""


# Reuse the same descriptor traversal as publication; no container install dependency.
_ARTIFACT = (
    getsource(artifact_storage)
    + r"""
import sys
try:
    parent, leaf = os.path.split(sys.argv[1])
    with open_tree(parent) as directory, open_regular(directory, leaf) as fd:
        if sys.argv[2] in ('check', 'revision'):
            revision = sys.argv[2] == 'revision'
            if revision:
                # Read the entry and sidecar first so their loss is never hidden
                # by a temporary change to an asset. Do not transfer the bundle.
                limit, known = int(sys.argv[3]), sys.argv[4]
                with open_regular(directory, revision_name(leaf)) as rev:
                    digest = sha256()
                    left = limit + 1
                    while left and (block := os.read(rev, min(left, 65536))):
                        digest.update(block)
                        left -= len(block)
                if not left:
                    print('too_large', end='\0')
                    sys.exit()
                current = digest.hexdigest()
                if current == known:
                    try:
                        for relative in sys.argv[5:]:
                            with open_regular(directory, relative):
                                pass
                    except FileNotFoundError:
                        print('dependency_not_found', end='\0')
                        sys.exit()
                    except PermissionError:
                        print('dependency_permission_denied', end='\0')
                        sys.exit()
                # When the bundle changes, frame issue and delivery verify
                # its own dependency set, not the set from the previous bundle.
                sys.stdout.buffer.write(b'ok\0' + current.encode())
            else:
                for relative in sys.argv[3:]:
                    with open_regular(directory, relative):
                        pass
                sys.stdout.buffer.write(b'ok\0')
        else:
            # Require a readable live entry, but never mix its bytes into a revision.
            data = None
            if len(sys.argv) > 3:
                try:
                    data = read_regular(directory, revision_name(leaf), int(sys.argv[3]))
                except FileNotFoundError:
                    pass
            if data is None:
                with os.fdopen(fd, 'rb', closefd=False) as stream:
                    data = stream.read(int(sys.argv[2]) + 1)
                status = b'ok\0'
            else:
                status = b'rev\0'
            sys.stdout.buffer.write(status + data)
except FileNotFoundError:
    print('not_found', end='\0')
except PermissionError:
    print('permission_denied', end='\0')
except NotRegularFileError:
    print('unsupported_type', end='\0')
except OSError as exc:
    print('invalid_path' if exc.errno in (errno.ELOOP, errno.ENOTDIR) else 'read_error', end='\0')
# artifact"""
)


def read_artifact_bytes(
    incus: Incus, container: str, path: str, *, uid: int, gid: int, limit: int, timeout: int = 10
) -> bytes:
    """Read one bounded regular file through no-follow directory descriptors."""
    _, data = _read_artifact_bytes(
        incus, container, path, uid=uid, gid=gid, limit=limit, timeout=timeout
    )
    return data


def read_preview_entry(
    incus: Incus, container: str, path: str, *, uid: int, gid: int, limit: int
) -> tuple[bool, bytes]:
    """Read the current revision, or the live entry if it has not been published."""
    if path.startswith("~/"):
        raise FileError("preview_absolute_path_required", 422)
    if Path(path).suffix.lower() not in (".html", ".htm"):
        raise FileError("invalid_path", 422)
    return _read_artifact_bytes(incus, container, path, uid=uid, gid=gid, limit=limit, current=True)


def _read_artifact_bytes(
    incus: Incus,
    container: str,
    path: str,
    *,
    uid: int,
    gid: int,
    limit: int,
    timeout: int = 10,
    current: bool = False,
) -> tuple[bool, bytes]:
    args = [str(limit), str(MAX_REVISION_BYTES)] if current else [str(limit)]
    cap = MAX_REVISION_BYTES + 5 if current else limit + 4
    result = _artifact_command(
        incus, container, path, args, uid=uid, gid=gid, cap=cap, timeout=timeout
    )
    if current and result.startswith(b"rev\0"):
        if len(result) > MAX_REVISION_BYTES + 4:
            raise FileError("too_large", 413)
        return True, result[4:]
    if not result.startswith(b"ok\0"):
        raise FileError("read_error")
    content = result[3:]
    if len(content) > limit:
        raise FileError("too_large", 413)
    return False, content


def check_preview_sources(
    incus: Incus,
    container: str,
    path: str,
    dependencies: tuple[str, ...],
    *,
    uid: int,
    gid: int,
    timeout: int,
) -> None:
    """Check the live entry and compiler-selected paths without returning their bytes."""
    _validate_preview_dependencies(dependencies)
    result = _artifact_command(
        incus, container, path, ["check", *dependencies], uid=uid, gid=gid, cap=32, timeout=timeout
    )
    if result != b"ok\0":
        raise FileError("read_error")


def check_preview_revision(
    incus: Incus,
    container: str,
    path: str,
    dependencies: tuple[str, ...],
    *,
    known_revision: str,
    uid: int,
    gid: int,
) -> str:
    """Check the displayed source permissions and fingerprint the current bundle."""
    _validate_preview_dependencies(dependencies)
    result = _artifact_command(
        incus,
        container,
        path,
        ["revision", str(MAX_REVISION_BYTES), known_revision, *dependencies],
        uid=uid,
        gid=gid,
        cap=68,
        timeout=10,
    )
    revision = result[3:]
    if (
        not result.startswith(b"ok\0")
        or len(revision) != 64
        or any(char not in b"0123456789abcdef" for char in revision)
    ):
        raise FileError("read_error")
    return revision.decode("ascii")


def _validate_preview_dependencies(dependencies: tuple[str, ...]) -> None:
    if len(dependencies) > MAX_ASSETS or any(
        not _artifact_path(relative) for relative in dependencies
    ):
        raise FileError("invalid_path", 422)


def _artifact_path(path: str) -> bool:
    return valid_path(path) and not any(part in ("", ".", "..") for part in path.split("/"))


def _artifact_command(
    incus: Incus,
    container: str,
    path: str,
    args: list[str],
    *,
    uid: int,
    gid: int,
    cap: int,
    timeout: int,
) -> bytes:
    if uid <= 0 or gid < 0:
        raise FileError("configuration_error")
    if not path.startswith("/") or not valid_path(path) or not _artifact_path(path[1:]):
        raise FileError("invalid_path", 422)
    try:
        result = incus.exec_capped_bytes(
            container,
            ["python3", "-I", "-c", _ARTIFACT, path, *args],
            uid=uid,
            gid=gid,
            init_groups=True,
            max_bytes=cap,
            timeout=timeout,
        )
    except IncusError as exc:
        raise FileError("read_error") from exc
    if not result.startswith((b"ok\0", b"rev\0")):
        code = result.removesuffix(b"\0").decode("ascii", errors="replace")
        status = {
            "not_found": 404,
            "permission_denied": 403,
            "dependency_not_found": 404,
            "dependency_permission_denied": 403,
            "invalid_path": 422,
            "unsupported_type": 422,
            "too_large": 413,
        }.get(code, 502)
        raise FileError(code if status != 502 else "read_error", status)
    return result


def artifact_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileError("invalid_encoding", 422) from exc


class FileError(Exception):
    def __init__(self, code: str, status: int = 502) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True)
class FileData:
    path: str
    size: int
    mtime: float
    content: bytes
    too_large: bool = False
    kind: str = "file"


def read_file(
    incus: Incus,
    container: str,
    path: str,
    *,
    uid: int,
    gid: int,
    limits: RemoteWebFilesConfig,
    body: bool = True,
) -> FileData:
    """Read a file to view: metadata and at most limit+1 bytes; never execute as root.

    Downloads do not come through here (`web.downloads`)."""
    if uid <= 0 or gid < 0:
        raise FileError("configuration_error")
    if not valid_path(path) or not path.startswith(("/", "~/")):
        raise FileError("invalid_path", 422)
    limit = limits.max_view_mib * 1048576

    def execute(script: str, args: list[str], cap: int) -> bytes:
        try:
            return incus.exec_capped_bytes(
                container,
                ["python3", "-I", "-c", script, *args],
                uid=uid,
                gid=gid,
                init_groups=True,
                max_bytes=cap,
                timeout=10,
            )
        except IncusError as exc:
            raise FileError("read_error") from exc

    metadata = execute(_METADATA, [path], 16384)
    if len(metadata) > 16384:
        raise FileError("invalid_output")
    try:
        fields = metadata.decode("utf-8", errors="strict").split("\0")
        if fields in (["not_found", ""], ["permission_denied", ""]):
            raise FileError(fields[0], 404 if fields[0] == "not_found" else 403)
        if fields in (["unsupported_type", ""], ["read_error", ""]):
            raise FileError(fields[0], 422 if fields[0] == "unsupported_type" else 502)
        if (
            len(fields) != 6
            or fields[0] != "ok"
            or fields[2] not in ("file", "directory")
            or fields[5]
        ):
            raise ValueError("metadata shape")
        resolved, size, mtime = fields[1], int(fields[3]), float(fields[4])
        if (
            not valid_path(resolved)
            or not resolved.startswith("/")
            or size < 0
            or not math.isfinite(mtime)
        ):
            raise ValueError("metadata values")
    except (UnicodeError, ValueError) as exc:
        raise FileError("invalid_output") from exc
    if fields[2] == "directory":
        return FileData(resolved, size, mtime, b"", kind="directory")
    pdf_candidate = False
    # A PDF too large to preview can still be downloaded, so nothing of it is read.
    downloadable = size <= limits.max_download_mib * 1048576
    may_be_pdf = Path(resolved).suffix.lower() == ".pdf"
    if may_be_pdf:
        limit = min(limit, preview_limit(limits))
    if may_be_pdf and not (downloadable and size > preview_limit(limits)):
        from jailbee.web.file_content import is_pdf

        probe = execute(_CONTENT, [resolved, "5"], 5)
        if is_pdf(resolved, probe):
            pdf_candidate = True
            limit = preview_limit(limits)
            if size > limit:
                raise FileError("too_large", 413)
            if not body:
                return FileData(resolved, size, mtime, b"", kind="pdf")
    if size > limit:
        return FileData(resolved, size, mtime, b"", too_large=True)
    content = execute(_CONTENT, [resolved, str(limit + 1)], limit + 1)
    if len(content) > limit:
        if pdf_candidate:
            raise FileError("too_large", 413)
        return FileData(resolved, max(size, len(content)), mtime, b"", too_large=True)
    if len(content) > limits.max_view_mib * 1048576:
        from jailbee.web.file_content import is_pdf

        if not is_pdf(resolved, content):
            return FileData(resolved, max(size, len(content)), mtime, b"", too_large=True)
    return FileData(resolved, len(content), mtime, content)


def container_identity(repo_root: str) -> tuple[int, int]:
    """Use the same configured identity as the container's agent."""
    try:
        user = load_repo_config(Path(repo_root)).container_user
    except Exception as exc:
        raise FileError("configuration_error") from exc
    if user.uid <= 0:
        raise FileError("configuration_error")
    return user.uid, user.gid
