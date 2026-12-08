"""The first end-to-end path: PIN login, then the front page shows the fake state."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, open_settings_overlay
from tests_e2e.server import E2EServer


def test_pin_login_lands_on_a_front_page_listing_the_repo_and_container(
    server: E2EServer, page: Page
) -> None:
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))

    log_in_with_pin(page, server.url, server.pin.current)

    table = page.get_by_role("table", name="Containers")
    expect(table.get_by_role("link", name="work", exact=True)).to_be_visible()
    expect(table.get_by_role("row", name=re.compile(r"\bmain\b"))).to_be_visible()
    open_settings_overlay(page)
    expect(page.get_by_label("Name shown in Settings")).to_have_value(re.compile(r"^Chrome on "))
