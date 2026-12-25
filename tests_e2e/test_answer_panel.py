"""Answer the latest assistant's questions through the real reader and send route."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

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

❓ **Q1** - **Owner**: Who should own this?

Keep this context visible while answering.

❓ **Q12** - **Deployment**: Choose a deployment.

a) Canary deployment
b) All at once
➡️ a: Safer rollout.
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
    theme: str | None = None,
    latest: str = QUESTIONS,
    blocks: list[dict[str, object]] | None = None,
    uploads_enabled: bool = True,
    max_file_mib: int = 500,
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
    from jailbee.config.models_remote import RemoteWebUploadsConfig

    server = make_server(
        agent_chat=True,
        incus_factory=lambda: incus,
        agent_homes=homes.get,
        uploads=RemoteWebUploadsConfig(enabled=uploads_enabled, max_file_mib=max_file_mib),
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION,))
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate(
        """({profile, theme}) => {
            localStorage.setItem('jailbee.composerExpanded', '1');
            localStorage.setItem('jailbee.displayProfile', profile);
            localStorage.setItem('jailbee.theme', theme ?? (profile === 'eink' ? 'eink' : 'light'));
        }""",
        {"profile": profile, "theme": theme},
    )
    page.add_init_script(TRACK_CHAT_READY)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    page.reload()
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
    wait_for_chat_ready(page)
    wait_until(lambda: len(server.watches.open) == 1)
    return server, transcript, incus


def test_keyboard_focus_on_open_and_tab_cycle(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = "❓ **Q1** - **Deploy**: Choose.\n\na) Canary\nb) All at once\n➡️ a: Safe"
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    selected = panel.get_by_role("radio", name=re.compile("Canary"))
    expect(selected).to_be_focused()
    page.keyboard.press("b")
    expect(panel.get_by_role("radio", name=re.compile("All at once"))).to_be_checked()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Preview message")).to_be_focused()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Optional note")).to_be_focused()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Discard answers")).to_be_focused()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Send (Enter)")).to_be_focused()
    page.keyboard.press("Tab")
    composer = page.get_by_role("textbox", name="Message agent")
    expect(composer).to_be_focused()
    composer.fill("Unsent draft")
    page.keyboard.press("Shift+Tab")
    expect(panel.get_by_role("radio", name=re.compile("All at once"))).to_be_focused()
    panel.get_by_role("button", name="Optional note").click()
    note = panel.get_by_role("textbox", name="Optional note")
    note.fill("Remember this")
    panel.get_by_role("radio", name=re.compile("All at once")).focus()
    page.keyboard.press("Tab")
    expect(note).to_be_focused()
    page.keyboard.press("Tab")
    expect(note).not_to_be_focused()
    expect(panel).to_be_visible()
    panel.get_by_role("button", name="Hide composer").click()
    page.get_by_role("button", name=re.compile("Message agent, .* pending")).click()
    expect(panel.get_by_role("radio", name=re.compile("All at once"))).to_be_focused()
    expect(note).to_have_value("Remember this")


def test_incoming_questions_do_not_steal_message_focus(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Write message").click()
    composer = page.get_by_role("textbox", name="Message agent")
    composer.fill("Draft in progress")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q4** - **New**: Choose.\n\na) One\nb) Two"))
    server.watches.open[-1].fire()
    expect(page.get_by_text("New", exact=False).last).to_be_attached()
    expect(composer).to_be_focused()
    expect(composer).to_have_value("Draft in progress")
    expect(panel).to_be_hidden()


def test_default_option_highlight_and_scroll_gap(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1000, "height": 800})
    latest = "❓ **Q1** - **Deploy**: Choose.\n\na) Canary\nb) All at once\n➡️ a: Safe"
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    selected = page.locator(".question-highlight .question-option-selected")
    expect(selected).to_contain_text("Canary")
    page.wait_for_function("""() => {
        const last = document.querySelectorAll('.question-highlight');
        const block = last[last.length - 1];
        const composer = document.querySelector('.agent-composer');
        if (!block || !composer) return false;
        const gap = composer.getBoundingClientRect().top - block.getBoundingClientRect().bottom;
        const line = parseFloat(getComputedStyle(block).lineHeight);
        return window.scrollY > 0 && Math.abs(gap - line) <= 2;
    }""")
    geometry = page.evaluate("""() => {
        const blocks = [...document.querySelectorAll('.question-highlight')];
        const last = blocks.at(-1);
        const composerTop = document.querySelector('.agent-composer').getBoundingClientRect().top;
        return {gap: composerTop - last.getBoundingClientRect().bottom,
            line: parseFloat(getComputedStyle(last).lineHeight), scroll: window.scrollY};
    }""")
    assert geometry["scroll"] > 0, geometry
    assert abs(geometry["gap"] - geometry["line"]) <= 2, geometry


@pytest.mark.parametrize(
    ("theme", "profile"),
    [("Light", "normal"), ("Dark", "normal"), ("E-ink", "normal"), ("Dark", "e-ink")],
)
def test_answer_chips_distinguish_selection_recommendation_focus_and_disabled(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.goto(f"{page.url.split('#')[0]}#/ui")
    scope = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
    )
    group = scope.locator(".group").filter(
        has=page.get_by_role("heading", name="Answer open", exact=True)
    )
    panel = group.get_by_role("complementary", name="Answer questions")
    recommended = panel.locator('input[value="a"] + span')
    other = panel.locator('input[value="b"] + span')
    expect(recommended).to_have_class("recommended")
    expect(recommended).to_have_text("a")
    expect(other).to_have_text("b")
    expect(panel.locator('input[value="a"]')).to_be_checked()

    def look(chip: Locator) -> dict[str, str]:
        result: dict[str, str] = chip.evaluate("""el => {
            const s = getComputedStyle(el);
            return {background: s.backgroundColor, color: s.color,
                border: s.borderStyle, borderColor: s.borderColor,
                outline: s.outlineStyle, opacity: s.opacity, decoration: s.textDecorationLine};
        }""")
        return result

    recommended_look = look(recommended)
    assert recommended_look["border"] == "dashed", recommended_look
    assert recommended_look["borderColor"] != recommended_look["background"], recommended_look
    # Keyboard focus must add a separate solid ring, without replacing the recommendation.
    panel.locator('input[value="a"]').focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    focused = look(recommended)
    assert focused["outline"] == "solid", focused
    assert focused["border"] == "dashed", focused
    panel.locator('input[value="b"]').check()
    expect(panel.locator('input[value="a"]')).not_to_be_checked()
    selected, unselected = look(other), look(recommended)
    assert selected["background"] != unselected["background"], (selected, unselected)
    if theme == "E-ink" or profile == "e-ink":
        assert selected["background"] == "rgb(0, 0, 0)", selected
        assert selected["color"] == "rgb(255, 255, 255)", selected
    # Exercise native disabled styling without request timing; Vitest covers busy -> disabled.
    panel.locator('input[type="radio"]').evaluate_all(
        "els => els.forEach(el => el.disabled = true)"
    )
    disabled = look(other)
    if theme == "E-ink" or profile == "e-ink":
        assert disabled["decoration"] == "line-through", disabled
        assert disabled["background"] == selected["background"], disabled
    else:
        assert float(disabled["opacity"]) < 1, disabled


def test_transcript_option_click_selects_only_open_set(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = (
        "❓ **Q1** - **First**: Choose.\n\na) Alpha\nb) Beta\n\n"
        "❓ **Q2** - **Second**: Choose.\n\na) Gamma\nb) Delta"
    )
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    beta = page.locator('[data-question-option="b"]').filter(has_text="Beta")
    delta = page.locator('[data-question-option="b"]').filter(has_text="Delta")
    expect(beta).to_have_css("cursor", "pointer")
    beta.click()
    expect(panel.get_by_role("radio", name="b) Beta")).to_be_checked()
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text("Beta")
    delta.click()
    expect(panel.get_by_role("radio", name="b) Delta")).to_be_checked()
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text("Delta")
    closed = page.locator('[data-question-option="b"]').filter(has_text="All at once").first
    expect(closed).not_to_have_css("cursor", "pointer")
    closed.click()
    expect(panel.get_by_role("radio", name="b) Delta")).to_be_checked()
    panel.get_by_role("button", name="Hide composer").click()
    expect(delta).not_to_have_css("cursor", "pointer")
    beta.click()
    expect(panel).to_be_hidden()
    page.get_by_role("button", name=re.compile("Message agent, .* pending")).click()
    expect(panel.get_by_role("radio", name="b) Delta")).to_be_checked()


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_transcript_option_click_keeps_reading_position(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    from tests_e2e.test_session_reading import wait_for_scroll_settled

    latest = (
        "❓ **Q1** - **First**: Choose.\n\na) Alpha\nb) Beta\n\n"
        + "Context between questions.\n\n" * 8
        + "❓ **Q2** - **Second**: Choose.\n\na) Gamma\nb) Delta"
    )
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    delta = page.locator('[data-question-option="b"]').filter(has_text="Delta")
    delta.evaluate("el => window.scrollTo(0, el.getBoundingClientRect().top + scrollY - 250)")
    wait_for_scroll_settled(page)
    position = page.evaluate("window.scrollY")
    delta.click()
    expect(panel.get_by_role("radio", name="b) Delta")).to_be_checked()
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text("Delta")
    wait_for_scroll_settled(page)
    assert page.evaluate("window.scrollY") == position


def test_formatted_transcript_options_are_clickable(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = "❓ **Q1** - **Pick**: Choose.\n\na) Use **bold** and `code`\nb) Use **other**"
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    transcript = page.locator(".transcript")
    transcript.get_by_text("bold", exact=True).click()
    expect(panel.locator('input[value="a"]')).to_be_checked()
    expect(transcript.locator(".question-option-selected strong")).to_have_text("bold")
    transcript.get_by_text("other", exact=True).click()
    expect(panel.locator('input[value="b"]')).to_be_checked()
    transcript.get_by_text("code", exact=True).click()
    expect(panel.locator('input[value="a"]')).to_be_checked()


@pytest.mark.parametrize(
    "theme,profile", [("light", "normal"), ("dark", "normal"), ("eink", "eink"), ("dark", "eink")]
)
def test_answer_option_links_remain_readable(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    profile: str,
) -> None:
    latest = (
        "Ordinary [plain link](https://example.com/plain).\n\n"
        "❓ **Q1** - **Pick**: Choose.\n\n"
        "a) Use [selected link](https://example.com/selected) here\n"
        "b) Use [other link](https://example.com/other) here\n➡️ a: Safe"
    )
    open_questions(
        page, make_server, tmp_path, monkeypatch, latest=latest, theme=theme, profile=profile
    )
    page.locator("html").evaluate(
        "(el, scope) => { el.dataset.theme = scope.theme; el.dataset.profile = scope.profile; }",
        {"theme": theme, "profile": profile},
    )
    transcript = page.locator(".transcript")
    selected = transcript.locator('.question-option-selected[data-question-option="a"]')
    other = transcript.locator('[data-question-option="b"]').last
    plain = transcript.get_by_role("link", name="plain link")
    selected_link = selected.get_by_role("link", name="selected link")
    other_link = other.get_by_role("link", name="other link")

    def style(link: Locator) -> dict[str, str]:
        styles: dict[str, str] = link.evaluate("""el => {
            const s = getComputedStyle(el);
            return {color: s.color, decoration: s.textDecorationLine};
        }""")
        return styles

    def check_highlight(option: Locator, link: Locator) -> None:
        result = option.evaluate("""el => {
            const option = getComputedStyle(el), link = getComputedStyle(el.querySelector('a'));
            const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d');
            canvas.width = canvas.height = 1;
            const ancestors = [];
            for (let node = el; node; node = node.parentElement) ancestors.unshift(node);
            ctx.fillStyle = 'white'; ctx.fillRect(0, 0, 1, 1);
            for (const node of ancestors) {
                ctx.fillStyle = getComputedStyle(node).backgroundColor; ctx.fillRect(0, 0, 1, 1);
            }
            const background = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
            ctx.fillStyle = link.color; ctx.fillRect(0, 0, 1, 1);
            const foreground = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
            const luminance = rgb => rgb.map(c => {
                c /= 255; return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
            }).reduce((sum, c, i) => sum + c * [.2126, .7152, .0722][i], 0);
            const a = luminance(foreground), b = luminance(background);
            return {color: link.color, optionColor: option.color,
                contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05)};
        }""")
        assert result["color"] == result["optionColor"]
        assert result["contrast"] >= 4.5
        assert "underline" in style(link)["decoration"]

    expect(selected_link).to_be_visible()
    page.mouse.move(0, 0)
    baseline_plain, baseline_other = style(plain), style(other_link)
    assert baseline_other == baseline_plain
    check_highlight(selected, selected_link)
    other.hover()
    check_highlight(other, other_link)
    page.mouse.move(0, 0)
    assert style(other_link) == baseline_other
    assert style(plain) == baseline_plain


@pytest.mark.parametrize("code_text", ["deploy", "src/app.py"])
@pytest.mark.parametrize(
    "theme,profile", [("light", "normal"), ("dark", "normal"), ("eink", "eink"), ("dark", "eink")]
)
def test_selected_option_inline_code_contrast(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    profile: str,
    code_text: str,
) -> None:
    latest = f"❓ **Q1** - **Pick**: Choose.\n\na) Use `{code_text}`\nb) Skip"
    open_questions(
        page, make_server, tmp_path, monkeypatch, latest=latest, theme=theme, profile=profile
    )
    # E-ink mode normalizes persisted dark/e-ink settings to the e-ink theme.
    # Scope the intended combination explicitly, as gallery panels do, so the
    # profile selector is tested independently from the theme selector.
    page.locator("html").evaluate(
        "(el, scope) => { el.dataset.theme = scope.theme; el.dataset.profile = scope.profile; }",
        {"theme": theme, "profile": profile},
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("radio", name=f"a) Use `{code_text}`").check()
    code = page.locator(".question-highlight .question-option-selected code")
    expect(code).to_have_text(code_text)
    result = code.evaluate("""el => {
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 1;
        const ctx = canvas.getContext('2d');
        const ancestors = [];
        for (let node = el; node; node = node.parentElement) ancestors.unshift(node);
        ctx.fillStyle = 'white'; ctx.fillRect(0, 0, 1, 1);
        for (const node of ancestors) {
            ctx.fillStyle = getComputedStyle(node).backgroundColor;
            ctx.fillRect(0, 0, 1, 1);
        }
        const background = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
        ctx.fillStyle = getComputedStyle(el).color; ctx.fillRect(0, 0, 1, 1);
        const foreground = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
        const luminance = rgb => rgb.map(c => {
            c /= 255; return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
        }).reduce((sum, c, i) => sum + c * [.2126, .7152, .0722][i], 0);
        const a = luminance(foreground), b = luminance(background);
        return {contrast: (Math.max(a, b) + .05) / (Math.min(a, b) + .05),
            outline: getComputedStyle(el).outlineStyle};
    }""")
    assert result["contrast"] >= 4.5
    if theme == "eink" or profile == "eink":
        assert result["outline"] == "solid"


def test_other_clears_the_recommended_transcript_highlight(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = "❓ **Q1** - **Deploy**: Choose.\n\na) Canary\nb) All at once\n➡️ a: Safe"
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    selected = page.locator(".question-highlight .question-option-selected")
    expect(selected).to_contain_text("Canary")
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("radio", name="Other").check()
    expect(selected).to_have_count(0)


def test_message_send_keeps_unhandled_questions_open(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer").fill("Owner team")
    panel.get_by_role("button", name="Write message").click()
    expect(page.get_by_text("+ answers to 1 question · 1 left open")).to_be_visible()
    page.get_by_role("textbox", name="Message agent").fill("Context")
    page.get_by_role("button", name="Send message").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Owner team\n\nContext"
    page.get_by_role("button", name="Back to questions (1)").click()
    expect(panel.get_by_role("button", name=re.compile("Show Q12 in conversation"))).to_be_visible()
    page.reload()
    expect(
        page.get_by_role("complementary", name="Answer questions").get_by_role(
            "button", name=re.compile("Show Q12 in conversation")
        )
    ).to_be_visible()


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
    expect(panel.get_by_role("button", name="Press Enter again to send")).to_be_visible()
    assert incus.exec_with_input.call_count == 0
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
    assert buttons.count() == 5
    bounds = [buttons.nth(i).bounding_box() for i in range(buttons.count())]
    assert all(box is not None for box in bounds)
    assert len({round(box["y"]) for box in bounds if box}) == 1
    assert all(box["x"] >= 0 and box["x"] + box["width"] <= 360 for box in bounds if box)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_answer_toolbar_stays_visible_with_compact_options(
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
    expect(panel.get_by_role("radio")).to_have_count(13)
    assert not area.evaluate("el => el.scrollHeight > el.clientHeight")
    expect(header).to_be_in_viewport()
    expect(footer).to_be_in_viewport()
    panel.get_by_role("radio").first.check()
    expect(panel.get_by_role("button", name="Send (Enter)")).to_be_in_viewport()
    assert panel.evaluate(
        "el => el.getBoundingClientRect().height <= parseFloat(getComputedStyle(el).maxHeight) + 1"
    )


@pytest.mark.parametrize(("question_count", "profile"), [(3, "normal"), (6, "eink")])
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


# Width (phone layout below 600px) and profile (e-ink placement) are
# independent paths: each is exercised once.
@pytest.mark.parametrize(("width", "profile"), [(390, "normal"), (1280, "eink")])
def test_question_jump_reserves_readable_space(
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


def test_question_motion_keeps_focus_and_places_source(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 12)
    page.clock.install()
    select_question(panel, 1)
    answer = panel.get_by_role("textbox", name="Answer", exact=True)
    answer.focus()
    page.clock.fast_forward(500)
    expect(answer).to_be_focused()
    page.wait_for_function("""() => {
        const source = document.querySelector('.question-highlight');
        const header = document.querySelector('.title-bar');
        const composer = document.querySelector('.agent-composer');
        if (!source || !header || !composer) return false;
        const target = source.getBoundingClientRect();
        return target.top >= header.getBoundingClientRect().bottom - 2 &&
            target.top < composer.getBoundingClientRect().top;
    }""")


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
    panel.get_by_role("button", name="Press Enter again to send").click()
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
        def execute(name: str, command: list[str], timeout: int | None = None) -> str:
            if "list-panes" in " ".join(command):
                return ""
            return str(original(name, command))

        incus.exec.side_effect = execute
        route.continue_()

    page.route("**/messages", refuse)
    panel.get_by_role("button", name="Send (Enter)").click()
    with page.expect_response("**/messages") as response:
        panel.get_by_role("button", name="Press Enter again to send").click()
    assert response.value.json()["code"] == "no_pane"
    incus.exec.side_effect = original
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
    panel.get_by_role("button", name="Q1 unanswered").click()
    panel.locator(".question-title").click()
    expect(page.locator(".question-highlight")).to_have_text("❓ Q1 - Owner: Who?")
    expect(page.locator(".question-highlight")).to_be_in_viewport()


@pytest.mark.parametrize(
    ("theme", "profile"),
    [("dark", "normal"), ("light", "normal"), ("eink", "eink"), ("light", "eink")],
)
def test_answer_panel_stands_apart_from_the_transcript(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    profile: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile, theme=theme)
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
    # The answer panel sits flat in the composer footer, sharing its bottom-panel colour.
    look = page.locator(".agent-composer").evaluate(
        """el => {
        const probe = name => {
            const span = document.createElement('span');
            span.style.color = `var(${name})`;
            document.body.append(span);
            const color = getComputedStyle(span).color;
            span.remove();
            return color;
        };
        const style = getComputedStyle(el);
        return {
            background: style.backgroundColor,
            border: style.borderTopColor,
            width: style.borderTopWidth,
            panel: probe('--md-panel-bg'),
            variant: probe('--md-outline-variant'),
            onSurface: probe('--md-on-surface'),
            page: getComputedStyle(document.body).backgroundColor,
        };
    }"""
    )
    assert look["background"] == look["panel"], look
    # 1px, scaled by the interface zoom.
    assert 0.5 < float(look["width"].removesuffix("px")) < 1.5, look
    # Border uses the theme's outline-variant (black in e-ink), never a profile rule.
    assert look["border"] == look["variant"], look
    effective_theme = "eink" if profile == "eink" else theme
    expect(page.locator("html")).to_have_attribute("data-theme", effective_theme)
    if effective_theme != "eink":
        assert look["background"] != look["page"], look


def test_panel_spans_the_view_while_the_transcript_keeps_its_column(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1400, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel_box = panel.bounding_box()
    column_box = page.locator(".page").bounding_box()
    composer_box = page.locator(".agent-composer").bounding_box()
    inner_box = page.locator(".agent-composer .composer-input").bounding_box()
    assert panel_box and column_box and composer_box and inner_box
    viewport = page.evaluate("document.documentElement.clientWidth")
    # The bottom panel (its colour and edge) spans the whole view; its inner column
    # follows the content-width setting, like the transcript, not the viewport.
    assert composer_box["x"] == 0 and abs(composer_box["width"] - viewport) <= 1, composer_box
    assert inner_box["width"] < viewport - 200, (inner_box, viewport)
    assert panel_box["width"] <= inner_box["width"], (panel_box, inner_box)
    assert panel_box["x"] >= inner_box["x"] - 1, (panel_box, inner_box)
    assert abs(inner_box["width"] - column_box["width"]) <= 2 * 16 + 1, (inner_box, column_box)


def test_dots_show_progress_and_navigate(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.locator(".progress")).to_have_text("· 1/2")
    expect(panel.locator(".question-title")).to_have_text("Q1 - Owner")
    expect(panel.get_by_text("Who should own this?")).to_have_count(0)
    panel.get_by_role("button", name="Q12 unanswered").or_(
        panel.get_by_role("button", name="Q12 answered")
    ).click()
    expect(panel.locator(".progress")).to_have_text("· 2/2")
    expect(panel.locator(".question-title")).to_have_text("Q12 - Deployment")
    expect(panel.get_by_role("radio", name="Other")).to_be_visible()


def test_answer_session_continues_on_another_device(
    page: Page,
    browser: Browser,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, _, incus = open_questions(page, make_server, tmp_path, monkeypatch)
    phone = page.get_by_role("complementary", name="Answer questions")
    phone.get_by_role("textbox", name="Answer").fill("Owner team")
    phone.get_by_role("button", name="Next (Enter)").click()
    phone.get_by_role("radio", name=re.compile(r"^b\) All at once")).check()

    desk_page = browser.new_context().new_page()
    log_in_with_pin(desk_page, server.url, server.pin.current)
    desk_page.evaluate("() => localStorage.setItem('jailbee.composerExpanded', '1')")
    desk_page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    desk = desk_page.get_by_role("complementary", name="Answer questions")
    # The desk opens at the phone's question with the phone's answers.
    expect(desk.locator(".question-title")).to_have_attribute(
        "aria-label", re.compile(r"Show Q12 in conversation")
    )
    expect(desk.get_by_role("radio", name=re.compile(r"^b\) All at once"))).to_be_checked()
    desk.get_by_role("button", name="Previous (Shift+Enter)").click()
    expect(desk.get_by_role("textbox", name="Answer")).to_have_value("Owner team")
    # ...and the phone follows the desk to the question it opened.
    expect(phone.locator(".question-title")).to_have_attribute(
        "aria-label", re.compile(r"Show Q1 in conversation")
    )

    # Submitting at the desk ends the answer session on the phone as well.
    desk.get_by_role("button", name="Next (Enter)").click()
    desk.get_by_role("button", name=re.compile(r"^Send \(Enter\)")).click()
    assert incus.exec_with_input.call_count == 0
    desk.get_by_role("button", name="Press Enter again to send").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Owner team\nQ12: b"
    expect(desk).to_have_count(0)
    expect(phone).to_have_count(0)


def test_other_answer_continues_on_another_device(
    page: Page,
    browser: Browser,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, _, incus = open_questions(page, make_server, tmp_path, monkeypatch)
    phone = page.get_by_role("complementary", name="Answer questions")
    phone.get_by_role("textbox", name="Answer").fill("Owner team")
    phone.get_by_role("button", name="Next (Enter)").click()
    phone.get_by_role("radio", name="Other").check()
    phone.get_by_role("textbox", name="Other answer").fill("Staged, one region a day")

    desk_page = browser.new_context().new_page()
    log_in_with_pin(desk_page, server.url, server.pin.current)
    desk_page.evaluate("() => localStorage.setItem('jailbee.composerExpanded', '1')")
    desk_page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    desk = desk_page.get_by_role("complementary", name="Answer questions")
    # The free-text Other answer arrives as Other, not as a rejected letter.
    expect(desk.get_by_role("radio", name="Other")).to_be_checked()
    expect(desk.get_by_role("textbox", name="Other answer")).to_have_value(
        "Staged, one region a day"
    )
    desk.get_by_role("button", name=re.compile(r"^Send \(Enter\)")).click()
    assert incus.exec_with_input.call_count == 0
    desk.get_by_role("button", name="Press Enter again to send").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert (
        incus.exec_with_input.call_args.args[2] == "Q1: Owner team\nQ12: Staged, one region a day"
    )
