from pathlib import Path

from jailbee.transcripts.claude import ClaudeSource
from website.webshots.transcripts import TranscriptWorld


def test_append_is_readable_and_notifies_watch(tmp_path: Path) -> None:
    notified = []
    world = TranscriptWorld(tmp_path, notify=notified.append)
    session = world.add_session("work", "work-1", "33333333-3333-4333-8333-333333333333")
    world.append(session.session_id, [{"role": "user", "text": "A fictional task"}])
    entries = ClaudeSource().read(session.transcript).entries
    assert len(entries) == 1
    assert "A fictional task" in str(entries[0])
    assert notified == [session.transcript]


def test_chat_delivery_and_reply_through_real_route(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from jailbee.agent_input import Outcome
    from jailbee.web import chat
    from jailbee.web.repo_sessions import RepoSessions

    events = []
    world = TranscriptWorld(tmp_path, notify=events.append)
    sid = "33333333-3333-4333-8333-333333333333"
    session = world.add_session("work", "work-1", sid)
    world.append(sid, [{"role": "user", "text": "Task"}])
    summary = world.summary(sid)
    group = SimpleNamespace(
        prefix="work",
        repo_root="/fictional/missing",
        containers=[SimpleNamespace(name="work-1", agent_status=[summary])],
    )
    ctx = SimpleNamespace(
        deps=SimpleNamespace(agent_chat=True, incus_factory=world.incus_factory),
        hub=SimpleNamespace(latest=lambda: SimpleNamespace(groups=[group])),
    )
    with world.patches():
        target = chat.target(ctx, "work", "claude", sid)
        assert not isinstance(target, Outcome)
        result = chat.send_to_target(target, sid, "Q1: a", lambda: None)
    assert result.code == "delivered"
    world.flush_deliveries()
    assert world.summary(sid).sessions[0].state == "busy"
    waits = []
    world.reply(sid, [{"role": "assistant", "text": "Done"}], 2, waits.append)
    assert waits == [2]
    assert world.summary(sid).sessions[0].state == "idle"
    transcript = RepoSessions(world.homes).transcript("work", "claude", sid)
    assert transcript is not None
    assert "Q1: a" in str(transcript.entries)
    assert "Done" in str(transcript.entries)
    assert events == [session.transcript] * 3


def test_replay_uses_pacing_and_fictional_metadata(tmp_path: Path) -> None:
    import json

    world = TranscriptWorld(tmp_path)
    sid = "33333333-3333-4333-8333-333333333333"
    session = world.add_session("work", "work-1", sid)
    waits = []
    world.replay(sid, "thinking", 2, waits.append)
    rows = [json.loads(line) for line in session.transcript.read_text().splitlines()]
    assert len(rows) > 1
    assert any(value > 0 for value in waits)
    assert all(
        row["sessionId"] == sid and row["timestamp"].startswith("2026-01-01") for row in rows
    )
    assert all("cwd" not in row and "gitBranch" not in row for row in rows)
    assert ClaudeSource().read(session.transcript).entries


def test_invalid_inputs_report_their_path() -> None:
    import pytest

    from website.shots.fixture import FixtureError
    from website.webshots.transcripts import parse_homes, parse_step

    with pytest.raises(FixtureError, match=r"web.homes\[0\].oops"):
        parse_homes([{"oops": 1}])
    with pytest.raises(FixtureError, match=r"web.steps\[0\].replay.speed"):
        parse_step(
            "replay",
            {"session": "33333333-3333-4333-8333-333333333333", "corpus": "thinking", "speed": 0},
            "web.steps[0]",
        )
