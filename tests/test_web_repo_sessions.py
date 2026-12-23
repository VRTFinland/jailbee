"""`GET /api/repos/{prefix}/sessions`: a repository's agent sessions, newest first.

Through the REST seam with a temporary config home holding the fixture
transcripts; the home resolver is injected, so no host config is read.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import threading
import time
from collections.abc import Iterator, Sequence
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import SESSION_TTL, PinHolder
from tests.load_env import scaled
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION_A = "11111111-1111-4111-8111-111111111111"
SESSION_B = "22222222-2222-4222-8222-222222222222"
PNG = b"\x89PNG\r\n\x1a\nfixture"


class Homes:
    """A resolver over a fixed table; counts how often it is asked."""

    def __init__(self, table: dict[str, Sequence[tuple[str, Path]]]) -> None:
        self.table = table
        self.calls: list[str] = []

    def __call__(self, prefix: str) -> Sequence[tuple[str, Path]] | None:
        self.calls.append(prefix)
        return self.table.get(prefix)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    target = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, target)
    return target


def open_client(
    homes: Homes,
    excluded: frozenset[str] = frozenset(),
    *,
    snapshots: FakeSourceFactory | None = None,
    warm: bool = False,
    agent_chat: bool = True,
    clock: FakeClock | None = None,
) -> Iterator[TestClient]:
    clock = clock or FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=snapshots or FakeSourceFactory(),
        warm_session_cache=warm,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(excluded),
        agent_homes=homes,
        agent_chat=agent_chat,
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


@pytest.fixture
def homes(home: Path) -> Homes:
    return Homes({"alpha": [("claude", home)], "secret": [("claude", home)], "empty": []})


@pytest.fixture
def client(homes: Homes) -> Iterator[TestClient]:
    yield from open_client(homes, frozenset({"secret"}))


def test_lists_sessions_newest_first_with_title_activity_and_models(client: TestClient) -> None:
    res = client.get("/api/repos/alpha/sessions")
    assert res.status_code == 200
    rows = res.json()["sessions"]
    assert [r["session_id"] for r in rows] == [SESSION_A, SESSION_B]  # Nov 1 before Oct 30
    first = rows[0]
    assert first["agent"] == "claude"
    assert first["last_activity"].startswith("2026-11-01T")
    assert first["title"]
    assert isinstance(first["models"], list) and first["models"]
    assert rows[1]["title"] == "hello there"


def test_session_summary_returns_metadata_without_transcript_entries(client: TestClient) -> None:
    response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}/summary")
    assert response.status_code == 200
    assert response.json() == {
        "session_id": SESSION_A,
        "agent": "claude",
        "title": "Login bug fix",
        "title_is_fallback": False,
        "last_activity": "2026-11-01T10:05:01Z",
        "models": ["claude-opus-5-5", "claude-sonnet-5"],
        "container": None,
        "live": False,
    }


@pytest.mark.parametrize(
    "prefix,agent,session",
    [
        ("secret", "claude", SESSION_A),
        ("nope", "claude", SESSION_A),
        ("alpha", "codex", SESSION_A),
        ("alpha", "claude", "missing"),
    ],
)
def test_session_summary_hides_unknown_and_excluded_sessions(
    client: TestClient, homes: Homes, prefix: str, agent: str, session: str
) -> None:
    response = client.get(f"/api/repos/{prefix}/sessions/{agent}/{session}/summary")
    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown session"}
    assert "secret" not in homes.calls


def test_session_summary_includes_the_same_container_attribution_as_the_list(homes: Homes) -> None:
    from jailbee.agent_status import AgentSummary
    from jailbee.state_service.session_log import SessionRecorder
    from tests.web_fakes import container, repo_group, snapshot_of

    group = repo_group(
        "alpha",
        container(
            "alpha-1",
            repo="alpha",
            uuid="instance-1",
            agent_status=(AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_A,)),),
        ),
    )
    snapshots = FakeSourceFactory(initial=snapshot_of(group))
    SessionRecorder(get_engine()).record([group])
    for client in open_client(homes, snapshots=snapshots):
        from jailbee.web.protocol import PROTOCOL_VERSION

        token = client.headers["Authorization"].removeprefix("Bearer ")
        with client.websocket_connect("/api/ws") as socket:
            socket.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": token})
            socket.receive_json()
            snapshots.only.push(snapshot_of(group))
            socket.receive_json()
            listed = client.get("/api/repos/alpha/sessions").json()["sessions"][0]
            assert listed["container"] == "alpha-1"
            summary = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}/summary").json()
            assert summary["container"] == listed["container"]


def test_transcript_reports_only_the_viewed_live_session_state(homes: Homes) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of

    group = repo_group(
        "alpha",
        container(
            "alpha-1",
            repo="alpha",
            agent_status=(
                AgentSummary(
                    "claude",
                    "waiting",
                    None,
                    None,
                    2,
                    session_ids=(SESSION_A, SESSION_B),
                    sessions=(SessionMark("busy", session_id=SESSION_A),),
                ),
            ),
        ),
    )
    snapshots = FakeSourceFactory(initial=snapshot_of(group))
    for client in open_client(homes, snapshots=snapshots):
        from jailbee.web.protocol import PROTOCOL_VERSION

        token = client.headers["Authorization"].removeprefix("Bearer ")
        with client.websocket_connect("/api/ws") as socket:
            socket.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": token})
            socket.receive_json()
            snapshots.only.push(snapshot_of(group))
            socket.receive_json()
            assert (
                client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}").json()["agent_state"]
                == "busy"
            )
            assert (
                client.get(f"/api/repos/alpha/sessions/claude/{SESSION_B}").json()["agent_state"]
                is None
            )


def test_session_summary_requires_login(client: TestClient) -> None:
    client.headers.pop("Authorization")
    assert client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}/summary").status_code == 401


def test_live_title_summary_does_not_extend_login(homes: Homes) -> None:
    clock = FakeClock()
    for client in open_client(homes, clock=clock):
        clock.advance(SESSION_TTL - timedelta(seconds=1))
        response = client.get(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/summary?background=true"
        )
        assert response.status_code == 200
        assert response.json()["title"] == "Login bug fix"

        clock.advance(timedelta(seconds=2))
        assert client.get("/api/repos/alpha/sessions").status_code == 401


def test_session_list_shows_the_typed_prompt_after_slash_commands(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION_A}.jsonl"
    texts = [
        "<command-name>/model</command-name> <command-message>model</command-message>",
        "<local-command-caveat>Local only</local-command-caveat>",
        "<local-command-stdout>Model changed</local-command-stdout>",
        "Fix the session titles",
    ]
    path.write_text(
        "".join(json.dumps({"type": "user", "message": {"content": text}}) + "\n" for text in texts)
    )

    res = client.get("/api/repos/alpha/sessions")

    assert res.status_code == 200
    row = next(r for r in res.json()["sessions"] if r["session_id"] == SESSION_A)
    assert row["title"] == "Fix the session titles"


def test_a_repo_without_agents_has_an_empty_list(client: TestClient) -> None:
    res = client.get("/api/repos/empty/sessions")
    assert res.status_code == 200
    assert res.json() == {"sessions": []}


def test_excluded_and_unknown_repos_give_the_same_404(client: TestClient, homes: Homes) -> None:
    excluded = client.get("/api/repos/secret/sessions")
    unknown = client.get("/api/repos/nope/sessions")
    assert excluded.status_code == unknown.status_code == 404
    assert excluded.json() == unknown.json()
    assert "secret" not in homes.calls  # never even resolved


def test_requires_login(client: TestClient) -> None:
    client.headers.pop("Authorization")
    assert client.get("/api/repos/alpha/sessions").status_code == 401


def test_an_unreadable_home_lists_nothing(tmp_path: Path) -> None:
    homes = Homes({"alpha": [("claude", tmp_path / "missing")]})
    for client in open_client(homes):
        assert client.get("/api/repos/alpha/sessions").json() == {"sessions": []}


def test_pasted_image_and_text_appear_in_transcript(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    record = {
        "type": "user",
        "uuid": "image-record",
        "timestamp": "2026-11-05T09:00:00Z",
        "message": {
            "role": "user",
            "content": [
                {"type": "text", "text": "See screenshot"},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(PNG).decode(),
                    },
                },
            ],
        },
    }
    with path.open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_B}")
    assert response.status_code == 200
    assert "See screenshot" in response.text
    assert "image/png" in response.text
    assert base64.b64encode(PNG).decode() not in response.text
    image = next(entry["image"] for entry in response.json()["entries"] if entry.get("image"))
    url = (
        f"/api/repos/alpha/sessions/claude/{SESSION_B}/images/"
        f"{image['offset']}/{image['block']}/{image['digest']}"
    )
    result = client.get(url)
    assert result.content == PNG
    assert result.headers["content-type"] == "image/png"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert result.headers["cache-control"] == "private, no-store"
    assert client.get(url.replace("/alpha/", "/secret/")).status_code == 404
    assert client.get(url[:-1] + ("0" if url[-1] != "0" else "1")).status_code == 404
    client.headers.pop("Authorization")
    assert client.get(url).status_code == 401


def test_tool_result_images_and_text_are_served(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    image = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.b64encode(PNG).decode(),
        },
    }
    record = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call",
                    "content": [
                        {"type": "text", "text": "Result text"},
                        image,
                    ],
                }
            ],
        },
        "toolUseResult": {"content": [image]},
    }
    with path.open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    base = f"/api/repos/alpha/sessions/claude/{SESSION_B}"
    response = client.get(base)
    result = next(
        e
        for e in response.json()["entries"]
        if e["kind"] == "tool_result" and e["call_id"] == "call"
    )
    assert "Result text" in result["html"]
    assert "[image]" not in result["html"]
    assert base64.b64encode(PNG).decode() not in response.text
    assert len(result["images"]) == 1
    ref = result["images"][0]
    url = f"{base}/images/{ref['offset']}/{ref['block']}/{ref['digest']}?nested={ref['nested']}"
    fetched = client.get(url)
    assert fetched.content == PNG
    assert fetched.headers["content-type"] == "image/png"
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert client.get(url.replace("/alpha/", "/secret/")).status_code == 404
    assert client.get(url.replace("nested=1", "nested=0")).status_code == 404
    client.headers.pop("Authorization")
    assert client.get(url).status_code == 401


@pytest.mark.parametrize(
    "media,data,allowed",
    [
        ("image/png", PNG, True),
        ("image/jpeg", b"\xff\xd8\xfffixture", True),
        ("image/gif", b"GIF89afixture", True),
        ("image/gif", b"GIF87afixture", True),
        ("image/webp", b"RIFF\x08\x00\x00\x00WEBPfixture", True),
        ("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'/>", False),
        ("image/png", b"<svg/>", False),
        ("image/jpeg", PNG, False),
        ("image/gif", b"not a gif", False),
        ("image/webp", b"RIFF\x00\x00\x00\x00WAVEaudio", False),
    ],
)
def test_image_media_types_and_stale_record(
    client: TestClient, home: Path, media: str, data: bytes, allowed: bool
) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    record = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media,
                        "data": base64.b64encode(data).decode(),
                    },
                }
            ],
        },
    }
    offset = path.stat().st_size
    with path.open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    entries = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_B}").json()["entries"]
    images = [entry["image"] for entry in entries if entry.get("image")]
    digest = hashlib.sha256(media.encode() + b"\0" + data).hexdigest()
    url = f"/api/repos/alpha/sessions/claude/{SESSION_B}/images/{offset}/0/{digest}"
    assert client.get(url).status_code == (200 if allowed else 404)
    assert bool(images) is allowed
    if allowed:
        image = images[0]
        url = (
            f"/api/repos/alpha/sessions/claude/{SESSION_B}/images/"
            f"{image['offset']}/{image['block']}/{image['digest']}"
        )
        assert client.get(url).headers["content-type"] == media
        for source in (
            {
                "type": "base64",
                "media_type": "image/svg+xml",
                "data": base64.b64encode(PNG).decode(),
            },
            {"type": "file", "path": "/etc/passwd"},
            {"type": "base64", "media_type": media, "data": "not base64!"},
        ):
            record["message"]["content"][0]["source"] = source
            with path.open("r+b") as stream:
                stream.seek(image["offset"])
                stream.truncate()
                stream.write((json.dumps(record) + "\n").encode())
            assert client.get(url).status_code == 404


def test_subagent_image_requires_its_valid_subagent_id(client: TestClient, home: Path) -> None:
    agent_id = "a1b2c3d4e5f6a7b8c"
    path = home / "projects" / "-work-repo" / SESSION_A / "subagents" / f"agent-{agent_id}.jsonl"
    record = {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(PNG).decode(),
                    },
                }
            ]
        },
    }
    path.write_text(json.dumps(record) + "\n")
    base = f"/api/repos/alpha/sessions/claude/{SESSION_A}"
    response = client.get(f"{base}/subagents/{agent_id}")
    assert response.status_code == 200
    image = next(entry["image"] for entry in response.json()["entries"] if entry.get("image"))
    url = f"{base}/images/{image['offset']}/{image['block']}/{image['digest']}"
    fetched = client.get(url, params={"subagent": agent_id})
    assert fetched.status_code == 200
    assert fetched.content == PNG
    assert client.get(url).status_code == 404
    assert client.get(url, params={"subagent": "../invalid"}).status_code == 404


def test_image_request_refuses_an_oversized_record(client: TestClient, home: Path) -> None:
    data = b"\x89PNG\r\n\x1a\nsmall image"

    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    record = {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(data).decode(),
                    },
                }
            ]
        },
        "padding": "x" * (32 * 1024 * 1024),
    }
    path.write_text(json.dumps(record) + "\n")
    digest = hashlib.sha256(b"image/png\0" + data).hexdigest()
    response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_B}/images/0/0/{digest}")
    assert response.status_code == 404


def test_image_requests_bound_concurrent_record_reads(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    lock = threading.Lock()
    active = 0
    peak = 0
    two_started = threading.Event()
    third_started = threading.Event()
    release = threading.Event()
    ready = threading.Barrier(6)

    def read(*args: object) -> tuple[str, bytes]:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            if active == 2:
                two_started.set()
            if active > 2:
                third_started.set()
        assert release.wait(10)
        with lock:
            active -= 1
        return "image/png", b"image"

    monkeypatch.setattr("jailbee.web.routes.repo_routes.read_image", read)
    url = f"/api/repos/alpha/sessions/claude/{SESSION_B}/images/0/0/{'a' * 64}"

    def request() -> int:
        ready.wait(timeout=10)
        return client.get(url).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        requests = [pool.submit(request) for _ in range(6)]
        try:
            assert two_started.wait(10)
            # Synchronized callers get time to expose an unbounded third read.
            assert not third_started.wait(scaled(1))
        finally:
            release.set()
        assert all(request.result() == 200 for request in requests)
    assert peak == 2


def test_a_changed_transcript_is_reread(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    before = client.get("/api/repos/alpha/sessions").json()["sessions"]
    assert before[1]["last_activity"].startswith("2026-10-30T")
    line = (
        '{"type": "user", "timestamp": "2026-11-05T09:00:00.000Z",'
        ' "message": {"role": "user", "content": "later"}}\n'
    )
    with path.open("a") as f:
        f.write(line)
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 10))
    after = client.get("/api/repos/alpha/sessions").json()["sessions"]
    assert after[0]["session_id"] == SESSION_B
    assert after[0]["last_activity"].startswith("2026-11-05T")


def test_without_an_injected_resolver_homes_come_from_the_snapshot(home: Path) -> None:
    import json

    from jailbee.web.protocol import PROTOCOL_VERSION
    from tests.web_fakes import container, repo_group, snapshot_of

    factory = FakeSourceFactory()
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset()),
    )
    # The fixture sessions were started in /work/repo.
    group = repo_group("alpha", container("alpha-1", repo_dir="/work/repo"), container("alpha-2"))
    group.agent_config_homes = (("alpha-1", "claude", home), ("alpha-2", "claude", home))
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/repos/alpha/sessions", headers=headers).status_code == 404
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            ws.receive_json()
            factory.only.push(snapshot_of(group))
            ws.receive_text()
            res = client.get("/api/repos/alpha/sessions", headers=headers)
    assert [r["session_id"] for r in res.json()["sessions"]] == [SESSION_A, SESSION_B]


def _same_stamp_rewrite(path: Path, old: str, new: str) -> None:
    """Change the transcript's content but keep its size and mtime."""
    assert len(old) == len(new)
    stat = path.stat()
    path.write_text(path.read_text().replace(old, new))
    assert path.stat().st_size == stat.st_size
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_a_restarted_server_reuses_the_session_info_it_read_before(
    homes: Homes, home: Path
) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    for client in open_client(homes):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
        assert rows[1]["title"] == "hello there"
    _same_stamp_rewrite(path, "hello there", "HELLO THERE")

    for client in open_client(homes):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]

    # Unchanged size and mtime: the stored row answers, the file is not reread.
    assert rows[1]["title"] == "hello there"


def test_a_restarted_server_rereads_a_transcript_that_changed_since(
    homes: Homes, home: Path
) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    for client in open_client(homes):
        client.get("/api/repos/alpha/sessions")
    _same_stamp_rewrite(path, "hello there", "HELLO THERE")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1))

    for client in open_client(homes):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]

    assert rows[1]["title"] == "HELLO THERE"


def _snapshots(*prefixes: str) -> FakeSourceFactory:
    from tests.web_fakes import container, repo_group, snapshot_of

    groups = [repo_group(p, container(f"{p}-1", repo=p)) for p in prefixes]
    return FakeSourceFactory(initial=snapshot_of(*groups))


def _warmed(client: TestClient) -> None:
    assert client.app.state.web.sessions_warmed.wait(10)  # type: ignore[attr-defined]  # Starlette's app is typed as ASGIApp


def test_the_server_reads_session_info_at_start_up_before_any_list_is_asked(
    homes: Homes, home: Path
) -> None:
    path = home / "projects" / "-work-repo-other" / f"{SESSION_B}.jsonl"
    for client in open_client(homes, snapshots=_snapshots("alpha"), warm=True):
        _warmed(client)
        _same_stamp_rewrite(path, "hello there", "HELLO THERE")
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]

    # The warm-up read the file before the rewrite; the list served what it read.
    assert rows[1]["title"] == "hello there"


def test_the_warm_up_skips_excluded_repositories(homes: Homes) -> None:
    for client in open_client(
        homes, frozenset({"secret"}), snapshots=_snapshots("secret", "alpha"), warm=True
    ):
        _warmed(client)

    assert "secret" not in homes.calls


class _StuckFirstCall(Homes):
    """The first resolution (the warm-up's) blocks until released."""

    def __init__(self, table: dict[str, Sequence[tuple[str, Path]]]) -> None:
        super().__init__(table)
        self.release = threading.Event()

    def __call__(self, prefix: str) -> Sequence[tuple[str, Path]] | None:
        first = not self.calls
        found = super().__call__(prefix)
        if first:
            self.release.wait(10)
        return found


def test_requests_are_answered_while_the_warm_up_is_still_running(home: Path) -> None:
    homes = _StuckFirstCall({"alpha": [("claude", home)]})
    for client in open_client(homes, snapshots=_snapshots("alpha"), warm=True):
        deadline = time.monotonic() + 10
        while not homes.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert homes.calls, "the warm-up never started"
        res = client.get("/api/repos/alpha/sessions")
        assert res.status_code == 200
        assert not client.app.state.web.sessions_warmed.is_set()  # type: ignore[attr-defined]  # ASGIApp
        homes.release.set()
        _warmed(client)


def _session_file(
    home: Path, project: str, session_id: str, prompt: str, cwd: str | None = None
) -> None:
    path = home / "projects" / project / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "type": "user",
        **({"cwd": cwd} if cwd is not None else {}),
        "timestamp": "2026-11-20T10:00:00.000Z",
        "message": {"role": "user", "content": prompt},
    }
    path.write_text(json.dumps(record) + "\n")


def test_a_repo_lists_only_sessions_started_in_its_own_containers_repo_dir(
    tmp_path: Path,
) -> None:
    from tests.web_fakes import container, repo_group, snapshot_of

    shared = tmp_path / "shared-claude"  # a misconfigured home both repos point at
    _session_file(shared, "-home-dev-alpha", SESSION_A, "alpha at the root")
    # The encoding is lossy: a subdirectory and a sibling repo share the
    # dash form, so the session's own `cwd` decides.
    _session_file(
        shared,
        "-home-dev-alpha-src",
        "33333333-3333-4333-8333-333333333333",
        "alpha below",
        cwd="/home/dev/alpha/src",
    )
    _session_file(
        shared,
        "-home-dev-alpha-web",
        "55555555-5555-4555-8555-555555555555",
        "alpha-web's",
        cwd="/home/dev/alpha-web",
    )
    _session_file(shared, "-home-dev-beta", SESSION_B, "beta's own")
    _session_file(shared, "-home-dev-alpha2", "44444444-4444-4444-8444-444444444444", "alpha2's")
    alpha = repo_group("alpha", container("alpha-1", repo_dir="/home/dev/alpha"))
    beta = repo_group("beta", container("beta-1", repo="beta", repo_dir="/home/dev/beta"))
    alpha.agent_config_homes = (("alpha-1", "claude", shared),)
    beta.agent_config_homes = (("beta-1", "claude", shared),)
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of(alpha, beta)),
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset()),
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        alpha_rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
        beta_rows = client.get("/api/repos/beta/sessions").json()["sessions"]

    assert sorted(r["title"] for r in alpha_rows) == ["alpha at the root", "alpha below"]
    assert [r["title"] for r in beta_rows] == ["beta's own"]


def test_default_server_permits_chat_like_ssh(
    homes: Homes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from dataclasses import replace
    from unittest.mock import Mock

    import uvicorn

    from jailbee.accounts.adapters.base import get_adapter
    from jailbee.agent_status import AgentSummary
    from jailbee.config.models_remote import RemoteWebConfig
    from jailbee.web import server
    from tests.conftest import make_config
    from tests.web_fakes import container, repo_group, snapshot_of

    # A live, idle Claude session in a running container, as in the chat tests.
    live_home = tmp_path / "live"
    (live_home / "sessions").mkdir(parents=True)
    (live_home / "sessions" / "session.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SESSION_A})
    )
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: live_home)
    monkeypatch.setattr(
        "jailbee.web.chat.load_repo_config",
        lambda path: make_config(tmp_path, agents={"claude": {}}),
    )
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "alpha-1", "status": "Running"}]
    incus.exec.side_effect = lambda name, command, timeout=None: (
        "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n" if "python3" in command else "%1 10\n"
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SESSION_A,))
    snapshots = FakeSourceFactory(
        initial=snapshot_of(repo_group("alpha", container("alpha-1", agent_status=(summary,))))
    )
    (tmp_path / "index.html").write_text("<!doctype html>")
    real_create_app = server.create_app

    def create_with_homes(deps):
        return real_create_app(
            replace(
                deps,
                agent_homes=homes,
                snapshot_source=snapshots,
                incus_factory=lambda: incus,
                warm_session_cache=False,
            )
        )

    def run(http):
        with TestClient(http.config.app) as client:
            body = {
                "method": "pin",
                "pin": http.config.app.state.web.deps.pin.current,
                "device_name": "test",
            }
            token = client.post("/api/auth", json=body).json()["token"]
            client.headers["Authorization"] = f"Bearer {token}"
            url = f"/api/repos/alpha/sessions/claude/{SESSION_A}"
            assert client.get(url).json()["chat"]["available"] is True
            posted = client.post(url + "/messages", json={"text": "hello"})
            assert posted.status_code == 200
            assert posted.json()["code"] == "delivered"
            assert incus.exec_with_input.call_args.args[2] == "hello"

    monkeypatch.setattr(server, "create_app", create_with_homes)
    monkeypatch.setattr(uvicorn.Server, "run", run)
    server.serve(RemoteWebConfig(), echo=lambda _: None, static_dir=tmp_path)


@pytest.fixture
def chat_disabled_client(homes: Homes) -> Iterator[TestClient]:
    yield from open_client(homes, frozenset({"secret"}), agent_chat=False)


def test_chat_enabled_by_default_in_snapshot(client: TestClient) -> None:
    url = f"/api/repos/alpha/sessions/claude/{SESSION_A}"
    assert client.get(url).json()["chat"]["code"] != "permission_denied"


def test_chat_disabled_in_snapshot_and_post(chat_disabled_client: TestClient) -> None:
    client = chat_disabled_client
    url = f"/api/repos/alpha/sessions/claude/{SESSION_A}"
    assert client.get(url).json()["chat"] == {
        "available": False,
        "code": "permission_denied",
        "message": "Agent chat is disabled",
    }
    response = client.post(url + "/messages", json={"text": "hello"})
    assert response.status_code == 200
    assert response.json()["code"] == "permission_denied"
    assert (
        client.post(
            url.replace("alpha", "secret") + "/messages", json={"text": "hello"}
        ).status_code
        == 404
    )


def _user_line(uuid: str, text: str) -> str:
    record = {"type": "user", "uuid": uuid, "message": {"role": "user", "content": text}}
    return json.dumps(record) + "\n"


def _texts(result: object) -> list[str]:
    from jailbee.transcripts.base import UserMessage

    return [e.text for e in result.entries if isinstance(e, UserMessage)]  # type: ignore[attr-defined]


def test_a_transcript_rewritten_shorter_during_a_grown_read_is_not_appended(
    tmp_path: Path,
) -> None:
    """The cache saw the file grow, but by the time the new bytes are read it
    was replaced by a shorter one: the real source then reads from the start,
    and those entries must replace the cache, not extend it."""
    from jailbee.transcripts.claude import ClaudeSource
    from jailbee.web.repo_sessions import TranscriptReads

    path = tmp_path / "t.jsonl"
    path.write_text(_user_line("u1", "first") + _user_line("u2", "second"), encoding="utf-8")
    real = ClaudeSource()
    reads = TranscriptReads()
    assert _texts(reads.read(real, path)) == ["first", "second"]

    class RewrittenMidRead:
        def read(self, p: Path):
            return real.read(p)

        def read_from(self, p: Path, offset: int):
            p.write_text(_user_line("n1", "new"), encoding="utf-8")
            return real.read_from(p, offset)

    with path.open("a", encoding="utf-8") as handle:
        handle.write(_user_line("u3", "third"))

    assert _texts(reads.read(RewrittenMidRead(), path)) == ["new"]  # type: ignore[arg-type]
