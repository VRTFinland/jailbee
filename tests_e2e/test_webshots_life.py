from collections.abc import Callable
from datetime import timedelta

from playwright.sync_api import Browser, Page, expect

from tests.web_fakes import FakeClock, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer
from website.webshots.life import AmbientLife


def test_ambient_wait_updates_cards_and_preserves_history(
    make_server: Callable[..., E2EServer], browser: Browser
) -> None:
    base = snapshot_of(
        repo_group(
            "work", container("work-main", "work", cpu_percent=50, memory_usage=2_000_000_000)
        )
    )
    clock = FakeClock(base.gathered_at)
    life = AmbientLife(base, clock=clock, seed=7, interval=0.5, cpu_band=20)
    server = make_server(snapshot_source=life.source, clock=clock, monotonic=clock.monotonic)
    context = browser.new_context()
    page: Page = context.new_page()
    try:
        log_in_with_pin(page, server.url, server.pin.current)
        row = page.locator('[data-container="work-main"]')
        expect(row).to_be_visible()
        # The action menu arrives asynchronously; settle controls before
        # comparing figures so a newly available action cannot mimic activity.
        expect(row.get_by_role("button", name="Actions for work-main", exact=True)).to_be_visible()
        before = row.inner_text()
        life.wait(page, 1.5)
        assert row.inner_text() != before
        assert clock.now == base.gathered_at + timedelta(seconds=1.5)
        first = life.source.made[-1]
        assert len(first.container_details("work-main").samples) > 20
        fresh = life.source(lambda: None)
        assert (
            fresh.container_details("work-main").samples
            == first.container_details("work-main").samples
        )
        changed = snapshot_of(
            repo_group(
                "work", container("work-main", "work", cpu_percent=80, memory_usage=2_000_000_000)
            )
        )
        life.push(changed)
        life.wait(page, 0.5)
        latest = life.source.made[-1].latest()
        assert latest is not None
        cpu_percent = latest.groups[0].containers[0].cpu_percent
        assert cpu_percent is not None
        assert cpu_percent >= 60
    finally:
        context.close()


def test_disabled_ambient_wait_keeps_card_figures(
    make_server: Callable[..., E2EServer], browser: Browser
) -> None:
    base = snapshot_of(
        repo_group(
            "work", container("work-main", "work", cpu_percent=50, memory_usage=2_000_000_000)
        )
    )
    clock = FakeClock(base.gathered_at)
    life = AmbientLife(base, clock=clock, enabled=False, interval=0.5)
    server = make_server(snapshot_source=life.source, clock=clock, monotonic=clock.monotonic)
    context = browser.new_context()
    page = context.new_page()
    try:
        log_in_with_pin(page, server.url, server.pin.current)
        row = page.locator('[data-container="work-main"]')
        expect(row).to_be_visible()
        # The action menu arrives asynchronously; settle controls before
        # comparing figures so a newly available action cannot mimic activity.
        expect(row.get_by_role("button", name="Actions for work-main", exact=True)).to_be_visible()
        before = row.inner_text()
        life.wait(page, 1)
        assert row.inner_text() == before
    finally:
        context.close()
