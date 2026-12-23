"""Run a dashboard app on a real socket, as `jailbee remote web serve` does."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from http.client import HTTPConnection
from typing import Any

import uvicorn

from jailbee.web.server import DashboardServer
from tests.load_env import scaled


@dataclass
class Running:
    server: DashboardServer
    thread: threading.Thread
    port: int

    def connect(self) -> HTTPConnection:
        return HTTPConnection("127.0.0.1", self.port, timeout=scaled(20))

    def log_in(self, pin: str) -> dict[str, str]:
        connection = self.connect()
        body = json.dumps({"method": "pin", "pin": pin, "device_name": "reader"})
        connection.request("POST", "/api/auth", body, {"Content-Type": "application/json"})
        token = json.loads(connection.getresponse().read())["token"]
        connection.close()
        return {"Authorization": f"Bearer {token}"}

    def stop(self) -> None:
        self.server.should_exit = True

    def stopped(self, seconds: float) -> bool:
        self.thread.join(scaled(seconds))
        return not self.thread.is_alive()


@contextlib.contextmanager
def running(app: Any) -> Iterator[Running]:
    server = DashboardServer(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="info"), app.state.web.transfers
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + scaled(20)
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
        time.sleep(0.01)
    served = Running(server, thread, server.servers[0].sockets[0].getsockname()[1])
    yield served
    served.stop()
    assert served.stopped(20), "server did not stop"
