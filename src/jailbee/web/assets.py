"""Where the built browser app lives. Standard library only.

`make web` builds `frontend/` into `static/` next to this file. The
directory is gitignored: it exists in a release wheel and in a checkout
after `make web`, never in git.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


def build_id(directory: Path | None) -> str | None:
    """Hash the entry point with its embedded identifier normalized."""
    if directory is None:
        return None
    try:
        content = (directory / "index.html").read_bytes()
    except OSError:
        return None
    content = re.sub(
        rb'(<meta name="jailbee-build" content=")[0-9a-f]{64}("\s*/?>)',
        rb"\g<1>" + b"0" * 64 + rb"\g<2>",
        content,
    )
    return hashlib.sha256(content).hexdigest()


def default_static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def frontend_built(directory: Path) -> bool:
    return (directory / "index.html").is_file()
