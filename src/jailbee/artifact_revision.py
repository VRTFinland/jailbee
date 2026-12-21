"""Build and decode the two frozen preview modes of a local artifact revision."""

from __future__ import annotations

import errno
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import Struct
from urllib.parse import quote

from jailbee.artifact_preview import MAX_PREVIEW_BYTES, PreviewError, compile_preview
from jailbee.artifact_storage import NotRegularFileError, open_tree, read_regular, replace_revision

_HEADER = Struct("!4sIIII")
_MAGIC = b"JBA1"
MAX_REVISION_BYTES = _HEADER.size + 2 * MAX_PREVIEW_BYTES


@dataclass(frozen=True)
class PublishedPreview:
    html: str
    revision: str


def decode_revision(data: bytes, *, scripts: bool, view_limit: int) -> PublishedPreview:
    if len(data) < _HEADER.size:
        raise PreviewError("invalid_revision", 422)
    magic, static_input, scripts_input, static_size, scripts_size = _HEADER.unpack_from(data)
    if (
        magic != _MAGIC
        or len(data) != _HEADER.size + static_size + scripts_size
        or max(static_input, scripts_input, static_size, scripts_size) > MAX_PREVIEW_BYTES
    ):
        raise PreviewError("invalid_revision", 422)
    # The record is not trusted to report its original input size accurately.
    mode_size = max(scripts_input, scripts_size) if scripts else max(static_input, static_size)
    if mode_size > view_limit:
        raise PreviewError("too_large", 413)
    boundary = _HEADER.size + static_size
    payload = data[boundary:] if scripts else data[_HEADER.size : boundary]
    try:
        return PublishedPreview(payload.decode("utf-8"), sha256(data).hexdigest())
    except UnicodeDecodeError as exc:
        raise PreviewError("invalid_revision", 422) from exc


def _build(directory: int, path: Path) -> bytes:
    sources: dict[str, bytes] = {}
    max_input = 0

    def read(source: str, limit: int) -> bytes:
        nonlocal max_input
        relative = str(Path(source).relative_to(path.parent))
        if relative not in sources:
            sources[relative] = read_regular(directory, relative, limit)
        content = sources[relative]
        if len(content) > limit:
            raise PreviewError("too_large", 413)
        max_input = max(max_input, len(content))
        return content

    entry = read(str(path), MAX_PREVIEW_BYTES)
    try:
        html = entry.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PreviewError("invalid_encoding", 422) from exc
    static = compile_preview(str(path), html, read, scripts=False).encode()
    static_input = max_input
    scripts = compile_preview(str(path), html, read, scripts=True).encode()
    return (
        _HEADER.pack(_MAGIC, static_input, max_input, len(static), len(scripts)) + static + scripts
    )


def publish(path: Path) -> str:
    """Publish on the container filesystem and return an attributed Markdown link."""
    try:
        path = Path("/" + str(path.expanduser().absolute()).lstrip("/"))
        encoded = str(path).encode()
    except (RuntimeError, UnicodeError) as exc:
        raise PreviewError("invalid_path", 422) from exc
    if (
        path.suffix.lower() not in (".html", ".htm")
        or ".." in path.parts
        or len(encoded) > 4096
        or any(byte < 32 or byte == 127 for byte in encoded)
    ):
        raise PreviewError("invalid_path", 422)
    try:
        with open_tree(str(path.parent)) as directory:
            replace_revision(directory, path.name, lambda: _build(directory, path))
    except FileNotFoundError as exc:
        raise PreviewError("not_found", 404) from exc
    except PermissionError as exc:
        raise PreviewError("permission_denied", 403) from exc
    except BlockingIOError as exc:
        raise PreviewError("update_busy", 409) from exc
    except NotRegularFileError as exc:
        raise PreviewError("unsupported_type", 422) from exc
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EINVAL):
            raise PreviewError("invalid_path", 422) from exc
        raise PreviewError("update_failed", 500) from exc
    return f"[Open artifact](artifact:{quote(str(path))})"
