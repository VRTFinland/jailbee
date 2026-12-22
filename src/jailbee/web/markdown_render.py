"""Markdown to safe HTML for transcript entries. Ported from codereader.

Raw HTML in the source is escaped, never passed through: the inline and
block HTML handlers are removed, so ``<script>`` arrives as text. Every link
and image URL is checked against a scheme allowlist; anything else
(``javascript:``, ``data:``, ``vbscript:``, ...) loses its URL. Images are
turned into plain links, so opening a transcript never loads a remote
resource. Fenced code is highlighted by Pygments with CSS classes (see
`highlight`), so a theme change needs no re-render.
"""

from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit
from xml.etree.ElementTree import Element

import markdown
from markdown.extensions import Extension
from markdown.extensions.fenced_code import FencedBlockPreprocessor
from markdown.inlinepatterns import InlineProcessor
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from markdown.util import AtomicString

from jailbee.web.file_links import LinkBase, resolve_commit_link, resolve_file_link

_SAFE_SCHEMES = frozenset({"http", "https", "mailto"})
_CONTROL = re.compile(r"[\x00-\x20\x7f]+")


def safe_url(url: str) -> str | None:
    """``url`` if browsers would not run it as code, else None.

    Relative URLs and fragments pass; an absolute URL must use an allowed
    scheme. Browsers ignore control characters and whitespace inside a
    scheme (``java\\tscript:``), so they are dropped before the check.
    """
    probe = _CONTROL.sub("", url)
    if not probe:
        return None
    try:
        scheme = urlsplit(probe).scheme.lower()
    except ValueError:
        return None
    if scheme and scheme not in _SAFE_SCHEMES:
        return None
    if not scheme and ":" in probe.split("/", 1)[0]:
        # "foo:bar" with an unparsable scheme: refuse rather than guess.
        return None
    return url


class _LinkSanitiser(Treeprocessor):
    def __init__(
        self, md: markdown.Markdown, link_base: LinkBase | None, local_images: bool
    ) -> None:
        super().__init__(md)
        self.link_base = link_base
        self.local_images = local_images

    def run(self, root: Element) -> None:
        def visit(parent: Element, excluded: bool = False) -> None:
            excluded = excluded or parent.tag in ("a", "pre", "code")
            for index, child in enumerate(list(parent)):
                if child.tag == "img":
                    resolved = (
                        resolve_file_link(child.get("src", ""), self.link_base)
                        if self.local_images and self.link_base
                        else None
                    )
                    if resolved:
                        child.attrib.pop("src", None)
                        child.set("data-container-image", resolved[0])
                    else:
                        parent[index] = _image_as_link(child)
                elif child.tag == "code" and not excluded and self.link_base and child.text:
                    text = child.text
                    path = re.sub(r"(?:#L\d+(?:-L\d+)?|:\d+(?::\d+)?)$", "", text)
                    known = re.search(
                        r"\.(?:py|md|txt|json|yaml|yml|toml|js|ts|tsx|jsx|vue|html|css|sh|rs|go|c|h|cpp|java|xml|sql|log)$",
                        path,
                        re.I,
                    )
                    if (
                        ("/" in path or known)
                        and not re.search(r"[\s;&|<>`$\\\\*?!(){}\[\]'\"]", text)
                        and not re.fullmatch(r"\d+/\d+", path)
                    ):
                        resolved = resolve_file_link(text, self.link_base)
                        if resolved:
                            link = Element("a", href=text)
                            link.tail, child.tail = child.tail, None
                            link.append(child)
                            parent[index] = link
                else:
                    visit(child, excluded)

        visit(root)
        for a in root.iter("a"):
            raw_href = a.get("href", "")
            commit_href = resolve_commit_link(raw_href, self.link_base) if self.link_base else None
            if commit_href:
                a.set("href", commit_href)
                continue
            artifact = raw_href.startswith("artifact:")
            target = raw_href.removeprefix("artifact:") if artifact else raw_href
            resolved = resolve_file_link(target, self.link_base) if self.link_base else None
            if resolved and self.link_base is not None:
                path, app_href = resolved
                if artifact:
                    app_href += "&mode=preview"
                    a.set("data-mode", "preview")
                a.set("href", app_href)
                a.set("data-container-file", path)
                a.set("data-container", self.link_base.container)
                query = parse_qs(urlsplit(app_href).fragment.partition("?")[2])
                if query.get("line"):
                    a.set("data-line", query["line"][0])
                continue
            href = safe_url(raw_href)
            if href is None:
                a.attrib.pop("href", None)
                continue
            if not urlsplit(href).scheme and not href.startswith(("#", "//")):
                resolved = resolve_file_link(href, self.link_base) if self.link_base else None
                if resolved is None or self.link_base is None:
                    a.attrib.pop("href", None)
                else:
                    path, app_href = resolved
                    a.set("href", app_href)
                    a.set("data-container-file", path)
                    a.set("data-container", self.link_base.container)
                continue
            a.set("href", href)
            if not href.startswith("#"):
                a.set("target", "_blank")
                a.set("rel", "noopener noreferrer nofollow")


def _image_as_link(img: Element) -> Element:
    link = Element("a")
    link.text = img.get("alt") or img.get("src") or "image"
    link.tail = img.tail
    src = img.get("src", "")
    if src:
        link.set("href", src)
    return link


class _BareUrl(InlineProcessor):
    ANCESTOR_EXCLUDES = ("a", "code", "pre")

    # InlineProcessor itself changes Pattern's signature in Python-Markdown.
    def handleMatch(  # type: ignore[override]  # noqa: N802 - Markdown's API name
        self, m: re.Match[str], data: str
    ) -> tuple[Element | str, int, int]:
        # Do not link an HTTP substring embedded inside another scheme's token.
        token_start = m.start()
        while token_start and not data[token_start - 1].isspace():
            token_start -= 1
        prefix = re.search(
            r"(?<![a-zA-Z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]*:[^\s]*$",
            data[token_start : m.start()],
        )
        if prefix is not None and safe_url(prefix.group()) is None:
            return AtomicString(m.group()), m.start(), m.end()
        url = m.group()
        excess = {end: url.count(end) - url.count(start) for start, end in ("()", "[]", "{}")}
        end = len(url)
        while end:
            last = url[end - 1]
            if last in ".,;:!?'":
                end -= 1
            elif excess.get(last, 0) > 0:
                excess[last] -= 1
                end -= 1
            else:
                break
        # Count unmatched emphasis delimiters, including nested strong/em runs.
        # The regex consumes each run once rather than retrying at every character.
        if end and url[end - 1] in "*_":
            marker_start = end - 1
            while marker_start and url[marker_start - 1] == url[end - 1]:
                marker_start -= 1
            marker = url[marker_start:end]
            open_markers = 0
            for run in re.compile(re.escape(marker[0]) + "+").finditer(data, 0, m.start()):
                width = len(run.group())
                before = data[run.start() - 1] if run.start() else " "
                after = data[run.end()] if run.end() < len(data) else " "
                before_punct = unicodedata.category(before).startswith("P")
                after_punct = unicodedata.category(after).startswith("P")
                can_open = not after.isspace() and (
                    not after_punct or before.isspace() or before_punct
                )
                can_close = not before.isspace() and (
                    not before_punct or after.isspace() or after_punct
                )
                if marker[0] == "_":
                    can_open = can_open and (not can_close or before_punct)
                if can_close and open_markers:
                    open_markers = max(0, open_markers - width)
                elif can_open:
                    open_markers += width
            if open_markers >= len(marker):
                end = marker_start
        url = url[:end]
        link = Element("a", href=url)
        link.text = AtomicString(url)
        return link, m.start(), m.start() + end


class _BareImage(InlineProcessor):
    ANCESTOR_EXCLUDES = ("a", "code", "pre")

    def handleMatch(  # type: ignore[override]  # noqa: N802 - Markdown's API name
        self, m: re.Match[str], data: str
    ) -> tuple[Element | str, int, int]:
        image = Element("img", src=m.group(), alt=m.group())
        return image, m.start(), m.end()


class _HeadingsAsBold(Treeprocessor):
    """Turn every heading into a paragraph holding its content in ``<strong>``."""

    def run(self, root: Element) -> None:
        for heading in root.iter():
            if heading.tag not in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                continue
            strong = Element("strong")
            strong.text, heading.text = heading.text, None
            for child in list(heading):
                heading.remove(child)
                strong.append(child)
            heading.tag = "p"
            heading.append(strong)


class _SafeExtension(Extension):
    def __init__(
        self,
        link_base: LinkBase | None = None,
        local_images: bool = False,
        bold_headings: bool = False,
    ) -> None:
        super().__init__()
        self.link_base = link_base
        self.local_images = local_images
        self.bold_headings = bold_headings

    def extendMarkdown(self, md: markdown.Markdown) -> None:  # noqa: N802 - Markdown's API name
        # No raw HTML: deregistered handlers leave the text to be escaped.
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")
        # After code, Markdown links and autolinks, but before emphasis and entities.
        md.inlinePatterns.register(
            _BareUrl(r"(?<![^\s(\[{'\"*_])https?://[^\s<>\"\x02\x03]+", md), "jailbee_bare_url", 105
        )
        if self.local_images and self.link_base:
            md.inlinePatterns.register(
                _BareImage(
                    r'(?<![^\s(\[{\'"*_])/[^\s<>"\x02\x03]*?\.(?:png|jpe?g|gif|webp|svg)(?![\w/])',
                    md,
                ),
                "jailbee_bare_image",
                104,
            )
        md.treeprocessors.register(
            _LinkSanitiser(md, self.link_base, self.local_images), "jailbee_links", 1
        )
        if self.bold_headings:
            md.treeprocessors.register(_HeadingsAsBold(md), "jailbee_bold_headings", 0)


_TABLE_RE = re.compile(r"^\s*\|")
_LIST_RE = re.compile(r"^(\s*[-*+]|\s*\d+[.)]) ")
_ORDERED_RE = re.compile(r"^\s*\d+[.)] ")
_FENCED_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def _normalize_nested_lists(text: str) -> str:
    """Align compact list nesting to Python-Markdown's four-space steps."""
    result: list[str] = []
    fence: str | None = None
    # Each active marker records its indent and the column where its content starts.
    markers: list[tuple[int, int]] = []
    expand = False
    for line in text.split("\n"):
        opening = _FENCED_RE.match(line)
        if fence is not None:
            if opening and opening.group(1).startswith(fence) and not line[opening.end() :].strip():
                fence = None
            result.append(line)
            continue
        if opening:
            fence = opening.group(1)
            result.append(line)
            markers.clear()
            expand = False
            continue
        if not line.strip():
            result.append(line)
            continue
        indent = len(line) - len(line.lstrip(" "))
        marker = _LIST_RE.match(line)
        if marker and (not markers or indent < markers[-1][0] + 4):
            while markers and markers[-1][0] >= indent:
                markers.pop()
            if not markers:
                expand = False
            elif len(markers) == 1 and markers[0][0] == 0:
                expand = 2 <= indent <= markers[0][1] and indent < 4
            markers.append((indent, marker.end()))
            if expand:
                line = " " * (4 * (len(markers) - 1)) + line[indent:]
        else:
            while markers and indent <= markers[-1][0]:
                markers.pop()
            if expand and len(markers) > 1:
                _, content_column = markers[-1]
                if indent >= content_column:
                    # Preserve the line's offset from the owning item's content.
                    extra = 4 * len(markers) - content_column
                    line = " " * (indent + extra) + line[indent:]
        result.append(line)
    return "\n".join(result)


def _ensure_blank_lines(text: str) -> str:
    """Insert the blank line Python-Markdown needs before a table, list or fence.

    GitHub and agents' own output are lenient here; Python-Markdown is not.
    Lines inside a fenced block are left alone.
    """
    result: list[str] = []
    fence: str | None = None
    for line in text.split("\n"):
        opening = _FENCED_RE.match(line)
        if fence is not None:
            if opening and opening.group(1).startswith(fence):
                fence = None
            result.append(line)
            continue
        if result and result[-1].strip():
            prev = result[-1]
            if (
                (_TABLE_RE.match(line) and not _TABLE_RE.match(prev))
                or (_LIST_RE.match(line) and not _LIST_RE.match(prev))
                or (
                    _LIST_RE.match(line)
                    and bool(_ORDERED_RE.match(line)) != bool(_ORDERED_RE.match(prev))
                )
                or opening
            ):
                result.append("")
        if opening:
            fence = opening.group(1)
        result.append(line)
    return "\n".join(result)


def render_inline_markdown(text: str, *, links: bool = True) -> str:
    """Render phrasing only, without running Markdown's block parser.

    With ``links=False`` a link keeps only its text, for phrasing placed inside
    an interactive element such as a button.
    """
    md = markdown.Markdown(extensions=[_SafeExtension()], output_format="html")
    lines = text.splitlines()
    # Fence delimiters are block syntax, not inline code delimiters.
    text = " ".join(
        re.sub(r"(`|~)", r"\\\1", line) if _FENCED_RE.match(line) else line for line in lines
    )
    root = Element("div")
    paragraph = Element("span")
    paragraph.text = text
    root.append(paragraph)
    md.treeprocessors["inline"].run(root)
    for parent in root.iter():
        for child in parent:
            if child.tag == "img":
                child.tag = "span"
                child.text = child.attrib.get("alt", "")
                child.attrib.clear()
    md.treeprocessors["jailbee_links"].run(root)
    if not links:
        for element in root.iter("a"):
            element.tag = "span"
            element.attrib.clear()
    md.treeprocessors["unescape"].run(root)
    rendered = md.serializer(root)
    for processor in md.postprocessors:
        rendered = processor.run(rendered)
    return (
        rendered.removeprefix("<div>").removesuffix("</div>") if rendered != "<div></div>" else ""
    )


class _MermaidFences(Preprocessor):
    def run(self, lines: list[str]) -> list[str]:
        text = "\n".join(lines)
        pieces = []
        end = 0
        for match in FencedBlockPreprocessor.FENCED_BLOCK_RE.finditer(text):
            if match.group("lang") != "mermaid":
                continue
            pieces.append(text[end : match.start()])
            source = html.escape(match.group("code"))
            pieces.append(
                self.md.htmlStash.store(f'<pre data-mermaid=""><code>{source}</code></pre>')
            )
            end = match.end()
        pieces.append(text[end:])
        return "".join(pieces).split("\n")


def render_markdown(
    text: str,
    *,
    link_base: LinkBase | None = None,
    local_images: bool = False,
    bold_headings: bool = False,
) -> str:
    """``text`` as HTML: Markdown structures rendered, raw HTML escaped.

    With ``bold_headings`` a heading becomes a bold paragraph (a person's typed
    prompt is not a document)."""
    md = markdown.Markdown(
        extensions=[
            "fenced_code",
            "codehilite",
            "tables",
            "sane_lists",
            _SafeExtension(link_base, local_images, bold_headings),
        ],
        extension_configs={
            "codehilite": {"css_class": "highlight", "guess_lang": False},
        },
        output_format="html",
    )
    md.preprocessors.register(_MermaidFences(md), "jailbee_mermaid", 26)
    return md.convert(_ensure_blank_lines(_normalize_nested_lists(text)))
