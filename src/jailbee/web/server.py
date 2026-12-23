"""Run the web dashboard in the foreground: real dependencies, uvicorn, the PIN on stdout."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import threading
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

import uvicorn

from jailbee import __version__
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.remote_ssh.running import installed_version as _installed_version
from jailbee.web import assets, auth_admin, open_link
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder, RotationReason
from jailbee.web.downloads import RedactTickets, Transfers
from jailbee.web.errors import (
    FrontendNotBuiltError,
    ServiceUpdatedError,
    UnauthenticatedBindError,
)
from jailbee.web.state import state_client_source
from jailbee.web.update_watch import watch_for_update

if TYPE_CHECKING:
    import socket
    from pathlib import Path

    from jailbee.config.models_remote import RemoteWebConfig

Echo = Callable[[str], None]


def server_url(listen: str, port: int) -> str:
    host = f"[{listen}]" if ipaddress.ip_address(listen).version == 6 else listen
    return f"http://{host}:{port}/"


UNREAD_POLL_SECONDS = 2.0
SHUTDOWN_SECONDS = 60
"""When a stopping server gives up on requests that still have not ended."""


class DashboardServer(uvicorn.Server):
    """Bounds what a client or a large transfer can make the server wait for."""

    def __init__(self, config: uvicorn.Config, transfers: Transfers) -> None:
        if config.timeout_graceful_shutdown is None:
            config.timeout_graceful_shutdown = SHUTDOWN_SECONDS
        super().__init__(config)
        self._transfers = transfers
        self._stopping = False
        self._unread: asyncio.Task[None] | None = None

    async def main_loop(self) -> None:
        self._unread = asyncio.create_task(self._drop_unread())
        await super().main_loop()

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        self._stopping = True
        self._transfers.close()
        try:
            await super().shutdown(sockets)
        finally:
            if self._unread is not None:  # None if it was told to stop while it started.
                self._unread.cancel()
            # Nothing is left to stop, unless a second Ctrl-C skipped the waiting.
            self._transfers.writes.stop()

    async def _drop_unread(self) -> None:
        """Abort closing connections whose client takes none of what is left to send.

        A paused download that was given up is the usual one. Closing it would
        otherwise wait until the client reads again, and a shutdown with it.
        """
        clock = asyncio.get_running_loop().time
        unread: dict[object, tuple[int, float]] = {}
        while True:
            now, before, unread = clock(), unread, {}
            patience = (
                UNREAD_POLL_SECONDS if self._stopping else self._transfers.client_stall_seconds
            )
            for connection in list(self.server_state.connections):
                transport = connection.transport
                if transport is None:
                    continue
                size = transport.get_write_buffer_size()
                last = before.get(connection)
                since = last[1] if last is not None and last[0] == size else now
                if transport.is_closing() and now - since >= patience:
                    transport.abort()
                else:
                    unread[connection] = size, since
            await asyncio.sleep(min(UNREAD_POLL_SECONDS, patience))


@contextlib.contextmanager
def redacted_access_log() -> Iterator[None]:
    logger = logging.getLogger("uvicorn.access")
    redact = RedactTickets()
    logger.addFilter(redact)
    try:
        yield
    finally:
        logger.removeFilter(redact)


VERSION_POLL_SECONDS = 30.0


def login_off_warning(config: RemoteWebConfig) -> str:
    """What anyone reaching the port may do while `remote.web.auth.enabled` is false."""
    rights = []
    if config.commands.mode != "disabled":
        rights.append(f"run commands ({config.commands.mode})")
    if config.agent_chat_enabled():
        rights.append("message agents")
    if config.orchestration != "off":
        rights.append("orchestrate children")
    if rights:
        doing = (
            "can read every transcript and "
            + (", ".join(rights[:-1]) + " and " if len(rights) > 1 else "")
            + rights[-1]
            + " (set explicitly in remote.web)."
        )
    else:
        doing = (
            "can read every transcript. Commands, agent chat and orchestration are off "
            "unless set explicitly in remote.web."
        )
    return (
        "WARNING: login is off (remote.web.auth.enabled: false). Anyone who can reach "
        f"port {config.port} {doing} A reverse proxy or SSH tunnel to the port bypasses auth."
    )


def serve(
    config: RemoteWebConfig,
    *,
    echo: Echo,
    static_dir: Path | None = None,
    installed_version: Callable[[], str | None] = _installed_version,
    poll_interval: float = VERSION_POLL_SECONDS,
) -> None:
    """Serve until interrupted, or until JailBee is upgraded under the server.

    Raises `FrontendNotBuiltError` before binding anything, and
    `ServiceUpdatedError` after a clean shutdown when the installed version
    no longer matches the one this process started from.
    """
    directory = static_dir if static_dir is not None else assets.default_static_dir()
    if not assets.frontend_built(directory):
        raise FrontendNotBuiltError(directory)

    def announce(new: str, why: RotationReason) -> None:
        lead = "Wrong PIN entered." if why == "wrong guess" else "PIN used."
        echo(f"{lead} New PIN: {new}")

    if not config.auth.enabled:
        if (
            not open_link.is_loopback(config.listen)
            and not config.auth.allow_unauthenticated_remote
        ):
            raise UnauthenticatedBindError(config.listen)
        echo(login_off_warning(config))
    pin = PinHolder(on_rotate=announce)
    deps = WebDeps(
        snapshot_source=state_client_source,
        engine=get_engine(),
        pin=pin,
        auth_enabled=config.auth.enabled,
        listen=config.listen,
        allow_unauthenticated_remote=config.auth.allow_unauthenticated_remote,
        static_dir=directory,
        repo_scope=RemoteRepoScope.of(config.policy),
        agent_chat=config.agent_chat_enabled(),
        action_policy=config,
        uploads=config.uploads,
        files=config.files,
        warm_session_cache=True,
    )
    app = create_app(deps)
    echo(f"JailBee web dashboard: {server_url(config.listen, config.port)}")
    if config.auth.enabled:
        if auth_admin.pin_enabled(deps.engine):
            echo(f"PIN: {pin.current}")
        else:
            echo(
                "PIN login is off. To allow it: `jailbee remote web auth pin on`, "
                "then restart the server to see a PIN."
            )
    http = DashboardServer(
        uvicorn.Config(
            app,
            host=config.listen,
            port=config.port,
            log_level="info",
            # Compress WebSocket messages (permessage-deflate) where the
            # browser offers it: snapshots and transcript appends are JSON.
            ws_per_message_deflate=True,
        ),
        app.state.web.transfers,
    )

    def stop_server(_new_version: str) -> None:
        http.should_exit = True

    finished = threading.Event()
    replaced: list[str] = []

    def watch() -> None:
        new = watch_for_update(
            __version__,
            stop_server,
            installed=installed_version,
            wait=finished.wait,
            interval=poll_interval,
        )
        if new is not None:
            replaced.append(new)

    watcher = threading.Thread(target=watch, name="web-version-watch", daemon=True)
    watcher.start()
    try:
        with auth_admin.audit_logging(), redacted_access_log():
            http.run()
    finally:
        finished.set()
        watcher.join()
    if replaced:
        raise ServiceUpdatedError(__version__, replaced[0])
