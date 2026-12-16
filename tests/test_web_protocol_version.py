from pathlib import Path

from jailbee.web.protocol import PROTOCOL_VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_websocket_protocol_version_and_browser_mirror_are_pinned() -> None:
    browser_protocol = (ROOT / "frontend" / "src" / "protocol.ts").read_text()

    assert PROTOCOL_VERSION == 80
    assert "export const PROTOCOL_VERSION = 80" in browser_protocol
