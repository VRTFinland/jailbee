"""Authenticated, repository-scoped container file endpoints."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated
from urllib.parse import quote

import anyio.from_thread
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from jailbee.artifact_preview import MAX_PREVIEW_BYTES, PreviewError, compile_preview
from jailbee.artifact_revision import decode_revision
from jailbee.incus import Incus
from jailbee.web import files
from jailbee.web.artifact_frames import Frame
from jailbee.web.container_sessions import find_container
from jailbee.web.deps import Context, RequireSession

if TYPE_CHECKING:
    from jailbee.web.context import WebContext

router = APIRouter()


async def _read(
    ctx: Context, name: str, path: str, download: bool = False, body: bool = True
) -> files.FileData:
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
            files.read_file,
            (ctx.deps.incus_factory or Incus)(),
            name,
            path,
            uid=uid,
            gid=gid,
            limits=ctx.deps.files,
            download=download,
            body=body,
        )
    except files.FileError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc


@router.get("/api/files/roots")
async def file_roots(ctx: Context, _auth: RequireSession) -> dict[str, object]:
    if not ctx.deps.files.enabled:
        raise HTTPException(404, detail={"code": "feature_disabled"})
    snapshot = await ctx.snapshot()
    return {
        "containers": [
            {"name": container.name, "path": container.repo_dir, "state": container.state}
            for group in (snapshot.groups if snapshot else [])
            if ctx.scope.allows(group.prefix)
            for container in group.containers
        ]
    }


@dataclass(frozen=True)
class _ArtifactScope:
    repo_prefix: str
    repo_root: str
    uid: int
    gid: int


async def _artifact_scope(
    ctx: Context,
    name: str,
    *,
    prefix: str | None,
    agent: str | None,
    session_id: str | None,
) -> _ArtifactScope:
    from jailbee.web.session_file_links import session_link_base

    if not ctx.deps.files.enabled:
        raise HTTPException(404, detail={"code": "feature_disabled"})
    found = find_container(await ctx.snapshot(), name, ctx.scope)
    if found is None:
        raise HTTPException(404, detail={"code": "not_found"})
    group, container = found
    if any(value is not None for value in (prefix, agent, session_id)):
        if not all((prefix, agent, session_id)):
            raise HTTPException(422, detail={"code": "invalid_session"})
        if prefix != group.prefix:
            raise HTTPException(404, detail={"code": "not_found"})
        assert prefix is not None and agent is not None and session_id is not None
        base = await run_in_threadpool(session_link_base, ctx, prefix, agent, session_id)
        if base is None or base.container != name:
            raise HTTPException(404, detail={"code": "not_found"})
    if container.state != "Running":
        raise HTTPException(409, detail={"code": "container_stopped"})
    if group.repo_root is None:
        raise HTTPException(502, detail={"code": "configuration_error"})
    try:
        uid, gid = await run_in_threadpool(files.container_identity, group.repo_root)
    except files.FileError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc
    return _ArtifactScope(group.prefix, str(group.repo_root), uid, gid)


@router.get("/api/containers/{name}/files/artifact")
async def artifact_file(
    name: str,
    ctx: Context,
    _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
    prefix: str | None = None,
    agent: str | None = None,
    session_id: str | None = None,
) -> dict[str, str]:
    scope = await _artifact_scope(ctx, name, prefix=prefix, agent=agent, session_id=session_id)
    try:
        html = await run_in_threadpool(
            files.read_artifact,
            (ctx.deps.incus_factory or Incus)(),
            name,
            path,
            uid=scope.uid,
            gid=scope.gid,
            limit=ctx.deps.files.max_view_mib * 1048576,
        )
    except files.FileError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc
    return {"html": html}


class PreviewRequest(BaseModel):
    path: str = Field(max_length=4096)
    scripts: bool
    prefix: str | None = Field(default=None, max_length=255)
    agent: str | None = Field(default=None, max_length=255)
    session_id: str | None = Field(default=None, max_length=255)


async def _check_preview_session(ctx: WebContext, token: str) -> None:
    if ctx.deps.auth_enabled and (
        not await run_in_threadpool(ctx.sessions.is_active, token)
        or await run_in_threadpool(ctx.session_lock.state, token) == "locked"
    ):
        raise HTTPException(404, detail={"code": "not_found"})


async def _build_preview(
    ctx: WebContext, name: str, body: PreviewRequest, token: str
) -> tuple[str, str | None, _ArtifactScope]:
    async def current_scope() -> _ArtifactScope:
        return await _artifact_scope(
            ctx, name, prefix=body.prefix, agent=body.agent, session_id=body.session_id
        )

    def compile_document(scope: _ArtifactScope, view_limit: int) -> tuple[str, str | None]:
        incus = (ctx.deps.incus_factory or Incus)()
        deadline = time.monotonic() + 10
        published, entry = files.read_preview_entry(
            incus,
            name,
            body.path,
            uid=scope.uid,
            gid=scope.gid,
            limit=min(MAX_PREVIEW_BYTES, view_limit),
        )

        if published:
            revision = decode_revision(entry, scripts=body.scripts, view_limit=view_limit)
            return revision.html, revision.revision
        html = files.artifact_text(entry)

        async def asset_limit() -> int:
            await _check_preview_session(ctx, token)
            if await current_scope() != scope:
                raise HTTPException(404, detail={"code": "not_found"})
            return ctx.deps.files.max_view_mib * 1048576

        def read_asset(path: str, remaining: int) -> bytes:
            cap = anyio.from_thread.run(asset_limit)
            left = deadline - time.monotonic()
            if left <= 0:
                raise files.FileError("preview_timeout", 504)
            return files.read_artifact_bytes(
                incus,
                name,
                path,
                uid=scope.uid,
                gid=scope.gid,
                limit=min(cap, remaining),
                timeout=math.ceil(left),
            )

        return compile_preview(body.path, html, read_asset, scripts=body.scripts), None

    try:
        async with ctx.preview_builds:
            await _check_preview_session(ctx, token)
            scope = await current_scope()
            html, revision = await run_in_threadpool(
                compile_document, scope, ctx.deps.files.max_view_mib * 1048576
            )
            await _check_preview_session(ctx, token)
            if await current_scope() != scope:
                raise HTTPException(404, detail={"code": "not_found"})
    except (files.FileError, PreviewError) as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc
    return html, revision, scope


@router.post("/api/containers/{name}/files/artifact/frame")
async def issue_preview_frame(
    name: str, ctx: Context, auth: RequireSession, body: PreviewRequest, response: Response
) -> dict[str, str]:
    html, revision, scope = await _build_preview(ctx, name, body, auth.token)
    frame = Frame(
        html,
        auth.token,
        body.scripts,
        ctx.deps.monotonic() + 30,
        name,
        body.prefix,
        body.agent,
        body.session_id,
        scope.repo_prefix,
        scope.repo_root,
    )
    key = ctx.artifact_frames.issue(frame, ctx.deps.monotonic)
    if key is None:
        raise HTTPException(503, detail={"code": "preview_busy"})
    response.headers["Cache-Control"] = "no-store"
    mode = "scripts" if body.scripts else "static"
    result = {"url": f"/api/artifact-frame/{mode}/{key}"}
    if revision is not None:
        result["revision"] = revision
    return result


@router.get("/api/artifact-frame/{mode}/{key}")
async def preview_frame(mode: str, key: str, ctx: Context, request: Request) -> Response:
    missing = HTTPException(404, detail={"code": "not_found"})
    if mode not in ("scripts", "static") or request.headers.get("Sec-Fetch-Dest") != "iframe":
        raise missing
    frame = ctx.artifact_frames.consume(key, mode == "scripts", ctx.deps.monotonic)
    if frame is None or not ctx.deps.files.enabled:
        raise missing
    if ctx.deps.auth_enabled and (
        not await run_in_threadpool(ctx.sessions.is_active, frame.token)
        or await run_in_threadpool(ctx.session_lock.state, frame.token) == "locked"
    ):
        raise missing
    found = find_container(await ctx.snapshot(), frame.name, ctx.scope)
    if (
        found is None
        or found[0].prefix != frame.repo_prefix
        or str(found[0].repo_root) != frame.repo_root
        or found[1].state != "Running"
    ):
        raise missing
    if frame.session_id is not None:
        from jailbee.web.session_file_links import session_link_base

        assert frame.prefix is not None and frame.agent is not None
        base = await run_in_threadpool(
            session_link_base, ctx, frame.prefix, frame.agent, frame.session_id
        )
        if base is None or base.container != frame.name:
            raise missing
    return Response(frame.html, media_type="text/html", headers={"Cache-Control": "no-store"})


@router.get("/api/containers/{name}/files/entry")
async def file_entry(
    name: str,
    ctx: Context,
    _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
    show_hidden: bool = False,
) -> dict[str, object]:
    data = await _read(ctx, name, path, body=False)
    if data.kind == "directory":
        from jailbee.web.file_listing import list_directory

        found = find_container(await ctx.snapshot(), name, ctx.scope)
        if found is None or found[0].repo_root is None:
            raise HTTPException(404, detail={"code": "not_found"})
        try:
            uid, gid = await run_in_threadpool(files.container_identity, found[0].repo_root)
            listing = await run_in_threadpool(
                list_directory,
                (ctx.deps.incus_factory or Incus)(),
                name,
                data.path,
                uid=uid,
                gid=gid,
                limits=ctx.deps.files,
                show_hidden=show_hidden,
            )
        except files.FileError as exc:
            raise HTTPException(exc.status, detail={"code": exc.code}) from exc
        return {
            "path": data.path,
            "kind": "directory",
            "size": data.size,
            "mtime": data.mtime,
            **listing,
        }
    from jailbee.web.file_content import render_file

    result: dict[str, object] = {"path": data.path, "size": data.size, "mtime": data.mtime}
    if data.too_large:
        return {**result, "kind": "binary", "too_large": True}
    if data.kind == "pdf":
        return {**result, "kind": "pdf"}
    rendered = await run_in_threadpool(render_file, data.path, data.content, name)
    return {**result, **rendered}


@router.get("/api/containers/{name}/commits")
async def commit_entry(
    name: str,
    ctx: Context,
    _auth: RequireSession,
    rev: Annotated[str, Query(max_length=255)],
    file: Annotated[str | None, Query(max_length=4096)] = None,
    directory: Annotated[str | None, Query(max_length=4096)] = None,
) -> dict[str, object]:
    from jailbee.web.commits import CommitError, render_commit
    from jailbee.web.file_links import valid_path

    if not ctx.deps.files.enabled:
        raise HTTPException(404, detail={"code": "feature_disabled"})
    found = find_container(await ctx.snapshot(), name, ctx.scope)
    if found is None:
        raise HTTPException(404, detail={"code": "not_found"})
    group, container = found
    if container.state != "Running":
        raise HTTPException(409, detail={"code": "container_stopped"})
    if group.repo_root is None or not container.repo_dir:
        raise HTTPException(502, detail={"code": "configuration_error"})
    if directory is not None and (not valid_path(directory) or not directory.startswith("/")):
        raise HTTPException(422, detail={"code": "invalid_path"})
    try:
        uid, gid = await run_in_threadpool(files.container_identity, group.repo_root)
        return await run_in_threadpool(
            render_commit,
            (ctx.deps.incus_factory or Incus)(),
            name,
            directory if directory is not None else container.repo_dir,
            rev,
            uid=uid,
            gid=gid,
            limits=ctx.deps.files,
            file=file,
        )
    except (files.FileError, CommitError) as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from exc


@router.get("/api/containers/{name}/files/raw")
async def raw_file(
    name: str,
    ctx: Context,
    _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
    inline: bool = False,
) -> Response:
    from jailbee.web.file_content import image_type

    data = await _read(ctx, name, path, download=not inline)
    if data.too_large:
        raise HTTPException(413, detail={"code": "too_large"})
    media_type = image_type(data.path, data.content) if inline else None
    disposition = "inline" if media_type else "attachment"
    filename = quote(data.path.rsplit("/", 1)[-1], safe="")
    return Response(
        data.content,
        media_type=media_type or "application/octet-stream",
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{filename}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; frame-ancestors 'none'",
            "Cache-Control": "private, no-store",
        },
    )
