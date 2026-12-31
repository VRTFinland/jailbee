"""Browse a container's repository and open a file without leaving the listing."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Locator, Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer


def test_browser_navigation_and_back(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            path = cmd[4]
            if cmd[3].endswith("# metadata"):
                kind = b"file" if path.endswith("readme.txt") else b"directory"
                return b"ok\x00" + path.encode() + b"\x00" + kind + b"\x005\x001\x00"
            if path.endswith("readme.txt"):
                return b"hello"
            if path.endswith("docs"):
                return b"ok\x001\x00file\x00readme.txt\x005\x001\x00\x001\x00"
            return b"ok\x001\x00directory\x00docs\x000\x001\x00\x001\x00"

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-c")
    page.get_by_role("button", name="Browse files", exact=True).click()
    docs = page.get_by_role("link", name="Open docs")
    expect(docs).to_be_visible()
    # The whole row, including its supporting size/age region, activates it.
    row = docs.locator("xpath=ancestor::li")
    box = row.bounding_box()
    assert box is not None and box["height"] >= 44
    row.click(position={"x": box["width"] - 8, "y": box["height"] - 8})
    expect(page).to_have_title("docs - c - JailBee")
    page.get_by_role("link", name="Open readme.txt").click()
    expect(page.get_by_role("dialog")).to_contain_text("hello")
    page.go_back()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("link", name="Open readme.txt")).to_be_visible()


def test_card_menu_files_item_opens_the_container_files(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            path = cmd[4]
            if cmd[3].endswith("# metadata"):
                return b"ok\x00" + path.encode() + b"\x00directory\x005\x001\x00"
            return b"ok\x001\x00directory\x00docs\x000\x001\x00\x001\x00"

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(
        snapshot_of(
            repo_group(
                "alpha",
                container("alpha-c", repo_dir="/home/dev/repo"),
                container("alpha-s", state="Stopped", repo_dir="/home/dev/repo"),
            )
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    card = page.locator('[data-container="alpha-c"]')
    # The card has no Files button of its own; Files is the menu's first row.
    expect(card.get_by_role("button", name="Actions for c", exact=True)).to_be_visible()
    expect(card.get_by_role("button", name="Files", exact=True)).to_have_count(0)
    page.locator('[data-container="alpha-s"]').get_by_role(
        "button", name="Actions for s", exact=True
    ).click()
    expect(page.get_by_role("menuitem", name="Files · F", exact=True)).to_be_disabled()
    page.keyboard.press("Escape")
    card.get_by_role("button", name="Actions for c", exact=True).click()
    items = page.get_by_role("menuitem")
    expect(items.first).to_have_accessible_name("Files · F")
    page.get_by_role("menuitem", name="Files · F", exact=True).click()
    expect(page.get_by_role("link", name="Open docs")).to_be_visible()
    assert "/containers/alpha-c/files/home/dev/repo" in page.url


def measured_width(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None, "expected visible content to measure"
    return box["width"]


def test_file_markdown_mermaid_diagram(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            path = cmd[4]
            if cmd[3].endswith("# metadata"):
                return b"ok\x00" + path.encode() + b"\x00file\x005\x001\x00"
            if path.endswith("invalid.md"):
                return b"```mermaid\nnot a diagram\n```"
            return (
                b"```mermaid\ngraph LR\nA[Start] --> B[End]\n"
                b'click A "javascript:window.__mermaidExecuted=true"\n```'
            )

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-c/files/home/dev/repo/readme.md")
    image = page.get_by_role("img", name="Mermaid diagram")
    expect(image).to_be_visible()
    expect(image).to_have_js_property("complete", True)
    assert image.evaluate("el => el.naturalWidth") > 0
    # The browser_errors fixture keeps CSP/console/page checks enabled, including
    # the renderer frame: a visually correct SVG alone did not catch the bug.
    expect(page.locator("pre[data-mermaid] svg, pre[data-mermaid] a")).to_have_count(0)
    expect(page.locator("iframe.mermaid-renderer")).to_have_count(0)
    image.click()
    assert page.evaluate("window.__mermaidExecuted === undefined")
    previous = image.get_attribute("src")
    for theme in ("dark", "eink", "light"):
        page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
        expect(image).not_to_have_attribute("src", previous or "")
        expect(image).to_have_js_property("complete", True)
        assert image.evaluate("el => el.naturalWidth") > 0
        previous = image.get_attribute("src")
    page.goto(f"{server.url}/#/containers/alpha-c/files/home/dev/repo/invalid.md")
    expect(page.locator("pre[data-mermaid] code")).to_be_visible()
    expect(page.locator("pre[data-mermaid] code")).to_have_text("not a diagram\n")
    expect(page.get_by_role("img", name="Mermaid diagram")).to_have_count(0)


def test_mermaid_renderer_cannot_access_dashboard_dom_or_credentials(
    page: Page, server: E2EServer
) -> None:
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate(
        """() => new Promise((resolve, reject) => {
            const frame = document.createElement('iframe');
            frame.id = 'sandbox-probe';
            frame.setAttribute('sandbox', 'allow-scripts');
            frame.src = new URL('mermaid-renderer.html', document.baseURI).href;
            const timeout = setTimeout(() => reject(new Error('renderer did not load')), 10000);
            function ready(event) {
                if (event.source !== frame.contentWindow
                    || event.data?.type !== 'mermaid-ready') return;
                clearTimeout(timeout);
                window.removeEventListener('message', ready);
                resolve();
            }
            window.addEventListener('message', ready);
            document.body.append(frame);
        })"""
    )
    frame = next(frame for frame in page.frames if frame.url.endswith("mermaid-renderer.html"))
    assert frame.evaluate("window.origin") == "null"
    assert (
        frame.evaluate(
            """() => {
            try { return parent.document.body.textContent; }
            catch (error) { return error.name; }
        }"""
        )
        == "SecurityError"
    )
    assert (
        frame.evaluate(
            """() => {
            try { return localStorage.getItem('jailbee.token'); }
            catch (error) { return error.name; }
        }"""
        )
        == "SecurityError"
    )
    page.locator("#sandbox-probe").evaluate("el => el.remove()")


def test_source_wraps_and_preserves_line_range(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            if cmd[3].endswith("# metadata"):
                return b"ok\x00" + cmd[4].encode() + b"\x00file\x005\x001\x00"
            return ("short\n" * 40 + "long " + "unbroken" * 100 + "\nlast\n").encode()

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    page.set_viewport_size({"width": 800, "height": 600})
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(
        f"{server.url}/#/containers/alpha-c/files/home/dev/repo"
        "?file=/home/dev/repo/file.txt&line=41-42"
    )
    dialog = page.get_by_role("dialog")
    line = dialog.locator('[data-line="41"]')
    expect(line).to_have_class(re.compile("selected"))
    expect(dialog.locator('[data-line="42"]')).to_have_class(re.compile("selected"))
    assert line.evaluate(
        "el => el.getBoundingClientRect().height > 2 * parseFloat(getComputedStyle(el).lineHeight)"
    )
    assert line.evaluate(
        "el => Math.abs(el.querySelector('.line-number').getBoundingClientRect().top - "
        "el.querySelector('code').getBoundingClientRect().top) < 1"
    )
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
    assert line.evaluate("el => el.parentElement.scrollWidth <= el.parentElement.clientWidth")
    assert line.evaluate("el => el.getBoundingClientRect().top < innerHeight")
    assert dialog.evaluate("""el => {
        const first = el.querySelector('[data-line="1"] code').getBoundingClientRect();
        const wrapped = el.querySelector('[data-line="41"] code').getBoundingClientRect();
        return Math.abs(first.left - wrapped.left) < 1;
    }""")
    assert line.locator("code").evaluate("el => parseFloat(getComputedStyle(el).textIndent) < 0")


def test_file_markdown_and_source_follow_reading_width(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            path = cmd[4]
            if cmd[3].endswith("# metadata"):
                return b"ok\x00" + path.encode() + b"\x00file\x005\x001\x00"
            return b"# Readable markdown\n\nSome prose in the file."

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    page.set_viewport_size({"width": 1600, "height": 900})
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("localStorage.setItem('jailbee.contentWidth', '50')")
    page.goto(f"{server.url}/#/containers/alpha-c/files/home/dev/repo/readme.md")
    prose = page.locator("main .markdown")
    expect(prose).to_contain_text("Readable markdown")
    narrow = measured_width(prose)
    page.evaluate("localStorage.setItem('jailbee.contentWidth', '120')")
    page.reload()
    expect(prose).to_contain_text("Readable markdown")
    wide = measured_width(prose)
    assert wide > narrow
    page.goto(
        f"{server.url}/#/containers/alpha-c/files/home/dev/repo/readme.md?file=/home/dev/repo/readme.md"
    )
    dialog = page.get_by_role("dialog")
    expect(dialog.locator(".markdown")).to_be_visible()
    dialog.get_by_role("button", name="Maximize dialog").click()
    wide_dialog = measured_width(dialog.locator(".markdown"))
    dialog.get_by_role("button", name="Source", exact=True).click()
    source_width = measured_width(dialog.locator(".file-source"))
    assert abs(source_width - wide_dialog) < 2
    page.evaluate("localStorage.setItem('jailbee.contentWidth', '50')")
    page.reload()
    dialog = page.get_by_role("dialog")
    expect(dialog.locator(".markdown")).to_be_visible()
    assert measured_width(dialog.locator(".markdown")) < wide_dialog
    dialog.get_by_role("button", name="Source", exact=True).click()
    assert measured_width(dialog.locator(".file-source")) < source_width
