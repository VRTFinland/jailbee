"""Web state-service action identity."""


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
