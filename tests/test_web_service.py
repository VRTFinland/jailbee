"""The web dashboard's systemd user unit and its version-change exit (#109 ticket 14)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from typer.testing import CliRunner

from jailbee.cli import app
from jailbee.config.models_remote import RemoteConfig, RemoteWebConfig
from jailbee.global_config import GlobalConfig


@pytest.fixture
def web_home(private_home: Path) -> Path:
    return private_home


def _probe(mocker: MockerFixture, *, enabled: bool, active: bool) -> None:
    def run(cmd: list[str], **_kw: object) -> object:
        ok = {"is-enabled": enabled, "is-active": active}.get(cmd[2], True)
        return mocker.Mock(returncode=0 if ok else 1, stdout="", stderr="")

    mocker.patch("subprocess.run", side_effect=run)


def test_enable_writes_the_unit_and_starts_it_without_the_web_extra(
    web_home: Path, mocker: MockerFixture
) -> None:
    from jailbee.web.service import WEB_SERVICE, enable

    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    run = mocker.patch("subprocess.run")

    enable()

    unit = web_home / ".config" / "systemd" / "user" / WEB_SERVICE
    assert "ExecStart=/usr/local/bin/jailbee remote web serve" in unit.read_text()
    assert "Restart=on-failure" in unit.read_text()
    # The server alone gets systemd's SIGTERM: it ends container writes after their
    # grace period, and lets a paste into an agent finish.
    assert "KillMode=process" in unit.read_text()
    assert [c.args[0] for c in run.call_args_list] == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", WEB_SERVICE],
    ]


def test_enable_a_second_time_does_not_reload_an_unchanged_unit(
    web_home: Path, mocker: MockerFixture
) -> None:
    from jailbee.web.service import WEB_SERVICE, enable

    _ = web_home
    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    enable_run = mocker.patch("subprocess.run")
    enable()
    enable_run.reset_mock()

    enable()

    assert [c.args[0] for c in enable_run.call_args_list] == [
        ["systemctl", "--user", "enable", "--now", WEB_SERVICE]
    ]


def test_enable_records_the_login_path_so_actions_find_the_users_tools(
    web_home: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A systemd user manager starts services with a minimal PATH: without the
    enabling shell's PATH, a browser-started `jb pr push` finds no `gh` in
    ~/.local/bin. Values are escaped for systemd's quoting and % specifiers."""
    from jailbee.web.service import WEB_SERVICE, enable

    monkeypatch.setenv("PATH", '/home/u/.local/bin:/opt/my tools/bin:/x%y:/q"z:/b\\s')
    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    mocker.patch("subprocess.run")

    enable()

    unit = (web_home / ".config" / "systemd" / "user" / WEB_SERVICE).read_text()
    lines = [line for line in unit.splitlines() if line.startswith("Environment=")]
    assert lines == ['Environment="PATH=/home/u/.local/bin:/opt/my tools/bin:/x%%y:/q\\"z:/b\\\\s"']
    service = unit.index("[Service]")
    assert unit.index(lines[0]) > service


def test_enable_restarts_a_running_unit_whose_file_changed(
    web_home: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-running enable (e.g. after an upgrade, or with a new PATH) must reach a
    server that is already running; `enable --now` alone leaves it as it was."""
    from jailbee.web.service import WEB_SERVICE, enable

    _ = web_home
    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    monkeypatch.setenv("PATH", "/old/bin")
    mocker.patch("subprocess.run")
    enable()
    monkeypatch.setenv("PATH", "/new/bin")
    run = mocker.patch("subprocess.run", return_value=mocker.Mock(returncode=0))

    enable()

    assert [c.args[0] for c in run.call_args_list] == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "is-active", "--quiet", WEB_SERVICE],
        ["systemctl", "--user", "enable", "--now", WEB_SERVICE],
        ["systemctl", "--user", "try-restart", WEB_SERVICE],
    ]


def test_enable_does_not_restart_a_stopped_unit_that_enable_just_started(
    web_home: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stopped server is started by `enable --now` on the new unit already;
    restarting it straight after would bounce a server that just came up."""
    from jailbee.web.service import WEB_SERVICE, enable

    _ = web_home
    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    monkeypatch.setenv("PATH", "/old/bin")
    mocker.patch("subprocess.run")
    enable()
    monkeypatch.setenv("PATH", "/new/bin")
    run = mocker.patch("subprocess.run", return_value=mocker.Mock(returncode=3))

    enable()

    assert [c.args[0] for c in run.call_args_list] == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "is-active", "--quiet", WEB_SERVICE],
        ["systemctl", "--user", "enable", "--now", WEB_SERVICE],
    ]


@pytest.mark.parametrize("newline", ["\n", "\r"])
def test_enable_rejects_a_path_with_a_newline(
    web_home: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, newline: str
) -> None:
    """A newline would end the unit's Environment= line and inject a directive."""
    from jailbee.web.service import WEB_SERVICE, enable

    monkeypatch.setenv("PATH", f"/usr/bin{newline}ExecStartPre=/bin/evil")
    mocker.patch("shutil.which", return_value="/usr/local/bin/jailbee")
    run = mocker.patch("subprocess.run")

    with pytest.raises(RuntimeError, match="newline"):
        enable()

    run.assert_not_called()
    assert not (web_home / ".config" / "systemd" / "user" / WEB_SERVICE).exists()


def test_enable_without_jailbee_on_path_is_an_error(web_home: Path, mocker: MockerFixture) -> None:
    from jailbee.web.service import enable

    _ = web_home
    mocker.patch("shutil.which", return_value=None)
    run = mocker.patch("subprocess.run")

    with pytest.raises(RuntimeError, match="not on PATH"):
        enable()

    run.assert_not_called()


def test_disable_stops_the_unit(mocker: MockerFixture) -> None:
    from jailbee.web.service import WEB_SERVICE, disable

    run = mocker.patch("subprocess.run")

    disable()

    run.assert_called_once_with(
        ["systemctl", "--user", "disable", "--now", WEB_SERVICE], check=True
    )


def test_status_reports_a_missing_unit_as_warnings(web_home: Path, mocker: MockerFixture) -> None:
    from jailbee.web.service import status

    _ = web_home
    _probe(mocker, enabled=False, active=False)
    mocker.patch(
        "jailbee.web.service.load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(web=RemoteWebConfig(port=9001))), []),
    )

    result = status()

    assert (result.installed, result.enabled, result.active) == (False, False, False)
    assert (result.listen, result.port) == ("127.0.0.1", 9001)
    messages = " ".join(p.message for p in result.problems)
    assert "not installed" in messages
    assert "not enabled" in messages
    assert "not active" in messages


def test_status_of_a_running_unit_has_no_problems(web_home: Path, mocker: MockerFixture) -> None:
    from jailbee.systemd import systemd_user_dir
    from jailbee.web.service import WEB_SERVICE, status

    _ = web_home
    unit_dir = systemd_user_dir()
    unit_dir.mkdir(parents=True)
    (unit_dir / WEB_SERVICE).write_text("[Unit]\n")
    _probe(mocker, enabled=True, active=True)
    mocker.patch(
        "jailbee.web.service.load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(web=RemoteWebConfig())), []),
    )

    result = status()

    assert result.installed and result.enabled and result.active
    assert result.problems == ()


def test_status_advises_on_notifications_for_a_remote_listener_without_a_problem(
    web_home: Path, mocker: MockerFixture
) -> None:
    from jailbee.systemd import systemd_user_dir
    from jailbee.web.service import WEB_SERVICE, status

    systemd_user_dir().mkdir(parents=True)
    (systemd_user_dir() / WEB_SERVICE).write_text("[Unit]\n")
    _probe(mocker, enabled=True, active=True)
    mocker.patch(
        "jailbee.web.service.load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(web=RemoteWebConfig(listen="0.0.0.0"))), []),
    )
    result = status()
    # A reverse proxy may well terminate HTTPS in front of it: not a failure.
    assert result.problems == ()
    advice = " ".join(result.notes)
    assert "Browser notifications need HTTPS or localhost" in advice
    assert "HTTPS reverse proxy" in advice


def test_status_gives_no_notification_advice_for_a_loopback_listener(
    web_home: Path, mocker: MockerFixture
) -> None:
    from jailbee.web.service import status

    _probe(mocker, enabled=True, active=True)
    assert status().notes == ()


def test_cli_enable_disable_report_failures_as_exit_1(mocker: MockerFixture) -> None:
    import subprocess

    mocker.patch(
        "jailbee.web.service.enable",
        side_effect=subprocess.CalledProcessError(1, ["systemctl"]),
    )
    result = CliRunner().invoke(app, ["remote", "web", "enable"])
    assert result.exit_code == 1

    disable = mocker.patch("jailbee.web.service.disable")
    result = CliRunner().invoke(app, ["remote", "web", "disable"])
    assert result.exit_code == 0
    disable.assert_called_once_with()


def test_cli_status_prints_stable_lines_and_the_linger_tip(mocker: MockerFixture) -> None:
    from jailbee.web.service import Problem, WebServiceStatus

    mocker.patch(
        "jailbee.web.service.status",
        return_value=WebServiceStatus(
            unit_path=Path("/x/jailbee-web.service"),
            installed=True,
            enabled=True,
            active=False,
            listen="127.0.0.1",
            port=8910,
            problems=(Problem("The web service is not active."),),
            notes=("Browser notifications need HTTPS or localhost.",),
        ),
    )
    tip = mocker.patch("jailbee.setup_command.linger_tip")

    result = CliRunner().invoke(app, ["remote", "web", "status"])

    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        "installed: yes",
        "enabled: yes",
        "active: no",
        "listen: 127.0.0.1:8910",
        "problem: The web service is not active.",
        "note: Browser notifications need HTTPS or localhost.",
    ]
    tip.assert_called_once_with()


# --- version watch -------------------------------------------------------


def test_watch_returns_the_new_version_and_stops_the_server() -> None:
    from jailbee.web.update_watch import watch_for_update

    versions = iter(["1.0", "1.0", "1.1"])
    stopped: list[str] = []

    replaced = watch_for_update(
        "1.0",
        stopped.append,
        installed=lambda: next(versions),
        wait=lambda _s: False,
        interval=30,
    )

    assert replaced == "1.1"
    assert stopped == ["1.1"]


def test_watch_treats_unknown_version_as_no_change_and_ends_when_told_to_stop() -> None:
    from jailbee.web.update_watch import watch_for_update

    waits = iter([False, False, True])
    stopped: list[str] = []

    replaced = watch_for_update(
        "1.0",
        stopped.append,
        installed=lambda: None,
        wait=lambda _s: next(waits),
        interval=30,
    )

    assert replaced is None
    assert stopped == []


def test_serve_exits_with_the_update_error_when_the_installed_version_changes(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    pytest.importorskip("fastapi")
    import uvicorn

    from jailbee.web import server
    from jailbee.web.errors import ServiceUpdatedError

    (tmp_path / "index.html").write_text("<!doctype html>")
    finished = threading.Event()

    def fake_run(self: uvicorn.Server, *_a: object, **_k: object) -> None:
        deadline = time.monotonic() + 5
        while not self.should_exit and time.monotonic() < deadline:
            time.sleep(0.005)
        finished.set()

    mocker.patch.object(uvicorn.Server, "run", autospec=True, side_effect=fake_run)
    echoed: list[str] = []

    with pytest.raises(ServiceUpdatedError) as caught:
        server.serve(
            RemoteWebConfig(),
            echo=echoed.append,
            static_dir=tmp_path,
            installed_version=lambda: "99.0",
            poll_interval=0.01,
        )

    assert finished.is_set()
    assert caught.value.installed == "99.0"
