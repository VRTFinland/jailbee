"""Outbox dialog behavior through the browser action boundary."""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.state_service.protocol import ActionEntry
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.load_env import scaled
from tests.test_dashboard_outbox_flow import _action, _listing, _plan, _proposal
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, snapshot


def test_closed_dialog_discards_late_dry_run_result(monkeypatch):
    from unittest.mock import Mock

    from jailbee.dashboard.accounts import CliResult
    from jailbee.web.outbox import WebOutboxRunner

    runner = WebOutboxRunner(Mock(), "alpha-one", "dialog")
    entered = threading.Event()
    release = threading.Event()
    threads = []
    thread_type = threading.Thread

    def make_thread(*args, **kwargs):
        thread = thread_type(*args, **kwargs)
        threads.append(thread)
        return thread

    def run_quiet(argv):
        entered.set()
        assert release.wait(scaled(5))
        return CliResult(True, "done")

    monkeypatch.setattr("jailbee.web.outbox.threading.Thread", make_thread)
    monkeypatch.setattr(runner, "run_quiet", run_quiet)
    callback = Mock()
    runner.run_quiet_later("plan", "Plan", ["outbox", "apply", "--dry-run"], callback)
    try:
        assert entered.wait(scaled(2))
        with runner.lock:
            runner.closed = True
    finally:
        release.set()
        threads[0].join(scaled(5))
    assert not threads[0].is_alive()
    callback.assert_not_called()


def test_abandoned_outbox_view_does_not_block_next_dialog():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    entered = threading.Event()
    release = threading.Event()
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        hello = receive(ws, "hello")
        assert hello["view_timeout_seconds"] > 65
        source = factory.only
        source.view_rows["outbox"] = [{"listing": {"schema": 1, "containers": []}, "sent": []}]
        original = source.action_view
        calls = 0

        def gated(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                release.wait(5)
            return original(*args, **kwargs)

        source.action_view = gated
        try:
            send(
                ws,
                "get_action_view",
                request_id="old",
                view="outbox",
                name="alpha-one",
                dialog_id="old",
            )
            assert entered.wait(scaled(2))
            send(
                ws,
                "get_action_view",
                request_id="close",
                view="outbox",
                name="alpha-one",
                dialog_id="old",
                intent="close",
            )
            assert receive(ws, "action_view")["request_id"] == "close"
            send(
                ws,
                "get_action_view",
                request_id="new",
                view="outbox",
                name="alpha-one",
                dialog_id="new",
            )
            reply = receive(ws, "action_view")
            assert reply["request_id"] == "new"
            assert reply["error"] is None
        finally:
            release.set()


def test_outbox_opens_scoped_tree_and_keeps_each_dialog_cursor():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {"listing": {"schema": 1, "containers": []}, "sent": []}
        ]
        send(
            ws,
            "get_action_view",
            request_id="one",
            view="outbox",
            name="alpha-one",
            dialog_id="one",
        )
        reply = receive(ws, "action_view")
        assert reply["error"] is None
        assert reply["editor"]["title"] == "Outbox — alpha-one"
        assert reply["editor"]["rows"] == []
        assert factory.only.view_queries[-1][1] == "alpha-one"
        send(
            ws,
            "get_action_view",
            request_id="hidden",
            view="outbox",
            name="hidden-secret",
            dialog_id="hidden",
        )
        assert receive(ws, "action_view")["error"]


def test_outbox_rows_preserve_optional_staged_times():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        listing = json.loads(
            _listing(
                _proposal("pr/a.json", created_at="2026-12-10T12:00:00+00:00"),
                _proposal("pr/b.json"),
                name="alpha-one",
            )
        )
        factory.only.view_rows["outbox"] = [{"listing": listing, "sent": []}]
        send(
            ws,
            "get_action_view",
            request_id="times",
            view="outbox",
            name="alpha-one",
            dialog_id="times",
        )
        rows = receive(ws, "action_view")["editor"]["rows"]
        assert [row["created_at"] for row in rows if row["role"] == "proposal"] == [
            "2026-12-10T12:00:00+00:00",
            None,
        ]


def test_outbox_preview_mark_publish_revision_and_delete_scope():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        listing = json.loads(
            _listing(
                _proposal(
                    actions=[
                        _action(
                            0,
                            title="Review title",
                            body="Exact published text\n\n```mermaid\ngraph LR\nA-->B\n```",
                        )
                    ]
                ),
                name="alpha-one",
            )
        )
        factory.only.view_rows["outbox"] = [{"listing": listing, "sent": []}]

        def intent(value, key=None, answer=None):
            send(
                ws,
                "get_action_view",
                request_id=value,
                view="outbox",
                name="alpha-one",
                dialog_id="one",
                intent=value,
                key=key,
                value=answer,
            )
            return receive(ws, "action_view")

        initial = intent("refresh")
        assert initial["error"] is None
        initial = initial["editor"]
        assert (
            initial["repo"],
            initial["container_count"],
            initial["pending_count"],
            initial["sent_count"],
            initial["marked_count"],
            initial["publish_count"],
        ) == ("alpha", 1, 1, 0, 0, 0)
        row = initial["rows"][0]
        assert (row["kind"], row["target"], row["state"]) == ("pr", "o/r#42", "pending")
        assert row["title"] == "Review title"
        assert row["has_children"] is True
        assert (row["action_count"], row["comment_count"]) == (1, 0)
        key = row["key"]
        assert initial["structured_preview"]["title"] == "Review title"
        preview = initial["structured_preview"]
        assert "Exact published text" in preview["blocks"][0]["html"]
        assert "Exact published text" in "\n".join(initial["preview"])
        assert 'data-mermaid=""' in preview["blocks"][0]["html"]
        assert "bodies" not in preview and "comments" not in preview
        assert intent("toggle", key)["editor"]["rows"][1]["role"] == "action"
        question_reply = intent("delete", key)
        assert question_reply["error"] is None
        question = question_reply["editor"]["question"]
        assert "pr/a.json (whole)" in question["lines"]
        intent("cancel")
        marked = intent("mark", key)["editor"]
        assert marked["rows"][0]["marked"] is True
        assert (marked["marked_count"], marked["publish_count"]) == (1, 1)
        # The marked proposal uses the quiet plan/approve/apply path.
        from jailbee.state_service.protocol import ActionViewReply
        from tests.web_fakes import wait_until

        source = factory.only
        original = source.action_view

        def plan_view(view, name, excluded, timeout=5.0, argv=None, environment=None):
            if argv and "--dry-run" in argv:
                source.view_queries.append((view, name, excluded, argv))
                return ActionViewReply("plan", [{"ok": True, "stdout": _plan()}])
            return original(view, name, excluded, timeout, argv)

        source.action_view = plan_view
        intent("publish")
        wait_until(
            lambda: (
                (intent("state")["editor"].get("publish_confirmation") or {}).get("phase")
                == "confirm"
            )
        )
        assert not source.runs
        state = intent("state")["editor"]
        assert state["question"] is None
        assert state["publish_confirmation"]["phase"] == "confirm"
        assert state["publish_confirmation"]["count"] == 1
        intent("answer", answer="publish")
        run = factory.only.runs[-1]
        assert run.argv == [
            "outbox",
            "apply",
            "alpha-one",
            "pr/a.json",
            "--revision",
            "r1",
            "-y",
        ]
        assert run.approved_outbox
        factory.only.entries[run.entry_id] = ActionEntry(
            run.entry_id,
            run.argv,
            run.cwd,
            run.target,
            run.origin,
            run.transport,
            run.repo_root,
            run.prefix,
            status=1,
            finished=True,
            state="failed",
            output="Proposal changed",
        )
        state = intent("state")["editor"]
        assert "Proposal changed" in "\n".join(state["status"])
        # A second dialog has independent presentation state.
        send(
            ws,
            "get_action_view",
            request_id="two",
            view="outbox",
            name="alpha-one",
            dialog_id="two",
        )
        assert receive(ws, "action_view")["editor"]["rows"][0]["marked"] is False
        # Repository scope groups proposals under container headers.
        listing["containers"].append({**listing["containers"][0], "name": "alpha-two"})
        send(
            ws, "get_action_view", request_id="repo", view="outbox", name="alpha", dialog_id="repo"
        )
        tree = receive(ws, "action_view")["editor"]["rows"]
        assert [row["text"] for row in tree if row["role"] == "header"] == [
            "one",
            "two",
        ]
        assert [(row["title"], row["state"]) for row in tree if row["role"] == "header"] == [
            ("one", "running"),
            ("two", ""),
        ]


def test_preview_sanitizes_markdown_and_preserves_manifest():
    from tests.test_dashboard_outbox_flow import _comment

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        proposal = _proposal(
            raw_text='{"raw": true}',
            actions=[
                _action(
                    0,
                    body="<script>alert(1)</script> **safe**",
                    comments=[_comment(0, "<img src=x onerror=alert(1)>")],
                )
            ],
        )
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(proposal, name="alpha-one")), "sent": []}
        ]
        preview = _intent(ws)["editor"]["structured_preview"]
        assert preview["proposal_id"] == "pr/a.json"
        assert preview["source"] == "alpha-one"
        assert preview["action_count"] == 1
        assert preview["comment_count"] == 1
        assert preview["state"] == "pending"
        assert "<script>" not in preview["blocks"][0]["html"]
        assert "<strong>safe</strong>" in preview["blocks"][0]["html"]
        assert "<img " not in preview["blocks"][0]["comments"][0]["body"]
        raw = _intent(ws, "raw")["editor"]
        assert raw["structured_preview"] is None
        assert '{"raw": true}' in "\n".join(raw["preview"])


def test_preview_keeps_comments_under_actions_and_selects_rows():
    from tests.test_dashboard_outbox_flow import _comment

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        proposal = _proposal(
            actions=[
                _action(0, body="first", comments=[_comment(0, "first comment")]),
                _action(1, body="second", comments=[_comment(0, "second comment")]),
            ]
        )
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(proposal, name="alpha-one")), "sent": []}
        ]
        initial = _intent(ws)["editor"]
        key = initial["rows"][0]["key"]
        blocks = initial["structured_preview"]["blocks"]
        assert [b["html"] for b in blocks] == ["<p>first</p>", "<p>second</p>"]
        assert [b["comments"][0]["body"] for b in blocks] == [
            "<p>first comment</p>",
            "<p>second comment</p>",
        ]
        _intent(ws, "toggle", key)
        action_key = ["alpha-one", "pr/a.json", 1, None]
        action = _intent(ws, "preview", action_key, "on")["editor"]["structured_preview"]
        assert len(action["blocks"]) == 1
        assert action["blocks"][0]["html"] == "<p>second</p>"
        _intent(ws, "toggle", action_key)
        comment_key = ["alpha-one", "pr/a.json", 1, 0]
        comment = _intent(ws, "preview", comment_key, "on")["editor"]["structured_preview"]
        assert comment["blocks"][0]["html"] == ""
        assert comment["blocks"][0]["comments"][0]["body"] == "<p>second comment</p>"


def test_outbox_marked_publication_asks_once_and_pins_each_apply():
    from tests.web_fakes import wait_until

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        source = factory.only
        source.view_rows["outbox"] = [
            {
                "listing": json.loads(
                    _listing(
                        _proposal(), _proposal("issue/b.json", revision="r2"), name="alpha-one"
                    )
                ),
                "sent": [],
            }
        ]

        def intent(*args, **kwargs):
            reply = _intent(ws, *args, **kwargs)
            assert reply["error"] is None
            return reply["editor"]

        def finish(run, status, output):
            source.entries[run.entry_id] = ActionEntry(
                run.entry_id,
                run.argv,
                run.cwd,
                run.target,
                run.origin,
                run.transport,
                run.repo_root,
                run.prefix,
                status=status,
                finished=True,
                state="done" if status == 0 else "failed",
                output=output,
            )

        from jailbee.state_service.protocol import ActionViewReply

        original = source.action_view

        def plan_view(view, name, excluded, timeout=5.0, argv=None, environment=None):
            if argv and "--dry-run" in argv:
                plan = (
                    _plan(notes=["First plan detail"])
                    if argv[3] == "pr/a.json"
                    else _plan(proposal="issue/b.json", revision="r2", notes=["Second plan detail"])
                )
                return ActionViewReply("plan", [{"ok": True, "stdout": plan}])
            return original(view, name, excluded, timeout, argv)

        source.action_view = plan_view
        rows = intent()["rows"]
        for row in rows:
            intent("mark", row["key"])
        state = intent("publish")
        assert state["question"] is None
        assert state["publish_confirmation"]["phase"] == "planning"
        wait_until(lambda: intent("state")["publish_confirmation"]["phase"] == "confirm")
        state = intent("state")
        assert state["question"] is None
        question = state["publish_confirmation"]
        assert (question["phase"], question["count"]) == ("confirm", 2)
        assert (
            "First plan detail" in question["lines"] and "Second plan detail" in question["lines"]
        )
        assert not source.runs

        intent("answer", value="publish")
        first = source.runs[-1]
        assert first.argv == ["outbox", "apply", "alpha-one", "pr/a.json", "--revision", "r1", "-y"]
        finish(first, 1, "Proposal changed; refresh the outbox")
        wait_until(lambda: len(source.runs) == 2)
        second = source.runs[-1]
        assert second.argv == [
            "outbox",
            "apply",
            "alpha-one",
            "issue/b.json",
            "--revision",
            "r2",
            "-y",
        ]
        assert intent("state")["question"] is None
        finish(second, 0, "Published issue")
        state = intent("state")
        assert state["question"] is None
        assert state["status"] == [
            "pr/a.json: Proposal changed; refresh the outbox",
            "issue/b.json: Published issue",
        ]


def test_outbox_intent_serializes_publication_completion(mocker):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from unittest.mock import Mock

    from jailbee.web.outbox import outbox_view
    from jailbee.web.protocol import GetActionView
    from tests.web_fakes import container, repo_group

    actions = Mock()
    actions.outboxes = {}
    actions.ctx.scope.excluded = frozenset()
    actions.view_groups.return_value = [repo_group("alpha", container("alpha-one"))]
    actions.ctx.deps.action_policy = RemoteWebConfig(commands={"mode": "full"})
    actions.ctx.hub.source.action_view.return_value = SimpleNamespace(
        error=None, rows=[{"listing": {"schema": 1, "containers": []}, "sent": []}]
    )
    message = GetActionView(request_id="one", view="outbox", name="alpha-one", dialog_id="one")
    outbox_view(actions, message)
    runner, controller = actions.outboxes["one"]
    entered, release, completed, polling = (threading.Event() for _ in range(4))

    def intent(*args):
        def can_enter_from_another_thread():
            acquired = runner.lock.acquire(blocking=False)
            if acquired:
                runner.lock.release()
            return acquired

        with ThreadPoolExecutor(max_workers=1) as probe:
            assert not probe.submit(can_enter_from_another_thread).result(timeout=5), (
                "Publication completion can enter during an active intent"
            )
        entered.set()
        assert release.wait(5), "Test failed to release the intent"

    mocker.patch.object(controller, "intent", side_effect=intent)
    runner.pending[1] = lambda result: completed.set()
    actions.ctx.hub.source.action_entries.return_value = {
        1: SimpleNamespace(finished=True, status=0, error=None, output="")
    }
    actions.ctx.hub.source.action_rejection.return_value = None
    # The request first polls; only inject completion once its intent has begun.
    saved = runner.pending.pop(1)

    def poll():
        polling.set()
        runner.poll()

    with ThreadPoolExecutor(max_workers=2) as pool:
        request = pool.submit(outbox_view, actions, message.model_copy(update={"intent": "mark"}))
        try:
            assert entered.wait(5)
            runner.pending[1] = saved
            finish = pool.submit(poll)
            assert polling.wait(5)
            assert not completed.wait(scaled(0.1)), "Completion raced with the active intent"
        finally:
            release.set()
        request.result(timeout=5)
        finish.result(timeout=5)
    assert completed.is_set()


def _deps(factory, mode="full"):
    return WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": mode}),
    )


def _intent(ws, intent="refresh", key=None, value=None):
    send(
        ws,
        "get_action_view",
        request_id=intent,
        view="outbox",
        name="alpha-one",
        dialog_id="one",
        intent=intent,
        key=key,
        value=value,
    )
    return receive(ws, "action_view")


@pytest.mark.parametrize("mode", ["full", "disabled"])
def test_outbox_disabled_commands_refuse_listing(mode):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory, mode))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {"listing": {"schema": 1, "containers": []}, "sent": []}
        ]
        reply = _intent(ws)
        if mode == "disabled":
            assert reply["error"] is not None
            assert "commands disabled" in reply["error"]
            assert factory.only.view_queries == []
        else:
            assert reply["error"] is None
            assert len(factory.only.view_queries) == 1


def test_outbox_refuses_a_key_removed_since_the_shown_listing():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(_proposal(), name="alpha-one")), "sent": []}
        ]
        key = _intent(ws)["editor"]["rows"][0]["key"]
        factory.only.view_rows["outbox"] = [
            {"listing": {"schema": 1, "containers": []}, "sent": []}
        ]
        assert _intent(ws)["editor"]["rows"] == []
        reply = _intent(ws, "delete", key)
        assert reply["error"] == "Outbox row is no longer visible"
        assert factory.only.runs == []


@pytest.mark.parametrize(
    ("outbox", "kind", "url", "label"),
    [
        ("source", "pr", "https://github.com/o/r/pull/5", "PR #5 ↗"),
        ("review", "review", "https://github.com/o/r/pull/5", "Review on PR #5 ↗"),
        ("review", "reply", "https://github.com/o/r/pull/5", "Reply on PR #5 ↗"),
        ("review", "comment_edit", "https://github.com/o/r/pull/5", "PR #5 comment edit ↗"),
        ("review", "description", "https://github.com/o/r/pull/5", "PR #5 description ↗"),
        ("review", "state", "https://github.com/o/r/pull/5", "PR #5 state ↗"),
        ("review", "unknown", "https://github.com/o/r/pull/5", "PR #5 ↗"),
        ("issue", "comment", "https://github.com/o/r/issues/5", "Comment on issue #5 ↗"),
        ("issue", "create", "https://github.com/o/r/issues/5", "Issue #5 ↗"),
        ("issue", "labels", "https://github.com/o/r/issues/5", "Issue #5 ↗"),
        ("issue", "project_set", "https://github.com/o/r/issues/5", "Issue #5 ↗"),
        ("issue", "unknown", "https://github.com/o/r/issues/5", "Issue #5 ↗"),
        ("issue", "comment", "http://unsafe", None),
        ("issue", "comment", "javascript:alert(1)", None),
    ],
)
def test_outbox_sent_only_exposes_https_links(outbox, kind, url, label):
    from dataclasses import asdict

    from tests.test_dashboard_outbox_sent import _item

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        row = asdict(_item(outbox=outbox, kind=kind, url=url).row)
        row["sent_at"] = row["sent_at"].isoformat()
        factory.only.view_rows["outbox"] = [
            {"listing": {"schema": 1, "containers": []}, "sent": [{"row": row, "gone": None}]}
        ]
        reply = _intent(ws)
        sent = next(row for row in reply["editor"]["rows"] if row["role"] == "sent")
        assert sent["sent"]["publisher"] == row["publisher"]
        assert sent["sent"]["timestamp"] == row["sent_at"]
        assert sent["sent"]["withdrawn"] is None
        assert sent["sent"]["uncertain"] is False
        if label is not None:
            assert sent["url"] == url
            assert sent["link_label"] == label
        else:
            assert "url" not in sent


def test_sent_refresh_moves_cursor_to_first_remaining_record():
    from jailbee.outbox.sent_view import row_json
    from tests.test_dashboard_outbox_sent import _item

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        payload = {
            "listing": {"schema": 1, "containers": []},
            "sent": [
                {"row": row_json(_item(id=2).row), "gone": None},
                {"row": row_json(_item(id=1).row), "gone": None},
            ],
        }
        factory.only.view_rows["outbox"] = [payload]
        view = _intent(ws)["editor"]
        assert view["tab"] == "sent"
        assert view["cursor"] == view["rows"][0]["key"]
        payload["sent"].pop(0)
        refreshed = _intent(ws)["editor"]
        assert refreshed["cursor"] == refreshed["rows"][0]["key"] == ["", "sent", 1, None]


def test_sent_withdrawn_uncertain_record_and_unsafe_url():
    from dataclasses import asdict

    from tests.test_dashboard_outbox_sent import _item

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        item = _item(
            gone="container destroyed",
            state="uncertain",
            publisher="orchestrator",
            url="javascript:alert(1)",
        )
        record = asdict(item.row)
        record["sent_at"] = item.row.sent_at.isoformat()
        factory.only.view_rows["outbox"] = [
            {
                "listing": {"schema": 1, "containers": []},
                "sent": [{"row": record, "gone": item.gone}],
            }
        ]
        row = _intent(ws)["editor"]["rows"][0]
        assert row["sent"] == {
            "timestamp": record["sent_at"],
            "publisher": "orchestrator",
            "kind": "issue/comment",
            "target": "o/r#5",
            "summary": "hello",
            "withdrawn": "container destroyed",
            "uncertain": True,
        }
        assert "url" not in row


def test_confirmed_web_drop_is_audited(mocker):
    from jailbee.state_service.protocol import ActionViewReply
    from jailbee.web.auth_admin import recent_events

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = _deps(factory)
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        source = factory.only
        listing = {"listing": json.loads(_listing(_proposal(), name="alpha-one")), "sent": []}
        source.view_rows["outbox"] = [listing]
        key = _intent(ws)["editor"]["rows"][0]["key"]
        original = source.action_view

        def action_view(view, name, excluded, **kwargs):
            if kwargs.get("argv", [])[:2] == ["outbox", "drop"]:
                return ActionViewReply("drop", [{"ok": True, "message": "Deleted"}])
            return original(view, name, excluded, **kwargs)

        mocker.patch.object(source, "action_view", side_effect=action_view)
        assert _intent(ws, "delete", key)["editor"]["question"]
        assert _intent(ws, "answer", value="yes")["error"] is None
        assert any(
            event.event == "action_run"
            and event.source == "outbox drop alpha-one pr/a.json --yes --revision r1"
            for event in recent_events(deps.engine)
        )


def test_child_only_marks_explain_why_bulk_publish_is_unavailable():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(_proposal(), name="alpha-one")), "sent": []}
        ]
        parent = _intent(ws)["editor"]["rows"][0]["key"]
        child = _intent(ws, "toggle", parent)["editor"]["rows"][1]["key"]
        editor = _intent(ws, "mark", child)["editor"]
        assert (editor["marked_count"], editor["publish_count"]) == (1, 0)
        assert "publishing works on whole proposals: mark the proposal row" in editor["status"]
        editor = _intent(ws, "mark", child)["editor"]
        assert "publishing works on whole proposals: mark the proposal row" not in editor["status"]


def test_publish_this_ignores_other_marks():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {
                "listing": json.loads(
                    _listing(
                        _proposal("pr/a.json"),
                        _proposal("pr/b.json", revision="r2"),
                        name="alpha-one",
                    )
                ),
                "sent": [],
            }
        ]
        rows = _intent(ws)["editor"]["rows"]
        a, b = rows[0]["key"], rows[1]["key"]
        assert _intent(ws, "mark", a)["editor"]["rows"][0]["marked"]
        assert _intent(ws, "publish-this", b)["error"] is None
        from tests.web_fakes import wait_until

        wait_until(lambda: any(q[3] and "--dry-run" in q[3] for q in factory.only.view_queries))
        assert not factory.only.runs
        assert [q[3] for q in factory.only.view_queries if q[3] and "--dry-run" in q[3]] == [
            [
                "outbox",
                "apply",
                "alpha-one",
                "pr/b.json",
                "--dry-run",
                "--foreign",
                "--revision",
                "r2",
                "-o",
                "json",
            ]
        ]


def test_publish_without_marks_publishes_the_cursor_proposal():
    from tests.web_fakes import wait_until

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {
                "listing": json.loads(
                    _listing(
                        _proposal("pr/a.json"),
                        _proposal("pr/b.json", revision="r2"),
                        name="alpha-one",
                    )
                ),
                "sent": [],
            }
        ]
        rows = _intent(ws)["editor"]["rows"]
        b = rows[1]["key"]
        _intent(ws, "toggle", b)
        action_key = [b[0], b[1], 1, None]
        # No marks: the footer's single button publishes the proposal under the cursor,
        # also when the cursor is on one of its actions.
        reply = _intent(ws, "publish", action_key)
        assert reply["error"] is None
        wait_until(lambda: any(q[3] and "--dry-run" in q[3] for q in factory.only.view_queries))
        assert not factory.only.runs
        plans = [q[3] for q in factory.only.view_queries if q[3] and "--dry-run" in q[3]]
        assert [argv[3] for argv in plans] == ["pr/b.json"]


def test_structured_preview_carries_action_state_receipt_and_attachments():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        attachment = {
            "id": "img",
            "name": "chart.png",
            "content_type": "image/png",
            "size": 123,
            "sha256": "abc123",
            "uses": [{"action_index": 1, "line": 3, "comment_index": 0}],
        }
        upload = {
            "digest": "d",
            "blob": "b1",
            "host": "github.com",
            "repository_id": 7,
            "name": "chart.png",
            "content_type": "image/png",
            "size": 123,
            "sha256": "abc123",
            "state": "uploaded",
            "url": "https://example.test/chart.png",
        }
        proposal = _proposal(
            actions=[
                _action(0, state="sent", receipt="comment 99"),
                _action(1, state="pending"),
            ],
            attachments=[attachment],
            uploads=[upload],
        )
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(proposal, name="alpha-one")), "sent": []}
        ]
        preview = _intent(ws)["editor"]["structured_preview"]
        assert [(b["state"], b["receipt"]) for b in preview["blocks"]] == [
            ("sent", "comment 99"),
            ("pending", None),
        ]
        assert preview["attachments"] == [
            {
                "id": "img",
                "name": "chart.png",
                "content_type": "image/png",
                "size": 123,
                "sha256": "abc123",
                "uses": ["action 1 comment 0 line 3"],
            }
        ]
        assert preview["uploads"] == [
            {
                "blob": "b1",
                "host": "github.com",
                "repository_id": 7,
                "state": "uploaded",
                "url": "https://example.test/chart.png",
            }
        ]
        # An action row shows only the attachments its action uses.
        _intent(ws, "toggle", _intent(ws)["editor"]["rows"][0]["key"])
        first = _intent(ws, "preview", ["alpha-one", "pr/a.json", 0, None], "on")["editor"]
        assert first["structured_preview"]["attachments"] == []
        # An upload belongs to the attachment it carries: hidden with it.
        assert first["structured_preview"]["uploads"] == []
        second = _intent(ws, "preview", ["alpha-one", "pr/a.json", 1, None], "on")["editor"]
        assert [a["id"] for a in second["structured_preview"]["attachments"]] == ["img"]
        assert [u["blob"] for u in second["structured_preview"]["uploads"]] == ["b1"]
        plain = _proposal(actions=[_action(0)])
        factory.only.view_rows["outbox"] = [
            {"listing": json.loads(_listing(plain, name="alpha-one")), "sent": []}
        ]
        again = _intent(ws, "refresh")["editor"]["structured_preview"]
        assert again["attachments"] == [] and again["uploads"] == []


def test_delete_this_ignores_other_marks_and_pins_revision():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [
            {
                "listing": json.loads(
                    _listing(
                        _proposal("pr/a.json"),
                        _proposal("pr/b.json", revision="r2"),
                        name="alpha-one",
                    )
                ),
                "sent": [],
            }
        ]
        rows = _intent(ws)["editor"]["rows"]
        a, b = rows[0]["key"], rows[1]["key"]
        _intent(ws, "mark", a)
        _intent(ws, "preview", b, "on")
        assert _intent(ws, "delete-this")["error"] == "An Outbox row is required"
        assert (
            _intent(ws, "delete-this", ["alpha-one", "pr/missing.json", None, None])["error"]
            == "Outbox row is no longer visible"
        )
        result = _intent(ws, "delete-this", b)
        assert result["error"] is None
        question = result["editor"]["question"]
        assert "pr/b.json (whole)" in question["lines"]
        assert "pr/a.json (whole)" not in question["lines"]
        result = _intent(ws, "answer", value="yes")
        assert any(row["key"] == a and row["marked"] for row in result["editor"]["rows"])
        assert any("pr/b.json" in str(q) and "r2" in str(q) for q in factory.only.view_queries)
