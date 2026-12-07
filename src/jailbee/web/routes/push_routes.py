"""Authenticated per-login Web Push enrollment. No bearer secret enters a subscription."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jailbee.web.deps import (
    Context,
    RequireSession,
    bearer_token,
    require_session,
    require_session_even_locked,
)
from jailbee.web.push_subscriptions import PushSubscription

router = APIRouter(prefix="/api/push", tags=["push"])


def login_id(authed: RequireSession) -> int:
    if authed.session.id <= 0:
        raise HTTPException(status_code=403, detail="A logged-in device is required")
    return authed.session.id


class PushDismissal(BaseModel):
    tag: str = Field(min_length=1, max_length=4096)
    proof: str = Field(max_length=64)


def enforce_bearer_lock(request: Request, ctx: Context) -> None:
    """A bearer-authenticated caller must still pass the ordinary screen lock."""
    if bearer_token(request) is not None:
        require_session(require_session_even_locked(request, ctx), ctx)


@router.post("/dismiss", status_code=204, dependencies=[Depends(enforce_bearer_lock)])
async def dismiss(body: PushDismissal, ctx: Context) -> Response:
    # The worker has no login token: the delivery proof authenticates precisely
    # one displayed notification from a live subscribed login.
    if not await ctx.push_delivery.dismiss(body.tag, body.proof):
        raise HTTPException(status_code=403, detail="Invalid notification dismissal")
    return Response(status_code=204)


@router.get("/key")
def public_key(authed: RequireSession, ctx: Context, response: Response) -> dict[str, str]:
    login_id(authed)
    response.headers["Cache-Control"] = "no-store"
    return {"public_key": ctx.push_keys.public_key()}


@router.get("/subscription")
def subscription_status(
    authed: RequireSession, ctx: Context, response: Response
) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    return {"subscribed": ctx.push_subscriptions.get(login_id(authed)) is not None}


@router.put("/subscription")
async def subscribe(
    body: PushSubscription, authed: RequireSession, ctx: Context
) -> dict[str, bool]:
    await asyncio.to_thread(ctx.push_subscriptions.put, login_id(authed), body)
    ctx.push_delivery.enrolled()
    return {"subscribed": True}


@router.delete("/subscription")
def unsubscribe(authed: RequireSession, ctx: Context) -> dict[str, bool]:
    ctx.push_subscriptions.delete(login_id(authed))
    return {"subscribed": False}
