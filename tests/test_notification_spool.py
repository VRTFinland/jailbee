"""Host gather consumption of the container notification transport."""

import json
import os
from datetime import UTC, datetime

import pytest

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.dashboard.model import RepoGroup
from jailbee.lifecycle import ContainerInfo
from jailbee.state_service.gatherer import Cadence, Gatherer
from jailbee.state_service.protocol import Snapshot
from tests.test_state_server import Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture

notification_socket = _socket_fixture


def rig(tmp_path, mocker):
    from jailbee.notification_spool import SpoolReader

    directory = tmp_path / "instance-uuid"
    directory.mkdir()
    container = ContainerInfo("alpha-work", "Running", "strict", None, None, uuid="instance-uuid")
    container.agent_status = (
        AgentSummary(
            "claude",
            "waiting",
            None,
            None,
            1,
            sessions=(SessionMark("waiting", session_id="owned"),),
        ),
    )
    groups = [RepoGroup("alpha", "/repo", None, [container])]
    clock = [0.0]
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    gatherer = Gatherer(
        mocker.Mock(),
        Cadence(1, 10, False),
        gather=lambda *a, **k: groups,
        clock=lambda: clock[0],
        sleep=lambda _: None,
        wall_clock=lambda: datetime(2026, 11, 28, tzinfo=UTC),
        spool=SpoolReader(root=tmp_path, clock=lambda: clock[0]),
    )
    return gatherer, directory, clock


def write(directory, name="one", **kwargs):
    path = directory / (name + ".json")
    path.write_text(
        json.dumps(
            {
                "title": "Build finished",
                "body": "[literal](https://example.org)",
                "source": "notify",
                "session": None,
                "hook_kind": None,
            }
            | kwargs
        )
    )
    return path


def tick(gatherer):
    assert isinstance(gatherer.tick(active=True, refresh=True, roots=[]), Snapshot)
    return gatherer.take_notifications()


def test_real_spool_reaches_state_service_clients(tmp_path, mocker, notification_socket):
    from jailbee.state_service.client import StateClient

    g, directory, _ = rig(tmp_path, mocker)
    write(directory, body="Ready for review", session="owned")
    Running(g, notification_socket)
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.01,))
    client.start()
    try:
        client.wait_first_snapshot(3)
        wait_until(
            lambda: any(n.type == "agent" for n in client.notifications().values()),
            "spool delivery",
        )
        notice = next(n for n in client.notifications().values() if n.type == "agent")
        assert (notice.container, notice.session, notice.title, notice.body) == (
            "alpha-work",
            "owned",
            "alpha-work: Build finished",
            "Ready for review",
        )
        assert list(directory.iterdir()) == []
    finally:
        client.close()


def test_gather_consumes_attributed_plain_text_once_and_checks_session(tmp_path, mocker):
    g, directory, clock = rig(tmp_path, mocker)
    path = write(directory, session="owned")
    notices = tick(g)
    assert len(notices) == 1
    assert (notices[0].type, notices[0].container, notices[0].session, notices[0].agent) == (
        "agent",
        "alpha-work",
        "owned",
        "claude",
    )
    assert notices[0].title == "alpha-work: Build finished"
    assert notices[0].body == "[literal](https://example.org)"
    assert not path.exists()
    assert g.take_notifications() == []
    clock[0] = 11
    write(directory, session="someone-elses-session")
    assert tick(g)[0].session is None


@pytest.mark.parametrize(
    "kind",
    [
        "invalid-json",
        "oversize",
        "control",
        "long-title",
        "symlink",
        "fifo",
        "hardlink",
        "directory",
        "spoof-container",
    ],
)
def test_bad_spool_entry_is_dropped_without_failing_gather(tmp_path, mocker, caplog, kind):
    g, directory, _ = rig(tmp_path, mocker)
    outside = tmp_path / "private"
    outside.write_text('{"title":"secret"}')
    path = directory / "bad.json"
    if kind == "invalid-json":
        path.write_text("{")
    elif kind == "oversize":
        path.write_text("x" * 8193)
    elif kind == "symlink":
        path.symlink_to(outside)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "hardlink":
        os.link(outside, path)
    elif kind == "directory":
        path.mkdir()
    else:
        write(
            directory,
            "bad",
            **(
                {"title": "\u001b[31m"}
                if kind == "control"
                else {"title": "x" * 81}
                if kind == "long-title"
                else {"container": "forged"}
            ),
        )
    assert tick(g) == []
    assert not path.exists()
    assert outside.read_text() == '{"title":"secret"}'
    assert "notification spool" in caplog.text


def test_ten_second_and_hourly_limits_fold_into_one_stable_notice(tmp_path, mocker):
    g, directory, clock = rig(tmp_path, mocker)
    write(directory)
    assert tick(g)[0].title == "alpha-work: Build finished"
    clock[0] = 1
    write(directory)
    first = tick(g)[0]
    assert first.title == "alpha-work: +1 more"
    clock[0] = 2
    write(directory)
    second = tick(g)[0]
    assert second.key == first.key
    assert second.title == "alpha-work: +2 more"
    for index in range(1, 20):
        clock[0] = index * 11
        write(directory)
        assert tick(g)[0].title == "alpha-work: Build finished"
    clock[0] = 230
    write(directory)
    assert tick(g)[0].title == "alpha-work: +1 more"
    clock[0] = 3601
    write(directory)
    assert tick(g)[0].title == "alpha-work: Build finished"


def test_gather_bounds_spool_entries_per_container(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    for index in range(105):
        write(directory, str(index))
    tick(g)
    assert len(list(directory.iterdir())) == 5


def test_spool_directory_symlink_is_not_followed(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    directory.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    path = write(outside)
    directory.symlink_to(outside, target_is_directory=True)
    assert tick(g) == []
    assert path.exists()


def test_hook_entry_preserves_source_kind_and_verified_session_despite_rate_limit(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    write(directory)
    tick(g)
    write(
        directory, source="hook", hook_kind="permission_prompt", session="owned", body="Needs Bash"
    )
    entry = tick(g)[0]
    assert (entry.source, entry.session, entry.body) == (
        "hook:permission_prompt",
        "owned",
        "Needs Bash",
    )


def test_hook_refinements_are_rate_limited_and_never_folded_into_notices(tmp_path, mocker):
    g, directory, clock = rig(tmp_path, mocker)
    hook = {"source": "hook", "hook_kind": "permission_prompt", "session": "owned"}
    write(directory, "first", body="Needs Bash", **hook)
    assert [n.body for n in tick(g)] == ["Needs Bash"]
    for second in range(1, 10):
        clock[0] = second
        write(directory, str(second), body=f"Spam {second}", **hook)
        assert tick(g) == []
    clock[0] = 10
    write(directory, "later", body="Needs Read", **hook)
    assert [(n.source, n.body) for n in tick(g)] == [("hook:permission_prompt", "Needs Read")]


def test_hook_naming_a_foreign_session_is_limited_like_an_agent_message(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    write(directory)
    tick(g)
    write(directory, source="hook", hook_kind="permission_prompt", session="forged", body="x")
    folded = tick(g)
    assert [(n.title, n.session, n.source) for n in folded] == [
        ("alpha-work: +1 more", None, "notify")
    ]
