"""One modal per prompt kind: what it shows and what it answers with."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from textual.app import App
from textual.screen import Screen
from textual.widgets import Button, Input, OptionList, SelectionList

from jailbee.dashboard.tui import prompt_modals as pm
from jailbee.prompt_channel import Prompt, WireContext, WireOption
from tests.dashboard_pilot import burst, screen_text, settle_resize
from tests.load_env import scaled


class Host(App[None]):
    def __init__(self) -> None:
        super().__init__()
        self.answers: list[Any] = []

    def ask(self, prompt: Prompt) -> None:
        self.push_screen(pm.modal_for(prompt), self.answers.append)


def test_queued_layout_is_safe_after_a_question_closes():
    host = Host()

    async def scenario():
        async with host.run_test() as pilot:
            underlying = host.screen
            modal = pm.modal_for(Prompt(1, "text", "Waiting?"))
            await host.push_screen(modal)
            await pilot.pause()
            with patch.object(modal, "call_after_refresh") as deferred:
                modal.on_resize()
                callback, *args = deferred.call_args.args
            await host.pop_screen()
            assert host.screen is underlying
            callback(*args)

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["confirm", "choose_one", "choose_many", "text", "secret"])
def test_entry_question_shows_command_context_and_controls(kind):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test() as pilot:
            prompt = Prompt(1, kind, "Question?", options=opts("one"))
            entry = QueueEntry(1, "jailbee merge alpha-a", "alpha-a", output="earlier\nlast line")
            host.push_screen(pm.modal_for(prompt, entry=entry))
            await pilot.pause()
            texts = [str(w.render()) for w in host.screen.query("Static, Button")]
            for expected in (
                "jailbee merge alpha-a",
                "alpha-a",
                "last line",
                "Later",
                "Abort command",
            ):
                assert any(expected in text for text in texts)

    asyncio.run(script())


@pytest.mark.parametrize("kind", ["confirm", "choose_one", "choose_many", "text", "secret"])
def test_entry_question_action_buttons_share_one_compact_row(kind):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(80, 24)) as pilot:
            host.push_screen(
                pm.modal_for(
                    Prompt(1, kind, "Question?", options=opts("one")),
                    entry=QueueEntry(1, "jailbee start alpha-a", "alpha-a"),
                )
            )
            await pilot.pause()
            later = host.screen.query_one("#later", Button)
            abort = host.screen.query_one("#abort-command", Button)
            assert later.region.height == abort.region.height == 1
            assert later.region.y == abort.region.y
            assert later.region.right <= abort.region.x
            assert abort.variant == "error"

    asyncio.run(script())


@pytest.mark.parametrize("key", ["enter", "escape"])
def test_read_only_question_has_a_compact_close_button_and_dismisses(key):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(80, 24)) as pilot:
            underlying = host.screen
            host.push_screen(
                pm.ReadOnlyQuestion(
                    Prompt(1, "confirm", "Question?"),
                    QueueEntry(1, "jailbee start alpha-a", "alpha-a"),
                    "This dashboard cannot answer this question.",
                ),
                host.answers.append,
            )
            await pilot.pause()
            close = host.screen.query_one("#close", Button)
            assert close.region.height == 1
            assert close.region.width == len("Close") + 2
            await pilot.press(key)
            assert host.answers == [None]
            assert host.screen is underlying

    asyncio.run(script())


@pytest.mark.parametrize("kind", ["confirm", "choose_one", "choose_many", "text", "secret"])
@pytest.mark.parametrize(
    "buttons, expected",
    [(["later", "abort-command"], pm.LATER), (["abort-command", "later"], None)],
)
def test_question_burst_keeps_the_first_later_or_abort_and_the_underlying_screen(
    kind, buttons, expected
):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test() as pilot:
            underlying = Screen()
            host.push_screen(underlying)
            await pilot.pause()
            question = pm.modal_for(
                Prompt(2, kind, "Question?", options=opts("one")),
                entry=QueueEntry(1, "jailbee start alpha-a", "alpha-a"),
            )
            host.push_screen(question, host.answers.append)
            await pilot.pause()
            # Queue two real control activations before the first is handled.
            for button_id in buttons:
                question.query_one(f"#{button_id}", Button).press()
            await pilot.pause()
            assert host.answers == [expected]
            assert host.screen is underlying

    asyncio.run(script())


@pytest.mark.parametrize(
    "prompt, keys, expected",
    [
        (Prompt(1, "confirm", "Question?"), [("y", "y"), ("n", "n")], True),
        (
            Prompt(1, "choose_one", "Question?", options=(WireOption("one", "One", "One", ""),)),
            [("enter", "\r"), ("enter", "\r")],
            "one",
        ),
        (Prompt(1, "choose_many", "Question?"), [("enter", "\r"), ("enter", "\r")], []),
        (
            Prompt(1, "text", "Question?", default="main"),
            [("enter", "\r"), ("enter", "\r")],
            "main",
        ),
        (Prompt(1, "secret", "Question?"), [("enter", "\r"), ("enter", "\r")], ""),
    ],
)
def test_answer_key_burst_returns_once_without_popping_the_underlying_screen(
    prompt, keys, expected
):
    host = Host()

    async def script():
        async with host.run_test() as pilot:
            underlying = Screen()
            await host.push_screen(underlying)
            await host.push_screen(pm.modal_for(prompt), host.answers.append)
            # Textual queues focus separately from mount. Wait for the answer
            # control to receive focus and, for single choice, highlight a row.
            focus_type = {
                "confirm": OptionList,
                "choose_one": OptionList,
                "choose_many": SelectionList,
                "text": Input,
                "secret": Input,
            }[prompt.kind]
            async with asyncio.timeout(scaled(5)):
                while True:
                    focused = host.focused
                    if isinstance(focused, focus_type) and (
                        prompt.kind not in {"confirm", "choose_one"}
                        or (isinstance(focused, OptionList) and focused.highlighted is not None)
                    ):
                        break
                    await pilot.pause()
            burst(*keys)(host)
            async with asyncio.timeout(scaled(5)):
                while not host.answers or host.screen is not underlying:
                    await pilot.pause()
            await pilot.pause()
            assert host.answers == [expected]
            assert host.screen is underlying

    asyncio.run(script())


def opts(*titles: str) -> tuple[WireOption, ...]:
    return tuple(WireOption(str(i), t, t, "") for i, t in enumerate(titles))


def run(prompt: Prompt, keys: list[str]) -> tuple[Any, Host]:
    host = Host()
    shown: dict[str, Any] = {}

    async def script() -> None:
        async with host.run_test() as pilot:
            host.ask(prompt)
            await pilot.pause()
            shown["screen"] = host.screen
            shown["focused"] = host.focused
            shown["texts"] = [str(w.render()) for w in host.screen.query("Static")]
            shown["option_texts"] = [
                str(o.prompt)
                for widget in host.screen.query("OptionList, SelectionList")
                for o in (widget.get_option_at_index(i) for i in range(widget.option_count))
            ]
            for key in keys:
                await pilot.press(key)
            await pilot.pause()

    asyncio.run(script())
    host.shown = shown  # type: ignore[attr-defined]
    return (host.answers[0] if host.answers else "NO-ANSWER"), host


def test_confirm_yes_and_no_keys():
    p = Prompt(1, "confirm", "Go on?", default=True)
    assert run(p, ["y"])[0] is True
    assert run(p, ["n"])[0] is False


def test_confirm_enter_takes_the_focused_default():
    assert run(Prompt(1, "confirm", "Go on?", default=True), ["enter"])[0] is True
    assert run(Prompt(1, "confirm", "Go on?", default=False), ["enter"])[0] is False


@pytest.mark.parametrize(
    ("default", "destructive", "highlighted", "expected"),
    [
        (True, False, 1, True),
        (False, False, 0, False),
        (None, False, 0, False),
        (True, True, 0, False),
    ],
)
def test_confirm_has_two_ordered_rows_and_enter_chooses_the_highlight(
    default, destructive, highlighted, expected
):
    answer, host = run(
        Prompt(1, "confirm", "Go on?", default=default, destructive=destructive), ["enter"]
    )
    assert _option_texts(host) == ["No", "Yes"]
    # The run helper attaches its captured modal observations to the host.
    focused = host.shown["focused"]  # type: ignore[attr-defined]
    assert isinstance(focused, OptionList)
    assert focused.highlighted == highlighted
    assert answer is expected


def test_destructive_confirm_is_styled_and_focuses_no():
    p = Prompt(1, "confirm", "Delete x?", default=False, destructive=True)
    answer, host = run(p, ["enter"])
    # The run helper attaches its captured modal observations to the host.
    shown = host.shown  # type: ignore[attr-defined]
    screen = shown["screen"]
    assert screen.has_class("destructive")
    assert "DESTRUCTIVE" in screen.heading()
    focused = shown["focused"]
    assert isinstance(focused, OptionList)
    assert focused.highlighted == 0
    assert answer is False  # Enter on the preset focus must not delete


@pytest.mark.parametrize("key", ["down", "up", "tab", "shift+tab", "left", "right"])
def test_confirm_navigation_moves_the_highlight_and_enter_answers(key):
    host = Host()

    async def script():
        async with host.run_test() as pilot:
            host.ask(Prompt(1, "confirm", "Go on?", default=key == "up"))
            await pilot.pause()
            choices = host.screen.query_one(OptionList)
            assert choices.highlighted == (1 if key == "up" else 0)
            await pilot.press(key)
            assert choices.highlighted == (0 if key == "up" else 1)
            if key in ("tab", "shift+tab", "left", "right"):
                await pilot.press(key)
                assert choices.highlighted == 0
                await pilot.press(key)
                assert choices.highlighted == 1
            await pilot.press("enter")
            assert host.answers == [key != "up"]

    asyncio.run(script())


@pytest.mark.parametrize("overflow", [False, True])
def test_confirm_tab_always_toggles_the_answer_without_entry(overflow):
    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            host.ask(Prompt(1, "confirm", "Go on?", detail="detail\n" * 40 if overflow else None))
            await pilot.pause()
            choices = host.screen.query_one(OptionList)
            assert choices.highlighted == 0
            await pilot.press("tab")
            assert host.focused is choices
            assert choices.highlighted == 1
            await pilot.press("tab")
            assert choices.highlighted == 0
            await pilot.press("enter")
            assert host.answers == [False]

    asyncio.run(script())


@pytest.mark.parametrize("field", ["error", "question"])
def test_confirm_without_entry_can_focus_and_scroll_long_content(field):
    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            text = "\n".join(f"Long content line {i}" for i in range(40))
            prompt = Prompt(
                1,
                "confirm",
                text if field == "question" else "Question?",
                error=text if field == "error" else None,
            )
            host.ask(prompt)
            await pilot.pause()
            scroll = host.screen.query_one(".question-scroll")
            assert scroll.max_scroll_y > 0
            await pilot.press("shift+tab")
            assert host.focused is scroll
            await pilot.press("pagedown")
            await pilot.pause()
            assert scroll.scroll_y > 0

    asyncio.run(script())


@pytest.mark.parametrize("destructive", [False, True])
def test_confirm_renders_two_compact_rows_with_only_a_full_width_selection_cue(destructive):
    host = Host()

    async def script():
        async with host.run_test(size=(100, 24)) as pilot:
            host.ask(Prompt(1, "confirm", "Delete x?", default=False, destructive=destructive))
            await pilot.pause()
            choices = host.screen.query_one(OptionList)
            assert choices.size.height == 2
            no = choices.render_line(0)
            yes = choices.render_line(1)
            assert no.text.strip() == "No"
            assert yes.text.strip() == "Yes"
            assert no.cell_length == yes.cell_length == choices.size.width
            no_styles = {segment.style.clear_meta_and_links() for segment in no}
            yes_styles = {segment.style.clear_meta_and_links() for segment in yes}
            assert len(no_styles) == len(yes_styles) == 1
            assert next(iter(no_styles)).bgcolor != next(iter(yes_styles)).bgcolor
            if destructive:
                title = host.screen.query_one(".title")
                assert "DESTRUCTIVE: Delete x?" in str(title.render())
                assert title.styles.color.ansi == 1
                assert next(iter(yes_styles)).color != title.rich_style.color
                border = host.screen.query_one(".dialog").styles.border_top
                assert border[0] == "heavy"
                assert border[1].ansi == 1
            await pilot.press("down")
            selected_yes = {
                segment.style.clear_meta_and_links() for segment in choices.render_line(1)
            }
            unselected_no = {
                segment.style.clear_meta_and_links() for segment in choices.render_line(0)
            }
            assert selected_yes == no_styles
            assert unselected_no == yes_styles
            await pilot.press("escape")

    asyncio.run(script())


@pytest.mark.parametrize(
    ("key", "expected"), [("y", True), ("n", False), ("escape", None), ("ctrl+c", None)]
)
def test_confirm_list_keeps_direct_answers_cancellation_and_question_context(key, expected):
    prompt = Prompt(
        1,
        "confirm",
        "Go on?",
        context=WireContext(repo="alpha", container="alpha-x"),
        detail="3 unpushed commits",
        error="Please try again",
    )
    answer, host = run(prompt, [key])
    assert _option_texts(host) == ["No", "Yes"]
    # The run helper attaches the text rendered before the answer to the host.
    texts = host.shown["texts"]  # type: ignore[attr-defined]
    for text in (
        "Go on?",
        "alpha / alpha-x",
        "3 unpushed commits",
        "Please try again",
        "y / n, Up/Down move, Enter chooses, Esc cancels",
    ):
        assert any(text in rendered for rendered in texts)
    assert answer is expected


def test_plain_confirm_is_not_styled_destructive():
    _answer, host = run(Prompt(1, "confirm", "Go on?", default=True), ["y"])
    assert not host.shown["screen"].has_class("destructive")  # type: ignore[attr-defined]


def test_escape_and_ctrl_c_cancel_every_kind():
    prompts = [
        Prompt(1, "confirm", "q"),
        Prompt(1, "choose_one", "x", options=opts("a", "b")),
        Prompt(1, "choose_many", "x", options=opts("a", "b")),
        Prompt(1, "text", "x"),
        Prompt(1, "secret", "x"),
    ]
    for p in prompts:
        assert run(p, ["escape"])[0] is None, p.kind
        assert run(p, ["ctrl+c"])[0] is None, p.kind


def test_choose_one_returns_the_highlighted_option_id():
    p = Prompt(1, "choose_one", "branch", options=opts("a", "b", "c"))
    assert run(p, ["down", "enter"])[0] == "1"


def test_choose_one_preselects_the_default():
    p = Prompt(1, "choose_one", "branch", options=opts("a", "b", "c"), default="2")
    answer, host = run(p, ["enter"])
    assert answer == "2"
    assert isinstance(host.shown["focused"], OptionList)  # type: ignore[attr-defined]


def test_choose_many_returns_ticked_ids_in_option_order():
    p = Prompt(1, "choose_many", "which", options=opts("a", "b", "c"))
    assert run(p, ["down", "down", "space", "up", "up", "space", "enter"])[0] == ["0", "2"]


def test_choose_many_with_nothing_ticked_is_an_empty_list():
    p = Prompt(1, "choose_many", "which", options=opts("a", "b"))
    answer, host = run(p, ["enter"])
    assert answer == []
    assert isinstance(host.shown["focused"], SelectionList)  # type: ignore[attr-defined]


def test_text_returns_what_was_typed():
    assert run(Prompt(1, "text", "name"), [*"abc", "enter"])[0] == "abc"


def test_text_prefills_its_default():
    assert run(Prompt(1, "text", "name", default="main"), ["enter"])[0] == "main"


def test_text_accepts_an_empty_answer_like_the_terminal():
    # At the terminal "" is a normal answer; the command's validator decides.
    assert run(Prompt(1, "text", "name"), ["enter"])[0] == ""


def test_text_with_a_clear_shortcut_yields_empty_only_through_the_shortcut():
    p = Prompt(1, "text", "name", clear_shortcut=True)
    answer, _ = run(p, ["enter", "escape"])
    assert answer is None  # Enter on empty did not answer; Esc did
    assert run(p, ["space", "enter", "escape"])[0] is None  # blank is not an answer either
    assert run(p, ["ctrl+r"])[0] == ""
    assert run(p, [*"ab", "enter"])[0] == "ab"


def test_text_shows_why_the_previous_answer_was_refused():
    p = Prompt(2, "text", "name", error="not a valid branch name")
    _a, host = run(p, ["escape"])
    assert any("not a valid branch name" in t for t in host.shown["texts"])  # type: ignore[attr-defined]


def test_secret_is_masked_and_returned_verbatim():
    p = Prompt(1, "secret", "token")
    answer, host = run(p, [*"hunter2", "enter"])
    assert answer == "hunter2"
    assert host.shown["focused"].password is True  # type: ignore[attr-defined]


def test_text_is_not_masked():
    _answer, host = run(Prompt(1, "text", "name"), ["escape"])
    assert isinstance(host.shown["focused"], Input)  # type: ignore[attr-defined]
    assert host.shown["focused"].password is False  # type: ignore[attr-defined]


def test_context_is_shown():
    p = Prompt(1, "confirm", "q", context=WireContext(repo="alpha", container="alpha-x"))
    _a, host = run(p, ["y"])
    assert any("alpha / alpha-x" in t for t in host.shown["texts"])  # type: ignore[attr-defined]


def test_confirm_shows_the_detail_above_the_choices():
    p = Prompt(1, "confirm", "Destroy x?", destructive=True, detail="3 unpushed commits")
    _a, host = run(p, ["n"])
    assert any("3 unpushed commits" in t for t in host.shown["texts"])  # type: ignore[attr-defined]


def test_choose_one_rows_show_the_title_the_terminal_shows_not_the_label():
    row = WireOption("0", "(config default)", "default", "")
    other = WireOption("1", "4h", "4h", "")
    p = Prompt(1, "choose_one", "How long?", options=(row, other))
    _a, host = run(p, ["escape"])
    rendered = _option_texts(host)
    assert rendered[0].strip() == "(config default)"


def _option_texts(host: Host) -> list[str]:
    return host.shown["option_texts"]  # type: ignore[attr-defined,no-any-return]


def test_choose_many_rows_show_titles_and_description_and_preticked_defaults():
    options = (
        WireOption("0", "first row", "one", "about one"),
        WireOption("1", "second row", "two", ""),
    )
    p = Prompt(1, "choose_many", "Publish first?", options=options, default=("1",))
    answer, host = run(p, ["enter"])
    assert answer == ["1"]  # pre-ticked: Enter alone confirms it
    rendered = _option_texts(host)
    assert "first row" in rendered[0] and "about one" in rendered[0]
    assert "second row" in rendered[1]
    assert "one" not in rendered[1]


@pytest.mark.parametrize("kind", ["confirm", "choose_one", "choose_many", "text", "secret"])
def test_long_question_keeps_controls_visible_at_small_terminal(kind):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            prompt = Prompt(
                1,
                kind,
                "Question?",
                options=opts(*(f"Option {i} " + "long description " * 8 for i in range(12))),
                detail="\n".join(f"Detail line {i}" for i in range(40)),
                error="\n".join(f"Error line {i}" for i in range(20)),
            )
            host.push_screen(
                pm.modal_for(
                    prompt, entry=QueueEntry(1, "command", "target", output="output\n" * 3)
                )
            )
            await pilot.pause()
            screen = host.screen
            body = screen.query_one("OptionList, SelectionList, Input")
            assert host.focused is body
            dialog = screen.query_one(".dialog")
            for widget in (
                body,
                screen.query_one("#later"),
                screen.query_one("#abort-command"),
                screen.query_one(".hint"),
            ):
                assert widget.region.width > 0 and widget.region.height > 0
                assert widget.region.x >= dialog.content_region.x
                assert widget.region.right <= dialog.content_region.right
                assert widget.region.y >= dialog.content_region.y
                assert widget.region.bottom <= dialog.content_region.bottom
            scroll = screen.query_one(".question-scroll")
            error = scroll.query_one(".error")
            scroll.scroll_end(animate=False)
            await pilot.pause()
            assert scroll.scroll_y > 0
            assert error.region.bottom <= scroll.content_region.bottom
            assert "Error line 19" in str(error.render())

    asyncio.run(script())


def test_short_choose_one_has_no_empty_scroll_focus_stop():
    host = Host()

    async def script():
        async with host.run_test() as pilot:
            host.ask(Prompt(1, "choose_one", "Which?", options=opts("one", "two")))
            await pilot.pause()
            await pilot.press("tab")
            assert isinstance(host.focused, OptionList)
            await pilot.press("enter")
            assert host.answers == ["0"]

    asyncio.run(script())


@pytest.mark.parametrize("error", ["Bad", "not a valid name"])
def test_short_validation_error_is_displayed_only_once(error):
    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            host.ask(Prompt(1, "text", "Name?", error=error))
            await pilot.pause()
            displayed = [
                widget
                for widget in host.screen.query("Static")
                if widget.display and str(widget.render()) == error
            ]
            assert len(displayed) == 1
            assert screen_text(host).count(error) == 1

    asyncio.run(script())


def test_question_detail_scrolls_by_keyboard_and_mouse():
    from textual import events
    from textual.containers import VerticalScroll

    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            host.ask(
                Prompt(
                    1,
                    "choose_one",
                    "Question?",
                    options=opts("one", "two"),
                    detail="\n".join(f"Detail {i}" for i in range(50)),
                )
            )
            await pilot.pause()
            scroll = host.screen.query_one(VerticalScroll)
            await pilot.press("shift+tab")
            assert host.focused is scroll
            await pilot.press("pagedown")
            await pilot.pause()
            assert scroll.scroll_y > 0
            scroll.scroll_home(animate=False)
            await pilot.pause()
            scroll.post_message(events.MouseScrollDown(scroll, 1, 1, 1, 1, 0, False, False, False))
            await pilot.pause()
            assert scroll.scroll_y > 0

    asyncio.run(script())


@pytest.mark.parametrize("kind", ["choose_one", "choose_many"])
def test_normal_terminal_shows_fourteen_short_options_without_scrolling(kind):
    host = Host()

    async def script():
        async with host.run_test(size=(120, 40)) as pilot:
            host.ask(
                Prompt(
                    1,
                    kind,
                    "Which containers?",
                    options=opts(*(f"container-{i}" for i in range(14))),
                )
            )
            await pilot.pause()
            choices = host.screen.query_one(OptionList)
            assert choices.max_scroll_y == 0
            assert choices.content_region.height >= 14
            assert "container-13" in choices.render_line(13).text

    asyncio.run(script())


@pytest.mark.parametrize("kind", ["choose_one", "choose_many"])
def test_long_option_list_scrolls_and_selects_last_option(kind):
    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            host.ask(
                Prompt(
                    1,
                    kind,
                    "Question?",
                    options=opts(*(f"Option {i} " + "long " * 20 for i in range(20))),
                    detail="\n".join("detail" for _ in range(40)),
                )
            )
            await pilot.pause()
            choices = host.screen.query_one(OptionList)
            assert choices.region.bottom <= host.screen.query_one(".dialog").content_region.bottom
            for _ in range(19):
                await pilot.press("down")
            assert choices.scroll_y > 0
            if kind == "choose_many":
                await pilot.press("space")
            await pilot.press("enter")
            assert host.answers == (["19"] if kind == "choose_one" else [["19"]])

    asyncio.run(script())


@pytest.mark.parametrize(
    "kind", ["confirm", "choose_one", "choose_many", "text", "secret", "readonly"]
)
def test_question_layout_and_scroll_focus_follow_terminal_resize(kind):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(120, 40)) as pilot:
            prompt = Prompt(
                1,
                "confirm" if kind == "readonly" else kind,
                "Question?",
                options=opts(*(f"container-{i}" for i in range(14))),
                detail="\n".join(f"Detail {i}" for i in range(12)),
            )
            entry = QueueEntry(1, "command", "target")
            screen = (
                pm.ReadOnlyQuestion(prompt, entry, "Read only")
                if kind == "readonly"
                else pm.modal_for(prompt, entry=entry)
            )
            await host.push_screen(screen)
            for size in ((80, 20), (120, 60), (80, 20)):
                await pilot.resize_terminal(*size)
                await settle_resize(pilot, host)
                scroll = screen.query_one(".question-scroll")
                answer = screen.query_one("OptionList, SelectionList, Input, #close")
                if size == (80, 20):
                    answer.focus()
                    await pilot.press("shift+tab")
                    assert host.focused is scroll
                else:
                    assert host.focused is answer
                bounds = screen.query_one(".dialog").content_region
                for widget in screen.query(
                    "OptionList, SelectionList, Input, Button, .hint, #readonly-hint"
                ):
                    assert widget.region.y >= bounds.y
                    assert widget.region.bottom <= bounds.bottom
                if size == (120, 60):
                    assert scroll.max_scroll_y == 0

    asyncio.run(script())


@pytest.mark.parametrize("readonly", [False, True])
def test_wrapped_title_has_an_ellipsis_and_a_styled_full_copy(readonly):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()
    question = "Publish this proposal as a pull request against the upstream default branch now?"

    async def script():
        async with host.run_test(size=(80, 24)) as pilot:
            prompt = Prompt(1, "confirm", question, destructive=True)
            entry = QueueEntry(1, "command", "target")
            screen = (
                pm.ReadOnlyQuestion(prompt, entry, "Read only")
                if readonly
                else pm.modal_for(prompt, entry=entry)
            )
            host.push_screen(screen)
            await pilot.pause()
            title = screen.query_one(".dialog > .title")
            lines = screen_text(host).splitlines()
            rendered_title = lines[title.region.y][title.region.x : title.region.right].rstrip()
            assert rendered_title.endswith("…")
            assert lines[title.region.y] != lines[title.region.y + 1]
            full_title = screen.query_one(".question-scroll .title")
            assert full_title.display
            assert "DESTRUCTIVE: " + question == str(full_title.render())
            assert full_title.styles.color.ansi == 1
            assert full_title.styles.text_style.bold

    asyncio.run(script())


@pytest.mark.parametrize("readonly", [False, True])
def test_short_question_stays_compact_on_a_large_terminal(readonly):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(120, 40)) as pilot:
            prompt = Prompt(1, "confirm", "Go on?")
            entry = QueueEntry(1, "command", "target")
            screen = (
                pm.ReadOnlyQuestion(prompt, entry, "Read only")
                if readonly
                else pm.modal_for(prompt, entry=entry)
            )
            host.push_screen(screen)
            await pilot.pause()
            assert screen.query_one(".dialog").region.height <= 12
            assert screen.query_one(".question-scroll").region.height <= 1

    asyncio.run(script())


@pytest.mark.parametrize("readonly", [False, True])
def test_long_header_text_remains_in_scroll_region(readonly):
    from jailbee.dashboard.notifications import QueueEntry

    host = Host()
    title = "A long question " * 12
    context = "repository " * 12
    reason = "Read only because " * 12

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            prompt = Prompt(1, "confirm", title, context=WireContext(repo=context))
            entry = QueueEntry(1, "command", "target")
            screen = (
                pm.ReadOnlyQuestion(prompt, entry, reason)
                if readonly
                else pm.modal_for(prompt, entry=entry)
            )
            host.push_screen(screen)
            await pilot.pause()
            scroll = screen.query_one(".question-scroll")
            visible = [
                str(widget.render()) for widget in scroll.query(".full-header") if widget.display
            ]
            assert title in visible
            assert context in visible
            if readonly:
                assert reason in visible
            assert "command  |  target" not in visible

    asyncio.run(script())


def test_read_only_long_question_keeps_close_visible():
    from textual import events

    from jailbee.dashboard.notifications import QueueEntry

    host = Host()

    async def script():
        async with host.run_test(size=(80, 20)) as pilot:
            host.push_screen(
                pm.ReadOnlyQuestion(
                    Prompt(
                        1, "confirm", "Question?", detail="\n".join("detail" for _ in range(40))
                    ),
                    QueueEntry(1, "command", "target", output="output\n" * 3),
                    "Read only",
                )
            )
            await pilot.pause()
            close = host.screen.query_one("#close", Button)
            assert host.focused is close
            bounds = host.screen.query_one(".dialog").content_region
            assert close.region.width > 0 and close.region.height > 0
            assert close.region.x >= bounds.x and close.region.right <= bounds.right
            assert close.region.y >= bounds.y and close.region.bottom <= bounds.bottom
            scroll = host.screen.query_one(".question-scroll")
            await pilot.press("shift+tab")
            assert host.focused is scroll
            await pilot.press("pagedown")
            await pilot.pause()
            assert scroll.scroll_y > 0
            scroll.scroll_home(animate=False)
            await pilot.pause()
            scroll.post_message(events.MouseScrollDown(scroll, 1, 1, 1, 1, 0, False, False, False))
            await pilot.pause()
            assert scroll.scroll_y > 0

    asyncio.run(script())
