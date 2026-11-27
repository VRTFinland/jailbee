"""Visual regression checks for every gallery group, theme and profile at two widths."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Locator, Page, expect

from tests_e2e.image_snapshots import assert_image_matches


def capture_overlay(page: Page, overlay: Locator) -> bytes:
    """Capture the visible portal without triggering Playwright's element scroll."""
    page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
        requestAnimationFrame(resolve)))""")
    box = overlay.bounding_box()
    assert box is not None
    scroll = page.evaluate("() => ({x: scrollX, y: scrollY})")
    cdp = page.context.new_cdp_session(page)
    try:
        image = cdp.send(
            "Page.captureScreenshot",
            {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {
                    "x": box["x"] + scroll["x"],
                    "y": box["y"] + scroll["y"],
                    "width": box["width"],
                    "height": box["height"],
                    "scale": 1,
                },
            },
        )
        after = overlay.bounding_box()
        assert after is not None and all(
            abs(before - current) < 1
            for before, current in (
                (box["x"], after["x"]),
                (box["y"], after["y"]),
                (box["width"], after["width"]),
                (box["height"], after["height"]),
            )
        )
        return base64.b64decode(image["data"])
    finally:
        cdp.detach()


def capture_group(page: Page, group: Locator) -> bytes:
    """Capture a gallery group after its document geometry settles."""
    # Hover survives scrolling and CDP capture; Escape also dismisses pinned
    # popovers/sheets. Their focus restoration must not leave a ring focused.
    page.mouse.move(0, 0)
    if page.get_by_role("dialog").count():
        page.keyboard.press("Escape")
    page.evaluate("document.activeElement?.blur()")
    expect(page.get_by_role("dialog")).not_to_be_visible()
    group_title = group.locator(".group-title").inner_text()
    # Playwright scrolls an element into view before capture. For a group
    # taller than the viewport, scrolling changes after it computes the clip,
    # so the PNG can contain the following group instead. Pin its top first.
    group.evaluate("el => el.scrollIntoView({block: 'start', inline: 'nearest'})")
    page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
        requestAnimationFrame(resolve)))""")
    box = group.bounding_box()
    assert box is not None and box["y"] >= -1, (group_title, box)
    # Capturing beyond the viewport can change layout (notably auto-grow
    # fields in previously unseen panels). Capture again after each shift;
    # never accept an image whose measured document geometry moved.
    cdp = page.context.new_cdp_session(page)
    for _attempt in range(5):
        group.evaluate("el => el.scrollIntoView({block: 'start', inline: 'nearest'})")
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(resolve)))""")
        clip = page.evaluate(
            """el => {
            const rect = el.getBoundingClientRect();
            return {x: rect.left + scrollX, y: rect.top + scrollY,
                width: rect.width, height: rect.height};
        }""",
            group.element_handle(),
        )
        image = cdp.send(
            "Page.captureScreenshot",
            {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {**clip, "scale": 1},
            },
        )
        after = page.evaluate(
            """el => {
            const rect = el.getBoundingClientRect();
            return {x: rect.left + scrollX, y: rect.top + scrollY,
                width: rect.width, height: rect.height};
        }""",
            group.element_handle(),
        )
        if all(abs(clip[key] - after[key]) < 1 for key in clip):
            break
    else:
        pytest.fail(f"Gallery geometry did not settle for {group_title}: {clip} -> {after}")
    cdp.detach()
    return base64.b64decode(image["data"])


@pytest.fixture
def browser_context_args(browser_context_args: dict[str, object], width: int) -> dict[str, object]:
    return {
        **browser_context_args,
        "device_scale_factor": 1,
        "locale": "en-US",
        "has_touch": width == 390,
        "is_mobile": width == 390,
    }


@pytest.mark.parametrize("width", [390, 1280], ids=["phone", "desktop"])
@pytest.mark.parametrize("theme", ["Light", "Dark", "E-ink"])
@pytest.mark.parametrize("profile", ["normal", "e-ink"])
def test_gallery_snapshot(
    logged_in: Page,
    width: int,
    theme: str,
    profile: str,
    output_path: str,
    pytestconfig: pytest.Config,
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible()
    page.evaluate("document.fonts.ready")
    # Exclude the fixed reading guard, which otherwise obscures a stripe of
    # a tall panel. Use CSSOM properties: a screenshot stylesheet violates CSP.
    page.locator(".bottom-guard").evaluate("el => el.style.visibility = 'hidden'")
    # Token labels use the platform monospace stack. Pin its Linux face so CI
    # and the container measure the same labels (the UI samples still use Inter).
    page.locator("html").evaluate(
        "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
    )
    panel = page.get_by_role("region", name=f"{theme} theme, {profile} profile", exact=True)
    # One reference per gallery group, so a single recoloured chip or icon is
    # a large share of its image and a design change rewrites only its group.
    groups = panel.locator(".group")
    titles = groups.locator(".group-title").all_inner_texts()
    assert len(titles) >= 10 and len(set(titles)) == len(titles), titles
    references = Path(__file__).parent / "snapshots"
    stem = f"{width}-{theme.lower()}-{profile}"
    update = bool(pytestconfig.getoption("--update-gallery-snapshots"))
    failures: list[str] = []
    expected: set[Path] = set()
    for index, title in enumerate(titles):
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        reference = references / f"{stem}-{slug}.png"
        expected.add(reference)
        if title == "Answer summary variants":
            groups.nth(index).get_by_role("button", name="Summary", exact=True).click()
        if title == "Answer discard confirmation":
            groups.nth(index).get_by_role("button", name="Discard answers", exact=True).click()
        image = capture_group(page, groups.nth(index))
        try:
            assert_image_matches(
                image,
                reference=reference,
                output=Path(output_path) / slug,
                update=update,
            )
        except AssertionError as error:
            failures.append(str(error))
    page.set_viewport_size({"width": width, "height": 844})
    # Open real portalled primitives rather than imitating them in gallery markup.
    overlays: list[tuple[str, str, Literal["dialog", "menu", "listbox"]]] = [
        ("dialog", "Open centred dialog", "dialog"),
        ("reader-shortcuts", "Keyboard shortcuts", "dialog"),
        ("drawer", "Open drawer", "dialog"),
        ("preferences", "Open preferences", "dialog"),
        ("menu", "Container actions", "menu"),
        ("select", "Theme", "listbox"),
    ]
    for name, trigger, role in overlays:
        control = panel.get_by_role(
            "combobox" if name == "select" else "button", name=trigger, exact=True
        )
        trigger_box = None
        if name == "preferences":
            control.evaluate("el => el.scrollIntoView({block: 'start'})")
            trigger_box = control.bounding_box()
        control.click()
        overlay = page.get_by_role(role)
        expect(overlay).to_be_visible()
        if name == "preferences":
            box = overlay.bounding_box()
            assert box is not None and trigger_box is not None
            assert 0 <= box["y"] - (trigger_box["y"] + trigger_box["height"]) <= 8
            assert 0 <= box["x"] and box["x"] + box["width"] <= width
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
        page.keyboard.press("Escape")
        expect(overlay).not_to_be_visible()
    # A reference of a removed or renamed group is dead weight in the repo.
    for orphan in sorted(set(references.glob(f"{stem}-*.png")) - expected):
        if update:
            orphan.unlink()
        else:
            failures.append(f"No gallery group for reference {orphan.name}; delete it.")
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize(
    ("width", "interaction"), [(1280, "hover"), (1280, "pin"), (390, "pin")]
)
def test_group_capture_clears_container_details(
    logged_in: Page, width: int, interaction: str, output_path: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce", color_scheme="light")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible()
    page.evaluate("document.fonts.ready")
    page.locator(".bottom-guard").evaluate("el => el.style.visibility = 'hidden'")
    page.locator("html").evaluate(
        "el => el.style.setProperty('--md-font-mono', '\"DejaVu Sans Mono\"')"
    )
    panel = page.get_by_role("region", name="E-ink theme, normal profile", exact=True)
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Container cards", exact=True)
    )
    ring = group.get_by_role("button", name="Show details for busy", exact=True)
    if interaction == "hover":
        ring.hover()
    else:
        ring.click()
    expect(page.get_by_role("dialog", name="busy", exact=True)).to_be_visible()
    assert_image_matches(
        capture_group(page, group),
        reference=Path(__file__).parent / "snapshots" / f"{width}-e-ink-normal-container-cards.png",
        output=Path(output_path) / "container-cards",
    )
    expect(page.get_by_role("dialog")).not_to_be_visible()
    expect(ring).to_have_attribute("aria-expanded", "false")
