"""File reader places a cited source line inside the drawer viewport."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect
from pytest import MonkeyPatch

from tests_e2e.server import E2EServer
from tests_e2e.test_file_drawer import open_files


def test_full_page_cited_range_is_visible(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    url = open_files(page, make_server, tmp_path, monkeypatch)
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
    page.goto(url.split("/#/")[0] + "/#/containers/alpha-c/files/repo/example.py?line=150-151")
    expect(page.locator('main [data-line="150"].selected')).to_be_visible()
    expect(page.locator('main [data-line="151"].selected')).to_be_visible()
    page.wait_for_function("""() => {
        const line = document.querySelector('main [data-line="150"].selected');
        if (!line) return false;
        const box = line.getBoundingClientRect();
        return box.top >= 0 && box.bottom <= window.innerHeight;
    }""")


# At 90 % the reader converts zoomed rectangles into scroll offsets; 100 %
# is the same code with a factor of 1.
@pytest.mark.parametrize("scale", [90])
def test_cited_line_is_visible(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    scale: int,
) -> None:
    url = open_files(page, make_server, tmp_path, monkeypatch)
    page.evaluate("scale => localStorage.setItem('jailbee.interfaceScale', String(scale))", scale)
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
    page.goto(url + "?file=%2Frepo%2Fexample.py&line=150")
    selected = page.locator('[data-line="150"].selected')
    expect(selected).to_be_visible()
    page.wait_for_function("""() => {
        const line = document.querySelector('[data-line="150"].selected');
        const dialog = line?.closest('[role="dialog"]');
        if (!dialog) return false;
        const a = line.getBoundingClientRect(), b = dialog.getBoundingClientRect();
        return a.top >= b.top && a.bottom <= b.bottom;
    }""")
