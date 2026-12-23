"""Streamed downloads from a container, and the tickets a browser fetches them with.

A download is one container process: it opens the file once, reports what it
opened as NUL-terminated fields, then writes that descriptor's bytes. The host
decides the response status from the fields, so every known error is an
ordinary error response, and everything after them is a stream with bounded
memory (`Incus.exec_output`) that occupies no worker thread.

The last chunk is held back until the process has ended cleanly and the digest,
if one is known, matches. A failed transfer is therefore always shorter than
its ``Content-Length`` and the browser reports it as failed.

`Transfers` also bounds the uploads that travel the other way (`web.messages`),
so that one object ends everything large when the server stops.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import re
import secrets
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import anyio
from fastapi import HTTPException
from starlette.responses import Response

from jailbee.incus import ExecOutput, ExecStop, Incus, IncusError
from jailbee.web.file_links import valid_path
from jailbee.web.files import FileError

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send

CHUNK = 64 * 1024
STALL_SECONDS = 30.0
"""How long the container may send nothing before a transfer is given up."""
CLIENT_STALL_SECONDS = 600.0
"""How long a client may take nothing at all before it loses its slot."""
STOP_GRACE_SECONDS = 10.0
"""How long a stopping server lets a started container write go on."""
_HASH_BYTES_PER_SECOND = 20 * 1048576
"""The slowest hashing a verified download waits for before its first byte."""

# argv: mode, then the script's own arguments. Mode "probe" stops after the fields.
# ``head`` is the content if it was read already, else it is read from ``fd``.
SEND_SCRIPT = r"""
def send(fd, path, size, mtime, head=None):
    out = sys.stdout.buffer
    out.write(b"ok\0" + os.fsencode(path) + b"\0%d\0%d\0" % (size, int(mtime)))
    left = 0 if sys.argv[1] == "probe" else size
    if head is not None:
        out.write(head[:left])
        left = 0
    while left:
        data = os.read(fd, min(left, 65536))
        if not data:
            break
        out.write(data)
        left -= len(data)
    out.flush()
"""

# The type is checked before the open, which could block on or disturb a device,
# and again on the descriptor that is read. Files in /proc and /sys report a size
# that is not their content's, so a small file is read before its size is declared.
FILE_SCRIPT = (
    "import os, pwd, stat, sys\n"
    + SEND_SCRIPT
    + r"""
SMALL = 1048576
head = None
code = "read_error"
try:
    path = sys.argv[2]
    if path.startswith("~/"):
        path = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, path[2:])
    path = os.path.realpath(path, strict=True)
    code = "unsupported_type"
    if stat.S_ISREG(os.stat(path).st_mode):
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        info = os.fstat(fd)
        if stat.S_ISREG(info.st_mode):
            code = None
            size = info.st_size
            if size <= SMALL:
                head = b""
                while len(head) <= SMALL and (data := os.read(fd, SMALL + 1 - len(head))):
                    head += data
                if len(head) <= SMALL:
                    size = len(head)
                elif size:
                    head = head[:size]
                else:
                    code = "unknown_size"
except FileNotFoundError:
    code = "not_found"
except PermissionError:
    code = "permission_denied"
except OSError:
    code = "read_error"
if code:
    print(code, end="\0")
else:
    send(fd, path, size, info.st_mtime, head)
"""
)

_STATUS = {
    "not_found": 404,
    "permission_denied": 403,
    "unsupported_type": 422,
    "unknown_size": 422,
    "read_error": 502,
}


class ClientGoneError(Exception):
    """The client disconnected; nobody is left to answer."""


class StoppingError(Exception):
    """The server is stopping, so what was waiting is given up."""


class DownloadAbortedError(Exception):
    """The response had started, so only closing the connection reports the failure."""


@dataclass(frozen=True)
class FileInfo:
    path: str
    size: int
    mtime: float


@dataclass(frozen=True)
class Download:
    """One file to send, not yet opened."""

    container: str
    script: str
    args: tuple[str, ...]
    uid: int
    gid: int
    limit: int
    digest: str = ""
    """The sha256 the content must have; empty when none is recorded."""
    hash_size: int = 0
    """Bytes the script hashes before it reports, which extends that wait."""

    async def probe(self, incus: Incus, stall_seconds: float) -> FileInfo:
        """Check that the file can be sent, without sending it.

        Hashing an attachment can take a while: run it through `Transfers.run`.
        """
        try:
            async with self.opened(incus, stall_seconds, probe=True) as (info, _):
                return info
        except IncusError as exc:
            raise FileError("read_error") from exc

    @contextlib.asynccontextmanager
    async def opened(
        self, incus: Incus, stall_seconds: float, *, probe: bool = False
    ) -> AsyncIterator[tuple[FileInfo, AsyncIterator[bytes]]]:
        """The file's info and its content; known errors are raised before either."""
        if self.uid <= 0 or self.gid < 0:
            raise FileError("configuration_error")
        async with incus.exec_output(
            self.container,
            ["python3", "-I", "-c", self.script, "probe" if probe else "stream", *self.args],
            uid=self.uid,
            gid=self.gid,
            init_groups=True,
            stall_timeout=stall_seconds,
        ) as output:
            wait = stall_seconds + self.hash_size / _HASH_BYTES_PER_SECOND
            status = (await output.read_field(wait)).decode("ascii", errors="replace")
            if status != "ok":
                known = status if status in _STATUS else "invalid_output"
                raise FileError(known, _STATUS.get(status, 502))
            try:
                path = (await output.read_field()).decode("utf-8")
                size, mtime = int(await output.read_field()), int(await output.read_field())
                if not valid_path(path) or size < 0:
                    raise ValueError("fields")
            except ValueError as exc:
                raise FileError("invalid_output") from exc
            if size > self.limit:
                raise FileError("too_large", 413)
            yield FileInfo(path, size, mtime), self._content(size, output)

    async def _content(self, size: int, output: ExecOutput) -> AsyncIterator[bytes]:
        """Exactly ``size`` bytes, or fewer and an exception."""
        left, held, digest = size, b"", hashlib.sha256()
        while left:
            data = await output.read(min(left, CHUNK))
            if not data:
                raise DownloadAbortedError("the file became shorter while it was read")
            left -= len(data)
            if self.digest:
                digest.update(data)
            if held:
                yield held
            held = data
        if await output.read(1):
            raise DownloadAbortedError("the container sent more than the file's size")
        if self.digest and digest.hexdigest() != self.digest:
            raise DownloadAbortedError("the attachment changed while it was read")
        yield held


def file_download(container: str, path: str, *, uid: int, gid: int, limit: int) -> Download:
    if not valid_path(path) or not path.startswith(("/", "~/")):
        raise FileError("invalid_path", 422)
    return Download(container, FILE_SCRIPT, (path,), uid, gid, limit)


class Transfers:
    """Bounds and ends the large transfers of one web app. Event-loop owned."""

    MAX_DOWNLOADS = 8
    MAX_UPLOADS = 4
    MAX_SPOOLED = 8

    def __init__(self) -> None:
        self.stall_seconds = STALL_SECONDS
        self.client_stall_seconds = CLIENT_STALL_SECONDS
        # Writing an upload into a container holds a thread for minutes. Its own
        # threads keep the shared pool, which serves every other route, free.
        self.upload_threads = anyio.CapacityLimiter(self.MAX_UPLOADS)
        self.stop_grace_seconds = STOP_GRACE_SECONDS
        self.writes = ExecStop()
        """Ends the container writes; stopped once a stopping server's grace is over."""
        self._running: set[asyncio.Task[Any]] = set()
        self._sends: set[asyncio.Task[Any]] = set()
        self._waiting: set[asyncio.Timeout] = set()
        self._spooled = 0
        self._closed = False

    async def run[T](self, work: Callable[[], Coroutine[Any, Any, T]], receive: Receive) -> T:
        """Do ``work`` in one of the download slots while its client stays connected."""
        if self._closed or len(self._running) >= self.MAX_DOWNLOADS:
            raise FileError("transfers_busy", 503)
        task = asyncio.create_task(work())
        gone = asyncio.create_task(_disconnected(receive))
        self._running.add(task)
        try:
            await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            left = gone.done()
            task.cancel()
            gone.cancel()
            await asyncio.gather(task, gone, return_exceptions=True)
            self._running.discard(task)
        if not task.cancelled():
            return task.result()
        if left:
            raise ClientGoneError
        raise DownloadAbortedError("the server is stopping")

    def spool_slot(self) -> SpoolSlot | None:
        """The right to keep one upload on disk, or None if too many are there."""
        if self._spooled >= self.MAX_SPOOLED:
            return None
        self._spooled += 1
        return SpoolSlot(self)

    @contextlib.asynccontextmanager
    async def until_stopping(self) -> AsyncIterator[None]:
        """Raise `StoppingError` in the block as soon as the server stops."""
        if self._closed:
            raise StoppingError
        scope = asyncio.timeout(None)
        try:
            async with scope:
                self._waiting.add(scope)
                try:
                    yield
                finally:
                    self._waiting.discard(scope)
        except TimeoutError as exc:
            if scope.expired():
                raise StoppingError from exc
            raise

    def start_send(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Run ``work`` to its end, whatever happens to the request that asked for it."""
        task = asyncio.create_task(work)
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)
        return task

    def close(self) -> None:
        """The server is stopping: end downloads and whatever waits, and soon the writes.

        A container write that has started gets a grace period, after which it is
        killed. A paste into the agent is never interrupted.
        """
        if self._closed:
            return
        self._closed = True
        for task in self._running:
            task.cancel()
        loop = asyncio.get_running_loop()
        for scope in self._waiting:
            scope.reschedule(loop.time())
        loop.call_later(self.stop_grace_seconds, self.writes.stop)

    async def sends_finished(self) -> None:
        """Wait for sends whose request is gone; `close` bounds how long they take."""
        while self._sends:
            await asyncio.wait(self._sends)


class SpoolSlot:
    def __init__(self, transfers: Transfers) -> None:
        self._transfers: Transfers | None = transfers

    def release(self) -> None:
        if self._transfers is not None:
            self._transfers._spooled -= 1
            self._transfers = None


class DownloadResponse(Response):
    """Streams a `Download`, owning its container process from start to end."""

    def __init__(self, download: Download, incus: Incus, transfers: Transfers) -> None:
        super().__init__(
            media_type="application/octet-stream",
            headers={"Cache-Control": "private, no-store"},
        )
        self._download = download
        self._incus = incus
        self._transfers = transfers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_in_time(message: Message) -> None:
            try:
                async with asyncio.timeout(self._transfers.client_stall_seconds):
                    await send(message)
            except TimeoutError as exc:
                raise DownloadAbortedError("the client stopped reading") from exc

        try:
            await self._transfers.run(lambda: self._deliver(send_in_time), receive)
        except FileError as exc:
            raise http_error(exc) from exc
        except ClientGoneError:
            pass

    async def _deliver(self, send: Send) -> None:
        started = False
        try:
            async with self._download.opened(self._incus, self._transfers.stall_seconds) as (
                info,
                content,
            ):
                name = quote(info.path.rsplit("/", 1)[-1], safe="")
                self.headers["Content-Length"] = str(info.size)
                self.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{name}"
                started = True
                await send(
                    {"type": "http.response.start", "status": 200, "headers": self.raw_headers}
                )
                left = info.size
                async for data in content:
                    left -= len(data)
                    await send({"type": "http.response.body", "body": data, "more_body": left > 0})
        except IncusError as exc:
            if not started:
                raise FileError("read_error") from exc
            raise DownloadAbortedError("reading from the container failed") from exc


def http_error(exc: FileError) -> HTTPException:
    return HTTPException(exc.status, detail={"code": exc.code})


async def _disconnected(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


@dataclass(frozen=True)
class _Ticket:
    token: str
    resource: tuple[str, ...]
    expires: float


class DownloadTickets:
    """Short-lived, single-use permission to fetch one resource without a header.

    A browser's download manager cannot send the bearer token, so the page
    trades it for a ticket. The ticket names the login and the resource it was
    issued for and is only a claim: redeeming it repeats the usual checks.
    In memory only, event-loop owned.
    """

    LIFETIME = 60.0
    MAX_PENDING = 64
    MAX_PER_LOGIN = 8

    def __init__(self) -> None:
        self._pending: dict[str, _Ticket] = {}

    def issue(self, token: str, resource: tuple[str, ...], clock: Callable[[], float]) -> str:
        now = clock()
        self._pending = {k: t for k, t in self._pending.items() if t.expires > now}
        own = [key for key, ticket in self._pending.items() if ticket.token == token]
        if len(own) >= self.MAX_PER_LOGIN:
            del self._pending[own[0]]
        if len(self._pending) >= self.MAX_PENDING:
            raise FileError("transfers_busy", 503)
        key = secrets.token_urlsafe(32)
        self._pending[key] = _Ticket(token, resource, now + self.LIFETIME)
        return key

    def redeem(self, key: str, resource: tuple[str, ...], clock: Callable[[], float]) -> str:
        """Use up the ticket; the token of the login that asked for it."""
        ticket = self._pending.pop(key, None)
        if ticket is None or ticket.expires <= clock() or ticket.resource != resource:
            raise FileError("not_found", 404)
        return ticket.token


class RedactTickets(logging.Filter):
    """Keep ticket values out of uvicorn's access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _redact(value) if isinstance(value, str) else value for value in record.args
            )
        return True


def _redact(value: str) -> str:
    return re.sub(r"([?&]ticket=)[^&\s]*", r"\1[redacted]", value)
