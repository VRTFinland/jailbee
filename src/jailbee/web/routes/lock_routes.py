"""The caller's screen lock (#206): status, turn on, change, remove, Lock now, unlock, activity.

Status, unlock and log out are the only session routes a locked session may
use (`deps.require_session` answers 423 elsewhere). With login off there is
no stored session to lock, so every lock route refuses with 409.

A PIN is a plain string here and is validated by `SessionLock`. A body that
does not even parse is answered with a fixed 422 (`_NoEchoRoute`): FastAPI's
own would echo the submitted values, PINs included, back.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from jailbee.web.deps import Authed, Context, require_session, require_session_even_locked
from jailbee.web.session_lock import (
    DEFAULT_IDLE_SECONDS,
    LockConflictError,
    LockError,
    LockState,
    NoSessionError,
    PinResult,
)


class _NoEchoRoute(APIRoute):
    """Answers a request that fails validation with a fixed 422 that names no
    field and carries no input: the inputs here are PINs."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={"detail": "Malformed request"},
                )

        return route


router = APIRouter(prefix="/api/session/lock", tags=["lock"], route_class=_NoEchoRoute)


def _login_on(ctx: Context) -> None:
    if not ctx.deps.auth_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="The screen lock needs login turned on"
        )


def _locked_ok(
    ctx: Context, authed: Annotated[Authed, Depends(require_session_even_locked)]
) -> Authed:
    _login_on(ctx)
    return authed


def _unlocked(ctx: Context, authed: Annotated[Authed, Depends(require_session)]) -> Authed:
    _login_on(ctx)
    return authed


LockSessionEvenLocked = Annotated[Authed, Depends(_locked_ok)]
LockSession = Annotated[Authed, Depends(_unlocked)]


class LockStatusResponse(BaseModel):
    state: LockState
    idle_seconds: int | None
    forced: bool
    """Locked by Lock now, not by idle time."""
    device_name: str


class LockConfigure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: str
    idle_seconds: int = DEFAULT_IDLE_SECONDS


class LockUnlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: str


class LockChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_pin: str
    new_pin: str | None = None
    idle_seconds: int | None = None


class LockClear(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_pin: str


def _refusal(exc: LockError) -> HTTPException:
    if isinstance(exc, NoSessionError):
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid token"
        )
    if isinstance(exc, LockConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _status(ctx: Context, authed: Authed) -> LockStatusResponse:
    found = ctx.session_lock.status(authed.token)
    if found is None:
        raise _refusal(NoSessionError())
    return LockStatusResponse(
        state=found.state,
        idle_seconds=found.idle_seconds,
        forced=found.forced,
        device_name=authed.session.device_name,
    )


@router.get("")
def lock_status(authed: LockSessionEvenLocked, ctx: Context) -> LockStatusResponse:
    return _status(ctx, authed)


@router.post("")
def configure_lock(body: LockConfigure, authed: LockSession, ctx: Context) -> LockStatusResponse:
    try:
        ctx.session_lock.configure(authed.token, body.pin, body.idle_seconds)
    except LockError as exc:
        raise _refusal(exc) from None
    return _status(ctx, authed)


@router.post("/now")
def lock_now(authed: LockSession, ctx: Context) -> LockStatusResponse:
    try:
        ctx.session_lock.lock_now(authed.token)
    except LockError as exc:
        raise _refusal(exc) from None
    return _status(ctx, authed)


def _source(request: Request) -> str:
    return request.client.host if request.client is not None else ""


@router.post("/activity")
def activity(authed: LockSession, ctx: Context) -> LockStatusResponse:
    """The browser reports real interaction (pointer, key, scroll, touch). The
    only route that moves the idle time: requests of any other kind never do."""
    try:
        ctx.session_lock.touch(authed.token)
    except LockError as exc:
        raise _refusal(exc) from None
    return _status(ctx, authed)


def _pin_outcome(result: PinResult) -> JSONResponse | None:
    """The refusal a failed PIN check answers with; None when the PIN was right."""
    if result.revoked:
        # The session is gone: answer as logged out, saying why.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="lock_revoked")
    if result.ok:
        return None
    counts = {
        "attempts_remaining": result.attempts_remaining,
        "retry_after": result.retry_after,
    }
    if not result.checked:
        # Refused before the PIN was checked: the wait was not over.
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": "backoff", **counts},
            headers={"Retry-After": str(math.ceil(result.retry_after))},
        )
    # 403, not 401: a 401 tells the browser its token is gone.
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN, content={"detail": "wrong_pin", **counts}
    )


@router.post("/unlock", response_model=None)
def unlock(
    body: LockUnlock, authed: LockSessionEvenLocked, ctx: Context, request: Request
) -> LockStatusResponse | JSONResponse:
    try:
        result = ctx.session_lock.unlock(authed.token, body.pin, source=_source(request))
    except LockError as exc:
        raise _refusal(exc) from None
    return _pin_outcome(result) or _status(ctx, authed)


@router.post("/change", response_model=None)
def change_lock(
    body: LockChange, authed: LockSession, ctx: Context, request: Request
) -> LockStatusResponse | JSONResponse:
    """New PIN, new idle time or both, with the current PIN."""
    try:
        result = ctx.session_lock.change(
            authed.token,
            body.current_pin,
            body.new_pin,
            body.idle_seconds,
            source=_source(request),
        )
    except LockError as exc:
        raise _refusal(exc) from None
    return _pin_outcome(result) or _status(ctx, authed)


@router.post("/remove", response_model=None)
def remove_lock(
    body: LockClear, authed: LockSession, ctx: Context, request: Request
) -> LockStatusResponse | JSONResponse:
    """Remove the lock, with the current PIN."""
    try:
        result = ctx.session_lock.clear(authed.token, body.current_pin, source=_source(request))
    except LockError as exc:
        raise _refusal(exc) from None
    return _pin_outcome(result) or _status(ctx, authed)
