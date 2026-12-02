"""Outbox dialog behavior through the browser action boundary."""

import json

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.state_service.protocol import ActionEntry
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_dashboard_outbox_flow import _action, _listing, _proposal
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, snapshot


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
                _proposal(actions=[_action(0, title="Review title", body="Exact published text")]),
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
            result = receive(ws, "action_view")
            assert result["error"] is None
            return result["editor"]

        initial = intent("refresh")
        key = initial["rows"][0]["key"]
        assert "Exact published text" in "\n".join(initial["preview"])
        assert intent("toggle", key)["rows"][1]["role"] == "action"
        question = intent("delete", key)["question"]
        assert "pr/a.json (whole)" in question["lines"]
        intent("cancel")
        # Unmarked publication is interactive and pins exactly the shown revision.
        intent("publish", key)
        run = factory.only.runs[-1]
        assert run.argv == ["outbox", "apply", "alpha-one", "pr/a.json", "--revision", "r1"]
        assert "--force" not in run.argv and "--foreign" not in run.argv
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
        state = intent("state")
        assert "Proposal changed" in "\n".join(state["status"])
        assert intent("mark", key)["rows"][0]["marked"] is True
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
            "alpha-one",
            "alpha-two",
        ]


def test_outbox_marked_publication_pins_each_apply_and_continues_after_close():
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionQuestion
    from tests.web_fakes import wait_until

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
        source = factory.only
        source.view_rows["outbox"] = [
            {
                "listing": json.loads(
                    _listing(_proposal(), _proposal("issue/b.json"), name="alpha-one")
                ),
                "sent": [],
            }
        ]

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
            result = receive(ws, "action_view")
            assert result["error"] is None
            return result["editor"]

        rows = intent("refresh")["rows"]
        for row in rows:
            intent("mark", row["key"])
        intent("publish")
        plan = source.runs[-1]
        # Web cannot use --yes: the CLI owns consent for every marked proposal.
        apply = plan
        assert apply.argv == ["outbox", "apply", "alpha-one", "pr/a.json", "--revision", "r1"]
        assert "--foreign" not in apply.argv and "--force" not in apply.argv
        assert len(source.runs) == 1
        intent("close")
        source.entries[apply.entry_id] = ActionEntry(
            apply.entry_id,
            apply.argv,
            apply.cwd,
            apply.target,
            apply.origin,
            apply.transport,
            apply.repo_root,
            apply.prefix,
            state="awaiting",
        )
        source.questions[apply.entry_id] = ActionQuestion(
            apply.entry_id, 9, Prompt(9, "confirm", "Confirm foreign plan?"), True
        )
        source.push(snapshot("alpha-one", seq=2))
        send(ws, "get_action_state")
        receive(ws, "action_state")
        source.questions.clear()
        source.entries[apply.entry_id] = __import__("dataclasses").replace(
            source.entries[apply.entry_id], state="done", finished=True, status=0
        )
        wait_until(lambda: len(source.runs) == 2)
        followup = source.runs[-1]
        assert followup.argv == ["outbox", "apply", "alpha-one", "issue/b.json", "--revision", "r1"]
        source.push(snapshot("alpha-one", seq=3))
        started = receive(ws, "action_started")
        while started["entry_id"] != followup.entry_id:
            started = receive(ws, "action_started")
        assert started["request_id"].startswith("outbox-one-")
        source.entries[followup.entry_id] = ActionEntry(
            followup.entry_id,
            followup.argv,
            followup.cwd,
            followup.target,
            followup.origin,
            followup.transport,
            followup.repo_root,
            followup.prefix,
            finished=True,
            state="done",
            status=0,
        )
