"""Messages with attachments, from the queue to the pane: who may still send, and what a
revoked login, a departed client or a stopping server does to one.

The container scripts run for real (`FakeIncusBinary`); only the pane is a fake.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from jailbee.agent_input import Outcome
from jailbee.db import get_engine
from jailbee.db.models import WebAuthEvent
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.client import AWAITING_STATE
from jailbee.web import messages, uploads
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.messages import STOPPING
from jailbee.web.model_changes import ModelChangeResult
from jailbee.web.server import DashboardServer
from tests.fake_incus import FakeIncusBinary
from tests.load_env import scaled
from tests.web_fakes import FakeSourceFactory, pin_sequence, snapshot_of
from tests.web_serving import running

MIB = 1048576
BOUNDARY = b"--b\r\n"


def url(session: str = "s") -> str:
    return f"/api/repos/alpha/sessions/claude/{session}/messages"


def eventually(check) -> bool:
    deadline = time.monotonic() + scaled(10)
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


@dataclass
class Pane:
    """The agent's end. A message containing ``wait`` holds the pane until ``release``."""

    sent: list[str] = field(default_factory=list)
    busy: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    result: Outcome = field(default_factory=lambda: Outcome("delivered", "Delivered"))
    refused_before_paste: Outcome | None = None
    """How a send ends that never gets as far as the paste."""

    def send(
        self, cfg, incus, owner, session_id, text, *, before_submit, prepare_seconds
    ) -> Outcome:
        assert prepare_seconds <= 30, "a stopping server waits for this"
        if self.refused_before_paste is not None:
            return self.refused_before_paste
        if (refusal := before_submit()) is not None:
            return refusal
        if "wait" in text:
            self.busy.set()
            assert self.release.wait(scaled(30)), "the test did not release the pane"
        self.sent.append(text)
        return self.result


@dataclass
class Rig:
    app: object
    fake: FakeIncusBinary
    pane: Pane
    pin: PinHolder
    container: Path

    @property
    def ctx(self):
        return self.app.state.web

    @property
    def stored(self) -> list[Path]:
        """What lies in the container's upload folder, finished or not."""
        return [path for path in self.container.rglob("*") if path.is_file()]

    @property
    def audited(self) -> list[str]:
        with Session(self.ctx.deps.engine) as db:
            query = select(WebAuthEvent.method).where(col(WebAuthEvent.event) == "agent_message")
            return list(db.exec(query.order_by(col(WebAuthEvent.id))))

    def waiting(self, count: int, session: str = "s") -> bool:
        sends = self.ctx.model_changes.stripe(("alpha", "claude", session)).sending
        key = ("alpha", "claude", session)
        return eventually(lambda: key in sends and sends[key].count >= count)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    inside = tmp_path / "container"
    inside.mkdir()
    for script in ("_WRITE", "_CLEANUP"):
        moved = getattr(uploads, script).replace("'/tmp'", repr(str(inside)))
        monkeypatch.setattr(uploads, script, moved)
    fake, pane, pin = FakeIncusBinary(tmp_path), Pane(), PinHolder(generate=pin_sequence())
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, fake.incus(), "alpha-1"))
    monkeypatch.setattr("jailbee.agent_input.send", pane.send)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()), engine=get_engine(), pin=pin
    )
    app = create_app(deps)
    monkeypatch.setattr(app.state.web.repo_sessions, "transcript_exists", lambda *args: True)
    yield Rig(app, fake, pane, pin, inside)
    pane.release.set()
    deps.engine.dispose()


@pytest.fixture
def client(rig):
    with TestClient(rig.app, base_url="http://localhost") as client:
        answer = client.post(
            "/api/auth", json={"method": "pin", "pin": rig.pin.current, "device_name": "reader"}
        )
        client.headers["Authorization"] = f"Bearer {answer.json()['token']}"
        yield client


def stall_writes(monkeypatch) -> None:
    """A container write that takes some of its input and then goes on for ever."""
    stuck = uploads._WRITE.replace(
        "  f.write(chunk)", "  f.write(chunk); f.flush(); time.sleep(600)"
    )
    assert stuck != uploads._WRITE
    monkeypatch.setattr(uploads, "_WRITE", "import time\n" + stuck)


def token_of(client) -> str:
    return client.headers["Authorization"].removeprefix("Bearer ")


CHANGES = {
    "revoked": lambda rig, client, patch: rig.ctx.sessions.revoke(token_of(client)),
    "locked": lambda rig, client, patch: patch.setattr(
        rig.ctx.session_lock, "state", lambda _: "locked"
    ),
    "scope": lambda rig, client, patch: setattr(
        rig.ctx, "deps", replace(rig.ctx.deps, repo_scope=RemoteRepoScope(frozenset({"alpha"})))
    ),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_queued_message_needs_a_valid_login_when_its_turn_comes(rig, client, monkeypatch, change):
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(client.post, url(), json={"text": "wait"})
        assert rig.pane.busy.wait(scaled(10))
        upload = pool.submit(client.post, url(), files={"files": ("a", b"x")})
        text = pool.submit(client.post, url(), json={"text": "text"})
        assert rig.waiting(3)
        CHANGES[change](rig, client, monkeypatch)
        rig.pane.release.set()
        assert first.result().json()["code"] == "delivered"  # It had begun.
        assert upload.result().json()["code"] == "permission_denied"
        assert text.result().json()["code"] == "permission_denied"
    assert rig.pane.sent == ["wait"]
    assert rig.fake.calls == []  # Nothing was even written.
    assert sorted(rig.audited) == ["delivered", "permission_denied", "permission_denied"]


@pytest.mark.parametrize("change", CHANGES)
def test_a_login_lost_during_the_write_leaves_nothing_behind(rig, client, monkeypatch, change):
    write = uploads.write
    during = []

    def write_then_change(*args, **kwargs):
        written = write(*args, **kwargs)
        during.extend(rig.stored)
        CHANGES[change](rig, client, monkeypatch)
        return written

    monkeypatch.setattr(uploads, "write", write_then_change)
    answer = client.post(url(), files=[("files", ("a", b"x")), ("files", ("b", b"y"))])
    assert answer.json()["code"] == "permission_denied"
    assert len(during) == 2
    assert rig.stored == []
    assert rig.pane.sent == []
    assert rig.audited == ["permission_denied"]


@pytest.mark.parametrize("code", ["pane_busy", "waiting_at_dialog", "no_pane"])
def test_a_message_that_never_reached_the_paste_leaves_no_files(rig, client, monkeypatch, code):
    write = uploads.write
    during = []

    def observe(*args, **kwargs):
        written = write(*args, **kwargs)
        during.extend(rig.stored)
        return written

    monkeypatch.setattr(uploads, "write", observe)
    rig.pane.refused_before_paste = Outcome(code, "")
    answer = client.post(url(), files=[("files", ("a", b"x")), ("files", ("b", b"y"))])
    assert answer.json()["code"] == code
    assert len(during) == 2
    assert rig.stored == []
    assert rig.audited == [code]


def test_a_paste_that_failed_keeps_the_files(rig, client):
    """The agent may have their paths."""
    rig.pane.result = Outcome("delivery_error", "Delivery was not confirmed")
    answer = client.post(url(), files={"files": ("a", b"x")})
    assert answer.json()["code"] == "delivery_error"
    assert len(rig.stored) == 1


@pytest.mark.parametrize("result", ["delivered", "no_pane", "write fails"])
def test_the_spool_is_freed_however_the_send_ends(rig, client, monkeypatch, result):
    rig.pane.result = Outcome(result, "")
    seen = []
    write = uploads.write

    def observe(incus, owner, session, files, **kwargs):
        seen.extend(item.file for item in files)
        assert not any(file.closed for file in seen)
        return write(incus, owner, session, files, **kwargs)

    monkeypatch.setattr(uploads, "write", observe)
    if result == "write fails":
        monkeypatch.setattr(uploads, "_WRITE", "raise SystemExit(1)")
    answer = client.post(url(), files=[("files", ("a", b"x")), ("files", ("b", b"y"))])
    assert answer.status_code == (500 if result == "write fails" else 200)
    assert [file.closed for file in seen] == [True, True]
    assert rig.ctx.transfers._spooled == 0


def test_a_container_write_gets_time_in_proportion_to_its_size(rig, client, monkeypatch):
    allowed = []
    original = type(rig.fake.incus()).exec_bytes

    def observe(self, *args, timeout, **kwargs):
        allowed.append(timeout)
        return original(self, *args, timeout=timeout, **kwargs)

    monkeypatch.setattr("jailbee.incus.Incus.exec_bytes", observe)
    files = [("files", ("a", b"x")), ("files", ("b", b"y" * (5 * MIB + 1)))]
    assert client.post(url(), files=files).json()["code"] == "delivered"
    assert allowed == [31, 36]


def test_a_text_message_passes_the_uploads_of_other_sessions(rig, client, monkeypatch):
    writing = threading.Semaphore(0)

    def write(*args, **kwargs):
        writing.release()
        assert rig.pane.release.wait(scaled(30))
        return []

    monkeypatch.setattr(uploads, "write", write)
    with ThreadPoolExecutor(8) as pool:
        large = [
            pool.submit(client.post, url(f"s{n}"), files={"files": ("a", b"x")}) for n in range(8)
        ]
        for _ in range(4):
            assert writing.acquire(timeout=scaled(10))
        assert eventually(lambda: rig.ctx.transfers._spooled == 8)
        try:
            refused = client.post(url("other"), files={"files": ("a", b"x")})
            plain = client.post(url("other"), json={"text": "json"})
            form = client.post(url("other"), files={"text": (None, "form")})
        finally:
            rig.pane.release.set()
        assert refused.status_code == 503
        assert "Too many uploads" in refused.json()["detail"]
        assert [plain.json()["code"], form.json()["code"]] == ["delivered", "delivered"]
        assert {item.result().json()["code"] for item in large} == {"delivered"}


# --- A request that ends before its message does. ---


def test_a_cancelled_request_does_not_take_its_files_from_the_delivery(rig, client, monkeypatch):
    writing, go, content = threading.Event(), threading.Event(), []

    def write(incus, owner, session, files, **kwargs):
        writing.set()
        assert go.wait(scaled(10))
        content.append(files[0].file.read())
        return [{"path": "/tmp/a"}]

    monkeypatch.setattr(uploads, "write", write)

    async def run():
        transport = httpx.ASGITransport(app=rig.app)
        headers = dict(client.headers)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
            post = asyncio.create_task(
                http.post(url(), files={"files": ("a", b"abc")}, headers=headers)
            )
            assert await asyncio.to_thread(writing.wait, scaled(10))
            post.cancel()
            await asyncio.gather(post, return_exceptions=True)
            go.set()
            async with asyncio.timeout(scaled(10)):
                await rig.ctx.transfers.sends_finished()

    asyncio.run(run())
    assert content == [b"abc"]
    assert rig.pane.sent == ["[attachment: /tmp/a]"]
    assert rig.audited == ["delivered"]
    assert rig.ctx.transfers._spooled == 0


def test_a_cancelled_request_leaves_the_queue(rig, client):
    """The client is still connected, so only the cancellation tells."""

    async def run():
        transport = httpx.ASGITransport(app=rig.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=dict(client.headers)
        ) as http:
            first = asyncio.create_task(http.post(url(), json={"text": "wait"}))
            assert await asyncio.to_thread(rig.pane.busy.wait, scaled(10))
            queued = asyncio.create_task(http.post(url(), files={"files": ("a", b"x")}))
            assert await asyncio.to_thread(rig.waiting, 2)
            queued.cancel()
            await asyncio.gather(queued, return_exceptions=True)
            given_up = await asyncio.to_thread(eventually, lambda: rig.audited == ["client_gone"])
            rig.pane.release.set()
            assert (await first).json()["code"] == "delivered"
            async with asyncio.timeout(scaled(10)):
                await rig.ctx.transfers.sends_finished()
            return given_up

    assert asyncio.run(run()), "it stayed in the queue"
    assert rig.pane.sent == ["wait"]
    assert rig.audited == ["client_gone", "delivered"]
    assert rig.ctx.transfers._spooled == 0


# --- Over a real socket: disconnects and shutdown. ---


@pytest.fixture
def served(rig):
    rig.ctx.transfers.stop_grace_seconds = 0.5
    with running(rig.app) as run:
        yield run
        rig.pane.release.set()


def post(served, headers, *, files: bytes | None = None, text: str | None = None):
    connection = served.connect()
    if files is None:
        body, kind = json.dumps({"text": text}).encode(), "application/json"
    else:
        body = (
            BOUNDARY
            + b'Content-Disposition: form-data; name="files"; filename="a"\r\n\r\n'
            + files
            + b"\r\n--b--\r\n"
        )
        kind = "multipart/form-data; boundary=b"
    connection.request("POST", url(), body, {**headers, "Content-Type": kind})
    return connection


def answer(connection, seconds: float = 10) -> tuple[int, dict[str, str]]:
    connection.sock.settimeout(scaled(seconds))
    try:
        response = connection.getresponse()
    except TimeoutError:
        pytest.fail("the server did not answer in time")
    result = response.status, json.loads(response.read())
    connection.close()
    return result


@pytest.mark.parametrize("kind", ["upload", "text"])
def test_a_client_that_leaves_the_queue_sends_nothing(rig, served, kind):
    headers = served.log_in(rig.pin.current)
    first = post(served, headers, text="wait")
    assert rig.pane.busy.wait(scaled(10))
    left = post(served, headers, **({"files": b"x"} if kind == "upload" else {"text": "again"}))
    assert rig.waiting(2)
    left.close()
    connections = served.server.server_state.connections
    assert eventually(lambda: len(connections) == 1), "the server did not notice"
    # Given up at once, not when its turn comes: the slot is needed by other sessions.
    assert eventually(lambda: rig.audited == ["client_gone"])
    assert rig.ctx.transfers._spooled == 0
    rig.pane.release.set()
    assert answer(first)[0] == 200
    assert eventually(lambda: len(rig.audited) == 2)
    assert rig.audited == ["client_gone", "delivered"]
    assert rig.pane.sent == ["wait"]
    assert rig.fake.calls == []


def test_a_client_that_left_since_the_last_poll_sends_nothing(rig, served, monkeypatch):
    monkeypatch.setattr(messages, "CLIENT_POLL_SECONDS", 3600)
    headers = served.log_in(rig.pin.current)
    first = post(served, headers, text="wait")
    assert rig.pane.busy.wait(scaled(10))
    left = post(served, headers, files=b"x")
    assert rig.waiting(2)
    time.sleep(0.3)  # Its only poll is over by now.
    left.close()
    connections = served.server.server_state.connections
    assert eventually(lambda: len(connections) == 1), "the server did not notice"
    rig.pane.release.set()
    assert answer(first)[0] == 200
    assert eventually(lambda: len(rig.audited) == 2)
    assert sorted(rig.audited) == ["client_gone", "delivered"]
    assert rig.pane.sent == ["wait"]
    assert rig.ctx.transfers._spooled == 0


def test_a_client_that_leaves_during_the_write_does_not_take_its_files(rig, served, monkeypatch):
    monkeypatch.setattr(messages, "CLIENT_POLL_SECONDS", 0.02)
    writing, go, content = threading.Event(), threading.Event(), []

    def write(incus, owner, session, files, **kwargs):
        writing.set()
        assert go.wait(scaled(20))
        content.append(None if files[0].file.closed else files[0].file.read())
        return [{"path": "/tmp/a"}]

    monkeypatch.setattr(uploads, "write", write)
    connection = post(served, served.log_in(rig.pin.current), files=b"abc")
    assert writing.wait(scaled(10))
    connection.close()
    assert eventually(lambda: not served.server.server_state.connections)
    time.sleep(0.5)  # Many polls.
    assert rig.ctx.transfers._spooled == 1
    go.set()
    assert eventually(lambda: rig.audited == ["delivered"])
    assert content == [b"abc"]
    assert rig.ctx.transfers._spooled == 0


def test_a_delivery_that_has_begun_outlives_its_client(rig, served):
    headers = served.log_in(rig.pin.current)
    connection = post(served, headers, text="wait")
    assert rig.pane.busy.wait(scaled(10))
    connection.close()
    assert eventually(lambda: not served.server.server_state.connections)
    rig.pane.release.set()
    assert eventually(lambda: rig.audited == ["delivered"])
    assert rig.pane.sent == ["wait"]


def test_stopping_refuses_the_queue_and_soon_ends_the_write(rig, served, monkeypatch):
    stall_writes(monkeypatch)
    rig.ctx.transfers.stop_grace_seconds = scaled(3)
    headers = served.log_in(rig.pin.current)
    active = post(served, headers, files=b"x" * MIB)
    assert eventually(lambda: any(path.stat().st_size for path in rig.stored))
    queued = post(served, headers, files=b"y")
    assert rig.waiting(2)
    receiving = served.connect()
    receiving.putrequest("POST", url())
    for name, value in {**headers, "Content-Type": "multipart/form-data; boundary=b"}.items():
        receiving.putheader(name, value)
    receiving.putheader("Content-Length", "1000")
    receiving.endheaders(BOUNDARY)
    time.sleep(0.3)  # Its handler waits for the rest by now, or is refused at once as well.
    began = time.monotonic()
    served.stop()
    for connection in (queued, receiving):
        status, body = answer(connection)
        assert (status, body["detail"]) == (
            503,
            "The server is stopping. The message was not sent.",
        )
    assert len(rig.fake.unreaped()) == 1, "the write did not get its grace period"
    assert time.monotonic() - began < scaled(3)
    status, body = answer(active)
    assert (status, body["detail"]) == (503, STOPPING.message)
    assert served.stopped(10)
    assert rig.fake.unreaped() == []
    assert rig.stored == []
    assert rig.pane.sent == []
    assert rig.audited == ["server_stopping", "server_stopping"]
    assert rig.ctx.transfers._spooled == 0


def test_a_write_that_ends_within_the_grace_period_is_delivered(rig, served, monkeypatch):
    slow = uploads._WRITE.replace("  f.write(chunk)", "  f.write(chunk); time.sleep(1)")
    monkeypatch.setattr(uploads, "_WRITE", "import time\n" + slow)
    rig.ctx.transfers.stop_grace_seconds = scaled(10)
    connection = post(served, served.log_in(rig.pin.current), files=b"x")
    assert eventually(lambda: rig.stored)
    served.stop()
    assert answer(connection)[1]["code"] == "delivered"
    assert len(rig.pane.sent) == 1
    assert len(rig.stored) == 1


def test_a_grace_period_that_ends_before_the_paste_prevents_it(rig, client, monkeypatch):
    write = uploads.write

    def last_moment(*args, **kwargs):
        written = write(*args, **kwargs)
        rig.ctx.transfers.writes.stop()
        return written

    monkeypatch.setattr(uploads, "write", last_moment)
    response = client.post(url(), files=[("files", ("a", b"x"))])
    assert (response.status_code, response.json()["detail"]) == (503, STOPPING.message)
    assert rig.pane.sent == []
    assert rig.stored == []
    assert rig.audited == ["server_stopping"]


def test_a_server_told_to_stop_while_it_starts_stops_cleanly(rig):
    transfers = rig.ctx.transfers
    config = uvicorn.Config(rig.app, host="127.0.0.1", port=0)
    server = DashboardServer(config, transfers)
    server.should_exit = True
    asyncio.run(server.serve())
    assert server.started
    assert transfers.writes.stopped


def test_the_server_keeps_its_commands_from_the_terminals_ctrl_c(monkeypatch):
    from types import SimpleNamespace

    from jailbee.web import chat

    made = Mock()
    monkeypatch.setattr(chat, "Incus", made)
    monkeypatch.setattr(chat, "load_repo_config", lambda path: None)
    agent = SimpleNamespace(agent="claude", session_ids=["s"])
    owner = SimpleNamespace(name="alpha-1", agent_status=[agent])
    group = SimpleNamespace(prefix="alpha", repo_root="/repo", containers=[owner])
    ctx = SimpleNamespace(
        deps=SimpleNamespace(agent_chat=True, incus_factory=None),
        hub=SimpleNamespace(latest=lambda: SimpleNamespace(groups=[group])),
    )
    assert chat.target(ctx, "alpha", "claude", "s") == (None, made.return_value, "alpha-1")
    made.assert_called_once_with(new_session=True)


def test_stopping_waits_for_a_paste_that_has_begun(rig, served):
    connection = post(served, served.log_in(rig.pin.current), text="wait")
    assert rig.pane.busy.wait(scaled(10))
    served.stop()
    assert eventually(lambda: rig.ctx.transfers.writes.stopped)  # The grace period is over.
    assert not served.stopped(0.5)
    rig.pane.release.set()
    assert answer(connection)[1]["code"] == "delivered"
    assert served.stopped(10)
    assert rig.audited == ["delivered"]


def test_stopping_waits_for_a_paste_whose_request_was_cut_off(rig, served):
    served.server.config.timeout_graceful_shutdown = 1
    connection = post(served, served.log_in(rig.pin.current), text="wait")
    assert rig.pane.busy.wait(scaled(10))
    tasks = served.server.server_state.tasks
    served.stop()
    assert eventually(lambda: not tasks), "the request was not cut off"
    assert not served.stopped(0.5), "the server did not wait for the paste"
    assert rig.audited == []
    rig.pane.release.set()
    assert served.stopped(10)
    connection.close()
    assert rig.pane.sent == ["wait"]
    assert rig.audited == ["delivered"]


def test_a_request_that_never_ends_does_not_hold_up_shutdown(rig, served):
    assert served.server.config.timeout_graceful_shutdown == 60
    served.server.config.timeout_graceful_shutdown = 1
    connection = served.connect()
    connection.putrequest("POST", url())
    for name, value in served.log_in(rig.pin.current).items():
        connection.putheader(name, value)
    connection.putheader("Content-Type", "application/json")
    connection.putheader("Content-Length", "1000")
    connection.endheaders(b"{")
    time.sleep(0.3)
    served.stop()
    stopped = served.stopped(10)
    connection.close()
    assert stopped


# --- A model change that waits behind a send. ---


def test_a_model_change_expires_five_minutes_after_the_send_ends(rig, tmp_path):
    from jailbee.web import chat
    from jailbee.web.model_changes import LiveTarget, ModelChange

    now = [0.0]
    ctx = rig.ctx
    ctx.deps = replace(ctx.deps, auth_enabled=False, monotonic=lambda: now[0])
    key = ("alpha", "claude", "s")
    sends = chat.reserve(ctx, key)
    assert not isinstance(sends, Outcome)
    target = LiveTarget("alpha-1", tmp_path, (1, 1), "%1")
    ctx.model_changes.stripe(key).changes[key] = ModelChange(target, "opus", 300, "", "r", None)
    steps = []
    for at in (299, 1000):
        now[0] = at
        steps.append(chat.model_status(ctx, *key).code)
    chat.release(ctx, key, sends)
    for at in (1299, 1301):
        now[0] = at
        steps.append(chat.model_status(ctx, *key).code)
    assert steps == ["model_deferred", "model_deferred", "model_deferred", "model_expired"]


@pytest.mark.parametrize("kind", ["text", "upload", "model"])
def test_nothing_reaches_the_agent_from_retained_state(rig, client, monkeypatch, kind) -> None:
    """What the dashboard shows may be gone: sending waits for current state, unqueued."""
    changed = []

    def change(ctx, key, model, *_args):
        changed.append(model)
        return ModelChangeResult("model_awaiting", "Waiting")

    monkeypatch.setattr("jailbee.web.chat.change_model", change)
    asks = {
        "text": lambda: client.post(url(), json={"text": "hello"}),
        "upload": lambda: client.post(
            url(), data={"text": "hello"}, files=[("files", ("a.txt", b"content"))]
        ),
        "model": lambda: client.post(
            url().replace("/messages", "/model-change"),
            json={"model": "opus", "request_id": "a" * 32},
        ),
    }
    done = lambda: len(rig.pane.sent) + len(changed)  # noqa: E731  # one line reads better
    assert asks[kind]().status_code == 200
    assert done() == 1
    files = len(rig.stored)

    source = rig.ctx.hub.source
    source.disconnect()
    source.reconnect()  # answers again, but its state is still the old one
    refused = asks[kind]()
    assert refused.status_code == 503
    assert AWAITING_STATE in refused.json()["detail"]
    assert (done(), len(rig.stored)) == (1, files)

    source.push(snapshot_of())
    assert done() == 1
    assert asks[kind]().status_code == 200
    assert done() == 2
