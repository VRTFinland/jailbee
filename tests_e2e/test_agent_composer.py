"""Send messages through the real web route and a mocked Incus boundary."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_status import AgentSummary
from jailbee.config import Config, resolve_agents_raw
from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.state_service.protocol import ActionEntry
from tests.load_env import scaled
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin, pause_reader_follow, wait_for_browser_event
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import TRACK_CHAT_READY, open_questions, wait_for_chat_ready
from tests_e2e.test_session_reading import SESSION, TITLE, open_transcript, record


def test_combined_answers_and_message_reach_agent_once(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Write message").click()
    page.get_by_role("button", name="Back to questions (2)").click()
    panel.get_by_role("button", name="Next (Enter)").click()
    panel.get_by_role("radio", name=re.compile("Canary deployment")).click()
    panel.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("Please proceed carefully.")
    send = page.get_by_role("button", name="Send message", exact=True)
    send.click()
    wait_until(lambda: incus.exec_with_input.called)
    assert incus.exec_with_input.call_count == 1
    assert incus.exec_with_input.call_args.args[2] == "Q12: a\n\nPlease proceed carefully."
    expect(field).to_have_value("")


@pytest.mark.parametrize("complete_q2", [False, True], ids=["pending", "completed"])
def test_new_questions_reopen_at_earliest_pending_question(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    complete_q2: bool,
) -> None:
    questions = "❓ **Q2** - **Owner**: Who should own this?"
    if not complete_q2:
        questions += "\n\n❓ **Q8** - **Fallback**: Who should be the backup?"
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, blocks=[{"type": "text", "text": questions}]
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    if complete_q2:
        panel.get_by_role("textbox", name="Answer", exact=True).fill("Platform")
    else:
        # Q2 is unanswered but no longer the retained/open step before sending.
        panel.get_by_role("button", name="Next (Enter)").click()
        expect(panel.locator(".question-title")).to_contain_text("Q8")
    panel.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("Please clarify.")
    field.press("Enter")
    wait_until(lambda: incus.exec_with_input.called)
    sent = "Q2: Platform\n\nPlease clarify." if complete_q2 else "Please clarify."
    assert incus.exec_with_input.call_args.args[2] == sent
    with transcript.open("a") as stream:
        stream.write(record(3, "user", sent))
    server.watches.open[-1].fire()
    expect(field).to_have_value("")
    with transcript.open("a") as stream:
        stream.write(
            record(
                4,
                "assistant",
                "❓ **Q3** - **New**: Choose.\n\na) One\nb) Two\n\n"
                "❓ **Q4** - **Follow-up**: Explain.",
            )
        )
    server.watches.open[-1].fire()
    expect(panel).to_be_visible()
    expect(panel.locator(".question-title")).to_contain_text("Q3" if complete_q2 else "Q2")


def test_clearing_a_new_draft_after_delivery_keeps_message_mode(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, incus = open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        blocks=[{"type": "text", "text": "❓ **Q2** - **Owner**: Who should own this?"}],
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    sent = "Please clarify."
    field.fill(sent)
    field.press("Enter")
    wait_until(lambda: incus.exec_with_input.called)
    assert incus.exec_with_input.call_args.args[2] == sent
    with transcript.open("a") as stream:
        stream.write(record(3, "user", sent))
    server.watches.open[-1].fire()
    expect(field).to_have_value("")
    expect(field).to_be_editable()

    field.fill("An unsent follow-up")
    with transcript.open("a") as stream:
        stream.write(record(4, "assistant", "❓ **Q3** - **New**: What changed?"))
    server.watches.open[-1].fire()
    back = page.get_by_role("button", name="Back to questions (2)")
    expect(back).to_have_attribute("data-variant", "attention")
    field.fill("")
    expect(field).to_have_value("")
    expect(field).to_be_focused()
    expect(panel).to_be_hidden()
    expect(back).to_have_attribute("data-variant", "attention")
    assert incus.exec_with_input.call_count == 1


def test_direct_model_command_is_not_an_ordinary_message(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.set_viewport_size({"width": 1100, "height": 800})
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    messages: list[str] = []
    changes: list[str] = []

    def ordinary(route: Route) -> None:
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        messages.append(payload["text"])
        route.fulfill(json={"code": "delivered", "message": "Delivered"})

    def change(route: Route) -> None:
        if route.request.method == "GET":
            route.fulfill(json={"code": "model_idle", "message": "", "model": None})
            return
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        changes.append(payload["model"])
        route.fulfill(
            json={"code": "model_unavailable", "message": "Terminal prompt is not verified"}
        )

    page.route("**/messages", ordinary)
    page.route("**/model-change", change)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("  /model custom.vendor:123  ")
    with page.expect_response(lambda response: response.request.method == "POST") as response:
        field.press("Enter")
    assert response.value.url.endswith("/model-change")
    expect(
        page.get_by_role("status").filter(has_text="Terminal prompt is not verified")
    ).to_be_visible()
    expect(field).to_have_value("  /model custom.vendor:123  ")
    assert changes == ["custom.vendor:123"]
    assert messages == []

    prose = "/model custom.vendor:123\nThis documents the syntax."
    field.fill(prose)
    with page.expect_response(lambda response: response.request.method == "POST") as response:
        field.press("Enter")
    assert response.value.url.endswith("/messages")
    assert messages == [prose]
    assert changes == ["custom.vendor:123"]

    field.fill("/model opus extra")
    field.press("Enter")
    expect(page.get_by_role("status").filter(has_text="one valid model identifier")).to_be_visible()
    expect(field).to_have_value("/model opus extra")
    assert messages == [prose]
    assert changes == ["custom.vendor:123"]


def test_model_retry_reuses_attempt_after_lost_response(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    browser_errors: BrowserErrors,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    browser_errors.expect("console", "Failed to load resource: net::ERR_FAILED")
    attempts: list[dict[str, str]] = []

    def reply(route: Route) -> None:
        if route.request.method == "GET":
            route.fulfill(json={"code": "model_idle", "message": "", "model": None})
            return
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        attempts.append(payload)
        if len(attempts) == 1:
            route.abort()
        else:
            route.fulfill(
                json={
                    "code": "model_deferred",
                    "message": "Waiting for the terminal dialog to close.",
                    "model": "opus",
                    "request_id": payload["request_id"],
                }
            )

    page.route("**/model-change", reply)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("/model opus")
    field.press("Enter")
    expect(page.get_by_role("status").filter(has_text="reuse the same request")).to_be_visible()
    expect(field).to_have_value("/model opus")
    assert len(attempts) == 1
    field.press("Enter")
    expect(page.get_by_role("button", name="Cancel pending model change")).to_be_visible()
    expect(field).to_have_value("")
    assert len(attempts) == 2 and attempts[0] == attempts[1]


def test_bare_model_opens_picker_without_sending_to_terminal(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    posts: list[str] = []

    def reply(route: Route) -> None:
        if route.request.method == "POST":
            posts.append(route.request.url)
        route.fulfill(json={"code": "model_idle", "message": "", "model": None})

    page.route("**/messages", reply)
    page.route("**/model-change", reply)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("  /model  ")
    field.press("Enter")
    dialog = page.get_by_role("dialog", name="Change model")
    expect(dialog).to_be_visible(timeout=scaled(3000))
    assert posts == []
    with page.expect_response(
        lambda response: (
            response.url.endswith("/model-change") and response.request.method == "POST"
        )
    ):
        dialog.get_by_role("textbox", name="Model identifier").fill("custom.vendor:123")
        dialog.get_by_role("button", name="Switch model").click()
    assert len(posts) == 1 and posts[0].endswith("/model-change")


def test_context_model_button_is_separate_and_restores_focus_on_phone(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.set_viewport_size({"width": 340, "height": 680})
    page.add_init_script('localStorage.setItem("jailbee.composerExpanded", "1")')
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("Keep this draft")
    quota = page.get_by_role("button", name="Account quota")
    quota.click()
    expect(page.get_by_role("tooltip").filter(has_text="Quota")).to_be_visible()
    quota.press("Escape")
    change = page.get_by_role("button", name=re.compile("^Change model"))
    expect(change).to_be_in_viewport(timeout=scaled(3000))
    change.press("Enter")
    dialog = page.get_by_role("dialog", name="Change model")
    expect(dialog).to_be_visible()
    dialog.get_by_role("textbox", name="Model identifier").press("Escape")
    expect(dialog).not_to_be_visible()
    expect(change).to_be_focused()
    expect(field).to_have_value("Keep this draft")


def test_historical_reader_does_not_offer_model_switching(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(
            available=False, code="no_live_session", message="No live session"
        ),
    )
    open_transcript(page, make_server, tmp_path)
    field = page.get_by_role("textbox", name="Message agent")
    expect(page.get_by_role("button", name="Last transcript model: test-model")).to_be_visible()
    field.fill("/model")
    field.press("Enter")
    expect(page.get_by_role("dialog", name="Change model")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("^Change model"))).to_have_count(0)
    expect(field).to_have_value("/model")


@pytest.mark.parametrize("profile", ["confirmed", "historical", "unknown"])
def test_model_picker_distinguishes_live_choices_from_history(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    page.route(
        "**/model-choices",
        lambda route: route.fulfill(
            json={
                "choices": [
                    {"tier": "sonnet", "model": "jb.limited.standard", "label": "public-model"},
                    {"tier": "haiku", "model": "jb.limited.cheap", "label": "test-model"},
                ]
                if profile == "confirmed"
                else [{"tier": "haiku", "model": "test-model", "label": None}]
                if profile == "historical"
                else []
            }
        ),
    )

    def model_state(route: Route) -> None:
        assert route.request.method == "GET"
        route.fulfill(
            json={
                "code": "model_idle",
                "message": "",
                "model": None,
                "last_confirmed_model": "jb.limited.standard" if profile == "confirmed" else None,
            }
        )

    page.route("**/model-change", model_state)
    with page.expect_response("**/model-change"):
        page.get_by_role("textbox", name="Message agent").fill("/model")
    page.get_by_role("textbox", name="Message agent").press("Enter")
    dialog = page.get_by_role("dialog", name="Change model")
    if profile == "confirmed":
        expect(
            dialog.get_by_text("Last dashboard-confirmed model: jb.limited.standard")
        ).to_be_visible()
        expect(
            dialog.get_by_role("button", name="Sonnet: public-model", exact=True)
        ).to_be_enabled()
        expect(dialog.get_by_role("button", name="Haiku: test-model")).to_be_enabled()
    elif profile == "historical":
        expect(dialog.get_by_role("button", name="Haiku", exact=True)).to_be_enabled()
    else:
        expect(
            dialog.get_by_text("Model choices are unavailable for this session.")
        ).to_be_visible()
    expect(dialog.get_by_role("textbox", name="Model identifier")).to_be_enabled()
    expect(dialog.get_by_role("button", name=re.compile("current"))).to_have_count(0)


def test_model_confirmation_blocks_send_but_not_drafting(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.set_viewport_size({"width": 1100, "height": 800})
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    state = {"code": "model_idle", "message": "", "model": None}
    delivered: list[str] = []

    def model_state(route: Route) -> None:
        if route.request.method == "POST":
            payload = route.request.post_data_json
            assert isinstance(payload, dict)
            state.update(
                code="model_awaiting",
                message="Waiting for model confirmation",
                model="opus",
                request_id=payload["request_id"],
            )
        route.fulfill(json=state)

    def ordinary(route: Route) -> None:
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        delivered.append(payload["text"])
        route.fulfill(json={"code": "delivered", "message": "Delivered"})

    page.route("**/model-change", model_state)
    page.route("**/messages", ordinary)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("/model opus")
    field.press("Enter")
    notice = page.get_by_role("status").filter(has_text="Waiting for model confirmation")
    expect(notice).to_be_visible()
    expect(field).to_have_value("")
    expect(field).to_be_editable()
    field.fill("Next task")
    field.press("Enter")
    assert delivered == []
    state.update(code="model_unverified", message="Model change could not be verified")
    expect(
        page.get_by_role("status").filter(has_text="Model change could not be verified")
    ).to_be_visible()
    expect(field).to_have_value("Next task")
    assert delivered == []
    with page.expect_response("**/messages"):
        field.press("Enter")
    assert delivered == ["Next task"]


def test_waiting_model_change_preserves_next_draft_on_cancel(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.set_viewport_size({"width": 390, "height": 844})
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    changes: list[tuple[str, str, str | None]] = []
    sent: list[str] = []
    state: dict[str, str | None] = {"code": "model_idle", "message": "", "model": None}

    def model_state(route: Route) -> None:
        if route.request.method == "POST":
            payload = route.request.post_data_json
            assert isinstance(payload, dict)
            model = payload["model"]
            request_id = payload["request_id"]
            assert re.fullmatch(r"[0-9a-f]{32}", request_id)
            changes.append((model, request_id, payload.get("replaces")))
            state.update(
                code="model_deferred",
                message="Waiting for the terminal dialog to close.",
                model=model,
                request_id=request_id,
            )
        elif route.request.method == "DELETE":
            assert route.request.url.endswith(f"?request_id={changes[1][1]}")
            state.update(code="model_cancelled", message="Pending model change cancelled.")
        route.fulfill(json=state)

    def ordinary(route: Route) -> None:
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        sent.append(payload["text"])
        route.fulfill(json={"code": "delivered", "message": "Delivered"})

    page.route(re.compile(r"/model-change(?:\?.*)?$"), model_state)
    page.route("**/messages", ordinary)
    page.get_by_role("button", name="Message agent", exact=True).click()
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("/model opus")
    field.press("Enter")
    expect(
        page.locator(".agent-composer").get_by_role("status").filter(has_text="terminal dialog")
    ).to_be_visible()
    field.fill("Next task")
    field.press("Enter")
    assert sent == []
    field.fill("/model haiku")
    page.get_by_role("button", name="Send message", exact=True).click()
    expect(field).to_have_value("")
    assert [change[0] for change in changes] == ["opus", "haiku"]
    assert changes[0][2] is None
    assert changes[1][2] == changes[0][1] != changes[1][1]
    field.fill("Next task")
    page.get_by_role("button", name="Hide composer").click()
    expect(
        page.locator(".agent-composer").get_by_role("status").filter(has_text="terminal dialog")
    ).to_be_visible()
    cancel = page.get_by_role("button", name="Cancel pending model change")
    expect(cancel).to_be_visible(timeout=scaled(3000))
    cancel.click()
    expect(
        page.get_by_role("status").filter(has_text="Pending model change cancelled")
    ).to_be_visible()
    page.get_by_role("button", name="Message agent", exact=True).click()
    expect(field).to_have_value("Next task")
    assert sent == []
    with page.expect_response("**/messages"):
        field.press("Enter")
    assert sent == ["Next task"]


def test_selecting_current_model_cancels_pending_change(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    state: dict[str, str | None] = {
        "code": "model_idle",
        "message": "",
        "model": None,
        "last_confirmed_model": "test-model",
    }
    requests: list[dict[str, str]] = []

    def reply(route: Route) -> None:
        if route.request.method == "POST":
            payload = route.request.post_data_json
            assert isinstance(payload, dict)
            requests.append(payload)
            if payload["model"] == "test-model":
                state.update(
                    code="model_cancelled",
                    message="Pending model change cancelled.",
                    model="test-model",
                    request_id=payload["request_id"],
                )
            else:
                state.update(
                    code="model_deferred",
                    message="Waiting for dialog",
                    model=payload["model"],
                    request_id=payload["request_id"],
                )
        route.fulfill(json=state)

    page.route("**/model-change", reply)
    page.route(
        "**/model-choices",
        lambda route: route.fulfill(
            json={"choices": [{"tier": "sonnet", "model": "test-model", "label": None}]}
        ),
    )
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("/model opus")
    field.press("Enter")
    expect(page.get_by_role("status").filter(has_text="Waiting for dialog")).to_be_visible()
    field.fill("/model")
    field.press("Enter")
    dialog = page.get_by_role("dialog", name="Change model")
    dialog.get_by_role("button", name="Sonnet (cancel pending change)").click()
    expect(dialog).not_to_be_visible()
    expect(
        page.get_by_role("status").filter(has_text="Pending model change cancelled")
    ).to_be_visible()
    expect(field).to_have_value("")
    assert requests[1]["replaces"] == requests[0]["request_id"]


def test_pending_model_disappearing_shows_request_lost(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)
    state: dict[str, str | None] = {"code": "model_idle", "message": "", "model": None}

    def reply(route: Route) -> None:
        if route.request.method == "POST":
            payload = route.request.post_data_json
            assert isinstance(payload, dict)
            state.update(
                code="model_deferred",
                message="Waiting for dialog",
                model=payload["model"],
                request_id=payload["request_id"],
            )
        route.fulfill(json=state)

    page.route("**/model-change", reply)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("/model opus")
    field.press("Enter")
    expect(page.get_by_role("status").filter(has_text="Waiting for dialog")).to_be_visible()
    state.update(code="model_idle", message="", model=None, request_id=None)
    notice = page.get_by_role("status").filter(has_text="request was lost")
    expect(notice).to_be_visible(timeout=scaled(6000))
    expect(notice).to_contain_text("Check the terminal before retrying")


def _advance(page: Page, ms: int) -> None:
    """Run the fake clock in steps so each poll's real fetch can land between them.

    The pause must pump Playwright: a plain sleep leaves the route's handler,
    and with it the poll's answer, waiting for the next call into the page.
    """
    for _ in range(ms // 500):  # timing-policy: Pace fake time to let real fetches settle.
        page.clock.run_for(500)
        page.wait_for_timeout(scaled(50))  # timing-policy: Let the poll's answer land.
    page.clock.run_for(ms % 500)


def _model_state_route(page: Page) -> tuple[dict[str, str | None], list[str]]:
    """Answer GET model-change from a mutable state and record each poll."""
    state: dict[str, str | None] = {"code": "model_idle", "message": "", "model": None}
    polls: list[str] = []

    def reply(route: Route) -> None:
        if route.request.method == "GET":
            polls.append(str(state["code"]))
        route.fulfill(json=state)

    page.route("**/model-change", reply)
    return state, polls


def _open_live_session(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.clock.install()
    page.add_init_script(TRACK_CHAT_READY)
    open_transcript(page, make_server, tmp_path)
    wait_for_chat_ready(page)


def test_idle_model_state_is_polled_slowly(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _state, polls = _model_state_route(page)
    _open_live_session(page, make_server, tmp_path, monkeypatch)
    wait_for_browser_event(page, lambda: len(polls) >= 1, "model polls")
    before = len(polls)
    _advance(page, 10_000)
    assert len(polls) - before <= 1
    _advance(page, 15_000)
    wait_for_browser_event(page, lambda: len(polls) - before >= 1, "model polls")


def test_pending_model_state_from_another_device_is_polled_quickly(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, polls = _model_state_route(page)
    _open_live_session(page, make_server, tmp_path, monkeypatch)
    wait_for_browser_event(page, lambda: len(polls) >= 1, "model polls")
    state.update(code="model_deferred", message="Waiting for dialog", model="opus", request_id="r1")
    _advance(page, 25_000)
    expect(page.get_by_role("status").filter(has_text="Waiting for dialog")).to_be_visible()
    before = len(polls)
    _advance(page, 6_500)
    wait_for_browser_event(page, lambda: len(polls) - before >= 3, "model polls")


def test_hidden_reader_pauses_model_polling(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, polls = _model_state_route(page)
    _open_live_session(page, make_server, tmp_path, monkeypatch)
    wait_for_browser_event(page, lambda: len(polls) >= 1, "model polls")
    # Polling fast while pending, so a hidden page's silence is meaningful.
    state.update(code="model_deferred", message="Waiting for dialog", model="opus", request_id="r1")
    _advance(page, 25_000)
    expect(page.get_by_role("status").filter(has_text="Waiting for dialog")).to_be_visible()

    def set_visibility(hidden: bool) -> None:
        page.evaluate(
            """hidden => {
                Object.defineProperty(document, 'hidden', {configurable: true, get: () => hidden});
                Object.defineProperty(document, 'visibilityState', {
                    configurable: true, get: () => hidden ? 'hidden' : 'visible'
                });
                document.dispatchEvent(new Event('visibilitychange'));
            }""",
            hidden,
        )

    set_visibility(True)
    _advance(page, 2_500)  # let an in-flight poll land
    before = len(polls)
    _advance(page, 30_000)
    assert len(polls) == before
    set_visibility(False)
    wait_for_browser_event(page, lambda: len(polls) > before, "model polls")


def test_chat_availability_does_not_flash_checking_after_browser_reload(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    def availability(*args: object) -> ChatAvailability:
        return ChatAvailability(available=True, code="available", message="Available")

    monkeypatch.setattr("jailbee.web.chat.availability", availability)
    page.add_init_script("""(() => {
        window.chatCodes = [];
        window.sendErrors = [];
        new MutationObserver(() => {
            if (document.querySelector('[aria-label="Send message"][data-variant="error"]'))
                window.sendErrors.push(true);
        }).observe(document, {subtree: true, childList: true, attributes: true});
        const Socket = WebSocket;
        window.WebSocket = class extends Socket {
            constructor(...args) {
                super(...args);
                this.addEventListener('message', event => {
                    const message = JSON.parse(event.data);
                    if (message.type === 'append' && message.chat)
                        window.chatCodes.push(message.chat.code);
                });
            }
        };
    })()""")
    open_transcript(page, make_server, tmp_path)
    page.wait_for_function("() => window.chatCodes.includes('available')")
    page.reload()
    page.wait_for_function("() => window.chatCodes.length > 0")
    assert page.evaluate("() => window.chatCodes[0]") == "available"
    assert page.evaluate("() => window.chatCodes.includes('checking')") is False
    assert page.evaluate("() => window.sendErrors") == []


@pytest.mark.browser_context_args(has_touch=True)
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_disconnected_send_explains_reason_on_hover_focus_and_touch(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    from jailbee.web.protocol import ChatAvailability

    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    page.add_init_script("""(() => {
        const Socket = WebSocket;
        window.WebSocket = class extends Socket {
            constructor(...args) { super(...args); window.chatSocket = this; }
        };
    })()""")
    open_transcript(page, make_server, tmp_path)
    page.evaluate(
        """profile => {
            localStorage.setItem('jailbee.composerExpanded', '1');
            localStorage.setItem('jailbee.displayProfile', profile);
        }""",
        profile,
    )
    page.reload()
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("Keep this draft")
    send = page.get_by_role("button", name="Send message", exact=True)
    expect(send).to_be_enabled()
    height = page.locator(".agent-composer").evaluate("el => el.getBoundingClientRect().height")
    # The real socket closes, and retries cannot reconnect until the test releases them.
    page.route_web_socket("**/ws", lambda socket: socket.close())
    page.evaluate("window.chatSocket.close()")
    expect(send).to_be_disabled()
    expect(send).to_have_attribute("data-variant", "error")
    expect(send).to_be_visible()
    expect(page.locator(".message-field .ui-field-error")).to_have_count(0)
    expect(field).to_be_editable()
    expect(field).to_have_value("Keep this draft")
    assert (
        page.locator(".agent-composer").evaluate("el => el.getBoundingClientRect().height")
        == height
    )
    tooltip = page.get_by_role("tooltip")
    control = page.get_by_role("group", name="Unavailable: Send message", exact=True)
    control.hover()
    expect(tooltip).to_have_text("Not connected — reconnecting…")
    expect(tooltip).to_be_visible()
    control.focus()
    expect(tooltip).to_be_visible()
    control.evaluate("el => el.blur()")
    page.mouse.move(0, 0)
    # A real touch hits the wrapper, not the native disabled button.
    control.tap()
    expect(tooltip).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(tooltip).not_to_be_visible()


def test_composer_delivery_and_refusal(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The e-ink profile adds no delivery path; its looks are covered elsewhere.
    home = tmp_path / "home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    transcript = project / f"{SESSION}.jsonl"
    transcript.write_text(record(0, "user", TITLE))
    live = tmp_path / "live" / "sessions"
    live.mkdir(parents=True)
    (live / "session.json").write_text(
        json.dumps(
            {
                "pid": 42,
                "procStart": 123,
                "status": "idle",
                "sessionId": SESSION,
            }
        )
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live.parent)
    cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
    monkeypatch.setattr("jailbee.web.chat.load_repo_config", lambda path: cfg)
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "work-1", "status": "Running"}]
    busy = False

    def execute(name: str, command: list[str], timeout: int | None = None) -> str:
        cmd = " ".join(command)
        if "python3" in cmd:
            return "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n"
        if "list-panes" in cmd:
            return "" if busy else "%1 10\n"
        if "capture-pane" in cmd:
            return "────────\n> occupied\n────────\n" if busy else "────────\n> \n────────\n"
        return ""

    incus.exec.side_effect = execute
    homes = {"work": [("claude", home)]}
    server = make_server(
        agent_chat=True,
        incus_factory=lambda: incus,
        agent_homes=homes.get,
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])
        ),
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    page.set_viewport_size({"width": 390, "height": 800})
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("""() => {
        localStorage.setItem('jailbee.interfaceScale', '100');
        localStorage.setItem('jailbee.composerExpanded', '1');
    }""")
    page.add_init_script(TRACK_CHAT_READY)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    page.reload()
    field = page.get_by_role("textbox", name="Message agent")
    # Measure the empty baseline only after the chat availability handshake.
    wait_for_chat_ready(page)
    expect(field).to_be_enabled()
    # Nothing is announced; the action outcome live region stays mounted but empty.
    expect(page.get_by_role("status").filter(has_text=re.compile(r"\S"))).to_have_count(0)
    wait_until(lambda: len(server.watches.open) == 1)
    message = "  **bold**\nsecond\tline  "
    empty_composer = page.locator(".agent-composer").bounding_box()
    # Open the container card's action submenu, not Quick settings.
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="work-1", exact=True
    ).click()
    popup = page.get_by_role("dialog", name="work-1", exact=True)
    popup.locator('[data-container="work-1"]').get_by_role(
        "button", name="work-1", exact=True
    ).click()
    popup.get_by_role("button", name="Lifecycle", exact=True).click()
    popup.get_by_role("button", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    run = server.snapshots.only.runs[0]
    server.snapshots.only.entries[run.entry_id] = ActionEntry(
        run.entry_id,
        run.argv,
        run.cwd,
        run.target,
        run.origin,
        "web",
        run.repo_root,
        run.prefix,
    )
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    progress = page.locator("[role=dialog][data-command-surface]")
    expect(page.get_by_label("Action feedback")).to_contain_text("Running…")
    expect(progress).to_have_count(0)
    expect(
        page.get_by_role("button", name=re.compile(r"^Quick settings.*1 running"))
    ).to_be_visible()
    assert page.locator(".agent-composer").bounding_box() == empty_composer
    field.fill("first")
    field.press("Shift+Enter")
    expect(field).to_have_value("first\n")
    expect(page.get_by_role("button", name="Insert newline", exact=True)).to_have_count(0)
    assert field.get_attribute("enterkeyhint") == "send"
    field.fill(message)
    page.wait_for_function("""() => {
        const field = document.querySelector('textarea');
        return field.clientHeight >= field.scrollHeight;
    }""")
    field.press("Enter")
    expect(field).not_to_be_editable()
    # No second send while delivering; a fast delivery may already have hidden it.
    expect(page.locator('button[aria-label="Send message"]:enabled')).to_have_count(0)
    expect(field).to_have_value("")
    assert empty_composer is not None
    box = page.locator(".agent-composer").bounding_box()
    assert box is not None
    assert box["height"] == pytest.approx(empty_composer["height"])
    expect(page.locator(".composer-status")).to_have_count(0)
    assert incus.exec_with_input.call_args.args[2] == message
    with transcript.open("a") as stream:
        stream.write(record(1, "user", message.replace("\t", "    ").strip()))
    server.watches.open[-1].fire()
    expect(field).to_be_editable()
    expect(field).to_have_value("")
    expect(page.locator(".composer-status")).to_have_count(0)

    # Collapsed controls reserve no status geometry, even after a refusal.
    page.get_by_role("button", name="Hide composer").click()
    collapsed_box = page.locator(".agent-composer").bounding_box()
    assert collapsed_box is not None
    page.get_by_role("button", name="Message agent", exact=True).click()
    # A dialog opening after availability was checked refuses without any terminal write.
    writes = incus.exec_with_input.call_count
    calls = len(incus.exec.call_args_list)

    def open_dialog_on_post(route: Route) -> None:
        (live / "session.json").write_text(
            json.dumps(
                {
                    "pid": 42,
                    "procStart": 123,
                    "status": "waiting",
                    "waitingFor": "permission",
                    "sessionId": SESSION,
                }
            )
        )
        route.continue_()

    page.route("**/messages", open_dialog_on_post)
    field.fill("dialog response")
    field.press("Enter")
    send = page.get_by_role("button", name="Send message")
    expect(send).to_have_attribute("data-variant", "error")
    expect(page.locator(".send-error")).to_have_text(
        "The agent is waiting at a dialog in the terminal; answer it there first."
    )
    expect(field).to_have_value("dialog response")
    assert incus.exec_with_input.call_count == writes
    assert not any(
        "paste-buffer" in str(call) or "send-keys" in str(call)
        for call in incus.exec.call_args_list[calls:]
    )
    page.unroute("**/messages", open_dialog_on_post)
    # The independent live availability poll eventually marks sending
    # unavailable: the retained draft stays editable and copyable, Send is
    # disabled and the reason stays on Send without invalidating the message.
    expect(page.locator(".message-field .ui-field-error")).to_have_count(0)
    # A disabled icon button is not drawn in e-ink, so it is found by label.
    expect(page.locator('button[aria-label="Send message"]')).to_be_disabled()
    expect(field).to_be_editable()
    expect(page.get_by_role("button", name="Copy message")).to_be_enabled()
    expect(field).to_have_value("dialog response")
    page.get_by_role("button", name="Hide composer").click()
    assert page.locator(".agent-composer").bounding_box() == collapsed_box
    page.get_by_role("button", name="Message agent", exact=True).click()
    expect(field).to_have_value("dialog response")
    (live / "session.json").write_text(
        json.dumps(
            {
                "pid": 42,
                "procStart": 123,
                "status": "idle",
                "sessionId": SESSION,
            }
        )
    )

    # The live poll, not the transcript file watcher, refreshes chat availability.
    expect(send).to_be_enabled()
    expect(page.locator(".message-field .ui-field-error")).to_have_count(0)
    expect(page.get_by_role("button", name="Copy message")).to_have_count(0)
    expect(field).to_have_value("dialog response")

    # Slash commands may produce only metadata; reloading must release the gate.
    field.fill("/compact")
    page.get_by_role("button", name="Send message").click()
    expect(field).not_to_be_editable()
    # No second send while delivering; a fast delivery may already have hidden it.
    expect(page.locator('button[aria-label="Send message"]:enabled')).to_have_count(0)
    page.reload()
    expect(field).to_be_enabled()
    field.fill("Keep me")

    def refuse_on_post(route: Route) -> None:
        nonlocal busy
        busy = True
        route.continue_()

    page.route("**/messages", refuse_on_post)
    page.get_by_role("button", name="Send message").click()
    # The live poll may disable Send first; e-ink draws no disabled icon button.
    expect(page.locator('button[aria-label="Send message"]')).to_have_attribute(
        "data-variant", "error"
    )
    expect(page.locator(".send-error")).to_have_text("No pane")
    expect(field).to_have_value("Keep me")
    composer = page.locator(".agent-composer")
    box = composer.bounding_box()
    assert box is not None and box["y"] >= 0
    assert box["y"] + box["height"] == pytest.approx(page.evaluate("innerHeight"), abs=1)


# Width (collapsed default below 900px, phone padding below 600px) and profile
# are independent paths: each is exercised once.
@pytest.mark.parametrize(("width", "profile"), [(390, "normal"), (1280, "eink")])
def test_composer_choice_and_focus(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
) -> None:
    home = tmp_path / "home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    (project / f"{SESSION}.jsonl").write_text(
        record(0, "user", TITLE) + record(1, "assistant", "Reading line.\n\n" * 80)
    )
    live = tmp_path / "live" / "sessions"
    live.mkdir(parents=True)
    (live / "session.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SESSION})
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live.parent)
    cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
    monkeypatch.setattr("jailbee.web.chat.load_repo_config", lambda path: cfg)
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "work-1", "status": "Running"}]
    incus.exec.side_effect = lambda name, command, timeout=None: (
        "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n" if "python3" in command else "%1 10\n"
    )
    homes = {"work": [("claude", home)]}
    server = make_server(agent_chat=True, incus_factory=lambda: incus, agent_homes=homes.get)
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    page.set_viewport_size({"width": width, "height": 800})
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    page.evaluate(
        """profile => {
        localStorage.setItem('jailbee.displayProfile', profile);
        localStorage.setItem('jailbee.interfaceScale', '100');
        localStorage.removeItem('jailbee.composerExpanded');
    }""",
        profile,
    )
    page.reload()
    field = page.get_by_role("textbox", name="Message agent")
    if width == 390:
        expect(field).to_have_count(0)
        page.get_by_role("button", name="Message agent", exact=True).click()
        expect(field).to_be_focused()
    else:
        expect(field).to_be_visible()
    composer = page.locator(".agent-composer")
    expect(composer.get_by_role("status")).to_have_count(0)
    expect(page.get_by_role("button", name="Insert newline", exact=True)).to_have_count(0)
    geometry = field.evaluate("""el => {
        const style = getComputedStyle(el);
        return {height: el.getBoundingClientRect().height,
            line: parseFloat(style.lineHeight),
            padding: parseFloat(style.paddingTop) + parseFloat(style.paddingBottom),
            border: parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth)};
    }""")
    one_row = geometry["height"]
    assert one_row == pytest.approx(
        max(44, geometry["line"] + geometry["padding"] + geometry["border"])
    )
    six_rows = 6 * geometry["line"] + geometry["padding"] + geometry["border"]
    for rows in range(2, 9):
        field.fill("\n".join(["line"] * rows))
        expect(field).to_have_value("\n".join(["line"] * rows))
        height = field.evaluate("el => el.getBoundingClientRect().height")
        assert height == pytest.approx(
            min(rows, 6) * geometry["line"] + geometry["padding"] + geometry["border"]
        )
    assert field.evaluate("el => el.scrollHeight > el.clientHeight")
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_function("""() => {
        const end = document.querySelector('.transcript').getBoundingClientRect().bottom;
        const top = document.querySelector('.agent-composer').getBoundingClientRect().top;
        const last = document.querySelector('.entry:last-child');
        const margin = parseFloat(getComputedStyle(last).marginBottom);
        return end <= top + 2 && top - end <= margin + 2;
    }""")
    field.fill("word " * 150)
    assert field.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(six_rows)
    field.fill("first\nsecond")
    assert field.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(
        2 * geometry["line"] + geometry["padding"] + geometry["border"]
    )
    field.fill("")
    assert field.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(one_row)
    # The panel is flush with the screen bottom, with its own 8px edge.
    assert composer.evaluate(
        "el => parseFloat(getComputedStyle(el).paddingBottom)"
    ) == pytest.approx(8)
    assert composer.evaluate("el => Math.abs(el.getBoundingClientRect().bottom - innerHeight) < 1")
    field.fill("Retained draft")
    page.get_by_role("button", name="Hide composer").click()
    expect(field).to_have_count(0)
    page.get_by_role("button", name="Message agent", exact=True).click()
    expect(field).to_have_value("Retained draft")
    page.get_by_role("button", name="Hide composer").click()
    page.reload()
    expect(field).to_have_count(0)
    page.get_by_role("button", name="Message agent", exact=True).click()
    expect(field).to_be_focused()


@pytest.mark.parametrize(("profile", "right_inset"), [("normal", 0), ("eink", 60)])
def test_collapsed_composer_floats_without_reserving_reader_height(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    profile: str,
    right_inset: int,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    open_transcript(page, make_server, tmp_path)
    page.evaluate(
        """profile => {
        localStorage.setItem('jailbee.displayProfile', profile);
        localStorage.setItem('jailbee.interfaceScale', '100');
        localStorage.setItem('jailbee.composerExpanded', '0');
    }""",
        profile,
    )
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Emulation.setSafeAreaInsetsOverride",
        {"insets": {"right": right_inset, "left": 0, "top": 0, "bottom": 0}},
    )
    page.reload()
    button = page.get_by_role("button", name="Message agent", exact=True)
    expect(button).to_be_visible()
    expect(page.locator(".agent-composer").get_by_role("status")).to_have_count(0)
    assert page.locator(".agent-composer").evaluate("el => el.getBoundingClientRect().height") == 0
    box = button.bounding_box()
    assert box is not None and box["width"] >= 48 and box["height"] >= 48
    assert box["x"] + box["width"] <= 390 - max(16, right_inset)
    # The collapsed composer does not reserve a full-width panel.
    page.wait_for_function("""() => {
        const end = document.querySelector('.transcript').getBoundingClientRect().bottom;
        return Math.abs(end - innerHeight) <= 2;
    }""")
    pause_reader_follow(page)
    cdp.send(
        "Emulation.setSafeAreaInsetsOverride",
        {"insets": {"right": right_inset, "left": 0, "top": 0, "bottom": 60}},
    )
    page.wait_for_function("""() => {
        const el = document.querySelector('[aria-label="Message agent"]');
        const a = el.getBoundingClientRect();
        return a.bottom <= innerHeight - 60 &&
            el.contains(document.elementFromPoint(a.x + a.width / 2, a.y + a.height / 2));
    }""")
    page.mouse.wheel(0, 100000)
    page.wait_for_function("""() => {
        const line = document.querySelector('.entry.assistant:last-child').getBoundingClientRect();
        const button = document.querySelector('[aria-label="Message agent"]')
            .getBoundingClientRect();
        return line.bottom <= button.top;
    }""")


# A coarse pointer only changes the phone layout's targets and field width;
# 768px sits at the content-width clamp, 1280px beyond it.
@pytest.mark.parametrize(
    ("width", "profile", "left", "right", "coarse"),
    [
        (390, "normal", 0, 0, False),
        (390, "normal", 0, 0, True),
        (390, "normal", 20, 28, True),
        (390, "eink", 20, 28, False),
        (768, "normal", 0, 0, False),
        (1280, "normal", 0, 0, False),
    ],
)
def test_composer_reclaims_phone_width_without_shrinking_touch_targets(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    width: int,
    profile: str,
    left: int,
    right: int,
    coarse: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    page.evaluate(
        """profile => {
        localStorage.setItem('jailbee.displayProfile', profile);
        localStorage.setItem('jailbee.interfaceScale', '100');
        localStorage.setItem('jailbee.composerExpanded', '1');
    }""",
        profile,
    )
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": coarse, "maxTouchPoints": 1})
    cdp.send(
        "Emulation.setSafeAreaInsetsOverride",
        {
            "insets": {"left": left, "right": right, "top": 0, "bottom": 0},
        },
    )
    try:
        page.reload()
        composer = page.locator(".agent-composer")
        panel = page.get_by_role("complementary", name="Answer questions")
        expect(panel).to_be_visible()
        box = composer.bounding_box()
        panel_box = panel.bounding_box()
        assert box is not None and panel_box is not None
        if width < 600:
            assert panel_box["x"] == pytest.approx(max(4, left))
            assert panel_box["width"] == pytest.approx(width - max(4, left) - max(4, right))
            for selector in [".panel-header", ".panel-content", "footer"]:
                region = panel.locator(selector).bounding_box()
                assert region is not None
                assert region["x"] >= panel_box["x"]
                assert region["x"] + region["width"] <= panel_box["x"] + panel_box["width"]
            content = panel.locator(".panel-content").bounding_box()
            assert content is not None and content["width"] >= panel_box["width"] - 2
            for button in panel.locator("button").all():
                target = button.bounding_box()
                assert target is not None and target["width"] >= 44 and target["height"] >= 44
        # Dismiss the offered set so the message-row width is independent of its count chip.
        panel.get_by_role("button", name="Discard answers", exact=True).click()
        panel.get_by_role("button", name="Confirm discard answers").click()
        field = page.get_by_role("textbox", name="Message agent")
        expect(field).to_be_visible()
        box = composer.bounding_box()
        field_box = field.bounding_box()
        assert box is not None and field_box is not None
        if width < 600:
            assert box["x"] == pytest.approx(0, abs=0.1)
            assert box["width"] == pytest.approx(width, abs=0.1)
            # Before: 16px outer insets, 8px inner padding/gaps, three 44px buttons.
            if profile == "normal" and left == right == 0:
                assert field_box["width"] >= (202 if coarse else 226)
            for button in composer.locator(".composer-controls button").all():
                target = button.bounding_box()
                assert target is not None and target["width"] >= 48 and target["height"] >= 48
        else:
            assert box["width"] == pytest.approx(width)
            transcript_box = page.locator(".transcript").bounding_box()
            assert transcript_box is not None
            assert field_box["x"] == pytest.approx(transcript_box["x"], abs=1)
    finally:
        cdp.detach()


@pytest.mark.parametrize("width", [390, 1440])
def test_footer_spans_viewport_and_aligns_content(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.evaluate("localStorage.setItem('jailbee.composerExpanded', '1')")
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Emulation.setSafeAreaInsetsOverride",
        {"insets": {"left": 0, "right": 0, "top": 0, "bottom": 20}},
    )
    page.reload()
    footer = page.locator(".agent-composer")
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel).to_be_visible()
    box = footer.bounding_box()
    assert box is not None and box["x"] == pytest.approx(0) and box["width"] == pytest.approx(width)
    assert footer.evaluate("el => parseFloat(getComputedStyle(el).paddingBottom)") >= 20
    assert panel.evaluate("el => getComputedStyle(el).borderLeftWidth") == "0px"
    assert panel.evaluate("el => getComputedStyle(el).borderRadius") == "0px"
    panel.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    expect(field).to_have_attribute("placeholder", "Message agent")
    assert not page.locator("label").filter(has_text="Message agent").is_visible()
    if width == 1440:
        field_box = field.bounding_box()
        transcript = page.locator(".transcript").bounding_box()
        assert field_box is not None and transcript is not None
        assert field_box["x"] == pytest.approx(transcript["x"], abs=1)


@pytest.mark.parametrize(("width", "profile"), [(390, "normal"), (1280, "eink")])
def test_reader_end_remains_above_composer(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    width: int,
    profile: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_transcript(page, make_server, tmp_path)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    if width == 390:
        page.get_by_role("button", name="Message agent", exact=True).click()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_visible()
    page.mouse.move(width / 2, 200)
    page.mouse.wheel(0, 100000)
    page.wait_for_function("""() => {
        const entry = document.querySelector('.entry.assistant:last-child').getBoundingClientRect();
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        return entry.bottom <= composer.top + 2;
    }""")


def test_composer_draft_is_shared_between_devices(
    page: Page,
    browser: Browser,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    (project / f"{SESSION}.jsonl").write_text(record(0, "user", TITLE))
    live = tmp_path / "live" / "sessions"
    live.mkdir(parents=True)
    (live / "session.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SESSION})
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live.parent)
    cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
    monkeypatch.setattr("jailbee.web.chat.load_repo_config", lambda path: cfg)
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "work-1", "status": "Running"}]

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
    homes = {"work": [("claude", home)]}
    server = make_server(agent_chat=True, incus_factory=lambda: incus, agent_homes=homes.get)
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    session_url = f"{server.url}/#/repos/work/sessions/claude/{SESSION}"
    phone = page
    desk = browser.new_context().new_page()
    for device in (phone, desk):
        log_in_with_pin(device, server.url, server.pin.current)
        device.evaluate("() => localStorage.setItem('jailbee.composerExpanded', '1')")
        device.goto(session_url)
    phone_field = phone.get_by_role("textbox", name="Message agent")
    desk_field = desk.get_by_role("textbox", name="Message agent")
    expect(phone_field).to_be_editable()
    expect(desk_field).to_be_editable()

    phone_field.fill("Started on the phone")
    expect(desk_field).to_have_value("Started on the phone")
    desk_field.fill("Started on the phone, finished at the desk")
    expect(phone_field).to_have_value("Started on the phone, finished at the desk")
    # A device opening the session later finds the draft the server holds.
    desk.reload()
    expect(desk.get_by_role("textbox", name="Message agent")).to_have_value(
        "Started on the phone, finished at the desk"
    )
    # Sending clears the draft on every device.
    desk_field = desk.get_by_role("textbox", name="Message agent")
    expect(desk_field).to_be_editable()
    desk_field.press("Enter")
    expect(desk_field).to_have_value("")
    expect(phone_field).to_have_value("")
    wait_until(lambda: incus.exec_with_input.called)
    assert incus.exec_with_input.call_args.args[2] == "Started on the phone, finished at the desk"
