"""Whether the input box is empty, on screens captured from a live Claude Code."""

from __future__ import annotations

from dataclasses import replace

import pytest

from jailbee.accounts.adapters.claude_prompt import (
    DRAFT,
    STASHED,
    SUBAGENT_VIEW,
    UNKNOWN,
    input_blocker,
)
from jailbee.accounts.models import Screen
from tests.claude_screens import CASES

VERDICTS = {
    "empty": None,
    "draft": DRAFT,
    "stash": STASHED,
    "subagent": SUBAGENT_VIEW,
    "unknown": UNKNOWN,
    # Without colours a suggestion looks like a draft with the cursor at its start.
    "colourless": DRAFT,
}


def screen(name: str) -> Screen:
    visible, x, y = map(int, CASES[name]["cursor"].split())
    return Screen(CASES[name]["screen"], x, y, bool(visible))


@pytest.mark.parametrize("name", CASES)
def test_only_an_empty_box_of_the_main_agent_takes_input(name: str) -> None:
    assert input_blocker(screen(name)) == VERDICTS[CASES[name]["state"]]


def changed(name: str, old: str, new: str) -> Screen:
    shown = screen(name)
    assert old in shown.text
    return Screen(shown.text.replace(old, new), shown.cursor_x, shown.cursor_y, True)


@pytest.mark.parametrize("faint", ["\x1b[2m", "\x1b[38;5;2;2m", "\x1b[0;2;38;2;1;0;22m"])
def test_a_faint_suggestion_is_no_draft(faint: str) -> None:
    assert input_blocker(changed("suggested-prompt", "\x1b[2m", faint)) is None


@pytest.mark.parametrize(
    "colour", ["\x1b[38;5;2m", "\x1b[48;2;2;2;2m", "\x1b[1m", "\x1b[2;22m", "\x1b[2m\x1b[m"]
)
def test_a_colour_is_not_mistaken_for_faint(colour: str) -> None:
    assert input_blocker(changed("suggested-prompt", "\x1b[2m", colour)) == DRAFT


def test_text_that_only_begins_like_a_suggestion_is_a_draft() -> None:
    assert input_blocker(changed("suggested-prompt", "lru_cache\x1b[0m", "\x1b[0mx")) == DRAFT


@pytest.mark.parametrize("text", ["", "$ ", "\n" * 50, "─" * 80])
def test_another_screen_is_unknown(text: str) -> None:
    assert input_blocker(Screen(text, 2, 0, True)) == UNKNOWN


def test_blank_lines_are_a_draft_with_the_cursor_at_their_start_too() -> None:
    shown = screen("blank-lines")
    assert input_blocker(replace(shown, cursor_y=shown.cursor_y - 1)) == DRAFT


def test_a_hidden_cursor_does_not_tell_where_input_goes() -> None:
    assert input_blocker(replace(screen("no-suggestion"), cursor_visible=False)) == UNKNOWN
