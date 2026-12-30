"""The web app factory. Everything the app touches comes in through `WebDeps`."""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.types import Scope

from jailbee.web.chat import run_model_changes
from jailbee.web.context import WebContext, WebDeps
from jailbee.web.origin_guard import HostPolicy, OriginGuard
from jailbee.web.routes import (
    auth_routes,
    container_routes,
    file_routes,
    lock_routes,
    new_container_routes,
    push_routes,
    repo_routes,
    ws_routes,
)
from jailbee.web.security_headers import SecurityHeaders

__all__ = ["WebDeps", "create_app"]

GZIP_MINIMUM_BYTES = 1024
GZIP_LEVEL = 6
"""Level 6 keeps most of level 9's ratio at a fraction of its time on a
multi-megabyte transcript."""


class DashboardStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if path in ("", ".", "index.html", "mermaid-renderer.html"):
            response.headers["Cache-Control"] = "no-cache"
        elif re.fullmatch(r"assets/.+-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+", path):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            # Sandboxed Mermaid modules have an opaque Origin: null. These are
            # public build artifacts only; never grant CORS to API responses.
            if path.endswith(".js"):
                response.headers["Access-Control-Allow-Origin"] = "*"
        return response


def create_app(deps: WebDeps) -> FastAPI:
    """A new app over ``deps``. Holds no state outside the returned object.

    Routes are mounted before the static app, which serves the built browser
    app at ``/`` when ``deps.static_dir`` is given. FastAPI's generated docs
    are off: nothing beyond the login endpoints is reachable unauthenticated.
    Every request passes `OriginGuard` (cross-site WebSocket and DNS rebinding)
    and every response gets `SecurityHeaders`. Responses are gzipped for a
    browser that accepts it (a large transcript is megabytes of JSON); already
    compressed types, such as images, are left as they are.
    """
    ctx = WebContext(deps)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        ctx.sessions.purge_expired()
        warm_up = asyncio.create_task(ctx.start_warm_up())
        push = asyncio.create_task(ctx.push_delivery.run())
        models = asyncio.create_task(run_model_changes(ctx))
        try:
            yield
        finally:
            ctx.transfers.close()
            await ctx.transfers.sends_finished()
            for task in (models, push):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        warm_up.cancel()
        ctx.stop_warm_up()
        ctx.follows.close()
        await ctx.menus.aclose()
        await ctx.latest_sessions.aclose()
        await ctx.hub.aclose()
        ctx.view_workers.close()

    app = FastAPI(
        title="JailBee",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        # JailBee does not collect native FastAPI telemetry.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.state.web = ctx
    app.add_middleware(
        GZipMiddleware,
        minimum_size=GZIP_MINIMUM_BYTES,
        compresslevel=GZIP_LEVEL,
        # Downloads: compressing them would drop the Content-Length that lets a
        # browser tell a broken transfer from a finished one.
        exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream"),
    )
    app.add_middleware(
        OriginGuard,
        policy=HostPolicy.of(
            auth_enabled=deps.auth_enabled,
            listen=deps.listen,
            allow_remote=deps.allow_unauthenticated_remote,
        ),
    )
    app.add_middleware(SecurityHeaders)

    @app.get("/api/mode")
    def mode(response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        return {"mode": "dashboard"}

    app.include_router(auth_routes.router)
    app.include_router(lock_routes.router)
    app.include_router(push_routes.router)
    app.include_router(ws_routes.router)
    app.include_router(repo_routes.router)
    app.include_router(new_container_routes.router)
    app.include_router(container_routes.router)
    app.include_router(file_routes.router)
    if deps.static_dir is not None:
        app.mount("/", DashboardStaticFiles(directory=deps.static_dir, html=True), name="static")
    return app
