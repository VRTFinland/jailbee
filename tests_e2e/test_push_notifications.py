"""Service-worker push through Chrome's local harness, never provider enrollment."""

import json
import time
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_worker_push_shows_tag_and_click_opens_session(
    make_server: Callable[..., E2EServer],
    page: Page,
    tmp_path: Path,
) -> None:
    session_id = "44444444-4444-4444-8444-444444444444"
    home = tmp_path / "agent-home"
    project = home / "projects" / "-repos-alpha"
    project.mkdir(parents=True)
    (project / f"{session_id}.jsonl").write_text(
        json.dumps(
            {
                "uuid": "prompt",
                "sessionId": session_id,
                "timestamp": "2026-11-28T00:00:00Z",
                "type": "user",
                "message": {"role": "user", "content": "Push target session"},
            }
        )
        + "\n"
    )
    homes = {"alpha": [("claude", home)]}
    server = make_server(agent_homes=homes.get)
    server.push(snapshot_of(repo_group("alpha", container("alpha-one"))))
    page.context.grant_permissions(["notifications"], origin=server.url)
    # Deny actual enrollment in addition to avoiding subscribe() in this harness.
    page.add_init_script(
        "PushManager.prototype.subscribe = () => "
        "Promise.reject(new Error('No provider enrollment in tests'))"
    )
    log_in_with_pin(page, server.url, server.pin.current)
    with page.context.expect_event("serviceworker") as started:
        page.evaluate("navigator.serviceWorker.register('./notification-worker.js', {scope:'./'})")
    worker = started.value
    page.evaluate("navigator.serviceWorker.ready")
    # Headless Chrome reports every tab visible. Override only the platform
    # visibility boundary in the worker, leaving push/show/click APIs real.
    worker.evaluate("""() => {
        // Record what the real push handler shows: headless Chrome may close
        // a displayed notification before getNotifications() reads it back.
        const show = self.registration.showNotification.bind(self.registration);
        self.__shown = [];
        self.registration.showNotification = (title, options) => {
            self.__shown.push({title, options});
            return show(title, options);
        };
        const match = self.clients.matchAll.bind(self.clients);
        self.clients.matchAll = async options => (await match(options)).map(client =>
            ({visibilityState:'hidden', url:client.url,
              navigate:client.navigate.bind(client), focus:client.focus.bind(client)}));
    }""")
    cdp = page.context.new_cdp_session(page)
    registrations = []
    cdp.on(
        "ServiceWorker.workerRegistrationUpdated",
        lambda data: registrations.extend(data["registrations"]),
    )
    cdp.send("ServiceWorker.enable")
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    # Registration events are delivered with the enable response in Chrome.
    registration = next(item for item in registrations if item["scopeURL"] == server.url + "/")
    cdp.send(
        "ServiceWorker.deliverPushMessage",
        {
            "origin": server.url,
            "registrationId": registration["registrationId"],
            "data": json.dumps(
                {
                    "kind": "notification",
                    "tag": "waiting:s",
                    "title": "Needs input",
                    "body": "Ready",
                    "url": f"./#/repos/alpha/sessions/claude/{session_id}",
                }
            ),
        },
    )
    deadline = time.monotonic() + 10
    while not (shown := worker.evaluate("() => self.__shown")):
        assert time.monotonic() < deadline, "the worker showed no notification"
        time.sleep(0.05)
    assert len(shown) == 1
    assert shown[0]["title"] == "Needs input"
    assert shown[0]["options"]["tag"] == "waiting:s"
    assert shown[0]["options"]["body"] == "Ready"
    # Drive the worker's real click handler with the data it attached.
    worker.evaluate("""() => {
        const event = new ExtendableEvent('notificationclick');
        const [{options}] = self.__shown;
        Object.defineProperty(event, 'notification', {
            value: {tag: options.tag, data: options.data, close() {}},
        });
        self.dispatchEvent(event);
    }""")
    expect(page).to_have_url(server.url + f"/#/repos/alpha/sessions/claude/{session_id}")
    expect(page.get_by_role("heading", name="Push target session", exact=True)).to_be_visible()
    cdp.detach()
