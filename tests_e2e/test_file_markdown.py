"""Markdown file links navigate within the drawer and local images load."""

import re
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, Route, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript


def test_markdown_sibling_and_image(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, _ = open_transcript(page, make_server, tmp_path)

    def entry(route: Route) -> None:
        path = route.request.url
        if "diagram.png" in path:
            data = {"path": "/repo/diagram.png", "kind": "image", "size": 8, "mtime": 0}
        elif "sibling.md" in path:
            data = {
                "path": "/repo/sibling.md",
                "kind": "markdown",
                "size": 7,
                "mtime": 0,
                "html": "<p>Sibling document</p>",
            }
        else:
            data = {
                "path": "/repo/readme.md",
                "kind": "markdown",
                "size": 8,
                "mtime": 0,
                "html": (
                    '<p><a href="#" data-container-file="/repo/sibling.md">Sibling</a>'
                    '<img alt="diagram" data-container-image="/repo/diagram.png"></p>'
                ),
            }
        route.fulfill(json=data)

    page.route("**/api/containers/*/files/entry?*", entry)
    page.route(
        "**/api/containers/*/files/raw?*",
        lambda route: route.fulfill(
            content_type="image/png", body=bytes.fromhex("89504e470d0a1a0a")
        ),
    )
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}?file=%2Frepo%2Freadme.md")
    image = page.get_by_alt_text("diagram")
    expect(image).to_have_attribute("src", re.compile(r"^blob:"))
    page.get_by_role("link", name="Sibling").click()
    expect(page.get_by_text("Sibling document")).to_be_visible()
