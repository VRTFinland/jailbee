"""Bounded multipart input and user-owned attachment delivery."""

from __future__ import annotations

import hashlib
import re
import shlex
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from jailbee.config.models_remote import RemoteWebUploadsConfig
from jailbee.incus import Incus
from jailbee.tmux import runuser


@dataclass
class Attachment:
    name: str
    data: bytes


class _LimitedParser(MultiPartParser):
    def __init__(self, request: Request, limits: RemoteWebUploadsConfig) -> None:
        self.file_limit = limits.max_file_mib * 1024 * 1024
        self.file_size = 0
        self.complete = False
        super().__init__(request.headers, self._stream(request, limits), max_files=limits.max_files,
                         max_fields=1, max_part_size=4 * 65536)

    def on_end(self) -> None:
        self.complete = True

    async def _stream(self, request: Request, limits: RemoteWebUploadsConfig) -> AsyncGenerator[bytes, None]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limits.max_request_mib * 1024 * 1024:
                raise MultiPartException("Request exceeds upload size limit")
            yield chunk

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_size = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self.file_size += end - start
            if self.file_size > self.file_limit:
                raise MultiPartException("File exceeds upload size limit")
        super().on_part_data(data, start, end)


async def parse(request: Request, limits: RemoteWebUploadsConfig) -> tuple[str, list[Attachment]]:
    if not limits.enabled:
        raise HTTPException(status_code=403, detail="Uploads are disabled")
    try:
        parser = _LimitedParser(request, limits)
        form = await parser.parse()
    except MultiPartException as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if not parser.complete:
        await form.close()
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
                files.append(Attachment(value.filename or "file", await value.read()))
            elif key != "text":
                raise HTTPException(status_code=422, detail="Invalid form field")
        return text, files
    finally:
        await form.close()


# The container user opens every component without following symlinks. O_EXCL
# prevents overwriting an existing file, even if a name is guessed.
_WRITE = '''import os,sys
root='/tmp'
fd=os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
for part in ('jailbee-uploads',sys.argv[1]):
 try: os.mkdir(part,0o700,dir_fd=fd)
 except FileExistsError: pass
 new=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
 os.close(fd); fd=new
out=os.open(sys.argv[2],os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600,dir_fd=fd)
with os.fdopen(out,'wb') as f:
 while True:
  chunk=sys.stdin.buffer.read(65536)
  if not chunk: break
  f.write(chunk)
'''


def write(incus: Incus, owner: str, session_id: str, files: list[Attachment]) -> list[dict[str, object]]:
    session = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:128]
    written: list[dict[str, object]] = []
    attempted: list[str] = []
    try:
        for attachment in files:
            name = re.sub(r"[^A-Za-z0-9._-]", "_", attachment.name).lstrip(".")[:120] or "file"
            filename = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}-{name}"
            path = f"/tmp/jailbee-uploads/{session}/{filename}"
            cmd = "umask 077; python3 -c " + shlex.quote(_WRITE) + " " + shlex.quote(session) + " " + shlex.quote(filename)
            attempted.append(path)
            result = incus.exec_bytes(owner, runuser(cmd), input_bytes=attachment.data)
            if result.returncode:
                raise RuntimeError("Attachment write failed")
            written.append({"name": attachment.name, "size": len(attachment.data),
                            "sha256": hashlib.sha256(attachment.data).hexdigest(), "path": path})
    except Exception:
        for path in attempted:
            try:
                incus.exec_bytes(owner, runuser("rm -f -- " + shlex.quote(path)))
            except Exception:
                pass
        raise
    return written
