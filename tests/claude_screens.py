"""Claude Code's pane as tmux captured it from live sessions, by what the input box held."""

from __future__ import annotations

import json
from pathlib import Path

CASES: dict[str, dict[str, str]] = json.loads(
    (Path(__file__).parent / "fixtures" / "claude_prompt_2_1_358.json").read_text(encoding="utf-8")
)["cases"]

EMPTY = "suggested-prompt"


def captured(name: str = EMPTY) -> str:
    """The answer to the one command that asks for the cursor and the screen."""
    return f"{CASES[name]['cursor']}\n{CASES[name]['screen']}\n"
