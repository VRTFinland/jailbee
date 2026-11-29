"""HTTP responses are compressed for a browser that accepts gzip.

A large session's transcript is several megabytes of JSON (tickets #195/12),
and the browser app's bundle is hundreds of kilobytes; both shrink to about a
quarter. Images and other already-compressed types are sent as they are.
"""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION_A = "11111111-1111-4111-8111-111111111111"
BUNDLE = "export const words = [" + ",".join(f'"word{i}"' for i in range(2000)) + "];\n"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>x</title>")
    (static / "assets" / "index-abcdefgh.js").write_text(BUNDLE)
    (static / "assets" / "logo-abcdefgh.png").write_bytes(b"\x89PNG" + b"\0" * 4096)
    home = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, home)
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        static_dir=static,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    test_client = TestClient(create_app(deps))
    token = test_client.post("/api/auth", json={"method": "pin", "pin": pin.current}).json()
    test_client.headers["Authorization"] = f"Bearer {token['token']}"
    return test_client


def raw_get(client: TestClient, url: str, encoding: str) -> tuple[dict[str, str], bytes]:
    # httpx decodes gzip itself; read the bytes as they came off the wire.
    with client.stream("GET", url, headers={"Accept-Encoding": encoding}) as res:
        assert res.status_code == 200, res.read()
        return dict(res.headers), b"".join(res.iter_raw())


@pytest.mark.parametrize(
    "url", ["/assets/index-abcdefgh.js", f"/api/repos/alpha/sessions/claude/{SESSION_A}"]
)
def test_text_responses_are_gzipped_when_the_browser_accepts_it(
    client: TestClient, url: str
) -> None:
    headers, body = raw_get(client, url, "gzip, deflate, br")
    assert headers["content-encoding"] == "gzip"
    assert "accept-encoding" in headers["vary"].lower()
    plain_headers, plain = raw_get(client, url, "identity")
    assert "content-encoding" not in plain_headers
    assert gzip.decompress(body) == plain
    assert len(body) < len(plain)


def test_compressed_responses_keep_the_security_headers(client: TestClient) -> None:
    headers, _ = raw_get(client, "/assets/index-abcdefgh.js", "gzip")
    assert headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in headers


def test_images_are_not_gzipped(client: TestClient) -> None:
    headers, _ = raw_get(client, "/assets/logo-abcdefgh.png", "gzip")
    assert "content-encoding" not in headers
