"""Host gather consumption of the container notification transport."""

import json
import os
from datetime import UTC, datetime

import pytest

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.dashboard.model import RepoGroup
from jailbee.lifecycle import ContainerInfo
from jailbee.notification_spool import queue_host_notice
from jailbee.state_service.gatherer import Cadence, Gatherer
from jailbee.state_service.protocol import Snapshot
from tests.load_env import scaled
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
        quota_read=lambda _groups: [],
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
        client.wait_first_snapshot(scaled(3))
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
        "non-text",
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
                else {"title": ["not", "text"]}
                if kind == "non-text"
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
    for index in range(1, 20):
        clock[0] = index * 11
        write(directory)
        assert [n.title for n in tick(g)] == ["alpha-work: Build finished"]
    clock[0] = 230
    write(directory)
    second = tick(g)[0]
    assert (second.key, second.title) == (first.key, "alpha-work: +2 more")
    clock[0] = 3601
    write(directory)
    assert tick(g)[0].title == "alpha-work: Build finished"


def test_the_hosts_own_notices_are_kept_apart_from_the_containers(tmp_path, mocker):
    """No container can write there, so neither its rate nor its fold concerns them."""
    mocker.patch("jailbee.notification_spool.spool_root", return_value=tmp_path)
    gatherer, directory, _ = rig(tmp_path, mocker)
    for number in range(3):
        write(directory, str(number))
        queue_host_notice("instance-uuid", "Failed", f"Reason {number}.")
    assert len(list(directory.iterdir())) == 3  # The mounted directory holds only its own.
    found = tick(gatherer)
    ours = [e for e in found if e.title == "alpha-work: Failed"]
    assert sorted(e.body for e in ours) == ["Reason 0.", "Reason 1.", "Reason 2."]
    assert len({e.key for e in ours}) == 3 and {e.repo_root for e in ours} == {"/repo"}
    assert len(found) == 5  # One admitted and one fold besides.
    assert not [e for e in tick(gatherer) if e.title == "alpha-work: Failed"]


def test_a_named_host_notice_is_the_same_one_when_queued_again(tmp_path, mocker):
    mocker.patch("jailbee.notification_spool.spool_root", return_value=tmp_path)
    gatherer, _, _ = rig(tmp_path, mocker)
    keys = []
    for repeats in (2, 1):  # Twice before it is read, and once more after.
        for _ in range(repeats):
            queue_host_notice("instance-uuid", "Failed", "Once.", "h-0123456789abcdef")
        keys.append([e.key for e in tick(gatherer) if e.title == "alpha-work: Failed"])
    assert len(keys[0]) == 1 and set(keys[1]) <= set(keys[0])
    with pytest.raises(ValueError):
        queue_host_notice("instance-uuid", "Failed", "Once.", "../escape")


def test_a_runaway_container_updates_its_fold_at_most_once_a_minute(tmp_path, mocker):
    g, directory, clock = rig(tmp_path, mocker)
    write(directory)
    tick(g)
    folds = []
    for step in range(1, 200):  # one entry every half second for 100 seconds
        clock[0] = step * 0.5
        write(directory, str(step))
        folds += [n for n in tick(g) if "more" in n.title]
    # Created at once, then one count update a minute later; 9 entries got through.
    assert len({n.key for n in folds}) == 1
    assert folds[0].title == "alpha-work: +1 more"
    assert len(folds) == 2
    clock[0] = 200
    assert [n.title for n in tick(g)] == ["alpha-work: +190 more"]
    assert tick(g) == []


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


def test_junk_entries_are_removed_without_starving_real_entries(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    old = 1_000_000_000
    for index in range(150):
        stale = directory / f".crashed-{index}.tmp"
        stale.write_text("{")
        os.utime(stale, (old, old))
        (directory / f"note-{index}.txt").write_text("x")
    (directory / ".hidden").write_text("x")
    os.mkfifo(directory / "pipe")
    (directory / "link").symlink_to(tmp_path)
    nested = directory / "tree"
    (nested / "a" / "b").mkdir(parents=True)
    (nested / "a" / "b" / "deep.json").write_text("{}")
    os.mkfifo(nested / "a" / "fifo")
    write(directory, "real")
    assert [n.title for n in tick(g)] == ["alpha-work: Build finished"]
    for _ in range(3):
        tick(g)
    assert list(directory.iterdir()) == []
    assert tmp_path.exists()


def test_scan_is_bounded_and_junk_floods_drain_across_gathers(tmp_path, mocker):
    from jailbee.notification_spool import SCAN_LIMIT

    g, directory, _ = rig(tmp_path, mocker)
    for index in range(SCAN_LIMIT + 200):
        (directory / f"junk-{index}").write_text("x")
    write(directory, "real")
    titles = [n.title for n in tick(g)]
    assert len(list(directory.iterdir())) >= 200
    titles += [n.title for n in tick(g)]
    assert titles == ["alpha-work: Build finished"]
    assert list(directory.iterdir()) == []


def test_a_write_in_progress_is_left_for_its_writer(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    temporary = directory / ".0123.tmp"
    temporary.write_text('{"title": "half')
    write(directory, "real")
    assert len(tick(g)) == 1
    assert list(directory.iterdir()) == [temporary]


def test_json_named_directory_trees_are_drained(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    for index in range(120):
        (directory / f"{index}.json" / "inner").mkdir(parents=True)
    for _ in range(4):
        tick(g)
    write(directory, "real")
    assert len(tick(g)) == 1
    assert list(directory.iterdir()) == []


def test_over_long_text_is_truncated_by_the_host_not_dropped(tmp_path, mocker):
    g, directory, _ = rig(tmp_path, mocker)
    write(directory, title="t" * 200, body="b" * 1000)
    [notice] = tick(g)
    assert notice.title == "alpha-work: " + "t" * 80
    assert notice.body == "b" * 300


def test_push_hook_is_a_standalone_agent_notification(tmp_path, mocker):
    gatherer, directory, _ = rig(tmp_path, mocker)
    write(
        directory, source="hook", session="owned", hook_kind="push_notification", body="Build ready"
    )
    notices = tick(gatherer)
    assert len(notices) == 1
    assert notices[0].type == "agent"
    assert notices[0].body == "Build ready"
    from jailbee.state_service.notifications import NotificationProducer

    producer = NotificationProducer()
    assert producer.ingest(notices[0])
    assert notices[0].key in producer.entries
