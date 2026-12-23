"""`/api/repos/{prefix}/sessions`: a repository's sessions, and one session."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Annotated
from urllib.parse import quote, urlencode

from anyio import to_thread
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from jailbee.agent_input import Outcome, sanitize_text
from jailbee.incus import Incus
from jailbee.transcripts.base import session_display_title
from jailbee.transcripts.claude import read_image
from jailbee.web import auth_admin, chat, files, model_choices, uploads
from jailbee.web.container_sessions import (
    find_container,
    live_session_containers,
    live_session_profile,
    live_session_state,
    session_containers,
)
from jailbee.web.deps import Context, RequireSession, request_session_token
from jailbee.web.download_links import (
    DownloadRequest,
    issue_ticket,
    redeem_ticket,
    stream_download,
)
from jailbee.web.downloads import Download, http_error
from jailbee.web.model_changes import ModelChangeResult
from jailbee.web.protocol import (
    ChatAvailability,
    EntryContent,
    MetaMode,
    SessionListView,
    SessionView,
    TranscriptView,
)
from jailbee.web.repo_sessions import SessionTranscript
from jailbee.web.session_file_links import session_link_base
from jailbee.web.transcript_render import (
    TAIL_PAGE,
    entry_content,
    latest_prompt,
    page_bounds,
    prompt_refs,
    render_entries,
)

if TYPE_CHECKING:
    from jailbee.state_service.protocol import Snapshot

router = APIRouter()

Before = Annotated[int | None, Query(ge=0)]
"""Cursor of an older page: the ``start`` of the page after it."""
Limit = Annotated[int, Query(ge=1, le=1_000_000)]
Until = Annotated[str | None, Query(max_length=512)]


class Page(BaseModel):
    """Which page of a transcript a request asks for (see `page_bounds`)."""

    before: int | None = None
    limit: int = TAIL_PAGE
    until: str | None = None


class QuestionMarkdown(BaseModel):
    title: str = Field(max_length=4096)
    body: str = Field(max_length=65536)
    options: list[Annotated[str, Field(max_length=4096)]] = Field(max_length=26)


class QuestionMarkdownRequest(BaseModel):
    questions: list[QuestionMarkdown] = Field(max_length=100)


@router.post("/api/questions/render")
def render_question_markdown(
    payload: QuestionMarkdownRequest, _auth: RequireSession
) -> dict[str, object]:
    from jailbee.web.markdown_render import render_inline_markdown, render_markdown

    return {
        "questions": [
            {
                "title_html": render_inline_markdown(q.title, links=False),
                "body_html": render_markdown(q.body),
                "option_html": [render_inline_markdown(option) for option in q.options],
            }
            for q in payload.questions
        ]
    }


@router.get("/api/repos/{prefix}/sessions")
async def repo_sessions(prefix: str, ctx: Context, _auth: RequireSession) -> SessionListView:
    # An excluded repository answers exactly as an unknown one does, and its
    # homes are never resolved.
    if ctx.scope.allows(prefix):
        await ctx.homes_ready()
    rows = (
        await run_in_threadpool(ctx.repo_sessions.list, prefix)
        if ctx.scope.allows(prefix)
        else None
    )
    if rows is None:
        raise HTTPException(status_code=404, detail="Unknown repository")
    snapshot = ctx.hub.latest()
    containers = await run_in_threadpool(
        session_containers, snapshot, prefix, ctx.deps.engine, rows
    )
    live = live_session_containers(snapshot, prefix)
    listed = {(r.agent, r.session_id) for r in rows}
    return SessionListView(
        # A just-started session has no transcript timestamp yet; keep it ahead
        # of recorded sessions rather than treating it as the oldest one.
        sessions=[
            SessionView(
                session_id=sid,
                agent=agent,
                title=_session_label(snapshot, prefix, agent, sid),
                title_is_fallback=True,
                last_activity=None,
                models=[],
                container=owner,
                live=True,
            )
            for (agent, sid), owner in live.items()
            if (agent, sid) not in listed
        ]
        + [
            SessionView(
                session_id=r.session_id,
                agent=r.agent,
                title=session_display_title(
                    r.agent,
                    live_session_profile(snapshot, prefix, r.agent, r.session_id),
                    r.title,
                    fallback=r.title_is_fallback,
                ),
                title_is_fallback=r.title_is_fallback,
                last_activity=r.last_activity,
                models=list(r.models),
                container=live.get(
                    (r.agent, r.session_id), containers.get((r.agent, r.session_id))
                ),
                live=(r.agent, r.session_id) in live,
            )
            for r in rows
        ]
    )


async def _transcript_view(
    ctx: Context,
    prefix: str,
    load: Callable[[], SessionTranscript | None],
    meta: MetaMode = "hidden",
    page: Page | None = None,
    *,
    subagent: bool = False,
    parent_session: str | None = None,
    subagent_id: str | None = None,
    live: tuple[str, str] | None = None,
) -> TranscriptView:
    """One page of a transcript; with ``live`` (agent, session id), a session
    that is live in the repository but has no transcript yet is an empty view."""
    # Unknown and excluded repositories, agents, sessions and subagents all
    # answer the same 404, so the answer reveals nothing about what exists.
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    await ctx.homes_ready(prefix)
    # Start the source for deep links without waiting for its first snapshot.
    subscriber = ctx.hub.attach()
    ctx.hub.detach(subscriber)

    page = page or Page()

    def build() -> TranscriptView | None:
        found = load()
        if found is None:
            return None
        start, stop = page_bounds(found.entries, page.before, page.limit, page.until)
        snapshot = ctx.hub.latest()
        profile = live_session_profile(
            snapshot, prefix, found.agent, parent_session or found.info.session_id
        )
        return TranscriptView(
            session_id=found.info.session_id,
            agent=found.agent,
            title=session_display_title(
                found.agent, profile, found.info.title, fallback=found.info.title_is_fallback
            ),
            title_is_fallback=found.info.title_is_fallback,
            last_activity=found.info.last_activity,
            models=list(found.info.models),
            profile=profile,
            entries=render_entries(
                found.entries,
                ctx.render_cache,
                meta,
                link_base=session_link_base(
                    ctx, prefix, found.agent, parent_session or found.info.session_id, subagent_id
                ),
                window=(start, stop),
                raw_from=latest_prompt(found.entries),
            ),
            start=start,
            prompts=prompt_refs(found.entries) if page.before is None else [],
            agent_state=None
            if subagent
            else live_session_state(ctx.hub.latest(), prefix, found.agent, found.info.session_id),
            offset=found.offset,
            chat=(
                ChatAvailability(
                    available=False, code="unsupported_agent", message="Subagent chat unavailable"
                )
                if subagent
                else chat.availability(ctx, prefix, found.agent, found.info.session_id)
            ),
        )

    view = await run_in_threadpool(build)
    if view is None and live is not None and await _live_here(ctx, prefix, *live):
        view = await run_in_threadpool(_awaiting_transcript, ctx, prefix, *live)
    if view is None:
        raise HTTPException(status_code=404, detail="Unknown session")
    return view


async def _live_here(ctx: Context, prefix: str, agent: str, session_id: str) -> bool:
    """Whether the snapshot's agent status names the session live in ``prefix``.

    The caller has already checked the repository's scope."""
    return (agent, session_id) in live_session_containers(await ctx.snapshot(), prefix)


def _session_label(snapshot: Snapshot | None, prefix: str, agent: str, session_id: str) -> str:
    profile = live_session_profile(snapshot, prefix, agent, session_id)
    return session_display_title(agent, profile)


def _awaiting_transcript(ctx: Context, prefix: str, agent: str, session_id: str) -> TranscriptView:
    """The empty view of a live session whose agent has not written anything yet."""
    return TranscriptView(
        session_id=session_id,
        agent=agent,
        title=_session_label(ctx.hub.latest(), prefix, agent, session_id),
        title_is_fallback=True,
        last_activity=None,
        models=[],
        entries=[],
        agent_state=live_session_state(ctx.hub.latest(), prefix, agent, session_id),
        chat=chat.availability(ctx, prefix, agent, session_id),
        awaiting_transcript=True,
    )


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}")
async def session_transcript(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    _auth: RequireSession,
    meta: MetaMode = "hidden",
    before: Before = None,
    limit: Limit = TAIL_PAGE,
    until: Until = None,
) -> TranscriptView:
    return await _transcript_view(
        ctx,
        prefix,
        lambda: ctx.repo_sessions.transcript(prefix, agent, session_id),
        meta,
        Page(before=before, limit=limit, until=until),
        live=(agent, session_id),
    )


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/images/{offset}/{block}/{digest}")
async def session_image(
    prefix: str,
    agent: str,
    session_id: str,
    offset: int,
    block: int,
    digest: str,
    ctx: Context,
    _auth: RequireSession,
    subagent: str | None = None,
    nested: int | None = None,
) -> Response:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown image")
    await ctx.homes_ready(prefix)
    located = await run_in_threadpool(
        ctx.repo_sessions.transcript_file, prefix, agent, session_id, subagent
    )
    image = None
    if located is not None and agent in ("claude", "claude-jb"):
        async with ctx.image_reads:
            image = await run_in_threadpool(read_image, located[1], offset, block, digest, nested)
    if image is None:
        raise HTTPException(status_code=404, detail="Unknown image")
    return Response(
        image[1],
        media_type=image[0],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


async def _attachment(
    ctx: Context, prefix: str, agent: str, session_id: str, path: str
) -> tuple[uploads.Delivery, tuple[int, int]]:
    """A sent attachment the caller may read now, and the user to read it as."""
    if not ctx.deps.files.enabled:
        raise HTTPException(404, detail={"code": "feature_disabled"})
    missing = HTTPException(404, detail={"code": "not_found"})
    if not ctx.scope.allows(prefix):
        raise missing
    record = await run_in_threadpool(
        uploads.delivery, ctx.deps.engine, prefix, agent, session_id, path
    )
    if record is None:
        raise missing
    await ctx.homes_ready(prefix)
    snapshot = await ctx.snapshot()
    exists = await run_in_threadpool(ctx.repo_sessions.transcript_exists, prefix, agent, session_id)
    if (
        not exists
        and live_session_containers(snapshot, prefix).get((agent, session_id)) != record.owner
    ):
        raise missing
    found = find_container(snapshot, record.owner, ctx.scope)
    if found is None or found[0].prefix != prefix or found[1].uuid != record.uuid:
        raise missing
    group, container = found
    if container.state != "Running":
        raise HTTPException(409, detail={"code": "container_stopped"})
    if group.repo_root is None:
        raise missing
    if record.size > ctx.deps.files.max_download_mib * 1048576:
        raise HTTPException(413, detail={"code": "too_large"})
    try:
        return record, await run_in_threadpool(files.container_identity, group.repo_root)
    except files.FileError as exc:
        raise http_error(exc) from exc


async def _attachment_content(
    ctx: Context, record: uploads.Delivery, identity: tuple[int, int], path: str
) -> files.FileData:
    """The verified attachment, for a preview."""
    if record.size > files.preview_limit(ctx.deps.files):
        raise HTTPException(413, detail={"code": "too_large"})
    try:
        return await run_in_threadpool(
            uploads.read,
            (ctx.deps.incus_factory or Incus)(),
            record.owner,
            path,
            uid=identity[0],
            gid=identity[1],
            size=record.size,
            digest=record.digest,
        )
    except files.FileError as exc:
        raise http_error(exc) from exc


async def _attachment_download(
    ctx: Context, prefix: str, agent: str, session_id: str, path: str
) -> Download:
    record, (uid, gid) = await _attachment(ctx, prefix, agent, session_id, path)
    return uploads.download(record, path, uid=uid, gid=gid)


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/attachments/entry")
async def attachment_entry(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
) -> dict[str, object]:
    from jailbee.web.file_content import is_pdf, render_file

    record, identity = await _attachment(ctx, prefix, agent, session_id, path)
    view = ctx.deps.files.max_view_mib * 1048576
    may_be_pdf = path.lower().endswith(".pdf")
    if record.size > (files.preview_limit(ctx.deps.files) if may_be_pdf else view):
        # Only its presence is checked here; a download verifies the content.
        unread = replace(record, digest="")
        try:
            info = await uploads.download(unread, path, uid=identity[0], gid=identity[1]).probe(
                (ctx.deps.incus_factory or Incus)(), ctx.transfers.stall_seconds
            )
        except files.FileError as exc:
            raise http_error(exc) from exc
        return {
            "path": path,
            "size": info.size,
            "mtime": info.mtime,
            "kind": "binary",
            "too_large": True,
        }
    data = await _attachment_content(ctx, record, identity, path)
    result: dict[str, object] = {"path": data.path, "size": data.size, "mtime": data.mtime}
    if is_pdf(data.path, data.content):
        return {**result, "kind": "pdf"}
    if data.size > view:
        return {**result, "kind": "binary", "too_large": True}
    return {**result, **await run_in_threadpool(render_file, data.path, data.content, record.owner)}


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/attachments/raw")
async def attachment_raw(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    _auth: RequireSession,
    path: Annotated[str, Query(max_length=4096)],
    inline: bool = False,
) -> Response:
    from jailbee.web.file_content import image_type

    if not inline:
        return stream_download(
            ctx, await _attachment_download(ctx, prefix, agent, session_id, path)
        )
    record, identity = await _attachment(ctx, prefix, agent, session_id, path)
    data = await _attachment_content(ctx, record, identity, path)
    media_type = image_type(data.path, data.content)
    disposition = "inline" if media_type else "attachment"
    filename = quote(data.path.rsplit("/", 1)[-1], safe="")
    return Response(
        data.content,
        media_type=media_type or "application/octet-stream",
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/api/repos/{prefix}/sessions/{agent}/{session_id}/attachments/download-ticket")
async def attachment_download_ticket(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    auth: RequireSession,
    body: DownloadRequest,
    response: Response,
) -> dict[str, str]:
    """As for a container file; the content is verified before the ticket is issued."""
    response.headers["Cache-Control"] = "no-store"
    download = await _attachment_download(ctx, prefix, agent, session_id, body.path)
    resource = ("attachment", prefix, agent, session_id, body.path)
    ticket = await issue_ticket(ctx, auth.token, resource, download)
    session = "/".join(quote(part, safe="") for part in (prefix, "sessions", agent, session_id))
    query = urlencode({"path": body.path, "ticket": ticket})
    return {"url": f"/api/repos/{session}/attachments/download?{query}"}


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/attachments/download")
async def attachment_download(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    path: Annotated[str, Query(max_length=4096)],
    ticket: Annotated[str, Query(max_length=128)],
) -> Response:
    await redeem_ticket(ctx, ticket, ("attachment", prefix, agent, session_id, path))
    return stream_download(ctx, await _attachment_download(ctx, prefix, agent, session_id, path))


class MessageRequest(BaseModel):
    text: str = Field(max_length=65536)

    @field_validator("text")
    @classmethod
    def nonblank(cls, value: str) -> str:
        value = sanitize_text(value)
        if not value.strip():
            raise ValueError("Message must not be blank")
        return value


class MessageResponse(BaseModel):
    code: str
    message: str


class ModelChoicesResponse(BaseModel):
    choices: list[model_choices.ModelChoice]


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/model-choices")
async def live_model_choices(
    prefix: str, agent: str, session_id: str, ctx: Context, _auth: RequireSession
) -> ModelChoicesResponse:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    if ctx.deps.agent_chat:
        await ctx.snapshot()
    choices = await run_in_threadpool(model_choices.choices_for, ctx, prefix, agent, session_id)
    return ModelChoicesResponse(choices=choices)


class ModelChangeRequest(BaseModel):
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}(?:\[1m\])?$")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    replaces: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class ModelChangeResponse(MessageResponse):
    model: str | None = None
    request_id: str | None = None
    last_confirmed_model: str | None = None


@router.post("/api/repos/{prefix}/sessions/{agent}/{session_id}/model-change")
async def change_model(
    prefix: str,
    agent: str,
    session_id: str,
    body: ModelChangeRequest,
    ctx: Context,
    auth: RequireSession,
) -> ModelChangeResponse:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    subscriber = ctx.hub.attach() if ctx.deps.agent_chat else None
    try:
        if subscriber is not None:
            await ctx.snapshot()
        loop = asyncio.get_running_loop()

        def request_change() -> ModelChangeResult:
            outcome = chat.change_model(
                ctx,
                (prefix, agent, session_id),
                body.model,
                auth.token,
                body.request_id,
                body.replaces,
            )
            if outcome.code in {"model_deferred", "model_awaiting"}:
                loop.call_soon_threadsafe(ctx.model_changes.wake.set)
            return outcome

        outcome = await run_in_threadpool(request_change)
        await run_in_threadpool(
            auth_admin.record_event,
            ctx.deps.engine,
            "agent_model_change",
            clock=ctx.deps.clock,
            method=outcome.code,
            device_name=auth.session.device_name,
            source=json.dumps(
                {"prefix": prefix, "agent": agent, "session_id": session_id, **body.model_dump()}
            ),
        )
        return ModelChangeResponse.model_validate(outcome, from_attributes=True)
    finally:
        if subscriber is not None:
            ctx.hub.detach(subscriber)


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/model-change")
async def model_change_status(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    _auth: RequireSession,
) -> ModelChangeResponse:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    if ctx.deps.agent_chat:
        await ctx.snapshot()
    outcome = await run_in_threadpool(chat.model_status, ctx, prefix, agent, session_id)
    return ModelChangeResponse.model_validate(outcome, from_attributes=True)


@router.delete("/api/repos/{prefix}/sessions/{agent}/{session_id}/model-change")
async def cancel_model_change(
    prefix: str,
    agent: str,
    session_id: str,
    request_id: str,
    ctx: Context,
    auth: RequireSession,
) -> ModelChangeResponse:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    outcome = await run_in_threadpool(
        chat.cancel_model, ctx, (prefix, agent, session_id), request_id, auth.token
    )
    await run_in_threadpool(
        auth_admin.record_event,
        ctx.deps.engine,
        "agent_model_cancel",
        clock=ctx.deps.clock,
        method=outcome.code,
        device_name=auth.session.device_name,
        source=json.dumps(
            {"prefix": prefix, "agent": agent, "session_id": session_id, "request_id": request_id}
        ),
    )
    return ModelChangeResponse.model_validate(outcome, from_attributes=True)


def _refuse_direct_model_message(text: str) -> None:
    lines = text.strip().splitlines()
    if lines and (
        lines[0].strip() == "/model"
        or (len(lines) == 1 and lines[0].split(maxsplit=1)[:1] == ["/model"])
    ):
        raise HTTPException(status_code=422, detail="Use the live model-change operation")


@router.post("/api/repos/{prefix}/sessions/{agent}/{session_id}/messages")
async def send_message(
    prefix: str,
    agent: str,
    session_id: str,
    request: Request,
    ctx: Context,
    auth: RequireSession,
) -> MessageResponse:
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    await ctx.homes_ready()
    if ctx.deps.agent_chat:
        await ctx.snapshot()
    found = await run_in_threadpool(ctx.repo_sessions.transcript_exists, prefix, agent, session_id)
    if not found and not await _live_here(ctx, prefix, agent, session_id):
        raise HTTPException(status_code=404, detail="Unknown session")
    attachments = []
    attachment_owner: str | None = None
    attachment_uuid: str | None = None
    if request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        if not ctx.deps.uploads.enabled:
            raise HTTPException(status_code=403, detail="Uploads are disabled")
        target = await run_in_threadpool(chat.target, ctx, prefix, agent, session_id)
        if isinstance(target, Outcome):
            outcome = target
            text = ""
        else:
            text, files = await uploads.parse(request, ctx.deps.uploads)
            try:
                text = sanitize_text(text)
                if len(text) > 65536 or (not text.strip() and not files):
                    raise HTTPException(status_code=422, detail="Invalid message text")
                if not files:
                    _refuse_direct_model_message(text)

                def deliver() -> Outcome:
                    nonlocal attachments, attachment_owner, attachment_uuid
                    if isinstance(current := chat.target(ctx, prefix, agent, session_id), Outcome):
                        return current
                    _, incus, owner = current
                    found_owner = find_container(ctx.hub.latest(), owner, ctx.scope)
                    if found_owner is not None and found_owner[0].prefix == prefix:
                        attachment_owner, attachment_uuid = owner, found_owner[1].uuid
                    try:
                        attachments = uploads.write(incus, owner, session_id, files)
                    except uploads.UploadWriteError as exc:
                        attachments = exc.attachments
                        return Outcome("upload_error", "Attachment write failed")
                    lines = "\n".join(f"[attachment: {item['path']}]" for item in attachments)
                    message = f"{text}\n\n{lines}" if lines and text.strip() else lines or text
                    return chat.send_to_target(current, session_id, message)

                outcome = await to_thread.run_sync(
                    chat.guarded_send,
                    ctx,
                    prefix,
                    agent,
                    session_id,
                    deliver,
                    limiter=ctx.transfers.upload_threads,
                )
            finally:
                for file in files:
                    file.file.close()
    else:
        try:
            body = MessageRequest.model_validate(await request.json())
        except (ValueError, ValidationError):
            raise HTTPException(status_code=422, detail="Invalid message") from None
        text = body.text
        _refuse_direct_model_message(text)
        outcome = await run_in_threadpool(
            chat.guarded_send,
            ctx,
            prefix,
            agent,
            session_id,
            lambda: chat.send(ctx, prefix, agent, session_id, text),
        )
    await run_in_threadpool(
        auth_admin.record_event,
        ctx.deps.engine,
        "agent_message",
        clock=ctx.deps.clock,
        method=outcome.code,
        device_name=auth.session.device_name,
        source=json.dumps(
            {
                "prefix": prefix,
                "agent": agent,
                "session_id": session_id,
                "text": text,
                "attachments": attachments,
                "owner": attachment_owner,
                "owner_uuid": attachment_uuid,
            }
        ),
    )
    if outcome.code == "upload_error":
        raise HTTPException(status_code=500, detail=outcome.message)
    return MessageResponse(code=outcome.code, message=outcome.message)


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/summary")
async def session_summary(
    prefix: str,
    agent: str,
    session_id: str,
    ctx: Context,
    request: Request,
    background: bool = False,
) -> SessionView:
    await run_in_threadpool(request_session_token, request, ctx, background=background)
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    await ctx.homes_ready()
    rows = await run_in_threadpool(ctx.repo_sessions.rows, prefix, [(agent, session_id)])
    row = rows.get((agent, session_id))
    if row is None:
        live = live_session_containers(await ctx.snapshot(), prefix)
        if (agent, session_id) not in live:
            raise HTTPException(status_code=404, detail="Unknown session")
        return SessionView(
            session_id=session_id,
            agent=agent,
            title=_session_label(ctx.hub.latest(), prefix, agent, session_id),
            title_is_fallback=True,
            last_activity=None,
            models=[],
            container=live[(agent, session_id)],
            live=True,
        )
    containers = await run_in_threadpool(
        session_containers, ctx.hub.latest(), prefix, ctx.deps.engine, [row]
    )
    return SessionView(
        session_id=row.session_id,
        agent=row.agent,
        title=session_display_title(
            row.agent,
            live_session_profile(ctx.hub.latest(), prefix, agent, session_id),
            row.title,
            fallback=row.title_is_fallback,
        ),
        title_is_fallback=row.title_is_fallback,
        last_activity=row.last_activity,
        models=list(row.models),
        container=live_session_containers(ctx.hub.latest(), prefix).get(
            (agent, session_id), containers.get((agent, session_id))
        ),
    )


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/subagents/{agent_id}")
async def subagent_transcript(
    prefix: str,
    agent: str,
    session_id: str,
    agent_id: str,
    ctx: Context,
    _auth: RequireSession,
    meta: MetaMode = "hidden",
    before: Before = None,
    limit: Limit = TAIL_PAGE,
    until: Until = None,
) -> TranscriptView:
    return await _transcript_view(
        ctx,
        prefix,
        lambda: ctx.repo_sessions.subagent_transcript(prefix, agent, session_id, agent_id),
        meta,
        Page(before=before, limit=limit, until=until),
        subagent=True,
        parent_session=session_id,
        subagent_id=agent_id,
    )


async def _entry_content(
    ctx: Context,
    prefix: str,
    load: Callable[[], SessionTranscript | None],
    entry_id: str,
    session_id: str,
    subagent_id: str | None = None,
) -> EntryContent:
    # The same 404 for an excluded repository, an unknown transcript and an
    # entry that carries no agent context. Only the requested entry is rendered.
    if not ctx.scope.allows(prefix):
        raise HTTPException(status_code=404, detail="Unknown session")
    await ctx.homes_ready(prefix)

    def build() -> str | None:
        found = load()
        if found is None:
            return None
        link_base = session_link_base(ctx, prefix, found.agent, session_id, subagent_id)
        return entry_content(found.entries, entry_id, ctx.render_cache, link_base=link_base)

    html = await run_in_threadpool(build)
    if html is None:
        raise HTTPException(status_code=404, detail="Unknown session")
    return EntryContent(id=entry_id, html=html)


@router.get("/api/repos/{prefix}/sessions/{agent}/{session_id}/entries/{entry_id}")
async def session_entry(
    prefix: str, agent: str, session_id: str, entry_id: str, ctx: Context, _auth: RequireSession
) -> EntryContent:
    return await _entry_content(
        ctx,
        prefix,
        lambda: ctx.repo_sessions.transcript(prefix, agent, session_id),
        entry_id,
        session_id,
    )


@router.get(
    "/api/repos/{prefix}/sessions/{agent}/{session_id}/subagents/{agent_id}/entries/{entry_id}"
)
async def subagent_entry(
    prefix: str,
    agent: str,
    session_id: str,
    agent_id: str,
    entry_id: str,
    ctx: Context,
    _auth: RequireSession,
) -> EntryContent:
    return await _entry_content(
        ctx,
        prefix,
        lambda: ctx.repo_sessions.subagent_transcript(prefix, agent, session_id, agent_id),
        entry_id,
        session_id,
        agent_id,
    )
