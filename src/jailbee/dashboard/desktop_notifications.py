"""Terminal delivery of service-produced user notifications (not the action queue)."""

from __future__ import annotations

import os
import sys
import unicodedata
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, TextIO

from jailbee.dashboard.notify_send import NotifySend
from jailbee.global_config import TerminalNotificationConfig

if TYPE_CHECKING:
    from jailbee.state_service.protocol import UserNotification


def osc_text(text: str) -> str:
    """Remove OSC delimiters and all Unicode control/format characters."""
    return " ".join(
        "".join(
            " " if unicodedata.category(char).startswith("C") or char in ";\\" else char
            for char in text
        ).split()
    )


def remote_terminal() -> bool:
    """Use JailBee's remote switch only inside a JailBee remote session."""
    from jailbee.remote_ssh.session import is_remote_session

    return is_remote_session()


def _local_desktop() -> bool:
    """A local display and session bus. Over SSH a forwarded display or an
    inherited bus address would notify the remote host, not the user. A
    JailBee remote session (its SSH server sets neither SSH variable, and its
    children inherit the user unit's display and bus) is remote likewise."""
    if remote_terminal() or os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    return bool(
        (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        and os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    )


class TerminalNotifier:
    """Keep delivery identities across transient empty reconnect snapshots."""

    def __init__(
        self,
        *,
        settings: TerminalNotificationConfig | None = None,
        stream: TextIO | None = None,
        remote: bool = False,
    ) -> None:
        self.settings = settings or TerminalNotificationConfig()
        self.remote = remote or remote_terminal()
        self.stream = stream if stream is not None else sys.stdout
        self.emit: Callable[[str], None] = self._write
        self._seen: set[str] = set()
        self._dbus: NotifySend | None = None

    @property
    def enabled(self) -> bool:
        """The switch for this terminal, independent of the other location."""
        return self.settings.remote.enabled if self.remote else self.settings.enabled

    def prime(self, entries: Mapping[str, UserNotification]) -> None:
        """Mark ``entries`` (history present at launch) as seen without showing them."""
        self._seen.update(entries)

    def update(self, entries: Mapping[str, UserNotification]) -> None:
        if self._dbus is not None:
            self._dbus.poll()
        for entry in entries.values():
            if entry.resolved or entry.archived:
                # An archived notice (#239) is still pending but no longer attention.
                self._seen.add(entry.key)
                if self._dbus is not None:
                    self._dbus.resolve(entry.key)
                continue
            if entry.key in self._seen:
                continue
            self._seen.add(entry.key)
            if (
                not self.enabled
                or self.settings.method == "off"
                or entry.type not in self.settings.types
            ):
                continue
            method = self.settings.method
            if method == "auto":
                method = "dbus" if not self.remote and _local_desktop() else "osc"
            if method == "dbus":
                if self._dbus is None:
                    self._dbus = NotifySend()
                self._dbus.show(entry.key, entry.title, entry.body or "")
                continue
            title = osc_text(entry.title)
            body = osc_text(entry.body or "")
            sequence = (
                f"\x1b]9;{title}{': ' + body if body else ''}\x07"
                if self.settings.osc9
                else f"\x1b]777;notify;{title};{body}\x07"
            )
            try:
                self.emit(sequence)
            except OSError:
                pass  # A disconnected terminal must not take down the dashboard.

    def _write(self, sequence: str) -> None:
        self.stream.write(sequence)
        self.stream.flush()

    def close(self) -> None:
        """Release delivery resources."""
        if self._dbus is not None:
            self._dbus.close()
