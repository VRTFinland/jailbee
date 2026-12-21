"""Reader content composes the same tonal primitives as the gallery."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from tests.web_fakes import wait_until
from tests_e2e.flows import (
    open_quick_settings,
    open_settings,
    pause_reader_follow,
    wait_for_browser_event,
    wait_for_scroll_settled,
)
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript


def test_diff_preview_setting_persists_and_controls_reader(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    _, transcript = open_transcript(page, make_server, tmp_path)
    with transcript.open("a") as stream:
        stream.write(
            json.dumps(
                {
                    "uuid": "preview-tool",
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "preview-call",
                                "name": "Write",
                                "input": {
                                    "file_path": "/work/example.txt",
                                    "content": "\n".join(f"line {i}" for i in range(16)),
                                },
                            }
                        ],
                    },
                }
            )
            + "\n"
        )
    page.reload()
    diff = page.locator(".tool-diff")
    expect(diff.locator("span:not(.ui-output-heading)")).to_have_count(10)
    page.get_by_role("button", name="Show 6 more lines").click()
    expect(diff.locator("span:not(.ui-output-heading)")).to_have_count(16)
    page.get_by_role("button", name="Show less").click()
    open_settings(page)
    page.get_by_label("Diff preview").select_option("collapsed")
    page.reload()
    expect(page.get_by_label("Diff preview")).to_have_value("collapsed")
    page.go_back()
    toggle = page.locator("button.tool-summary").filter(has_text="example.txt")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(diff.locator("span:not(.ui-output-heading)")).to_have_count(16)


def edit_record(tag: str) -> str:
    return (
        json.dumps(
            {
                "uuid": f"write-{tag}",
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Write",
                            "id": f"call-{tag}",
                            "input": {
                                "file_path": f"/work/{tag}.txt",
                                "content": "\n".join(f"line {i}" for i in range(20)),
                            },
                        }
                    ],
                },
            }
        )
        + "\n"
    )


def test_compact_keeps_the_anchor_and_restores_the_configured_preview(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.diffPreview', '15')")
    page.emulate_media(reduced_motion="reduce")
    server, transcript = open_transcript(
        page, make_server, tmp_path, first_entries=edit_record("initial")
    )
    page.locator("html").evaluate("el => el.style.overflowAnchor = 'none'")
    anchor = page.locator(".entry.assistant").filter(has=page.get_by_text("Reply 6", exact=True))
    anchor.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 130)")
    wait_for_scroll_settled(page)
    initial = page.locator("button.tool-summary").filter(has_text="initial.txt")
    expect(initial).to_have_attribute("aria-expanded", "true")
    initial_top = anchor.evaluate("el => el.getBoundingClientRect().top")
    open_quick_settings(page)
    compact = page.get_by_role("button", name="Compact transcript", exact=True)
    compact.focus()
    page.keyboard.press("Space")
    expect(compact).to_have_attribute("aria-pressed", "true")
    expect(initial).to_have_attribute("aria-expanded", "false")
    page.keyboard.press("Escape")
    wait_for_scroll_settled(page)
    assert abs(anchor.evaluate("el => el.getBoundingClientRect().top") - initial_top) <= 2

    wait_until(lambda: bool(server.watches.open))
    with transcript.open("a") as stream:
        stream.write(edit_record("incoming"))
    server.watches.open[-1].fire()
    incoming = page.locator("button.tool-summary").filter(has_text="incoming.txt")
    expect(incoming).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(incoming).to_have_attribute("aria-expanded", "false")
    incoming.click()
    lines = (
        page.locator(".tool-call")
        .filter(has=incoming)
        .locator(".tool-diff span:not(.ui-output-heading)")
    )
    expect(lines).to_have_count(15)
    incoming.click()
    open_quick_settings(page)
    expect(compact).to_have_attribute("aria-pressed", "true")
    compact.click()
    expect(incoming).to_have_attribute("aria-expanded", "true")
    expect(lines).to_have_count(15)


@pytest.mark.parametrize("eink_mode", [False, True], ids=["scroll", "eink"])
def test_leaving_compact_keeps_the_anchor_when_the_diff_arrives(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, eink_mode: bool
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.compactTranscript', '1')")
    if eink_mode:
        page.add_init_script("localStorage.setItem('jailbee.einkMode', '1')")
    page.emulate_media(reduced_motion="reduce")
    held: list[Route] = []
    page.route("**/entries/write-delayed*", lambda route: held.append(route))
    open_transcript(page, make_server, tmp_path, first_entries=edit_record("delayed"))
    page.locator("html").evaluate("el => el.style.overflowAnchor = 'none'")
    anchor = page.locator(".entry.assistant").filter(has=page.get_by_text("Reply 1", exact=True))
    anchor.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 35)")
    wait_for_scroll_settled(page)
    original_top = anchor.evaluate("el => el.getBoundingClientRect().top")
    open_quick_settings(page)
    compact = page.get_by_role("button", name="Compact transcript", exact=True)
    compact.click()
    expect(compact).to_have_attribute("aria-pressed", "false")
    page.keyboard.press("Escape")
    wait_for_browser_event(page, lambda: bool(held), "edit input request")
    held[0].fulfill(response=held[0].fetch())
    expect(page.locator(".tool-diff span:not(.ui-output-heading)")).to_have_count(10)
    wait_for_scroll_settled(page)
    assert abs(anchor.evaluate("el => el.getBoundingClientRect().top") - original_top) <= 2


def test_compact_uses_a_named_touch_toggle_when_the_icon_row_cannot_fit(
    browser: Browser, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    with browser.new_context(
        viewport={"width": 260, "height": 700}, has_touch=True, is_mobile=True
    ) as device:
        page = device.new_page()
        page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '120')")
        open_transcript(page, make_server, tmp_path)
        open_quick_settings(page)
        compact = page.get_by_role("button", name="Compact transcript", exact=True)
        expect(compact).to_have_text("Compact transcript")
        assert (compact.bounding_box() or {"height": 0})["height"] >= 44
        compact.tap()
        expect(compact).to_have_attribute("aria-pressed", "true")


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_tool_disclosure_joins_header_and_body(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, theme: str
) -> None:
    _, transcript = open_transcript(page, make_server, tmp_path)
    with transcript.open("a") as stream:
        for number in (1, 2):
            stream.write(
                json.dumps(
                    {
                        "uuid": f"joined-{number}",
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": f"joined-call-{number}",
                                    "name": "Bash",
                                    "input": {"command": f"echo joined-{number}"},
                                }
                            ],
                        },
                    }
                )
                + "\n"
            )
    page.evaluate("theme => localStorage.setItem('jailbee.theme', theme)", theme)
    page.reload()
    first = page.get_by_role("button", name="Bash echo joined-1", exact=True)
    second = page.get_by_role("button", name="Bash echo joined-2", exact=True)
    first.click()
    second.click()
    for button in (first, second):
        expect(button).to_have_attribute("aria-expanded", "true")
        assert button.evaluate("""el => {
            const body = el.nextElementSibling;
            const h = el.getBoundingClientRect(), b = body.getBoundingClientRect();
            const hs = getComputedStyle(el), bs = getComputedStyle(body);
            const visible = (style, side) => parseFloat(style[`border${side}Width`]) > 0 &&
                style[`border${side}Style`] !== 'none' &&
                style[`border${side}Color`] !== 'rgba(0, 0, 0, 0)';
            return Math.abs(h.bottom - b.top) < 1 && Math.abs(h.left - b.left) < 1 &&
                Math.abs(h.right - b.right) < 1 &&
                hs.borderBottomLeftRadius === '0px' && bs.borderTopLeftRadius === '0px' &&
                visible(hs, 'Bottom') && visible(bs, 'Left') && visible(bs, 'Right') &&
                visible(bs, 'Bottom') && parseFloat(bs.borderTopWidth) === 0;
        }""")
    first.click()
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(second).to_have_attribute("aria-expanded", "true")


def test_thinking_disclosure_joins_and_folds(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.showThinking', '1')")
    _, transcript = open_transcript(page, make_server, tmp_path)
    with transcript.open("a") as stream:
        stream.write(
            json.dumps(
                {
                    "uuid": "joined-thinking",
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "thinking", "thinking": "Consider the next step."}],
                    },
                }
            )
            + "\n"
        )
    page.reload()
    button = page.get_by_role("button", name="Thinking", exact=True)
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_text("Consider the next step.")).to_be_visible()
    assert button.evaluate("""el => {
        const body = el.nextElementSibling;
        return body &&
            Math.abs(el.getBoundingClientRect().bottom - body.getBoundingClientRect().top) < 1 &&
            getComputedStyle(el).borderBottomLeftRadius === '0px' &&
            getComputedStyle(body).borderTopLeftRadius === '0px' &&
            getComputedStyle(el.parentElement).borderLeftWidth === '0px' &&
            getComputedStyle(body.firstElementChild).padding === getComputedStyle(el).padding;
    }""")
    button.click()
    expect(button).to_have_attribute("aria-expanded", "false")
    assert (
        button.evaluate("el => parseFloat(getComputedStyle(el.parentElement).borderLeftWidth)") > 0
    )
    expect(page.get_by_text("Consider the next step.")).to_have_count(0)
    button.click()
    expect(page.get_by_text("Consider the next step.")).to_be_visible()


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_expanded_tool_input_uses_the_current_theme_palette(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    theme: str,
) -> None:
    _, transcript = open_transcript(page, make_server, tmp_path)
    with transcript.open("a") as stream:
        stream.write(
            json.dumps(
                {
                    "uuid": "highlight-tool",
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "highlight-call",
                                "name": "Bash",
                                "input": {"command": "echo hello", "timeout": 42, "enabled": True},
                            }
                        ],
                    },
                }
            )
            + "\n"
        )
    page.evaluate("theme => localStorage.setItem('jailbee.theme', theme)", theme)
    page.reload()
    page.get_by_role("button", name="Bash echo hello", exact=True).click()
    code = page.locator(".tool-input .highlight")
    expect(code).to_be_visible()
    for token, role in [
        ("nt", "primary"),
        ("kc", "primary"),
        ("mi", "phase-job"),
        ("s2", "phase-autostart"),
    ]:
        colour = code.locator(f".{token}").first.evaluate(
            """(el, role) => {
            const probe = document.createElement('span');
            probe.style.color = `var(--md-${role})`;
            el.append(probe);
            const expected = getComputedStyle(probe).color;
            probe.remove();
            return [getComputedStyle(el).color, expected];
        }""",
            role,
        )
        assert colour[0] == colour[1], (theme, token, colour)
        if theme == "eink":
            assert colour[0] == "rgb(0, 0, 0)"
    expect(code.locator(".nt").first).to_have_css("font-weight", "700")
    expect(code.locator(".kc").first).to_have_css("font-weight", "700")
    if theme == "eink":
        expect(code.locator(".s2").first).to_have_css("font-style", "italic")


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_reader_prompt_uses_primary_container_and_jump_uses_shared_button(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    theme: str,
    output_path: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    server, _ = open_transcript(page, make_server, tmp_path)
    page.evaluate(
        "theme => { localStorage.setItem('jailbee.theme', theme); "
        "localStorage.setItem('jailbee.interfaceScale', '100') }",
        theme,
    )
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    prompt = page.locator(".entry.user").first
    assert prompt.evaluate("""el => {
        const style = getComputedStyle(el);
        const probe = document.createElement('span');
        probe.style.background = 'var(--md-primary-container)';
        el.append(probe);
        const expected = getComputedStyle(probe).backgroundColor;
        probe.remove();
        return style.backgroundColor === expected;
    }""")
    pause_reader_follow(page)
    jump = page.get_by_role("button", name="Jump to end, following paused", exact=True)
    expect(jump).to_have_attribute("data-variant", "tonal")
    expect(jump.locator("svg[aria-hidden='true']")).to_have_count(1)
    evidence = Path(output_path)
    evidence.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(evidence / f"reader-{theme}.png"))
    page.keyboard.press("j")
    panel = page.get_by_role("dialog", name="Quick settings", exact=True)
    excerpt = panel.get_by_role("button", name=TITLE, exact=True)
    box = excerpt.bounding_box()
    assert box is not None and box["height"] >= 44
    expect(excerpt.locator("span")).to_have_css("white-space", "nowrap")
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.goto(f"{server.url}/#/ui")
    expect(page.get_by_role("heading", name="Design system", exact=True)).to_be_visible()
    panel = page.get_by_role(
        "region",
        name=f"JailBee palette, {'E-ink' if theme == 'eink' else theme.title()} theme, "
        "normal profile",
        exact=True,
    )
    panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Reader", exact=True)
    ).screenshot(path=str(evidence / f"gallery-reader-{theme}.png"))
