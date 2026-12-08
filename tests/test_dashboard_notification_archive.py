"""The dismiss model (#239) in the terminal dashboard's notification queue.

Dismissing a pending question archives it (still answerable from the archive,
no longer attention); dismissing a failure acknowledges it into the archive.
The archived state is the state service's: the fake client below plays the
service's part of `DismissNotification`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from jailbee.dashboard import model as dmodel
from jailbee.dashboard.notifications import QueueCounts
from jailbee.dashboard.overlays import Picker, PickerEntry
from jailbee.dashboard.tui import session as tsession
from jailbee.db.view_prefs import ViewState
from jailbee.prompt_channel import Prompt
from jailbee.state_service.action_notifications import action_key
from jailbee.state_service.protocol import ActionEntry, UserNotification
from tests.dashboard_fixtures import ci
from tests.dashboard_pilot import BareClient, BareTerminal, SyncJobs

NOW = datetime(2026, 12, 7, tzinfo=UTC)
QUESTION_KEY = '["command_question","7","1"]'


class SharedClient(BareClient):
    """A state client with shared actions; dismissals as the service applies them."""

    def __init__(self, groups):  # type: ignore[no-untyped-def]
        super().__init__(groups)
        self.entries: dict[int, ActionEntry] = {}

    def action_entries(self):  # type: ignore[no-untyped-def]
        return dict(self.entries)

    def dismiss_action(self, entry_id):  # type: ignore[no-untyped-def]
        self.events.append(("dismiss_action", entry_id))
        self.entries.pop(entry_id, None)

    def dismiss_notification(self, key):  # type: ignore[no-untyped-def]
        self.events.append(("dismiss_notification", key))
        notices = self.notifications()
        held = notices.get(key)
        if held is None:
            entry_id = int(key.split('"')[3])
            notices[key] = UserNotification(
                key, "action_failed", "alpha-a", None, "failed", None, NOW, resolved=True
            )
            assert entry_id in self.entries
        elif held.type in ("questions", "waiting"):
            notices[key] = replace(held, archived=True)
        else:
            notices[key] = replace(held, resolved=True)
        self.publish_notifications(notices)
        return True


def _entry(entry_id, state, **fields):  # type: ignore[no-untyped-def]
    return ActionEntry(
        entry_id,
        ["merge", "alpha-a"],
        "/",
        "alpha-a",
        "other",
        "none",
        "",
        "alpha",
        state=state,
        **fields,
    )


def _session(mocker, tmp_path, entries, notices=()):  # type: ignore[no-untyped-def]
    mocker.patch.object(tsession, "save_view_state")
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])
    client = SharedClient([group])
    client.entries = {entry.entry_id: entry for entry in entries}
    client.publish_notifications({notice.key: notice for notice in notices})
    startup = tsession.Startup(mocker.Mock(), client, ViewState(), None)  # type: ignore[arg-type]  # duck-typed client
    terminal = BareTerminal()
    session = tsession.DashboardSession(
        startup, incus=mocker.Mock(), cwd_root=None, terminal=terminal
    )
    session.jobs = SyncJobs()
    session.tick()
    return session, client, terminal


def _question_notice(**changes):  # type: ignore[no-untyped-def]
    notice = UserNotification(
        QUESTION_KEY, "questions", "alpha-a", None, "jailbee merge alpha-a", "Proceed?", NOW
    )
    return replace(notice, **changes)


def _asking(mocker, tmp_path, *, archived=False):  # type: ignore[no-untyped-def]
    session, client, terminal = _session(
        mocker, tmp_path, [_entry(7, "awaiting")], [_question_notice(archived=archived)]
    )
    # The shared question reached this dashboard (as `_sync_questions` delivers it).
    session.queue.set_question(7, Prompt(1, "confirm", "Proceed?"))
    session.queue_changed()
    return session, client, terminal


def _open_queue(session) -> Picker:  # type: ignore[no-untyped-def]
    session.handle_key("queue")
    picker = session.overlay
    assert isinstance(picker, Picker) and picker.purpose == "queue"
    return picker


def _values(picker: Picker) -> list[str]:
    return [entry.value for entry in picker.entries]


def _dismiss_row(session, entry_id):  # type: ignore[no-untyped-def]
    """The list's dismiss key on a row (`d`, as the native picker sends it)."""
    session.picker_chosen(PickerEntry("", f"{tsession.QUEUE_DISMISS_PREFIX}{entry_id}"))
    session.tick()


def _open_archive(session) -> Picker:  # type: ignore[no-untyped-def]
    picker = session.overlay
    assert isinstance(picker, Picker)
    session.picker_chosen(next(e for e in picker.entries if e.value == tsession.QUEUE_ARCHIVE))
    archive = session.overlay
    assert isinstance(archive, Picker) and archive.purpose == "queue-archive"
    return archive


def test_dismissing_a_pending_question_archives_it_without_answering(mocker, tmp_path):
    session, client, _ = _asking(mocker, tmp_path)
    assert session.view().queue == QueueCounts(running=0, pending=1)
    assert "7" in _values(_open_queue(session))

    _dismiss_row(session, 7)

    assert ("dismiss_notification", QUESTION_KEY) in client.events
    assert ("dismiss_action", 7) not in client.events
    # Still pending (nothing answered or cancelled), but no longer attention.
    entry = session.queue.get(7)
    assert entry is not None and entry.state == "awaiting" and entry.pending_question is not None
    assert session.view().queue == QueueCounts(running=0, pending=0)
    assert session.queue.attention_items() == frozenset()
    picker = session.overlay
    assert isinstance(picker, Picker) and picker.purpose == "queue"
    assert "7" not in _values(picker)
    assert any(e.label == "Archive (1)" for e in picker.entries)


def test_an_archived_question_is_answerable_from_the_archive(mocker, tmp_path):
    session, _client, terminal = _asking(mocker, tmp_path, archived=True)
    _open_queue(session)

    archive = _open_archive(session)

    assert _values(archive) == ["7"]
    session.picker_chosen(archive.entries[0])
    assert getattr(terminal, "questions", []) == [7]


def test_a_new_question_of_the_same_command_is_active_again(mocker, tmp_path):
    session, client, _ = _asking(mocker, tmp_path, archived=True)
    assert session.view().queue == QueueCounts(running=0, pending=0)
    # The command asks its next question: a new episode with a new notice.
    newer = _question_notice(key='["command_question","7","2"]')
    client.publish_notifications({QUESTION_KEY: _question_notice(resolved=True), newer.key: newer})
    session.tick()
    assert session.view().queue == QueueCounts(running=0, pending=1)


def test_dismissing_a_failure_acknowledges_it_into_the_archive(mocker, tmp_path):
    failed = _entry(9, "failed", finished=True, status=3)
    notice = UserNotification(action_key(9), "action_failed", "alpha-a", None, "failed", None, NOW)
    session, client, _ = _session(mocker, tmp_path, [failed], [notice])
    assert session.view().queue == QueueCounts(running=0, failed=1)
    _open_queue(session)

    _dismiss_row(session, 9)

    assert ("dismiss_notification", action_key(9)) in client.events
    assert 9 in client.entries  # acknowledged, not deleted
    assert session.view().queue == QueueCounts(running=0, failed=0)
    assert session.queue.attention_items() == frozenset()
    assert _values(_open_archive(session)) == ["9"]


@pytest.mark.parametrize(
    ("state", "fields"),
    [("done", {"status": 0}), ("cancelled", {"cancelled": True})],
)
def test_dismissing_finished_or_cancelled_work_archives_it(mocker, tmp_path, state, fields):
    """As in the web dashboard: `d` acknowledges finished work into the archive
    through the state service instead of deleting the shared entry."""
    entry = _entry(9, state, finished=True, **fields)
    session, client, _ = _session(mocker, tmp_path, [entry])
    _open_queue(session)

    _dismiss_row(session, 9)

    assert ("dismiss_notification", action_key(9)) in client.events
    assert ("dismiss_action", 9) not in client.events
    assert 9 in client.entries
    picker = session.overlay
    assert isinstance(picker, Picker) and "9" not in _values(picker)
    assert _values(_open_archive(session)) == ["9"]


def test_dismissing_an_acknowledged_failure_in_the_archive_removes_it(mocker, tmp_path):
    failed = _entry(9, "failed", finished=True, status=3)
    notice = UserNotification(
        action_key(9), "action_failed", "alpha-a", None, "failed", None, NOW, resolved=True
    )
    session, client, _ = _session(mocker, tmp_path, [failed], [notice])
    _open_queue(session)
    _open_archive(session)

    _dismiss_row(session, 9)

    assert ("dismiss_action", 9) in client.events
    assert session.queue.get(9) is None


def test_pilot_d_on_a_queue_row_dismisses_it(mocker, tmp_path):
    import asyncio

    from tests.dashboard_pilot import make_app

    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])
    app = make_app(mocker, [group])
    dismissed: list[str] = []
    app.session.client.action_entries = lambda: {9: _entry(9, "failed", finished=True, status=3)}
    app.session.client.dismiss_notification = lambda key: dismissed.append(key) or True

    async def main():
        async with app.run_test(size=(100, 25)) as pilot:
            app.session._sync_shared_actions()
            await pilot.press("Q")
            await pilot.pause()
            await pilot.press("d")
            await pilot.pause()
            assert dismissed == [action_key(9)]
            assert app.session.overlay.purpose == "queue"

    asyncio.run(main())


def test_a_running_entry_is_not_dismissed(mocker, tmp_path):
    session, client, _ = _session(mocker, tmp_path, [_entry(4, "running")])
    _open_queue(session)

    _dismiss_row(session, 4)

    assert not any(event[0].startswith("dismiss") for event in client.events)
    assert session.queue.get(4) is not None
    assert session.notice == "A running action cannot be dismissed"
