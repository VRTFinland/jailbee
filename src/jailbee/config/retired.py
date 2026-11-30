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
from jailbee.constants import UPGRADE_URL

Layer = Literal["global", "repo", "local"]
ALL_LAYERS: frozenset[Layer] = frozenset({"global", "repo", "local"})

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
    """One retired key found in one file.

    `record` marks a database record rather than a config key: `key` is then
    prose naming the records, shown unquoted.
    """

    file: str
    key: str
    fix: str
    migratable: bool = False
    record: bool = False

    def line(self) -> str:
        note = f" ({MIGRATE_NOTE})" if self.migratable else ""
        key = self.key if self.record else f"`{self.key}`"
        return f"{self.file}: {key} — {self.fix}{note}"


RawCheck = Callable[[Mapping[str, object], Layer], Iterable[RetiredKey]]
"""Finds retired keys in one raw layer; `layers` of what it yields is ignored."""

RepoCheck = Callable[[Path], Iterable[RetiredHit]]
"""Finds retired on-disk layout under a repo root."""


_ORCHESTRATION_KEYS: tuple[RetiredKey, ...] = (
    # Released in 1.8.0 as the children's default; `agents.default_runner`
    # (every container) replaced it, a grant profile's `default_runner` keeps
    # the children-only meaning.
    RetiredKey(
        ("orchestration", "default_runner"),
        "rename it to `agents.default_runner` (applies to every container), or set "
        "`default_runner` on an orchestration profile to keep it children-only",
    ),
)

# --- 1.x legacy config forms, removed in 2.0 ---------------------------
# Kept as one block, apart from the entries `jailbee config migrate` can fix.

_REMOVE = "remove it"

LEGACY_FORM_KEYS: tuple[RetiredKey, ...] = (
    RetiredKey(
        ("chrome",),
        "move the block to `browsers.chrome` (add `source: host`, the old block's behaviour)",
    ),
    RetiredKey(("claude_credentials",), "rename it to `credentials`"),
    RetiredKey(("remote", "ssh", "shell"), "rename it to `remote.ssh.console`"),
    RetiredKey(
        ("remote", "ssh", "gui"),
        "replace it with `remote.ssh.rdp` and `remote.ssh.waypipe`, both set to its value",
    ),
    RetiredKey(
        ("dashboard",),
        f"{_REMOVE}: the dashboards keep their own columns (Settings in `jailbee dashboard`)",
        layers=frozenset({"repo", "local"}),
    ),
    *(
        RetiredKey(
            ("dashboard", key),
            f"{_REMOVE}: the dashboards keep their own columns (Settings in `jailbee dashboard`)",
            layers=frozenset({"global"}),
        )
        for key in ("fields", "hide", "auto_hide")
    ),
    RetiredKey(
        ("golden", "python"),
        f"{_REMOVE}: the container's Python comes from the base image (`golden.ubuntu_version`)",
    ),
)

LEGACY_PR_KEYS: Mapping[str, str] = {
    "ai_pr_description": "ai_description",
    "ai_pr_branch": "ai_branch",
    "ai_pr_model": "model",
    "ai_pr_timeout": "timeout",
    "pr_prompt": "prompt",
}
"""The 1.x PR keys on the Claude block, and their name under `pr:`."""


def _legacy_pr_keys(raw: Mapping[str, object], layer: Layer) -> Iterable[RetiredKey]:
    agents = raw.get("agents")
    blocks = (
        (("claude",), raw.get("claude")),
        (("agents", "claude"), agents.get("claude") if isinstance(agents, Mapping) else None),
    )
    for path, block in blocks:
        if not isinstance(block, Mapping):
            continue
        for old, new in LEGACY_PR_KEYS.items():
            if old in block:
                yield RetiredKey((*path, old), f"move it to `pr.{new}`")


def _shell_entrypoint(raw: Mapping[str, object], layer: Layer) -> Iterable[RetiredKey]:
    remote = raw.get("remote")
    ssh = remote.get("ssh") if isinstance(remote, Mapping) else None
    if isinstance(ssh, Mapping) and ssh.get("default_entrypoint") == "shell":
        yield RetiredKey(
            ("remote", "ssh", "default_entrypoint"), "set it to `console` instead of `shell`"
        )


def _autostart_step_scope(raw: Mapping[str, object], layer: Layer) -> Iterable[RetiredKey]:
    """A step's own `network:` / `mounts:`; the staged form sets them on the stage."""
    autostart = raw.get("autostart")
    if not isinstance(autostart, Mapping):
        return
    for trigger in ("on_create", "on_start"):
        entries = autostart.get(trigger)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            if "stage" in entry:
                chains = entry.get("chains")
                steps = [entry.get("steps")]
                if isinstance(chains, list):
                    steps += [c.get("steps") for c in chains if isinstance(c, Mapping)]
                found = [s for lst in steps if isinstance(lst, list) for s in lst]
            else:
                found = [entry]
            for step in found:
                if not isinstance(step, Mapping):
                    continue
                for key in ("network", "mounts"):
                    if key in step:
                        yield RetiredKey(
                            ("autostart", f"{trigger}[{step.get('name')}]", key),
                            f"move it to the enclosing stage's `{key}:` (staged autostart "
                            "form: `- stage: <name>` with the steps under `steps:`)",
                        )


def _gie_dir(repo_root: Path) -> Iterable[RetiredHit]:
    """The pre-1.0 `.gie/` config directory, when `.jailbee/` has no config."""
    legacy = repo_root / ".gie" / "config.yaml"
    if legacy.is_file() and not (repo_root / ".jailbee" / "config.yaml").is_file():
        yield RetiredHit(str(legacy), ".gie/", f"run `git mv .gie .jailbee` in {repo_root}")


LEGACY_FORM_CHECKS: tuple[RawCheck, ...] = (
    _legacy_pr_keys,
    _shell_entrypoint,
    _autostart_step_scope,
)

# --- end of 1.x legacy config forms -----------------------------------------

RAW_CHECKS: tuple[RawCheck, ...] = LEGACY_FORM_CHECKS

REPO_CHECKS: tuple[RepoCheck, ...] = (_gie_dir,)

# ---- Moves `jailbee config migrate` still performs ------------------------
# Kept until CONFIG_MIGRATE_REMOVAL_VERSION. Both keys are global-layer only:
# the local and repo layers already refuse them with their own message.
_MIGRATABLE_KEYS: tuple[RetiredKey, ...] = (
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

RETIRED_KEYS: tuple[RetiredKey, ...] = (
    *_ORCHESTRATION_KEYS,
    *LEGACY_FORM_KEYS,
    *_MIGRATABLE_KEYS,
)

# Repo-scope egress overrides in state.sqlite are reported where a database is
# at hand, not here: see `egress_scope.legacy_egress_hits` (the CLI's config
# load and `jb doctor` call it). A raw-layer check cannot see the database;
# `RetiredConfigError.prefix` lets the CLI add them to the same report.


class RetiredConfigError(ConfigError):
    """Config holds retired keys; `hits` lists every one found.

    `prefix` is the repo's container prefix when the load knew it, so the CLI
    can add the repo's state-database hits to this one report.
    """

    def __init__(self, hits: Sequence[RetiredHit], *, prefix: str | None = None) -> None:
        self.hits = tuple(hits)
        self.prefix = prefix
        listed = "\n".join(f"  {hit.line()}" for hit in self.hits)
        has_keys = any(not hit.record for hit in self.hits)
        has_records = any(hit.record for hit in self.hits)
        if has_keys and has_records:
            head = (
                "Config uses keys JailBee 2.0 no longer reads, and the state database "
                "holds settings to move."
            )
        elif has_records:
            head = "The state database holds settings JailBee 2.1 drops."
        else:
            head = "Config uses keys JailBee 2.0 no longer reads."
        super().__init__(f"{head} Fix each of them:\n{listed}\nSee {UPGRADE_URL}")


def retired_hits(raw: Mapping[str, object], *, layer: Layer, file: str) -> list[RetiredHit]:
    """Every retired key in one raw layer read from `file`."""
    found = [entry for entry in RETIRED_KEYS if layer in entry.layers and entry.present_in(raw)]
    for check in RAW_CHECKS:
        found.extend(check(raw, layer))
    return [RetiredHit(file, entry.key, entry.fix, entry.migratable) for entry in found]


def repo_hits(repo_root: Path) -> list[RetiredHit]:
    """Every retired on-disk layout under `repo_root`."""
    return [hit for check in REPO_CHECKS for hit in check(repo_root)]


def raise_retired(hits: Sequence[RetiredHit], *, prefix: str | None = None) -> None:
    """Raise one `RetiredConfigError` listing `hits`; nothing when empty."""
    if hits:
        raise RetiredConfigError(hits, prefix=prefix)


def check_layers(
    layers: Iterable[tuple[Layer, str, Mapping[str, object]]],
    repo_root: Path | None = None,
    *,
    prefix: str | None = None,
) -> None:
    """Scan `(layer, file, raw)` layers and the repo root; raise once for all hits.

    `prefix`, the repo's container prefix when known, is carried on the error.
    """
    hits = repo_hits(repo_root) if repo_root is not None else []
    for layer, file, raw in layers:
        hits.extend(retired_hits(raw, layer=layer, file=file))
    raise_retired(hits, prefix=prefix)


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
