"""The card's direct actions, from the published menus to the started command."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.db import get_engine
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from jailbee.orchestration.view import ChildView
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import Snapshot
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import START, FakeSourceFactory, container, flat_items, repo_group, snapshot_of


def full(**fields: Any) -> RemoteWebConfig:
    return RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), **fields)


class Card:
    """A connected browser that picks quick actions by key."""

    def __init__(
        self, ws: Any, factory: FakeSourceFactory, deps: WebDeps, http: TestClient
    ) -> None:
        self.ws, self.factory, self.deps, self.http = ws, factory, deps, http
        self._requests = 0

    def menus(self) -> dict[str, Any]:
        send(self.ws, "get_action_menus")
        menus = receive(self.ws, "action_menus")
        assert isinstance(menus, dict)
        return menus

    def actions(self, name: str = "alpha-one") -> dict[str, dict[str, Any]]:
        return {item["quick"]: item for item in self.menus()["card"][name]}

    def push(self, snap: Snapshot) -> None:
        self.factory.push(snap)

    def run(self, item: dict[str, Any]) -> dict[str, Any]:
        self._requests += 1
        request = f"r{self._requests}"
        send(self.ws, "run_menu_item", request_id=request, item_id=item["id"])
        reply = receive(self.ws, ("action_started", "action_rejected"))
        assert reply["request_id"] == request
        assert isinstance(reply, dict)
        return reply

    @property
    def commands(self) -> list[list[str]]:
        return [run.argv for run in self.factory.only.runs]


@contextmanager
def browser(
    snap: Snapshot, policy: RemoteWebConfig, excluded: tuple[str, ...] = ()
) -> Iterator[Card]:
    factory = FakeSourceFactory(initial=snap)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=policy,
        repo_scope=RemoteRepoScope(frozenset(excluded)),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        yield Card(ws, factory, deps, client)


def one(**fields: Any) -> Snapshot:
    return snapshot_of(repo_group("alpha", container("alpha-one", **fields)))


# ---- network ----


@pytest.mark.parametrize(
    ("key", "argv"),
    [
        ("net-loose-15m", ["net", "loose", "--for", "15m", "alpha-one"]),
        ("net-loose-1h", ["net", "loose", "--for", "1h", "alpha-one"]),
        ("net-loose-never", ["net", "loose", "--for", "never", "alpha-one"]),
    ],
)
def test_a_timed_loose_choice_runs_the_servers_own_duration(key: str, argv: list[str]) -> None:
    with browser(one(), full(network=True)) as card:
        actions = card.actions()
        assert card.run(actions[key])["type"] == "action_started"
        assert card.commands == [argv]


def test_strict_runs_while_loose_and_explains_itself_while_strict() -> None:
    with browser(one(network="loose"), full()) as card:
        strict = card.actions()["net-strict"]
        assert "disabled" not in strict
        card.run(strict)
        assert card.commands == [["net", "strict", "alpha-one"]]
    with browser(one(network="strict"), full()) as card:
        strict = card.actions()["net-strict"]
        assert (strict["disabled"], strict["reason"]) == (True, "The network is already strict")
        assert card.run(strict)["reason"] == "The network is already strict"
        assert card.commands == []


def test_quick_network_choices_stay_out_of_every_ordinary_menu() -> None:
    from jailbee.dashboard.menus import container_actions_and_refusals

    snap = one()
    with browser(snap, full(network=True)) as card:
        menus = card.menus()
        quick = {item["id"] for item in menus["card"]["alpha-one"] if item["quick"][:4] == "net-"}
        assert len(quick) == 4
        ordinary = {
            item["id"]
            for menu in ("containers", "own_sessions")
            for item in flat_items(menus[menu]["alpha-one"])
        }
        assert not quick & ordinary
    terminal, _ = container_actions_and_refusals(snap.groups, "alpha-one")
    assert not [verb for _, verb in terminal if "--for" in verb or verb.startswith("quick:")]


def test_loose_is_refused_with_the_policys_reason_unless_the_network_is_unlocked() -> None:
    with browser(one(), full()) as card:
        actions = card.actions()
        for key in ("net-loose-15m", "net-loose-1h", "net-loose-never"):
            assert actions[key]["disabled"] is True
            assert "remote.web.network is off" in actions[key]["reason"]
            assert card.run(actions[key])["type"] == "action_rejected"
        assert card.commands == []


def test_permission_lost_between_opening_and_choosing_refuses_the_choice() -> None:
    policy = full(network=True)
    with browser(one(), policy) as card:
        loose = card.actions()["net-loose-1h"]
        assert "disabled" not in loose
        policy.network = False
        reply = card.run(loose)
        assert reply["type"] == "action_rejected"
        assert "remote.web.network is off" in reply["reason"]
        policy.network = True
        policy.commands = RemoteCommandPolicy(mode="disabled")
        assert card.run(loose)["type"] == "action_rejected"
        assert card.commands == []


def test_a_container_stopped_or_gone_since_the_menu_refuses_the_choice() -> None:
    with browser(one(), full(network=True)) as card:
        loose = card.actions()["net-loose-15m"]
        card.push(one(state="Stopped"))
        assert card.run(loose)["reason"] == "The container is not running"
        assert card.actions()["net-loose-15m"]["reason"] == "The container is not running"
        card.push(snapshot_of(repo_group("alpha")))
        assert card.run(loose)["type"] == "action_rejected"
        assert card.commands == []


def test_another_repositorys_actions_are_not_published_and_its_ids_are_refused() -> None:
    snap = snapshot_of(
        repo_group("alpha", container("alpha-one")),
        repo_group("beta", container("beta-one", "beta")),
        repo_group("secret", container("secret-one", "secret")),
    )
    policy = full(network=True)
    with browser(snap, policy, excluded=("secret",)) as card:
        assert set(card.menus()["card"]) == {"alpha-one", "beta-one"}
    with browser(snap, policy) as card:
        beta = card.actions("beta-one")["net-strict"]
        loose = card.actions("beta-one")["net-loose-15m"]
        object.__setattr__(card.deps, "repo_scope", RemoteRepoScope(frozenset({"beta"})))
        assert card.run(beta)["type"] == "action_rejected"
        assert card.run(loose)["reason"] == "Unknown or stale menu item"
        assert card.commands == []


def test_menu_backed_actions_share_the_menus_id_and_follow_the_state() -> None:
    with browser(one(), full()) as card:
        menus = card.menus()
        running = {item["quick"]: item for item in menus["card"]["alpha-one"]}
        by_id = {item["id"]: item for item in flat_items(menus["containers"]["alpha-one"])}
        for key in ("restart", "stop", "destroy", "egress", "git-push"):
            assert running[key]["id"] in by_id, key
        assert "start" not in running
        assert running["destroy"]["danger"] is True
        assert (running["egress"]["view"], running["mounts"]["view"]) == ("egress", "mounts")
        assert running["sessions"]["view"] == "sessions"
        card.push(one(state="Stopped"))
        stopped = card.actions()
        assert "start" in stopped and "stop" not in stopped
        card.run(stopped["start"])
        assert card.commands == [["start", "alpha-one"]]


def test_with_commands_disabled_every_command_says_so_and_only_views_remain() -> None:
    with browser(one(), RemoteWebConfig(commands=RemoteCommandPolicy(mode="disabled"))) as card:
        actions = card.actions()
        assert {k for k, item in actions.items() if not item.get("disabled")} == {"sessions"}
        for key, item in actions.items():
            if key != "sessions":
                assert "remote Jailbee commands are disabled" in item["reason"], key
                assert card.run(item)["type"] == "action_rejected", key
        assert card.commands == []


# ---- diffs ----

SHA = "f" * 40


def synced(**fields: Any) -> GitStatus:
    target = fields.pop("sync_target", SyncTarget("pr", "PR #7", SHA, "refs/x"))
    values: dict[str, Any] = {
        "wt": "+1 -0",
        "ahead_diff": "?",
        "ahead_count": "1",
        "conflict": "ok",
        "target_diff": "+3 -1",
        "behind_count": "0",
        **fields,
    }
    return GitStatus(sync_target=target, **values)


def test_the_two_diffs_compare_the_cards_own_target_and_head() -> None:
    with browser(one(git_status=synced()), full()) as card:
        actions = card.actions()
        assert actions["diff-target"]["label"] == "Committed diff vs PR #7 head"
        for key in ("diff-target", "diff-wt"):
            assert actions[key]["output"] is True
            assert card.run(actions[key])["type"] == "action_started"
        assert card.commands == [
            ["git", "diff", "--against", SHA, "alpha-one"],
            ["git", "diff", "--wt", "alpha-one"],
        ]


@pytest.mark.parametrize("target_diff", ["+3 -1", "clean"])
@pytest.mark.parametrize(
    ("sync", "text"),
    [
        (SyncTarget("parent", "boss", SHA, "", parent="boss"), "vs hidden orchestrator"),
        (
            SyncTarget("host", "main", SHA, "refs/x", fallback=True, parent="boss"),
            "vs host branch main (hidden orchestrator not running or not seen yet)",
        ),
        (
            SyncTarget(
                "host", "main", SHA, "refs/x", fallback=True, parent="boss", parent_unknown=True
            ),
            "vs host branch main (hidden orchestrator head unknown outside the dashboard)",
        ),
    ],
)
def test_the_sync_target_does_not_name_an_orchestrator_hidden_from_the_viewer(
    sync: SyncTarget, text: str, target_diff: str
) -> None:
    child = container(
        "alpha-one",
        git_status=synced(sync_target=sync, target_diff=target_diff),
        child=ChildView("secret-boss", "working", (), False, ()),
    )
    # The orchestrator is gone from the snapshot too: only its name tells its repository.
    with browser(snapshot_of(repo_group("alpha", child)), full(), excluded=("secret",)) as card:
        diff = card.actions()["diff-target"]
        said = diff["reason"] if target_diff == "clean" else diff["label"]
        assert (
            said
            == f"{'No committed changes' if target_diff == 'clean' else 'Committed diff'} {text}"
        )
        if target_diff == "clean":
            assert card.run(diff)["reason"] == said
        assert "boss" not in json.dumps(card.menus())
        send(card.ws, "container_details", request_id="d", name="alpha-one")
        details = receive(card.ws, "container_details")
        assert details["details"]["card"]["git"]["ref_label"] == text
        assert "boss" not in json.dumps(details)
    with browser(snapshot_of(repo_group("alpha", child)), full()) as card:
        assert "orchestrator boss" in json.dumps(card.actions()["diff-target"])


def test_the_committed_diff_follows_the_target_the_card_shows_when_it_runs() -> None:
    with browser(one(git_status=synced()), full()) as card:
        diff = card.actions()["diff-target"]
        moved = SyncTarget("parent", "orch", "e" * 40, "", parent="orch")
        card.push(one(git_status=synced(sync_target=moved)))
        card.run(diff)
        assert card.commands == [["git", "diff", "--against", "e" * 40, "alpha-one"]]


@pytest.mark.parametrize(
    ("fields", "target_reason", "tree_reason"),
    [
        ({"git_status": None}, "The commit to compare with is not known", None),
        (
            {"git_status": synced(sync_target=SyncTarget("pr", "PR #7", None, ""))},
            "The commit to compare with is not known",
            None,
        ),
        (
            {"git_status": synced(behind_count="•", target_diff="?")},
            "The container does not have the commit to compare with yet",
            None,
        ),
        (
            {"git_status": synced(wt="clean", target_diff="clean")},
            "No committed changes vs PR #7 head",
            "The working tree has no tracked changes",
        ),
        ({"git_status": synced(wt="?", target_diff="?")}, None, None),
        (
            {"git_status": synced(), "state": "Stopped"},
            "The container is not running",
            "The container is not running",
        ),
        (
            {"mode": "mount"},
            "The container works in the host's own checkout; use Git there",
            "The container works in the host's own checkout; use Git there",
        ),
    ],
)
def test_an_impossible_diff_says_why_and_never_falls_back(
    fields: dict[str, Any], target_reason: str | None, tree_reason: str | None
) -> None:
    with browser(one(**fields), full()) as card:
        actions = card.actions()
        for key, reason in (("diff-target", target_reason), ("diff-wt", tree_reason)):
            assert actions[key].get("reason") == reason
            assert actions[key].get("disabled", False) is (reason is not None)
        if target_reason is not None:
            assert card.run(actions["diff-target"])["reason"] == target_reason
            assert card.commands == []


def test_the_cards_commands_run_while_another_repository_is_hidden() -> None:
    snap = snapshot_of(
        repo_group("alpha", container("alpha-one", git_status=synced())),
        repo_group("secret", container("secret-one", "secret")),
    )
    with browser(snap, full(network=True), excluded=("secret",)) as card:
        actions = card.actions()
        for key in ("diff-target", "diff-wt", "net-loose-15m", "net-strict"):
            assert "remote" not in actions[key].get("reason", ""), key
        assert card.run(actions["diff-target"])["type"] == "action_started"


def test_the_diffs_obey_the_command_allowlist() -> None:
    policy = RemoteWebConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"]))
    with browser(one(git_status=synced()), policy) as card:
        diff = card.actions()["diff-target"]
        assert "disabled" not in diff
        policy.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
        assert card.run(diff)["type"] == "action_rejected"
        assert card.commands == []


# ---- jobs ----


def job(**fields: Any) -> Snapshot:
    return one(
        **{
            "uuid": "u-1",
            "job_kind": "create",
            "job_phase": "failed",
            "job_pid": 7,
            "job_live": False,
            "job_started_at": START,
            **fields,
        }
    )


def test_a_failed_jobs_log_opens_for_that_very_job() -> None:
    with browser(job(), full()) as card:
        log = card.actions()["job-log"]
        assert log["output"] is True
        assert card.run(log)["type"] == "action_started"
        assert card.commands == [["job", "log", "--started-at", START.isoformat(), "alpha-one"]]


def test_a_live_jobs_log_is_followed() -> None:
    with browser(job(job_phase="starting", job_live=True), full()) as card:
        card.run(card.actions()["job-log"])
        assert card.commands[0][:3] == ["job", "log", "--follow"]


@pytest.mark.parametrize(
    "newer",
    [
        {"job_started_at": START + timedelta(seconds=5)},
        {"job_pid": 8},
        {"job_kind": "boot"},
        {"uuid": "u-2"},
        {"job_phase": None, "job_kind": None, "job_pid": None, "job_started_at": None},
    ],
)
def test_a_newer_job_is_never_opened_as_the_one_chosen(newer: dict[str, Any]) -> None:
    with browser(job(), full()) as card:
        log = card.actions()["job-log"]
        card.push(job(**newer))
        # The second once the menus were rebuilt and the old id is gone with them.
        assert card.run(log)["reason"] in (
            "That job is no longer the container's current one",
            "Unknown or stale menu item",
        )
        assert card.commands == []


def test_a_job_whose_phase_moved_on_is_still_the_same_job() -> None:
    with browser(job(job_phase="starting", job_live=True), full()) as card:
        log = card.actions()["job-log"]
        card.push(job())
        assert card.run(log)["type"] == "action_started"


def test_a_stopping_job_explains_that_it_keeps_no_log() -> None:
    with browser(job(job_kind="stop"), full()) as card:
        assert card.actions()["job-log"]["reason"] == "Stopping a container keeps no log"


def test_an_autostart_failure_without_a_job_opens_its_status() -> None:
    with browser(one(autostart_failed=2), full()) as card:
        actions = card.actions()
        assert "job-log" not in actions
        assert actions["autostart-status"]["output"] is True
        card.run(actions["autostart-status"])
        assert card.commands == [["autostart", "status", "alpha-one"]]
    with browser(one(), full()) as card:
        assert "autostart-status" not in card.actions()


def test_a_job_log_whose_permission_is_lost_after_opening_is_refused() -> None:
    policy = RemoteWebConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["job log"]))
    with browser(job(), policy) as card:
        log = card.actions()["job-log"]
        assert "disabled" not in log
        policy.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
        assert card.run(log)["type"] == "action_rejected"
        assert card.commands == []
    with browser(job(), policy) as card:
        assert card.actions()["job-log"]["disabled"] is True


def test_a_hidden_repositorys_job_log_id_is_refused() -> None:
    fields = {"job_kind": "create", "job_phase": "failed", "job_pid": 7, "job_started_at": START}
    snap = snapshot_of(
        repo_group("alpha", container("alpha-one")),
        repo_group("secret", container("secret-one", "secret", uuid="s-1", **fields)),
    )
    with browser(snap, full()) as card:
        foreign = card.actions("secret-one")["job-log"]
    with browser(snap, full(), excluded=("secret",)) as card:
        assert "secret-one" not in card.menus()["card"]
        assert card.run(foreign)["type"] == "action_rejected"
        assert card.commands == []


def test_the_jobs_error_is_sent_only_while_the_policy_permits_its_log() -> None:
    def error(allow: str) -> str:
        policy = RemoteWebConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=[allow]))
        with browser(job(job_error="base image missing"), policy) as card:
            # The page came before the first reply; a push brings another.
            card.push(replace(job(job_error="base image missing"), seq=2))
            page = receive(card.ws, "front_page")
            return str(page["view"]["repos"][0]["containers"][0]["job"]["error"])

    assert error("job log") == "base image missing"
    assert error("ls") == "The job failed; reading its log is not permitted here"
