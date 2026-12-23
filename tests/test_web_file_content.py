"""Content classification through the authenticated file API."""

from dataclasses import replace

import pytest

from jailbee.config.models_remote import RemoteWebFilesConfig
from tests.test_web_files import files_client as _files_client

files_client = _files_client


@pytest.mark.parametrize(
    ("path", "content", "expected"),
    [
        ("/a.pdf", b"%PDF-1.4\n", "pdf"),
        ("/a.PDF", b"%PDF-1.4\n", "pdf"),
        ("/a.pdf", b"not a PDF", "text"),
        ("/a.txt", b"%PDF-1.4\n", "text"),
    ],
)
def test_pdf_requires_extension_and_magic(files_client, path, content, expected):
    client, fake, _, _ = files_client
    fake.metadata = f"ok\x00{path}\x00file\x00{len(content)}\x000\x00".encode()
    fake.content = content
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": path})
    assert response.json()["kind"] == expected


def test_pdf_entry_reads_only_metadata_and_signature(files_client, mocker):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/a.pdf\x00file\x001000000\x000\x00"
    fake.content = b"%PDF-1.4"
    reads = mocker.spy(fake, "exec_capped_bytes")
    response = client.get("/api/containers/alpha-c/files/entry?path=/a.pdf")
    assert response.status_code == 200
    assert response.json()["kind"] == "pdf"
    assert [call.kwargs["max_bytes"] for call in reads.call_args_list] == [16384, 5]


def test_large_pdf_uses_download_limit_and_raw_keeps_sandbox(files_client):
    client, fake, _, _ = files_client
    content = b"%PDF-" + b"x" * (2 * 1048576)
    fake.metadata = f"ok\x00/a.pdf\x00file\x00{len(content)}\x000\x00".encode()
    fake.content = content
    entry = client.get("/api/containers/alpha-c/files/entry", params={"path": "/a.pdf"})
    assert entry.status_code == 200
    assert entry.json()["kind"] == "pdf"
    raw = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": "/a.pdf", "inline": "true"}
    )
    assert raw.status_code == 200
    assert raw.content == content
    assert (
        raw.headers["content-security-policy"]
        == "sandbox; default-src 'none'; frame-ancestors 'none'"
    )
    assert raw.headers["x-content-type-options"] == "nosniff"


def test_large_non_pdf_is_not_fetched(files_client, mocker):
    client, fake, _, _ = files_client
    reads = mocker.spy(fake, "exec_capped_bytes")
    fake.metadata = b"ok\x00/a.pdf\x00file\x0030000000\x000\x00"
    fake.content = b"not a PDF"
    response = client.get("/api/containers/alpha-c/files/entry", params={"path": "/a.pdf"})
    assert response.json()["too_large"] is True
    assert reads.call_count == 2  # Metadata and a bounded signature probe, no body read.
    assert reads.call_args.kwargs["max_bytes"] == 5


def test_pdf_above_the_preview_ceiling_is_offered_for_download_unread(files_client, mocker):
    """The 2048 MiB download default must not raise what a preview buffers."""
    client, fake, _, _ = files_client
    fake.content = b"%PDF-1.4"
    ceiling = 50 * 1048576
    for size, kind in ((ceiling, "pdf"), (ceiling + 1, "binary")):
        reads = mocker.spy(fake, "exec_capped_bytes")
        fake.metadata = f"ok\x00/a.pdf\x00file\x00{size}\x000\x00".encode()
        entry = client.get("/api/containers/alpha-c/files/entry", params={"path": "/a.pdf"})
        assert entry.status_code == 200
        assert entry.json()["kind"] == kind
        mocker.stop(reads)
    assert entry.json()["too_large"] is True
    reads = mocker.spy(fake, "exec_capped_bytes")
    raw = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": "/a.pdf", "inline": "true"}
    )
    assert (raw.status_code, raw.json()["detail"]["code"]) == (413, "too_large")
    assert reads.call_count == 1  # Only the metadata.


def test_a_view_limit_above_the_ceiling_does_not_raise_it_for_a_pdf(files_client, mocker):
    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_view_mib=100))
    fake.metadata = f"ok\x00/a.pdf\x00file\x00{60 * 1048576}\x000\x00".encode()
    reads = mocker.spy(fake, "exec_capped_bytes")
    entry = client.get("/api/containers/alpha-c/files/entry", params={"path": "/a.pdf"})
    assert entry.json()["too_large"] is True
    assert reads.call_count == 1  # Only the metadata.


def test_pdf_growing_past_the_preview_ceiling_is_refused(files_client, mocker):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/a.pdf\x00file\x005\x000\x00"
    fake.content = b"%PDF-" + b"x" * (50 * 1048576)
    reads = mocker.spy(fake, "exec_capped_bytes")
    raw = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": "/a.pdf", "inline": "true"}
    )
    assert raw.status_code == 413
    assert max(call.kwargs["max_bytes"] for call in reads.call_args_list) == 50 * 1048576 + 1


def test_pdf_above_the_download_limit_is_refused(files_client):
    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2))
    fake.metadata = b"ok\x00/a.pdf\x00file\x003000000\x000\x00"
    fake.content = b"%PDF-1.4"
    for endpoint in ("entry", "raw"):
        response = client.get(
            f"/api/containers/alpha-c/files/{endpoint}", params={"path": "/a.pdf", "inline": "true"}
        )
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "too_large"


def test_raw_pdf_probe_cannot_bypass_view_limit_when_body_changes(files_client, mocker):
    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2))
    fake.metadata = b"ok\x00/a.pdf\x00file\x005\x000\x00"
    original = fake.exec_capped_bytes

    def swapped(*args, **kwargs):
        if kwargs["max_bytes"] == 5:
            return b"%PDF-"
        if kwargs["max_bytes"] > 16384:
            return b"x" * (1048576 + 1)
        return original(*args, **kwargs)

    mocker.patch.object(fake, "exec_capped_bytes", side_effect=swapped)
    response = client.get("/api/containers/alpha-c/files/raw?path=/a.pdf&inline=true")
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"


def test_pdf_growth_after_metadata_is_refused_at_download_limit(files_client):
    client, fake, ctx, _ = files_client
    ctx.deps = replace(ctx.deps, files=RemoteWebFilesConfig(max_view_mib=1, max_download_mib=2))
    fake.metadata = b"ok\x00/a.pdf\x00file\x005\x000\x00"
    fake.content = b"%PDF-" + b"x" * (2 * 1048576)
    response = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": "/a.pdf", "inline": "true"}
    )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "too_large"


def test_markdown_is_rendered_safely(files_client):
    client, fake, _, _ = files_client
    fake.content = b"# Hello\n\n<script>alert(1)</script>"
    response = client.get("/api/containers/alpha-c/files/entry?path=/home/dev/repo/spec.md")
    assert response.status_code == 200
    assert response.json()["kind"] == "markdown"
    assert "<h1>Hello</h1>" in response.json()["html"]
    assert "<script>" not in response.json()["html"]


@pytest.mark.parametrize("content", [b"\n\nx = 1\n\n\n", b"x = 1", b"\n\n"])
def test_source_lines_preserve_blank_lines(files_client, content):
    import re
    from html import unescape

    client, fake, _, _ = files_client
    fake.content = content
    response = client.get("/api/containers/alpha-c/files/entry?path=/a.py")
    assert response.status_code == 200
    lines = [unescape(re.sub(r"<[^>]+>", "", line)) for line in response.json()["lines"]]
    assert lines == content.decode().splitlines()


def test_binary_and_large_files_are_info_panels(files_client):
    client, fake, _, _ = files_client
    fake.metadata = b"ok\x00/file.bin\x00file\x003\x000\x00"
    fake.content = b"\x00\xffa"
    response = client.get("/api/containers/alpha-c/files/entry?path=/file.bin")
    assert response.json()["kind"] == "binary"
    fake.metadata = b"ok\x00/file.bin\x00file\x003000000\x000\x00"
    response = client.get("/api/containers/alpha-c/files/entry?path=/file.bin")
    assert response.status_code == 200
    assert response.json()["too_large"] is True


@pytest.mark.parametrize(
    ("suffix", "content", "mime"),
    [
        ("png", b"\x89PNG\r\n\x1a\n1234", "image/png"),
        ("jpg", b"\xff\xd8\xff1234", "image/jpeg"),
        ("gif", b"GIF89a1234", "image/gif"),
        ("webp", b"RIFF1234WEBP", "image/webp"),
        ("svg", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "image/svg+xml"),
    ],
)
def test_images_are_served_as_isolated_image_only_with_matching_magic(
    files_client, suffix, content, mime
):
    client, fake, _, _ = files_client
    path = f"/a.{suffix}"
    fake.metadata = f"ok\x00{path}\x00file\x00{len(content)}\x000\x00".encode()
    fake.content = content
    assert (
        client.get("/api/containers/alpha-c/files/entry", params={"path": path}).json()["kind"]
        == "image"
    )
    response = client.get(
        "/api/containers/alpha-c/files/raw", params={"path": path, "inline": "true"}
    )
    assert response.headers["content-type"] == mime
    assert response.headers["content-disposition"].startswith("inline;")
    assert "default-src 'none'" in response.headers["content-security-policy"]
    fake.content = b"not png"
    assert (
        client.get("/api/containers/alpha-c/files/entry", params={"path": path}).json()["kind"]
        != "image"
    )
