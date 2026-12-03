"""Repository removal through the browser's command confirmation."""

from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion
from tests.web_fakes import snapshot, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_remove_repo_with_command_confirmation(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(repo_remove=True))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    button = page.get_by_role("button", name="Actions for repository alpha", exact=True)
    button.click()
    page.get_by_role("menuitem", name="Remove repo…", exact=True).click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    request = source.runs[-1]
    assert request.argv == ["repo", "rm", "alpha"]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="awaiting",
    )
    source.questions[request.entry_id] = ActionQuestion(
        request.entry_id,
        1,
        Prompt(1, "confirm", "Remove repository alpha?", default=False, destructive=True),
        True,
    )
    server.push(snapshot("alpha-one", seq=2))
    question = page.get_by_role("dialog", name="Command question", exact=True)
    expect(question).to_contain_text("Remove repository alpha?")
    question.get_by_role("button", name="Yes", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (request.entry_id, 1, True)
    source.questions.clear()
    server.push(snapshot_of(seq=3))
    expect(button).to_have_count(0)
