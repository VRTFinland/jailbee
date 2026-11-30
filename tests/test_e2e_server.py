"""The e2e server harness must not silently leave a failed server alive."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from tests_e2e.server import E2EServer, stop_and_dispose


def test_all_servers_are_cleaned_up_when_disposal_fails() -> None:
    stopped: list[int] = []
    disposed: list[int] = []

    def server(number: int) -> Mock:
        fresh = Mock()
        fresh.stop.side_effect = lambda: stopped.append(number)

        def dispose() -> None:
            disposed.append(number)
            if number == 1:
                raise RuntimeError("disposal broke")

        fresh.engine.dispose.side_effect = dispose
        return fresh

    with pytest.raises(ExceptionGroup) as failure:
        stop_and_dispose([server(1), server(2)])

    assert stopped == [1, 2]
    assert disposed == [1, 2]
    assert [str(e) for e in failure.value.exceptions] == ["disposal broke"]


def test_stop_reports_a_thread_that_survives_forced_exit() -> None:
    thread = Mock()
    thread.is_alive.return_value = True
    uvicorn_server = Mock()
    sock = Mock()
    server = E2EServer(Mock(), Path("unused"), _server=uvicorn_server, _thread=thread, _sock=sock)

    with pytest.raises(RuntimeError, match="server thread is still alive"):
        server.stop()

    assert uvicorn_server.should_exit is True
    assert uvicorn_server.force_exit is True
    assert thread.join.call_count == 2
    sock.close.assert_called_once()
    assert server.running  # Retain the handle so cleanup can be retried.
