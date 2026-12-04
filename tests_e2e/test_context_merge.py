"""Context-container merge choices on another container's card surface."""

from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_child_row_names_both_merge_directions(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(
        snapshot_of(
            repo_group(
                "alpha",
                container("alpha-one"),
                container("alpha-two", child=ChildView("alpha-one", "working", (), False, ())),
            )
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-one")
    children = page.get_by_role("region", name="Children", exact=True)
    children.get_by_role("button", name="Actions for two", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
    expect(page.get_by_role("menuitem", name="Merge one into two", exact=True)).to_be_visible()
    expect(page.get_by_role("menuitem", name="Merge two into one", exact=True)).to_be_visible()
    page.get_by_role("menuitem", name="Merge one into two", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[-1].argv == [
        "git",
        "merge",
        "alpha-one",
        "--into",
        "alpha-two",
        "--confirm",
    ]
