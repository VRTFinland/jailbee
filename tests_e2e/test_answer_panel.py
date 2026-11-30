"""Answer the latest assistant's questions through the real reader and send route."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_status import AgentSummary
from jailbee.config import Config, resolve_agents_raw
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, TITLE, record

QUESTIONS = """This paragraph mentions Q1 and Q12 but is not either question.

```markdown
❓ **Q1** - **Example only**: Never highlight this code sample.
```

❓ **Q12** - **Deployment**: Choose a deployment.

a) Canary deployment
b) All at once
➡️ a: Safer rollout.

❓ **Q1** - **Owner**: Who should own this?

Keep this context visible while answering.
"""


def select_question(panel: Locator, number: int) -> None:
    for _ in range(30):
        label = panel.locator(".question-title").get_attribute("aria-label") or ""
        match = re.search(r"Show Q(\d+) in conversation", label)
        assert match is not None
        current = int(match.group(1))
        if current == number:
            return
        name = "Next (Enter)" if current < number else "Previous (Shift+Enter)"
        panel.get_by_role("button", name=name).click()
    raise AssertionError(f"Question {number} not found")


# Marks the page once the live socket reports the chat availability check's
# outcome. REST can enable the composer before subscribe's checking/available
# appends arrive; geometry measured before then can shift under load.
TRACK_CHAT_READY = """(() => {
    const Socket = WebSocket;
    window.WebSocket = class extends Socket {
        constructor(...args) {
            super(...args);
            this.addEventListener('message', event => {
                const message = JSON.parse(event.data);
                if (message.type === 'append' && message.chat &&
                    message.chat.code !== 'checking')
                    window.initialChatReady = true;
            });
        }
    };
})()"""


def wait_for_chat_ready(page: Page) -> None:
    """Wait for the reloaded page's chat availability and its web fonts."""
    page.wait_for_function("() => window.initialChatReady === true")
    page.evaluate("() => document.fonts.ready.then(() => undefined)")


def open_questions(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    profile: str = "normal",
    controls: str = "bar",
    latest: str = QUESTIONS,
    blocks: list[dict[str, object]] | None = None,
    uploads_enabled: bool = True,
) -> tuple[E2EServer, Path, Mock]:
    home = tmp_path / "home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    transcript = project / f"{SESSION}.jsonl"
    transcript.write_text(
        record(0, "user", TITLE)
        + record(1, "assistant", QUESTIONS)
        + record(2, "assistant", "Earlier reasoning.\n\n" * 40 + latest)
    )
    if blocks is not None:
        message = json.loads(record(2, "assistant", ""))
        message["message"]["content"] = blocks
        transcript.write_text(record(0, "user", TITLE) + json.dumps(message) + "\n")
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
    incus.list_containers.return_value = [{"name": "work-1", "status": "Running"}]

    def execute(name: str, command: list[str]) -> str:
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
    from jailbee.config.models_remote import RemoteWebUploadsConfig

    server = make_server(
        agent_chat=True,
        incus_factory=lambda: incus,
        agent_homes=homes.get,
        uploads=RemoteWebUploadsConfig(enabled=uploads_enabled),
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate(
        """({profile, controls}) => {
            localStorage.setItem('jailbee.composerExpanded', '1');
            localStorage.setItem('jailbee.displayProfile', profile);
            localStorage.setItem('jailbee.pageControls', controls);
            localStorage.setItem('jailbee.theme', profile === 'eink' ? 'eink' : 'light');
        }""",
        {"profile": profile, "controls": controls},
    )
    page.add_init_script(TRACK_CHAT_READY)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    page.reload()
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
    wait_for_chat_ready(page)
    wait_until(lambda: len(server.watches.open) == 1)
    return server, transcript, incus


def test_keyboard_answers_send_full_round(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer").focus()
    page.keyboard.type("Owner team")
    page.keyboard.press("Enter")
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Owner team\nQ12: b"


def test_compact_footer_fits_phone_width(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 360, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    buttons = panel.locator("footer").get_by_role("button")
    assert buttons.count() == 4
    bounds = [buttons.nth(i).bounding_box() for i in range(buttons.count())]
    assert all(box is not None for box in bounds)
    assert len({round(box["y"]) for box in bounds if box}) == 1
    assert all(box["x"] >= 0 and box["x"] + box["width"] <= 360 for box in bounds if box)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_card_hides_questions_and_shows_pending_badge(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(page.get_by_role("textbox", name="Message agent")).to_have_count(0)
    page.get_by_role("button", name="Hide composer").click()
    expect(panel).to_be_hidden()
    button = page.get_by_role("button", name="Message agent, 2 pending questions")
    expect(button).to_be_visible()
    button.click()
    expect(panel.get_by_role("button", name="Hide composer")).to_be_visible()
    expect(page.get_by_role("textbox", name="Message agent")).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_free_text_enter_advances_then_send_submits_answers(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 1)
    field = panel.get_by_role("textbox", name="Answer", exact=True)
    field.fill("Owner team")
    field.press("Shift+Enter")
    expect(field).to_have_value("Owner team\n")
    field.press("Enter")
    assert incus.exec_with_input.call_count == 0
    panel.get_by_role("button", name="Send (Enter)").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Owner team \nQ12: a"


def test_real_message_records_form_one_set_without_newer_message_notice(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch)
    blocks: list[list[dict[str, object]]] = [
        [{"type": "thinking", "thinking": "Consider rollout."}],
        [
            {"type": "text", "text": "❓ **Q21** - **Deploy**: Choose.\na) Canary\n"},
            {"type": "text", "text": "b) Direct\n➡️ a: Safe\n"},
        ],
        [{"type": "text", "text": "❓ **Q22** - **Owner**: Who?"}],
    ]
    rows = [record(0, "user", TITLE)]
    for index, content in enumerate(blocks, start=1):
        row = json.loads(record(index, "assistant", ""))
        row["message"].update(id="msg_shared", content=content)
        rows.append(json.dumps(row) + "\n")
    transcript.write_text("".join(rows))
    page.reload()
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.get_by_text("Q21 · Deploy", exact=False)).to_be_visible()
    expect(panel.get_by_role("radio", name="b) Direct", exact=True)).to_be_visible()
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("edited draft")
    select_question(panel, 22)
    expect(panel.get_by_text("Q22 · Owner", exact=False)).to_be_visible()
    wait_until(lambda: len(server.watches.open) == 1)
    tool = json.loads(record(4, "assistant", ""))
    tool["message"].update(
        id="msg_shared",
        content=[
            {"type": "tool_use", "id": "call-1", "name": "Bash", "input": {"command": "true"}}
        ],
    )
    with transcript.open("a") as stream:
        stream.write(json.dumps(tool) + "\n")
    server.watches.open[-1].fire()
    expect(page.get_by_role("button", name="Bash true", exact=True)).to_be_attached()
    expect(panel.get_by_text("A newer message arrived", exact=False)).to_have_count(0)
    expect(panel.get_by_role("combobox", name="Question set")).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_untouched_question_set_follows_new_questions(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q20** - **New owner**: Name a team."))
    server.watches.open[-1].fire()
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.locator(".question-title")).to_contain_text("Q20")
    expect(panel.get_by_text("Q20 · New owner", exact=False)).to_be_visible()
    expect(panel.get_by_text("A newer message arrived", exact=False)).to_have_count(0)
    page.reload()
    expect(panel.get_by_text("Q20 · New owner", exact=False)).to_be_visible()
    expect(panel.get_by_role("combobox", name="Question set")).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_answer_toolbar_stays_fixed_while_options_scroll(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    options = "\n".join(f"{chr(97 + i)}) Option {i} " + "long text " * 8 for i in range(12))
    open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        profile=profile,
        latest=f"❓ **Q1** - **Long choices**: Choose.\n{options}",
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    area = panel.locator(".panel-content")
    header = panel.locator("header")
    footer = panel.locator("footer")
    before = (header.bounding_box(), footer.bounding_box())
    assert area.evaluate("el => el.scrollHeight > el.clientHeight")
    area.evaluate("el => el.scrollTop = el.scrollHeight")
    assert area.evaluate("el => el.scrollTop") > 0
    assert (header.bounding_box(), footer.bounding_box()) == before
    expect(footer).to_be_in_viewport()
    panel.get_by_role("radio").first.check()
    expect(panel.get_by_role("button", name="Send (Enter)")).to_be_in_viewport()
    assert panel.evaluate(
        "el => el.getBoundingClientRect().height <= parseFloat(getComputedStyle(el).maxHeight) + 1"
    )


@pytest.mark.parametrize("profile", ["normal", "eink"])
@pytest.mark.parametrize("question_count", [3, 6])
def test_compact_header_step_hit_targets(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    question_count: int,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    questions = "\n\n".join(
        f"❓ **Q{i}** - **Choice {i}**: Choose.\na) Yes\nb) No"
        for i in range(1, question_count + 1)
    )
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile, latest=questions)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.get_by_role("navigation", name="Answer steps")).to_have_count(0)
    title = panel.locator(".question-title")
    title_box = title.bounding_box()
    assert title_box is not None and title_box["width"] > 0
    expect(panel.get_by_role("button", name="Hide composer", exact=True)).to_be_in_viewport()
    assert title.evaluate("el => getComputedStyle(el).whiteSpace") == "nowrap"
    assert title.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") == panel.evaluate(
        "el => parseFloat(getComputedStyle(el).fontSize)"
    )
    assert panel.locator("header").evaluate("el => el.scrollWidth <= el.clientWidth")


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize(
    "profile,controls",
    [("normal", "bar"), ("eink", "bar"), ("eink", "side"), ("eink", "indicator")],
)
def test_question_jump_reserves_readable_space(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
    controls: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile, controls=controls)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 12)
    panel.locator(".question-title").click()
    expect(page.locator(".question-highlight").first).to_contain_text("Choose a deployment.")
    expect(page.locator(".question-highlight").last).to_contain_text("Safer rollout.")
    select_question(panel, 1)
    panel.locator(".question-title").click()
    highlighted = page.locator(".question-highlight").first
    expect(highlighted).to_contain_text("Who should own this?")
    expect(highlighted).not_to_contain_text("Deployment")
    expect(highlighted).not_to_contain_text("Example only")
    expect(highlighted).not_to_contain_text("This paragraph mentions")
    assert highlighted.evaluate("el => el.closest('.entry').id") == "entry-entry-2:0"
    for folded in [False, True]:
        if folded:
            panel.get_by_role("button", name="Hide composer", exact=True).click()
            page.get_by_role("button", name=re.compile("Message agent, .* pending")).click()
        panel.locator(".question-title").click()
        page.wait_for_function("""() => {
            const panel = document.querySelector('.answer-panel').getBoundingClientRect();
            const composer = document.querySelector('.agent-composer').getBoundingClientRect();
            const header = document.querySelector('.title-bar').getBoundingClientRect();
            const target = document.querySelector('.question-highlight').getBoundingClientRect();
            return panel.top >= composer.top && panel.bottom <= composer.bottom &&
                composer.top >= header.bottom && target.top >= header.bottom - 2 &&
                target.top < composer.top;
        }""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_answers_share_composer_send_gate_and_confirm_in_transcript(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 12)
    expect(panel.get_by_role("radio", name=re.compile("Canary deployment"))).to_be_checked()
    expect(panel.get_by_role("button", name="Send (Enter)")).to_be_enabled()
    panel.get_by_role("radio", name="b) All at once", exact=True).check()
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("after review")
    select_question(panel, 1)
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Operations")
    select_question(panel, 12)
    expect(panel.get_by_role("radio", name="b) All at once", exact=True)).to_be_checked()
    panel.get_by_role("button", name="Hide composer", exact=True).click()
    expect(panel).to_be_hidden()
    page.get_by_role("button", name=re.compile("Message agent, .* pending")).click()
    expect(panel.get_by_role("textbox", name="Optional note")).to_have_value("after review")
    select_question(panel, 1)
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Platform")
    select_question(panel, 12)
    message = "Q1: Platform\nQ12: b – after review"  # noqa: RUF001
    panel.get_by_role("button", name="Send (Enter)").click()
    composer = page.get_by_role("textbox", name="Message agent")
    expect(panel).to_have_count(0)
    expect(composer).not_to_be_editable()
    expect(composer).to_be_focused()
    assert incus.exec_with_input.call_count == 1
    assert incus.exec_with_input.call_args.args[2] == message
    with transcript.open("a") as stream:
        stream.write(record(3, "user", message))
    server.watches.open[-1].fire()
    expect(composer).to_be_enabled()
    expect(composer).to_have_value("")
    if profile == "eink":
        page.get_by_role("button", name=re.compile("Jump to end")).click()
    sent = page.locator(".entry.user").last.get_by_role("region", name="Sent answers")
    expect(sent).to_contain_text("Q1: Platform")
    expect(sent).to_contain_text("Q12: b")
    expect(sent).to_contain_text("after review")
    composer.fill("From composer")
    page.get_by_role("button", name="Send message").click()
    expect(panel).to_have_count(0)
    wait_until(lambda: incus.exec_with_input.call_count == 2)
    page.reload()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_enabled()
    expect(panel).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_panel_refusal_keeps_answers_and_latest_message_controls_scope(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 1)
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Keep this answer")
    select_question(panel, 12)
    original = incus.exec.side_effect

    def refuse(route: Route) -> None:
        def execute(name: str, command: list[str]) -> str:
            if "list-panes" in " ".join(command):
                return ""
            return str(original(name, command))

        incus.exec.side_effect = execute
        route.continue_()

    page.route("**/messages", refuse)
    with page.expect_response("**/messages") as response:
        panel.get_by_role("button", name="Send (Enter)").click()
    assert response.value.json()["code"] == "no_pane"
    expect(panel.get_by_role("button", name="Send (Enter)")).to_be_enabled()
    select_question(panel, 1)
    expect(panel.get_by_role("textbox", name="Answer")).to_have_value("Keep this answer")
    assert incus.exec_with_input.call_count == 0
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "A newer plain answer; no question set."))
    server.watches.open[-1].fire()
    if profile == "normal":
        expect(
            page.get_by_text("A newer plain answer; no question set.", exact=True)
        ).to_be_attached()
    expect(panel.get_by_role("textbox", name="Answer")).to_have_value("Keep this answer")
    page.reload()
    expect(panel.get_by_role("textbox", name="Answer")).to_have_value("Keep this answer")
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    expect(panel).to_be_visible()
    panel.get_by_role("button", name="Keep answers", exact=True).click()
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    panel.get_by_role("button", name="Confirm discard answers", exact=True).click()
    expect(panel).to_have_count(0)
    page.reload()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_visible()
    expect(panel).to_have_count(0)


@pytest.mark.parametrize("latest", ["No questions in this answer.", "❓ **Q99** wrong format"])
def test_old_questions_never_resurface_when_latest_has_no_parseable_set(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    latest: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()


def test_question_jump_handles_markdown_soft_breaks(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = (
        "Context before questions.\n❓ **Q12** - **Deploy**: Choose.\n"
        "a) Canary\n➡️ a: Safe\n❓ **Q1** - **Owner**: Who?"
    )
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 1)
    panel.locator(".question-title").click()
    expect(page.locator(".question-highlight")).to_have_text("❓ Q1 - Owner: Who?")
    expect(page.locator(".question-highlight")).to_be_in_viewport()


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_drafts_merge_reload_and_send_all_sources(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Old owner")
    select_question(panel, 12)
    panel.get_by_role("radio", name="b) All at once", exact=True).check()
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("original draft")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q20** - **New owner**: Name a team."))
    server.watches.open[-1].fire()
    expect(
        panel.get_by_role("button", name=re.compile(r"^Show Q12 in conversation"))
    ).to_contain_text("older")
    expect(panel.get_by_role("textbox", name="Optional note")).to_be_focused()
    expect(panel.get_by_role("textbox", name="Optional note")).to_have_value("original draft")
    expect(panel.get_by_role("button", name="Hide composer")).to_be_visible()
    expect(panel.get_by_role("status")).to_contain_text("A newer message arrived")
    expect(panel.get_by_role("navigation", name="Answer steps")).to_have_count(0)
    select_question(panel, 20)
    panel.get_by_role("textbox", name="Answer", exact=True).fill("New owner")
    panel.locator(".question-title").click()
    expect(page.locator(".question-highlight")).to_contain_text("Name a team.")
    select_question(panel, 12)
    panel.locator(".question-title").click()
    expect(page.locator(".question-highlight").first).to_contain_text("Choose a deployment.")
    expect(page.locator(".question-highlight").last).to_contain_text("Safer rollout.")
    page.reload()
    select_question(panel, 20)
    message = "Q1: Old owner\nQ12: b – original draft\nQ20: New owner"  # noqa: RUF001 - Spec separator.
    panel.get_by_role("button", name="Send (Enter)").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == message
    expect(panel).to_have_count(0)
    page.reload()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_enabled()
    expect(panel).to_have_count(0)
