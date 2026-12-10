"""Directory listing through the container file HTTP endpoint."""

from dataclasses import replace

import pytest

from jailbee.config.models_remote import RemoteWebFilesConfig
from tests.test_web_files import files_client as files_client


def test_directory_lists_folders_before_files(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/home/dev/repo\x00directory\x000\x001700000000\x00"
    fake.content = (
        b"ok\x003\x00file\x00z.txt\x004\x0010\x00\x001\x00"
        b"directory\x00docs\x000\x0011\x00\x001\x00file\x00a.txt\x002\x0012\x00\x001\x00"
    )
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/home/dev/repo"})
    assert response.status_code == 200
    assert [e["name"] for e in response.json()["entries"]] == ["docs", "a.txt", "z.txt"]


def test_listing_selects_global_sorted_top_n_with_bounded_output(
    files_client, tmp_path, monkeypatch
):
    import subprocess
    import sys

    client, fake, ctx, _ = files_client
    directory = tmp_path / "listing"
    directory.mkdir()
    for name in ("z.txt", "a.txt", ".hidden"):
        (directory / name).write_text(name)
    (directory / "docs").mkdir()
    (directory / "books").mkdir()
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_dir_entries=2))
    fake.metadata = f"ok\x00{directory}\x00directory\x000\x001\x00".encode()
    original = fake.exec_capped_bytes

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        # Execute the actual container program against an isolated temporary folder.
        return subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        ).stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": str(directory)})
    assert response.status_code == 200
    assert [entry["name"] for entry in response.json()["entries"]] == ["books", "docs"]
    assert response.json()["total"] == 4
    assert response.json()["truncated"] is True


def test_real_listing_marks_unreadable_files_and_symlinks_as_not_navigable(
    files_client, tmp_path, monkeypatch
):
    import os
    import subprocess
    import sys

    if os.geteuid() == 0:
        pytest.skip("Requires an unprivileged user to verify file permissions")
    client, fake, _, _ = files_client
    directory = tmp_path / "listing"
    directory.mkdir()
    blocked = directory / "blocked.txt"
    blocked.touch(mode=0o000)
    (directory / "alias.txt").symlink_to(blocked)
    (directory / "readable.txt").write_text("hello")
    fake.metadata = f"ok\x00{directory}\x00directory\x000\x001\x00".encode()
    original = fake.exec_capped_bytes

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        return subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        ).stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": str(directory)})
    assert response.status_code == 200
    rows = {row["name"]: (row["type"], row["navigable"]) for row in response.json()["entries"]}
    assert rows == {
        "alias.txt": ("file", False),
        "blocked.txt": ("file", False),
        "readable.txt": ("file", True),
    }


def test_real_listing_preserves_broken_symlink_target(files_client, tmp_path, monkeypatch):
    import subprocess
    import sys

    client, fake, _, _ = files_client
    (tmp_path / "broken").symlink_to("missing")
    fake.metadata = f"ok\x00{tmp_path}\x00directory\x000\x001\x00".encode()
    original = fake.exec_capped_bytes

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        return subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        ).stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": str(tmp_path)})
    assert response.status_code == 200
    entry = next(e for e in response.json()["entries"] if e["name"] == "broken")
    assert entry["name"] == "broken"
    assert entry["type"] == "other"
    assert entry["symlink_target"] == "missing"


def test_real_listing_maps_missing_and_inaccessible_directory(files_client, tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    client, fake, _, _ = files_client
    original = fake.exec_capped_bytes

    def execute(name, cmd, **kwargs):
        if cmd[3].endswith("# metadata"):
            return original(name, cmd, **kwargs)
        return subprocess.run(
            [sys.executable, *cmd[1:]], check=True, capture_output=True, timeout=10
        ).stdout

    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    missing = tmp_path / "missing"
    fake.metadata = f"ok\x00{missing}\x00directory\x000\x001\x00".encode()
    url = "/api/containers/alpha-c/files/entry"
    response = client.get(url, params={"path": str(missing)})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"
    if os.geteuid() != 0:
        denied = tmp_path / "denied"
        denied.mkdir(mode=0)
        try:
            fake.metadata = f"ok\x00{denied}\x00directory\x000\x001\x00".encode()
            response = client.get(url, params={"path": str(denied)})
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "permission_denied"
        finally:
            denied.chmod(0o700)


@pytest.mark.parametrize("identity", [(0, 1000), (-1, 1000), (1000, -1)])
def test_listing_refuses_invalid_identity_without_listing_execution(
    files_client, monkeypatch, identity
):
    from unittest.mock import Mock

    from jailbee.web import files

    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/repo\x00directory\x000\x001\x00"
    identities = iter([(1000, 1000), identity])
    monkeypatch.setattr(files, "container_identity", lambda _: next(identities))
    execute = Mock(wraps=fake.exec_capped_bytes)
    monkeypatch.setattr(fake, "exec_capped_bytes", execute)
    response = client.get("/api/containers/alpha-c/files/entry?path=/repo")
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "configuration_error"
    assert execute.call_count == 1


def test_listing_rejects_malformed_container_output(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/home/dev/repo\x00directory\x000\x001\x00"
    fake.content = b"ok\x001\x00file\x00bad\x00oops\x000\x00\x00"
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/home/dev/repo"})
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "invalid_output"


def test_hostile_display_names_do_not_replace_safe_neighbor(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/repo\x00directory\x000\x001\x00"
    names = [r"bad\nname", r"bad\xff", "x" * 255, "good"]
    fake.content = b"ok\x004\x00" + b"".join(
        b"file\x00" + name.encode() + b"\x001\x001\x00\x00" + flag + b"\x00"
        for name, flag in zip(names, (b"0", b"0", b"1", b"1"), strict=True)
    )
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/repo"})
    assert response.status_code == 200
    entries = {entry["name"]: entry for entry in response.json()["entries"]}
    assert not entries[names[0]]["navigable"] and not entries[names[1]]["navigable"]
    assert entries["good"]["navigable"] and entries[names[2]]["navigable"]


def test_hidden_entries_are_filtered_by_default_and_included_on_request(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/repo\x00directory\x000\x001\x00"
    fake.content = (
        b"ok\x002\x00file\x00.hidden\x001\x001\x00\x001\x00file\x00visible\x001\x001\x00\x001\x00"
    )
    url = "/api/containers/alpha-c/files/entry"
    hidden = client.get(url, params={"path": "/repo"})
    assert hidden.status_code == 200
    assert [e["name"] for e in hidden.json()["entries"]] == ["visible"]
    assert hidden.json()["total"] == 1
    shown = client.get(url, params={"path": "/repo", "show_hidden": "true"})
    assert shown.status_code == 200
    assert [e["name"] for e in shown.json()["entries"]] == [".hidden", "visible"]
    assert shown.json()["total"] == 2


def test_hidden_truncation_and_symlink_metadata(files_client):
    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_dir_entries=1))
    fake.metadata = b"ok\x00/repo\x00directory\x000\x001\x00"
    fake.content = b"ok\x002\x00directory\x00link\x0012\x003\x00target\x001\x00"
    response = client.get(
        "/api/containers/alpha-c/files/entry", params={"path": "/repo", "show_hidden": "true"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2 and body["truncated"] is True
    assert body["entries"][0]["symlink_target"] == "target"


@pytest.mark.parametrize(
    "payload", [b"ok\x001\x00", b"ok\x000\x00extra\x00", b"ok\x001\x00\xff\x00"]
)
def test_malformed_listing_is_never_partial_success(files_client, payload):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/repo\x00directory\x000\x001\x00"
    fake.content = payload
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/repo"})
    assert response.status_code == 502
