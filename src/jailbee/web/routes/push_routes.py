"""Authenticated per-login Web Push enrollment. No bearer secret enters a subscription."""

import asyncio

from fastapi import APIRouter, HTTPException, Response

from jailbee.web.deps import Context, RequireSession
from jailbee.web.push_subscriptions import PushSubscription

router = APIRouter(prefix="/api/push", tags=["push"])


def login_id(authed: RequireSession) -> int:
    if authed.session.id <= 0:
        raise HTTPException(status_code=403, detail="A logged-in device is required")
    return authed.session.id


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
