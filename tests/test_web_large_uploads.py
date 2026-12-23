"""Attachments too large for memory: where they wait, and how they are read back."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import tracemalloc
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect, Request

from jailbee.config.models_remote import RemoteWebFilesConfig, RemoteWebUploadsConfig
from jailbee.web import uploads
from jailbee.web.downloads import DownloadAbortedError
from tests.fake_incus import FakeIncusBinary
from tests.load_env import scaled

MIB = 1048576
HEAD = b'--b\r\nContent-Disposition: form-data; name="files"; filename="v.mp4"\r\n\r\n'


@pytest.fixture
def spool(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    # Anything that still falls back to the default directory fails outright.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-such-tmp"))
    return tmp_path / "state" / "jailbee" / "upload-spool"


def request_of(chunks) -> Request:
    messages = iter(chunks)

    async def receive():
        chunk = next(messages)
        if chunk is None:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": chunk, "more_body": True}

    headers = [(b"content-type", b"multipart/form-data; boundary=b")]
    return Request({"type": "http", "method": "POST", "headers": headers}, receive)


def body(size: int, end: bytes | None):
    yield HEAD
    for _ in range(size // 65536):
        yield b"v" * 65536
    if end is None:
        yield None
    else:
        yield end


def spool_files(spool: Path) -> list[os.stat_result]:
    """The process's open files in the spool, named or not."""
    found = []
    for fd in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{fd}").startswith(f"{spool}/"):
                found.append(os.stat(f"/proc/self/fd/{fd}"))
        except OSError:
            continue
    return found


def parse(chunks, **limits):
    request = request_of(chunks)
    original = request._receive

    async def receive():
        message = await original()
        if message.get("body", b"").endswith(b"--b--\r\n"):
            message["more_body"] = False
        return message

    request._receive = receive
    return asyncio.run(uploads.parse(request, RemoteWebUploadsConfig(**limits)))


def test_an_upload_waits_on_disk_private_and_outside_memory(spool):
    size = 100 * MIB
    tracemalloc.start()
    try:
        _, [attachment] = parse(body(size, b"\r\n--b--\r\n"))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 8 * MIB
    [stat] = spool_files(spool)
    assert stat.st_size == size
    assert stat.st_mode & 0o077 == 0
    assert spool.stat().st_mode & 0o777 == 0o700
    assert list(spool.iterdir()) == []  # Nothing to leave behind after a crash.
    attachment.file.close()
    assert spool_files(spool) == []


@pytest.mark.parametrize("failure", ["disconnect", "limit"])
def test_a_failed_upload_frees_its_spool(spool, failure):
    expected = ClientDisconnect if failure == "disconnect" else HTTPException
    size = 4 * MIB if failure == "disconnect" else 6 * MIB
    with pytest.raises(expected) as raised:
        parse(body(size, None), max_file_mib=5, max_request_mib=5)
    # The traceback keeps the parser alive, so only an explicit close passes.
    assert raised.value is not None
    assert spool_files(spool) == []


def test_a_full_disk_is_reported_as_such(spool, monkeypatch):
    def full(self, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(uploads.SpooledTemporaryFile, "write", full)
    with pytest.raises(HTTPException) as raised:
        parse(body(MIB, b"\r\n--b--\r\n"))
    assert raised.value.status_code == 507


# --- Reading a sent attachment back. ---


@pytest.fixture
def sent(tmp_path, monkeypatch):
    """A stored attachment, and the delivery record that describes it."""
    script = uploads.ATTACHMENT_SCRIPT.replace("'/tmp'", repr(str(tmp_path)))
    monkeypatch.setattr(uploads, "ATTACHMENT_SCRIPT", script)
    name = "1-deadbeef-v.mp4"
    stored = tmp_path / "jailbee-uploads" / "s" / name
    stored.parent.mkdir(parents=True)

    def store(content: bytes):
        stored.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        return uploads.Delivery("alpha-1", "u", len(content), digest)

    return stored, f"/tmp/jailbee-uploads/s/{name}", store


def test_an_attachment_changed_while_it_streams_is_never_completed(sent, tmp_path):
    stored, path, store = sent
    content = os.urandom(4 * MIB)
    record = store(content)
    fake = FakeIncusBinary(tmp_path)
    received = bytearray()

    async def run():
        source = uploads.download(record, path, uid=1000, gid=1000)
        async with source.opened(fake.incus(), scaled(10)) as (info, chunks):
            assert info.size == len(content)  # The digest matched up to here.
            with stored.open("r+b") as file:
                file.seek(3 * MIB)
                file.write(b"tampered")
            async for chunk in chunks:
                received.extend(chunk)

    with pytest.raises(DownloadAbortedError):
        asyncio.run(run())
    assert 0 < len(received) < len(content)
    assert fake.unreaped() == []


@pytest.fixture
def attachment_client(sent, tmp_path, monkeypatch):
    """The attachment routes over a stored file, with only the session lookups replaced."""
    from jailbee.db import get_engine
    from jailbee.web.app import WebDeps, create_app
    from jailbee.web.auth import PinHolder
    from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    fake = FakeIncusBinary(tmp_path)
    monkeypatch.setattr("jailbee.web.files.container_identity", lambda _: (1000, 1000))
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(
            initial=snapshot_of(repo_group("alpha", container("alpha-1", uuid="u")))
        ),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        incus_factory=fake.incus,
        files=RemoteWebFilesConfig(),
    )
    app = create_app(deps)
    monkeypatch.setattr(app.state.web.repo_sessions, "transcript_exists", lambda *args: True)
    with TestClient(app, base_url="http://localhost") as client:
        yield client, fake, monkeypatch
    deps.engine.dispose()


@pytest.mark.parametrize("name", ["v.mp4", "v.pdf"])
def test_a_large_attachment_is_offered_for_download_without_reading_it(
    sent, attachment_client, name
):
    stored, path, _ = sent
    client, fake, monkeypatch = attachment_client
    target = stored.with_name(stored.name.replace("v.mp4", name))
    path = path.replace("v.mp4", name)
    size = 50 * MIB + 1
    with target.open("wb") as file:
        file.truncate(size)
    # A wrong digest: reading the content at all would refuse the entry.
    record = uploads.Delivery("alpha-1", "u", size, "0" * 64)
    monkeypatch.setattr(uploads, "delivery", lambda *args: record)
    session = "/api/repos/alpha/sessions/claude/s/attachments"
    entry = client.get(f"{session}/entry", params={"path": path})
    assert entry.status_code == 200
    assert (entry.json()["kind"], entry.json()["too_large"]) == ("binary", True)
    assert entry.json()["size"] == size
    inline = client.get(f"{session}/raw", params={"path": path, "inline": "true"})
    assert inline.status_code == 413
    assert len(fake.calls) == 1
    assert client.get(f"{session}/raw", params={"path": path}).status_code == 404
    # A view limit above the ceiling does not raise it.
    ctx = client.app.state.web
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_view_mib=100))
    entry = client.get(f"{session}/entry", params={"path": path})
    assert (entry.status_code, entry.json().get("too_large")) == (200, True)
