"""Mount facts from the Incus instance to the browser: what is known, and what never leaves."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.dashboard import model as dmodel
from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.global_config import GlobalConfig
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service import paths
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import Snapshot, decode, encode
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import CardExceptions
from jailbee.web.view import front_page_view
from tests.load_env import scaled
from tests.test_state_server import FakeGatherer, Running
from tests.test_web_actions import receive, send
from tests.web_fakes import START, FakeSourceFactory, snapshot_of

SECRET = "private-host-folder"


def disk(source: str, path: str, **props: str) -> dict[str, str]:
    return {"type": "disk", "source": f"/srv/{SECRET}/{source}", "path": path, **props}


def instance(
    devices: Any,
    inherited: dict[str, Any] | None = None,
    state: str = "Running",
    **labels: str,
) -> dict[str, Any]:
    config = {"volatile.uuid": "u-1", **labels}
    expanded = None if devices is None else {**(inherited or {}), **devices}
    return {
        "name": "alpha-one",
        "status": state,
        "profiles": ["default", "alpha-base", "alpha-net-strict"],
        "config": config,
        "devices": devices,
        "expanded_devices": expanded,
        "state": {},
    }


@pytest.fixture
def gather(tmp_path: Path, make_cfg: Any, mocker: Any) -> Any:
    """Gather one instance of a repo that offers ``aws`` and ``gcloud``."""
    cfg = make_cfg(
        tmp_path / "alpha",
        optional_mounts={
            "aws": {
                "host": f"/srv/{SECRET}/aws",
                "container": "/home/dev/.aws",
                "description": "Cloud",
            },
            "gcloud": {"host": f"/srv/{SECRET}/gcloud", "container": "/home/dev/.gcloud"},
        },
    )
    mocker.patch.object(dmodel, "load_repo_config", return_value=cfg)
    mocker.patch("jailbee.config.load_repo_config", return_value=cfg)

    def run(raw: dict[str, Any]) -> RepoGroup:
        incus = mocker.MagicMock()
        incus.list_containers.return_value = [raw]
        (group,) = dmodel.gather_rows(incus, [cfg.repo_root], with_git=False)
        return group

    return run


def card(group: RepoGroup) -> CardExceptions:
    received = decode(encode(snapshot_of(group)))
    assert isinstance(received, Snapshot)
    view = front_page_view(received, RemoteRepoScope(frozenset()), START)
    return view.repos[0].containers[0].card.exceptions


@pytest.mark.parametrize(
    ("props", "mode"),
    [
        ({}, "rw"),
        ({"readonly": ""}, "rw"),
        ({"readonly": "false"}, "rw"),
        ({"readonly": "true"}, "ro"),
        ({"readonly": "1"}, "ro"),
        ({"readonly": "perhaps"}, None),
        ({"type": "nic"}, None),
    ],
)
def test_a_mounts_mode_comes_from_the_attached_device(
    gather: Any, props: dict[str, str], mode: str | None
) -> None:
    group = gather(instance({"optional-aws": {**disk("aws", "/home/dev/.aws"), **props}}))
    aws, gcloud = card(group).mounts
    assert (aws.kind, aws.attached, aws.mode) == ("aws", True, mode)
    assert (gcloud.kind, gcloud.attached, gcloud.mode) == ("gcloud", False, None)


def test_unread_devices_are_unknown_and_a_stopped_container_shows_configured_access(
    gather: Any,
) -> None:
    assert card(gather(instance(None))).mounts_known is False
    running = card(gather(instance({})))
    assert (running.mounts_known, running.mounts_access) == (True, "live")
    assert card(gather(instance({}, state="Stopped"))).mounts_access == "configured"


def test_a_passed_deadline_is_zero_and_an_unreadable_one_unknown(gather: Any) -> None:
    group = gather(
        instance(
            {
                "optional-aws": disk("aws", "/home/dev/.aws"),
                "optional-gcloud": disk("gcloud", "/home/dev/.gcloud"),
            },
            **{
                "user.jailbee.mount_until.aws": (START - timedelta(minutes=1)).isoformat(),
                "user.jailbee.mount_until.gcloud": "tomorrow",
            },
        )
    )
    aws, gcloud = card(group).mounts
    assert (aws.seconds_left, aws.expiry_known) == (0, True)
    assert (gcloud.seconds_left, gcloud.expiry_known) == (None, False)


@pytest.mark.parametrize("deadline", ["soon", "2026-01-01T00:00:00"])
def test_a_loose_network_with_an_unreadable_deadline_is_not_loose_forever(
    gather: Any, deadline: str
) -> None:
    def loose(**labels: str) -> dict[str, Any]:
        raw = instance({}, **labels)
        raw["profiles"][-1] = "alpha-net-loose"
        return raw

    broken = card(gather(loose(**{"user.jailbee.loose_until": deadline})))
    assert (broken.loose, broken.loose_seconds_left, broken.loose_expiry_known) == (
        True,
        None,
        False,
    )
    forever = card(gather(loose()))
    assert (forever.loose_seconds_left, forever.loose_expiry_known) == (None, True)


@pytest.mark.parametrize(
    ("label", "known", "entries"),
    [("{", False, []), ('{"a": 1}', False, []), ('["a.example"]', True, ["a.example"])],
)
def test_an_unreadable_egress_label_is_unknown_not_empty(
    gather: Any, label: str, known: bool, entries: list[str]
) -> None:
    found = card(gather(instance({}, **{"user.jailbee.egress_extra": label})))
    assert (found.egress_known, found.egress) == (known, entries)
    assert card(gather(instance({}))).egress_known is True


def test_a_kind_is_not_called_unconfigured_when_the_configuration_is_unread(gather: Any) -> None:
    group = gather(instance({"optional-old": disk("old", "/old")}))
    assert [(m.kind, m.configured) for m in card(group).mounts][-1] == ("old", False)
    group.containers[0].configured_mounts_known = False
    assert {m.configured for m in card(group).mounts} == {None}


def test_the_mounts_view_lists_every_mount_and_no_host_path_leaves(
    gather: Any, monkeypatch: pytest.MonkeyPatch, runtime_dir: Path
) -> None:
    inherited = {
        "root": {"type": "disk", "path": "/", "pool": "default"},
        "eth0": {"type": "nic"},
        f"host-srv-{SECRET}-docs": disk("docs", "/srv/docs", readonly="true"),
        "scratch": {"type": "disk", "source": "tmpfs:", "path": "/scratch"},
    }
    group = gather(
        instance(
            {
                "optional-aws": disk("aws", "/home/dev/.aws", readonly="true"),
                "optional-old": disk("old", "/old"),
                "host-repo-rw": disk("repo", "/home/dev/alpha"),
            },
            inherited,
        )
    )
    Path(str(group.repo_root)).mkdir(parents=True, exist_ok=True)
    snap = snapshot_of(group)
    policy = RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), mounts=True)
    monkeypatch.setattr(
        "jailbee.global_config.load_global_config",
        lambda *_: (GlobalConfig(remote={"web": policy}), None),
    )

    class Gatherer(FakeGatherer):
        def tick(self, **_: Any) -> Snapshot:
            return snap

    paths.ensure_runtime_dir()
    Running(Gatherer(), paths.socket_path(), view_incus=object())
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.05,))
    try:
        client.start()
        client.wait_first_snapshot(scaled(3))
        reply = client.action_view("mounts", "alpha-one", timeout=scaled(3))
    finally:
        client.close()
    assert reply.error is None

    factory = FakeSourceFactory(initial=snap)
    app = create_app(
        WebDeps(
            snapshot_source=factory,
            engine=get_engine(),
            pin=PinHolder(),
            auth_enabled=False,
            allow_unauthenticated_remote=True,
            action_policy=policy,
        )
    )
    with TestClient(app) as http, http.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        front = receive(ws, "front_page")
        # A state service that sent the source by mistake is stopped here.
        factory.only.view_rows["mounts"] = [
            {**row, "source": f"/srv/{SECRET}"} for row in reply.rows
        ]
        send(ws, "get_action_view", request_id="mounts", view="mounts", name="alpha-one")
        rows = receive(ws, "action_view")["rows"]

    assert [(r["category"], r["kind"], r["attached"], r["mode"]) for r in rows] == [
        ("optional", "aws", True, "ro"),
        ("optional", "gcloud", False, None),
        ("unconfigured", "old", True, "rw"),
        ("permanent", "/home/dev/alpha", True, "rw"),
        ("permanent", "/srv/docs", True, "ro"),
    ]
    aws, gcloud, old, repo, _docs = rows
    assert (aws["mount"]["label"], aws["unmount"]["label"]) == ("Extend aws", "Unmount aws")
    assert gcloud["mount"]["label"] == "Mount gcloud"
    assert old["mount"] is None and old["unmount"] is None
    assert "no longer in the repository's configuration" in old["unmount_reason"]
    assert repo["unmount"] is None and "part of the container" in repo["unmount_reason"]
    assert repo["description"] == "Repository checkout"
    for payload in (encode(snap).decode(), json.dumps(reply.rows), json.dumps([front, rows])):
        assert SECRET not in payload
