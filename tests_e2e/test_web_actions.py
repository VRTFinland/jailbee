"""First browser action through the real app socket and fake state source."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, ActionQuestionResolved
from tests.web_fakes import snapshot, wait_until
from tests_e2e.flows import log_in_with_pin, open_notifications
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_more_snapshot_submenu_uses_cli_question_over_real_socket(
    make_server: Callable[..., E2EServer], page: Page, profile: str
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["snapshot restore"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Snapshots", exact=True).click()
    page.get_by_role("menuitem", name="Restore snapshot…", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    assert request.argv == ["snapshot", "restore", "alpha-one"]
    source = server.snapshots.only
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="awaiting",
    )
    source.questions[request.entry_id] = ActionQuestion(
        request.entry_id,
        1,
        Prompt(1, "confirm", "Restore alpha-one?", default=False, destructive=True),
        True,
    )
    server.push(snapshot("alpha-one"))
    question = page.get_by_role("dialog", name="Command question", exact=True)
    expect(question).to_contain_text("Restore alpha-one?")
    question.get_by_role("button", name="Cancel", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (request.entry_id, 1, None)


def test_phone_restarts_from_card_and_observes_completion(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    assert request.argv == ["restart", "alpha-one"]
    assert request.transport == "web"
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
    )
    server.snapshots.only.entries[entry.entry_id] = entry
    server.push(snapshot("alpha-one"))
    trigger = page.locator("button.quick-trigger")
    expect(trigger).to_have_attribute("aria-label", "Quick settings, 1 running")
    expect(trigger.locator(".menu-button-ring")).to_be_visible()
    server.snapshots.only.entries[entry.entry_id] = replace(
        entry, finished=True, status=0, state="done"
    )
    server.push(snapshot("alpha-one"))
    expect(trigger).to_have_attribute("aria-label", "Quick settings, 1 finished")
    expect(trigger.locator(".menu-button-ring")).to_have_count(0)
    expect(trigger.locator('.menu-button-dot[data-severity="info"]')).to_be_visible()
    # No transient toast: completion is on the menu button and in the sheet.
    expect(page.get_by_text("restart alpha-one completed")).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_show_diff_opens_expanded_safe_output(
    make_server: Callable[..., E2EServer],
    page: Page,
    profile: str,
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Show diff (git diff)", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    assert request.argv == ["git", "diff", "alpha-one"]
    source = server.snapshots.only
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        output=(
            "diff --git a/file b/file\n--- a/file\n+++ b/file\n"
            "@@ -1 +1 @@\n-old\n+<script>literal</script>\n"
        ),
    )
    source.entries[entry.entry_id] = entry
    server.push(snapshot("alpha-one"))
    dialog = page.get_by_role("dialog", name="git diff alpha-one", exact=True)
    expect(dialog).to_be_visible()
    output = dialog.get_by_label("Output for git diff alpha-one", exact=True)
    expect(output).to_contain_text("diff --git")
    expect(output.locator(".ui-output-added")).to_have_text("+<script>literal</script>")
    expect(output.locator("script")).to_have_count(0)
    if profile == "eink":
        expect(output.locator(".ui-output-added")).to_have_css("color", "rgb(0, 0, 0)")
        expect(output).to_have_css("background-color", "rgb(255, 255, 255)")
    source.entries[entry.entry_id] = replace(entry, output=entry.output + "+another line\n")
    server.push(snapshot("alpha-one"))
    if profile == "eink":
        expect(dialog.get_by_role("button", name="New output - update", exact=True)).to_be_visible()
        expect(output).not_to_contain_text("another line")
        dialog.get_by_role("button", name="New output - update", exact=True).click()
    expect(output).to_contain_text("another line")
    dialog.get_by_role("button", name="Continue in background", exact=True).click()
    expect(dialog).to_have_count(0)
    open_notifications(page).get_by_role(
        "button", name="Log for git diff alpha-one", exact=True
    ).click()
    expect(
        page.get_by_role("dialog", name="git diff alpha-one").get_by_label(
            "Output for git diff alpha-one", exact=True
        )
    ).to_contain_text("diff --git")


def test_expanded_output_follows_real_overflow_after_append(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Show diff (git diff)", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    source = server.snapshots.only
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        output="".join(f"+initial line {index}\n" for index in range(200)),
    )
    source.entries[entry.entry_id] = entry
    server.push(snapshot("alpha-one"))
    dialog = page.get_by_role("dialog", name="git diff alpha-one", exact=True)
    output = dialog.get_by_label("Output for git diff alpha-one", exact=True)
    expect(output).to_contain_text("initial line 199")
    assert output.evaluate("el => el.scrollHeight > el.clientHeight")
    page.wait_for_function(
        "el => el.scrollTop > 0 && el.scrollHeight - el.clientHeight - el.scrollTop <= 1",
        arg=output.element_handle(),
    )
    output.evaluate("el => { el.scrollTop = 0 }")
    source.entries[entry.entry_id] = replace(
        entry, output=entry.output + "".join(f"+appended line {index}\n" for index in range(200))
    )
    server.push(snapshot("alpha-one"))
    expect(output).to_contain_text("appended line 199")
    page.wait_for_function(
        "el => el.scrollTop > 0 && el.scrollHeight - el.clientHeight - el.scrollTop <= 1",
        arg=output.element_handle(),
    )


def test_action_host_policy_refusal_is_a_failed_notification(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])
        )
    )
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    server.snapshots.only.rejected[request.entry_id] = "Command refused by remote.web.commands"
    server.push(snapshot("alpha-one"))
    trigger = page.locator("button.quick-trigger")
    expect(trigger.locator('.menu-button-dot[data-severity="failed"]')).to_be_visible()
    expect(page.locator(".action-announcer[aria-live=polite]")).to_have_text(
        "Action refused: Command refused by remote.web.commands"
    )
    sheet = open_notifications(page)
    expect(sheet).to_contain_text("Command refused by remote.web.commands")
    expect(page.get_by_text("restart alpha-one completed", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Close notifications").click()
    expect(sheet).to_be_hidden()
    expect(trigger).to_be_focused()


def test_card_selection_runs_one_bulk_batch_through_real_socket(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])
        )
    )
    server.push(snapshot("alpha-one", "alpha-two"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    # The card snapshot arrives before its policy-filtered action menu.
    expect(page.get_by_role("button", name="Actions for alpha-one", exact=True)).to_be_visible()
    first = page.locator('[data-container="alpha-one"] .list-row-link')
    second = page.locator('[data-container="alpha-two"] .list-row-link')
    first.click(modifiers=["Control"])
    second.click()
    bar = page.get_by_role("toolbar", name="Selected containers")
    expect(bar).to_contain_text("2 selected")
    assert page.url.split("#", 1)[-1] == "/"
    bar.get_by_role("button", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.batches))
    assert len(server.snapshots.only.batches) == 1
    requests = server.snapshots.only.batches[0].requests
    assert [request.argv for request in requests] == [
        ["restart", "alpha-one", "--background"],
        ["restart", "alpha-two", "--background"],
    ]
    assert all(
        request.transport == "web" and request.owner_id == server.snapshots.only.dashboard_id
        for request in requests
    )
    for request in requests:
        server.snapshots.only.entries[request.entry_id] = ActionEntry(
            request.entry_id,
            request.argv,
            request.cwd,
            request.target,
            request.origin,
            request.transport,
            request.repo_root,
            request.prefix,
            finished=True,
            state="done",
            status=0,
        )
    server.push(snapshot("alpha-one", "alpha-two", seq=2))
    page.get_by_role("button", name="Close selection", exact=True).click()
    expect(bar).to_have_count(0)
    queue = open_notifications(page)
    expect(queue.get_by_text("done · alpha-one", exact=True)).to_be_visible()
    expect(queue.get_by_text("done · alpha-two", exact=True)).to_be_visible()


def test_default_policy_offers_card_actions_without_an_idle_notification_mark(
    server: E2EServer, page: Page
) -> None:
    # remote.web defaults to commands.mode full, as remote.ssh does.
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    menu = page.get_by_role("menu")
    # More than the Files and Sessions views that a disabled policy leaves.
    expect(menu.get_by_role("menuitem").nth(2)).to_be_visible()
    page.keyboard.press("Escape")
    # An empty queue marks nothing on the ⋮ menu button.
    expect(page.locator(".menu-button-dot, .menu-button-ring")).to_have_count(0)


def test_disabled_policy_leaves_only_views_in_the_card_menu(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="disabled"))
    )
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.locator('[data-container="alpha-one"]')).to_be_visible()
    # Commands are off, but the card menu stays: it holds the browser views
    # (Files moved into it), and nothing else.
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    menu = page.get_by_role("menu")
    expect(menu.get_by_role("menuitem")).to_have_text(["Files", "Sessions"])
    page.keyboard.press("Escape")
    expect(page.locator(".menu-button-dot, .menu-button-ring")).to_have_count(0)


def test_phone_menu_button_marks_actions_and_stays_on_screen(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    page.set_viewport_size({"width": 360, "height": 800})
    log_in_with_pin(page, server.url, server.pin.current)
    # The page's snapshot source is made when its socket connects, after login.
    wait_until(lambda: bool(server.snapshots.made))
    for entry_id, state in ((1, "running"), (2, "running"), (3, "failed")):
        server.snapshots.only.entries[entry_id] = ActionEntry(
            entry_id,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "terminal-id",
            "none",
            "/repos/alpha",
            "alpha",
            state=state,  # type: ignore[arg-type]  # loop literal widens to str
            finished=state != "running",
        )
    server.push(snapshot("alpha-one"))
    trigger = page.locator("button.quick-trigger")
    expect(trigger.locator(".menu-button-ring")).to_be_visible()
    # A failure outranks the running ring in the unread dot.
    expect(trigger.locator('.menu-button-dot[data-severity="failed"]')).to_be_visible()
    box = trigger.bounding_box()
    assert box is not None and box["x"] + box["width"] <= 360, box
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    sheet = open_notifications(page)
    expect(sheet.get_by_role("button", name="Running 2", exact=True)).to_be_visible()
    expect(sheet.get_by_role("button", name="Failed 1", exact=True)).to_be_visible()


@pytest.mark.parametrize("cancel", [False, True], ids=["answered", "cancelled"])
def test_phone_command_question_answer_or_cancel(
    make_server: Callable[..., E2EServer],
    page: Page,
    cancel: bool,
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for alpha-one", exact=True).click()
    page.get_by_role("menuitem", name="Restart", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="awaiting",
    )
    source = server.snapshots.only
    source.entries[entry.entry_id] = entry
    source.questions[entry.entry_id] = ActionQuestion(
        entry.entry_id, 1, Prompt(1, "text", "New name?", default="old")
    )
    server.push(snapshot("alpha-one"))
    dialog = page.get_by_role("dialog", name="Command question", exact=True)
    expect(dialog).to_be_visible()
    if cancel:
        dialog.get_by_role("button", name="Cancel", exact=True).click()
    else:
        dialog.get_by_role("textbox", name="New name?", exact=True).fill("renamed")
        dialog.get_by_role("button", name="Answer", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers == [(entry.entry_id, 1, None if cancel else "renamed")]
    source.questions.clear()
    source.resolutions.append(ActionQuestionResolved(entry.entry_id, 1, "other-dashboard"))
    server.push(snapshot("alpha-one"))
    expect(dialog).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280], ids=["sheet", "drawer"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_shared_queue_layout_live_output_and_finished_dismissal(
    make_server: Callable[..., E2EServer],
    page: Page,
    width: int,
    profile: str,
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": width, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    expect(page.get_by_role("button", name="Actions for alpha-one", exact=True)).to_be_visible()
    source = server.snapshots.only
    entry = ActionEntry(
        9223372036854775807,
        ["restart", "alpha-one"],
        "/repos/alpha",
        "alpha-one",
        "terminal-id",
        "none",
        "/repos/alpha",
        "alpha",
        output="first\n",
    )
    source.entries[entry.entry_id] = entry
    source.entries[2] = replace(
        entry, entry_id=2, argv=["stop", "alpha-one"], finished=True, state="done", output=""
    )
    server.push(snapshot("alpha-one"))
    queue = open_notifications(page)
    expect(queue.get_by_text("restart alpha-one", exact=True)).to_be_visible()
    expect(queue.get_by_text("stop alpha-one", exact=True)).to_be_visible()
    page.wait_for_function(
        "() => { const el = document.querySelector("
        '\'[role="dialog"][aria-label="Notifications"]\'); '
        "return getComputedStyle(el).transform === 'none'; }"
    )
    box = queue.bounding_box()
    assert box is not None
    if width == 390:
        # A bottom sheet on a phone, a side sheet on a desktop.
        assert abs(box["width"] - width) < 2 and abs(box["y"] + box["height"] - 844) < 2
    else:
        assert box["x"] > width / 2 and abs(box["y"]) < 2
    if profile == "eink":
        expect(queue).to_have_css("animation-duration", "0s")
    chips = queue.get_by_role("group", name="Filter notifications", exact=True)
    chips.get_by_role("button", name="Running 1", exact=True).click()
    expect(queue.get_by_text("stop alpha-one", exact=True)).to_have_count(0)
    expect(queue.get_by_text("restart alpha-one", exact=True)).to_be_visible()
    chips.get_by_role("button", name="Failed 0", exact=True).click()
    expect(queue.get_by_text("Nothing here.", exact=True)).to_be_visible()
    chips.get_by_role("button", name="All", exact=True).click()
    queue.get_by_role("button", name="Log for restart alpha-one", exact=True).click()
    expect(queue).to_have_count(0)
    log = page.get_by_role("dialog", name="restart alpha-one", exact=True)
    output = log.get_by_label("Output for restart alpha-one", exact=True)
    source.entries[entry.entry_id] = replace(entry, output="first\nsecond\n")
    server.push(snapshot("alpha-one"))
    if profile == "eink":
        expect(log.get_by_role("button", name="New output - update", exact=True)).to_be_visible()
        expect(output).to_have_text("first\n")
        log.get_by_role("button", name="New output - update", exact=True).click()
    expect(output).to_have_text("first\nsecond\n")
    log.get_by_role("button", name="Continue in background", exact=True).click()
    queue = open_notifications(page)
    queue.get_by_role("button", name="Dismiss stop alpha-one", exact=True).click()
    wait_until(lambda: 2 not in source.entries)
    expect(queue.get_by_role("button", name="Dismiss stop alpha-one", exact=True)).to_have_count(0)
    source.entries[entry.entry_id] = replace(
        entry, output="first\nsecond\n", finished=True, state="done"
    )
    server.push(snapshot("alpha-one"))
    expect(queue.get_by_role("button", name="Clear finished", exact=True)).to_be_enabled()
    queue.get_by_role("button", name="Clear finished", exact=True).click()
    wait_until(lambda: not source.entries)
    expect(queue.get_by_text("No notifications.", exact=True)).to_be_visible()
    queue.get_by_role("button", name="Close notifications", exact=True).click()
    expect(queue).to_have_count(0)
