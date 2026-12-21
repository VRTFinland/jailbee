"""E-ink file paging uses the reader's configured overlapping page step."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests_e2e.test_file_drawer import ROOT, open_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer


@pytest.mark.parametrize("width", [390, 1280])
def test_drawer_page_step_and_independent_transcript(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_files(page, make_server, tmp_path, monkeypatch)
    page.evaluate("""() => {
        localStorage.setItem('jailbee.displayProfile', 'eink');
        localStorage.setItem('jailbee.pageStep', '50');
        localStorage.setItem('jailbee.interfaceScale', '125');
    }""")
    page.reload()
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    expect(drawer.get_by_role("button", name="Next file page")).to_be_attached()
    # The loading label can wrap on phones and change the readable height.
    expect(drawer.get_by_role("status").filter(has_text="1 / 3")).to_be_visible()
    drawer.evaluate("el => { el.scrollTop = 0 }")
    geometry = drawer.evaluate("""el => ({
        height: el.getBoundingClientRect().height,
        header: el.querySelector('.file-header').getBoundingClientRect().height,
        zoom: parseFloat(getComputedStyle(document.documentElement).zoom) || 1
    })""")
    transcript = page.evaluate("window.scrollY")
    page.keyboard.press("m")
    moved = drawer.evaluate("el => el.scrollTop")
    assert moved == pytest.approx(
        (geometry["height"] - geometry["header"]) / geometry["zoom"] / 2, abs=2
    )
    assert page.evaluate("window.scrollY") == transcript
    page.keyboard.press("PageUp")
    assert drawer.evaluate("el => el.scrollTop") == 0
    page.keyboard.press("PageDown")
    assert drawer.evaluate("el => el.scrollTop") == pytest.approx(moved, abs=1)
    page.keyboard.press("n")
    assert drawer.evaluate("el => el.scrollTop") == 0
    drawer.get_by_role("button", name="Next file page").click()
    assert drawer.evaluate("el => el.scrollTop") == pytest.approx(moved, abs=1)
    drawer.get_by_role("button", name="Previous file page").click()
    assert drawer.evaluate("el => el.scrollTop") == 0


def test_full_page_file_uses_reader_shortcuts(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    open_files(page, make_server, tmp_path, monkeypatch)
    page.evaluate("""() => {
        localStorage.setItem('jailbee.displayProfile', 'eink');
        localStorage.setItem('jailbee.pageStep', '50');
    }""")
    page.goto(page.url.split("/#")[0] + "/#/containers/alpha-c/files/home/dev/repo/docs/one.md")
    page.reload()
    expect(page.get_by_role("heading", name="File heading")).to_be_visible()
    expect(page.get_by_role("button", name="Next page")).to_be_attached()
    expected_step = page.evaluate("""() => Math.floor((
        innerHeight -
        document.querySelector('.file-page-header').getBoundingClientRect().bottom
    ) / 2)""")
    page.keyboard.press("m")
    assert page.evaluate("window.scrollY") == pytest.approx(expected_step, abs=1)
    page.keyboard.press("n")
    assert page.evaluate("window.scrollY") == 0
    page.goto(page.url + "?file=%2Fhome%2Fdev%2Frepo%2Fdocs%2Fone.md")
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    drawer.get_by_role("button", name="Minimize dialog").click()
    page.keyboard.press("m")
    assert page.evaluate("window.scrollY") == pytest.approx(expected_step, abs=1)
    page.keyboard.press("n")
    assert page.evaluate("window.scrollY") == 0
