"""Bounded multipart input and user-owned attachment delivery."""

from __future__ import annotations

import hashlib
import re
import shlex
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import BinaryIO

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from jailbee.config import CONTAINER_USERNAME
from jailbee.config.models_remote import RemoteWebUploadsConfig
from jailbee.incus import Incus


@dataclass
class Attachment:
    name: str
    file: BinaryIO


class _UploadLimitError(MultiPartException):
    """The form is valid but exceeds an upload limit."""


class _LimitedParser(MultiPartParser):
    def __init__(self, request: Request, limits: RemoteWebUploadsConfig) -> None:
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

    def on_end(self) -> None:
        self.complete = True

    async def _stream(
        self, request: Request, limits: RemoteWebUploadsConfig
    ) -> AsyncGenerator[bytes, None]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limits.max_request_mib * 1024 * 1024:
                raise _UploadLimitError("Request exceeds upload size limit")
            yield chunk

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_size = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self.file_size += end - start
            if self.file_size > self.file_limit:
                raise _UploadLimitError("File exceeds upload size limit")
        super().on_part_data(data, start, end)


async def parse(request: Request, limits: RemoteWebUploadsConfig) -> tuple[str, list[Attachment]]:
    if not limits.enabled:
        raise HTTPException(status_code=403, detail="Uploads are disabled")
    try:
        parser = _LimitedParser(request, limits)
        form = await parser.parse()
    except MultiPartException as exc:
        limited = isinstance(exc, _UploadLimitError) or str(exc).startswith(
            ("Too many files.", "Too many fields.", "Part exceeded maximum size")
        )
        raise HTTPException(status_code=413 if limited else 400, detail=str(exc)) from exc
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
try: os.unlink(sys.argv[2],dir_fd=fd)
except FileNotFoundError: pass
"""


class UploadWriteError(Exception):
    """A rolled-back write, retaining metadata for the audit trail."""

    def __init__(self, attachments: list[dict[str, object]]) -> None:
        super().__init__("Attachment write failed")
        self.attachments = attachments


def write(
    incus: Incus, owner: str, session_id: str, files: list[Attachment]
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
                "umask 077; python3 -c "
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
            )
            if result.returncode:
                if result.returncode == 73:
                    # The exclusive open refused a pre-existing file we do not own.
                    attempted.remove(path)
                raise RuntimeError("Attachment write failed")
    except Exception as exc:
        for path in attempted:
            try:
                filename = path.rsplit("/", 1)[-1]
                cmd = (
                    "python3 -c "
                    + shlex.quote(_CLEANUP)
                    + " "
                    + shlex.quote(session)
                    + " "
                    + shlex.quote(filename)
                )
                incus.exec_bytes(
                    owner,
                    ["runuser", "-u", CONTAINER_USERNAME, "--", "bash", "-c", cmd],
                    timeout=30,
                )
            except Exception:
                pass
        raise UploadWriteError(written) from exc
    return written
