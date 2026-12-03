"""Real drawer navigation, responsive sheets and independent file page turns."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import pytest
from playwright.sync_api import expect

from jailbee.agent_status import AgentSummary
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer

SID = "33333333-3333-4333-8333-333333333333"
ROOT = "/home/dev/repo"


def open_files(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> str:
    from jailbee.config import Config
    from jailbee.web import files

    cfg = Config()
    cfg = cfg.model_copy(
        update={"container_user": cfg.container_user.model_copy(update={"uid": 1000, "gid": 1000})}
    )
    monkeypatch.setattr(files, "load_repo_config", lambda path: cfg)
    home = tmp_path / "agent-home"
    project = home / "projects" / "-home-dev-repo"
    project.mkdir(parents=True)
    records = [
        {"uuid": "u", "type": "user", "message": {"role": "user", "content": "Read files"}},
        {
            "uuid": "a",
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": "[First file](docs/one.md) [Second file](docs/two.md#L42)",
                    }
                ],
            },
        },
    ]
    (project / f"{SID}.jsonl").write_text(
        "".join(json.dumps({**record, "sessionId": SID, "cwd": ROOT}) + "\n" for record in records)
    )
    content = ("# File heading\n\n" + "A readable paragraph.\n\n" * 200).encode()

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            assert kwargs["uid"] != 0
            if cmd[3].endswith("# metadata"):
                return "\0".join(
                    ["ok", cmd[4], "file", str(len(content)), "1700000000", ""]
                ).encode()
            return content

    server = make_server(
        agent_homes=lambda prefix: [("claude", home)], incus_factory=FileIncus, agent_chat=False
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SID,))
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", agent_status=(summary,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    url = f"{server.url}/#/repos/alpha/sessions/claude/{SID}"
    page.goto(url)
    expect(page.get_by_role("link", name="First file", exact=True)).to_be_visible()
    return url


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_file_header_covers_drawer_and_ancestor_navigation(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    header = drawer.locator(".file-header")
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    drawer.evaluate("el => el.scrollTop = 500")
    assert drawer.evaluate("el => el.scrollTop") > 0
    edges = header.evaluate(
        "el => { const h = el.getBoundingClientRect(), "
        "d = el.closest('[role=dialog]').getBoundingClientRect(); "
        "return [h.left - d.left, d.right - h.right] }"
    )
    assert all(abs(edge) <= 2 for edge in edges)
    drawer.get_by_role("button", name="Ancestor directories").click()
    page.get_by_role("menuitem", name=f"{ROOT}/docs", exact=True).click()
    expect(page.get_by_role("dialog", name=f"{ROOT}/docs", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_minimize_next_link_history_and_deep_link(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
) -> None:
    # Touch-target sizes are unscaled CSS pixels; the scale has its own suite.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 800})
    url = open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First file", exact=True).click()
    first = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(first).to_be_visible()
    for control in (
        first.get_by_role("navigation", name="File breadcrumb").get_by_role("button").all()
    ):
        box = control.bounding_box()
        # Transformed drawer coordinates can round just below the CSS minimum.
        expect(control).to_have_css("min-width", "44px")
        expect(control).to_have_css("min-height", "44px")
        assert box is not None and box["width"] >= 43.99 and box["height"] >= 43.99
    expect(first).to_have_attribute("data-placement", "sheet" if width == 390 else "drawer")
    expect(first).to_have_attribute("data-size", "maximized" if width == 390 else "normal")
    first.get_by_role("button", name="Minimize dialog").click()
    bar = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(bar).not_to_have_attribute("aria-modal", "true")
    page.get_by_role("link", name="Second file", exact=True).click()
    second = page.get_by_role("dialog", name=f"{ROOT}/docs/two.md", exact=True)
    # A docked desktop panel leaves the page usable; the phone sheet is modal.
    if width == 390:
        expect(second).to_have_attribute("aria-modal", "true")
    else:
        expect(second).not_to_have_attribute("aria-modal", "true")
    expect(second.locator('[data-line="42"]')).to_contain_class("file-line selected")
    page.go_back()
    expect(first).to_be_visible()
    page.go_back()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.go_forward()
    expect(first).to_be_visible()
    page.goto(url + "?" + urlencode({"file": f"{ROOT}/docs/two.md", "line": "42"}))
    expect(second).to_be_visible()
    expect(second.locator('[data-line="42"]')).to_contain_class("file-line selected")
    if width == 1280:
        second.get_by_role("button", name="Maximize dialog").click()
        expect(second).to_have_attribute("data-size", "maximized")
        page.reload()
        expect(second).to_have_attribute("data-size", "maximized")


def test_eink_file_pages_preserve_transcript_and_restore_scroll(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    open_files(page, make_server, tmp_path, monkeypatch)
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    transcript_y = page.evaluate("window.scrollY")
    drawer.get_by_role("button", name="Next file page").click()
    page.wait_for_function(
        "() => document.querySelector('[role=dialog]:not([data-size=minimized])').scrollTop > 0"
    )
    first_page_y = drawer.evaluate("el => el.scrollTop")
    drawer.press("PageDown")
    assert drawer.evaluate("el => el.scrollTop") > first_page_y
    drawer.press("PageUp")
    assert abs(drawer.evaluate("el => el.scrollTop") - first_page_y) < 2
    drawer.get_by_role("button", name="Minimize dialog").click()
    page.get_by_role("button", name="Restore dialog", exact=True).click()
    expect(drawer).to_have_attribute("data-size", "normal")
    assert abs(drawer.evaluate("el => el.scrollTop") - first_page_y) < 2
    drawer.get_by_role("button", name="Close dialog").click()
    assert abs(page.evaluate("window.scrollY") - transcript_y) < 2
