"""Real drawer navigation, responsive sheets and independent file page turns."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import pytest
from playwright.sync_api import expect

from jailbee.agent_status import AgentSummary
from tests.artifact_cli import publish_artifact
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin, wait_for_animations

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page, Response, Route
    from pytest import MonkeyPatch

    from tests_e2e.server import E2EServer

SID = "33333333-3333-4333-8333-333333333333"
ROOT = "/home/dev/repo"


def open_files(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    *,
    artifact: bytes | None = None,
    assets: dict[str, bytes] | None = None,
    published_link: str | None = None,
    published_directory: Path | None = None,
) -> str:
    from jailbee.config import Config
    from jailbee.web import files

    cfg = Config()
    cfg = cfg.model_copy(
        update={"container_user": cfg.container_user.model_copy(update={"uid": 1000, "gid": 1000})}
    )
    monkeypatch.setattr(files, "load_repo_config", lambda path: cfg)
    home = tmp_path / "agent-home"
    project = home / "projects" / "-home-dev-repo"
    project.mkdir(parents=True)
    records = [
        {"uuid": "u", "type": "user", "message": {"role": "user", "content": "Read files"}},
        {
            "uuid": "a",
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "[First file](docs/one.md) [Second file](docs/two.md#L42) "
                            "[First image](images/one.svg) "
                            "[Artifact](artifact:demo.html) [HTML source](demo.html) "
                            + (published_link or "")
                        ),
                    }
                ],
            },
        },
    ]
    (project / f"{SID}.jsonl").write_text(
        "".join(json.dumps({**record, "sessionId": SID, "cwd": ROOT}) + "\n" for record in records)
    )
    content = ("# File heading\n\n" + "A readable paragraph.\n\n" * 200).encode()

    image = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="150">'
        b'<rect width="300" height="150"/></svg>'
    )
    listings = {
        f"{ROOT}/docs": ("one.md", "two.md", "zzz.md"),
        f"{ROOT}/images": ("one.svg", "two.svg"),
    }

    class FileIncus:
        def exec_capped_bytes(self, name: str, cmd: list[str], **kwargs: object) -> bytes:
            assert kwargs["uid"] != 0
            path = cmd[4]
            if cmd[3].endswith("# artifact"):
                if published_directory is not None and Path(path).parent == published_directory:
                    import subprocess
                    import sys

                    result = subprocess.run(
                        [sys.executable, "-I", *cmd[2:]],
                        capture_output=True,
                        check=True,
                        timeout=10,
                    )
                    return result.stdout[: int(str(kwargs["max_bytes"]))]
                if cmd[5] == "check":
                    if path != f"{ROOT}/demo.html" or any(
                        relative not in (assets or {}) for relative in cmd[6:]
                    ):
                        return b"not_found\0"
                    return b"ok\0"
                if path == f"{ROOT}/demo.html":
                    return b"ok\0" + (artifact or b"<p>Preview</p>")
                asset = (assets or {}).get(path.removeprefix(f"{ROOT}/"))
                return b"not_found\0" if asset is None else b"ok\0" + asset
            body = image if path.endswith(".svg") else content
            if cmd[3].endswith("# metadata"):
                kind = "directory" if path in listings else "file"
                return "\0".join(["ok", path, kind, str(len(body)), "1700000000", ""]).encode()
            if path in listings:
                records = ["ok", str(len(listings[path]))]
                for filename in listings[path]:
                    records.extend(["file", filename, "1", "1700000000", "", "1"])
                return "\0".join([*records, ""]).encode()
            return body

    server = make_server(
        agent_homes=lambda prefix: [("claude", home)], incus_factory=FileIncus, agent_chat=False
    )
    summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(SID,))
    server.push(snapshot_of(repo_group("alpha", container("alpha-c", agent_status=(summary,)))))
    log_in_with_pin(page, server.url, server.pin.current)
    url = f"{server.url}/#/repos/alpha/sessions/claude/{SID}"
    page.goto(url)
    expect(page.get_by_role("link", name="First file", exact=True)).to_be_visible()
    return url


def test_artifact_preview_is_interactive_and_isolated(
    page: Page,
    browser_errors: BrowserErrors,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    html = b"""<button id="run" disabled>Run</button><p id="result">Waiting</p>
<script>
document.querySelector('#run').onclick = async () => {
  let parent = 'blocked';
  try { parent = window.parent.document.title; } catch (_) {}
  let storage = 'blocked';
  try { storage = localStorage.getItem('sentinel'); } catch (_) {}
  let network = 'blocked';
  try { await fetch('https://sentinel.invalid/probe'); network = 'allowed'; } catch (_) {}
  let api = 'blocked';
  try { await fetch('/api/preview-probe'); api = 'allowed'; } catch (_) {}
  document.querySelector('#result').textContent = [parent, storage, network, api].join(',');
};
document.querySelector('#run').disabled = false;
</script>"""
    browser_errors.expect("console", "violates the following Content Security Policy", at_least=1)
    browser_errors.expect("console", "Refused to connect", at_least=1)
    browser_errors.expect("csp", "connect-src blocked https://sentinel.invalid/probe")
    browser_errors.expect("csp", "connect-src blocked http://", at_least=1)
    attempts: list[str] = []

    def intercept(route: Route) -> None:
        attempts.append(route.request.url)
        route.abort()

    page.route("https://sentinel.invalid/**", intercept)
    page.route("**/api/preview-probe", intercept)
    open_files(page, make_server, tmp_path, monkeypatch, artifact=html)
    page.get_by_role("link", name="HTML source", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/demo.html", exact=True)
    expect(drawer.get_by_role("button", name="Source")).to_have_attribute("aria-pressed", "true")
    drawer.get_by_role("button", name="Close dialog").click()
    page.get_by_role("link", name="Artifact", exact=True).click()
    expect(drawer.get_by_role("button", name="Preview")).to_have_attribute("aria-pressed", "true")
    frame = drawer.frame_locator('iframe[title="HTML preview: demo.html"]:not([inert])')
    wait_for_animations(drawer)
    frame.get_by_role("button", name="Run").click()
    expect(frame.locator("#result")).to_have_text("blocked,blocked,blocked,blocked")
    assert attempts == []
    drawer.get_by_role("button", name="Refresh file").click()
    expect(frame.locator("#result")).to_have_text("Waiting")
    with page.expect_popup() as popup:
        drawer.get_by_role("link", name="Open in new tab").click()
    new_page = popup.value
    new_frame = new_page.frame_locator('iframe[title="HTML preview: demo.html"]')
    expect(new_frame.locator("#result")).to_have_text("Waiting")
    new_page.reload()
    expect(new_frame.locator("#result")).to_have_text("Waiting")


def test_multifile_artifact_runs_deferred_script_with_styles_images_and_font(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    font = Path(__file__).resolve().parents[1] / "website/assets/fonts/IBMPlexMono-Regular.woff2"
    image = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="13" height="7">'
        b'<rect width="13" height="7" fill="blue"/></svg>'
    )
    open_files(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        artifact=b"""<!doctype html><html><head>
        <link rel="stylesheet" href="assets/demo.css">
        <script defer src="assets/demo.js"></script>
        </head><body><button id="run">Run</button><p id="status">Waiting</p>
        <img src="assets/nested/icon.svg" alt="Demo icon"></body></html>""",
        assets={
            "assets/demo.css": b"""@font-face { font-family: DemoFont; src: url(fonts/demo.woff2); }
                #status { font-family: DemoFont; color: rgb(12, 34, 56);
                    background-image: url('nested/icon.svg'); }""",
            "assets/demo.js": b"""document.querySelector('#run').onclick = async () => {
                const font = await document.fonts.load('16px DemoFont');
                document.querySelector('#status').textContent = font[0]?.status || 'no font';
            };""",
            "assets/fonts/demo.woff2": font.read_bytes(),
            "assets/nested/icon.svg": image,
        },
    )
    page.get_by_role("link", name="Artifact", exact=True).click()
    frame = page.frame_locator('iframe[title="HTML preview: demo.html"]')
    status = frame.locator("#status")
    expect(status).to_have_css("color", "rgb(12, 34, 56)")
    background = status.evaluate("el => getComputedStyle(el).backgroundImage")
    assert background.startswith('url("data:image/svg+xml;base64,')
    expect(frame.get_by_role("img", name="Demo icon")).to_have_js_property("naturalWidth", 13)
    wait_for_animations(page.get_by_role("dialog"))
    frame.get_by_role("button", name="Run").click()
    expect(status).to_have_text("loaded")


def test_published_artifact_viewers_follow_only_complete_revisions(
    page: Page,
    browser_errors: BrowserErrors,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    directory = tmp_path / "published"
    directory.mkdir()
    entry = directory / "demo.html"
    script = directory / "demo.js"

    def write(label: str) -> None:
        entry.write_text(
            f'<h1>{label}</h1><p id="status"></p><script defer src="demo.js"></script>'
        )
        script.write_text(f'document.querySelector("#status").textContent = "{label} asset"')

    write("First")
    first = publish_artifact(entry)
    assert first.returncode == 0, first.stderr
    open_files(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        published_link=first.stdout.strip(),
        published_directory=directory,
    )

    def assert_view(viewer: Page, label: str) -> None:
        viewer.bring_to_front()
        frame = viewer.frame_locator('iframe[title="HTML preview: demo.html"]:visible')
        expect(frame.get_by_role("heading")).to_have_text(label, timeout=30_000)
        expect(frame.locator("#status")).to_have_text(f"{label} asset")

    # Install before the follower creates any timers; pause only for cleanup checks.
    page.clock.install()
    page.get_by_role("link", name="Open artifact", exact=True).click()
    drawer = page.get_by_role("dialog", name=str(entry), exact=True)
    assert_view(page, "First")
    original_files = set(directory.iterdir())
    # Pause an actual multi-file edit before the CLI publishes the new tree.
    entry.write_text('<h1>Second</h1><p id="status"></p><script defer src="demo.js"></script>')
    with page.expect_popup() as popup:
        drawer.get_by_role("link", name="Open in new tab").click()
    tab = popup.value
    assert_view(tab, "First")
    page.bring_to_front()
    assert_view(page, "First")
    entry.write_text('<h1>Staged</h1><p id="status"></p><script defer src="missing.js"></script>')

    def is_check(response: Response) -> bool:
        return response.url.endswith("/files/artifact/revision")

    with page.expect_response(is_check, timeout=16_000) as staged:
        failed = publish_artifact(entry)
        assert failed.returncode == 1, failed.stdout
    assert staged.value.ok
    assert staged.value.json()["revision"]
    assert_view(page, "First")
    assert_view(tab, "First")

    # A refused iframe still fires load; keep the prior working document.
    browser_errors.expect("console", "503 (Service Unavailable)", at_least=1)
    browser_errors.expect("console", "404 (Not Found)", times=2)
    frame_route = "**/api/artifact-frame/**"
    page.route(frame_route, lambda route: route.fulfill(status=503, body="Unavailable"), times=1)
    write("Second")
    second = publish_artifact(entry)
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    page.bring_to_front()
    expect(page.get_by_text("The previous preview is still open.")).to_be_visible(timeout=40_000)
    assert_view(page, "First")
    assert_view(tab, "Second")
    assert_view(page, "Second")

    # Hold a frame request after it was issued. Its entry and deferred script
    # must both remain pinned even if another publication completes meanwhile.
    delayed: list[Route] = []
    page.route(frame_route, lambda route: delayed.append(route), times=1)
    page.bring_to_front()
    with page.expect_request(lambda request: "/api/artifact-frame/" in request.url, timeout=40_000):
        write("Third")
        assert publish_artifact(entry).returncode == 0
    assert_view(page, "Second")
    write("Fourth")
    assert publish_artifact(entry).returncode == 0
    assert len(delayed) == 1
    delayed[0].continue_()
    assert_view(page, "Third")
    assert_view(page, "Fourth")
    assert_view(tab, "Fourth")

    # Replay an identical publish. Neither viewer should request a new frame.
    deliveries: list[str] = []
    for viewer in (page, tab):
        viewer.on(
            "request",
            lambda request: (
                deliveries.append(request.url) if "/api/artifact-frame/" in request.url else None
            ),
        )
    tab.bring_to_front()
    with tab.expect_response(is_check, timeout=16_000):
        assert publish_artifact(entry).returncode == 0
    assert_view(tab, "Fourth")
    assert deliveries == []

    def source_files() -> set[Path]:
        return {
            path
            for path in directory.iterdir()
            if not (path.name.startswith(".jailbee-artifact-") and path.name.endswith(".lock"))
        }

    assert source_files() == {
        path
        for path in original_files
        if not (path.name.startswith(".jailbee-artifact-") and path.name.endswith(".lock"))
    }

    page.bring_to_front()  # Arm a foreground check before disposal.
    drawer.get_by_role("button", name="Close dialog").click()
    # Count fetch calls as the fake clock fires, without waiting for a network round trip.
    page.evaluate("""() => {
        const fetch = window.fetch;
        window.previewChecksAfterClose = 0;
        window.fetch = (...args) => {
            if (String(args[0]).endsWith('/files/artifact/revision')) {
                window.previewChecksAfterClose++;
            }
            return fetch(...args);
        };
    }""")
    page.clock.fast_forward(32_000)
    assert page.evaluate("window.previewChecksAfterClose") == 0
    page.get_by_role("link", name="Artifact", exact=True).click()  # Unpublished live file.
    live = page.frame_locator('iframe[title="HTML preview: demo.html"]:visible')
    expect(live.get_by_text("Preview", exact=True)).to_be_visible()
    page.clock.fast_forward(12_000)
    assert page.evaluate("window.previewChecksAfterClose") == 0
    page.get_by_role("dialog").get_by_role("button", name="Close dialog").click()
    page.get_by_role("link", name="Open artifact", exact=True).click()
    assert_view(page, "Fourth")

    entry.unlink()  # Confirmed access loss for the displayed revision.
    for viewer in (page, tab):
        viewer.bring_to_front()
        expect(
            viewer.get_by_text(
                "The HTML file or one of its local assets is missing or unavailable."
            )
        ).to_be_visible(timeout=16_000)
        expect(viewer.locator('iframe[title="HTML preview: demo.html"]')).to_have_count(0)


def test_artifact_scripts_setting_disables_execution(
    page: Page,
    browser_errors: BrowserErrors,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    browser_errors.expect("console", "Blocked script execution", at_least=1)
    open_files(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        artifact=(
            b'<p id="status">Static</p><script>'
            b'document.querySelector("#status").textContent="Executed"</script>'
        ),
    )
    page.get_by_role("link", name="Artifact", exact=True).click()
    frame = page.frame_locator('iframe[title="HTML preview: demo.html"]:not([inert])')
    expect(frame.locator("#status")).to_have_text("Executed")
    preview_url = page.url
    settings_tab = page.context.new_page()
    settings_tab.goto(preview_url.partition("#")[0] + "#/settings")
    toggle = settings_tab.get_by_role("switch", name="Run scripts in HTML previews")
    expect(toggle).to_be_checked()
    toggle.click()
    expect(toggle).not_to_be_checked()
    expect(page.get_by_text("Scripts are off.")).to_be_visible()
    expect(frame.locator("#status")).to_have_text("Static")
    expect(page).to_have_url(preview_url)
    toggle.click()
    expect(toggle).to_be_checked()
    expect(frame.locator("#status")).to_have_text("Executed")
    expect(page).to_have_url(preview_url)
    settings_tab.close()


@pytest.mark.parametrize(
    ("width", "maximize"),
    [(1280, False), (1280, True), (390, False)],
    ids=["desktop", "desktop-maximized", "phone"],
)
def test_file_header_covers_drawer_and_ancestor_navigation(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
    maximize: bool,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    page.emulate_media(reduced_motion="reduce")
    open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    header = drawer.locator(".file-header")
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    if maximize:
        drawer.get_by_role("button", name="Maximize dialog").click()
    before = header.bounding_box()
    drawer.evaluate("el => el.scrollTop = 500")
    assert drawer.evaluate("el => el.scrollTop") > 0
    after = header.bounding_box()
    assert before is not None and after is not None
    assert abs(after["y"] - before["y"]) <= 2
    edges = header.evaluate(
        "el => { const h = el.getBoundingClientRect(), "
        "d = el.closest('[role=dialog]').getBoundingClientRect(); "
        "return [h.left - d.left, d.right - h.right] }"
    )
    assert all(abs(edge) <= 2 for edge in edges)
    drawer.get_by_role("navigation", name="File breadcrumb").get_by_role(
        "link", name="docs", exact=True
    ).click()
    expect(page.get_by_role("dialog", name=f"{ROOT}/docs", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_minimize_next_link_history_and_deep_link(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    width: int,
) -> None:
    # Touch-target sizes are unscaled CSS pixels; the scale has its own suite.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.set_viewport_size({"width": width, "height": 800})
    url = open_files(page, make_server, tmp_path, monkeypatch)
    reader_title = "Read files - c - alpha - JailBee"
    expect(page).to_have_title(reader_title)
    page.get_by_role("link", name="First file", exact=True).click()
    expect(page).to_have_title(f"one.md - {reader_title}")
    first = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(first).to_be_visible()
    for control in (
        first.get_by_role("navigation", name="File breadcrumb").get_by_role("button").all()
    ):
        box = control.bounding_box()
        # Transformed drawer coordinates can round just below the CSS minimum.
        expect(control).to_have_css("min-width", "44px")
        expect(control).to_have_css("min-height", "44px")
        assert box is not None and box["width"] >= 43.99 and box["height"] >= 43.99
    expect(first).to_have_attribute("data-placement", "sheet" if width == 390 else "drawer")
    expect(first).to_have_attribute("data-size", "maximized" if width == 390 else "normal")
    first.get_by_role("button", name="Minimize dialog").click()
    bar = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(bar).not_to_have_attribute("aria-modal", "true")
    page.get_by_role("link", name="Second file", exact=True).click()
    second = page.get_by_role("dialog", name=f"{ROOT}/docs/two.md", exact=True)
    # A docked desktop panel leaves the page usable; the phone sheet is modal.
    if width == 390:
        expect(second).to_have_attribute("aria-modal", "true")
    else:
        expect(second).not_to_have_attribute("aria-modal", "true")
    expect(second.locator('[data-line="42"]')).to_contain_class("file-line selected")
    expect(page).to_have_title(f"two.md - {reader_title}")
    page.go_back()
    expect(first).to_be_visible()
    expect(page).to_have_title(f"one.md - {reader_title}")
    page.go_back()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page).to_have_title(reader_title)
    page.go_forward()
    expect(first).to_be_visible()
    page.goto(url + "?" + urlencode({"file": f"{ROOT}/docs/two.md", "line": "42"}))
    expect(second).to_be_visible()
    expect(second.locator('[data-line="42"]')).to_contain_class("file-line selected")
    if width == 1280:
        second.get_by_role("button", name="Maximize dialog").click()
        expect(second).to_have_attribute("data-size", "maximized")
        page.reload()
        expect(second).to_have_attribute("data-size", "maximized")
    expect(page).to_have_title(f"two.md - {reader_title}")
    second.get_by_role("button", name="Close dialog").click()
    expect(page).to_have_title(reader_title)


def test_folder_rows_open_natively_and_full_page_header_stays_visible(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    drawer.get_by_role("link", name="docs", exact=True).click()
    folder = page.get_by_role("dialog", name=f"{ROOT}/docs", exact=True)
    row = folder.get_by_role("link", name="Open two.md")
    expect(row).to_be_visible()
    expect(row).to_have_attribute("href", f"/#/containers/alpha-c/files{ROOT}/docs/two.md")
    with page.context.expect_page() as tab:
        row.click(button="middle")
    new_page = tab.value
    expect(new_page.get_by_role("heading", name="File heading")).to_be_visible()
    expect(folder).to_be_visible()
    row.click()
    expect(page.get_by_role("dialog", name=f"{ROOT}/docs/two.md", exact=True)).to_be_visible()
    header = new_page.locator(".file-page-header")
    before = header.bounding_box()
    new_page.evaluate("window.scrollTo(0, 500)")
    assert new_page.evaluate("window.scrollY") > 0
    after = header.bounding_box()
    assert before is not None and after is not None
    assert abs(after["y"] - before["y"]) <= 2


def test_open_current_file_in_new_tab_keeps_drawer(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="Second file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/two.md", exact=True)
    expect(drawer.locator('[data-line="42"]')).to_be_visible()
    with page.expect_popup() as popup:
        drawer.get_by_role("link", name="Open in new tab").click()
    new_page = popup.value
    expect(new_page.locator('[data-line="42"]')).to_be_visible()
    expect(drawer).to_be_visible()


def test_eink_file_pages_preserve_transcript_and_restore_scroll(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    open_files(page, make_server, tmp_path, monkeypatch)
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    page.get_by_role("link", name="First file", exact=True).click()
    drawer = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    expect(drawer.get_by_role("heading", name="File heading")).to_be_visible()
    transcript_y = page.evaluate("window.scrollY")
    drawer.get_by_role("button", name="Next file page").click()
    page.wait_for_function(
        "() => document.querySelector('[role=dialog]:not([data-size=minimized])').scrollTop > 0"
    )
    first_page_y = drawer.evaluate("el => el.scrollTop")
    drawer.press("PageDown")
    assert drawer.evaluate("el => el.scrollTop") > first_page_y
    drawer.press("PageUp")
    assert abs(drawer.evaluate("el => el.scrollTop") - first_page_y) < 2
    drawer.get_by_role("button", name="Minimize dialog").click()
    page.get_by_role("button", name="Restore dialog", exact=True).click()
    expect(drawer).to_have_attribute("data-size", "normal")
    assert abs(drawer.evaluate("el => el.scrollTop") - first_page_y) < 2
    drawer.get_by_role("button", name="Close dialog").click()
    assert abs(page.evaluate("window.scrollY") - transcript_y) < 2


def test_arrow_steps_replace_history_but_leave_selected_text_alone(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    url = open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First file", exact=True).click()
    first = page.get_by_role("dialog", name=f"{ROOT}/docs/one.md", exact=True)
    next_file = first.get_by_role("button", name="Next file", exact=True)
    expect(next_file).to_be_enabled()
    next_file.focus()
    first.get_by_role("heading", name="File heading").evaluate(
        "el => getSelection().selectAllChildren(el)"
    )
    event_consumed = next_file.evaluate(
        "el => !el.dispatchEvent(new KeyboardEvent('keydown', "
        "{key: 'ArrowRight', bubbles: true, cancelable: true}))"
    )
    assert not event_consumed
    expect(first).to_be_visible()
    page.evaluate("getSelection().removeAllRanges()")
    page.keyboard.press("Enter")
    second = page.get_by_role("dialog", name=f"{ROOT}/docs/two.md", exact=True)
    expect(second.get_by_role("heading", name="File heading")).to_be_visible()
    expect(second.get_by_role("button", name="Next file", exact=True)).to_be_focused()
    page.keyboard.press("ArrowRight")
    last = page.get_by_role("dialog", name=f"{ROOT}/docs/zzz.md", exact=True)
    expect(last.get_by_role("heading", name="File heading")).to_be_visible()
    expect(last.get_by_role("button", name="Next file", exact=True)).to_be_disabled()
    page.keyboard.press("ArrowLeft")
    expect(second.get_by_role("heading", name="File heading")).to_be_visible()
    page.go_back()
    expect(page).to_have_url(url)
    expect(first).not_to_be_visible()


def test_direct_file_step_keeps_focus_and_reuses_the_listing(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    session_url = open_files(page, make_server, tmp_path, monkeypatch)
    files_url = session_url.split("#")[0] + f"#/containers/alpha-c/files{ROOT}/docs/"
    listing_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            listing_requests.append(request.url)
            if f"path={ROOT.replace('/', '%2F')}%2Fdocs&" in request.url
            else None
        ),
    )
    page.goto(files_url + "one.md")
    next_file = page.get_by_role("button", name="Next file", exact=True)
    expect(next_file).to_be_enabled()
    next_file.focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(files_url + "two.md")
    expect(page.get_by_text("2 / 3", exact=True)).to_be_visible()
    expect(next_file).to_be_focused()
    assert len(listing_requests) == 1
    page.keyboard.press("Enter")
    expect(page).to_have_url(files_url + "zzz.md")
    expect(next_file).to_be_disabled()
    page.keyboard.press("ArrowLeft")
    expect(page).to_have_url(files_url + "two.md")
    expect(page.get_by_text("2 / 3", exact=True)).to_be_visible()
    assert len(listing_requests) == 1


def test_swipe_steps_between_images_in_the_phone_drawer(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    open_files(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("link", name="First image", exact=True).click()
    first = page.get_by_role("dialog", name=f"{ROOT}/images/one.svg", exact=True)
    expect(first.get_by_role("button", name="Next file", exact=True)).to_be_enabled()
    image = first.get_by_role("img", name=f"{ROOT}/images/one.svg", exact=True)
    expect(image).to_have_js_property("complete", True)
    expect(image).to_have_css("touch-action", "pan-y pinch-zoom")
    # Lifting either finger of a pinch must not be interpreted as a swipe.
    image.evaluate("""el => {
        for (const [type, pointerId, clientX] of [
            ['pointerdown', 1, 200], ['pointerdown', 2, 180],
            ['pointerup', 2, 80], ['pointerup', 1, 100],
        ]) el.dispatchEvent(new PointerEvent(type, {
            pointerType: 'touch', pointerId, clientX, isPrimary: pointerId === 1,
        }));
    }""")
    expect(first).to_be_visible()
    box = image.bounding_box()
    assert box is not None and box["width"] >= 180
    try:
        x, y = box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2
        for kind, points in (
            ("touchStart", [{"x": x, "y": y}]),
            ("touchMove", [{"x": x - 65, "y": y}]),
            ("touchMove", [{"x": x - 125, "y": y}]),
            ("touchEnd", []),
        ):
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
        expect(page.get_by_role("img", name=f"{ROOT}/images/two.svg", exact=True)).to_be_visible()
    finally:
        cdp.detach()
