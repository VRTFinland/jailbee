"""The screen lock over HTTP (#206 tickets 01, 02): turning it on, Lock now,
unlocking, the 423 every other route answers while locked, and wrong PINs."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.artifact_frames import Frame, SourceAccess
from jailbee.web.auth import PinHolder
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence

PUBLIC = {
    ("GET", "/api/mode"),
    ("GET", "/api/auth/methods"),
    ("POST", "/api/auth"),
    ("POST", "/api/auth/fido2/begin"),
}
"""Routes answered without a session at all."""

ALLOWED_WHILE_LOCKED = {
    ("GET", "/api/session/lock"),
    ("POST", "/api/session/lock/unlock"),
    ("POST", "/api/logout"),
}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def pin() -> PinHolder:
    return PinHolder(generate=pin_sequence())


def _client(clock: FakeClock, pin: PinHolder, *, auth_enabled: bool = True) -> TestClient:
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        auth_enabled=auth_enabled,
        snapshot_wait_seconds=0.0,
    )
    return TestClient(create_app(deps), base_url="http://127.0.0.1")


@pytest.fixture
def client(clock: FakeClock, pin: PinHolder) -> TestClient:
    return _client(clock, pin)


def login(client: TestClient, pin: PinHolder, device: str = "tablet") -> dict[str, str]:
    response = client.post(
        "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": device}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def turn_on(client: TestClient, auth: dict[str, str], pin: str = "2468", idle: int = 600) -> Any:
    return client.post("/api/session/lock", json={"pin": pin, "idle_seconds": idle}, headers=auth)


def locked_session(client: TestClient, pin: PinHolder) -> dict[str, str]:
    auth = login(client, pin)
    assert turn_on(client, auth).status_code == 200
    assert client.post("/api/session/lock/now", headers=auth).status_code == 200
    return auth


def test_a_new_session_has_no_lock(client: TestClient, pin: PinHolder) -> None:
    auth = login(client, pin)

    status = client.get("/api/session/lock", headers=auth)

    assert status.status_code == 200
    assert status.json()["state"] == "none"


def test_turning_the_lock_on_reports_it_unlocked_with_its_idle_time(
    client: TestClient, pin: PinHolder
) -> None:
    auth = login(client, pin)

    response = turn_on(client, auth, idle=1800)

    assert response.status_code == 200
    status = client.get("/api/session/lock", headers=auth).json()
    assert (status["state"], status["idle_seconds"]) == ("unlocked", 1800)
    assert client.get("/api/session", headers=auth).status_code == 200


def test_lock_now_then_the_right_pin_restores_access(client: TestClient, pin: PinHolder) -> None:
    auth = locked_session(client, pin)

    assert client.get("/api/session", headers=auth).status_code == 423
    status = client.get("/api/session/lock", headers=auth).json()
    assert status["state"] == "locked"
    assert status["device_name"] == "tablet"

    unlocked = client.post("/api/session/lock/unlock", json={"pin": "2468"}, headers=auth)

    assert unlocked.status_code == 200
    assert client.get("/api/session", headers=auth).status_code == 200
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "unlocked"


def test_a_wrong_pin_is_refused_without_logging_out(client: TestClient, pin: PinHolder) -> None:
    auth = locked_session(client, pin)

    wrong = client.post("/api/session/lock/unlock", json={"pin": "1357"}, headers=auth)

    assert wrong.status_code == 403
    assert wrong.json()["detail"] == "wrong_pin"
    assert "1357" not in wrong.text and "2468" not in wrong.text
    assert client.get("/api/session", headers=auth).status_code == 423
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "locked"


def test_locking_one_session_leaves_the_others_open(client: TestClient, pin: PinHolder) -> None:
    locked_session(client, pin)
    other = login(client, pin, device="laptop")

    assert client.get("/api/session", headers=other).status_code == 200


def _call(client: TestClient, method: str, path: str, auth: dict[str, str]) -> Any:
    concrete = re.sub(r"\{[^}]+\}", "x", path)
    body: dict[str, Any] = {}
    if path == "/api/containers/{name}/files/artifact/revision":
        body = {
            "path": "report.html",
            "scripts": False,
            "revision": "0" * 64,
            "proof": "0" * 64,
            "dependencies": [],
        }
    return client.request(method, concrete, headers=auth, json=body)


def _flatten(routes: list[Any]) -> list[APIRoute]:
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        # FastAPI keeps an included router as one entry wrapping the original.
        included = getattr(route, "original_router", None)
        if included is not None:
            found.extend(_flatten(included.routes))
    return found


def _api_routes(client: TestClient) -> list[tuple[str, str]]:
    app: Any = client.app
    routes = [
        (method, route.path) for route in _flatten(app.routes) for method in sorted(route.methods)
    ]
    assert len(routes) > 20, "the app's routes were not found"
    return routes


# Authenticated by a one-use ticket, not the bearer header. Each refuses the ticket
# of a locked session: `test_frame_ticket_is_refused_when_its_session_is_locked` and
# `test_web_downloads.test_redeeming_repeats_every_check` (both download routes use
# the same `redeem_ticket`).
BY_TICKET = {
    ("GET", "/api/artifact-frame/{mode}/{key}"),
    ("GET", "/api/containers/{name}/files/download"),
    ("GET", "/api/repos/{prefix}/sessions/{agent}/{session_id}/attachments/download"),
}


def test_every_route_but_the_allowlist_answers_423_while_locked(
    client: TestClient, pin: PinHolder
) -> None:
    auth = locked_session(client, pin)

    refused = []
    for method, path in _api_routes(client):
        if (method, path) in PUBLIC | ALLOWED_WHILE_LOCKED:
            continue
        if (method, path) in BY_TICKET:
            continue
        response = _call(client, method, path, auth)
        if response.status_code != 423 or response.json() != {"detail": "locked"}:
            refused.append((method, path, response.status_code))
    assert refused == []
    # Nothing on the way unlocked the session.
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "locked"


def test_frame_ticket_is_refused_when_its_session_is_locked(
    client: TestClient, pin: PinHolder, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unexpected_scope(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("a locked frame must not reach scope validation")

    monkeypatch.setattr("jailbee.web.routes.file_routes._artifact_scope", unexpected_scope)
    auth = login(client, pin)
    token = auth["Authorization"].removeprefix("Bearer ")
    frame = Frame(
        "<p>private</p>",
        token,
        False,
        clock.monotonic() + 30,
        "x",
        None,
        None,
        None,
        "repo",
        "/repo",
        SourceAccess("report.html", (), 1000, 1000),
    )
    key = client.app.state.web.artifact_frames.issue(frame, clock.monotonic)
    assert key is not None
    assert turn_on(client, auth).status_code == 200
    assert client.post("/api/session/lock/now", headers=auth).status_code == 200

    response = client.get(f"/api/artifact-frame/static/{key}", headers={"Sec-Fetch-Dest": "iframe"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found"}}
    assert "private" not in response.text


def test_the_allowlist_works_while_locked(client: TestClient, pin: PinHolder) -> None:
    auth = locked_session(client, pin)

    assert client.get("/api/session/lock", headers=auth).status_code == 200
    assert (
        client.post("/api/session/lock/unlock", json={"pin": "1357"}, headers=auth).status_code
        == 403
    )
    assert client.post("/api/logout", headers=auth).status_code == 200
    assert client.get("/api/session/lock", headers=auth).json() == SIGNED_OUT


def test_an_unlocked_session_reaches_the_routes_as_before(
    client: TestClient, pin: PinHolder
) -> None:
    auth = login(client, pin)
    assert turn_on(client, auth).status_code == 200

    assert client.get("/api/session", headers=auth).status_code == 200
    assert client.get("/api/session/notifications", headers=auth).status_code == 200


SIGNED_OUT = {"state": "signed_out", "idle_seconds": None, "forced": False, "device_name": ""}


def test_lock_status_answers_a_stale_token_as_signed_out(client: TestClient) -> None:
    """A reload with a revoked token asks the lock status first: answering 200
    instead of 401 keeps the browser console clean, and says no more than a 401."""
    for headers in ({"Authorization": "Bearer nope"}, {}):
        response = client.get("/api/session/lock", headers=headers)

        assert response.status_code == 200
        assert response.json() == SIGNED_OUT


def test_lock_endpoints_need_a_session(client: TestClient) -> None:
    nobody = {"Authorization": "Bearer nope"}

    assert client.post("/api/session/lock/now", headers=nobody).status_code == 401
    assert (
        client.post("/api/session/lock/unlock", json={"pin": "2468"}, headers=nobody).status_code
        == 401
    )
    assert turn_on(client, nobody).status_code == 401


def test_a_lock_cannot_be_turned_on_twice(client: TestClient, pin: PinHolder) -> None:
    auth = login(client, pin)
    assert turn_on(client, auth).status_code == 200

    again = turn_on(client, auth, pin="1111")

    assert again.status_code == 409
    client.post("/api/session/lock/now", headers=auth)
    ok = client.post("/api/session/lock/unlock", json={"pin": "2468"}, headers=auth)
    assert ok.status_code == 200


def test_lock_now_and_unlock_need_a_lock(client: TestClient, pin: PinHolder) -> None:
    auth = login(client, pin)

    assert client.post("/api/session/lock/now", headers=auth).status_code == 409
    response = client.post("/api/session/lock/unlock", json={"pin": "2468"}, headers=auth)
    assert response.status_code == 409
    assert client.get("/api/session", headers=auth).status_code == 200


@pytest.mark.parametrize("bad", ["123", "1234567890123", "12a4", ""])
def test_a_malformed_pin_is_refused_without_echoing_it(
    client: TestClient, pin: PinHolder, bad: str
) -> None:
    auth = login(client, pin)

    response = turn_on(client, auth, pin=bad)

    assert response.status_code == 422
    if bad:
        assert bad not in response.text
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "none"


@pytest.mark.parametrize("idle", [0, 120, 7200])
def test_an_idle_time_outside_the_choices_is_refused(
    client: TestClient, pin: PinHolder, idle: int
) -> None:
    auth = login(client, pin)

    assert turn_on(client, auth, idle=idle).status_code == 422
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "none"


def test_no_lock_endpoint_returns_the_pin_or_its_hash(client: TestClient, pin: PinHolder) -> None:
    auth = login(client, pin)
    bodies = [turn_on(client, auth, pin="97531").text]
    bodies.append(client.get("/api/session/lock", headers=auth).text)
    bodies.append(client.post("/api/session/lock/now", headers=auth).text)
    bodies.append(client.get("/api/session/lock", headers=auth).text)
    bodies.append(client.post("/api/session/lock/unlock", json={"pin": "97531"}, headers=auth).text)
    bodies.append(client.get("/api/session", headers=auth).text)

    for body in bodies:
        assert "97531" not in body
        assert "scrypt" not in body


def test_with_login_off_the_lock_endpoints_refuse(clock: FakeClock, pin: PinHolder) -> None:
    client = _client(clock, pin, auth_enabled=False)

    assert client.get("/api/session/lock").status_code == 409
    assert turn_on(client, {}).status_code == 409
    assert client.post("/api/session/lock/now").status_code == 409
    assert client.post("/api/session/lock/unlock", json={"pin": "2468"}).status_code == 409
    assert client.get("/api/session").status_code == 200


# --- wrong PINs (#206 ticket 02) ------------------------------------------


def unlock(client: TestClient, auth: dict[str, str], pin: str = "1357") -> Any:
    return client.post("/api/session/lock/unlock", json={"pin": pin}, headers=auth)


def test_a_wrong_pin_reports_attempts_remaining_and_the_wait(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    auth = locked_session(client, pin)

    first = unlock(client, auth).json()
    second = unlock(client, auth).json()

    assert (first["attempts_remaining"], first["retry_after"]) == (4, 0.0)
    assert second["attempts_remaining"] == 3
    assert second["retry_after"] > 0


def test_a_try_during_the_wait_is_refused_with_429_and_not_checked(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    auth = locked_session(client, pin)
    unlock(client, auth)
    wait = unlock(client, auth).json()["retry_after"]

    early = unlock(client, auth, "2468")

    assert early.status_code == 429
    body = early.json()
    assert (body["detail"], body["attempts_remaining"]) == ("backoff", 3)
    assert 0 < body["retry_after"] <= wait
    assert int(early.headers["Retry-After"]) >= 1
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "locked"
    clock.advance(timedelta(seconds=wait))
    assert unlock(client, auth, "2468").status_code == 200


def test_the_fifth_wrong_pin_logs_the_device_out(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    auth = locked_session(client, pin)
    for _ in range(4):
        wait = unlock(client, auth).json()["retry_after"]
        clock.advance(timedelta(seconds=wait + 1))

    fifth = unlock(client, auth)

    assert fifth.status_code == 401
    assert fifth.json()["detail"] == "lock_revoked"
    assert client.get("/api/session/lock", headers=auth).json() == SIGNED_OUT
    assert client.get("/api/session", headers=auth).status_code == 401
    assert unlock(client, auth, "2468").status_code == 401


def _last_activity(login_token: str) -> Any:
    from sqlmodel import Session, select

    from jailbee.db.models import WebSession
    from jailbee.web.auth import token_hash

    with Session(get_engine()) as s:
        row = s.exec(
            select(WebSession).where(WebSession.token_hash == token_hash(login_token))
        ).one()
        return row.lock_last_activity_at


def test_only_the_activity_endpoint_moves_the_idle_time(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    from datetime import timedelta

    auth = login(client, pin)
    assert turn_on(client, auth, idle=600).status_code == 200
    token = auth["Authorization"].removeprefix("Bearer ")
    started = _last_activity(token)

    clock.advance(timedelta(seconds=400))
    for path in ("/api/session", "/api/session/lock", "/api/mode"):
        assert client.get(path, headers=auth).status_code == 200
    assert _last_activity(token) == started

    reported = client.post("/api/session/lock/activity", headers=auth)
    assert reported.status_code == 200
    assert reported.json()["state"] == "unlocked"
    assert _last_activity(token) == started + timedelta(seconds=400)

    clock.advance(timedelta(seconds=400))
    assert client.get("/api/session", headers=auth).status_code == 200


def test_ordinary_requests_do_not_keep_an_idle_session_awake(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    from datetime import timedelta

    auth = login(client, pin)
    assert turn_on(client, auth, idle=60).status_code == 200

    for _ in range(3):
        clock.advance(timedelta(seconds=30))
        client.get("/api/session/lock", headers=auth)

    assert client.get("/api/session", headers=auth).status_code == 423
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "locked"


def test_activity_cannot_unlock_a_locked_session(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    from datetime import timedelta

    auth = login(client, pin)
    assert turn_on(client, auth, idle=60).status_code == 200
    clock.advance(timedelta(seconds=61))

    reported = client.post("/api/session/lock/activity", headers=auth)

    assert reported.status_code == 423
    assert client.get("/api/session/lock", headers=auth).json()["state"] == "locked"


def test_activity_on_a_session_without_a_lock_is_harmless(
    client: TestClient, pin: PinHolder
) -> None:
    auth = login(client, pin)

    reported = client.post("/api/session/lock/activity", headers=auth)

    assert reported.status_code == 200
    assert reported.json()["state"] == "none"


# --- change and remove (#206 ticket 05) -----------------------------------


def change(client: TestClient, auth: dict[str, str], current: str = "2468", **body: Any) -> Any:
    return client.post(
        "/api/session/lock/change", json={"current_pin": current, **body}, headers=auth
    )


def remove(client: TestClient, auth: dict[str, str], current: str = "2468") -> Any:
    return client.post("/api/session/lock/remove", json={"current_pin": current}, headers=auth)


def open_session(client: TestClient, pin: PinHolder) -> dict[str, str]:
    auth = login(client, pin)
    assert turn_on(client, auth).status_code == 200
    return auth


def test_change_answers_the_new_status_and_the_new_pin_works(
    client: TestClient, pin: PinHolder
) -> None:
    auth = open_session(client, pin)

    response = change(client, auth, new_pin="9753", idle_seconds=1800)

    assert response.status_code == 200
    assert (response.json()["state"], response.json()["idle_seconds"]) == ("unlocked", 1800)
    assert "9753" not in response.text and "2468" not in response.text
    assert client.post("/api/session/lock/now", headers=auth).status_code == 200
    assert unlock(client, auth, "2468").status_code == 403
    assert unlock(client, auth, "9753").status_code == 200


def test_change_with_a_wrong_current_pin_is_403_with_counts(
    client: TestClient, pin: PinHolder
) -> None:
    auth = open_session(client, pin)

    response = change(client, auth, "1357", new_pin="9753")

    assert response.status_code == 403
    body = response.json()
    assert (body["detail"], body["attempts_remaining"], body["retry_after"]) == (
        "wrong_pin",
        4,
        0.0,
    )
    assert "1357" not in response.text and "9753" not in response.text
    assert client.get("/api/session/lock", headers=auth).json()["idle_seconds"] == 600


def test_change_and_remove_during_the_wait_are_429_and_not_checked(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    auth = open_session(client, pin)
    change(client, auth, "1357", idle_seconds=60)
    wait = change(client, auth, "1357", idle_seconds=60).json()["retry_after"]

    early_change = change(client, auth, idle_seconds=60)
    early_remove = remove(client, auth)

    for early in (early_change, early_remove):
        assert early.status_code == 429
        assert early.json()["detail"] == "backoff"
        assert int(early.headers["Retry-After"]) >= 1
    assert client.get("/api/session/lock", headers=auth).json()["idle_seconds"] == 600
    clock.advance(timedelta(seconds=wait))
    assert remove(client, auth).status_code == 200


def test_the_fifth_wrong_current_pin_in_change_or_remove_logs_the_device_out(
    client: TestClient, pin: PinHolder, clock: FakeClock
) -> None:
    auth = open_session(client, pin)
    for form in (change, remove, change, remove):
        kwargs = {"idle_seconds": 60} if form is change else {}
        wait = form(client, auth, "1357", **kwargs).json()["retry_after"]
        clock.advance(timedelta(seconds=wait + 1))

    fifth = change(client, auth, "1357", idle_seconds=60)

    assert fifth.status_code == 401
    assert fifth.json()["detail"] == "lock_revoked"
    assert client.get("/api/session", headers=auth).status_code == 401


def test_remove_turns_the_lock_off(client: TestClient, pin: PinHolder) -> None:
    auth = open_session(client, pin)

    response = remove(client, auth)

    assert response.status_code == 200
    assert response.json()["state"] == "none"
    assert client.post("/api/session/lock/now", headers=auth).status_code == 409


def test_change_and_remove_are_refused_while_locked_and_without_a_lock(
    client: TestClient, pin: PinHolder
) -> None:
    plain = login(client, pin, "plain")
    assert change(client, plain, idle_seconds=60).status_code == 409
    assert remove(client, plain).status_code == 409

    locked = locked_session(client, pin)
    assert change(client, locked, idle_seconds=60).status_code == 423
    assert remove(client, locked).status_code == 423


def test_a_malformed_change_is_422_and_does_not_echo_the_input(
    client: TestClient, pin: PinHolder
) -> None:
    auth = open_session(client, pin)

    for body in ({"new_pin": "12ab"}, {"idle_seconds": 7}, {}):
        response = change(client, auth, "2468", **body)
        assert response.status_code == 422
        assert "12ab" not in response.text and "2468" not in response.text


def test_change_and_remove_need_login_and_a_session(client: TestClient) -> None:
    assert client.post("/api/session/lock/change", json={"current_pin": "2468"}).status_code == 401
    assert client.post("/api/session/lock/remove", json={"current_pin": "2468"}).status_code == 401


def test_with_login_off_every_lock_route_answers_409(clock: FakeClock, pin: PinHolder) -> None:
    off = _client(clock, pin, auth_enabled=False)
    paths = [(m, p) for m, p in _api_routes(off) if p.startswith("/api/session/lock")]
    bodies = {
        "/api/session/lock": {"pin": "2468"},
        "/api/session/lock/unlock": {"pin": "2468"},
        "/api/session/lock/change": {"current_pin": "2468", "idle_seconds": 60},
        "/api/session/lock/remove": {"current_pin": "2468"},
    }
    assert ("POST", "/api/session/lock/activity") in paths
    for method, path in paths:
        response = off.request(method, path, json=bodies.get(path))
        assert response.status_code == 409, (method, path, response.text)


SECRET_PIN = "97531"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/session/lock", {"pin": 97531}),
        ("/api/session/lock", {"pin": SECRET_PIN, "idle_seconds": "x"}),
        ("/api/session/lock", {"pin": SECRET_PIN, "extra": 1}),
        ("/api/session/lock", {"idle_seconds": SECRET_PIN}),
        ("/api/session/lock/unlock", {"pin": 97531}),
        ("/api/session/lock/unlock", {"pin": SECRET_PIN, "extra": 1}),
        ("/api/session/lock/unlock", {"pinn": SECRET_PIN}),
        ("/api/session/lock/change", {"current_pin": 97531, "new_pin": "1111"}),
        ("/api/session/lock/change", {"current_pin": "1111", "new_pin": 97531}),
        ("/api/session/lock/change", {"new_pin": SECRET_PIN}),
        ("/api/session/lock/change", {"current_pin": SECRET_PIN, "extra": 1}),
        ("/api/session/lock/change", {"current_pin": SECRET_PIN, "idle_seconds": [1]}),
        ("/api/session/lock/remove", {"current_pin": 97531}),
        ("/api/session/lock/remove", {"current_pin": SECRET_PIN, "extra": 1}),
        ("/api/session/lock/remove", {"pin": SECRET_PIN}),
        ("/api/session/lock/remove", [SECRET_PIN]),
        ("/api/session/lock/unlock", SECRET_PIN),
    ],
)
def test_a_request_body_that_does_not_validate_never_echoes_a_pin(
    client: TestClient, pin: PinHolder, path: str, body: Any
) -> None:
    auth = login(client, pin)
    if path != "/api/session/lock":
        assert turn_on(client, auth, pin="2468").status_code == 200

    response = client.post(path, json=body, headers=auth)

    assert response.status_code == 422, response.text
    assert SECRET_PIN not in response.text
    assert "2468" not in response.text
    assert "1111" not in response.text
