from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from jailbee.config import ConfigError, load_config
from jailbee.config.local_layer import local_config_path
from jailbee.config.models_orchestration import (
    AgentsRunnerLayers,
    GrantableConfig,
    OrchestrationHostConfig,
    OrchestrationProfile,
    OrchestrationView,
    RepoOrchestration,
    build_view,
)
from jailbee.global_config import GlobalConfig
from jailbee.orchestration.runner import Runner
from tests.conftest import make_cfg


@pytest.mark.parametrize(
    "follow",
    [
        {"wake_on": ["msg:made-up"]},
        {"wake_on": ["done,question"]},
        {"quiet_after": "0"},
        {"quiet_after": "never"},
        {"digest": "-1m"},
        {"digest": "0h"},
    ],
)
def test_follow_rejects_invalid_wake_tokens_and_intervals(follow):
    with pytest.raises(ValidationError):
        RepoOrchestration.model_validate({"follow": follow})


@pytest.mark.parametrize(
    "action, self_action, timeout",
    [("off", "fresh", 45), ("compact", "off", "1h"), ("fresh", "none", "5m")],
)
def test_repo_checkpoint_loads_yaml(repo_and_global, action, self_action, timeout):
    _, repo_path, _ = repo_and_global
    repo_path.write_text(
        f"orchestration:\n  checkpoint:\n    action: {action}\n"
        f"    self_action: {self_action}\n    timeout: {timeout}\n"
    )
    policy = load_config(repo_path).orchestration_view().repo.checkpoint
    assert (policy.action, policy.self_action, policy.timeout) == (
        action,
        self_action,
        str(timeout),
    )


def _waits(policy):
    return (policy.response_timeout_seconds, policy.completion_timeout_seconds)


def test_repo_checkpoint_defaults():
    policy = RepoOrchestration().checkpoint
    assert (policy.action, policy.self_action) == ("fresh", "compact")
    assert _waits(policy) == (600, 1800)
    assert policy.max_attempts == 3
    assert policy.timeout_seconds == 1800


@pytest.mark.parametrize(
    "block, expected",
    [
        ({"response_timeout": "2m"}, (120, 1800)),
        ({"completion_timeout": "1h"}, (600, 3600)),
        ({"response_timeout": 45, "completion_timeout": 90}, (45, 90)),
        ({"timeout": "1h"}, (3600, 3600)),
        ({"timeout": "1h", "response_timeout": "2m"}, (120, 3600)),
        ({"timeout": "1h", "completion_timeout": "2m"}, (3600, 120)),
        ({"timeout": "1h", "response_timeout": "2m", "completion_timeout": "3m"}, (120, 180)),
        ({"timeout": "30m"}, (1800, 1800)),
        ({"timeout": None}, (600, 1800)),
        ({"max_attempts": 5}, (600, 1800)),
    ],
)
def test_checkpoint_durations_fall_back_to_explicit_legacy_timeout(block, expected):
    policy = RepoOrchestration.model_validate({"checkpoint": block}).checkpoint
    assert _waits(policy) == expected


@pytest.mark.parametrize(
    "block, expected",
    [({}, (600, 1800)), ({"timeout": "30m"}, (1800, 1800)), ({"timeout": "1h"}, (3600, 3600))],
)
def test_checkpoint_fallback_survives_copies_and_round_trips(block, expected):
    repo = RepoOrchestration.model_validate({"checkpoint": block})
    copies = [
        repo.model_copy(),
        repo.model_copy(deep=True),
        RepoOrchestration.model_validate(repo.model_dump()),
        RepoOrchestration.model_validate(repo.model_dump(exclude_unset=True)),
        RepoOrchestration.model_validate(repo.model_dump(exclude_defaults=True)),
        RepoOrchestration.model_validate_json(repo.model_dump_json()),
    ]
    assert [_waits(c.checkpoint) for c in copies] == [expected] * len(copies)


def test_checkpoint_max_attempts_is_configurable():
    policy = RepoOrchestration.model_validate({"checkpoint": {"max_attempts": 1}}).checkpoint
    assert policy.max_attempts == 1


@pytest.mark.parametrize(
    "body, expected",
    [
        ("{}", (600, 1800, 3)),
        ("{timeout: 30m}", (1800, 1800, 3)),
        ("{timeout: 3600, completion_timeout: 2h, max_attempts: 2}", (3600, 7200, 2)),
    ],
)
def test_checkpoint_waits_survive_config_layers(repo_and_global, body, expected):
    _, repo_path, global_path = repo_and_global
    _write(global_path, {"orchestration": {"profiles": {"p": {}}}})
    repo_path.write_text(f"container_prefix: myrepo\norchestration:\n  checkpoint: {body}\n")
    _write(local_config_path("myrepo"), {"orchestration": {"default_profile": "p"}})
    cfg = load_config(repo_path)
    policy = cfg.model_copy(deep=True).orchestration_view().repo.checkpoint
    assert (*_waits(policy), policy.max_attempts) == expected


@pytest.mark.parametrize(
    "key, value",
    [
        ("action", "restart"),
        ("action", True),
        ("timeout", "off"),
        ("timeout", "15d"),
        ("timeout", "0m"),
        ("timeout", -1),
        ("timeout", False),
        *[
            (key, value)
            for key in ("response_timeout", "completion_timeout")
            for value in ("off", "15d", "0m", 0, -1, False, True, 1.5)
        ],
        *[("max_attempts", value) for value in (0, -1, True, False, "3", 2.0, 1.5, None)],
    ],
)
def test_repo_checkpoint_rejects_invalid_values(key, value):
    with pytest.raises(ValidationError, match=rf"checkpoint\.{key}"):
        RepoOrchestration.model_validate({"checkpoint": {key: value}})


def test_idle_threshold_is_positive_and_configurable():
    assert RepoOrchestration().idle_after_seconds == 900
    assert RepoOrchestration(idle_after_seconds=60).idle_after_seconds == 60
    for value in (0, -1):
        with pytest.raises(ValidationError):
            RepoOrchestration(idle_after_seconds=value)


def test_message_retention_defaults_to_thirty_days_and_is_positive():
    assert RepoOrchestration().message_retention_days == 30
    assert RepoOrchestration(message_retention_days=7).message_retention_days == 7
    for value in (0, -1):
        with pytest.raises(ValidationError):
            RepoOrchestration(message_retention_days=value)


def test_publish_config_blocks():
    profile = OrchestrationProfile.model_validate({"publish": {"issues": ["comment"]}})
    assert profile.publish.issues == ["comment"]
    assert RepoOrchestration(publish=False).publish is False
    with pytest.raises(ValidationError):
        OrchestrationProfile.model_validate({"publish": {"unknown": True}})


def test_project_config_round_trips_and_validates_board_rights():
    profile = OrchestrationProfile.model_validate(
        {"publish": {"projects": [{"board": "Org/3", "actions": ["set", "remove", "set"]}]}}
    )
    assert profile.publish is not None
    rights = profile.publish.to_rights()
    assert rights.covers_project("project_clear", "org/3")
    assert rights.covers_project("project_remove", "org/3")
    assert OrchestrationProfile.model_validate(profile.model_dump()).publish.to_rights() == rights
    repo = RepoOrchestration.model_validate({"publish": profile.publish.model_dump()})
    assert repo.publish.to_rights() == rights
    for entry in [
        {"board": "org/*", "actions": ["set"]},
        {"board": "org/3", "actions": ["clear"]},
    ]:
        with pytest.raises(ValidationError):
            OrchestrationProfile.model_validate({"publish": {"projects": [entry]}})


def test_profile_defaults_match_grant_defaults():
    p = OrchestrationProfile()
    assert (p.max_running_children, p.operations, p.grantable.mounts) == (
        4,
        ["destroy", "import", "message", "refresh", "restart", "rights", "spawn", "stop"],
        [],
    )


def test_profile_accepts_default_runner():
    p = OrchestrationProfile.model_validate(
        {"default_runner": {"agent": "claude-jb", "profile": "grok", "model": "sonnet"}}
    )
    assert p.default_runner == Runner(agent="claude-jb", profile="grok", model="sonnet")


def test_profile_default_runner_defaults_to_none():
    assert OrchestrationProfile().default_runner is None


def test_unknown_operation_rejected():
    with pytest.raises(ValidationError, match="fly"):
        OrchestrationProfile(operations=["spawn", "message", "fly"])


def test_operations_must_include_spawn_and_message():
    with pytest.raises(ValidationError, match="message"):
        OrchestrationProfile(operations=["spawn"])


def test_default_profile_must_exist():
    with pytest.raises(ValidationError, match="nope"):
        OrchestrationHostConfig(profiles={}, default_profile="nope")


def test_partial_context_skips_default_profile_check():
    cfg = OrchestrationHostConfig.model_validate(
        {"default_profile": "nope"}, context={"partial": True}
    )
    assert cfg.default_profile == "nope"


def test_bad_profile_name():
    with pytest.raises(ValidationError):
        OrchestrationHostConfig(profiles={"Bad Name": {}})


def test_grantable_egress_validated():
    with pytest.raises(ValidationError, match="egress"):
        GrantableConfig(egress=["not a valid entry!!"])


def test_repo_egress_validated_and_extra_forbidden():
    with pytest.raises(ValidationError):
        RepoOrchestration(egress=["not a valid entry!!"])
    with pytest.raises(ValidationError):
        RepoOrchestration.model_validate({"bogus": 1})


def test_view_default():
    v = OrchestrationView()
    assert (dict(v.profiles), v.default_profile, v.repo) == ({}, None, RepoOrchestration())


def test_global_config_accepts_orchestration_block():
    g = GlobalConfig.model_validate(
        {
            "orchestration": {
                "profiles": {"bugfixer": {"max_running_children": 5}},
                "default_profile": "bugfixer",
            }
        }
    )
    assert g.orchestration.profiles["bugfixer"].max_running_children == 5


def test_orchestration_is_a_host_level_key():
    from jailbee.config.common import _HOST_LEVEL_KEYS

    assert "orchestration" in _HOST_LEVEL_KEYS


def test_local_layer_peels_rather_than_refuses_orchestration():
    from jailbee.config.local_layer import split_local_raw

    overlay, _ = split_local_raw({"orchestration": {"default_profile": None}}, "/tmp/x.yaml")
    assert "orchestration" not in overlay


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


@pytest.fixture
def repo_and_global(tmp_path, mocker, monkeypatch):
    repo_root = tmp_path / "myrepo"
    (repo_root / ".jailbee").mkdir(parents=True)
    (repo_root / ".git").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    global_path = home / ".config" / "jailbee" / "global.yaml"
    repo_path = repo_root / ".jailbee" / "config.yaml"
    return repo_root, repo_path, global_path


def test_profiles_from_global_reach_the_view(repo_and_global):
    _, repo_path, global_path = repo_and_global
    _write(
        global_path,
        {
            "orchestration": {
                "profiles": {"bugfixer": {"max_running_children": 5}},
                "default_profile": "bugfixer",
            }
        },
    )
    _write(repo_path, {})
    view = load_config(repo_path).orchestration_view()
    assert view.default_profile == "bugfixer"
    assert view.profiles["bugfixer"].max_running_children == 5


@pytest.mark.parametrize("key", ["profiles", "default_profile"])
def test_repo_layer_cannot_widen(repo_and_global, key):
    _, repo_path, _ = repo_and_global
    _write(repo_path, {"orchestration": {key: {} if key == "profiles" else "x"}})
    with pytest.raises(ConfigError, match=rf"orchestration\.{key}.*global\.yaml"):
        load_config(repo_path)


def test_repo_layer_widening_error_names_local_file(repo_and_global):
    _, repo_path, _ = repo_and_global
    _write(repo_path, {"orchestration": {"profiles": {}}})
    with pytest.raises(ConfigError, match=r"repos/"):
        load_config(repo_path)


def test_repo_layer_narrows(repo_and_global):
    _, repo_path, _ = repo_and_global
    _write(
        repo_path,
        {
            "orchestration": {
                "allowed": False,
                "max_running_children": 1,
                "mounts": ["data"],
                "loose": False,
            }
        },
    )
    repo = load_config(repo_path).orchestration_view().repo
    assert (repo.allowed, repo.max_running_children, repo.mounts, repo.loose) == (
        False,
        1,
        ["data"],
        False,
    )


def test_repo_follow_policy_loads_and_round_trips(repo_and_global):
    _, repo_path, _ = repo_and_global
    _write(
        repo_path,
        {
            "orchestration": {
                "follow": {
                    "wake_on": ["done", "status:failed"],
                    "quiet_after": "off",
                    "digest": "55m",
                }
            }
        },
    )
    policy = load_config(repo_path).orchestration_view().repo.follow
    assert policy.model_dump() == {
        "wake_on": ["done", "status:failed"],
        "quiet_after": "off",
        "digest": "55m",
    }
    assert RepoOrchestration.model_validate({"follow": policy.model_dump()}).follow == policy


@pytest.mark.parametrize(
    "quiet, digest, expected",
    [
        ("off", "off", ("off", "off")),
        ("120", "55m", ("120", "55m")),
    ],
)
def test_repo_follow_accepts_yaml_intervals(repo_and_global, quiet, digest, expected):
    _, repo_path, _ = repo_and_global
    repo_path.write_text(
        f"orchestration:\n  follow:\n    quiet_after: {quiet}\n    digest: {digest}\n"
    )
    policy = load_config(repo_path).orchestration_view().repo.follow
    assert (policy.quiet_after, policy.digest) == expected


def test_invalid_repo_block_names_origin(repo_and_global):
    _, repo_path, _ = repo_and_global
    _write(repo_path, {"orchestration": {"max_running_children": 0}})
    with pytest.raises(ConfigError, match=r"orchestration.*config\.yaml"):
        load_config(repo_path)


def test_orchestration_is_not_merged_into_config(repo_and_global):
    _, repo_path, global_path = repo_and_global
    _write(global_path, {"orchestration": {"profiles": {"p": {}}}})
    _write(repo_path, {})
    cfg = load_config(repo_path)
    assert "orchestration" not in cfg.model_dump()


def test_local_profile_replaces_global_by_name_and_sets_default(repo_and_global):
    _, repo_path, global_path = repo_and_global
    _write(global_path, {"orchestration": {"profiles": {"p": {"max_running_children": 5}}}})
    _write(repo_path, {"container_prefix": "myrepo"})
    _write(
        local_config_path("myrepo"),
        {
            "orchestration": {
                "profiles": {"p": {"max_running_children": 1}},
                "default_profile": "p",
            }
        },
    )
    view = load_config(repo_path).orchestration_view()
    assert view.profiles["p"].max_running_children == 1 and view.default_profile == "p"


def test_local_profile_adds_to_global(repo_and_global):
    _, repo_path, global_path = repo_and_global
    _write(global_path, {"orchestration": {"profiles": {"a": {}}, "default_profile": "a"}})
    _write(repo_path, {"container_prefix": "myrepo"})
    _write(local_config_path("myrepo"), {"orchestration": {"profiles": {"b": {}}}})
    view = load_config(repo_path).orchestration_view()
    assert set(view.profiles) == {"a", "b"} and view.default_profile == "a"


def test_default_naming_a_missing_profile_fails_with_both_files(repo_and_global):
    _, repo_path, global_path = repo_and_global
    _write(global_path, {"orchestration": {"profiles": {}}})
    _write(repo_path, {"container_prefix": "myrepo"})
    _write(local_config_path("myrepo"), {"orchestration": {"default_profile": "gone"}})
    with pytest.raises(ConfigError, match="gone") as exc:
        load_config(repo_path)
    assert "global.yaml" in str(exc.value)
    assert "myrepo.yaml" in str(exc.value)


def test_local_file_rejects_repo_narrowing_keys(repo_and_global):
    _, repo_path, _ = repo_and_global
    _write(repo_path, {"container_prefix": "myrepo"})
    _write(local_config_path("myrepo"), {"orchestration": {"allowed": False}})
    with pytest.raises(ConfigError, match="orchestration"):
        load_config(repo_path)


def test_hand_built_config_has_empty_view(tmp_path):
    view = make_cfg(tmp_path).orchestration_view()
    assert view.profiles == {} and view.default_profile is None and view.repo.allowed is True


def test_view_default_runner_none_by_default():
    view = build_view(OrchestrationHostConfig(), None, RepoOrchestration())
    assert view.default_runner is None and view.default_runner_source is None


def test_view_default_runner_global():
    runner = Runner(agent="claude", model="sonnet")
    view = build_view(
        OrchestrationHostConfig(), None, RepoOrchestration(), AgentsRunnerLayers(host=runner)
    )
    assert view.default_runner == runner and view.default_runner_source == "global"


def test_view_default_runner_repo_beats_global():
    runner = Runner(agent="claude-jb", profile="grok", model="haiku")
    layers = AgentsRunnerLayers(host=Runner(agent="claude", model="sonnet"), repo=runner)
    view = build_view(OrchestrationHostConfig(), None, RepoOrchestration(), layers)
    assert view.default_runner == runner and view.default_runner_source == "repo"


def test_view_default_runner_local_beats_repo():
    runner = Runner(agent="claude", model="opus")
    layers = AgentsRunnerLayers(repo=Runner(agent="claude", model="haiku"), local=runner)
    view = build_view(OrchestrationHostConfig(), None, RepoOrchestration(), layers)
    assert view.default_runner == runner and view.default_runner_source == "local"


@pytest.mark.parametrize("block", ["host", "repo"])
def test_orchestration_block_no_longer_takes_default_runner(block):
    model = OrchestrationHostConfig if block == "host" else RepoOrchestration
    with pytest.raises(ValidationError, match="default_runner"):
        model.model_validate({"default_runner": {"agent": "claude"}})


def test_default_runner_profile_needs_claude_jb_at_load():
    with pytest.raises(ValidationError, match="profile is only valid with agent 'claude-jb'"):
        OrchestrationProfile.model_validate(
            {"default_runner": {"agent": "claude", "profile": "grok"}}
        )


def test_default_runner_unknown_tier_rejected():
    with pytest.raises(ValidationError) as exc:
        OrchestrationProfile.model_validate(
            {"default_runner": {"agent": "claude", "model": "gpt5"}}
        )
    errors = exc.value.errors()
    assert len(errors) == 1
    assert errors[0]["loc"] == ("default_runner", "model")
    assert errors[0]["type"] == "value_error"
    assert "model must be a runner tier" in errors[0]["msg"]


def test_resolve_agents_raw_validates_a_default_runner_it_drops():
    from jailbee.config.errors import ConfigError
    from jailbee.config.loader import resolve_agents_raw

    ok = resolve_agents_raw({"agents": {"default_runner": {"agent": "claude"}}})
    assert "default_runner" not in ok.get("agents", {})
    with pytest.raises(ConfigError, match="default_runner"):
        resolve_agents_raw({"agents": {"default_runner": {"agent": "bogus"}}})
