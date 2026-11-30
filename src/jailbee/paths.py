"""Path utilities — XDG-compliant config location, environment expansion."""

import os
from pathlib import Path

REPO_CONFIG_DIR = ".jailbee"
"""The repo config directory. The pre-1.0 `.gie/` is reported, not read
(`config.retired`)."""


def expand_path(path: str | Path) -> Path:
    """Expand ~, $VARS, and resolve to an absolute path."""
    p = Path(os.path.expandvars(str(path))).expanduser()
    return p.resolve() if not p.is_absolute() else p


def display_path(path: Path) -> str:
    """`path` with the user's home directory shown as `~`, for output.

    The counterpart to `expand_path`'s tilde handling. A path under
    `$XDG_DATA_HOME` is most of a terminal line, long enough that Rich folds it
    mid-word under a narrow table — and the `~` form is both shorter and the
    form the user would type back. Absolute either way when `path` is outside
    the home directory, or when the home directory cannot be determined
    (`Path.home()` raises `RuntimeError` when it cannot be resolved).
    """
    try:
        relative = path.relative_to(Path.home())
    except (ValueError, RuntimeError):
        return str(path)
    return "~" if str(relative) == "." else f"~/{relative}"


def xdg_data_home() -> Path:
    """Return $XDG_DATA_HOME if set, else ~/.local/share (XDG Base Dir spec)."""
    xdg = os.environ.get("XDG_DATA_HOME")
    return Path(xdg) if xdg else Path.home() / ".local" / "share"


def repo_config_path(repo_root: Path) -> Path | None:
    """Return `repo_root`'s existing config file, or None if it has none."""
    candidate = repo_root / REPO_CONFIG_DIR / "config.yaml"
    return candidate if candidate.is_file() else None


def find_repo_config() -> Path:
    """Return the repo config path in CWD, or raise ConfigNotFoundError.

    No walk-up: the file must live directly under the current directory. A
    repo still on the pre-1.0 `.gie/` gets the retired-config error instead.
    """
    # Local import avoids circular import (config.py imports from paths).
    from jailbee.config import ConfigNotFoundError
    from jailbee.config.retired import raise_retired, repo_hits

    candidate = repo_config_path(Path.cwd())
    if candidate is not None:
        return candidate
    raise_retired(repo_hits(Path.cwd()))
    raise ConfigNotFoundError(
        "No .jailbee/config.yaml found in current directory.\n"
        "jailbee must be run from a repo root containing .jailbee/config.yaml.\n"
        "Run `jailbee config init` to create a template."
    )
