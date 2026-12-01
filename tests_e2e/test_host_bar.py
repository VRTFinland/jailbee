"""The header host row in a real browser: figures, phone collapse, every view, sticky."""

from __future__ import annotations

from dataclasses import replace

import pytest
from playwright.sync_api import Page, expect

from jailbee.dashboard.system import PoolStatus, SystemStatus
from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer

GIB = 1024**3


def _system() -> SystemStatus:
    return SystemStatus(
        memory=MemoryStatus(
            total=16 * GIB, available=2 * GIB, cache=0, swap_total=4 * GIB, swap_free=4 * GIB
        ),
        pools=(PoolStatus("default", DiskStatus(total=100 * GIB, available=3 * GIB)),),
        root=DiskStatus(total=200 * GIB, available=150 * GIB),
        load=LoadStatus(load1=5.0, cpus=8),
    )


@pytest.mark.parametrize(("width", "phone"), [(1280, False), (390, True)])
def test_host_bar_levels_and_phone_collapse(
    server: E2EServer, logged_in: Page, width: int, phone: bool
) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.goto(server.url)
    bar = logged_in.locator(".host-bar")
    expect(bar).to_be_visible()
    expect(bar.locator("[data-kind=mem]")).to_have_attribute("data-level", "warn")
    expect(bar.locator("[data-kind=pool]")).to_have_attribute("data-level", "crit")
    expect(bar.locator("[data-kind=root]")).to_have_attribute("data-level", "ok")
    full = bar.locator("[data-kind=mem] .host-full")
    short = bar.locator("[data-kind=mem] .host-short")
    if phone:
        expect(short).to_be_visible()
        expect(short).to_have_text("88%")
        expect(full).to_be_hidden()
    else:
        expect(full).to_have_text("14.0G/16.0G")
        expect(short).to_be_hidden()
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_no_host_bar_without_host_status(server: E2EServer, logged_in: Page) -> None:
    server.push(snapshot_of(repo_group("work", container("work-a"))))
    logged_in.goto(server.url)
    expect(logged_in.locator("[data-container=work-a]")).to_be_visible()
    expect(logged_in.locator(".host-bar")).to_have_count(0)


def test_host_row_is_sticky_icon_only_and_in_every_view(server: E2EServer, logged_in: Page) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": 1280, "height": 500})
    logged_in.goto(server.url)
    header = logged_in.locator("header.title-bar")
    bar = header.locator(".host-bar")
    expect(bar).to_be_visible()
    assert bar.locator(".host-label").count() == 0
    expect(bar.locator("[data-kind=load] .host-full")).to_have_text("5.00 / 8")
    expect(bar.locator("[data-kind=mem]")).to_have_attribute("title", "Memory: 14.0G/16.0G (warn)")
    assert bar.bounding_box()["height"] <= 17  # type: ignore[index]
    logged_in.evaluate(
        "document.querySelector('header.title-bar').parentElement.style.minHeight = '4000px';"
        "window.scrollTo(0, 1500)"
    )
    assert 0 <= bar.bounding_box()["y"] < 80  # type: ignore[index]
    logged_in.goto(f"{server.url}#/settings")
    expect(logged_in.locator("header.title-bar .host-bar")).to_be_visible()
    logged_in.goto(f"{server.url}#/containers/work-a")
    expect(logged_in.locator("header.title-bar .host-bar")).to_be_visible()
