"""Streamed downloads: the HTTP routes over the real `Incus` wrapper and container scripts."""

from __future__ import annotations

import asyncio
import http.client
import logging
import os
import threading
import time
import tracemalloc
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
import uvicorn
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebFilesConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web import downloads
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.server import DashboardServer, redacted_access_log
from tests.fake_incus import FakeIncusBinary
from tests.load_env import scaled
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    container,
    pin_sequence,
    repo_group,
    snapshot_of,
)
from tests.web_serving import running

MIB = 1048576
BASE = "/api/containers/alpha-c/files"


@dataclass
class Rig:
    app: object
    fake: FakeIncusBinary
    source: FakeSourceFactory
    pin: PinHolder
    clock: FakeClock
    now: list[float]

    @property
    def ctx(self):
        return self.app.state.web

    def log_in(self, client: TestClient, device: str = "reader") -> dict[str, str]:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": self.pin.current, "device_name": device}
        ).json()["token"]
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def rig(tmp_path, monkeypatch, make_cfg):
    from jailbee.web import files

    cfg = make_cfg(tmp_path)
    user = cfg.container_user.model_copy(update={"uid": 1000, "gid": 1000})
    monkeypatch.setattr(
        files, "load_repo_config", lambda path: cfg.model_copy(update={"container_user": user})
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    fake = FakeIncusBinary(tmp_path)
    source = FakeSourceFactory(
        initial=snapshot_of(
            repo_group("alpha", container("alpha-c"), container("alpha-d")),
        )
    )
    pin, clock, now = PinHolder(generate=pin_sequence()), FakeClock(), [1000.0]
    deps = WebDeps(
        snapshot_source=source,
        engine=get_engine(),
        pin=pin,
        clock=clock,
        monotonic=lambda: now[0],
        incus_factory=fake.incus,
    )
    yield Rig(create_app(deps), fake, source, pin, clock, now)
    deps.engine.dispose()


@pytest.fixture
def client(rig):
    with TestClient(rig.app, base_url="http://localhost") as client:
        client.headers.update(rig.log_in(client))
        yield client


def ticket(client: TestClient, path: object) -> str:
    response = client.post(f"{BASE}/download-ticket", json={"path": str(path)})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["url"]


def anonymous(client: TestClient, url: str, **kwargs):
    """A plain navigation: no Authorization header."""
    saved = client.headers.pop("Authorization")
    try:
        return client.get(url, **kwargs)
    finally:
        client.headers["Authorization"] = saved


def code(response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]["code"]


@pytest.mark.parametrize("size", [0, 5, 65536, 3 * 65536 + 1])
def test_both_ways_in_deliver_the_exact_file(rig, client, tmp_path, size):
    target = tmp_path / "vidéo; 1.bin"
    target.write_bytes(os.urandom(size))
    link = tmp_path / "link"
    link.symlink_to(target)
    direct = client.get(f"{BASE}/raw", params={"path": str(link)})
    plain = anonymous(client, ticket(client, link))
    for response in (direct, plain):
        assert response.status_code == 200
        assert response.content == target.read_bytes()
        # The client offers gzip, which would replace the length.
        assert response.headers["content-length"] == str(size)
        assert "content-encoding" not in response.headers
        assert (
            response.headers["content-disposition"]
            == "attachment; filename*=UTF-8''vid%C3%A9o%3B%201.bin"
        )
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in response.headers["content-security-policy"]
    assert all("--reuid 1000" in call for call in rig.fake.calls)
    assert rig.fake.unreaped() == []


@pytest.mark.parametrize("path", ["/proc/version", "/sys/kernel/mm/transparent_hugepage/enabled"])
def test_files_that_misreport_their_size_are_sent_whole(client, path):
    if not os.path.exists(path):
        pytest.skip(f"no {path} here")
    content = Path(path).read_bytes()
    assert content and os.stat(path).st_size != len(content)
    response = anonymous(client, ticket(client, path))
    assert response.content == content
    assert response.headers["content-length"] == str(len(content))


def test_a_large_file_of_unknown_size_is_refused_by_name(client, monkeypatch):
    """`/proc` files report size 0; one past the read-ahead bound has no size to declare."""
    small = downloads.FILE_SCRIPT.replace("SMALL = 1048576", "SMALL = 8")
    assert small != downloads.FILE_SCRIPT
    monkeypatch.setattr(downloads, "FILE_SCRIPT", small)
    assert os.stat("/proc/self/status").st_size == 0
    params = {"path": "/proc/self/status"}
    assert code(client.get(f"{BASE}/raw", params=params)) == (422, "unknown_size")
    assert code(client.post(f"{BASE}/download-ticket", json=params)) == (422, "unknown_size")


@pytest.mark.parametrize("way", ["raw", "ticket"])
def test_known_errors_are_answered_before_a_download_starts(rig, client, tmp_path, way):
    def ask(path):
        if way == "raw":
            return client.get(f"{BASE}/raw", params={"path": str(path)})
        return client.post(f"{BASE}/download-ticket", json={"path": str(path)})

    os.mkfifo(tmp_path / "fifo")
    denied = tmp_path / "denied"
    denied.write_text("secret")
    large = tmp_path / "large"
    with large.open("wb") as file:
        file.truncate(2 * MIB)
    assert code(ask(tmp_path / "missing")) == (404, "not_found")
    assert code(ask(tmp_path / "fifo")) == (422, "unsupported_type")
    assert code(ask(tmp_path)) == (422, "unsupported_type")
    assert code(ask("relative")) == (422, "invalid_path")
    if os.geteuid() != 0:
        denied.chmod(0)
        assert code(ask(denied)) == (403, "permission_denied")
    rig.ctx.deps = replace(
        rig.ctx.deps, files=RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2)
    )
    assert ask(large).status_code == 200
    with large.open("ab") as file:
        file.write(b"x")
    assert code(ask(large)) == (413, "too_large")
    calls = len(rig.fake.calls)
    rig.source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
    assert code(ask(large)) == (409, "container_stopped")
    rig.ctx.deps = replace(rig.ctx.deps, files=RemoteWebFilesConfig(enabled=False))
    assert code(ask(large)) == (404, "feature_disabled")
    del client.headers["Authorization"]
    assert ask(large).status_code == 401
    assert len(rig.fake.calls) == calls


def test_a_ticket_works_once(client, tmp_path):
    target = tmp_path / "a"
    target.write_bytes(b"abc")
    url = ticket(client, target)
    assert anonymous(client, url).content == b"abc"
    assert code(anonymous(client, url)) == (404, "not_found")


def test_a_ticket_expires(rig, client, tmp_path):
    (tmp_path / "a").write_bytes(b"abc")
    early, late = ticket(client, tmp_path / "a"), ticket(client, tmp_path / "a")
    rig.now[0] += 59
    assert anonymous(client, early).status_code == 200
    rig.now[0] += 1
    assert code(anonymous(client, late)) == (404, "not_found")


def test_a_ticket_is_for_one_path_in_one_container(client, tmp_path):
    (tmp_path / "a").write_bytes(b"abc")
    (tmp_path / "b").write_bytes(b"other")
    for old, new in (("%2Fa&", "%2Fb&"), ("alpha-c", "alpha-d")):
        url = ticket(client, tmp_path / "a")
        changed = url.replace(old, new)
        assert changed != url
        assert code(anonymous(client, changed)) == (404, "not_found")
        # A misused ticket is spent.
        assert code(anonymous(client, url)) == (404, "not_found")


@pytest.mark.parametrize("change", ["logout", "expired", "locked", "scope", "stopped", "disabled"])
def test_redeeming_repeats_every_check(rig, client, tmp_path, monkeypatch, change):
    (tmp_path / "a").write_bytes(b"abc")
    url = ticket(client, tmp_path / "a")
    calls = len(rig.fake.calls)
    if change == "logout":
        assert client.post("/api/logout").status_code == 200
    elif change == "expired":
        rig.clock.advance(timedelta(days=3650))
    elif change == "locked":
        monkeypatch.setattr(rig.ctx.session_lock, "state", lambda token: "locked")
    elif change == "scope":
        rig.ctx.deps = replace(rig.ctx.deps, repo_scope=RemoteRepoScope(frozenset({"alpha"})))
    elif change == "stopped":
        rig.source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
    else:
        rig.ctx.deps = replace(rig.ctx.deps, files=RemoteWebFilesConfig(enabled=False))
    expected = {"logout": 401, "expired": 401, "locked": 423, "stopped": 409}.get(change, 404)
    assert anonymous(client, url).status_code == expected
    assert len(rig.fake.calls) == calls


def test_outstanding_tickets_are_bounded():
    store = downloads.DownloadTickets()

    def now() -> float:
        return 0.0

    first = store.issue("login", ("a",), now)
    for _ in range(store.MAX_PER_LOGIN):
        newest = store.issue("login", ("a",), now)
    with pytest.raises(downloads.FileError):
        store.redeem(first, ("a",), now)
    assert store.redeem(newest, ("a",), now) == "login"
    issued = [store.issue(f"login-{n}", ("a",), now) for n in range(57)]
    assert len(set(issued)) == 57
    with pytest.raises(downloads.FileError, match="transfers_busy"):
        store.issue("one more", ("a",), now)


# --- Over a real socket: what a browser sees when a transfer goes wrong. ---


@dataclass
class Served:
    rig: Rig
    server: DashboardServer
    thread: threading.Thread
    port: int
    headers: dict[str, str]

    def get(self, path: object) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=scaled(20))
        connection.request(
            "GET", f"{BASE}/raw?{urlencode({'path': str(path)})}", headers=self.headers
        )
        return connection, connection.getresponse()

    def none_left(self) -> bool:
        deadline = time.monotonic() + scaled(10)
        while time.monotonic() < deadline:
            if self.rig.fake.pids and not self.rig.fake.unreaped():
                return True
            time.sleep(0.02)
        return False


@pytest.fixture
def served(rig):
    with running(rig.app) as run:
        yield Served(rig, run.server, run.thread, run.port, run.log_in(rig.pin.current))


def sparse(path: Path, size: int) -> Path:
    with path.open("wb") as file:
        file.truncate(size)
    return path


def read_all(response: http.client.HTTPResponse) -> int:
    total = 0
    while data := response.read(256 * 1024):
        total += len(data)
    return total


def test_memory_stays_bounded_for_a_slow_reader(served, tmp_path):
    size = 200 * MIB
    tracemalloc.start()
    try:
        connection, response = served.get(sparse(tmp_path / "big", size))
        assert response.headers["content-length"] == str(size)
        time.sleep(0.5)  # Everything the server would read ahead is read by now.
        assert read_all(response) == size
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    connection.close()
    assert peak < 24 * MIB
    assert served.none_left()


def test_a_reader_slower_than_the_stall_timeout_gets_the_whole_file(served, tmp_path):
    served.rig.ctx.transfers.stall_seconds = 0.4
    size = 40 * MIB
    connection, response = served.get(sparse(tmp_path / "big", size))
    time.sleep(1.2)
    assert read_all(response) == size
    connection.close()


def test_a_file_that_shrinks_breaks_the_connection(served, tmp_path):
    target = sparse(tmp_path / "big", 200 * MIB)
    connection, response = served.get(target)
    os.truncate(target, MIB)
    with pytest.raises(http.client.IncompleteRead):
        response.read()
    connection.close()
    assert served.none_left()


def test_a_file_that_grows_is_sent_at_its_declared_size(served, tmp_path):
    target = sparse(tmp_path / "big", 60 * MIB)
    connection, response = served.get(target)
    with target.open("ab") as file:
        file.write(b"more" * MIB)
    assert read_all(response) == 60 * MIB
    connection.close()


FIELDS = r"import sys, time; sys.stdout.buffer.write(b'ok\x00/a\x00%d\x001\x00' + b'x' * {sent}); "


@pytest.mark.parametrize(
    ("sent", "end"),
    [
        (100_000, "sys.stdout.flush(); time.sleep(600)"),  # stalls
        (100_000, "sys.exit(1)"),  # fails in the middle
        (200_000, "sys.exit(1)"),  # fails having sent every byte
        (200_001, "pass"),  # sends more than it declared
    ],
)
def test_a_failed_read_never_looks_complete(served, monkeypatch, sent, end):
    script = FIELDS.replace("%d", "200000").replace("{sent}", str(sent)) + end
    monkeypatch.setattr(downloads, "FILE_SCRIPT", script)
    served.rig.ctx.transfers.stall_seconds = 0.5
    connection, response = served.get("/a")
    assert response.status == 200
    with pytest.raises(http.client.IncompleteRead) as raised:
        response.read()
    assert len(raised.value.partial) < 200_000
    connection.close()
    assert served.none_left()


def test_a_disconnect_ends_the_container_process(served, monkeypatch):
    # Neither the end of the file nor a stall may be what ends it.
    script = FIELDS.replace("%d", "200000").replace("{sent}", "100000")
    monkeypatch.setattr(downloads, "FILE_SCRIPT", script + "sys.stdout.flush(); time.sleep(600)")
    served.rig.ctx.transfers.stall_seconds = 600
    connection, response = served.get("/a")
    response.read(1)
    assert len(served.rig.fake.unreaped()) == 1
    response.close()
    connection.close()
    assert served.none_left()


def test_content_that_ends_early_is_an_error(tmp_path, monkeypatch):
    script = FIELDS.replace("%d", "200000").replace("{sent}", "100000")
    monkeypatch.setattr(downloads, "FILE_SCRIPT", script)
    source = downloads.file_download("c", "/a", uid=1000, gid=1000, limit=200_000)

    async def run():
        async with source.opened(FakeIncusBinary(tmp_path).incus(), scaled(10)) as (_, content):
            async for _chunk in content:
                pass

    with pytest.raises(downloads.DownloadAbortedError):
        asyncio.run(run())


def test_stopping_the_server_ends_a_download_at_once(served, tmp_path):
    connection, response = served.get(sparse(tmp_path / "big", 500 * MIB))
    response.read(1)
    served.server.should_exit = True
    with pytest.raises(http.client.IncompleteRead):
        response.read()
    served.thread.join(scaled(10))
    assert not served.thread.is_alive()
    connection.close()
    assert served.rig.fake.unreaped() == []


def test_stopping_the_server_does_not_wait_for_a_paused_client(served, tmp_path):
    connection, response = served.get(sparse(tmp_path / "big", 500 * MIB))
    response.read(1)
    served.server.should_exit = True
    served.thread.join(scaled(15))
    stopped = not served.thread.is_alive()
    response.close()
    connection.close()
    assert stopped, "the server waited for a client that was not reading"


def test_a_client_that_takes_nothing_loses_its_slot(served, tmp_path):
    served.rig.ctx.transfers.client_stall_seconds = 0.5
    connection, response = served.get(sparse(tmp_path / "big", 500 * MIB))
    response.read(1)
    assert served.none_left()
    assert not served.rig.ctx.transfers._running
    with pytest.raises(http.client.IncompleteRead):
        response.read()
    connection.close()


def test_a_client_that_takes_nothing_loses_its_connection(served, tmp_path):
    served.rig.ctx.transfers.client_stall_seconds = 0.5
    connection, response = served.get(sparse(tmp_path / "big", 500 * MIB))
    response.read(1)
    deadline = time.monotonic() + scaled(10)
    while (left := len(served.server.server_state.connections)) and time.monotonic() < deadline:
        time.sleep(0.05)
    response.close()
    connection.close()
    assert not left, "the socket stayed open for a client that was not reading"


@pytest.mark.parametrize(
    ("reads_every", "stopping", "aborted"),
    [(None, False, 600), (None, True, 2), (500, False, None)],
)
def test_a_closing_connection_is_aborted_only_once_its_client_takes_nothing(
    monkeypatch, reads_every, stopping, aborted
):
    """The last bytes of a finished response, on a clock that only `sleep` moves."""
    now = 0.0
    aborts = []

    class Transport:
        def is_closing(self):
            return True

        def get_write_buffer_size(self):
            return 100_000 - (int(now // reads_every) if reads_every else 0)

        def abort(self):
            aborts.append(now)
            http_server.server_state.connections.clear()

    class DoneError(Exception):
        pass

    async def sleep(seconds):
        nonlocal now
        now += seconds
        if now > 3000:
            raise DoneError

    transfers = downloads.Transfers()
    assert transfers.client_stall_seconds == 600
    http_server = DashboardServer(uvicorn.Config(lambda: None), transfers)
    http_server._stopping = stopping
    http_server.server_state.connections.add(Mock(transport=Transport()))
    loop = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(
        "jailbee.web.server.asyncio", SimpleNamespace(get_running_loop=lambda: loop, sleep=sleep)
    )
    with pytest.raises(DoneError):
        asyncio.run(http_server._drop_unread())
    assert aborts == ([] if aborted is None else [aborted])


def slow_probe(served, monkeypatch):
    """A ticket request whose check goes on until something ends it."""
    monkeypatch.setattr(downloads, "FILE_SCRIPT", "import time; time.sleep(600)")
    served.rig.ctx.transfers.stall_seconds = 600
    connection = http.client.HTTPConnection("127.0.0.1", served.port, timeout=scaled(20))
    connection.request(
        "POST",
        f"{BASE}/download-ticket",
        body='{"path": "/a"}',
        headers={**served.headers, "Content-Type": "application/json"},
    )
    return connection


def started(served, count: int) -> bool:
    deadline = time.monotonic() + scaled(10)
    while len(served.rig.fake.unreaped()) < count:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def test_ticket_checks_take_slots_and_end_with_their_client(served, monkeypatch):
    waiting = [slow_probe(served, monkeypatch) for _ in range(8)]
    assert started(served, 8)
    refused = slow_probe(served, monkeypatch)
    # Refused at once, not queued: a ninth check would only time out here.
    refused.sock.settimeout(scaled(5))
    try:
        assert refused.getresponse().status == 503
    except TimeoutError:
        pytest.fail("a ninth check was started")
    finally:
        for connection in (*waiting, refused):
            connection.close()
    assert served.none_left()


def test_stopping_the_server_ends_a_ticket_check(served, monkeypatch):
    connection = slow_probe(served, monkeypatch)
    assert started(served, 1)
    served.server.should_exit = True
    assert connection.getresponse().status == 503
    served.thread.join(scaled(10))
    assert not served.thread.is_alive()
    connection.close()


def test_parallel_downloads_are_bounded_and_leave_the_dashboard_responsive(served, tmp_path):
    target = sparse(tmp_path / "big", 500 * MIB)
    running = [served.get(target) for _ in range(8)]
    assert [response.status for _, response in running] == [200] * 8
    connection, refused = served.get(target)
    assert refused.status == 503
    assert b"transfers_busy" in refused.read()
    connection.request("GET", "/api/session", headers=served.headers)
    assert connection.getresponse().status == 200
    connection.close()
    for held, response in running:
        response.close()
        held.close()
    assert served.none_left()
    connection, response = served.get(target)
    assert response.status == 200
    response.close()
    connection.close()


def test_tickets_stay_out_of_the_access_log(served, tmp_path, caplog):
    (tmp_path / "a").write_bytes(b"abc")
    logger = logging.getLogger("uvicorn.access")
    logger.addHandler(caplog.handler)
    try:
        with redacted_access_log():
            connection = http.client.HTTPConnection("127.0.0.1", served.port)
            connection.request("GET", f"{BASE}/download?path=%2Fa&ticket=se-cret_1&x=1")
            assert connection.getresponse().status == 404
            connection.close()
    finally:
        logger.removeHandler(caplog.handler)
    assert "/files/download?path=%2Fa&ticket=[redacted]&x=1" in caplog.text
    assert "se-cret_1" not in caplog.text
