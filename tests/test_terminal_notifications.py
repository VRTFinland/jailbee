"""Desktop delivery at the terminal dashboard's notifier/output boundary."""

from datetime import UTC, datetime
from io import StringIO

import pytest

from jailbee.dashboard.desktop_notifications import TerminalNotifier
from jailbee.global_config import TerminalNotificationConfig
from jailbee.state_service.protocol import UserNotification
from tests.load_env import scaled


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


def test_archived_notification_closes_and_is_not_shown(monkeypatch, mocker):
    """#239: an archived question stays pending but is no longer attention."""
    import subprocess

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    run = mocker.patch(
        "jailbee.dashboard.notify_send.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, "42\n", ""),
    )
    notifier = TerminalNotifier(settings=TerminalNotificationConfig(method="dbus"))
    notifier.update({"key": notice()})
    notifier.update({"key": notice(archived=True)})
    notifier.close()
    assert any(
        call.args[0][-2:] == ["org.freedesktop.Notifications.CloseNotification", "42"]
        for call in run.call_args_list
    )
    # Archived by another device before this terminal saw it: never shown.
    stream = StringIO()
    osc = TerminalNotifier(settings=TerminalNotificationConfig(method="osc"), stream=stream)
    osc.update({"other": notice(key="other", archived=True)})
    osc.close()
    assert stream.getvalue() == ""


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
        threading.Event().wait(scaled(0.001))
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


@pytest.mark.parametrize("remote_enabled", [False, True])
@pytest.mark.parametrize("local_enabled", [False, True])
def test_local_delivery_ignores_remote_switch(monkeypatch, remote_enabled, local_enabled):
    for key in ("SSH_CONNECTION", "SSH_TTY", "JAILBEE_REMOTE_SESSION"):
        monkeypatch.delenv(key, raising=False)
    stream = StringIO()
    notifier = TerminalNotifier(
        settings=TerminalNotificationConfig(
            enabled=local_enabled, remote={"enabled": remote_enabled}, method="osc"
        ),
        stream=stream,
    )
    notifier.update({"key": notice()})
    notifier.close()
    assert stream.getvalue() == (
        "\x1b]777;notify;alpha needs input;Permission needed\x07" if local_enabled else ""
    )


@pytest.mark.parametrize("entry", ["settings", "hotkey", "menu"])
def test_remote_notification_toggle_persists_only_its_switch(mocker, monkeypatch, tmp_path, entry):
    from jailbee.global_config import load_global_config
    from tests.dashboard_pilot import drive

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "jailbee/global.yaml"
    path.parent.mkdir()
    path.write_text("dashboard:\n  notifications:\n    enabled: false\n    types: [questions]\n")
    if entry == "settings":
        steps = ["f2", "tab", "tab", "tab", "down", "space"]
    elif entry == "hotkey":
        steps = ["f8"]
    else:
        steps = ["f10", "f8"]
    run = drive(mocker, steps, [], remote=True, transport="ssh", screens=True)
    config, _ = load_global_config(path)
    assert config.dashboard.notifications.remote.enabled
    assert not config.dashboard.notifications.enabled
    assert config.dashboard.notifications.types == ["questions"]
    assert run.app.session.desktop_notifier.enabled
    from tests.dashboard_pilot import bare_session

    mocker.stopall()  # The pilot supplies default startup config; reconnect reads the saved file.
    reconnected, _ = bare_session(mocker, [], remote=True, transport="ssh")
    assert reconnected.desktop_notifier.enabled
    assert reconnected.desktop_notifier.settings.types == ["questions"]
    reconnected.desktop_notifier.close()
    if entry == "menu":
        assert "Desktop notifications: off" in run.screens[1]
    run.app.session.close_overlay()
    run.app.session.handle_key("global-menu")
    assert (
        "Desktop notifications: on",
        "global-toggle-notifications",
    ) in run.app.session.overlay.actions
    run.app.session.menu_chosen("global-toggle-notifications", None, 3)
    config, _ = load_global_config(path)
    assert not config.dashboard.notifications.remote.enabled
    assert not run.app.session.desktop_notifier.enabled


def test_local_hotkey_changes_only_local_switch_and_help_lists_it(mocker, monkeypatch, tmp_path):
    from jailbee.global_config import load_global_config
    from tests.dashboard_pilot import drive

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    run = drive(mocker, ["f8", "h"], [], screens=True, size=(160, 100))
    config, _ = load_global_config(tmp_path / "jailbee/global.yaml")
    assert not config.dashboard.notifications.enabled
    assert not config.dashboard.notifications.remote.enabled
    assert "F8" in run.screens[2]
    assert "desktop notifications on/off (local or remote SSH)" in run.screens[2]


@pytest.mark.parametrize("remote", [False, True])
def test_notification_hotkey_reports_new_state_and_location(mocker, monkeypatch, tmp_path, remote):
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [], remote=remote, transport="ssh" if remote else "none")
    location = "remote SSH" if remote else "local"
    first_state = "on" if remote else "off"
    second_state = "off" if remote else "on"
    session.handle_key("toggle-notifications")
    assert session.notice == f"Desktop notifications ({location}): {first_state}"
    session.handle_key("toggle-notifications")
    assert session.notice == f"Desktop notifications ({location}): {second_state}"
    session.desktop_notifier.close()


def test_remote_toggle_write_failure_preserves_effective_switch(mocker, monkeypatch, tmp_path):
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [], remote=True, transport="ssh")
    mocker.patch("jailbee.config_writer.patch_file", side_effect=OSError("read-only"))
    session.handle_key("toggle-notifications")
    assert not session.desktop_notifier.enabled
    assert session.notice == "could not save notification settings"
    assert session.overlay is None
    session.desktop_notifier.close()


@pytest.mark.parametrize("key", ["enabled", "osc9", "method:off", "type:waiting"])
def test_remote_notification_exception_refuses_every_other_preference(
    mocker, monkeypatch, tmp_path, key
):
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [], remote=True, transport="ssh")
    session.overlay = session.open_settings_overlay()
    original = session.desktop_notifier.settings
    session.setting_toggled("notifications", "remote.enabled")
    path = tmp_path / "jailbee/global.yaml"
    saved = path.read_text()
    session.setting_toggled("notifications", key)
    assert path.read_text() == saved
    assert (
        session.desktop_notifier.settings.model_copy(update={"remote": original.remote}) == original
    )
    assert session.notice == "Config editing is not available over remote SSH"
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
        threading.Event().wait(scaled(0.001))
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


@pytest.mark.parametrize("marker", ["JAILBEE_REMOTE_SESSION", "JAILBEE_REMOTE_TRANSPORT"])
def test_remote_notifications_are_off_by_default(monkeypatch, mocker, marker):
    monkeypatch.setenv(marker, "1")
    run = mocker.patch("jailbee.dashboard.notify_send.subprocess.run")
    stream = StringIO()
    notifier = TerminalNotifier(stream=stream)
    notifier.update({"key": notice()})
    notifier.close()
    assert stream.getvalue() == ""
    run.assert_not_called()


def test_auto_over_ssh_uses_osc_even_with_a_forwarded_display_and_bus(monkeypatch, mocker):
    run = mocker.patch("jailbee.dashboard.notify_send.subprocess.run")
    for variable in ("SSH_CONNECTION", "SSH_TTY"):
        monkeypatch.delenv("SSH_CONNECTION", raising=False)
        monkeypatch.delenv("SSH_TTY", raising=False)
        monkeypatch.setenv("DISPLAY", "localhost:10.0")
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
        monkeypatch.setenv(variable, "10.0.0.2 50000 10.0.0.1 22")
        stream = StringIO()
        notifier = TerminalNotifier(
            settings=TerminalNotificationConfig(enabled=True, remote={"enabled": False}),
            stream=stream,
        )
        notifier.update({"key": notice()})
        notifier.close()
        assert stream.getvalue() == "\x1b]777;notify;alpha needs input;Permission needed\x07"
    run.assert_not_called()


@pytest.mark.parametrize("marker", ["SSH_TTY", "SSH_CONNECTION"])
def test_plain_ssh_keeps_host_notification_settings_editable(mocker, monkeypatch, tmp_path, marker):
    from jailbee.global_config import load_global_config
    from tests.dashboard_pilot import bare_session

    monkeypatch.setenv(marker, "ordinary-ssh")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session, _ = bare_session(mocker, [], remote=False, transport="none")
    session.overlay = session.open_settings_overlay()
    session.setting_toggled("notifications", "method:osc")
    config, _ = load_global_config(tmp_path / "jailbee/global.yaml")
    assert config.dashboard.notifications.method == "osc"
    assert not session.desktop_notifier.remote
    session.desktop_notifier.close()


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
        notifier = TerminalNotifier(
            settings=TerminalNotificationConfig(enabled=False, remote={"enabled": True}),
            stream=stream,
        )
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
