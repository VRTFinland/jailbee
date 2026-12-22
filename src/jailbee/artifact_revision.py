"""Store frozen artifact sources; derive preview dependencies with the live compiler."""

from __future__ import annotations

import errno
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import Struct
from typing import TYPE_CHECKING
from urllib.parse import quote

from jailbee.artifact_preview import (
    DEFAULT_VIEW_MIB,
    MAX_ASSETS,
    MAX_PREVIEW_BYTES,
    PreviewError,
    compile_preview,
)
from jailbee.artifact_storage import NotRegularFileError, open_tree, read_regular, replace_revision

if TYPE_CHECKING:
    from collections.abc import Callable

_SOURCE_HEADER = Struct("!HI")
_MAGIC = b"JBA2"
_MAX_PATH_BYTES = 4096
_MAX_SOURCES = MAX_ASSETS + 1
MAX_REVISION_BYTES = (
    len(_MAGIC) + _MAX_SOURCES * (_SOURCE_HEADER.size + _MAX_PATH_BYTES) + MAX_PREVIEW_BYTES
)


@dataclass(frozen=True)
class PublishedPreview:
    html: str
    revision: str
    dependencies: tuple[str, ...]


def _decode_sources(data: bytes) -> dict[bytes, bytes]:
    invalid = PreviewError("invalid_revision", 422)
    if not data.startswith(_MAGIC) or len(data) > MAX_REVISION_BYTES:
        raise invalid
    index = len(_MAGIC)
    remaining = MAX_PREVIEW_BYTES
    sources: dict[bytes, bytes] = {}
    while index < len(data):
        if len(sources) >= _MAX_SOURCES or index + _SOURCE_HEADER.size > len(data):
            raise invalid
        name_size, size = _SOURCE_HEADER.unpack_from(data, index)
        index += _SOURCE_HEADER.size
        end = index + name_size + size
        if not 0 < name_size <= _MAX_PATH_BYTES or size > remaining or end > len(data):
            raise invalid
        key = data[index : index + name_size]
        if key in sources:
            raise invalid
        sources[key] = data[index + name_size : end]
        remaining -= size
        index = end
    return sources


def compile_revision(
    data: bytes,
    path: str,
    *,
    scripts: bool,
    view_limit: int,
    check_deadline: Callable[[], object] | None = None,
) -> PublishedPreview:
    sources = _decode_sources(data)
    entry = Path(path)
    dependencies: list[str] = []

    def read(source: str, limit: int) -> bytes:
        relative = str(Path(source).relative_to(entry.parent))
        try:
            content = sources[relative.encode()]
        except KeyError as exc:
            raise PreviewError("invalid_revision", 422) from exc
        if len(content) > min(limit, view_limit):
            raise PreviewError("too_large", 413)
        return content

    def read_asset(source: str, limit: int) -> bytes:
        content = read(source, limit)
        dependencies.append(str(Path(source).relative_to(entry.parent)))
        return content

    html = _artifact_text(read(path, MAX_PREVIEW_BYTES))
    compiled = compile_preview(
        path,
        html,
        read_asset,
        scripts=scripts,
        view_limit=view_limit,
        check_deadline=check_deadline,
    )
    return PublishedPreview(compiled, sha256(data).hexdigest(), tuple(dependencies))


def _artifact_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PreviewError("invalid_encoding", 422) from exc


def _build(directory: int, path: Path) -> bytes:
    sources: dict[bytes, bytes] = {}
    view_limit = DEFAULT_VIEW_MIB * 1048576
    remaining = view_limit

    def read(source: str, limit: int) -> bytes:
        nonlocal remaining
        relative = str(Path(source).relative_to(path.parent))
        key = relative.encode()
        if key not in sources:
            content = read_regular(directory, relative, min(limit, remaining))
            if len(content) > remaining or len(sources) >= _MAX_SOURCES:
                raise PreviewError("too_large", 413)
            sources[key] = content
            remaining -= len(content)
        if len(sources[key]) > limit:
            raise PreviewError("too_large", 413)
        return sources[key]

    html = _artifact_text(read(str(path), view_limit))
    for scripts in (False, True):
        compile_preview(str(path), html, read, scripts=scripts, view_limit=view_limit)
    return b"".join(
        [_MAGIC]
        + [
            _SOURCE_HEADER.pack(len(key), len(content)) + key + content
            for key, content in sorted(sources.items())
        ]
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
        from jailbee.git import exclude_artifact_sidecars

        try:
            exclude_artifact_sidecars(path.parent)
        except OSError as exc:
            print(f"Warning: could not exclude artifact sidecars from Git: {exc}", file=sys.stderr)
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
