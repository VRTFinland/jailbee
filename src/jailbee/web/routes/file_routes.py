"""Authenticated, repository-scoped container file endpoints."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from jailbee.incus import Incus
from jailbee.web import files
from jailbee.web.container_sessions import find_container
from jailbee.web.deps import Context, RequireSession

router = APIRouter()


async def _read(ctx: Context, name: str, path: str, download: bool = False) -> files.FileData:
    if not ctx.deps.files.enabled:
        raise HTTPException(404, detail={"code": "feature_disabled"})
    found = find_container(await ctx.snapshot(), name, ctx.scope)
    if found is None:
        raise HTTPException(404, detail={"code": "not_found"})
    group, container = found
    if container.state != "Running":
        raise HTTPException(409, detail={"code": "container_stopped"})
    if group.repo_root is None:
        raise HTTPException(502, detail={"code": "configuration_error"})
    try:
        uid, gid = await run_in_threadpool(files.container_identity, group.repo_root)
        return await run_in_threadpool(
            files.read_file, (ctx.deps.incus_factory or Incus)(), name, path,
            uid=uid, gid=gid, limits=ctx.deps.files, download=download,
        )
    except files.FileError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc


@router.get("/api/containers/{name}/files/entry")
async def file_entry(
    name: str, ctx: Context, _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
) -> dict[str, object]:
    data = await _read(ctx, name, path)
    return {"path": data.path, "kind": "text", "size": data.size,
            "mtime": data.mtime, "text": data.content.decode("utf-8", errors="replace")}


@router.get("/api/containers/{name}/files/raw")
async def raw_file(
    name: str, ctx: Context, _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
) -> Response:
    data = await _read(ctx, name, path, download=True)
    return Response(data.content, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(data.path.rsplit('/', 1)[-1], safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'; frame-ancestors 'none'",
        "Cache-Control": "private, no-store",
    })
