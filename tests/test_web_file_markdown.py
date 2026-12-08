"""Markdown file links and authenticated image markers."""

import re
from xml.etree import ElementTree as ET

import pytest

from jailbee.web.file_links import LinkBase
from jailbee.web.markdown_render import render_markdown
from tests.test_web_files import files_client as _files_client

files_client = _files_client


def test_two_space_nested_lists_render_nested_without_changing_code_or_four_space_lists():
    source = """\
- Prepare the release
  1. Review the changes
    - Check the renderer
      1. Verify the HTML

```markdown
- literal list
  - literal nested list
```

- Existing four-space form
    - remains a nested item
"""

    html = render_markdown(source)
    root = ET.fromstring("<div>" + html + "</div>")

    lists = root.findall(".//ul")
    assert len(lists) == 4
    top = lists[0]
    prepare = top.find("li")
    assert prepare is not None and prepare.find("p").text == "Prepare the release"
    review = prepare.find("./ol/li")
    assert review is not None and review.find("p").text == "Review the changes"
    check = review.find("./ul/li")
    assert check is not None and check.find("p").text == "Check the renderer"
    verify = check.find("./ol/li")
    assert verify is not None and verify.text == "Verify the HTML"

    code = root.find(".//pre/code")
    assert code is not None
    assert "- literal list\n  - literal nested list" in "".join(code.itertext())

    assert "<li>Existing four-space form<ul>\n<li>remains a nested item</li>" in html


@pytest.mark.parametrize("first", [1, 10])
def test_three_space_list_under_ordered_item(first: int) -> None:
    source = f"{first}. Review the changes\n   - Check the renderer\n{first + 1}. Publish"
    root = ET.fromstring("<div>" + render_markdown(source) + "</div>")
    assert [element.tag for element in root] == ["ol"]
    items = root.findall("ol/li")
    assert len(items) == 2
    assert items[0].findtext("ul/li") == "Check the renderer"
    assert "".join(items[1].itertext()).strip() == "Publish"


def test_nested_list_preserves_indented_code_and_continuation():
    source = "- Parent\n  - Child\n\n        - literal code\n\n    Continued child."
    root = ET.fromstring("<div>" + render_markdown(source) + "</div>")
    child = root.find("./ul/li/ul/li")
    assert child is not None
    code = child.find(".//pre/code")
    assert code is not None and "- literal code" in "".join(code.itertext())
    assert any(p.text == "Continued child." for p in child.findall("p"))


def test_mermaid_fence_keeps_escaped_source_and_other_fences_unchanged():
    html = render_markdown(
        '```mermaid\ngraph LR\n A["<script>alert(1)</script>"] --> B\n```\n\n```text\nhello\n```'
    )
    root = ET.fromstring("<div>" + html + "</div>")
    diagram = root.find(".//pre[@data-mermaid]")
    assert diagram is not None
    assert "<script>alert(1)</script>" in "".join(diagram.itertext())
    assert diagram.find(".//script") is None
    assert len(root.findall(".//pre[@data-mermaid]")) == 1
    assert "hello" in "".join(root.itertext())


def test_render_markdown_file_links_and_images():
    html = render_markdown(
        "[sibling](sibling.md) [parent](../other.md) [absolute](/else.md)\n\n"
        "![local](diagram.png) ![remote](https://example.com/image.png)",
        link_base=LinkBase("/repo/docs", "", "alpha-c"),
        local_images=True,
    )
    root = ET.fromstring("<div>" + re.sub(r"<img ([^>]+)>", r"<img \1/>", html) + "</div>")
    links = {link.text: link for link in root.findall(".//a")}
    assert links["sibling"].get("data-container-file") == "/repo/docs/sibling.md"
    assert links["parent"].get("data-container-file") == "/repo/other.md"
    assert links["absolute"].get("data-container-file") == "/else.md"
    assert links["remote"].get("href") == "https://example.com/image.png"
    image = root.find(".//img")
    assert image is not None
    assert image.get("data-container-image") == "/repo/docs/diagram.png"
    assert image.get("src") is None


def test_opened_markdown_links_home_paths_and_real_file_route(files_client):
    client, fake, _, _ = files_client
    fake.content = b"[notes](~/notes.md) `~/scratch.py` [sibling](other.md#L4)"
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/repo/readme.md"})
    assert response.status_code == 200
    root = ET.fromstring("<div>" + response.json()["html"] + "</div>")
    links = root.findall(".//a")
    assert [link.get("data-container-file") for link in links] == [
        "/home/dev/notes.md",
        "/home/dev/scratch.py",
        "/home/dev/repo/other.md",
    ]
    assert all(link.get("href").startswith("/#/containers/alpha-c/files?") for link in links)
    assert links[-1].get("data-line") == "4"


def test_inline_raw_rejects_images_over_view_limit(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/large.png\x00file\x003000000\x000\x00"
    fake.content = b"\x89PNG\r\n\x1a\nimage"
    response = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": "/large.png", "inline": "true"}
    )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"


def test_file_markdown_resolves_links_and_marks_only_local_images(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/repo/docs/readme.md\x00file\x00100\x000\x00"
    fake.content = (
        b"[sibling](../other.md)\n\n![diagram](diagram.png)\n\n![remote](https://example.com/a.png)"
    )
    response = client.get(
        "/api/containers/alpha-c/files/entry", params={"path": "/repo/docs/readme.md"}
    )
    assert response.status_code == 200
    html = response.json()["html"]
    root = ET.fromstring("<div>" + re.sub(r"<img ([^>]+)>", r"<img \1/>", html) + "</div>")
    assert root.find(".//a").get("data-container-file") == "/repo/other.md"
    image = root.find(".//img")
    assert image is not None
    assert image.get("data-container-image") == "/repo/docs/diagram.png"
    assert image.get("src") is None
    assert any(a.get("href") == "https://example.com/a.png" for a in root.findall(".//a"))
