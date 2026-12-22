"""The transcript reader loads pasted and expanded tool images in the browser.

The recorded corpus walks (`tests/fixtures/transcripts/claude-corpus`) run in
Vitest (`frontend/src/views/SessionView.corpus.test.ts`) from the server output
`tests/web_samples.py` records; its manifest checks are in `tests/test_web_corpus.py`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary
from jailbee.web import auth_admin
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


@pytest.mark.browser_context_args(has_touch=True)
@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_reader_loads_pasted_and_expanded_tool_images(
    make_server: Callable[..., E2EServer], tmp_path: Path, page: Page, width: int
) -> None:
    # Touch-target sizes are unscaled CSS pixels; the scale has its own suite.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 844})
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
    images = page.get_by_role("link", name="Open image full size")
    pasted = images.first
    expect(pasted).to_be_visible()
    expect(images).to_have_count(2)
    assert len(requests) == 2 and all(response.status == 200 for response in requests)
    expect(pasted.locator("img")).to_have_js_property("naturalWidth", 1)
    box = pasted.bounding_box()
    assert box and box["width"] >= 44 and box["height"] >= 44
    pasted.scroll_into_view_if_needed()
    before = page.evaluate("window.scrollY")
    if width == 390:
        pasted.tap()
    else:
        pasted.click()
    dialog = page.get_by_role("dialog", name="Pasted image.png")
    expect(
        dialog.get_by_role("region", name="Original size image, scroll to inspect")
    ).to_be_visible()
    expect(page).to_have_title(re.compile(r"^Pasted image - "))
    with page.expect_popup() as popup:
        dialog.get_by_role("link", name="Open in new tab").click()
    expect(popup.value.get_by_role("dialog", name="Pasted image.png")).to_be_visible()
    expect(popup.value).to_have_title(re.compile(r"^Pasted image - "))
    expect(dialog).to_be_visible()
    popup.value.close()
    dialog.get_by_role("button", name="Close dialog").click()
    expect(dialog).to_have_count(0)
    assert page.evaluate("window.scrollY") == before
    large_button = images.nth(1)
    expect(large_button.locator("img")).to_have_js_property("naturalWidth", 1600)
    thumbnail_height = large_button.locator("img").evaluate("e => e.clientHeight")
    large_button.click()
    viewport = dialog.get_by_role("region", name="Original size image, scroll to inspect")
    full = viewport.locator("img")
    expect(full).to_have_js_property("naturalWidth", 1600)
    full_box = full.bounding_box()
    assert full_box is not None and abs(full_box["width"] - 1600) < 1
    assert viewport.evaluate("e => e.scrollWidth > e.clientWidth")
    assert viewport.evaluate("e => e.clientHeight") > thumbnail_height
    dialog.get_by_role("button", name="Close dialog").click()
    expect(dialog).to_have_count(0)
    count = len(requests)
    call.locator(".tool-summary").click()
    expect(call.get_by_text("tool text")).to_be_visible()
    call.locator(".tool-result").scroll_into_view_if_needed()
    expect(call.get_by_role("button", name="Open image full size")).to_be_visible()
    assert len(requests) == count + 1 and requests[-1].status == 200


def test_sent_upload_reopens_in_its_session(
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = "33333333-3333-4333-8333-333333333333"
    project = tmp_path / "home" / "projects" / "-work"
    project.mkdir(parents=True)
    paths = [f"/tmp/jailbee-uploads/{session}/{stamp}-aabbccdd-notes.txt" for stamp in (1, 2)]
    bodies = [b"First upload contents", b"Second upload contents"]
    prompt = {
        "uuid": "upload-prompt",
        "type": "user",
        "sessionId": session,
        "cwd": "/work",
        "message": {
            "role": "user",
            "content": "Filename only: draft.txt\n\n"
            + "\n".join(f"[attachment: {path}]" for path in paths),
        },
    }
    (project / f"{session}.jsonl").write_text(json.dumps(prompt) + "\n")
    incus = Mock()
    incus.exec_capped_bytes.side_effect = lambda _owner, args, **_kw: (
        b"ok\x001700000000\x00" + bodies[int(args[5].split("-")[0]) - 1]
    )
    monkeypatch.setattr("jailbee.web.files.container_identity", lambda _: (1000, 1000))
    server = make_server(
        agent_homes={"work": [("claude", tmp_path / "home")]}.get,
        incus_factory=lambda: incus,
    )
    agent = AgentSummary("claude", "busy", None, None, 1, session_ids=(session,))
    server.push(
        snapshot_of(
            repo_group(
                "work", container("work-main", "work", uuid="instance-a", agent_status=(agent,))
            )
        )
    )
    auth_admin.record_event(
        server.engine,
        "agent_message",
        method="delivered",
        source=json.dumps(
            {
                "prefix": "work",
                "agent": "claude",
                "session_id": session,
                "owner": "work-main",
                "owner_uuid": "instance-a",
                "attachments": [
                    {"path": path, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
                    for path, body in zip(paths, bodies, strict=True)
                ],
            }
        ),
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    links = page.get_by_role("link", name="notes.txt", exact=True)
    expect(links).to_have_count(2)
    expect(page.get_by_text("Filename only: draft.txt", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="draft.txt")).to_have_count(0)
    links.first.click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("First upload contents", exact=True)).to_be_visible()
    expect(page).to_have_title(re.compile(r"^1-aabbccdd-notes\.txt - "))
    dialog.get_by_role("button", name="Close dialog").click()
    with page.context.expect_page() as tab:
        links.nth(1).click(button="middle")
    target = tab.value
    expect(
        target.get_by_role("dialog").get_by_text("Second upload contents", exact=True)
    ).to_be_visible()
    expect(target).to_have_title(re.compile(r"^2-aabbccdd-notes\.txt - "))
    expect(dialog).to_have_count(0)
    target.close()
