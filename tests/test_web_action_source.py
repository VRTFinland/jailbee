"""Web state-service action identity."""

from tests.load_env import scaled


def test_web_source_sends_web_identity_in_real_hello(runtime_dir):
    import socket
    import threading

    from jailbee import __version__
    from jailbee.state_service import paths
    from jailbee.state_service.protocol import PROTOCOL, Hello, decode, encode
    from jailbee.web.state import state_client_source

    paths.ensure_runtime_dir()
    received = []
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(paths.socket_path()))
    server.listen(1)

    def serve():
        conn, _ = server.accept()
        with conn, conn.makefile("rb") as reader:
            received.append(decode(reader.readline()))
            conn.sendall(encode(Hello(PROTOCOL, __version__)))
            reader.readline()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    source = state_client_source(lambda: None)
    source.start()
    thread.join(timeout=scaled(0.2))
    try:
        from tests.test_state_client import _until

        _until(lambda: bool(received))
        assert received[0].transport == "web"
        assert received[0].dashboard_id
    finally:
        source.close()
        server.close()
        thread.join(timeout=scaled(3))


def test_web_source_identifies_its_transport_and_dashboard(monkeypatch):
    from jailbee.state_service import client
    from jailbee.web.state import state_client_source

    seen = {}

    def make_client(root, **kwargs):
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(client, "StateClient", make_client)
    state_client_source(lambda: None)
    assert seen["transport"] == "web"
    assert seen["dashboard_id"]


def test_web_state_client_receives_excluded_repositories():
    from jailbee.web.state import state_client_source

    source = state_client_source(lambda: None, excluded_prefixes=("hidden",))
    assert source.excluded_prefixes == ("hidden",)


def test_web_context_scopes_real_state_client():
    from jailbee.db import get_engine
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.web.auth import PinHolder
    from jailbee.web.context import WebContext, WebDeps
    from jailbee.web.state import state_client_source

    ctx = WebContext(
        WebDeps(
            snapshot_source=state_client_source,
            engine=get_engine(),
            pin=PinHolder(),
            repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        )
    )
    source = ctx.hub._factory(lambda: None)
    assert source.excluded_prefixes == ("hidden",)
