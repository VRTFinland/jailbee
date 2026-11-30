"""The retired-key report: one error for every retired key across all layers.

Driven through `load_config` with a `tmp_path` repo, a global config under
`XDG_CONFIG_HOME` and the host-local `repos/<prefix>.yaml` layer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee.config import ConfigError, load_config


@pytest.fixture
def layers(tmp_path, monkeypatch, mocker):
    """Write the three layers of repo `myrepo`; returns (repo cfg, global, local) paths."""
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    xdg = tmp_path / ".config"
    (xdg / "jailbee" / "repos").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    repo = tmp_path / "myrepo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".jailbee").mkdir()

    def write(global_yaml: str = "", repo_yaml: str = "{}\n", local_yaml: str = "") -> tuple:
        paths = (
            repo / ".jailbee" / "config.yaml",
            xdg / "jailbee" / "global.yaml",
            xdg / "jailbee" / "repos" / "myrepo.yaml",
        )
        for path, text in zip(paths, (repo_yaml, global_yaml, local_yaml), strict=True):
            path.write_text(text)
        return paths

    return write


def _error(cfg_path: Path) -> str:
    with pytest.raises(ConfigError) as exc:
        load_config(cfg_path)
    return str(exc.value)


RUNNER = "  default_runner:\n    agent: claude\n    model: opus\n"


def test_retired_keys_in_every_layer_are_reported_in_one_error(layers):
    cfg, global_path, local_path = layers(
        global_yaml=f"orchestration:\n{RUNNER}",
        repo_yaml=f"orchestration:\n{RUNNER}",
        local_yaml=f"orchestration:\n{RUNNER}",
    )

    msg = _error(cfg)

    for path in (global_path, cfg, local_path):
        assert f"{path}: `orchestration.default_runner`" in msg
    assert msg.count("`agents.default_runner`") == 3
    assert "Extra inputs" not in msg


def test_a_retired_key_in_the_local_layer_alone_is_reported(layers):
    cfg, _, local_path = layers(local_yaml=f"orchestration:\n{RUNNER}")

    msg = _error(cfg)

    assert f"{local_path}: `orchestration.default_runner`" in msg
    assert "Extra inputs" not in msg


def test_migratable_hits_point_at_config_migrate(layers, monkeypatch):
    """Entries flagged migratable say `jailbee config migrate` can fix them; others do not."""
    from jailbee.config import retired

    monkeypatch.setattr(
        retired,
        "RETIRED_KEYS",
        (
            retired.RetiredKey(("old_a",), "move it to `new_a`", migratable=True),
            retired.RetiredKey(("old_b",), "delete it"),
        ),
    )
    cfg, global_path, _ = layers(global_yaml="old_a: 1\n", repo_yaml="old_b: 2\n")

    msg = _error(cfg)

    lines = msg.splitlines()
    (line_a,) = [line for line in lines if "`old_a`" in line]
    (line_b,) = [line for line in lines if "`old_b`" in line]
    assert str(global_path) in line_a and "jailbee config migrate" in line_a
    assert str(cfg) in line_b and "jailbee config migrate" not in line_b
    assert "delete it" in line_b


def test_entries_detected_from_the_raw_layer_are_reported(layers, monkeypatch):
    """A raw-layer check finds keys a fixed path cannot name (a value, a list item)."""
    from jailbee.config import retired

    def shell_entrypoint(raw, layer):
        if raw.get("default_entrypoint") == "shell":
            yield retired.RetiredKey(("default_entrypoint",), "use `console`")

    monkeypatch.setattr(retired, "RAW_CHECKS", (shell_entrypoint,))
    cfg, *_ = layers(repo_yaml="default_entrypoint: shell\n")

    msg = _error(cfg)

    assert f"{cfg}: `default_entrypoint` — use `console`" in msg


def test_an_entry_limited_to_one_layer_ignores_the_others(layers, monkeypatch):
    from jailbee.config import retired

    monkeypatch.setattr(
        retired,
        "RETIRED_KEYS",
        (retired.RetiredKey(("old_a",), "fix", layers=frozenset({"global"})),),
    )
    cfg, global_path, _ = layers(global_yaml="old_a: 1\n", repo_yaml="old_a: 1\n")

    msg = _error(cfg)

    assert f"{global_path}: `old_a`" in msg
    assert f"{cfg}: `old_a`" not in msg


def test_repo_directory_checks_are_reported_with_the_layer_hits(layers, monkeypatch, tmp_path):
    from jailbee.config import retired

    def gie_dir(repo_root):
        yield retired.RetiredHit(str(repo_root / ".gie"), ".gie/", "run `git mv .gie .jailbee`")

    monkeypatch.setattr(retired, "REPO_CHECKS", (gie_dir,))
    cfg, *_ = layers(local_yaml=f"orchestration:\n{RUNNER}")

    msg = _error(cfg)

    assert "git mv .gie .jailbee" in msg
    assert "`orchestration.default_runner`" in msg


@pytest.mark.parametrize(
    "yaml_text,key",
    [
        ("ide: pycharm\n", "ide"),
        ("seed_claude_from_host: true\n", "seed_claude_from_host"),
        ("autostart:\n  open_ide: false\n", "open_ide"),
        ("claude:\n  install_gie_skills: false\n", "install_gie_skills"),
        ("merge:\n  destroy_container: always\n", "merge"),
    ],
)
def test_keys_retired_before_2_0_get_the_normal_unknown_field_error(layers, yaml_text, key):
    cfg, *_ = layers(repo_yaml=yaml_text)

    msg = _error(cfg)

    assert "Extra inputs are not permitted" in msg
    assert key in msg
    assert "no longer reads" not in msg


def test_a_clean_config_loads(layers):
    cfg, *_ = layers(global_yaml="agents:\n  default_runner:\n    agent: claude\n")

    assert load_config(cfg).orchestration_view().default_runner is not None
