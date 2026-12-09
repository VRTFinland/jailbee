"""File rendering must not block unrelated dashboard requests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from tests.test_web_files import files_client as files_client
from tests.load_env import scaled


def test_rendering_does_not_block_file_roots(files_client, monkeypatch):
    from jailbee.web import file_content

    client, _, _, _ = files_client
    started, release = Event(), Event()

    def blocking_render(*args):
        started.set()
        assert release.wait(5), "test did not release rendering"
        return {"kind": "text", "text": "hello", "lines": ["hello"]}

    monkeypatch.setattr(file_content, "render_file", blocking_render)
    with ThreadPoolExecutor(max_workers=2) as executor:
        entry = executor.submit(
            client.get, "/api/containers/alpha-c/files/entry", params={"path": "/spec.md"}
        )
        try:
            assert started.wait(scaled(2)), "file rendering did not start"
            roots = executor.submit(client.get, "/api/files/roots")
            assert roots.result(timeout=scaled(1)).status_code == 200
        finally:
            release.set()
        assert entry.result(timeout=scaled(2)).status_code == 200
