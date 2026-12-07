"""Tests for the `jailbee net egress` command group."""

from __future__ import annotations

import json

import pytest
import yaml
from typer.testing import CliRunner

from jailbee.cli import app

runner = CliRunner()


def _repo(tmp_path, mocker, *, egress_allow=None, extras=None):
    from tests.conftest import make_config

    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    cfg_dir = repo_root / ".jailbee"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text(yaml.safe_dump({"egress_allow": list(egress_allow or [])}))
    cfg = make_config(repo_root, egress_allow=list(egress_allow or []))

    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    mocker.patch("jailbee.cli._resolve_config_path", return_value=cfg_dir / "config.yaml")
    incus = mocker.MagicMock()
    incus.config_get.return_value = None
    mocker.patch("jailbee.incus.Incus", return_value=incus)
    mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-feat"))
    mocker.patch("jailbee.egress_scope.container_extras", return_value=list(extras or []))
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    mocker.patch("jailbee.egress_scope._repin_hosts_quietly")
    return cfg, incus


# --- add ---------------------------------------------------------------


def test_add_without_entry_prompts_and_stores_for_repo_scope(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = []
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    prompt = mocker.patch.object(interaction, "prompt_add_entry", return_value="example.com")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])

    resolve = mocker.patch("jailbee.cli._resolve_existing", side_effect=AssertionError("resolved"))
    result = runner.invoke(app, ["net", "egress", "add", "--repo", "--container", "ignored"])

    assert result.exit_code == 0, result.output
    prompt.assert_called_once()
    resolve.assert_not_called()
    from jailbee.egress_scope import local_entries

    assert local_entries("myrepo") == ["example.com"]


def test_rm_without_entry_noninteractive_fails_before_prompt(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _repo(tmp_path, mocker)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    prompt = mocker.patch.object(interaction, "pick_remove_entry")

    result = runner.invoke(app, ["net", "egress", "rm"])

    assert result.exit_code == 2
    assert "interactive" in result.output.lower()
    prompt.assert_not_called()


def test_add_without_entry_noninteractive_fails_before_loading_config(mocker):
    load = mocker.patch("jailbee.cli._load_or_exit", side_effect=AssertionError("config loaded"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)

    result = runner.invoke(app, ["net", "egress", "add"])

    assert result.exit_code == 2
    assert "ENTRY is required" in result.output
    load.assert_not_called()


def test_rm_without_entry_noninteractive_fails_before_loading_config(mocker):
    load = mocker.patch("jailbee.cli._load_or_exit", side_effect=AssertionError("config loaded"))
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)

    result = runner.invoke(app, ["net", "egress", "rm"])

    assert result.exit_code == 2
    assert "ENTRY is required" in result.output
    load.assert_not_called()


def test_add_without_entry_prompts_for_container_scope(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _repo(tmp_path, mocker)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    prompt = mocker.patch.object(interaction, "prompt_add_entry", return_value="example.com")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add"])

    assert result.exit_code == 0, result.output
    prompt.assert_called_once()
    setc.assert_called_once()
    assert setc.call_args.args[2] == ["example.com"]


def test_add_without_entry_accepts_explicit_container_option(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = []
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch.object(interaction, "prompt_add_entry", return_value="example.com")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")
    resolve = mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-other"))

    result = runner.invoke(app, ["net", "egress", "add", "--container", "myrepo-other"])

    assert result.exit_code == 0, result.output
    assert resolve.call_count >= 1
    assert all(call.args[1] == "myrepo-other" for call in resolve.call_args_list)
    assert setc.call_args.args[1] == "myrepo-other"


def test_rm_without_entry_accepts_explicit_container_option(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = []
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["stored.example"])
    pick = mocker.patch.object(interaction, "pick_remove_entry", return_value="stored.example")
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")
    resolve = mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-other"))

    result = runner.invoke(app, ["net", "egress", "rm", "--container", "myrepo-other"])

    assert result.exit_code == 0, result.output
    assert resolve.call_count >= 1
    assert all(call.args[1] == "myrepo-other" for call in resolve.call_args_list)
    pick.assert_called_once_with(["stored.example"], scope="container")
    assert setc.call_args.args[1] == "myrepo-other"


def test_add_rejects_conflicting_positional_and_option_container(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-positional"}]

    result = runner.invoke(
        app, ["net", "egress", "add", "example.com", "positional", "--container", "other"]
    )

    assert result.exit_code == 2
    assert "NAME or --container, not both" in result.output


def test_rm_without_entry_picks_only_container_overrides(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _repo(tmp_path, mocker, egress_allow=["config.example"])
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["stored.example"])
    pick = mocker.patch.object(interaction, "pick_remove_entry", return_value="stored.example")
    mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "rm"])

    assert result.exit_code == 0, result.output
    pick.assert_called_once_with(["stored.example"], scope="container")


def test_add_without_entry_cancelled_does_not_mutate(tmp_path, mocker):
    import jailbee.egress_interaction as interaction

    _repo(tmp_path, mocker)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch.object(interaction, "prompt_add_entry", return_value=None)
    resolve = mocker.patch("jailbee.egress_scope.resolve_entries")

    result = runner.invoke(app, ["net", "egress", "add", "--repo"])

    assert result.exit_code == 0
    resolve.assert_not_called()


def test_add_rejects_a_malformed_entry(tmp_path, mocker):
    _repo(tmp_path, mocker)
    result = runner.invoke(
        app, ["net", "egress", "add", "nexus.corp:notaport"], env={"COLUMNS": "250"}
    )
    assert result.exit_code == 2
    assert "not an integer" in result.output


def test_add_writes_nothing_when_the_host_does_not_resolve(tmp_path, mocker):
    from jailbee.egress import NetworkResolveError

    _repo(tmp_path, mocker)
    mocker.patch(
        "jailbee.egress_scope.resolve_entries",
        side_effect=NetworkResolveError("nexus.corp"),
    )
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add", "nexus.corp:443"])

    assert result.exit_code == 1
    setc.assert_not_called()


def test_add_stores_a_container_entry_by_default(tmp_path, mocker):
    _repo(tmp_path, mocker)
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add", "nexus.corp:443"])

    assert result.exit_code == 0
    setc.assert_called_once()
    assert setc.call_args[0][2] == ["nexus.corp:443"]


def test_add_dispatches_work_instance_without_legacy_nic_mutator(tmp_path, mocker):
    cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "profiles": [f"{cfg.container_prefix}-net-work-strict"]}
    ]
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    apply_work = mocker.patch("jailbee.work_acl.apply_work_container_acl")
    mocker.patch("jailbee.work_acl.reconcile_work_acl")

    result = runner.invoke(app, ["net", "egress", "add", "nexus.corp:443"])

    assert result.exit_code == 0, result.output
    apply_work.assert_called_once_with(cfg, incus, "myrepo-feat")
    mocker.patch("jailbee.egress_scope.apply_container_acl").assert_not_called()


def test_rm_dispatches_work_instance_without_legacy_nic_mutator(tmp_path, mocker):
    cfg, incus = _repo(tmp_path, mocker, extras=["nexus.corp:443"])
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "profiles": [f"{cfg.container_prefix}-net-work-loose"]}
    ]
    mocker.patch("jailbee.egress_scope.set_container_extras")
    apply_work = mocker.patch("jailbee.work_acl.apply_work_container_acl")
    mocker.patch("jailbee.work_acl.reconcile_work_acl")

    result = runner.invoke(app, ["net", "egress", "rm", "nexus.corp:443"])

    assert result.exit_code == 0, result.output
    apply_work.assert_called_once_with(cfg, incus, "myrepo-feat")
    mocker.patch("jailbee.egress_scope.apply_container_acl").assert_not_called()


def test_add_repo_writes_the_local_file_without_a_db_row(tmp_path, mocker, monkeypatch):
    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    get_engine = mocker.patch("jailbee.db.get_engine")

    result = runner.invoke(
        app,
        ["net", "egress", "add", "--repo", "nexus.corp:443"],
        env={"COLUMNS": "250"},
    )

    from jailbee.egress_scope import local_entries

    assert result.exit_code == 0, result.output
    assert local_entries("myrepo") == ["nexus.corp:443"]
    assert "repos/" in result.output
    assert "myrepo.yaml" in result.output
    get_engine.assert_not_called()


def test_add_repo_reports_an_existing_local_entry(tmp_path, mocker, monkeypatch):
    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    from jailbee.egress_scope import add_local_entry

    add_local_entry("myrepo", "nexus.corp:443")
    resolve = mocker.patch("jailbee.egress_scope.resolve_entries")

    result = runner.invoke(app, ["net", "egress", "add", "--repo", "nexus.corp:443"])

    assert result.exit_code == 0
    assert "already a repo override" in result.output
    resolve.assert_not_called()


def test_add_repo_rejects_a_local_empty_reset_without_changing_it(tmp_path, mocker, monkeypatch):
    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    from jailbee.config.local_layer import local_config_path

    path = local_config_path("myrepo")
    path.parent.mkdir(parents=True)
    path.write_text("egress_allow: []\n")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])

    result = runner.invoke(app, ["net", "egress", "add", "--repo", "nexus.corp:443"])

    assert result.exit_code == 1
    assert "resets inherited grants" in result.output
    assert path.read_text() == "egress_allow: []\n"


def test_add_of_a_config_entry_is_a_no_op(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add", "github.com"])

    assert result.exit_code == 0
    assert "already" in result.output.lower()
    setc.assert_not_called()


def test_add_to_a_loose_container_stores_the_label_without_a_local_eth0(tmp_path, mocker):
    """`apply_container_acl` must materialise under the container's CURRENT
    mode, not a hardcoded "strict" — else adding an override to a loose
    container would silently create a container-local `eth0` device (which
    shadows the assigned network profile), pinning it back to `incusbr0`
    with the strict allowlist enforced while `jailbee ls` still reports it
    loose. `apply_container_acl` is NOT mocked here (unlike `_repo()`'s
    default setup) so its own tear-down branch is what's under test.

    The container's *existing* override label is deliberately non-empty
    (`nexus.corp:443`) while a *different* entry is being added
    (`other.corp:443`): with an EMPTY label, `apply_container_acl`'s own
    `if mode != "strict" or not extras:` guard would take the teardown
    branch regardless of `mode`, so a hardcoded `mode="strict"` bug could
    hide behind an empty-label test. A non-empty label makes the branch
    depend solely on `mode`. Asserting `config_device_remove` was called
    (not just that `config_device_override`/`config_device_set` were NOT
    called) proves the teardown branch actually ran, rather than nothing
    happening at all."""
    from tests.conftest import make_config

    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    cfg_dir = repo_root / ".jailbee"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text(yaml.safe_dump({"egress_allow": []}))
    cfg = make_config(repo_root, egress_allow=[])

    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    mocker.patch("jailbee.cli._resolve_config_path", return_value=cfg_dir / "config.yaml")
    incus = mocker.MagicMock()
    incus.config_get.return_value = json.dumps(["nexus.corp:443"])
    mocker.patch("jailbee.incus.Incus", return_value=incus)
    mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-feat"))
    mocker.patch("jailbee.egress_scope._repin_hosts_quietly")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="loose")
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add", "other.corp:443"])

    assert result.exit_code == 0, result.output
    setc.assert_called_once()
    incus.config_device_remove.assert_called_once()
    incus.config_device_override.assert_not_called()
    incus.config_device_set.assert_not_called()


# --- rm ------------------------------------------------------------------


def test_rm_of_a_config_entry_points_at_the_config_file(tmp_path, mocker):
    """A config-only entry — never stored as an override anywhere — still
    refuses and points the user at config.yaml."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])

    result = runner.invoke(app, ["net", "egress", "rm", "github.com"], env={"COLUMNS": "250"})

    assert result.exit_code == 1
    assert "config.yaml" in result.output


def test_rm_of_a_promoted_container_override_succeeds(tmp_path, mocker):
    """Fix round 1 (I2): an entry that is BOTH in config.yaml AND stored as
    a container override (e.g. after `jailbee net egress export` was
    promoted into config.yaml, or simply re-added on purpose) must remove
    normally — the override row is what's deleted, not the config line, so
    additive-only still holds. Before this fix, `rm` refused ANY entry
    present in config regardless of override status, making a promoted
    override permanently undeletable and stuck showing "redundant" in `ls`
    forever, and making `export`'s own printed advice ("drop the
    now-redundant overrides with `jailbee net egress rm`") unfollowable."""
    _cfg, incus = _repo(tmp_path, mocker, egress_allow=["github.com"], extras=["github.com"])
    setc = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "rm", "github.com"])

    assert result.exit_code == 0, result.output
    setc.assert_called_once_with(incus, "myrepo-feat", [])


def test_rm_of_a_promoted_repo_override_succeeds(tmp_path, mocker):
    """Same as above, for a --repo scope override."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["github.com"])
    remove = mocker.patch("jailbee.egress_scope.remove_legacy_repo_extra", return_value=True)

    result = runner.invoke(app, ["net", "egress", "rm", "--repo", "github.com"])

    assert result.exit_code == 0, result.output
    remove.assert_called_once()


def test_rm_repo_removes_local_entry_and_legacy_row(
    tmp_path, mocker, monkeypatch, db_engine, frozen_now
):
    from sqlmodel import Session

    from jailbee.db.models import EgressOverride
    from jailbee.egress_scope import add_local_entry, local_entries

    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    add_local_entry("myrepo", "x.org")
    with Session(db_engine) as session:
        session.add(EgressOverride(container_prefix="myrepo", entry="x.org", added_at=frozen_now))
        session.commit()
    mocker.patch("jailbee.db.get_engine", return_value=db_engine)

    result = runner.invoke(app, ["net", "egress", "rm", "--repo", "x.org"])

    assert result.exit_code == 0, result.output
    assert local_entries("myrepo") == []
    with Session(db_engine) as session:
        assert session.get(EgressOverride, ("myrepo", "x.org")) is None


def test_rm_repo_scope_config_only_entry_still_refuses(tmp_path, mocker):
    """The --repo counterpart of test_rm_of_a_config_entry_points_at_the_config_file:
    an entry present in config but never stored as a repo override still
    refuses and points at config.yaml, rather than the generic "not an
    override" message."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.remove_legacy_repo_extra", return_value=False)

    result = runner.invoke(
        app,
        ["net", "egress", "rm", "--repo", "github.com"],
        env={"COLUMNS": "250"},
    )

    assert result.exit_code == 1
    assert "config.yaml" in result.output


def test_rm_repo_refuses_config_entry_without_changing_local_file(tmp_path, mocker, monkeypatch):
    _repo(tmp_path, mocker, egress_allow=["c.org"])
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    from jailbee.egress_scope import add_local_entry, local_entries

    add_local_entry("myrepo", "x.org")

    result = runner.invoke(app, ["net", "egress", "rm", "--repo", "c.org"], env={"COLUMNS": "250"})

    assert result.exit_code == 1
    assert "config.yaml" in result.output
    assert local_entries("myrepo") == ["x.org"]


# --- ls --------------------------------------------------------------------


def test_ls_shows_the_source_of_each_entry(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"], extras=["nexus.corp:443"])

    result = runner.invoke(app, ["net", "egress", "ls", "myrepo-feat"])

    assert result.exit_code == 0
    assert "github.com" in result.output
    assert "nexus.corp:443" in result.output
    assert "container" in result.output


def test_ls_resolves_the_container_argument_through_the_same_resolver_as_add(tmp_path, mocker):
    """Fix round 1 (I3): `ls <name>` must resolve `name` the same way
    `add`/`rm` do (branch or short name -> full container name), not pass
    the raw argument straight to `container_extras` — otherwise a branch
    name silently looks up the wrong (or no) container and shows an empty
    picture instead of an error or the right container's overrides."""
    cfg, incus = _repo(tmp_path, mocker, egress_allow=["github.com"], extras=["nexus.corp:443"])
    resolve = mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-feat"))
    container_extras = mocker.patch(
        "jailbee.egress_scope.container_extras", return_value=["nexus.corp:443"]
    )

    result = runner.invoke(app, ["net", "egress", "ls", "feat"])

    assert result.exit_code == 0, result.output
    resolve.assert_called_once_with(cfg, "feat")
    container_extras.assert_called_once_with(incus, "myrepo-feat")


def test_ls_with_no_container_hints_on_stderr_that_overrides_are_not_shown(tmp_path, mocker):
    """Fix round 1 (I3): with no container name, `ls` must not silently show
    an empty picture that hides the container-scope entries the user just
    added — it must say so. The notice goes to stderr, not stdout, so
    `--format json` output stays pipeable."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])

    result = runner.invoke(app, ["net", "egress", "ls"])

    assert result.exit_code == 0, result.output
    assert "container" in result.stderr.lower()
    assert "container" not in result.stdout.lower()


# --- export ------------------------------------------------------------


def test_export_emits_file_entries_plus_overrides(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["net", "egress", "export"])

    assert result.exit_code == 0
    parsed = yaml.safe_load(result.stdout)
    assert parsed == {"egress_allow": ["github.com", "nexus.corp:443"]}


def test_export_resolves_the_container_argument_through_the_same_resolver_as_add(tmp_path, mocker):
    """Fix round 1 (I3): same resolver requirement as `ls`, for `export`."""
    cfg, incus = _repo(tmp_path, mocker, egress_allow=["github.com"])
    resolve = mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "myrepo-feat"))
    container_extras = mocker.patch(
        "jailbee.egress_scope.container_extras", return_value=["nexus.corp:443"]
    )
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])

    result = runner.invoke(app, ["net", "egress", "export", "feat"])

    assert result.exit_code == 0, result.output
    resolve.assert_called_once_with(cfg, "feat")
    container_extras.assert_called_once_with(incus, "myrepo-feat")
    parsed = yaml.safe_load(result.stdout)
    assert parsed == {"egress_allow": ["github.com", "nexus.corp:443"]}


def test_export_with_no_container_hints_on_stderr_and_keeps_stdout_pure(tmp_path, mocker):
    """Fix round 1 (I3): the no-container notice must land on stderr, never
    stdout — stdout here is the literal replacement block a user pastes
    into config.yaml, so any stray text on that stream would corrupt it."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["net", "egress", "export"])

    assert result.exit_code == 0, result.output
    assert "container" in result.stderr.lower()
    parsed = yaml.safe_load(result.stdout)
    assert parsed == {"egress_allow": ["github.com", "nexus.corp:443"]}


def test_export_never_emits_a_feature_auto_added_host(tmp_path, mocker):
    """`effective_egress_allow()` folds in claude/github hosts; the file's own
    list must not gain them."""
    from tests.conftest import make_config

    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    (repo_root / ".jailbee").mkdir()
    (repo_root / ".jailbee" / "config.yaml").write_text(
        yaml.safe_dump({"egress_allow": ["github.com"]})
    )
    cfg = make_config(repo_root, egress_allow=["github.com"], github={"enabled": True})
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    mocker.patch(
        "jailbee.cli._resolve_config_path",
        return_value=repo_root / ".jailbee" / "config.yaml",
    )
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])
    mocker.patch("jailbee.incus.Incus", return_value=mocker.MagicMock())

    result = runner.invoke(app, ["net", "egress", "export"])

    assert result.exit_code == 0, result.output
    assert "api.github.com" not in result.stdout


def test_export_never_emits_the_global_layers_own_egress_allow(tmp_path, mocker, monkeypatch):
    """Fix round 1 (I4), the hazard `repo_file_egress_allow` exists to avoid:
    `cfg.egress_allow` is `deep_merge`d with the GLOBAL layer's own
    `egress_allow` (global first, repo appended — see
    `config.load_config_from_text`), so using it instead of
    `repo_file_egress_allow` here would push one machine's host-level
    policy into the team's committed config the moment someone pastes the
    export output. This is not exercised by
    `test_export_never_emits_a_feature_auto_added_host` (that host comes
    from a *feature flag*, not from a real second config layer) — mutating
    the `render_config_block` call to pass `cfg.egress_allow` instead of
    `egress_scope.repo_file_egress_allow(config_path)` leaves every other
    test in this file green. `_load_or_exit` is deliberately NOT mocked
    here so the real global+repo merge runs."""
    xdg = tmp_path / ".config"
    (xdg / "jailbee").mkdir(parents=True)
    (xdg / "jailbee" / "global.yaml").write_text(
        yaml.safe_dump({"egress_allow": ["globalhost.example"]})
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    repo_root = tmp_path / "myrepo"
    (repo_root / ".git").mkdir(parents=True)
    (repo_root / ".jailbee").mkdir()
    (repo_root / ".jailbee" / "config.yaml").write_text(
        yaml.safe_dump({"egress_allow": ["github.com"]})
    )
    mocker.patch(
        "jailbee.cli._resolve_config_path",
        return_value=repo_root / ".jailbee" / "config.yaml",
    )
    # Non-empty, so render_config_block emits the real replacement block
    # rather than its "nothing to promote" comment — see
    # render_config_block's early return for an empty `overrides`.
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])
    mocker.patch("jailbee.incus.Incus", return_value=mocker.MagicMock())

    result = runner.invoke(app, ["net", "egress", "export"])

    assert result.exit_code == 0, result.output
    parsed = yaml.safe_load(result.stdout)
    assert parsed == {"egress_allow": ["github.com", "nexus.corp:443"]}
    assert "globalhost.example" not in result.stdout


def test_exported_block_replaces_the_key_and_reloads_cleanly(tmp_path, mocker):
    """The test that matters: paste the output in place of the existing key."""
    from jailbee.config import load_config

    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    block = runner.invoke(app, ["net", "egress", "export"]).stdout

    path = tmp_path / "myrepo" / ".jailbee" / "config.yaml"
    path.write_text(block)
    reloaded = load_config(path)

    assert "github.com" in reloaded.egress_allow
    assert "nexus.corp:443" in reloaded.egress_allow


# --- hidden alias --------------------------------------------------------


def test_hidden_alias_reaches_the_same_command(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    assert runner.invoke(app, ["egress", "ls"]).exit_code == 0


def test_alias_is_hidden_from_root_help_but_named_in_the_group_help():
    """Fix round 1 (I5): `"\\n  egress" not in root` can never fail — Rich's
    `--help` renders commands inside a box (`│ net          …`), never with
    a bare two-space indent, so the assertion passed regardless of whether
    `hidden=True` was ever applied. Assert on the group's own help text
    instead, the house pattern from `tests/test_cli_aliases.py`."""
    root = runner.invoke(app, ["--help"]).output
    group = runner.invoke(app, ["net", "egress", "--help"]).output
    assert "Allow a container" not in root
    assert "jailbee egress" in group


# --- visibility in `config show` and `net status` ------------------------


def test_config_show_effective_includes_unmigrated_rows(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["config", "show"])

    assert "github.com" in result.output
    assert "nexus.corp:443" in result.output


def test_config_show_repo_layer_is_untouched_by_overrides(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["config", "show", "--layer", "repo"])

    assert "nexus.corp:443" not in result.output


def test_net_status_lists_containers_carrying_overrides(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_override_status

    cfg, _incus = _repo(tmp_path, mocker, extras=["nexus.corp:443"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])
    # `_print_egress_override_status` loads its config via `load_config(
    # find_repo_config())` directly (matching its sibling `_print_loose_status`'s
    # best-effort-silent shape), not via `_load_or_exit` — so patching that,
    # as `_repo()` does for the other commands in this file, does not reach
    # it. Patch the two symbols it actually calls.
    mocker.patch("jailbee.cli.load_config", return_value=cfg)
    mocker.patch("jailbee.cli.find_repo_config", return_value=tmp_path / "unused.yaml")
    mocker.patch(
        "jailbee.cli._list_containers_for_status",
        return_value=["myrepo-feat"],
    )

    _print_egress_override_status()

    assert "myrepo-feat" in capsys.readouterr().out


def test_ssh_net_status_keeps_allowed_egress_names_with_prefix_overlap(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_override_status
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    cfg, _incus = _repo(tmp_path, mocker, extras=[])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])
    mocker.patch("jailbee.cli.load_config", return_value=cfg)
    mocker.patch("jailbee.cli.find_repo_config", return_value=tmp_path / "unused.yaml")
    mocker.patch("jailbee.cli._list_containers_for_status", return_value=["secretary-feature"])
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["allowed.example:443"])

    _print_egress_override_status(RemoteRepoScope(frozenset({"secret"})))

    assert "secretary-feature" in capsys.readouterr().out


def test_net_status_survives_and_reports_a_mid_fetch_failure(tmp_path, mocker):
    """Fix round 1: the per-container `container_extras` loop can legitimately
    raise partway through (a container destroyed between the listing and its
    own query, Incus flaking) — that must not crash the rest of `jailbee net
    status`. And because this section is the feature's audit surface (an
    override that widens a security boundary without passing code review),
    the swallowed failure must not go unreported either: a one-line stderr
    note is required, not silence."""
    cfg, _incus = _repo(tmp_path, mocker, extras=["nexus.corp:443"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])
    mocker.patch("jailbee.cli.load_config", return_value=cfg)
    mocker.patch("jailbee.cli.find_repo_config", return_value=tmp_path / "unused.yaml")
    mocker.patch(
        "jailbee.cli._list_containers_for_status",
        return_value=["myrepo-bug", "myrepo-feat"],
    )
    # First container's lookup succeeds, the second raises.
    mocker.patch(
        "jailbee.egress_scope.container_extras",
        side_effect=[["nexus.corp:443"], RuntimeError("incus unreachable")],
    )
    mocker.patch(
        "subprocess.run",
        return_value=mocker.Mock(stdout="active\n", returncode=0),
    )

    result = runner.invoke(app, ["net", "status"])

    assert result.exit_code == 0, result.output
    # The rest of `net status` still ran and printed its own sections.
    assert "Timer: jailbee-net-refresh.timer (active)" in result.stdout
    assert "Registered repos:" in result.stdout
    # The egress-override section itself printed nothing (it raised before
    # it had anything to show) ...
    assert "myrepo-bug" not in result.stdout
    assert "Egress overrides" not in result.stdout
    # ... but the failure was not swallowed silently.
    assert "egress-override" in result.stderr.lower()


def test_net_status_is_silent_when_no_repo_config_is_reachable(mocker, capsys):
    """Fix round 2: `net status` is a global command (timer state, every
    registered repo) that is routinely run outside any one repo checkout —
    that is ordinary use, not a failure, unlike the mid-fetch failure above.
    Round 1's "could not gather" stderr note must NOT fire for it: training
    the user to see a note on every routine no-repo invocation would defeat
    the point of that note existing at all. This case returns silently,
    exactly like `_print_loose_status`'s documented no-repo skip."""
    from jailbee.cli import _print_egress_override_status
    from jailbee.config import ConfigNotFoundError

    mocker.patch(
        "jailbee.cli.find_repo_config",
        side_effect=ConfigNotFoundError("no .jailbee/config.yaml here"),
    )

    _print_egress_override_status()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


# --- scratch (config-less) directories -----------------------------------
#
# C1: `net egress export` and the two config-sourced refusals in `net egress
# rm` called `cli._resolve_config_path`, which raises unconditionally. In a
# directory with no `.jailbee/config.yaml` — where every other command now
# works — that was an uncaught `ConfigNotFoundError` traceback rather than an
# error message. These drive the real loader (no `_load_or_exit` mock), so
# `cfg.is_synthetic()` is genuinely true.


def _scratch_repo(tmp_path, monkeypatch, mocker, *, egress_allow=None):
    """A directory with no config file, whose scratch defaults carry
    `egress_allow`. Returns (repo_root, global.yaml path)."""
    xdg = tmp_path / ".config"
    (xdg / "jailbee").mkdir(parents=True)
    gpath = xdg / "jailbee" / "global.yaml"
    gpath.write_text(
        yaml.safe_dump({"scratch": {"config": {"egress_allow": list(egress_allow or [])}}})
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    repo_root = tmp_path / "tutkimus"
    repo_root.mkdir()
    monkeypatch.chdir(repo_root)
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    mocker.patch("jailbee.incus.Incus", return_value=mocker.MagicMock())
    return repo_root, gpath


def test_export_in_a_scratch_directory_names_config_init(tmp_path, monkeypatch, mocker):
    """There is no `egress_allow:` key here to replace, and `global.yaml`'s
    `scratch.config` is host-wide — so `export` must say so instead of
    tracebacking on `_resolve_config_path`."""
    repo_root, _gpath = _scratch_repo(tmp_path, monkeypatch, mocker)
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["net", "egress", "export"])
    collapsed = " ".join(result.output.split())

    assert result.exit_code == 1
    # Not merely "exit 1": the traceback path also exits non-zero under
    # CliRunner, so assert on the message the fix introduces and on the
    # absence of the exception it replaces.
    assert "Traceback" not in result.output
    assert "ConfigNotFoundError" not in result.output
    # A path longer than the console is folded mid-word; match it with all
    # whitespace removed (the tmp path has none).
    assert str(repo_root) in "".join(result.output.split())
    assert "has no repo config to write `egress_allow` into" in collapsed
    assert "jailbee config init" in collapsed
    # The replacement block must NOT have been printed — there is nothing to
    # paste it into.
    assert "nexus.corp:443" not in result.stdout


def test_rm_of_a_scratch_config_entry_names_the_global_file(tmp_path, monkeypatch, mocker):
    """The entry came from `global.yaml`'s `scratch.config` block, so the
    refusal must name that (with `SCRATCH_ORIGIN_SUFFIX`) rather than a
    `.jailbee/config.yaml` that does not exist."""
    from jailbee.config import SCRATCH_ORIGIN_SUFFIX

    _repo_root, gpath = _scratch_repo(tmp_path, monkeypatch, mocker, egress_allow=["nexus.corp"])

    result = runner.invoke(
        app, ["net", "egress", "rm", "--repo", "nexus.corp"], env={"COLUMNS": "250"}
    )
    collapsed = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "comes from your config" in collapsed
    assert f"Edit {gpath}{SCRATCH_ORIGIN_SUFFIX}" in collapsed


def test_container_rm_of_a_scratch_config_entry_names_the_global_file(
    tmp_path, monkeypatch, mocker
):
    """The container-scope twin of the above — a second `_resolve_config_path`
    call site on the same command, reachable only with a container name."""
    from jailbee.config import SCRATCH_ORIGIN_SUFFIX

    _repo_root, gpath = _scratch_repo(tmp_path, monkeypatch, mocker, egress_allow=["nexus.corp"])
    incus = mocker.MagicMock()
    mocker.patch("jailbee.cli._resolve_existing", return_value=(incus, "tutkimus-feat"))
    mocker.patch("jailbee.egress_scope.container_extras", return_value=[])

    result = runner.invoke(
        app, ["net", "egress", "rm", "nexus.corp", "feat"], env={"COLUMNS": "250"}
    )
    collapsed = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "comes from your config" in collapsed
    assert f"Edit {gpath}{SCRATCH_ORIGIN_SUFFIX}" in collapsed


def test_export_for_a_configured_repo_still_names_the_repo_file(tmp_path, mocker):
    """The scratch branch must not swallow the configured case: a real repo
    still exports its `egress_allow:` replacement block."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=["nexus.corp:443"])

    result = runner.invoke(app, ["net", "egress", "export"])

    assert result.exit_code == 0, result.output
    assert yaml.safe_load(result.stdout) == {"egress_allow": ["github.com", "nexus.corp:443"]}


def test_egress_add_wildcard_skips_dns(tmp_path, mocker, monkeypatch):
    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    resolve = mocker.patch("jailbee.egress_scope.resolve_entries")

    result = runner.invoke(app, ["net", "egress", "add", "*.vendor.com", "--repo"])

    assert result.exit_code == 0, result.output
    resolve.assert_not_called()


def test_egress_add_container_wildcard_refused_on_legacy(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-feat", "profiles": []}]
    resolve = mocker.patch("jailbee.egress_scope.resolve_entries")
    set_extras = mocker.patch("jailbee.egress_scope.set_container_extras")

    result = runner.invoke(app, ["net", "egress", "add", "*.vendor.com", "myrepo-feat"])

    assert result.exit_code == 2
    assert "jailbee net migrate" in result.output
    resolve.assert_not_called()
    set_extras.assert_not_called()


# --- egress proxy wiring -------------------------------------------------


def _work_container(cfg, incus, mode="strict"):
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "profiles": [f"{cfg.container_prefix}-net-work-{mode}"]}
    ]
    mocker_targets = (
        "jailbee.work_acl.apply_work_container_acl",
        "jailbee.work_acl.reconcile_work_acl",
    )
    return mocker_targets


def test_add_repo_wildcard_starts_the_proxy_and_keeps_the_apply_hint(tmp_path, mocker, monkeypatch):
    from jailbee import egress_proxy

    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    up = mocker.patch.object(egress_proxy, "proxy_up")
    sync = mocker.patch.object(egress_proxy, "sync_container")

    result = runner.invoke(
        app, ["net", "egress", "add", "--repo", "*.example.com"], env={"COLUMNS": "250"}
    )

    assert result.exit_code == 0, result.output
    up.assert_called_once()
    sync.assert_not_called()
    assert "Run `jailbee apply` to push it." in result.output


def test_add_repo_non_wildcard_does_not_start_the_proxy(tmp_path, mocker, monkeypatch):
    from jailbee import egress_proxy

    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    up = mocker.patch.object(egress_proxy, "proxy_up")

    result = runner.invoke(app, ["net", "egress", "add", "--repo", "nexus.corp:443"])

    assert result.exit_code == 0, result.output
    up.assert_not_called()


def test_add_wildcard_on_a_work_container_starts_proxy_then_syncs_after_storing(tmp_path, mocker):
    from jailbee import egress_proxy

    cfg, incus = _repo(tmp_path, mocker)
    for target in _work_container(cfg, incus):
        mocker.patch(target)
    order: list[str] = []
    mocker.patch(
        "jailbee.egress_scope.set_container_extras", side_effect=lambda *_a: order.append("store")
    )
    mocker.patch.object(egress_proxy, "proxy_up", side_effect=lambda *_a, **_k: order.append("up"))
    sync = mocker.patch.object(
        egress_proxy,
        "sync_container",
        side_effect=lambda *_a, **_k: order.append("sync") or True,
    )

    result = runner.invoke(app, ["net", "egress", "add", "*.example.com"])

    assert result.exit_code == 0, result.output
    assert order == ["store", "up", "sync"]
    sync.assert_called_once_with(cfg, incus, "myrepo-feat", "strict")
    assert "Open a new shell (or tmux window) to pick up the proxy settings." in result.output


def test_add_keeps_the_entry_but_fails_when_the_proxy_cannot_start(tmp_path, mocker):
    from jailbee import egress_proxy

    cfg, incus = _repo(tmp_path, mocker)
    for target in _work_container(cfg, incus):
        mocker.patch(target)
    store = mocker.patch("jailbee.egress_scope.set_container_extras")
    mocker.patch.object(egress_proxy, "proxy_up", side_effect=RuntimeError("squid down"))
    sync = mocker.patch.object(egress_proxy, "sync_container")

    result = runner.invoke(app, ["net", "egress", "add", "*.example.com"], env={"COLUMNS": "250"})

    assert result.exit_code == 1, result.output
    assert "squid down" in result.output
    store.assert_called_once()
    sync.assert_called_once()
    assert "may now reach" not in result.output
    assert "Open a new shell" not in result.output
    assert "not reachable until the egress proxy runs" in result.output


def test_add_repo_wildcard_has_no_success_line_when_the_proxy_cannot_start(
    tmp_path, mocker, monkeypatch
):
    from jailbee import egress_proxy

    _repo(tmp_path, mocker)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    mocker.patch.object(egress_proxy, "proxy_up", side_effect=RuntimeError("squid down"))

    result = runner.invoke(
        app, ["net", "egress", "add", "--repo", "*.example.com"], env={"COLUMNS": "250"}
    )

    assert result.exit_code == 1, result.output
    assert "squid down" in result.output
    assert "✓" not in result.output
    assert "not reachable until the egress proxy runs: run `jailbee apply`" in result.output


def test_add_non_wildcard_on_a_container_syncs_but_does_not_start_the_proxy(tmp_path, mocker):
    from jailbee import egress_proxy

    _repo(tmp_path, mocker)
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    mocker.patch("jailbee.egress_scope.set_container_extras")
    up = mocker.patch.object(egress_proxy, "proxy_up")
    sync = mocker.patch.object(egress_proxy, "sync_container", return_value=False)

    result = runner.invoke(app, ["net", "egress", "add", "10.0.0.0/8:443"])

    assert result.exit_code == 0, result.output
    up.assert_not_called()
    sync.assert_called_once()
    assert "Open a new shell" not in result.output


def test_rm_on_a_container_syncs_the_proxy_after_the_removal(tmp_path, mocker):
    from jailbee import egress_proxy

    cfg, incus = _repo(tmp_path, mocker, extras=["*.example.com"])
    for target in _work_container(cfg, incus, "loose"):
        mocker.patch(target)
    mocker.patch("jailbee.egress_scope._egress_container_mode", return_value="loose")
    order: list[str] = []
    mocker.patch(
        "jailbee.egress_scope.set_container_extras", side_effect=lambda *_a: order.append("store")
    )
    sync = mocker.patch.object(
        egress_proxy, "sync_container", side_effect=lambda *_a, **_k: order.append("sync")
    )

    result = runner.invoke(app, ["net", "egress", "rm", "*.example.com"])

    assert result.exit_code == 0, result.output
    assert order == ["store", "sync"]
    sync.assert_called_once_with(cfg, incus, "myrepo-feat", "loose")


def test_add_says_nothing_about_a_new_shell_when_the_env_did_not_change(tmp_path, mocker):
    from jailbee import egress_proxy

    cfg, incus = _repo(tmp_path, mocker)
    for target in _work_container(cfg, incus):
        mocker.patch(target)
    mocker.patch("jailbee.egress_scope.set_container_extras")
    mocker.patch.object(egress_proxy, "proxy_up")
    mocker.patch.object(egress_proxy, "sync_container", return_value=False)

    result = runner.invoke(app, ["net", "egress", "add", "*.example.com"])

    assert result.exit_code == 0, result.output
    assert "Open a new shell" not in result.output
    assert "may now reach *.example.com" in result.output


@pytest.mark.parametrize(("changed", "shown"), [(True, True), (False, False)])
def test_rm_says_open_a_new_shell_only_when_the_env_changed(tmp_path, mocker, changed, shown):
    from jailbee import egress_proxy

    cfg, incus = _repo(tmp_path, mocker, extras=["*.example.com"])
    for target in _work_container(cfg, incus, "loose"):
        mocker.patch(target)
    mocker.patch("jailbee.egress_scope._egress_container_mode", return_value="loose")
    mocker.patch("jailbee.egress_scope.set_container_extras")
    mocker.patch.object(egress_proxy, "sync_container", return_value=changed)

    result = runner.invoke(app, ["net", "egress", "rm", "*.example.com"])

    assert result.exit_code == 0, result.output
    assert ("Open a new shell" in result.output) is shown
    assert "can no longer reach *.example.com" in result.output


# --- the proxy path in `ls` and `net status` ---------------------------------


def test_ls_without_a_wildcard_has_no_via_column(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com"])

    result = runner.invoke(app, ["net", "egress", "ls"])

    assert result.exit_code == 0, result.output
    assert "VIA" not in result.stdout
    assert "ENTRY" in result.stdout
    assert "SOURCE" in result.stdout


def test_ls_with_a_wildcard_shows_the_via_column(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com", "*.example.com"])

    result = runner.invoke(app, ["net", "egress", "ls"])

    assert result.exit_code == 0, result.output
    assert "VIA" in result.stdout
    assert "acl+proxy" in result.stdout
    cells = [line.replace("│", " ").split() for line in result.stdout.splitlines()]
    rows = {c[0]: c for c in cells if c}
    assert rows["*.example.com"][-1] == "proxy"
    assert rows["github.com"][-1] == "acl+proxy"


def test_ls_json_always_carries_via(tmp_path, mocker):
    _repo(tmp_path, mocker, egress_allow=["github.com", "*.example.com"])

    result = runner.invoke(app, ["net", "egress", "ls", "--format", "json"])

    assert result.exit_code == 0, result.output
    via = {row["entry"]: row["via"] for row in json.loads(result.stdout)}
    assert via == {"github.com": "acl+proxy", "*.example.com": "proxy"}


def test_ls_json_without_a_wildcard_still_carries_via(tmp_path, mocker):
    """`emit` JSON includes hidden (show_if) columns, so `via` is always present."""
    _repo(tmp_path, mocker, egress_allow=["github.com"])

    result = runner.invoke(app, ["net", "egress", "ls", "--format", "json"])

    assert [row["via"] for row in json.loads(result.stdout)] == ["acl+proxy"]


def _proxy_status_rig(tmp_path, mocker, *, entries, status="running", endpoints=None):
    from jailbee import egress_proxy

    cfg, _incus = _repo(tmp_path, mocker, egress_allow=entries)
    mocker.patch("jailbee.cli.load_config", return_value=cfg)
    mocker.patch("jailbee.cli.find_repo_config", return_value=tmp_path / "unused.yaml")
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])
    mocker.patch("jailbee.egress_scope.local_entries", return_value=[])
    mocker.patch("jailbee.egress_proxy.proxy_status", return_value=egress_proxy.ProxyStatus(status))
    mocker.patch(
        "jailbee.egress_proxy.client_endpoints",
        return_value=endpoints if endpoints is not None else {"incusbr0": "10.0.0.5"},
    )


def test_net_status_proxy_line_is_silent_without_wildcards(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_proxy_status

    _proxy_status_rig(tmp_path, mocker, entries=["github.com"], status="missing")

    _print_egress_proxy_status()

    assert capsys.readouterr().out == ""


def test_net_status_proxy_line_shows_an_existing_proxy_without_wildcards(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_proxy_status

    _proxy_status_rig(tmp_path, mocker, entries=["github.com"])

    _print_egress_proxy_status()

    assert "Egress proxy: running (incusbr0 10.0.0.5)" in capsys.readouterr().out


def test_net_status_proxy_line_running(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_proxy_status

    _proxy_status_rig(tmp_path, mocker, entries=["*.example.com"])

    _print_egress_proxy_status()

    out = capsys.readouterr().out
    assert "Egress proxy: running (incusbr0 10.0.0.5)" in out
    assert "jailbee apply" not in out


@pytest.mark.parametrize("status", ["degraded", "stopped", "missing"])
def test_net_status_proxy_line_other_states_point_at_apply(tmp_path, mocker, capsys, status):
    from jailbee.cli import _print_egress_proxy_status

    _proxy_status_rig(tmp_path, mocker, entries=["*.example.com"], status=status, endpoints={})

    _print_egress_proxy_status()

    out = capsys.readouterr().out
    assert f"Egress proxy: {status}" in out
    assert "— run 'jailbee apply'" in out


def test_net_status_proxy_line_failure_is_reported_not_silent(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_proxy_status

    _proxy_status_rig(tmp_path, mocker, entries=["*.example.com"])
    mocker.patch("jailbee.egress_proxy.proxy_status", side_effect=RuntimeError("boom"))

    _print_egress_proxy_status()

    captured = capsys.readouterr()
    assert "Egress proxy:" not in captured.out
    assert "Could not gather egress-proxy status" in captured.err


def test_net_status_proxy_line_honours_the_remote_scope(tmp_path, mocker, capsys):
    from jailbee.cli import _print_egress_proxy_status
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    _proxy_status_rig(tmp_path, mocker, entries=["*.example.com"])

    _print_egress_proxy_status(RemoteRepoScope(frozenset({"myrepo"})))

    assert capsys.readouterr().out == ""


def test_add_for_writes_expiry(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-c"}]
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    result = runner.invoke(app, ["net", "egress", "add", "pypi.org", "c", "--for", "30m"])
    assert result.exit_code == 0, result.output
    writes = [
        c.args for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.egress_until"
    ]
    assert len(writes) == 1 and "pypi.org" in json.loads(writes[0][2])


def test_add_without_for_has_no_expiry(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker)
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    result = runner.invoke(app, ["net", "egress", "add", "pypi.org", "c"])
    assert result.exit_code == 0, result.output
    assert not any(
        c.args[1] == "user.jailbee.egress_until" for c in incus.config_set.call_args_list
    )


def test_add_multiple_entries_with_container_first(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-box", "profiles": ["myrepo-base"]}]
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    add = mocker.patch("jailbee.egress_scope.add_container_entries", return_value=False)
    result = runner.invoke(app, ["net", "egress", "add", "box", "a.org", "b.org"])
    assert result.exit_code == 0, result.output
    assert add.call_args.args[3] == ["a.org", "b.org"]


@pytest.mark.parametrize("command", ["add", "rm"])
def test_multiple_container_names_are_rejected(tmp_path, mocker, command):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-box"}, {"name": "myrepo-other"}]
    write = mocker.patch("jailbee.egress_scope.add_container_entry")
    remove = mocker.patch("jailbee.egress_scope.remove_container_entry")
    result = runner.invoke(app, ["net", "egress", command, "box", "a.org", "other"])
    assert result.exit_code == 2
    assert "box" in result.output and "other" in result.output
    write.assert_not_called()
    remove.assert_not_called()


def test_add_invalid_later_entry_writes_nothing(tmp_path, mocker):
    _repo(tmp_path, mocker)
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    add = mocker.patch("jailbee.egress_scope.add_container_entry")
    result = runner.invoke(app, ["net", "egress", "add", "a.org", "bad:invalid"])
    assert result.exit_code == 2
    add.assert_not_called()


def test_add_unresolvable_later_entry_writes_nothing(tmp_path, mocker):
    from jailbee.egress import NetworkResolveError

    _repo(tmp_path, mocker)
    mocker.patch(
        "jailbee.egress_scope.resolve_entries", side_effect=[[], NetworkResolveError("bad")]
    )
    add = mocker.patch("jailbee.egress_scope.add_container_entry")
    result = runner.invoke(app, ["net", "egress", "add", "a.org", "b.org"])
    assert result.exit_code == 1
    add.assert_not_called()


def test_rm_missing_later_entry_writes_nothing(tmp_path, mocker):
    _repo(tmp_path, mocker, extras=["a.org"])
    remove = mocker.patch("jailbee.egress_scope.remove_container_entry")
    result = runner.invoke(app, ["net", "egress", "rm", "a.org", "b.org"])
    assert result.exit_code == 1
    remove.assert_not_called()


def test_rm_multiple_entries_with_container_last(tmp_path, mocker):
    _cfg, incus = _repo(tmp_path, mocker, extras=["a.org", "b.org"])
    incus.list_containers.return_value = [{"name": "myrepo-box"}]
    remove = mocker.patch("jailbee.egress_scope.remove_container_entry", return_value=False)
    result = runner.invoke(app, ["net", "egress", "rm", "a.org", "b.org", "box"])
    assert result.exit_code == 0, result.output
    assert [call.args[3] for call in remove.call_args_list] == ["a.org", "b.org"]


def test_add_wildcard_on_legacy_after_valid_entry_writes_nothing(tmp_path, mocker):
    _repo(tmp_path, mocker)
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    mocker.patch("jailbee.network_generation.generation_of", return_value="legacy")
    add = mocker.patch("jailbee.egress_scope.add_container_entry")
    result = runner.invoke(app, ["net", "egress", "add", "a.org", "*.example.org"])
    assert result.exit_code == 2
    add.assert_not_called()


@pytest.mark.parametrize("command", ["add", "rm"])
def test_repo_legacy_container_argument_is_ignored(tmp_path, mocker, command):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-box"}]
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    mocker.patch(
        "jailbee.egress_scope.local_entries", return_value=["a.org"] if command == "rm" else []
    )
    add = mocker.patch("jailbee.egress_scope.add_local_entry")
    remove = mocker.patch("jailbee.egress_scope.remove_local_entry", return_value=True)
    result = runner.invoke(app, ["net", "egress", command, "a.org", "box", "--repo"])
    assert result.exit_code == 0, result.output
    (add if command == "add" else remove).assert_called_once_with("myrepo", "a.org")


def test_existing_container_override_does_not_resolve_dns(tmp_path, mocker):
    _repo(tmp_path, mocker, extras=["a.org"])
    resolve = mocker.patch(
        "jailbee.egress_scope.resolve_entries", side_effect=AssertionError("DNS")
    )
    result = runner.invoke(app, ["net", "egress", "add", "a.org"])
    assert result.exit_code == 0, result.output
    resolve.assert_not_called()


@pytest.mark.parametrize("command", ["add", "rm"])
def test_repo_multiple_container_names_are_rejected(tmp_path, mocker, command):
    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-box"}, {"name": "myrepo-other"}]
    result = runner.invoke(app, ["net", "egress", command, "a.org", "box", "other", "--repo"])
    assert result.exit_code == 2
    assert "multiple container names" in result.output


def test_repo_multiple_entries_when_incus_unavailable(tmp_path, mocker):
    from jailbee.incus import IncusError

    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.side_effect = IncusError("offline")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    add = mocker.patch("jailbee.egress_scope.add_local_entry")
    result = runner.invoke(app, ["net", "egress", "add", "a.org", "b.org", "--repo"])
    assert result.exit_code == 0, result.output
    assert [call.args[1] for call in add.call_args_list] == ["a.org", "b.org"]


@pytest.mark.parametrize("repo", [True, False])
def test_batch_stores_all_when_wildcard_proxy_is_down(tmp_path, mocker, repo):
    from jailbee.egress_scope import local_entries

    _cfg, incus = _repo(tmp_path, mocker)
    incus.list_containers.return_value = [{"name": "myrepo-feat"}]
    mocker.patch("jailbee.network_generation.generation_of", return_value="work")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    sync = mocker.patch("jailbee.egress_scope._sync_container_entry", return_value=False)
    stored = []
    expected = ["*.example.org", "other.org", "*.other.org"]

    def proxy_unavailable(*_args, **_kwargs):
        assert (local_entries("myrepo") if repo else stored) == expected
        return False

    proxy = mocker.patch("jailbee.egress_proxy.proxy_up_or_warn", side_effect=proxy_unavailable)
    mocker.patch("jailbee.egress_scope.container_extras", side_effect=lambda *a: list(stored))
    mocker.patch(
        "jailbee.egress_scope.set_container_extras",
        side_effect=lambda i, n, v: stored.__setitem__(slice(None), v),
    )
    args = ["net", "egress", "add", *expected]
    if repo:
        args.append("--repo")
    result = runner.invoke(app, args, env={"COLUMNS": "250"})
    assert result.exit_code == 1, result.exception
    assert (local_entries("myrepo") if repo else stored) == expected
    proxy.assert_called_once()
    assert result.output.count("not reachable") == 1
    assert sync.call_count == (0 if repo else 1)


@pytest.mark.parametrize("command", ["add", "rm"])
def test_egress_mutation_help_describes_entries(command):
    result = runner.invoke(app, ["net", "egress", command, "--help"], env={"COLUMNS": "250"})
    assert result.exit_code == 0
    assert "ENTRY" in result.output
    if command == "add":
        assert "resolved" in result.output.lower()
        assert "wildcard" in result.output.lower()
        assert "host:port" in result.output
        assert "IPv4" in result.output
        assert "CIDR" in result.output
    else:
        assert "literal" in result.output.lower()
        assert "jailbee net egress ls" in result.output


def test_add_invalid_entry_does_not_prompt_for_container(tmp_path, mocker):
    _repo(tmp_path, mocker)
    select = mocker.patch("jailbee.cli._resolve_existing", side_effect=AssertionError("prompted"))
    result = runner.invoke(app, ["net", "egress", "add", "bad:entry"])
    assert result.exit_code == 2
    assert "not an integer" in result.output
    select.assert_not_called()


@pytest.mark.parametrize("configured", [True, False])
def test_rm_missing_reports_container_scope(tmp_path, mocker, configured):
    _repo(tmp_path, mocker, egress_allow=["missing.org"] if configured else [])
    result = runner.invoke(app, ["net", "egress", "rm", "missing.org"], env={"COLUMNS": "250"})
    assert result.exit_code == 1
    if configured:
        assert "only widen" in result.output
    else:
        assert "myrepo-feat" in result.output


def test_rm_completion_includes_repo_entries(tmp_path, mocker):
    import typer

    from jailbee import completion

    cfg, incus = _repo(tmp_path, mocker)
    mocker.patch.object(completion, "_load", return_value=(cfg, incus))
    incus.list_containers.return_value = [{"name": "myrepo-box", "profiles": ["myrepo-base"]}]
    mocker.patch("jailbee.egress_scope.local_entries", return_value=["example.org"])
    ctx = typer.Context(typer.main.get_command(app))
    ctx.params["repo"] = True
    assert completion.complete_egress_remove(ctx, "") == ["box", "example.org"]


def test_rm_completion_reads_positional_alias_overrides_from_bounded_inventory(tmp_path, mocker):
    import typer

    from jailbee import completion

    cfg, incus = _repo(tmp_path, mocker)
    mocker.patch.object(completion, "_load", return_value=(cfg, incus))
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "profiles": ["myrepo-base"],
            "config": {
                "user.jailbee.alias": "my-box",
                "user.jailbee.egress_extra": '["example.org", "other.org"]',
            },
        },
    ]
    ctx = typer.Context(typer.main.get_command(app))
    ctx.params["arguments"] = ["MY-BOX"]
    assert completion.complete_egress_remove(ctx, "ex") == ["example.org"]
    incus.list_containers.assert_called_once_with(fast=True, timeout=completion.QUERY_TIMEOUT)
    incus.config_get.assert_not_called()
