"""How both dashboards word and carry a session's context judgment.

The state service judges each live session once per gather (`annotate_context`);
the terminal and the web server only show what `SessionMark.context` carries.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from jailbee.context_levels import judge_context

if TYPE_CHECKING:
    from jailbee.context_levels import ContextJudgment, ContextLevelRule, ContextUrgency
    from jailbee.dashboard.model import RepoGroup

LABELS: Mapping[ContextUrgency, str] = {
    "normal": "Normal",
    "warning": "Warn",
    "optimize": "Optimize",
    "pressure": "Pressure",
}
"""The word that tells the four meanings apart without colour."""

_STYLES: Mapping[ContextUrgency, str] = {
    "warning": "yellow",
    "optimize": "dark_orange",
    "pressure": "red",
}


def annotate_context(groups: Iterable[RepoGroup], rules: Sequence[ContextLevelRule]) -> None:
    """Set every live session's `context`; None where its usage is unknown."""
    for group in groups:
        for info in group.containers:
            info.agent_status = tuple(
                replace(
                    summary,
                    sessions=tuple(
                        replace(
                            mark,
                            context=judge_context(
                                mark.context_tokens, mark.context_window, mark.model, rules
                            ),
                        )
                        for mark in summary.sessions
                    ),
                )
                for summary in info.agent_status
            )


def context_reason(judgment: ContextJudgment) -> str | None:
    """Why the context is not normal; an optimization never reads as a full window."""
    if judgment.threshold is None:
        return None
    limit = judgment.threshold.label
    if judgment.urgency == "pressure":
        return f"reached the {limit} limit; the window is nearly full"
    if judgment.urgency == "optimize":
        return f"reached {limit}; a smaller context would be faster and cheaper"
    return f"reached the {limit} warning limit"


def context_markup(judgment: ContextJudgment, text: str) -> str:
    """`text` in the judgment's terminal colour; plain when normal."""
    style = _STYLES.get(judgment.urgency)
    return f"[{style}]{text}[/{style}]" if style else text


def context_cell(judgment: ContextJudgment, usage: str) -> str:
    """The CONTEXT cell: the compact usage, and the label unless normal."""
    if judgment.urgency == "normal":
        return usage
    return context_markup(judgment, f"{usage} {LABELS[judgment.urgency]}")


def context_summary(judgment: ContextJudgment | None) -> str:
    """The details panel's sentence: exact usage, label and reason."""
    if judgment is None:
        return "[dim]context usage unknown[/dim]"
    text = f"context {judgment.usage}"
    reason = context_reason(judgment)
    if reason is None:
        return f"[dim]{text}[/dim]"
    return context_markup(judgment, f"{text} · {LABELS[judgment.urgency]}: {reason}")
