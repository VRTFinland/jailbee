"""Compile declared artifact dependencies into one opaque-frame document."""

from __future__ import annotations

import re
from array import array
from base64 import b64encode
from html import escape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from collections.abc import Callable


DEFAULT_VIEW_MIB = 2
MAX_PREVIEW_BYTES = 4 * 1048576
MAX_ASSETS = 24
_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
}
_CSS_TYPES = {
    **_IMAGE_TYPES,
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}
# Skip comments, strings and identifiers as whole tokens so a textual mention
# of url(...) is not a dependency. CSS escapes and @import are not supported.
_CSS_TOKEN = re.compile(
    r"/\*[\s\S]*?(?:\*/|\Z)"
    r"|(?P<import>@import)(?![-\w\\])|(?P<boundary>[;{}])"
    r"|url\((?P<value>[^\\\r\n()]*)\)"
    r"|\"(?:[^\"\\\r\n]|\\[\s\S])*(?:\"|(?=[\r\n]|\Z))"
    r"|'(?:[^'\\\r\n]|\\[\s\S])*(?:'|(?=[\r\n]|\Z))"
    r"|(?:[-\w@#]|\\[^\r\n])+",
    re.IGNORECASE,
)
_CSS_URL_VALUE = re.compile(r"""\s*(?:"([^"\n\r]*)"|'([^'\n\r]*)'|([^\s"'()]+))\s*""")
_CLASSIC_TYPES = {
    "",
    "text/javascript",
    "application/javascript",
    "text/ecmascript",
    "application/ecmascript",
}
_SCRIPT_TYPES = {".js": "text/javascript;charset=utf-8"}
_EXTERNAL = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.ASCII | re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PreviewError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _valid_path(path: str) -> bool:
    return bool(path) and len(path.encode("utf-8")) <= 4096 and not _CONTROL.search(path)


def _data_url(media: str, data: bytes) -> str:
    return f"data:{media};base64,{b64encode(data).decode('ascii')}"


def _asset_path(
    base: PurePosixPath, url: str, *, stylesheet_dir: PurePosixPath | None = None
) -> PurePosixPath | None:
    url = url.strip(" \t\r\n\f")
    if not url or url.startswith("#") or _EXTERNAL.match(url):
        return None
    if not _valid_path(url):
        raise PreviewError("invalid_path", 422)
    try:
        path = unquote(urlsplit(url).path, errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise PreviewError("invalid_path", 422) from exc
    if not path:
        return None
    if not _valid_path(path) or path.startswith("/") or "\\" in path:
        raise PreviewError("invalid_path", 422)
    # Resolve CSS URLs relative to the stylesheet, but pass only canonical
    # descendants of the entry directory to the descriptor reader.
    parts = list(stylesheet_dir.relative_to(base).parts) if stylesheet_dir is not None else []
    for part in PurePosixPath(path).parts:
        if part == "..":
            if stylesheet_dir is None or not parts:
                raise PreviewError("invalid_path", 422)
            parts.pop()
        else:
            parts.append(part)
    resolved = base.joinpath(*parts)
    if not _valid_path(str(resolved)):
        raise PreviewError("invalid_path", 422)
    return resolved


class _Compiler(HTMLParser):
    # Older Python only recognizes script/style as raw text; extend its parser table.
    CDATA_CONTENT_ELEMENTS = (  # type: ignore[misc]
        "script",
        "style",
        "textarea",
        "title",
        "noscript",
        "xmp",
        "iframe",
        "noembed",
        "noframes",
        "plaintext",
    )

    def __init__(
        self, path: str, html: str, read: Callable[[str, int], bytes], *, scripts: bool, limit: int
    ) -> None:
        super().__init__(convert_charrefs=False)
        self.base = PurePosixPath(path).parent
        self.read = read
        self.scripts = scripts
        self.limit = limit
        self.remaining = limit - len(html.encode())
        self.assets: dict[PurePosixPath, bytes] = {}
        self.stylesheets: dict[PurePosixPath, str] = {}
        self.inert_depth = 0
        self.offsets = array("I", [0])
        at = html.find("\n")
        while at != -1:
            self.offsets.append(at + 1)
            at = html.find("\n", at + 1)
        self.edits: list[tuple[int, int, str]] = []
        self.output_remaining = self.remaining

    def load(self, path: PurePosixPath) -> bytes:
        if path not in self.assets:
            if len(self.assets) >= MAX_ASSETS:
                raise PreviewError("too_many_assets", 413)
            data = self.read(str(path), self.remaining)
            if len(data) > self.remaining:
                raise PreviewError("too_large", 413)
            self.remaining -= len(data)
            self.assets[path] = data
        return self.assets[path]

    def data_url(
        self, url: str, types: dict[str, str], *, stylesheet_dir: PurePosixPath | None = None
    ) -> str | None:
        path = _asset_path(self.base, url, stylesheet_dir=stylesheet_dir)
        if path is None or (media := types.get(path.suffix.lower())) is None:
            return None
        return _data_url(media, self.load(path))

    def stylesheet(self, url: str) -> str | None:
        path = _asset_path(self.base, url)
        if path is None or path.suffix.lower() != ".css":
            return None
        if path in self.stylesheets:
            return self.stylesheets[path]
        try:
            css = self.load(path).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PreviewError("invalid_encoding", 422) from exc
        remaining = self.limit - len(css.encode())
        in_import = False

        def rewrite(token: re.Match[str]) -> str:
            nonlocal remaining, in_import
            if token["import"] is not None:
                in_import = True
            elif token["boundary"] is not None:
                in_import = False
            value = token["value"]
            if not in_import and value is not None and (match := _CSS_URL_VALUE.fullmatch(value)):
                url = next(v for v in match.groups() if v is not None)
                data = self.data_url(url, _CSS_TYPES, stylesheet_dir=path.parent)
                if data is not None:
                    result = f'url("{data}")'
                    remaining -= len(result) - len(token[0].encode())
                    if remaining < 0:
                        raise PreviewError("too_large", 413)
                    return result
            return token[0]

        data = _data_url("text/css;charset=utf-8", _CSS_TOKEN.sub(rewrite, css).encode())
        self.stylesheets[path] = data
        return data

    def handle_endtag(self, tag: str) -> None:
        if tag == "template" and self.inert_depth:
            self.inert_depth -= 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "template":
            self.inert_depth += 1
        if self.inert_depth or tag not in {"img", "script", "link"}:
            return
        values: dict[str, str | None] = {}
        for name, value in attrs:
            values.setdefault(name, value)
        if tag == "img" and (src := values.get("src")):
            key = "src"
            data = self.data_url(src, _IMAGE_TYPES)
        elif (
            tag == "script"
            and self.scripts
            and (src := values.get("src"))
            and (values.get("type") or "").strip().lower() in _CLASSIC_TYPES
        ):
            key = "src"
            data = self.data_url(src, _SCRIPT_TYPES)
        elif tag == "link" and (values.get("rel") or "").lower().split() == ["stylesheet"]:
            key = "href"
            data = self.stylesheet(values.get("href") or "")
        else:
            return
        if data is None:
            return
        raw = self.get_starttag_text()
        assert raw is not None
        rendered = (
            f"<{tag}"
            + "".join(
                f' {k}="{escape(data, quote=True)}"'
                if k == key
                else (f' {k}="{escape(v, quote=True)}"' if v is not None else f" {k}")
                for k, v in values.items()
            )
            + ">"
        )
        self.output_remaining -= len(rendered.encode()) - len(raw.encode())
        if self.output_remaining < 0:
            raise PreviewError("too_large", 413)
        line, column = self.getpos()
        start = self.offsets[line - 1] + column
        self.edits.append((start, start + len(raw), rendered))


def compile_preview(
    path: str,
    html: str,
    read: Callable[[str, int], bytes],
    *,
    scripts: bool,
    view_limit: int,
    check_deadline: Callable[[], object] | None = None,
) -> str:
    """Use a scoped reader callback; the returned document needs no asset endpoint."""
    compiler = _Compiler(
        path, html, read, scripts=scripts, limit=min(view_limit, MAX_PREVIEW_BYTES)
    )
    if compiler.remaining < 0:
        raise PreviewError("too_large", 413)
    if check_deadline is None:
        compiler.feed(html)
    else:
        for start in range(0, len(html), 16_384):
            check_deadline()
            compiler.feed(html[start : start + 16_384])
        check_deadline()
    compiler.close()
    if check_deadline is not None:
        check_deadline()
    parts: list[str] = []
    cursor = 0
    for start, end, rendered in compiler.edits:
        parts.extend((html[cursor:start], rendered))
        cursor = end
    parts.append(html[cursor:])
    return "".join(parts)
