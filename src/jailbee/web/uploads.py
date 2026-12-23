"""Bounded multipart input and user-owned attachment delivery."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import re
import shlex
import shutil
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import BinaryIO, cast

from fastapi import HTTPException, Request
from sqlalchemy import func
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from jailbee.config import CONTAINER_USERNAME
from jailbee.config.models_remote import RemoteWebUploadsConfig
from jailbee.db import state_dir
from jailbee.db.models import WebAuthEvent
from jailbee.incus import ExecStop, Incus, IncusError
from jailbee.web.downloads import SEND_SCRIPT, Download, SpoolSlot, StoppingError, Transfers
from jailbee.web.files import FileData, FileError

log = logging.getLogger(__name__)


@dataclass
class Attachment:
    name: str
    file: BinaryIO


@dataclass
class Upload:
    """A received form. Its files stay on disk until `close`."""

    text: str
    files: list[Attachment]
    slot: SpoolSlot | None = None

    def close(self) -> None:
        for attachment in self.files:
            attachment.file.close()
        if self.slot is not None:
            self.slot.release()


FREE_MARGIN = 512 * 1048576
"""Uploads leave this much of the disk free: the state database shares it."""


class _RefusedError(MultiPartException):
    """The form may be valid, but it is not accepted (now)."""

    def __init__(self, message: str, status: int = 413) -> None:
        super().__init__(message)
        self.status = status


def spool_dir() -> Path:
    """Where upload bodies wait: on disk, as `/tmp` is memory on many hosts.

    The files in it have no name (or lose it at once), so closing one, or the
    end of the process, frees it.
    """
    directory = state_dir() / "upload-spool"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


class _LimitedParser(MultiPartParser):
    def __init__(
        self, request: Request, limits: RemoteWebUploadsConfig, transfers: Transfers
    ) -> None:
        self.transfers = transfers
        self.slot: SpoolSlot | None = None
        self.file_limit = limits.max_file_mib * 1024 * 1024
        self.file_size = 0
        self.complete = False
        super().__init__(
            request.headers,
            self._stream(request, limits),
            max_files=limits.max_files,
            max_fields=1,
            max_part_size=4 * 65536,
        )
        self.spool_dir = spool_dir()

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        upload = self._current_part.file
        if upload is not None:
            # Text alone takes no slot, so it never competes with large uploads.
            if self.slot is None and (slot := self.transfers.spool_slot()) is None:
                raise _RefusedError(
                    "Too many uploads are in progress. Try again when one has finished.", 503
                )
            self.slot = self.slot or slot
            # Starlette offers no way to choose the directory, so swap its still
            # empty file for one that is written to disk.
            self._files_to_close_on_error.pop().close()
            spool = SpooledTemporaryFile(max_size=self.spool_max_size, dir=str(self.spool_dir))
            self._files_to_close_on_error.append(spool)
            upload.file = cast(BinaryIO, spool)

    def on_end(self) -> None:
        self.complete = True

    async def _stream(
        self, request: Request, limits: RemoteWebUploadsConfig
    ) -> AsyncGenerator[bytes, None]:
        size = 0
        declared = request.headers.get("content-length", "")
        self._require_space(int(declared) if declared.isdecimal() else 0)
        body = request.stream()
        while True:
            try:
                async with (
                    self.transfers.until_stopping(),
                    asyncio.timeout(self.transfers.client_stall_seconds),
                ):
                    chunk = await anext(body, None)
            except StoppingError as exc:
                raise _RefusedError(
                    "The server is stopping. The message was not sent.", 503
                ) from exc
            except TimeoutError as exc:
                raise _RefusedError("The upload stalled. The message was not sent.", 408) from exc
            if chunk is None:
                return
            size += len(chunk)
            if size > limits.max_request_mib * 1024 * 1024:
                raise _RefusedError("Request exceeds upload size limit")
            # A smaller body stays in memory.
            if size > self.spool_max_size:
                self._require_space(len(chunk))
            yield chunk

    def _require_space(self, size: int) -> None:
        if size and shutil.disk_usage(self.spool_dir).free - size < FREE_MARGIN:
            raise _RefusedError(_NO_SPACE, 507)

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_size = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self.file_size += end - start
            if self.file_size > self.file_limit:
                raise _RefusedError("File exceeds upload size limit")
        super().on_part_data(data, start, end)


_NO_SPACE = "Not enough disk space on the host"


async def parse(request: Request, limits: RemoteWebUploadsConfig, transfers: Transfers) -> Upload:
    if not limits.enabled:
        raise HTTPException(status_code=403, detail="Uploads are disabled")
    parser = _LimitedParser(request, limits, transfers)
    try:
        text, files = await _form(parser)
    except BaseException:
        if parser.slot is not None:
            parser.slot.release()
        raise
    return Upload(text, files, parser.slot)


async def _form(parser: _LimitedParser) -> tuple[str, list[Attachment]]:
    try:
        form = await parser.parse()
    except _RefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    except MultiPartException as exc:
        limited = str(exc).startswith(
            ("Too many files.", "Too many fields.", "Part exceeded maximum size")
        )
        raise HTTPException(status_code=413 if limited else 400, detail=str(exc)) from exc
    except OSError as exc:
        if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise
        raise HTTPException(status_code=507, detail=_NO_SPACE) from exc
    if not parser.complete:
        await form.close()
        for file in parser._files_to_close_on_error:
            file.close()
        raise HTTPException(status_code=422, detail="Incomplete multipart request")
    try:
        text = form.get("text", "")
        if not isinstance(text, str):
            raise HTTPException(status_code=422, detail="Invalid message text")
        files = []
        for key, value in form.multi_items():
            if isinstance(value, UploadFile):
                if key != "files":
                    raise HTTPException(status_code=422, detail="Invalid upload field")
                files.append(Attachment(value.filename or "file", value.file))
            elif key != "text":
                raise HTTPException(status_code=422, detail="Invalid form field")
        return text, files
    except BaseException:
        await form.close()
        raise


# The container user opens every component without following symlinks. O_EXCL
# prevents overwriting an existing file, even if a name is guessed.
_WRITE = """import os,sys
root='/tmp'
fd=os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
for part in ('jailbee-uploads',sys.argv[1]):
 try: os.mkdir(part,0o700,dir_fd=fd)
 except FileExistsError: pass
 new=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
 os.close(fd); fd=new
try: out=os.open(sys.argv[2],os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600,dir_fd=fd)
except FileExistsError: sys.exit(73)
with os.fdopen(out,'wb') as f:
 while True:
  chunk=sys.stdin.buffer.read(65536)
  if not chunk: break
  f.write(chunk)
"""


_CLEANUP = """import os,sys
fd=os.open('/tmp',os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
for part in ('jailbee-uploads',sys.argv[1]):
 new=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
 os.close(fd); fd=new
for name in sys.argv[2:]:
 try: os.unlink(name,dir_fd=fd)
 except FileNotFoundError: pass
"""
_CLEANUP_SECONDS = 15


# Reopen only the original upload, not a symlink or another object substituted
# under its name. Both readers below compare its digest before it is trusted.
_OPEN = """import hashlib,os,stat,sys
def open_upload(session,name):
 fd=os.open('/tmp',os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
 for part in ('jailbee-uploads',session):
  new=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
  os.close(fd); fd=new
 return os.open(name,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=fd)
"""

# For a preview: the whole content, whose digest the host checks.
_READ = (
    _OPEN
    + """
try:
 with os.fdopen(open_upload(sys.argv[1],sys.argv[2]),'rb') as f:
  info=os.fstat(f.fileno())
  size=int(sys.argv[3])
  if stat.S_ISREG(info.st_mode) and info.st_size==size:
   sys.stdout.buffer.write(b'ok\\0'+str(int(info.st_mtime)).encode()+b'\\0'+f.read(size+1))
except (OSError,ValueError): pass
"""
)

# For a download: hashes the same descriptor it then sends. An empty digest
# argument skips the hashing.
ATTACHMENT_SCRIPT = (
    _OPEN
    + SEND_SCRIPT
    + r"""
file = None
try:
    opened = open_upload(sys.argv[2], sys.argv[3])
    info = os.fstat(opened)
    if stat.S_ISREG(info.st_mode) and info.st_size == int(sys.argv[4]):
        digest = hashlib.sha256()
        while sys.argv[5] and (data := os.read(opened, 1048576)):
            digest.update(data)
        if not sys.argv[5] or digest.hexdigest() == sys.argv[5]:
            os.lseek(opened, 0, os.SEEK_SET)
            file = opened
except OSError:
    pass
if file is None:
    print("not_found", end="\0")
else:
    send(file, sys.argv[3], info.st_size, info.st_mtime)
"""
)

_UPLOAD_PATH = re.compile(
    r"/tmp/jailbee-uploads/([A-Za-z0-9_-]{1,128})/"
    r"([0-9]{1,24}-[0-9a-f]{8}-[A-Za-z0-9._-]{1,120})"
)


def valid_reference(path: str) -> bool:
    return _UPLOAD_PATH.fullmatch(path) is not None


@dataclass(frozen=True)
class Delivery:
    owner: str
    uuid: str
    size: int
    digest: str


def delivery(
    engine: Engine, prefix: str, agent: str, session_id: str, path: str
) -> Delivery | None:
    if not valid_reference(path):
        return None
    # The audit log already bounds retained sends. Filter before materializing
    # rows, but trust only exact structured attachment metadata, never prose.
    source = col(WebAuthEvent.source)
    with Session(engine) as db:
        candidates = db.exec(
            select(source).where(
                col(WebAuthEvent.event) == "agent_message",
                col(WebAuthEvent.method) == "delivered",
                func.instr(source, path) > 0,
            )
        )
        for value in candidates:
            try:
                record = json.loads(value)
            except ValueError:
                continue
            if not isinstance(record, dict) or (
                record.get("prefix"),
                record.get("agent"),
                record.get("session_id"),
            ) != (prefix, agent, session_id):
                continue
            owner, instance = record.get("owner"), record.get("owner_uuid")
            if not isinstance(owner, str) or not isinstance(instance, str) or not instance:
                continue
            attachments = record.get("attachments")
            if not isinstance(attachments, list):
                continue
            for item in attachments:
                if not isinstance(item, dict) or item.get("path") != path:
                    continue
                size, digest = item.get("size"), item.get("sha256")
                if isinstance(size, int) and size >= 0 and isinstance(digest, str):
                    return Delivery(owner, instance, size, digest)
    return None


def download(record: Delivery, path: str, *, uid: int, gid: int) -> Download:
    """The attachment as a stream that succeeds only if it is what was sent."""
    match = _UPLOAD_PATH.fullmatch(path)
    if match is None:
        raise ValueError("not an attachment path")  # `delivery` matched it.
    return Download(
        record.owner,
        ATTACHMENT_SCRIPT,
        (*match.groups(), str(record.size), record.digest),
        uid,
        gid,
        limit=record.size,
        digest=record.digest,
        hash_size=record.size if record.digest else 0,
    )


def read(
    incus: Incus, owner: str, path: str, *, uid: int, gid: int, size: int, digest: str
) -> FileData:
    match = _UPLOAD_PATH.fullmatch(path)
    if match is None or uid <= 0 or gid < 0:
        raise FileError("not_found", 404)
    try:
        output = incus.exec_capped_bytes(
            owner,
            ["python3", "-I", "-c", _READ, *match.groups(), str(size)],
            uid=uid,
            gid=gid,
            init_groups=True,
            max_bytes=size + 64,
            timeout=10,
        )
        status, stamp, body = output.split(b"\0", 2)
        if status != b"ok" or len(body) != size or hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("upload changed")
        mtime = int(stamp)
    except (IncusError, ValueError) as exc:
        raise FileError("not_found", 404) from exc
    return FileData(path, size, mtime, body)


class UploadWriteError(Exception):
    """A rolled-back write, retaining metadata for the audit trail."""

    def __init__(self, attachments: list[dict[str, object]]) -> None:
        super().__init__("Attachment write failed")
        self.attachments = attachments


def remove(incus: Incus, owner: str, paths: list[str]) -> None:
    """Best effort: delete files that `write` put, or began to put, in one session's folder."""
    if not paths:
        return
    session = paths[0].split("/")[-2]
    names = [path.rsplit("/", 1)[-1] for path in paths]
    cmd = shlex.join(["python3", "-c", _CLEANUP, session, *names])
    try:
        incus.exec_bytes(
            owner,
            ["runuser", "-u", CONTAINER_USERNAME, "--", "bash", "-c", cmd],
            timeout=_CLEANUP_SECONDS,
        )
    except Exception:
        log.warning("Could not remove an unsent attachment from %s", owner)


def write(
    incus: Incus,
    owner: str,
    session_id: str,
    files: list[Attachment],
    *,
    stop: ExecStop | None = None,
) -> list[dict[str, object]]:
    session = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:128]
    written: list[dict[str, object]] = []
    attempted: list[str] = []
    try:
        for attachment in files:
            name = re.sub(r"[^A-Za-z0-9._-]", "_", attachment.name).lstrip(".")[:120] or "file"
            filename = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}-{name}"
            path = f"/tmp/jailbee-uploads/{session}/{filename}"
            digest = hashlib.sha256()
            size = 0
            while chunk := attachment.file.read(65536):
                digest.update(chunk)
                size += len(chunk)
            attachment.file.seek(0)
            written.append(
                {
                    "name": attachment.name[:255],
                    "size": size,
                    "sha256": digest.hexdigest(),
                    "path": path,
                }
            )
        for attachment, record in zip(files, written, strict=True):
            path = str(record["path"])
            filename = path.rsplit("/", 1)[-1]
            byte_size = record["size"]
            assert isinstance(byte_size, int)
            cmd = (
                "umask 077; exec python3 -c "
                + shlex.quote(_WRITE)
                + " "
                + shlex.quote(session)
                + " "
                + shlex.quote(filename)
            )
            attempted.append(path)
            # Allow startup plus one second per MiB; even a stalled exec must finish.
            result = incus.exec_bytes(
                owner,
                ["runuser", "-u", CONTAINER_USERNAME, "--", "bash", "-c", cmd],
                input_file=attachment.file,
                timeout=30 + (byte_size + 1048575) // 1048576,
                stop=stop,
            )
            if result.returncode:
                if result.returncode == 73:
                    # The exclusive open refused a pre-existing file we do not own.
                    attempted.remove(path)
                raise RuntimeError("Attachment write failed")
    except Exception as exc:
        remove(incus, owner, attempted)
        raise UploadWriteError(written) from exc
    return written
