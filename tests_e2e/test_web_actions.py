"""First browser action through the real app socket and fake state source."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, ActionQuestionResolved
from tests.web_fakes import snapshot, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_phone_restarts_from_card_and_observes_completion(make_server: Callable[..., E2EServer], page: Page) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    assert request.argv == ["restart", "alpha-one"]
    assert request.transport == "web"
    entry = ActionEntry(request.entry_id, request.argv, request.cwd, request.target,
                        request.origin, "web", request.repo_root, request.prefix)
    server.snapshots.only.entries[entry.entry_id] = entry
    server.push(snapshot("alpha-one"))
    expect(page.get_by_label("Actions: 1 running, 0 need attention", exact=True)).to_be_visible()
    server.snapshots.only.entries[entry.entry_id] = replace(entry, finished=True, status=0, state="done")
    server.push(snapshot("alpha-one"))
    expect(page.get_by_role("status").filter(has_text="restart alpha-one completed")).to_be_visible()


def test_action_host_policy_refusal_is_shown_without_success_notice(make_server: Callable[..., E2EServer], page: Page) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    server.snapshots.only.rejected[request.entry_id] = "Command refused by remote.web.commands"
    server.push(snapshot("alpha-one"))
    expect(page.get_by_role("status").filter(has_text="Command refused by remote.web.commands")).to_be_visible()
    expect(page.get_by_text("restart alpha-one completed", exact=True)).to_have_count(0)


def test_default_policy_hides_card_actions(server: E2EServer, page: Page) -> None:
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    expect(page.get_by_role("button", name="Actions for alpha-one", exact=True)).to_have_count(0)
    expect(page.get_by_label("Actions: 0 running, 0 need attention", exact=True)).to_have_count(0)


@pytest.mark.parametrize("cancel", [False, True], ids=["answered", "cancelled"])
def test_phone_command_question_answer_or_cancel(
    make_server: Callable[..., E2EServer], page: Page, cancel: bool,
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    entry = ActionEntry(request.entry_id, request.argv, request.cwd, request.target,
                        request.origin, "web", request.repo_root, request.prefix, state="awaiting")
    source = server.snapshots.only
    source.entries[entry.entry_id] = entry
    source.questions[entry.entry_id] = ActionQuestion(entry.entry_id, 1, Prompt(1, "text", "New name?", default="old"))
    server.push(snapshot("alpha-one"))
    dialog = page.get_by_role("dialog", name="Command question", exact=True)
    expect(dialog).to_be_visible()
    if cancel:
        dialog.get_by_role("button", name="Cancel", exact=True).click()
    else:
        dialog.get_by_role("textbox", name="New name?", exact=True).fill("renamed")
        dialog.get_by_role("button", name="Answer", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers == [(entry.entry_id, 1, None if cancel else "renamed")]
    source.questions.clear()
    source.resolutions.append(ActionQuestionResolved(entry.entry_id, 1, "other-dashboard"))
    server.push(snapshot("alpha-one"))
    expect(dialog).to_have_count(0)
