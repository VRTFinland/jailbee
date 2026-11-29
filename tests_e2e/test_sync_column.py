"""Structured card git counts stay readable without terminal-cell padding."""

import re
from dataclasses import replace

from playwright.sync_api import Page, expect

from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer


def test_phone_git_card_does_not_scroll_horizontally(server: E2EServer, logged_in: Page) -> None:
    logged_in.set_viewport_size({"width": 375, "height": 812})
    c = replace(
        container("work-host", "work"),
        git_status=GitStatus(
            "clean",
            "clean",
            "1",
            "ok",
            behind_count="2",
            target_diff="+" + "1234567890" * 12 + " -" + "9876543210" * 12,
        ),
    )
    server.push(snapshot_of(repo_group("work", c)))
    # The label names the compared ref and the diff (ticket 01 of #195).
    fact = logged_in.get_by_label(re.compile(r"^Git.*: ahead 1, behind 2, diff \+1234"))
    expect(fact).to_contain_text("↑1 ↓2")
    expect(logged_in.locator("dl")).to_have_count(0)
    assert logged_in.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert fact.evaluate("el => el.scrollWidth <= el.clientWidth")


def test_git_cards_use_each_containers_sync_target_counts(
    server: E2EServer, logged_in: Page
) -> None:
    host = replace(
        container("work-host", "work"),
        git_status=GitStatus("clean", "clean", "1", "ok", behind_count="123"),
    )
    pr = replace(
        container("work-pr", "work"),
        git_status=GitStatus(
            "clean",
            "clean",
            "123",
            "ok",
            behind_count="2",
            sync_target=SyncTarget("pr", "PR #7", "p", "pr"),
        ),
    )
    server.push(snapshot_of(repo_group("work", host, pr)))
    expect(logged_in.get_by_label(re.compile(r"^Git.*: ahead 1, behind 123$"))).to_contain_text(
        "↑1 ↓123"
    )
    expect(logged_in.get_by_label(re.compile(r"^Git.*: ahead 123, behind 2$"))).to_contain_text(
        "↑123 ↓2"
    )
