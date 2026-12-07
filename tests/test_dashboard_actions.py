"""Tests for the dashboard's entries for existing CLI verbs (pure; no terminal)."""

from __future__ import annotations

import dataclasses
import json
import os
from typing import Any

import pytest

from jailbee.config.models_remote import RemoteSSHConfig
from jailbee.dashboard import actions as dact
from jailbee.dashboard.model import prompt_target_kind
from jailbee.dashboard.overlays import validate_answer
from jailbee.lifecycle import ContainerInfo


def _rerun_listing():
    def row(trigger, stage, state, steps):
        return {
            "trigger": trigger,
            "stage": stage,
            "state": state,
            "at": "2026-11-04T12:03:00+00:00" if state else None,
            "steps": [
                {
                    "step": name,
                    "state": status,
                    "at": "2026-11-04T12:03:00+00:00" if status else None,
                }
                for name, status in steps
            ],
        }

    return [
        row("on_create", "clean", "ok", [("done", "ok")]),
        row(
            "on_start",
            "deps",
            "fail",
            [("done", "ok"), ("npm", "fail"), ("pending", None), ("interrupted", "start")],
        ),
        row("on_create", "deps", None, [("install", None)]),
    ]


def test_rerun_picker_failed_first_preserves_stage_children_and_trigger_identity():
    picker = dact.rerun_picker("alpha-x", dact.parse_rerun_rows(json.dumps(_rerun_listing())))
    assert [(e.label, e.value) for e in picker.entries] == [
        ("Re-run failed steps (2)", "failed"),
        ("deps  [on_start]  ✗ 12:03", "stage:on_start:deps"),
        ("  npm  ✗", "step:on_start:deps/npm"),
        ("  interrupted  …", "step:on_start:deps/interrupted"),
        ("  done  ✓", "step:on_start:deps/done"),
        ("  pending  ·", "step:on_start:deps/pending"),
        ("clean  ✓ 12:03", "stage:on_create:clean"),
        ("  done  ✓", "step:on_create:clean/done"),
        ("deps  [on_create]  ·", "stage:on_create:deps"),
        ("  install  ·", "step:on_create:deps/install"),
    ]
    assert dact.parse_rerun_rows("[]") == ()


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: {},
        lambda rows: [None],
        lambda rows: [{"stage": "deps"}],
        lambda rows: [dict(rows[0], trigger="invalid")],
        lambda rows: [dict(rows[0], state="bad")],
        lambda rows: [dict(rows[0], at=12)],
        lambda rows: [dict(rows[0], at="not-a-time")],
        lambda rows: [dict(rows[0], stage="")],
        lambda rows: [dict(rows[0], steps=[{"step": "x", "state": True, "at": None}])],
        lambda rows: [rows[0], rows[0]],
        lambda rows: [dict(rows[0], steps=rows[0]["steps"] * 2)],
    ],
)
def test_rerun_parser_rejects_malformed_listing(change):
    with pytest.raises(dact.RerunLoadError):
        dact.parse_rerun_rows(json.dumps(change(_rerun_listing())))


def test_rerun_picker_without_failures_has_no_failed_shortcut_or_trigger():
    rows = dact.parse_rerun_rows(json.dumps(_rerun_listing()[:1]))
    picker = dact.rerun_picker("alpha-x", rows)
    assert [e.value for e in picker.entries] == [
        "stage:on_create:clean",
        "step:on_create:clean/done",
    ]
    assert [json.loads(command) for command in picker.carry] == [
        ["autostart", "run", "alpha-x", "--stage", "clean"],
        ["autostart", "run", "alpha-x", "--step", "clean/done"],
    ]


def test_rerun_confirmation_question_does_not_repeat_rerun():
    picker = dact.rerun_confirm_picker(
        "alpha-x", "Re-run failed steps (2)", ["autostart", "run", "alpha-x", "--failed"]
    )
    assert picker.title == "Re-run failed steps (2) — alpha-x?"


def test_rerun_parser_rejects_invalid_json():
    with pytest.raises(dact.RerunLoadError):
        dact.parse_rerun_rows("not json")


@pytest.mark.parametrize(
    "state,live,eligible,offered",
    [
        ("Running", False, True, True),
        ("Stopped", False, True, False),
        ("Running", True, True, False),
        ("Running", False, False, False),
    ],
)
def test_rerun_gating_uses_gathered_worker_state(mocker, state, live, eligible, offered):
    c = ContainerInfo(
        "alpha-x", state, None, None, None, job_live=live, autostart_rerunnable=eligible
    )
    probe = mocker.patch(
        "jailbee.background.clearable", side_effect=AssertionError("frontend probe")
    )
    extras = dact.container_extras(c, (), None, transport="none")
    assert (("Re-run…", "autostart-rerun") in extras.after_job) is offered
    probe.assert_not_called()


def test_rerun_menu_requires_list_and_run_permission():
    c = ContainerInfo("alpha-x", "Running", None, None, None, autostart_rerunnable=True)
    policy = RemoteSSHConfig.model_validate(
        {"commands": {"mode": "allowlist", "allow": ["autostart status"]}}
    )
    extras = dact.container_extras(c, (), policy, transport="ssh")
    assert "autostart-rerun" not in {verb for _, verb in extras.after_job}


@pytest.mark.parametrize("denied", ["--list", "--failed"])
def test_rerun_menu_checks_both_command_shapes(mocker, denied):
    c = ContainerInfo("alpha-x", "Running", None, None, None, autostart_rerunnable=True)
    mocker.patch.object(dact, "permitted", side_effect=lambda argv, *a, **kw: denied not in argv)
    extras = dact.container_extras(c, (), None, transport="ssh")
    assert "autostart-rerun" not in {verb for _, verb in extras.after_job}


def test_default_choice_adds_no_args(tmp_path):
    from jailbee.dashboard.model import RepoGroup

    group = RepoGroup("a", str(tmp_path), None, [], autostart_default_profile="all")
    assert dact.autostart_choice_args(group, profile="all", services=None, creating=True) == []
    assert dact.autostart_choice_args(group, profile="none", services=None, creating=True) == [
        "--autostart-profile",
        "none",
    ]


def test_choice_entries_order_and_custom_only_with_services(tmp_path):
    from jailbee.dashboard.model import RepoGroup

    group = RepoGroup(
        "a",
        str(tmp_path),
        None,
        [],
        autostart_profiles=("full", "light", "none", "all"),
        autostart_default_profile="light",
        autostart_services=("db",),
    )
    entries = dact.autostart_choice_entries(group)
    assert [(e.label, e.value) for e in entries] == [
        ("light  (default)", "light"),
        ("full", "full"),
        ("none", "none"),
        ("all", "all"),
        ("Custom services…", "\x00custom"),
    ]
    assert (
        len(dact.autostart_choice_entries(dataclasses.replace(group, autostart_services=()))) == 4
    )


def test_service_toggle_entries_show_descriptions(tmp_path):
    from jailbee.dashboard.model import RepoGroup

    group = RepoGroup(
        "a",
        str(tmp_path),
        None,
        [],
        autostart_services=("db", "web"),
        service_descriptions={"db": "Postgres for tests"},
    )
    entries = dact.autostart_service_entries(group, ("web",))
    assert [(e.label, e.value) for e in entries] == [
        ("Done", "\x00done"),
        ("[ ] db — Postgres for tests", "db"),
        ("[x] web", "web"),
    ]


def test_custom_services_args_joined(tmp_path):
    from jailbee.dashboard.model import RepoGroup

    group = RepoGroup("a", str(tmp_path), None, [])
    assert dact.autostart_choice_args(
        group, profile=None, services=["db", "web"], creating=False
    ) == ["--services", "db,web"]
    assert dact.autostart_choice_args(group, profile=None, services=[], creating=True) == [
        "--services",
        "",
    ]


@pytest.mark.parametrize(("services", "joined"), [(["db", "web"], "db,web"), ([], "")])
def test_restart_profile_with_explicit_services_does_not_reset(tmp_path, services, joined):
    from jailbee.dashboard.model import RepoGroup

    group = RepoGroup("a", str(tmp_path), None, [])
    assert dact.autostart_choice_args(group, profile="full", services=services, creating=False) == [
        "--autostart-profile",
        "full",
        "--services",
        joined,
    ]


def test_new_container_argv_appends_extra(tmp_path):
    from jailbee.dashboard.menus import new_container_argv, new_pr_container_argv
    from jailbee.dashboard.model import RepoTarget

    target = RepoTarget(tmp_path, None)
    extra = ["--autostart-profile", "none"]
    assert new_container_argv(target, "branch", "main", extra) == [
        "jailbee",
        "new",
        "--background",
        *extra,
        "--",
        "branch",
        "main",
    ]
    assert new_pr_container_argv(target, 42, extra) == [
        "jailbee",
        "new",
        "--background",
        "--pr",
        "42",
        *extra,
    ]


def test_adoption_commands_and_candidates():
    from jailbee.orchestration.view import ChildView, GrantView
    from tests.dashboard_fixtures import ci

    child = ChildView("alpha-parent", "working", (), False, ())
    rows = [
        ci("alpha-parent", "alpha"),
        ci("alpha-free", "alpha"),
        dataclasses.replace(ci("alpha-grant", "alpha"), grant=GrantView(1, (), (), False, ())),
        dataclasses.replace(ci("alpha-child", "alpha"), child=child),
        ci("alpha-mount", "alpha", mode="mount"),
        ci("alpha-has-child", "alpha"),
        dataclasses.replace(
            ci("alpha-nested", "alpha"),
            child=dataclasses.replace(child, orchestrator="alpha-has-child"),
        ),
    ]
    assert dact.orchestrate_adopt_argv("alpha-parent", "alpha-free") == [
        "orchestrate",
        "adopt",
        "--",
        "alpha-parent",
        "alpha-free",
    ]
    assert dact.orchestrate_release_argv("alpha-child") == [
        "orchestrate",
        "release",
        "--",
        "alpha-child",
    ]
    assert [r.name for r in dact.adoptable_rows(rows, "alpha-parent")] == ["alpha-free"]


PolicyCase = tuple[bool, dict[str, object] | None]


def _policy(kwargs: dict[str, object] | None) -> RemoteSSHConfig | None:
    return None if kwargs is None else RemoteSSHConfig.model_validate(kwargs)


# The cases every entry is checked against: (over_ssh, RemoteSSHConfig kwargs).
_LOCAL: PolicyCase = (False, None)
# A local dashboard never consults the SSH policy, however strict.
_LOCAL_DISABLED: PolicyCase = (False, {"commands": {"mode": "disabled"}})
# `full` commands under restrict_host: true, what `remote.ssh` defaults to.
_SSH_DEFAULT: PolicyCase = (True, {})
_SSH_ALLOW_OTHER: PolicyCase = (True, {"commands": {"mode": "allowlist", "allow": ["shell"]}})
_SSH_EXCLUDED: PolicyCase = (True, {"excluded_repos": ["other"]})
# An SSH dashboard started without a server policy fails closed.
_SSH_NO_POLICY: PolicyCase = (True, None)


def _allow(*leaves: str, restrict_host: bool = True) -> PolicyCase:
    return (
        True,
        {"commands": {"mode": "allowlist", "allow": list(leaves)}, "restrict_host": restrict_host},
    )


def _repo_verbs(case: PolicyCase) -> set[str]:
    over_ssh, kwargs = case
    extras = dact.repo_extras(_policy(kwargs), transport=("ssh" if over_ssh else "none"))
    leaves = [extras.apply, *extras.diagnostics, extras.prune]
    return {leaf[1] for leaf in leaves if leaf is not None}


_ALL_REPO = {"apply", "doctor", "disk-usage", "prune"}


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        (_LOCAL, _ALL_REPO),
        (_LOCAL_DISABLED, _ALL_REPO),
        # `apply` manages the host: refused under restrict_host in every mode
        (_SSH_DEFAULT, _ALL_REPO - {"apply"}),
        (_allow("apply", "doctor", "disk-usage", "prune"), _ALL_REPO - {"apply"}),
        (_allow("apply", restrict_host=False), {"apply"}),
        (_allow("doctor"), {"doctor"}),
        (_allow("disk-usage"), {"disk-usage"}),
        (_allow("prune"), {"prune"}),
        (_SSH_ALLOW_OTHER, set()),
        # repository exclusions leave only the router's single-repo `safe` set
        (_SSH_EXCLUDED, {"prune"}),
        (_SSH_NO_POLICY, set()),
    ],
    ids=[
        "local",
        "local-ignores-policy",
        "ssh-default",
        "ssh-allowlist-restricted",
        "ssh-allowlist-apply-unrestricted",
        "ssh-allowlist-doctor",
        "ssh-allowlist-disk-usage",
        "ssh-allowlist-prune",
        "ssh-allowlist-without",
        "ssh-excluded-repos",
        "ssh-no-policy",
    ],
)
def test_repo_extras_follow_the_ssh_policy(case, expected):
    assert _repo_verbs(case) == expected


def test_repo_extras_labels_and_submenu_order():
    extras = dact.repo_extras(None, transport="none")
    assert extras.apply == ("Apply config…", "apply")
    assert extras.diagnostics == (("Doctor", "doctor"), ("Disk usage", "disk-usage"))
    assert extras.prune == ("Prune stale containers…", "prune")


def test_repo_argv_never_answers_the_clis_own_questions():
    assert dact.apply_argv(no_restart=False) == ["apply"]
    assert dact.apply_argv(no_restart=True) == ["apply", "--no-restart"]
    assert dact.prune_argv() == ["prune"]  # no --yes-to-all: prune asks per container
    assert dact.doctor_argv() == ["doctor"]
    assert dact.disk_usage_argv() == ["disk-usage"]


def test_apply_picker_is_a_repo_question_with_restart_first():
    picker = dact.apply_picker("alpha")
    assert picker.purpose == "repo-apply"
    assert prompt_target_kind(picker.purpose) == "repo"
    assert picker.target == "alpha"
    assert [e.value for e in picker.entries] == [dact.APPLY_RESTART, dact.APPLY_NO_RESTART]


@pytest.mark.parametrize(
    ("over_ssh", "expected"),
    [
        (False, ["snapshot", "create", "--config", "/r/c.yaml", "--", "alpha-x", "t"]),
        (True, ["snapshot", "create", "--", "alpha-x", "t"]),
    ],
    ids=["local", "ssh"],
)
def test_addressed_puts_config_before_the_separator_and_never_over_ssh(over_ssh, expected):
    argv = ["snapshot", "create", "--", "alpha-x", "t"]
    assert (
        dact.addressed(argv, ["--config", "/r/c.yaml"], transport=("ssh" if over_ssh else "none"))
        == expected
    )
    assert argv == ["snapshot", "create", "--", "alpha-x", "t"]  # not mutated


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["repo", "ls"], ["repo", "ls"]),
        (["repo", "rm", "alpha"], ["repo", "rm", "alpha"]),
        (["upgrade"], ["upgrade"]),
        (["agent", "use"], ["agent", "use", "--config", "/c"]),
        (
            ["orchestrate", "grant", "--", "alpha"],
            ["orchestrate", "grant", "--config", "/c", "--", "alpha"],
        ),
        (["not-a-command"], ["not-a-command"]),
    ],
)
def test_addressed_uses_leaf_config_support(argv, expected):
    assert dact.addressed(argv, ["--config", "/c"], transport="none") == expected


def test_addressed_appends_config_when_there_is_no_separator():
    assert dact.addressed(["apply"], ["--config", "/c"], transport="none") == [
        "apply",
        "--config",
        "/c",
    ]


def test_command_label_stops_at_the_first_option():
    assert dact.command_label(["snapshot", "create", "--", "a", "b"]) == "snapshot create"
    assert dact.command_label(["apply", "--no-restart"]) == "apply"
    assert dact.command_label(["autostart", "status", "alpha-x"]) == "autostart status alpha-x"


def _container(state: str = "Running", **fields: Any) -> ContainerInfo:
    return ContainerInfo(
        name="alpha-x",
        state=state,
        network="strict",
        ip=None,
        memory_limit=None,
        repo="alpha",
        **fields,
    )


# os.getpid() is alive, so `background.clearable` sees a live worker.
_AUTOSTART_LIVE = {"job_phase": "autostart", "job_pid": os.getpid(), "job_kind": "autostart"}
_AUTOSTART_DONE = {"job_phase": "failed", "job_pid": os.getpid(), "job_kind": "autostart"}

_ALL_CONTAINER = {
    "autostart-status",
    "autostart-cancel",
    "snapshots",
    "mounts",
    "services",
    "orchestration",
    "container-agent",
    "agent-window",
    "agent-close",
}


def _container_verbs(case: PolicyCase, container: ContainerInfo | None = None) -> set[str]:
    over_ssh, kwargs = case
    info = container or _container(**_AUTOSTART_LIVE, optional_mounts=("gcloud",))
    extras = dact.container_extras(
        info,
        ("aws", "gcloud"),
        _policy(kwargs),
        transport=("ssh" if over_ssh else "none"),
        services=("db",),
    )
    return {verb for _label, verb in (*extras.after_job, *extras.before_network)}


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        (_LOCAL, _ALL_CONTAINER),
        (_LOCAL_DISABLED, _ALL_CONTAINER),
        # `mount` brings a host path into a container: a host command
        (_SSH_DEFAULT, _ALL_CONTAINER),
        # `orchestrate grant` widens what a container may do: `off` withholds it
        ((True, {"orchestration": "off"}), _ALL_CONTAINER - {"orchestration"}),
        (_allow("orchestrate grant", restrict_host=False), {"orchestration"}),
        (_allow("mount", "unmount"), {"mounts"}),
        (_allow("mount", restrict_host=False), {"mounts"}),
        (_allow("unmount"), {"mounts"}),
        (_allow("autostart status"), {"autostart-status"}),
        (_allow("autostart cancel"), {"autostart-cancel"}),
        (_allow("snapshot ls"), {"snapshots"}),
        (_allow("agent use", "agent open"), {"container-agent", "agent-window"}),
        (_SSH_ALLOW_OTHER, set()),
        (_SSH_EXCLUDED, {"snapshots"}),
        (_SSH_NO_POLICY, set()),
    ],
    ids=[
        "local",
        "local-ignores-policy",
        "ssh-default",
        "ssh-orchestration-off",
        "ssh-allowlist-orchestrate-grant",
        "ssh-allowlist-mount-restricted",
        "ssh-allowlist-mount-unrestricted",
        "ssh-allowlist-unmount",
        "ssh-allowlist-autostart-status",
        "ssh-allowlist-autostart-cancel",
        "ssh-allowlist-snapshot-ls",
        "ssh-allowlist-agent",
        "ssh-allowlist-without",
        "ssh-excluded-repos",
        "ssh-no-policy",
    ],
)
def test_container_extras_follow_the_ssh_policy(case, expected):
    assert _container_verbs(case) == expected


def test_restart_label_matches_session_action():
    from jailbee.agent_status import AgentSummary
    from jailbee.dashboard.model import RepoGroup

    row = _container(
        agent_status=(AgentSummary("claude", "idle", None, None, 1, session_ids=("live",)),)
    )
    group = RepoGroup("alpha", "/repo", None, [row])
    extras = dact.container_extras(row, (), None, transport="none")
    assert ("Restart session…", dact.AGENT_RESTART) in extras.before_network
    commands = dact.container_prompt_commands(row, group, None, transport="none")
    assert commands[dact.PROMPT_COMMAND_PREFIX + dact.AGENT_RESTART][0] == "Restart session"


def test_container_extras_order_and_labels():
    extras = dact.container_extras(
        _container(**_AUTOSTART_LIVE, optional_mounts=("gcloud",)),
        ("aws", "gcloud"),
        None,
        transport="none",
        services=("db",),
    )
    assert extras.after_job == (
        ("Autostart status", "autostart-status"),
        ("Cancel autostart…", "autostart-cancel"),
    )
    assert extras.before_network == (
        ("Snapshots…", "snapshots"),
        ("Mounts…", "mounts"),
        ("Services…", "services"),
        ("Orchestration…", "orchestration"),
        ("Agent for this container…", "container-agent"),
        ("Open a new agent window now", "agent-window"),
        ("Close an agent session…", "agent-close"),
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, set()),
        ({"job_phase": "creating", "job_pid": os.getpid(), "job_kind": "create"}, set()),
        (_AUTOSTART_DONE, {"autostart-status"}),
        (_AUTOSTART_LIVE, {"autostart-status", "autostart-cancel"}),
    ],
    ids=["no-job", "create-job", "finished-autostart", "live-autostart"],
)
def test_autostart_entries_need_an_autostart_row_and_cancel_a_live_worker(fields, expected):
    verbs = _container_verbs(_LOCAL, _container(**fields))
    assert verbs & {"autostart-status", "autostart-cancel"} == expected


@pytest.mark.parametrize(
    ("state", "offered"),
    [("Running", True), ("Stopped", True), ("—", False), ("Frozen", False)],
)
def test_snapshots_and_mounts_need_an_existing_container(state, offered):
    verbs = _container_verbs(_LOCAL, _container(state=state, optional_mounts=("gcloud",)))
    assert bool(verbs & {"snapshots", "mounts"}) is offered


def test_mount_argv_puts_for_before_the_separator():
    assert dact.mount_argv("aws", "p-x") == ["mount", "--", "aws", "p-x"]
    assert dact.mount_argv("aws", "p-x", "2h") == ["mount", "--for", "2h", "--", "aws", "p-x"]
    assert dact.mount_argv("aws", "p-x", "never") == ["mount", "--for", "never", "--", "aws", "p-x"]


def _mount_entries(info, kinds, policy=None, *, transport="none"):  # type: ignore[no-untyped-def]
    return [
        (e.label, e.value) for e in dact.mount_entries(info, kinds, policy, transport=transport)
    ]


def test_mount_entries_merge_both_directions_in_config_order():
    info = _container(optional_mounts=("gcloud", "stale"))
    # `stale` is attached but no longer configured: the CLI would refuse it
    assert _mount_entries(info, ("aws", "gcloud")) == [
        ("○ aws — mount", "mount:aws"),
        ("● gcloud — unmount", "unmount:gcloud"),
    ]


def test_mount_entries_gate_each_direction_on_the_ssh_policy():
    info = _container(optional_mounts=("gcloud",))
    kinds = ("aws", "gcloud")
    # `mount` is a host command, so the default policy hides only the mount direction
    assert [v for _l, v in _mount_entries(info, kinds, _policy({}), transport="ssh")] == [
        "unmount:gcloud"
    ]
    assert [v for _l, v in _mount_entries(info, kinds)] == ["mount:aws", "unmount:gcloud"]


def test_mount_choice_reads_the_direction_back():
    assert dact.mount_choice("mount:aws") == ("aws", False)
    assert dact.mount_choice("unmount:aws") == ("aws", True)
    # a kind that looks like the other direction's prefix is not misread
    assert dact.mount_choice("mount:unmount:x") == ("unmount:x", False)


def test_mount_entries_over_restricted_ssh_offer_only_remote_mountable(monkeypatch):
    monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", "1")
    monkeypatch.setenv("JAILBEE_REMOTE_EXCLUDED_REPOS", "[]")
    info = _container(optional_mounts=())
    entries = dact.mount_entries(
        info,
        ("aws", "data"),
        _policy({"mounts": True}),
        transport="ssh",
        remote_mountable=("data",),
    )
    assert [e.value for e in entries] == ["mount:data"]


def test_mount_entries_over_restricted_ssh_keep_unmount_for_ungranted_kinds(monkeypatch):
    monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", "1")
    monkeypatch.setenv("JAILBEE_REMOTE_EXCLUDED_REPOS", "[]")
    info = _container(optional_mounts=("aws",))
    entries = dact.mount_entries(
        info, ("aws", "data"), _policy({"mounts": True}), transport="ssh", remote_mountable=()
    )
    assert [e.value for e in entries] == ["unmount:aws"]


def test_mount_entries_without_the_marker_ignore_remote_mountable(monkeypatch):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    info = _container(optional_mounts=())
    entries = dact.mount_entries(info, ("aws",), None, transport="none", remote_mountable=())
    assert [e.value for e in entries] == ["mount:aws"]


@pytest.mark.parametrize(
    ("attached", "kinds", "offered"),
    [
        ((), (), False),
        ((), ("aws",), True),
        (("aws",), ("aws",), True),
        (("stale",), ("aws",), True),
        (("stale",), (), False),
    ],
    ids=["no-kinds", "none-attached", "all-attached", "only-a-stale-device", "stale-no-kinds"],
)
def test_mounts_entry_appears_only_when_there_is_something_to_do(attached, kinds, offered):
    extras = dact.container_extras(
        _container(optional_mounts=attached), kinds, None, transport="none"
    )
    verbs = {verb for _label, verb in extras.before_network}
    assert ("mounts" in verbs) is offered


def _parsed(argv: list[str]) -> dict[str, object]:
    """``argv`` parsed by its real Click command, as the child will parse it."""
    from jailbee.remote_ssh import router

    typed, command = router.command_leaf(argv)
    words = typed.split()
    with command.make_context(words[-1], argv[len(words) :], resilient_parsing=True) as ctx:
        return dict(ctx.params)


def test_a_tag_or_kind_spelled_like_an_option_stays_a_positional():
    from jailbee.remote_ssh import router

    create = dact.snapshot_create_argv("alpha-x", "--config")
    assert _parsed(create)["tag"] == "--config"
    assert _parsed(create)["config"] is None
    router.check_arguments(create)  # not a host path: the remote policy accepts it
    assert _parsed(dact.snapshot_restore_argv("alpha-x", "-y"))["tag"] == "-y"
    assert _parsed(dact.snapshot_delete_argv("alpha-x", "-c"))["tag"] == "-c"
    mount = _parsed(dact.mount_argv("--yes", "alpha-x"))
    assert (mount["kind"], mount["name"]) == ("--yes", "alpha-x")
    unmount = _parsed(dact.unmount_argv("aws", "alpha-x"))
    assert (unmount["kind"], unmount["name"]) == ("aws", "alpha-x")


def test_container_argv_shapes():
    assert dact.autostart_status_argv("alpha-x") == ["autostart", "status", "alpha-x"]
    assert dact.autostart_cancel_argv("alpha-x") == ["autostart", "cancel", "alpha-x"]
    assert dact.snapshot_ls_argv("alpha-x") == [
        "snapshot",
        "ls",
        "alpha-x",
        "-o",
        "json",
        "--fields",
        "name,created",
    ]
    assert dact.snapshot_create_argv("alpha-x", None) == ["snapshot", "create", "--", "alpha-x"]
    assert dact.snapshot_create_argv("alpha-x", "") == ["snapshot", "create", "--", "alpha-x"]


def test_mount_and_autostart_pickers_are_container_questions():
    entries = (dact.PickerEntry("○ aws — mount", "mount:aws"),)
    mounts = dact.mounts_picker("alpha-x", entries)
    cancel = dact.autostart_cancel_picker("alpha-x")
    for picker in (mounts, cancel):
        assert prompt_target_kind(picker.purpose) == "container"
        assert picker.target == "alpha-x"
    assert mounts.purpose == "container-mounts"
    assert [e.value for e in mounts.entries] == ["mount:aws"]
    # "No" first: a stray Enter must not cancel the run
    assert [e.value for e in cancel.entries] == ["no", "yes"]


_SNAPS = (
    '[{"name": "before-upgrade", "created": "2026-09-29T10:00:00.5Z"}, '
    '{"name": "b", "created": null}]'
)


def test_parse_snapshot_rows_reads_the_json_listing():
    assert dact.parse_snapshot_rows(_SNAPS) == (
        dact.SnapshotRow("before-upgrade", "2026-09-29T10:00:00.5Z"),
        dact.SnapshotRow("b", None),
    )
    assert dact.parse_snapshot_rows("[]") == ()


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "No snapshots for x",
        "{}",
        "[1]",
        '[{"created": "x"}]',
        '[{"name": 3}]',
        '[{"name": ""}]',
    ],
    ids=["empty", "table-text", "object", "not-a-row", "no-name", "name-not-str", "blank-name"],
)
def test_parse_snapshot_rows_refuses_anything_else(stdout):
    with pytest.raises(dact.SnapshotLoadError, match="unexpected output"):
        dact.parse_snapshot_rows(stdout)


def test_snapshot_picker_puts_the_create_entries_above_the_listing():
    picker = dact.snapshot_picker("alpha-x", dact.parse_snapshot_rows(_SNAPS), can_create=True)
    assert [(e.label, e.value) for e in picker.entries] == [
        ("Create a snapshot (timestamp tag)", dact.CREATE_TIMESTAMP),
        ("Create a snapshot named…", dact.CREATE_NAMED),
        ("before-upgrade  (2026-09-29 10:00)", "snapshot:before-upgrade"),
        ("b", "snapshot:b"),
    ]
    assert dact.snapshot_picker("alpha-x", (), can_create=False).entries == ()


def test_a_snapshot_named_like_a_sentinel_is_still_a_snapshot():
    picker = dact.snapshot_picker(
        "alpha-x", (dact.SnapshotRow("create:named", None),), can_create=True
    )
    listed = picker.entries[-1].value
    assert listed != dact.CREATE_NAMED
    assert dact.snapshot_tag(listed) == "create:named"
    assert dact.snapshot_tag(dact.CREATE_NAMED) is None


def test_snapshot_action_picker_offers_only_permitted_changes():
    both = dact.snapshot_action_picker("alpha-x", "t", can_restore=True, can_delete=True)
    assert [e.value for e in both.entries] == [dact.RESTORE, dact.DELETE]
    assert both.carry == ("t",)
    only_delete = dact.snapshot_action_picker("alpha-x", "t", can_restore=False, can_delete=True)
    assert [e.value for e in only_delete.entries] == [dact.DELETE]


@pytest.mark.parametrize("action", [dact.RESTORE, dact.DELETE])
def test_snapshot_confirm_puts_no_first(action):
    picker = dact.snapshot_confirm_picker("alpha-x", action, "t")
    assert [e.value for e in picker.entries] == ["no", "yes"]
    assert picker.carry == (action, "t")


def test_every_snapshot_question_is_about_the_container():
    rows = dact.parse_snapshot_rows(_SNAPS)
    questions = (
        dact.snapshot_picker("alpha-x", rows, can_create=True),
        dact.snapshot_action_picker("alpha-x", "t", can_restore=True, can_delete=True),
        dact.snapshot_confirm_picker("alpha-x", dact.RESTORE, "t"),
        dact.snapshot_tag_prompt("alpha-x"),
    )
    for question in questions:
        assert prompt_target_kind(question.purpose) == "container"
        assert question.target == "alpha-x"


def test_the_tag_prompt_refuses_an_empty_answer():
    assert (
        validate_answer(dact.snapshot_tag_prompt("alpha-x"), "") == "Snapshot tag cannot be empty"
    )


def test_advisory_argv_and_pickers():
    from jailbee.dashboard import actions as dact
    from jailbee.dashboard.model import RepoAdvisory

    assert dact.base_build_argv() == ["base", "build"]
    assert dact.upgrade_all_argv() == ["upgrade"]
    picker = dact.upgrade_all_picker("alpha", 2, 3)
    assert picker.detail[0] == "base build in 2 repo(s), apply in 3 repo(s)"
    assert [e.value for e in picker.entries] == ["yes", "no"]
    adv = RepoAdvisory("apply", "alpha", (), "fp", "apply owed", "apply")
    chosen = dact.dismiss_picker("alpha", [adv])
    assert chosen.purpose == "repo-dismiss-advisory"
    assert [(e.label, e.value) for e in chosen.entries] == [("apply owed", "apply")]


@pytest.mark.parametrize("force", [False, True])
def test_mem_argv(force):
    assert dact.mem_argv("alpha-x", "8GiB", force=force) == [
        "mem",
        *(["--force"] if force else []),
        "--",
        "alpha-x",
        "8GiB",
    ]


def test_grant_argv_order():
    assert dact.orchestrate_grant_argv(
        "alpha-o",
        profile="bf",
        children=3,
        allow=("destroy",),
        deny=("restart",),
        mounts=("data",),
        loose=False,
        egress=("pypi.org",),
    ) == [
        "orchestrate", "grant", "--profile", "bf", "--children", "3", "--allow", "destroy",
        "--deny", "restart", "--mount", "data", "--no-loose", "--egress", "pypi.org",
        "--", "alpha-o",
    ]  # fmt: skip


def test_grant_argv_empty_lists_clear():
    assert dact.orchestrate_grant_argv("alpha-o", mounts=(), egress=()) == [
        "orchestrate", "grant", "--clear-mounts", "--clear-egress", "--", "alpha-o",
    ]  # fmt: skip
    assert dact.orchestrate_grant_argv("alpha-o") == ["orchestrate", "grant", "--", "alpha-o"]
    assert dact.orchestrate_grant_argv("alpha-o", loose=True)[2] == "--loose"


def test_profile_save_argv():
    assert dact.orchestrate_profile_save_argv("c", "p") == [
        "orchestrate",
        "profile",
        "save",
        "--",
        "c",
        "p",
    ]
    assert dact.orchestrate_profile_save_argv("c", "p", force=True) == [
        "orchestrate",
        "profile",
        "save",
        "--force",
        "--",
        "c",
        "p",
    ]


def test_revoke_argv():
    assert dact.orchestrate_revoke_argv("alpha-o") == ["orchestrate", "revoke", "--", "alpha-o"]


@pytest.mark.parametrize(
    ("fields", "case"),
    [
        ({"child": "child"}, _LOCAL),
        ({"mode": "mount"}, _LOCAL),
        ({"state": "—"}, _LOCAL),
        ({}, (True, {"orchestration": "off"})),
    ],
    ids=["child", "mount-mode", "mid-creation", "ssh-denied"],
)
def test_orchestration_entry_hidden(fields, case):
    from jailbee.orchestration.view import ChildView

    if fields.get("child") == "child":
        fields = {"child": ChildView("alpha-o", "running", (), False, ())}
    assert "orchestration" not in _container_verbs(case, _container(**fields))


def test_orchestration_entry_offered_for_a_plain_clone():
    for state in ("Running", "Stopped"):
        assert "orchestration" in _container_verbs(_LOCAL, _container(state))


def _granted_container() -> ContainerInfo:
    from jailbee.orchestration.view import GrantView

    return _container(
        grant=GrantView(limit=2, operations=("spawn",), mounts=(), loose=False, egress=())
    )


def test_orchestration_offered_over_ssh_with_revoke_only_when_setting_off():
    policy = RemoteSSHConfig(orchestration="off")
    assert dact.orchestration_offered(_granted_container(), policy, transport="ssh")
    assert not dact.orchestration_offered(_container(), policy, transport="ssh")


def test_orchestration_grant_permitted_needs_the_setting_over_ssh():
    info = _granted_container()
    off = RemoteSSHConfig(orchestration="off")
    ssh = RemoteSSHConfig(orchestration="ssh")
    assert not dact.orchestration_grant_permitted(info, off, transport="ssh")
    assert dact.orchestration_grant_permitted(info, ssh, transport="ssh")
    assert dact.orchestration_grant_permitted(info, off, transport="none")


def test_orchestrate_grant_runner_options():
    from jailbee.orchestration.runner_model import Runner

    runner = Runner(agent="claude-jb", profile="grok", model="sonnet")
    assert dact.orchestrate_grant_argv("x", runner=runner) == [
        "orchestrate",
        "grant",
        "--runner-agent",
        "claude-jb",
        "--runner-profile",
        "grok",
        "--runner-model",
        "sonnet",
        "--",
        "x",
    ]
    assert dact.orchestrate_grant_argv("x", clear_runner=True) == [
        "orchestrate",
        "grant",
        "--clear-runner",
        "--",
        "x",
    ]


def test_services_picker_shows_descriptions():
    rows = dact.parse_service_rows(
        '[{"name":"db","state":"ready","window":null,"since":null,"detail":"",'
        '"description":"Postgres for tests"},'
        '{"name":"web","state":"stopped","window":null,"since":null,"detail":""}]'
    )
    assert [r.description for r in rows] == ["Postgres for tests", ""]
    labels = [e.label for e in dact.services_picker("alpha-x", rows).entries]
    assert labels == ["db  (ready) — Postgres for tests", "web  (stopped)"]


def test_services_picker_flattens_multiline_descriptions():
    rows = dact.parse_service_rows(
        '[{"name":"db","state":"ready","window":null,"since":null,"detail":"",'
        '"description":"Postgres.\\nNeeded for tests.\\n"}]'
    )
    labels = [e.label for e in dact.services_picker("alpha-x", rows).entries]
    assert labels == ["db  (ready) — Postgres. Needed for tests."]


def test_services_json_and_state_actions():
    rows = dact.parse_service_rows(
        '[{"name":"db","state":"ready","window":"svc-db","since":null,"detail":""}]'
    )
    assert rows[0].name == "db"
    assert [
        e.value for e in dact.service_action_picker("alpha-x", "db", rows[0].state).entries
    ] == ["stop", "restart", "refresh", "logs"]
    for state in ("stopped", "failed", "exited"):
        assert [e.value for e in dact.service_action_picker("alpha-x", "db", state).entries] == [
            "start",
            "refresh",
            "logs",
        ]
    assert [e.value for e in dact.service_action_picker("alpha-x", "db", "starting").entries] == [
        "stop",
        "restart",
        "refresh",
        "logs",
    ]
    assert dact.service_ls_argv("alpha-x") == ["service", "ls", "alpha-x", "--json"]
    assert dact.service_op_argv("start", "alpha-x", "db") == ["service", "start", "alpha-x", "db"]
    assert dact.service_logs_argv("alpha-x", "db") == [
        "service",
        "logs",
        "alpha-x",
        "db",
        "-n",
        "200",
    ]


def test_unhealthy_service_with_extra_fields_and_actions():
    rows = dact.parse_service_rows(
        '[{"name":"db","state":"unhealthy","window":"svc-db","since":null,'
        '"detail":"probe failed","launch":null,"status":null,"future":{"x":1}}]'
    )
    assert rows == (dact.ServiceRow("db", "unhealthy"),)
    assert [
        e.value for e in dact.service_action_picker("alpha-x", "db", rows[0].state).entries
    ] == ["stop", "restart", "refresh", "logs"]


@pytest.mark.parametrize("output", ["oops", "{}", '[{"name":"db","state":"running"}]'])
def test_services_reject_malformed_output(output):
    with pytest.raises(ValueError):
        dact.parse_service_rows(output)
