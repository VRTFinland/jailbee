"""Run-wide test load settings, shared with xdist workers."""

import os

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


def pytest_unconfigure(config: pytest.Config) -> None:
    for key, value in config.stash.get(_PREVIOUS, {}).items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def pytest_report_header(config: pytest.Config) -> str:
    settings = config.stash[_SETTINGS]
    return (
        f"test load: scale={settings.scale:g} ({settings.scale_source}), "
        f"workers={settings.workers} ({settings.worker_source})"
    )
