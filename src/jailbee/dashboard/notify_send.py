"""Optional desktop tools, isolated from the terminal frontend.

All calls are bounded and run on one worker, never on Textual's event loop.
Actions are best effort: older notify-send/servers remain informational.
"""

from __future__ import annotations

import os
import subprocess
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from html import escape


@dataclass
class _Delivery:
    id: str | None = None
    process: subprocess.Popen[str] | None = None
    output: str = ""
    title: str = ""
    body: str = ""


class NotifySend:
    def __init__(self) -> None:
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jailbee-notify")
        self._pending: dict[str, Future[_Delivery]] = {}
        self._live: dict[str, _Delivery] = {}
        self._resolved: set[str] = set()
        self._actions: bool | None = None
        self._markup = False

    def _call(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=2)

    def _send(self, title: str, body: str) -> _Delivery:
        try:
            if self._actions is None:
                try:
                    result = self._call(
                        [
                            "gdbus",
                            "call",
                            "--session",
                            "--dest",
                            "org.freedesktop.Notifications",
                            "--object-path",
                            "/org/freedesktop/Notifications",
                            "--method",
                            "org.freedesktop.Notifications.GetCapabilities",
                        ]
                    )
                    self._actions = result.returncode == 0 and "'actions'" in result.stdout
                    # Only a server that renders body markup needs the body
                    # escaped; any other shows entities literally.
                    self._markup = result.returncode == 0 and "'body-markup'" in result.stdout
                except (OSError, subprocess.SubprocessError):
                    self._actions = False
            argv = ["notify-send", "--app-name=JailBee", "--print-id"]
            shown = escape(body, quote=False) if self._markup else body
            if self._actions:
                argv += ["--action=default=Open dashboard", "--wait"]
                process = subprocess.Popen(
                    [*argv, "--", title, shown],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                assert process.stdout is not None
                os.set_blocking(process.stdout.fileno(), False)
                return _Delivery(process=process, title=title, body=body)
            result = self._call([*argv, "--", title, shown])
            identity = result.stdout.strip()
            return _Delivery(
                id=identity if result.returncode == 0 and identity.isdecimal() else None
            )
        except (OSError, subprocess.SubprocessError):
            self._actions = False
            return _Delivery()

    def show(self, key: str, title: str, body: str) -> None:
        self._pending[key] = self._worker.submit(self._send, title, body)

    def _close_id(self, identity: str) -> None:
        try:
            self._call(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.Notifications",
                    "--object-path",
                    "/org/freedesktop/Notifications",
                    "--method",
                    "org.freedesktop.Notifications.CloseNotification",
                    identity,
                ]
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def _focus(self) -> None:
        identity = os.environ.get("WINDOWID", "")
        if not identity or not identity.isdecimal():
            return
        try:
            self._call(["wmctrl", "-ia", hex(int(identity))])
        except (OSError, subprocess.SubprocessError):
            pass

    def poll(self) -> None:
        for key, future in list(self._pending.items()):
            if future.done():
                self._live[key] = future.result()
                del self._pending[key]
        for key, delivery in list(self._live.items()):
            process = delivery.process
            if process is not None:
                assert process.stdout is not None
                # os.read avoids TextIOWrapper's nonblocking partial-read behaviour.
                try:
                    chunk = os.read(process.stdout.fileno(), 4096).decode("utf-8", errors="replace")
                except BlockingIOError:
                    chunk = ""
                delivery.output += chunk
                lines = delivery.output.splitlines()
                if lines and lines[0].isdecimal():
                    delivery.id = lines[0]
                if "default" in lines[1:]:
                    self._worker.submit(self._focus)
                    delivery.output = ""
                status = process.poll()
                if status is not None:
                    process.stdout.close()
                    delivery.process = None
                    if status != 0 and delivery.id is None:
                        self._actions = False
                        self.show(key, delivery.title, delivery.body)
                        del self._live[key]
                        continue
            if key in self._resolved:
                if delivery.id is None and delivery.process is not None:
                    continue  # notify-send may not have printed its ID on this frame yet.
                if delivery.id is not None:
                    self._worker.submit(self._close_id, delivery.id)
                self._stop(delivery)
                del self._live[key]

    @staticmethod
    def _stop(delivery: _Delivery) -> None:
        process = delivery.process
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=0.2)
            if process.stdout is not None:
                process.stdout.close()

    def resolve(self, key: str) -> None:
        self._resolved.add(key)
        self.poll()

    def close(self) -> None:
        self._worker.shutdown(wait=True)
        for key, future in self._pending.items():
            if not future.cancelled():
                self._live[key] = future.result()
        self._pending.clear()
        for delivery in self._live.values():
            if delivery.id is not None:
                self._close_id(delivery.id)
            self._stop(delivery)
        self._live.clear()
