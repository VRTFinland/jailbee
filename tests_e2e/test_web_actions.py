"""First browser action through the real app socket and fake state source."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, WebSocketRoute, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.prompt_channel import Prompt, WireOption
from jailbee.state_service.action_notifications import action_key
from jailbee.state_service.protocol import (
    ActionEntry,
    ActionQuestion,
    ActionQuestionResolved,
    DismissBatchReply,
    MemberProgress,
    UserNotification,
)
from tests.load_env import scaled
from tests.web_fakes import START, container, repo_group, snapshot, snapshot_of, wait_until
from tests_e2e.flows import (
    card_body,
    choose_row_action,
    log_in_with_pin,
    long_press_card,
    open_notifications,
    show_container_cards,
    wait_for_browser_event,
)
from tests_e2e.server import E2EServer


def test_container_actions_button_meets_card_right_edge(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["snapshot restore"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    card = page.locator('[data-container="alpha-one"]')
    button = card.get_by_role("button", name="Actions for one", exact=True)
    expect(button).to_be_visible()
    card_box = card.bounding_box()
    button_box = button.bounding_box()
    assert card_box is not None and button_box is not None
    inset = card.evaluate("""el => {
        const style = getComputedStyle(el);
        return (parseFloat(style.paddingRight) + parseFloat(style.borderRightWidth))
            * el.currentCSSZoom;
    }""")
    right_gap = card_box["x"] + card_box["width"] - button_box["x"] - button_box["width"]
    assert right_gap == pytest.approx(inset, abs=1)


@pytest.mark.parametrize("width", [390, 1280], ids=["sheet", "drawer"])
def test_notification_actions_button_meets_card_right_edge(
    make_server: Callable[..., E2EServer], page: Page, width: int
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 844})
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only
    source.entries[77] = ActionEntry(
        77,
        ["restart", "alpha-one"],
        "/repos/alpha",
        "alpha-one",
        "terminal-id",
        "none",
        "/repos/alpha",
        "alpha",
        state="running",
        started_at=START,
    )
    server.push(snapshot("alpha-one"))
    sheet = open_notifications(page)
    row = sheet.locator(".notification-row").filter(has_text="restart one")
    timestamp = row.locator("time")
    expect(timestamp).to_be_visible()
    expect(timestamp).to_have_attribute("datetime", START.isoformat().replace("+00:00", "Z"))
    assert timestamp.get_attribute("title") == page.evaluate(
        "at => new Date(at).toLocaleString()", START.isoformat()
    )
    timestamp.hover()
    assert timestamp.inner_text()
    button = row.locator(".row-controls").get_by_role("button", name="Show log: restart one")
    expect(button).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('[aria-label=Notifications]').getAnimations().length === 0"
    )
    card_box, button_box = row.bounding_box(), button.bounding_box()
    assert card_box is not None and button_box is not None
    assert abs(card_box["x"] + card_box["width"] - button_box["x"] - button_box["width"]) <= 2


def test_phone_creates_container_from_repository_menu(
    make_server: Callable[..., E2EServer], page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.web.routes import new_container_routes

    monkeypatch.setattr(
        new_container_routes,
        "_branch_choices",
        lambda _group: new_container_routes.BranchChoices(
            default_branch="dev", branches=("dev", "release")
        ),
    )
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 360, "height": 720})
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    page.get_by_role("button", name="Actions for repository alpha", exact=True).click()
    page.get_by_role("menuitem", name="New container…", exact=True).click()
    dialog = page.get_by_role("dialog", name="New container", exact=True)
    branch = dialog.get_by_role("textbox", name="New branch", exact=True)
    base = dialog.get_by_role("combobox", name="Base branch", exact=True)
    expect(base).to_have_value("dev")
    expect(branch).to_be_in_viewport()
    expect(base).to_be_in_viewport()
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
    branch.fill("fresh")
    base.fill("release")
    dialog.get_by_role("button", name="Create", exact=True).click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    (request,) = source.runs
    assert request.argv == ["new", "--background", "--", "fresh", "release"]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="running",
    )
    server.push(snapshot("alpha-one", seq=2))
    expect(dialog).to_have_count(0)
    expect(page.get_by_label("Action feedback").get_by_text("Running…", exact=True)).to_be_visible()
    source.entries[request.entry_id] = replace(
        source.entries[request.entry_id], state="done", finished=True, status=0
    )
    server.push(
        snapshot_of(
            repo_group(
                "alpha",
                container("alpha-one"),
                container(
                    "alpha-fresh", state="—", job_kind="create", job_live=True, job_phase="cloning"
                ),
            ),
            seq=2,
        )
    )
    expect(dialog).to_have_count(0)
    expect(page.locator('[data-container="alpha-fresh"]').get_by_role("status")).to_have_text(
        "Creating · cloning"
    )


def test_repository_credential_group_completes_command_question(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["account group set"]),
            credential_groups=True,
        )
    )
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for repository alpha", exact=True).click()
    page.get_by_role("menuitem", name="Credential group…", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    source = server.snapshots.only
    request = source.runs[-1]
    assert request.argv == ["account", "group", "set"]
    assert request.cwd == "/repos/alpha"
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
    source.entries[entry.entry_id] = entry
    source.questions[entry.entry_id] = ActionQuestion(
        entry.entry_id,
        1,
        Prompt(
            1,
            "choose_one",
            "Select credential group:",
            options=(
                WireOption("personal", "personal", "personal"),
                WireOption("none", "none — no group", "none — no group"),
            ),
        ),
        True,
    )
    server.push(snapshot("alpha-one", seq=2))
    question = page.locator("[role=dialog][data-command-surface]")
    expect(question).to_contain_text("Select credential group:")
    question.get_by_role("radio", name="personal", exact=True).check()
    question.get_by_role("button", name="OK", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (entry.entry_id, 1, "personal")
    source.questions.clear()
    source.resolutions.append(ActionQuestionResolved(entry.entry_id, 1, "web"))
    source.entries[entry.entry_id] = replace(
        entry,
        finished=True,
        state="done",
        status=0,
        output="This repo now uses group `personal`.\n",
    )
    server.push(snapshot("alpha-one", seq=3))
    expect(question).to_have_count(0)
    queue = open_notifications(page)
    expect(queue.get_by_text("done · alpha", exact=True)).to_be_visible()
    choose_row_action(queue, "account group set", "Show log")
    expect(page.get_by_text("This repo now uses group `personal`.", exact=True)).to_be_visible()
    # The current card schema has no credential-group field; completion/output
    # is the browser's observable result, not a fabricated card annotation.


def test_cancel_question_closes_immediately_and_shows_cancelled(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    held: list[tuple[WebSocketRoute, str | bytes]] = []
    attention_processed = False
    barrier_id = "test-menu-attention"

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        selected = False

        def forward(message: str | bytes) -> None:
            nonlocal selected
            data = json.loads(message)
            if data["type"] == "run_menu_item":
                selected = True
            if (
                selected
                and data["type"] == "question_attention"
                and data["overlay"] == "none"
                and not held
            ):
                held.append((upstream, message))
                # The socket receive loop applies earlier attention frames before
                # dispatching this details request; its reply is kept off the page.
                upstream.send(
                    json.dumps(
                        {
                            "type": "container_details",
                            "v": data["v"],
                            "request_id": barrier_id,
                            "name": "alpha-one",
                        }
                    )
                )
            else:
                upstream.send(message)

        def backward(message: str | bytes) -> None:
            nonlocal attention_processed
            if json.loads(message).get("request_id") == barrier_id:
                attention_processed = True
            else:
                route.send(message)

        route.on_message(forward)
        upstream.on_message(backward)

    # Hold the menu-close report while the command asks its first question.
    page.route_web_socket("**/api/ws", connect)
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    page.get_by_role("menuitem", name="Snapshots", exact=True).click()
    page.get_by_role("menuitem", name="Restore snapshot…", exact=True).click()
    expect(page.get_by_role("menu")).to_have_count(0)
    wait_for_browser_event(page, lambda: attention_processed, "server attention barrier")
    wait_until(lambda: bool(server.snapshots.only.runs))
    source = server.snapshots.only
    request = source.runs[-1]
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
    source.entries[entry.entry_id] = entry
    source.questions[entry.entry_id] = ActionQuestion(
        entry.entry_id, 1, Prompt(1, "confirm", "Proceed?"), True
    )
    server.push(snapshot("alpha-one"))
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_contain_text("Proceed?")
    upstream, message = held[0]
    upstream.send(message)
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).to_have_count(0)
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (entry.entry_id, 1, None)
    source.questions.clear()
    source.entries[entry.entry_id] = replace(
        entry, state="cancelled", finished=True, cancelled=True, status=1
    )
    server.push(snapshot("alpha-one"))
    queue = open_notifications(page)
    expect(queue.get_by_text("Cancelled · one", exact=True)).to_be_visible()


@pytest.mark.parametrize("layout", ["cards", "list"])
def test_repository_egress_opens_rules_without_background_command(
    make_server: Callable[..., E2EServer], page: Page, layout: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 844})
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    if layout == "cards":
        show_container_cards(page)
        surface = page.get_by_role("main")
    else:
        surface = page.get_by_role("table", name="Containers")
    # The login page returns before the dashboard's socket opens the source.
    wait_until(lambda: bool(server.snapshots.made))
    server.snapshots.only.view_rows["egress"] = [
        {"entry": "repo.example", "source": "repo", "redundant": False},
    ]
    surface.get_by_role("button", name="Actions for repository alpha", exact=True).click()
    page.get_by_role("menuitem", name="Network", exact=True).click()
    page.get_by_role("menu", name="Network", exact=True).get_by_role(
        "menuitem", name="Egress…", exact=True
    ).click()
    panel = page.get_by_role("dialog", name="Egress for repository alpha", exact=True)
    expect(panel).to_be_visible()
    expect(panel).to_contain_text("repo.example")
    expect(panel.get_by_role("button", name="Add rule")).to_have_count(0)
    assert server.snapshots.only.view_queries[-1][1] == "repo:alpha"
    assert not server.snapshots.only.runs


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_snapshot_submenu_uses_cli_question_over_real_socket(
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
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    page.get_by_role("menuitem", name="Snapshots", exact=True).click()
    page.get_by_role("menuitem", name="Restore snapshot…", exact=True).click()
    expect(page.get_by_role("menu")).to_have_count(0)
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
    question = page.locator("[role=dialog][data-command-surface]")
    expect(question).to_contain_text("Restore alpha-one?")
    expect(question.get_by_role("button", name="Maximize dialog")).to_have_count(0)
    box = question.bounding_box()
    assert box is not None and box["y"] == 0 and box["height"] == 844
    expect(question.get_by_role("button", name="Yes", exact=True)).to_be_visible()
    expect(question.get_by_role("button", name="No", exact=True)).to_be_visible()
    expect(question.get_by_role("button", name="Answer", exact=True)).to_have_count(0)
    question.get_by_role("button", name="Cancel", exact=True).click()
    wait_until(lambda: bool(source.answers))
    assert source.answers[-1] == (request.entry_id, 1, None)


@pytest.mark.parametrize("width", [390, 1280])
def test_merge_opens_only_its_command_question(
    make_server: Callable[..., E2EServer], page: Page, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
    page.get_by_role("menuitem", name="Merge this container into…", exact=True).click()
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_have_count(0)
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[-1]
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
        request.entry_id, 1, Prompt(1, "confirm", "Merge now?"), True
    )
    server.push(snapshot("alpha-one", seq=2))
    expect(dialog).to_contain_text("Merge now?")
    expect(dialog).not_to_contain_text("Waiting for command to start")
    normal = dialog.bounding_box()
    assert normal is not None
    maximize = dialog.get_by_role("button", name="Maximize dialog")
    if width == 390:
        assert normal == {"x": 0, "y": 0, "width": 390, "height": 844}
        expect(maximize).to_have_count(0)
        return
    # The question opened by itself: its key guard ends before keys count.
    expect(dialog.locator("[data-keys-guarded]")).to_have_count(0)
    # The control is in the normal Tab order, not a pointer-only affordance.
    dialog.get_by_role("button", name="Later question").focus()
    page.keyboard.press("Shift+Tab")
    expect(maximize).to_be_focused()
    page.keyboard.press("Enter")
    restore = dialog.get_by_role("button", name="Restore dialog size")
    expect(restore).to_be_focused()
    expanded = dialog.bounding_box()
    assert expanded is not None
    assert expanded["width"] > normal["width"] and expanded["height"] > normal["height"]
    page.keyboard.press("Enter")
    expect(maximize).to_be_focused()
    assert dialog.bounding_box() == normal


def test_confirmed_merge_returns_to_background_and_asks_again(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
    page.get_by_role("menuitem", name="Merge this container into…", exact=True).click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    request = source.runs[-1]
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
        request_id=request.request_id,
    )
    source.entries[entry.entry_id] = entry
    source.questions[entry.entry_id] = ActionQuestion(
        entry.entry_id,
        1,
        Prompt(
            1,
            "choose_many",
            "Select containers to merge INTO (each takes every source):",
            (WireOption("0", "two", "two"),),
        ),
        True,
    )
    server.push(snapshot("alpha-one", seq=2))
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_contain_text("Select containers to merge INTO")
    dialog.get_by_role("checkbox", name="two", exact=True).check()
    dialog.get_by_role("button", name="OK", exact=True).click()
    wait_until(lambda: bool(source.answers))
    expect(dialog).to_contain_text("Select containers to merge INTO")
    source.resolutions.append(ActionQuestionResolved(entry.entry_id, 1, "web"))
    source.questions.clear()
    source.entries[entry.entry_id] = replace(entry, state="running", merge_targets=["two"])
    server.push(snapshot("alpha-one", seq=3))
    expect(dialog).to_have_count(0)
    card = page.locator('[data-container="alpha-one"]')
    expect(card.get_by_role("status")).to_have_text("Merging into two…")
    button = card.get_by_role("button", name="Actions for one, Merging into two…")
    expect(button.locator(".menu-button-ring")).to_have_count(0)
    source.questions[entry.entry_id] = ActionQuestion(
        entry.entry_id, 2, Prompt(2, "confirm", "Merge now?"), True
    )
    source.entries[entry.entry_id] = replace(entry, state="awaiting")
    server.push(snapshot("alpha-one", seq=4))
    expect(dialog).to_contain_text("Merge now?")
    dialog.get_by_role("button", name="Yes", exact=True).click()
    wait_until(lambda: source.answers[-1] == (entry.entry_id, 2, True))
    source.resolutions.append(ActionQuestionResolved(entry.entry_id, 2, "web"))
    source.questions.clear()
    source.entries[entry.entry_id] = replace(entry, state="done", finished=True, status=0)
    server.push(snapshot("alpha-one", seq=5))
    expect(dialog).to_have_count(0)
    expect(card.get_by_role("status")).to_have_count(0)
    sheet = open_notifications(page)
    expect(sheet.get_by_text("done · one", exact=True)).to_be_visible()


def test_merge_with_a_slow_menu_build_stays_in_background_without_a_timeout_notice(
    make_server: Callable[..., E2EServer], page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#226: menus build off the socket's receive loop, and a run is acknowledged
    at once. A menu build slower than the old 6 s browser timer never opens a
    progress dialog or writes a timeout notice; the run shows up once."""
    from jailbee.web.actions import BrowserActions

    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    build = BrowserActions.menus
    building, release = threading.Event(), threading.Event()

    def slow_build(actions: BrowserActions) -> object:
        building.set()
        assert release.wait(scaled(15)), "menu rebuild was not released"
        return build(actions)

    monkeypatch.setattr(BrowserActions, "menus", slow_build)
    page.clock.install()
    server.push(snapshot("alpha-one", seq=2))
    try:
        wait_until(building.is_set)
        page.get_by_role("button", name="Actions for one", exact=True).click()
        page.get_by_role("menuitem", name="Git & PR", exact=True).click()
        page.get_by_role("menuitem", name="Merge this container into…", exact=True).click()
        wait_until(lambda: bool(server.snapshots.only.runs))
        page.clock.run_for(7_000)
        dialog = page.locator("[role=dialog][data-command-surface]")
        expect(dialog).to_have_count(0)
        expect(page.get_by_text("timed out")).to_have_count(0)
    finally:
        release.set()
    request = server.snapshots.only.runs[-1]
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
        state="awaiting",
    )
    source.entries[request.entry_id] = entry
    source.questions[request.entry_id] = ActionQuestion(
        request.entry_id, 1, Prompt(1, "confirm", "Merge now?"), True
    )
    server.push(snapshot("alpha-one"))
    expect(dialog).to_contain_text("Merge now?")
    expect(dialog).not_to_contain_text("Waiting for command to start")
    dialog.get_by_role("button", name="Yes", exact=True).click()
    wait_until(lambda: bool(source.answers))
    source.questions.pop(request.entry_id)
    source.entries[request.entry_id] = replace(entry, finished=True, status=0, state="done")
    server.push(snapshot("alpha-one"))
    expect(dialog).to_have_count(0)
    sheet = open_notifications(page)
    assert request.argv[0] == "merge"
    # One row for the one run (titled by the verb and the short container name).
    expect(sheet.get_by_role("button", name="Dismiss merge one", exact=True)).to_have_count(1)
    expect(sheet.get_by_text("timed out")).to_have_count(0)
    assert len(source.runs) == 1


def test_creating_container_destroy_confirms_once_before_dispatch(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["destroy"])
        )
    )
    server.push(snapshot_of(repo_group("alpha", container("alpha-one", state="Creating"))))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)

    def select_destroy() -> None:
        page.get_by_role("button", name="Actions for one", exact=True).click()
        lifecycle = page.get_by_role("menuitem", name="Lifecycle", exact=True)
        if lifecycle.count():
            lifecycle.click()
        page.get_by_role("menuitem", name="Destroy", exact=True).click()

    select_destroy()
    dialog = page.get_by_role("dialog", name="Destroy one?")
    expect(dialog).to_be_visible()
    assert not server.snapshots.only.runs
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).not_to_be_visible()
    assert not server.snapshots.only.runs

    select_destroy()
    dialog.get_by_role("button", name="Destroy", exact=True).click()
    expect(dialog).not_to_be_visible()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert [r.argv for r in server.snapshots.only.runs] == [
        ["destroy", "alpha-one", "--force", "--background"]
    ]
    expect(page.get_by_role("dialog", name="Command question")).not_to_be_visible()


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
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    server.snapshots.only.user_notifications["existing-failure"] = UserNotification(
        key="existing-failure",
        type="action_failed",
        container="alpha-one",
        session=None,
        title="An earlier action failed",
        body=None,
        created_at=datetime.now(UTC),
        prefix="alpha",
    )
    server.push(snapshot("alpha-one"))
    expect(page).to_have_title("(1) JailBee")
    page.goto(f"{server.url}/#/settings")
    success_toast = page.get_by_role("switch", name="Successful actions Toast", exact=True)
    expect(success_toast).to_have_attribute("aria-checked", "false")
    success_toast.click()
    expect(success_toast).to_have_attribute("aria-checked", "true")
    page.goto(f"{server.url}/#/")
    page.get_by_role("button", name="Actions for one", exact=True).click()
    # Restart and Restart with… form the terminal's Lifecycle group.
    page.get_by_role("menuitem", name="Lifecycle", exact=True).click()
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
    card = page.get_by_role("button", name="Actions for one", exact=True)
    server.push(snapshot("alpha-one"))
    expect(card.locator(".menu-button-ring")).to_have_count(0)
    expect(page.get_by_role("status").filter(has_text="restart alpha-one")).to_be_visible()
    toast = page.get_by_label("Action feedback")
    trigger = page.locator("button.quick-trigger")
    expect(trigger).to_have_attribute("aria-label", "Quick settings, 1 running, 1 failed")
    expect(page).to_have_title("(1) JailBee")
    expect(trigger.locator(".menu-button-ring")).to_be_visible()
    progress = page.get_by_role("dialog", name="Restart one", exact=True)
    expect(toast).to_contain_text("Running…")
    expect(progress).to_have_count(0)
    server.snapshots.only.entries[entry.entry_id] = replace(
        entry, finished=True, status=0, state="done"
    )
    server.push(snapshot("alpha-one"))
    expect(page).to_have_title("(1) JailBee")
    expect(trigger.locator(".menu-button-ring")).to_have_count(0)
    expect(
        page.get_by_role("button", name="Actions for one", exact=True).locator(".menu-button-ring")
    ).to_have_count(0)
    expect(trigger.locator(".menu-button-dot")).to_have_count(1)
    expect(toast).to_contain_text("Done")
    toast.get_by_role("button", name="Show output", exact=True).click()
    expect(progress).to_contain_text("$ jb restart alpha-one")
    expect(progress.get_by_role("button", name="Close", exact=True)).to_be_visible()


def test_stopped_container_start_toast_is_local_and_failure_log_survives_reload(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["start"])
        )
    )
    stopped = container("alpha-one", state="Stopped")
    server.push(snapshot_of(repo_group("alpha", stopped)))
    log_in_with_pin(page, server.url, server.pin.current)
    other = page.context.new_page()
    try:
        other.goto(page.url)
        card = page.get_by_role("button", name="Actions for one", exact=True)
        expect(other.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
        page.bring_to_front()
        card.click()
        page.get_by_role("menuitem", name="Lifecycle", exact=True).click()
        page.get_by_role("menuitem", name="Start", exact=True).click()
        source = server.snapshots.only
        wait_until(lambda: bool(source.runs))
        (request,) = source.runs
        assert request.argv == ["start", "alpha-one"]
        expect(page.get_by_role("button", name="Actions for one, working")).to_be_visible()
        entry = ActionEntry(
            request.entry_id,
            request.argv,
            request.cwd,
            request.target,
            request.origin,
            "web",
            request.repo_root,
            request.prefix,
            request_id=request.request_id,
        )
        source.entries[entry.entry_id] = entry
        server.push(snapshot_of(repo_group("alpha", stopped), seq=2))
        expect(other.locator("button.quick-trigger")).to_have_attribute(
            "aria-label", "Quick settings, 1 running"
        )
        running = page.get_by_label("Action feedback").locator(".toast")
        expect(running).to_have_attribute("data-kind", "running")
        running.evaluate("el => el.dataset.startedHere = 'yes'")
        expect(page.locator("[role=dialog][data-command-surface]")).to_have_count(0)
        expect(other.get_by_label("Action feedback").locator(".toast")).to_have_count(0)
        source.entries[entry.entry_id] = replace(
            entry, state="failed", status=1, finished=True, output="Start failed: fixture"
        )
        server.push(snapshot_of(repo_group("alpha", stopped), seq=3))
        expect(running).to_have_attribute("data-kind", "failed")
        expect(running).to_have_attribute("data-started-here", "yes")
        running.get_by_role("button", name="Close notification").click()
        page.reload()
        choose_row_action(open_notifications(page), "start one", "Show log")
        expect(page.locator("[role=dialog][data-command-surface]")).to_contain_text(
            "Start failed: fixture"
        )
    finally:
        other.close()


def test_fast_job_log_opens_immediately_and_stays_open(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["job log"])
        )
    )
    box = container("alpha-one", job_kind="create", job_live=True, job_phase="cloning")
    server.push(snapshot_of(repo_group("alpha", box)))
    log_in_with_pin(page, server.url, server.pin.current)
    open_notifications(page).locator(".row-controls").get_by_role(
        "button", name="Show log: one", exact=True
    ).click()
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_contain_text("Waiting for command to start")
    source = server.snapshots.only
    wait_until(lambda: bool(source.runs))
    (request,) = source.runs
    assert request.argv == ["job", "log", "--follow", "alpha-one"]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        state="done",
        finished=True,
        status=0,
        output="Completed while opening the log.",
    )
    server.push(snapshot_of(repo_group("alpha", box), seq=2))
    expect(dialog).to_contain_text("Completed while opening the log.")
    expect(dialog.get_by_role("button", name="Close", exact=True)).to_be_visible()
    expect(page.get_by_label("Action feedback").locator(".toast")).to_have_count(0)


def test_action_log_maximize_is_remembered(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 1000, "height": 800})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
    page.get_by_role("menuitem", name="Show diff (git diff)", exact=True).click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    request = server.snapshots.only.runs[0]
    server.snapshots.only.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
    )
    server.push(snapshot("alpha-one"))
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_be_visible()
    expect(dialog).to_have_attribute("data-size", "normal")
    dialog.get_by_role("button", name="Maximize dialog", exact=True).click()
    expect(dialog).to_have_attribute("data-size", "maximized")
    dialog.get_by_role("button", name="Continue in background", exact=True).click()
    choose_row_action(open_notifications(page), "git diff one", "Show log")
    expect(dialog).to_have_attribute("data-size", "maximized")
    page.reload()
    choose_row_action(open_notifications(page), "git diff one", "Show log")
    expect(dialog).to_have_attribute("data-size", "maximized")
    dialog.get_by_role("button", name="Restore dialog size", exact=True).click()
    expect(dialog).to_have_attribute("data-size", "normal")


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
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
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
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_be_visible()
    output = dialog.get_by_label("Output for $ jb git diff alpha-one", exact=True)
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
    choose_row_action(open_notifications(page), "git diff one", "Show log")
    expect(
        page.get_by_role("dialog", name="Show diff (git diff) one", exact=True).get_by_label(
            "Output for $ jb git diff alpha-one", exact=True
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
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Git & PR", exact=True).click()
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
    dialog = page.locator("[role=dialog][data-command-surface]")
    output = dialog.get_by_label("Output for $ jb git diff alpha-one", exact=True)
    expect(output).to_contain_text("initial line 199")
    assert output.evaluate("el => el.scrollHeight > el.clientHeight")
    page.wait_for_function(
        "el => el.scrollTop > 0 && el.scrollHeight - el.clientHeight - el.scrollTop <= 1",
        arg=output.element_handle(),
    )
    # Scrolled up, the reader keeps their place while output is appended
    # (test_web_output_dialog covers resuming at the bottom).
    output.evaluate("el => { el.scrollTop = 0 }")
    # Let the scroll event land before the output grows.
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    source.entries[entry.entry_id] = replace(
        entry, output=entry.output + "".join(f"+appended line {index}\n" for index in range(200))
    )
    server.push(snapshot("alpha-one"))
    expect(output).to_contain_text("appended line 199")
    assert output.evaluate("el => el.scrollTop") < 50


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
    show_container_cards(page)
    # The card snapshot arrives before its policy-filtered action menu.
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    long_press_card(page, "alpha-one")
    # While selecting, a plain click on the card's link marks rather than navigates.
    second = page.locator('[data-container="alpha-two"]')
    second.click(position=card_body(second))
    bar = page.get_by_role("toolbar", name="Selected containers")
    expect(bar.get_by_role("status")).to_have_attribute("aria-label", "2 selected")
    assert bar.evaluate("el => el.scrollWidth <= el.clientWidth")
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
    expect(queue.get_by_text("done · one", exact=True)).to_be_visible()
    expect(queue.get_by_text("done · two", exact=True)).to_be_visible()


def test_one_selected_container_gets_an_ordinary_result_toast(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["restart"])
        )
    )
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/settings")
    success_toast = page.get_by_role("switch", name="Successful actions Toast", exact=True)
    success_toast.click()
    expect(success_toast).to_have_attribute("aria-checked", "true")
    page.goto(f"{server.url}/#/")
    page.locator('tr[data-container="alpha-one"] td').nth(3).click(modifiers=["Control"])
    bar = page.get_by_role("toolbar", name="Selected containers")
    bar.get_by_role("button", name="Restart", exact=True).click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.batches))
    (request,) = source.batches[0].requests
    assert request.batch_members == ["alpha-one"]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        request.transport,
        request.repo_root,
        request.prefix,
        batch_id=request.batch_id,
        batch_members=request.batch_members,
        state="done",
        status=0,
        finished=True,
        output="Restarted one",
    )
    server.push(snapshot("alpha-one", seq=2))
    toast = page.get_by_label("Action feedback").locator(".toast")
    expect(toast).to_have_attribute("data-kind", "done")
    expect(toast.get_by_text("Done", exact=True)).to_be_visible()
    expect(toast).not_to_contain_text("1 succeeded")
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_have_count(0)
    toast.get_by_role("button", name="Show output", exact=True).click()
    expect(dialog).to_contain_text("Restarted one")


def test_selection_batch_toast_opens_mixed_target_logs_and_shared_output(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git pull"])
        )
    )
    names = ("alpha-one", "alpha-two", "alpha-three")
    server.push(snapshot(*names))
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    for name in names:
        page.locator(f'tr[data-container="{name}"] td').nth(3).click(modifiers=["Control"])
    bar = page.get_by_role("toolbar", name="Selected containers")
    bar.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Send commits to host (git pull)").click()
    source = server.snapshots.only
    wait_until(lambda: bool(source.batches))
    (request,) = source.batches[0].requests
    assert request.batch_members == list(names)
    assert source.batches[0].mode == "sequential"
    entry = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        request.transport,
        request.repo_root,
        request.prefix,
        batch_id=request.batch_id,
        batch_members=request.batch_members,
        started_at=START,
        member_progress={name: MemberProgress() for name in names},
    )
    source.entries[entry.entry_id] = entry
    server.push(snapshot(*names, seq=2))
    toast = page.get_by_label("Action feedback").locator(".toast")
    expect(toast).to_have_attribute("data-kind", "running")
    toast.evaluate("el => el.dataset.originalToast = 'yes'")
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_have_count(0)

    source.entries[entry.entry_id] = replace(
        entry,
        state="failed",
        status=1,
        finished=True,
        output="Shared batch report",
        member_progress={
            "alpha-one": MemberProgress("done", "First target updated"),
            "alpha-two": MemberProgress("failed", "Second target hit a conflict"),
            "alpha-three": MemberProgress(),
        },
    )
    server.push(snapshot(*names, seq=3))
    expect(toast).to_have_attribute("data-kind", "failed")
    expect(toast).to_have_attribute("data-original-toast", "yes")
    expect(toast).to_contain_text("1 succeeded · 1 failed · 1 not run")
    toast.get_by_role("button", name="Show output", exact=True).click()
    expect(dialog).to_contain_text("Shared batch report")
    rows = dialog.get_by_label("Bulk progress")
    expect(rows.get_by_role("button", name="three Not run")).to_be_visible()
    rows.get_by_role("button", name="one Done").click()
    expect(dialog).to_contain_text("First target updated")
    rows.get_by_role("button", name="two Failed").click()
    expect(dialog).to_contain_text("Second target hit a conflict")
    rows.get_by_role("button", name="All output").click()
    expect(dialog).to_contain_text("Shared batch report")


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "declined"])
def test_merge_target_mode_picks_in_the_table_and_the_cli_asks_through_the_tab(
    make_server: Callable[..., E2EServer], page: Page, approved: bool
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git merge"])
        )
    )
    server.push(snapshot("alpha-one", "alpha-two", "alpha-three"))
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)

    def row(name: str) -> Locator:
        return page.locator(f'tr[data-container="alpha-{name}"]')

    expect(row("one").get_by_role("button", name="Actions for one", exact=True)).to_be_enabled()
    # A plain cell: the state cell's chip opens a menu of its own.
    row("one").locator("td").nth(3).click(modifiers=["Control"])
    bar = page.get_by_role("toolbar", name="Selected containers")
    expect(bar).to_be_visible()
    bar.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Merge into…").click()
    expect(page.get_by_role("toolbar", name="Merge targets")).to_be_visible()
    expect(row("one")).to_have_attribute("aria-disabled", "true")
    expect(row("three")).not_to_have_attribute("aria-disabled", "true")
    row("three").locator("td").nth(3).click()
    expect(row("three")).to_have_class(re.compile(r"\bselected\b"))
    row("two").locator("td").nth(3).click()
    expect(row("two")).to_have_class(re.compile(r"\bselected\b"))
    page.keyboard.press("Enter")
    source = server.snapshots.only
    wait_until(lambda: bool(source.batches))
    (request,) = source.batches[0].requests
    assert request.argv == [
        "merge",
        "alpha-one",
        "--into",
        "alpha-two",
        "--into",
        "alpha-three",
        "--confirm",
    ]
    assert request.batch_members == ["alpha-two", "alpha-three"]
    expect(page.get_by_role("toolbar", name="Merge targets")).to_have_count(0)
    # No browser confirmation: the CLI's own question arrives over the prompt channel.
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
        batch_id=request.batch_id,
        batch_members=request.batch_members,
        member_progress={name: MemberProgress() for name in request.batch_members},
        started_at=START,
    )
    question = "Merge one into two, three?"
    source.questions[request.entry_id] = ActionQuestion(
        request.entry_id, 1, Prompt(1, "confirm", question), True
    )
    server.push(snapshot("alpha-one", "alpha-two", "alpha-three", seq=2))
    dialog = page.locator("[role=dialog][data-command-surface]")
    expect(dialog).to_contain_text(question)
    dialog.get_by_role("button", name="Yes" if approved else "No", exact=True).click()
    wait_until(lambda: source.answers == [(request.entry_id, 1, approved)])
    expect(dialog).to_contain_text(question)
    source.resolutions.append(ActionQuestionResolved(request.entry_id, 1, "web"))
    source.questions.clear()
    toast = page.get_by_label("Action feedback").locator(".toast")
    if not approved:
        # The command aborted before the first target started.
        source.entries[request.entry_id] = replace(
            source.entries[request.entry_id],
            state="cancelled",
            status=1,
            finished=True,
            cancelled=True,
            declined=True,
            output="Aborted.\n",
        )
        server.push(snapshot("alpha-one", "alpha-two", "alpha-three", seq=3))
        expect(dialog).to_have_count(0)
        queue = open_notifications(page)
        expect(queue.get_by_text(re.compile(r"^Cancelled · "))).to_be_visible()
        expect(toast).to_have_count(0)
        queue.locator(".row-controls").get_by_role(
            "button", name=re.compile(r"^Show log:.*merge", re.I)
        ).click()
        rows = dialog.get_by_label("Bulk progress")
        expect(rows.get_by_role("button", name="two Not run", exact=True)).to_be_visible()
        expect(rows.get_by_role("button", name="three Not run", exact=True)).to_be_visible()
        expect(rows.get_by_role("button", name=re.compile(r"Failed|Done"))).to_have_count(0)
        return

    source.entries[request.entry_id] = replace(source.entries[request.entry_id], state="running")
    server.push(snapshot("alpha-one", "alpha-two", "alpha-three", seq=3))
    expect(dialog).to_have_count(0)

    source.entries[request.entry_id] = replace(
        source.entries[request.entry_id],
        state="failed",
        status=1,
        finished=True,
        output="Shared merge summary",
        member_progress={
            "alpha-two": MemberProgress("failed", "Conflict in two"),
            "alpha-three": MemberProgress("done", "Merged into three"),
        },
    )
    server.push(snapshot("alpha-one", "alpha-two", "alpha-three", seq=4))
    expect(toast).to_contain_text("1 succeeded · 1 failed")
    toast.get_by_role("button", name="Show output", exact=True).click()
    expect(dialog).to_contain_text("Shared merge summary")
    rows = dialog.get_by_label("Bulk progress")
    expect(rows.get_by_role("button", name=re.compile(r"^one\b"))).to_have_count(0)
    rows.get_by_role("button", name="two Failed").click()
    expect(dialog).to_contain_text("Conflict in two")
    rows.get_by_role("button", name="three Done").click()
    expect(dialog).to_contain_text("Merged into three")
    expect(dialog).not_to_contain_text("Conflict in two")


def test_phone_selection_more_keeps_destroy_last_and_controls_on_one_line(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one", "alpha-two"))
    page.set_viewport_size({"width": 390, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    long_press_card(page, "alpha-one")
    # While selecting, a plain click on the card's link marks rather than navigates.
    second = page.locator('[data-container="alpha-two"]')
    second.click(position=card_body(second))
    bar = page.get_by_role("toolbar", name="Selected containers")
    expect(bar.get_by_role("button", name="More", exact=True)).to_be_visible()
    expect(bar.get_by_role("button", name="Restart", exact=True)).to_be_visible()
    expect(bar.get_by_role("button", name="Stop", exact=True)).to_be_visible()
    assert bar.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert bar.evaluate("""el => {
        const buttons = [...el.querySelectorAll('button')];
        return new Set(buttons.map(b => Math.round(b.getBoundingClientRect().top))).size === 1;
    }""")
    bar.get_by_role("button", name="More", exact=True).click()
    menu = page.get_by_role("menu", name="More selected container actions")
    destroy = menu.get_by_role("menuitem").last
    expect(destroy).to_contain_text("Destroy")
    expect(destroy).to_have_attribute("data-variant", "danger")
    assert len(server.snapshots.only.batches) == 0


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
    expect(sheet.get_by_role("region", name="Running", exact=True)).to_contain_text("Running (2)")
    expect(sheet.get_by_role("region", name="Needs you", exact=True)).to_contain_text(
        "Needs you (1)"
    )
    menu = page.get_by_role("dialog", name="Quick settings").bounding_box()
    assert menu is not None and menu["x"] >= 0 and menu["x"] + menu["width"] <= 360


def test_question_notification_row_fills_the_menu_and_opens_answer(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": 1280, "height": 800})
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only
    source.entries[77] = ActionEntry(
        77,
        ["merge", "alpha-one"],
        "/repos/alpha",
        "alpha-one",
        "terminal-id",
        "none",
        "/repos/alpha",
        "alpha",
        state="awaiting",
    )
    source.questions[77] = ActionQuestion(
        77, 1, Prompt(1, "confirm", "Merge alpha-one?", default=False), True
    )
    server.push(snapshot("alpha-one"))
    sheet = open_notifications(page)
    row = sheet.locator(".notification-row").filter(has_text="Merge one?")
    expect(
        row.locator(".row-controls").get_by_role("button", name="Answer: Merge one?", exact=True)
    ).to_be_visible()
    expect(row.get_by_role("button", name="Actions for Merge one?", exact=True)).to_have_count(0)
    page.wait_for_function(
        "() => document.querySelector('.quick-panel').getAnimations().length === 0"
    )
    box = row.bounding_box()
    inner = sheet.locator(".notification-rows").bounding_box()
    assert box is not None and inner is not None
    assert abs(box["width"] - inner["width"]) <= 1
    assert abs(box["x"] - inner["x"]) <= 1
    padding = row.evaluate(
        "e => [getComputedStyle(e).paddingLeft, getComputedStyle(e).paddingRight]"
    )
    assert padding[0] == padding[1]
    primary = row.locator("button.list-row-link")
    expect(primary).to_have_accessible_name("Answer: Merge one?")
    primary.focus()
    page.keyboard.press("Enter")
    expect(page.locator("[role=dialog][data-command-surface]")).to_contain_text("Merge alpha-one?")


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
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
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
    menu = page.get_by_role("dialog", name="Quick settings")
    expect(queue.get_by_role("region", name="Running", exact=True)).to_contain_text("restart one")
    expect(queue.get_by_role("region", name="Recent", exact=True)).to_contain_text("stop one")
    expect(queue.get_by_role("button", name="Archive", exact=False)).to_have_count(0)
    box = menu.bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= width + 1
    if profile == "eink":
        expect(menu).to_have_css("animation-duration", "0s")
    # Ongoing work has direct controls but no dismiss button.
    controls = queue.locator(".row-controls")
    expect(controls.get_by_role("button", name="Show log: restart one")).to_be_visible()
    expect(queue.get_by_role("button", name="Dismiss restart one", exact=True)).to_have_count(0)
    expect(queue.get_by_role("button", name="Dismiss stop one", exact=True)).to_be_visible()
    choose_row_action(queue, "restart one", "Show log")
    expect(queue).to_have_count(0)
    log = page.locator("[role=dialog][data-command-surface]")
    output = log.get_by_label("Output for $ jb restart alpha-one", exact=True)
    source.entries[entry.entry_id] = replace(entry, output="first\nsecond\n")
    server.push(snapshot("alpha-one"))
    if profile == "eink":
        expect(log.get_by_role("button", name="New output - update", exact=True)).to_be_visible()
        expect(output).to_have_text("first\n")
        log.get_by_role("button", name="New output - update", exact=True).click()
    expect(output).to_have_text("first\nsecond\n")
    log.get_by_role("button", name="Continue in background", exact=True).click()
    queue = open_notifications(page)
    # X files finished work in the archive: the entry stays, its notice is acknowledged.
    queue.get_by_role("button", name="Dismiss stop one", exact=True).click()
    expect(queue.get_by_role("region", name="Recent", exact=True)).to_have_count(0)
    wait_until(lambda: action_key(2) in source.user_notifications)
    assert source.user_notifications[action_key(2)].resolved is True
    assert 2 in source.entries
    queue.get_by_role("button", name="Archive (1)", exact=True).click()
    archive = queue.get_by_role("region", name="Archive", exact=True)
    expect(archive.get_by_text("stop one", exact=True)).to_be_visible()
    # From the archive X removes the work. Hold the server's handling of that
    # dismissal: the row must vanish before any reply.
    release = threading.Event()
    handle = source.dismiss_batch

    def held_dismiss(
        entry_ids: list[int],
        notice_keys: list[str],
        job_targets: list[str] | None = None,
        timeout: float = 5,
        *,
        job_identities: dict[str, str] | None = None,
    ) -> DismissBatchReply:
        release.wait(timeout=scaled(10))
        return handle(entry_ids, notice_keys, job_targets, timeout, job_identities=job_identities)

    source.__dict__["dismiss_batch"] = held_dismiss
    try:
        archive.get_by_role("button", name="Dismiss stop one", exact=True).click()
        expect(queue.get_by_text("stop one", exact=True)).to_have_count(0)
        assert 2 in source.entries
    finally:
        release.set()
    wait_until(lambda: 2 not in source.entries)
    expect(queue.get_by_role("button", name="Dismiss stop one", exact=True)).to_have_count(0)
    page.wait_for_timeout(
        20_000
    )  # timing-policy: Observe that the dismissed entry stays absent across refreshes.
    expect(queue.get_by_text("stop one", exact=True)).to_have_count(0)
    # A newly finished entry. (Not the legacy 63-bit entry: its notice stays keyed
    # by the real id, which the browser's alias cannot match to the row.)
    source.entries[3] = replace(
        entry, entry_id=3, argv=["start", "alpha-one"], finished=True, state="done", output=""
    )
    server.push(snapshot("alpha-one"))
    expect(queue.get_by_role("button", name="Dismiss all (1)", exact=True)).to_be_enabled()
    queue.get_by_role("button", name="Dismiss all (1)", exact=True).click()
    wait_until(lambda: action_key(3) in source.user_notifications)
    # Dismiss all archived it too; Clear archive removes it.
    page.keyboard.press("Escape")
    queue = open_notifications(page)
    queue.get_by_role("button", name="Archive (1)", exact=True).click()
    queue.get_by_role("button", name="Clear archive", exact=True).click()
    wait_until(lambda: set(source.entries) == {entry.entry_id})
    expect(queue.get_by_text("start one", exact=True)).to_have_count(0)
    expect(queue.get_by_role("region", name="Running", exact=True)).to_contain_text("restart one")
    page.keyboard.press("Escape")
    expect(queue).to_have_count(0)


def test_dismiss_all_archives_every_row_and_clear_archive_removes_finished_work(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only
    base = ActionEntry(
        1, ["stop", "alpha-one"], "/repos/alpha", "alpha-one", "terminal-id", "none",
        "/repos/alpha", "alpha", finished=True, state="done",
    )  # fmt: skip
    source.entries[1] = base
    source.entries[2] = replace(base, entry_id=2, argv=["start", "alpha-one"])
    source.entries[3] = replace(
        base, entry_id=3, argv=["restore", "alpha-one"], finished=False, state="awaiting"
    )
    source.questions[3] = ActionQuestion(
        3, 1, Prompt(1, "confirm", "Restore alpha-one?", default=False), True
    )
    source.entries[4] = replace(base, entry_id=4, argv=["restart", "alpha-one"], state="failed")
    question_key = '["command_question","3","1"]'
    source.user_notifications[question_key] = UserNotification(
        question_key, "questions", "alpha-one", None, "jailbee restore alpha-one",
        "Restore alpha-one?", START, prefix="alpha",
    )  # fmt: skip
    server.push(snapshot("alpha-one"))
    queue = open_notifications(page)
    expect(queue.get_by_text("stop one", exact=True)).to_be_visible()
    dismiss_all = queue.get_by_role("button", name="Dismiss all (4)", exact=True)
    dismiss_all.focus()
    dismiss_all.press("Enter")
    expect(queue.locator(".notification-heading")).to_be_focused()
    # Everything is put away, nothing deleted: the question is archived, still
    # pending; finished and failed work is acknowledged.
    wait_until(
        lambda: (
            all(action_key(i) in source.user_notifications for i in (1, 2, 4))
            and source.user_notifications[question_key].archived
        )
    )
    assert set(source.entries) == {1, 2, 3, 4}
    assert all(source.user_notifications[action_key(i)].resolved for i in (1, 2, 4))
    queue.get_by_role("button", name="Archive (4)", exact=True).click()
    archive = queue.get_by_role("region", name="Archive", exact=True)
    for title in ("Restore one?", "restart one", "stop one", "start one"):
        expect(archive.get_by_text(title, exact=True)).to_be_visible()
    # Clear archive removes the finished work at once, before any reply; the
    # question stays.
    release = threading.Event()
    handle = source.dismiss_batch

    def held_dismiss(
        entry_ids: list[int],
        notice_keys: list[str],
        job_targets: list[str] | None = None,
        timeout: float = 5.0,
        *,
        job_identities: dict[str, str] | None = None,
    ) -> DismissBatchReply:
        assert release.wait(timeout=scaled(10)), "batch was not released"
        return handle(entry_ids, notice_keys, job_targets, timeout, job_identities=job_identities)

    source.__dict__["dismiss_batch"] = held_dismiss
    try:
        queue.get_by_role("button", name="Clear archive", exact=True).click()
        expect(queue.get_by_text("stop one", exact=True)).to_have_count(0)
        expect(queue.get_by_text("start one", exact=True)).to_have_count(0)
        assert {1, 2} <= set(source.entries)
        expect(queue.get_by_role("status").filter(has_text="Clearing…")).to_be_visible()
    finally:
        release.set()
    wait_until(lambda: set(source.entries) == {3})
    expect(archive.get_by_text("Restore one?", exact=True)).to_be_visible()
    assert source.user_notifications[question_key].archived is True
    assert source.user_notifications[question_key].resolved is False
    assert 3 in source.questions


def test_a_menu_taller_than_the_phone_screen_scrolls_to_its_last_item(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    from jailbee.lifecycle import ServiceState
    from tests.web_fakes import container, repo_group, snapshot_of

    row = container(
        "alpha-one",
        pr_number=42,
        services=(ServiceState("api", "ready"),),
        optional_mounts=("aws",),
        alias="nick",
        repo_dir="/home/dev/alpha",
    )
    group = repo_group("alpha", row)
    group.optional_mounts = ("aws",)
    group.autostart_services = ("api",)
    group.autostart_profiles = ("full",)
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"), mounts=True, network=True
        )
    )
    server.push(snapshot_of(group))
    page.set_viewport_size({"width": 390, "height": 480})
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("button", name="Actions for nick (one)", exact=True).click()
    page.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    menu = page.get_by_role("menu").last
    expect(menu).to_be_visible()
    rows = menu.locator("[data-submenu-level]")
    assert rows.evaluate("el => el.scrollHeight > el.clientHeight")
    box = menu.bounding_box()
    assert box is not None and box["y"] + box["height"] <= 480
    # The terminal's last entry, out of sight until the menu scrolls.
    last = menu.get_by_role("menuitem", name="Autostart", exact=True)
    last.scroll_into_view_if_needed()
    expect(last).to_be_in_viewport()
    assert rows.evaluate("el => el.scrollTop > 0")


def test_notifications_list_background_jobs_with_the_container_menu_actions(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(
        snapshot_of(
            repo_group(
                "alpha",
                container(
                    "alpha-live",
                    job_kind="autostart",
                    job_phase="services#2",
                    job_pid=1,
                    job_live=True,
                ),
                container("alpha-dead", job_kind="create", job_phase="failed", job_pid=1),
                container("alpha-idle"),
            )
        )
    )
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, server.url, server.pin.current)
    sheet = open_notifications(page)
    rows = sheet.locator(".notification-row")
    expect(rows).to_have_count(2)
    # A failed job needs you; a live one is running.
    expect(rows.nth(0)).to_contain_text("dead")
    expect(rows.nth(0)).to_contain_text("failed")
    expect(rows.nth(1)).to_contain_text("live")
    expect(rows.nth(1)).to_contain_text("autostart:services#2")
    expect(sheet.get_by_role("region", name="Running", exact=True)).to_contain_text("live")
    expect(sheet.get_by_role("region", name="Needs you", exact=True)).to_contain_text("dead")
    # The container menu's job entries: its log as the action, Cancel… as Stop, Clear as X.
    expected = {0: ["Show log: dead", "Dismiss dead"], 1: ["Stop: live", "Show log: live"]}
    for index, names in expected.items():
        row = rows.nth(index)
        labels = row.locator(".list-row-trailing button").evaluate_all(
            "buttons => buttons.map(b => b.getAttribute('aria-label'))"
        )
        assert labels == names
    sheet.locator(".row-controls").get_by_role("button", name="Show log: dead").click()
    wait_until(lambda: bool(server.snapshots.only.runs))
    assert server.snapshots.only.runs[0].argv == ["job", "log", "alpha-dead"]


def test_stop_a_running_entry_from_its_row_menu(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one"))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    source = server.snapshots.only
    running = ActionEntry(
        1,
        ["restart", "alpha-one"],
        "/repos/alpha",
        "alpha-one",
        "terminal-id",
        "none",
        "/repos/alpha",
        "alpha",
        output="first\n",
    )
    source.entries[1] = running
    source.entries[2] = replace(
        running, entry_id=2, argv=["stop", "alpha-one"], finished=True, state="done", output="x\n"
    )
    server.push(snapshot("alpha-one"))
    queue = open_notifications(page)
    # A finished entry offers its sole log action directly; only running work offers Stop.
    controls = queue.locator(".row-controls")
    expect(controls.get_by_role("button", name="Show log: stop one")).to_be_visible()
    expect(queue.get_by_role("button", name="Actions for stop one", exact=True)).to_have_count(0)
    choose_row_action(queue, "restart one", "Stop")
    # Stop asks first: cancelling sends nothing, confirming interrupts the entry.
    confirm = page.locator('[aria-label="Confirm stop"]')
    confirm.locator('[data-action="cancel-stop"]').click()
    time.sleep(0.3)
    assert source.cancelled == []
    choose_row_action(queue, "restart one", "Stop")
    confirm.locator('[data-action="confirm-stop"]').click()
    deadline = time.monotonic() + 5
    while not source.cancelled and time.monotonic() < deadline:
        time.sleep(0.05)
    assert source.cancelled == [1]
    # The row stays until the server finishes the entry.
    expect(queue.get_by_text("restart one", exact=True)).to_be_visible()


def test_retarget_keeps_manual_log_open_while_answering(
    make_server: Callable[..., E2EServer],
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The real CLI asks over the runner channel over a deliberately opened log."""
    import asyncio
    import sys
    import tempfile
    from typing import Any, cast

    from jailbee.dashboard.runner import popen_spawn
    from jailbee.state_service import paths
    from jailbee.state_service.client import StateClient
    from jailbee.state_service.gatherer import Gatherer as RealGatherer
    from jailbee.state_service.server import StateServer

    gate = tmp_path / "release-candidates"
    wrapper = tmp_path / "retarget.py"
    wrapper.write_text(
        """import sys
import time
from pathlib import Path
from types import SimpleNamespace
from jailbee import cli, cli_context, entry, git, sync

gate = Path(sys.argv.pop(1))
cli_context.detect = lambda: 'host'
cli._load_or_exit = lambda config: SimpleNamespace(repo_root=gate.parent, container_prefix='alpha')
cli._resolve_existing = lambda cfg, name: (None, 'alpha-one')
cli._container_base_branch = lambda incus, full: 'dev'
def candidates(root):
    deadline = time.monotonic() + 30
    while not gate.exists():
        if time.monotonic() > deadline:
            raise RuntimeError('candidate gate timed out')
        time.sleep(0.02)
    return ['dev', 'release']
git.list_base_candidates = candidates
sync.retarget_container = lambda cfg, incus, name, base: SimpleNamespace(
    old_base='dev', new_base=base
)
entry.main()
"""
    )
    policy = RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"))

    class Gatherer:
        seq = 0

        def quota_requested(self) -> None:
            pass

        def take_notifications(self) -> list[Any]:
            return []

        def tick(self, *, active: bool, refresh: bool, roots: Any, fast: bool = False) -> Any:
            if not (active or refresh):
                return None
            self.seq += 1
            group = repo_group("alpha", container("alpha-one"))
            group.repo_root = str(tmp_path)
            group.config_path = None
            return snapshot_of(group, seq=self.seq)

    def spawn(argv: Any, *, cwd: Any, env: Any, prompt_sock: Any) -> Any:
        return popen_spawn(
            [sys.executable, str(wrapper), str(gate), *argv[3:]],
            cwd=cwd,
            env=env,
            prompt_sock=prompt_sock,
        )

    runtime = tempfile.TemporaryDirectory(prefix="jb-e2e-", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime.name)
    paths.ensure_runtime_dir()
    state = StateServer(cast(RealGatherer, Gatherer()), action_spawn=spawn)
    monkeypatch.setattr(state, "_check_policy", lambda *args, **kwargs: policy)
    monkeypatch.setattr(
        state, "_remote_repo", lambda client, root, cwd, **_: (str(tmp_path), "alpha")
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(state.serve(paths.socket_path())), daemon=True
    )
    thread.start()
    try:
        wait_until(paths.socket_path().exists)

        def source(on_update: Any, *, excluded_prefixes: tuple[str, ...] = ()) -> StateClient:
            return StateClient(
                None,
                on_update=on_update,
                dashboard_id="real-runner-web",
                transport="web",
                excluded_prefixes=excluded_prefixes,
                spawn=lambda: None,
                backoff=(0.05,),
            )

        server = make_server(snapshot_source=source, action_policy=policy)
        log_in_with_pin(page, server.url, server.pin.current)
        show_container_cards(page)
        page.get_by_role("button", name="Actions for one", exact=True).click()
        page.get_by_role("menuitem", name="Git & PR", exact=True).click()
        page.get_by_role("menuitem", name="Change base branch (git retarget)", exact=True).click()

        feedback = page.get_by_label("Action feedback")
        feedback.get_by_role("button", name="Show output", exact=True).click()
        dialog = page.get_by_role("dialog").filter(has_text="jb git retarget alpha-one")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("button", name="Continue in background")).to_be_visible()
        expect(dialog.get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
        dialog.evaluate("el => el.dataset.runnerTestIdentity = 'original'")
        gate.touch()
        expect(dialog).to_contain_text("base branch (current: dev)")
        assert dialog.evaluate("el => el.dataset.runnerTestIdentity") == "original"
        expect(dialog.get_by_role("button", name="Cancel", exact=True)).to_be_visible()
        # The question opened by itself: its key guard ends before typing counts.
        expect(dialog.locator("[data-keys-guarded]")).to_have_count(0)
        dialog.get_by_role("combobox", name="base branch (current: dev)").fill("release")
        dialog.get_by_role("button", name="OK", exact=True).click()
        expect(dialog).to_contain_text("base branch: 'dev'")
        expect(dialog).to_contain_text("release")
    finally:
        gate.touch()
        state._stopping = True
        thread.join(timeout=10)
        assert not thread.is_alive()
        runtime.cleanup()
