"""Host quota snapshots from Claude's statusline records."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jailbee import quota, quota_records
from jailbee.accounts import groups
from jailbee.accounts.adapters.claude import CREDENTIAL_FILE
from jailbee.container_cli import container_app
from jailbee.global_config import GlobalConfig
from tests.conftest import make_cfg
from tests.load_env import scaled


@pytest.fixture(autouse=True)
def isolate_quota_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


SID = "569e3205-9e79-44d7-8aea-f91ebd716f8c"
ACCOUNT = {
    "emailAddress": "work@corp.com",
    "organizationUuid": "ccccdddd-1111",
}


def _grant(token: str) -> str:
    return json.dumps({"claudeAiOauth": {"accessToken": "a", "refreshToken": token}})


def test_host_quota_cli_refuses_remote_repo_exclusions(mocker) -> None:
    from jailbee.cli import app
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    mocker.patch(
        "jailbee.remote_ssh.repo_scope.scope_for_session",
        return_value=RemoteRepoScope(frozenset({"hidden"})),
    )

    result = CliRunner().invoke(app, ["quota"])

    assert result.exit_code == 2
    assert "unavailable when remote repository exclusions are active" in result.output


def test_host_quota_cli_lists_current_account_windows(mocker) -> None:
    from jailbee.cli import app
    from jailbee.quota import AccountQuota

    instant = datetime(2026, 12, 3, tzinfo=UTC)
    mocker.patch("jailbee.cli._load_or_exit", return_value=object())
    mocker.patch("jailbee.cli._load_global", return_value=object())
    mocker.patch(
        "jailbee.quota.collect",
        return_value=[
            AccountQuota(
                "claude",
                "dev@example.test",
                "work",
                ("repo",),
                ("repo-feature",),
                instant,
                (quota_records.QuotaWindow("five_hour", 91, instant),),
            )
        ],
    )
    mocker.patch("jailbee.incus.Incus")

    result = CliRunner().invoke(app, ["quota"])

    assert result.exit_code == 0, result.output
    assert "claude dev (dev@example.test) (observed 2026-12-03 00:00 UTC)" in result.output
    assert "five_hour: 91% used" in result.output


def test_quota_is_shared_command() -> None:
    from jailbee.cli_context import wrong_side_message

    assert wrong_side_message("quota", "container") is None


def test_collect_uses_latest_account_record_then_drops_expired_windows(
    tmp_path: Path, mocker
) -> None:
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared", credential_group="work")
    gcfg = GlobalConfig.model_validate({"credentials": {"group": "work"}})
    holder = groups.group_dir("claude", "work")
    holder.mkdir(parents=True, exist_ok=True)
    (holder / CREDENTIAL_FILE).write_text(_grant("refresh-token"))
    home = cfg.shared_dir / "claude"
    fingerprint = quota_records.fingerprint_token("refresh-token")
    assert fingerprint is not None
    old = {
        "session_id": SID,
        "observed_at": "2026-12-02T00:00:00+00:00",
        "grant_fingerprint": fingerprint,
        "windows": [
            {"name": "five_hour", "used_percentage": 82, "resets_at": 1796400000},
            {"name": "seven_day", "used_percentage": 55, "resets_at": 1797000000},
        ],
    }
    newest = {**old, "observed_at": "2026-12-03T00:00:00+00:00", "windows": [old["windows"][1]]}
    directory = home.joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    (directory / f"{SID}.json").write_text(json.dumps(old))
    (directory / f"{SID[:-1]}0.json").write_text(json.dumps(newest))
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = [
        type(
            "OverviewRow",
            (),
            {
                "holder": holder,
                "slot": type(
                    "Slot", (), {"live": True, "email": "work@corp.com", "name": "work@corp.com"}
                )(),
                "group": "work",
                "agent": "claude",
                "repos": ("repo",),
                "containers": ("repo-a",),
                "account": "work@corp.com",
            },
        )()
    ]
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])

    records = quota.collect(cfg, gcfg, mocker.MagicMock(), now=datetime(2026, 12, 3, tzinfo=UTC))

    assert len(records) == 1
    assert records[0].windows == (
        quota_records.QuotaWindow("seven_day", 55.0, datetime.fromtimestamp(1797000000, UTC)),
    )


def test_parse_record_converts_epoch_resets_and_keeps_unknown_window_absent() -> None:
    record = quota_records.parse_record(
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "grant_fingerprint": "a" * 64,
                "windows": [
                    {
                        "name": "five_hour",
                        "used_percentage": 91,
                        "resets_at": 1795948800,
                    }
                ],
                "extra": "ignored",
            }
        )
    )

    assert record is not None
    assert record.session_id == SID
    assert record.observed_at == datetime(2026, 12, 3, tzinfo=UTC)
    assert record.grant_fingerprint == "a" * 64
    assert record.windows == (
        quota_records.QuotaWindow("five_hour", 91.0, datetime(2026, 11, 29, 10, 40, tzinfo=UTC)),
    )


def test_parse_record_refuses_unsafe_or_malformed_records() -> None:
    for value in (
        b"{",
        b"[]",
        json.dumps({"session_id": "../../etc", "windows": []}),
        json.dumps({"session_id": SID, "observed_at": "2026-12-03T00:00:00", "windows": []}),
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "grant_fingerprint": "secret",
                "windows": [],
            }
        ),
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "windows": [{"name": "five_hour", "used_percentage": 101, "resets_at": 1}],
            }
        ),
    ):
        assert quota_records.parse_record(value) is None


def test_scoped_collection_does_not_load_or_probe_other_repositories(tmp_path, mocker):
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    other = tmp_path / "other"
    other.mkdir()
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = []
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[("hidden", other)])
    load = mocker.patch("jailbee.config.load_repo_config")
    fetch = mocker.patch("jailbee.litellm_quota.http_fetch")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    assert quota.collect(cfg, GlobalConfig(), incus, prefixes={cfg.container_prefix}) == []
    load.assert_not_called()
    fetch.assert_not_called()


def test_codex_quota_uses_host_account_and_cheapest_subscription_route(tmp_path, mocker):
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView

    cfg = make_cfg(tmp_path / "repo")
    config = LiteLLMConfig(enabled=True)
    mocker.patch.object(type(cfg), "litellm_view", return_value=LiteLLMRepoView(config=config))
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = []
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    mocker.patch("jailbee.litellm_state.known_port", return_value=4000)
    key = tmp_path / "key"
    key.write_text("secret")
    mocker.patch("jailbee.litellm_state.master_key_path", return_value=key)
    fetch = mocker.patch(
        "jailbee.litellm_quota.http_fetch",
        return_value={
            "llm_provider-x-codex-primary-window-minutes": "300",
            "llm_provider-x-codex-primary-used-percent": "42",
            "llm_provider-x-codex-primary-reset-at": "1797000000",
        },
    )
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    incus.network_get.return_value = "10.0.0.254/24"
    incus.exec.return_value = "a" * 64
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert len(rows) == 1
    assert rows[0].agent == "codex" and rows[0].account == "default"
    assert rows[0].windows[0].used_percentage == 42
    fetch.assert_called_once_with("http://10.0.0.2:4000", "secret", "jb.codex.cheap")


def test_switched_grant_does_not_inherit_old_account_quota(tmp_path, mocker):
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared", credential_group="work")
    holder = groups.group_dir("claude", "work")
    holder.mkdir(parents=True, exist_ok=True)
    (holder / CREDENTIAL_FILE).write_text(_grant("new-token"))
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    (directory / f"{SID}.json").write_text(
        json.dumps(
            {
                "session_id": SID,
                "observed_at": "2026-12-03T00:00:00+00:00",
                "grant_fingerprint": quota_records.fingerprint_token("old-token"),
                "windows": [{"name": "seven_day", "used_percentage": 91, "resets_at": 1797000000}],
            }
        )
    )
    row = type(
        "Row",
        (),
        {
            "holder": holder,
            "slot": type("Slot", (), {"live": True, "email": "new@example.test", "name": "new"})(),
            "group": "work",
            "agent": "claude",
            "repos": (),
            "containers": (),
        },
    )()
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = [row]
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    assert quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC)) == []


def _live_quota_setup(tmp_path, mocker):
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView

    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared", credential_group="work")
    mocker.patch.object(
        type(cfg), "litellm_view", return_value=LiteLLMRepoView(config=LiteLLMConfig(enabled=True))
    )
    holder = groups.group_dir("claude", "work")
    holder.mkdir(parents=True, exist_ok=True)
    (holder / CREDENTIAL_FILE).write_text(_grant("token"))
    row = type(
        "Row",
        (),
        {
            "holder": holder,
            "slot": type(
                "Slot", (), {"live": True, "email": "native@example.test", "name": "native"}
            )(),
            "group": "work",
            "agent": "claude",
            "repos": (cfg.container_prefix,),
            "containers": ("native", "proxy", "foreign"),
        },
    )()
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = [row]
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    mocker.patch("jailbee.litellm_state.known_port", return_value=4000)
    key = tmp_path / "key"
    key.write_text("secret")
    mocker.patch("jailbee.litellm_state.master_key_path", return_value=key)
    fetch = mocker.patch(
        "jailbee.litellm_quota.http_fetch",
        return_value={
            "llm_provider-x-codex-primary-window-minutes": "10080",
            "llm_provider-x-codex-primary-used-percent": "42",
            "llm_provider-x-codex-primary-reset-at": "1797000000",
        },
    )
    incus = mocker.MagicMock()
    incus.exec.return_value = "a" * 64
    incus.network_get.return_value = "10.0.0.254/24"
    incus.list_containers.return_value = [
        {"name": "jailbee-litellm", "status": "Running"},
        {
            "name": "native",
            "profiles": [cfg.container_prefix + "-base"],
            "config": {"user.jailbee.orchestration.runner": '{"agent":"claude"}'},
        },
        {
            "name": "proxy",
            "profiles": [cfg.container_prefix + "-base"],
            "config": {
                "user.jailbee.orchestration.runner": '{"agent":"claude-jb","profile":"codex"}'
            },
        },
        {
            "name": "foreign",
            "profiles": ["unknown-base"],
            "config": {
                "user.jailbee.orchestration.runner": '{"agent":"claude-jb","profile":"codex"}'
            },
        },
    ]
    return cfg, directory, fetch, incus


def _write_sample(directory, session, observed, reset):
    (directory / f"{session}.json").write_text(
        json.dumps(
            {
                "session_id": session,
                "observed_at": observed,
                "grant_fingerprint": quota_records.fingerprint_token("token"),
                "windows": [{"name": "seven_day", "used_percentage": 60, "resets_at": reset}],
            }
        )
    )


def test_new_session_without_windows_does_not_hide_account_quota(tmp_path, mocker):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = OSError("proxy unavailable")
    _write_sample(directory, SID, "2026-12-01T00:00:00+00:00", 1797000000)
    (directory / (SID[:-1] + "0.json")).write_text(
        json.dumps(
            {
                "session_id": SID[:-1] + "0",
                "observed_at": "2026-12-02T00:00:00+00:00",
                "grant_fingerprint": quota_records.fingerprint_token("token"),
                "windows": [],
            }
        )
    )
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert len(rows) == 1
    assert rows[0].observed_at == datetime(2026, 12, 1, tzinfo=UTC)
    assert rows[0].windows[0].used_percentage == 60


def test_stale_session_rerender_cannot_replace_fresher_account_reading(tmp_path, mocker):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = OSError("proxy unavailable")
    clock = mocker.patch("jailbee.quota_records.datetime")
    clock.fromisoformat.side_effect = datetime.fromisoformat
    clock.fromtimestamp.side_effect = datetime.fromtimestamp
    home = directory.parent.parent
    old = {
        "session_id": SID,
        "rate_limits": {"seven_day": {"used_percentage": 60, "resets_at": 1797000000}},
    }
    clock.now.return_value = datetime(2026, 12, 1, tzinfo=UTC)
    quota_records.write_record(
        home, old, grant_fingerprint=quota_records.fingerprint_token("token")
    )
    newer = {
        "session_id": SID[:-1] + "0",
        "rate_limits": {"seven_day": {"used_percentage": 70, "resets_at": 1797000000}},
    }
    clock.now.return_value = datetime(2026, 12, 2, tzinfo=UTC)
    quota_records.write_record(
        home, newer, grant_fingerprint=quota_records.fingerprint_token("token")
    )
    clock.now.return_value = datetime(2026, 12, 3, tzinfo=UTC)
    quota_records.write_record(
        home, old, grant_fingerprint=quota_records.fingerprint_token("token")
    )
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert len(rows) == 1
    assert rows[0].observed_at == datetime(2026, 12, 2, tzinfo=UTC)
    assert rows[0].windows[0].used_percentage == 70


@pytest.mark.parametrize("component", ["jailbee", "quota"])
def test_collect_rejects_symlinked_quota_directories(tmp_path, mocker, component):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = OSError("proxy unavailable")
    _write_sample(directory, SID, "2026-12-01T00:00:00+00:00", 1797000000)
    source = directory if component == "quota" else directory.parent
    moved = tmp_path / "container-controlled"
    source.rename(moved)
    source.symlink_to(moved, target_is_directory=True)
    assert quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC)) == []


def test_collect_bounds_files_read_per_holder(tmp_path, mocker, monkeypatch):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = OSError("proxy unavailable")
    monkeypatch.setattr(quota_records, "MAX_FILES", 3, raising=False)
    for i in range(10):
        _write_sample(directory, SID[:-1] + str(i), "2026-12-01T00:00:00+00:00", 1797000000)
    read = mocker.spy(quota_records, "read_record")
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert len(rows) == 1
    assert read.call_count == 3


def test_collect_assigns_only_actual_runner_members(tmp_path, mocker):
    cfg, directory, _, incus = _live_quota_setup(tmp_path, mocker)
    _write_sample(directory, SID, "2026-12-02T00:00:00+00:00", 1797000000)
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    by_agent = {row.agent: row for row in rows}
    assert by_agent["claude"].containers == ("native",)
    assert by_agent["codex"].containers == ("proxy",)
    assert by_agent["codex"].windows[0].name == "seven_day"


def test_collect_keeps_native_quota_when_proxy_fails(tmp_path, mocker):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    _write_sample(directory, SID, "2026-12-02T00:00:00+00:00", 1797000000)
    fetch.side_effect = OSError("proxy unavailable")
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert [(row.agent, row.windows[0].used_percentage) for row in rows] == [("claude", 60)]
    fetch.assert_called_once()


def test_collect_does_not_resurrect_older_window_when_newest_expired(tmp_path, mocker):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = OSError("proxy unavailable")
    _write_sample(directory, SID, "2026-12-01T00:00:00+00:00", 1797000000)
    _write_sample(directory, SID[:-1] + "0", "2026-12-02T00:00:00+00:00", 1796000000)
    assert quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC)) == []


def test_container_default_proxy_agent_uses_proxy_quota(mocker, monkeypatch):
    monkeypatch.setenv("JAILBEE_DEFAULT_AGENT", "claude-jb")
    monkeypatch.delenv("JAILBEE_LITELLM_PROFILE", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    proxy = mocker.patch("jailbee.litellm_quota.quota", return_value=7)
    result = CliRunner().invoke(container_app, ["quota"])
    assert result.exit_code == 7
    proxy.assert_called_once_with(profile=None, as_json=False)


def test_override_group_includes_host_known_repo(tmp_path, mocker):
    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    row = __import__("jailbee.accounts.overview", fromlist=["build"]).build().rows[0]
    row.repos = ()
    fetch.side_effect = OSError()
    _write_sample(directory, SID, "2026-12-02T00:00:00+00:00", 1797000000)
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert rows[0].repos == (cfg.container_prefix,)


def test_codex_quota_reads_rate_limit_error_headers(tmp_path, mocker):
    import urllib.error

    cfg, _, fetch, incus = _live_quota_setup(tmp_path, mocker)
    fetch.side_effect = urllib.error.HTTPError(
        "http://proxy",
        429,
        "limited",
        {
            "llm_provider-x-codex-primary-window-minutes": "300",
            "llm_provider-x-codex-primary-used-percent": "100",
            "llm_provider-x-codex-primary-reset-at": "1797000000",
        },
        None,
    )
    rows = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert [(r.agent, r.windows[0].used_percentage) for r in rows] == [("codex", 100)]


def test_collect_keeps_same_email_different_organizations_separate(tmp_path, mocker):
    from jailbee.accounts.models import Identity, Slot
    from jailbee.accounts.overview import Row

    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    rows = []
    for i, org in enumerate(("aaaaaaaa-first", "aaaaaaaa-second")):
        holder = tmp_path / org
        holder.mkdir()
        (holder / CREDENTIAL_FILE).write_text(_grant(org))
        session = SID[:-1] + str(i)
        (directory / (session + ".json")).write_text(
            json.dumps(
                {
                    "session_id": session,
                    "observed_at": "2026-12-03T00:00:00+00:00",
                    "grant_fingerprint": quota_records.fingerprint_token(org),
                    "windows": [
                        {"name": "seven_day", "used_percentage": 40 + i, "resets_at": 1797000000}
                    ],
                }
            )
        )
        rows.append(
            Row(
                "claude",
                Slot("same@example.test#aaaaaaaa~live", holder, True),
                "same",
                None,
                holder,
                identity=Identity("same@example.test", org),
            )
        )
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = rows
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    result = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert [(r.account, r.windows[0].used_percentage) for r in result] == [
        ("same@example.test#aaaaaaaa-first", 40),
        ("same@example.test#aaaaaaaa-second", 41),
    ]


def test_collect_combines_live_grants_for_one_full_identity(tmp_path, mocker):
    from jailbee.accounts.models import Identity, Slot
    from jailbee.accounts.overview import Row

    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    rows = []
    for i, token in enumerate(("first", "second")):
        holder = tmp_path / token
        holder.mkdir()
        (holder / CREDENTIAL_FILE).write_text(_grant(token))
        session = SID[:-1] + str(i)
        (directory / (session + ".json")).write_text(
            json.dumps(
                {
                    "session_id": session,
                    "observed_at": f"2026-12-0{2 + i}T00:00:00+00:00",
                    "grant_fingerprint": quota_records.fingerprint_token(token),
                    "windows": [
                        {"name": "seven_day", "used_percentage": 40 + i, "resets_at": 1797000000}
                    ],
                }
            )
        )
        rows.append(
            Row(
                "claude",
                Slot("same@example.test#aaaaaaaa" + ("~live" if i else ""), holder, True),
                "group" + str(i),
                None,
                holder,
                ("repo" + str(i),),
                (),
                identity=Identity("same@example.test", "aaaaaaaa-full"),
            )
        )
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = rows
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    result = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert len(result) == 1
    assert result[0].account == "same@example.test#aaaaaaaa"
    assert result[0].repos == ("repo0", "repo1")
    assert result[0].windows[0].used_percentage == 41


def test_newest_unknown_or_expired_across_grants_suppresses_old_quota(tmp_path, mocker):
    from jailbee.accounts.models import Identity, Slot
    from jailbee.accounts.overview import Row

    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    rows = []
    for i, token in enumerate(("old", "new")):
        holder = tmp_path / token
        holder.mkdir()
        (holder / CREDENTIAL_FILE).write_text(_grant(token))
        rows.append(
            Row(
                "claude",
                Slot("same@example.test#org", holder, True),
                "g",
                None,
                holder,
                identity=Identity("same@example.test", "org"),
            )
        )
        session = SID[:-1] + str(i)
        (directory / (session + ".json")).write_text(
            json.dumps(
                {
                    "session_id": session,
                    "observed_at": f"2026-12-0{2 + i}T00:00:00+00:00",
                    "grant_fingerprint": quota_records.fingerprint_token(token),
                    "windows": [
                        {
                            "name": "seven_day",
                            "used_percentage": 60,
                            "resets_at": 1797000000 if i == 0 else 1796000000,
                        }
                    ],
                }
            )
        )
    mocker.patch("jailbee.accounts.overview.build").return_value.rows = rows
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    assert quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC)) == []
    newest = directory / (SID[:-1] + "1.json")
    record = json.loads(newest.read_text())
    record["windows"] = []
    newest.write_text(json.dumps(record))
    assert quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC)) == []


def test_collect_reads_real_holder_identities_across_groups(tmp_path, mocker, monkeypatch):
    from jailbee.accounts.adapters.claude import write_account_note

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    directory = (cfg.shared_dir / "claude").joinpath(*quota_records.QUOTA_DIR)
    directory.mkdir(parents=True)
    for i, org in enumerate(("aaaaaaaa-first", "aaaaaaaa-first", "aaaaaaaa-second")):
        holder = groups.group_dir("claude", "group" + str(i))
        holder.mkdir(parents=True)
        token = "token" + str(i)
        raw = _grant(token)
        (holder / CREDENTIAL_FILE).write_text(raw)
        write_account_note(
            holder, {"emailAddress": "same@example.test", "organizationUuid": org}, raw
        )
        session = SID[:-1] + str(i)
        (directory / (session + ".json")).write_text(
            json.dumps(
                {
                    "session_id": session,
                    "observed_at": f"2026-12-0{1 + i}T00:00:00+00:00",
                    "grant_fingerprint": quota_records.fingerprint_token(token),
                    "windows": [
                        {"name": "seven_day", "used_percentage": 40 + i, "resets_at": 1797000000}
                    ],
                }
            )
        )
    mocker.patch("jailbee.accounts.engine.registered_repos", return_value=[])
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    result = quota.collect(cfg, GlobalConfig(), incus, now=datetime(2026, 12, 3, tzinfo=UTC))
    assert [(row.account, row.windows[0].used_percentage) for row in result] == [
        ("same@example.test#aaaaaaaa-first", 41),
        ("same@example.test#aaaaaaaa-second", 42),
    ]


def test_codex_collect_cache_and_passive_reads(tmp_path, mocker, monkeypatch):
    from datetime import timedelta

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg, _, fetch, incus = _live_quota_setup(tmp_path, mocker)
    instant = datetime(2026, 12, 3, tzinfo=UTC)
    assert quota.collect(cfg, GlobalConfig(), incus, now=instant, probe_codex=False) == []
    fetch.assert_not_called()
    first = quota.collect(cfg, GlobalConfig(), incus, now=instant)
    second = quota.collect(cfg, GlobalConfig(), incus, now=instant + timedelta(minutes=5))
    passive = quota.collect(
        cfg, GlobalConfig(), incus, now=instant + timedelta(minutes=20), probe_codex=False
    )
    assert first == second == passive
    assert first[0].agent == "codex"
    fetch.assert_called_once()
    quota.collect(cfg, GlobalConfig(), incus, now=instant + timedelta(minutes=20))
    assert fetch.call_count == 2


def test_codex_collect_drops_stale_login_measurements_and_session_attribution(tmp_path, mocker):
    import subprocess
    import sys
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.incus import IncusError
    from jailbee.litellm import container_sync_payload
    from tests.web_fakes import container, repo_group

    cfg, directory, fetch, incus = _live_quota_setup(tmp_path, mocker)
    auth = tmp_path / "auth.json"

    def write_login(account, token="refresh"):
        auth.write_text(
            json.dumps(
                {
                    "access_token": f"access-{token}",
                    "refresh_token": token,
                    "id_token": f"id-{token}",
                    "account_id": account,
                    "expires_at": 1797000000,
                }
            )
        )

    def proxy_exec(name, cmd, **kwargs):
        assert name == "jailbee-litellm"
        assert cmd[-1].endswith("/default/auth/auth.json")
        return subprocess.check_output([sys.executable, *cmd[1:-1], str(auth)], text=True)

    incus.exec.side_effect = proxy_exec
    write_login("first-login")
    instant = datetime(2026, 12, 3, tzinfo=UTC)
    _write_sample(directory, SID, "2026-12-02T00:00:00+00:00", 1797000000)
    payload = container_sync_payload(incus, GlobalConfig(), view=cfg.litellm_view())
    assert payload is not None
    launch_url = payload["json"]["profiles"]["codex"]["base_url"]
    launch = quota_records.proxy_fingerprint(launch_url, "secret")
    assert launch
    proxy = SessionMark("idle", session_id=SID, quota_grant=("claude-jb", "codex", launch))
    native = replace(
        proxy,
        session_id=SID[:-1] + "0",
        quota_grant=("claude", "claude", quota_records.fingerprint_token("token")),
    )
    group = repo_group(
        cfg.container_prefix,
        container(
            "native",
            agent_status=(AgentSummary("claude", "idle", None, None, 2, sessions=(proxy, native)),),
        ),
    )

    def collect(probe, *, at=instant):
        rows = quota.collect(
            cfg, GlobalConfig(), incus, now=at, probe_codex=probe, session_evidence=True
        )
        quota.annotate_session_accounts([group], rows)
        marks = group.containers[0].agent_status[0].sessions
        return {r.agent: r for r in rows}, [mark.quota_account for mark in marks]

    def refreshing_fetch(*args):
        write_login("first-login", "rotated-in-probe")
        return fetch.return_value

    fetch.side_effect = refreshing_fetch
    rows, accounts = collect(True)
    assert "codex" in rows
    assert rows["codex"].windows[0].used_percentage == 42
    assert rows["codex"].containers == ("proxy",)  # Default membership is not live attribution.
    assert rows["codex"].session_grants == ((f"{cfg.container_prefix}/codex", launch),)
    assert accounts == [rows["codex"].key, rows["claude"].key]
    write_login("first-login", "rotated-after-probe")
    cached, cached_accounts = collect(False)
    assert cached == rows
    assert cached_accounts == accounts
    fetch.assert_called_once()

    info = group.containers[0]
    summary = info.agent_status[0]
    info.agent_status = (replace(summary, sessions=(replace(proxy, quota_grant=None), native)),)
    assert collect(False)[1] == [None, rows["claude"].key]
    wrong_profile = replace(proxy, quota_grant=("claude-jb", "other-profile", launch))
    info.agent_status = (replace(summary, sessions=(wrong_profile, native)),)
    assert collect(False)[1] == [None, rows["claude"].key]
    # The same reader can be reopened under a different runner while another
    # session on the same container keeps its original account.
    info.agent_status = (replace(summary, sessions=(replace(native, session_id=SID), native)),)
    assert collect(False)[1] == [rows["claude"].key, rows["claude"].key]
    info.agent_status = (summary,)

    # The proxy endpoint and key survive re-login; the previous readings do not.
    write_login("second-login", "rotated-after-probe")
    rows, _ = collect(False)
    assert rows["codex"].windows == ()
    fetch.assert_called_once()

    # Relogin during an explicit probe: don't label its response with either login.
    def switched_fetch(*args):
        write_login("third-login")
        return fetch.return_value

    fetch.side_effect = switched_fetch
    assert set(collect(True)[0]) == {"claude"}
    assert collect(False)[0]["codex"].windows == ()

    fetch.side_effect = None
    fetch.return_value["llm_provider-x-codex-primary-used-percent"] = "73"
    rows, _ = collect(True, at=instant + timedelta(minutes=1))
    assert rows["codex"].windows[0].used_percentage == 73
    assert (
        collect(False, at=instant + timedelta(minutes=1))[0]["codex"].windows
        == rows["codex"].windows
    )

    incus.exec.side_effect = IncusError("proxy unavailable")
    fetch.reset_mock()
    for probe in (False, True):
        offline, accounts = collect(probe, at=instant + timedelta(minutes=20))
        assert "codex" in offline
        assert offline["codex"].windows == rows["codex"].windows
        assert offline["codex"].observed_at == rows["codex"].observed_at
        assert offline["codex"].session_grants == ()
        assert accounts == [None, rows["claude"].key]
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "reason", ["another-repo", "stopped", "another-native-grant", "ambiguous-owner"]
)
def test_native_session_attribution_requires_matching_live_grant(reason):
    from dataclasses import replace

    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group

    account_grant = quota_records.fingerprint_token("holder")
    session_grant = quota_records.fingerprint_token(
        "old-holder" if reason == "another-native-grant" else "holder"
    )
    row = quota.AccountQuota(
        "claude",
        "native",
        None,
        ("other" if reason == "another-repo" else "repo",),
        ("box",),
        datetime(2026, 12, 3, tzinfo=UTC),
        (),
        session_grants=(("box", account_grant),),
    )
    mark = SessionMark("idle", session_id=SID, quota_grant=("claude", "claude", session_grant))
    info = container(
        "box",
        state="Stopped" if reason == "stopped" else "Running",
        agent_status=(AgentSummary("claude", "idle", None, None, 1, sessions=(mark,)),),
    )

    rows = [row, replace(row, account="other")] if reason == "ambiguous-owner" else [row]
    quota.annotate_session_accounts([repo_group("repo", info)], rows)

    assert info.agent_status[0].sessions[0].quota_account is None


def test_concurrent_codex_collects_share_probe(tmp_path, mocker, monkeypatch):
    import concurrent.futures
    import threading

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg, _, fetch, incus = _live_quota_setup(tmp_path, mocker)
    original = fetch.return_value
    started = threading.Event()
    release = threading.Event()

    def blocking_fetch(*args):
        started.set()
        assert release.wait(scaled(3))
        return original

    fetch.side_effect = blocking_fetch
    instant = datetime(2026, 12, 3, tzinfo=UTC)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(quota.collect, cfg, GlobalConfig(), incus, now=instant)
        assert started.wait(scaled(3))
        second = pool.submit(quota.collect, cfg, GlobalConfig(), incus, now=instant)
        release.set()
        assert first.result(timeout=scaled(3))
        assert second.result(timeout=scaled(3))
    assert fetch.call_count == 1
