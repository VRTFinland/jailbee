"""Run-wide test load settings, shared with xdist workers."""

import os
from typing import Any

import pytest

from tests.load_env import SCALE, WORKERS, Settings, resolve

_SETTINGS = pytest.StashKey[Settings]()
_PREVIOUS = pytest.StashKey[dict[str, str | None]]()


def pytest_configure(config: pytest.Config) -> None:
    worker_input = getattr(config, "workerinput", {})
    inherited = worker_input.get("load_settings")
    settings = Settings(*inherited) if inherited else resolve()
    config.stash[_SETTINGS] = settings
    config.stash[_PREVIOUS] = {key: os.environ.get(key) for key in (SCALE, WORKERS)}
    os.environ[SCALE] = str(settings.scale)
    os.environ[WORKERS] = str(settings.workers)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node: object) -> None:
    settings = node.config.stash[_SETTINGS]  # type: ignore[attr-defined]  # xdist node
    node.workerinput["load_settings"] = (
        settings.scale,
        settings.scale_source,
        settings.workers,
        settings.worker_source,
    )  # type: ignore[attr-defined]  # xdist node


@pytest.hookimpl(tryfirst=True, optionalhook=True)
def pytest_timeout_set_timer(item: pytest.Item, settings: Any) -> bool:
    # The plugin resolves CLI, ini and marker precedence before calling this hook.
    import pytest_timeout

    adjusted = settings._replace(timeout=settings.timeout * item.config.stash[_SETTINGS].scale)
    return pytest_timeout.pytest_timeout_set_timer(item, adjusted)


def pytest_unconfigure(config: pytest.Config) -> None:
    for key, value in config.stash.get(_PREVIOUS, {}).items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def pytest_report_header(config: pytest.Config) -> str:
    settings = config.stash[_SETTINGS]
    actual = config.getoption("numprocesses", default=0) or "serial"
    return (
        f"test load: scale={settings.scale:g} ({settings.scale_source}), "
        f"workers={actual}; suggested={settings.workers} ({settings.worker_source})"
    )


def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    if config.get_verbosity() < 0 and not config.getoption("no_header", default=False):
        reporter = config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(pytest_report_header(config))
