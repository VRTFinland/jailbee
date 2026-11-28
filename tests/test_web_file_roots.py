"""File browser roots exposed from the scoped dashboard snapshot."""

from dataclasses import replace

from jailbee.config.models_remote import RemoteWebFilesConfig
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from tests.test_web_files import files_client as files_client
from tests.web_fakes import container, repo_group, snapshot_of


def test_roots_expose_container_repository_directory(files_client):
    client, _, _, _ = files_client
    response = client.get("/api/files/roots")
    assert response.status_code == 200
    assert response.json() == {
        "containers": [{"name": "alpha-c", "path": "/home/dev/repo", "state": "Running"}]
    }


def test_roots_filter_scope_and_preserve_missing_and_stopped(files_client):
    client, _, ctx, source = files_client
    ctx.deps = replace(ctx.deps, repo_scope=RemoteRepoScope(frozenset({"secret"})))
    source.push(
        snapshot_of(
            repo_group("alpha", container("stopped", state="Stopped", repo_dir=None)),
            repo_group("secret", container("hidden", repo_dir="/private")),
        )
    )
    assert client.get("/api/files/roots").json() == {
        "containers": [{"name": "stopped", "path": None, "state": "Stopped"}]
    }


def test_roots_require_login_and_disappear_when_disabled(files_client):
    client, _, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, auth_enabled=True)
    assert client.get("/api/files/roots").status_code == 401
    ctx.deps = replace(ctx.deps, auth_enabled=False, files=RemoteWebFilesConfig(enabled=False))
    assert client.get("/api/files/roots").status_code == 404
