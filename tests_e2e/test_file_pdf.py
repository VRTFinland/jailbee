"""Exercise the browser's real built-in PDF viewer through the file reader."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer


def tiny_pdf() -> bytes:
    stream = b"BT /F1 20 Tf 30 150 Td (Hello PDF) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(pdf)


def test_pdf_renders_in_chrome(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())
    content = tiny_pdf()

    class FileIncus:
        def exec_capped_bytes(
            self, name: str, cmd: list[str], *, max_bytes: int, **kwargs: object
        ) -> bytes:
            if cmd[3].endswith("# metadata"):
                return f"ok\x00/a.pdf\x00file\x00{len(content)}\x001\x00".encode()
            return content[:max_bytes]

    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    log_in_with_pin(page, server.url, server.pin.current)
    # The PDF extension is a nested frame beneath the app's blob iframe.
    with page.expect_event(
        "framenavigated", predicate=lambda frame: frame.url.startswith("chrome-extension://")
    ) as loaded:
        page.goto(f"{server.url}/#/containers/alpha-c/files/a.pdf")
    expect(page.locator("iframe.file-pdf")).to_be_visible()
    viewer = loaded.value
    # A plugin exists even for invalid bytes: require successful document loading
    # and a laid-out page, not merely an embed element or the surrounding iframe.
    pdf_viewer = viewer.locator("pdf-viewer")
    expect(pdf_viewer).to_have_js_property("loadState_", "success")
    assert pdf_viewer.evaluate("el => el.viewport.getPageScreenRect(0).height") > 0
    expect(viewer.locator('embed[type="application/x-google-chrome-pdf"]')).to_be_visible()


@pytest.mark.parametrize("width", [390, 1280], ids=["phone", "desktop"])
def test_eink_drawer_leaves_pdf_viewer_edges_interactive(
    page: Page, make_server: Callable[..., E2EServer], monkeypatch: MonkeyPatch, width: int
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())
    content = tiny_pdf()

    class FileIncus:
        def exec_capped_bytes(
            self, name: str, cmd: list[str], *, max_bytes: int, **kwargs: object
        ) -> bytes:
            if cmd[3].endswith("# metadata"):
                return f"ok\x00/a.pdf\x00file\x00{len(content)}\x001\x00".encode()
            return content[:max_bytes]

    page.add_init_script(
        "if (window === window.top) localStorage.setItem('jailbee.displayProfile', 'eink')"
    )
    page.set_viewport_size({"width": width, "height": 844})
    server = make_server(incus_factory=FileIncus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo"))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-c/files/a.pdf?file=/a.pdf")
    dialog = page.get_by_role("dialog")
    iframe = dialog.locator("iframe.file-pdf")
    expect(iframe).to_be_visible()
    assert iframe.evaluate("""el => {
        const box = el.getBoundingClientRect();
        return document.elementFromPoint(box.right - 2, box.top + 10) === el;
    }""")
    expect(dialog.get_by_role("button", name="Next file page")).to_have_count(0)
    # The pager must not intercept keys either; the native viewer owns navigation.
    assert not dialog.evaluate("""el => {
        const key = new KeyboardEvent('keydown', {key: 'm', bubbles: true, cancelable: true});
        el.dispatchEvent(key);
        return key.defaultPrevented;
    }""")
