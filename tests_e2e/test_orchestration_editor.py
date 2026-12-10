"""The orchestration grant editor (#208): grant, edit a field, see the change."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.orchestration.view import GrantView
from jailbee.state_service.protocol import ActionEntry, RunAction, Snapshot
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def _snapshot(grant: GrantView | None, seq: int) -> Snapshot:
    return snapshot_of(repo_group("alpha", container("alpha-one", grant=grant)), seq=seq)


def test_grant_then_edit_the_children_limit(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"), orchestration="ssh"
        )
    )
    server.push(_snapshot(None, 1))
    page.set_viewport_size({"width": 1280, "height": 900})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Agent", exact=True).click()
    page.get_by_role("menuitem", name="Orchestration…", exact=True).click()
    dialog = page.get_by_role("dialog", name="Orchestration for one")
    dialog.get_by_role("button", name="Grant with defaults", exact=True).click()

    source = server.snapshots.only
    wait_until(lambda: len(source.runs) == 1)
    grant = source.runs[0]
    assert grant.argv == ["orchestrate", "grant", "--", "alpha-one"]
    assert grant.transport == "web"

    def finish(request: RunAction, seq: int, view: GrantView) -> None:
        entry = ActionEntry(
            request.entry_id,
            request.argv,
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
        )
        source.entries[entry.entry_id] = replace(entry, finished=True, status=0, state="done")
        server.push(_snapshot(view, seq))

    # The grant succeeded: the same dialog turns into the editor.
    finish(grant, 2, GrantView(4, (), (), False, ()))
    limit = dialog.get_by_label("Children limit")
    expect(limit).to_have_value("4")
    expect(dialog).to_contain_text("children 0/4")

    limit.fill("8")
    dialog.locator("form", has=page.get_by_label("Children limit")).get_by_role(
        "button", name="Set"
    ).click()
    wait_until(lambda: len(source.runs) == 2)
    edit = source.runs[1]
    assert edit.argv == ["orchestrate", "grant", "--children", "8", "--", "alpha-one"]
    finish(edit, 3, GrantView(8, (), (), False, ()))
    expect(dialog).to_contain_text("children 0/8")
    expect(limit).to_have_value("8")


def test_checkpoint_override_set_and_clear(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"), orchestration="ssh"
        )
    )
    grant = GrantView(4, (), (), False, ())

    def push(view: GrantView, seq: int) -> None:
        group = repo_group("alpha", container("alpha-one", grant=view))
        group.checkpoint_action = "none"
        server.push(snapshot_of(group, seq=seq))

    push(grant, 1)
    page.set_viewport_size({"width": 1280, "height": 900})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Agent", exact=True).click()
    page.get_by_role("menuitem", name="Orchestration…", exact=True).click()
    dialog = page.get_by_role("dialog", name="Orchestration for one")
    child = dialog.get_by_role("combobox", name="Child checkpoints")
    expect(dialog.get_by_text("Effective: none (repo default)", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Effective: compact (repo default)", exact=True)).to_be_visible()
    source = server.snapshots.only

    def choose(option: str, argument: str, view: GrantView, seq: int) -> None:
        child.click()
        page.get_by_role("option", name=option, exact=True).click()
        wait_until(lambda: len(source.runs) == seq - 1)
        run = source.runs[-1]
        assert run.argv == [
            "orchestrate",
            "grant",
            "--checkpoint-action",
            argument,
            "--",
            "alpha-one",
        ]
        source.entries[run.entry_id] = ActionEntry(
            run.entry_id,
            run.argv,
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
            status=0,
        )
        push(view, seq)

    choose("off", "off", replace(grant, checkpoint_action="off"), 2)
    expect(dialog.get_by_text("Effective: off (override)", exact=True)).to_be_visible()
    choose("Inherit (none)", "inherit", grant, 3)
    expect(dialog.get_by_text("Effective: none (repo default)", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Effective: compact (repo default)", exact=True)).to_be_visible()
