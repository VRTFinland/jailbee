"""Download a file through the real page, server, `Incus` wrapper and container script."""

from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from tests.fake_incus import FakeIncusBinary
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from playwright.sync_api import Page
    from pytest import MonkeyPatch

    from tests_e2e.browser_errors import BrowserErrors
    from tests_e2e.server import E2EServer


def test_large_file_is_saved_by_the_browser(
    page: Page,
    browser_errors: BrowserErrors,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    from jailbee.config import Config
    from jailbee.web import files

    monkeypatch.setattr(files, "load_repo_config", lambda path: Config())
    fake = FakeIncusBinary(tmp_path)
    movie = tmp_path / "vidéo 1.mp4"
    content = os.urandom(1048576) * 20
    movie.write_bytes(content)
    server = make_server(incus_factory=fake.incus, agent_chat=False)
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", repo_dir=str(tmp_path)))))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/containers/alpha-c/files{movie}")
    button = page.get_by_role("button", name="Download").last
    expect(button).to_be_visible()
    address = page.url
    with page.expect_download() as started:
        button.click()
    download = started.value
    assert download.failure() is None
    assert download.suggested_filename == "vidéo 1.mp4"
    saved = download.path().read_bytes()
    assert hashlib.sha256(saved).digest() == hashlib.sha256(content).digest()
    assert not download.url.startswith("blob:")
    assert page.url == address
    # A failure is explained in the page instead of starting a download.
    movie.unlink()
    browser_errors.expect("console", "the server responded with a status of 404")
    button.click()
    expect(page.get_by_role("alert")).to_contain_text("File not found.")
    assert page.url == address
    assert fake.unreaped() == []
