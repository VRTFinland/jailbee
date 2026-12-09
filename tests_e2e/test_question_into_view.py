"""Automatic question placement in the transcript reader."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.load_env import scaled
from tests.web_fakes import wait_until
from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, select_question
from tests_e2e.test_reading_position import assert_at_transcript_end
from tests_e2e.test_session_reading import record, wait_for_scroll_settled

# A stand-in for the answer panel growing once its rendered question body arrives.
GROW_COMPOSER = """() => {
    const extra = document.createElement('div');
    extra.style.height = '60px';
    document.querySelector('.agent-composer').append(extra);
}"""


def test_streamed_question_preserves_current_highlight_and_answer(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = (
        "❓ **Q1** - **Owner**: Who?\n\na) Alice\nb) Bob\n\n"
        "❓ **Q2** - **Deploy**: How?\n\na) Canary\nb) All at once"
    )
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 2)
    panel.locator('input[value="b"]').check()
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text(
        "All at once"
    )
    panel.evaluate("el => el.dataset.testIdentity = 'retained'")
    pause_reader_follow(page, from_end=False)
    page.evaluate("window.scrollTo(0, 200)")
    page.wait_for_function("() => window.scrollY === 200")
    wait_for_scroll_settled(page)
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q3** - **When**: Ready?\n\na) Now\nb) Later"))
    server.watches.open[-1].fire()
    expect(panel.get_by_role("button", name="Q3 unanswered")).to_be_visible()
    expect(panel.locator(".question-title")).to_contain_text("Q2")
    expect(page.locator(".question-highlight").first).to_contain_text("How?")
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text(
        "All at once"
    )
    expect(panel.locator('input[value="b"]')).to_be_checked()
    assert panel.get_attribute("data-test-identity") == "retained"
    wait_for_scroll_settled(page)
    assert page.evaluate("window.scrollY") == 200


def test_same_source_stream_preserves_highlight_step_and_panel(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest = "❓ **Q2** - **Deploy**: How?\n\na) Canary\nb) All at once"
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.locator('input[value="b"]').check()
    panel.evaluate("el => el.dataset.testIdentity = 'retained'")
    discard = panel.get_by_role("button", name="Discard answers", exact=True)
    discard.focus()
    # Claude streams text blocks as separate records sharing the API message id.
    streamed = json.loads(
        record(3, "assistant", "\n\n❓ **Q3** - **When**: Ready?\n\na) Now\nb) Later")
    )
    streamed["message"]["id"] = "entry-2"
    with transcript.open("a") as stream:
        stream.write(json.dumps(streamed) + "\n")
    server.watches.open[-1].fire()
    expect(panel.get_by_role("button", name="Q3 unanswered")).to_be_visible()
    expect(panel.locator(".question-title")).to_contain_text("Q2")
    expect(panel.locator('input[value="b"]')).to_be_checked()
    expect(page.locator(".question-highlight").first).to_contain_text("How?")
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text(
        "All at once"
    )
    assert panel.get_attribute("data-test-identity") == "retained"
    expect(discard).to_be_focused()


def test_streamed_earlier_number_retains_placed_question_on_resize(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    latest = (
        "❓ **Q2** - **Owner**: Who?\n\na) Alice\nb) Bob\n\n"
        "❓ **Q4** - **Deploy**: How?\n\na) Canary\nb) All at once"
    )
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    select_question(panel, 4)
    panel.locator('input[value="b"]').check()
    panel.locator(".question-title").click()
    wait_for_scroll_settled(page)
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q1** - **When**: Ready?\n\na) Now\nb) Later"))
    server.watches.open[-1].fire()
    expect(panel.get_by_role("button", name="Q1 unanswered")).to_be_visible()
    expect(panel.locator(".question-title")).to_contain_text("Q4")
    page.evaluate(GROW_COMPOSER)
    wait_for_scroll_settled(page)
    expect(page.locator(".question-highlight").first).to_contain_text("How?")
    expect(page.locator(".question-highlight .question-option-selected")).to_contain_text(
        "All at once"
    )
    page.wait_for_function("""() => {
        const last = [...document.querySelectorAll('.question-highlight')].at(-1);
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        return !!last && Math.abs(composer.top - last.getBoundingClientRect().bottom -
            parseFloat(getComputedStyle(last).lineHeight)) <= 3;
    }""")


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_arriving_questions_show_current_question(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    panel.get_by_role("button", name="Confirm discard answers").click()
    pause_reader_follow(page, from_end=False)
    page.evaluate("window.scrollTo(0, 200)")
    page.wait_for_function("() => window.scrollY === 200")
    wait_for_scroll_settled(page)
    with transcript.open("a") as stream:
        stream.write(
            record(3, "assistant", "❓ **Q30** - **Arrival**: Do not move me.\n➡️ Recommended")
        )
    server.watches.open[-1].fire()
    expect(panel).to_contain_text("Q30")
    expect(page.locator(".question-highlight").first).to_contain_text("Do not move me")
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_have_attribute("data-variant", "tonal")


@pytest.mark.parametrize("profile", ["normal", "eink"])
@pytest.mark.parametrize("width", [390, 1280])
def test_tall_question_jump_keeps_the_start_readable(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    latest = "❓ **Q1** - **Long question**: Read the context.\n\n" + "Important context.\n\n" * 40
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.locator(".question-title").click()
    page.wait_for_function("""() => {
        const blocks = [...document.querySelectorAll('.question-highlight')];
        if (!blocks.length) return false;
        const first = blocks[0].getBoundingClientRect();
        const last = blocks.at(-1).getBoundingClientRect();
        const header = document.querySelector('.title-bar').getBoundingClientRect();
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        return Math.abs(first.top - header.bottom) <= 3 &&
            last.bottom - first.top > composer.top - header.bottom;
    }""")


# Width (phone layout below 600px) and profile (e-ink placement) are
# independent paths: each is exercised once.
@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_questions_follow_answer_steps_and_reply_is_visible(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    # E-ink deliberately holds new messages by default; exercise the opt-in follow path.
    page.add_init_script("localStorage.setItem('jailbee.einkFollow', '1')")
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")

    def placed(text: str) -> None:
        expect(page.locator(".question-highlight").first).to_contain_text(text)
        wait_for_scroll_settled(page)
        position = page.evaluate("""() => {
            const blocks = [...document.querySelectorAll('.question-highlight')];
            return {
                top: blocks[0].getBoundingClientRect().top,
                bottom: blocks.at(-1).getBoundingClientRect().bottom,
                readableTop: document.querySelector('.title-bar').getBoundingClientRect().bottom,
                readableBottom: document.querySelector('.agent-composer')
                    .getBoundingClientRect().top,
                lineHeight: parseFloat(getComputedStyle(blocks[0]).lineHeight),
            };
        }""")
        assert position["top"] >= position["readableTop"] - 2, position
        assert position["readableBottom"] - position["bottom"] == pytest.approx(
            position["lineHeight"], abs=3
        ), position
        spacer = page.evaluate("""() => {
            const root = document.querySelector('.answer-jump-space');
            if (!root) return null;
            root.classList.remove('answer-jump-space');
            const maximum = document.documentElement.scrollHeight - innerHeight;
            const blocks = [...document.querySelectorAll('.question-highlight')];
            const bottom = blocks.at(-1).getBoundingClientRect().bottom + scrollY;
            const composer = document.querySelector('.agent-composer');
            const visible = composer.getBoundingClientRect().top -
                parseFloat(getComputedStyle(blocks[0]).lineHeight);
            root.classList.add('answer-jump-space');
            return {destination: bottom - visible, maximum};
        }""")
        assert spacer is None or spacer["destination"] > spacer["maximum"] + 1, spacer
        expect(page.get_by_role("button", name="Jump to end")).to_have_attribute(
            "data-variant", "tonal"
        )

    panel.locator(".question-title").click()
    placed("Who should own this?")
    panel.get_by_role("textbox", name="Answer").fill("Operations")
    panel.get_by_role("button", name="Next (Enter)").click()
    placed("Choose a deployment.")
    panel.get_by_role("button", name="Previous (Shift+Enter)").click()
    placed("Who should own this?")
    panel.get_by_role("button", name="Next (Enter)").click()
    placed("Choose a deployment.")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_function("() => window.scrollY === 0")
    wait_for_scroll_settled(page)
    expect(page.locator(".question-highlight").first).not_to_be_in_viewport()
    panel.locator(".question-title").click()
    placed("Choose a deployment.")
    panel.get_by_role("button", name="Send (Enter)").click()
    panel.get_by_role("button", name="Press Enter again to send").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Operations\nQ12: a"
    with transcript.open("a") as stream:
        stream.write(record(3, "user", "Q1: Operations\nQ12: a"))
        stream.write(record(4, "assistant", "Reply after answers"))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Reply after answers")).to_be_in_viewport()


@pytest.mark.parametrize("when", ["after", "during"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_following_reader_stays_at_the_end_when_the_composer_grows(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    when: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    # The answer panel can grow after or while the end jump settles (its steps
    # render later); the fixed composer then covers the transcript end unless
    # follow re-pins it.
    grow = GROW_COMPOSER
    if when == "during":
        page.evaluate(
            f"""() => document.querySelector('button[aria-label^="Jump to end"]')
                .addEventListener('click', () => requestAnimationFrame(() =>
                    requestAnimationFrame({grow})), {{once: true}})"""
        )
        page.get_by_role("button", name="Jump to end").click()
    else:
        page.get_by_role("button", name="Jump to end").click()
        assert_at_transcript_end(page)
        wait_for_scroll_settled(page)
        page.evaluate(grow)
    wait_for_scroll_settled(page)
    assert_at_transcript_end(page)
    expect(page.get_by_role("button", name="Jump to end", exact=True)).to_be_visible()


@pytest.mark.parametrize("profile", ["normal", "eink"])
@pytest.mark.parametrize("when", ["after", "during"])
def test_placed_question_stays_above_the_composer_when_it_grows(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    title = panel.locator(".question-title")
    # The question's rendered body arrives after placement and grows the fixed
    # composer; keep the specified one-line gap above its new top edge.
    grow = GROW_COMPOSER
    aligned = """() => {
        const blocks = [...document.querySelectorAll('.question-highlight')];
        if (!blocks.length) return false;
        const last = blocks.at(-1).getBoundingClientRect();
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        const lineHeight = parseFloat(getComputedStyle(blocks[0]).lineHeight);
        return Math.abs(composer.top - last.bottom - lineHeight) <= 3;
    }"""
    if when == "during":
        page.evaluate(
            f"""() => document.querySelector('.answer-panel .question-title')
                .addEventListener('click', () => requestAnimationFrame(() =>
                    requestAnimationFrame({grow})), {{once: true}})"""
        )
        title.click()
    else:
        title.click()
        page.wait_for_function(aligned)
        wait_for_scroll_settled(page)
        page.evaluate(grow)
    wait_for_scroll_settled(page)
    expect(page.locator(".question-highlight").first).to_contain_text("Who should own this?")
    page.wait_for_function(aligned, timeout=scaled(5000))


def test_placed_question_is_left_alone_after_the_reader_interacts(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("complementary", name="Answer questions").locator(".question-title").click()
    expect(page.locator(".question-highlight").first).to_contain_text("Who should own this?")
    wait_for_scroll_settled(page)
    # A click in the transcript scrolls nothing, but the reader has taken over.
    page.get_by_text("Earlier reasoning.").last.click()
    position = page.evaluate("window.scrollY")
    page.evaluate(GROW_COMPOSER)
    page.wait_for_timeout(300)
    wait_for_scroll_settled(page)
    assert page.evaluate("window.scrollY") == position


def test_placed_question_stays_in_view_while_the_note_grows(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Optional note").click()
    note = panel.get_by_role("textbox", name="Optional note")
    title = panel.locator(".question-title")
    title.click()
    expect(page.locator(".question-highlight").first).to_contain_text("Who should own this?")
    wait_for_scroll_settled(page)
    one_line = note.evaluate("el => el.getBoundingClientRect().height")
    note.focus()
    for _ in range(3):
        page.keyboard.press("Shift+Enter")
        page.keyboard.type("another line")
    wait_for_scroll_settled(page)
    assert note.evaluate("el => el.getBoundingClientRect().height") > one_line + 20
    page.wait_for_function(
        """() => {
            const blocks = [...document.querySelectorAll('.question-highlight')];
            if (!blocks.length) return false;
            const last = blocks.at(-1).getBoundingClientRect();
            const composer = document.querySelector('.agent-composer').getBoundingClientRect();
            const lineHeight = parseFloat(getComputedStyle(blocks[0]).lineHeight);
            return Math.abs(composer.top - last.bottom - lineHeight) <= 3;
        }""",
        timeout=scaled(5000),
    )
