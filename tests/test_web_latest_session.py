"""A card's latest attributed session, ended ones included, over the WebSocket seam."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from sqlmodel import Session

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.db import get_engine
from jailbee.db.models import ContainerSession
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from jailbee.orchestration.view import ChildView
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import Snapshot
from jailbee.state_service.session_log import ended_sessions
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.latest_sessions import LatestSessions
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    START,
    FakeClock,
    FakeSnapshotSource,
    FakeSourceFactory,
    container,
    pin_sequence,
    repo_group,
    snapshot_of,
)

A, B, C = (f"{n}{n}{n}{n}{n}{n}{n}{n}-1111-4111-8111-111111111111" for n in "abc")


def minutes_ago(minutes: float) -> datetime:
    return START - timedelta(minutes=minutes)


def transcript(home: Path, session_id: str, title: str | None, minutes: float) -> None:
    folder = home / "projects" / "-home-dev-alpha"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = minutes_ago(minutes).isoformat().replace("+00:00", "Z")
    lines: list[dict[str, Any]] = [
        {
            "type": "user",
            "uuid": "u1",
            "timestamp": stamp,
            "sessionId": session_id,
            "message": {"role": "user", "content": "please look at this"},
        }
    ]
    if title:
        lines.append({"type": "ai-title", "aiTitle": title, "sessionId": session_id})
    (folder / f"{session_id}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))


def recorded(uuid: str, session_id: str, minutes: float, name: str = "alpha-1") -> ContainerSession:
    at = minutes_ago(minutes)
    return ContainerSession(
        container_name=name,
        container_uuid=uuid,
        agent="claude",
        session_id=session_id,
        first_seen=at,
        last_seen=at,
    )


def live(session_id: str | None, minutes: float | None, title: str = "Live work") -> Any:
    at = None if minutes is None else minutes_ago(minutes)
    ids = (session_id,) if session_id else ()
    mark = SessionMark("idle", at, session_id=session_id, title=title, last_event_at=at)
    return (AgentSummary("claude", "idle", at, None, 1, session_ids=ids, sessions=(mark,)),)


class Page:
    """The newest front page a connected browser holds."""

    def __init__(
        self, ws: Any, source: FakeSourceFactory, clock: FakeClock, client: TestClient
    ) -> None:
        self._ws, self._source, self.clock, self._client = ws, source, clock, client
        self.pages = 0

    def push(self, snap: Snapshot) -> None:
        self._source.push(snap)

    def latest(self, name: str = "alpha-1", *, settle: int = 1) -> dict[str, Any] | None:
        """The card's latest session once ``settle`` more front pages arrived."""
        rows: dict[str, Any] = {}
        while settle:
            message = self._receive()
            if message["type"] == "front_page":
                settle -= 1
                rows = {
                    row["name"]: row
                    for repo in message["view"]["repos"]
                    for row in repo["containers"]
                }
        self.card: dict[str, Any] = rows[name]["card"]
        found = self.card["latest_session"]
        assert found is None or isinstance(found, dict)
        return found

    def _receive(self) -> Any:
        message = self._ws.receive_json()
        self.pages += message["type"] == "front_page"
        return message

    def details(self, name: str = "alpha-1") -> dict[str, Any]:
        """The card a container view opens with."""
        self._ws.send_json(
            {
                "type": "container_details",
                "v": PROTOCOL_VERSION,
                "request_id": "details",
                "name": name,
            }
        )
        while (message := self._receive())["type"] != "container_details":
            assert message["type"] != "container_details_error", message["message"]
        found = message["details"]["card"]
        assert isinstance(found, dict)
        return found

    @property
    def sessions(self) -> LatestSessions:
        return cast(LatestSessions, self._client.app.state.web.latest_sessions)  # type: ignore[attr-defined]  # a FastAPI app

    def settled(self) -> None:
        """Wait until a look in flight, if any, has ended."""
        assert self._client.portal is not None
        self._client.portal.call(self.sessions.aclose)


@contextmanager
def browser(home: Path, snap: Snapshot, *rows: ContainerSession, **deps: Any) -> Iterator[Page]:
    engine = get_engine()
    with Session(engine) as db:
        db.add_all(rows)
        db.commit()
    clock, pin = FakeClock(), PinHolder(generate=pin_sequence())
    source = FakeSourceFactory(initial=snap)
    app = create_app(
        WebDeps(
            snapshot_source=source,
            engine=engine,
            clock=clock,
            monotonic=clock.monotonic,
            pin=pin,
            repo_scope=RemoteRepoScope(frozenset({"secret"})),
            agent_homes={"alpha": [("claude", home)], "secret": [("claude", home)]}.get,
            front_page_refresh_seconds=None,
            **deps,
        )
    )
    with TestClient(app) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "reader"}
        ).json()["token"]
        with client.websocket_connect("/api/ws") as ws:
            ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
            yield Page(ws, source, clock, client)


def alone(*, readable: bool = True, **fields: Any) -> Snapshot:
    group = repo_group("alpha", container("alpha-1", uuid="u-1", **fields))
    group.agent_state_complete = readable
    return snapshot_of(group)


def test_an_ended_session_is_named_with_the_identity_that_opens_it(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Older work", 30)
    transcript(tmp_path, B, "Newer work", 20)
    with browser(tmp_path, alone(), recorded("u-1", A, 5), recorded("u-1", B, 20)) as page:
        assert page.latest() is None, "the first page never waits for transcripts"
        assert page.latest() == {
            "prefix": "alpha",
            "agent": "claude",
            "session_id": B,
            "title": "Newer work",
            "title_is_fallback": False,
            "title_is_generic": False,
            "live": False,
            "activity_age_seconds": 1200.0,
        }


def test_a_session_is_not_called_ended_while_the_live_agents_are_unreadable(
    tmp_path: Path,
) -> None:
    transcript(tmp_path, A, "Maybe running", 20)
    with browser(tmp_path, alone(readable=False), recorded("u-1", A, 1)) as page:
        page.latest()
        found = page.latest()
        assert found is not None and (found["title"], found["live"]) == ("Maybe running", None)
        page.push(alone(readable=False, state="Stopped"))
        found = page.latest()
        assert found is not None and found["live"] is False


def test_a_live_session_wins_only_by_its_own_activity(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Ended work", 20)
    row = recorded("u-1", A, 20)
    with browser(tmp_path, alone(agent_status=live(B, 30)), row) as page:
        first, second = page.latest(), page.latest()
        assert first is not None and second is not None
        assert (first["session_id"], first["live"], first["title"]) == (B, True, "Live work")
        assert (second["session_id"], second["live"]) == (A, False)
        page.push(alone(agent_status=live(B, 1)))
        third = page.latest()
        assert third is not None and (third["session_id"], third["live"]) == (B, True)


def test_the_newest_session_without_an_openable_identity_names_nothing(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Ended work", 20)
    shared = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-1", uuid="u-1", agent_status=live(B, 1)),
            container("alpha-2", uuid="u-2", agent_status=live(B, 1)),
        )
    )
    with browser(tmp_path, alone(agent_status=live(None, 1)), recorded("u-1", A, 20)) as page:
        assert page.latest() is None
        page.push(shared)
        assert page.latest() is None


def test_a_recreated_container_does_not_inherit_its_predecessors_session(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Predecessor", 20)
    transcript(tmp_path, B, "Own", 40)
    rows = (recorded("u-old", A, 20), recorded("u-1", B, 40), recorded("", C, 1))
    transcript(tmp_path, C, "No instance known", 1)
    with browser(tmp_path, alone(), *rows) as page:
        page.latest()
        found = page.latest()
        assert found is not None and found["title"] == "Own"


@pytest.mark.parametrize(("other_seen", "shown"), [(30, "Shared"), (20, "Own"), (10, "Own")])
def test_a_session_moved_to_another_container_belongs_to_the_last_one(
    tmp_path: Path, other_seen: float, shown: str
) -> None:
    transcript(tmp_path, A, "Shared", 9)
    transcript(tmp_path, B, "Own", 40)
    rows = (
        recorded("u-1", A, 20),
        recorded("u-1", B, 40),
        recorded("u-2", A, other_seen, "alpha-2"),
    )
    with browser(tmp_path, alone(), *rows) as page:
        page.latest()
        found = page.latest()
        assert found is not None and found["title"] == shown


def test_a_session_now_live_elsewhere_is_not_shown_as_ended_here(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Moved", 5)
    moved = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-1", uuid="u-1"),
            container("alpha-2", uuid="u-2", agent_status=live(A, 5)),
        )
    )
    with browser(tmp_path, alone(), recorded("u-1", A, 5)) as page:
        page.latest()
        assert page.latest() is not None
        page.push(moved)
        assert page.latest() is None


def test_opening_a_container_names_its_ended_session_without_looking_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript(tmp_path, A, "Ended work", 20)
    looks: list[object] = []

    def looked(*args: Any, **kwargs: Any) -> Any:
        looks.append(args)
        return ended_sessions(*args, **kwargs)

    monkeypatch.setattr("jailbee.web.latest_sessions.ended_sessions", looked)
    with browser(tmp_path, alone(), recorded("u-1", A, 20)) as page:
        page.latest()
        page.latest()
        before = (len(looks), page.sessions.revision, page.pages)
        # Also when the next look is due: only a page build starts one.
        page.clock.advance(timedelta(seconds=61))
        for _ in range(3):
            opened = page.details()["latest_session"]
            page.settled()
            assert opened is not None and (opened["title"], opened["live"]) == ("Ended work", False)
        assert page.pages == before[2], "no page is sent for it"
        assert page.sessions.revision == before[1], "nothing changed for any browser"
        assert len(looks) == before[0] == 1, "a details request starts no look"


def test_an_opened_card_knows_what_the_other_containers_hold(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Moved", 5)
    transcript(tmp_path, C, "Maybe running", 5)

    def gathered(*moved: Any) -> Snapshot:
        group = repo_group(
            "alpha",
            container("alpha-1", uuid="u-1"),
            container("alpha-2", uuid="u-2", agent_status=(*live(B, 9), *moved)),
            container(
                "alpha-3",
                uuid="u-3",
                agent_status=live(B, 9),
                child=ChildView("secret-tools-1", "working", (), False, ()),
                git_status=GitStatus(
                    "clean", "clean", "0", "ok", sync_target=SyncTarget("parent", "1", "a" * 40, "")
                ),
            ),
            container("alpha-4", uuid="u-4"),
        )
        group.agent_state_complete = False
        # Its name alone would place this orchestrator in the excluded "secret".
        tools = repo_group("secret-tools", container("secret-tools-1", "secret-tools"))
        return snapshot_of(group, tools)

    rows = (recorded("u-1", A, 5), recorded("u-4", C, 5, "alpha-4"))
    with browser(tmp_path, gathered(), *rows) as page:
        page.latest()
        page.latest()
        page.push(gathered(*live(A, 5)))
        page.latest()
        assert page.details("alpha-1")["latest_session"] is None, "live in alpha-2 by now"
        unread = page.details("alpha-4")["latest_session"]
        assert unread is not None
        assert (unread["title"], unread["live"]) == ("Maybe running", None)
        shared = page.details("alpha-3")
        assert [s["identity"] for s in shared["sessions"]] == ["ambiguous"]
        assert shared["git"]["ref_label"] == "vs orchestrator 1"


def test_an_opened_card_survives_a_source_that_closes_while_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reply came: what the last snapshot said about the others still holds."""
    snap = snapshot_of(
        repo_group(
            "alpha",
            container("alpha-1", uuid="u-1", agent_status=live(B, 9)),
            container("alpha-2", uuid="u-2", agent_status=live(B, 9)),
        )
    )
    answer = FakeSnapshotSource.container_details

    def closing(self: FakeSnapshotSource, name: str, timeout: float = 5.0) -> Any:
        reply = answer(self, name, timeout)
        self._latest = None
        return reply

    with browser(tmp_path, snap) as page:
        page.latest()
        monkeypatch.setattr(FakeSnapshotSource, "container_details", closing)
        assert [s["identity"] for s in page.details()["sessions"]] == ["ambiguous"]


def test_an_excluded_repositorys_transcripts_are_never_looked_up(tmp_path: Path) -> None:
    transcript(tmp_path, A, "Visible", 20)
    transcript(tmp_path, B, "Hidden", 1)
    looked: list[str] = []
    snap = snapshot_of(
        repo_group("alpha", container("alpha-1", uuid="u-1")),
        repo_group("secret", container("secret-1", "secret", uuid="u-s")),
    )
    from jailbee.web.repo_sessions import RepoSessions

    original = RepoSessions.rows

    def rows(self: RepoSessions, prefix: str, keys: Any) -> Any:
        looked.append(prefix)
        return original(self, prefix, keys)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RepoSessions, "rows", rows)
        with browser(
            tmp_path, snap, recorded("u-1", A, 20), recorded("u-s", B, 1, "secret-1")
        ) as page:
            page.latest()
            assert page.latest() is not None
    assert set(looked) == {"alpha"}


def test_a_new_ended_session_appears_after_the_cache_expires_not_on_every_gather(
    tmp_path: Path,
) -> None:
    transcript(tmp_path, A, "First", 20)
    transcript(tmp_path, B, "Second", 10)
    with browser(tmp_path, alone(), recorded("u-1", A, 20)) as page:
        page.latest()
        page.latest()
        with Session(get_engine()) as db:
            db.add(recorded("u-1", B, 10))
            db.commit()
        for percent in (1.0, 1.5, 1.7):
            page.push(alone(cpu_percent=percent, cpu_limit="2"))
            found = page.latest()
            assert found is not None and found["title"] == "First"
        page.clock.advance(timedelta(seconds=61))
        page.push(alone(cpu_percent=2.0, cpu_limit="2"))
        page.latest()
        found = page.latest()
        assert found is not None and found["title"] == "Second"


def test_gathers_within_the_cache_time_do_not_look_again() -> None:
    looks: list[str] = []

    class Sessions:
        def rows(self, prefix: str, _identities: object) -> dict[Any, Any]:
            looks.append(prefix)
            return {}

    async def scenario() -> None:
        clock = FakeClock()
        groups = alone().groups
        latest = LatestSessions(
            get_engine(),
            Sessions(),  # type: ignore[arg-type]  # the one method the resolver calls
            clock.monotonic,
            lambda: None,
        )
        for _ in range(3):
            latest.current(groups)
            await latest.aclose()
        assert looks == ["alpha"]
        clock.advance(timedelta(seconds=61))
        latest.current(groups)
        await latest.aclose()
        assert looks == ["alpha", "alpha"]

    asyncio.run(scenario())
