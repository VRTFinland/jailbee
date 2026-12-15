"""Outbox A interactions through the authenticated browser and command boundary."""

import threading
from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.state_service.protocol import ActionViewReply
from tests.load_env import scaled
from tests.web_fakes import FakeSnapshotSource, snapshot, wait_until
from tests_e2e.flows import log_in_with_pin, outbox_plan
from tests_e2e.server import E2EServer


def open_outbox(
    make_server: Callable[..., E2EServer],
    page: Page,
    *,
    delay: Callable[[FakeSnapshotSource], None] | None = None,
) -> E2EServer:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    initial = snapshot("alpha-one")
    initial.groups[0].containers[0].outbox_pr = 2
    initial.groups[0].containers[0].outbox_issue = 0
    server.push(initial)
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for one", exact=True)).to_be_visible()
    proposals = [
        {
            "id": f"pr/{name}.json",
            "kind": "pr",
            "state": "pending",
            "revision": revision,
            "raw_text": "{}",
            "deletable": True,
            "actions": [
                {
                    "index": 0,
                    "kind": "review",
                    "repo": "example/repo",
                    "target": str(target),
                    "title": title,
                    "body": f"**{title}**\n\nReview the implementation.",
                    "markdown": True,
                    "state": "pending",
                    "delete_scope": [0],
                    "comments": [
                        {
                            "index": 0,
                            "label": "src/app.py:42",
                            "path": "src/app.py",
                            "line": 42,
                            "text": "Keep this **safe** and explicit.",
                        }
                    ],
                }
            ],
        }
        for name, revision, target, title in (
            ("first", "rev-first", 42, "First review"),
            ("second", "rev-second", 43, "Second review"),
        )
    ]
    server.snapshots.only.view_rows["outbox"] = [
        {
            "listing": {
                "schema": 1,
                "containers": [
                    {
                        "name": "alpha-one",
                        "available": True,
                        "error": None,
                        "stores": [],
                        "proposals": proposals,
                    }
                ],
            },
            "sent": [],
        }
    ]
    if delay is not None:
        delay(server.snapshots.only)
    page.get_by_role("button", name="Actions for one", exact=True).click()
    page.get_by_role("menuitem", name="Outbox (2 pending)", exact=False).click()
    if delay is None:
        expect(
            page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
        ).to_be_visible()
    return server


def test_outbox_loading_and_refresh_remain_visible_for_slow_view(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    release = threading.Event()
    started = threading.Event()
    calls = []

    def delay(source: FakeSnapshotSource) -> None:
        original = source.action_view

        def gated(
            view: str,
            name: str | None = None,
            excluded_prefixes: list[str] | None = None,
            timeout: float = 5.0,
            argv: list[str] | None = None,
            environment: dict[str, str] | None = None,
        ) -> ActionViewReply:
            calls.append(1)
            started.set()
            assert release.wait(scaled(12)), "view was not released"
            return original(view, name, excluded_prefixes, timeout, argv)

        source.__dict__["action_view"] = gated

    try:
        open_outbox(make_server, page, delay=delay)
        assert started.wait(scaled(3))
        loading = page.get_by_role("status", name="Reading the Outbox")
        expect(loading.locator(".skeleton")).to_have_count(4)
        refresh = page.get_by_role("button", name="Refresh Outbox")
        expect(refresh).to_have_attribute("aria-busy", "true")
        page.wait_for_timeout(
            6500
        )  # timing-policy: Observe loading beyond the former request timeout.
        expect(loading).to_be_visible()
        release.set()
        expect(page.get_by_role("tree", name="Outbox tree")).to_be_visible(timeout=scaled(5000))
        expect(refresh).to_have_attribute("aria-busy", "false")
        release.clear()
        started.clear()
        refresh.click()
        assert started.wait(scaled(3))
        expect(refresh).to_have_attribute("aria-busy", "true")
        release.set()
        expect(refresh).to_have_attribute("aria-busy", "false")
        assert len(calls) >= 2
    finally:
        release.set()


def test_outbox_automatic_refresh_keeps_loaded_content_without_spinner(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    page.clock.install()
    server = open_outbox(make_server, page)
    refresh = page.get_by_role("button", name="Refresh Outbox")
    expect(refresh).to_have_attribute("aria-busy", "false")
    release = threading.Event()
    started = threading.Event()
    source = server.snapshots.only
    original = source.action_view

    def gated(
        view: str,
        name: str | None = None,
        excluded_prefixes: list[str] | None = None,
        timeout: float = 5.0,
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
    ) -> ActionViewReply:
        started.set()
        assert release.wait(scaled(10)), "background read was not released"
        return original(view, name, excluded_prefixes, timeout, argv)

    source.__dict__["action_view"] = gated
    try:
        page.clock.run_for(30_000)
        assert started.wait(scaled(3)), "automatic refresh did not read the Outbox"
        expect(refresh).to_have_attribute("aria-busy", "false")
        expect(page.get_by_role("tree", name="Outbox tree")).to_be_visible()
        expect(page.get_by_role("status", name="Reading the Outbox")).to_have_count(0)
    finally:
        release.set()


def test_outbox_keyboard_triage_and_counted_publication(
    make_server: Callable[..., E2EServer],
    page: Page,
) -> None:
    server = open_outbox(make_server, page)
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    tree = dialog.get_by_label("Outbox tree")
    expect(dialog.get_by_role("tab", name="Pending (2)", exact=True)).to_be_visible()
    tree.focus()
    page.keyboard.press("ArrowDown")
    expect(tree.locator('[data-current="true"]')).to_contain_text("Second review")
    page.keyboard.press("Space")
    expect(dialog.get_by_role("checkbox", name="Mark Second review", exact=True)).to_be_checked()
    expect(dialog).to_contain_text("1 marked")
    page.keyboard.press("ArrowRight")
    expect(tree.locator('[data-role="action"]')).to_have_count(1)
    page.keyboard.press("ArrowDown")
    expect(tree.locator('[data-current="true"]')).to_have_attribute("data-role", "action")
    page.keyboard.press("ArrowRight")
    expect(tree).to_contain_text("src/app.py:42")
    page.keyboard.press("ArrowLeft")
    expect(tree.locator('[data-role="comment"]')).to_have_count(0)
    page.keyboard.press("ArrowUp")
    expect(tree.locator('[data-current="true"]')).to_have_attribute("data-role", "proposal")
    page.keyboard.press("Enter")
    preview = dialog.get_by_label("Outbox preview")
    expect(preview.locator("strong").filter(has_text="Second review")).to_be_visible()
    expect(preview).to_contain_text("src/app.py:42")
    dialog.get_by_role("button", name="Publish 1 proposal", exact=True).click()
    wait_until(
        lambda: any(q[3] and "--dry-run" in q[3] for q in server.snapshots.only.view_queries)
    )
    argv = next(q[3] for q in server.snapshots.only.view_queries if q[3] and "--dry-run" in q[3])
    assert "pr/second.json" in argv
    assert argv[-4:] == ["--revision", "rev-second", "-o", "json"]
    assert not server.snapshots.only.runs


def test_quiet_check_cancel_and_publish(make_server: Callable[..., E2EServer], page: Page) -> None:
    started = threading.Event()
    release = threading.Event()

    def delay(source: FakeSnapshotSource) -> None:
        original = source.action_view

        def gated(
            view: str,
            name: str | None = None,
            excluded_prefixes: list[str] | None = None,
            timeout: float = 5.0,
            argv: list[str] | None = None,
            environment: dict[str, str] | None = None,
        ) -> ActionViewReply:
            if argv and "--dry-run" in argv:
                started.set()
                assert release.wait(scaled(12))
                return ActionViewReply(
                    "plan",
                    [
                        {
                            "ok": True,
                            "stdout": outbox_plan(
                                proposal="pr/first.json",
                                revision="rev-first",
                                notes=["Plan detail"],
                            ),
                        }
                    ],
                )
            return original(view, name, excluded_prefixes, timeout, argv)

        source.__dict__["action_view"] = gated

    server = open_outbox(make_server, page, delay=delay)
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    try:
        expect(dialog).to_be_visible()
        dialog.get_by_role("checkbox", name="Mark First review").check()
        dialog.get_by_role("button", name="Publish 1 proposal", exact=True).click()
        assert started.wait(scaled(3))
        expect(dialog.get_by_text("Checking with GitHub…")).to_be_visible()
        assert not server.snapshots.only.runs
        release.set()
        expect(dialog.get_by_text("Publish 1 proposal to GitHub?", exact=False)).to_be_visible()
        dialog.get_by_text("Publication plan").click()
        expect(dialog.get_by_text("Plan detail", exact=True)).to_be_visible()
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(dialog.get_by_role("checkbox", name="Mark First review")).to_be_checked()
        assert not server.snapshots.only.runs
        dialog.get_by_role("button", name="Publish 1 proposal", exact=True).click()
        expect(dialog.get_by_text("Publish 1 proposal to GitHub?", exact=False)).to_be_visible()
        dialog.get_by_role("button", name="Publish", exact=True).click()
        wait_until(lambda: bool(server.snapshots.only.runs))
        assert "--dry-run" not in server.snapshots.only.runs[-1].argv
        expect(dialog).to_be_visible()
    finally:
        release.set()


def test_phone_preview_preserves_cursor_and_publishes_only_this_proposal(
    make_server: Callable[..., E2EServer],
    page: Page,
) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    server = open_outbox(make_server, page)
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    tree = dialog.get_by_label("Outbox tree")
    dialog.get_by_role("checkbox", name="Mark First review", exact=True).check()
    dialog.get_by_role("button", name="Second review", exact=False).filter(
        has_text="Second review"
    ).click()
    expect(tree).not_to_be_visible()
    expect(dialog.get_by_label("Outbox preview")).to_be_visible()
    dialog.get_by_role("button", name="Back to list", exact=True).click()
    expect(tree).to_be_visible()
    expect(tree.locator('[data-current="true"]')).to_contain_text("Second review")
    expect(dialog.get_by_role("checkbox", name="Mark First review", exact=True)).to_be_checked()
    dialog.get_by_role("button", name="Second review", exact=False).filter(
        has_text="Second review"
    ).click()
    manifest = dialog.get_by_role("button", name="Manifest", exact=True)
    expect(manifest).to_be_visible()
    manifest.click()
    expect(dialog.get_by_label("Outbox preview").locator("pre")).to_contain_text("{}")
    dialog.get_by_role("button", name="Preview", exact=True).click()
    expect(
        dialog.get_by_label("Outbox preview").locator("strong").filter(has_text="Second review")
    ).to_be_visible()
    dialog.get_by_role("button", name="Back to list", exact=True).click()
    dialog.get_by_role("checkbox", name="Mark First review", exact=True).uncheck()
    dialog.get_by_role("button", name="Second review", exact=False).filter(
        has_text="Second review"
    ).click()
    expect(dialog.get_by_label("Outbox preview").get_by_role("button")).to_have_count(0)
    dialog.get_by_role("button", name="Publish proposal", exact=True).click()
    wait_until(
        lambda: any(q[3] and "--dry-run" in q[3] for q in server.snapshots.only.view_queries)
    )
    argv = next(q[3] for q in server.snapshots.only.view_queries if q[3] and "--dry-run" in q[3])
    assert "pr/second.json" in argv
    assert "pr/first.json" not in argv
    assert argv[-4:] == ["--revision", "rev-second", "-o", "json"]
    assert "--force" not in argv
    assert not server.snapshots.only.runs


def test_focused_row_activation_and_native_caret_toggle(
    make_server: Callable[..., E2EServer],
    page: Page,
) -> None:
    server = open_outbox(make_server, page)
    tree = page.get_by_role("tree", name="Outbox tree")
    first = tree.get_by_role("treeitem").filter(has_text="First review")
    second = tree.get_by_role("treeitem").filter(has_text="Second review")
    expect(first).to_have_attribute("aria-selected", "true")
    button = second.locator(".outbox-row-main")
    button.focus()
    expect(button).to_be_focused()
    button.press("Space")
    expect(second.get_by_role("checkbox")).to_be_checked()
    expect(first.get_by_role("checkbox")).not_to_be_checked()
    button.press("Enter")
    expect(second).to_have_attribute("aria-selected", "true")
    expect(tree).to_have_attribute("aria-activedescendant", second.get_attribute("id"))
    # The cursor stays on B while tab focus targets A's caret.
    caret = first.get_by_role("button", name="Expand First review", exact=True)
    caret.focus()
    caret.press("Space")
    expect(first).to_have_attribute("aria-expanded", "true")
    expect(tree.locator('[data-role="action"]')).to_have_count(1)
    first.get_by_role("button", name="Collapse First review", exact=True).press("Enter")
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(tree.locator('[data-role="action"]')).to_have_count(0)
    assert server.snapshots.only.runs == []


def test_phone_child_preview_names_publication_scope(
    make_server: Callable[..., E2EServer],
    page: Page,
) -> None:
    page.set_viewport_size({"width": 390, "height": 844})

    def plan(source: FakeSnapshotSource) -> None:
        original = source.action_view

        def query(
            view: str,
            name: str | None = None,
            excluded_prefixes: list[str] | None = None,
            timeout: float = 5.0,
            argv: list[str] | None = None,
            environment: dict[str, str] | None = None,
        ) -> ActionViewReply:
            if argv and "--dry-run" in argv:
                source.view_queries.append((view, name, excluded_prefixes, argv))
                return ActionViewReply(
                    "plan",
                    [
                        {
                            "ok": True,
                            "stdout": outbox_plan(proposal="pr/second.json", revision="rev-second"),
                        }
                    ],
                )
            return original(view, name, excluded_prefixes, timeout, argv, environment)

        source.__dict__["action_view"] = query

    server = open_outbox(make_server, page, delay=plan)
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    tree = dialog.get_by_label("Outbox tree")
    dialog.get_by_role("button", name="Expand Second review", exact=True).click()
    action = tree.locator('[data-role="action"]')
    action.locator(".outbox-caret").click()
    tree.locator('[data-role="comment"] .outbox-row-main').click()
    expect(dialog.get_by_role("button", name="Publish proposal…", exact=True)).to_have_count(0)
    dialog.get_by_role("button", name="Publish proposal", exact=True).click()
    expect(dialog.get_by_text("Publish 1 proposal to GitHub?", exact=False)).to_be_visible()
    assert not server.snapshots.only.runs
    assert server.snapshots.only.view_queries[-1][3] == [
        "outbox",
        "apply",
        "alpha-one",
        "pr/second.json",
        "--dry-run",
        "--foreign",
        "--revision",
        "rev-second",
        "-o",
        "json",
    ]


def test_phone_delete_preview_ignores_other_marks(
    make_server: Callable[..., E2EServer],
    page: Page,
) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    server = open_outbox(make_server, page)
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Outbox tree"))
    dialog.get_by_role("checkbox", name="Mark First review", exact=True).check()
    dialog.get_by_role("button", name="Second review", exact=False).filter(
        has_text="Second review"
    ).click()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    question = page.get_by_role("dialog").filter(
        has=page.get_by_text("pr/second.json (whole)", exact=True)
    )
    expect(question).to_be_visible()
    expect(question).not_to_contain_text("pr/first.json")
    question.get_by_role("button", name="No", exact=True).click()
    expect(dialog.get_by_role("button", name="Back to list", exact=True)).to_be_visible()
    assert server.snapshots.only.runs == []
