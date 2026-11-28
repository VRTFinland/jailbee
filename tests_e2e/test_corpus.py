"""Walk the recorded corpus of genuine Claude Code sessions in the browser.

The corpus (`tests/fixtures/transcripts/claude-corpus`, recorded by
`make web-corpus`) is the agent home of repository `toy`. Content assertions
use only the markers the recorder's prompts guarantee (its `corpus.json`);
everything else a model wrote may change with the next recording.
"""

from __future__ import annotations

import base64
import json
import shutil
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import log_in_with_pin, open_settings
from tests_e2e.server import E2EServer

CORPUS = Path(__file__).resolve().parents[1] / "tests/fixtures/transcripts/claude-corpus"
MANIFEST: dict[str, Any] = json.loads((CORPUS / "corpus.json").read_text())
SESSIONS: list[dict[str, Any]] = MANIFEST["sessions"]
REPO = "toy"


def prompt_marker(prompt: str) -> str:
    """The `CORPUS-…` word a recorded prompt starts with."""
    return prompt.split(":", 1)[0]


@pytest.fixture
def corpus_home(tmp_path: Path) -> Path:
    home = tmp_path / "claude"
    shutil.copytree(CORPUS / "projects", home / "projects")
    return home


@pytest.fixture
def server(make_server: Callable[..., E2EServer], corpus_home: Path) -> E2EServer:
    return make_server(agent_homes={REPO: [("claude", corpus_home)]}.get)


@pytest.fixture
def reader(server: E2EServer, page: Page) -> Page:
    page.add_init_script("localStorage.setItem('jailbee.liveSessionsOnly', '0')")
    log_in_with_pin(page, server.url, server.pin.current)
    return page


def open_from_list(page: Page, session: dict[str, Any]) -> None:
    """Open ``session`` from the repository's session list by its first prompt."""
    page.goto(page.url.split("#", 1)[0] + f"#/repos/{REPO}")
    first = prompt_marker(session["prompts"][0])
    page.locator(".session a", has_text=first).click()
    expect(page.locator("h1", has_text=first)).to_be_visible()
    expect(page.get_by_text("Loading…", exact=True)).to_have_count(0)


@pytest.mark.parametrize("session", SESSIONS, ids=[s["name"] for s in SESSIONS])
def test_every_session_opens_with_its_prompts(reader: Page, session: dict[str, Any]) -> None:
    open_from_list(reader, session)
    # Only what the person typed is a prompt: a slash command, a compaction
    # summary or an interruption notice is shown as context.
    typed = [prompt_marker(p) for p in session["prompts"] if not p.startswith("/")]
    prompts = reader.locator(".entry.user:not(.meta)")
    expect(prompts).to_have_count(len(typed))
    for index, marker in enumerate(typed):
        expect(prompts.nth(index)).to_contain_text(marker)


def expand_every_tool_call(page: Page) -> None:
    """Unfold each tool call, checking it starts folded and opens on a click."""
    calls = page.locator(".tool-call")
    for index in range(calls.count()):
        call = calls.nth(index)
        summary = call.locator(".tool-summary")
        expect(summary).to_have_attribute("aria-expanded", "false")
        expect(call.locator(".tool-body")).to_have_count(0)
        summary.click()
        expect(summary).to_have_attribute("aria-expanded", "true")
        expect(call.locator(".tool-body .tool-input")).to_be_visible()
        expect(call.locator(".tool-body .tool-result")).to_be_visible()


TOOLS = [s for s in SESSIONS if "tool_call" in s["shapes"]]


@pytest.mark.parametrize("session", TOOLS, ids=[s["name"] for s in TOOLS])
def test_tool_calls_fold_and_expand_to_their_results(reader: Page, session: dict[str, Any]) -> None:
    open_from_list(reader, session)
    calls = reader.locator(".tool-call")
    expect(calls.first).to_be_visible()
    expect(reader.locator(".tool-body")).to_have_count(0)
    expand_every_tool_call(reader)
    transcript = reader.locator("article.transcript")
    for marker in session["markers"]:
        expect(transcript).to_contain_text(marker)
    if "tool_error" in session["shapes"]:
        expect(reader.locator(".tool-summary[data-error]").first).to_be_visible()
        expect(reader.locator(".tool-result.error").first).to_be_visible()
    if "long_output" in session["shapes"]:
        expect(reader.locator(".tool-result .truncated")).to_have_count(1)

    first = reader.locator(".tool-summary").first
    first.click()
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(reader.locator(".tool-call").first.locator(".tool-body")).to_have_count(0)


SUBAGENTS = [(s, a) for s in SESSIONS for a in s["subagents"]]


@pytest.mark.parametrize(
    ("session", "subagent"), SUBAGENTS, ids=[a["agent_id"] for _, a in SUBAGENTS]
)
def test_every_subagent_link_opens_its_transcript(
    reader: Page, session: dict[str, Any], subagent: dict[str, Any]
) -> None:
    open_from_list(reader, session)
    reader.get_by_role("link", name=f"Subagent: {subagent['description']}", exact=True).click()
    expect(reader).to_have_url(
        f"{reader.url.split('#', 1)[0]}#/repos/{REPO}/sessions/claude/"
        f"{session['session_id']}/subagents/{subagent['agent_id']}"
    )
    expect(reader.get_by_text("Loading…", exact=True)).to_have_count(0)
    transcript = reader.locator("article.transcript")
    expect(transcript.locator(".entry.assistant").first).to_be_visible()
    expand_every_tool_call(reader)
    # The subagent's task is to read a toy file, so it holds that file's marker.
    for marker in session["markers"]:
        if marker.startswith("TOY-MARKER-"):
            expect(transcript).to_contain_text(marker)

    reader.get_by_role("navigation", name="Breadcrumb").get_by_role("link").last.click()
    expect(reader.locator("h1", has_text=prompt_marker(session["prompts"][0]))).to_be_visible()
    expect(
        reader.get_by_role("link", name=f"Subagent: {subagent['description']}", exact=True)
    ).to_be_visible()


THINKING = [s for s in SESSIONS if "thinking" in s["shapes"]]


@pytest.mark.parametrize("session", THINKING, ids=[s["name"] for s in THINKING])
def test_thinking_follows_the_setting(reader: Page, session: dict[str, Any]) -> None:
    open_from_list(reader, session)
    thinking = reader.locator(".entry.thinking")
    expect(reader.locator(".entry.assistant").first).to_be_visible()
    expect(thinking).to_have_count(0)

    open_settings(reader)
    reader.get_by_role("switch", name="Show thinking").check()
    reader.go_back()
    expect(thinking.first).to_be_visible()

    open_settings(reader)
    reader.get_by_role("switch", name="Show thinking").uncheck()
    reader.go_back()
    expect(reader.locator(".entry.assistant").first).to_be_visible()
    expect(thinking).to_have_count(0)


NOTICES = {"compaction": "This session is being continued", "interrupted": "Request interrupted"}
CONTEXT = [s for s in SESSIONS if NOTICES.keys() & set(s["shapes"])]


@pytest.mark.parametrize("session", CONTEXT, ids=[s["name"] for s in CONTEXT])
def test_compaction_and_interruption_notices_follow_the_agent_context_setting(
    reader: Page, session: dict[str, Any]
) -> None:
    notices = [text for shape, text in NOTICES.items() if shape in session["shapes"]]
    open_from_list(reader, session)
    transcript = reader.locator("article.transcript")
    expect(transcript.locator(".entry.user").first).to_be_visible()
    for shape, text in NOTICES.items():
        if shape not in session["shapes"]:
            continue
        # An interruption keeps its label line in every mode, like a slash command.
        if shape == "interrupted":
            expect(transcript).to_contain_text(text)
        else:
            expect(transcript).not_to_contain_text(text)

    open_settings(reader)
    reader.get_by_label("Agent context").select_option("shown")
    reader.go_back()
    for text in notices:
        expect(transcript.locator(".entry.user.meta", has_text=text).first).to_be_visible()


def test_the_manifest_names_every_recorded_transcript() -> None:
    """A recording the manifest misses would silently go unwalked."""
    project = CORPUS / "projects" / "-work-toy"
    assert list(project.glob("*.jsonl")), f"no recorded transcripts in {project}"
    assert {p.stem for p in project.glob("*.jsonl")} == {s["session_id"] for s in SESSIONS}
    assert {p.stem.removeprefix("agent-") for p in project.glob("*/subagents/*.jsonl")} == {
        a["agent_id"] for _, a in SUBAGENTS
    }


def test_every_shape_the_walks_depend_on_was_recorded() -> None:
    """An empty parameter list would skip its walk instead of failing it."""
    assert SESSIONS and TOOLS and THINKING and SUBAGENTS and CONTEXT
    shapes = {shape for s in SESSIONS for shape in s["shapes"]}
    assert {"tool_error", "long_output"} <= shapes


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
