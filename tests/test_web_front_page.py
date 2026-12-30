"""The front page over `/api/ws`: repo groups, dashboard-core cells, agent state, repo scope.

The expected cells come from the dashboard core (`dashboard.columns` /
`dashboard.format`) and from literals, never from the web view's own code.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from rich.text import Text

from jailbee.accounts.models import AgentActivity
from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.dashboard import format as dfmt
from jailbee.dashboard.columns import default_columns, visible_fields
from jailbee.db import get_engine
from jailbee.git_status import GitStatus
from jailbee.global_config import PromptCacheTtl
from jailbee.host_target import SyncTarget
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    START,
    FakeClock,
    FakeSourceFactory,
    commands_disabled_web_config,
    container,
    pin_sequence,
    repo_group,
    snapshot_of,
)


def agent(state: str) -> AgentSummary:
    return AgentSummary(
        agent="claude", state=state, since=START - timedelta(minutes=5), waiting_for=None, count=1
    )


@pytest.mark.parametrize(
    ("tokens", "window", "label", "urgency"),
    [
        (62_500, 100_000, "62%", "normal"),
        (70_000, 100_000, "70% Warn", "warning"),
        (90_000, 100_000, "90% Pressure", "pressure"),
        (305_000, None, "305k Optimize", "optimize"),
    ],
)
def test_optional_context_column_matches_the_card(tokens, window, label, urgency):
    from dataclasses import replace

    from jailbee.config.models_columns import ColumnConfig, validate_column_blocks
    from jailbee.dashboard.columns import all_column_names
    from jailbee.db.view_prefs import ViewState
    from jailbee.web.view import front_page_view

    assert "context" in all_column_names()
    assert "context" not in default_columns()
    assert validate_column_blocks([("ls", ColumnConfig(fields=["name", "context"]))]) == []
    summary = replace(
        agent("busy"),
        count=2,
        sessions=(
            SessionMark("busy", context_tokens=10_000, context_window=10_000),
            SessionMark("idle", context_tokens=tokens, context_window=window),
        ),
    )
    info = container("alpha-one", agent_status=(summary,))
    snap = snapshot_of(repo_group("alpha", info))
    prefs = ViewState(columns=("name", "context"))
    view = front_page_view(snap, RemoteRepoScope(frozenset()), START, prefs)
    assert [column.name for column in view.columns] == ["name", "context"]
    row = view.repos[0].containers[0]
    assert row.cells[1] == label
    assert row.card.context.context_urgency == urgency
    assert Text.from_markup(visible_fields(START, [info], ["context"])[0].cell(info)).plain == label


def test_context_rules_apply_to_each_dashboard_session_and_the_compact_card(tmp_path):
    from dataclasses import replace

    from jailbee.global_config import load_global_config
    from jailbee.state_service.protocol import decode, encode
    from jailbee.web.view import front_page_view

    path = tmp_path / "global.yaml"
    path.write_text("context_levels: [{model: 'claude-opus-*', warn: 50k, high: 100k}]\n")
    cfg, _ = load_global_config(path)
    summary = replace(
        agent("busy"),
        count=2,
        sessions=(
            SessionMark(
                "busy", context_tokens=100_000, context_window=200_000, model="claude-opus-5-5"
            ),
            SessionMark(
                "idle", context_tokens=90_000, context_window=200_000, model="claude-sonnet-5-5"
            ),
        ),
    )
    info = container("alpha-one", agent_status=(summary,))
    snap = snapshot_of(repo_group("alpha", info), context_levels=tuple(cfg.context_levels))
    received = decode(encode(snap))
    view = front_page_view(received, RemoteRepoScope(frozenset()), START)

    card = view.repos[0].containers[0].card
    assert card.context.context_urgency == "optimize"
    assert [s.context.context_urgency for s in card.sessions] == ["optimize", "normal"]


def test_web_keeps_enabled_columns_even_when_every_value_is_empty():
    from jailbee.db.view_prefs import ViewState
    from jailbee.web.view import front_page_view

    prefs = ViewState(columns=("name", "conflict", "context", "cpu"))
    snap = snapshot_of(repo_group("alpha", container("alpha-one")))
    view = front_page_view(snap, RemoteRepoScope(frozenset()), START, prefs)
    assert tuple(column.name for column in view.columns) == prefs.columns
    assert len(view.repos[0].containers[0].cells) == 4


def test_network_column_is_visible_for_extra_egress_on_a_strict_container():
    from jailbee.db.view_prefs import ViewState
    from jailbee.web.view import front_page_view

    info = container("alpha-one", network="strict", egress_extra=("packages.example",))
    snap = snapshot_of(repo_group("alpha", info))
    scope = RemoteRepoScope(frozenset())
    enabled = front_page_view(snap, scope, START, ViewState(columns=("name", "network")))
    assert [column.name for column in enabled.columns] == ["name", "network"]
    assert enabled.repos[0].containers[0].card.exceptions.egress == ["packages.example"]
    disabled = front_page_view(snap, scope, START, ViewState(columns=("name",)))
    assert [column.name for column in disabled.columns] == ["name"]


@pytest.mark.parametrize(
    "change",
    [
        {"alias": "review"},
        {"network": "loose"},
        {"mode": "mount"},
        {"outbox_pr": 1},
        {"outbox_issue": 1},
        {"pending_pr_actions": 1},
        {"pending_issue_actions": 1},
        {"ahead_count": "2"},
    ],
)
def test_action_fingerprint_changes_with_shared_action_policy_inputs(
    change: dict[str, Any],
) -> None:
    from dataclasses import replace

    from jailbee.git_status import GitStatus
    from jailbee.web.view import front_page_view

    git = GitStatus("clean", "clean", "0", "ok")
    info = container("alpha-one", git_status=git)

    def fingerprint() -> str | None:
        view = front_page_view(
            snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
        )
        return view.repos[0].containers[0].model_dump().get("actions_key")

    original = fingerprint()
    field, value = next(iter(change.items()))
    if field in {"pending_pr_actions", "pending_issue_actions", "ahead_count"}:
        info.git_status = replace(git, **change)
    else:
        setattr(info, field, value)
    assert fingerprint() != original
    # Display-only metrics do not invalidate a settled shared action list.
    settled = fingerprint()
    info.cpu_percent = 50
    assert fingerprint() == settled


def test_action_fingerprint_changes_when_repository_becomes_view_only() -> None:
    from dataclasses import replace

    from jailbee.web.view import front_page_view

    group = repo_group("alpha", container("alpha-one"))
    scope = RemoteRepoScope(frozenset())
    before = front_page_view(snapshot_of(group), scope, START).repos[0].containers[0].actions_key
    after = (
        front_page_view(snapshot_of(replace(group, repo_root=None)), scope, START)
        .repos[0]
        .containers[0]
        .actions_key
    )
    assert before != after


def test_stored_web_columns_and_sort_are_independent_of_tui(tmp_path, monkeypatch) -> None:
    from jailbee.dashboard.columns import COLUMNS_VERSION, seed_view_state
    from jailbee.db.view_prefs import ViewState, save_view_state
    from jailbee.web.view import front_page_view

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    engine = get_engine()
    save_view_state(
        engine, "tui", ViewState(columns=("name", "state"), columns_version=COLUMNS_VERSION)
    )
    save_view_state(
        engine,
        "web",
        ViewState(
            columns=("name", "state", "cpu"),
            sort_field="name",
            sort_desc=True,
            columns_version=COLUMNS_VERSION,
        ),
    )
    snapshot = snapshot_of(
        repo_group(
            "alpha", container("alpha-a", cpu_percent=12), container("alpha-z", cpu_percent=24)
        )
    )
    view = front_page_view(
        snapshot, RemoteRepoScope(frozenset()), START, seed_view_state(engine, "web")
    )
    assert [c.name for c in view.columns] == ["name", "state", "cpu"]
    assert [row.name for row in view.repos[0].containers] == ["alpha-z", "alpha-a"]
    assert seed_view_state(engine, "tui").columns == ("name", "state")


def test_invalid_stored_web_columns_fall_back_without_changing_tui(tmp_path, monkeypatch) -> None:
    from jailbee.dashboard.columns import COLUMNS_VERSION, seed_view_state
    from jailbee.db.view_prefs import ViewState, save_view_state
    from jailbee.web.view import front_page_view

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    engine = get_engine()
    save_view_state(engine, "tui", ViewState(columns=("name",), columns_version=COLUMNS_VERSION))
    save_view_state(
        engine,
        "web",
        ViewState(columns=("removed",), sort_field="removed", columns_version=COLUMNS_VERSION),
    )
    state = seed_view_state(engine, "web")
    assert state.columns == default_columns()
    snapshot = snapshot_of(repo_group("alpha", container("alpha-a")))
    view = front_page_view(snapshot, RemoteRepoScope(frozenset()), START, state)
    assert view.repos[0].containers[0].name == "alpha-a"
    assert "name" in [c.name for c in view.columns]
    assert seed_view_state(engine, "tui").columns == ("name",)


def test_live_create_row_exposes_its_phase() -> None:
    from jailbee.web.view import front_page_view

    info = container("alpha-new", state="—", job_kind="create", job_phase="cloning", job_live=True)
    row = (
        front_page_view(snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START)
        .repos[0]
        .containers[0]
    )
    assert row.model_dump()["create_phase"] == "cloning"


def test_child_counts_include_live_creates_and_orchestration_states() -> None:
    from jailbee.orchestration.view import ChildView
    from jailbee.web.view import front_page_view

    def child(name: str, child_state: str, **kwargs: Any):
        return container(
            name, child=ChildView("alpha-parent", child_state, (), False, ()), **kwargs
        )

    group = repo_group(
        "alpha",
        container("alpha-parent"),
        child("alpha-active", "working", agent_status=(agent("busy"),)),
        child(
            "alpha-creating",
            "working",
            state="—",
            job_kind="create",
            job_phase="cloning",
            job_live=True,
        ),
        child("alpha-done", "done"),
        child("alpha-imported", "imported"),
    )
    rows = (
        front_page_view(snapshot_of(group), RemoteRepoScope(frozenset()), START).repos[0].containers
    )
    parent = next(row for row in rows if row.name == "alpha-parent").model_dump()
    assert parent["child_count"] == 4
    assert parent["active_child_count"] == 2
    assert parent["child_states"] == {"working": 2, "done": 1, "imported": 1}


def test_container_rows_expose_short_names_with_aliases() -> None:
    from jailbee.web.view import front_page_view

    snap = snapshot_of(
        repo_group("alpha", container("alpha-main"), container("alpha-dev", alias="work"))
    )
    rows = front_page_view(snap, RemoteRepoScope(frozenset()), START).repos[0].containers
    assert {row.name: row.model_dump()["short_name"] for row in rows} == {
        "alpha-main": "main",
        "alpha-dev": "work (dev)",
    }


def test_repository_switcher_orders_scoped_repositories_by_latest_real_activity() -> None:
    from jailbee.web.view import front_page_view

    def active(prefix: str, minutes: int):
        summary = AgentSummary(
            "claude",
            "idle",
            START - timedelta(days=2),
            None,
            1,
            activity=AgentActivity(None, None, last_event_at=START - timedelta(minutes=minutes)),
        )
        return repo_group(prefix, container(f"{prefix}-main", agent_status=(summary,)))

    marks = AgentSummary(
        "claude",
        "idle",
        None,
        None,
        1,
        sessions=(SessionMark("idle", last_event_at=START - timedelta(minutes=1)),),
    )
    snap = snapshot_of(
        active("old", 60),
        repo_group("z-empty"),
        active("recent", 2),
        active("recent-tie", 2),
        repo_group("session", container("session-main", agent_status=(marks,))),
        active("secret", 0),
        repo_group("a-empty"),
    )
    assert snap.repository_activity_order == [
        "secret",
        "session",
        "recent",
        "recent-tie",
        "old",
        "a-empty",
        "z-empty",
    ]
    view = front_page_view(snap, RemoteRepoScope(frozenset({"secret"})), START)
    assert view.model_dump()["repository_activity_order"] == [
        "session",
        "recent",
        "recent-tie",
        "old",
        "a-empty",
        "z-empty",
    ]


@pytest.fixture
def factory() -> FakeSourceFactory:
    return FakeSourceFactory()


def open_client(
    factory: FakeSourceFactory, excluded: frozenset[str] = frozenset()
) -> Iterator[tuple[TestClient, str]]:
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(excluded),
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        yield client, client.post("/api/auth", json=body).json()["token"]


@pytest.fixture
def started(factory: FakeSourceFactory) -> Iterator[tuple[TestClient, str]]:
    yield from open_client(factory)


def first_page(client: TestClient, token: str, factory: FakeSourceFactory, snap: Any) -> str:
    """The raw text of the first front-page message after pushing ``snap``."""
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
        ws.receive_json()  # hello
        factory.only.push(snap)
        return ws.receive_text()


@pytest.mark.parametrize("unknown_agent", ["claude", "other"])
def test_incomplete_claude_session_makes_container_totals_unknown(
    started: tuple[TestClient, str], factory: FakeSourceFactory, unknown_agent: str
) -> None:
    client, token = started
    summaries = (
        AgentSummary(
            "claude",
            "busy",
            None,
            None,
            1,
            sessions=(SessionMark("busy", fresh_tokens=50, cache_read_tokens=100),),
        ),
        AgentSummary(unknown_agent, "waiting", None, None, 1, sessions=(SessionMark("waiting"),)),
    )
    snap = snapshot_of(repo_group("alpha", container("alpha-one", agent_status=summaries)))
    page = json.loads(first_page(client, token, factory, snap))
    card = page["view"]["repos"][0]["containers"][0]["card"]
    assert card["fresh_tokens"] == (None if unknown_agent == "claude" else 50)
    assert card["cache_read_tokens"] == (None if unknown_agent == "claude" else 100)
    assert card["history"][-1]["fresh_tokens"] == (None if unknown_agent == "claude" else 50)


def test_container_token_totals_sum_every_claude_session(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    sessions = (
        SessionMark("busy", fresh_tokens=700000, cache_read_tokens=200000),
        SessionMark("idle", fresh_tokens=500000, cache_read_tokens=150000),
    )
    summary = AgentSummary("claude", "busy", None, None, 2, sessions=sessions)
    snap = snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))))
    page = json.loads(first_page(client, token, factory, snap))
    card = page["view"]["repos"][0]["containers"][0]["card"]
    assert (card["fresh_tokens"], card["cache_read_tokens"]) == (1200000, 350000)
    assert card["history"][-1]["fresh_tokens"] == 1200000


def test_filtered_repos_account_for_quiet_and_stopped_containers() -> None:
    from jailbee.web.view import front_page_view

    snap = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-active", agent_status=(agent("busy"),)),
            container("alpha-quiet"),
            container("alpha-stopped", state="Stopped"),
        ),
        repo_group("beta", container("beta-stopped", state="Stopped")),
    )
    view = front_page_view(snap, RemoteRepoScope(frozenset()), START)
    assert view.filters["active"].model_dump()["aggregate"] == {
        "hidden_repositories": 1,
        "quiet_containers": 3,
        "stopped": 2,
    }
    assert view.filters["running"].model_dump()["aggregate"] == {
        "hidden_repositories": 1,
        "quiet_containers": 2,
        "stopped": 2,
    }
    assert {repo.prefix for repo in view.repos} == {"alpha", "beta"}


def test_filters_count_a_repository_without_containers_as_hidden() -> None:
    from jailbee.web.view import front_page_view

    snap = snapshot_of(
        repo_group("alpha", container("alpha-active", agent_status=(agent("busy"),))),
        repo_group("empty"),
    )
    view = front_page_view(snap, RemoteRepoScope(frozenset()), START)
    for mode in ("active", "running"):
        assert view.filters[mode].aggregate.hidden_repositories == 1
    assert {repo.prefix for repo in view.repos} == {"alpha", "empty"}


def test_card_includes_pr_inbox_warnings_and_network() -> None:
    from jailbee.git_status import GitStatus
    from jailbee.web.view import front_page_view

    info = container(
        "alpha-one",
        pr_number=42,
        network="loose",
        job_phase="failed",
        git_status=GitStatus("clean", "clean", "0", "conflict", unread_inbox=3),
    )
    card = front_page_view(
        snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
    ).model_dump()["repos"][0]["containers"][0]["card"]
    assert card["pr"] == {"number": 42, "state": None, "slug": None}
    assert card["inbox_unread"] == 3
    assert card["network"] == "loose"
    assert {warning["kind"] for warning in card["warnings"]} == {"conflict", "failed_job"}


@pytest.mark.parametrize("state", ["open", "draft", "merged", "closed"])
@pytest.mark.parametrize("network", ["strict", "loose"])
def test_card_transports_pr_states_and_network_modes(state: str, network: str) -> None:
    from jailbee.web.view import front_page_view

    info = container("alpha-one", pr_number=12, pr_state=state, network=network, inbox_unread=None)
    card = front_page_view(
        snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
    ).model_dump()["repos"][0]["containers"][0]["card"]
    assert card["pr"] == {"number": 12, "state": state, "slug": None}
    assert card["network"] == network
    assert card["inbox_unread"] is None
    assert card["warnings"] == []


@pytest.mark.parametrize(
    ("slug", "expected"),
    [("acme/widgets", "acme/widgets"), ("not a slug", None), ("a/b/c", None), (None, None)],
)
def test_card_pr_carries_only_a_valid_github_slug(slug: str | None, expected: str | None) -> None:
    from jailbee.web.view import front_page_view

    info = container("alpha-one", pr_number=7, pr_state="open")
    info.pr_slug = slug
    card = front_page_view(
        snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
    ).model_dump()["repos"][0]["containers"][0]["card"]
    assert card["pr"] == {"number": 7, "state": "open", "slug": expected}


def test_card_resource_values_are_independent_of_terminal_cells() -> None:
    from jailbee.git_status import GitStatus
    from jailbee.web.view import front_page_view

    info = container(
        "alpha-one",
        cpu_limit="0-3",
        cpu_percent=380.0,
        memory_limit="8GiB",
        memory_usage=4 * 1024**3,
        git_status=GitStatus("clean", "clean", "7", "ok", behind_count="2"),
        outbox_pr=None,
    )
    view = front_page_view(
        snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
    )
    card = view.model_dump()["repos"][0]["containers"][0]["card"]
    assert card == {
        "context": None,
        "fresh_tokens": None,
        "cache_read_tokens": None,
        "history": [],
        "latest_session": None,
        "sessions": [],
        "cpu": {"percent": 380.0, "limit_cores": 4, "load_level": "hi"},
        "memory": {"used_bytes": 4 * 1024**3, "limit_bytes": 8 * 1024**3, "load_level": "mid"},
        "git": {
            "ahead": 7,
            "behind": 2,
            "target": None,
            "fallback": False,
            "diff": None,
            "ref_label": None,
            "applicable": True,
            "wt": "clean",
            "target_missing": False,
            "predicted_conflict": False,
            "unmerged": None,
            "in_progress": None,
        },
        "pr": None,
        "inbox_unread": None,
        "outbox_pending": None,
        "context_session": None,
        "warnings": [],
        "network": "strict",
        "exceptions": {
            "loose": False,
            "loose_seconds_left": None,
            "mounts": [],
            "egress": [],
            "egress_known": True,
            "loose_expiry_known": True,
            "mounts_known": True,
            "mounts_access": "live",
        },
    }


@pytest.mark.parametrize("limited", [True, False])
@pytest.mark.parametrize(
    ("percent", "used", "level"),
    [
        (199.9, 499, "ok"),
        (200, 500, "mid"),
        (200.1, 501, "mid"),
        (359.9, 899, "mid"),
        (360, 900, "mid"),
        (360.1, 901, "hi"),
    ],
)
def test_card_load_levels_use_limits_or_snapshot_host_capacity(
    limited: bool,
    percent: float,
    used: int,
    level: str,
) -> None:
    from dataclasses import replace

    from jailbee.dashboard.system import SystemStatus
    from jailbee.sysstat import LoadStatus, MemoryStatus
    from jailbee.web.view import front_page_view

    info = container(
        "alpha-one",
        cpu_percent=percent,
        memory_usage=used,
        cpu_limit="4" if limited else None,
        memory_limit="1000" if limited else None,
    )
    snap = replace(
        snapshot_of(repo_group("alpha", info)),
        system=SystemStatus(
            MemoryStatus(4000 if limited else 1000, 100, 0),
            (),
            None,
            LoadStatus(0, 16 if limited else 4),
        ),
    )
    row = front_page_view(snap, RemoteRepoScope(frozenset()), START).repos[0].containers[0]
    card = row.model_dump()["card"]
    assert card["cpu"] == {
        "percent": percent,
        "limit_cores": 4 if limited else None,
        "load_level": level,
    }
    assert card["memory"] == {
        "used_bytes": used,
        "limit_bytes": 1000 if limited else None,
        "load_level": level,
    }


def test_card_sessions_preserve_agent_state_and_real_activity_ages() -> None:
    from jailbee.web.view import front_page_view

    summaries = (
        AgentSummary(
            "claude",
            "waiting",
            START,
            None,
            2,
            activity=AgentActivity(
                None, None, state="idle", last_event_at=START - timedelta(seconds=17)
            ),
            sessions=(
                SessionMark("waiting", START - timedelta(seconds=8)),
                SessionMark("idle", START),
            ),
        ),
        AgentSummary("codex", "busy", START, None, 2),
    )
    snap = snapshot_of(repo_group("alpha", container("alpha-one", agent_status=summaries)))
    row = front_page_view(snap, RemoteRepoScope(frozenset()), START).repos[0].containers[0]
    assert [
        {k: session[k] for k in ("agent", "state", "activity_age_seconds")}
        for session in row.model_dump()["card"]["sessions"]
    ] == [
        {"agent": "claude", "state": "waiting", "activity_age_seconds": 8.0},
        {"agent": "claude", "state": "idle", "activity_age_seconds": 17.0},
        {"agent": "codex", "state": "busy", "activity_age_seconds": None},
        {"agent": "codex", "state": "busy", "activity_age_seconds": None},
    ]


def test_percentage_memory_limit_is_resolved_against_snapshot_host() -> None:
    from dataclasses import replace

    from jailbee.dashboard.system import SystemStatus
    from jailbee.sysstat import MemoryStatus
    from jailbee.web.view import front_page_view

    snap = replace(
        snapshot_of(
            repo_group(
                "alpha",
                container(
                    "alpha-one",
                    memory_limit="25%",
                    memory_usage=240,
                ),
            )
        ),
        system=SystemStatus(MemoryStatus(1000, 700, 0), (), None),
    )
    row = front_page_view(snap, RemoteRepoScope(frozenset()), START).repos[0].containers[0]
    assert row.model_dump()["card"]["memory"] == {
        "used_bytes": 240,
        "limit_bytes": 250,
        "load_level": "hi",
    }


def test_missing_readings_and_unknown_git_counts_are_not_reported_as_zero() -> None:
    from jailbee.git_status import BEHIND_UNKNOWN, GitStatus
    from jailbee.web.view import front_page_view

    snap = snapshot_of(
        repo_group(
            "alpha",
            container(
                "alpha-one",
                git_status=GitStatus("?", "?", "?", "?", behind_count=BEHIND_UNKNOWN),
            ),
        )
    )
    card = (
        front_page_view(snap, RemoteRepoScope(frozenset()), START)
        .repos[0]
        .containers[0]
        .model_dump()["card"]
    )
    assert card["cpu"] == {"percent": None, "limit_cores": None, "load_level": "ok"}
    assert card["memory"] == {"used_bytes": None, "limit_bytes": None, "load_level": "ok"}
    assert card["git"] == {
        "ahead": None,
        "behind": None,
        "target": None,
        "fallback": False,
        "diff": None,
        "ref_label": None,
        "applicable": True,
        "wt": None,
        "target_missing": True,
        "predicted_conflict": None,
        "unmerged": None,
        "in_progress": None,
    }


def _card_git(**status: object) -> dict[str, object]:
    from jailbee.git_status import GitStatus
    from jailbee.web.view import front_page_view

    gs = GitStatus("clean", "+9 -1", "3", "ok", **status)
    snap = snapshot_of(repo_group("alpha", container("alpha-one", git_status=gs)))
    card = front_page_view(snap, RemoteRepoScope(frozenset()), START).model_dump()
    git: dict[str, object] = card["repos"][0]["containers"][0]["card"]["git"]
    return git


def test_card_git_names_a_host_branch_sync_target_with_diff_and_ref() -> None:
    from jailbee.host_target import SyncTarget

    git = _card_git(
        target_diff="+120 -4",
        behind_count="1",
        sync_target=SyncTarget("host", "dev", "h" * 40, "refs/heads/dev"),
        host_ahead_count="3",
        host_behind_count="1",
        host_branch="dev",
    )
    assert git == {
        "ahead": 3,
        "behind": 1,
        "target": "host",
        "fallback": False,
        "diff": "+120 -4",
        "ref_label": "vs host branch dev",
        "applicable": True,
        "wt": "clean",
        "target_missing": False,
        "predicted_conflict": False,
        "unmerged": None,
        "in_progress": None,
    }


def test_card_git_counts_against_an_orchestrator_target_never_the_host_branch() -> None:
    from jailbee.host_target import SyncTarget

    git = _card_git(
        target_diff="clean",
        behind_count="0",
        sync_target=SyncTarget("parent", "orch", "o" * 40, "", parent="orch"),
        host_ahead_count="11",
        host_behind_count="5",
        host_branch="main",
    )
    assert (git["target"], git["fallback"], git["ref_label"]) == (
        "orchestrator",
        False,
        "vs orchestrator orch",
    )
    assert (git["ahead"], git["behind"], git["diff"]) == (3, 0, "clean")


def test_card_git_names_a_pr_head_target() -> None:
    from jailbee.host_target import SyncTarget

    git = _card_git(
        target_diff="+2 -0",
        behind_count="4",
        sync_target=SyncTarget("pr", "PR #7", "p" * 40, "refs/jailbee/pr/7/head"),
    )
    assert (git["target"], git["fallback"], git["ref_label"]) == ("pr", False, "vs PR #7 head")


@pytest.mark.parametrize(
    ("parent", "target", "reason"),
    [
        ("orch", "orchestrator", "orchestrator orch not running or not seen yet"),
        (None, "pr", "PR head not fetched"),
    ],
)
def test_card_git_marks_a_host_branch_standing_in_as_a_fallback_for_the_preferred_target(
    parent: str | None, target: str, reason: str
) -> None:
    from jailbee.host_target import SyncTarget

    git = _card_git(
        target_diff="+1 -1",
        behind_count="0",
        sync_target=SyncTarget(
            "host", "main", "h" * 40, "refs/heads/main", fallback=True, parent=parent
        ),
    )
    assert (git["target"], git["fallback"]) == (target, True)
    assert git["ref_label"] == f"vs host branch main ({reason})"


def test_snapshot_includes_shared_filter_membership_and_context(
    factory: FakeSourceFactory,
) -> None:
    from jailbee.orchestration.view import ChildView

    parent = container("alpha-parent", state="Stopped")
    child = container(
        "alpha-child",
        agent_status=(agent("busy"),),
        child=ChildView(parent.name, "working", (), False, ()),
    )
    snap = snapshot_of(
        repo_group("alpha", parent, child, container("alpha-idle")),
        repo_group(
            "hidden", container("hidden-busy", repo="hidden", agent_status=(agent("busy"),))
        ),
    )
    for client, token in open_client(factory, excluded=frozenset({"hidden"})):
        raw = first_page(client, token, factory, snap)
    assert "hidden-busy" not in raw
    view = json.loads(raw)["view"]
    assert view["filters"]["running"]["context"] == [parent.name]
    assert set(view["filters"]["running"]["visible"]) == {
        parent.name,
        child.name,
        "alpha-idle",
    }
    assert set(view["filters"]["active"]["visible"]) == {parent.name, child.name}
    assert view["filters"]["active"]["context"] == [parent.name]
    assert "indents" not in view["filters"]["active"]
    rows = view["repos"][0]["containers"]
    assert all("indent" not in row for row in rows)
    child_row = next(row for row in rows if row["name"] == child.name)
    assert child_row["child"]["orchestrator"] == parent.name


def test_disabled_periodic_refresh_waits_for_snapshot() -> None:
    import time

    clock = FakeClock()
    idle = AgentSummary(
        "claude",
        "idle",
        START,
        None,
        1,
        activity=AgentActivity(None, None, state="idle", last_event_at=START),
    )
    snap = snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(idle,))))
    factory = FakeSourceFactory(initial=snap)
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=factory,
        engine=get_engine(),
        pin=pin,
        clock=clock,
        front_page_refresh_seconds=None,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "test"}
        ).json()["token"]
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            ws.receive_json()
            assert ws.receive_json()["type"] == "front_page"
            clock.advance(timedelta(minutes=1))
            time.sleep(0.1)
            factory.only.push(snapshot_of(repo_group("alpha", container("alpha-two"))))
            message = ws.receive_json()
            assert message["view"]["repos"][0]["containers"][0]["name"] == "alpha-two"


def test_idle_age_and_active_filter_advance_without_a_new_snapshot() -> None:
    clock = FakeClock()
    idle = AgentSummary(
        "claude",
        "idle",
        START,
        None,
        1,
        activity=AgentActivity(None, None, state="idle", last_event_at=START),
    )
    factory = FakeSourceFactory(
        initial=snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(idle,))))
    )
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        front_page_refresh_seconds=0.01,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "test"}
        ).json()["token"]
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            ws.receive_json()
            first = ws.receive_json()["view"]
            assert first["filters"]["active"]["visible"] == ["alpha-one"]
            clock.advance(timedelta(minutes=1))
            second = ws.receive_json()["view"]
            assert second["repos"][0]["containers"][0]["agent_recent_idle"] == "1m"
            clock.advance(timedelta(minutes=29))
            third = ws.receive_json()["view"]
            assert third["seq"] == first["seq"]
            assert third["filters"]["active"]["visible"] == []


def test_recent_idle_emphasis_and_age_survive_the_snapshot(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    fresh = AgentSummary(
        "claude",
        "idle",
        START - timedelta(hours=2),
        None,
        20,
        activity=AgentActivity(
            None, None, state="idle", last_event_at=START - timedelta(minutes=5)
        ),
    )
    # A second session can be fresh even when the summary's first session is old.
    mixed = AgentSummary(
        "claude",
        "idle",
        START - timedelta(hours=2),
        None,
        2,
        sessions=(
            SessionMark("idle", START - timedelta(hours=2)),
            SessionMark("idle", START - timedelta(minutes=7)),
        ),
    )
    waiting = AgentSummary(
        "claude",
        "waiting",
        START,
        None,
        2,
        activity=AgentActivity(
            None, None, state="idle", last_event_at=START - timedelta(minutes=5)
        ),
        sessions=(SessionMark("waiting", START), SessionMark("idle", START - timedelta(hours=2))),
    )
    snap = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-waiting", agent_status=(waiting,)),
            container("alpha-fresh", agent_status=(fresh,)),
            container("alpha-mixed", agent_status=(mixed,)),
            container("alpha-old", agent_status=(agent("idle"),)),
        )
    )
    view = json.loads(first_page(client, token, factory, snap))["view"]
    rows = {row["name"]: row for row in view["repos"][0]["containers"]}
    assert rows["alpha-waiting"]["agent"] == "waiting"
    assert rows["alpha-waiting"]["agent_recent_idle"] == "5m"
    assert rows["alpha-fresh"]["agent_recent_idle"] == "5m"
    assert rows["alpha-mixed"]["agent_recent_idle"] == "7m"
    assert rows["alpha-old"]["agent_recent_idle"] is None
    # Each card session carries its own emphasis: the card's pill for an idle
    # session is bright only while that session's last real event is recent.
    recent = {
        name: [(s["state"], s["recent_idle"]) for s in row["card"]["sessions"]]
        for name, row in rows.items()
    }
    # Twenty idle sessions; the summary's activity belongs to one of them only.
    assert recent["alpha-fresh"] == [("idle", True)] + [("idle", False)] * 19
    assert recent["alpha-mixed"] == [("idle", False), ("idle", True)]
    assert recent["alpha-old"] == [("idle", False)]
    assert ("waiting", False) in recent["alpha-waiting"]
    assert set(view["filters"]["active"]["visible"]) == {
        "alpha-waiting",
        "alpha-fresh",
        "alpha-mixed",
    }


def test_containers_are_grouped_under_their_repo(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    snap = snapshot_of(
        repo_group("alpha", container("alpha-1"), container("alpha-2")),
        repo_group("beta", container("beta-1", repo="beta")),
    )
    view = json.loads(first_page(client, token, factory, snap))["view"]
    assert [(r["prefix"], [c["name"] for c in r["containers"]]) for r in view["repos"]] == [
        ("alpha", ["alpha-1", "alpha-2"]),
        ("beta", ["beta-1"]),
    ]


def test_orchestration_relation_survives_the_web_snapshot(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    from jailbee.orchestration.view import ChildView, GrantView

    client, token = started
    parent = container("alpha-orch", grant=GrantView(4, (), (), False, ()))
    child = container(
        "alpha-task",
        child=ChildView("alpha-orch", "working", (), False, (), "codex/opus"),
    )
    snap = snapshot_of(repo_group("alpha", child, parent))
    page = json.loads(first_page(client, token, factory, snap))
    assert page["v"] == PROTOCOL_VERSION
    rows = page["view"]["repos"][0]["containers"]
    assert [row["name"] for row in rows] == ["alpha-orch", "alpha-task"]
    assert rows[0]["orchestrator"] is True
    # The web marks an orchestrator with an icon, not the terminal's glyph.
    assert rows[0]["cells"][0] == "orch"
    assert rows[0]["child_count"] == 1
    assert rows[0]["child"] is None
    assert rows[1]["depth"] == 1
    assert rows[1]["child"] == {
        "orchestrator": "alpha-orch",
        "orchestrator_short_name": "orch",
        "state": "working",
        "runner": "codex/opus",
    }


def test_interleaved_children_stay_with_their_own_orchestrator(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    from jailbee.orchestration.view import ChildView, GrantView

    client, token = started
    snap = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-a", grant=GrantView(4, (), (), False, ())),
            container("alpha-b", grant=GrantView(4, (), (), False, ())),
            container("alpha-a1", child=ChildView("alpha-a", "working", (), False, ())),
            container("alpha-b1", child=ChildView("alpha-b", "working", (), False, ())),
            container("alpha-a2", child=ChildView("alpha-a", "working", (), False, ())),
            container("alpha-b2", child=ChildView("alpha-b", "working", (), False, ())),
        )
    )
    view = json.loads(first_page(client, token, factory, snap))["view"]
    rows = view["repos"][0]["containers"]
    assert [(row["name"], row["depth"], row["child_count"]) for row in rows] == [
        ("alpha-a", 0, 2),
        ("alpha-a1", 1, 0),
        ("alpha-a2", 1, 0),
        ("alpha-b", 0, 2),
        ("alpha-b1", 1, 0),
        ("alpha-b2", 1, 0),
    ]


def test_absent_orchestrator_keeps_the_child_relation(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    from jailbee.orchestration.view import ChildView

    client, token = started
    child = container(
        "alpha-task", child=ChildView("alpha-missing-parent", "imported", (), False, ())
    )
    snap = snapshot_of(repo_group("alpha", child))
    row = json.loads(first_page(client, token, factory, snap))["view"]["repos"][0]["containers"][0]
    assert row["depth"] == 0
    assert row["child"] == {
        "orchestrator": "alpha-missing-parent",
        "orchestrator_short_name": "missing-parent",
        "state": "imported",
        "runner": None,
    }


def test_child_removal_updates_the_orchestrators_count(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    from jailbee.orchestration.view import ChildView, GrantView

    client, token = started
    parent = container("alpha-orch", grant=GrantView(4, (), (), False, ()))
    child = container("alpha-task", child=ChildView("alpha-orch", "working", (), False, ()))
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
        ws.receive_json()
        factory.only.push(snapshot_of(repo_group("alpha", parent, child), seq=1))
        assert ws.receive_json()["view"]["repos"][0]["containers"][0]["child_count"] == 1
        factory.only.push(snapshot_of(repo_group("alpha", parent), seq=2))
        rows = ws.receive_json()["view"]["repos"][0]["containers"]
        assert [row["name"] for row in rows] == ["alpha-orch"]
        assert rows[0]["child_count"] == 0


def test_cells_equal_the_dashboard_core_for_the_same_snapshot(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    info = container("alpha-1", agent_status=(agent("waiting"),))
    page = json.loads(first_page(client, token, factory, snapshot_of(repo_group("alpha", info))))
    view = page["view"]
    row = view["repos"][0]["containers"][0]

    specs = visible_fields(START, [info], default_columns())
    shown = {c["name"]: c["header"] for c in view["columns"]}
    assert "name" in shown
    assert "agent_compact" in shown, "the agent state is a default column"
    cells = dict(zip((c["name"] for c in view["columns"]), row["cells"], strict=True))
    for spec in specs:
        if spec.name not in shown:
            continue  # the core drops all-empty columns; the web page follows
        assert shown[spec.name] == dfmt.dashboard_header(spec)
        assert cells[spec.name] == Text.from_markup(dfmt.dashboard_cell(spec, info, START)).plain
    # Known-good literals, independent of the core's code.
    assert cells["name"] == "1", "the repo prefix is the heading, not part of the cell"
    assert row["name"] == "alpha-1", "the full name stays the row identity"
    assert cells["state"] == "▶"
    assert cells["agent_compact"].startswith("◆")


def test_row_carries_an_api_error_state_and_cell(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    info = container("alpha-1", agent_status=(agent("error:<b>quota"),))
    view = json.loads(first_page(client, token, factory, snapshot_of(repo_group("alpha", info))))[
        "view"
    ]
    row = view["repos"][0]["containers"][0]
    cells = dict(zip((c["name"] for c in view["columns"]), row["cells"], strict=True))
    assert row["agent"] == "error:<b>quota"  # the browser renders it as text
    assert cells["agent_compact"].startswith("✖ <b>quota")


@pytest.mark.parametrize("state", ["waiting", "busy", "idle"])
def test_row_carries_the_agent_state(
    started: tuple[TestClient, str], factory: FakeSourceFactory, state: str
) -> None:
    client, token = started
    info = container("alpha-1", agent_status=(agent(state),))
    view = json.loads(first_page(client, token, factory, snapshot_of(repo_group("alpha", info))))[
        "view"
    ]
    assert view["repos"][0]["containers"][0]["agent"] == state


def test_row_without_an_agent_has_no_agent_state(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    snap = snapshot_of(repo_group("alpha", container("alpha-1")))
    view = json.loads(first_page(client, token, factory, snap))["view"]
    assert view["repos"][0]["containers"][0]["agent"] is None


def test_row_carries_state_and_no_phase_at_rest(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    snap = snapshot_of(repo_group("alpha", container("alpha-1")))
    row = json.loads(first_page(client, token, factory, snap))["view"]["repos"][0]["containers"][0]
    assert row["state"] == "Running"
    assert row["phase"] is None


def test_stopped_row_carries_its_state(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    snap = snapshot_of(repo_group("alpha", container("alpha-1", state="Stopped")))
    row = json.loads(first_page(client, token, factory, snap))["view"]["repos"][0]["containers"][0]
    assert row["state"] == "Stopped"


@pytest.mark.parametrize(
    ("fields", "phase"),
    [
        ({"job_kind": "boot", "job_phase": "starting", "job_pid": 1, "job_live": True}, "booting"),
        ({"job_kind": "autostart", "job_phase": "starting", "job_pid": 1}, "autostart"),
        ({"job_kind": "create", "job_phase": "creating", "job_pid": 1}, "job"),
        ({"autostart_failed": True}, "failed"),
    ],
)
def test_row_carries_the_shared_row_phase(
    started: tuple[TestClient, str],
    factory: FakeSourceFactory,
    fields: dict[str, Any],
    phase: str,
) -> None:
    client, token = started
    info = container("alpha-1", **fields)
    snap = snapshot_of(repo_group("alpha", info))
    row = json.loads(first_page(client, token, factory, snap))["view"]["repos"][0]["containers"][0]
    assert row["phase"] == phase


@pytest.mark.parametrize(
    ("fields", "job"),
    [
        (
            {"job_kind": "autostart", "job_phase": "services#2", "job_pid": 1, "job_live": True},
            {
                "label": "autostart:services#2",
                "failed": False,
                "identity": None,
                "kind": "autostart",
                "phase": "services#2",
                "error": None,
            },
        ),
        (
            {"job_kind": "create", "job_phase": "creating", "job_pid": 1, "job_live": False},
            {
                "label": "creating (dead)",
                "failed": True,
                "identity": None,
                "kind": "create",
                "phase": "creating",
                "error": None,
            },
        ),
        (
            {"job_kind": "boot", "job_phase": "failed", "job_pid": 1},
            {
                "label": "failed",
                "failed": True,
                "identity": None,
                "kind": "boot",
                "phase": "failed",
                "error": None,
            },
        ),
        ({"job_kind": "snapshot", "job_phase": "x", "job_pid": 1, "job_live": True}, None),
        ({}, None),
    ],
)
def test_row_carries_its_lifecycle_job(
    started: tuple[TestClient, str],
    factory: FakeSourceFactory,
    fields: dict[str, Any],
    job: dict[str, Any] | None,
) -> None:
    client, token = started
    snap = snapshot_of(repo_group("alpha", container("alpha-1", **fields)))
    row = json.loads(first_page(client, token, factory, snap))["view"]["repos"][0]["containers"][0]
    assert row.get("job") == job


def test_excluded_repo_appears_nowhere_in_the_message(factory: FakeSourceFactory) -> None:
    snap = snapshot_of(
        repo_group("alpha", container("alpha-1")),
        repo_group("secret", container("secret-box", repo="secret")),
    )
    for client, token in open_client(factory, frozenset({"secret"})):
        raw = first_page(client, token, factory, snap)
    assert "alpha-1" in raw
    assert "secret" not in raw


def test_excluded_orchestrator_is_redacted_from_a_visible_child(
    factory: FakeSourceFactory,
) -> None:
    from jailbee.orchestration.view import ChildView

    target = SyncTarget("parent", "orch", "f" * 40, "", parent="orch")
    git = GitStatus("clean", "?", "1", "ok", target_diff="+1 -0", sync_target=target)
    snap = snapshot_of(
        repo_group(
            "alpha",
            container(
                "alpha-task",
                child=ChildView("secret-orch", "working", (), False, ()),
                git_status=git,
            ),
        ),
        repo_group("secret", container("secret-orch", repo="secret")),
    )
    for client, token in open_client(factory, frozenset({"secret"})):
        raw = first_page(client, token, factory, snap)
    assert "secret" not in raw
    row = json.loads(raw)["view"]["repos"][0]["containers"][0]
    assert row["card"]["git"]["ref_label"] == "vs hidden orchestrator"
    relation = json.loads(raw)["view"]["repos"][0]["containers"][0]["child"]
    assert relation["orchestrator"] is None
    assert relation["orchestrator_short_name"] == "hidden orchestrator"


def test_present_orchestrator_repo_wins_over_an_excluded_longer_prefix(
    factory: FakeSourceFactory,
) -> None:
    from jailbee.orchestration.view import ChildView

    snap = snapshot_of(
        repo_group(
            "web",
            container("web-admin-fix", repo="web"),
            container(
                "web-task", repo="web", child=ChildView("web-admin-fix", "working", (), False, ())
            ),
        ),
        repo_group("web-admin"),
    )
    for client, token in open_client(factory, frozenset({"web-admin"})):
        view = json.loads(first_page(client, token, factory, snap))["view"]
    child = next(row for row in view["repos"][0]["containers"] if row["name"] == "web-task")
    assert child["child"]["orchestrator"] == "web-admin-fix"
    assert child["child"]["orchestrator_short_name"] == "admin-fix"


def test_orchestrator_counts_children_across_visible_repositories(
    factory: FakeSourceFactory,
) -> None:
    from jailbee.orchestration.view import ChildView

    snap = snapshot_of(
        repo_group("alpha", container("alpha-orch")),
        repo_group(
            "beta",
            container(
                "beta-task", repo="beta", child=ChildView("alpha-orch", "working", (), False, ())
            ),
        ),
        repo_group(
            "secret",
            container(
                "secret-task",
                repo="secret",
                child=ChildView("alpha-orch", "working", (), False, ()),
            ),
        ),
    )
    for client, token in open_client(factory, frozenset({"secret"})):
        view = json.loads(first_page(client, token, factory, snap))["view"]
    assert view["repos"][0]["containers"][0]["child_count"] == 1
    assert "secret" not in json.dumps(view)


def test_cross_repo_orchestrator_uses_its_own_repo_prefix(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    from jailbee.orchestration.view import ChildView

    client, token = started
    snap = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-task", child=ChildView("other-repo-orch", "working", (), False, ())),
        ),
        repo_group("other-repo"),
    )
    page = json.loads(first_page(client, token, factory, snap))
    child = page["view"]["repos"][0]["containers"][0]["child"]
    assert child["orchestrator_short_name"] == "orch"


def test_the_page_updates_on_each_snapshot(
    started: tuple[TestClient, str], factory: FakeSourceFactory
) -> None:
    client, token = started
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
        ws.receive_json()
        factory.only.push(snapshot_of(repo_group("alpha", container("a1")), seq=1))
        first = ws.receive_json()["view"]
        factory.only.push(snapshot_of(repo_group("alpha", container("a2")), seq=2))
        second = ws.receive_json()["view"]
    assert [c["name"] for c in first["repos"][0]["containers"]] == ["a1"]
    assert [c["name"] for c in second["repos"][0]["containers"]] == ["a2"]


def test_session_state_duration_does_not_reset_with_interleaved_activity() -> None:
    from jailbee.web.view import front_page_view

    mark = SessionMark(
        "busy",
        session_id="s1",
        since=START - timedelta(minutes=3),
        last_event_at=START - timedelta(seconds=2),
    )
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(mark,))
    group = repo_group("alpha", container("alpha-one", agent_status=(summary,)))
    view = front_page_view(snapshot_of(group), RemoteRepoScope(frozenset()), START)
    session = view.repos[0].containers[0].model_dump()["card"]["sessions"][0]
    assert session["state_age_seconds"] == 180
    assert session["activity_age_seconds"] == 2


def _cache_cards(
    sessions: list[tuple[str | None, float]], rules: tuple[PromptCacheTtl, ...] = ()
) -> list[dict[str, Any]]:
    """Card sessions for one container whose sessions used ``model`` ``age`` seconds ago.

    The marks go through the state service's TTL annotation, as a gather does.
    """
    from jailbee.dashboard.prompt_cache import annotate_cache_ttl
    from jailbee.web.view import front_page_view

    marks = tuple(
        SessionMark(
            "idle", session_id=f"s{i}", last_event_at=START - timedelta(seconds=age), model=model
        )
        for i, (model, age) in enumerate(sessions)
    )
    summary = AgentSummary("claude", "idle", None, None, len(marks), sessions=marks)
    group = repo_group("alpha", container("alpha-one", agent_status=(summary,)))
    annotate_cache_ttl([group], rules)
    row = front_page_view(snapshot_of(group), RemoteRepoScope(frozenset()), START)
    by_id = {
        s["session_id"]: s for s in row.repos[0].containers[0].model_dump()["card"]["sessions"]
    }
    return [by_id[f"s{i}"] for i in range(len(marks))]


@pytest.mark.parametrize(
    ("model", "age", "state"),
    [
        # Claude: 5-minute TTL, cooling from 80 % (240 s), cold at 100 % (300 s).
        ("claude-sonnet-4-5-20250929", 0, "warm"),
        ("claude-sonnet-4-5-20250929", 239, "warm"),
        ("claude-sonnet-4-5-20250929", 240, "cooling"),
        ("claude-opus-4-1-20250805", 299, "cooling"),
        ("claude-opus-4-1-20250805", 300, "cold"),
        # OpenAI: 30 minutes, cooling from 1440 s, cold at 1800 s.
        ("gpt-5", 1439, "warm"),
        ("gpt-5", 1440, "cooling"),
        ("gpt-5", 1799, "cooling"),
        ("gpt-5", 1800, "cold"),
        ("o3", 300, "warm"),
        ("o3", 1440, "cooling"),
        # Unknown or missing model: the 5-minute default.
        ("llama-3.1-70b", 239, "warm"),
        ("llama-3.1-70b", 240, "cooling"),
        ("llama-3.1-70b", 300, "cold"),
        (None, 240, "cooling"),
        (None, 300, "cold"),
    ],
)
def test_card_session_cache_state_follows_the_model_ttl(
    model: str | None, age: float, state: str
) -> None:
    (session,) = _cache_cards([(model, age)])
    assert (session["cache_state"], session["cache_age_seconds"], session["model"]) == (
        state,
        float(age),
        model,
    )


def test_configured_cache_ttl_rows_win_in_order_before_the_defaults() -> None:
    rules = (
        PromptCacheTtl(match="claude-opus-*", minutes=60),
        PromptCacheTtl(match="claude-*", minutes=10),
        PromptCacheTtl(match="claude-opus-4-1*", minutes=1),  # shadowed: first match wins
    )
    states = [
        s["cache_state"]
        for s in _cache_cards(
            [
                ("claude-opus-4-1-20250805", 2879),  # 60 min: warm until 48 min
                ("claude-opus-4-1-20250805", 2880),
                ("claude-opus-4-1-20250805", 3600),
                ("claude-sonnet-4-5", 479),  # 10 min: warm until 8 min
                ("claude-sonnet-4-5", 480),
                ("gpt-5", 1440),  # no row matches: the built-in 30 minutes still apply
                ("llama", 300),  # nor here: the 5-minute fallback
            ],
            rules,
        )
    ]
    assert states == ["warm", "cooling", "cold", "warm", "cooling", "cooling", "cold"]


def test_a_session_without_a_real_event_has_no_cache_state() -> None:
    from jailbee.web.view import front_page_view

    summary = AgentSummary(
        "claude", "idle", None, None, 1, sessions=(SessionMark("idle", model="claude-x"),)
    )
    snap = snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))))
    row = front_page_view(snap, RemoteRepoScope(frozenset()), START).repos[0].containers[0]
    (session,) = row.model_dump()["card"]["sessions"]
    assert (session["cache_state"], session["cache_age_seconds"]) == (None, None)


def _exceptions(**fields: object) -> dict[str, Any]:
    from jailbee.web.view import front_page_view

    info = container("alpha-one", **fields)
    card = front_page_view(
        snapshot_of(repo_group("alpha", info)), RemoteRepoScope(frozenset()), START
    ).model_dump()["repos"][0]["containers"][0]["card"]
    return card["exceptions"]  # type: ignore[no-any-return]


def test_card_exceptions_are_empty_at_baseline() -> None:
    assert _exceptions(network="strict") == {
        "loose": False,
        "loose_seconds_left": None,
        "mounts": [],
        "egress": [],
        "egress_known": True,
        "loose_expiry_known": True,
        "mounts_known": True,
        "mounts_access": "live",
    }


def test_card_exceptions_carry_bounded_and_unbounded_loose_network() -> None:
    bounded = _exceptions(network="loose", loose_until=START + timedelta(minutes=42))
    assert bounded["loose"] is True
    assert bounded["loose_seconds_left"] == 42 * 60
    unbounded = _exceptions(network="loose")
    assert unbounded["loose"] is True
    assert unbounded["loose_seconds_left"] is None
    # A stale deadline on a strict container is no exception.
    stale = _exceptions(network="strict", loose_until=START + timedelta(hours=1))
    assert (stale["loose"], stale["loose_seconds_left"]) == (False, None)


def test_card_exceptions_list_mounts_with_the_terminal_letters_and_ttl_levels() -> None:
    mounts = _exceptions(
        configured_mounts=("docs", "dev-certs", "ssh", "npm", "kube", "gh"),
        optional_mounts=("docs", "ssh", "npm", "kube", "gh", "legacy"),
        mount_until={
            "docs": START + timedelta(minutes=42),
            "npm": START + timedelta(minutes=5),
            "kube": START + timedelta(hours=2),
            "gh": START + timedelta(hours=5),
        },
    )["mounts"]
    assert mounts == [
        {
            "kind": "docs",
            "letter": "D",
            "attached": True,
            "configured": True,
            "seconds_left": 42 * 60,
            "level": "hour",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "dev-certs",
            "letter": "E",
            "attached": False,
            "configured": True,
            "seconds_left": None,
            "level": "off",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "ssh",
            "letter": "S",
            "attached": True,
            "configured": True,
            "seconds_left": None,
            "level": "unbounded",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "npm",
            "letter": "N",
            "attached": True,
            "configured": True,
            "seconds_left": 5 * 60,
            "level": "short",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "kube",
            "letter": "K",
            "attached": True,
            "configured": True,
            "seconds_left": 2 * 3600,
            "level": "hours",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "gh",
            "letter": "G",
            "attached": True,
            "configured": True,
            "seconds_left": 5 * 3600,
            "level": "long",
            "mode": None,
            "expiry_known": True,
        },
        {
            "kind": "legacy",
            "letter": "L",
            "attached": True,
            "configured": False,
            "seconds_left": None,
            "level": "unbounded",
            "mode": None,
            "expiry_known": True,
        },
    ]


def test_card_mount_letters_match_the_terminal_mount_cell() -> None:
    import dataclasses
    import re

    from jailbee.lifecycle import ls_field_specs

    fields: dict[str, Any] = {
        "configured_mounts": ("aws", "azure", "a1"),
        "optional_mounts": ("azure", "awsx"),
    }
    letters = [m["letter"] for m in _exceptions(**fields)["mounts"]]
    spec = next(f for f in ls_field_specs(now=START) if f.name == "mounts")
    info = dataclasses.replace(container("alpha-one"), **fields)
    cell = dfmt.dashboard_cell(spec, info, START)
    assert letters == re.findall(r"\]([^\[]+)\[/", cell) == ["A", "Z", "1", "W"]


def test_card_exceptions_carry_extra_egress_entries() -> None:
    entries = ("api.example.com", "registry.npmjs.org")
    assert _exceptions(egress_extra=entries)["egress"] == list(entries)


def test_quota_payload_excludes_hidden_accounts_and_memberships() -> None:
    from dataclasses import replace

    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow
    from jailbee.web.view import front_page_view

    window = QuotaWindow("five_hour", 92, START + timedelta(hours=1))
    shared = AccountQuota(
        "claude",
        "shared-account",
        None,
        ("public", "secret"),
        ("public-one", "secret-one", "unknown-one"),
        START,
        (window,),
    )
    hidden = AccountQuota(
        "claude", "hidden-account", "secret-group", ("secret",), ("secret-one",), START, (window,)
    )
    snapshot = replace(
        snapshot_of(
            repo_group("public", container("public-one")),
            repo_group("secret", container("secret-one")),
        ),
        quota=[shared, hidden],
    )
    payload = front_page_view(snapshot, RemoteRepoScope(frozenset({"secret"})), START).model_dump(
        mode="json"
    )
    assert payload["quota"] == [
        {
            "agent": "claude",
            "account": "shared-account",
            "display_label": "shared-account",
            "group": None,
            "repos": ["public"],
            "containers": ["public-one"],
            "observed_at": START.isoformat().replace("+00:00", "Z"),
            "windows": [
                {
                    "name": "five_hour",
                    "used_percentage": 92.0,
                    "resets_at": (START + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
                }
            ],
        }
    ]
    wire = json.dumps(payload)
    for private in ("secret", "hidden-account", "unknown-one"):
        assert private not in wire


def test_quota_snapshot_and_refresh_keep_the_same_visible_accounts(monkeypatch) -> None:
    from dataclasses import replace

    from jailbee.quota import AccountQuota
    from jailbee.state_service.action_views import quota_rows
    from jailbee.web.view import front_page_view

    groups = [repo_group("public", container("public-one"))]
    rows = [
        AccountQuota("claude", "alex@x.com#11111111", None, ("public",), (), START, ()),
        AccountQuota(
            "claude", "alex@y.com#22222222", None, ("public",), ("public-one",), START, ()
        ),
        AccountQuota("claude", "alex@hidden.com#33333333", None, ("hidden",), (), START, ()),
    ]
    monkeypatch.setattr("jailbee.state_service.gatherer._collect_quota", lambda *a, **kw: rows)
    snapshot = replace(snapshot_of(*groups), quota=rows)
    visible = front_page_view(snapshot, RemoteRepoScope(frozenset({"hidden"})), START).quota
    refreshed = quota_rows(groups, object())
    assert (
        [(row.account, row.display_label) for row in visible]
        == [(row["account"], row["display_label"]) for row in refreshed]
        == [
            ("alex@x.com#11111111", "alex@x.com"),
            ("alex@y.com#22222222", "alex@y.com"),
        ]
    )


def test_quota_payload_has_short_account_label() -> None:
    from dataclasses import replace

    from jailbee.quota import AccountQuota
    from jailbee.web.view import front_page_view

    row = AccountQuota(
        "claude", "alex@example.com#12345678", None, ("public",), ("public-one",), START, ()
    )
    snapshot = replace(snapshot_of(repo_group("public", container("public-one"))), quota=[row])
    quota = front_page_view(snapshot, RemoteRepoScope(frozenset()), START).model_dump()["quota"]
    assert quota[0]["account"] == "alex@example.com#12345678"
    assert quota[0]["display_label"] == "alex"


def test_quota_labels_only_collide_within_the_same_agent(monkeypatch) -> None:
    from dataclasses import replace

    from jailbee.quota import AccountQuota
    from jailbee.state_service.action_views import quota_rows
    from jailbee.web.view import front_page_view

    groups = [repo_group("public", container("public-one"))]
    rows = [
        AccountQuota(
            "claude", "alex@example.com#12345678", None, ("public",), ("public-one",), START, ()
        ),
        AccountQuota("codex", "alex", None, ("public",), ("public-one",), START, ()),
    ]
    monkeypatch.setattr("jailbee.state_service.gatherer._collect_quota", lambda *a, **kw: rows)
    snapshot = replace(snapshot_of(*groups), quota=rows)
    visible = front_page_view(snapshot, RemoteRepoScope(frozenset()), START).quota
    refreshed = quota_rows(groups, object())
    assert [row.display_label for row in visible] == ["alex", "alex"]
    assert [row["display_label"] for row in refreshed] == ["alex", "alex"]


def test_quota_payload_disambiguates_colliding_accounts() -> None:
    from dataclasses import replace

    from jailbee.quota import AccountQuota
    from jailbee.web.view import front_page_view

    accounts = [
        "alex@example.com#11111111-aaaa-4444-8888-111111111111",
        "alex@example.com#11111111-bbbb-4444-8888-222222222222",
        "alex@other.com#33333333-aaaa-4444-8888-333333333333",
        "jane@example.com",
        "unknown-20261205-120000",
        "unknown-20261205-120000 (abc123def456)",
        "jane@example.com",
    ]
    rows = [
        AccountQuota("claude", account, None, ("public",), ("public-one",), START, ())
        for account in accounts
    ]
    snapshot = replace(snapshot_of(repo_group("public", container("public-one"))), quota=rows)
    quota = front_page_view(snapshot, RemoteRepoScope(frozenset()), START).model_dump()["quota"]
    assert [row["display_label"] for row in quota] == [
        "alex@example.com#11111111-a",
        "alex@example.com#11111111-b",
        "alex@other.com",
        "jane",
        "unknown-20261205-120000",
        "unknown-20261205-120000 (abc123def456)",
        "jane",
    ]
