"""Outbox and Mounts dialogs through the real authenticated browser channel."""

import json
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteMountRoot, RemoteWebConfig
from jailbee.state_service.protocol import ActionEntry
from tests.load_env import scaled
from tests.web_fakes import snapshot, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_outbox_preview_publish_question_over_dialog_and_retained_result(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    initial = snapshot("alpha-one")
    initial.groups[0].containers[0].outbox_pr = 1
    initial.groups[0].containers[0].outbox_issue = 0
    server.push(initial)
    log_in_with_pin(page, server.url, server.pin.current)
    # The login heading precedes the snapshot socket; wait for its rendered data.
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    server.snapshots.only.view_rows["outbox"] = [
        {
            "listing": {
                "schema": 1,
                "containers": [
                    {
                        "name": "alpha-one",
                        "available": True,
                        "error": None,
                        "stores": [],
                        "proposals": [
                            {
                                "id": "pr/review.json",
                                "kind": "pr",
                                "state": "pending",
                                "revision": "r1",
                                "raw_text": "{}",
                                "deletable": True,
                                "actions": [
                                    {
                                        "index": 0,
                                        "kind": "review",
                                        "repo": "example/repo",
                                        "target": "42",
                                        "title": "Review sync",
                                        "body": "Exact review text",
                                        "markdown": True,
                                        "state": "pending",
                                        "delete_scope": [0],
                                        "comments": [],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
            "sent": [],
        }
    ]
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Outbox (1 pending) · o", exact=True).click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    expect(dialog.get_by_label("Outbox preview")).to_contain_text("Exact review text")
    dialog.get_by_role("checkbox", name="Mark", exact=False).check()
    dialog.get_by_role("button", name="Publish 1…", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[-1]
    assert "--dry-run" in request.argv and "-y" not in request.argv
    source = server.snapshots.only
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="done",
        status=0,
        finished=True,
        output=json.dumps(
            {
                "schema": 1,
                "proposal": "pr/review.json",
                "revision": "r1",
                "login": "octo",
                "total": 1,
                "foreign": False,
                "draftable": True,
                "warnings": [],
                "actions": [
                    {
                        "index": 0,
                        "kind": "review",
                        "target": "example/repo#42",
                        "will": "publish Review sync",
                        "will_draft": "save as a draft review",
                    }
                ],
            }
        ),
    )
    server.push(initial)
    question = page.get_by_role("dialog", name="Publish 1 proposal?", exact=True)
    expect(question).to_be_visible()
    expect(question).to_contain_text("example/repo#42")
    question.get_by_role("button", name="Publish", exact=True).click()
    wait_until(lambda: len(source.runs) == 2)
    apply = source.runs[-1]
    assert apply.argv[-3:] == ["--revision", "r1", "-y"]
    assert apply.approved_outbox
    expect(page.get_by_role("dialog", name="Command question", exact=True)).to_have_count(0)
    assert not source.answers
    source.entries[apply.entry_id] = ActionEntry(
        apply.entry_id,
        apply.argv,
        apply.cwd,
        apply.target,
        apply.origin,
        "web",
        apply.repo_root,
        apply.prefix,
        finished=True,
        state="done",
        status=0,
        output="Published https://github.com/example/repo/pull/42",
    )
    server.push(initial)
    expect(dialog).to_contain_text(
        "Published https://github.com/example/repo/pull/42", timeout=scaled(10000)
    )
    dialog.get_by_role("button", name="Close Outbox", exact=True).click()
    page.get_by_role("button", name="Actions for repository alpha", exact=True).click()
    page.get_by_role("menuitem", name="Outbox (1)", exact=True).click()
    expect(page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))).to_be_visible()


def test_mounts_dialog_disabled_reason_and_busy_until_real_result(
    make_server: Callable[..., E2EServer], page: Page, tmp_path: Path
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"), mount_roots=[RemoteMountRoot(path=tmp_path)]
        )
    )
    initial = snapshot("alpha-one")
    initial.groups[0].optional_mounts = ("aws", "data")
    initial.groups[0].web_mountable = ("data",)
    server.push(initial)
    log_in_with_pin(page, server.url, server.pin.current)
    # The login heading precedes the snapshot socket; wait for its rendered data.
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only
    source.view_rows["mounts"] = [
        {"kind": "aws", "description": "AWS credentials", "path": "/root/.aws"},
        {"kind": "data", "description": "Work data", "path": "/data"},
    ]
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Mounts · m", exact=True).click()
    dialog = page.get_by_role("dialog", name="Mounts — one", exact=True)
    expect(dialog.get_by_role("switch", name="Mount aws", exact=True)).to_be_disabled()
    expect(dialog).to_contain_text("disabled by remote policy")
    dialog.get_by_role("switch", name="Mount data", exact=True).click()
    expect(dialog.get_by_label("Updating data")).to_be_visible()
    wait_until(lambda: bool(source.runs))
    request = source.runs[-1]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        finished=True,
        state="done",
        status=0,
    )
    initial.groups[0].containers[0].optional_mounts = ("data",)
    server.push(initial)
    expect(dialog.get_by_role("switch", name="Mount data", exact=True)).to_be_checked()
    expect(dialog.get_by_label("Updating data")).to_have_count(0)
