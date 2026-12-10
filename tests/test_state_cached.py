"""Read cached state without starting or upgrading the service."""

from __future__ import annotations

import socket
import threading
from datetime import UTC, datetime

from jailbee import __version__
from jailbee.state_service.cached import read_snapshot
from jailbee.state_service.protocol import (
    PROTOCOL,
    ActionSyncEnd,
    ActionSyncStart,
    Hello,
    Snapshot,
    decode,
    encode,
)
from tests.load_env import scaled


def test_read_existing_snapshot_skips_replay_without_requesting_gather(tmp_path, mocker):
    path = tmp_path / "state.sock"
    mocker.patch("jailbee.state_service.paths.socket_path", return_value=path)
    observed = []
    snapshot = Snapshot(1, datetime.now(UTC), True, [])
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen(1)

        def serve():
            peer, _ = server.accept()
            with peer, peer.makefile("rb") as reader:
                observed.append(decode(reader.readline()))
                peer.sendall(
                    encode(Hello(PROTOCOL, __version__))
                    + encode(ActionSyncStart())
                    + encode(ActionSyncEnd())
                    + encode(snapshot)
                )
                observed.append(reader.read())

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        result = read_snapshot(tmp_path)
        thread.join(timeout=scaled(1))
        assert not thread.is_alive()
    assert result == snapshot
    assert observed == [Hello(PROTOCOL, __version__, str(tmp_path)), b""]


def test_absent_service_is_not_spawned(tmp_path, mocker):
    mocker.patch("jailbee.state_service.paths.socket_path", return_value=tmp_path / "missing")
    spawn = mocker.patch("jailbee.state_service.client.spawn_server")
    assert read_snapshot(tmp_path) is None
    spawn.assert_not_called()
