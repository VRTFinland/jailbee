from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from jailbee.orchestration import actions, agent_watch, labels
from jailbee.orchestration.protocol import RestartManifest
from jailbee.orchestration.runner import Runner
from jailbee.orchestration.state import load_queue, load_reservations
from jailbee.orchestration.watch import WatchEntry, load_watch, register
from tests.test_orchestration_lifecycle_ops import Rig
from tests.test_orchestration_lifecycle_ops import seams as lifecycle_seams


@pytest.fixture
def seams(monkeypatch):
    return lifecycle_seams.__wrapped__(monkeypatch)


def restart(**kwargs) -> RestartManifest:
    return RestartManifest.model_validate(
        dict(version=1, id="r-new", type="restart", child="c1", prompt="new task", agent_only=True)
        | kwargs
    )


@pytest.fixture
def session(monkeypatch):
    from tests.conftest import make_config, with_agent

    monkeypatch.setattr(
        "tests.test_orchestration_lifecycle_ops.make_config",
        lambda path: with_agent(
            make_config(path),
            "claude",
            enabled=True,
            prompt_args='"$(cat "$JAILBEE_INITIAL_PROMPT_FILE")"',
        ),
    )
    original_init = Rig.__init__

    def init(rig, *args, **kwargs):
        original_init(rig, *args, **kwargs)
        live_labels = dict(rig.child.config)
        rig.incus.config_get_checked.side_effect = lambda name, key: live_labels.get(key)
        rig.incus.config_unset_checked.side_effect = lambda name, key: live_labels.pop(key, None)
        rig.incus.config_set.side_effect = lambda name, key, value: live_labels.__setitem__(
            key, value
        )

    monkeypatch.setattr(Rig, "__init__", init)
    launch = MagicMock()
    monkeypatch.setattr(actions, "live_job_kind", MagicMock(return_value=None))
    monkeypatch.setattr(
        agent_watch, "probe", MagicMock(return_value=agent_watch.AgentStatus(True, "claude"))
    )
    return launch


@pytest.mark.parametrize(
    "running,extra,detail",
    [
        (False, {}, "must be running"),
        (True, {}, "working"),
        (True, {"autostart_profile": "heavy"}, "autostart_profile"),
    ],
)
def test_agent_only_refusal(tmp_path, seams, session, running, extra, detail):
    rig = Rig(tmp_path, running=running)
    out = actions.handle_restart(rig.ctx(), restart(**extra))
    assert out.state == "refused" and detail in out.detail
    seams["boot"].assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()
    assert load_queue(tmp_path) == {}


@pytest.mark.parametrize(
    "state,clear,waiters,processes_clear,allowed,reason",
    [
        ("shell", True, True, False, True, ""),
        ("idle", True, False, True, True, ""),
        ("idle", True, False, False, False, "background commands"),
        ("shell", True, False, False, False, "background commands"),
        ("shell", True, None, None, False, "process state unknown"),
        ("waiting", True, True, False, False, "waiting"),
        ("busy", True, True, False, False, "busy"),
        ("idle", False, False, True, False, "subagents"),
        ("shell", False, True, False, False, "subagents"),
        (None, True, True, False, False, "unreadable session"),
    ],
)
def test_agent_only_relaunches_only_proven_idle_agent(
    tmp_path, seams, session, monkeypatch, state, clear, waiters, processes_clear, allowed, reason
):
    import json

    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True)
    monkeypatch.setattr(agent_session, "relaunch", session)
    monkeypatch.setattr(agent_watch, "probe", agent_watch_probe)
    rig.incus.exec.return_value = json.dumps(
        {
            "alive": True,
            "agent": "claude",
            "pid": 123,
            "proc_start": 42,
            "waiters_only": waiters,
            "processes_clear": processes_clear,
            "process_snapshot": "stable",
        }
    )
    adapter = MagicMock()
    adapter.read_sessions.return_value = (
        [AgentSession("claude", 123, 42, state, None, rig.ctx().now, 1)] if state else []
    )
    adapter.read_activity.return_value = AgentActivity(None, None, background_clear=clear)
    monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda name: adapter)
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == ("started" if allowed else "refused"), out.detail
    assert session.called is allowed
    if not allowed:
        assert reason in out.detail
        rig.incus.config_unset_checked.assert_not_called()
    seams["boot"].assert_not_called()


@pytest.mark.parametrize(
    "change", ["busy", "session", "activity", "process", "snapshot", "unknown", "none"]
)
def test_agent_only_rechecks_after_relaunch_preparation(
    tmp_path, seams, session, monkeypatch, change
):
    from dataclasses import replace

    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True)
    original = agent_watch.AgentStatus(
        True,
        "claude",
        pid=123,
        proc_start=42,
        waiters_only=True,
        processes_clear=False,
        process_snapshot="stable",
    )
    live = [original]
    adapter = MagicMock()
    current = AgentSession("claude", 123, 42, "shell", None, rig.ctx().now, 1)
    adapter.read_sessions.return_value = [current]
    activity = AgentActivity(None, None, background_clear=True)
    adapter.read_activity.return_value = activity
    monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda name: adapter)
    monkeypatch.setattr(agent_watch, "probe", lambda *a, **kw: live[0])

    def prepare(*args):
        # This happens inside relaunch, after labels and launch environment reads.
        if change == "busy":
            adapter.read_sessions.return_value = [replace(current, state="busy")]
        elif change == "session":
            adapter.read_sessions.return_value = [replace(current, updated_at=2)]
        elif change == "activity":
            adapter.read_activity.return_value = replace(activity, modified=2)
        elif change == "process":
            live[0] = replace(original, waiters_only=False)
        elif change == "snapshot":
            live[0] = replace(original, process_snapshot="changed")
        elif change == "unknown":
            live[0] = None
        return "/repo"

    monkeypatch.setattr(agent_session.lifecycle, "container_repo_dir", prepare)
    kill = MagicMock()
    write = MagicMock()
    launch = MagicMock()
    monkeypatch.setattr(agent_session.tmux, "kill_window", kill)
    monkeypatch.setattr(agent_session.tmux, "ensure_session", MagicMock())
    monkeypatch.setattr(agent_session.initial_prompt, "write_prompt", write)
    monkeypatch.setattr(agent_session.tmux, "launch_step", launch)
    out = actions.handle_restart(rig.ctx(), restart())
    allowed = change == "none"
    assert out.state == ("started" if allowed else "refused"), out.detail
    assert kill.called is allowed
    assert write.called is allowed
    assert launch.called is allowed
    if not allowed:
        assert load_watch(tmp_path) == {}


agent_watch_probe = agent_watch.probe


@pytest.mark.parametrize(
    "command,extra,allowed",
    [
        ("python -P -m jailbee.container_main inbox wait --timeout none", None, True),
        ("python -P -m jailbee.container_main inbox follow", None, True),
        ("python -P -m jailbee.container_main inbox wait", "sleep 600", False),
        ("python -P -m jailbee.container_main inbox wait", "pytest", False),
        ("jailbee service logs x --wait ready", None, False),
    ],
)
def test_agent_only_restart_uses_live_process_probe(
    tmp_path, seams, session, monkeypatch, capsys, command, extra, allowed
):
    import json
    from pathlib import Path

    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.orchestration import agent_session

    def stat(pid, parent, comm):
        return f"{pid} ({comm}) " + " ".join(["S", str(parent)] + ["0"] * 17 + ["42"])

    files = {
        "/proc/123/stat": stat(123, 1, "claude"),
        "/proc/124/stat": stat(124, 123, "bash"),
        "/proc/125/stat": stat(125, 124, "python"),
        "/proc/124/cmdline": b"bash\0-c\0jailbee inbox wait --timeout none\0",
        "/proc/125/cmdline": ("\0".join(command.split()) + "\0").encode(),
        "/proc/sys/kernel/random/boot_id": "boot",
    }
    pids = [123, 124, 125]
    if extra:
        pids.append(126)
        files["/proc/126/stat"] = stat(126, 124, "sleep")
        files["/proc/126/cmdline"] = ("\0".join(extra.split()) + "\0").encode()

    def read(path, *args, **kwargs):
        if str(path) in files:
            return files[str(path)]
        raise FileNotFoundError(str(path))

    rig = Rig(tmp_path, running=True)
    adapter = MagicMock()
    adapter.read_sessions.return_value = [
        AgentSession("claude", 123, 42, "shell", None, rig.ctx().now, 1)
    ]
    adapter.read_activity.return_value = AgentActivity(None, None, background_clear=True)
    monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda name: adapter)
    monkeypatch.setattr(agent_session, "relaunch", session)
    monkeypatch.setattr(agent_watch, "probe", agent_watch_probe)

    def execute(name, argv, **kwargs):
        # Execute the production probe, replacing only its /proc filesystem.
        with monkeypatch.context() as patch:
            files[argv[3]] = json.dumps(
                {"pid": 123, "start": "42", "boot": "boot", "agent": "claude"}
            )
            patch.setattr(Path, "read_text", read)
            patch.setattr(Path, "read_bytes", read)
            patch.setattr(Path, "iterdir", lambda path: iter(Path(f"/proc/{pid}") for pid in pids))
            patch.setattr("sys.argv", ["probe", *argv[3:]])
            exec(compile(argv[2], "probe", "exec"), {})
            return capsys.readouterr().out

    rig.incus.exec.side_effect = execute
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == ("started" if allowed else "refused"), out.detail
    assert session.called is allowed


@pytest.mark.parametrize("mode", ["keep", "change", "default"])
def test_agent_only_relaunch_at_capacity_without_boot_or_queue(
    tmp_path, seams, session, monkeypatch, mode
):
    from jailbee.orchestration import agent_session

    old = Runner(agent="claude", model="sonnet")
    selected = Runner(agent="claude", model="opus")
    default = Runner(agent="claude", model="haiku")
    expected = {"keep": old, "change": selected, "default": default}[mode]
    rig = Rig(
        tmp_path,
        running=True,
        limit=1,
        config={labels.STATE: labels.STATE_DONE, labels.RUNNER: old.to_label()},
    )
    monkeypatch.setattr(agent_session, "relaunch", session)
    monkeypatch.setattr(actions, "runner_problems", MagicMock(return_value=[]))
    monkeypatch.setattr(actions.ActionContext, "default_runner", lambda self: (default, "repo"))
    opts = {} if mode == "keep" else {"runner": selected.model_dump() if mode == "change" else None}
    out = actions.handle_restart(rig.ctx(), restart(on_done="keep", **opts))
    assert out.state == "started"
    seams["boot"].assert_not_called()
    seams["stop"].assert_not_called()
    session.assert_called_once()
    args, kwargs = session.call_args
    assert args == (
        rig.cfg,
        rig.incus,
        rig.child.full,
        actions.child_preamble("orch") + "\n\nnew task",
    )
    assert kwargs.pop("idle_evidence", None) is None
    assert kwargs.pop("checkpoint_session", None) is None
    assert kwargs.pop("still_offered", None) is None
    assert kwargs == {"runner": expected, "old_agent": "claude", "resume": None}
    (entry,) = load_watch(tmp_path)[rig.sender.full]
    assert entry.ref == "r-new" and entry.supervise and entry.agent_only and not entry.confirmed
    assert load_queue(tmp_path) == {} and load_reservations(tmp_path) == {}
    rig.incus.config_unset_checked.assert_any_call(rig.child.full, labels.STATE)
    rig.incus.config_unset_checked.assert_any_call(rig.child.full, labels.DONE_SHA)
    rig.incus.config_set.assert_any_call(rig.child.full, labels.ON_DONE, "keep")
    if mode == "keep":
        assert not any(c.args[1] == labels.RUNNER for c in rig.incus.config_set.call_args_list)
        assert not any(
            c.args[1] == labels.RUNNER for c in rig.incus.config_unset_checked.call_args_list
        )
    else:
        rig.incus.config_set.assert_any_call(rig.child.full, labels.RUNNER, expected.to_label())


def test_agent_only_restart_relaunch_prompt_has_no_restart_notice(
    tmp_path, seams, session, monkeypatch
):
    rig = Rig(tmp_path, running=True)
    monkeypatch.setattr("jailbee.orchestration.agent_session.relaunch", session)
    monkeypatch.setattr(
        agent_watch, "probe", MagicMock(return_value=agent_watch.AgentStatus(False, "claude", 0))
    )
    monkeypatch.setattr(actions, "live_job_kind", MagicMock(return_value=None))
    rig.incus.config_get_checked.return_value = ""

    assert actions.handle_restart(rig.ctx(), restart()).state == "started"

    prompt = session.call_args.args[3]
    assert prompt == f"{actions.child_preamble('orch')}\n\nnew task"
    assert "container has restarted" not in prompt
    seams["boot"].assert_not_called()


def test_agent_only_restart_resume_passes_id_to_relaunch(tmp_path, seams, session, monkeypatch):
    import json

    from jailbee.orchestration import agent_session

    session_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    rig = Rig(
        tmp_path,
        running=True,
        config={
            labels.STATE: labels.STATE_DONE,
            labels.AGENT_SESSIONS: json.dumps([session_id]),
        },
    )
    adapter = MagicMock()
    adapter.resume_args.return_value = "--resume"
    adapter.session_exists.return_value = True
    monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda name: adapter)
    monkeypatch.setattr(agent_session, "relaunch", session)
    assert actions.handle_restart(rig.ctx(), restart(resume="last")).state == "started"
    assert session.call_args.kwargs["resume"] == session_id
    rig.incus.config_set.assert_any_call(rig.child.full, labels.RESUME, session_id)


def test_agent_only_clears_previous_resume_before_relaunch(tmp_path, seams, session, monkeypatch):
    import json

    from jailbee.orchestration import agent_session

    session_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    rig = Rig(
        tmp_path,
        running=True,
        config={
            labels.STATE: labels.STATE_DONE,
            labels.AGENT_SESSIONS: json.dumps([session_id]),
        },
    )
    live = dict(rig.child.config)
    rig.incus.config_get_checked.side_effect = lambda name, key: live.get(key)
    rig.incus.config_unset_checked.side_effect = lambda name, key: live.pop(key, None)
    rig.incus.config_set.side_effect = lambda name, key, value: live.__setitem__(key, value)
    adapter = MagicMock()
    adapter.resume_args.return_value = "--resume"
    adapter.session_exists.return_value = True
    monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda name: adapter)
    observed = []
    session.side_effect = lambda *args, **kwargs: observed.append(
        (live.get(labels.RESUME), kwargs["resume"])
    )
    monkeypatch.setattr(agent_session, "relaunch", session)
    assert actions.handle_restart(rig.ctx(), restart(resume="last")).state == "started"
    assert live[labels.RESUME] == session_id
    live[labels.STATE] = labels.STATE_DONE
    assert actions.handle_restart(rig.ctx(), restart()).state == "started"
    assert observed == [(session_id, session_id), (None, None)]
    assert labels.RESUME not in live


@pytest.mark.parametrize(
    "status,confirmed,allowed",
    [
        (None, True, False),
        (agent_watch.AgentStatus(False), False, False),
        (agent_watch.AgentStatus(False), True, True),
        (agent_watch.AgentStatus(False, "claude", 0), False, True),
        (agent_watch.AgentStatus(False, "claude", recorded=True), False, True),
        (agent_watch.AgentStatus(True, "claude"), True, False),
    ],
)
def test_agent_only_requires_ended_session_or_accepted_done(
    tmp_path, seams, session, monkeypatch, status, confirmed, allowed
):
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True)
    monkeypatch.setattr(agent_session, "relaunch", session)
    monkeypatch.setattr(agent_watch, "probe", MagicMock(return_value=status))
    register(
        tmp_path,
        rig.sender.full,
        WatchEntry(
            "old",
            rig.child.full,
            "spawn",
            rig.ctx().now.isoformat(),
            supervise=True,
            confirmed=confirmed,
        ),
    )
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == ("started" if allowed else "refused")
    assert session.called == allowed


def test_checkpoint_waiting_detail_has_no_orchestrator_advice(tmp_path, seams, session):
    """Only a refusal advises the orchestrator; the child's notice gets the bare reason."""
    rig = Rig(tmp_path, running=True)
    refusal = actions.handle_restart(rig.ctx(), restart())
    assert refusal.state == "refused"
    assert "wait for accepted done, idle agent or agent exit" in refusal.detail
    waiting = actions._handle_restart_locked(rig.ctx(), restart(), checkpoint=True)
    assert isinstance(waiting, actions.CheckpointWaiting)
    assert waiting.detail == refusal.detail.split("; wait for")[0]
    assert "is working (" in waiting.detail and "wait for" not in waiting.detail
    assert waiting.reason is not None and waiting.detail.endswith(f"({waiting.reason})")
    assert "child `" not in waiting.reason


@pytest.mark.parametrize("job_kind", ["boot", "create", "autostart"])
def test_agent_only_refuses_active_worker(tmp_path, seams, session, monkeypatch, job_kind):
    rig = Rig(tmp_path, running=True, config={labels.STATE: labels.STATE_DONE})
    monkeypatch.setattr(actions, "live_job_kind", MagicMock(return_value=job_kind))
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == "refused" and "working" in out.detail


def test_agent_only_failed_launch_drops_new_watch(tmp_path, seams, session, monkeypatch):
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True, config={labels.STATE: labels.STATE_DONE})
    monkeypatch.setattr(
        agent_session, "relaunch", MagicMock(side_effect=RuntimeError("tmux failed"))
    )
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == "refused" and "tmux failed" in out.detail
    assert load_watch(tmp_path).get(rig.sender.full, []) == []


def test_agent_only_prompt_validation_refuses_before_mutation(
    tmp_path, seams, session, monkeypatch
):
    from jailbee import initial_prompt

    rig = Rig(tmp_path, running=True, config={labels.STATE: labels.STATE_DONE})
    monkeypatch.setattr(
        initial_prompt,
        "validate_prompt_text",
        MagicMock(side_effect=initial_prompt.PromptError("too large")),
    )
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == "refused" and "too large" in out.detail
    rig.incus.config_unset_checked.assert_not_called()


def test_agent_only_requires_durable_watch(tmp_path, seams, session, monkeypatch):
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True, config={labels.STATE: labels.STATE_DONE})
    monkeypatch.setattr(agent_session, "relaunch", session)
    monkeypatch.setattr(
        "jailbee.orchestration.watch.register", MagicMock(side_effect=OSError("disk full"))
    )
    out = actions.handle_restart(rig.ctx(), restart())
    assert out.state == "refused" and "disk full" in out.detail
    session.assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()


def test_agent_only_watch_ignores_boot_jobs_and_reports_new_session(
    tmp_path, seams, session, monkeypatch
):
    from jailbee.orchestration import broker_replies, broker_state, watch

    rig = Rig(tmp_path, running=True)
    ctx = rig.ctx()
    rig.incus.list_containers.return_value = [
        {"name": rig.child.full, "status": "Running", "config": rig.child.config},
        {"name": rig.sender.full, "status": "Running", "config": rig.sender.config},
    ]
    entry = WatchEntry(
        "r-new", rig.child.full, "restart", ctx.now.isoformat(), supervise=True, agent_only=True
    )
    register(tmp_path, rig.sender.full, entry)
    monkeypatch.setattr(watch, "verdict", MagicMock(side_effect=AssertionError("no boot verdict")))
    reply = MagicMock()
    monkeypatch.setattr(broker_replies, "reply", reply)
    memory = broker_state.BrokerMemory()
    broker_replies._settle_watches(ctx, memory, {})
    ctx.now = ctx.now.replace(second=3)
    broker_replies._settle_watches(ctx, memory, {})
    assert reply.call_args.args[2].state == "done"
    assert load_watch(tmp_path)[rig.sender.full][0].confirmed
    monkeypatch.setattr(
        agent_watch, "probe", MagicMock(return_value=agent_watch.AgentStatus(False, "claude", 0))
    )
    deliver = MagicMock()
    monkeypatch.setattr(broker_replies, "deliver", deliver)
    broker_replies._settle_watches(ctx, memory, {})
    assert deliver.call_args.args[3].kind == "blocked"
    assert load_watch(tmp_path).get(rig.sender.full, []) == []


def test_same_round_relaunch_cannot_interrupt_new_work(tmp_path, seams, session, monkeypatch):
    from jailbee.orchestration import agent_session

    rig = Rig(tmp_path, running=True, config={labels.STATE: labels.STATE_DONE})
    ctx = rig.ctx()
    monkeypatch.setattr(agent_session, "relaunch", session)
    assert actions.handle_restart(ctx, restart()).state == "started"
    out = actions.handle_restart(ctx, restart(id="r-second"))
    assert out.state == "refused" and "working" in out.detail
    session.assert_called_once()
    assert load_watch(tmp_path)[rig.sender.full][0].ref == "r-new"
