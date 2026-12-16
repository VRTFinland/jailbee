"""Gallery pixel comparisons (marker `snapshots`) run without a Playwright trace.

A trace records a DOM snapshot and screenshot of the whole gallery for every
action, which roughly triples a capture; under `-n 4` the cases then exceed
their timeout and pytest-timeout ends the xdist worker. Their failure evidence
is the actual/diff PNGs. Other browser tests keep the `--tracing` option given.
Registered by `tests_e2e/conftest.py`; pytest-only, so the unit suite tests it.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: Any, nextitem: Any) -> Generator[None, object, object]:
    if item.get_closest_marker("snapshots") is None:
        return (yield)
    option = item.config.option
    tracing = option.tracing
    # pytest-playwright reads the option when it sets up each test's artifacts recorder.
    option.tracing = "off"
    try:
        return (yield)
    finally:
        option.tracing = tracing
