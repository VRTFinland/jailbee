"""Commit links reach the real authenticated renderer and isolated Git script."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect
from pytest import MonkeyPatch

from jailbee.agent_status import AgentSummary
from jailbee.config import Config
from jailbee.config.models_remote import RemoteWebFilesConfig
from jailbee.transcripts.claude import project_dirname
from jailbee.web import files
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer

SID = "33333333-3333-4333-8333-333333333333"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def review(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> tuple[str, str, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-qb", "main")
    git(repo, "config", "user.name", "Review Author")
    git(repo, "config", "user.email", "review@example.invalid")
    (repo / "app.py").write_text("old_value = False\n")
    (repo / "deleted.txt").write_text("removed content\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Initial state")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("new_value = True\n")
    (repo / "deleted.txt").unlink()
    (repo / "image.bin").write_bytes(b"\0binary")
    (repo / "large.txt").write_text(("large change " + "x" * 2048 + "\n") * 600)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Review the update\n\nDetailed review context.")
    sha = git(repo, "rev-parse", "HEAD")
    (repo / "report.md").write_text(f"# Review report\n\n[Report commit](commit:{sha})\n")
    home = tmp_path / "agent-home"
    project = home / "projects" / project_dirname(str(repo))
    project.mkdir(parents=True)
    text = f"[Review commit](commit:{sha}) [Review range](commit:{base}..{sha}) [Report](report.md)"
    records = [
        {
            "uuid": "u",
            "type": "user",
            "message": {"role": "user", "content": "Review these changes"},
        },
        {
            "uuid": "a",
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        },
    ]
    (project / f"{SID}.jsonl").write_text(
        "".join(json.dumps({**r, "sessionId": SID, "cwd": str(repo)}) + "\n" for r in records)
    )
    cfg = Config()
    cfg = cfg.model_copy(
        update={
            "container_user": cfg.container_user.model_copy(
                update={"uid": os.getuid(), "gid": os.getgid()}
            )
        }
    )
    monkeypatch.setattr(files, "load_repo_config", lambda _path: cfg)

    class LocalIncus:
        def exec_capped_bytes(self, _name: str, cmd: list[str], **kwargs: object) -> bytes:
            assert kwargs["uid"] == os.getuid() != 0
            # Execute exactly the script shipped to the container, not canned JSON.
            output = subprocess.check_output([sys.executable, *cmd[1:]], timeout=30)
            cap = kwargs["max_bytes"]
            assert isinstance(cap, int)
            assert len(output) <= cap
            return output

    server = make_server(
        agent_homes=lambda _prefix: [("claude", home)],
        incus_factory=LocalIncus,
        files=RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2),
        agent_chat=False,
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SID,))
    server.push(
        snapshot_of(
            repo_group("alpha", container("alpha-c", repo_dir=str(repo), agent_status=(summary,)))
        )
    )
    log_in_with_pin(page, server.url, server.pin.current)
    url = f"{server.url}/#/repos/alpha/sessions/claude/{SID}"
    page.goto(url)
    expect(page.get_by_role("link", name="Review commit", exact=True)).to_be_visible()
    return url, sha, repo


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_transcript_commit_and_deferred_diff(
    page: Page, review: tuple[str, str, Path], width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    requests: list[str] = []
    page.on(
        "request",
        lambda request: requests.append(request.url) if "/commits?" in request.url else None,
    )
    with page.expect_response(lambda response: "/commits?" in response.url) as received:
        page.get_by_role("link", name="Review commit", exact=True).click()
    assert received.value.status == 200
    expect(
        page.locator(".commit-review").get_by_role("heading", name="Review the update", exact=True)
    ).to_be_visible()
    review_body = page.locator(".commit-review")
    expect(review_body).to_contain_text("Detailed review context.")
    expect(review_body).to_contain_text("Review Author")
    expect(review_body).to_contain_text("+new_value = True")
    expect(review_body).to_contain_text("-old_value = False")
    deleted = page.get_by_role("region", name="deleted.txt", exact=True)
    expect(deleted).to_contain_text("-removed content")
    expect(review_body.get_by_role("link", name="deleted.txt", exact=True)).to_have_count(0)
    expect(page.get_by_role("region", name="image.bin", exact=True)).to_contain_text("Binary file")
    large = page.get_by_role("region", name="large.txt", exact=True)
    expect(large.locator(".diff")).to_have_count(0)
    assert len(requests) == 1
    with page.expect_response(lambda response: "file=large.txt" in response.url) as deferred:
        large.get_by_role("button", name="Show diff", exact=True).click()
    assert deferred.value.status == 200
    expect(large.locator(".diff")).to_contain_text("+large change")
    large.get_by_role("button", name="Hide diff").click()
    expect(large.locator(".diff")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    app = review_body.get_by_role("link", name="app.py", exact=True).first
    app.click()
    expect(page.get_by_role("dialog")).to_contain_text("new_value = True")


def test_markdown_file_commit_link(page: Page, review: tuple[str, str, Path]) -> None:
    page.get_by_role("link", name="Report", exact=True).click()
    drawer = page.get_by_role("dialog")
    expect(drawer.get_by_role("heading", name="Review report")).to_be_visible()
    with page.expect_response(lambda response: "/commits?" in response.url) as received:
        drawer.get_by_role("link", name="Report commit", exact=True).click()
    assert received.value.status == 200
    expect(
        page.locator(".commit-review").get_by_role("heading", name="Review the update", exact=True)
    ).to_be_visible()


def test_range_drills_into_a_commit(page: Page, review: tuple[str, str, Path]) -> None:
    page.get_by_role("link", name="Review range", exact=True).click()
    commits = page.get_by_role("region", name="Commits in range")
    expect(commits.get_by_role("heading", name="Combined diff")).to_be_visible()
    expect(page.locator(".file-diff").first).to_contain_text("+new_value = True")
    commits.get_by_role("link", name="Review the update", exact=False).click()
    expect(
        page.locator(".commit-review").get_by_role("heading", name="Review the update", exact=True)
    ).to_be_visible()
    expect(page.locator(".message")).to_contain_text("Detailed review context.")


def test_long_range_explains_review_limit(
    page: Page, review: tuple[str, str, Path], browser_errors: BrowserErrors
) -> None:
    browser_errors.expect("console", "the server responded with a status of 413", times=1)
    url, base, repo = review
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    tip = base
    for index in range(101):
        tip = git(repo, "commit-tree", tree, "-p", tip, "-m", f"Empty change {index}")
    with page.expect_response(lambda response: "/commits?" in response.url) as received:
        page.goto(url.split("/#/")[0] + f"/#/containers/alpha-c/commits/{base}..{tip}")
    assert received.value.status == 413
    expect(page.get_by_role("alert")).to_contain_text("100 commits")
    expect(page.get_by_role("alert")).to_contain_text("smaller range")


def test_unavailable_revision_is_explicit(
    page: Page, review: tuple[str, str, Path], browser_errors: BrowserErrors
) -> None:
    browser_errors.expect("console", "the server responded with a status of 404", times=1)
    url, _, _ = review
    page.goto(url.split("/#/")[0] + "/#/containers/alpha-c/commits/missing-ref")
    expect(page.get_by_role("alert")).to_contain_text("Commit not found or unavailable")
