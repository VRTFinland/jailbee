"""The browser's status vocabulary mirrors the values the dashboard core sends.

`frontend/src/components/ui/status-vocabulary.json` is what the web UI's
status mapping (`status.ts`) and its Vitest coverage test are built from; it
must list every container state, row phase and agent state the core can put
on the wire, so a new value fails here instead of reaching a browser unmapped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

from jailbee.agent_status import URGENCY, AgentSummary, SessionMark
from jailbee.dashboard.format import ROW_PHASE_STYLES
from jailbee.lifecycle import STATE_SORT_RANK
from jailbee.web.container_sessions import live_session_state
from jailbee.web.protocol import LoadLevel, NetworkMode, PrState, WarningKind
from tests.web_fakes import container, repo_group, snapshot_of

VOCABULARY = (
    Path(__file__).parents[1] / "frontend" / "src" / "components" / "ui" / "status-vocabulary.json"
)


def test_transcript_state_uses_the_agent_vocabulary() -> None:
    vocabulary = json.loads(VOCABULARY.read_text())["agents"]
    for family in URGENCY:
        state = "error:overloaded" if family == "error" else family
        group = repo_group(
            "alpha",
            container(
                "alpha-1",
                repo="alpha",
                agent_status=(
                    AgentSummary(
                        "claude",
                        state,
                        None,
                        None,
                        1,
                        sessions=(SessionMark(state, session_id="s"),),
                    ),
                ),
            ),
        )
        result = live_session_state(snapshot_of(group), "alpha", "claude", "s")
        assert result is not None
        assert result.split(":", 1)[0] in vocabulary


def test_committed_status_vocabulary_matches_the_dashboard_core() -> None:
    expected = {
        "states": list(STATE_SORT_RANK),
        "phases": list(ROW_PHASE_STYLES),
        "agents": list(URGENCY),
        "load_levels": list(get_args(LoadLevel)),
        "pr_states": list(get_args(PrState)),
        "warning_kinds": list(get_args(WarningKind)),
        "network_modes": list(get_args(NetworkMode)),
    }
    assert json.loads(VOCABULARY.read_text()) == expected, (
        f"update {VOCABULARY.name} to:\n{json.dumps(expected, indent=4)}"
    )
