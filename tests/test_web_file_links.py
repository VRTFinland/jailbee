"""Markdown file links are server-rendered and cache-safe."""

from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from jailbee.transcripts.base import AssistantText
from jailbee.web.markdown_render import render_markdown
from jailbee.web.transcript_render import RenderCache, render_entries


def test_markdown_path_link_resolves_without_navigating_out_of_app() -> None:
    from jailbee.web.file_links import LinkBase

    base = LinkBase("/home/dev/repo", "/repos/alpha/sessions/claude/s1", "alpha-c")
    root = ET.fromstring(render_markdown("[spec](docs/x.md)", link_base=base))
    link = root.find("a")
    assert link is not None
    assert link.attrib["data-container-file"] == "/home/dev/repo/docs/x.md"
    assert link.attrib["data-container"] == "alpha-c"
    assert parse_qs(urlsplit(link.attrib["href"]).fragment.split("?", 1)[1]) == {
        "file": ["/home/dev/repo/docs/x.md"]
    }
    assert "target" not in link.attrib


def test_no_base_never_exposes_a_broken_path_href() -> None:
    assert 'href="docs/x.md"' not in render_markdown("[spec](docs/x.md)")


def test_absolute_home_and_hostile_link_targets() -> None:
    from jailbee.web.file_links import LinkBase

    base = LinkBase("/work/repo", "/one", "c", "/home/dev")
    html = render_markdown(
        "[absolute](/tmp/a.md) [home](~/notes.md) [up](../spec.md) "
        "[remote](https://example.com/x) [bad](javascript:alert(1)) [fragment](#section)",
        link_base=base,
    )
    assert 'data-container-file="/tmp/a.md"' in html
    assert 'data-container-file="/home/dev/notes.md"' in html
    assert 'data-container-file="/work/spec.md"' in html
    assert 'href="https://example.com/x"' in html
    assert 'href="javascript:' not in html
    assert 'href="#section"' in html
    assert html.count('data-container-file=') == 3


def test_cache_keeps_session_link_bases_separate() -> None:
    from jailbee.web.file_links import LinkBase

    entry = AssistantText(id="a", timestamp=None, text="[spec](x.md)", model=None)
    cache = RenderCache()
    first = render_entries([entry], cache, link_base=LinkBase("/a", "/one", "c"))[0]
    second = render_entries([entry], cache, link_base=LinkBase("/b", "/two", "d"))[0]
    assert '/a/x.md' in first.html
    assert '/b/x.md' in second.html
    assert 'data-container-file' not in render_entries([entry], cache)[0].html
