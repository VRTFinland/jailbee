"""Visual regression checks for every gallery group, theme and profile at two widths."""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, CDPSession, Locator, Page, expect

from tests.load_env import scaled
from tests_e2e.flows import gallery_group
from tests_e2e.image_snapshots import assert_image_matches

# The full tier only (`make web-e2e-full`), the whole module: every test here
# captures the 24-panel gallery beyond the viewport (~2 s per group). The
# capture-helper checks guard only this module's capture code, whose changes
# already call for the full tier, and one of them compares a reference PNG.
pytestmark = pytest.mark.snapshots
# A gallery case is ~90 s even on an idle worker; a loaded host can more than
# triple that, past the suite's 300 s default.
_LONG_CAPTURE = pytest.mark.timeout(600)

# The mounts cell of the "Card part hover" sample.
PART = re.compile("^5 of 6 optional mounts attached")


def dismiss_unrelated_tooltips(page: Page, subject: Locator) -> None:
    page.evaluate(
        """overlay => {
        document.querySelectorAll('[role="tooltip"]').forEach(tip => {
            if (overlay.contains(tip) || !tip.id) return;
            for (const trigger of document.querySelectorAll('[aria-describedby]')) {
                if (trigger.getAttribute('aria-describedby').split(/\\s+/).includes(tip.id)) {
                    trigger.dispatchEvent(new MouseEvent('mouseleave'));
                    trigger.dispatchEvent(new PointerEvent('pointerleave', {pointerType: 'mouse'}));
                    if (document.activeElement === trigger) trigger.blur();
                }
            }
        });
    }""",
        subject.element_handle(),
    )


def wait_for_idle_gallery(page: Page) -> None:
    """Wait until every panel's diagram is drawn.

    The gallery draws them one after another once it has loaded, each blocking
    the main thread for up to seconds. A hover then arms the hint's timer, but
    the timer cannot fire until the drawing is over.
    """
    page.wait_for_function(
        """() => {
            const diagrams = [...document.querySelectorAll('.gallery pre[data-mermaid]')];
            return diagrams.length > 0 && diagrams.every(diagram => {
                const image = diagram.querySelector('img[data-mermaid-image]');
                return image && image.complete && image.naturalWidth > 0;
            });
        }""",
        timeout=scaled(60_000),
    )


def capture_overlay(page: Page, overlay: Locator) -> bytes:
    """Crop a visible portal from the viewport without moving fixed layers."""
    from PIL import Image

    viewport = page.viewport_size
    assert viewport is not None
    dismiss_unrelated_tooltips(page, overlay)
    for _attempt in range(5):
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(resolve)))""")
        box = overlay.bounding_box()
        assert box is not None
        # A document-space CDP clip with captureBeyondViewport can capture the
        # underlying gallery instead of its fixed portal at large scroll offsets.
        # Capture the actual viewport first, then crop its pixels without scrolling.
        # Rounded corners expose whatever gallery group happens to sit beneath
        # the portal. Hide only that content, preserving layout and the portal.
        gallery = page.locator(".gallery")
        opacity = gallery.evaluate("el => el.style.opacity")
        session = page.context.new_cdp_session(page)
        try:
            gallery.evaluate("el => el.style.opacity = '0'")
            # Keep the emulated viewport untouched. Playwright's screenshot
            # preparation can restore an old scroll after a beyond-viewport capture.
            screenshot = base64.b64decode(
                session.send(
                    "Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False}
                )["data"]
            )
        finally:
            session.detach()
            gallery.evaluate("(el, value) => el.style.opacity = value", opacity)
        after = overlay.bounding_box()
        if after is None or any(
            abs(box[key] - after[key]) >= 1 for key in ("x", "y", "width", "height")
        ):
            continue
        assert (
            box["x"] >= -1
            and box["y"] >= -1
            and box["x"] + box["width"] <= viewport["width"] + 1
            and box["y"] + box["height"] <= viewport["height"] + 1
        ), box
        with Image.open(BytesIO(screenshot)) as image:
            # Preserve the existing integer output dimensions without clipping
            # outside the viewport at fractional portal offsets.
            width, height = round(box["width"]), round(box["height"])
            x = max(0, min(round(box["x"]), image.width - width))
            y = max(0, min(round(box["y"]), image.height - height))
            cropped = image.crop((x, y, x + width, y + height))
            # DOM visibility/RAF do not guarantee compositor pixels after a
            # beyond-viewport group capture. Every sample portal contains text;
            # require painted contrasting ink before allowing a reference write.
            histogram = cropped.convert("L").histogram()
            shades = [shade for shade, count in enumerate(histogram) if count]
            if shades[-1] - shades[0] < 32 or sum(histogram) - max(histogram) < 20:
                continue
            result = BytesIO()
            cropped.save(result, format="PNG")
            return result.getvalue()
    pytest.fail("Gallery overlay geometry or painted text did not settle during viewport capture")


def press(control: Locator) -> None:
    """Press as the emulated device does: a tap leaves no mouse to open hover hints later."""
    if control.evaluate("() => navigator.maxTouchPoints > 0"):
        control.tap()
    else:
        control.click()


def dismiss_captured_popup(page: Page, popup: Locator) -> None:
    viewport = page.viewport_size
    assert viewport is not None
    surfaces = [*popup.locator("[data-submenu-level]").all(), popup]
    boxes = [surface.bounding_box() for surface in surfaces if surface.is_visible()]
    assert boxes and all(box is not None for box in boxes)
    point = next(
        (
            (x, y)
            for x in (1, viewport["width"] - 1)
            for y in (1, viewport["height"] - 1)
            if all(
                box is not None
                and not (
                    box["x"] <= x <= box["x"] + box["width"]
                    and box["y"] <= y <= box["y"] + box["height"]
                )
                for box in boxes
            )
        ),
        None,
    )
    assert point is not None, boxes
    page.mouse.click(*point)
    expect(popup).not_to_be_visible()


def focus_host_sample(page: Page, group: Locator, segment: Locator, popover: Locator) -> None:
    # Pointer-driven samples change :focus-visible modality even after blur.
    page.keyboard.press("Tab")
    segment.focus()
    if not popover.is_visible():
        segment.press("Enter")
    expect(popover).to_be_visible()
    group.evaluate(
        "el => el.style.paddingBottom = `${el.querySelector('.host-popover').offsetHeight + 16}px`"
    )


@contextmanager
def hidden_viewport_changes(page: Page) -> Iterator[None]:
    """Keep the page from fitting itself to the capture's own viewport changes.

    A beyond-viewport capture resizes the viewport to 1x1 and back, at another
    scroll position, before it takes the picture. The host popover would fit
    itself to the room it finds there; in the app its bar never scrolls.
    """
    page.evaluate("window.__hideViewportChanges = true")
    try:
        yield
    finally:
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => {
                window.__hideViewportChanges = false;
                resolve();
            })))""")


def capture_host_popover(
    page: Page,
    group: Locator,
    cdp: CDPSession,
    *,
    memory: bool,
    swap: bool = False,
    disk: str | None = None,
) -> bytes:
    kind = disk or ("swap" if swap else "mem" if memory else "load")
    segment = group.locator(f'[data-kind="{kind}"]')
    title = {
        "pool": "Pool",
        "root": "Disk",
        "swap": "Swap",
        "mem": "Memory",
        "load": "Load over CPU cores",
    }[kind]
    popover = group.get_by_role("region", name=re.compile(f"^{title}"))
    chart = popover.get_by_role("img", name=re.compile(r"^Host memory use"))

    def prepare() -> None:
        focus_host_sample(page, group, segment, popover)
        if memory:
            chart.focus()

    def verify() -> None:
        expect(popover).to_be_visible()
        assert popover.evaluate("el => el.scrollHeight <= el.clientHeight"), "Clipped popover"
        expect(popover.get_by_role("link")).to_have_count(0 if swap or disk else 5)
        # Both seeded histories have two runs on either side of a gap.
        expect(popover.locator(".load-history-line")).to_have_count(2)
        expect(popover.locator(".load-history-axis span").first).to_have_text("03:00")
        if disk:
            expect(
                popover.get_by_text("Total pool" if disk == "pool" else "Total disk", exact=True)
            ).to_be_visible()
        elif swap:
            expect(popover.get_by_text("Total swap", exact=True)).to_be_visible()
        elif memory:
            expect(chart).to_be_focused()
            expect(popover.get_by_text("Total memory", exact=True)).to_be_visible()
            expect(popover.get_by_role("status")).to_have_text("17.3 GiB (54%) at 14:05")
        else:
            expect(segment).to_be_focused()

    # The in-flow popover needs space for its capture, but leaving that space
    # behind shifts later groups and can change Chromium's text rasterization.
    padding = group.evaluate("el => el.style.paddingBottom")
    try:
        with hidden_viewport_changes(page):
            return capture_group(page, group, cdp, prepare=prepare, verify=verify)
    finally:
        group.evaluate("(el, value) => el.style.paddingBottom = value", padding)


@pytest.fixture
def gallery_cdp(logged_in: Page) -> Iterator[CDPSession]:
    # Touch overrides belong to their CDP session, so retain it between captures.
    session = logged_in.context.new_cdp_session(logged_in)
    yield session
    session.detach()


def capture_group(
    page: Page,
    group: Locator,
    cdp: CDPSession,
    *,
    prepare: Callable[[], None] | None = None,
    verify: Callable[[], None] | None = None,
    preserve_hover: bool = False,
) -> bytes:
    """Capture a gallery group after its document geometry settles."""
    page.mouse.move(0, 0)
    if page.get_by_role("dialog").count():
        page.keyboard.press("Escape")
    page.evaluate("document.activeElement?.blur()")
    expect(page.get_by_role("dialog")).not_to_be_visible()
    group_title = group.locator(".group-title").inner_text()
    # Gallery groups are stable for the whole capture. Resolve this expensive
    # region/role locator once instead of rescanning every theme panel per read.
    element = group.element_handle()
    assert element is not None
    # Playwright scrolls an element into view before capture. For a group
    # taller than the viewport, scrolling changes after it computes the clip,
    # so the PNG can contain the following group instead. Pin its top first.
    element.evaluate("el => el.scrollIntoView({block: 'start', inline: 'nearest'})")
    page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
        requestAnimationFrame(resolve)))""")
    box = element.bounding_box()
    assert box is not None and box["y"] >= -1, (group_title, box)
    # Capturing beyond the viewport can change layout (notably auto-grow
    # fields in previously unseen panels). Capture again after each shift;
    # never accept an image whose measured document geometry moved.
    touch = page.evaluate("navigator.maxTouchPoints > 0")
    # The screenshot temporarily drops coarse-pointer media matching. Freeze its
    # row token so the captured pixels keep the real touch layout during that reset.
    root = page.locator("html")
    row_override = root.evaluate("el => el.style.getPropertyValue('--md-target-row')")
    row_height = root.evaluate("el => getComputedStyle(el).getPropertyValue('--md-target-row')")
    for _attempt in range(5):
        element.evaluate("el => el.scrollIntoView({block: 'start', inline: 'nearest'})")
        if prepare:
            prepare()
        if not preserve_hover:
            dismiss_unrelated_tooltips(page, group)
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(resolve)))""")
        if verify:
            verify()
        clip = page.evaluate(
            """el => {
            const rect = el.getBoundingClientRect();
            return {x: rect.left + scrollX, y: rect.top + scrollY,
                width: rect.width, height: rect.height};
        }""",
            element,
        )
        # This transform makes the group a containing block for fixed children;
        # popovers are teleported outside it, so their placement is unaffected.
        original_style = element.evaluate("el => el.style.transform")
        aligned = element.evaluate(
            """(el, clip) => {
                // Floor keeps the capture origin fixed across a half-pixel boundary.
                const x = Math.floor(clip.x), y = Math.floor(clip.y);
                const shift = `translate(${x - clip.x}px, ${y - clip.y}px)`;
                el.style.transform = `${shift} ${el.style.transform}`;
                return {x, y, width: Math.ceil(clip.width), height: Math.ceil(clip.height)};
            }""",
            clip,
        )
        # Text is antialiased per compositor layer. A 2D transform only allows a
        # layer, so Chromium could merge the panel into the page and switch its
        # text to greyscale depending on the group's position; a 3D one forces it.
        # Phone panels lie too deep in the page: Chromium resamples such a layer a
        # fraction of a pixel off at some positions, so they stay in the page.
        panel_transform = element.evaluate("el => el.closest('.panel').style.transform")
        if not touch:
            element.evaluate(
                "el => el.closest('.panel').style.transform += ' translate3d(0px, 0px, 0px)'"
            )
        root.evaluate("(el, value) => el.style.setProperty('--md-target-row', value)", row_height)
        try:
            if verify:
                verify()
            image = cdp.send(
                "Page.captureScreenshot",
                {
                    "format": "png",
                    # Beyond-viewport capture resets touch emulation and drops hover.
                    "captureBeyondViewport": not preserve_hover,
                    "clip": {**aligned, "scale": 1},
                },
            )
        finally:
            # Chromium resets coarse-pointer emulation after a beyond-viewport
            # screenshot; Playwright's own screenshot path restores it too.
            try:
                if touch:
                    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
            finally:
                root.evaluate(
                    "(el, value) => el.style.setProperty('--md-target-row', value)", row_override
                )
                element.evaluate(
                    "(el, value) => el.closest('.panel').style.transform = value",
                    panel_transform,
                )
                element.evaluate(
                    "(el, value) => el.style.transform = value",
                    original_style,
                )
        if verify and not preserve_hover:
            verify()
        after = page.evaluate(
            """el => {
            const rect = el.getBoundingClientRect();
            return {x: rect.left + scrollX, y: rect.top + scrollY,
                width: rect.width, height: rect.height};
        }""",
            element,
        )
        if all(abs(clip[key] - after[key]) < 1 for key in clip):
            break
    else:
        pytest.fail(f"Gallery geometry did not settle for {group_title}: {clip} -> {after}")
    return base64.b64decode(image["data"])


def capture_expanded_details(page: Page, group: Locator, cdp: CDPSession) -> bytes:
    disclosure = group.get_by_role("button", name=re.compile(r"^Details"))
    expect(disclosure).to_have_attribute("aria-expanded", "false")
    disclosure.click()
    try:
        expect(disclosure).to_have_attribute("aria-expanded", "true")
        return capture_group(page, group, cdp)
    finally:
        # The expanded sample changes the document position of later groups.
        disclosure.click()
        expect(disclosure).to_have_attribute("aria-expanded", "false")


def capture_scrollbar(page: Page, group: Locator, sample: Locator) -> bytes:
    from PIL import Image

    assert sample.evaluate(
        "el => el.scrollHeight > el.clientHeight && el.offsetWidth - el.clientWidth === 8"
    ), "The snapshot must show a visible, thin scrollbar"
    group.scroll_into_view_if_needed()
    page.mouse.move(0, 0)
    for _attempt in range(5):
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(resolve)))""")
        image = group.screenshot(animations="disabled")
        with Image.open(BytesIO(image)) as captured:
            # Skip the heading; the track and thumb paint different pixels
            # down the middle of the eight-pixel scrollbar.
            strip = captured.convert("RGB").crop(
                (captured.width - 4, captured.height // 3, captured.width - 3, captured.height)
            )
            if len(strip.getcolors() or []) >= 2:
                return image
    pytest.fail("The scrollbar must be painted")


@pytest.fixture(scope="module")
def browser(launch_browser: Callable[..., Browser]) -> Iterator[Browser]:
    # Playwright's shared session browser may already have hidden scrollbars.
    with launch_browser(ignore_default_args=["--hide-scrollbars"]) as visible_scrollbars:
        yield visible_scrollbars


@pytest.fixture
def page(page: Page) -> Page:
    # Keep the existing capture geometry except in the actual scrollbar sample.
    page.add_init_script("""(() => {
        const sheet = new CSSStyleSheet();
        sheet.replaceSync(`
            *:not([data-capture-scrollbar]) { scrollbar-width: none !important; }
            *:not([data-capture-scrollbar])::-webkit-scrollbar { display: none !important; }
            [data-group="scrollbars"]:not(:has([data-capture-scrollbar])) { display: none; }
        `);
        document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
        // Before the app's own listeners, since the window calls them in this order.
        for (const type of ['resize', 'scroll'])
            window.addEventListener(type, event => {
                if (window.__hideViewportChanges) event.stopImmediatePropagation();
            }, true);
    })();""")
    return page


@pytest.fixture
def browser_context_args(browser_context_args: dict[str, object], width: int) -> dict[str, object]:
    return {
        **browser_context_args,
        "device_scale_factor": 1,
        "locale": "en-US",
        # The host history charts label their axes with local hours.
        "timezone_id": "UTC",
        "has_touch": width == 390,
        "is_mobile": width == 390,
    }


# Every profile x theme at desktop and phone width.
_GALLERY_CASES = [
    pytest.param(width, theme, profile, palette, id=f"{palette}-{profile}-{theme}-{device}")
    for palette in ("JailBee",)
    for profile in ("normal", "e-ink")
    for theme in ("Light", "Dark", "E-ink")
    for width, device in ((390, "phone"), (1280, "desktop"))
]


@_LONG_CAPTURE
@pytest.mark.parametrize(("width", "theme", "profile", "palette"), _GALLERY_CASES)
def test_gallery_snapshot(
    logged_in: Page,
    gallery_cdp: CDPSession,
    width: int,
    theme: str,
    profile: str,
    palette: str,
    output_path: str,
    pytestconfig: pytest.Config,
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
        timeout=scaled(60_000)
    )
    page.evaluate("document.fonts.ready")
    # Token labels use the platform monospace stack. Pin its Linux face so CI
    # and the container measure the same labels (the UI samples still use Inter).
    page.locator("html").evaluate(
        "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
    )
    panel = page.get_by_role(
        "region", name=f"{palette} palette, {theme} theme, {profile} profile", exact=True
    )
    # One reference per gallery group, so a single recoloured chip or icon is
    # a large share of its image and a design change rewrites only its group.
    groups = panel.locator(".group")
    titles = groups.locator(".group-title").all_inner_texts()
    assert len(titles) >= 10 and len(set(titles)) == len(titles), titles
    if pytestconfig.getoption("--list-gallery-groups"):
        slugs = [re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") for title in titles]
        # Additional interaction states are selectable independently of their group.
        extras = [
            "host-memory-popover",
            "host-swap-popover",
            "host-pool-popover",
            "host-root-popover",
            "reader-card-menu-minimized",
            "reader-card-menu-expanded",
            "repository-menus",
            "recent-sessions",
        ]
        print(f"GALLERY_GROUPS={','.join([*slugs, *extras])}")
        return
    raw_groups = pytestconfig.getoption("--gallery-groups")
    selected = (
        None
        if raw_groups is None
        else {
            re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            for name in raw_groups.split(",")
            if name.strip()
        }
    )
    if selected is None or "title-bar" in selected:
        title_bar = panel.locator('[data-group="title-bar"]')
        expect(title_bar.locator(".title-bar")).to_have_count(2)
        expect(
            title_bar.get_by_role("button", name="Container actions", exact=True)
        ).to_be_disabled()
    if selected is None or "notification-rows" in selected:
        notification_rows = panel.locator('[data-group="notification-rows"]')
        expect(notification_rows.get_by_text("Build finished", exact=True)).to_be_visible()
        expect(notification_rows.get_by_text("git pull child-1", exact=True)).to_be_visible()
    if selected is None or "mermaid-diagrams" in selected:
        diagram = panel.locator('[data-group="mermaid-diagrams"] pre[data-mermaid]')
        page.wait_for_function(
            """el => {
                const code = el.querySelector('code');
                const image = el.querySelector('img[data-mermaid-image]');
                return code && code.hidden && image && image.complete && image.naturalWidth > 0;
            }""",
            arg=diagram.element_handle(),
        )
    # A group of fractional height moves every later group off the pixel grid,
    # and its rounded borders then antialias differently in every later group
    # (e.g. a viewport-relative max-height: 45dvh of 844 px is 379.8 px).
    fractional = groups.evaluate_all(
        """els => els.map(el => [el.querySelector('.group-title').textContent,
            el.getBoundingClientRect().height]).filter(([, height]) => height % 1)"""
    )
    assert not fractional, fractional
    references = Path(__file__).parent / "snapshots"
    stem = f"{width}-{palette.lower()}-{theme.lower()}-{profile}"
    update = bool(pytestconfig.getoption("--update-gallery-snapshots"))
    failures: list[str] = []
    expected: set[Path] = set()
    prepare: Callable[[], None] | None
    verify: Callable[[], None] | None
    captures = [
        (index, title, re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"))
        for index, title in enumerate(titles)
    ]
    host_index = titles.index("Host popover")
    captures.insert(host_index + 1, (host_index, "Host popover", "host-memory-popover"))
    captures.insert(host_index + 2, (host_index, "Host popover", "host-swap-popover"))
    captures.insert(host_index + 3, (host_index, "Host popover", "host-pool-popover"))
    captures.insert(host_index + 4, (host_index, "Host popover", "host-root-popover"))
    for index, title, slug in captures:
        if selected is not None and slug not in selected:
            continue
        reference = references / f"{stem}-{slug}.png"
        expected.add(reference)
        if title == "Answer discard confirmation":
            groups.nth(index).get_by_role("button", name="Discard answers", exact=True).click()
        if title == "Answer preview open":
            preview = groups.nth(index).get_by_role("button", name="Preview message")
            preview.click()
            expect(preview).to_have_attribute("aria-pressed", "true")
            expect(
                groups.nth(index).get_by_role("region", name="Outgoing message preview")
            ).to_be_visible()
        group = groups.nth(index)
        prepare = verify = None
        if title == "Card part hover":
            target = group.get_by_role("button", name=PART)

            def verify_hover(target: Locator = target) -> None:
                expect(page.get_by_role("tooltip")).to_contain_text("Open mount shortcuts")
                assert target.evaluate("el => el.matches(':hover')")
                # Touch keeps :hover on the last tapped cell, so there it draws nothing.
                if width == 390:
                    expect(target).to_have_css("outline-style", "none")
                else:
                    expect(target).to_have_css("outline-width", "1px")

            prepare, verify = target.hover, verify_hover
        if title == "Host popover":
            image = capture_host_popover(
                page,
                group,
                gallery_cdp,
                memory=slug == "host-memory-popover",
                swap=slug == "host-swap-popover",
                disk="pool"
                if slug == "host-pool-popover"
                else "root"
                if slug == "host-root-popover"
                else None,
            )
        elif title == "Scrollbars":
            # Render only the scrollbar being captured. Other live scrollbar
            # layers change Chromium's text rasterization in unrelated groups.
            sample = group.get_by_label("Scrollable sample")
            sample.evaluate("el => el.setAttribute('data-capture-scrollbar', '')")
            try:
                image = capture_scrollbar(page, group, sample)
            finally:
                sample.evaluate("el => el.removeAttribute('data-capture-scrollbar')")
        else:
            image = capture_group(
                page,
                group,
                gallery_cdp,
                prepare=prepare,
                verify=verify,
                preserve_hover=title == "Card part hover",
            )
        try:
            assert_image_matches(
                image,
                reference=reference,
                output=Path(output_path) / slug,
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        if title == "Container details":
            reference = references / f"{stem}-container-details-expanded.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_expanded_details(page, group, gallery_cdp),
                    reference=reference,
                    output=Path(output_path) / "container-details-expanded",
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
    if selected is None or "outbox" in selected:
        for state in ("pending", "sent", "preview", "planning", "confirm"):
            panel.get_by_role("button", name=f"Open Outbox {state}", exact=True).click()
            overlay = page.get_by_role("dialog")
            expect(overlay).to_be_visible()
            if state == "sent":
                expect(overlay.get_by_role("link", name="Review on PR #42 ↗")).to_be_visible()
                expect(overlay.locator('[data-published="true"]')).to_have_count(1)
            reference = references / f"{stem}-open-outbox-{state}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, overlay),
                    reference=reference,
                    output=Path(output_path) / f"open-outbox-{state}",
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            overlay.get_by_role("button", name="Close Outbox", exact=True).click()
            expect(overlay).not_to_be_visible()
    for group_name, trigger_name, menu_name, slug in (
        (
            "title-bar",
            "Container actions for dev-plan-2",
            "Actions for dev-plan-2",
            "open-title-bar-container-actions",
        ),
        ("table-headers", "MEM column menu", "MEM column menu", "open-table-hidden-columns"),
    ):
        if selected is not None and group_name not in selected:
            continue
        group = panel.locator(f'[data-group="{group_name}"]')
        sample_trigger = group.get_by_role("button", name=trigger_name, exact=True)
        sample_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
        sample_trigger.click()
        menu = page.get_by_role("menu", name=menu_name, exact=True)
        if group_name == "table-headers":
            menu.get_by_role("menuitem", name="Add column right", exact=True).click()
            expect(menu.get_by_role("menuitem", name="MOUNT", exact=True)).to_be_visible()
        expect(menu).to_be_visible()
        sample = (
            menu.locator("[data-submenu-level]").last if group_name == "table-headers" else menu
        )
        reference = references / f"{stem}-{slug}.png"
        expected.add(reference)
        try:
            assert_image_matches(
                capture_overlay(page, sample),
                reference=reference,
                output=Path(output_path) / slug,
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        dismiss_captured_popup(page, menu)

    if selected is None or "breadcrumb-popups" in selected:
        page.set_viewport_size({"width": width, "height": 844})
        breadcrumb_group = groups.nth(titles.index("Breadcrumb popups"))
        for name, section_heading in (
            ("Orchestrator", "Child containers"),
            ("Child", "Orchestrator"),
        ):
            label = f"{name} breadcrumb"
            family_trigger = breadcrumb_group.get_by_role("button", name=label, exact=True)
            family_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
            press(family_trigger)
            overlay = page.get_by_role("dialog", name=label, exact=True)
            expect(overlay.get_by_role("heading", name=section_heading, exact=True)).to_be_visible()
            slug = f"open-breadcrumb-{name.lower()}"
            reference = references / f"{stem}-{slug}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, overlay),
                    reference=reference,
                    output=Path(output_path) / slug,
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            card = overlay.locator("[data-container]").first
            press(card.get_by_role("button").first)
            submenu = overlay.locator("[data-submenu-level]").last
            expect(submenu.locator(".ui-menu-card-header [data-card-name]")).to_be_visible()
            slug = f"open-breadcrumb-{name.lower()}-card-menu"
            reference = references / f"{stem}-{slug}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, submenu),
                    reference=reference,
                    output=Path(output_path) / slug,
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            dismiss_captured_popup(page, overlay)

    if selected is None or "recent-sessions" in selected:
        page.set_viewport_size({"width": width, "height": 844})
        breadcrumb_group = groups.nth(titles.index("Breadcrumb popups"))
        session_trigger = breadcrumb_group.get_by_role(
            "button", name="Session breadcrumb", exact=True
        )
        session_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
        session_trigger.click()
        overlay = page.get_by_role("dialog", name="Session breadcrumb", exact=True)
        overlay.get_by_role("button", name="Recent sessions", exact=True).click()
        submenu = overlay.locator("[data-submenu-level]").last
        # Four sessions, and the Back row where the menu is drawn in place.
        expect(submenu.get_by_role("button")).to_have_count(4 if width == 1280 else 5)
        for state, count in (("waiting for you", 1), ("working", 2), ("idle", 1)):
            expect(submenu.get_by_role("img", name=state, exact=True)).to_have_count(count)
        # In-place capture includes the popover chrome and Back row.
        sample = submenu if width == 1280 else overlay
        slug = "open-breadcrumb-recent-sessions"
        reference = references / f"{stem}-{slug}.png"
        expected.add(reference)
        try:
            assert_image_matches(
                capture_overlay(page, sample),
                reference=reference,
                output=Path(output_path) / slug,
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        dismiss_captured_popup(page, overlay)

    if selected is None or "repository-menus" in selected:
        page.set_viewport_size({"width": width, "height": 844})
        breadcrumb_group = groups.nth(titles.index("Breadcrumb popups"))
        logo_trigger = breadcrumb_group.get_by_role("button", name="Logo breadcrumb", exact=True)
        logo_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
        logo_trigger.click()
        logo_popup = page.get_by_role("dialog", name="Logo breadcrumb", exact=True)
        expect(logo_popup).to_be_visible()
        reference = references / f"{stem}-open-breadcrumb-logo.png"
        expected.add(reference)
        try:
            assert_image_matches(
                capture_overlay(page, logo_popup),
                reference=reference,
                output=Path(output_path) / "open-breadcrumb-logo",
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        repo = logo_popup.get_by_role("button", name="sample", exact=True)
        repo.click()
        expect(logo_popup.locator("[data-container]").first).to_be_visible()
        flyout = logo_popup.get_by_role("group", name="sample", exact=True)
        submenu = flyout if width == 1280 else logo_popup
        expect(submenu).to_be_visible()
        reference = references / f"{stem}-open-breadcrumb-repository-submenu.png"
        expected.add(reference)
        try:
            assert_image_matches(
                capture_overlay(page, submenu),
                reference=reference,
                output=Path(output_path) / "open-breadcrumb-repository-submenu",
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        dismiss_captured_popup(page, logo_popup)
        if selected is not None and "overlays" not in selected:
            repo_trigger = breadcrumb_group.get_by_role(
                "button", name="Repository breadcrumb", exact=True
            )
            repo_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
            repo_trigger.click()
            repo_popup = page.get_by_role("dialog", name="Repository breadcrumb", exact=True)
            expect(repo_popup).to_be_visible()
            reference = references / f"{stem}-open-breadcrumb-repository.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, repo_popup),
                    reference=reference,
                    output=Path(output_path) / "open-breadcrumb-repository",
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            dismiss_captured_popup(page, repo_popup)

    progress_variants: tuple[str, ...] = (
        "pending",
        "running",
        "succeeded",
        "failed",
        "asking",
        "bulk",
    )
    if selected is not None and "command-progress" not in selected:
        progress_variants = tuple(
            variant for variant in progress_variants if f"command-progress-{variant}" in selected
        )
    if progress_variants:
        page.set_viewport_size({"width": width, "height": 844})
        progress = panel.locator('[data-group="command-progress"]')
        for variant in progress_variants:
            progress.get_by_role("button", name=variant.capitalize(), exact=True).click()
            dialog = page.get_by_role("dialog")
            button = {"succeeded": "Close", "failed": "Close", "asking": "Cancel"}.get(
                variant, "Continue in background"
            )
            expect(dialog.get_by_role("button", name=button, exact=True)).to_be_visible()
            slug = f"open-command-progress-{variant}"
            reference = references / f"{stem}-{slug}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, dialog),
                    reference=reference,
                    output=Path(output_path) / slug,
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            dialog.get_by_role(
                "button", name=re.compile(r"^(Close action output|Later question)$")
            ).click()
            expect(dialog).not_to_be_visible()

    if selected is None or "command-question" in selected:
        panel.get_by_role("button", name="Open command question", exact=True).click()
        question = page.get_by_role("dialog", name="Command question", exact=True)
        for size in ("normal", "maximized") if width == 1280 else ("normal",):
            if size == "maximized":
                question.get_by_role("button", name="Maximize dialog", exact=True).click()
            expect(question).to_have_attribute("data-size", size)
            name = "open-command-question" + ("-maximized" if size == "maximized" else "")
            reference = references / f"{stem}-{name}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, question),
                    reference=reference,
                    output=Path(output_path) / name,
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
        question.get_by_role("button", name="Later question", exact=True).click()
        expect(question).not_to_be_visible()

    if selected is None or "overlays" in selected:
        page.set_viewport_size({"width": width, "height": 844})
        # Open real portalled primitives rather than imitating them in gallery markup.
        overlays: list[tuple[str, str, Literal["dialog", "menu", "listbox"]]] = [
            ("dialog", "Open centred dialog", "dialog"),
            ("reader-shortcuts", "Keyboard shortcuts", "dialog"),
            ("drawer", "Open drawer", "dialog"),
            ("preferences", "Open preferences", "dialog"),
            ("session-chooser", "Open session chooser", "dialog"),
            ("incomplete-session-chooser", "Open incomplete session chooser", "dialog"),
            ("breadcrumb-repository", "Repository breadcrumb", "dialog"),
            ("breadcrumb-container", "Container breadcrumb", "dialog"),
            ("menu", "Container actions", "menu"),
            ("select", "Theme", "listbox"),
        ]
        for name, trigger, role in overlays:
            samples = gallery_group(panel, "Overlays") if name == "menu" else panel
            control = samples.get_by_role(
                "combobox" if name == "select" else "button", name=trigger, exact=True
            )
            trigger_box = None
            trigger_element = None
            if name in {
                "preferences",
                "session-chooser",
                "incomplete-session-chooser",
            } or name.startswith("breadcrumb-"):
                control.evaluate("el => el.scrollIntoView({block: 'start'})")
                trigger_box = control.bounding_box()
                trigger_element = control.element_handle()
            if name == "select":
                page.keyboard.press("Tab")
            control.click()
            overlay = (
                page.get_by_role(role, name="Container actions", exact=True)
                if name == "menu"
                else page.get_by_role(role)
            )
            expect(overlay).to_be_visible()
            if name in {
                "preferences",
                "session-chooser",
                "incomplete-session-chooser",
            } or name.startswith("breadcrumb-"):
                assert trigger_box is not None
                assert trigger_element is not None
                overlay.evaluate(
                    """(el, trigger) => new Promise((resolve, reject) => {
                        const deadline = performance.now() + 5000;
                        function check() {
                            const box = el.getBoundingClientRect();
                            const anchor = trigger.getBoundingClientRect();
                            const gap = box.top - anchor.bottom;
                            if (gap >= 0 && gap <= 8 && box.left >= 0 && box.right <= innerWidth)
                                resolve();
                            else if (performance.now() >= deadline) {
                                const visual = window.visualViewport && {
                                    x: visualViewport.offsetLeft, y: visualViewport.offsetTop,
                                    width: visualViewport.width, height: visualViewport.height,
                                    scale: visualViewport.scale,
                                };
                                reject(new Error(`Popover placement did not settle: gap=${gap}, `
                                    + `overlay=${JSON.stringify(box.toJSON())}, `
                                    + `anchor=${JSON.stringify(anchor.toJSON())}, `
                                    + `scroll=${scrollX},${scrollY}, `
                                    + `viewport=${innerWidth}x${innerHeight}, `
                                    + `visual=${JSON.stringify(visual)}`));
                            } else requestAnimationFrame(check);
                        }
                        check();
                    })""",
                    trigger_element,
                )
            elif role == "dialog":
                box = overlay.bounding_box()
                assert box is not None
                if width == 390:
                    assert abs(box["y"] + box["height"] - 844) < 2
                    assert abs(box["width"] - width) < 2
                elif name == "drawer":
                    assert abs(box["x"] + box["width"] - width) < 2
                    assert abs(box["height"] - 844) < 2
                else:
                    assert abs(box["x"] + box["width"] / 2 - width / 2) < 2
                    assert abs(box["y"] + box["height"] / 2 - 844 / 2) < 2
            reference = references / f"{stem}-open-{name}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, overlay),
                    reference=reference,
                    output=Path(output_path) / f"open-{name}",
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            if name == "menu":
                # The menu primitive's nested submenu (More, then Snapshots) with a danger row.
                page.get_by_role("menuitem", name="More", exact=True).click()
                page.get_by_role("menuitem", name="Snapshots", exact=True).click()
                submenu = page.get_by_role(
                    "menu", name="Snapshots" if width == 1280 else "Container actions", exact=True
                )
                expect(
                    submenu.get_by_role("menuitem", name="Restore snapshot…", exact=True)
                ).to_be_visible()
                reference = references / f"{stem}-open-submenu.png"
                expected.add(reference)
                try:
                    assert_image_matches(
                        capture_overlay(page, submenu),
                        reference=reference,
                        output=Path(output_path) / "open-submenu",
                        update=update,
                    )
                except AssertionError as error:
                    failures.append(str(error))
            if name in ("dialog", "reader-shortcuts", "drawer"):
                overlay.get_by_role("button", name="Close dialog", exact=True).click()
                expect(overlay).not_to_be_visible()
            else:
                dismiss_captured_popup(page, overlay)
        # Only the standalone metric sample opens its popover on keyboard focus.
        figure = gallery_group(panel, "Metric popover").locator("[data-metric-trigger]")
        figure.evaluate("el => el.scrollIntoView({block: 'center'})")
        figure.focus()
        popover = page.locator("[data-metric-popover]")
        expect(popover).to_be_visible()
        reference = references / f"{stem}-open-metric-popover.png"
        expected.add(reference)
        try:
            assert_image_matches(
                capture_overlay(page, popover),
                reference=reference,
                output=Path(output_path) / "open-metric-popover",
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
        figure.evaluate("el => el.blur()")
        expect(popover).to_have_count(0)
        for placement in ("drawer", "sheet"):
            panel.get_by_role("button", name=f"Open resizable {placement}", exact=True).click()
            for size in ("normal", "maximized", "minimized"):
                overlay = page.get_by_role("dialog", name=f"Resizable {placement}", exact=True)
                expect(overlay).to_be_visible()
                expect(overlay).to_have_attribute("data-size", size)
                name = f"{placement}-{size}"
                reference = references / f"{stem}-open-{name}.png"
                expected.add(reference)
                try:
                    assert_image_matches(
                        capture_overlay(page, overlay),
                        reference=reference,
                        output=Path(output_path) / f"open-{name}",
                        update=update,
                    )
                except AssertionError as error:
                    failures.append(str(error))
                if size != "minimized":
                    overlay.get_by_role(
                        "button",
                        name="Maximize dialog" if size == "normal" else "Minimize dialog",
                        exact=True,
                    ).click()
            overlay.get_by_role("button", name="Close dialog", exact=True).click()
            expect(overlay).not_to_be_visible()
    if (selected is None or "overlays" in selected) and (
        selected is None
        or selected & {"reader", "reader-card-menu-minimized", "reader-card-menu-expanded"}
    ):
        # Reset portal accessibility bookkeeping before the reader menu samples.
        page.reload()
        expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
            timeout=scaled(60_000)
        )
        page.evaluate("document.fonts.ready")
        page.locator("html").evaluate(
            "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
        )
    if selected is None or selected & {
        "reader",
        "reader-card-menu-minimized",
        "reader-card-menu-expanded",
    }:
        reader = gallery_group(panel, "Reader")
        for minimized, label in ((False, "Minimize card"), (True, "Expand card")):
            slug = "reader-card-menu-minimized" if minimized else "reader-card-menu-expanded"
            if selected is not None and "reader" not in selected and slug not in selected:
                continue
            card = reader.locator("[data-session-container-card]").nth(int(minimized))
            card_trigger = card.locator("[data-row-menu]")
            card_trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
            card_trigger.click()
            menu = page.get_by_role("menu", name="Actions for dev-plan-2", exact=True)
            expect(menu.get_by_role("menuitem", name=label, exact=True)).to_be_visible()
            reference = references / f"{stem}-{slug}.png"
            expected.add(reference)
            try:
                assert_image_matches(
                    capture_overlay(page, menu),
                    reference=reference,
                    output=Path(output_path) / slug,
                    update=update,
                )
            except AssertionError as error:
                failures.append(str(error))
            dismiss_captured_popup(page, menu)
    export = os.environ.get("JAILBEE_GALLERY_EXPECTED")
    if export:
        Path(export).write_text(
            json.dumps(
                {
                    "stem": stem,
                    "width": width,
                    "theme": theme.lower(),
                    "profile": profile,
                    "expected": sorted(path.name for path in expected),
                }
            )
        )
    # Palette-qualified references replace the old single-palette filenames.
    legacy = set(references.glob(f"{width}-{theme.lower()}-{profile}-*.png"))
    # The Blue palette is gone: its references are dead weight.
    legacy |= set(references.glob(f"{width}-blue-{theme.lower()}-{profile}-*.png"))
    # A reference of a removed or renamed group is dead weight in the repo.
    for orphan in sorted(
        ((set(references.glob(f"{stem}-*.png")) - expected) | legacy) if selected is None else set()
    ):
        if update:
            orphan.unlink()
        else:
            failures.append(f"No gallery group for reference {orphan.name}; delete it.")
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("width", [390])
def test_host_capture_is_independent_of_details_capture_order(
    logged_in: Page, gallery_cdp: CDPSession, tmp_path: Path
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.evaluate("document.fonts.ready")
    page.locator("html").evaluate(
        "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
    )
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    host = panel.locator('[data-group="host-popover"]')
    details = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Container details", exact=True)
    )
    reference = tmp_path / "host-before-details.png"
    reference.write_bytes(capture_host_popover(page, host, gallery_cdp, memory=False))
    capture_group(page, details, gallery_cdp)
    disclosure = details.get_by_role("button", name=re.compile(r"^Details"))
    disclosure.click()
    expect(disclosure).to_have_attribute("aria-expanded", "true")
    capture_group(page, details, gallery_cdp)
    assert_image_matches(
        capture_host_popover(page, host, gallery_cdp, memory=False),
        reference=reference,
        output=tmp_path / "host-order",
    )


@pytest.mark.parametrize("width", [1280])
@pytest.mark.parametrize("earlier_sample", ["host-popover", "container-details"])
def test_earlier_capture_does_not_change_overlay_samples(
    logged_in: Page, gallery_cdp: CDPSession, tmp_path: Path, earlier_sample: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, Dark theme, normal profile", exact=True
    )
    overlays = gallery_group(panel, "Overlays")
    reference = tmp_path / "overlays-before-earlier-capture.png"
    reference.write_bytes(capture_group(page, overlays, gallery_cdp))
    if earlier_sample == "host-popover":
        host = gallery_group(panel, "Host popover")
        capture_host_popover(page, host, gallery_cdp, memory=False)
    else:
        details = gallery_group(panel, "Container details")
        capture_expanded_details(page, details, gallery_cdp)
    assert_image_matches(
        capture_group(page, overlays, gallery_cdp),
        reference=reference,
        output=tmp_path / "overlays-after-earlier-capture",
    )


@pytest.mark.parametrize("width", [390, 1280])
def test_group_capture_preserves_pointer_emulation(
    logged_in: Page, gallery_cdp: CDPSession, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Notification rows", exact=True)
    )
    pointer = "() => [matchMedia('(pointer: coarse)').matches, navigator.maxTouchPoints]"
    expected = [width == 390, int(width == 390)]
    assert page.evaluate(pointer) == expected
    root = page.locator("html")
    row_override = root.evaluate("el => el.style.getPropertyValue('--md-target-row')")
    for _ in range(2):
        capture_group(page, group, gallery_cdp)
        assert page.evaluate(pointer) == expected
        assert root.evaluate("el => el.style.getPropertyValue('--md-target-row')") == row_override


@pytest.mark.parametrize("width", [390])
def test_group_capture_keeps_visible_touch_row_geometry(
    logged_in: Page, gallery_cdp: CDPSession, tmp_path: Path
) -> None:
    from PIL import Image

    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    panel.evaluate("el => el.style.transform = 'translate(0px, 0px)'")
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Notification rows", exact=True)
    )
    group.evaluate("el => el.scrollIntoView({block: 'start'})")
    group.evaluate("""el => {
        const box = el.getBoundingClientRect();
        el.style.translate = `${Math.floor(box.x) - box.x}px ${Math.floor(box.y) - box.y}px`;
    }""")
    expect(group).to_be_in_viewport(ratio=1)
    box = group.bounding_box()
    assert box is not None
    # The independent viewport screenshot never enters Chromium's beyond-viewport
    # capture path, so it retains the real phone row heights in its pixels.
    with Image.open(BytesIO(page.screenshot(full_page=False, scale="css"))) as viewport:
        x, y = round(box["x"]), round(box["y"])
        reference = tmp_path / "visible-touch-rows.png"
        viewport.crop((x, y, x + round(box["width"]), y + round(box["height"]))).save(reference)
    assert_image_matches(
        capture_group(page, group, gallery_cdp),
        reference=reference,
        output=tmp_path / "touch-rows",
    )


@pytest.mark.parametrize("width", [1280])
def test_group_capture_is_stable_with_an_identity_transformed_panel(
    logged_in: Page, gallery_cdp: CDPSession
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
        timeout=scaled(60_000)
    )
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Toasts", exact=True)
    )
    original = panel.evaluate("el => el.style.transform")
    try:
        baseline = capture_group(page, group, gallery_cdp)
        assert panel.evaluate("el => el.style.transform") == original
        panel.evaluate("el => el.style.transform = 'translate(0px, 0px)'")
        assert capture_group(page, group, gallery_cdp) == baseline
        assert panel.evaluate("el => el.style.transform") == "translate(0px, 0px)"
    finally:
        panel.evaluate("(el, value) => el.style.transform = value", original)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("theme", ["Light", "Dark", "E-ink"])
def test_group_capture_is_stable_at_fractional_document_offsets(
    logged_in: Page, gallery_cdp: CDPSession, theme: str, width: int
) -> None:
    from io import BytesIO

    from PIL import Image

    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
        timeout=scaled(60_000)
    )
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, normal profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Answer open", exact=True)
    )
    original = group.evaluate("el => el.style.translate")
    # Exercise both sides of the half-pixel boundary even if earlier gallery
    # content changes the group's natural document offset.
    y = group.evaluate("el => el.getBoundingClientRect().top + scrollY")
    baseline = -(y % 1)
    captures = []
    try:
        for offset in (0, 0.25, 0.5, 0.75):
            group.evaluate(
                "(el, offset) => el.style.translate = `0 ${offset}px`", baseline + offset
            )
            captures.append(capture_group(page, group, gallery_cdp))
        assert all(image == captures[0] for image in captures[1:])
        with Image.open(BytesIO(captures[0])) as image:
            box = group.bounding_box()
            assert box is not None
            assert image.width >= box["width"] and image.height >= box["height"]
    finally:
        group.evaluate(
            "(el, value) => el.style.translate = value",
            original,
        )


@_LONG_CAPTURE
@pytest.mark.parametrize("width", [390, 1280])
def test_overlay_capture_matches_visible_portal_after_long_gallery_scroll(
    logged_in: Page, gallery_cdp: CDPSession, width: int
) -> None:
    from PIL import Image

    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
        timeout=scaled(60_000)
    )
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, e-ink profile", exact=True
    )
    for group in panel.locator(".group:visible").all():
        capture_group(page, group, gallery_cdp)
    trigger = panel.get_by_role("button", name="Open centred dialog", exact=True)
    trigger.scroll_into_view_if_needed()
    assert page.evaluate("scrollY") > 844
    trigger.click()
    overlay = page.get_by_role("dialog", name="Destroy dev-plan?", exact=True)
    expect(overlay).to_be_visible()
    captured = capture_overlay(page, overlay)
    box = overlay.bounding_box()
    assert box is not None
    # Independently capture the visible viewport, not a document-space clip.
    # Avoid Playwright's screenshot preparation: it can reset phone geometry
    # after the beyond-viewport captures above (the separate anchor test guards it).
    gallery = page.locator(".gallery")
    opacity = gallery.evaluate("el => el.style.opacity")
    try:
        gallery.evaluate("el => el.style.opacity = '0'")
        screenshot = base64.b64decode(
            gallery_cdp.send(
                "Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False}
            )["data"]
        )
    finally:
        gallery.evaluate("(el, value) => el.style.opacity = value", opacity)
    assert overlay.bounding_box() == box
    with Image.open(BytesIO(screenshot)) as viewport:
        x, y = round(box["x"]), round(box["y"])
        expected = viewport.crop((x, y, x + round(box["width"]), y + round(box["height"])))
        with Image.open(BytesIO(captured)) as actual:
            assert actual.size == expected.size
            assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("width", [390])
def test_group_capture_excludes_unrelated_mount_tooltip(
    logged_in: Page, gallery_cdp: CDPSession, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, e-ink profile", exact=True
    )
    target = gallery_group(panel, "Card part hover").get_by_role("button", name=PART)
    target.hover()
    target_element = target.element_handle()
    assert target_element is not None
    group = gallery_group(panel, "Screen lock settings")
    clean = capture_group(page, group, gallery_cdp)
    target_element.dispatch_event("pointerenter", {"pointerType": "mouse"})
    expect(page.get_by_role("tooltip").filter(has_text="Open mount shortcuts")).to_be_visible()
    contaminated = capture_group(page, group, gallery_cdp)
    from PIL import Image

    with Image.open(BytesIO(clean)) as expected, Image.open(BytesIO(contaminated)) as actual:
        assert actual.size == expected.size
        assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("width", [390])
def test_overlay_capture_excludes_unrelated_mount_tooltip(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    # Endless animations would keep the main thread as busy as the diagrams do.
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    wait_for_idle_gallery(page)
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    target = gallery_group(panel, "Card part hover").get_by_role("button", name=PART)
    target.hover()
    target_element = target.element_handle()
    assert target_element is not None
    tip = page.get_by_role("tooltip").filter(has_text="Open mount shortcuts")
    expect(tip).to_be_visible()
    trigger = panel.get_by_role("button", name="Open centred dialog", exact=True)
    trigger.focus()
    page.keyboard.press("Enter")
    overlay = page.get_by_role("dialog", name="Destroy dev-plan?", exact=True)
    expect(overlay).to_be_visible()
    # Recreate an unrelated tooltip that survived the earlier pointer interaction.
    target_element.dispatch_event("pointerenter", {"pointerType": "mouse"})
    expect(tip).to_be_visible()
    capture_overlay(page, overlay)
    expect(tip).not_to_be_visible()


@pytest.mark.parametrize("width", [390])
def test_overlay_capture_preserves_phone_anchor_geometry(
    logged_in: Page, gallery_cdp: CDPSession, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    capture_group(page, panel.locator('[data-group="notification-trigger"]'), gallery_cdp)
    trigger = panel.get_by_role("button", name="Logo breadcrumb", exact=True)
    trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
    trigger.click()
    overlay = page.get_by_role("dialog", name="Logo breadcrumb", exact=True)
    expect(overlay).to_be_visible()
    before = overlay.bounding_box()
    scroll = page.evaluate("scrollY")
    root = page.locator("html")
    override = root.evaluate("el => el.style.getPropertyValue('--md-target-row')")
    capture_overlay(page, overlay)
    assert overlay.bounding_box() == before
    assert page.evaluate("scrollY") == scroll
    assert page.evaluate("matchMedia('(pointer: coarse)').matches")
    assert root.evaluate("el => el.style.getPropertyValue('--md-target-row')") == override


@pytest.mark.parametrize("width", [390, 1280])
def test_overlay_capture_excludes_changing_gallery_content(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.evaluate("document.fonts.ready")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    panel.get_by_role("button", name="Open centred dialog", exact=True).click()
    overlay = page.get_by_role("dialog", name="Destroy dev-plan?", exact=True)
    expect(overlay).to_be_visible()
    gallery = page.locator(".gallery")
    original = gallery.evaluate("el => el.style.backgroundColor")
    try:
        gallery.evaluate("el => el.style.backgroundColor = 'rgb(255, 0, 0)'")
        first = capture_overlay(page, overlay)
        gallery.evaluate("el => el.style.backgroundColor = 'rgb(0, 0, 255)'")
        assert capture_overlay(page, overlay) == first
        assert gallery.evaluate("el => getComputedStyle(el).opacity") == "1"
    finally:
        gallery.evaluate("(el, value) => el.style.backgroundColor = value", original)


@pytest.mark.parametrize("width", [1280, 390])
def test_group_capture_clears_the_details_sheet(
    logged_in: Page, gallery_cdp: CDPSession, width: int, output_path: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible(
        timeout=scaled(60_000)
    )
    page.evaluate("document.fonts.ready")
    page.locator("html").evaluate(
        "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
    )
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Container cards", exact=True)
    )
    group.get_by_role("link", name="busy", exact=True).hover()
    page.wait_for_timeout(1000)  # timing-policy: Observe that hover does not open a dialog.
    expect(page.get_by_role("dialog")).to_have_count(0)
    panel.get_by_role("button", name="Open details sheet", exact=True).click()
    expect(page.get_by_role("dialog", name="Container sheet details", exact=True)).to_be_visible()
    assert_image_matches(
        capture_group(page, group, gallery_cdp),
        reference=Path(__file__).parent
        / "snapshots"
        / f"{width}-jailbee-e-ink-normal-container-cards.png",
        output=Path(output_path) / "container-cards",
    )
    expect(page.get_by_role("dialog")).not_to_be_visible()
    expect(page).not_to_have_url(re.compile(r"details="))
