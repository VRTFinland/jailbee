"""Markdown file links are server-rendered and cache-safe."""

from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from jailbee.transcripts.base import AssistantText
from jailbee.web.markdown_render import render_markdown
from jailbee.web.transcript_render import RenderCache, entry_content, render_entries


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


def test_commit_links_resolve_only_safe_revisions() -> None:
    from jailbee.web.file_links import LinkBase

    html = render_markdown(
        "[commit](commit:a1b2c3d) [ref](commit:feature/topic) "
        "[bad](commit:--help) [range](commit:abcd..efab) [other](unknown:abcd)",
        link_base=LinkBase("/repo", "/session", "alpha-c"),
    )
    assert 'href="/#/containers/alpha-c/commits/a1b2c3d?directory=%2Frepo"' in html
    assert 'href="/#/containers/alpha-c/commits/feature%2Ftopic?directory=%2Frepo"' in html
    assert 'href="/#/containers/alpha-c/commits/abcd..efab?directory=%2Frepo"' in html

    from jailbee.web.file_content import render_file

    rendered = render_file("/outer/nested/docs/report.md", b"[change](commit:main)", "c")
    assert 'commits/main?directory=%2Fouter%2Fnested%2Fdocs"' in rendered["html"]
    entry = AssistantText(id="commit", timestamp=None, text="[change](commit:main)", model=None)
    cache = RenderCache()
    for directory in ("/outer", "/outer/nested/docs"):
        rendered_entry = render_entries(
            [entry], cache, link_base=LinkBase(directory, "/session", "c")
        )[0]
        link = ET.fromstring(rendered_entry.html).find("a")
        assert link is not None
        assert parse_qs(link.attrib["href"].split("?", 1)[1]) == {"directory": [directory]}
    for rev in ("..HEAD", "HEAD..", "HEAD...main", "abcd..--help", "a..b..c", "HEAD^", "HEAD@{1}"):
        assert "href=" not in render_markdown(
            f"[bad](commit:{rev})", link_base=LinkBase("/repo", "/session", "alpha-c")
        )
    assert 'href="commit:' not in html
    assert 'href="unknown:' not in html


def test_attributed_artifact_links_open_preview() -> None:
    from jailbee.web.file_links import LinkBase

    base = LinkBase("/repo", "/repos/a/sessions/agent/s1", "a-c")
    root = ET.fromstring(render_markdown("[preview](artifact:docs/demo.html)", link_base=base))
    link = root.find("a")
    assert link is not None
    assert link.attrib["data-container-file"] == "/repo/docs/demo.html"
    assert link.attrib["data-container"] == "a-c"
    assert link.attrib["data-mode"] == "preview"
    assert parse_qs(urlsplit(link.attrib["href"]).fragment.split("?", 1)[1]) == {
        "file": ["/repo/docs/demo.html"],
        "mode": ["preview"],
    }
    assert "href=" not in render_markdown("[preview](artifact:demo.html)")
    assert "href=" not in render_markdown(
        "[bad](artifact:https://example.invalid/x.html)", link_base=base
    )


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
    assert html.count("data-container-file=") == 3


def test_assistant_local_images_use_file_resolver() -> None:
    from jailbee.web.file_links import LinkBase

    base = LinkBase("/repo", "/session", "c")
    entry = AssistantText(
        id="image",
        timestamp=None,
        text="![diagram](/tmp/a.png)\n\n/tmp/b.jpg\n\n![remote](https://example.com/a.png)",
        model=None,
    )
    html = render_entries([entry], RenderCache(), link_base=base)[0].html
    assert 'data-container-image="/tmp/a.png"' in html
    assert 'data-container-image="/tmp/b.jpg"' in html
    assert 'data-container-image="https:' not in html
    assert 'href="https://example.com/a.png"' in html


def test_cache_keeps_session_link_bases_separate() -> None:
    from jailbee.web.file_links import LinkBase

    entry = AssistantText(id="a", timestamp=None, text="[spec](x.md)", model=None)
    cache = RenderCache()
    first = render_entries([entry], cache, link_base=LinkBase("/a", "/one", "c"))[0]
    second = render_entries([entry], cache, link_base=LinkBase("/b", "/two", "d"))[0]
    assert "/a/x.md" in first.html
    assert "/b/x.md" in second.html
    assert "data-container-file" not in render_entries([entry], cache)[0].html


def test_line_targets_are_separate_from_paths() -> None:
    from jailbee.web.file_links import LinkBase

    base = LinkBase("/repo", "/session", "c", "/home/dev")
    for target, path, line in [
        ("a.py#L42", "/repo/a.py", "42"),
        ("a.py#L42-L50", "/repo/a.py", "42-50"),
        ("/tmp/a.py:42", "/tmp/a.py", "42"),
        ("~/a.py:42:7", "/home/dev/a.py", "42"),
    ]:
        link = ET.fromstring(render_markdown(f"[file]({target})", link_base=base)).find("a")
        assert link is not None
        assert link.get("data-container-file") == path
        assert link.get("data-line") == line
        assert parse_qs(urlsplit(link.attrib["href"]).fragment.split("?", 1)[1]) == {
            "file": [path],
            "line": [line],
        }


def test_inline_code_paths_only() -> None:
    from jailbee.web.file_links import LinkBase

    text = (
        "`src/main.py:42` `README.md` `a/b` `1/2` `has space.py` "
        "`https://x/y` `javascript:foo/bar`\n\n```\nsrc/main.py\n```"
    )
    html = render_markdown(text, link_base=LinkBase("/repo", "/session", "c"))
    assert html.count("data-container-file=") == 3
    assert 'data-container-file="/repo/src/main.py"' in html
    assert 'data-container-file="/repo/README.md"' in html
    assert 'data-container-file="/repo/a/b"' in html
    assert 'data-container-file="/repo/1/2"' not in html
    assert "data-container-file=" not in render_markdown(text)


def test_tool_file_paths_use_session_base_and_cache() -> None:
    from jailbee.transcripts.base import ToolCall
    from jailbee.web.file_links import LinkBase

    cache = RenderCache()
    for name in ("Read", "Edit", "Write", "MultiEdit", "Grep", "Glob"):
        call = ToolCall(
            id=name,
            timestamp=None,
            call_id=name,
            name=name,
            summary=name,
            input={"file_path": "src/a.py:42"},
        )
        first = entry_content([call], name, cache, link_base=LinkBase("/repo", "/s", "c"))
        second = entry_content([call], name, cache, link_base=LinkBase("/other", "/t", "d"))
        assert first is not None and second is not None
        if name in ("Grep", "Glob"):
            assert "data-container-file" not in first
        else:
            assert 'data-container-file="/repo/src/a.py"' in first
            assert 'data-container-file="/other/src/a.py"' in second
            assert "data-container-file" not in (entry_content([call], name, cache) or "")


def test_tool_path_with_apostrophe_is_linked() -> None:
    from jailbee.transcripts.base import ToolCall
    from jailbee.web.file_links import LinkBase

    call = ToolCall(
        id="read",
        timestamp=None,
        call_id="read",
        name="Read",
        summary="Read",
        input={"file_path": "/r/it's.py"},
    )
    rendered = entry_content([call], "read", RenderCache(), link_base=LinkBase("/r", "/s", "c"))
    root = ET.fromstring("<div>" + (rendered or "") + "</div>")
    link = root.find(".//a")
    assert link is not None
    assert link.get("data-container-file") == "/r/it's.py"
    assert link.text == "/r/it's.py"


def test_relative_filename_with_line_is_a_file_not_a_scheme() -> None:
    from jailbee.web.file_links import LinkBase

    rendered = render_markdown(
        "[file](a.py:42) `a.py:42` [mail](mailto:a@example.com) [bad](javascript:alert)",
        link_base=LinkBase("/repo", "/s", "c"),
    )
    assert rendered.count('data-container-file="/repo/a.py"') == 2
    assert 'href="mailto:a@example.com"' in rendered
    assert 'href="javascript:' not in rendered


def test_unsafe_numeric_schemes_remain_unlinked() -> None:
    from jailbee.web.file_links import LinkBase

    rendered = render_markdown(
        "[bad](javascript:42) `data:42`", link_base=LinkBase("/repo", "/s", "c")
    )
    assert "data-container-file" not in rendered
    assert 'href="javascript:' not in rendered
