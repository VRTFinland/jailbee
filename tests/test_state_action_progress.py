"""Member output retention and terminal state across the action wire and storage."""

from jailbee.dashboard.runner import OUTPUT_DROPPED_MARKER, OUTPUT_KEEP_CHARS
from jailbee.db import actions
from jailbee.state_service.action_progress import apply_output
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import ActionEntry, ActionFinish, ActionOutput, MemberProgress
from jailbee.state_service.server import StateServer
from tests.test_state_server import FakeGatherer


def _running_entry() -> ActionEntry:
    return ActionEntry(
        1,
        ["git", "pull", "repo-a", "repo-b"],
        "/repo",
        "repo-a, repo-b",
        "web",
        "web",
        "/repo",
        "repo",
        batch_id=9,
        batch_members=["repo-a", "repo-b"],
        member_progress={"repo-a": MemberProgress("running", "old"), "repo-b": MemberProgress()},
    )


def test_member_output_is_capped_independently_of_the_other_member():
    before = _running_entry()
    tail = "x" * (OUTPUT_KEEP_CHARS // 2)
    after = apply_output(before, ActionOutput(1, "overflow" + tail, "repo-a"))
    assert after.member_progress["repo-a"].output == OUTPUT_DROPPED_MARKER + tail
    assert after.member_progress["repo-b"] == before.member_progress["repo-b"]
    assert after.output == before.output


def test_loading_interrupted_members_rewrites_the_persisted_result(db_engine):
    actions.save(db_engine, _running_entry())
    (first,) = actions.load(db_engine)
    assert first.state == "interrupted"
    assert first.member_progress == {
        "repo-a": MemberProgress("failed", "old"),
        "repo-b": MemberProgress(),
    }
    assert actions.load(db_engine) == [first]


def test_action_finish_settles_running_members_on_server_and_client():
    entry = _running_entry()
    expected = {"repo-a": MemberProgress("failed", "old"), "repo-b": MemberProgress()}
    finish = ActionFinish(1, status=1)
    server = StateServer(FakeGatherer())
    server._actions[1] = entry
    server._action_finish(finish)
    assert server._actions[1].member_progress == expected

    client = StateClient(None)
    client._dispatch(entry)
    client._dispatch(finish)
    assert client.action_entries()[1].member_progress == expected


def test_late_text_remains_available_without_reopening_the_member():
    entry = _running_entry()
    server = StateServer(FakeGatherer())
    server._actions[1] = entry
    server._action_finish(ActionFinish(1, status=1))
    server._action_output(ActionOutput(1, "late global"))
    server._action_output(ActionOutput(1, "late member", "repo-a", "running"))
    finished = server._actions[1]
    assert finished.output == "late global"
    assert finished.member_progress["repo-a"] == MemberProgress("failed", "oldlate member")
