"""Isolated transcript files and fake terminal boundary for web shots."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config import Config, resolve_agents_raw
from website.shots.fixture import FixtureError

CORPUS = Path(__file__).resolve().parents[2] / "tests/fixtures/transcripts/claude-corpus"


def _mapping(value: Any, path: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FixtureError(f"{path} must be a mapping")
    for key in value:
        if key not in keys:
            raise FixtureError(f"unknown key {path}.{key}")
    return value


def _name(value: Any, path: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise FixtureError(f"invalid {path}")
    return value


def _duration(value: Any, path: str, *, positive: bool = False) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or (value <= 0 if positive else value < 0)
    ):
        raise FixtureError(f"invalid {path}")
    return float(value)


def parse_messages(value: Any, path: str) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value:
        raise FixtureError(f"{path} must be a nonempty list")
    result = []
    for i, item in enumerate(value):
        p = f"{path}[{i}]"
        row = _mapping(item, p, {"role", "text"})
        if (
            row.get("role") not in ("user", "assistant")
            or not isinstance(row.get("text"), str)
            or not row["text"]
        ):
            raise FixtureError(f"invalid {p}")
        result.append({"role": row["role"], "text": row["text"]})
    return result


def parse_homes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise FixtureError("web.homes must be a list")
    result = []
    seen = set()
    for i, item in enumerate(value):
        p = f"web.homes[{i}]"
        row = _mapping(item, p, {"repo", "container", "session", "messages", "state"})
        repo = _name(row.get("repo"), p + ".repo")
        container = _name(row.get("container"), p + ".container")
        session = row.get("session")
        if not isinstance(session, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", session
        ):
            raise FixtureError(f"invalid {p}.session")
        if session in seen:
            raise FixtureError(f"duplicate {p}.session")
        seen.add(session)
        state = row.get("state", "idle")
        if state not in ("busy", "idle"):
            raise FixtureError(f"invalid {p}.state")
        messages = parse_messages(row["messages"], p + ".messages") if "messages" in row else []
        result.append(
            dict(repo=repo, container=container, session=session, messages=messages, state=state)
        )
    return result


def parse_step(kind: str, value: Any, path: str) -> dict[str, Any]:
    keys = {
        "append": {"session", "messages"},
        "replay": {"session", "corpus", "speed"},
        "reply": {"session", "messages", "delay", "state"},
        "send": set(),
    }
    if kind not in keys:
        raise FixtureError(f"unknown {path}.{kind}")
    if kind == "send" and value is None:
        value = {}
    row = _mapping(value, f"{path}.{kind}", keys[kind])
    p = f"{path}.{kind}"
    if kind == "send":
        return {}
    session = row.get("session")
    if not isinstance(session, str) or not re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", session
    ):
        raise FixtureError(f"invalid {p}.session")
    result: dict[str, Any] = {"session": session}
    if kind in ("append", "reply"):
        result["messages"] = parse_messages(row.get("messages"), p + ".messages")
    if kind == "replay":
        result["corpus"] = _name(row.get("corpus"), p + ".corpus")
        result["speed"] = _duration(row.get("speed", 1), p + ".speed", positive=True)
    if kind == "reply":
        result["delay"] = _duration(row.get("delay", 0), p + ".delay")
        state = row.get("state", "idle")
        if state not in ("idle", "busy"):
            raise FixtureError(f"invalid {p}.state")
        result["state"] = state
    return result


@dataclass
class Session:
    repo: str
    container: str
    session_id: str
    transcript: Path
    state: str = "idle"


class TranscriptWorld:
    def __init__(
        self,
        root: Path,
        *,
        notify: Callable[[Path], None] = lambda path: None,
        now: datetime | None = None,
        on_state: Callable[[Session], None] = lambda session: None,
    ) -> None:
        self.root = root
        self.notify = notify
        self.now = now or datetime(2026, 1, 1, tzinfo=UTC)
        self.on_state = on_state
        self.sessions: dict[str, Session] = {}
        self._sequence = 0
        self._pending: dict[str, str] = {}
        self._delivered: list[tuple[str, str]] = []

    def add_session(
        self, repo: str, container: str, session_id: str, state: str = "idle"
    ) -> Session:
        row = parse_homes([dict(repo=repo, container=container, session=session_id, state=state)])[
            0
        ]
        if session_id in self.sessions:
            raise ValueError("duplicate session")
        path = self.root / "homes" / repo / "projects" / "-work-repo" / f"{session_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        session = Session(repo, container, session_id, path, row["state"])
        self.sessions[session_id] = session
        self.set_state(session_id, state)
        return session

    def homes(self, repo: str) -> list[tuple[str, Path]]:
        return (
            [("claude", self.root / "homes" / repo)]
            if any(s.repo == repo for s in self.sessions.values())
            else []
        )

    def set_state(self, session_id: str, state: str) -> None:
        if state not in ("busy", "idle"):
            raise ValueError("invalid session state")
        session = self.sessions[session_id]
        session.state = state
        live = self.root / "live" / session.container / "sessions"
        live.mkdir(parents=True, exist_ok=True)
        (live / f"{session_id}.json").write_text(
            json.dumps(dict(pid=42, procStart=123, status=state, sessionId=session_id))
        )
        self.on_state(session)

    def summary(self, session_id: str) -> AgentSummary:
        session = self.sessions[session_id]
        return AgentSummary(
            "claude",
            session.state,
            None,
            None,
            1,
            session_ids=(session_id,),
            sessions=(SessionMark(session.state, session_id=session_id),),
        )

    def _write(self, session: Session, row: dict[str, Any]) -> None:
        self._sequence += 1
        row["uuid"] = f"webshots-{self._sequence}"
        row["sessionId"] = session.session_id
        row["timestamp"] = (
            (self.now + timedelta(seconds=self._sequence)).isoformat().replace("+00:00", "Z")
        )
        with session.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.notify(session.transcript)

    def append(self, session_id: str, messages: list[dict[str, str]]) -> None:
        for item in parse_messages(messages, "messages"):
            role, text = item["role"], item["text"]
            self._write(
                self.sessions[session_id],
                {
                    "type": role,
                    "message": {
                        "role": role,
                        "content": [{"type": "text", "text": text}]
                        if role == "assistant"
                        else text,
                        "model": "fictional-model",
                    },
                },
            )

    def replay(
        self,
        session_id: str,
        corpus: str,
        speed: float,
        wait: Callable[[float], None],
        delivered: Callable[[], None] | None = None,
    ) -> None:
        _duration(speed, "speed", positive=True)
        manifest = json.loads((CORPUS / "corpus.json").read_text())
        match = next(
            (s for s in manifest["sessions"] if s["name"] == corpus or s["session_id"] == corpus),
            None,
        )
        if match is None:
            raise ValueError(f"unknown corpus session: {corpus}")
        path = CORPUS / "projects" / "-work-toy" / (match["session_id"] + ".jsonl")
        previous = None
        for line in path.read_text().splitlines():
            row = json.loads(line)
            timestamp = row.get("timestamp")
            current = (
                datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if timestamp else None
            )
            if current is not None and previous is not None:
                wait(max(0, (current - previous).total_seconds()) / speed)
            if current is not None:
                previous = current
            for key in ("cwd", "gitBranch", "sessionId", "timestamp", "uuid"):
                row.pop(key, None)
            self._write(self.sessions[session_id], row)
            if delivered is not None:
                delivered()

    def flush_deliveries(self) -> None:
        """Publish pastes after the browser has received its send response."""
        pending, self._delivered = self._delivered, []
        for session_id, text in pending:
            self.append(session_id, [{"role": "user", "text": text}])
            self.set_state(session_id, "busy")

    def reply(
        self,
        session_id: str,
        messages: list[dict[str, str]],
        delay: float,
        wait: Callable[[float], None],
        state: str = "idle",
    ) -> None:
        _duration(delay, "delay")
        wait(delay)
        self.append(session_id, messages)
        self.set_state(session_id, state)

    def incus_factory(self) -> FakeIncus:
        return FakeIncus(self)

    def patches(self) -> ExitStack:
        stack = ExitStack()
        adapter = get_adapter("claude")
        cfg = Config.model_validate(resolve_agents_raw({"agents": {"claude": {"enabled": True}}}))
        stack.enter_context(
            patch.object(
                type(adapter), "session_home", lambda adapter, cfg, name: self.root / "live" / name
            )
        )
        stack.enter_context(patch("jailbee.web.chat.load_repo_config", lambda path: cfg))
        return stack


class FakeIncus:
    def __init__(self, world: TranscriptWorld):
        self.world = world

    def with_deadline(self, deadline: float) -> FakeIncus:
        return self

    def list_containers(self) -> list[dict[str, str]]:
        return [{"name": s.container, "status": "Running"} for s in self.world.sessions.values()]

    def exec(self, name: str, command: list[str], **kwargs: Any) -> str:
        cmd = " ".join(command)
        if "python3" in cmd:
            return "42 10 123 S 42 42 5\n10 1 22 S 10 42 5\n"
        if "list-panes" in cmd:
            return "%1 10\n"
        if "capture-pane" in cmd:
            return "────────\n> \n────────\n"
        if "paste-buffer" in cmd and name in self.world._pending:
            text = self.world._pending.pop(name)
            candidates = [s for s in self.world.sessions.values() if s.container == name]
            if len(candidates) != 1:
                raise ValueError("fake paste requires exactly one session per container")
            session = candidates[0]
            self.world._delivered.append((session.session_id, text))
        return ""

    def exec_with_input(self, name: str, command: list[str], text: str, **kwargs: Any) -> str:
        self.world._pending[name] = text
        return ""
