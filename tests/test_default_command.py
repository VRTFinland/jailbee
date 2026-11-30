from __future__ import annotations

import pytest

from jailbee.config import ConfigError
from jailbee.default_command import resolve
from jailbee.global_config import GlobalConfig


def _never() -> GlobalConfig:
    raise AssertionError("must not load config")


def test_non_interactive_is_always_help() -> None:
    assert resolve(interactive=False, load=_never) == ("help", None)


@pytest.mark.parametrize("value", ["dashboard", "console", "help"])
def test_configured_value_is_used(value: str) -> None:
    cfg = GlobalConfig.model_validate({"default_command": value})
    assert resolve(interactive=True, load=lambda: cfg) == (value, None)


def test_default_is_dashboard() -> None:
    assert resolve(interactive=True, load=GlobalConfig) == ("dashboard", None)


def test_broken_global_config_falls_back_to_dashboard_with_warning() -> None:
    def broken() -> GlobalConfig:
        raise ConfigError("Invalid YAML in /g.yaml: boom")

    choice, warning = resolve(interactive=True, load=broken)
    assert choice == "dashboard"
    assert warning is not None and "boom" in warning


def test_unreadable_global_config_falls_back_to_dashboard_with_warning() -> None:
    def unreadable() -> GlobalConfig:
        raise PermissionError(13, "Permission denied", "/g.yaml")

    choice, warning = resolve(interactive=True, load=unreadable)
    assert choice == "dashboard"
    assert warning is not None and "Permission denied" in warning


def test_unknown_value_is_rejected() -> None:
    with pytest.raises(ValueError):
        GlobalConfig.model_validate({"default_command": "shell"})


def test_the_removed_gui_value_loads_as_dashboard_with_a_notice(tmp_path) -> None:
    from jailbee.global_config import load_global_config

    path = tmp_path / "global.yaml"
    path.write_text("default_command: gui\n")

    choice, notice = resolve(interactive=True, load=lambda: load_global_config(path)[0])

    assert choice == "dashboard"
    assert notice is not None
    assert "default_command: gui was removed in 2.0" in notice
    assert "default_command: dashboard" in notice
