import json

import pytest

from jailbee.agent_resume import ResumeEntry, parse_snapshot, replay_argv, resume_run

VALID_ID = "12345678-abcd-1234-abcd-1234567890ab"


def test_parse_drops_bad_entries_and_keeps_good() -> None:
    snapshot = {
        "version": 1,
        "source": "capture",
        "sessions": [
            {
                "agent": "claude",
                "session_id": VALID_ID,
                "cwd": "/work/project",
                "launcher": ["/usr/bin/claude", "--model", "opus"],
                "window": "3",
            },
            {
                "agent": "claude",
                "session_id": "../x",
                "cwd": "/work",
                "launcher": ["claude"],
                "window": None,
            },
            {
                "agent": "claude",
                "session_id": VALID_ID,
                "cwd": "relative",
                "launcher": ["claude"],
                "window": None,
            },
            {
                "agent": "claude",
                "session_id": VALID_ID,
                "cwd": "/work",
                "launcher": ["rm"],
                "window": None,
            },
            {
                "agent": "claude",
                "session_id": VALID_ID,
                "cwd": "/work",
                "launcher": [],
                "window": None,
            },
            {
                "agent": "codex",
                "session_id": VALID_ID,
                "cwd": "/work",
                "launcher": ["claude"],
                "window": None,
            },
            {
                "agent": "claude",
                "session_id": VALID_ID,
                "cwd": "/work",
                "launcher": ["claude"],
                "window": 5,
            },
        ],
    }

    assert parse_snapshot(json.dumps(snapshot)) == [
        ResumeEntry(VALID_ID, "/work/project", ("/usr/bin/claude", "--model", "opus"), "3")
    ]


@pytest.mark.parametrize(
    "raw",
    ["", "not json", '{"version":2,"sessions":[]}', "{" + '"version":1,"sessions":' + "[" * 2000],
)
def test_parse_invalid_snapshot_returns_empty(raw: str) -> None:
    assert parse_snapshot(raw) == []


@pytest.mark.parametrize(
    ("launcher", "expected"),
    [
        (["claude", "--agent", "reviewer"], ["claude", "--agent", "reviewer"]),
        (
            ["claude", "--permission-prompt-tool", "mcp__permissions", "old prompt"],
            ["claude", "--permission-prompt-tool", "mcp__permissions"],
        ),
        (["claude", "--effort", "high"], ["claude", "--effort", "high"]),
        (["claude", "--plugin-dir", "/plugins"], ["claude", "--plugin-dir", "/plugins"]),
        (["claude", "--add-dir", "/a", "/b"], ["claude", "--add-dir", "/a", "/b"]),
        (["claude", "--mcp-config", "a", "b"], ["claude", "--mcp-config", "a", "b"]),
        (["claude", "--allowedTools", "X", "Y"], ["claude", "--allowedTools", "X", "Y"]),
        (["claude", "--session-id", "--resume"], ["claude"]),
        (["claude", "-n", "work"], ["claude", "-n", "work"]),
        (["claude", "--allowed-tools", "X", "Y"], ["claude", "--allowed-tools", "X", "Y"]),
        (["claude", "--betas", "one", "two"], ["claude", "--betas", "one", "two"]),
        (["claude", "--file", "a", "b"], ["claude", "--file", "a", "b"]),
        (["claude", "--from-pr", "123", "--model", "opus"], ["claude", "--model", "opus"]),
        (["claude", "--from-pr=123", "--model", "opus"], ["claude", "--model", "opus"]),
        (["claude", "--system-prompt", "--resume"], ["claude", "--system-prompt", "--resume"]),
        (
            ["claude-jb", "-P", "codex", "-C", "1m", "--model", "opus"],
            ["claude-jb", "-P", "codex", "-C", "1m", "--model", "opus"],
        ),
        (["claude", "--resume", "abc", "--model", "opus"], ["claude", "--model", "opus"]),
        (["claude", "-r"], ["claude"]),
        (["claude", "-c", "--model", "haiku"], ["claude", "--model", "haiku"]),
        (["claude", "--session-id=X", "--fork-session"], ["claude"]),
        (["claude", "--model", "opus", "fix the bug"], ["claude", "--model", "opus"]),
        (["claude", "fix bug", "--model", "opus"], ["claude", "--model", "opus"]),
        (["claude", "--", "fix bug"], ["claude"]),
        (
            ["claude", "--system-prompt", "--resume", "--model", "opus"],
            ["claude", "--system-prompt", "--resume", "--model", "opus"],
        ),
        (
            ["claude", "--session-id", "abc", "--tools", "Read,Write", "--permission-mode", "plan"],
            ["claude", "--tools", "Read,Write", "--permission-mode", "plan"],
        ),
        (["claude", "-p", "hi"], ["claude"]),
        (["claude-jb", "-P", "deep"], ["claude-jb", "-P", "deep"]),
    ],
)
def test_replay_argv_removes_session_and_prompt_args(
    launcher: list[str], expected: list[str]
) -> None:
    assert replay_argv(launcher) == expected


def test_resume_run_adds_resume_args_without_changing_directory() -> None:
    entry = ResumeEntry(VALID_ID, "/work/.local/superpowers", ("claude", "--model", "opus"), None)
    assert resume_run(entry).endswith(f" --model opus --resume {VALID_ID}")
    assert "--settings" in resume_run(entry)
    assert resume_run(entry).startswith("exec claude ")


@pytest.mark.parametrize("option", [("--settings", "/custom.json"), ("--settings=/custom.json",)])
def test_resumed_launcher_keeps_explicit_settings(option):
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb", *option), None)
    assert resume_run(entry).count("--settings") == 1
    assert "/custom.json" in resume_run(entry)


def test_resume_without_claude_enabled_keeps_launcher():
    entry = ResumeEntry(VALID_ID, "/work", ("claude",), None)
    assert resume_run(entry, enabled=False) == f"exec claude --resume {VALID_ID}"


def test_resume_settings_added_before_resume():
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), None)
    assert "--settings" in resume_run(entry)
    assert resume_run(entry).endswith(f" --resume {VALID_ID}")


def test_restore_matches_and_deduplicates_windows(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True}})
    step = AutostartStep(name="claude", run="exec claude", env={"keep": "yes"})
    entries = [
        ResumeEntry(VALID_ID, "/work", ("claude",), "claude"),
        ResumeEntry(VALID_ID, "/work", ("claude",), "claude"),
    ]
    result = restore_steps(cfg, [step], entries, prompted=None, extra_env={"ROLE": "child"})
    assert result[0].run == resume_run(entries[0])
    assert result[0].env == {"keep": "yes", "JAILBEE_BOOT_SESSION_ID": VALID_ID}
    assert result[1].name == "claude-2"
    assert result[1].env["ROLE"] == "child"


def test_restore_classifies_executable_not_step_name(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    steps = [
        AutostartStep(name="claude", run="exec codex"),
        AutostartStep(name="proxy", run="exec env DEMO=proxy claude-jb", env={"PROXY": "yes"}),
    ]
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "proxy")
    result = restore_steps(make_cfg(tmp_path), steps, [entry], prompted=None, extra_env={})
    assert result[0] == steps[0]
    assert len(result) == 2
    assert result[1].env["PROXY"] == "yes"
    assert result[1].env.get("DEMO") == "proxy"
    assert result[1].run.endswith(f"--resume {VALID_ID}")


def test_exact_custom_resume_suppresses_only_unused_claude(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    steps = [
        AutostartStep(name="claude", run="exec claude"),
        AutostartStep(name="proxy", run="exec claude-jb"),
    ]
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "proxy")
    result = restore_steps(make_cfg(tmp_path), steps, [entry], prompted=None, extra_env={})
    assert [step.name for step in result] == ["proxy"]
    assert result[0].run.endswith(f"--resume {VALID_ID}")
    assert (
        restore_steps(make_cfg(tmp_path), steps, [entry], prompted="claude", extra_env={})[0]
        == steps[0]
    )


def test_unmatched_resume_does_not_replace_codex_named_claude(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    step = AutostartStep(name="claude", run="exec codex")
    entry = ResumeEntry(VALID_ID, "/work", ("claude",), "other")
    result = restore_steps(make_cfg(tmp_path), [step], [entry], prompted=None, extra_env={})
    assert result[0] == step
    assert result[1].run.endswith(f"--resume {VALID_ID}")


def test_fallback_prefers_enabled_launcher_config(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(
        tmp_path,
        agents={
            "claude": {"enabled": True},
            "disabled": {"enabled": False, "command": "claude-jb", "env": {"WHICH": "disabled"}},
            "enabled": {"enabled": True, "command": "claude-jb", "env": {"WHICH": "enabled"}},
        },
    )
    step = AutostartStep(name="claude", run="exec claude")
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "other")
    [restored] = restore_steps(cfg, [step], [entry], prompted=None, extra_env={})
    assert restored.env["WHICH"] == "enabled"


def test_restore_fallback_preserves_inline_launcher_environment(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(
        tmp_path,
        agents={
            "claude": {"enabled": True},
            "proxy": {"enabled": True, "command": "env DEMO=proxy claude-jb"},
        },
    )
    step = AutostartStep(name="claude", run="exec claude")
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "other")
    [restored] = restore_steps(cfg, [step], [entry], prompted=None, extra_env={})
    assert restored.env["DEMO"] == "proxy"


def test_restore_two_unmatched_sessions_preserves_default_slot(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    other_id = "abcdefab-abcd-1234-abcd-1234567890ab"
    steps = [AutostartStep(name="claude", run="exec claude")]
    entries = [
        ResumeEntry(VALID_ID, "/work", ("claude",), "other"),
        ResumeEntry(other_id, "/work", ("claude",), "other"),
    ]
    result = restore_steps(make_cfg(tmp_path), steps, entries, prompted=None, extra_env={})
    assert [step.name for step in result] == ["claude", "other"]
    assert [step.env["JAILBEE_BOOT_SESSION_ID"] for step in result] == [VALID_ID, other_id]


@pytest.mark.parametrize("launcher", ["claude", "claude-jb"])
@pytest.mark.parametrize("reverse", [False, True])
def test_restore_reserves_exact_window_before_fallback(make_cfg, tmp_path, launcher, reverse):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    other_id = "abcdefab-abcd-1234-abcd-1234567890ab"
    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True}})
    default = AutostartStep(name="claude", run="exec claude", env={"DEFAULT": "yes"})
    entries = [
        ResumeEntry(other_id, "/work", (launcher, "--model", "sonnet"), "extra"),
        ResumeEntry(VALID_ID, "/work", (launcher, "--model", "opus"), "claude"),
    ]
    if reverse:
        entries.reverse()
    result = restore_steps(cfg, [default], entries, prompted=None, extra_env={})
    assert len(result) == 2
    by_name = {step.name: step for step in result}
    assert set(by_name) == {"claude", "extra"}
    assert by_name["claude"].run.endswith(f"--model opus --resume {VALID_ID}")
    assert by_name["claude"].env["DEFAULT"] == "yes"
    assert by_name["extra"].run.endswith(f"--model sonnet --resume {other_id}")


@pytest.mark.parametrize("reverse", [False, True])
def test_restore_custom_exact_before_default_fallback(make_cfg, tmp_path, reverse):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    proxy_id = "abcdefab-abcd-1234-abcd-1234567890ab"
    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True}})
    steps = [
        AutostartStep(name="claude", run="exec claude", env={"DEFAULT": "yes"}),
        AutostartStep(name="claude-proxy", run="exec claude-jb", env={"PROXY": "yes"}),
    ]
    entries = [
        ResumeEntry(proxy_id, "/work", ("claude-jb", "-P", "codex"), "claude-proxy"),
        ResumeEntry(VALID_ID, "/work", ("claude", "--model", "opus"), "extra"),
    ]
    if reverse:
        entries.reverse()
    result = restore_steps(cfg, steps, entries, prompted=None, extra_env={})
    assert len(result) == 2
    by_name = {step.name: step for step in result}
    assert by_name["claude-proxy"].run.startswith("exec claude-jb ")
    assert by_name["claude-proxy"].run.endswith(f"-P codex --resume {proxy_id}")
    assert by_name["claude-proxy"].env["PROXY"] == "yes"
    assert by_name["claude"].run.endswith(f"--model opus --resume {VALID_ID}")


def test_restore_fallback_merges_launcher_config_env(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(
        tmp_path,
        agents={
            "claude": {"enabled": True},
            "proxy": {
                "enabled": True,
                "command": "claude-jb",
                "env": {"SHARED": "proxy", "PROXY": "yes"},
            },
        },
    )
    step = AutostartStep(
        name="claude", run="exec claude", env={"DEFAULT": "yes", "SHARED": "default"}
    )
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "extra")
    [restored] = restore_steps(cfg, [step], [entry], prompted=None, extra_env={})
    assert restored.env == {
        "DEFAULT": "yes",
        "SHARED": "proxy",
        "PROXY": "yes",
        "JAILBEE_BOOT_SESSION_ID": VALID_ID,
    }
    assert restored.run.startswith("exec claude-jb ")


def test_restore_fallback_preserves_default_env_and_avoids_other_agent_window(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True}})
    steps = [
        AutostartStep(name="claude", run="exec claude-jb", env={"DEFAULT": "yes"}),
        AutostartStep(name="codex", run="exec codex", env={"OTHER": "yes"}),
    ]
    entry = ResumeEntry(VALID_ID, "/work", ("claude", "--model", "opus"), "codex")
    result = restore_steps(cfg, steps, [entry], prompted=None, extra_env={})
    assert len(result) == 2
    assert result[1] == steps[1]
    assert result[0].name == "claude"
    assert result[0].env == {"DEFAULT": "yes", "JAILBEE_BOOT_SESSION_ID": VALID_ID}
    assert result[0].run.endswith(f"--model opus --resume {VALID_ID}")


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("matched", [False, True])
def test_restore_settings_follow_claude_config(make_cfg, tmp_path, enabled, matched):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": enabled}})
    steps = [AutostartStep(name="claude", run="exec claude")] if matched else []
    entry = ResumeEntry(VALID_ID, "/work", ("claude", "--model", "opus"), "claude")
    [restored] = restore_steps(cfg, steps, [entry], prompted=None, extra_env={})
    assert ("--settings" in restored.run) is enabled
    assert restored.run.endswith(f"--model opus --resume {VALID_ID}")


def test_restore_keeps_prompted_default_and_restores_other_window(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    step = AutostartStep(name="claude", run="prompt")
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), "extra")
    result = restore_steps(make_cfg(tmp_path), [step], [entry], prompted="claude", extra_env={})
    assert len(result) == 2
    assert result[0] == step
    assert result[1].name == "extra"
    assert result[1].run.endswith(f"--resume {VALID_ID}")


def test_restore_without_snapshot_leaves_steps_unchanged(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    step = AutostartStep(name="claude", run="exec claude")
    assert restore_steps(make_cfg(tmp_path), [step], [], prompted=None, extra_env={}) == [step]


def test_restore_drops_prompted_window(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    step = AutostartStep(name="claude", run="prompt")
    entry = ResumeEntry(VALID_ID, "/work", ("claude",), "claude")
    assert restore_steps(make_cfg(tmp_path), [step], [entry], prompted="claude", extra_env={}) == [
        step
    ]


def test_boot_allocates_all_resumes_around_existing_shell(make_cfg, tmp_path, mocker):
    from jailbee.autostart import AutostartTrigger, run_autostart

    other_id = "abcdefab-abcd-1234-abcd-1234567890ab"
    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True, "autostart": True}})
    incus = mocker.Mock()
    incus.config_get.return_value = None
    incus.list_containers.return_value = []
    mocker.patch(
        "jailbee.agent_resume.boot_entries",
        return_value=[
            ResumeEntry(VALID_ID, "/work", ("claude",), "bash"),
            ResumeEntry(other_id, "/work", ("claude",), "bash"),
        ],
    )
    mocker.patch("jailbee.tmux.ensure_session")
    launch = mocker.patch("jailbee.tmux.run_step")

    run_autostart(cfg, incus, "box", AutostartTrigger.ON_START, repo_dir="/work")

    assert launch.call_count == 2
    first, extra = [call.kwargs for call in launch.call_args_list]
    assert first["name"] == "claude"
    assert first["command"].endswith(f"--resume {VALID_ID}")
    assert extra["name"] == "bash"
    assert extra["command"].endswith(f"--resume {other_id}")
    assert extra["replace"] is False
    assert "JAILBEE_BOOT_EXTRA_WINDOW" not in extra["env"]


def test_boot_restores_off_window_session_without_extra_default(make_cfg, tmp_path, mocker):
    from jailbee.autostart import AutostartTrigger, run_autostart

    cfg = make_cfg(
        tmp_path, shared_dir=tmp_path, agents={"claude": {"enabled": True, "autostart": True}}
    )
    transcript = tmp_path / "claude" / "projects" / "-work" / f"{VALID_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"last-prompt","lastPrompt":"Continue the task"}\n')
    incus = mocker.Mock()
    incus.config_get.return_value = None
    incus.list_containers.return_value = []
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": VALID_ID,
                    "cwd": "/work",
                    "launcher": ["claude", "--model", "opus"],
                    "window": "extra-claude",
                }
            ],
        }
    )
    mocker.patch("jailbee.tmux.ensure_session")
    launch = mocker.patch("jailbee.tmux.run_step")

    run_autostart(cfg, incus, "box", AutostartTrigger.ON_START, repo_dir="/work")

    assert launch.call_count == 1
    assert launch.call_args.kwargs["name"] == "claude"
    assert launch.call_args.kwargs["command"].endswith(f" --resume {VALID_ID}")


@pytest.mark.parametrize(
    ("window", "project"),
    [("claude", "-work"), ("extra-claude", "-work"), ("extra-claude", "-work-frontend")],
)
def test_boot_restore_only_resumes_repo_root_sessions(
    make_cfg, tmp_path, mocker, caplog, window, project
):
    from jailbee.autostart import AutostartTrigger, run_autostart

    cfg = make_cfg(
        tmp_path, shared_dir=tmp_path, agents={"claude": {"enabled": True, "autostart": True}}
    )
    transcript = tmp_path / "claude" / "projects" / project / f"{VALID_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"last-prompt","lastPrompt":"Continue the task"}\n')
    incus = mocker.Mock()
    incus.config_get.return_value = None
    incus.list_containers.return_value = []
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": VALID_ID,
                    "cwd": "/work/.local/superpowers",
                    "launcher": ["claude", "--model", "opus"],
                    "window": window,
                }
            ],
        }
    )
    mocker.patch("jailbee.tmux.ensure_session")
    launch = mocker.patch("jailbee.tmux.run_step")

    run_autostart(cfg, incus, "box", AutostartTrigger.ON_START, repo_dir="/work")

    if project == "-work-frontend":
        assert not any("--resume" in call.kwargs["command"] for call in launch.call_args_list)
        assert VALID_ID in caplog.text
        assert "belongs to another directory" in caplog.text
        assert ["jailbee", "_agent-snapshot", "--ack-boot", VALID_ID] in [
            call.args[1] for call in incus.exec.call_args_list
        ]
        return

    [restored] = [call.kwargs for call in launch.call_args_list if call.kwargs["name"] == "claude"]
    assert restored["cwd"] == "/work"
    assert restored["env"]["REPO_DIR"] == "/work"
    assert restored["command"].startswith("exec claude ")
    assert restored["command"].endswith(f" --model opus --resume {VALID_ID}")
    assert ".local/superpowers" not in restored["command"]


def test_boot_entries_checks_transcripts(make_cfg, tmp_path, mocker):
    from jailbee.agent_resume import boot_entries

    cfg = make_cfg(tmp_path, shared_dir=tmp_path)
    incus = mocker.Mock()
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": VALID_ID,
                    "cwd": "/work",
                    "launcher": ["claude"],
                    "window": None,
                }
            ],
        }
    )
    assert boot_entries(cfg, incus, "box", "/work") == []
    incus.exec_capped.assert_called_once_with(
        "box",
        ["jailbee", "_agent-snapshot", "--boot"],
        max_bytes=65536,
        uid=cfg.container_user.uid,
        timeout=15,
    )


def test_retained_boot_discards_sessions_without_transcripts(make_cfg, tmp_path, mocker):
    from jailbee.agent_resume import boot_entries

    cfg = make_cfg(tmp_path, shared_dir=tmp_path)
    incus = mocker.Mock()
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": VALID_ID,
                    "cwd": "/work",
                    "launcher": ["claude"],
                    "window": None,
                }
            ],
        }
    )
    assert boot_entries(cfg, incus, "box", "/work", retain=True) == []
    incus.exec.assert_called_once_with(
        "box",
        ["jailbee", "_agent-snapshot", "--ack-boot", VALID_ID],
        uid=cfg.container_user.uid,
        timeout=15,
    )


def test_boot_and_capture_handle_incus_errors(make_cfg, tmp_path, mocker):
    from jailbee.agent_resume import boot_entries, capture
    from jailbee.incus import IncusError

    cfg = make_cfg(tmp_path)
    incus = mocker.Mock()
    incus.exec.side_effect = IncusError("offline")
    incus.exec_capped.side_effect = IncusError("offline")
    capture(cfg, incus, "box")
    assert boot_entries(cfg, incus, "box", "/work") == []
    incus.exec.assert_called_once_with(
        "box", ["jailbee", "_agent-snapshot", "--capture"], uid=cfg.container_user.uid, timeout=15
    )


def test_restore_inherits_matching_custom_launcher_env(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps

    cfg = make_cfg(tmp_path)
    from jailbee.config.models_agents import ClaudeAgentConfig

    agent = ClaudeAgentConfig(command="claude-jb -P codex", env={"TOKEN": "value"}, autostart=False)
    cfg = cfg.model_copy(update={"agents": {"claude": agent}})
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb", "-P", "codex"), None)
    result = restore_steps(cfg, [], [entry], prompted=None, extra_env={"ROLE": "child"})
    assert result[0].env == {
        "ROLE": "child",
        "TOKEN": "value",
        "JAILBEE_BOOT_SESSION_ID": VALID_ID,
        "JAILBEE_BOOT_EXTRA_WINDOW": "1",
    }
    assert result[0].background and result[0].continue_on_error


def test_restore_deduplicates_sanitized_window_names(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    step = AutostartStep(name="work space", run="other")
    entry = ResumeEntry(VALID_ID, "/work", ("claude",), "work space")
    result = restore_steps(make_cfg(tmp_path), [step], [entry], prompted=None, extra_env={})
    assert result[1].name == "work_space-2"


def test_restore_reserves_configured_step_windows(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import Autostart, AutostartStep

    cfg = make_cfg(tmp_path).model_copy(
        update={"autostart": Autostart(on_start=[AutostartStep(name="work space", run="service")])}
    )
    entry = ResumeEntry(VALID_ID, "/work", ("claude",), "work_space")
    result = restore_steps(cfg, [], [entry], prompted=None, extra_env={})
    assert result[0].name == "work_space-2"


@pytest.mark.parametrize(
    "option",
    [
        "--autocompact",
        "--remote-control-session-name-prefix",
        "--prompt-suggestions",
        "--worktree",
        "-w",
        "--debug",
        "-d",
        "--remote-control",
        "--permission-prompts",
        "--environment",
    ],
)
def test_replay_preserves_current_option_values(option):
    assert replay_argv(["claude", option, "value"]) == ["claude", option, "value"]


def test_restore_hostile_window_is_safe(make_cfg, tmp_path):
    from jailbee.agent_resume import restore_steps

    entry = ResumeEntry(VALID_ID, "/work", ("claude",), "[/]\x1b[31m")
    name = restore_steps(make_cfg(tmp_path), [], [entry], prompted=None, extra_env={})[0].name
    assert "[" not in name and "\x1b" not in name and len(name) <= 64


def test_hostile_windows_run_through_serial_driver(make_cfg, tmp_path, mocker, capsys):
    from jailbee import autostart
    from jailbee.agent_resume import restore_steps
    from jailbee.config import AutostartChain, AutostartStage

    cfg = make_cfg(tmp_path)
    entries = [
        ResumeEntry(VALID_ID, "/work", ("claude",), "[/]\x1b[31m"),
        ResumeEntry(VALID_ID, "/work", ("claude",), "good"),
    ]
    steps = restore_steps(cfg, [], entries, prompted=None, extra_env={})
    launch = mocker.patch("jailbee.tmux.run_step")
    chain = AutostartChain(name="agent", steps=steps)
    stage = AutostartStage(stage="agent", chains=[chain])
    progress = []
    autostart._run_chain_serially(
        cfg,
        mocker.Mock(),
        "box",
        stage,
        chain,
        "/work",
        on_progress=lambda *args: progress.append(args),
    )
    assert launch.call_count == 2
    assert launch.call_args_list[1].kwargs["name"] == "good"
    assert all("\x1b" not in str(event) and "[/]" not in str(event) for event in progress)
    output = capsys.readouterr()
    assert "\x1b" not in output.out + output.err


@pytest.mark.parametrize("window", ["claude", "other"])
def test_restore_skips_dynamic_inline_values_but_keeps_literals(make_cfg, tmp_path, window):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    command = (
        r"""env DYNAMIC=stale DYNAMIC="$HOME" PARAM=${HOME} CMD=$(whoami) """
        r"""TICK=`id` ARITH=$((1+2)) POS=$1 SPECIAL="$?" PID=$$ """
        r"""ANSI=$'text' LOCALE=$"text" """
        + "JOINED=$\\\nHOME "
        + r"""TILDE=~/x GLOB=*.py BRACE={a,b} SINGLE='$HOME' ESC=\$HOME """
        r"""DOUBLE="literal value" PATTERN="^ready$" END=ready$ EMPTY= PLAIN=ok """
        + "UNICODE=a\u00a0b claude-jb"
    )
    cfg = make_cfg(
        tmp_path,
        agents={
            "claude": {
                "enabled": True,
                "command": command,
                "env": {"DYNAMIC": "configured", "BASE": "yes"},
            }
        },
    )
    step = AutostartStep(
        name="claude", run="exec " + command, env={"DYNAMIC": "configured", "BASE": "yes"}
    )
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), window)
    [restored] = restore_steps(cfg, [step], [entry], prompted=None, extra_env={})
    assert restored.run.endswith(f"--resume {VALID_ID}")
    assert restored.env == {
        "DYNAMIC": "configured",
        "BASE": "yes",
        "SINGLE": "$HOME",
        "ESC": "$HOME",
        "DOUBLE": "literal value",
        "PATTERN": "^ready$",
        "END": "ready$",
        "EMPTY": "",
        "PLAIN": "ok",
        "UNICODE": "a\u00a0b",
        "JAILBEE_BOOT_SESSION_ID": VALID_ID,
    }


@pytest.mark.parametrize("window", ["claude", "other"])
def test_restore_skips_unsupported_escaped_values_and_quoted_keys(make_cfg, tmp_path, window):
    from jailbee.agent_resume import restore_steps
    from jailbee.config.models_agents import AutostartStep

    command = (
        r"""env DOLLAR="\$HOME" TICK="\`literal" KEY=stale 'KEY='"$HOME" """
        + "JOIN=first\\\nsecond SAFE=ok claude-jb"
    )
    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True, "command": command}})
    step = AutostartStep(name="claude", run="exec " + command, env={"KEY": "configured"})
    entry = ResumeEntry(VALID_ID, "/work", ("claude-jb",), window)
    [restored] = restore_steps(cfg, [step], [entry], prompted=None, extra_env={})
    assert restored.run.endswith(f"--resume {VALID_ID}")
    assert restored.env == {"KEY": "configured", "SAFE": "ok", "JAILBEE_BOOT_SESSION_ID": VALID_ID}
