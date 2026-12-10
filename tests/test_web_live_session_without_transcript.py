"""A live session whose agent has not written a transcript yet.

Through the REST seam: the snapshot's agent status names the session as live
in a container of the repository, while no transcript exists on disk. The
transcript endpoint then answers an empty view (so the browser can open the
session and write to it), the summary names its container, and a message is
accepted for delivery. Anything else without a transcript keeps the same 404.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.agent_status import AgentSummary
from jailbee.dashboard.model import RepoGroup
from jailbee.state_service.protocol import Snapshot
from tests.test_web_repo_sessions import FIXTURES, SESSION_A, Homes, open_client
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of

NEW = "33333333-3333-4333-8333-333333333333"
"""Live in the snapshot, never written to disk."""
DEAD = "44444444-4444-4444-8444-444444444444"


@pytest.fixture
def homes(tmp_path: Path) -> Homes:
    target = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, target)
    return Homes({"alpha": [("claude", target)], "secret": [("claude", target)]})


def _live(prefix: str, name: str, *session_ids: str) -> RepoGroup:
    summary = AgentSummary("claude", "idle", None, None, len(session_ids), session_ids=session_ids)
    return repo_group(prefix, container(name, repo=prefix, agent_status=(summary,)))


def _snapshot() -> Snapshot:
    return snapshot_of(
        _live("alpha", "alpha-1", NEW, SESSION_A),
        _live("secret", "secret-1", NEW, DEAD + "-s"),
        _live("beta", "beta-1", DEAD),
    )


@pytest.fixture
def client(homes: Homes) -> Iterator[TestClient]:
    yield from open_client(
        homes, frozenset({"secret"}), snapshots=FakeSourceFactory(initial=_snapshot())
    )


def test_a_live_session_without_a_transcript_opens_as_an_empty_view(client: TestClient) -> None:
    res = client.get(f"/api/repos/alpha/sessions/claude/{NEW}")
    assert res.status_code == 200, res.text
    view = res.json()
    assert view["session_id"] == NEW
    assert view["agent"] == "claude"
    assert view["title"] == "Claude session"
    assert view["title_is_fallback"] is True
    assert view["entries"] == []
    assert view["offset"] == 0
    assert view["prompts"] == []
    assert view["awaiting_transcript"] is True


def test_a_session_with_a_transcript_is_not_awaiting_one(client: TestClient) -> None:
    view = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}").json()
    assert view["entries"]
    assert view["awaiting_transcript"] is False


@pytest.mark.parametrize(
    "url",
    [
        f"/api/repos/alpha/sessions/claude/{DEAD}",  # live only in another repository
        "/api/repos/alpha/sessions/claude/55555555-5555-4555-8555-555555555555",  # unknown
        f"/api/repos/secret/sessions/claude/{NEW}",  # live, but out of scope
        f"/api/repos/alpha/sessions/codex/{NEW}",  # live id under another agent
    ],
)
def test_sessions_neither_live_here_nor_on_disk_keep_the_same_404(
    client: TestClient, url: str
) -> None:
    res = client.get(url)
    assert res.status_code == 404
    assert res.json() == {"detail": "Unknown session"}


def test_the_summary_of_a_live_session_without_a_transcript_names_its_container(
    client: TestClient,
) -> None:
    res = client.get(f"/api/repos/alpha/sessions/claude/{NEW}/summary")
    assert res.status_code == 200, res.text
    assert res.json() == {
        "session_id": NEW,
        "agent": "claude",
        "title": "Claude session",
        "title_is_fallback": True,
        "last_activity": None,
        "models": [],
        "container": "alpha-1",
        "live": True,
    }


@pytest.mark.parametrize(
    "url",
    [
        f"/api/repos/alpha/sessions/claude/{DEAD}/summary",
        f"/api/repos/secret/sessions/claude/{NEW}/summary",
    ],
)
def test_the_summary_of_other_missing_sessions_stays_404(client: TestClient, url: str) -> None:
    assert client.get(url).status_code == 404


def test_a_message_to_a_live_session_without_a_transcript_is_attempted(
    client: TestClient,
) -> None:
    url = f"/api/repos/alpha/sessions/claude/{NEW}/messages"
    res = client.post(url, json={"text": "hello"})
    # Delivery itself fails here (no repository config), but the session is found.
    assert res.status_code == 200, res.text
    assert res.json()["code"] != "no_live_session"
    dead = client.post(f"/api/repos/alpha/sessions/claude/{DEAD}/messages", json={"text": "hi"})
    assert dead.status_code == 404
    hidden = client.post(f"/api/repos/secret/sessions/claude/{NEW}/messages", json={"text": "hi"})
    assert hidden.status_code == 404
