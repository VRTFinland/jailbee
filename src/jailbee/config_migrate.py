"""Plan and apply migrations from deprecated config spellings and storage.

Planning is pure and operates on in-memory YAML. Applying validates each
resulting file independently before writing any file; migrations are
idempotent, so a crash between file writes is safe to retry.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import yaml

from jailbee.config.common import (
    _HOST_LEVEL_KEYS,
    _parse_yaml_text,
    normalize_credentials_key,
    normalize_remote_ssh_gui,
    normalize_remote_ssh_keys,
)
from jailbee.config.legacy_pr import LEGACY_PR_KEYS
from jailbee.config.local_layer import local_config_dir, local_config_path, validate_local_raw
from jailbee.config.models_host import _PREFIX_RE
from jailbee.config_writer import (
    DELETE,
    YamlChange,
    credential_key_migration,
    patch_yaml,
    remote_ssh_gui_migration,
    remote_ssh_key_migration,
)

if TYPE_CHECKING:
    from pathlib import Path

    from sqlmodel import Session

MIGRATION_IDS: tuple[str, ...] = (
    "chrome-block",
    "legacy-pr-keys",
    "claude-credentials-key",
    "remote-ssh-console",
    "remote-ssh-gui",
    "credentials-repos",
    "github-api-tokens",
    "egress-db-rows",
)

_MASK = "********"


def _valid_prefix(prefix: object) -> bool:
    """Whether a legacy key can safely identify a local config file."""
    return isinstance(prefix, str) and _PREFIX_RE.fullmatch(prefix) is not None


@dataclass(frozen=True)
class MigrationInputs:
    """File texts by path, plus the legacy database rows."""

    global_path: Path
    texts: dict[Path, str]
    egress_rows: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Step:
    """One migration's changes to one file."""

    migration_id: str
    summary: str
    path: Path
    changes: tuple[YamlChange, ...]


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    conflicts: tuple[str, ...]
    new_texts: dict[Path, str]
    rows_to_delete: tuple[tuple[str, str], ...]

    @property
    def pending(self) -> bool:
        return bool(self.steps or self.rows_to_delete)


class _State:
    def __init__(self, inputs: MigrationInputs) -> None:
        self.inputs = inputs
        self.texts = dict(inputs.texts)
        self.steps: list[Step] = []
        self.conflicts: list[str] = []
        self.rows: list[tuple[str, str]] = []

    def raw(self, path: Path) -> dict[str, object]:
        return _parse_yaml_text(self.texts.get(path, ""), str(path))

    def change(
        self, migration_id: str, summary: str, path: Path, changes: list[YamlChange]
    ) -> None:
        if changes:
            self.texts[path] = patch_yaml(self.texts.get(path, ""), changes)
            self.steps.append(Step(migration_id, summary, path, tuple(changes)))


def _chrome_block(state: _State) -> None:
    from jailbee.config.loader import resolve_browsers_raw

    paths = [
        state.inputs.global_path,
        *sorted(p for p in state.texts if p != state.inputs.global_path),
    ]
    for path in paths:
        raw = state.raw(path)
        if isinstance(raw.get("chrome"), dict):
            browsers = resolve_browsers_raw(raw)["browsers"]
            state.change(
                "chrome-block",
                "`chrome:` → `browsers.chrome`",
                path,
                [YamlChange(("browsers",), browsers), YamlChange(("chrome",), DELETE)],
            )


def _legacy_pr_keys(state: _State) -> None:
    """`ai_pr_*` / `pr_prompt` on the Claude block → the `pr:` block, in every file.

    A key already present in `pr:` is kept and its old spelling just dropped,
    matching `fold_legacy_pr_keys`. A Claude block this empties is removed: a
    leftover `claude: {}` would still count as the legacy spelling when another
    file carries `agents.claude`.
    """
    paths = [
        state.inputs.global_path,
        *sorted(p for p in state.texts if p != state.inputs.global_path),
    ]
    for path in paths:
        raw = state.raw(path)
        pr = raw.get("pr", {})
        if not isinstance(pr, dict):
            continue
        agents = raw.get("agents")
        blocks: list[tuple[tuple[str, ...], object]] = [
            (("claude",), raw.get("claude")),
            (("agents", "claude"), agents.get("claude") if isinstance(agents, dict) else None),
        ]
        changes: list[YamlChange] = []
        moved: set[str] = set()
        for key_path, block in blocks:
            if not isinstance(block, dict):
                continue
            legacy = [key for key in LEGACY_PR_KEYS if key in block]
            if not legacy:
                continue
            for old in legacy:
                new = LEGACY_PR_KEYS[old]
                if new not in pr and new not in moved:
                    changes.append(YamlChange(("pr", new), block[old]))
                    moved.add(new)
            if len(legacy) == len(block):
                # Take the now-empty `agents:` wrapper with it when Claude was its only entry.
                sole_agent = (
                    key_path[0] == "agents" and isinstance(agents, dict) and len(agents) == 1
                )
                changes.append(YamlChange(key_path[:1] if sole_agent else key_path, DELETE))
            else:
                changes.extend(YamlChange((*key_path, old), DELETE) for old in legacy)
        state.change(
            "legacy-pr-keys",
            "`ai_pr_*` / `pr_prompt` → `pr:`",
            path,
            changes,
        )


def _claude_credentials_key(state: _State) -> None:
    path = state.inputs.global_path
    state.change(
        "claude-credentials-key",
        "`claude_credentials:` → `credentials:`",
        path,
        credential_key_migration(state.raw(path), []),
    )


def _remote_ssh_console(state: _State) -> None:
    path = state.inputs.global_path
    state.change(
        "remote-ssh-console",
        "`remote.ssh.shell` → `remote.ssh.console`",
        path,
        remote_ssh_key_migration(state.raw(path), []),
    )


def _remote_ssh_gui(state: _State) -> None:
    path = state.inputs.global_path
    state.change(
        "remote-ssh-gui",
        "`remote.ssh.gui` → `remote.ssh.rdp` + `remote.ssh.waypipe`",
        path,
        remote_ssh_gui_migration(state.raw(path), []),
    )


# `github-api-tokens` and `credentials-repos` (this function) and `egress-db-rows`
# below stay until CONFIG_MIGRATE_REMOVAL_VERSION (jailbee.constants).
def _per_repo_map(
    state: _State,
    *,
    migration_id: str,
    map_path: tuple[str, str],
    local_key: tuple[str, str],
) -> None:
    gpath = state.inputs.global_path
    block = state.raw(gpath).get(map_path[0])
    entries = block.get(map_path[1]) if isinstance(block, dict) else None
    if not isinstance(entries, dict) or not entries:
        return
    dotted_map = ".".join(map_path)
    dotted_local = ".".join(local_key)
    deletes: list[YamlChange] = []
    for prefix, value in sorted(entries.items()):
        if not _valid_prefix(prefix):
            state.conflicts.append(
                f"{dotted_map}.{prefix!r} is not a valid repo prefix; "
                "left in place to avoid writing outside the local config directory."
            )
            continue
        lpath = local_config_path(prefix)
        lblock = state.raw(lpath).get(local_key[0])
        present = isinstance(lblock, dict) and local_key[1] in lblock
        existing = lblock.get(local_key[1]) if isinstance(lblock, dict) else None
        if present and existing != value:
            state.conflicts.append(
                f"{dotted_map}.{prefix} in {gpath} differs from {dotted_local} in {lpath}; "
                "left in place — remove one of them by hand."
            )
            continue
        if not present:
            state.change(
                migration_id,
                f"{dotted_map}.{prefix} → {dotted_local}",
                lpath,
                [YamlChange(local_key, value)],
            )
        deletes.append(YamlChange((*map_path, prefix), DELETE))
    if len(deletes) == len(entries):
        deletes = [YamlChange(map_path, DELETE)]
    state.change(migration_id, f"drop migrated {dotted_map} entries", gpath, deletes)


def _egress_db_rows(state: _State) -> None:
    for prefix, entries in sorted(state.inputs.egress_rows.items()):
        if not _valid_prefix(prefix):
            state.conflicts.append(
                f"legacy egress rows for {prefix!r} have an invalid repo prefix; "
                "left in the database."
            )
            continue
        path = local_config_path(prefix)
        raw = state.raw(path)
        current = raw.get("egress_allow")
        if "egress_allow" in raw and (
            not isinstance(current, list) or not all(isinstance(entry, str) for entry in current)
        ):
            state.conflicts.append(
                f"{path} has a malformed egress_allow value; legacy rows left in the database."
            )
            continue
        if current == []:
            state.conflicts.append(
                f"{path} has an explicit egress_allow: [] reset; legacy rows "
                "left in the database to avoid re-enabling inherited grants. "
                "Remove the reset explicitly before migrating these rows."
            )
            continue
        current_list = current if isinstance(current, list) else []
        missing = [entry for entry in entries if entry not in current_list]
        if missing:
            state.change(
                "egress-db-rows",
                f"state.sqlite repo overrides → {path.name} egress_allow",
                path,
                [YamlChange(("egress_allow",), [*current_list, *missing])],
            )
        state.rows.extend((prefix, entry) for entry in entries)


def plan_migrations(inputs: MigrationInputs) -> Plan:
    """Run every migration in registry order over in-memory text. Pure."""
    state = _State(inputs)
    _chrome_block(state)
    _legacy_pr_keys(state)
    _claude_credentials_key(state)
    _remote_ssh_console(state)
    _remote_ssh_gui(state)
    _per_repo_map(
        state,
        migration_id="credentials-repos",
        map_path=("credentials", "repos"),
        local_key=("credentials", "group"),
    )
    _per_repo_map(
        state,
        migration_id="github-api-tokens",
        map_path=("github", "api_tokens"),
        local_key=("github", "token"),
    )
    _egress_db_rows(state)
    changed = {step.path for step in state.steps}
    return Plan(
        tuple(state.steps),
        tuple(state.conflicts),
        {path: state.texts[path] for path in changed},
        tuple(state.rows),
    )


def gather_inputs(session: Session) -> MigrationInputs:
    """Read global/local files and legacy egress rows."""
    from jailbee.egress_scope import legacy_rows_by_prefix
    from jailbee.global_config import default_global_config_path

    global_path = default_global_config_path()
    texts: dict[Path, str] = {}
    if global_path.exists():
        texts[global_path] = global_path.read_text(encoding="utf-8")
    root = local_config_dir()
    if root.is_dir():
        texts.update(
            {path: path.read_text(encoding="utf-8") for path in sorted(root.glob("*.yaml"))}
        )
    return MigrationInputs(global_path, texts, legacy_rows_by_prefix(session))


def _secrets(inputs: MigrationInputs, plan: Plan) -> list[str]:
    secrets: set[str] = set()
    for text in [*inputs.texts.values(), *plan.new_texts.values()]:
        raw = yaml.safe_load(text) or {}
        github = raw.get("github") if isinstance(raw, dict) else None
        if not isinstance(github, dict):
            continue
        token = github.get("token")
        if isinstance(token, str) and token:
            secrets.add(token)
        tokens = github.get("api_tokens")
        if isinstance(tokens, dict):
            secrets.update(value for value in tokens.values() if isinstance(value, str) and value)
    return sorted(secrets, key=len, reverse=True)


def render_diff(inputs: MigrationInputs, plan: Plan) -> str:
    """Render unified diffs, masking every token found before or after."""
    output: list[str] = []
    for path, new_text in sorted(plan.new_texts.items()):
        output.extend(
            difflib.unified_diff(
                inputs.texts.get(path, "").splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"{path} (now)",
                tofile=f"{path} (after migrate)",
            )
        )
    text = "".join(output)
    for secret in _secrets(inputs, plan):
        text = text.replace(secret, _MASK)
    return text


def _without_unmigrated_maps(raw: dict[str, object]) -> dict[str, object]:
    """`raw` minus the per-repo maps a conflict left in place.

    The loader refuses them (retired in 2.0), but a plan that skipped one on a
    conflict must still validate, so the rest of it can be written.
    """
    out = dict(raw)
    for block, key in (("github", "api_tokens"), ("credentials", "repos")):
        value = out.get(block)
        if isinstance(value, dict) and key in value:
            out[block] = {k: v for k, v in value.items() if k != key}
    return out


def _validate(inputs: MigrationInputs, plan: Plan) -> None:
    """Validate each resulting file against its own layer before any writes."""
    from pydantic import ValidationError

    from jailbee.config import Config, ConfigError
    from jailbee.config.loader import resolve_agents_raw, resolve_browsers_raw
    from jailbee.global_config import validate_global_raw

    for path, text in plan.new_texts.items():
        raw = _parse_yaml_text(text, str(path))
        if path == inputs.global_path:
            raw = _without_unmigrated_maps(raw)
            raw, _ = normalize_credentials_key(raw, str(path))
            raw, _ = normalize_remote_ssh_keys(raw, str(path))
            raw, _ = normalize_remote_ssh_gui(raw, str(path))
            validate_global_raw(raw, path, emit_hint=False)
            overlay = {key: value for key, value in raw.items() if key not in _HOST_LEVEL_KEYS}
            try:
                Config.model_validate(resolve_browsers_raw(resolve_agents_raw(overlay)))
            except (ValidationError, ConfigError) as error:
                raise ConfigError(f"Config validation failed in {path}:\n{error}") from error
        else:
            validate_local_raw(raw, str(path))


def validate_plan(inputs: MigrationInputs, plan: Plan) -> None:
    """Preflight all resulting files without writing any migration output."""
    _validate(inputs, plan)


def apply_plan(inputs: MigrationInputs, plan: Plan, session: Session) -> list[Path]:
    """Validate all results, then atomically write files and delete DB rows.

    File writes are path-sorted. If interrupted midway, already-completed
    migrations have been removed from their source and the next plan safely
    resumes the remainder; database rows are deleted only after all writes.
    """
    from jailbee.config_writer import write_with_backup
    from jailbee.egress_scope import delete_legacy_rows

    _validate(inputs, plan)
    local_config_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    local_config_dir().chmod(0o700)
    backups: list[Path] = []
    for path, new_text in sorted(plan.new_texts.items()):
        is_local = path != inputs.global_path
        backup = write_with_backup(
            path,
            inputs.texts.get(path, ""),
            new_text,
            mode=0o600 if is_local else None,
        )
        if backup is not None:
            backups.append(backup)
    if plan.rows_to_delete:
        delete_legacy_rows(session, plan.rows_to_delete)
    return backups
