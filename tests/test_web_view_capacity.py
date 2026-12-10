"""Browser view reads reject overload instead of exhausting shared workers."""

import threading

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.state_service.protocol import ActionViewReply
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.load_env import scaled
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSnapshotSource, FakeSourceFactory, snapshot


def test_browser_view_workers_are_bounded_across_disconnects(monkeypatch):
    release = threading.Event()
    started = [threading.Event() for _ in range(4)]
    calls = []
    lock = threading.Lock()

    def read(self, *args, **kwargs):
        with lock:
            index = len(calls)
            calls.append(args)
        if index < 4:
            started[index].set()
        assert release.wait(5)
        return ActionViewReply("fake", [])

    monkeypatch.setattr(FakeSnapshotSource, "action_view", read)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    # An unbounded implementation returns normally after this release, so failure
    # is an assertion on the missing busy refusal, never a hung socket read.
    deadline = threading.Timer(3, release.set)
    deadline.start()
    try:
        with TestClient(create_app(deps)) as client:
            with client.websocket_connect("/api/ws") as one:
                send(one, "auth", token="")
                receive(one, "hello")
                for index in range(2):  # timing-policy: distinct requests
                    send(one, "get_action_view", request_id=str(index), view="accounts")
                    assert started[index].wait(scaled(2))
                send(one, "get_action_view", request_id="overflow", view="accounts")
                reply = receive(one, "action_view")
                assert (
                    reply["request_id"] == "overflow" and "busy" in (reply["error"] or "").lower()
                )
                with client.websocket_connect("/api/ws") as two:
                    send(two, "auth", token="")
                    receive(two, "hello")
                    for index in range(2, 4):  # timing-policy: distinct requests
                        send(two, "get_action_view", request_id=str(index), view="accounts")
                        assert started[index].wait(scaled(2))
                with client.websocket_connect("/api/ws") as three:
                    send(three, "auth", token="")
                    receive(three, "hello")
                    send(three, "get_action_view", request_id="global-overflow", view="accounts")
                    reply = receive(three, "action_view")
                    assert reply["request_id"] == "global-overflow"
                    assert "busy" in (reply["error"] or "").lower()
                    assert len(calls) == 4
    finally:
        release.set()
        deadline.cancel()
        deadline.join()
