"""Server output recorded for the browser app's Vitest suite.

The Vitest harness (`frontend/src/test-harness.ts`) replays what the real
server sends instead of hand-writing it, so a component test sees the same
JSON a browser would. These files are written under `frontend/src/test-data/`:

- `claude-corpus.json`: every REST response the reader asks for while walking
  the recorded corpus (`tests/fixtures/transcripts/claude-corpus`), keyed by
  request path.
- `protocol-samples.json`: one sample of each server message the TypeScript
  builders (`frontend/src/test-builders.ts`) imitate, built from the
  `tests.web_fakes` builders; the builders' own test compares against it.
- `push-samples.json`: real decrypted payloads for worker lifecycle tests.

`tests/test_web_samples.py` fails when either file is stale. Regenerate with
`uv run python -m tests.web_samples`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import quote

from fastapi.testclient import TestClient
from sqlmodel import SQLModel, create_engine

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.state_service.protocol import ActionEntry
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    FakeClock,
    FakeSnapshotSource,
    FakeSourceFactory,
    commands_disabled_web_config,
    container,
    flat_items,
    repo_group,
    snapshot_of,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "tests/fixtures/transcripts/claude-corpus"
OUT = ROOT / "frontend/src/test-data"
CORPUS_REPO = "toy"
SAMPLE_SESSION = "33333333-3333-4333-8333-333333333333"


@contextmanager
def _client(homes: dict[str, list[tuple[str, Path]]] | None = None, **deps: Any) -> Iterator[Any]:
    clock = FakeClock()
    factory = FakeSourceFactory(initial=deps.pop("initial", snapshot_of()))
    # Use a private database and key path, not the developer's dashboard state.
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        engine = create_engine(f"sqlite:///{scratch / 'state.sqlite'}")
        try:
            SQLModel.metadata.create_all(engine)
            app = create_app(
                WebDeps(
                    snapshot_source=factory,
                    engine=engine,
                    pin=PinHolder(),
                    push_key_path=scratch / "web-push-vapid.pem",
                    clock=clock,
                    monotonic=clock.monotonic,
                    auth_enabled=False,
                    allow_unauthenticated_remote=True,
                    agent_homes=(homes or {}).get,
                    front_page_refresh_seconds=None,
                    chat_poll_seconds=None,
                    **deps,
                )
            )
            with TestClient(app) as client:
                client.factory = factory  # type: ignore[attr-defined]  # handed to the caller
                yield client
        finally:
            engine.dispose()


def _get(client: TestClient, path: str) -> Any:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


def corpus() -> dict[str, Any]:
    """Every response the corpus walk requests, keyed by path and query."""
    manifest = json.loads((CORPUS / "corpus.json").read_text())
    responses: dict[str, Any] = {}
    base = f"/api/repos/{CORPUS_REPO}/sessions"
    with _client(
        {CORPUS_REPO: [("claude", CORPUS)]}, action_policy=commands_disabled_web_config()
    ) as client:
        responses[base] = _get(client, base)
        for session in manifest["sessions"]:
            session_path = f"{base}/claude/{session['session_id']}"
            responses[f"{session_path}/summary"] = _get(client, f"{session_path}/summary")
            paths = [session_path] + [
                f"{session_path}/subagents/{a['agent_id']}" for a in session["subagents"]
            ]
            for path in paths:
                for meta in ("hidden", "collapsed", "shown"):
                    view = _get(client, f"{path}?meta={meta}")
                    # The walk loads one page; a longer recording needs paging here.
                    assert view["start"] == 0, f"{path} does not fit in one page"
                    responses[f"{path}?meta={meta}"] = view
                    for entry in view["entries"]:
                        if entry["kind"] in ("tool_call", "thinking") or entry.get("expandable"):
                            # As the client's encodeURIComponent writes the id.
                            entry_path = f"{path}/entries/{quote(entry['id'], safe='')}"
                            if entry_path not in responses:
                                responses[entry_path] = _get(client, entry_path)
    return {"manifest": manifest, "responses": responses}


def _record(number: int, kind: str, content: object, **extra: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
    return {
        "uuid": f"entry-{number}",
        "timestamp": f"2026-11-02T10:00:{number:02d}.000Z",
        "sessionId": SAMPLE_SESSION,
        "type": kind,
        "message": message,
        **extra,
    }


SAMPLE_RECORDS = [
    _record(0, "user", "Fix the login bug"),
    _record(
        1,
        "assistant",
        [
            {"type": "thinking", "thinking": "Consider auth first", "signature": "s"},
            {"type": "text", "text": "Plan:\n\n- read\n- fix"},
            {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "pytest"}},
        ],
    ),
    _record(
        2,
        "user",
        [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "1 passed"}],
    ),
    _record(
        3,
        "assistant",
        [
            {
                "type": "tool_use",
                "id": "toolu_2",
                "name": "Agent",
                "input": {"description": "Review it", "prompt": "Look", "subagent_type": "x"},
            }
        ],
    ),
    _record(
        4,
        "user",
        [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "Looks fine."}],
        toolUseResult={"agentId": "a0123456789abcdef", "agentType": "general-purpose"},
    ),
    _record(5, "assistant", [{"type": "text", "text": "Done."}]),
]


ANSWER_TITLE = "Investigate the long session transcript"
QUESTIONS = """This paragraph mentions Q1 and Q12 but is not either question.

```markdown
❓ **Q1** - **Example only**: Never highlight this code sample.
```

❓ **Q12** - **Deployment**: Choose a deployment.

a) Canary deployment
b) All at once
➡️ a: Safer rollout.

❓ **Q1** - **Owner**: Who should own this?

Keep this context visible while answering.
"""


def _text(number: int, kind: str, text: str, **message: object) -> dict[str, object]:
    """One record as the reader e2e suite writes it (`test_session_reading.record`)."""
    return {
        "uuid": f"entry-{number}",
        "sessionId": SAMPLE_SESSION,
        "timestamp": "2026-11-02T10:00:00.000Z",
        "type": kind,
        "message": {
            "role": kind,
            "content": [{"type": "text", "text": text}] if kind == "assistant" else text,
            "model": "test-model",
            **message,
        },
    }


def _blocks(number: int, blocks: list[dict[str, object]], **message: object) -> dict[str, object]:
    record = _text(number, "assistant", "", **message)
    record["message"]["content"] = blocks  # type: ignore[index]  # built just above
    return record


def _questions(latest: str = QUESTIONS) -> list[dict[str, object]]:
    """A prompt, a question set, and a long latest answer ending in ``latest``."""
    return [
        _text(0, "user", ANSWER_TITLE),
        _text(1, "assistant", QUESTIONS),
        _text(2, "assistant", "Earlier reasoning.\n\n" * 40 + latest),
    ]


def _shared_message(*, tool: bool = False) -> list[dict[str, object]]:
    """Several records of one API message (`message.id`), as Claude Code writes them."""
    shared = {"id": "msg_shared"}
    records = [
        _text(0, "user", ANSWER_TITLE),
        _blocks(1, [{"type": "thinking", "thinking": "Consider rollout."}], **shared),
        _blocks(
            2,
            [
                {"type": "text", "text": "❓ **Q21** - **Deploy**: Choose.\na) Canary\n"},
                {"type": "text", "text": "b) Direct\n➡️ a: Safe\n"},
            ],
            **shared,
        ),
        _blocks(3, [{"type": "text", "text": "❓ **Q22** - **Owner**: Who?"}], **shared),
    ]
    if tool:
        call = {"type": "tool_use", "id": "call-1", "name": "Bash", "input": {"command": "true"}}
        records.append(_blocks(4, [call], **shared))
    return records


LONG_QUESTION = (
    "❓ **Q50** - **Long question**: "
    + "Read the full reasoning carefully. " * 60
    + "\na) Canary\nb) All\n➡️ a: Safe"
)

ANSWER_TRANSCRIPTS: dict[str, list[dict[str, object]]] = {
    "questions": _questions(),
    "no_questions_latest": _questions("No questions in this answer."),
    "malformed_latest": _questions("❓ **Q99** wrong format"),
    "one_question": _questions("❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"),
    "long_question": _questions(LONG_QUESTION),
    "shared_message": _shared_message(),
    "shared_message_tool": _shared_message(tool=True),
    "content_blocks": [
        _text(0, "user", ANSWER_TITLE),
        _blocks(
            2,
            [
                {"type": "text", "text": "❓ **Q40** - **First**: First question?"},
                {"type": "text", "text": "a) First option\nb) Second option\n➡️ a: Safer choice"},
                {"type": "text", "text": "❓ **Q41** - **Second**: Second question?"},
                {"type": "text", "text": "A closing note with no questions."},
            ],
        ),
    ],
}


def answer_transcripts(home: Path) -> dict[str, Any]:
    """The transcript view of each answer-panel scenario, rendered by the server."""
    project = home / "projects" / "-work-work"
    project.mkdir(parents=True, exist_ok=True)
    views: dict[str, Any] = {}
    with _client({"work": [("claude", home)]}) as client:
        for index, (name, records) in enumerate(ANSWER_TRANSCRIPTS.items()):
            # One session per scenario: the server caches renders per transcript.
            session = f"{index:08d}-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            lines = [{**r, "sessionId": session} for r in records]
            (project / f"{session}.jsonl").write_text(
                "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines)
            )
            views[name] = _get(client, f"/api/repos/work/sessions/claude/{session}?meta=hidden")
    return views


def _receive(ws: Any, kind: str) -> dict[str, Any]:
    for _ in range(20):
        message: dict[str, Any] = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(f"no {kind} message")


def front_pages() -> dict[str, Any]:
    """`front_page_view` for the snapshots the TypeScript builders reproduce."""
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.system import PoolStatus, SystemStatus
    from jailbee.git_status import GitStatus
    from jailbee.host_target import SyncTarget
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus
    from jailbee.web.view import front_page_view
    from tests.web_fakes import START

    pr = SyncTarget("pr", "PR #7", "p", "pr")
    gib = 1024**3
    system = SystemStatus(
        memory=MemoryStatus(
            total=16 * gib, available=2 * gib, cache=0, swap_total=4 * gib, swap_free=4 * gib
        ),
        pools=(PoolStatus("default", DiskStatus(total=100 * gib, available=3 * gib)),),
        root=DiskStatus(total=200 * gib, available=150 * gib),
        load=LoadStatus(load1=5.0, cpus=8),
    )
    snapshots = {
        "none": snapshot_of(),
        "host_bar": replace(snapshot_of(), system=system),
        "empty_repo": snapshot_of(repo_group("work")),
        "stopped_and_running": snapshot_of(
            repo_group(
                "work",
                container("work-main", "work", state="Stopped"),
                container("work-next", "work"),
            )
        ),
        "git_counts": snapshot_of(
            repo_group(
                "work",
                replace(
                    container("work-host", "work"),
                    git_status=GitStatus("clean", "clean", "1", "ok", behind_count="123"),
                ),
                replace(
                    container("work-pr", "work"),
                    git_status=GitStatus(
                        "clean", "clean", "123", "ok", behind_count="2", sync_target=pr
                    ),
                ),
            )
        ),
    }
    m = timedelta(minutes=1)
    snapshots["agent_sessions"] = snapshot_of(
        repo_group(
            "work",
            container(
                "work-one",
                "work",
                agent_status=(
                    AgentSummary(
                        "claude",
                        "busy",
                        START - m,
                        None,
                        1,
                        sessions=(SessionMark("busy", START - m),),
                    ),
                ),
            ),
            # Listed out of urgency order: the card sorts them.
            container(
                "work-many",
                "work",
                agent_status=(
                    AgentSummary(
                        "claude",
                        "error:quota",
                        START - 3 * m,
                        None,
                        6,
                        sessions=(
                            SessionMark("idle", START - 90 * m),
                            SessionMark("busy", START - 2 * m),
                            SessionMark("idle", START - 4 * m),
                            SessionMark("waiting", START - 6 * m),
                            SessionMark("shell", START - 5 * m),
                            SessionMark("error:quota", START - 3 * m),
                        ),
                    ),
                ),
            ),
        )
    )
    # One session per prompt-cache state; the TTLs as a gather resolves them.
    from jailbee.dashboard.prompt_cache import annotate_cache_ttl

    cache_group = repo_group(
        "work",
        container(
            "work-cache",
            "work",
            agent_status=(
                AgentSummary(
                    "claude",
                    "waiting",
                    START - 4 * m,
                    None,
                    3,
                    sessions=(
                        SessionMark(
                            "waiting",
                            START - 4 * m,
                            session_id="cooling",
                            last_event_at=START - 4 * m - timedelta(seconds=12),
                            model="claude-opus-4-1-20250805",
                        ),
                        SessionMark(
                            "idle",
                            START - 40 * m,
                            session_id="cold",
                            last_event_at=START - 40 * m,
                            model="claude-sonnet-4-5-20250929",
                        ),
                        SessionMark(
                            "busy",
                            START - m,
                            session_id="warm",
                            last_event_at=START - m,
                            model="gpt-5",
                        ),
                    ),
                ),
            ),
        ),
    )
    annotate_cache_ttl([cache_group], ())
    snapshots["cache_sessions"] = snapshot_of(cache_group)
    # One container per exception kind beside one at its baseline.
    snapshots["exceptions"] = snapshot_of(
        repo_group(
            "work",
            container("work-base", "work", configured_mounts=("docs", "ssh")),
            container("work-loose", "work", network="loose", loose_until=START + 42 * m),
            container("work-open", "work", network="loose"),
            container(
                "work-mounts",
                "work",
                configured_mounts=("docs", "ssh", "npm", "kube", "gh"),
                optional_mounts=("docs", "npm", "kube", "gh", "legacy"),
                mount_until={
                    "docs": START + 42 * m,
                    "npm": START + 5 * m,
                    "kube": START + 120 * m,
                    "gh": START + 300 * m,
                },
            ),
            container(
                "work-egress",
                "work",
                egress_extra=("pypi.org", "registry.npmjs.org"),
            ),
        )
    )
    scope = RemoteRepoScope(frozenset())
    # Through a source, which adds each card's resource history as the real one does.
    sourced = {
        name: FakeSnapshotSource(lambda: None, _latest=snapshot).latest()
        for name, snapshot in snapshots.items()
    }
    return {
        name: front_page_view(snapshot, scope, START).model_dump(mode="json")
        for name, snapshot in sourced.items()
        if snapshot is not None
    }


def protocol(home: Path) -> dict[str, Any]:
    """One sample of each message the TypeScript builders imitate."""
    project = home / "projects" / "-work-alpha"
    project.mkdir(parents=True, exist_ok=True)
    (project / f"{SAMPLE_SESSION}.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in SAMPLE_RECORDS)
    )
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow
    from tests.web_fakes import START

    initial = replace(
        snapshot_of(repo_group("alpha", container("alpha-one"))),
        quota=[
            AccountQuota(
                "claude",
                "alex@example.com#12345678",
                None,
                ("alpha",),
                ("alpha-one",),
                START,
                (QuotaWindow("five_hour", 42, START + timedelta(hours=1)),),
            )
        ],
    )
    full = RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"))
    with _client({"alpha": [("claude", home)]}, initial=initial, action_policy=full) as client:
        transcript = _get(client, f"/api/repos/alpha/sessions/claude/{SAMPLE_SESSION}?meta=hidden")
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
            hello = _receive(ws, "hello")
            front_page = _receive(ws, "front_page")
            source = client.factory.only  # type: ignore[attr-defined]
            source.entries[7] = ActionEntry(
                7,
                ["restart", "alpha-one"],
                "/repos/alpha",
                "alpha-one",
                "Phone",
                "web",
                "/repos/alpha",
                "alpha",
                state="running",
            )
            source.on_update()
            ws.send_json({"v": PROTOCOL_VERSION, "type": "get_action_state"})
            state = _receive(ws, "action_state")
    # The menus of the default `remote.web` policy, whatever it allows.
    with _client({}, initial=initial) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        _receive(ws, "hello")
        ws.send_json({"v": PROTOCOL_VERSION, "type": "get_action_menus"})
        menus = _receive(ws, "action_menus")
    orchestration = _orchestration_editor()
    # Menu item ids are random per connection; the label names an item stably.
    groups = [
        menus.get("containers"),
        menus.get("repositories"),
        menus.get("own_repositories"),
        menus.get("sessions"),
        menus.get("own_sessions"),
        {"": menus.get("global_actions")},
    ]
    for items in (items for group in groups for items in (group or {}).values()):
        for item in flat_items(items or []):
            item["id"] = item["label"]
    return {
        "hello": hello,
        "front_page": front_page,
        "front_pages": front_pages(),
        "answers": answer_transcripts(home),
        "action_menus": menus,
        "action_state": state,
        "orchestration_editor": orchestration,
        "transcript": transcript,
    }


def _orchestration_editor() -> dict[str, Any]:
    """The grant editor of an orchestrator with a child and an adoptable container."""
    from jailbee.orchestration.view import ChildView, GrantView

    group = repo_group(
        "alpha",
        container(
            "alpha-orch",
            grant=GrantView(
                4,
                ("import",),
                ("aws",),
                False,
                ("api.example",),
                publish_issues=("comment",),
                publish_projects=(("acme/3", ("set",)),),
            ),
        ),
        container("alpha-kid", child=ChildView("alpha-orch", "working", (), False, ())),
        container("alpha-free"),
    )
    group.optional_mounts = ("aws", "gcp")
    group.orchestration_profiles = ("worker",)
    policy = RemoteWebConfig(
        commands=RemoteCommandPolicy(mode="full"), orchestration="ssh", network=True, mounts=True
    )
    with (
        _client({}, initial=snapshot_of(group), action_policy=policy) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        _receive(ws, "hello")
        ws.send_json(
            {
                "v": PROTOCOL_VERSION,
                "type": "get_action_view",
                "request_id": "orchestration",
                "view": "orchestration",
                "name": "alpha-orch",
            }
        )
        return _receive(ws, "action_view")


def push_samples() -> dict[str, Any]:
    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.push_delivery import notification_payload
    from tests.web_fakes import START

    created = START + timedelta(microseconds=123456)
    cooling = UserNotification(
        "cache_cooling:s",
        "cache_cooling",
        "alpha-one",
        "s",
        "Cooling",
        None,
        created,
        stale_after=created + timedelta(minutes=5),
    )
    question = UserNotification(
        "questions:s",
        "questions",
        "alpha-one",
        "s",
        "Needs input",
        None,
        created,
    )
    return {"cooling": notification_payload(cooling), "question": notification_payload(question)}


FILES: dict[str, Callable[[Path], Any]] = {
    "claude-corpus.json": lambda _home: corpus(),
    "protocol-samples.json": protocol,
    "push-samples.json": lambda _home: push_samples(),
}


def render(name: str, home: Path) -> str:
    """One file's content, exactly as committed; ``home`` is a scratch directory."""
    return json.dumps(FILES[name](home), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        with TemporaryDirectory() as tmp:
            (OUT / name).write_text(render(name, Path(tmp)))
        print(f"wrote {OUT / name}")


if __name__ == "__main__":
    main()
