"""Config forms deprecated in 1.x are hard errors in 2.0.

Each is reported through the retired-key report with its replacement, driven
through `load_config` with a `tmp_path` repo, a global config under
`XDG_CONFIG_HOME` and the host-local `repos/<prefix>.yaml` layer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee.config import ConfigError, ConfigNotFoundError, load_config, load_repo_config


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


FLAT_STEP = "autostart:\n  on_start:\n    - name: deps\n      run: make\n"

# (layer, yaml, reported key, text the fix must name)
FORMS = [
    ("global", "chrome:\n  enabled: true\n", "`chrome`", "browsers.chrome"),
    ("repo", "chrome:\n  enabled: false\n", "`chrome`", "browsers.chrome"),
    ("global", "claude_credentials:\n  group: work\n", "`claude_credentials`", "`credentials`"),
    (
        "repo",
        "agents:\n  claude:\n    ai_pr_description: true\n",
        "`agents.claude.ai_pr_description`",
        "`pr.ai_description`",
    ),
    ("global", "claude:\n  ai_pr_branch: true\n", "`claude.ai_pr_branch`", "`pr.ai_branch`"),
    ("repo", "claude:\n  ai_pr_model: opus\n", "`claude.ai_pr_model`", "`pr.model`"),
    ("local", "claude:\n  ai_pr_timeout: 30\n", "`claude.ai_pr_timeout`", "`pr.timeout`"),
    ("repo", "agents:\n  claude:\n    pr_prompt: hi\n", "`agents.claude.pr_prompt`", "`pr.prompt`"),
    ("global", "remote:\n  ssh:\n    shell: true\n", "`remote.ssh.shell`", "remote.ssh.console"),
    (
        "global",
        "remote:\n  ssh:\n    default_entrypoint: shell\n",
        "`remote.ssh.default_entrypoint`",
        "`console`",
    ),
    ("global", "remote:\n  ssh:\n    gui: true\n", "`remote.ssh.gui`", "remote.ssh.rdp"),
    (
        "repo",
        FLAT_STEP + "      network: loose\n",
        "`autostart.on_start[deps].network`",
        "stage",
    ),
    (
        "repo",
        FLAT_STEP + "      mounts: [data]\n",
        "`autostart.on_start[deps].mounts`",
        "stage",
    ),
    ("repo", "dashboard:\n  fields: [name]\n", "`dashboard`", "remove"),
    ("local", "dashboard:\n  hide: [ip]\n", "`dashboard`", "remove"),
    ("global", "dashboard:\n  fields: [name, state]\n", "`dashboard.fields`", "remove"),
    ("global", "dashboard:\n  hide: [ip]\n", "`dashboard.hide`", "remove"),
    (
        "global",
        "dashboard:\n  auto_hide:\n    hide_first: [ip]\n",
        "`dashboard.auto_hide`",
        "remove",
    ),
    ("repo", 'golden:\n  python: "3.12"\n', "`golden.python`", "remove"),
]


@pytest.mark.parametrize(("layer", "yaml_text", "key", "fix"), FORMS)
def test_legacy_form_is_an_error_naming_its_replacement(layers, layer, yaml_text, key, fix):
    cfg, global_path, local_path = layers(**{f"{layer}_yaml": yaml_text})
    file = {"global": global_path, "repo": cfg, "local": local_path}[layer]

    msg = _error(cfg)

    (line,) = [line for line in msg.splitlines() if key in line]
    assert line.strip().startswith(f"{file}: {key}")
    assert fix in line
    assert "config migrate" not in line
    assert "Extra inputs" not in msg


def test_several_legacy_forms_appear_in_one_error(layers):
    cfg, global_path, local_path = layers(
        global_yaml="chrome:\n  enabled: true\nremote:\n  ssh:\n    gui: false\n",
        repo_yaml='golden:\n  python: "3.12"\n' + FLAT_STEP + "      network: loose\n",
        local_yaml="claude:\n  pr_prompt: hi\n",
    )

    msg = _error(cfg)

    assert f"{global_path}: `chrome`" in msg
    assert f"{global_path}: `remote.ssh.gui`" in msg
    assert f"{cfg}: `golden.python`" in msg
    assert f"{cfg}: `autostart.on_start[deps].network`" in msg
    assert f"{local_path}: `claude.pr_prompt`" in msg


def test_a_staged_autostart_with_stage_network_and_mounts_loads(layers):
    cfg, *_ = layers(
        repo_yaml=(
            "optional_mounts:\n  data:\n    host: /tmp\n    container: /data\n"
            "autostart:\n  on_start:\n    - stage: deps\n      network: loose\n"
            "      mounts: [data]\n      steps:\n        - name: deps\n          run: make\n"
        )
    )

    stage = load_config(cfg).autostart.on_start[0]

    assert stage.network == "loose" and stage.mounts == ["data"]


def test_the_current_global_dashboard_settings_still_load(layers):
    cfg, *_ = layers(
        global_yaml="dashboard:\n  mouse: false\n  refresh:\n    interval: 5\n",
    )

    load_config(cfg)


def test_current_spellings_load(layers):
    cfg, *_ = layers(
        global_yaml=(
            "browsers:\n  chrome:\n    enabled: false\n"
            "credentials:\n  group: work\n"
            "remote:\n  ssh:\n    console: true\n    rdp: false\n    waypipe: true\n"
        ),
        repo_yaml="pr:\n  ai_description: true\n  prompt: hi\n",
    )

    loaded = load_config(cfg)

    assert loaded.pr.prompt == "hi"
    assert loaded.credential_group == "work"


def test_the_global_loader_rejects_a_legacy_form(tmp_path):
    from jailbee.global_config import load_global_config

    path = tmp_path / "global.yaml"
    path.write_text("remote:\n  ssh:\n    shell: true\n")

    with pytest.raises(ConfigError) as exc:
        load_global_config(path)

    assert f"{path}: `remote.ssh.shell`" in str(exc.value)


# --- the pre-1.0 `.gie/` directory -------------------------------------------


@pytest.fixture
def gie_repo(tmp_path, monkeypatch, mocker):
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    repo = tmp_path / "work" / "myrepo"
    (repo / ".gie").mkdir(parents=True)
    (repo / ".gie" / "config.yaml").write_text("defaults:\n  cpu: 3\n")
    return repo


def test_a_gie_only_repo_fails_with_the_git_mv_fix(gie_repo):
    with pytest.raises(ConfigError) as exc:
        load_repo_config(gie_repo)

    assert "git mv .gie .jailbee" in str(exc.value)


def test_a_gie_only_repo_fails_even_with_scratch_disabled(gie_repo, tmp_path):
    (tmp_path / ".config" / "jailbee").mkdir(parents=True)
    (tmp_path / ".config" / "jailbee" / "global.yaml").write_text("scratch:\n  enabled: false\n")

    with pytest.raises(ConfigError) as exc:
        load_repo_config(gie_repo)

    assert not isinstance(exc.value, ConfigNotFoundError)
    assert "git mv .gie .jailbee" in str(exc.value)


def test_find_repo_config_reports_a_gie_only_repo(gie_repo, monkeypatch):
    from jailbee.paths import find_repo_config

    monkeypatch.chdir(gie_repo)

    with pytest.raises(ConfigError) as exc:
        find_repo_config()

    assert not isinstance(exc.value, ConfigNotFoundError)
    assert "git mv .gie .jailbee" in str(exc.value)


def test_config_migrate_no_longer_offers_the_removed_forms():
    from jailbee.config_migrate import MIGRATION_IDS

    removed = {
        "chrome-block",
        "legacy-pr-keys",
        "claude-credentials-key",
        "remote-ssh-console",
        "remote-ssh-gui",
    }
    assert not removed & set(MIGRATION_IDS)


def test_a_stale_gie_next_to_jailbee_is_ignored(gie_repo):
    (gie_repo / ".jailbee").mkdir()
    (gie_repo / ".jailbee" / "config.yaml").write_text("defaults:\n  cpu: 2\n")

    assert load_repo_config(gie_repo).defaults.cpu == 2
