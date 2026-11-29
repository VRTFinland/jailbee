"""Automatic question placement in the transcript reader."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_reading_position import assert_at_transcript_end
from tests_e2e.test_session_reading import record, wait_for_scroll_settled

# A stand-in for the answer panel growing once its rendered question body arrives.
GROW_COMPOSER = """() => {
    const extra = document.createElement('div');
    extra.style.height = '60px';
    document.querySelector('.agent-composer').append(extra);
}"""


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


@pytest.mark.parametrize("width", [390, 1280])
def test_tall_question_jump_keeps_the_start_readable(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    latest = "❓ **Q1** - **Long question**: Read the context.\n\n" + "Important context.\n\n" * 40
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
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


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_terminal_reply_ends_offered_questions(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    # Interrupt the initial end jump as a reader would. A bare scrollTo during
    # its settling frames is still classified as programmatic, not paused follow.
    page.get_by_role("button", name="Jump to end").click()
    assert_at_transcript_end(page)
    page.mouse.wheel(0, -100000)
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_have_attribute("data-variant", "tonal")
    wait_for_scroll_settled(page)
    position = page.evaluate("window.scrollY")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "Status without questions"))
    server.watches.open[-1].fire()
    expect(page.locator(".follow-count")).to_have_text("1")
    expect(panel).to_be_visible()
    with transcript.open("a") as stream:
        stream.write(record(4, "user", "Reply sent from terminal"))
        stream.write(record(5, "assistant", "Continuing without questions"))
    server.watches.open[-1].fire()
    expect(panel).to_have_count(0)
    expect(page.get_by_role("textbox", name="Message agent")).to_be_visible()
    expect(page.locator(".follow-count")).to_have_text("3")
    wait_for_scroll_settled(page)
    assert page.evaluate("window.scrollY") == position
    page.reload()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_visible()
    expect(panel).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_reload_with_questions_shows_current_question(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    page.reload()
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
    expect(page.locator(".question-highlight").first).to_contain_text("Who should own this?")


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
        page.wait_for_function(
            """profile => {
            const blocks = [...document.querySelectorAll('.question-highlight')];
            const first = blocks[0].getBoundingClientRect();
            const last = blocks.at(-1).getBoundingClientRect();
            const header = document.querySelector('.title-bar').getBoundingClientRect();
            const composer = document.querySelector('.agent-composer').getBoundingClientRect();
            if (profile === 'eink')
                return first.top >= header.bottom - 2 && first.top < composer.top;
            return first.top >= header.bottom - 2 && Math.abs(last.bottom - composer.top) <= 3;
        }""",
            arg=profile,
        )
        if profile == "normal":
            spacer = page.evaluate("""() => {
                const root = document.querySelector('.answer-jump-space');
                if (!root) return null;
                root.classList.remove('answer-jump-space');
                const maximum = document.documentElement.scrollHeight - innerHeight;
                const blocks = [...document.querySelectorAll('.question-highlight')];
                const bottom = blocks.at(-1).getBoundingClientRect().bottom + scrollY;
                const composer = document.querySelector('.agent-composer');
                const visible = composer.getBoundingClientRect().top;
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


@pytest.mark.parametrize("when", ["after", "during"])
def test_placed_question_stays_above_the_composer_when_it_grows(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    panel = page.get_by_role("complementary", name="Answer questions")
    title = panel.locator(".question-title")
    # The question's rendered body arrives after placement and grows the fixed
    # composer; the placed question must end at the composer's new top edge.
    grow = GROW_COMPOSER
    aligned = """() => {
        const blocks = [...document.querySelectorAll('.question-highlight')];
        if (!blocks.length) return false;
        const last = blocks.at(-1).getBoundingClientRect();
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        return Math.abs(last.bottom - composer.top) <= 3;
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
    page.wait_for_function(aligned, timeout=5000)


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
