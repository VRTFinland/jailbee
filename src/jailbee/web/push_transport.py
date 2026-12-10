"""The only push-provider network boundary: encrypted, bounded, never redirects."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import requests
from pywebpush import WebPushException, webpush  # type: ignore[import-untyped]  # Library ships no typing metadata.

from jailbee.web.push_keys import VapidKeys
from jailbee.web.push_subscriptions import PushSubscription, validate_endpoint

PushSend = Callable[[PushSubscription, dict[str, Any], VapidKeys, dict[str, str]], None]


class PushDeliveryError(Exception):
    def __init__(self, status: int | None = None) -> None:
        super().__init__("Push provider delivery failed")
        self.status = status


class NoRedirectSession(requests.Session):
    def request(
        self, method: str, url: str | bytes, *args: Any, **kwargs: Any
    ) -> requests.Response:
        validate_endpoint(url.decode("ascii") if isinstance(url, bytes) else url)
        kwargs["allow_redirects"] = False
        return super().request(method, url, *args, **kwargs)


def send_push(
    subscription: PushSubscription,
    payload: dict[str, Any],
    keys: VapidKeys,
    headers: dict[str, str] | None = None,
) -> None:
    keys.public_key()
    try:
        with NoRedirectSession() as session:
            session.trust_env = False
            response = webpush(
                subscription_info=subscription.model_dump(exclude_none=True),
                data=json.dumps(payload),
                vapid_private_key=str(keys.path),
                vapid_claims={"sub": "mailto:notifications@localhost"},
                content_encoding="aes128gcm",
                timeout=10,
                ttl=300,
                headers=headers,
                requests_session=session,
            )
        if not isinstance(response, requests.Response) or not 200 <= response.status_code < 300:
            raise PushDeliveryError(getattr(response, "status_code", None))
    except WebPushException as exc:
        raise PushDeliveryError(getattr(exc.response, "status_code", None)) from None
    except requests.RequestException:
        raise PushDeliveryError() from None
