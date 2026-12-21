"""The web context menu renders the shared PR push label and dispatches its verb."""

from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_container_menu_shows_the_cached_pr_to_update(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["pr push"])
        )
    )
    row = container("alpha-one", pr_push_match=42)
    server.push(snapshot_of(repo_group("alpha", row)))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()

    action = page.get_by_role("menuitem", name="Update PR #42", exact=True)
    expect(action).to_be_visible()
    action.click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[0].argv == ["pr", "push", "alpha-one"]
