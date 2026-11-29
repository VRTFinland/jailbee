"""A long session opens at its tail; older entries and details load on demand."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, Request, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID

TURNS = 80  # 5 source entries a turn: two tail pages' worth.
TITLE = "Prompt 0: start the work"


def _record(n: int, kind: str, content: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
        message["id"] = f"msg_{n:05d}"
    return {
        "uuid": f"q{n:07d}-0000-4000-8000-000000000000",
        "timestamp": f"2026-11-02T{10 + n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}.000Z",
        "sessionId": SESSION_ID,
        "cwd": "/work/repo",
        "type": kind,
        "message": message,
    }


def _turn(turn: int) -> list[dict[str, object]]:
    n = turn * 10
    prompt = TITLE if turn == 0 else f"Prompt {turn}: continue"
    return [
        _record(n, "user", prompt),
        _record(n + 1, "assistant", [{"type": "thinking", "thinking": f"Plan step {turn}."}]),
        _record(
            n + 2,
            "assistant",
            [
                {
                    "type": "tool_use",
                    "id": f"toolu_{turn}",
                    "name": "Bash",
                    "input": {"command": f"echo marker-{turn}", "description": f"Echo {turn}"},
                }
            ],
        ),
        _record(
            n + 3,
            "user",
            [{"type": "tool_result", "tool_use_id": f"toolu_{turn}", "content": f"out {turn}"}],
        ),
        _record(n + 4, "assistant", [{"type": "text", "text": f"Answer {turn}."}]),
    ]


def prompt_id(turn: int) -> str:
    """The rendered id of a turn's prompt (the reader numbers a record's blocks)."""
    return f"q{turn * 10:07d}-0000-4000-8000-000000000000:0"


def entry(page: Page, entry_id: str) -> Locator:
    return page.locator(f'[id="entry-{entry_id}"]')


@pytest.fixture
def server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "claude"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    records = [r for turn in range(TURNS) for r in _turn(turn)]
    (project / f"{SESSION_ID}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    server = make_server(agent_homes={"work": [("claude", home)]}.get)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    return server


def _open(page: Page, server: E2EServer, hash_: str = "") -> None:
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}{hash_}")
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()


def test_the_tail_opens_first_and_older_entries_load_without_moving_the_reader(
    page: Page, server: E2EServer
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    _open(page, server)
    expect(page.get_by_text(f"Answer {TURNS - 1}.", exact=True)).to_be_in_viewport()
    expect(entry(page, prompt_id(0))).to_have_count(0)
    loaded = page.locator(".transcript > [id^='entry-']").count()

    # Scroll to the top of what is loaded: the page before it is prepended,
    # and the entry that was first stays where the reader saw it.
    first = page.locator(".transcript > [id^='entry-']").first
    first_id = str(first.get_attribute("id")).removeprefix("entry-")
    seen_at = first.evaluate("el => el.getBoundingClientRect().top + window.scrollY")
    page.evaluate("window.scrollTo(0, 0)")
    expect(page.locator(".transcript > [id^='entry-']")).not_to_have_count(loaded)
    anchor = entry(page, first_id)
    expect(anchor).to_be_in_viewport()
    top = anchor.evaluate("el => el.getBoundingClientRect().top")
    assert abs(top - seen_at) < 4, (top, seen_at)
    assert page.evaluate("window.scrollY") > 1000

    page.evaluate("window.scrollTo(0, 0)")
    expect(entry(page, prompt_id(0))).to_have_count(1)
    expect(page.locator("button.load-older")).to_have_count(0)


def test_jump_to_a_prompt_not_yet_loaded(page: Page, server: E2EServer) -> None:
    _open(page, server)
    page.keyboard.press("j")
    dialog = page.get_by_role("dialog", name="Quick settings")
    rows = dialog.locator(".prompt-row")
    expect(rows).to_have_count(TURNS)
    dialog.get_by_role("button", name=TITLE).click()
    expect(entry(page, prompt_id(0))).to_be_in_viewport()


def test_a_deep_link_to_an_older_entry_opens_there(page: Page, server: E2EServer) -> None:
    _open(page, server, f"#entry-{prompt_id(3)}")
    expect(entry(page, prompt_id(3))).to_be_in_viewport()


def test_tool_inputs_are_fetched_when_opened_and_thinking_when_in_view(
    page: Page, server: E2EServer
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.showThinking', '1')")
    details: list[str] = []

    def record(request: Request) -> None:
        if "/entries/" in request.url:
            details.append(request.url)

    page.on("request", record)
    _open(page, server)
    expect(page.get_by_text(f"Answer {TURNS - 1}.", exact=True)).to_be_visible()
    transcript = page.locator(".transcript")
    expect(page.locator(".tool-input")).to_have_count(0)
    # With Show thinking on, a block shows expanded and fetches its text once
    # it is near the viewport: the latest turn's, not the whole page's.
    thinking = page.locator(".entry.thinking").last
    expect(thinking).to_contain_text(f"Plan step {TURNS - 1}.")
    expect(thinking.get_by_role("button", name="Thinking")).to_have_attribute(
        "aria-expanded", "true"
    )
    expect(transcript).not_to_contain_text("Plan step 50.")
    blocks = page.locator(".entry.thinking").count()
    fetched = [url for url in details if "/entries/" in url]
    assert 0 < len(fetched) < blocks, (len(fetched), blocks)
    assert all("tool" not in url for url in fetched)

    before = len(details)
    page.get_by_role("button", name=f"Echo {TURNS - 1}").click()
    expect(page.locator(".tool-input").last).to_contain_text(f"marker-{TURNS - 1}")
    assert len(details) == before + 1
