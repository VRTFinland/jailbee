"""Install and inspect the web dashboard's systemd user service.

Never imports FastAPI: `enable` and `status` work without the web dependencies
(the unit's `serve` then reports the missing extra itself).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from jailbee.config import ConfigError
from jailbee.config.models_remote import RemoteWebConfig
from jailbee.global_config import default_global_config_path, load_global_config
from jailbee.systemd import systemd_user_dir, write_if_changed

WEB_SERVICE = "jailbee-web.service"


@dataclass(frozen=True)
class Problem:
    message: str


@dataclass(frozen=True)
class WebServiceStatus:
    unit_path: Path
    installed: bool
    enabled: bool
    active: bool
    listen: str
    port: int
    problems: tuple[Problem, ...]
    notes: tuple[str, ...] = ()
    """Conditional advice, never a failure."""


def enable() -> None:
    """Install, enable, and start the web user service.

    The unit records the enabling shell's ``PATH``: a systemd user manager
    starts services with a minimal one, and the server hands its environment
    to every browser-started action (`jailbee.web.actions.host_environment`),
    which needs the user's tools (``gh`` in ``~/.local/bin``, credential
    helpers). A changed unit restarts a running server so the change applies.
    """
    jailbee_bin = shutil.which("jailbee")
    if jailbee_bin is None:
        raise RuntimeError("jailbee is not on PATH")
    path = os.environ.get("PATH", os.defpath)
    if "\n" in path or "\r" in path:
        # It would end the unit's Environment= line and start a new directive.
        raise RuntimeError("PATH contains a newline; it cannot be recorded in the unit")
    units_dir = systemd_user_dir()
    units_dir.mkdir(parents=True, exist_ok=True)
    template = (files("jailbee.templates.systemd") / WEB_SERVICE).read_text()
    rendered = template.replace("{jailbee_bin}", shlex.quote(jailbee_bin)).replace(
        "{path_env}", _systemd_quoted(f"PATH={path}")
    )
    unit = units_dir / WEB_SERVICE
    existed = unit.is_file()
    changed = write_if_changed(unit, rendered)
    was_running = False
    if changed:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        if existed:
            was_running = (
                subprocess.run(
                    ["systemctl", "--user", "is-active", "--quiet", WEB_SERVICE], check=False
                ).returncode
                == 0
            )
    subprocess.run(["systemctl", "--user", "enable", "--now", WEB_SERVICE], check=True)
    if was_running:
        # `enable --now` leaves a running server on its old unit and environment;
        # a stopped one it has just started on the new unit.
        subprocess.run(["systemctl", "--user", "try-restart", WEB_SERVICE], check=True)


def _systemd_quoted(assignment: str) -> str:
    """``assignment`` as one double-quoted systemd ``Environment=`` word.

    Escapes backslashes and quotes, and doubles ``%`` so no specifier expands.
    """
    escaped = assignment.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def disable() -> None:
    """Disable and stop the web user service."""
    subprocess.run(["systemctl", "--user", "disable", "--now", WEB_SERVICE], check=True)


def _probe(action: str) -> tuple[bool, str | None]:
    try:
        result = subprocess.run(
            ["systemctl", "--user", action, WEB_SERVICE],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return False, f"Could not query whether the web service is {action}: {exc}"
    return result.returncode == 0, None


def status() -> WebServiceStatus:
    """Inspect the unit and the configured address without starting anything."""
    problems: list[Problem] = []
    unit_path = systemd_user_dir() / WEB_SERVICE
    installed = unit_path.is_file()
    if not installed:
        problems.append(Problem("The web service unit is not installed."))
    enabled, enabled_problem = _probe("is-enabled")
    active, active_problem = _probe("is-active")
    problems.extend(Problem(m) for m in (enabled_problem, active_problem) if m is not None)
    if not enabled:
        problems.append(Problem("The web service is not enabled."))
    if not active:
        problems.append(Problem("The web service is not active."))
    try:
        web = load_global_config(default_global_config_path())[0].remote.web
    except (ConfigError, OSError) as exc:
        problems.append(Problem(f"Global config is invalid: {exc}"))
        web = RemoteWebConfig()
    from ipaddress import ip_address

    try:
        loopback = ip_address(web.listen).is_loopback
    except ValueError:
        loopback = web.listen.rstrip(".").lower() == "localhost"
    notes: list[str] = []
    if not loopback:
        # Advice, not a problem: an HTTPS reverse proxy in front is the usual setup.
        notes.append(
            "Browser notifications need HTTPS or localhost. If browsers reach this "
            f"{web.listen} listener over plain HTTP, put it behind an HTTPS reverse proxy: "
            "https://jailbee.gisgro.io/docs/web-dashboard/#behind-a-reverse-proxy"
        )
    return WebServiceStatus(
        unit_path=unit_path,
        installed=installed,
        enabled=enabled,
        active=active,
        listen=web.listen,
        port=web.port,
        problems=tuple(problems),
        notes=tuple(notes),
    )
