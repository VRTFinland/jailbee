"""The header host row in a real browser: figures, phone collapse, every view, sticky."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from jailbee.dashboard.system import PoolStatus, SystemStatus
from jailbee.state_service.protocol import HostSample
from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus
from tests.web_fakes import container, repo_group, snapshot_of, wait_until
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


@pytest.mark.parametrize("width", [390, 1280])
def test_host_bar_preserves_padded_segment_proportions(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.goto(server.url)
    bar = logged_in.get_by_role("list", name="Host status")
    expect(bar.get_by_role("listitem")).to_have_count(5)
    widths = bar.evaluate("""el => {
        const mem = el.querySelector('[data-kind=mem]');
        const load = el.querySelector('[data-kind=load]');
        const style = getComputedStyle(mem);
        return {mem: mem.getBoundingClientRect().width, load: load.getBoundingClientRect().width,
                padding: parseFloat(style.paddingLeft) + parseFloat(style.paddingRight),
                basis: parseFloat(getComputedStyle(mem.parentElement).flexBasis)};
    }""")
    assert widths["basis"] == pytest.approx(widths["padding"], abs=0.01)
    assert widths["load"] == pytest.approx(
        widths["padding"] + 0.7 * (widths["mem"] - widths["padding"]), abs=1
    )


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
    assert bar.locator("[title]").count() == 0
    assert bar.bounding_box()["height"] <= 17  # type: ignore[index]
    logged_in.evaluate(
        "document.querySelector('header.title-bar').parentElement.style.minHeight = '4000px';"
        "window.scrollTo(0, 1500)"
    )
    assert 0 <= bar.bounding_box()["y"] < 80  # type: ignore[index]
    logged_in.goto(f"{server.url}#/settings")
    expect(logged_in.locator("header.title-bar .host-bar")).to_be_visible()
    logged_in.goto(f"{server.url}/#/containers/work-a")
    expect(logged_in.locator("header.title-bar .host-bar")).to_be_visible()


def test_load_popover_click_and_navigation(server: E2EServer, logged_in: Page) -> None:
    server.push(
        replace(
            snapshot_of(repo_group("work", container("work-a", cpu_percent=42))), system=_system()
        )
    )
    logged_in.goto(server.url)
    load = logged_in.locator(".host-bar [data-kind=load]")
    load.hover()
    expect(logged_in.locator(".host-tooltip")).to_contain_text("Load over CPU cores")
    expect(logged_in.locator(".host-popover")).to_have_count(0)
    load.click()
    popover = logged_in.locator(".host-popover")
    expect(popover).to_contain_text("Load over CPU cores")
    row = popover.locator("[data-container=work-a] a")
    segment = logged_in.locator(".host-bar [data-kind=load]").bounding_box()
    panel = popover.bounding_box()
    assert segment and panel
    x = segment["x"] + segment["width"] / 2
    for y in range(int(segment["y"] + segment["height"] / 2), int(panel["y"] + 5)):
        logged_in.mouse.move(x, y)
        expect(popover).to_be_visible()
    expect(popover).to_be_visible()
    row.click()
    expect(logged_in).to_have_url(f"{server.url}/#/containers/work-a")


def test_load_popover_draws_history_above_top_five_and_escape_closes(
    server: E2EServer, logged_in: Page
) -> None:
    wait_until(lambda: bool(server.snapshots.made))
    end = datetime.now(UTC).replace(microsecond=0)
    source = server.snapshots.only
    # An hour of samples, a gap of ten minutes, then the last five minutes.
    times = [end - timedelta(seconds=30 * i) for i in range(130, 30, -1)]
    times += [end - timedelta(seconds=30 * i) for i in range(10, -1, -1)]
    source.load_history = [HostSample(t, 2.31 if t == end else 6.0) for t in times]
    source.cpu_history = [HostSample(times[0], 8.0)]
    server.push(
        replace(
            snapshot_of(repo_group("work", container("work-a", cpu_percent=42))), system=_system()
        )
    )
    logged_in.goto(server.url)
    load = logged_in.locator(".host-bar [data-kind=load]")
    load.click()
    popover = logged_in.get_by_role("region", name=re.compile(r"^Load over CPU cores"))
    chart = popover.get_by_role("img", name=re.compile(r"^Host load average, .* 8 CPUs"))
    expect(chart).to_be_visible()
    expect(popover.locator(".load-history-line")).to_have_count(2)
    expect(popover.locator(".load-history-cpus")).to_have_count(1)
    expect(popover.locator("[data-container=work-a]")).to_be_visible()
    chart_box, row_box = (
        chart.bounding_box(),
        popover.locator("[data-container=work-a]").bounding_box(),
    )
    assert chart_box and row_box and chart_box["y"] + chart_box["height"] <= row_box["y"]
    chart.focus()
    expect(popover.locator("output")).to_have_text(re.compile(r"^2\.31 at \d\d:\d\d$"))
    logged_in.keyboard.press("ArrowLeft")
    expect(popover.locator("output")).to_have_text(re.compile(r"^6\.00 at "))
    logged_in.keyboard.press("Escape")
    expect(popover).to_have_count(0)
    expect(load).to_be_focused()


def test_opening_both_host_history_popovers_on_a_phone(server: E2EServer, logged_in: Page) -> None:
    wait_until(lambda: bool(server.snapshots.made))
    end = datetime.now(UTC).replace(microsecond=0)
    first = end - timedelta(seconds=30)
    source = server.snapshots.only
    source.load_history = [HostSample(end, 2.31)]
    source.cpu_history = [HostSample(end, 8)]
    source.memory_history = [HostSample(first, 6 * GIB), HostSample(end, 8 * GIB)]
    source.capacity_history = [HostSample(first, 16 * GIB), HostSample(end, 32 * GIB)]
    server.push(
        replace(
            snapshot_of(
                repo_group("work", container("work-a", memory_usage=2 * GIB, memory_limit="16G"))
            ),
            system=_system(),
        )
    )
    logged_in.set_viewport_size({"width": 390, "height": 600})
    logged_in.goto(server.url)
    load = logged_in.get_by_role("button", name=re.compile(r"^Load over CPU cores"))
    memory = logged_in.get_by_role("button", name=re.compile(r"^Memory"))
    load.click()
    expect(
        logged_in.get_by_role("img", name=re.compile(r"^Host load average, .*peak 2\.31"))
    ).to_be_visible()
    memory.focus()
    memory.press("Enter")
    popover = logged_in.get_by_role("region", name=re.compile(r"^Memory"))
    chart = popover.get_by_role(
        "img", name=re.compile(r"^Host memory use, .*peak 8\.0 GiB.*32\.0 GiB total")
    )
    expect(chart).to_be_visible()
    expect(popover.get_by_text("Total memory", exact=True)).to_be_visible()
    panel = popover.bounding_box()
    assert panel and 0 <= panel["x"] and panel["x"] + panel["width"] <= 390
    chart.hover(position={"x": 16, "y": 20})
    expect(popover.locator("output")).to_have_text(re.compile(r"^6\.0 GiB \(38%\) at "))
    memory.press("Tab")
    expect(chart).to_be_focused()
    expect(popover.locator("output")).to_have_text(re.compile(r"^8\.0 GiB \(25%\) at "))
    logged_in.keyboard.press("ArrowLeft")
    expect(popover.locator("output")).to_have_text(re.compile(r"^6\.0 GiB \(38%\) at "))
    logged_in.keyboard.press("Escape")
    expect(popover).to_have_count(0)
    expect(memory).to_be_focused()
    memory.click()
    popover.get_by_role("link", name=re.compile("work-a")).click()
    expect(logged_in).to_have_url(f"{server.url}/#/containers/work-a")


MEM_TIP = "Memory 88 % · 14.0 / 16.0 GiB · low free memory"


def test_memory_popover_lists_top_containers_and_keeps_disk_tooltips(
    server: E2EServer, logged_in: Page
) -> None:
    rows = [
        container("mem-a", memory_usage=8 * GIB, memory_limit="16G"),
        container("mem-b", memory_usage=4 * GIB, memory_limit="16G"),
        container("mem-stop", state="Stopped", memory_usage=15 * GIB, memory_limit="16G"),
    ]
    server.push(replace(snapshot_of(repo_group("work", *rows)), system=_system()))
    logged_in.set_viewport_size({"width": 1280, "height": 600})
    logged_in.goto(server.url)

    bar = logged_in.locator("header.title-bar .host-bar")
    popover = logged_in.locator(".host-popover")
    bar.locator("[data-kind=mem]").click()
    expect(popover).to_contain_text(MEM_TIP)
    expect(popover.locator("[data-row-density]")).to_have_count(2)
    expect(popover.locator("[data-row-density]").nth(0)).to_have_attribute(
        "data-container", "mem-a"
    )
    expect(popover.locator("[data-row-density]").nth(1)).to_have_attribute(
        "data-container", "mem-b"
    )
    popover.locator("[data-container=mem-b] a").click()
    expect(logged_in).to_have_url(f"{server.url}/#/containers/mem-b")

    logged_in.goto(server.url)
    bar = logged_in.locator("header.title-bar .host-bar")
    bar.locator("[data-kind=pool]").hover()
    expect(logged_in.locator(".host-tooltip")).to_contain_text("Pool 97 %")
    bar.locator("[data-kind=root]").hover()
    expect(logged_in.locator(".host-tooltip")).to_contain_text("Disk / 25 %")


def test_host_tooltip_opens_on_hover_and_keyboard_focus(server: E2EServer, logged_in: Page) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": 1280, "height": 600})
    logged_in.goto(server.url)
    bar = logged_in.locator("header.title-bar .host-bar")
    tip = logged_in.locator(".host-tooltip")  # aria-hidden: the segment's name carries the text
    expect(bar).to_be_visible()
    expect(tip).to_have_count(0)
    bar.locator("[data-kind=root]").hover()
    expect(tip).to_contain_text("Disk / 25 %")
    # The chip sits below the row, inside the viewport, and draws on top of the page.
    row, box = bar.bounding_box(), tip.bounding_box()
    assert row and box and box["y"] >= row["y"] + row["height"]
    assert box["x"] >= 0 and box["x"] + box["width"] <= 1280
    logged_in.mouse.move(640, 500)
    expect(tip).to_have_count(0)
    bar.locator("[data-kind=root]").focus()
    expect(tip).to_contain_text("Disk / ")
    box = tip.bounding_box()
    assert box and box["x"] + box["width"] <= 1280
    logged_in.keyboard.press("ArrowLeft")
    expect(tip).to_contain_text("Pool 97 %")
    # The row is one tab stop: Tab leaves it rather than stepping through segments.
    logged_in.keyboard.press("Tab")
    assert not bar.evaluate("el => el.contains(document.activeElement)")
    bar.locator("[data-kind=pool]").focus()
    logged_in.keyboard.press("Escape")
    expect(tip).to_have_count(0)


def test_host_tooltip_opens_on_tap(server: E2EServer, logged_in: Page) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": 390, "height": 844})
    logged_in.goto(server.url)
    mem = logged_in.locator("header.title-bar .host-bar [data-kind=mem]")
    expect(mem).to_be_visible()
    box = mem.bounding_box()
    assert box
    cdp = logged_in.context.new_cdp_session(logged_in)
    point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}

    def tap(at: dict[str, float] | None = None) -> None:
        at = at or point
        for kind in ("touchStart", "touchEnd"):
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": kind, "touchPoints": [at] if kind == "touchStart" else []},
            )

    tap()
    expect(logged_in.locator(".host-popover")).to_contain_text(MEM_TIP)
    tap()
    expect(logged_in.locator(".host-popover")).to_have_count(0)
    tap()
    expect(logged_in.locator(".host-popover")).to_be_visible()
    # A tap elsewhere closes it.
    tap({"x": 195, "y": 600})
    expect(logged_in.locator(".host-popover")).to_have_count(0)
    # The widest detail stays inside a phone's viewport, at the right edge too.
    root = logged_in.locator("header.title-bar .host-bar [data-kind=root]")
    root.focus()
    box = logged_in.locator(".host-tooltip").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390, box


def test_host_tooltip_ignores_legacy_hidden_title_bar_preference(
    server: E2EServer, logged_in: Page
) -> None:
    server.push(replace(snapshot_of(repo_group("work", container("work-a"))), system=_system()))
    logged_in.set_viewport_size({"width": 1280, "height": 600})
    logged_in.evaluate("localStorage.setItem('jailbee.showTitleBar', '0')")
    logged_in.goto(server.url)
    logged_in.reload()
    strip = logged_in.locator("header.title-bar .host-bar")
    expect(strip).to_be_visible()
    expect(logged_in.locator("header.title-bar")).to_be_visible()
    strip.locator("[data-kind=mem]").hover()
    tip = logged_in.locator(".host-tooltip")
    expect(tip).to_have_text(MEM_TIP)
    row, box = strip.bounding_box(), tip.bounding_box()
    assert row and box and box["y"] >= row["y"] + row["height"] and box["x"] >= 0
    # Drawn above the page: the topmost element at its centre, hit-testing on, is the chip.
    hit = tip.evaluate("""el => {
        const r = el.getBoundingClientRect()
        el.style.pointerEvents = 'auto'
        const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
        el.style.pointerEvents = ''
        return top === el || el.contains(top)
    }""")
    assert hit
