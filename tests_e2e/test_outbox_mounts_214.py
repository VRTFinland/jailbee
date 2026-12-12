"""Outbox and Mounts dialogs through the real authenticated browser channel."""

import json
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteMountRoot, RemoteWebConfig
from jailbee.outbox.sent import SentRow
from jailbee.state_service.protocol import ActionEntry, ActionViewReply
from tests.load_env import scaled
from tests.web_fakes import snapshot, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("mode", ["marked", "preview", "draft"])
def test_outbox_publish_confirms_in_footer_and_renders_sent(
    make_server: Callable[..., E2EServer], page: Page, mode: str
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
                                "draftable": True,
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
    source = server.snapshots.only
    original = source.action_view
    release = threading.Event()

    def plan_view(view, name=None, excluded_prefixes=None, timeout=5.0, argv=None):
        if argv and "--dry-run" in argv:
            assert release.wait(scaled(12))
            from tests.test_dashboard_outbox_flow import _plan

            return ActionViewReply(
                "plan",
                [
                    {
                        "ok": True,
                        "stdout": _plan(
                            proposal="pr/review.json",
                            actions=[
                                {
                                    "index": 0,
                                    "kind": "review",
                                    "target": "example/repo#42",
                                    "will": "publish",
                                    "will_draft": "draft",
                                }
                            ],
                        ),
                    }
                ],
            )
        return original(view, name, excluded_prefixes, timeout, argv)

    source.__dict__["action_view"] = plan_view
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Outbox (1 pending) · o", exact=True).click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    expect(dialog.get_by_label("Outbox preview")).to_contain_text("Exact review text")
    draft = mode == "draft"
    if mode != "preview":
        dialog.get_by_role("checkbox", name="Mark", exact=False).check()
    if draft:
        menu = dialog.get_by_role("button", name="More publish options")
        menu.focus()
        page.keyboard.press("Enter")
        choice = page.get_by_role("menuitem", name="Publish as draft review", exact=False)
        expect(choice).to_contain_text("Only you see it until you submit it on GitHub")
        page.keyboard.press("End")
        expect(choice).to_be_focused()
        page.keyboard.press("Enter")
    elif mode == "marked":
        dialog.get_by_role("button", name="Publish 1", exact=True).click()
    else:
        expect(dialog.get_by_role("button", name="Publish", exact=True)).to_be_disabled()
        dialog.get_by_label("Outbox preview").get_by_role("button", name="Publish this").click()
    expect(dialog.get_by_text("Checking with GitHub…")).to_be_visible()
    expect(dialog.get_by_role("button", name="Publish", exact=True)).to_be_disabled()
    assert not source.runs
    release.set()
    title = "Publish 1 review as a draft?" if draft else "Publish 1 proposal to GitHub?"
    expect(dialog.get_by_text(title, exact=True)).to_be_visible()
    expect(dialog.get_by_text("— 1 review")).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(1)
    dialog.get_by_role("button", name="Publish", exact=True).click()
    wait_until(lambda: len(source.runs) == 1)
    apply = source.runs[-1]
    assert apply.argv[4:] == ["--revision", "r1", "-y"] + (["--draft"] if draft else [])
    assert apply.approved_outbox
    expect(page.get_by_role("dialog", name="Command question", exact=True)).to_have_count(0)
    assert not source.answers
    record = asdict(
        SentRow(
            id=1,
            sent_at=datetime(2026, 12, 10, tzinfo=UTC),
            container_prefix="alpha",
            container="one",
            instance="alpha-one",
            uuid="uuid-alpha-one",
            publisher="user",
            state="applied",
            outbox="review",
            manifest="review.json",
            index=0,
            kind="review",
            repo="example/repo",
            target=42,
            url="https://github.com/example/repo/pull/42#pullrequestreview-123",
            title=None,
            content="Exact review text",
        )
    )
    record["sent_at"] = record["sent_at"].isoformat()
    source.view_rows["outbox"] = [
        {"listing": {"schema": 1, "containers": []}, "sent": [{"row": record, "gone": None}]}
    ]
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
    row = dialog.locator('[data-published="true"]')
    expect(dialog.get_by_role("tab", name="Sent (1)")).to_have_attribute("aria-selected", "true")
    expect(row.get_by_role("link", name="Review on PR #42 ↗")).to_have_attribute(
        "href", record["url"]
    )
    expect(dialog.get_by_role("tree")).to_be_focused()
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
