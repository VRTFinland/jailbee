"""The design system foundation (#167): the /ui gallery, the bundled font and motion."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Locator, Page, Position, expect

from tests.load_env import scaled
from tests_e2e.flows import open_settings
from tests_e2e.server import E2EServer

PANELS = [
    f"{palette} palette, {theme} theme, {profile} profile"
    for palette in ("JailBee",)
    for theme in ("Light", "Dark", "E-ink")
    for profile in ("normal", "e-ink")
]

_ICON_NOTICE = Path(__file__).parents[1] / "frontend/src/components/ui/material-symbols/NOTICE.md"


def _catalogued_icons() -> list[str]:
    """Every bundled icon's name (in-house glyphs included), from the NOTICE table:
    independent of the registry the gallery renders from."""
    lines = _ICON_NOTICE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Dashboard name |"))
    names = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        names.append(line.split("|")[1].strip())
    return names


_MAX_TRANSITION_MS = """
() => {
    const ms = (v) => Math.max(0, ...v.split(",").map((part) => {
        const s = part.trim()
        return s.endsWith("ms") ? parseFloat(s) : parseFloat(s) * 1000
    }))
    let max = 0
    for (const el of document.querySelectorAll("*")) {
        for (const pseudo of [null, "::before", "::after"]) {
            const style = getComputedStyle(el, pseudo)
            const workingPulse =
                el.matches('.status-chip[data-pulse="true"][data-status="busy"] svg') &&
                style.animationName.startsWith('reader-working')
            const activityPulse =
                (el.matches('span.activity-led[data-pulse="true"][data-activity="busy"]') ||
                 el.matches('.activity-led[data-pulse="true"][data-activity="busy"]'
                            + ' .activity-dot')) &&
                style.animationName.startsWith('activity-pulse') &&
                !matchMedia('(prefers-reduced-motion: reduce)').matches &&
                !el.closest('[data-theme="eink"], [data-profile="eink"]')
            // Running indicators may turn, except under reduced motion and e-ink.
            const runningSpin =
                el.matches('.menu-button-ring, .spinner') &&
                /-spin(-|$)/.test(style.animationName) &&
                !matchMedia('(prefers-reduced-motion: reduce)').matches &&
                !el.closest('[data-profile="eink"]')
            const loadingShimmer =
                el.matches('.skeleton') &&
                style.animationName.startsWith('skeleton-shimmer') &&
                !matchMedia('(prefers-reduced-motion: reduce)').matches &&
                !el.closest('[data-theme="eink"], [data-profile="eink"]')
            max = Math.max(max, ms(style.transitionDuration),
                workingPulse || activityPulse || runningSpin || loadingShimmer
                    ? 0 : ms(style.animationDuration))
        }
    }
    return max
}
"""


# Every transition and animation time declared in any of the app's stylesheets
# (the build ships one bundle, so this covers every view, not only the page on
# screen), with the motion tokens resolved against the root.
_DECLARED_MOTION_MS = r"""
() => {
    const root = getComputedStyle(document.documentElement)
    const sub = (v) => v.replace(/var\((--[\w-]+)\)/g, (_m, n) => root.getPropertyValue(n).trim())
    const found = []
    const walk = (rules) => {
        for (const rule of rules) {
            if (rule.cssRules) walk(rule.cssRules)
            if (!rule.style) continue
            for (const prop of ["transition", "transition-duration", "transition-delay",
                                "animation", "animation-duration", "animation-delay"]) {
                const value = rule.style.getPropertyValue(prop)
                if (!value) continue
                if (value === "none") {
                    found.push([rule.selectorText || rule.cssText.slice(0, 60), 0])
                    continue
                }
                const resolved = sub(value).replace(
                    /calc\(\s*(\d*\.?\d+)(ms|s)\s*\*\s*(\d*\.?\d+)\s*\)/g,
                    (_m, n, unit, factor) => `${Number(n) * Number(factor)}${unit}`)
                for (const m of resolved.matchAll(/(?<![\w.-])(\d*\.?\d+)(ms|s)\b/g)) {
                    found.push([rule.selectorText || rule.cssText.slice(0, 60),
                                m[2] === "s" ? Number(m[1]) * 1000 : Number(m[1])])
                }
            }
        }
    }
    for (const sheet of document.styleSheets) walk(sheet.cssRules)
    return found
}
"""

# What each gallery panel's sample shape shows: its transition (the display
# profile) and its hairline border (the theme).
_PANEL_LOOK = """
() => Object.fromEntries(
    [...document.querySelectorAll("section[data-theme][data-profile]")].map((p) => {
        const s = getComputedStyle(p.querySelector(".shape"))
        return [p.getAttribute("aria-label"), [s.transitionDuration, s.borderTopColor]]
    })
)
"""


def test_eink_disabled_icon_button_remains_visible(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    panel = page.get_by_role("region", name="JailBee palette, Light theme, e-ink profile")
    button = panel.get_by_role("button", name="Settings (disabled)", exact=True)
    expect(button).to_be_disabled()
    expect(button).to_be_visible()
    expect(button).to_have_css("border-top-style", "dashed")
    expect(button).to_have_css("color", "rgb(0, 0, 0)")
    switch = panel.get_by_role("switch", name="On, disabled")
    expect(switch).to_have_css("opacity", "1")
    expect(switch).to_have_css("border-top-style", "dashed")
    select = panel.get_by_role("combobox", name="Disabled select")
    expect(select).to_have_css("border-top-style", "dashed")


def test_eink_progress_uses_solid_ink(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    panel = page.get_by_role("region", name="JailBee palette, Light theme, e-ink profile")
    fill = panel.locator(".host-fill").first
    expect(fill).to_have_css("background-color", "rgb(0, 0, 0)")
    expect(fill).to_have_css("background-image", "none")
    expect(panel.locator(".context-strip").first).to_have_css(
        "background-color", "rgb(255, 255, 255)"
    )
    expect(panel.locator(".context-fill").first).to_have_css("background-color", "rgb(0, 0, 0)")


def test_list_cells_use_diff_inks_and_accessible_load_bars(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    cells = page.get_by_role("region", name="JailBee palette, Light theme, normal profile").locator(
        '[data-group="list-cells"]'
    )
    for selector, ink in (
        ("[data-additions]", "rgb(23, 101, 50)"),
        ("[data-deletions]", "rgb(173, 36, 36)"),
        ("[data-merge-warning]", "rgb(173, 36, 36)"),
    ):
        marks = cells.locator(selector)
        assert marks.count() > 0, selector
        for mark in marks.all():
            expect(mark).to_have_css("color", ink)

    eink_cells = page.get_by_role(
        "region", name="JailBee palette, Dark theme, e-ink profile"
    ).locator('[data-group="list-cells"]')
    bar = eink_cells.locator("[data-resource-bar]").first
    expect(bar).to_have_css("background-color", "rgb(255, 255, 255)")
    expect(bar).to_have_css("outline-style", "solid")
    expect(bar.locator("span")).to_have_css("background-color", "rgb(0, 0, 0)")

    page.emulate_media(forced_colors="active")
    bar = cells.locator("[data-resource-bar]").first
    expect(bar).to_have_css("outline-style", "solid")
    expect(bar.locator("span")).to_have_css("forced-color-adjust", "none")


def test_compact_quota_shares_bar_columns_and_context_matches_host_height(logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    _open_gallery(page)
    panel = page.get_by_role("region", name="JailBee palette, Light theme, normal profile")
    quota = panel.locator('[data-group="compact-quota"]')
    for name in ("five_hour", "seven_day"):
        boxes = quota.locator(f'[data-window="{name}"]').evaluate_all(
            "els => els.slice(2).map(el => [el.getBoundingClientRect().x, el.offsetWidth])"
        )
        assert len(boxes) == 5
        assert boxes[0][1] > 24, boxes
        assert all(box == boxes[0] for box in boxes), boxes
    host_chip = panel.locator(".host-segment").first
    context = panel.locator(".context-strip").first
    assert host_chip.evaluate("el => el.offsetHeight") == 12
    assert context.evaluate("el => el.offsetHeight") == 12
    assert quota.locator('[data-window="five_hour"]').first.evaluate("el => el.offsetHeight") == 12
    assert context.evaluate("el => getComputedStyle(el).marginTop") == "2px"
    assert quota.locator("button.compact-quota").first.evaluate("el => el.offsetHeight") < 48


def _open_gallery(page: Page) -> None:
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.reload()
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible()


def test_context_strip_prioritizes_quota_when_the_runner_no_longer_fits(logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 430, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role("region", name="JailBee palette, Light theme, normal profile")
    strip = panel.locator(".context-strip").filter(has_text="300k / 1M")
    weekly = strip.locator('[data-window="seven_day"]')
    short = strip.locator('[data-window="five_hour"]')
    runner = strip.get_by_role("button", name="Runner default · opus-5.5")
    expect(weekly).to_have_text("7d 63 %")
    expect(short).to_have_text("5h 92 %")
    expect(runner.locator(".runner-text")).to_be_visible()
    expect(runner.locator(".runner-profile")).to_be_hidden()
    expect(strip.locator(".cache-long")).to_be_visible()

    strip.evaluate("""el => {
        const style = getComputedStyle(el);
        const room = ['.context-facts', '.quota-limits', '.runner-text']
            .reduce((width, part) => width + el.querySelector(part).offsetWidth, 0);
        const spacing = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
            + 2 * parseFloat(style.columnGap);
        el.style.width = `${room + spacing - 8}px`;
    }""")
    expect(runner.locator(".runner-text")).to_be_hidden()
    expect(strip.locator(".cache-short")).to_be_visible()
    assert short.evaluate(
        "el => el.getBoundingClientRect().right <= "
        "el.closest('.context-strip').getBoundingClientRect().right"
    )
    expect(short).to_have_text("5h 92 %")
    strip.get_by_role("button", name="Account quota").focus()
    expect(page.get_by_role("tooltip")).to_contain_text("Quota for default · opus-5.5")
    page.keyboard.press("Escape")
    strip.evaluate("el => el.style.removeProperty('width')")
    expect(runner.locator(".runner-text")).to_be_visible()

    page.emulate_media(forced_colors="active")
    expect(short).to_have_css("mix-blend-mode", "normal")
    assert weekly.evaluate("el => getComputedStyle(el).color") == short.evaluate(
        "el => getComputedStyle(el).color"
    )


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_context_strip_folds_the_runner_beside_optimize_and_quota_on_a_phone(
    logged_in: Page,
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    _open_gallery(page)
    panel = page.get_by_role("region", name="JailBee palette, Light theme, normal profile")
    strip = panel.locator(".context-strip").filter(has_text="300k / 1M")
    expect(strip.locator(".runner-text")).to_be_hidden()
    expect(strip.locator(".cache-short")).to_be_visible()
    expect(strip.get_by_text("Optimize", exact=True)).to_be_visible()
    expect(strip.locator('[data-window="seven_day"]')).to_have_text("7d 63 %")
    expect(strip.locator('[data-window="five_hour"]')).to_have_text("5h 92 %")
    assert strip.evaluate("""el => {
        const [facts, quota] = ['.context-facts', '.quota-limits']
            .map(part => el.querySelector(part).getBoundingClientRect())
        return facts.right <= quota.left && quota.right <= el.getBoundingClientRect().right
    }""")
    # The folded name stays reachable from the quota.
    strip.get_by_role("button", name="Account quota").focus()
    expect(page.get_by_role("tooltip")).to_contain_text("Quota for default · opus-5.5")


# A reading's text colour, its level's token resolved in place, and the
# contrast against the nearest painted background behind it.
_CONTEXT_LOOK = """(el, token) => {
    const channels = color => color.match(/[\\d.]+/g).map(Number)
    const luminance = color => channels(color).slice(0, 3)
        .map(c => c / 255).map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
        .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0)
    let behind = el
    while (channels(getComputedStyle(behind).backgroundColor)[3] === 0)
        behind = behind.parentElement
    const color = getComputedStyle(el).color
    const [light, dark] = [color, getComputedStyle(behind).backgroundColor]
        .map(luminance).sort((a, b) => b - a)
    const probe = document.createElement('span')
    probe.style.color = `var(${token})`
    el.parentElement.append(probe)
    const expected = getComputedStyle(probe).color
    probe.remove()
    return {color, expected, contrast: (light + 0.05) / (dark + 0.05)}
}"""


def test_card_warning_uses_the_caution_colour(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for theme in ("Light", "Dark"):
        panel = page.get_by_role("region", name=f"JailBee palette, {theme} theme, normal profile")
        reading = panel.locator('.fixed-context[data-level="warning"]').first
        look = reading.evaluate(_CONTEXT_LOOK, "--md-indicator-caution")
        assert look["color"] == look["expected"], (theme, look)


def test_list_context_readings_are_legible_and_coloured_by_level(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    readings = {
        "62%": "--md-on-surface-variant",
        "71% Warn": "--md-indicator-caution",
        "30% Optimize": "--md-indicator-load-mid",
        "90% Pressure": "--md-indicator-load-hi",
    }
    for name in PANELS:
        cells = page.get_by_role("region", name=name, exact=True).locator(
            '[data-group="list-cells"] .context'
        )
        looks = {}
        for text, token in readings.items():
            cell = cells.filter(has_text=text)
            expect(cell).to_have_count(1)
            # The e-ink profile's backing is light on every theme, so its ink is black.
            ink = "--md-indicator-load-ok" if "e-ink profile" in name else token
            looks[text] = cell.evaluate(_CONTEXT_LOOK, ink)
            if "e-ink profile" in name:
                # The solid fill shows only on the backing, not on a dark row.
                expect(cell).to_have_css("background-color", "rgb(255, 255, 255)")
                expect(cell.locator(".ui-load-fill")).to_have_css(
                    "background-color", "rgb(0, 0, 0)"
                )
        for text, look in looks.items():
            assert look["contrast"] >= 4.5, (name, text, look)
            assert look["color"] == look["expected"], (name, text, look)
        if name in (
            "JailBee palette, Light theme, normal profile",
            "JailBee palette, Dark theme, normal profile",
        ):
            assert len({look["color"] for look in looks.values()}) == 4, (name, looks)


def test_eink_card_context_and_timeline_marks(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for name in (
        "JailBee palette, E-ink theme, normal profile",
        "JailBee palette, Dark theme, e-ink profile",
    ):
        panel = page.get_by_role("region", name=name)
        expect(
            panel.locator('.context[data-level="warning"]').first.get_by_text("Warn")
        ).to_be_visible()
        # Black ink needs its own light backing on a dark card.
        reading = panel.locator('.fixed-context[data-level="warning"]').first
        expect(reading).to_have_css("color", "rgb(0, 0, 0)")
        expect(reading).to_have_css("background-color", "rgb(255, 255, 255)")
        timeline = panel.locator('figure:has(rect[data-state="shell"])').last
        patterns = timeline.locator("line").evaluate_all("""lines => lines.map(line => {
            const style = getComputedStyle(line)
            return [style.display, style.strokeDasharray]
        })""")
        assert len(patterns) == 5
        assert all(display != "none" for display, _ in patterns)
        assert len({dash for _, dash in patterns}) == 5


def test_eink_host_levels_and_mount_ttls_differ_by_more_than_colour(logged_in: Page) -> None:
    """E-ink renders states by shape, not colour alone. Mount TTLs all differ; the
    host row follows its mockup, where only a critical level differs (underlined
    figure) and ok and warn share one hatch, the share told by the fill length."""
    page = logged_in
    _open_gallery(page)
    look = """els => els.map(el => {
        const style = getComputedStyle(el)
        return [style.fontWeight, style.textDecorationLine, style.textDecorationStyle].join(" ")
    })"""
    for name in (
        "JailBee palette, E-ink theme, normal profile",
        "JailBee palette, Dark theme, e-ink profile",
    ):
        panel = page.get_by_role("region", name=name)
        bar = panel.locator(".host-bar").first
        levels = {level: _host_level_look(bar, level) for level in ("ok", "warn", "crit")}
        assert levels["crit"] != levels["ok"] and levels["crit"] != levels["warn"], levels
        letters = panel.locator('[data-exception="mounts"]').first.locator(".mount-letter")
        assert letters.count() == 6
        assert len(set(letters.evaluate_all(look))) == 6


def _host_level_look(bar: Locator, level: str) -> str:
    """A host segment's level as drawn without its colours: figure weight and
    decoration, and the fill's pattern with every colour masked out."""
    return str(
        bar.locator(f'[data-level="{level}"]:has(.host-fill)').first.evaluate("""seg => {
        const figure = getComputedStyle(seg.querySelector('.host-full'))
        const fill = getComputedStyle(seg.querySelector('.host-fill'))
        const shape = fill.backgroundImage.replace(/(rgba?|color|oklch|lab)\\([^)]*\\)/g, 'C')
        return [figure.fontWeight, figure.textDecorationLine, shape].join(' | ')
    }""")
    )


def test_image_gallery_opens_and_preserves_scroll(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    panel = page.get_by_role("region", name="JailBee palette, Light theme, normal profile")
    heading = page.get_by_role("heading", name="Images", exact=True)
    images = panel.locator(".group").filter(has=heading)
    images.get_by_role("heading", name="Images", exact=True).scroll_into_view_if_needed()
    # Only the standalone image opens a dialog; the other sample is a link.
    button = images.get_by_role("button", name="Open image full size", exact=True)
    expect(button).to_be_visible()
    before = page.evaluate("window.scrollY")
    button.click()
    dialog = page.get_by_role("dialog", name="Image")
    expect(dialog.get_by_alt_text("Pasted image full size")).to_be_visible()
    dialog.get_by_role("button", name="Close image").click()
    expect(dialog).to_have_count(0)
    assert abs(page.evaluate("window.scrollY") - before) < 2


def test_gallery_shows_every_theme_and_profile_after_login(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for name in PANELS:
        panel = page.get_by_role("region", name=name, exact=True)
        expect(panel.get_by_role("heading", name=name, exact=True)).to_be_visible()
        expect(panel.get_by_text("--md-primary-container", exact=True)).to_be_visible()
        expect(panel.get_by_text("Title large", exact=False)).to_be_visible()
    # Each panel scopes its own palette, whatever the page's theme.
    expect(
        page.get_by_role("region", name="JailBee palette, Light theme, normal profile")
    ).to_have_css("background-color", "rgb(247, 243, 234)")
    expect(
        page.get_by_role("region", name="JailBee palette, Dark theme, normal profile")
    ).to_have_css("background-color", "rgb(11, 12, 14)")
    expect(
        page.get_by_role("region", name="JailBee palette, E-ink theme, normal profile")
    ).to_have_css("background-color", "rgb(255, 255, 255)")


# Every icon's painted fill and the text colour of the element it sits in;
# icons with a colour role (`tone`) are checked apart (_TONED_INK).
_ICON_INK = """
(panel) => [...panel.querySelectorAll("svg.icon:not([data-tone])")]
.filter((svg) => svg.getClientRects().length > 0 && getComputedStyle(svg).visibility !== "hidden")
.map((svg) => [
    getComputedStyle(svg.querySelector("path")).fill,
    getComputedStyle(svg).color,
])
"""


_TONED_INK = """
(panel) => [...panel.querySelectorAll("svg.icon[data-tone]")]
.map((svg) => getComputedStyle(svg.querySelector("path")).fill)
"""


def test_bundled_icons_render_at_token_sizes_and_follow_the_text_colour(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    catalogue = sorted(_catalogued_icons())
    assert catalogue
    for name in PANELS:
        panel = page.get_by_role("region", name=name, exact=True)
        # History plots and notification marks also expose role=img; count the
        # bundled icon catalogue's swatches only. Check every icon's ink below.
        icons = panel.locator(".swatch-item svg.icon").and_(panel.get_by_role("img"))
        # Wait for the gallery, then compare names exactly: an omitted, extra,
        # duplicated or substituted icon all differ, whatever the count.
        expect(icons).to_have_count(len(catalogue))
        rendered = icons.evaluate_all("els => els.map(el => el.getAttribute('aria-label'))")
        assert sorted(rendered) == catalogue, name
        # aria-label is only the attribute: the browser's accessible name can
        # still be overridden (e.g. by aria-labelledby), so ask by role too.
        for icon_name in ("check", "cards", "visibility", "delete"):
            named = panel.get_by_role("img", name=icon_name, exact=True)
            expect(icons.and_(named)).to_have_count(1)
        # Every icon is visible and a real vector with painted geometry, not a
        # missing font glyph or external image (one round trip for all of them).
        hidden = icons.evaluate_all("""els => els.filter(el => {
            const box = el.getBoundingClientRect();
            const path = el.querySelector('path');
            return !(box.width > 0 && box.height > 0
                && getComputedStyle(el).visibility === 'visible'
                && path && path.getBBox().width > 0);
        }).map(el => el.getAttribute('aria-label'))""")
        assert hidden == [], name
        assert icons.first.evaluate("el => el.getBoundingClientRect().width") == 24
        assert icons.first.evaluate("el => el.getBoundingClientRect().height") == 24
        # Colour belongs to the theme (ADR 0007): an icon is drawn in its
        # surroundings' text colour, light on a dark e-ink-profile panel and on
        # a primary button, black in the e-ink theme because its text is.
        ink = panel.evaluate(_ICON_INK)
        assert len(ink) > 30
        assert [fill for fill, _ in ink] == [colour for _, colour in ink], name
        if "E-ink theme" in name:
            assert {fill for fill, _ in ink} <= {"rgb(0, 0, 0)", "rgb(255, 255, 255)"}, name
            toned = panel.evaluate(_TONED_INK)
            assert toned, name
            assert set(toned) <= {"rgb(0, 0, 0)", "rgb(255, 255, 255)"}, name
        if name == "JailBee palette, Dark theme, normal profile":
            assert "rgb(0, 0, 0)" not in {fill for fill, _ in ink}, name
        if name == "JailBee palette, Dark theme, e-ink profile":
            # Inspect every icon in one browser round trip; per-icon protocol
            # calls turn this into minutes of overhead on a loaded gate.
            black_icons = panel.locator("svg.icon").evaluate_all("""icons => icons
                .filter(el => getComputedStyle(el.querySelector('path')).fill === 'rgb(0, 0, 0)')
                .map(el => {
                    const allowed = !!el.closest(
                        '[data-load], .exception.loose, [data-exceptions], '
                        + '.metric.pr, button:disabled, [data-merge-warning], '
                        + '[data-group="list-cells"] .pr, '
                        + '[data-group="table-headers"] .name-warning');
                    let white = false;
                    for (let node = el.parentElement; node; node = node.parentElement) {
                        const bg = getComputedStyle(node).backgroundColor;
                        if (bg !== 'rgba(0, 0, 0, 0)') {
                            white = bg === 'rgb(255, 255, 255)'; break;
                        }
                    }
                    return {
                        allowed, white,
                        context: el.closest('.group')?.querySelector('h3')?.textContent,
                        parent: el.parentElement?.outerHTML.slice(0, 360),
                    };
                })""")
            violations = [icon for icon in black_icons if not (icon["allowed"] and icon["white"])]
            assert not violations, violations

    sizes = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile"
    ).get_by_label("Icon sizes", exact=True)
    assert sizes.locator("svg").evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().width)"
    ) == [16, 24, 32]
    assert sizes.locator("svg").evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().height)"
    ) == [16, 24, 32]

    license_link = page.get_by_role("link", name="Material Symbols licence", exact=True).first
    response = page.request.get(license_link.get_attribute("href") or "")
    assert response.ok
    assert "Apache License" in response.text()
    assert "Version 2.0, January 2004" in response.text()


def test_inter_is_served_by_the_app_and_no_other_host_is_contacted(
    server: E2EServer, page: Page
) -> None:
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(server.url)
    page.get_by_label("PIN").fill(server.pin.current)
    page.get_by_role("button", name="Log in").click()
    expect(page).to_have_url(f"{server.url}/#/")
    expect(page.get_by_role("heading", name="JailBee", exact=True)).to_be_visible()
    _open_gallery(page)
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.fonts.check('16px Inter')")
    assert page.evaluate(
        "[...document.fonts].some((f) => f.family.replace(/\"/g, '') === 'Inter'"
        " && f.status === 'loaded')"
    )
    assert page.evaluate("getComputedStyle(document.body).fontFamily").startswith(
        ('"Inter"', "Inter")
    )

    origin = urlsplit(server.url).netloc
    fonts = [url for url in requests if url.endswith(".woff2")]
    assert fonts, requests
    foreign = [
        url
        for url in requests
        if urlsplit(url).scheme in {"http", "https", "ws", "wss"} and urlsplit(url).netloc != origin
    ]
    assert foreign == []


def test_gallery_panels_follow_their_own_theme_and_profile_not_the_page(logged_in: Page) -> None:
    """A panel shows its own theme and profile whatever the page's: the e-ink
    profile stops motion and the e-ink theme draws hairlines, and neither leaks
    from a root e-ink page into a normal or light panel."""
    page = logged_in
    _open_gallery(page)
    expected = {
        f"{palette} palette, {theme} theme, {profile} profile": [
            "0s" if profile == "e-ink" else "0.15s",
            {
                "E-ink": "rgb(0, 0, 0)",
                "Light": "rgb(216, 207, 189)",
                "Dark": "rgb(59, 65, 75)",
            }[theme],
        ]
        for palette in ("JailBee",)
        for theme in ("Light", "Dark", "E-ink")
        for profile in ("normal", "e-ink")
    }
    for root_theme, root_profile in (("light", "normal"), ("eink", "eink"), ("dark", "eink")):
        page.evaluate(
            "([t, p]) => { document.documentElement.dataset.theme = t;"
            " document.documentElement.dataset.profile = p }",
            [root_theme, root_profile],
        )
        assert page.evaluate(_PANEL_LOOK) == expected, (root_theme, root_profile)


def test_disabled_icon_remains_visible_in_eink(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for theme, profile in (("E-ink", "normal"), ("Light", "e-ink"), ("E-ink", "e-ink")):
        panel = page.get_by_role(
            "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
        )
        button = panel.locator('button[aria-label="Settings (tonal, disabled)"]')
        expect(button).to_have_css("visibility", "visible")
        expect(button).to_have_css("border-top-style", "dashed")
        assert button.evaluate("el => el.getBoundingClientRect().width") == 44
        assert button.evaluate("el => el.getBoundingClientRect().height") == 44
        expect(button.locator("svg")).to_be_visible()


def test_card_indicator_colours_follow_gallery_theme_and_profile(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for theme in ("Light", "Dark", "E-ink"):
        for profile in ("normal", "e-ink"):
            panel = page.get_by_role(
                "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
            )
            card = panel.locator('[data-container^="sample-waiting-"]')
            for label, token in (
                ("CPU 42%: normal load", "--md-indicator-load-ok"),
                ("Memory 1 GiB: moderate load", "--md-indicator-load-mid"),
                # The exceptions icon in the attention slot (#267) takes the network ink.
                (
                    "9 exceptions: network loose, 2h 13m left; mounts attached: docs, npm, "
                    "kube, gh, ssh-agent; extra egress: pypi.org, registry.npmjs.org, crates.io",
                    "--md-indicator-network",
                ),
                # A pull request takes its state's colour (#200): draft is muted.
                ("Pull request 42: draft", "--md-on-surface-variant"),
            ):
                cell = card.get_by_label(re.compile(f"^{re.escape(label)}(?:\\.|$)"))
                # A reading's ink is on the figure in its cell.
                element = cell.locator("[data-load], .pr").or_(
                    cell.and_(card.locator("[data-exceptions]"))
                )
                color = element.evaluate("el => getComputedStyle(el).color")
                expected = element.evaluate(
                    "(el, token) => { const p = document.createElement('span'); "
                    "p.style.color = `var(${token})`; el.append(p); "
                    "const c = getComputedStyle(p).color; p.remove(); return c; }",
                    token,
                )
                if theme == "E-ink" or profile == "e-ink":
                    assert color == "rgb(0, 0, 0)", label
                else:
                    assert color == expected, label
            # Mount letters take the terminal MOUNT column's hues by time left. The card
            # keeps them in its exceptions popover (#267); the list cells show them inline.
            for level in ("short", "hour", "hours", "long", "unbounded"):
                letter = panel.locator(f'.mount-letter[data-level="{level}"]').first
                color = letter.evaluate("el => getComputedStyle(el).color")
                expected = letter.evaluate(
                    "(el, level) => { const p = document.createElement('span'); "
                    "p.style.color = `var(--md-mount-${level})`; el.append(p); "
                    "const c = getComputedStyle(p).color; p.remove(); return c; }",
                    level,
                )
                assert color == expected
                if theme == "E-ink":
                    assert color == "rgb(0, 0, 0)"
            if theme == "E-ink" or profile == "e-ink":
                expect(card.get_by_text("OK", exact=True)).to_be_visible()


def test_transitions_stay_brief_and_stop_under_reduced_motion_and_eink(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    declared = page.evaluate(_DECLARED_MOTION_MS)
    assert declared, "no stylesheet declares any motion: the scan found nothing"
    # Sheet travel and its scrim use the explicitly longer M3 entry duration;
    # ordinary state transitions retain their 150ms ceiling.
    nonmodal = [(where, ms) for where, ms in declared if "minimized" in where]
    assert nonmodal and all(ms == 0 for _, ms in nonmodal)
    sheet = [
        (where, ms) for where, ms in declared if "drawer" in where and "minimized" not in where
    ]
    assert sheet and all(250 <= ms <= 300 for _, ms in sheet)
    pulse = [(where, ms) for where, ms in declared if 'data-pulse="true"' in where and ms == 2100]
    assert pulse, "the working-state pulse is missing"
    # Running indicators (the menu button's ring, the Spinner primitive)
    # turn once per 7 motion durations; motion tokens and base.css stop them.
    spinners = {
        where
        for where, ms in declared
        if ms == 1050 and ("menu-button-ring" in where or "spinner" in where)
    }
    assert len(spinners) == 2, spinners
    # Loading placeholders shimmer over 11 motion durations, not as a state
    # transition. Keep the exception exact, as for the other busy indicators.
    skeletons = {where for where, ms in declared if ".skeleton[" in where and ms == 1650}
    assert len(skeletons) == 1, skeletons
    for name in PANELS:
        panel = page.get_by_role("region", name=name, exact=True)
        animations = panel.locator(".skeleton").evaluate_all(
            "els => els.map(el => getComputedStyle(el).animationName)"
        )
        assert animations, name
        if "E-ink theme" in name or "e-ink profile" in name:
            assert set(animations) == {"none"}, name
        else:
            assert all(animation.startswith("skeleton-shimmer") for animation in animations), name
    # The context strip's working LED breathes at its own documented cadence.
    activity_pulses = {
        where for where, ms in declared if ".activity-led[data-pulse]" in where and ms == 1600
    }
    assert len(activity_pulses) == 1, activity_pulses
    too_long = [
        (where, ms)
        for where, ms in declared
        if "drawer" not in where
        and not ('data-pulse="true"' in where and ms == 2100)
        and where not in spinners
        and where not in skeletons
        and not (where in activity_pulses and ms == 1600)
        and ms > 150
    ]
    assert too_long == []
    longest = page.evaluate(_MAX_TRANSITION_MS)
    assert 0 < longest <= 150

    page.emulate_media(reduced_motion="reduce")
    assert page.evaluate(_MAX_TRANSITION_MS) == 0
    assert set(
        page.locator(".skeleton").evaluate_all(
            "els => els.map(el => getComputedStyle(el).animationName)"
        )
    ) == {"none"}
    page.emulate_media(reduced_motion="no-preference")

    open_settings(page)
    page.get_by_role("switch", name="E-ink mode").click()
    # The app's own page: the gallery's normal-profile panels keep their motion
    # on an e-ink page by design (see the panel test above).
    page.goto(f"{page.url.split('#')[0]}#/")
    expect(page.get_by_role("heading", name="JailBee", exact=True)).to_be_visible()
    assert page.evaluate(_MAX_TRANSITION_MS) == 0
    _open_gallery(page)
    eink_panels = page.locator('section[data-profile="eink"] .shape')  # 3 panels x 6 shapes
    assert (
        eink_panels.evaluate_all("(els) => els.map((e) => getComputedStyle(e).transitionDuration)")
        == ["0s"] * 18
    )


def test_the_inter_licence_ships_next_to_the_font(server: E2EServer, page: Page) -> None:
    """The OFL requires the licence to travel with the font: the build puts it
    beside the bundled woff2 in the app's assets, which the wheel carries."""
    response = page.request.get(f"{server.url.split('#')[0].rstrip('/')}/assets/Inter-OFL.txt")
    assert response.ok, response.status
    text = response.text()
    assert "SIL Open Font License, Version 1.1" in text
    assert "The Inter Project Authors" in text


_PRIMITIVES = """
(panel) => [...panel.querySelectorAll(
    ".button, .icon-button, [role=switch], .status-chip, .list-row"
)].map((el) => getComputedStyle(el).boxShadow)
"""

_LAYER_OPACITY = "(el) => getComputedStyle(el, '::before').opacity"


def _wait_for_pointer_paint(page: Page, hovered: Locator, animated: Locator) -> None:
    page.wait_for_function("el => el.matches(':hover')", arg=hovered.element_handle())
    # Let the pointer state reach style calculation before looking for transitions.
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    page.wait_for_function(
        "el => el.getAnimations({subtree: true})"
        ".every(a => a.playState !== 'running' && !a.pending)",
        arg=animated.element_handle(),
    )


def _expect_css_batch(page: Page, locator: Locator, **properties: str) -> None:
    """Wait for all properties in one browser call, without serial CSS assertions."""
    page.wait_for_function(
        """([el, properties]) => {
            if (!el.isConnected) return false;
            const style = getComputedStyle(el);
            return Object.entries(properties).every(([key, value]) => style[key] === value);
        }""",
        arg=[locator.element_handle(), properties],
        timeout=scaled(10_000),
    )


def test_primitives_draw_material_states_from_tokens(logged_in: Page) -> None:
    """The static primitives (#167 ticket 05) in the gallery: token colours, a
    44px icon button, Material 3 state layers (8 % hover, 10 % pressed) and a
    visible focus ring, no shadows, and black-on-white e-ink rules, each panel
    by its own theme whatever the page's."""
    page = logged_in
    _open_gallery(page)
    for root_theme, root_profile in (("light", "normal"), ("eink", "eink")):
        page.evaluate(
            "([t, p]) => { document.documentElement.dataset.theme = t;"
            " document.documentElement.dataset.profile = p }",
            [root_theme, root_profile],
        )
        light = page.get_by_role(
            "region", name="JailBee palette, Light theme, normal profile", exact=True
        )
        eink = page.get_by_role(
            "region", name="JailBee palette, E-ink theme, e-ink profile", exact=True
        )

        for panel in (light, eink):
            shadows = panel.evaluate(_PRIMITIVES)
            assert len(shadows) > 30
            assert set(shadows) == {"none"}
            menu = panel.get_by_role("button", name="Menu", exact=True)
            assert menu.evaluate("el => el.getBoundingClientRect().width") == 44
            assert menu.evaluate("el => el.getBoundingClientRect().height") == 44
            row = panel.get_by_role("listitem").filter(has_text="fix-issue-165")
            assert row.evaluate("el => el.getBoundingClientRect().height") >= 48

        primary = light.get_by_role("button", name="primary", exact=True)
        _expect_css_batch(
            page, primary, backgroundColor="rgb(128, 80, 0)", borderTopLeftRadius="9999px"
        )
        tonal = light.get_by_role("button", name="tonal", exact=True)
        expect(tonal).to_have_css("background-color", "rgb(255, 222, 166)")
        tonal.hover()
        page.wait_for_function(
            "el => getComputedStyle(el, '::before').opacity === '0.08'", arg=tonal.element_handle()
        )
        page.mouse.down()
        page.wait_for_function(
            "el => getComputedStyle(el, '::before').opacity === '0.1'", arg=tonal.element_handle()
        )
        page.mouse.up()

        # Keyboard focus draws the ring; the disabled primary is skipped.
        primary.focus()
        page.keyboard.press("Tab")
        expect(tonal).to_be_focused()
        _expect_css_batch(
            page, tonal, outlineStyle="solid", outlineWidth="2px", outlineColor="rgb(128, 80, 0)"
        )
        page.mouse.move(0, 0)

        selected = light.locator('li[aria-current="true"]')
        _expect_css_batch(
            page, selected, backgroundColor="rgb(255, 222, 166)", outlineColor="rgb(216, 207, 189)"
        )

        # E-ink: no tints, no greys, hairlines and outlines instead.
        eink_tonal = eink.get_by_role("button", name="tonal", exact=True)
        eink_tonal.hover()
        _wait_for_pointer_paint(page, eink_tonal, eink_tonal)
        assert eink_tonal.evaluate(_LAYER_OPACITY) == "0"
        expect(eink_tonal).to_have_css("border-top-color", "rgb(0, 0, 0)")
        disabled = eink.get_by_role("button", name="tonal disabled", exact=True)
        _expect_css_batch(page, disabled, color="rgb(0, 0, 0)", borderTopStyle="dashed")
        eink_selected = eink.locator('li[aria-current="true"]')
        _expect_css_batch(
            page,
            eink_selected,
            backgroundColor="rgb(255, 255, 255)",
            outlineColor="rgb(0, 0, 0)",
            outlineWidth="2px",
        )
        page.wait_for_function(
            """panel => {
                const chips = panel.querySelectorAll(
                    // A card's phase is a bare glyph in its cell, not a chip.
                    '.status-chip:not([data-phase-target] *)');
                return chips.length > 0 && [...chips].every(chip => {
                    const {borderTopColor, color, backgroundColor} = getComputedStyle(chip);
                    return borderTopColor === 'rgb(0, 0, 0)' && color === 'rgb(0, 0, 0)' &&
                        backgroundColor === 'rgb(255, 255, 255)';
                });
            }""",
            arg=eink.element_handle(),
            timeout=scaled(10_000),
        )
        page.mouse.move(0, 0)


def test_context_rows_and_emphasized_chips_are_primitive_variants(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    for theme, opacity, border in (
        ("Light", "0.5", "solid"),
        ("Dark", "0.5", "solid"),
        ("E-ink", "1", "dashed"),
    ):
        panel = page.get_by_role(
            "region", name=f"JailBee palette, {theme} theme, normal profile", exact=True
        )
        row = panel.get_by_role("listitem").filter(
            has_text="A long container name that wraps instead of truncating"
        )
        expect(row).to_have_css("opacity", opacity)
        expect(row).to_have_css("border-top-style", border)
        if theme == "E-ink":
            expect(row).to_have_css("border-top-color", "rgb(0, 0, 0)")
        chip = panel.get_by_text("idle 5m", exact=True)
        expect(chip).to_have_css("font-weight", "700")


def test_gallery_switch_toggles_by_pointer_and_keyboard(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    panel = page.get_by_role(
        "region", name="JailBee palette, Dark theme, normal profile", exact=True
    )
    follow = panel.get_by_role("switch", name="Follow live", exact=True)
    expect(follow).to_have_attribute("aria-checked", "false")
    follow.click()
    expect(follow).to_have_attribute("aria-checked", "true")
    track = follow.locator(".switch-track")
    expect(track).to_have_css("background-color", "rgb(240, 169, 43)")
    follow.press("Space")
    expect(follow).to_have_attribute("aria-checked", "false")
    # Other panels keep their own sample.
    other = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    expect(other.get_by_role("switch", name="Follow live", exact=True)).to_have_attribute(
        "aria-checked", "false"
    )
    disabled = panel.get_by_role("switch", name="On, disabled", exact=True)
    expect(disabled).to_be_disabled()
    # Keyboard focus rings the switch and the icon button too.
    expect(follow).to_be_focused()
    expect(track).to_have_css("outline-style", "solid")
    expect(track).to_have_css("outline-width", "2px")
    menu = panel.get_by_role("button", name="Actions for feat-reader-chrome", exact=True)
    menu.focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    expect(menu).to_be_focused()
    expect(menu).to_have_css("outline-style", "solid")
    # The 32px track sits in a 44px hit target.
    assert follow.evaluate("el => el.getBoundingClientRect().height") == 44
    assert track.evaluate("el => el.getBoundingClientRect().height") == 32


def _linked_row(page: Page, title: str) -> tuple[Locator, Locator]:
    """The light panel's ListRow linked by `title`, and its row link."""
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    inner = page.locator("a.list-row-link").filter(has_text=re.compile(f"^{title}$"))
    row = panel.locator("li.list-row", has=inner)
    return row, row.locator("a.list-row-link")


def _over_secondary(row: Locator) -> Position:
    """A point of `row` over its secondary line, clear of the title."""
    # Read both boxes at once: the page may still scroll between two calls.
    x, y = row.evaluate("""el => {
        const box = el.getBoundingClientRect()
        const line = el.querySelector('.list-row-secondary').getBoundingClientRect()
        return [line.x - box.x + 4, line.y - box.y + line.height / 2]
    }""")
    return {"x": x, "y": y}


def test_linked_list_row_opens_from_anywhere_with_layer_and_focus_ring(logged_in: Page) -> None:
    """A ListRow with `to` (#167 ticket 05b): the whole row opens its route,
    hover draws the state layer over the row, keyboard focus rings the row,
    and links in its body keep their own target."""
    page = logged_in
    _open_gallery(page)
    row, link = _linked_row(page, "dev-ork")
    expect(row.locator(".list-row-body")).to_contain_text("Orchestrator · 2 children")
    assert row.evaluate("el => el.getBoundingClientRect().height") >= 48
    expect(link).to_have_attribute("href", re.compile(r"#/ui\?row=dev-ork$"))

    row.hover(position=_over_secondary(row))
    page.wait_for_function(
        "el => getComputedStyle(el, '::before').opacity === '0.08'", arg=row.element_handle()
    )
    # A trailing control is its own target: hovering it does not light the
    # row, clicking it does not open the row; a chip beside it is part of the row.
    actions = row.get_by_role("button", name="Actions for dev-ork", exact=True)
    actions.hover()
    _wait_for_pointer_paint(page, actions, row)
    assert row.evaluate(_LAYER_OPACITY) == "0"
    actions.click()
    expect(page).to_have_url(re.compile(r"#/ui$"))
    row.locator(".status-chip").first.click(force=True)
    expect(page).to_have_url(re.compile(r"#/ui\?row=dev-ork$"))
    _open_gallery(page)
    row, link = _linked_row(page, "dev-ork")

    # A click on the secondary line, not the title, still opens the route (the
    # gallery's sample rows link back to it: their names are no real containers).
    row.click(position=_over_secondary(row))
    expect(page).to_have_url(re.compile(r"#/ui\?row=dev-ork$"))

    _open_gallery(page)
    row, link = _linked_row(page, "dev-ork")
    link.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(link).to_be_focused()
    expect(row).to_have_css("outline-style", "solid")
    expect(row).to_have_css("outline-color", "rgb(128, 80, 0)")

    child_row, child_link = _linked_row(page, "dev-ork-1")
    expect(child_link).to_have_attribute("aria-current", "true")
    expect(child_row).not_to_have_attribute("aria-current", "true")
    # The body's own link opens its target, not the row's.
    child_row.locator(".list-row-body").get_by_role("link", name="dev-ork", exact=True).click()
    expect(page).to_have_url(re.compile(r"#/ui\?row=dev-ork$"))
    _open_gallery(page)
    child_row, _ = _linked_row(page, "dev-ork-1")
    child_row.click(position=_over_secondary(child_row))
    expect(page).to_have_url(re.compile(r"#/ui\?row=dev-ork-1$"))


def test_disabled_switch_draws_no_hover_or_pressed_halo(logged_in: Page) -> None:
    page = logged_in
    _open_gallery(page)
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    disabled = panel.get_by_role("switch", name="On, disabled", exact=True)
    handle = disabled.locator(".switch-handle")
    disabled.hover()
    _wait_for_pointer_paint(page, disabled, handle)
    assert handle.evaluate(_LAYER_OPACITY) == "0"
    page.mouse.down()
    _wait_for_pointer_paint(page, disabled, handle)
    assert handle.evaluate(_LAYER_OPACITY) == "0"
    page.mouse.up()
    # The enabled switch still draws its halo.
    enabled = panel.get_by_role("switch", name="On", exact=True)
    enabled.hover()
    page.wait_for_function(
        "el => getComputedStyle(el, '::before').opacity === '0.08'",
        arg=enabled.locator(".switch-handle").element_handle(),
    )
