"""Session attribution through the REST seam: the container view and the repo list's marks.

The snapshot comes from a fake source (containers with Incus uuids and live
agent sessions), recorded sessions from `ContainerSession` rows in the test
database, transcripts from the fixture config home.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from sqlmodel import Session

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.db import get_engine
from jailbee.db.models import ContainerSession
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    container,
    pin_sequence,
    repo_group,
    snapshot_of,
)

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION_A = "11111111-1111-4111-8111-111111111111"
SESSION_B = "22222222-2222-4222-8222-222222222222"
STAMP = datetime(2026, 11, 2, 9, tzinfo=UTC)


def seen(name: str, uuid: str, session_id: str, agent: str = "claude") -> ContainerSession:
    return ContainerSession(
        container_name=name,
        container_uuid=uuid,
        agent=agent,
        session_id=session_id,
        first_seen=STAMP,
        last_seen=STAMP,
    )


def live(*session_ids: str) -> tuple[AgentSummary, ...]:
    return (AgentSummary("claude", "busy", None, None, len(session_ids), session_ids=session_ids),)


def pane_accepts(result: object):
    """`agent_input.send` that gets as far as the paste, then returns or raises ``result``."""
    from unittest.mock import Mock

    def send(*args, before_submit, **kwargs):
        if (refusal := before_submit()) is not None:
            return refusal
        if isinstance(result, Exception):
            raise result
        return result

    return Mock(side_effect=send)


@pytest.mark.parametrize(
    "attribution",
    ["gateway", "native", "unknown", "stale", "wrong_pid", "legacy", "historical", "denied"],
)
def test_model_choices_use_only_attributed_live_profile(tmp_path, monkeypatch, attribution):
    from unittest.mock import Mock

    from jailbee.accounts.adapters.base import get_adapter
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView
    from tests.conftest import make_config

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    record = {"pid": 42, "procStart": 123, "status": "working", "sessionId": SESSION_A}
    (sessions / "42.json").write_text(json.dumps(record))
    if attribution in {"gateway", "stale", "wrong_pid", "legacy", "historical", "denied"}:
        start = 22 if attribution == "stale" else 123
        pid = "43" if attribution == "wrong_pid" else "42"
        fields = (str(start), SESSION_A, "limited")
        if attribution != "legacy":
            fields += ("claude-jb", pid)
        (sessions / f"jailbee-{SESSION_A}.profile").write_text("\0".join(fields))
    elif attribution == "native":
        (sessions / f"jailbee-{SESSION_A}.profile").write_text(
            "\0".join(("123", SESSION_A, "claude", "claude", "42"))
        )
    proxy = LiteLLMConfig.model_validate(
        {
            "enabled": True,
            "default_profile": "codex",
            "routes": {
                "option": {
                    "model": "openai/public-model",
                    "context_window": 32000,
                    "api_key": "PRIVATE_API_KEY",
                    "api_base": "https://example.test/secret",
                }
            },
            "profiles": {"limited": {"sonnet": "option"}},
        }
    )
    monkeypatch.setattr(
        "jailbee.config.Config.litellm_view",
        lambda *_: LiteLLMRepoView(config=proxy, scope="alpha"),
    )
    monkeypatch.setattr(type(get_adapter("claude")), "session_home", lambda *_: tmp_path)
    monkeypatch.setattr(
        "jailbee.web.chat.load_repo_config", lambda _: make_config(tmp_path, agents={"claude": {}})
    )
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "alpha-1", "status": "Running"}]
    incus.exec.return_value = "42 10 123 S 42 42 5\n"
    snap = snapshot_of(
        repo_group(
            "alpha",
            container(
                "alpha-1", agent_status=live(SESSION_A) if attribution != "historical" else ()
            ),
        )
    )
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        incus_factory=lambda: incus,
        agent_chat=attribution != "denied",
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": deps.pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}/model-choices")
    assert response.status_code == 200
    choices = response.json()["choices"]
    if attribution == "gateway":
        assert choices == [
            {"tier": "sonnet", "model": "jb-alpha.limited.standard", "label": "public-model"}
        ]
    elif attribution == "native":
        assert {choice["model"] for choice in choices} == {"fable", "opus", "sonnet", "haiku"}
        assert all(choice["label"] is None for choice in choices)
    else:
        assert choices == []
    assert "PRIVATE_API_KEY" not in response.text and "example.test" not in response.text
    incus.exec_with_input.assert_not_called()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    target = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, target)
    return target


def open_client(
    home: Path, *recorded: ContainerSession, profile: str | None = None
) -> Iterator[TestClient]:
    engine = get_engine()
    with Session(engine) as db:
        db.add_all(recorded)
        db.commit()
    snap = snapshot_of(
        repo_group(
            "alpha",
            container(
                "alpha-1",
                uuid="u-1",
                agent_status=(
                    AgentSummary(
                        "claude",
                        "busy",
                        None,
                        None,
                        1,
                        session_ids=(SESSION_A,),
                        sessions=(SessionMark("busy", session_id=SESSION_A, profile=profile),),
                    ),
                ),
            ),
            container("alpha-2", uuid="u-2"),
        ),
        repo_group("secret", container("secret-1", repo="secret", uuid="u-s")),
    )
    homes_table: dict[str, Sequence[tuple[str, Path]]] = {
        "alpha": [("claude", home)],
        "secret": [("claude", home)],
    }
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=engine,
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
        agent_chat=True,
        agent_homes=homes_table.get,
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        # The snapshot exists while a browser holds the WebSocket open (the front page does).
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            ws.receive_json()  # hello
            yield client


@pytest.fixture
def client(home: Path) -> Iterator[TestClient]:
    # alpha-1 is running SESSION_A right now and ran SESSION_B before; a
    # container of the same name but another uuid once ran a third session.
    yield from open_client(
        home,
        seen("alpha-1", "u-1", SESSION_A),
        seen("alpha-1", "u-1", SESSION_B),
        seen("alpha-1", "u-old", "ffffffff-ffff-4fff-8fff-ffffffffffff"),
    )


@pytest.mark.parametrize("profile", ["claude", "codex", None])
def test_transcript_view_includes_live_session_profile(home: Path, profile: str | None) -> None:
    for client in open_client(home, profile=profile):
        response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}")
        assert response.status_code == 200
        assert response.json()["profile"] == profile


def test_a_containers_live_sessions_come_from_the_snapshot_alone(client: TestClient) -> None:
    res = client.get("/api/containers/alpha-1/sessions")

    assert res.status_code == 200
    body = res.json()
    assert (body["container"], body["repo"]) == ("alpha-1", "alpha")
    assert [(r["session_id"], r["live"]) for r in body["sessions"]] == [(SESSION_A, True)]
    first = body["sessions"][0]
    assert first["agent"] == "claude" and first["title"]
    assert first["last_activity"].startswith("2026-11-01T")


def test_repo_live_marks_use_the_same_snapshot_as_the_container_list(client: TestClient) -> None:
    rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
    assert {r["session_id"]: r["live"] for r in rows} == {
        SESSION_A: True,
        SESSION_B: False,
    }


def test_repo_live_sessions_include_a_process_whose_transcript_is_not_written_yet(
    home: Path,
) -> None:
    (home / "projects" / "-work-repo" / f"{SESSION_A}.jsonl").unlink()
    for client in open_client(home):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
        assert [r["session_id"] for r in rows] == [SESSION_A, SESSION_B]
        active = rows[0]
        assert active["live"] is True
        assert active["container"] == "alpha-1"
        assert active["title"] == "Claude session" and active["title_is_fallback"]


def test_session_liveness_requires_complete_unambiguous_owned_snapshot():
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.web.container_sessions import session_liveness
    from tests.web_fakes import container, repo_group, snapshot_of

    owner = container("alpha-one")
    group = repo_group("alpha", owner, container("alpha-two"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    snapshot = snapshot_of(group)
    assert session_liveness(snapshot, "alpha", "claude", "sid") == "exited"
    owner.state = "Stopped"
    assert session_liveness(snapshot, "alpha", "claude", "sid") == "exited"
    owner.state = "Running"
    group.agent_state_complete = False
    assert session_liveness(snapshot, "alpha", "claude", "sid") is None
    group.agent_state_complete = True
    mark = SessionMark("busy", session_id="sid")
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(mark,))
    owner.agent_status = (summary,)
    assert session_liveness(snapshot, "alpha", "claude", "sid") == "busy"
    group.containers[1].agent_status = (summary,)
    assert session_liveness(snapshot, "alpha", "claude", "sid") is None
    owner.agent_status = (AgentSummary("claude", "busy", None, None, 1, session_ids=("sid",)),)
    group.containers[1].agent_status = ()
    assert session_liveness(snapshot, "alpha", "claude", "sid") is None


def test_a_containers_history_is_its_recorded_sessions_that_are_not_live(
    client: TestClient,
) -> None:
    res = client.get("/api/containers/alpha-1/sessions/history")

    assert res.status_code == 200
    body = res.json()
    assert (body["container"], body["repo"]) == ("alpha-1", "alpha")
    assert [(r["session_id"], r["live"]) for r in body["sessions"]] == [(SESSION_B, False)]
    assert body["sessions"][0]["title"] == "hello there"
    assert body["sessions"][0]["models"] == ["jb.codex.standard"]


def test_history_is_bounded_and_pages_are_newest_first(home: Path) -> None:
    records = []
    for n in range(25):
        sid = f"33333333-3333-4333-8333-{n:012d}"
        record = {
            "type": "user",
            "uuid": f"prompt-{n}",
            "timestamp": f"2026-11-{n + 1:02d}T09:00:00Z",
            "sessionId": sid,
            "cwd": "/work/repo",
            "message": {"role": "user", "content": f"Release task {n}"},
        }
        (home / "projects" / "-work-repo" / f"{sid}.jsonl").write_text(json.dumps(record) + "\n")
        records.append(seen("alpha-1", "u-1", sid))
    for client in open_client(home, *records):
        first = client.get("/api/containers/alpha-1/sessions/history").json()
        assert len(first["sessions"]) == 20
        assert first["total"] == 25
        assert (first["limit"], first["offset"]) == (20, 0)
        assert [r["title"] for r in first["sessions"]] == [
            f"Release task {n}" for n in range(24, 4, -1)
        ]
        last = client.get("/api/containers/alpha-1/sessions/history?limit=20&offset=20").json()
        assert [r["title"] for r in last["sessions"]] == [
            f"Release task {n}" for n in range(4, -1, -1)
        ]
        beyond = client.get("/api/containers/alpha-1/sessions/history?offset=100").json()
        assert beyond["sessions"] == [] and beyond["total"] == 25


@pytest.mark.parametrize("query", ["HELLO", "there", SESSION_B, "  hello  "])
def test_history_searches_titles_and_session_ids_without_hiding_live_sessions(
    client: TestClient, query: str
) -> None:
    body = client.get(
        "/api/containers/alpha-1/sessions/history", params={"q": query, "limit": 1}
    ).json()
    assert [r["session_id"] for r in body["sessions"]] == [SESSION_B]
    assert body["total"] == 1
    assert (
        client.get("/api/containers/alpha-1/sessions").json()["sessions"][0]["session_id"]
        == SESSION_A
    )


def test_history_search_has_an_empty_page_for_no_matches(client: TestClient) -> None:
    body = client.get("/api/containers/alpha-1/sessions/history?q=unfindable").json()
    assert body["sessions"] == [] and body["total"] == 0
    empty = client.get("/api/containers/alpha-2/sessions/history").json()
    assert empty["sessions"] == [] and empty["total"] == 0


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "offset=-1", "limit=abc"])
def test_history_rejects_invalid_page_parameters(client: TestClient, query: str) -> None:
    assert client.get(f"/api/containers/alpha-1/sessions/history?{query}").status_code == 422


def test_history_filters_before_paging_and_can_find_missing_transcripts(home: Path) -> None:
    for client in open_client(
        home, seen("alpha-1", "u-1", SESSION_B), seen("alpha-1", "u-1", "gone-from-disk")
    ):
        body = client.get("/api/containers/alpha-1/sessions/history?q=gone&limit=1").json()
        assert [r["session_id"] for r in body["sessions"]] == ["gone-from-disk"]
        assert body["total"] == 1
        assert (
            client.get("/api/containers/alpha-1/sessions/history?q=gone&limit=1&offset=1").json()[
                "sessions"
            ]
            == []
        )


def test_a_recreated_container_does_not_inherit_the_old_ones_sessions(client: TestClient) -> None:
    ids = [
        r["session_id"]
        for part in ("sessions", "sessions/history")
        for r in client.get(f"/api/containers/alpha-1/{part}").json()["sessions"]
    ]

    assert "ffffffff-ffff-4fff-8fff-ffffffffffff" not in ids


def test_a_recorded_session_without_a_transcript_is_still_listed(home: Path) -> None:
    for client in open_client(home, seen("alpha-1", "u-1", "gone-from-disk")):
        rows = client.get("/api/containers/alpha-1/sessions/history").json()["sessions"]
        gone = next(r for r in rows if r["session_id"] == "gone-from-disk")
        assert gone["title"] == "Claude session"
        assert gone["last_activity"] is None and gone["models"] == []


@pytest.mark.parametrize("part", ["sessions", "sessions/history"])
def test_a_container_without_sessions_has_an_empty_list(client: TestClient, part: str) -> None:
    res = client.get(f"/api/containers/alpha-2/{part}")
    assert res.status_code == 200
    assert res.json()["sessions"] == []


@pytest.mark.parametrize("part", ["sessions", "sessions/history"])
def test_excluded_and_unknown_containers_give_the_same_404(client: TestClient, part: str) -> None:
    excluded = client.get(f"/api/containers/secret-1/{part}")
    unknown = client.get(f"/api/containers/nope/{part}")
    assert excluded.status_code == unknown.status_code == 404
    assert excluded.json() == unknown.json()


@pytest.mark.parametrize("part", ["sessions", "sessions/history"])
def test_the_container_view_requires_login(client: TestClient, part: str) -> None:
    client.headers.pop("Authorization")
    assert client.get(f"/api/containers/alpha-1/{part}").status_code == 401


def test_the_repo_list_marks_each_session_with_its_container_or_none(home: Path) -> None:
    for client in open_client(home, seen("alpha-1", "u-1", SESSION_A)):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
        assert {r["session_id"]: r["container"] for r in rows} == {
            SESSION_A: "alpha-1",
            SESSION_B: None,
        }


@pytest.mark.parametrize(("newer", "older"), [("alpha-1", "alpha-2"), ("alpha-2", "alpha-1")])
def test_a_session_two_containers_saw_belongs_to_the_one_that_saw_it_last(
    home: Path, newer: str, older: str
) -> None:
    uuids = {"alpha-1": "u-1", "alpha-2": "u-2"}
    recent = seen(newer, uuids[newer], SESSION_B)
    recent.last_seen = datetime(2026, 11, 10, tzinfo=UTC)
    stale = seen(older, uuids[older], SESSION_B)
    stale.last_seen = datetime(2026, 11, 5, tzinfo=UTC)

    for client in open_client(home, recent, stale):
        rows = client.get("/api/repos/alpha/sessions").json()["sessions"]
        assert {r["session_id"]: r["container"] for r in rows}[SESSION_B] == newer


@pytest.mark.parametrize(
    "refusal",
    [
        None,
        "container_not_running",
        "no_live_session",
        "waiting_at_dialog",
        "no_pane",
    ],
)
@pytest.mark.usefixtures("runtime_dir")
def test_web_chat_delivers_and_audits_exact_message(home, tmp_path, monkeypatch, refusal):
    from unittest.mock import Mock

    from sqlalchemy import select

    from jailbee.accounts.adapters.base import get_adapter
    from jailbee.db.models import WebAuthEvent
    from tests.conftest import make_config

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
    incus.exec.side_effect = [
        "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n",
        "%1 10\n",
    ] * 2 + ["", "", ""]
    if refusal == "container_not_running":
        incus.list_containers.return_value = []
    elif refusal == "no_live_session":
        (live_home / "sessions" / "session.json").unlink()
    elif refusal == "waiting_at_dialog":
        (live_home / "sessions" / "session.json").write_text(
            json.dumps(
                {
                    "pid": 42,
                    "procStart": 123,
                    "status": "waiting",
                    "waitingFor": "permission",
                    "sessionId": SESSION_A,
                }
            )
        )
    elif refusal == "no_pane":
        incus.exec.side_effect = ["42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n", "%1 99\n"]
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=engine,
        pin=pin,
        incus_factory=lambda: incus,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            ws.receive_json()
            client.get("/api/repos/alpha/sessions")
            text = "hello\x1b\nworld"
            response = client.post(
                f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages", json={"text": text}
            )
            assert response.json()["code"] == (refusal or "delivered")
            if refusal == "waiting_at_dialog":
                assert response.json()["message"] == (
                    "The agent is waiting at a dialog in the terminal; answer it there first."
                )
            if refusal:
                incus.exec_with_input.assert_not_called()
            else:
                assert incus.exec_with_input.call_args.args[2] == "hello\nworld"
    with Session(engine) as db:
        event = db.exec(select(WebAuthEvent).where(WebAuthEvent.event == "agent_message")).first()[
            0
        ]
        assert event.device_name == "reader"
        assert json.loads(event.source)["text"] == "hello\nworld"


@pytest.mark.parametrize("model", ["opus\n/exit", "opus sonnet", "\x1bopus", "--help", ""])
def test_web_model_switch_rejects_non_identifier(home, model):
    from unittest.mock import Mock

    incus = Mock()
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        incus_factory=lambda: incus,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": deps.pin.current, "device_name": "reader"}
        ).json()["token"]
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/model-change",
            json={"model": model, "request_id": "0" * 32},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 422
    incus.exec_with_input.assert_not_called()


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("idle", "model_awaiting"),
        ("busy", "model_awaiting"),
        ("confirmed", "model_awaiting"),
        ("later-terminal-change", "model_awaiting"),
        ("rejected", "model_awaiting"),
        ("invalidated", "model_awaiting"),
        ("waiting", "model_deferred"),
        ("unblocked", "model_deferred"),
        ("waiting-without-detail", "model_deferred"),
        ("waiting-at-submit", "model_deferred"),
        ("ordinary-contention", "model_deferred"),
        ("same-session-contention", "model_deferred"),
        ("queued-ordinary", "model_deferred"),
        ("long-upload", "model_deferred"),
        ("pane-busy", "model_deferred"),
        ("revoked", "model_deferred"),
        ("locked", "model_deferred"),
        ("expired", "model_deferred"),
        ("pane-reused", "model_deferred"),
        ("pane-moved", "model_deferred"),
        ("ended", "model_deferred"),
        ("last-confirmed", "model_awaiting"),
        ("idempotent", "model_awaiting"),
        ("uncertain-delivery", "model_unverified"),
        ("ambiguous", "no_pane"),
        ("replaced", "no_live_session"),
        ("denied", "permission_denied"),
    ],
)
@pytest.mark.usefixtures("runtime_dir")
def test_web_model_switch_delivery_and_resolution(home, tmp_path, monkeypatch, state, expected):
    from unittest.mock import Mock

    from jailbee.accounts.adapters.base import get_adapter
    from tests.conftest import make_config

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    record = {"pid": 42, "procStart": 123, "status": "working", "sessionId": SESSION_A}
    if state == "idle":
        record["status"] = "idle"
    if expected == "model_deferred" and state not in {
        "waiting-at-submit",
        "pane-busy",
        "same-session-contention",
        "queued-ordinary",
        "long-upload",
    }:
        record.update(status="waiting")
        if state != "waiting-without-detail":
            record["waitingFor"] = "permission"
    session_file = sessions / "42.json"
    session_file.write_text(json.dumps(record))
    contended = state == "ordinary-contention"
    ordinary_session_id = SESSION_B
    if contended:
        while (
            hash(("alpha", "claude", ordinary_session_id)) % 32
            != hash(("alpha", "claude", SESSION_A)) % 32
        ):
            ordinary_session_id = str(uuid4())
        (sessions / "43.json").write_text(
            json.dumps(
                {
                    "pid": 43,
                    "procStart": 123,
                    "status": "working",
                    "sessionId": ordinary_session_id,
                }
            )
        )

    def write_session():
        updated = session_file.with_suffix(".tmp")
        updated.write_text(json.dumps(record))
        updated.replace(session_file)

    def unblock():
        record.pop("waitingFor", None)
        record["status"] = "working"
        write_session()

    monkeypatch.setattr(type(get_adapter("claude")), "session_home", lambda *args: tmp_path)
    monkeypatch.setattr(
        "jailbee.web.chat.load_repo_config",
        lambda path: make_config(tmp_path, agents={"claude": {}}),
    )
    transcript = tmp_path / "projects" / "project" / f"{SESSION_A}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("")
    monkeypatch.setattr(type(get_adapter("claude")), "config_home", lambda *args: tmp_path)

    def record_receipt(kind, ident, target, resolved=None):
        match = (
            {"type": "user"}
            if kind == "confirmed"
            else {"type": "system", "subtype": "local_command"}
        )
        command = (
            f"<command-name>/model</command-name><command-message>model</command-message>"
            f"<command-args>{target}</command-args>"
        )
        result = f"Set model to `{resolved or target}` and saved as your default for new sessions"
        if kind == "rejected":
            result = "API error: 400: model not changed"
        base = {**match, "sessionId": SESSION_A}

        def line(content):
            return (
                {"message": {"role": "user", "content": content}}
                if kind == "confirmed"
                else {"content": content}
            )

        output = line(f"<local-command-stdout>{result}</local-command-stdout>")
        if kind == "rejected":
            output["commandRun"] = {"name": "model"}
        with transcript.open("a") as stream:
            for row in (
                {**base, "uuid": ident, **line(command)},
                {"type": "unknown", "sessionId": SESSION_A},
                {**base, "uuid": f"{ident}-result", "parentUuid": ident, **output},
            ):
                stream.write(json.dumps(row) + "\n")

    record_receipt("confirmed", "stale", "custom.vendor:123")
    from threading import Event

    from jailbee.incus import IncusError
    from tests.load_env import scaled

    attempted, ordinary_started, release_ordinary = Event(), Event(), Event()
    incus = Mock()
    incus.with_deadline.return_value = incus
    incus.list_containers.return_value = [{"name": "alpha-1", "status": "Running"}]
    proc_start = 456 if state == "replaced" else 123
    pane = "%1"
    pane_reads = 0

    def loaded(*args, **kwargs):
        if args[2] == "slow ordinary turn":
            ordinary_started.set()
            assert release_ordinary.wait(scaled(10)), "test did not release ordinary input"
            return
        attempted.set()
        if state == "uncertain-delivery" and args[2].startswith("/model "):
            raise IncusError("Lost the delivery response")

    incus.exec_with_input.side_effect = loaded

    def execute(_owner, command, **kwargs):
        nonlocal pane_reads
        if command[0] == "python3":
            extra = "43 11 123 S 43 43 6\n11 1 22 S 11 43 6\n" if contended else ""
            return f"42 10 {proc_start} S 42 42 5\n10 1 22 S 10 42 5\n{extra}"
        if "list-panes" in command[-1]:
            pane_reads += 1
            if state == "waiting-at-submit" and pane_reads == 3:
                record["status"] = "waiting"
                write_session()
            extra = "%2 11\n" if contended else ""
            return "%1 10\n%2 10\n" if state == "ambiguous" else f"{pane} 10\n{extra}"
        return ""

    incus.exec.side_effect = execute
    marks = live(SESSION_A, ordinary_session_id) if contended else live(SESSION_A)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=marks)))
    pin = PinHolder(generate=pin_sequence())
    clock = FakeClock()
    source = FakeSourceFactory(initial=snap)
    engine = get_engine()
    deps = WebDeps(
        snapshot_source=source,
        engine=engine,
        pin=pin,
        incus_factory=lambda: incus,
        clock=clock,
        monotonic=clock.monotonic,
        agent_chat=state != "denied",
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        session_path = f"/api/repos/alpha/sessions/claude/{SESSION_A}"

        def request_body(model, replaces=None):
            timestamp = int(clock().timestamp() * 1000)
            return {
                "model": model,
                "request_id": f"{timestamp:012x}{uuid4().hex[:20]}",
                "replaces": replaces,
            }

        original = request_body("custom.vendor:123")
        if state in {"queued-ordinary", "long-upload"}:
            import asyncio
            from concurrent.futures import ThreadPoolExecutor

            from jailbee.web.model_changes import OrdinarySends

            queued, model_sent = Event(), Event()

            class ObservedLock:
                def __init__(self):
                    self.lock = asyncio.Lock()
                    self.entries = 0

                async def __aenter__(self):
                    self.entries += 1
                    if self.entries == 2:
                        queued.set()
                    await self.lock.acquire()

                async def __aexit__(self, *args):
                    self.lock.release()

            monkeypatch.setattr(
                "jailbee.web.chat.OrdinarySends", lambda: OrdinarySends(lock=ObservedLock())
            )

            def observe_delivery(*args, **kwargs):
                loaded(*args, **kwargs)
                if args[2].startswith("/model "):
                    model_sent.set()

            incus.exec_with_input.side_effect = observe_delivery

            def slow_upload(*args, **kwargs):
                ordinary_started.set()
                assert release_ordinary.wait(scaled(10)), "test did not release upload"
                return [{"path": "/tmp/attachment.txt"}]

            monkeypatch.setattr("jailbee.web.uploads.write", slow_upload)
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(
                    client.post,
                    f"{session_path}/messages",
                    data={"text": "first"},
                    files={"files": ("attachment.txt", b"content", "text/plain")},
                )
                try:
                    assert ordinary_started.wait(scaled(5))
                    second = pool.submit(
                        client.post, f"{session_path}/messages", json={"text": "next task"}
                    )
                    assert queued.wait(scaled(5)), "second send did not reach serialization"
                    assert not attempted.is_set(), "later text overtook the first send"
                    switch = client.post(f"{session_path}/model-change", json=original)
                    assert switch.json()["code"] == "model_deferred"
                    blocked = client.post(f"{session_path}/messages", json={"text": "blocked"})
                    assert blocked.json()["code"] == "model_deferred"
                    if state == "long-upload":
                        clock.advance(timedelta(seconds=1000))
                        waiting = client.get(f"{session_path}/model-change")
                        assert waiting.json()["code"] == "model_deferred"
                finally:
                    release_ordinary.set()
                assert first.result(timeout=scaled(5)).json()["code"] == "delivered"
                assert second.result(timeout=scaled(5)).json()["code"] == "delivered"
            source.push(snap)
            assert model_sent.wait(scaled(5)), "model command did not follow queued sends"
            sent = [call.args[2] for call in incus.exec_with_input.call_args_list]
            assert sent == [
                "first\n\n[attachment: /tmp/attachment.txt]",
                "next task",
                "/model custom.vendor:123",
            ]
            return
        if state == "same-session-contention":
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=2) as pool:
                ordinary = pool.submit(
                    client.post, f"{session_path}/messages", json={"text": "slow ordinary turn"}
                )
                try:
                    assert ordinary_started.wait(scaled(5)), "ordinary send did not start"
                    posted = Event()

                    def request_change():
                        result = client.post(f"{session_path}/model-change", json=original).json()
                        posted.set()
                        return result

                    switch = pool.submit(request_change)
                    assert posted.wait(scaled(4)), "model request waited for ordinary delivery"
                    assert switch.result()["code"] == "model_deferred"
                    assert not attempted.is_set()
                    blocked = client.post(f"{session_path}/messages", json={"text": "next task"})
                    assert blocked.json()["code"] == "model_deferred"
                    if state == "long-upload":
                        clock.advance(timedelta(seconds=1000))
                        waiting = client.get(f"{session_path}/model-change")
                        assert waiting.json()["code"] == "model_deferred"
                finally:
                    release_ordinary.set()
                assert ordinary.result(timeout=scaled(5)).json()["code"] == "delivered"
            source.push(snap)
            assert attempted.wait(scaled(5)), "model change did not retry after ordinary delivery"
            assert client.get(f"{session_path}/model-change").json()["code"] == "model_awaiting"
            assert [call.args[2] for call in incus.exec_with_input.call_args_list] == [
                "slow ordinary turn",
                "/model custom.vendor:123",
            ]
            return
        if state == "pane-busy":
            from jailbee.agent_input import _pane_lock

            # A CLI send in this pane can hold the cross-process lock independently.
            with _pane_lock("alpha-1", "%1"):
                response = client.post(f"{session_path}/model-change", json=original)
                assert response.json()["code"] == "model_deferred"
                assert "another turn" in response.json()["message"].lower()
                incus.exec_with_input.assert_not_called()
            source.push(snap)
            assert attempted.wait(scaled(5)), "model change did not retry after pane unlocked"
            assert client.get(f"{session_path}/model-change").json()["code"] == "model_awaiting"
            assert [call.args[2] for call in incus.exec_with_input.call_args_list] == [
                "/model custom.vendor:123"
            ]
            return
        response = client.post(f"{session_path}/model-change", json=original)
        if expected == "model_deferred" and state != "waiting":
            pending = response.json()
            assert pending["code"] == "model_deferred"
            incus.exec_with_input.assert_not_called()
            if state == "waiting-at-submit":
                assert not any(
                    "send-keys" in args.args[1][-1] for args in incus.exec.call_args_list
                )
                return
            if contended:
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=1) as pool:
                    ordinary = pool.submit(
                        client.post,
                        f"/api/repos/alpha/sessions/claude/{ordinary_session_id}/messages",
                        json={"text": "slow ordinary turn"},
                    )
                    try:
                        assert ordinary_started.wait(scaled(5)), (
                            "ordinary call did not take the lock"
                        )
                        unblock()
                        source.push(snap)
                        assert attempted.wait(scaled(4)), (
                            "slow ordinary send stalled model delivery"
                        )
                    finally:
                        release_ordinary.set()
                    assert ordinary.result(timeout=scaled(5)).json()["code"] == "delivered"
                assert [call.args[2] for call in incus.exec_with_input.call_args_list] == [
                    "slow ordinary turn",
                    "/model custom.vendor:123",
                ]
                return
            if state == "revoked":
                assert client.post("/api/logout").status_code == 200
                token = client.post(
                    "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "other"}
                ).json()["token"]
                client.headers["Authorization"] = f"Bearer {token}"
            elif state == "locked":
                assert (
                    client.post(
                        "/api/session/lock", json={"pin": "123456", "idle_seconds": 60}
                    ).status_code
                    == 200
                )
                assert client.post("/api/session/lock/now").status_code == 200
                other_token = client.post(
                    "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "other"}
                ).json()["token"]
                client.headers["Authorization"] = f"Bearer {other_token}"
            elif state == "expired":
                clock.advance(timedelta(minutes=6))
            elif state == "pane-reused":
                proc_start = 456
                record["procStart"] = proc_start
            elif state == "pane-moved":
                pane = "%2"
            if state == "ended":
                session_file.unlink()
            else:
                unblock()
            source.push(snap)
            if state in {"unblocked", "waiting-without-detail"}:
                # No status poll, socket, or message request drives delivery.
                assert attempted.wait(scaled(5)), "host did not deliver after the browser left"
                assert incus.exec_with_input.call_count == 1
                stale = client.delete(
                    f"{session_path}/model-change", params={"request_id": pending["request_id"]}
                ).json()
                assert stale["code"] == "model_awaiting"
                record_receipt("confirmed", "fresh", "custom.vendor:123")
                stale = client.post(
                    f"{session_path}/model-change",
                    json=request_body("opus", pending["request_id"]),
                ).json()
                assert stale["code"] == "model_conflict"
            else:
                outcome = client.get(f"{session_path}/model-change").json()
                assert (
                    outcome["code"]
                    == {
                        "revoked": "permission_denied",
                        "locked": "permission_denied",
                        "expired": "model_expired",
                        "pane-reused": "model_invalidated",
                        "pane-moved": "model_invalidated",
                        "ended": "model_invalidated",
                    }[state]
                )
                incus.exec_with_input.assert_not_called()
        if expected == "model_deferred" and state == "waiting":
            other_token = client.post(
                "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "other"}
            ).json()["token"]
            other = {"Authorization": f"Bearer {other_token}"}
            pending = client.get(f"{session_path}/model-change", headers=other).json()
            assert pending == response.json()
            assert "terminal dialog" in pending["message"]
            replacement = client.post(
                f"{session_path}/model-change",
                headers=other,
                json=request_body("opus", pending["request_id"]),
            ).json()
            assert replacement["code"] == "model_deferred"
            assert replacement["model"] == "opus"
            assert replacement["request_id"] != pending["request_id"]
            stale = client.delete(
                f"{session_path}/model-change", params={"request_id": pending["request_id"]}
            ).json()
            assert stale["code"] == "model_conflict"
            stale_replace = client.post(
                f"{session_path}/model-change",
                json=request_body("haiku", pending["request_id"]),
            ).json()
            assert stale_replace["code"] == "model_conflict"
            assert client.get(f"{session_path}/model-change").json() == replacement
            for body in ({"json": {"text": "Q1: a"}}, {"files": {"files": ("a.txt", b"abc")}}):
                blocked = client.post(f"{session_path}/messages", headers=other, **body)
                assert blocked.json()["code"] == "model_deferred"
            cancelled = client.delete(
                f"{session_path}/model-change", params={"request_id": replacement["request_id"]}
            ).json()
            assert cancelled["code"] == "model_cancelled"
            assert client.get(f"{session_path}/model-change", headers=other).json() == cancelled
            from sqlmodel import select

            from jailbee.db.models import WebAuthEvent

            with Session(engine) as db:
                events = db.exec(
                    select(WebAuthEvent)
                    .where(WebAuthEvent.event.in_(["agent_model_change", "agent_model_cancel"]))
                    .order_by(WebAuthEvent.id)
                ).all()
            assert [(e.event, e.device_name, e.method) for e in events] == [
                ("agent_model_change", "reader", "model_deferred"),
                ("agent_model_change", "other", "model_deferred"),
                ("agent_model_cancel", "reader", "model_conflict"),
                ("agent_model_change", "reader", "model_conflict"),
                ("agent_model_cancel", "reader", "model_cancelled"),
            ]
            assert json.loads(events[1].source) == {
                "prefix": "alpha",
                "agent": "claude",
                "session_id": SESSION_A,
                "model": "opus",
                "request_id": replacement["request_id"],
                "replaces": pending["request_id"],
            }
            assert json.loads(events[-1].source) == {
                "prefix": "alpha",
                "agent": "claude",
                "session_id": SESSION_A,
                "request_id": replacement["request_id"],
            }
            incus.exec_bytes.assert_not_called()
            incus.exec_with_input.assert_not_called()
        if expected == "model_awaiting":
            other_token = client.post(
                "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "other"}
            ).json()["token"]
            other = {"Authorization": f"Bearer {other_token}"}
            assert (
                client.get(f"{session_path}/model-change", headers=other).json()["code"] == expected
            )
            assert (
                client.post(
                    f"{session_path}/model-change", json=request_body("opus"), headers=other
                ).json()["code"]
                == "model_conflict"
            )
            for body in ({"json": {"text": "Q1: a"}}, {"files": {"files": ("a.txt", b"abc")}}):
                blocked = client.post(f"{session_path}/messages", headers=other, **body)
                assert blocked.json()["code"] == "model_awaiting"
            if state in {"confirmed", "rejected"}:
                record_receipt(state, "unrelated", "opus")
                assert client.get(f"{session_path}/model-change").json()["code"] == expected
                if state == "confirmed":
                    record_receipt(state, "mismatch", "custom.vendor:123", "Sonnet")
                    assert client.get(f"{session_path}/model-change").json()["code"] == expected
                record_receipt(state, "fresh", "custom.vendor:123")
                assert client.get(f"{session_path}/model-change").json()["code"] == f"model_{state}"
            elif state == "last-confirmed":
                record_receipt("confirmed", "fresh", "custom.vendor:123")
                confirmed = client.get(f"{session_path}/model-change").json()
                assert confirmed["last_confirmed_model"] == "custom.vendor:123"
                record_receipt("confirmed", "terminal", "haiku", "Haiku")
                record.update(status="waiting", waitingFor="permission")
                write_session()
                deferred = client.post(
                    f"{session_path}/model-change", json=request_body("opus")
                ).json()
                assert deferred["code"] == "model_deferred"
                assert deferred["last_confirmed_model"] == "custom.vendor:123"
                cancel = request_body("custom.vendor:123", deferred["request_id"])
                cancelled = client.post(
                    f"{session_path}/model-change", headers=other, json=cancel
                ).json()
                assert cancelled["code"] == "model_cancelled"
                assert cancelled["request_id"] == cancel["request_id"]
                assert cancelled["last_confirmed_model"] == "custom.vendor:123"
                assert (
                    client.post(f"{session_path}/model-change", headers=other, json=cancel).json()
                    == cancelled
                )
                unblock()
            elif state == "idempotent":
                duplicate = client.post(f"{session_path}/model-change", json=original).json()
                assert duplicate == response.json()
                record_receipt("rejected", "fresh", "custom.vendor:123")
                rejected = client.get(f"{session_path}/model-change").json()
                assert rejected["code"] == "model_rejected"
                assert client.post(f"{session_path}/model-change", json=original).json() == rejected
                clock.advance(timedelta(seconds=301))
                assert client.get(f"{session_path}/model-change").json()["code"] == "model_idle"
                duplicate = client.post(f"{session_path}/model-change", json=original).json()
                assert duplicate["code"] == "model_conflict"
                clock.advance(timedelta(seconds=300))
                duplicate = client.post(f"{session_path}/model-change", json=original).json()
                assert duplicate["code"] == "model_request_expired"
            elif state == "invalidated":
                proc_start = 456
                record["procStart"] = proc_start
                (sessions / "42.json").write_text(json.dumps(record))
                record_receipt("confirmed", "replacement", "custom.vendor:123")
                assert (
                    client.get(f"{session_path}/model-change").json()["code"] == "model_invalidated"
                )
            else:
                clock.advance(timedelta(seconds=31))
                assert (
                    client.get(f"{session_path}/model-change").json()["code"] == "model_unverified"
                )
            incus.exec_bytes.assert_not_called()
            assert incus.exec_with_input.call_count == 1
            ordinary = client.post(f"{session_path}/messages", json={"text": "next task"})
            assert ordinary.json()["code"] == "delivered"
        if state == "uncertain-delivery":
            record_receipt("confirmed", "ambiguous", "custom.vendor:123")
            assert client.get(f"{session_path}/model-change").json()["code"] == "model_unverified"
            assert incus.exec_with_input.call_count == 1
    assert response.status_code == 200
    assert response.json()["code"] == expected
    keys = [
        args.args[1][-1] for args in incus.exec.call_args_list if "send-keys" in args.args[1][-1]
    ]
    if state in {"unblocked", "waiting-without-detail"}:
        assert [call.args[2] for call in incus.exec_with_input.call_args_list] == [
            "/model custom.vendor:123"
        ]
        assert keys == ["tmux send-keys -t %1 Enter"]
    elif state == "uncertain-delivery":
        assert [call.args[2] for call in incus.exec_with_input.call_args_list] == [
            "/model custom.vendor:123"
        ]
        assert not keys
    elif expected == "model_awaiting":
        payloads = [call.args[2] for call in incus.exec_with_input.call_args_list]
        assert payloads == ["/model custom.vendor:123", "next task"]
        assert keys == ["tmux send-keys -t %1 Enter"] * 2
    else:
        incus.exec_with_input.assert_not_called()
        assert not keys


@pytest.mark.parametrize("multipart", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "/model",
        "/model opus",
        " /mo\x1bdel opus ",
        "/model opus extra",
        "/model\nfoo",
        "/model\u00a0opus",
    ],
)
def test_web_messages_cannot_bypass_model_switch_checks(client, text, multipart):
    request = {"files": {"text": (None, text)}} if multipart else {"json": {"text": text}}
    response = client.post(f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages", **request)
    assert response.status_code == 422
    assert response.json()["detail"] == "Use the live model-change operation"


@pytest.mark.parametrize("original_name", ["../../evil.txt", "x" * 300 + ".txt"])
def test_multipart_upload_writes_and_audits_file(home, monkeypatch, original_name):
    from unittest.mock import Mock

    from sqlalchemy import select

    from jailbee.agent_input import Outcome
    from jailbee.db.models import WebAuthEvent
    from jailbee.incus import ExecResult

    incus = Mock()
    writes = []

    def execute(*args, **kwargs):
        writes.append(app.state.web.transfers.upload_threads.borrowed_tokens)
        return ExecResult(0, b"", b"")

    incus.exec_bytes.side_effect = execute
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    send = pane_accepts(Outcome("delivered", "Delivered"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=engine,
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    app = create_app(deps)
    with TestClient(app) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            data={"text": "hello"},
            files={"files": (original_name, b"abc")},
        )
        assert response.json()["code"] == "delivered"
    assert incus.exec_bytes.call_args.kwargs["input_file"] is not None
    # A write can take minutes: it runs on its own few threads, not the shared pool.
    assert writes == [1]
    assert app.state.web.transfers.upload_threads.total_tokens == 4
    message = send.call_args.args[-1]
    assert message.startswith("hello\n\n[attachment: /tmp/jailbee-uploads/")
    assert "../" not in message
    with Session(engine) as db:
        event = db.exec(select(WebAuthEvent).where(WebAuthEvent.event == "agent_message")).first()[
            0
        ]
        record = json.loads(event.source)["attachments"][0]
        assert record["name"] == original_name[:255]
        assert record["size"] == 3
        assert (
            record["sha256"] == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )
        assert record["path"] in message


def test_messages_queued_behind_an_upload_leave_the_shared_threads_free(home, monkeypatch):
    """More waiting messages than the shared pool has threads, all to one session."""
    import asyncio
    from threading import Event
    from unittest.mock import Mock

    import httpx
    from anyio import to_thread

    from jailbee.agent_input import Outcome
    from tests.load_env import scaled

    writing, release = Event(), Event()

    def write(*args, **kwargs):
        writing.set()
        assert release.wait(scaled(30))
        return [{"path": "/tmp/a"}]

    monkeypatch.setattr("jailbee.web.uploads.write", write)
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, Mock(), "alpha-1"))
    send = pane_accepts(Outcome("delivered", "Delivered"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    app = create_app(deps)
    url = f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages"

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            posts = [asyncio.create_task(client.post(url, files={"files": ("a", b"x")}))]
            try:
                async with asyncio.timeout(scaled(15)):
                    while not writing.is_set():
                        await asyncio.sleep(0.01)
                    posts += [
                        asyncio.create_task(client.post(url, files={"files": ("a", b"x")}))
                        for _ in range(4)
                    ]
                    posts += [
                        asyncio.create_task(client.post(url, json={"text": f"n{n}"}))
                        for n in range(45)
                    ]
                    key = ("alpha", "claude", SESSION_A)
                    sending = app.state.web.model_changes.stripe(key).sending
                    while sending[key].count < 50:
                        await asyncio.sleep(0.01)
                    assert to_thread.current_default_thread_limiter().borrowed_tokens == 0
                    # Nor do they keep other sessions' uploads waiting.
                    assert app.state.web.transfers.upload_threads.borrowed_tokens == 1
                    assert await to_thread.run_sync(lambda: "free") == "free"
            finally:
                release.set()
                answers = await asyncio.gather(*posts)
            return answers

    assert {answer.json()["code"] for answer in asyncio.run(run())} == {"delivered"}
    assert send.call_count == 50
    assert not app.state.web.model_changes.stripe(("alpha", "claude", SESSION_A)).sending


def test_sent_attachments_require_matching_delivery_and_current_access(home, monkeypatch, tmp_path):
    import subprocess
    import sys
    from unittest.mock import Mock

    from jailbee.agent_input import Outcome
    from jailbee.incus import ExecResult

    incus = Mock()
    incus.exec_bytes.return_value = ExecResult(0, b"", b"")

    def read(owner, command, *, uid, gid, init_groups, max_bytes, timeout):
        assert (owner, uid, gid, init_groups) == ("alpha-1", 1000, 1000, True)
        executable, isolate, flag, script, *args = command
        assert (executable, isolate, flag) == ("python3", "-I", "-c")
        result = subprocess.run(
            [sys.executable, isolate, flag, script.replace("'/tmp'", repr(str(tmp_path))), *args],
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        return result.stdout[:max_bytes]

    incus.exec_capped_bytes.side_effect = read
    from jailbee.web import uploads
    from tests.fake_incus import FakeIncusBinary

    binary = FakeIncusBinary(tmp_path)
    incus.exec_output = binary.incus().exec_output
    monkeypatch.setattr(
        uploads,
        "ATTACHMENT_SCRIPT",
        uploads.ATTACHMENT_SCRIPT.replace("'/tmp'", repr(str(tmp_path))),
    )
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    send = pane_accepts(Outcome("delivered", "Delivered"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    monkeypatch.setattr("jailbee.web.files.container_identity", lambda _: (1000, 1000))
    source = FakeSourceFactory(
        initial=snapshot_of(
            repo_group(
                "alpha", container("alpha-1", uuid="instance-a", agent_status=live(SESSION_A))
            )
        )
    )
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=source,
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
        incus_factory=lambda: incus,
    )
    session = f"/api/repos/alpha/sessions/claude/{SESSION_A}"
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        sent = client.post(f"{session}/messages", files=[("files", ("duplicate.txt", b"abc"))] * 2)
        assert sent.json()["code"] == "delivered"
        paths = [
            line.removeprefix("[attachment: ").removesuffix("]")
            for line in send.call_args.args[-1].splitlines()
        ]
        assert len(set(paths)) == 2
        stored = [tmp_path / path.removeprefix("/tmp/") for path in paths]
        for path in stored:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"abc")
        for path in paths:
            entry = client.get(f"{session}/attachments/entry", params={"path": path})
            assert entry.status_code == 200
            assert entry.json()["text"] == "abc"
        raw = client.get(f"{session}/attachments/raw", params={"path": paths[0]})
        assert raw.content == b"abc"
        assert raw.headers["content-type"] == "application/octet-stream"
        assert "sandbox" in raw.headers["content-security-policy"]
        ticket = client.post(f"{session}/attachments/download-ticket", json={"path": paths[0]})
        assert ticket.headers["cache-control"] == "no-store"
        url = ticket.json()["url"]
        bearer = client.headers.pop("Authorization")
        assert client.get(url.replace(SESSION_A, SESSION_B)).status_code == 404
        assert client.get(url).status_code == 404  # The misuse spent it.
        client.headers["Authorization"] = bearer
        url = client.post(f"{session}/attachments/download-ticket", json={"path": paths[0]}).json()[
            "url"
        ]
        del client.headers["Authorization"]
        plain = client.get(url)
        assert plain.content == b"abc"
        assert "sandbox" in plain.headers["content-security-policy"]
        assert client.get(url).status_code == 404
        client.headers["Authorization"] = bearer
        reads = incus.exec_capped_bytes.call_count, len(binary.calls)
        original = source.initial  # A push replaces it.
        source.push(
            snapshot_of(
                repo_group(
                    "alpha", container("alpha-1", uuid="instance-b", agent_status=live(SESSION_A))
                )
            )
        )
        assert (
            client.get(f"{session}/attachments/raw", params={"path": paths[0]}).status_code == 404
        )
        assert (incus.exec_capped_bytes.call_count, len(binary.calls)) == reads
        source.push(original)
        restored = client.get(f"{session}/attachments/raw", params={"path": paths[0]})
        assert (restored.status_code, restored.content) == (200, b"abc")
        stored[0].write_bytes(b"xyz")
        changed = client.get(f"{session}/attachments/raw", params={"path": paths[0]})
        assert changed.status_code == 404
        preview = client.get(f"{session}/attachments/entry", params={"path": paths[0]})
        assert preview.status_code == 404
        refused = client.post(f"{session}/attachments/download-ticket", json={"path": paths[0]})
        assert refused.status_code == 404
        stored[0].unlink()
        stored[0].symlink_to(stored[1])
        replaced = client.get(f"{session}/attachments/raw", params={"path": paths[0]})
        assert replaced.status_code == 404
        reads = incus.exec_capped_bytes.call_count, len(binary.calls)
        assert (
            client.get(f"{session}/attachments/entry", params={"path": "duplicate.txt"}).status_code
            == 404
        )
        assert (
            client.get(
                f"{session.replace(SESSION_A, SESSION_B)}/attachments/raw",
                params={"path": paths[0]},
            ).status_code
            == 404
        )
        assert (incus.exec_capped_bytes.call_count, len(binary.calls)) == reads
        assert client.post("/api/logout").json() == {"ok": True}
        assert (
            client.get(f"{session}/attachments/raw", params={"path": paths[0]}).status_code == 401
        )
        assert (incus.exec_capped_bytes.call_count, len(binary.calls)) == reads


@pytest.mark.parametrize(
    "obstacle", ["none", "root_symlink", "session_symlink", "existing_file", "partial_write"]
)
def test_upload_scripts_enforce_filesystem_boundary(home, monkeypatch, tmp_path, obstacle):
    import shlex
    import stat
    import subprocess
    import sys
    from unittest.mock import Mock

    from jailbee.agent_input import Outcome
    from jailbee.incus import ExecResult

    root = tmp_path / "container-tmp"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    paths = []
    results = []

    def execute(owner, command, *, input_file=None, timeout=None, stop=None):
        script_args = shlex.split(command[-1].removeprefix("umask 077; exec "))
        script, session, filename = script_args[2:]
        base = root / "jailbee-uploads"
        path = base / session / filename
        if input_file is not None:
            paths.append(path)
            if obstacle == "root_symlink":
                base.symlink_to(outside, target_is_directory=True)
                (outside / session).mkdir()
            elif obstacle == "session_symlink":
                base.mkdir()
                (base / session).symlink_to(outside, target_is_directory=True)
            elif obstacle == "existing_file":
                path.parent.mkdir(parents=True)
                path.write_bytes(b"original")
        else:
            # Plant the cleanup target only after the write was refused, so the
            # write's own no-follow guard must also be what prevents its creation.
            if obstacle == "root_symlink":
                (outside / session / filename).write_bytes(b"protected")
            elif obstacle == "session_symlink":
                (outside / filename).write_bytes(b"protected")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                script.replace("'/tmp'", repr(str(root))),
                session,
                filename,
            ],
            input=input_file.read() if input_file is not None else b"",
            capture_output=True,
            timeout=5,
        )
        if input_file is not None and obstacle in ("root_symlink", "session_symlink"):
            assert not [path for path in outside.rglob("*") if path.is_file()]
        if input_file is not None and obstacle == "partial_write":
            assert path.read_bytes() == b"payload"
            result = subprocess.CompletedProcess(result.args, 1, result.stdout, result.stderr)
        results.append(result.returncode)
        return ExecResult(result.returncode, result.stdout, result.stderr)

    incus = Mock()
    incus.exec_bytes.side_effect = execute
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    send = pane_accepts(Outcome("delivered", "Delivered"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            files={"files": ("a.txt", b"payload")},
            headers={"Authorization": f"Bearer {token}"},
        )
    if obstacle == "none":
        assert response.json()["code"] == "delivered"
        assert paths[0].read_bytes() == b"payload"
        assert stat.S_IMODE(paths[0].stat().st_mode) == 0o600
        assert stat.S_IMODE(paths[0].parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(paths[0].parent.parent.stat().st_mode) == 0o700
    else:
        assert response.status_code == 500
        assert results[0] != 0
        send.assert_not_called()
        if obstacle in ("root_symlink", "session_symlink"):
            assert [path.read_bytes() for path in outside.rglob("*") if path.is_file()] == [
                b"protected"
            ]
        else:
            assert list(outside.iterdir()) == []
        if obstacle == "existing_file":
            assert paths[0].read_bytes() == b"original"
        if obstacle == "partial_write":
            assert results == [1, 0]
            assert not paths[0].exists()


@pytest.mark.parametrize("failure", ["file", "request", "count"])
@pytest.mark.parametrize("length", ["missing", "dishonest"])
def test_upload_limits_apply_to_received_bytes(home, monkeypatch, failure, length):
    from unittest.mock import Mock

    from jailbee.config.models_remote import RemoteWebUploadsConfig

    incus = Mock()
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        uploads=RemoteWebUploadsConfig(max_file_mib=1, max_request_mib=1, max_files=1),
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    boundary = "test-boundary"

    def part(name, data):
        return (
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="files"; filename="{name}"\r\n\r\n'.encode()
            + data
            + b"\r\n"
        )

    body = part("a", b"x" * (1048577 if failure == "file" else 1))
    if failure == "request":
        body = part("a", b"x" * 1048500)
    if failure == "count":
        body += part("b", b"y")
    body += f"--{boundary}--\r\n".encode()
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        headers = {"content-type": f"multipart/form-data; boundary={boundary}"}
        if length == "dishonest":
            headers["content-length"] = "1"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            headers=headers,
            content=iter([body]),
        )
        assert response.status_code == 413
    incus.exec_bytes.assert_not_called()


@pytest.mark.parametrize("limit", ["file", "request"])
def test_upload_stream_stops_before_reading_beyond_limit(home, monkeypatch, limit):
    import asyncio
    from unittest.mock import Mock

    import httpx

    from jailbee.config.models_remote import RemoteWebUploadsConfig

    incus = Mock()
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=pin,
        uploads=RemoteWebUploadsConfig(max_file_mib=1, max_request_mib=2 if limit == "file" else 1),
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    app = create_app(deps)
    chunks_read = 0

    async def body():
        nonlocal chunks_read
        yield b'--test\r\nContent-Disposition: form-data; name="files"; filename="a"\r\n\r\n'
        for _ in range(17):
            chunks_read += 1
            yield b"x" * 65536
        raise AssertionError("Read beyond the first chunk exceeding the upload limit")

    async def post(token):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as async_client:
            return await async_client.post(
                f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
                content=body(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "content-type": "multipart/form-data; boundary=test",
                },
            )

    with TestClient(app) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        response = asyncio.run(post(token))
    assert response.status_code == 413
    assert chunks_read <= 17
    incus.exec_bytes.assert_not_called()


@pytest.mark.parametrize("fail_write", [True, False, "timeout"])
def test_upload_failure_cleanup_and_paste_semantics(home, monkeypatch, fail_write):
    from unittest.mock import Mock

    from jailbee.agent_input import Outcome
    from jailbee.incus import ExecResult, IncusTimeoutError

    incus = Mock()
    ok = ExecResult(0, b"", b"")
    bad = (
        IncusTimeoutError("deadline expired")
        if fail_write == "timeout"
        else ExecResult(1, b"", b"error")
    )
    incus.exec_bytes.side_effect = [ok, bad, ok] if fail_write else [ok, ok]
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    send = pane_accepts(Outcome("delivery_error", "Paste failed"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            files=[("files", ("one", b"1")), ("files", ("two", b"2"))],
        )
        if fail_write:
            assert response.status_code == 500
            send.assert_not_called()
            assert incus.exec_bytes.call_count == 3
            cleanup = incus.exec_bytes.call_args_list[2].args[1][-1]
            assert "O_NOFOLLOW" in cleanup and "os.unlink" in cleanup
            assert re.search(r"-one \S+-two$", cleanup)
        else:
            assert response.json()["code"] == "delivery_error"
            assert incus.exec_bytes.call_count == 2
            send.assert_called_once()
    assert "runuser" in incus.exec_bytes.call_args_list[0].args[1]
    assert incus.exec_bytes.call_args_list[0].args[1][-2] == "-c"
    assert "umask 077" in incus.exec_bytes.call_args_list[0].args[1][-1]
    assert 0 < incus.exec_bytes.call_args_list[0].kwargs.get("timeout", 0) <= 60
    if fail_write:
        assert all(
            0 < call.kwargs.get("timeout", 0) <= 60 for call in incus.exec_bytes.call_args_list[2:]
        )


@pytest.mark.parametrize("failure", ["target", "paste", "write"])
def test_multipart_refusal_and_unexpected_paste_failure_are_audited(home, monkeypatch, failure):
    from unittest.mock import Mock

    from sqlalchemy import select

    from jailbee.agent_input import Outcome
    from jailbee.db.models import WebAuthEvent
    from jailbee.incus import ExecResult

    incus = Mock()
    incus.exec_bytes.return_value = ExecResult(1 if failure == "write" else 0, b"", b"")
    target = (
        Outcome("no_live_session", "No live session")
        if failure == "target"
        else (None, incus, "alpha-1")
    )
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: target)
    send = pane_accepts(RuntimeError("private error"))
    monkeypatch.setattr("jailbee.agent_input.send", send)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    engine = get_engine()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=engine,
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        url = f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages"
        json_response = client.post(url, json={"text": "hello"})
        multipart_response = client.post(
            url, data={"text": "hello"}, files=[("files", ("a", b"abc")), ("files", ("b", b"more"))]
        )
        assert json_response.json()["code"] == (
            "no_live_session" if failure == "target" else "delivery_error"
        )
        if failure == "write":
            assert multipart_response.status_code == 500
        else:
            assert multipart_response.json()["code"] == json_response.json()["code"]
    with Session(engine) as db:
        events = db.exec(select(WebAuthEvent).where(WebAuthEvent.event == "agent_message")).all()
        assert len(events) == 2
        assert events[0][0].method == (
            "no_live_session" if failure == "target" else "delivery_error"
        )
        assert (
            events[-1][0].method
            == {"target": "no_live_session", "paste": "delivery_error", "write": "upload_error"}[
                failure
            ]
        )
        records = json.loads(events[-1][0].source)["attachments"]
        assert len(records) == (0 if failure == "target" else 2)
        if failure == "write":
            assert [record["name"] for record in records] == ["a", "b"]
            assert [record["size"] for record in records] == [3, 4]
    assert incus.exec_bytes.call_count == {"target": 0, "paste": 2, "write": 2}[failure]


@pytest.mark.parametrize(
    "body, content_type",
    [
        (b"", "multipart/form-data"),
        (
            b'--test\r\nContent-Disposition: form-data; filename="a"\r\n\r\nx\r\n--test--\r\n',
            "multipart/form-data; boundary=test",
        ),
        (b"invalid framing", "multipart/form-data; boundary=test"),
    ],
)
def test_malformed_multipart_is_not_reported_as_oversized(home, monkeypatch, body, content_type):
    from unittest.mock import Mock

    incus = Mock()
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            content=body,
            headers={"Authorization": f"Bearer {token}", "content-type": content_type},
        )
        assert response.status_code in (400, 422)
    incus.exec_bytes.assert_not_called()


def test_truncated_multipart_never_delivers_completed_first_file(home, monkeypatch):
    from unittest.mock import Mock

    from jailbee.incus import ExecResult

    incus = Mock()
    incus.exec_bytes.return_value = ExecResult(0, b"", b"")
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, incus, "alpha-1"))
    send = Mock()
    monkeypatch.setattr("jailbee.agent_input.send", send)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    body = (
        b'--test\r\nContent-Disposition: form-data; name="files"; filename="a"\r\n\r\nabc\r\n'
        b'--test\r\nContent-Disposition: form-data; name="files"; filename="b"\r\n\r\nincomplete'
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            content=body,
            headers={"content-type": "multipart/form-data; boundary=test"},
        )
        assert response.status_code == 422
    send.assert_not_called()
    incus.exec_bytes.assert_not_called()


def test_multipart_unicode_text_has_same_character_limit_as_json(home, monkeypatch):
    from unittest.mock import Mock

    from jailbee.agent_input import Outcome

    send = Mock(return_value=Outcome("delivered", "Delivered"))
    monkeypatch.setattr("jailbee.web.chat.target", lambda *args: (None, Mock(), "alpha-1"))
    monkeypatch.setattr("jailbee.web.chat.send_to_target", send)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            files={"text": (None, "é" * 40000)},
        )
        assert response.json()["code"] == "delivered"


def test_upload_body_is_not_spooled_when_target_resolution_raises(home, monkeypatch):
    from jailbee.web import uploads

    captured = []
    original = uploads.parse

    async def capture(*args):
        result = await original(*args)
        captured.extend(item.file for item in result.files)
        return result

    def fail(*args):
        raise RuntimeError("target failed")

    monkeypatch.setattr(uploads, "parse", capture)
    monkeypatch.setattr("jailbee.web.chat.target", fail)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps), raise_server_exceptions=False) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages", files={"files": ("a", b"abc")}
        )
        assert response.status_code == 500
    assert captured == []


def test_multipart_upload_respects_disabled_setting(home):
    from jailbee.config.models_remote import RemoteWebUploadsConfig

    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=pin,
        uploads=RemoteWebUploadsConfig(enabled=False),
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages",
            data={"text": "hello"},
            files={"files": ("test.txt", b"test")},
        )
        assert response.status_code == 403


def test_message_post_hides_excluded_repo(home):
    for client in open_client(home):
        response = client.post(
            f"/api/repos/secret/sessions/claude/{SESSION_A}/messages", json={"text": "hello"}
        )
        assert response.status_code == 404


def test_message_post_requires_authentication(home):
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        response = client.post(
            f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages", json={"text": "hello"}
        )
        assert response.status_code == 401


def test_bad_repo_config_disables_chat_without_breaking_transcript(home, monkeypatch):
    def broken(_path):
        raise ValueError("private config details")

    monkeypatch.setattr("jailbee.web.chat.load_repo_config", broken)
    snap = snapshot_of(repo_group("alpha", container("alpha-1", agent_status=live(SESSION_A))))
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snap),
        engine=get_engine(),
        pin=pin,
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}")
        assert response.status_code == 200
        assert response.json()["chat"]["code"] == "configuration_error"
        assert "private" not in response.text


def test_transcript_does_not_wait_for_unavailable_snapshot(home):
    import time

    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot_of()),
        engine=get_engine(),
        pin=PinHolder(generate=pin_sequence()),
        agent_chat=True,
        agent_homes={"alpha": [("claude", home)]}.get,
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": deps.pin.current, "device_name": "reader"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        start = time.monotonic()
        response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION_A}")
        assert time.monotonic() - start < 2
        assert response.status_code == 200
        assert response.json()["agent_state"] is None


def test_blank_chat_message_is_rejected(client):
    url = f"/api/repos/alpha/sessions/claude/{SESSION_A}/messages"
    assert client.post(url, json={"text": "  \n"}).status_code == 422
    assert client.post(url, json={"text": "\x1b\r"}).status_code == 422
