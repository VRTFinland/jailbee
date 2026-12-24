"""The suite's own isolation: no test shares its runtime directory with another process."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from jailbee.agent_input import _pane_lock
from jailbee.state_service.paths import runtime_dir, socket_path

_seen: list[Path] = []


@pytest.mark.parametrize("_round", [1, 2])
def test_each_test_locks_panes_in_a_directory_of_its_own(_round: int) -> None:
    with _pane_lock("proj-kid", "%1", wait=0.0):
        assert list((runtime_dir() / "agent-input-locks").iterdir())
    assert runtime_dir() not in _seen
    _seen.append(runtime_dir())


def test_a_socket_fits_in_the_runtime_directory() -> None:
    assert len(os.fsencode(socket_path())) < 60
