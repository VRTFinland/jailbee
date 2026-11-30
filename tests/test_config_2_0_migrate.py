"""2.0 retires `github.api_tokens`, `credentials.repos` and state-database egress rows.

All three are errors that point at `jailbee config migrate`, which keeps
performing the moves until `CONFIG_MIGRATE_REMOVAL_VERSION`. Driven through
`load_config` / `load_global_config` with `tmp_path` layers, and through the
real migrate code on the same files.
"""

from __future__ import annotations

import pytest
import typer
import yaml

from jailbee.config import ConfigError, load_config
from jailbee.config.local_layer import local_config_path
from jailbee.constants import CONFIG_MIGRATE_REMOVAL_VERSION
from jailbee.db import get_engine
from jailbee.global_config import default_global_config_path, load_global_config


@pytest.fixture
def host(tmp_path, mocker, monkeypatch):
    """A repo `myrepo` with a global config under an isolated home."""
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    repo = tmp_path / "myrepo"
    (repo / ".jailbee").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".jailbee" / "config.yaml").write_text("container_prefix: myrepo\n")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    gpath = default_global_config_path()
    gpath.parent.mkdir(parents=True, exist_ok=True)
    return repo / ".jailbee" / "config.yaml", gpath


def _write_global(path, data):
    path.write_text(yaml.safe_dump(data))
    path.chmod(0o600)


def _migrate(session):
    from jailbee import config_migrate

    inputs = config_migrate.gather_inputs(session)
    config_migrate.apply_plan(inputs, config_migrate.plan_migrations(inputs), session)


def test_the_removal_version_is_2_1_0():
    assert CONFIG_MIGRATE_REMOVAL_VERSION == "2.1.0"


def test_old_global_maps_fail_load_config_with_the_migrate_pointer(host):
    repo_cfg, gpath = host
    _write_global(
        gpath,
        {
            "github": {"enabled": True, "api_tokens": {"myrepo": "ghp_secret"}},
            "credentials": {"repos": {"myrepo": "team"}},
        },
    )

    with pytest.raises(ConfigError) as exc:
        load_config(repo_cfg)

    msg = str(exc.value)
    assert f"{gpath}: `github.api_tokens`" in msg
    assert f"{gpath}: `credentials.repos`" in msg
    assert msg.count("`jailbee config migrate` can do this") == 2
    assert "ghp_secret" not in msg


def test_old_global_maps_fail_the_global_loader_too(host):
    _, gpath = host
    _write_global(gpath, {"credentials": {"repos": {"myrepo": "team"}}})

    with pytest.raises(ConfigError, match=r"credentials\.repos.*config migrate"):
        load_global_config(gpath)


def test_a_global_config_without_them_loads(host):
    repo_cfg, gpath = host
    _write_global(gpath, {"credentials": {"group": "team"}})

    assert load_config(repo_cfg).credential_group == "team"
    assert load_global_config(gpath)[0].credentials.group == "team"


def test_after_migrate_the_config_loads_with_token_and_group_in_the_local_file(host, db_session):
    repo_cfg, gpath = host
    _write_global(
        gpath,
        {
            "github": {"enabled": True, "api_tokens": {"myrepo": "ghp_secret"}},
            "credentials": {"repos": {"myrepo": "team"}},
        },
    )
    with pytest.raises(ConfigError):
        load_config(repo_cfg)

    _migrate(db_session)

    cfg = load_config(repo_cfg)
    token = cfg.github.token
    assert token is not None and token.get_secret_value() == "ghp_secret"
    assert cfg.credential_group == "team"
    local = yaml.safe_load(local_config_path("myrepo").read_text())
    assert local["github"]["token"] == "ghp_secret"
    assert local["credentials"]["group"] == "team"


def test_migrate_with_a_conflict_still_validates_and_leaves_the_entry(host, db_session):
    """A conflicting entry is left in place; the rest of the plan must still apply."""
    _, gpath = host
    _write_global(gpath, {"credentials": {"repos": {"a": "old", "b": "new"}}})
    local_config_path("a").parent.mkdir(parents=True, exist_ok=True)
    local_config_path("a").write_text("credentials:\n  group: different\n")

    _migrate(db_session)

    assert yaml.safe_load(gpath.read_text()) == {"credentials": {"repos": {"a": "old"}}}
    assert yaml.safe_load(local_config_path("b").read_text())["credentials"]["group"] == "new"


def _add_row(entry: str, prefix: str = "myrepo") -> None:
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee.db.models import EgressOverride

    with Session(get_engine()) as session:
        session.add(
            EgressOverride(container_prefix=prefix, entry=entry, added_at=datetime.now(UTC))
        )
        session.commit()


def test_egress_rows_stay_applied_until_migrated(host, db_session, frozen_now):
    """The refresh timer loads no CLI guard, so dropping the rows would remove
    their hosts one tick after the upgrade; they apply until 2.1 removes the table."""
    from jailbee import egress_scope
    from jailbee.db.models import EgressOverride

    repo_cfg, _ = host
    db_session.add(EgressOverride(container_prefix="myrepo", entry="old.org", added_at=frozen_now))
    db_session.commit()

    cfg = load_config(repo_cfg)

    assert "old.org" in egress_scope.effective_repo_entries(cfg, db_session)


def test_egress_rows_are_reported_when_the_cli_loads_the_repo(host, capsys):
    from jailbee import cli

    repo_cfg, _ = host
    _add_row("old.org")

    with pytest.raises(typer.Exit) as exit_:
        cli._load_or_exit(repo_cfg)

    assert exit_.value.exit_code == 1
    err = " ".join(capsys.readouterr().err.split())
    assert "old.org" in err
    assert "jailbee config migrate" in err
    assert "upgrading-to-2.0" in err
    assert "still applied" in err
    assert "Config uses keys" not in err
    assert "`egress overrides" not in err


def test_retired_keys_and_egress_rows_are_one_report(host, capsys):
    from jailbee import cli

    repo_cfg, gpath = host
    _write_global(gpath, {"credentials": {"repos": {"myrepo": "team"}}})
    _add_row("old.org")

    with pytest.raises(typer.Exit) as exit_:
        cli._load_or_exit(repo_cfg)

    assert exit_.value.exit_code == 1
    err = " ".join(capsys.readouterr().err.split())
    assert "credentials.repos" in err
    assert "old.org" in err
    assert err.count("upgrading-to-2.0") == 1


def test_doctor_runs_past_egress_rows_and_reports_them(host, mocker):
    from typer.testing import CliRunner

    from jailbee import cli, doctor

    repo_cfg, _ = host
    _add_row("old.org")
    mocker.patch("jailbee.incus.Incus")
    mocker.patch(
        "jailbee.doctor.run_checks",
        side_effect=lambda *a, **k: doctor._check_pending_migrations(),
    )

    result = CliRunner().invoke(cli.app, ["doctor", "--config", str(repo_cfg)])

    out = " ".join(result.output.split())
    assert "pending config migrations" in out
    assert "egress-db-rows" in out


def test_egress_rows_of_another_repo_do_not_block_this_one(host):
    from jailbee import cli

    repo_cfg, _ = host
    _add_row("old.org", prefix="other")

    assert cli._load_or_exit(repo_cfg).container_prefix == "myrepo"


def test_migrating_egress_rows_keeps_every_host_and_unblocks_the_repo(host):
    from sqlmodel import Session

    from jailbee import cli, egress_scope

    repo_cfg, _ = host
    _add_row("a.org")
    _add_row("b.org:8443")

    with Session(get_engine()) as session:
        _migrate(session)
        cfg = cli._load_or_exit(repo_cfg)
        assert {"a.org", "b.org:8443"} <= set(egress_scope.effective_repo_entries(cfg, session))


def test_config_migrate_still_offers_the_three_moves():
    from jailbee import config_migrate

    assert {"github-api-tokens", "credentials-repos", "egress-db-rows"} <= set(
        config_migrate.MIGRATION_IDS
    )
