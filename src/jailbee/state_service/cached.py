"""Bounded, read-only access to an already-running state service."""

from __future__ import annotations

import socket
import time
from typing import TYPE_CHECKING

from jailbee import __version__
from jailbee.state_service.protocol import (
    MAX_WIRE_LINE_BYTES,
    PROTOCOL,
    Hello,
    ProtocolError,
    Snapshot,
    decode,
    encode,
)

if TYPE_CHECKING:
    from pathlib import Path


def read_snapshot(root: Path, *, timeout: float = 0.25) -> Snapshot | None:
    """Return the existing service's snapshot without spawning or replacing it.

    Replay shares the deadline: an old service or a large replay must not make
    opening a picker slower than an ordinary container listing.
    """
    from jailbee.state_service.paths import socket_path

    deadline = time.monotonic() + timeout
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(timeout)
            sock.connect(str(socket_path()))
            sock.sendall(encode(Hello(PROTOCOL, __version__, str(root))))
            with sock.makefile("rb") as reader:
                hello = decode(reader.readline(MAX_WIRE_LINE_BYTES + 1))
                if not isinstance(hello, Hello) or (hello.protocol, hello.version) != (
                    PROTOCOL,
                    __version__,
                ):
                    return None
                while (remaining := deadline - time.monotonic()) > 0:
                    sock.settimeout(remaining)
                    line = reader.readline(MAX_WIRE_LINE_BYTES + 1)
                    if not line:
                        break
                    message = decode(line)
                    if isinstance(message, Snapshot):
                        return message
    except (OSError, ProtocolError, ValueError):
        pass
    return None
