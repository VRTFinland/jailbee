"""StateServer over a real unix socket, with a fake gatherer."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jailbee.dashboard.model import RepoGroup
from jailbee.global_config import GlobalConfig
from jailbee.state_service import paths
from jailbee.state_service.protocol import (
    PROTOCOL,
    Active,
    GatherError,
    Hello,
    Refresh,
    Shutdown,
    Snapshot,
    decode,
    encode,
)
from jailbee.state_service.server import StateServer, run_service
from tests.load_env import scaled

T0 = datetime(2026, 10, 4, tzinfo=UTC)


class FakeGatherer:
    """Gathers whenever asked to: on every tick with an active client or a refresh."""

    def __init__(self, fail_on: int | None = None, once: bool = False):
        self.once = once  # only the first gather yields a snapshot
        self.calls: list[tuple[bool, bool, tuple[Path, ...]]] = []
        self.seq = 0
        self.fasts: list[bool] = []
        self.fail_on = fail_on

    def quota_requested(self):
        pass

    def take_notifications(self):  # no notification spool
        return []

    def tick(self, *, active, refresh, roots, fast=False):
        self.calls.append((active, refresh, tuple(roots)))
        self.fasts.append(fast)
        if not (active or refresh):
            return None
        if self.once and self.seq:
            return None
        self.seq += 1
        if self.seq == self.fail_on:
            return GatherError("boom", self.seq)
        return Snapshot(self.seq, T0, True, [RepoGroup(f"g{self.seq}", None, None, [])])


def wait_until(predicate, what: str, timeout: float | None = None) -> None:
    deadline = time.monotonic() + (scaled(5.0) if timeout is None else timeout)
    while not predicate():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


# Everything a test opens, closed by `reap_servers` so no thread or socket
# outlives its test (leaked fds push the suite towards select()'s 1024 limit).
_LIVE_CONNS: list[Conn] = []
_LIVE_SERVERS: list[tuple[StateServer, threading.Thread]] = []


def track_server(server: StateServer, thread: threading.Thread) -> None:
    _LIVE_SERVERS.append((server, thread))


@pytest.fixture(autouse=True)
def reap_servers():
    yield
    for conn in _LIVE_CONNS:
        conn.close()
    _LIVE_CONNS.clear()
    for server, _thread in _LIVE_SERVERS:
        server._stopping = True  # noticed within one TICK_SECONDS
    for _server, thread in _LIVE_SERVERS:
        thread.join(timeout=5)
        assert not thread.is_alive(), "a test server outlived its test"
    _LIVE_SERVERS.clear()


class Running:
    """A StateServer on its own event loop thread."""

    def __init__(self, gatherer, path, **kw):
        self.path = path
        self.server = StateServer(gatherer, version="v1", **kw)
        self.thread = threading.Thread(
            target=lambda: asyncio.run(self.server.serve(path)), daemon=True
        )
        self.thread.start()
        track_server(self.server, self.thread)
        wait_until(self._socket_accepts_connections, "the server to listen")

    def _socket_accepts_connections(self) -> bool:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(scaled(0.1))
                probe.connect(str(self.path))
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        return True


def test_running_waits_until_socket_listens(sock_path, monkeypatch):
    listen_entered = threading.Event()
    release_listen = threading.Event()
    readiness_checked = threading.Event()
    readiness_results = []
    running_instances = []
    startup_errors = []
    original_listen = socket.socket.listen
    original_wait_until = wait_until

    def gated_listen(sock, backlog):
        if sock.family == socket.AF_UNIX and sock.getsockname() == str(sock_path):
            listen_entered.set()
            if not release_listen.wait(timeout=10):
                raise TimeoutError("timed out waiting to release the listen gate")
        return original_listen(sock, backlog)

    def observe_wait_until(predicate, what, timeout=5.0):
        if what == "the server to listen":

            def observed_predicate():
                if not listen_entered.wait(timeout=5):
                    raise AssertionError("the server never reached the listen gate")
                result = predicate()
                readiness_results.append(result)
                readiness_checked.set()
                return result

            return original_wait_until(observed_predicate, what, timeout)
        return original_wait_until(predicate, what, timeout)

    def start_server():
        try:
            running_instances.append(Running(FakeGatherer(), sock_path))
        except BaseException as exc:
            startup_errors.append(exc)

    monkeypatch.setattr(socket.socket, "listen", gated_listen)
    monkeypatch.setitem(globals(), "wait_until", observe_wait_until)
    startup = threading.Thread(target=start_server)
    startup.start()
    try:
        assert listen_entered.wait(timeout=5), "the server never reached listen"
        assert readiness_checked.wait(timeout=5), "Running never checked socket readiness"
        assert readiness_results and not readiness_results[0], (
            "Running accepted a bound but non-listening socket"
        )
    finally:
        release_listen.set()
        startup.join(timeout=5)

    assert not startup.is_alive(), "the startup thread outlived the test"
    assert not startup_errors, f"server startup failed: {startup_errors!r}"
    assert len(running_instances) == 1
    conn = Conn(sock_path)
    assert conn.hello == Hello(PROTOCOL, "v1")


class Conn:
    def __init__(self, path, *, version="v1", cwd=None, transport="none", excluded_prefixes=()):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(str(path))
        self.reader = self.sock.makefile("rb")
        self.send(
            Hello(
                PROTOCOL,
                version,
                cwd,
                excluded_prefixes=list(excluded_prefixes),
                transport=transport,
            )
        )
        _LIVE_CONNS.append(self)
        self.hello = self.recv()
        if version == "v1":
            from jailbee.state_service.protocol import (
                ActionSyncEnd,
                ActionSyncStart,
                Drafts,
                Notifications,
            )

            assert isinstance(self.recv(), ActionSyncStart)
            assert isinstance(self.recv(), ActionSyncEnd)
            # The authoritative notification replay, sent even when empty.
            assert isinstance(self.recv(), Notifications)
            # And the full draft replay, likewise.
            assert self.recv() == Drafts([], full=True)

    def send(self, message):
        self.sock.sendall(encode(message))

    def recv(self):
        return decode(self.reader.readline())

    def close(self):
        self.reader.close()
        self.sock.close()


@pytest.fixture
def sock_path(runtime_dir):
    paths.ensure_runtime_dir()
    return paths.socket_path()


def test_mismatched_client_can_query_activity_and_drain_idle_server(sock_path):
    from jailbee.state_service.protocol import ActivityQuery, Drain, ServiceActivity

    running = Running(FakeGatherer(), sock_path)
    conn = Conn(sock_path, version="v0")
    conn.send(ActivityQuery())
    assert conn.recv() == ServiceActivity(0, 0)
    conn.send(Drain())
    assert conn.recv() == ServiceActivity(0, 0, draining=True)
    running.thread.join(timeout=scaled(3))
    assert not running.thread.is_alive()


@pytest.mark.parametrize("version", ["v1", "v0"])
@pytest.mark.parametrize("control", ["shutdown", "drain"])
def test_remote_lifecycle_control_cannot_stop_or_drain_service(sock_path, version, control):
    from jailbee.state_service.protocol import ActivityQuery, Drain, ServiceActivity

    running = Running(FakeGatherer(), sock_path)
    remote = Conn(sock_path, version=version, transport="ssh")
    remote.send(Shutdown() if control == "shutdown" else Drain())
    local = Conn(sock_path, version="v0")
    local.send(ActivityQuery())
    assert local.recv() == ServiceActivity(0, 0, draining=False)
    assert running.thread.is_alive()


def test_hello_is_answered_with_the_server_version(sock_path):
    Running(FakeGatherer(), sock_path)
    conn = Conn(sock_path)
    assert conn.hello == Hello(PROTOCOL, "v1")


def test_snapshots_reach_every_client(sock_path):
    Running(FakeGatherer(), sock_path)
    a = Conn(sock_path)
    b = Conn(sock_path)
    seq = a.recv().seq
    while (nxt := a.recv()).seq <= seq:
        pass
    seen = b.recv()
    while seen.seq < nxt.seq:
        seen = b.recv()
    assert seen == nxt


def test_a_late_joiner_gets_the_cached_latest_snapshot(sock_path):
    Running(FakeGatherer(once=True), sock_path)  # gathers exactly once
    a = Conn(sock_path)
    first = a.recv()
    b = Conn(sock_path)
    assert b.recv() == first  # no further broadcast will ever come: only the cache


def test_quota_scope_is_enforced_on_broadcast_and_cached_replay(sock_path, monkeypatch):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.lifecycle import ContainerInfo
    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow

    policy = GlobalConfig(remote={"web": {"excluded_repos": ["hidden"]}})
    monkeypatch.setattr("jailbee.global_config.load_global_config", lambda *a: (policy, None))
    public = RepoGroup(
        "public", None, None, [ContainerInfo("public-one", "Running", None, None, None)]
    )
    hidden = RepoGroup(
        "hidden", None, None, [ContainerInfo("hidden-one", "Running", None, None, None)]
    )
    row = AccountQuota(
        "claude",
        "shared@example.test",
        "shared",
        ("public", "hidden"),
        ("public-one", "hidden-one"),
        T0,
        (QuotaWindow("five_hour", 91, T0),),
    )
    private = AccountQuota(
        "claude", "private@example.test", "secret-group", ("hidden",), ("hidden-one",), T0, ()
    )

    proxy = AccountQuota("codex", "manual-proxy", None, ("public",), (), T0, row.windows)
    public.containers[0].agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            2,
            sessions=(
                SessionMark("idle", session_id="resumed", quota_account=proxy.key),
                SessionMark("idle", session_id="no-longer-visible", quota_account=private.key),
            ),
        ),
    )
    hidden.containers[0].agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            1,
            sessions=(SessionMark("idle", session_id="hidden-session", quota_account=private.key),),
        ),
    )

    class QuotaGatherer(FakeGatherer):
        def tick(self, **kw):
            snapshot = super().tick(**kw)
            if snapshot is None:
                return None
            return Snapshot(snapshot.seq, T0, True, [public, hidden], quota=[row, private, proxy])

    Running(QuotaGatherer(once=True), sock_path)
    first = Conn(sock_path, transport="web", excluded_prefixes=("hidden",)).recv()
    second = Conn(sock_path, transport="web", excluded_prefixes=("hidden",)).recv()
    for result in (first, second):
        assert isinstance(result, Snapshot)
        assert [r.account for r in result.quota] == ["shared@example.test", "manual-proxy"]
        assert result.quota[0].repos == ("public",)
        assert result.quota[0].containers == ("public-one",)
        assert result.quota[1].containers == ()
        sessions = result.groups[0].containers[0].agent_status[0].sessions
        assert [(m.session_id, m.quota_account) for m in sessions] == [
            ("resumed", proxy.key),
            ("no-longer-visible", None),
        ]
        assert b"private@example.test" not in encode(result)


def test_a_client_that_never_reads_cannot_keep_the_server_alive(sock_path, mocker):
    mocker.patch("jailbee.state_service.server.DRAIN_TIMEOUT_SECONDS", 0.3)

    class Big(FakeGatherer):
        def take_notifications(self):  # no notification spool
            return []

        def tick(self, *, active, refresh, roots, fast=False):
            snap = super().tick(active=active, refresh=refresh, roots=roots, fast=fast)
            if isinstance(snap, Snapshot):
                snap.groups[0].prefix = "x" * 200_000
            return snap

    running = Running(Big(), sock_path, idle_timeout=0.5)
    stuck = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stuck.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    stuck.connect(str(sock_path))
    stuck.sendall(encode(Hello(PROTOCOL, "v1")))  # hello done, then never read
    running.thread.join(timeout=8)
    assert not running.thread.is_alive()
    stuck.close()


def test_server_gathers_only_for_active_clients(sock_path):
    gatherer = FakeGatherer()  # gathers on every tick an active client exists
    Running(gatherer, sock_path)
    conn = Conn(sock_path)
    conn.recv()
    conn.send(Active(False))
    # Wait until the server has ticked with no active client.
    wait_until(lambda: not gatherer.calls[-1][0], "Active(False) to land")
    wait_until(lambda: len(gatherer.calls) > 0 and not gatherer.calls[-1][0], "an idle tick")
    seq_before, ticks_before = gatherer.seq, len(gatherer.calls)
    wait_until(lambda: len(gatherer.calls) >= ticks_before + 3, "more idle ticks")
    assert gatherer.seq == seq_before  # the schedule ticks, but nothing is gathered


def test_refresh_is_honoured_for_an_inactive_client(sock_path):
    gatherer = FakeGatherer()
    Running(gatherer, sock_path)
    conn = Conn(sock_path)
    conn.recv()
    conn.send(Active(False))
    wait_until(lambda: not gatherer.calls[-1][0], "Active(False) to land")
    conn.send(Refresh())
    wait_until(lambda: any(r for _a, r, _ in gatherer.calls), "a refresh tick")


def test_refresh_settle_opens_a_fast_window_that_closes(sock_path, mocker):
    mocker.patch("jailbee.state_service.server.TICK_SECONDS", 0.02)
    gatherer = FakeGatherer()
    Running(gatherer, sock_path)
    conn = Conn(sock_path)
    conn.recv()
    assert not any(gatherer.fasts)
    conn.send(Refresh(0.4))
    wait_until(lambda: any(gatherer.fasts), "a fast tick")
    wait_until(lambda: not gatherer.fasts[-1], "the fast window to close")


def test_refresh_without_settle_stays_slow(sock_path):
    gatherer = FakeGatherer()
    Running(gatherer, sock_path)
    conn = Conn(sock_path)
    conn.recv()
    conn.send(Refresh())
    wait_until(lambda: any(r for _a, r, _ in gatherer.calls), "a refresh tick")
    assert not any(gatherer.fasts)


def test_server_gathers_the_union_of_client_roots(sock_path):
    gatherer = FakeGatherer()
    Running(gatherer, sock_path)
    # Held in a list: a garbage-collected Conn closes its socket and drops out.
    conns = [Conn(sock_path, cwd="/repos/a"), Conn(sock_path, cwd="/repos/b"), Conn(sock_path)]
    wait_until(
        lambda: (
            bool(gatherer.calls) and gatherer.calls[-1][2] == (Path("/repos/a"), Path("/repos/b"))
        ),
        "the union of roots",
    )
    assert len(conns) == 3


def test_a_gather_error_is_broadcast(sock_path):
    Running(FakeGatherer(fail_on=1), sock_path)
    conn = Conn(sock_path)
    assert conn.recv() == GatherError("boom", 1)


def test_a_client_that_joins_a_failing_service_hears_of_the_failure_before_the_old_state(sock_path):
    class FailsWhenAsked(FakeGatherer):
        def tick(self, *, refresh, **kw):
            if self.seq and not refresh:
                return None
            return super().tick(refresh=refresh, **kw)

    Running(FailsWhenAsked(fail_on=2), sock_path)
    first = Conn(sock_path)
    assert isinstance(first.recv(), Snapshot)
    first.send(Refresh())
    assert first.recv() == GatherError("boom", 2)
    late = Conn(sock_path)
    assert late.recv() == GatherError("boom", 2)
    retained = late.recv()
    assert isinstance(retained, Snapshot) and retained.seq == 1


def test_a_client_of_another_version_gets_no_snapshots_but_can_shut_it_down(sock_path):
    running = Running(FakeGatherer(), sock_path)
    conn = Conn(sock_path, version="v0")
    assert conn.hello == Hello(PROTOCOL, "v1")
    conn.sock.settimeout(0.3)  # timing-policy: negative socket observation window
    with pytest.raises(TimeoutError):
        conn.reader.readline()
    conn.sock.settimeout(5)
    conn.send(Shutdown())
    running.thread.join(timeout=scaled(3))
    assert not running.thread.is_alive()


def test_garbage_drops_only_that_client(sock_path):
    Running(FakeGatherer(), sock_path)
    good = Conn(sock_path)
    good.recv()
    bad = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bad.settimeout(5)
    bad.connect(str(sock_path))
    bad.sendall(b"nonsense\n")
    assert bad.recv(1) == b""  # closed by the server
    bad.close()
    assert isinstance(good.recv(), Snapshot)


def test_the_server_exits_when_idle(sock_path):
    running = Running(FakeGatherer(), sock_path, idle_timeout=0.3)
    conn = Conn(sock_path)
    conn.close()
    running.thread.join(timeout=scaled(3))
    assert not running.thread.is_alive()


def test_run_service_exits_quietly_when_another_holds_the_lock(runtime_dir, mocker):
    import fcntl

    paths.ensure_runtime_dir()
    fd = os.open(paths.lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    mocker.patch("jailbee.state_service.server.LOCK_WAIT_SECONDS", 0.1)
    serve = mocker.patch.object(StateServer, "serve")
    try:
        assert run_service(mocker.Mock()) == 0
    finally:
        os.close(fd)
    serve.assert_not_called()


def test_run_service_replaces_a_stale_socket(runtime_dir, mocker):
    paths.ensure_runtime_dir()
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(paths.socket_path()))  # bound, never listening: a dead server's leftover
    stale.close()
    bound: list[bool] = []

    async def fake_serve(self, path):
        bound.append(path.exists())

    mocker.patch.object(StateServer, "serve", fake_serve)
    mocker.patch("jailbee.dashboard.model.global_config_or_defaults", return_value=GlobalConfig())
    assert run_service(mocker.Mock()) == 0
    assert bound == [False]  # unlinked before serving
    assert not paths.socket_path().exists()


def test_run_service_publishes_configured_context_rules_in_shared_state(runtime_dir, mocker):
    from jailbee.global_config import default_global_config_path

    path = default_global_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("context_levels: [{model: '*', warn: 50k, high: 100k}]\n")
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    mocker.patch("jailbee.state_service.gatherer.resumable_repos", return_value=[])
    snapshots = []

    async def serve(self, _path):
        snapshots.append(self._gatherer.tick(active=True, refresh=False, roots=[]))

    mocker.patch.object(StateServer, "serve", serve)
    incus = mocker.Mock()
    incus.list_containers.return_value = []
    assert run_service(incus) == 0
    assert isinstance(snapshots[0], Snapshot)
    assert [(rule.model, rule.warn, rule.high) for rule in snapshots[0].context_levels] == [
        ("*", "50k", "100k")
    ]


def test_run_service_hands_the_configured_prompt_cache_ttl_rows_to_the_gatherer(
    runtime_dir, mocker
):
    from jailbee.global_config import DashboardConfig, PromptCacheTtl
    from jailbee.state_service import gatherer

    rows = [PromptCacheTtl(match="claude-opus-*", minutes=60)]
    cfg = GlobalConfig(dashboard=DashboardConfig(prompt_cache_ttl=rows))
    mocker.patch("jailbee.dashboard.model.global_config_or_defaults", return_value=cfg)
    mocker.patch.object(StateServer, "serve", mocker.AsyncMock())
    built = mocker.patch.object(gatherer, "Gatherer", wraps=gatherer.Gatherer)
    assert run_service(mocker.Mock()) == 0
    built.assert_called_once()
    assert built.call_args.kwargs["cache_ttl"] == rows


def test_a_gather_that_overruns_is_logged_while_it_runs(sock_path, monkeypatch, caplog):
    """#210: a hung tick freezes every dashboard on its last snapshot; the log says so."""
    from jailbee.state_service import server as server_mod

    monkeypatch.setattr(server_mod, "SLOW_GATHER_WARN_SECONDS", 0.05)
    release = threading.Event()

    class Hung(FakeGatherer):
        def tick(self, *, active, refresh, roots, fast=False):
            release.wait(timeout=10)
            return super().tick(active=active, refresh=refresh, roots=roots, fast=fast)

    caplog.set_level(logging.WARNING, logger="jailbee.state_service.server")
    Running(Hung(), sock_path)
    try:
        wait_until(
            lambda: any("gather still running" in r.getMessage() for r in caplog.records),
            "the overrun warning",
        )
    finally:
        release.set()
