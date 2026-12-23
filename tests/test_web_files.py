"""Container files through the authenticated HTTP and configuration seams."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from jailbee.config.models_remote import RemoteWebConfig, RemoteWebFilesConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.artifact_cli import artifact_command, publish_artifact
from tests.web_fakes import FakeClock, FakeSourceFactory, container, repo_group, snapshot_of


class FileIncus:
    metadata = b"ok\x00/home/dev/repo/spec.md\x00file\x005\x001700000000\x00"
    content = b"hello"

    def exec_capped_bytes(self, name, cmd, *, uid, gid, init_groups, max_bytes, timeout):
        assert name == "alpha-c"
        assert (uid, gid, init_groups) == (1000, 1000, True)
        assert timeout == 10
        assert cmd[:2] == ["python3", "-I"]
        if cmd[3].endswith("# artifact"):
            if cmd[5] == "check":
                return b"ok\x00"
            return (b"ok\x00" + self.content)[:max_bytes]
        return self.metadata if cmd[3].endswith("# metadata") else self.content[:max_bytes]


@pytest.fixture
def files_client(tmp_path, monkeypatch, make_cfg):
    from jailbee.web import files

    cfg = make_cfg(tmp_path)
    cfg = cfg.model_copy(
        update={"container_user": cfg.container_user.model_copy(update={"uid": 1000, "gid": 1000})}
    )
    monkeypatch.setattr(files, "load_repo_config", lambda path: cfg)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    fake = FileIncus()
    source = FakeSourceFactory(
        initial=snapshot_of(repo_group("alpha", container("alpha-c", repo_dir="/home/dev/repo")))
    )
    deps = WebDeps(
        snapshot_source=source,
        engine=get_engine(),
        pin=PinHolder(),
        clock=FakeClock(),
        auth_enabled=False,
        incus_factory=lambda: fake,
    )
    app = create_app(deps)
    with TestClient(app, base_url="http://localhost") as client:
        yield client, fake, app.state.web, source
    deps.engine.dispose()


def test_session_links_use_attributed_container_for_rest_and_live(files_client, tmp_path):
    import json

    from jailbee.agent_status import AgentSummary
    from jailbee.web.protocol import PROTOCOL_VERSION

    client, _, ctx, source = files_client
    sid = "33333333-3333-4333-8333-333333333333"
    home = tmp_path / "claude"
    project = home / "projects" / "-home-dev-repo"
    project.mkdir(parents=True)
    transcript = project / f"{sid}.jsonl"

    def record(n):
        return (
            json.dumps(
                {
                    "uuid": str(n),
                    "sessionId": sid,
                    "type": "assistant",
                    "cwd": "/home/dev/repo/nested/docs",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "text", "text": "[spec](spec.md) [change](commit:main)"}
                        ],
                    },
                }
            )
            + "\n"
        )

    transcript.write_text(record(1))
    from jailbee.web.repo_sessions import RepoSessions

    ctx.repo_sessions = RepoSessions(lambda prefix: [("claude", home)])
    source.push(
        snapshot_of(
            repo_group(
                "alpha",
                container(
                    "alpha-c",
                    repo_dir="/home/dev/repo",
                    agent_status=[
                        AgentSummary("claude", "busy", None, None, 1, session_ids=(sid,))
                    ],
                ),
            )
        )
    )
    artifact_url = "/api/containers/alpha-c/files/artifact"
    artifact_params = {
        "path": "/home/dev/repo/a.html",
        "prefix": "alpha",
        "agent": "claude",
        "session_id": sid,
    }
    issued = client.post(f"{artifact_url}/frame", json={**artifact_params, "scripts": True})
    assert issued.status_code == 200
    # The session still exists, but now belongs to a different container in the same repo.
    source.push(
        snapshot_of(
            repo_group(
                "alpha",
                container("alpha-c", repo_dir="/home/dev/repo"),
                container(
                    "alpha-other",
                    repo_dir="/home/dev/repo",
                    agent_status=[
                        AgentSummary("claude", "busy", None, None, 1, session_ids=(sid,))
                    ],
                ),
            )
        )
    )
    refused = client.post(f"{artifact_url}/frame", json={**artifact_params, "scripts": True})
    assert refused.status_code == 404
    assert client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"}).status_code == 404
    source.push(
        snapshot_of(
            repo_group(
                "alpha",
                container(
                    "alpha-c",
                    repo_dir="/home/dev/repo",
                    agent_status=[
                        AgentSummary("claude", "busy", None, None, 1, session_ids=(sid,))
                    ],
                ),
            )
        )
    )
    assert (
        client.post(
            f"{artifact_url}/frame",
            json={**artifact_params, "scripts": True, "session_id": "missing"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{artifact_url}/frame", json={**artifact_params, "scripts": True, "prefix": "other"}
        ).status_code
        == 404
    )
    response = client.get(f"/api/repos/alpha/sessions/claude/{sid}")
    assert response.status_code == 200
    html = response.json()["entries"][0]["html"]
    assert 'data-container-file="/home/dev/repo/nested/docs/spec.md"' in html
    assert "commits/main?directory=%2Fhome%2Fdev%2Frepo%2Fnested%2Fdocs" in html
    transcript.write_text(record(1) + record(2))
    with client.websocket_connect(
        "ws://localhost/api/ws", headers={"Origin": "http://localhost"}
    ) as ws:
        ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
        ws.receive_json()
        ws.send_json(
            {
                "type": "subscribe",
                "v": PROTOCOL_VERSION,
                "key": {"prefix": "alpha", "agent": "claude", "session_id": sid},
                "offset": response.json()["offset"],
            }
        )
        while True:
            message = ws.receive_json()
            if message["type"] == "append" and message["entries"]:
                html = message["entries"][0]["html"]
                assert 'data-container-file="/home/dev/repo/nested/docs/spec.md"' in html
                assert "commits/main?directory=%2Fhome%2Fdev%2Frepo%2Fnested%2Fdocs" in html
                break


def test_preview_frame_is_single_use_and_scripts_are_explicit(files_client):
    client, fake, _, _ = files_client
    fake.content = b"<h1>Preview</h1>"
    url = "/api/containers/alpha-c/files/artifact/frame"
    for enabled in (True, False):
        issued = client.post(url, json={"path": "/demo.html", "scripts": enabled})
        assert issued.status_code == 200
        frame_url = issued.json()["url"]
        assert client.get(frame_url, headers={"Sec-Fetch-Dest": "document"}).status_code == 404
        headers = {"Sec-Fetch-Dest": "iframe"}
        frame = client.get(frame_url, headers=headers)
        assert frame.status_code == 200
        assert frame.text == "<h1>Preview</h1>"
        policy = frame.headers["content-security-policy"]
        assert "connect-src 'none'" in policy
        assert "default-src 'none'" in policy
        assert ("sandbox allow-scripts" in policy) is enabled
        assert ("script-src 'none'" in policy) is not enabled
        assert client.get(frame_url, headers=headers).status_code == 404


def test_plain_http_frame_has_a_sandbox_and_receipt_only_after_delivery(files_client):
    client, fake, _, _ = files_client
    fake.content = b"<h1>Preview</h1>"
    issued = issue_preview(client, "/demo.html")
    assert issued.status_code == 200
    url = issued.json()["url"]
    receipt = url.replace("/api/artifact-frame/", "/api/artifact-receipt/")
    assert client.post(receipt).json() == {"delivered": False}
    frame = client.get(url)  # Plain HTTP LAN browsers do not send Fetch Metadata.
    assert frame.status_code == 200
    assert frame.text == "<h1>Preview</h1>"
    policy = frame.headers["content-security-policy"].split("; ")
    assert "sandbox allow-scripts" in policy
    assert "connect-src 'none'" in policy
    assert client.post(receipt).json() == {"delivered": True}
    assert client.post(receipt).json() == {"delivered": False}


def test_frame_store_receipts_are_bounded_and_validate_binding():
    from jailbee.web.artifact_frames import ArtifactFrames, Frame, SourceAccess

    store = ArtifactFrames()

    def frame(token, scripts=False, expires=100):
        return Frame(
            "html",
            token,
            scripts,
            expires,
            "name",
            None,
            None,
            None,
            "",
            "",
            SourceAccess("", (), 0, 0),
        )

    store.record_delivery("other", frame("b"))
    for n in range(65):
        store.record_delivery(str(n), frame("a"))
    assert not store.take_receipt("60", "a", False, 1)
    assert not store.take_receipt("61", "b", False, 1)
    assert not store.take_receipt("61", "a", True, 1)
    assert store.take_receipt("61", "a", False, 1)
    assert store.take_receipt("other", "b", False, 1)
    store.record_delivery("expired", frame("c", expires=5))
    assert not store.take_receipt("expired", "c", False, 5)


def test_frame_store_global_pending_limit():
    from jailbee.web.artifact_frames import ArtifactFrames, Frame, SourceAccess

    store = ArtifactFrames()
    for n in range(16):
        frame = Frame(
            "html", str(n), False, 100, "name", None, None, None, "", "", SourceAccess("", (), 0, 0)
        )
        assert store.issue(frame, lambda: 1) is not None
    assert store.issue(frame, lambda: 1) is None
    assert store.issue(frame, lambda: 100) is not None


def test_frame_store_rejects_wrong_mode_and_expired_frames():
    from jailbee.web.artifact_frames import ArtifactFrames, Frame, SourceAccess

    store = ArtifactFrames()
    frame = Frame(
        "html", "a", False, 10, "name", None, None, None, "", "", SourceAccess("", (), 0, 0)
    )
    key = store.issue(frame, lambda: 1)
    assert key is not None
    assert store.consume(key, True, lambda: 1) is None
    key = store.issue(frame, lambda: 1)
    assert key is not None
    assert store.consume(key, False, lambda: 10) is None
    key = store.issue(frame, lambda: 1)
    assert key is not None
    assert store.consume(key, False, lambda: 9) == frame


def test_plain_http_static_frame_is_sandboxed(files_client):
    client, fake, _, _ = files_client
    fake.content = b"<h1>Preview</h1>"
    issued = issue_preview(client, "/demo.html", scripts=False)
    frame = client.get(issued.json()["url"])
    assert frame.status_code == 200
    policy = frame.headers["content-security-policy"].split("; ")
    assert "sandbox" in policy
    assert "script-src 'none'" in policy
    assert "connect-src 'none'" in policy


def test_preview_pending_tickets_are_bounded_per_token(files_client):
    from dataclasses import replace

    client, _, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    token_a, token_b = (ctx.sessions.create(label) for label in ("A", "B"))
    url = "/api/containers/alpha-c/files/artifact/frame"

    def issue(token):
        return client.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"path": "/demo.html", "scripts": False},
        )

    tickets = [issue(token_a) for _ in range(4)]
    assert all(ticket.status_code == 200 for ticket in tickets)
    assert issue(token_a).json() == {"detail": {"code": "preview_busy"}}
    assert issue(token_b).status_code == 200
    assert (
        client.get(tickets[0].json()["url"], headers={"Sec-Fetch-Dest": "iframe"}).status_code
        == 200
    )
    assert issue(token_a).status_code == 200


def test_preview_reports_home_relative_entry_path(files_client):
    client, _, _, _ = files_client
    response = issue_preview(client, "~/demo.html")
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "preview_absolute_path_required"}}


def test_preview_reports_missing_and_stopped_container(files_client):
    client, fake, _, source = files_client
    fake.exec_capped_bytes = lambda *args, **kwargs: b"not_found\0"
    url = "/api/containers/alpha-c/files/artifact/frame"
    body = {"path": "/missing.html", "scripts": True}
    response = client.post(url, json=body)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"
    source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
    response = client.post(url, json=body)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "container_stopped"


@pytest.mark.parametrize("change", ["stopped", "removed", "repo_changed", "disabled"])
def test_issued_preview_rechecks_current_container_policy(files_client, change):
    from dataclasses import replace

    client, _, ctx, source = files_client
    issued = client.post(
        "/api/containers/alpha-c/files/artifact/frame",
        json={"path": "/demo.html", "scripts": True},
    )
    assert issued.status_code == 200
    if change == "disabled":
        ctx.deps = replace(ctx.deps, files=ctx.deps.files.model_copy(update={"enabled": False}))
    elif change == "removed":
        source.push(snapshot_of(repo_group("alpha")))
    elif change == "stopped":
        source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
    else:
        group = repo_group("other", container("alpha-c"))
        group.repo_root = "/repos/alpha"
        source.push(snapshot_of(group))
    response = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert response.status_code == 404


@pytest.mark.parametrize("revocation", ["logout", "lock"])
def test_issued_preview_refuses_revoked_or_locked_session(files_client, revocation):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    fake.content = b"<p>Preview</p>"
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    token = ctx.sessions.create("preview test")
    headers = {"Authorization": f"Bearer {token}"}
    issued = client.post(
        "/api/containers/alpha-c/files/artifact/frame",
        headers=headers,
        json={"path": "/demo.html", "scripts": True},
    )
    assert issued.status_code == 200
    if revocation == "logout":
        assert client.post("/api/logout", headers=headers).status_code == 200
    else:
        ctx.session_lock.configure(token, "2468")
        ctx.session_lock.lock_now(token)
    response = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert response.status_code == 404


def preview_paths(fake, reads):
    import subprocess
    import sys

    def execute(name, cmd, **kwargs):
        if cmd[5] not in {"check", "revision"}:
            reads.append(cmd[4])
        assert (kwargs["uid"], kwargs["gid"], kwargs["init_groups"]) == (1000, 1000, True)
        return subprocess.run(
            [sys.executable, "-I", *cmd[2:]], capture_output=True, check=True
        ).stdout[: kwargs["max_bytes"]]

    fake.exec_capped_bytes = execute


def issue_preview(client, path, *, scripts=True):
    return client.post(
        "/api/containers/alpha-c/files/artifact/frame",
        json={"path": str(path), "scripts": scripts},
    )


@pytest.mark.parametrize("change", ["entry_not_regular", "asset_unreadable"])
def test_issued_live_preview_requires_current_source_access(files_client, tmp_path, change):
    client, fake, _, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    image = tmp_path / "icon.svg"
    entry.write_text('<img src="icon.svg">')
    image.write_text("<svg/>")
    issued = issue_preview(client, entry)
    assert issued.status_code == 200
    assert "revision" not in issued.json()

    if change == "entry_not_regular":
        entry.unlink()
        entry.mkdir()
        expected = "unsupported_type"
    else:
        image.chmod(0)
        expected = "permission_denied"
    response = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert response.status_code != 200
    assert response.json()["detail"]["code"] == expected


def test_artifact_update_keeps_preview_on_previous_complete_bundle(files_client, tmp_path):
    from urllib.parse import parse_qs, urlsplit
    from xml.etree import ElementTree

    from jailbee.web.file_links import LinkBase
    from jailbee.web.markdown_render import render_markdown

    client, fake, _, _ = files_client
    preview_paths(fake, [])
    document = tmp_path / "demo page.html"
    image = tmp_path / "icon.svg"
    document.write_text('<p>Before</p><img src="icon.svg">')
    image.write_bytes(b"<svg>old</svg>")
    published = publish_artifact(document)
    assert published.returncode == 0, published.stderr
    rendered = render_markdown(
        published.stdout.strip(),
        link_base=LinkBase(str(tmp_path), "/containers/alpha-c", "alpha-c"),
    )
    anchor = ElementTree.fromstring(rendered).find(".//a")
    assert anchor is not None
    query = parse_qs(urlsplit(anchor.attrib["href"]).fragment.partition("?")[2])
    assert query == {"file": [str(document)], "mode": ["preview"]}

    def open_current(*, scripts=True):
        response = issue_preview(client, query["file"][0], scripts=scripts)
        assert response.status_code == 200, response.text
        return response.json()

    def load(issued):
        frame = client.get(issued["url"], headers={"Sec-Fetch-Dest": "iframe"})
        assert frame.status_code == 200
        return frame.text

    first = open_current()
    before = load(first)
    assert "Before" in before and "PHN2Zz5vbGQ8L3N2Zz4=" in before
    document.write_text('<p>After</p><img src="icon.svg"><script src="demo.js"></script>')
    assert load(open_current()) == before
    image.write_bytes(b"<svg>new</svg>")
    delayed = open_current()
    assert delayed["revision"] == first["revision"]
    failed = publish_artifact(document)
    assert failed.returncode == 1 and "not found" in failed.stderr
    assert load(open_current()) == before

    (tmp_path / "demo.js").write_bytes(b"demo()")
    replacement = publish_artifact(document)
    assert replacement.returncode == 0, replacement.stderr
    assert replacement.stdout == published.stdout
    updated = open_current()
    after = load(updated)
    assert "After" in after and "PHN2Zz5uZXc8L3N2Zz4=" in after
    assert "data:text/javascript;charset=utf-8;base64,ZGVtbygp" in after
    assert load(delayed) == before
    assert updated["revision"] != first["revision"]
    static = open_current(scripts=False)
    assert static["revision"] == updated["revision"]
    static_html = load(static)
    assert "PHN2Zz5uZXc8L3N2Zz4=" in static_html
    assert '<script src="demo.js">' in static_html
    assert "data:text/javascript" not in static_html

    assert publish_artifact(document).returncode == 0
    replay = open_current()
    assert replay["revision"] == updated["revision"]
    assert load(replay) == after


def test_published_revision_check_is_scoped_and_does_not_issue_a_frame(files_client, tmp_path):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    image = tmp_path / "icon.svg"
    entry.write_text('<img src="icon.svg">')
    image.write_text("<svg/>")
    assert publish_artifact(entry).returncode == 0
    issued = issue_preview(client, entry).json()
    assert client.get(issued["url"], headers={"Sec-Fetch-Dest": "iframe"}).status_code == 200
    request = {"path": str(entry), "scripts": True, **issued["watch"]}
    endpoint = "/api/containers/alpha-c/files/artifact/revision"

    def check(**overrides):
        return client.post(endpoint, json={**request, **overrides})

    for _ in range(17):  # More than the one-use delivery queue could hold.
        checked = check()
        assert checked.status_code == 200, checked.text
        assert checked.json() == {"revision": issued["revision"]}
    assert issue_preview(client, entry).status_code == 200
    assert check(proof="f" * 64).status_code == 404
    assert check(dependencies=[]).status_code == 404
    assert check(scripts=False).status_code == 404
    assert check(revision="f" * 64).status_code == 404
    assert check(path=str(tmp_path / "other.html")).status_code == 404
    duplicate = client.post(
        f"{endpoint.removesuffix('revision')}frame",
        json={"path": str(entry), "scripts": True, "known_revision": issued["revision"]},
    )
    assert duplicate.json() == {"revision": issued["revision"]}

    image.chmod(0)
    assert check().status_code == 403
    assert check().json() == {"detail": {"code": "dependency_permission_denied"}}
    image.unlink()
    assert check().status_code == 404
    assert check().json() == {"detail": {"code": "dependency_not_found"}}
    entry.write_text("<p>New revision does not need the old image</p>")
    assert publish_artifact(entry).returncode == 0
    assert check().json()["revision"] != issued["revision"]
    entry.unlink()
    assert check().json() == {"detail": {"code": "not_found"}}

    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(enabled=False))
    assert check().json() == {"detail": {"code": "feature_disabled"}}


def test_following_preview_refuses_unpublished_live_files(files_client, tmp_path):
    from jailbee.artifact_storage import revision_name

    client, fake, _, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    entry.write_text("<p>Published</p>")
    assert publish_artifact(entry).returncode == 0
    issued = issue_preview(client, entry)
    assert issued.status_code == 200
    (tmp_path / revision_name(entry.name)).unlink()
    entry.write_text("<p>Live only</p>")
    assert issue_preview(client, entry).status_code == 200  # A fresh open can use live files.

    replacement = client.post(
        "/api/containers/alpha-c/files/artifact/frame",
        json={"path": str(entry), "scripts": True, "known_revision": issued.json()["revision"]},
    )
    assert replacement.status_code == 404
    assert replacement.json() == {"detail": {"code": "not_found"}}


def test_automatic_preview_replacement_does_not_extend_login(files_client, tmp_path):
    from dataclasses import replace
    from datetime import timedelta

    from jailbee.web.auth import SESSION_TTL

    client, fake, ctx, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    entry.write_text("<p>First</p>")
    assert publish_artifact(entry).returncode == 0
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    clock = ctx.deps.clock
    headers = {"Authorization": f"Bearer {ctx.sessions.create('reader')}"}
    endpoint = "/api/containers/alpha-c/files/artifact"
    body = {"path": str(entry), "scripts": False}
    first = client.post(f"{endpoint}/frame", json=body, headers=headers)
    assert first.status_code == 200
    assert client.get(first.json()["url"]).status_code == 200

    clock.advance(SESSION_TTL - timedelta(seconds=1))
    entry.write_text("<p>Second</p>")
    assert publish_artifact(entry).returncode == 0
    poll = client.post(
        f"{endpoint}/revision", json={**body, **first.json()["watch"]}, headers=headers
    )
    assert poll.status_code == 200
    second = client.post(
        f"{endpoint}/frame",
        json={**body, "known_revision": first.json()["revision"]},
        headers=headers,
    )
    assert second.status_code == 200
    url = second.json()["url"]
    delivered = client.get(url)
    assert delivered.status_code == 200
    assert delivered.text == "<p>Second</p>"
    receipt = url.replace("/api/artifact-frame/", "/api/artifact-receipt/")
    assert client.post(receipt, headers=headers).json() == {"delivered": True}

    clock.advance(timedelta(seconds=2))
    assert client.post(f"{endpoint}/frame", json=body, headers=headers).status_code == 401


def test_revision_proof_is_bound_to_the_issuing_login(files_client, tmp_path):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    entry.write_text("<p>Preview</p>")
    assert publish_artifact(entry).returncode == 0
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    headers_a, headers_b = (
        {"Authorization": f"Bearer {ctx.sessions.create(label)}"} for label in ("A", "B")
    )
    endpoint = "/api/containers/alpha-c/files/artifact"
    body = {"path": str(entry), "scripts": False}
    issued = client.post(f"{endpoint}/frame", json=body, headers=headers_a)
    assert issued.status_code == 200
    watch = {**body, **issued.json()["watch"]}
    assert client.post(f"{endpoint}/revision", json=watch, headers=headers_a).status_code == 200
    replay = client.post(f"{endpoint}/revision", json=watch, headers=headers_b)
    assert replay.status_code == 404
    assert replay.json() == {"detail": {"code": "not_found"}}


def test_preview_checks_deadline_between_html_chunks(files_client, monkeypatch):
    from types import SimpleNamespace

    from jailbee.web.routes import file_routes

    client, fake, _, _ = files_client
    fake.content = b"<p>Preview</p>" * 10_000 + b'<img src="late.svg">'
    read_entry = fake.exec_capped_bytes

    def no_late_asset(*args, **kwargs):
        assert args[1][4] == "/demo.html", "the compiler should time out before the late asset"
        return read_entry(*args, **kwargs)

    fake.exec_capped_bytes = no_late_asset
    times = iter((0, 0, 11))  # Start, first chunk, then deadline expires.
    monkeypatch.setattr(file_routes, "time", SimpleNamespace(monotonic=lambda: next(times, 11)))
    response = issue_preview(client, "/demo.html")
    assert response.status_code == 504
    assert response.json() == {"detail": {"code": "preview_timeout"}}


def test_artifact_preview_does_not_advance_until_atomic_replace(files_client, tmp_path):
    import selectors
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    client, fake, _, _ = files_client
    preview_paths(fake, [])
    document = tmp_path / "demo.html"
    image = tmp_path / "icon.svg"
    image.write_text("<svg>old</svg>")
    document.write_text('<p>First</p><img src="icon.svg">')
    assert publish_artifact(document).returncode == 0
    initial_files = set(tmp_path.iterdir())
    before = '<p>First</p><img src="data:image/svg+xml;base64,PHN2Zz5vbGQ8L3N2Zz4=">'
    after = '<p>Second</p><img src="data:image/svg+xml;base64,PHN2Zz5uZXc8L3N2Zz4=">'
    document.write_text('<p>Second</p><img src="icon.svg">')
    image.write_text("<svg>new</svg>")
    # Pause the real CLI at the public filesystem commit boundary, then kill it.
    args, env = artifact_command(
        document,
        before_main=(
            "import os, sys\n"
            "def before_replace(event, args):\n"
            "    if event == 'os.rename':\n"
            "        print('staged', flush=True)\n"
            "        sys.stdin.buffer.read(1)\n"
            "sys.addaudithook(before_replace)"
        ),
    )

    def load():
        issued = issue_preview(client, document)
        assert issued.status_code == 200
        response = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
        assert response.status_code == 200
        return response.text

    with subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(writer.stdout, selectors.EVENT_READ)
                assert selector.select(10), "CLI did not reach atomic replace"
                assert writer.stdout.readline() == b"staged\n"
            with ThreadPoolExecutor(max_workers=2) as pool:
                readers = [pool.submit(load) for _ in range(2)]
                assert [reader.result(timeout=10) for reader in readers] == [before] * 2
        finally:
            writer.kill()
            writer.wait(timeout=10)
    assert load() == before
    assert publish_artifact(document).returncode == 0
    assert load() == after
    assert set(tmp_path.iterdir()) == initial_files


def test_artifact_update_refuses_symlink_and_preserves_last_good(files_client, tmp_path):
    client, fake, _, _ = files_client
    preview_paths(fake, [])
    document = tmp_path / "demo.html"
    document.write_text("<p>Ready</p>")
    assert publish_artifact(document).returncode == 0
    document.write_text('<img src="icon.svg">')
    target = tmp_path / "real.svg"
    target.write_text("<svg/>")
    (tmp_path / "icon.svg").symlink_to(target.name)
    refused = publish_artifact(document)
    assert refused.returncode == 1 and "invalid path" in refused.stderr
    issued = issue_preview(client, document)
    assert issued.status_code == 200
    frame = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert frame.text == "<p>Ready</p>"


@pytest.mark.parametrize("when", ["before_issue", "before_delivery"])
@pytest.mark.parametrize("asset", ["demo.js", "icon.svg"])
def test_published_preview_checks_original_dependency_access(files_client, tmp_path, when, asset):
    client, fake, _, _ = files_client
    preview_paths(fake, [])
    document = tmp_path / "demo.html"
    document.write_text('<link rel="stylesheet" href="theme.css"><script src="demo.js"></script>')
    (tmp_path / "theme.css").write_text('body { background: url("icon.svg"); }')
    (tmp_path / "icon.svg").write_text("<svg/>")
    (tmp_path / "demo.js").write_text("demo()")
    assert publish_artifact(document).returncode == 0

    def issue():
        return [issue_preview(client, document, scripts=mode) for mode in (False, True)]

    if when == "before_delivery":
        frames = issue()
        assert [response.status_code for response in frames] == [200, 200]
    path = tmp_path / asset
    expected = 403 if asset == "demo.js" else 404
    if asset == "demo.js":
        path.chmod(0)
    else:
        path.unlink()
    if when == "before_issue":
        static, scripts = issue()
    else:
        static, scripts = (
            client.get(response.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
            for response in frames
        )
    assert static.status_code == (200 if asset == "demo.js" else expected)
    assert scripts.status_code == expected


def test_oversized_default_publication_keeps_last_good(files_client, tmp_path):
    client, fake, _, _ = files_client
    preview_paths(fake, [])
    entry = tmp_path / "demo.html"
    entry.write_text("<p>Last good preview</p>")
    assert publish_artifact(entry).returncode == 0
    before = issue_preview(client, entry).json()
    entry.write_text('<img src="image.svg">')
    # The source fits 2 MiB, but its embedded representation does not.
    (tmp_path / "image.svg").write_bytes(b"x" * (1600 * 1024))
    failed = publish_artifact(entry)
    assert failed.returncode == 1, failed.stdout
    after = issue_preview(client, entry)
    assert after.status_code == 200
    assert after.json()["revision"] == before["revision"]
    frame = client.get(after.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert frame.text == "<p>Last good preview</p>"


@pytest.mark.parametrize("published", [False, True])
def test_preview_respects_configured_view_size(files_client, tmp_path, published):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    preview_paths(fake, [])
    document = tmp_path / "demo.html"
    document.write_text('<img src="first.svg"><img src="second.svg">')
    for name in ("first.svg", "second.svg"):
        (tmp_path / name).write_bytes(b"x" * (512 * 1024))
    if published:
        assert publish_artifact(document).returncode == 0
    assert issue_preview(client, document).status_code == 200
    ctx.deps = replace(ctx.deps, files=ctx.deps.files.model_copy(update={"max_view_mib": 1}))
    refused = issue_preview(client, document)
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "too_large"


def test_preview_embeds_only_referenced_local_image(files_client, tmp_path):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text('<img src="images/icon.svg" alt="Icon">')
    image = tmp_path / "images" / "icon.svg"
    image.parent.mkdir()
    image.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    (tmp_path / "unrelated.svg").write_text("unrelated")
    issued = issue_preview(client, document)
    assert issued.status_code == 200
    frame = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert frame.status_code == 200
    assert 'src="data:image/svg+xml;base64,' in frame.text
    assert 'alt="Icon"' in frame.text
    assert reads == [str(document), str(image)]


@pytest.mark.parametrize("published", [False, True])
def test_preview_loads_stylesheet_references_relative_to_css(files_client, tmp_path, published):
    import base64
    import re

    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text('<link rel="stylesheet" href="styles/theme.css" media="screen">')
    style = tmp_path / "styles" / "theme.css"
    icon = style.parent / "media" / "icon.svg"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"<svg/>")
    font = tmp_path / "local font.woff2"
    font.write_bytes(b"font")
    style.write_text(
        '/* url(missing.svg) */ .a { content: "url(unrelated.svg)"; '
        "background-image: url(media/icon.svg); } "
        '@font-face { font-family: MyFont; src: url("../local%20font.woff2") format("woff2"); }'
    )
    if published:
        assert publish_artifact(document).returncode == 0
    issued = issue_preview(client, document)
    assert issued.status_code == 200
    frame = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
    assert frame.status_code == 200
    url = re.search(r'data:text/css[^,]*,([^"\s]+)', frame.text)
    assert url is not None
    css = base64.b64decode(url[1]).decode()
    assert 'url("data:image/svg+xml;base64,PHN2Zy8+")' in css
    assert 'url("data:font/woff2;base64,Zm9udA==")' in css
    assert 'content: "url(unrelated.svg)"' in css
    assert 'media="screen"' in frame.text
    assert reads == (
        [str(document)] if published else [str(document), str(style), str(icon), str(font)]
    )


def test_preview_preserves_deferred_classic_script_and_skips_reads_if_disabled(
    files_client, tmp_path
):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text('<script src="demo.js" defer></script><p>Ready</p>')
    script = tmp_path / "demo.js"
    script.write_bytes(b'console.log("Hello");')

    for enabled in (True, False):
        reads.clear()
        issued = issue_preview(client, document, scripts=enabled)
        assert issued.status_code == 200
        frame = client.get(issued.json()["url"], headers={"Sec-Fetch-Dest": "iframe"})
        assert frame.status_code == 200
        assert "<p>Ready</p>" in frame.text
        if enabled:
            assert 'base64,Y29uc29sZS5sb2coIkhlbGxvIik7" defer' in frame.text
            assert reads == [str(document), str(script)]
        else:
            assert "data:" not in frame.text
            assert reads == [str(document)]


@pytest.mark.parametrize("reference", ["../outside.svg", "%2e%2e/outside.svg", "/outside.svg"])
def test_preview_refuses_non_descendant_references_before_reading(
    files_client, tmp_path, reference
):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    directory = tmp_path / "art"
    directory.mkdir()
    document = directory / "demo.html"
    document.write_text(f'<img src="{reference}">')
    (tmp_path / "outside.svg").write_bytes(b"outside")
    refused = issue_preview(client, document)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "invalid_path"
    assert reads == [str(document)]


def test_preview_rejects_stylesheet_reference_outside_entry_directory(files_client, tmp_path):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text('<link rel="stylesheet" href="assets/demo.css">')
    style = tmp_path / "assets" / "demo.css"
    style.parent.mkdir()
    style.write_text("p { background-image: url(../%2e%2e/icon.svg); }")
    response = issue_preview(client, document)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_path"
    assert reads == [str(document), str(style)]


@pytest.mark.parametrize("directory_symlink", [False, True])
def test_preview_refuses_asset_symlinks(files_client, tmp_path, directory_symlink):
    client, fake, _, _ = files_client
    preview_paths(fake, [])
    directory = tmp_path / "art"
    directory.mkdir()
    document = directory / "demo.html"
    document.write_text('<img src="assets/icon.svg">')
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "icon.svg"
    target.write_bytes(b"outside")
    if directory_symlink:
        (directory / "assets").symlink_to(outside, target_is_directory=True)
    else:
        (directory / "assets").mkdir()
        (directory / "assets" / "icon.svg").symlink_to(target)
    refused = issue_preview(client, document)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "invalid_path"


def test_preview_does_not_read_external_or_inert_references(files_client, tmp_path):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text(
        '<img src="https://example.invalid/icon.svg">'
        '<img src="//example.invalid/icon.svg">'
        '<textarea><img src="sample.svg"></textarea>'
        '<template><img src="sample.svg"></template>'
        '<script src="module.js" type="module"></script>'
    )
    issued = issue_preview(client, document)
    assert issued.status_code == 200
    assert reads == [str(document)]


def test_preview_rechecks_file_policy_before_dependency_read(files_client, tmp_path):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    document.write_text('<img src="asset.svg">')
    (tmp_path / "asset.svg").write_text("<svg/>")
    execute = fake.exec_capped_bytes

    def disable_after_entry_read(name, cmd, **kwargs):
        result = execute(name, cmd, **kwargs)
        ctx.deps = replace(ctx.deps, files=ctx.deps.files.model_copy(update={"enabled": False}))
        return result

    fake.exec_capped_bytes = disable_after_entry_read
    refused = issue_preview(client, document)
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "feature_disabled"
    assert reads == [str(document)]


def test_preview_refuses_more_than_24_distinct_assets(files_client, tmp_path):
    client, fake, _, _ = files_client
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    for i in range(25):
        (tmp_path / f"{i}.svg").write_bytes(b"<svg/>")
    document.write_text("".join(f'<img src="{i}.svg">' for i in range(25)))
    refused = issue_preview(client, document)
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "too_many_assets"
    assert len(reads) == 25
    assert str(tmp_path / "24.svg") not in reads


@pytest.mark.parametrize("kind", ["aggregate", "repeated"])
def test_preview_caps_total_read_and_compiled_output_bytes(files_client, tmp_path, kind):
    from dataclasses import replace

    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=ctx.deps.files.model_copy(update={"max_view_mib": 8}))
    reads = []
    preview_paths(fake, reads)
    document = tmp_path / "demo.html"
    asset = b"x" * (2 * 1048576)
    (tmp_path / "one.svg").write_bytes(asset)
    (tmp_path / "two.svg").write_bytes(asset)
    tail = "two.svg" if kind == "aggregate" else "one.svg"
    document.write_text(f'<img src="one.svg"><img src="{tail}">')
    refused = issue_preview(client, document)
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "too_large"
    assert reads == [str(document), str(tmp_path / "one.svg")] + (
        [str(tmp_path / "two.svg")] if kind == "aggregate" else []
    )


def test_artifact_descriptor_refuses_symlinks_and_bounds_reads(files_client, tmp_path):
    import subprocess
    import sys

    client, fake, _, _ = files_client
    directory = tmp_path / "files"
    directory.mkdir()
    document = directory / "demo.html"
    document.write_text("<p>safe</p>")
    (directory / "link.html").symlink_to(document)
    (tmp_path / "linked").symlink_to(directory, target_is_directory=True)

    def execute(name, cmd, **kwargs):
        return subprocess.run(
            [sys.executable, "-I", *cmd[2:]], capture_output=True, check=True
        ).stdout

    fake.exec_capped_bytes = execute
    assert issue_preview(client, document).status_code == 200
    for path in (directory / "link.html", tmp_path / "linked" / "demo.html"):
        assert issue_preview(client, path).status_code == 422
    document.write_bytes(b"x" * (1048576 * 5))
    assert issue_preview(client, document).status_code == 413


def test_authenticated_file_entry_and_inline_content(files_client):
    client, _fake, _ctx, _ = files_client
    entry = client.get(
        "/api/containers/alpha-c/files/entry", params={"path": "/home/dev/repo/spec.md"}
    )
    assert entry.status_code == 200
    assert entry.json()["kind"] == "markdown"
    assert entry.json()["text"] == "hello"
    raw = client.get(
        "/api/containers/alpha-c/files/raw",
        params={"path": "/home/dev/repo/spec.md", "inline": "true"},
    )
    assert raw.content == b"hello"
    assert raw.headers["x-content-type-options"] == "nosniff"
    assert raw.headers["cache-control"].startswith("private")
    assert "sandbox" in raw.headers["content-security-policy"]
    assert raw.headers["content-disposition"].startswith("attachment;")


@pytest.mark.parametrize(
    "metadata,code,status",
    [
        (b"not_found\x00", "not_found", 404),
        (b"permission_denied\x00", "permission_denied", 403),
        (b"ok\x00/file\x00file\x00not-a-number\x000\x00", "invalid_output", 502),
        (b"ok\x00/file\x00file\x005\x000\x00extra\x00", "invalid_output", 502),
        (b"ok\x00relative\x00file\x005\x000\x00", "invalid_output", 502),
    ],
)
def test_file_errors_are_typed(files_client, metadata, code, status):
    client, fake, _, _ = files_client
    fake.metadata = metadata
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/file"})
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize("endpoint", ["entry", "raw"])
def test_files_require_login(files_client, endpoint):
    from dataclasses import replace

    client, _, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    assert client.get(f"/api/containers/alpha-c/files/{endpoint}?path=/file").status_code == 401


@pytest.mark.parametrize("path", ["relative", "/tmp/a\x00b", "/tmp/a\nb"])
def test_invalid_request_paths(files_client, path):
    client, _, _, _ = files_client
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": path})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_path"


def test_file_limits_include_growth_after_metadata(files_client):
    client, fake, _ctx, _ = files_client
    fake.content = b"x" * (2 * 1048576 + 1)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/file"})
    assert response.status_code == 200
    assert response.json()["too_large"] is True


def test_unknown_scoped_disabled_and_stopped_containers(files_client):
    client, _fake, ctx, source = files_client
    from dataclasses import replace

    url = "/api/containers/alpha-c/files/entry?path=/file"
    ctx.deps = replace(ctx.deps, repo_scope=RemoteRepoScope(frozenset({"alpha"})))
    assert client.get(url).status_code == 404
    ctx.deps = replace(ctx.deps, repo_scope=None, files=RemoteWebFilesConfig(enabled=False))
    assert client.get(url).status_code == 404
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig())
    source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
    response = client.get(url)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "container_stopped"


@pytest.mark.parametrize("directory", [None, "/other/nested/repository"])
@pytest.mark.parametrize("refusal", ["unauthenticated", "scoped", "disabled", "stopped", "unknown"])
def test_commit_endpoint_refuses_before_constructing_incus(files_client, refusal, directory):
    from dataclasses import replace
    from unittest.mock import Mock

    client, _, ctx, source = files_client
    factory = Mock(side_effect=AssertionError("refused request constructed Incus"))
    ctx.deps = replace(ctx.deps, incus_factory=factory)
    status, name = 404, "alpha-c"
    if refusal == "unauthenticated":
        ctx.deps = replace(ctx.deps, auth_enabled=True)
        status = 401
    elif refusal == "scoped":
        ctx.deps = replace(ctx.deps, repo_scope=RemoteRepoScope(frozenset({"alpha"})))
    elif refusal == "disabled":
        ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(enabled=False))
    elif refusal == "stopped":
        source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
        status = 409
    else:
        name = "unknown"
    params = {"rev": "HEAD"}
    if directory is not None:
        params["directory"] = directory
    assert client.get(f"/api/containers/{name}/commits", params=params).status_code == status
    factory.assert_not_called()


def test_commit_endpoint_uses_requested_directory_and_defaults_to_container_repo(
    files_client, tmp_path, monkeypatch
):
    import subprocess
    import sys

    from tests.test_web_commits import git

    client, fake, _, source = files_client
    for repo, subject in ((tmp_path, "Outer"), (tmp_path / "nested", "Nested")):
        repo.mkdir(exist_ok=True)
        git(repo, "init", "-qb", "main")
        git(repo, "config", "user.name", "Tester")
        git(repo, "config", "user.email", "test@example.invalid")
        (repo / "value.txt").write_text(subject)
        git(repo, "add", "value.txt")
        git(repo, "commit", "-qm", subject)
    nested = tmp_path / "nested"
    cwd = nested / "docs"
    cwd.mkdir()
    source.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir=str(tmp_path)))))

    def execute(name, cmd, *, uid, gid, init_groups, **kwargs):
        assert name == "alpha-c"
        assert (uid, gid, init_groups) == (1000, 1000, True)
        assert cmd[:2] == ["python3", "-I"]
        return subprocess.check_output([sys.executable, *cmd[1:]], timeout=10)

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    url = "/api/containers/alpha-c/commits"
    response = client.get(url, params={"rev": "main", "directory": str(cwd)})
    assert response.status_code == 200
    assert response.json()["subject"] == "Nested"
    assert response.json()["repo"] == str(nested)
    assert client.get(url, params={"rev": "main"}).json()["subject"] == "Outer"
    sha = git(nested, "rev-parse", "HEAD")
    assert client.get(url, params={"rev": sha}).status_code == 404
    patch = client.get(url, params={"rev": sha, "directory": str(cwd), "file": "value.txt"})
    assert patch.status_code == 200
    assert "Nested" in patch.json()["files"][0]["diff_html"]


@pytest.mark.parametrize("directory", ["relative", "", "/tmp/a\x00b", "/tmp/a\nb"])
def test_commit_endpoint_rejects_invalid_directory_before_execution(files_client, directory):
    from unittest.mock import Mock

    client, fake, _, _ = files_client
    execute = Mock(side_effect=AssertionError("invalid directory executed git"))
    fake.exec_capped_bytes = execute
    response = client.get(
        "/api/containers/alpha-c/commits", params={"rev": "HEAD", "directory": directory}
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_path"
    execute.assert_not_called()


@pytest.mark.parametrize("endpoint", ["entry", "raw"])
@pytest.mark.parametrize("refusal", ["unauthenticated", "scoped", "disabled", "stopped", "unknown"])
def test_refused_files_never_read_config_or_construct_incus(
    files_client, monkeypatch, endpoint, refusal
):
    from dataclasses import replace
    from unittest.mock import Mock

    from jailbee.web import files

    client, _, ctx, source = files_client
    config_read = Mock(side_effect=AssertionError("refused request read repository credentials"))
    incus_factory = Mock(side_effect=AssertionError("refused request constructed Incus"))
    monkeypatch.setattr(files, "load_repo_config", config_read)
    ctx.deps = replace(ctx.deps, incus_factory=incus_factory)
    status = 404
    name = "alpha-c"
    if refusal == "unauthenticated":
        ctx.deps = replace(ctx.deps, auth_enabled=True)
        status = 401
    elif refusal == "scoped":
        ctx.deps = replace(ctx.deps, repo_scope=RemoteRepoScope(frozenset({"alpha"})))
    elif refusal == "disabled":
        ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(enabled=False))
    elif refusal == "stopped":
        source.push(snapshot_of(repo_group("alpha", container("alpha-c", state="Stopped"))))
        status = 409
    else:
        name = "unknown"
    response = client.get(f"/api/containers/{name}/files/{endpoint}?path=/file")
    assert response.status_code == status
    config_read.assert_not_called()
    incus_factory.assert_not_called()


@pytest.mark.parametrize("endpoint", ["entry", "raw"])
@pytest.mark.parametrize("uid", [0, -1])
def test_invalid_configured_uid_refuses_before_incus(
    files_client, monkeypatch, make_cfg, tmp_path, endpoint, uid
):
    from dataclasses import replace
    from unittest.mock import Mock

    from jailbee.web import files

    client, _, ctx, _ = files_client
    cfg = make_cfg(tmp_path)
    cfg = cfg.model_copy(
        update={"container_user": cfg.container_user.model_copy(update={"uid": uid})}
    )
    monkeypatch.setattr(files, "load_repo_config", lambda _: cfg)
    factory = Mock()
    ctx.deps = replace(ctx.deps, incus_factory=factory)
    response = client.get(f"/api/containers/alpha-c/files/{endpoint}?path=/file")
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "configuration_error"
    factory.assert_not_called()


@pytest.mark.parametrize("endpoint", ["entry", "raw"])
def test_config_load_failure_refuses_before_incus(files_client, monkeypatch, endpoint):
    from dataclasses import replace
    from unittest.mock import Mock

    from jailbee.web import files

    client, _, ctx, _ = files_client
    monkeypatch.setattr(files, "load_repo_config", Mock(side_effect=ValueError("invalid config")))
    factory = Mock()
    ctx.deps = replace(ctx.deps, incus_factory=factory)
    response = client.get(f"/api/containers/alpha-c/files/{endpoint}?path=/file")
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "configuration_error"
    factory.assert_not_called()


@pytest.mark.parametrize("identity", [(0, 1000), (-1, 1000), (1000, -1)])
def test_read_refuses_invalid_identity_without_execution(files_client, monkeypatch, identity):
    from unittest.mock import Mock

    from jailbee.web import files

    client, fake, _, _ = files_client
    monkeypatch.setattr(files, "container_identity", lambda _: identity)
    execute = Mock()
    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry?path=/file")
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "configuration_error"
    execute.assert_not_called()


def test_real_file_scripts_handle_links_fifo_permissions_and_home(
    files_client, tmp_path, monkeypatch
):
    import os
    import pwd
    import subprocess
    import sys

    client, fake, _, _ = files_client
    target = tmp_path / "target.txt"
    target.write_bytes(b"hello real file")
    (tmp_path / "link").symlink_to(target)
    (tmp_path / "broken").symlink_to(tmp_path / "missing")
    os.mkfifo(tmp_path / "fifo")
    denied = tmp_path / "denied"
    denied.write_text("secret")

    def execute(name, cmd, **kwargs):
        return subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        ).stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    url = "/api/containers/alpha-c/files/entry"
    response = client.get(url, params={"path": str(tmp_path / "link")})
    assert response.status_code == 200
    assert response.json()["path"] == str(target)
    assert response.json()["text"] == "hello real file"
    home = pwd.getpwuid(os.getuid()).pw_dir
    home_path = "~/" + os.path.relpath(target, home)
    assert client.get(url, params={"path": home_path}).json()["text"] == "hello real file"
    for path in (tmp_path / "broken", tmp_path / "missing"):
        response = client.get(url, params={"path": str(path)})
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "not_found"
    response = client.get(url, params={"path": str(tmp_path / "fifo")})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsupported_type"
    if os.geteuid() != 0:
        denied.chmod(0)
        try:
            response = client.get(url, params={"path": str(denied)})
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "permission_denied"
        finally:
            denied.chmod(0o600)


def test_real_content_rejects_fifo_after_metadata(files_client, tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    from jailbee.incus import IncusError

    client, fake, _, _ = files_client
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    fake.metadata = f"ok\x00{fifo}\x00file\x000\x001\x00".encode()
    original = fake.exec_capped_bytes

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        result = subprocess.run([sys.executable, *cmd[1:]], capture_output=True, timeout=10)
        if result.returncode:
            raise IncusError("content command failed")
        return result.stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": str(fifo)})
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "read_error"


def test_real_content_limits_read_after_file_grows(files_client, tmp_path, monkeypatch):
    import subprocess
    import sys

    client, fake, _, _ = files_client
    target = tmp_path / "growing.txt"
    target.write_bytes(b"x" * (2 * 1048576 + 100))
    fake.metadata = f"ok\x00{target}\x00file\x001\x001\x00".encode()
    original = fake.exec_capped_bytes
    lengths = []

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        result = subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        )
        lengths.append(len(result.stdout))
        return result.stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": str(target)})
    assert response.status_code == 200
    assert response.json()["too_large"] is True
    assert lengths == [2 * 1048576 + 1]


def test_web_file_defaults_and_policy_remain_independent() -> None:
    config = RemoteWebConfig()
    assert config.files.model_dump() == {
        "enabled": True,
        "max_view_mib": 2,
        "max_download_mib": 2048,
        "max_dir_entries": 2000,
    }
    assert (config.uploads.max_file_mib, config.uploads.max_request_mib) == (500, 1024)
    assert config.policy.files is None
    with pytest.raises(ValidationError):
        RemoteWebConfig.model_validate({"files": {"max_view_mib": 3, "max_download_mib": 2}})
    with pytest.raises(ValidationError):
        RemoteWebConfig.model_validate({"files": {"surprise": True}})


def test_a_request_limit_set_alone_still_loads_under_the_larger_file_default() -> None:
    uploads = RemoteWebConfig.model_validate({"uploads": {"max_request_mib": 100}}).uploads
    assert (uploads.max_file_mib, uploads.max_request_mib) == (100, 100)
    assert "max_file_mib" not in uploads.model_fields_set  # Still not the user's value.
    kept = RemoteWebConfig.model_validate({"uploads": {"max_file_mib": 25}}).uploads
    assert (kept.max_file_mib, kept.max_request_mib) == (25, 1024)
    with pytest.raises(ValidationError):
        RemoteWebConfig.model_validate({"uploads": {"max_file_mib": 60, "max_request_mib": 50}})
