"""An e-ink page is paper-coloured to the bottom of the viewport, however short its content."""

from __future__ import annotations

import re
from collections.abc import Callable
from io import BytesIO

import pytest
from PIL import Image
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.fixture
def short_server(make_server: Callable[..., E2EServer]) -> E2EServer:
    server = make_server()
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    return server


def stored_choices(page: Page, theme: str, profile: str) -> None:
    page.evaluate(
        "([t, p]) => { localStorage.setItem('jailbee.theme', t); "
        "localStorage.setItem('jailbee.displayProfile', p) }",
        [theme, profile],
    )


@pytest.mark.parametrize(
    ("theme", "profile"),
    [("eink", "eink"), ("light", "eink"), ("dark", "eink")],
    ids=["eink-theme", "light-theme-eink-profile", "stored-dark-eink-profile"],
)
@pytest.mark.parametrize("path", ["/"], ids=["front-page"])
def test_short_eink_page_is_paper_to_the_bottom(
    page: Page, short_server: E2EServer, theme: str, profile: str, path: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 1400})
    log_in_with_pin(page, short_server.url, short_server.pin.current)
    stored_choices(page, theme, profile)
    page.goto(f"{short_server.url}/#{path}")
    page.reload()
    expect(page.locator(".title-bar")).to_be_visible()
    page.evaluate("document.fonts.ready")
    metrics = page.evaluate("({sh: document.documentElement.scrollHeight, ih: innerHeight})")
    assert metrics["sh"] <= metrics["ih"], metrics
    paper = tuple(
        int(n)
        for n in re.findall(
            r"\d+", page.evaluate("getComputedStyle(document.body).backgroundColor")
        )[:3]
    )
    shot = Image.open(BytesIO(page.screenshot())).convert("RGB")
    width, height = shot.size
    bottom = [
        shot.getpixel((x, y)) for y in (height - 1, height - 40) for x in (5, width // 2, width - 5)
    ]
    assert all(pixel == paper for pixel in bottom), bottom
