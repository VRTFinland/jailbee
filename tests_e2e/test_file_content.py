"""File reader places a cited source line inside the drawer viewport."""

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript


def test_cited_line_is_visible(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, _ = open_transcript(page, make_server, tmp_path)
    lines = [f"line {number}" for number in range(1, 201)]
    page.route(
        "**/api/containers/*/files/entry?*",
        lambda route: route.fulfill(
            json={
                "path": "/repo/example.py",
                "kind": "text",
                "size": 1000,
                "mtime": 0,
                "text": "\n".join(lines),
                "lines": lines,
            }
        ),
    )
    page.goto(
        f"{server.url}/#/repos/work/sessions/claude/{SESSION}?file=%2Frepo%2Fexample.py&line=150"
    )
    selected = page.locator('[data-line="150"].selected')
    expect(selected).to_be_visible()
    page.wait_for_function("""() => {
        const line = document.querySelector('[data-line="150"].selected');
        const dialog = line?.closest('[role="dialog"]');
        if (!dialog) return false;
        const a = line.getBoundingClientRect(), b = dialog.getBoundingClientRect();
        return a.top >= b.top && a.bottom <= b.bottom;
    }""")
