"""The retired-key report: config keys JailBee no longer reads.

Every layer (global, repo, host-local) is scanned on its raw dict before
anything else reads it, and all hits are raised together as one
`RetiredConfigError`, so a user fixes every retired key in one pass instead of
one per run, and gets the fix instead of Pydantic's "Extra inputs are not
permitted".

Three registries feed the report; a later release adds entries, not code:

- `RETIRED_KEYS`: a key at a fixed dotted path, optionally limited to some
  layers.
- `RAW_CHECKS`: a function of one raw layer, for what a fixed path cannot
  name (a retired value, a key inside list items).
- `REPO_CHECKS`: a function of the repo root, for retired on-disk layout.

An entry with `migratable=True` tells the user `jailbee config migrate` can
make the fix. Keys retired before 2.0 are not listed: they get the generic
unknown-field error.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from jailbee.config.errors import ConfigError

Layer = Literal["global", "repo", "local"]
ALL_LAYERS: frozenset[Layer] = frozenset({"global", "repo", "local"})

UPGRADE_DOC_URL = "https://jailbee.gisgro.io/docs/upgrading-to-2.0/"
MIGRATE_NOTE = "`jailbee config migrate` can do this"


@dataclass(frozen=True)
class RetiredKey:
    """A retired key at `path`, with the fix shown to the user."""

    path: tuple[str, ...]
    fix: str
    migratable: bool = False
    layers: frozenset[Layer] = ALL_LAYERS

    @property
    def key(self) -> str:
        return ".".join(self.path)

    def present_in(self, raw: Mapping[str, object]) -> bool:
        node: object = raw
        for part in self.path:
            if not isinstance(node, Mapping) or part not in node:
                return False
            node = node[part]
        return True


@dataclass(frozen=True)
class RetiredHit:
    """One retired key found in one file."""

    file: str
    key: str
    fix: str
    migratable: bool = False

    def line(self) -> str:
        note = f" ({MIGRATE_NOTE})" if self.migratable else ""
        return f"{self.file}: `{self.key}` — {self.fix}{note}"


RawCheck = Callable[[Mapping[str, object], Layer], Iterable[RetiredKey]]
"""Finds retired keys in one raw layer; `layers` of what it yields is ignored."""

RepoCheck = Callable[[Path], Iterable[RetiredHit]]
"""Finds retired on-disk layout under a repo root."""


RETIRED_KEYS: tuple[RetiredKey, ...] = (
    # Released in 1.8.0 as the children's default; `agents.default_runner`
    # (every container) replaced it, a grant profile's `default_runner` keeps
    # the children-only meaning.
    RetiredKey(
        ("orchestration", "default_runner"),
        "rename it to `agents.default_runner` (applies to every container), or set "
        "`default_runner` on an orchestration profile to keep it children-only",
    ),
)

RAW_CHECKS: tuple[RawCheck, ...] = ()

REPO_CHECKS: tuple[RepoCheck, ...] = ()

# ---- Moves `jailbee config migrate` still performs (ticket 05) ------------
# Kept until CONFIG_MIGRATE_REMOVAL_VERSION. Both keys are global-layer only:
# the local and repo layers already refuse them with their own message.
RETIRED_KEYS = (
    *RETIRED_KEYS,
    RetiredKey(
        ("github", "api_tokens"),
        "set `github.token` in the repo's host-local file instead",
        migratable=True,
        layers=frozenset({"global"}),
    ),
    RetiredKey(
        ("credentials", "repos"),
        "set `credentials.group` in the repo's host-local file instead",
        migratable=True,
        layers=frozenset({"global"}),
    ),
)
# Repo-scope egress overrides in state.sqlite are reported where a database is
# at hand, not here: see `egress_scope.legacy_egress_hits` (the CLI's config
# load and `jb doctor` call it). A raw-layer check cannot see the database.


class RetiredConfigError(ConfigError):
    """Config holds retired keys; `hits` lists every one found."""

    def __init__(self, hits: Sequence[RetiredHit]) -> None:
        self.hits = tuple(hits)
        listed = "\n".join(f"  {hit.line()}" for hit in self.hits)
        super().__init__(
            "Config uses keys JailBee 2.0 no longer reads. Fix each of them:\n"
            f"{listed}\nSee {UPGRADE_DOC_URL}"
        )


def retired_hits(raw: Mapping[str, object], *, layer: Layer, file: str) -> list[RetiredHit]:
    """Every retired key in one raw layer read from `file`."""
    found = [entry for entry in RETIRED_KEYS if layer in entry.layers and entry.present_in(raw)]
    for check in RAW_CHECKS:
        found.extend(check(raw, layer))
    return [RetiredHit(file, entry.key, entry.fix, entry.migratable) for entry in found]


def repo_hits(repo_root: Path) -> list[RetiredHit]:
    """Every retired on-disk layout under `repo_root`."""
    return [hit for check in REPO_CHECKS for hit in check(repo_root)]


def raise_retired(hits: Sequence[RetiredHit]) -> None:
    """Raise one `RetiredConfigError` listing `hits`; nothing when empty."""
    if hits:
        raise RetiredConfigError(hits)


def check_layers(
    layers: Iterable[tuple[Layer, str, Mapping[str, object]]], repo_root: Path | None = None
) -> None:
    """Scan `(layer, file, raw)` layers and the repo root; raise once for all hits."""
    hits = repo_hits(repo_root) if repo_root is not None else []
    for layer, file, raw in layers:
        hits.extend(retired_hits(raw, layer=layer, file=file))
    raise_retired(hits)


def _check_agents_spelling(
    global_raw: dict[str, object],
    repo_raw: dict[str, object],
    global_path: Path,
    repo_path: Path,
) -> None:
    """Raise ConfigError if the legacy `claude:` and `agents.claude` spellings
    are both in play across the two layers.

    `resolve_agents_raw` catches the same conflict on the merged dict, but by
    then the layers are indistinguishable and the surrounding message in
    `_build_config_from_dict` can only name the repo config. The likely shape
    of this conflict for an existing user is a `claude:` block left in
    `global.yaml` (what the old template wrote) meeting an `agents.claude` in
    a repo config — so the file the user must edit is precisely the one that
    message would *not* name. Report every file that carries either spelling.
    """

    def _has_agents_claude(raw: dict[str, object]) -> bool:
        agents = raw.get("agents")
        return isinstance(agents, dict) and "claude" in agents

    legacy = [p for raw, p in ((global_raw, global_path), (repo_raw, repo_path)) if "claude" in raw]
    modern = [
        p
        for raw, p in ((global_raw, global_path), (repo_raw, repo_path))
        if _has_agents_claude(raw)
    ]
    if not legacy or not modern:
        return
    listed = "\n  ".join(f"{p} ({label})" for p, label in _label_spellings(legacy, modern))
    raise ConfigError(
        "Config defines both the legacy `claude:` block and `agents.claude` — "
        "keep one. `agents.claude` is the preferred spelling; the `claude:` "
        f"block is a supported legacy alias. Files involved:\n  {listed}"
    )


def _label_spellings(legacy: list[Path], modern: list[Path]) -> list[tuple[Path, str]]:
    """`(path, "claude:" / "agents.claude" / both)` for each file involved,
    in `legacy`-then-`modern` file order without repeating a path."""
    labels: dict[Path, list[str]] = {}
    for path in legacy:
        labels.setdefault(path, []).append("claude:")
    for path in modern:
        labels.setdefault(path, []).append("agents.claude")
    return [(path, " and ".join(spellings)) for path, spellings in labels.items()]
