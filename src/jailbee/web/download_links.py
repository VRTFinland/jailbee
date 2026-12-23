"""What the container-file and attachment routes share to start a download.

Two ways in: a request with the bearer token gets the stream directly, and the
page trades the token for a ticket, whose link the browser's own download
manager can follow (`web.downloads.DownloadTickets`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from jailbee.incus import Incus
from jailbee.web.deps import check_passive_session
from jailbee.web.downloads import Download, DownloadResponse, http_error
from jailbee.web.files import FileError

if TYPE_CHECKING:
    from jailbee.web.context import WebContext


class DownloadRequest(BaseModel):
    path: str = Field(max_length=4096)


def stream_download(ctx: WebContext, download: Download) -> DownloadResponse:
    return DownloadResponse(download, (ctx.deps.incus_factory or Incus)(), ctx.transfers)


async def issue_ticket(
    ctx: WebContext, token: str, resource: tuple[str, ...], download: Download
) -> str:
    """A ticket for ``resource``, once ``download`` is known to be possible now."""
    try:
        ctx.transfers.check_free()
        await download.probe((ctx.deps.incus_factory or Incus)(), ctx.transfers.stall_seconds)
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
