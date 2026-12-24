"""Tests for global config loader."""

from pathlib import Path

import pytest
import yaml

from jailbee.config import ConfigError
from jailbee.context_levels import context_level
from jailbee.global_config import (
    GlobalConfig,
    default_global_config_path,
    load_global_config,
)


def test_default_global_config_path_uses_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_global_config_path() == tmp_path / "jailbee" / "global.yaml"


def test_default_global_config_path_uses_jailbee_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_global_config_path() == tmp_path / "jailbee" / "global.yaml"


def test_default_global_config_path_falls_back_to_home(monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert default_global_config_path() == Path.home() / ".config" / "jailbee" / "global.yaml"


def test_load_global_config_missing_returns_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    cfg, warnings = load_global_config(tmp_path / "does-not-exist.yaml")

    assert isinstance(cfg, GlobalConfig)
    assert warnings == []
    assert cfg.docker_registry_mirror.port == 3128
    assert cfg.docker_registry_mirror.data_dir == (
        Path.home() / ".local" / "share" / "jailbee" / "registry"
    )


def test_load_global_config_registry_data_dir_honors_xdg(tmp_path, monkeypatch):
    """$XDG_DATA_HOME overrides the default registry data_dir base."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    cfg, _ = load_global_config(tmp_path / "does-not-exist.yaml")

    assert cfg.docker_registry_mirror.data_dir == (tmp_path / "xdg-data" / "jailbee" / "registry")


def test_load_global_config_with_overrides(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "docker_registry_mirror": {"port": 25000, "data_dir": "/srv/registry"},
            }
        )
    )

    cfg, _ = load_global_config(path)

    assert cfg.docker_registry_mirror.port == 25000
    assert cfg.docker_registry_mirror.data_dir == Path("/srv/registry")


def test_context_levels_use_first_matching_model_rule_and_either_threshold(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("""\
context_levels:
  - model: 'claude-opus-*'
    warn: [50k, '50%']
    high: [100k, '80%']
  - model: 'claude-*'
    warn: '70%'
    high: '90%'
  - model: '*'
    warn: 25000
    high: 40k
""")
    cfg, warnings = load_global_config(path)

    assert warnings == []
    rules = cfg.context_levels
    assert context_level(99_999, 1_000_000, "claude-opus-5-5", rules) == "warn"
    assert context_level(100_000, None, "claude-opus-5-5", rules) == "high"
    assert context_level(80_000, 100_000, "claude-opus-5-5", rules) == "high"
    assert context_level(150_000, 200_000, "claude-sonnet-5-5", rules) == "warn"
    assert context_level(150_000, None, "claude-sonnet-5-5", rules) == "ok"
    assert context_level(40_000, None, "unmatched", rules) == "high"
    assert context_level(25_000, None, None, rules) == "warn"


@pytest.mark.parametrize(
    ("warn", "high", "error"),
    [
        ("50mb", "90k", "use a token count"),
        ("101%", "90%", "between 1% and 100%"),
        ([], "90k", "cannot be empty"),
        (["20k", "50k"], "90k", "only one value per unit"),
        ("100k", "90k", "each high threshold needs a warn threshold"),
        (["20k", "95%"], ["90k", "90%"], "each high threshold needs a warn threshold"),
        ("70%", "90k", "each high threshold needs a warn threshold"),
    ],
)
def test_context_levels_reject_invalid_thresholds(tmp_path, warn, high, error):
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump({"context_levels": [{"model": "*", "warn": warn, "high": high}]})
    )

    with pytest.raises(ConfigError, match=error):
        load_global_config(path)


@pytest.mark.parametrize(
    ("tokens", "window", "expected"),
    [
        (None, 200_000, None),
        (139_999, 200_000, "ok"),
        (140_000, 200_000, "warn"),
        (179_999, 200_000, "warn"),
        (180_000, 200_000, "high"),
        (149_999, None, "ok"),
        (150_000, None, "warn"),
        (299_999, 1_000_000, "warn"),
        (300_000, 1_000_000, "high"),
    ],
)
def test_context_levels_default_when_no_rule_matches(tmp_path, tokens, window, expected):
    path = tmp_path / "global.yaml"
    path.write_text("context_levels: [{model: 'test-*', warn: 20k, high: 40k}]\n")
    cfg, _ = load_global_config(path)

    assert context_level(tokens, window, "unmatched", cfg.context_levels) == expected
    assert context_level(tokens, window) == expected


def test_load_global_config_partial_override(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "docker_registry_mirror": {"port": 17000},
            }
        )
    )

    cfg, _ = load_global_config(path)

    assert cfg.docker_registry_mirror.port == 17000
    # Unset field falls back to default
    assert cfg.docker_registry_mirror.data_dir == (
        Path.home() / ".local" / "share" / "jailbee" / "registry"
    )


def test_load_global_config_invalid_yaml_raises(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("docker_registry_mirror: { port: not-a-number")  # broken

    with pytest.raises(ConfigError):
        load_global_config(path)


def test_load_global_config_unknown_key_in_host_block_raises(tmp_path):
    """Typo protection survives for host-level keys (docker_registry_mirror).

    Unlike an unknown *column name* (recovered from — see
    ``test_load_global_config_recovers_from_an_unknown_column_name`` below),
    a malformed host-level block has nothing sensible to recover to and
    stays a load-time ``ConfigError``.

    Unknown *top-level* keys are silently passed through — they belong to
    the Config overlay (gpg, ssh, jetbrains, host_mounts, ...) and any
    typos there surface at `load_config()` validation time.
    """
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"docker_registry_mirror": {"unknown_nested": True}}))

    with pytest.raises(ConfigError):
        load_global_config(path)


def test_load_global_config_passes_through_overlay_keys(tmp_path):
    """Config-overlay keys in global.yaml don't trip GlobalConfig validation."""
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "gpg": {"enabled": True},
                "browsers": {"chrome": {"enabled": True, "url": "https://example.com"}},
                "egress_allow": ["api.anthropic.com:443"],
            }
        )
    )

    cfg, _ = load_global_config(path)

    # No raise; host-level defaults apply.
    assert cfg.docker_registry_mirror.enabled == "auto"


def test_load_global_config_empty_file_returns_defaults(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("")

    cfg, warnings = load_global_config(path)

    assert warnings == []
    assert cfg.docker_registry_mirror.port == 3128


def test_install_host_skills_defaults_off():
    """Opt-in: the host's own agent installs are the user's call, and the
    containers' skills need no host action at all."""
    assert GlobalConfig().install_host_skills is False


def test_install_host_skills_loads_from_yaml(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"install_host_skills": True}))

    cfg, _ = load_global_config(path)

    assert cfg.install_host_skills is True


def test_global_config_agent_instructions_defaults_true():
    assert GlobalConfig().agent_instructions is True


@pytest.mark.parametrize("value", ["false", "true", 0, 1])
def test_agent_instructions_requires_yaml_bool_in_both_loaders(tmp_path, mocker, value):
    from jailbee.config.loader import load_config_from_layers

    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"agent_instructions": value}))
    with pytest.raises(ConfigError, match="agent_instructions"):
        load_global_config(path)
    mocker.patch("jailbee.config.loader.detect_upstream_remote", return_value="origin")
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    with pytest.raises(ConfigError, match="agent_instructions"):
        load_config_from_layers(
            {"agent_instructions": value}, {}, tmp_path / ".jailbee/config.yaml", origin=str(path)
        )


def test_docker_registry_mirror_defaults_to_port_3128():
    gcfg = GlobalConfig()
    assert gcfg.docker_registry_mirror.port == 3128


def test_docker_registry_mirror_defaults_to_rpardini_image():
    gcfg = GlobalConfig()
    assert gcfg.docker_registry_mirror.image == "rpardini/docker-registry-proxy:0.7.0"


def test_docker_registry_mirror_accepts_overrides(tmp_path):
    cfg_file = tmp_path / "global.yaml"
    cfg_file.write_text(
        "docker_registry_mirror:\n"
        "  port: 4000\n"
        "  image: rpardini/docker-registry-proxy:0.7.0\n"
        "  enabled: false\n"
    )
    gcfg, _ = load_global_config(cfg_file)
    assert gcfg.docker_registry_mirror.port == 4000
    assert gcfg.docker_registry_mirror.image == "rpardini/docker-registry-proxy:0.7.0"
    assert gcfg.docker_registry_mirror.enabled is False


# ---------- column-block recovery (unknown/empty/duplicate names)
#
# A typo (or an empty/duplicate `fields` list) in `global.yaml`'s `ls:` /
# `dashboard:` blocks is a personal display preference, not a reason to
# break an unrelated command: `load_global_config` recovers from it rather
# than raising. `gie config validate` still reports it as an error — see
# `test_global_config_issues` below and `tests/test_cli.py`.


def test_load_global_config_recovers_from_an_unknown_column_name(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: [name, nosuchfield]\n")

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields == ["name"]
    assert any("nosuchfield" in w for w in warnings)
    assert any("allowed:" in w for w in warnings)


def test_load_global_config_recovers_from_an_empty_fields_list(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: []\n")

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields is None
    assert any("empty" in w for w in warnings)


def test_load_global_config_recovers_from_a_duplicated_field(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: [name, name]\n")

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields == ["name"]
    assert any("duplicate" in w for w in warnings)


def test_load_global_config_recovers_when_every_name_was_invalid(tmp_path):
    """`fields` reduced to empty by dropping unknown/duplicate names falls
    back to the built-in default set, same as an explicit `fields: []`."""
    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: [nosuchfield]\n")

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields is None
    assert any("no valid column names remained" in w for w in warnings)


def test_load_global_config_accepts_valid_column_blocks(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: [name, local_diff]\ndashboard:\n  mouse: false\n")

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields == ["name", "local_diff"]
    assert warnings == []


def test_default_global_config_does_not_rebuild_column_specs(tmp_path, mocker):
    from jailbee.config import models_columns

    path = tmp_path / "missing.yaml"
    mocker.patch.object(
        models_columns, "_known_ls_field_names", side_effect=AssertionError("slow path")
    )

    gcfg, warnings = load_global_config(path)

    assert gcfg.ls.fields is None
    assert warnings == []


def test_global_config_issues_reports_an_unknown_column_name(tmp_path):
    """`gie config validate`'s check — the same typo `load_global_config`
    recovers from is still an error here, with the allowed names listed."""
    from jailbee.global_config import global_config_issues

    path = tmp_path / "global.yaml"
    path.write_text("ls:\n  fields: [name, nosuchfield]\n")

    issues = global_config_issues(path)

    assert any("nosuchfield" in i for i in issues)
    assert any("allowed:" in i for i in issues)


def test_global_config_issues_empty_for_a_missing_file(tmp_path):
    from jailbee.global_config import global_config_issues

    assert global_config_issues(tmp_path / "does-not-exist.yaml") == []


def test_global_config_issues_reraises_a_host_level_schema_error(tmp_path):
    from jailbee.global_config import global_config_issues

    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"docker_registry_mirror": {"unknown_nested": True}}))

    with pytest.raises(ConfigError):
        global_config_issues(path)


def test_mirror_enabled_defaults_to_auto():
    """The default is docker-detection, not force-on. Non-Docker users must
    not need the mirror container at all."""
    assert GlobalConfig().docker_registry_mirror.enabled == "auto"


@pytest.mark.parametrize("raw,expected", [("auto", "auto"), ("true", True), ("false", False)])
def test_mirror_enabled_accepts_auto_and_bools(tmp_path, raw, expected):
    path = tmp_path / "global.yaml"
    path.write_text(f"docker_registry_mirror:\n  enabled: {raw}\n")
    gcfg, warnings = load_global_config(path)
    assert gcfg.docker_registry_mirror.enabled == expected
    assert warnings == []


def test_mirror_enabled_rejects_other_strings(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("docker_registry_mirror:\n  enabled: sometimes\n")
    with pytest.raises(ConfigError):
        load_global_config(path)


def test_global_config_parses_credentials(tmp_path):
    from jailbee import notices
    from jailbee.global_config import load_global_config

    path = tmp_path / "global.yaml"
    path.write_text("credentials:\n  group: work\n")

    gcfg, warnings = load_global_config(path)

    assert warnings == []
    assert gcfg.credentials.group == "work"
    assert notices.active() == ()


def test_credentials_is_a_host_level_key():
    """It must never reach the Config layer's `deep_merge`: `Config` has
    `extra='forbid'` and no such field, so an unsplit key would make every
    load fail for anyone who sets it."""
    from jailbee.config import _HOST_LEVEL_KEYS, _split_host_keys

    assert "credentials" in _HOST_LEVEL_KEYS
    assert "agent_instructions" in _HOST_LEVEL_KEYS
    host, config_level = _split_host_keys(
        {"credentials": {"group": "work"}, "agent_instructions": False, "gpg": {}}
    )
    assert "credentials" in host
    assert "credentials" not in config_level
    assert host["agent_instructions"] is False
    assert "agent_instructions" not in config_level


def test_scratch_block_reaches_global_config(tmp_path) -> None:
    p = tmp_path / "global.yaml"
    p.write_text("scratch:\n  enabled: false\n  config:\n    defaults:\n      memory: 4GiB\n")

    gcfg, warnings = load_global_config(p)

    assert gcfg.scratch.enabled is False
    assert gcfg.scratch.config == {"defaults": {"memory": "4GiB"}}
    assert warnings == []


def test_scratch_defaults_to_enabled_with_no_overrides(tmp_path) -> None:
    gcfg, _ = load_global_config(tmp_path / "no-such-file.yaml")

    assert gcfg.scratch.enabled is True
    assert gcfg.scratch.config == {}


def test_scratch_rejects_unknown_keys(tmp_path) -> None:
    """`extra="forbid"`: a typo in the block name must be reported, not ignored."""
    p = tmp_path / "global.yaml"
    p.write_text("scratch:\n  enabld: true\n")

    with pytest.raises(ConfigError):
        load_global_config(p)


def test_config_edit_is_host_level_and_defaults_to_auto(tmp_path):
    """`config_edit` is routed to GlobalConfig, not into the Config overlay."""
    from jailbee.config import _split_host_keys
    from jailbee.global_config import validate_global_raw

    raw = {"config_edit": {"write_policy": "patch"}, "gpg": {"enabled": True}}
    host, overlay = _split_host_keys(raw)
    assert "config_edit" in host
    assert "config_edit" not in overlay

    gcfg = validate_global_raw(raw, tmp_path / "global.yaml")
    assert gcfg.config_edit.write_policy == "patch"
    assert GlobalConfig().config_edit.write_policy == "auto"


def test_remote_block_reaches_global_config_without_entering_repo_overlay(tmp_path):
    """Remote access is a host policy, never a repository-controlled setting."""
    from jailbee.config import _split_host_keys

    path = tmp_path / "global.yaml"
    raw = {
        "remote": {"ssh": {"listen": "::1", "port": 2222}},
        "gpg": {"enabled": True},
    }
    path.write_text(yaml.safe_dump(raw))

    host, overlay = _split_host_keys(raw)
    gcfg, warnings = load_global_config(path)

    assert host["remote"] == raw["remote"]
    assert "remote" not in overlay
    assert overlay == {"gpg": {"enabled": True}}
    assert gcfg.remote.ssh.listen == "::1"
    assert gcfg.remote.ssh.port == 2222
    assert warnings == []


def test_config_edit_rejects_an_unknown_policy(tmp_path):
    from jailbee.config import ConfigError
    from jailbee.global_config import validate_global_raw

    with pytest.raises(ConfigError):
        validate_global_raw({"config_edit": {"write_policy": "clobber"}}, tmp_path / "g.yaml")


def test_config_edit_is_rejected_in_a_repo_config(tmp_path):
    """A repo config cannot dictate how the user's own files are written."""
    from jailbee.config import ConfigError, load_config_from_layers

    with pytest.raises(ConfigError):
        load_config_from_layers(
            {},
            {"config_edit": {"write_policy": "patch"}},
            tmp_path / "config.yaml",
            origin=str(tmp_path),
        )


def test_dashboard_refresh_defaults():
    refresh = GlobalConfig().dashboard.refresh
    assert (refresh.interval, refresh.git_interval, refresh.git) == (3.0, 10.0, True)
    assert refresh.agent_activity is True


def test_dashboard_refresh_agent_activity_loads_from_the_global_file(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("dashboard:\n  refresh:\n    agent_activity: false\n")
    gcfg, _ = load_global_config(path)
    assert gcfg.dashboard.refresh.agent_activity is False


def test_dashboard_refresh_loads_from_the_global_file(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text("dashboard:\n  refresh:\n    interval: 5\n    git: false\n")
    gcfg, _ = load_global_config(path)
    assert gcfg.dashboard.refresh.interval == 5.0
    assert gcfg.dashboard.refresh.git_interval == 10.0
    assert gcfg.dashboard.refresh.git is False


@pytest.mark.parametrize(
    "block",
    ["refresh:\n    interval: 0\n", "refresh:\n    git_interval: -1\n", "refresh:\n    every: 3\n"],
)
def test_dashboard_refresh_rejects_bad_values(tmp_path, block):
    path = tmp_path / "global.yaml"
    path.write_text("dashboard:\n  " + block)
    with pytest.raises(ConfigError):
        load_global_config(path)


def test_a_custom_refresh_keeps_the_column_fast_path(tmp_path, mocker):
    """`load_global_config` runs once per dashboard gather; a refresh block
    alone must not send it down the column-sanitising slow path."""
    path = tmp_path / "global.yaml"
    path.write_text("dashboard:\n  refresh:\n    interval: 5\n")
    sanitize = mocker.patch("jailbee.config.sanitize_column_blocks")
    load_global_config(path)
    sanitize.assert_not_called()


def test_service_storage_pool_defaults_to_none(tmp_path):
    cfg, _ = load_global_config(tmp_path / "absent.yaml")
    assert cfg.service_storage_pool is None


def test_service_storage_pool_reads_defaults_storage_pool(tmp_path):
    """`defaults:` is a repo-layer key, discarded from the host-level model — the
    pool for the host-wide service containers is lifted out of it on purpose."""
    path = tmp_path / "global.yaml"
    path.write_text("defaults:\n  storage_pool: cow\n")
    cfg, _ = load_global_config(path)
    assert cfg.service_storage_pool == "cow"


@pytest.mark.parametrize("body", ["defaults: {}\n", "defaults:\n  storage_pool: ''\n", "ls: {}\n"])
def test_service_storage_pool_unset_or_empty_is_none(tmp_path, body):
    path = tmp_path / "global.yaml"
    path.write_text(body)
    cfg, _ = load_global_config(path)
    assert cfg.service_storage_pool is None


@pytest.mark.parametrize("value, seconds", [("30m", 1800), ("0m", None), ("7d", 604800)])
def test_archive_expiry_loads_nested_global_key(tmp_path, value, seconds):
    path = tmp_path / "global.yaml"
    path.write_text(f"dashboard:\n  notifications:\n    archive_expiry: {value}\n")
    config, _ = load_global_config(path)
    assert config.dashboard.notifications.archive_expiry_seconds == seconds


def test_archive_expiry_global_config():
    from jailbee.global_config import GlobalConfig

    assert GlobalConfig().dashboard.notifications.archive_expiry_seconds == 3600
    for value, seconds in [
        ("30m", 1800),
        ("24h", 86400),
        ("7d", 604800),
        (0, None),
        ("0", None),
        ("0s", None),
        ("0m", None),
        ("0h", None),
        ("0d", None),
        ("never", None),
    ]:
        cfg = GlobalConfig.model_validate(
            {"dashboard": {"notifications": {"archive_expiry": value}}}
        )
        assert cfg.dashboard.notifications.archive_expiry_seconds == seconds
    for value in ("invalid", "-1h", "1w", 4, True):
        with pytest.raises(ValueError):
            GlobalConfig.model_validate({"dashboard": {"notifications": {"archive_expiry": value}}})
