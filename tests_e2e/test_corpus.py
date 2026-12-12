"""The transcript reader loads pasted and expanded tool images in the browser.

The recorded corpus walks (`tests/fixtures/transcripts/claude-corpus`) run in
Vitest (`frontend/src/views/SessionView.corpus.test.ts`) from the server output
`tests/web_samples.py` records; its manifest checks are in `tests/test_web_corpus.py`.
"""

from __future__ import annotations

import base64
import json
import struct
import zlib
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_recorded_edit_opens_as_a_linked_diff(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    home = Path(__file__).resolve().parents[1] / "tests/fixtures/transcripts/claude-corpus"
    session = "00000001-0000-4000-8000-000000000001"
    server = make_server(agent_homes={"toy": [("claude", home)]}.get)
    live = AgentSummary("claude", "busy", None, None, 1, session_ids=(session,))
    server.push(snapshot_of(repo_group("toy", container("toy-main", "toy", agent_status=(live,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/toy/sessions/claude/{session}")
    toggle = page.get_by_role("button", name="✎ /work/toy/calc.py +1 \N{MINUS SIGN}1", exact=True)
    expect(toggle).to_have_attribute("aria-expanded", "true")
    edit = page.locator(".tool-call").filter(has=toggle)
    edit.scroll_into_view_if_needed()
    expect(edit.get_by_role("link", name="/work/toy/calc.py", exact=True)).to_be_visible()
    expect(edit.get_by_text("-    return a - b", exact=True)).to_be_visible()
    expect(edit.get_by_text("+    return a + b", exact=True)).to_be_visible()
    toggle.click()
    expect(edit.get_by_text("+    return a + b", exact=True)).to_have_count(0)


def test_reader_fetches_edit_details_as_they_come_into_view(
    make_server: Callable[..., E2EServer], tmp_path: Path, page: Page
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    session = "55555555-5555-4555-8555-555555555555"
    home = tmp_path / "claude"
    project = home / "projects" / "-work"
    project.mkdir(parents=True)
    with (project / f"{session}.jsonl").open("w") as stream:
        for number in range(160):
            record = {
                "type": "assistant",
                "sessionId": session,
                "uuid": f"edit-{number}",
                "cwd": "/work",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": f"call-{number}",
                            "name": "Write",
                            "input": {
                                "file_path": f"/work/{number}.txt",
                                "content": f"text-{number}",
                            },
                        }
                    ],
                },
            }
            stream.write(json.dumps(record) + "\n")
    server = make_server(agent_homes={"work": [("claude", home)]}.get)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    log_in_with_pin(page, server.url, server.pin.current)
    requested: list[str] = []
    page.on(
        "request",
        lambda request: requested.append(request.url) if "/entries/" in request.url else None,
    )
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    diffs = page.locator(".tool-call")
    expect(diffs).to_have_count(160)
    expect(diffs.last.get_by_text("+text-159", exact=True)).to_be_visible()
    assert len(requested) < 40, f"Opening the transcript requested {len(requested)} details"

    distant = diffs.nth(80)
    expect(
        distant.get_by_role("button", name="✎ /work/80.txt +1 \N{MINUS SIGN}0")
    ).to_have_attribute("aria-expanded", "true")
    expect(distant.get_by_text("+text-80", exact=True)).to_have_count(0)
    distant.scroll_into_view_if_needed()
    expect(distant.get_by_text("+text-80", exact=True)).to_be_visible()


def test_reader_loads_pasted_and_expanded_tool_images(
    make_server: Callable[..., E2EServer], tmp_path: Path, page: Page
) -> None:
    # Touch-target sizes are unscaled CSS pixels; the scale has its own suite.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": 1280, "height": 844})
    session = "33333333-3333-4333-8333-333333333333"
    project = tmp_path / "home" / "projects" / "-work"
    project.mkdir(parents=True)
    image = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": (
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8"
                "AAwMCAO+/aN8AAAAASUVORK5CYII="
            ),
        },
    }

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    pixels = (b"\x00" + b"\x80\x40\x20" * 1600) * 1000
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1600, 1000, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )
    large = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.b64encode(png).decode(),
        },
    }
    records = [
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "Image prompt"}, image, large],
            },
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "call",
                        "name": "Read",
                        "input": {"file_path": "image.png"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call",
                        "content": [{"type": "text", "text": "tool text"}, image],
                    }
                ],
            },
        },
    ]
    (project / f"{session}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    server = make_server(agent_homes={"work": [("claude", tmp_path / "home")]}.get)
    log_in_with_pin(page, server.url, server.pin.current)
    requests = []
    page.on(
        "response",
        lambda response: requests.append(response) if "/images/" in response.url else None,
    )
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    call = page.locator(".tool-call")
    expect(call).to_be_visible()
    pasted = page.get_by_role("button", name="Open image full size").first
    expect(pasted).to_be_visible()
    expect(page.get_by_role("button", name="Open image full size")).to_have_count(2)
    assert len(requests) == 2 and all(response.status == 200 for response in requests)
    expect(pasted.locator("img")).to_have_js_property("naturalWidth", 1)
    box = pasted.bounding_box()
    assert box and box["width"] >= 44 and box["height"] >= 44
    before = page.evaluate("window.scrollY")
    pasted.click()
    dialog = page.get_by_role("dialog", name="Image")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Close image").click()
    expect(dialog).to_have_count(0)
    assert page.evaluate("window.scrollY") == before
    large_button = page.get_by_role("button", name="Open image full size").nth(1)
    expect(large_button.locator("img")).to_have_js_property("naturalWidth", 1600)
    thumbnail_height = large_button.locator("img").evaluate("e => e.clientHeight")
    large_button.click()
    viewport = dialog.get_by_role("region", name="Original size image, scroll to inspect")
    full = viewport.locator("img")
    expect(full).to_have_js_property("naturalWidth", 1600)
    full_box = full.bounding_box()
    assert full_box is not None and full_box["width"] == 1600
    assert viewport.evaluate("e => e.scrollWidth > e.clientWidth")
    assert viewport.evaluate("e => e.clientHeight") > thumbnail_height
    dialog.get_by_role("button", name="Close image").click()
    assert len(requests) == 2
    call.locator(".tool-summary").click()
    expect(call.get_by_text("tool text")).to_be_visible()
    call.locator(".tool-result").scroll_into_view_if_needed()
    expect(call.get_by_role("button", name="Open image full size")).to_be_visible()
    assert len(requests) == 3 and requests[2].status == 200
