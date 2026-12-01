"""Desktop delivery at the terminal dashboard's notifier/output boundary."""

from datetime import UTC, datetime
from io import StringIO

import pytest

from jailbee.dashboard.desktop_notifications import TerminalNotifier
from jailbee.global_config import TerminalNotificationConfig
from jailbee.state_service.protocol import UserNotification


def test_forced_osc9_sanitizes_untrusted_terminal_controls():
    stream = StringIO()
    notifier = TerminalNotifier(
        settings=TerminalNotificationConfig(method="osc", osc9=True), stream=stream
    )
    notifier.update({"key": notice(title="Bad\x1b]2;title\x07\nnext", body="body;\x9c\x1b\\end")})
    assert stream.getvalue() == "\x1b]9;Bad ]2 title next: body end\x07"
    notifier.close()


def test_disabled_types_and_off_emit_nothing():
    for settings in (
        TerminalNotificationConfig(enabled=False),
        TerminalNotificationConfig(method="off"),
        TerminalNotificationConfig(types=[]),
        TerminalNotificationConfig(),
    ):
        stream = StringIO()
        notifier = TerminalNotifier(settings=settings, stream=stream)
        notifier.update({"key": notice(type="action_succeeded")})
        if settings.method == "off" or not settings.enabled or not settings.types:
            notifier.update({"waiting": notice()})
        notifier.close()
        assert stream.getvalue() == ""



def test_cache_cooling_reaches_the_terminal_only_when_opted_in():
    # The state service produces a cache_cooling notice for every idle episode;
    # the terminal dashboard delivers it only when the type is enabled.
    quiet = StringIO()
    notifier = TerminalNotifier(settings=TerminalNotificationConfig(method="osc"), stream=quiet)
    notifier.update({"cool": notice(type="cache_cooling", title="Cache cooling")})
    notifier.close()
    assert quiet.getvalue() == ""
    loud = StringIO()
    notifier = TerminalNotifier(
        settings=TerminalNotificationConfig(method="osc", types=["cache_cooling"]), stream=loud
    )
    notifier.update({"cool": notice(type="cache_cooling", title="Cache cooling")})
    notifier.close()
    assert "Cache cooling" in loud.getvalue()

def test_auto_local_display_uses_notify_send_with_plain_text_and_app_name(monkeypatch, mocker):
    import subprocess

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)
    run = mocker.patch(
        "jailbee.dashboard.notify_send.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, "41\n", ""),
    )
    stream = StringIO()
    notifier = TerminalNotifier(stream=stream)
    notifier.update({"key": notice(title="--not-an-option <tag>")})
    notifier.close()
    commands = [call.args[0] for call in run.call_args_list]
    assert [
        "notify-send",
        "--app-name=JailBee",
        "--print-id",
        "--",
        "--not-an-option <tag>",
        "Permission needed",
    ] in commands
    assert stream.getvalue() == ""


def test_forced_dbus_without_display_closes_resolved_notification(monkeypatch, mocker):
    import subprocess

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    run = mocker.patch(
        "jailbee.dashboard.notify_send.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, "42\n", ""),
    )
    notifier = TerminalNotifier(settings=TerminalNotificationConfig(method="dbus"))
    notifier.update({"key": notice()})
    notifier.update({"key": notice(resolved=True)})
    notifier.close()
    assert any(
        call.args[0][-2:] == ["org.freedesktop.Notifications.CloseNotification", "42"]
        for call in run.call_args_list
    )


def test_missing_desktop_tools_do_not_break_dashboard(monkeypatch, mocker):
    mocker.patch("jailbee.dashboard.notify_send.subprocess.run", side_effect=FileNotFoundError)
    notifier = TerminalNotifier(settings=TerminalNotificationConfig(method="dbus"))
    notifier.update({"key": notice()})
    notifier.close()


def test_session_consumes_notifications_on_ticks_without_redelivery(mocker):
    from tests.dashboard_pilot import bare_session

    session, _ = bare_session(mocker, [])
    emitted = mocker.patch.object(session.desktop_notifier, "stream", StringIO())
    session.client.publish_notifications({})
    session.tick()
    session.client.publish_notifications({"key": notice()})
    session.tick()
    session.client.publish_notifications({})
    session.tick()
    session.client.publish_notifications({"key": notice()})
    session.tick()
    assert emitted.getvalue().count("alpha needs input") == 1
    session.desktop_notifier.close()


def test_settings_overlay_changes_host_config_and_live_delivery(mocker, monkeypatch, tmp_path):
    from jailbee.global_config import load_global_config
    from tests.dashboard_pilot import bare_session

    config_home = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    session, _ = bare_session(mocker, [])
    original = session.desktop_notifier.settings
    session.overlay = session.open_settings_overlay()
    session.setting_toggled("notifications", "enabled")
    assert not session.desktop_notifier.settings.enabled
    config, _ = load_global_config(config_home / "jailbee/global.yaml")
    assert not config.dashboard.notifications.enabled
    assert original.enabled  # Never mutate a loaded configuration.
    session.desktop_notifier.close()


def test_dbus_action_focuses_terminal_and_resolution_reaps_waiter(monkeypatch, mocker):
    import os
    import subprocess

    from jailbee.dashboard.notify_send import NotifySend

    monkeypatch.setenv("WINDOWID", "1234")
    read_fd, write_fd = os.pipe()
    output = os.fdopen(read_fd, "r")
    os.set_blocking(read_fd, False)
    os.write(write_fd, b"73\ndefault\n")
    process = mocker.Mock(stdout=output)
    process.poll.return_value = None
    spawn = mocker.patch("jailbee.dashboard.notify_send.subprocess.Popen", return_value=process)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "(['actions', 'body-markup'],)", "")

    mocker.patch("jailbee.dashboard.notify_send.subprocess.run", side_effect=run)
    adapter = NotifySend()
    adapter.show("k", "Title", "<b>literal</b>")
    import threading
    import time

    deadline = time.monotonic() + 2
    while not any(argv[:1] == ["wmctrl"] for argv in calls) and time.monotonic() < deadline:
        adapter.poll()
        threading.Event().wait(0.001)
    adapter.resolve("k")
    adapter.close()
    os.close(write_fd)
    assert "--action=default=Open dashboard" in spawn.call_args.args[0]
    assert spawn.call_args.args[0][-1] == "&lt;b&gt;literal&lt;/b&gt;"
    assert ["wmctrl", "-ia", "0x4d2"] in calls
    assert any(
        argv[-2:] == ["org.freedesktop.Notifications.CloseNotification", "73"] for argv in calls
    )
    process.terminate.assert_called_once()
    process.wait.assert_called_once()
    assert output.closed


def test_remote_settings_cannot_change_host_config(mocker, monkeypatch, tmp_path):
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [], remote=True, transport="ssh")
    session.overlay = session.open_settings_overlay()
    session.setting_toggled("notifications", "enabled")
    assert session.desktop_notifier.settings.enabled
    assert not (tmp_path / "jailbee/global.yaml").exists()
    session.desktop_notifier.close()


def test_overlay_method_osc_variant_and_type_choices_persist(mocker, monkeypatch, tmp_path):
    from jailbee.global_config import load_global_config
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [])
    session.overlay = session.open_settings_overlay()
    for key in ("method:osc", "osc9", "type:waiting", "type:action_succeeded"):
        session.setting_toggled("notifications", key)
    config, _ = load_global_config(tmp_path / "jailbee/global.yaml")
    settings = config.dashboard.notifications
    assert settings.method == "osc" and settings.osc9
    assert "waiting" not in settings.types and "action_succeeded" in settings.types
    assert settings == session.desktop_notifier.settings
    session.desktop_notifier.close()


def test_settings_write_failure_preserves_effective_preferences(mocker):
    from tests.dashboard_pilot import bare_session

    session, _ = bare_session(mocker, [])
    session.overlay = session.open_settings_overlay()
    mocker.patch("jailbee.config_writer.patch_file", side_effect=OSError("read-only"))
    session.setting_toggled("notifications", "enabled")
    assert session.desktop_notifier.settings.enabled
    assert session.overlay.notifications.enabled
    assert session.notice == "could not save notification settings"
    session.desktop_notifier.close()


def test_display_without_bus_uses_osc(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    stream = StringIO()
    notifier = TerminalNotifier(stream=stream)
    notifier.update({"key": notice()})
    assert stream.getvalue().startswith("\x1b]777;notify;")
    notifier.close()


def test_old_notify_send_falls_back_to_informational_delivery(monkeypatch, mocker):
    import os
    import subprocess
    import threading
    import time

    from jailbee.dashboard.notify_send import NotifySend

    read_fd, write_fd = os.pipe()
    output = os.fdopen(read_fd, "r")
    os.set_blocking(read_fd, False)
    process = mocker.Mock(stdout=output)
    process.poll.return_value = 1  # notify-send too old for --action
    mocker.patch("jailbee.dashboard.notify_send.subprocess.Popen", return_value=process)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, 0, "(['actions'],)" if argv[0] == "gdbus" else "84\n", ""
        )

    mocker.patch("jailbee.dashboard.notify_send.subprocess.run", side_effect=run)
    adapter = NotifySend()
    adapter.show("k", "Title", "Body")
    deadline = time.monotonic() + 1
    while not any(argv[0] == "notify-send" for argv in calls) and time.monotonic() < deadline:
        adapter.poll()
        threading.Event().wait(0.001)
    adapter.close()
    os.close(write_fd)
    assert ["notify-send", "--app-name=JailBee", "--print-id", "--", "Title", "Body"] in calls


def notice(**changes):
    values = dict(
        key="waiting:alpha:s1",
        type="waiting",
        container="alpha",
        session="s1",
        title="alpha needs input",
        body="Permission needed",
        created_at=datetime(2026, 11, 28, tzinfo=UTC),
    )
    values.update(changes)
    return UserNotification(**values)


def test_auto_without_display_emits_one_osc777_even_after_reconnect(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    stream = StringIO()
    notifier = TerminalNotifier(stream=stream)
    notifier.update({"key": notice()})
    notifier.update({})  # StateClient clears its cache during reconnection.
    notifier.update({"key": notice()})
    assert stream.getvalue() == "\x1b]777;notify;alpha needs input;Permission needed\x07"
    notifier.close()


def test_session_treats_notices_in_the_first_replay_as_already_seen(mocker):
    from tests.dashboard_pilot import bare_session

    session, _ = bare_session(mocker, [])
    emitted = mocker.patch.object(session.desktop_notifier, "stream", StringIO())
    session.client.publish_notifications({"old": notice(key="old", title="history")})
    session.tick()
    assert emitted.getvalue() == ""
    session.client.publish_notifications(
        {"old": notice(key="old", title="history"), "new": notice(key="new", title="fresh")}
    )
    session.tick()
    assert "fresh" in emitted.getvalue()
    assert "history" not in emitted.getvalue()
    session.desktop_notifier.close()


def test_auto_over_ssh_uses_osc_even_with_a_forwarded_display_and_bus(monkeypatch, mocker):
    run = mocker.patch("jailbee.dashboard.notify_send.subprocess.run")
    for variable in ("SSH_CONNECTION", "SSH_TTY"):
        monkeypatch.delenv("SSH_CONNECTION", raising=False)
        monkeypatch.delenv("SSH_TTY", raising=False)
        monkeypatch.setenv("DISPLAY", "localhost:10.0")
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
        monkeypatch.setenv(variable, "10.0.0.2 50000 10.0.0.1 22")
        stream = StringIO()
        notifier = TerminalNotifier(stream=stream)
        notifier.update({"key": notice()})
        notifier.close()
        assert stream.getvalue() == "\x1b]777;notify;alpha needs input;Permission needed\x07"
    run.assert_not_called()


def test_auto_in_a_jailbee_remote_ssh_session_uses_osc_not_the_host_desktop(monkeypatch, mocker):
    """The asyncssh server sets neither SSH_CONNECTION nor SSH_TTY, and its
    children inherit the user unit's DISPLAY and bus: notify-send would pop
    up on the host's desktop, not at the remote user."""
    import os

    from jailbee.remote_ssh.session import TRANSPORT_SSH, child_environment

    run = mocker.patch("jailbee.dashboard.notify_send.subprocess.run")
    base = {k: v for k, v in os.environ.items() if k not in ("SSH_CONNECTION", "SSH_TTY")} | {
        "DISPLAY": ":0",
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
    }
    for restricted in (True, False):
        env = child_environment(base, transport=TRANSPORT_SSH, restricted=restricted)
        monkeypatch.setattr(os, "environ", env)
        stream = StringIO()
        notifier = TerminalNotifier(stream=stream)
        notifier.update({"key": notice()})
        notifier.close()
        assert stream.getvalue() == "\x1b]777;notify;alpha needs input;Permission needed\x07"
    run.assert_not_called()


BODY = "<b>it's</b> & more"


@pytest.mark.parametrize(
    "capabilities, expected",
    [
        ("(['body', 'body-markup'],)", "&lt;b&gt;it's&lt;/b&gt; &amp; more"),
        ("(['body', 'body-markup', 'actions'],)", "&lt;b&gt;it's&lt;/b&gt; &amp; more"),
        ("(['body'],)", BODY),
        ("(['body', 'actions'],)", BODY),
        (None, BODY),  # GetCapabilities failed: nothing says the body is markup
    ],
)
def test_body_is_escaped_only_for_a_server_that_renders_markup(mocker, capabilities, expected):
    import os
    import subprocess
    import time

    from jailbee.dashboard.notify_send import NotifySend

    read_fd, write_fd = os.pipe()
    process = mocker.Mock(stdout=os.fdopen(read_fd, "r"))
    process.poll.return_value = None
    popen = mocker.patch("jailbee.dashboard.notify_send.subprocess.Popen", return_value=process)
    calls: list[list[str]] = []

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[0] == "gdbus":
            if capabilities is None:
                return subprocess.CompletedProcess(argv, 1, "", "no server")
            return subprocess.CompletedProcess(argv, 0, capabilities, "")
        return subprocess.CompletedProcess(argv, 0, "41\n", "")

    mocker.patch("jailbee.dashboard.notify_send.subprocess.run", side_effect=run)
    adapter = NotifySend()
    adapter.show("k", "Title <x>", BODY)
    deadline = time.monotonic() + 2
    sent: list[list[str]] = []
    while not sent and time.monotonic() < deadline:
        adapter.poll()
        sent = [a for a in calls if a[0] == "notify-send"] + [
            c.args[0] for c in popen.call_args_list
        ]
        time.sleep(0.001)
    os.close(write_fd)
    process.poll.return_value = 0
    adapter.close()
    assert len(sent) == 1
    assert sent[0][-3:] == ["--", "Title <x>", expected]
