"""Markdown file links and authenticated image markers."""

import re
from xml.etree import ElementTree as ET

from tests.test_web_files import files_client as _files_client

files_client = _files_client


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
