"""The file panel sits between the title bar and the composer, measured in Chrome."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import Mock

from playwright.sync_api import expect

from jailbee.accounts.adapters.base import get_adapter
from jailbee.config import Config, resolve_agents_raw
from tests_e2e.test_file_drawer import ROOT, SID, open_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Locator, Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer

BOX = (
    "e => { const b = e.getBoundingClientRect();"
    " return {top: b.top, bottom: b.bottom, left: b.left, right: b.right}; }"
)
SETTLED = "e => e.getAnimations().length === 0"


def chat_server(
    make_server: Callable[..., E2EServer], tmp_path: Path, monkeypatch: MonkeyPatch
) -> Callable[..., E2EServer]:
    """A server whose chat is available, so the composer renders beside open files."""
    live = tmp_path / "live" / "sessions"
    live.mkdir(parents=True)
    (live / "session.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SID})
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live.parent)
    cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
    monkeypatch.setattr("jailbee.web.chat.load_repo_config", lambda path: cfg)
    content = ("# File heading\n\n" + "A readable paragraph.\n\n" * 200).encode()

    class FileIncus(Mock):
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            if cmd[3].endswith("# metadata"):
                return "\0".join(
                    ["ok", cmd[4], "file", str(len(content)), "1700000000", ""]
                ).encode()
            return content

    incus = FileIncus()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "alpha-c", "status": "Running"}]

    def execute(name: str, command: list[str], timeout: int | None = None) -> str:
        cmd = " ".join(command)
        if "python3" in cmd:
            return "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n"
        if "list-panes" in cmd:
            return "%1 10\n"
        if "capture-pane" in cmd:
            return "────────\n> \n────────\n"
        return ""

    incus.exec.side_effect = execute

    def make(**overrides: object) -> E2EServer:
        return make_server(**{**overrides, "agent_chat": True, "incus_factory": lambda: incus})

    return make


def open_panel(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
) -> Locator:
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 800})
    open_files(page, chat_server(make_server, tmp_path, monkeypatch), tmp_path, monkeypatch)
    if width >= 768:  # a phone's composer is a collapsed button
        expect(page.get_by_role("textbox", name="Message agent")).to_be_enabled()
    page.get_by_role("link", name="First file", exact=True).click()
    panel = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(panel.get_by_role("heading", name="File heading")).to_be_visible()
    page.wait_for_function(f"() => ({SETTLED})(document.querySelector('[role=dialog]'))")
    return panel


def near(actual: float, expected: float, what: str) -> None:
    assert abs(actual - expected) <= 1, f"{what}: {actual} is not {expected}"


def test_normal_panel_spans_title_bar_to_composer_and_leaves_the_composer_usable(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    panel = open_panel(page, make_server, tmp_path, monkeypatch, 1280)
    title = page.locator(".title-bar").evaluate(BOX)
    composer = page.locator(".agent-composer").evaluate(BOX)
    box = panel.evaluate(BOX)
    near(box["top"], title["bottom"], "panel top vs title bar bottom")
    near(box["bottom"], composer["top"], "panel bottom vs composer top")
    assert box["left"] > 600, "the panel overlays only the right part of the transcript"
    expect(panel).not_to_have_attribute("aria-modal", "true")
    field = page.get_by_role("textbox", name="Message agent")
    field.click()
    field.fill("about this file")
    expect(field).to_have_value("about this file")
    expect(panel).to_be_visible()
    # The composer follows its own height; the panel follows the composer.
    field.fill("one\ntwo\nthree\nfour")
    page.wait_for_function(
        "top => document.querySelector('.agent-composer').getBoundingClientRect().top < top",
        arg=composer["top"],
    )
    grown = page.locator(".agent-composer").evaluate(BOX)
    assert grown["top"] < composer["top"]
    near(panel.evaluate(BOX)["bottom"], grown["top"], "panel bottom vs grown composer top")
    page.get_by_role("button", name="Hide composer", exact=True).click()
    page.wait_for_function(
        "() => getComputedStyle(document.documentElement)"
        ".getPropertyValue('--dock-bottom').trim() === '0px'"
    )
    near(panel.evaluate(BOX)["bottom"], 800, "hidden composer releases panel inset")


def test_maximized_panel_fills_the_area_under_the_title_bar_without_top_padding(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    panel = open_panel(page, make_server, tmp_path, monkeypatch, 1280)
    panel.get_by_role("button", name="Maximize dialog").click()
    expect(panel).to_have_attribute("data-size", "maximized")
    page.wait_for_function(f"() => ({SETTLED})(document.querySelector('[role=dialog]'))")
    title = page.locator(".title-bar").evaluate(BOX)
    box = panel.evaluate(BOX)
    near(box["top"], title["bottom"], "maximized top vs title bar bottom")
    near(box["bottom"], 800, "maximized bottom vs viewport bottom")
    near(box["left"], 0, "maximized left")
    header = panel.locator(".file-header").evaluate(BOX)
    # The panel's own 1px border is all that may sit above the header.
    assert header["top"] - box["top"] <= 2, "no padding above the compact header"
    # Restoring returns to the docked geometry.
    panel.get_by_role("button", name="Restore dialog size").click()
    composer = page.locator(".agent-composer").evaluate(BOX)
    page.wait_for_function(f"() => ({SETTLED})(document.querySelector('[role=dialog]'))")
    near(panel.evaluate(BOX)["bottom"], composer["top"], "restored panel bottom vs composer")


def test_phone_keeps_the_full_screen_sheet(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    panel = open_panel(page, make_server, tmp_path, monkeypatch, 390)
    expect(panel).to_have_attribute("data-placement", "sheet")
    box = panel.evaluate(BOX)
    near(box["top"], 0, "sheet top")
    near(box["bottom"], 800, "sheet bottom")
    near(box["left"], 0, "sheet left")
    near(box["right"], 390, "sheet right")


def test_deep_linked_panel_stops_at_the_composer_that_renders_after_it(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": 1280, "height": 800})
    url = open_files(page, chat_server(make_server, tmp_path, monkeypatch), tmp_path, monkeypatch)
    # A reload of a file link opens the panel before the composer exists.
    page.goto(f"{url}?file={ROOT}/docs/one.md")
    page.reload()
    panel = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(panel.get_by_role("heading", name="File heading")).to_be_visible()
    send = page.get_by_role("textbox", name="Message agent")
    expect(send).to_be_enabled()
    page.wait_for_function(f"() => ({SETTLED})(document.querySelector('[role=dialog]'))")
    composer = page.locator(".agent-composer").evaluate(BOX)
    near(panel.evaluate(BOX)["bottom"], composer["top"], "deep-linked panel bottom vs composer top")
    send.fill("about this file")
    expect(send).to_have_value("about this file")


def test_maximize_and_restore_keep_scroll_reader_mode_and_focus(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    panel = open_panel(page, make_server, tmp_path, monkeypatch, 1280)
    reads: list[str] = []
    page.on("request", lambda r: reads.append(r.url) if "/files" in r.url else None)
    panel.get_by_role("button", name="Source").click()
    expect(panel.get_by_role("button", name="Source")).to_have_attribute("aria-pressed", "true")
    panel.evaluate("e => { e.scrollTop = 600 }")
    toggles = [
        ("Maximize dialog", "Restore dialog size"),
        ("Restore dialog size", "Maximize dialog"),
    ]
    for name, after in toggles:
        panel.get_by_role("button", name=name).click()
        page.wait_for_function(f"() => ({SETTLED})(document.querySelector('[role=dialog]'))")
        expect(panel.get_by_role("button", name=after)).to_be_focused()
        expect(panel.get_by_role("button", name="Source")).to_have_attribute("aria-pressed", "true")
        assert panel.evaluate("e => e.scrollTop") == 600
    assert reads == [], "the file is not fetched again"
