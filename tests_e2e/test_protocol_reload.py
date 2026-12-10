"""A stale cached client must not reload indefinitely on protocol mismatch."""

from __future__ import annotations

import json

from playwright.sync_api import Page, WebSocketRoute, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, wait_for_browser_event
from tests_e2e.server import E2EServer


def test_a_second_server_upgrade_after_a_good_reload_reloads_again(
    server: E2EServer, page: Page
) -> None:
    closes: list[int | None] = []
    documents: list[str] = []
    stale = True
    links: list[tuple[WebSocketRoute, WebSocketRoute]] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        links.append((route, upstream))

        def stale_auth(message: str | bytes) -> None:
            payload = json.loads(message)
            if stale and payload["type"] == "auth":
                payload["v"] = -1
            upstream.send(json.dumps(payload))

        def closed(code: int | None, reason: str | None) -> None:
            nonlocal stale
            if code is not None:
                closes.append(code)
            if code == 4002:
                # The reload this close triggers fetches current assets.
                stale = False
            route.close(code=code, reason=reason)

        route.on_message(stale_auth)
        upstream.on_close(closed)

    page.route_web_socket("**/api/ws", connect)
    page.on(
        "request",
        lambda request: (
            documents.append(request.url) if request.resource_type == "document" else None
        ),
    )
    server.push(snapshot_of(repo_group("work", container("work-first", "work"))))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("link", name="first", exact=True)).to_be_visible()
    assert closes == [4002]
    assert len(documents) == 2

    # The server is upgraded again: the live socket drops and the client,
    # still holding the previous assets, reconnects as a stale client.
    stale = True
    route, upstream = links[-1]
    upstream.close(code=1012, reason="restart")
    route.close(code=1012, reason="restart")
    # Playwright delivers route and request events only while it is called.
    wait_for_browser_event(page, lambda: len(documents) >= 3, "second reload", seconds=10)
    server.push(snapshot_of(repo_group("work", container("work-second", "work"))))
    expect(page.get_by_role("link", name="second", exact=True)).to_be_visible()
    expect(page.get_by_role("alert")).to_have_count(0)
    assert closes == [4002, 4002]
    assert len(documents) == 3
