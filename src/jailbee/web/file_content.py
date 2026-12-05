"""Classification and safe rendering of container file contents."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import quote

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_for_filename
from pygments.util import ClassNotFound

from jailbee.config.common import CONTAINER_USERNAME
from jailbee.web.file_links import LinkBase
from jailbee.web.markdown_render import render_markdown


def image_type(path: str, content: bytes) -> str | None:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if suffix in (".jpg", ".jpeg") and content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if suffix == ".gif" and content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if suffix == ".webp" and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if suffix == ".svg" and re.match(rb"\s*(?:<\?xml[^?]*\?>\s*)?<svg(?:\s|>)", content, re.I):
        return "image/svg+xml"
    return None


def is_pdf(path: str, content: bytes) -> bool:
    return PurePosixPath(path).suffix.lower() == ".pdf" and content.startswith(b"%PDF-")


def render_file(path: str, content: bytes, container: str) -> dict[str, object]:
    if is_pdf(path, content):
        return {"kind": "pdf"}
    if image_type(path, content):
        return {"kind": "image"}
    try:
        text = content.decode("utf-8")
        if b"\0" in content[:4096]:
            raise ValueError("NUL")
    except (UnicodeDecodeError, ValueError):
        return {"kind": "binary"}
    try:
        lexer = get_lexer_for_filename(path, text, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    # nowrap permits the frontend to wrap each source line with its line number.
    lines = highlight(text, lexer, HtmlFormatter(nowrap=True)).splitlines()
    result: dict[str, object] = {"kind": "text", "text": text, "lines": lines}
    if PurePosixPath(path).suffix.lower() in (".md", ".markdown"):
        base = LinkBase(
            str(PurePosixPath(path).parent),
            f"/containers/{quote(container, safe='')}/files",
            container,
            f"/home/{CONTAINER_USERNAME}",
        )
        result.update(
            kind="markdown", html=render_markdown(text, link_base=base, local_images=True)
        )
    return result
