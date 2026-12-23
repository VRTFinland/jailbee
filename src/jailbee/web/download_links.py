"""What the container-file and attachment routes share to start a download.

Two ways in: a request with the bearer token gets the stream directly, and the
page trades the token for a ticket, whose link the browser's own download
manager can follow (`web.downloads.DownloadTickets`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from jailbee.incus import Incus
from jailbee.web.deps import check_passive_session
from jailbee.web.downloads import (
    ClientGoneError,
    Download,
    DownloadAbortedError,
    DownloadResponse,
    FileInfo,
    http_error,
)
from jailbee.web.files import FileError

if TYPE_CHECKING:
    from fastapi import Request

    from jailbee.web.context import WebContext


class DownloadRequest(BaseModel):
    path: str = Field(max_length=4096)


def stream_download(ctx: WebContext, download: Download) -> DownloadResponse:
    return DownloadResponse(download, (ctx.deps.incus_factory or Incus)(), ctx.transfers)


async def probe_download(ctx: WebContext, request: Request, download: Download) -> FileInfo:
    """Whether ``download`` is possible now, as an HTTP error if not.

    Takes a download slot, as verifying an attachment reads all of it.
    """
    incus = (ctx.deps.incus_factory or Incus)()
    try:
        return await ctx.transfers.run(
            lambda: download.probe(incus, ctx.transfers.stall_seconds), request.receive
        )
    except FileError as exc:
        raise http_error(exc) from exc
    except DownloadAbortedError as exc:
        raise http_error(FileError("transfers_busy", 503)) from exc
    except ClientGoneError as exc:
        raise HTTPException(499) from exc  # Unsent: the client has left.


async def issue_ticket(
    ctx: WebContext, request: Request, token: str, resource: tuple[str, ...], download: Download
) -> str:
    """A ticket for ``resource``, once ``download`` is known to be possible now."""
    await probe_download(ctx, request, download)
    try:
        return ctx.download_tickets.issue(token, resource, ctx.deps.monotonic)
    except FileError as exc:
        raise http_error(exc) from exc


async def redeem_ticket(ctx: WebContext, ticket: str, resource: tuple[str, ...]) -> None:
    """Use up ``ticket`` and require its login to be valid and unlocked still.

    The caller repeats the scope and state checks, as for any other request.
    """
    try:
        token = ctx.download_tickets.redeem(ticket, resource, ctx.deps.monotonic)
    except FileError as exc:
        raise http_error(exc) from exc
    await run_in_threadpool(check_passive_session, ctx, token)
