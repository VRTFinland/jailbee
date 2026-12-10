"""Structured tree facts through the authenticated browser action boundary."""

import json

from fastapi.testclient import TestClient

from jailbee.web.app import create_app
from tests.test_dashboard_outbox_flow import _action, _comment, _listing, _proposal
from tests.test_web_actions import receive, send
from tests.test_web_outbox import _deps, _intent
from tests.web_fakes import FakeSourceFactory, snapshot


def test_mixed_rows_keep_kinds_nested_targets_and_publication_states():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    listing = json.loads(
        _listing(
            _proposal(
                actions=[
                    _action(0, kind="review", title="Review sync", comments=[_comment(0)]),
                    _action(1, kind="reply", reply_to=234, state="applied"),
                ]
            ),
            _proposal(
                "issue/failed.json",
                state="failed",
                error="Publication refused",
                actions=[_action(0, title="Fix migration", target="85")],
            ),
            _proposal(
                "issue/uncertain.json",
                state="uncertain",
                actions=[_action(0, kind="create", target="@new", title="Investigate")],
            ),
            name="alpha-one",
        )
    )
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [{"listing": listing, "sent": []}]
        view = _intent(ws)["editor"]
        assert [(r["kind"], r["target"], r["state"]) for r in view["rows"]] == [
            ("pr", "o/r#42", "pending"),
            ("issue", "o/r#85", "failed"),
            ("issue", "o/r", "uncertain"),
        ]
        proposal = view["rows"][0]
        assert proposal["has_children"] and proposal["markable"]
        expanded = _intent(ws, "expand", proposal["key"])["editor"]
        action = expanded["rows"][1]
        assert (action["kind"], action["depth"], action["state"]) == ("review", 1, "pending")
        comments = _intent(ws, "expand", action["key"])["editor"]["rows"]
        comment = comments[2]
        assert (comment["role"], comment["depth"], comment["target"]) == ("comment", 2, "a.py:1")
        assert comment["title"] == "comment 0"
        assert not comment["has_children"]
        marked = _intent(ws, "mark", proposal["key"])["editor"]["rows"]
        assert all(r["marked"] for r in marked if r["key"][1] == "pr/a.json")
        assert not any(r["marked"] for r in marked if r["kind"] == "issue")


def test_projects_draftability_from_the_staged_manifests(tmp_path):
    from jailbee.outbox.inspect import overview_json
    from tests.test_outbox_inspect import _container, _pr_manifest, issue_files, store

    views = overview_json(
        [
            _container(
                tmp_path,
                store(
                    "pr",
                    {
                        "review.json": _pr_manifest(
                            [
                                {
                                    "type": "review",
                                    "event": "COMMENT",
                                    "body": "Review",
                                    "comments": [{"path": "a.py", "line": 1, "body": "See this"}],
                                }
                            ]
                        ),
                        "reply.json": _pr_manifest(
                            [{"type": "reply", "comment_id": 42, "body": "Reply"}]
                        ),
                        "comment.json": _pr_manifest([{"type": "comment", "body": "Comment"}]),
                    },
                ),
                store("issue", issue_files()),
            ),
        ]
    )
    views["containers"][0]["name"] = "alpha-one"
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [{"listing": views, "sent": []}]
        view = _intent(ws)["editor"]
        assert {row["key"][1]: row["draftable"] for row in view["rows"]} == {
            "pr/review.json": True,
            "pr/reply.json": True,
            "pr/comment.json": False,
            "issue/001.json": False,
        }


def test_unavailable_container_header_keeps_the_refusal_reason():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    listing = json.loads(_listing(name="alpha-one", error="Outbox is unreadable"))
    with (
        TestClient(create_app(_deps(factory))) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["outbox"] = [{"listing": listing, "sent": []}]
        header = _intent(ws)["editor"]["rows"][0]
        assert header["role"] == "header"
        assert header["title"] == "one: Outbox is unreadable"
