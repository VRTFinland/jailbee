"""Browser hardening headers on every HTTP response, as one ASGI middleware.

The session token lives in `localStorage` and transcripts render through
`v-html`, so the policy allows only what the built app ships: scripts,
styles, the manifest, icons and the `/api/ws` socket, all from the page's
own origin (CSP3 `'self'` covers same-origin `ws:`/`wss:`). The Vite build
inlines no script or style and the server-rendered HTML carries classes, not
`style` attributes, so no `'unsafe-inline'`. Reka UI's SelectViewport injects one
fixed scrollbar stylesheet, allowed by its exact hash (the Chrome overlay tests
catch changes to that stylesheet when upgrading Reka UI). `frame-src` permits
blob URLs for the client-typed PDF viewer iframe, which cannot use `sandbox`
because sandboxed frames do not run the PDF plugin. `frame-ancestors` (and the older
`X-Frame-Options`) stop framing, `nosniff` stops type sniffing, and
`no-referrer` keeps URLs out of other sites' logs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "worker-src 'self'",
        "img-src 'self' blob:",
        "frame-src 'self' blob:",
        # Reka UI SelectViewport's fixed scrollbar CSS (reka-ui 2.11.0).
        # A hash permits exactly that stylesheet, not arbitrary inline styles.
        "style-src 'self' 'sha256-60LHlRjW/B3CtzIoE/Lf1/NEDvko9efWMFaGVhHu/cs='",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

# Mermaid measures styled SVG in a dedicated opaque-origin frame. Only this
# shipped document may use inline styles; it has no network, storage or app DOM.
MERMAID_SECURITY_POLICY = "; ".join(
    (
        "sandbox allow-scripts",
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'unsafe-inline'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    )
)


def artifact_policy(scripts: bool) -> bytes:
    return "; ".join(
        (
            "sandbox allow-scripts" if scripts else "sandbox",
            "default-src 'none'",
            "script-src 'unsafe-inline' data:" if scripts else "script-src 'none'",
            "style-src 'unsafe-inline' data:",
            "img-src data:",
            "font-src data:",
            "connect-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
            "frame-ancestors 'self'",
        )
    ).encode()


HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
)


class SecurityHeaders:
    """Add `HEADERS` to every HTTP response of the wrapped app."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                names = {name for name, _ in HEADERS}
                kept = [(k, v) for k, v in message.get("headers", []) if k.lower() not in names]
                headers = list(HEADERS)
                if scope.get("path") == "/mermaid-renderer.html":
                    overrides = {
                        b"content-security-policy": MERMAID_SECURITY_POLICY.encode(),
                        b"x-frame-options": b"SAMEORIGIN",
                    }
                    headers = [(k, overrides.get(k, v)) for k, v in headers]
                # Only a successfully authorized frame gets the preview policy.
                path = scope.get("path", "")
                if path.startswith("/api/artifact-frame/") and message["status"] == 200:
                    scripts = path.startswith("/api/artifact-frame/scripts/")
                    overrides = {
                        b"content-security-policy": artifact_policy(scripts),
                        b"x-frame-options": b"SAMEORIGIN",
                    }
                    headers = [(k, overrides.get(k, v)) for k, v in headers]
                    headers.append((b"x-dns-prefetch-control", b"off"))
                if (
                    path.startswith("/api/containers/")
                    and path.endswith(("/files/raw", "/files/download"))
                ) or (
                    path.startswith("/api/repos/")
                    and path.endswith(("/attachments/raw", "/attachments/download"))
                ):
                    headers = [
                        (
                            k,
                            b"sandbox; default-src 'none'; frame-ancestors 'none'"
                            if k == b"content-security-policy"
                            else v,
                        )
                        for k, v in headers
                    ]
                message = {**message, "headers": [*kept, *headers]}
            await send(message)

        await self.app(scope, receive, send_with_headers)
