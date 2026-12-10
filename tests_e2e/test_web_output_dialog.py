"""The action output dialog: stable size, output that follows, Close when finished."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.state_service.protocol import ActionEntry
from tests.web_fakes import snapshot, wait_until
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.mark.parametrize(("width", "height"), [(1280, 800), (390, 844)])
def test_output_dialog_keeps_its_size_follows_output_and_closes_when_finished(
    make_server: Callable[..., E2EServer], page: Page, width: int, height: int
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": width, "height": height})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
    page.get_by_role("menuitem", name="Show diff (git diff)", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    source = server.snapshots.only
    request = source.runs[0]
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        output="line 0\n",
    )

    def show(**changes: object) -> None:
        source.entries[entry.entry_id] = replace(entry, **changes)  # type: ignore[arg-type]
        server.push(snapshot("alpha-one"))

    show()
    # The dialog is named by its command heading, not its fallback aria-label.
    dialog = page.get_by_role("dialog", name="Show diff (git diff) one", exact=True)
    expect(dialog).to_be_visible()
    output = dialog.get_by_label("Output for $ jb git diff alpha-one", exact=True)
    expect(output).to_contain_text("line 0")
    running = dialog.get_by_role("button", name="Continue in background", exact=True)
    expect(running).to_be_visible()
    # Let the opening animation finish before measuring.
    dialog.evaluate(
        "e => Promise.all(e.getAnimations().map(a => a.finished.catch(() => undefined)))"
    )
    wait_until(lambda: dialog.evaluate("e => getComputedStyle(e).transform") == "none")
    before = dialog.bounding_box()
    assert before is not None
    if width >= 768:
        assert before["width"] >= 700
    else:
        assert before["height"] >= height - 2

    # Long output scrolls inside the dialog; the dialog keeps its size.
    text = "".join(f"line {n}\n" for n in range(400))
    show(output=text)
    expect(output).to_contain_text("line 399")
    assert dialog.bounding_box() == before
    wait_until(lambda: output.evaluate("e => e.scrollHeight > e.clientHeight"))
    wait_until(lambda: output.evaluate("e => e.scrollHeight - e.scrollTop - e.clientHeight") <= 4)
    footer = running.bounding_box()
    assert footer is not None
    assert footer["y"] + footer["height"] <= before["y"] + before["height"]

    # Scrolling up pauses following; scrolling back to the bottom resumes it.
    output.evaluate("e => { e.scrollTop = 0 }")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    show(output=text + "more\n")
    expect(output).to_contain_text("more")
    assert output.evaluate("e => e.scrollTop") < 50
    output.evaluate("e => { e.scrollTop = e.scrollHeight }")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    show(output=text + "more\nlast\n")
    expect(output).to_contain_text("last")
    wait_until(lambda: output.evaluate("e => e.scrollHeight - e.scrollTop - e.clientHeight") <= 4)
    assert dialog.bounding_box() == before

    # A finished entry offers Close instead of Continue in background.
    show(output=text, finished=True, status=0, state="done")
    expect(running).to_have_count(0)
    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_have_count(0)
