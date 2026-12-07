"""Which egress entries apply to a repo, and to one container.

Three sources feed a container's allowlist, and this module is the only
place that knows all three:

1. Config layers (global, repo and host-local) plus feature auto-additions.
2. Unmigrated repo-scope rows in ``state.sqlite`` until 2.0.0.
3. Container-scope overrides in the container's ``user.jailbee.egress_extra``
   label — host-local *and* container-local.

Container overrides live in a label rather than the DB so they die with the
container: no orphan rows, no chance that a recreated same-named container
silently inherits the old container's grants, and they survive a wiped
``state.sqlite``.

Sources 2 and 3 are **additive only**. Neither can revoke what ``config.yaml``
grants — see the design spec for why subtractive semantics were rejected.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sqlmodel import select

from jailbee.db.models import EgressOverride

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlmodel import Session

    from jailbee.config import Config
    from jailbee.config.retired import RetiredHit
    from jailbee.egress import EgressEntry
    from jailbee.incus import Incus

EGRESS_UNTIL = "user.jailbee.egress_until"
EGRESS_EXTRA_KEY = "user.jailbee.egress_extra"
"""Container label holding a JSON array of raw egress entries."""

ACL_NAME_MAX = 63
"""Maximum length of an Incus network ACL name.

An assumption, not a verified fact: this environment has no running Incus
daemon, so the plan's host-verification checklist (create a 63-char and a
64-char ACL name against a real daemon) has NOT been run. Treat this value as
pending maintainer verification — if it turns out wrong, update it and
re-run the ACL-naming tests in `tests/test_egress_scope.py`.
`derive_container_name` imposes no length cap of its own, so a long branch
name can leave no room for the suffix.
"""

_ACL_SUFFIX = "-extra"
_BRIDGE_EXTRAS_SUFFIX = "-container-extras"
_DIGEST_LEN = 8


# ---- repo scope (host-local config file) --------------------------------


def local_entries(prefix: str) -> list[str]:
    """The host-local file's own egress_allow list, in file order."""
    from jailbee.config.local_layer import read_local_raw

    value = read_local_raw(prefix).get("egress_allow") or []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def add_local_entry(prefix: str, entry: str) -> bool:
    """Append an entry to the local file; return False when already present."""
    from jailbee.config.local_layer import read_local_raw
    from jailbee.config_writer import YamlChange, patch_local_file

    raw = read_local_raw(prefix)
    if raw.get("egress_allow") == []:
        raise ValueError(
            "Cannot add a repo egress override while the local file has "
            "`egress_allow: []`, which resets inherited grants; remove "
            "`egress_allow: []` explicitly before adding an entry."
        )
    current = local_entries(prefix)
    if entry in current:
        return False
    patch_local_file(prefix, [YamlChange(("egress_allow",), [*current, entry])])
    return True


def remove_local_entry(prefix: str, entry: str) -> bool:
    """Remove an entry from the local file; return False when absent."""
    from jailbee.config_writer import DELETE, YamlChange, patch_local_file

    current = local_entries(prefix)
    if entry not in current:
        return False
    remaining = [e for e in current if e != entry]
    patch_local_file(
        prefix,
        [YamlChange(("egress_allow",), remaining if remaining else DELETE)],
    )
    return True


# ---- repo scope, legacy (state.sqlite) -----------------------------------
# Still applied until migrated: `effective_repo_entries` appends these rows, so
# every ACL path (the refresh timer included, which runs no CLI load) keeps
# their hosts. The CLI's config load refuses to run for a repo that still has
# some and `jb doctor` names them (`legacy_egress_hits`), so the user moves them
# with `jailbee config migrate` (`egress-db-rows`). Removed with the table in
# CONFIG_MIGRATE_REMOVAL_VERSION (constants.py).


def legacy_repo_extras(session: Session, prefix: str) -> list[str]:
    """Unmigrated repo-scope rows for one repo, sorted."""
    rows = session.exec(
        select(EgressOverride).where(EgressOverride.container_prefix == prefix)
    ).all()
    return sorted(row.entry for row in rows)


def remove_legacy_repo_extra(session: Session, prefix: str, entry: str) -> bool:
    """Remove one override. Returns False when it was not there."""
    row = session.get(EgressOverride, (prefix, entry))
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def legacy_egress_hits(session: Session, prefix: str) -> list[RetiredHit]:
    """The retired-config hit for one repo's state.sqlite rows; empty when it has none.

    Reported where a database session is at hand — the CLI's `_load_or_exit`
    and `jb doctor` — rather than in `load_config`, which reads no database
    (the dashboards load every repo's config on each refresh tick, and a
    container-side load has no state database at all).
    """
    from jailbee.config.retired import RetiredHit
    from jailbee.constants import CONFIG_MIGRATE_REMOVAL_VERSION

    entries = sorted(
        row.entry
        for row in session.exec(
            select(EgressOverride).where(EgressOverride.container_prefix == prefix)
        ).all()
    )
    if not entries:
        return []
    return [
        RetiredHit(
            "state.sqlite",
            f"egress overrides for {prefix}: {', '.join(entries)}",
            "still applied until migrated; move them to `egress_allow` before "
            f"{CONFIG_MIGRATE_REMOVAL_VERSION}, which drops these rows",
            migratable=True,
            record=True,
        )
    ]


def legacy_rows_by_prefix(session: Session) -> dict[str, list[str]]:
    """Every legacy row, grouped by repo."""
    out: dict[str, list[str]] = {}
    for row in session.exec(select(EgressOverride)).all():
        out.setdefault(row.container_prefix, []).append(row.entry)
    return {prefix: sorted(entries) for prefix, entries in sorted(out.items())}


def delete_legacy_rows(session: Session, pairs: Iterable[tuple[str, str]]) -> None:
    """Delete migrated rows; already-absent pairs are ignored."""
    for prefix, entry in pairs:
        row = session.get(EgressOverride, (prefix, entry))
        if row is not None:
            session.delete(row)
    session.commit()


# ---- container scope (Incus label) --------------------------------------


def container_extras(incus: Incus, name: str) -> list[str]:
    """Override entries for one container, sorted.

    A label that is absent, unparseable, or not a list of strings yields an
    empty list. Garbage warns rather than raising: a container's egress must
    not fail closed silently, and must not fail open on garbage either.
    """
    entries, problem = parse_extras(incus.config_get(name, EGRESS_EXTRA_KEY))
    if problem is not None:
        _warn_bad_label(name, problem)
    return entries


def parse_extras(raw: object) -> tuple[list[str], str | None]:
    """The label's entries, sorted, and what is wrong with it (None: nothing).

    Absent or empty is no entries and no problem. Quiet, so a reader that
    must not warn (the dashboard, every refresh) can call it directly.
    """
    if not raw or not isinstance(raw, str):
        return [], None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return [], "not valid JSON"
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        return [], "not a JSON array of strings"
    return sorted(set(parsed)), None


def set_container_extras(incus: Incus, name: str, entries: list[str]) -> None:
    """Replace the container's override list. An empty list unsets the label."""
    cleaned = sorted(set(entries))
    if not cleaned:
        incus.config_unset(name, EGRESS_EXTRA_KEY)
        return
    incus.config_set(name, EGRESS_EXTRA_KEY, json.dumps(cleaned))


def _warn_bad_label(name: str, reason: str) -> None:
    from jailbee.tui import warn

    warn(
        f"Ignoring {EGRESS_EXTRA_KEY} on '{name}' — {reason}. "
        f"Re-add the hosts with `jailbee net egress add`."
    )


class ContainerEntryError(ValueError):
    """A container override cannot be applied; exit_code preserves CLI policy."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def _egress_container_mode(cfg: Config, incus: Incus, name: str) -> str:
    from jailbee.lifecycle import current_network_mode

    return current_network_mode(cfg, incus, name) or "strict"


def _repin_hosts_quietly(cfg: Config, incus: Incus, name: str) -> None:
    from jailbee.hosts import apply_hosts
    from jailbee.incus import IncusError
    from jailbee.net_switch import mirror_endpoint_or_none

    try:
        apply_hosts(cfg, incus, name, mirror_endpoint=mirror_endpoint_or_none(cfg, incus))
    except IncusError:
        # Stopped containers are pinned by their next start.
        pass


def _prune_stale_acl(incus: Incus, name: str) -> None:
    """Remove revoked rows even if DNS prevents the normal ACL rebuild."""
    from jailbee.network import entries_from_acl_yaml, extra_acl_yaml

    acl = extra_acl_name(name)
    if not incus.network_acl_exists(acl):
        return
    body = incus.network_acl_show(acl)
    if not isinstance(body, str):
        return
    allowed = set(container_extras(incus, name))
    current = entries_from_acl_yaml(body)
    kept = [entry for entry in current if entry.description in allowed]
    if len(kept) != len(current):
        incus.network_acl_set_yaml(acl, extra_acl_yaml(acl, kept))


def _sync_container_entry(cfg: Config, incus: Incus, name: str) -> bool:
    from jailbee import egress_proxy
    from jailbee.network_generation import generation_of

    raw = next((item for item in incus.list_containers() if item.get("name") == name), {})
    mode = _egress_container_mode(cfg, incus, name)
    if generation_of(cfg, raw) == "work":
        from jailbee.work_acl import apply_work_container_acl, reconcile_work_acl
        from jailbee.work_network import work_network_lock

        with work_network_lock():
            _prune_stale_acl(incus, name)
            apply_work_container_acl(cfg, incus, name)
            reconcile_work_acl(cfg, incus)
    else:
        _prune_stale_acl(incus, name)
        apply_container_acl(cfg, incus, name, mode=mode)
    _repin_hosts_quietly(cfg, incus, name)
    return egress_proxy.sync_container(cfg, incus, name, mode)


def egress_deadlines(incus: Incus, name: str) -> dict[str, str]:
    raw = incus.config_get(name, EGRESS_UNTIL)
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {k: v for k, v in parsed.items() if isinstance(k, str) and isinstance(v, str)}


def set_egress_deadlines(incus: Incus, name: str, values: dict[str, str]) -> None:
    if values:
        incus.config_set(name, EGRESS_UNTIL, json.dumps(values, sort_keys=True))
    else:
        incus.config_unset(name, EGRESS_UNTIL)


def egress_arguments(
    arguments: list[str], cfg: Config, incus: Incus, container_option: str | None, *, repo: bool
) -> tuple[list[str], str | None]:
    """Separate known container names from entries, including legacy repo invocations."""
    from jailbee.incus import IncusError
    from jailbee.lifecycle import find_by_alias, short_name

    if not arguments or (repo and len(arguments) < 2):
        return arguments, container_option
    try:
        instances = incus.list_containers(fast=True)
    except (IncusError, FileNotFoundError):
        if repo:
            return arguments, container_option
        raise
    names = {str(row["name"]) for row in instances}
    matches = [
        arg
        for arg in arguments
        if arg in names
        or any(short_name(cfg, name) == arg for name in names)
        or find_by_alias(cfg, instances, arg) is not None
    ]
    if len(matches) > 1:
        raise ValueError(f"multiple container names: {', '.join(matches)}")
    if matches and container_option is not None and not repo:
        raise ValueError("pass NAME or --container, not both")
    return [arg for arg in arguments if arg not in matches], matches[
        0
    ] if matches else container_option


def add_container_entry(
    cfg: Config,
    incus: Incus,
    name: str,
    entry: str,
    *,
    until: datetime | None = None,
    resolved: bool = False,
) -> bool:
    """Store and materialise an override; return whether proxy env changed."""
    from jailbee import egress_proxy
    from jailbee.egress import is_wildcard_entry, validate_allow_entry
    from jailbee.network_generation import generation_of

    validate_allow_entry(entry)
    extras = container_extras(incus, name)
    if entry in cfg.effective_egress_allow():
        return False
    if entry in extras:
        deadlines = egress_deadlines(incus, name)
        if until is not None:
            deadlines[entry] = until.isoformat()
        else:
            deadlines.pop(entry, None)
        set_egress_deadlines(incus, name, deadlines)
        return _sync_container_entry(cfg, incus, name)
    wildcard = is_wildcard_entry(entry)
    raw = next((item for item in incus.list_containers() if item.get("name") == name), {})
    if wildcard and generation_of(cfg, raw) != "work":
        raise ContainerEntryError(
            "container-scope wildcards need the work network "
            "(run `jailbee net migrate`), or add it with --repo",
            2,
        )
    if not wildcard and not resolved:
        resolve_entries([entry])
    set_container_extras(incus, name, [*extras, entry])
    if until is not None:
        deadlines = egress_deadlines(incus, name)
        deadlines[entry] = until.isoformat()
        set_egress_deadlines(incus, name, deadlines)
    proxy_ok = not wildcard or egress_proxy.proxy_up_or_warn(
        incus, storage_pool=cfg.service_storage_pool()
    )
    changed = _sync_container_entry(cfg, incus, name)
    if not proxy_ok:
        raise ContainerEntryError(
            f"Stored '{entry}' on '{name}', but it is not reachable until the "
            "egress proxy runs: run `jailbee apply`."
        )
    return changed


def add_container_entries(
    cfg: Config, incus: Incus, name: str, entries: list[str], *, until: datetime | None
) -> bool:
    """Store a validated batch before materialising its combined ACL."""
    from jailbee import egress_proxy
    from jailbee.egress import is_wildcard_entry

    extras = container_extras(incus, name)
    deadlines = egress_deadlines(incus, name)
    new_wildcards = [entry for entry in entries if entry not in extras and is_wildcard_entry(entry)]
    for entry in entries:
        if entry not in extras:
            extras.append(entry)
        if until is None:
            deadlines.pop(entry, None)
        else:
            deadlines[entry] = until.isoformat()
    set_container_extras(incus, name, extras)
    set_egress_deadlines(incus, name, deadlines)
    proxy_ok = not new_wildcards or egress_proxy.proxy_up_or_warn(
        incus, storage_pool=cfg.service_storage_pool()
    )
    changed = _sync_container_entry(cfg, incus, name)
    if not proxy_ok:
        raise ContainerEntryError(
            f"Stored '{new_wildcards[0]}' on '{name}', but it is not reachable until the "
            "egress proxy runs: run `jailbee apply`."
        )
    return changed


def remove_container_entry(cfg: Config, incus: Incus, name: str, entry: str) -> bool:
    """Remove a container override and materialise the remaining rights."""
    extras = container_extras(incus, name)
    deadlines = egress_deadlines(incus, name)
    changed = False
    if entry in extras:
        set_container_extras(incus, name, [e for e in extras if e != entry])
        try:
            changed = _sync_container_entry(cfg, incus, name)
        except Exception:
            # Keep both the source and its deadline so the timer can retry.
            set_container_extras(incus, name, extras)
            raise
    if entry in deadlines:
        deadlines.pop(entry)
        set_egress_deadlines(incus, name, deadlines)
    return changed


# ---- naming --------------------------------------------------------------


def _capped_acl_name(base: str, suffix: str) -> str:
    """``<base><suffix>`` when it fits in `ACL_NAME_MAX`, else truncated.

    On overflow the base is cut short and a digest of the *full* base is
    spliced in, so two long bases sharing a head do not collide on one ACL.
    """
    name = f"{base}{suffix}"
    if len(name) <= ACL_NAME_MAX:
        return name
    head_len = ACL_NAME_MAX - len(suffix) - _DIGEST_LEN - 1
    digest = hashlib.sha256(base.encode()).hexdigest()[:_DIGEST_LEN]
    return f"{base[:head_len]}-{digest}{suffix}"


def extra_acl_name(container: str) -> str:
    """ACL name for one container's extra allowlist — ``<container>-extra``."""
    return _capped_acl_name(container, _ACL_SUFFIX)


def bridge_extras_acl_name(prefix: str) -> str:
    """ACL name for the repo's bridge-level union — ``<prefix>-container-extras``.

    Deliberately does not end in ``-extra``: `apply._sweep_orphan_extra_acls`
    reclaims every ``<prefix>-<something>-extra`` ACL with no live container
    behind it, and this one has no container of its own.
    """
    return _capped_acl_name(prefix, _BRIDGE_EXTRAS_SUFFIX)


# ---- composition, classification, and rendering ---------------------------


CONFIG_SOURCE = "config"
LOCAL_SOURCE = "local"
LEGACY_SOURCE = "db (legacy)"
CONTAINER_SOURCE = "container"


@dataclass(frozen=True)
class EntryRow:
    """One applicable entry and where it came from.

    ``redundant`` marks an override also granted by another config source.
    """

    entry: str
    source: str
    redundant: bool = False


def effective_repo_entries(cfg: Config, session: Session) -> list[str]:
    """Every raw entry that applies to this repo's shared ACL.

    Config (all three layers, host-local included) plus feature auto-additions,
    then unmigrated state.sqlite rows, which stay applied until
    CONFIG_MIGRATE_REMOVAL_VERSION (see `legacy_egress_hits`). Order is
    preserved and duplicates are dropped.
    """
    return list(
        dict.fromkeys(
            [*cfg.effective_egress_allow(), *legacy_repo_extras(session, cfg.container_prefix)]
        )
    )


def repo_file_egress_allow(config_path: Path) -> list[str]:
    """The repo config file's own ``egress_allow``, read raw from that file.

    Deliberately NOT ``cfg.egress_allow``: `deep_merge` appends lists and
    ``egress_allow`` is not in ``config._HOST_LEVEL_KEYS``, so the loaded
    value already carries the *global* config's entries. Writing those into
    a committed repo config would push one machine's host-level policy to
    the whole team.
    """
    import yaml

    if not config_path.is_file():
        return []
    raw = yaml.safe_load(config_path.read_text()) or {}
    if not isinstance(raw, dict):
        return []
    value = raw.get("egress_allow") or []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def classify_sources(
    cfg: Config,
    session: Session,
    incus: Incus,
    container: str | None = None,
) -> list[EntryRow]:
    """Every applicable entry with its source, config rows first.

    Backs both ``jb net egress ls`` and ``jb net egress export``, so the two
    can never disagree about what counts as an override — an ``export`` that
    emitted a row ``ls`` calls config-sourced would put a duplicate into the
    user's config.
    """
    effective = cfg.effective_egress_allow()
    local = local_entries(cfg.container_prefix)
    legacy = legacy_repo_extras(session, cfg.container_prefix)
    remaining = Counter(effective)
    remaining.subtract(Counter(local))
    config_entries = [e for e in dict.fromkeys(effective) if remaining[e] > 0]
    config_set = set(config_entries)

    rows = [EntryRow(entry=e, source=CONFIG_SOURCE) for e in config_entries]
    rows += [EntryRow(entry=e, source=LOCAL_SOURCE, redundant=e in config_set) for e in local]
    rows += [
        EntryRow(entry=e, source=LEGACY_SOURCE, redundant=e in config_set or e in local)
        for e in legacy
    ]
    if container is not None:
        repo_set = config_set | set(local) | set(legacy)
        rows += [
            EntryRow(entry=e, source=CONTAINER_SOURCE, redundant=e in repo_set)
            for e in container_extras(incus, container)
        ]
    return rows


def render_config_block(
    file_entries: list[str],
    overrides: list[str],
    *,
    prefix: str,
) -> str:
    """The complete replacement for the repo config's ``egress_allow:`` key.

    A whole-key replacement, not a fragment. Emitting only the override rows
    under an ``egress_allow:`` key would produce a duplicate mapping key when
    pasted into a config that already has one — ``yaml.safe_load`` silently
    keeps the last, so the user's existing entries would vanish with no
    error. Emitting bare list items instead is not valid YAML on its own and
    cannot be appended to the ``egress_allow: []`` that `jb config init`
    writes.

    ``file_entries`` must come from `repo_file_egress_allow`, never from
    ``cfg.effective_egress_allow()`` — the latter folds in the claude /
    github / jetbrains feature hosts, which track jailbee releases and go
    stale the moment they are frozen into a config file.
    """
    import yaml

    merged: dict[str, None] = {}
    for entry in [*file_entries, *overrides]:
        merged.setdefault(entry, None)

    if not overrides:
        return f"# jailbee: no host-local egress overrides to promote for repo '{prefix}'.\n"

    promoted = [e for e in overrides if e not in set(file_entries)]
    header = (
        f"# jailbee: replaces the `egress_allow:` key in your repo config\n"
        f"# ({len(file_entries)} existing + {len(promoted)} host-local "
        f"override(s) for repo '{prefix}').\n"
        f"# Replace the whole key, run `jailbee apply`, then drop the now-\n"
        f"# redundant overrides with `jailbee net egress rm`.\n"
    )
    body = yaml.safe_dump({"egress_allow": list(merged)}, sort_keys=False)
    return header + body


# ---- materialisation onto the container NIC ------------------------------


def resolve_entries(entries: list[str]) -> list[EgressEntry]:
    """Resolve raw entries to `EgressEntry`. Factored out for test seams.

    Public (no leading underscore): `cli.py` calls this for a fail-fast
    check before touching the container — an unresolvable host in a brand
    new `jailbee net egress add` is almost always the user's typo, and they
    can fix it on the spot — so it is part of this module's contract, not a
    private helper. Raises on the first bad host, unlike
    `_resolve_entries_tolerant` below, which `apply_container_acl` uses:
    materialising an *existing* label must not abort over one host that
    went briefly unresolvable.
    """
    from jailbee.egress import build_egress_entries

    return build_egress_entries(entries)


def _resolve_entries_tolerant(name: str, entries: list[str]) -> list[EgressEntry]:
    """Resolve raw entries to `EgressEntry`, tolerating a per-host DNS failure.

    Unlike `resolve_entries` above, a container's own extra ACL must not
    fail closed — or abort the caller — because ONE host is momentarily
    unresolvable (VPN down, a corp DNS blip). A hostname that fails to
    resolve is dropped and named in a `warn`, never silently: `entries` is
    built from whatever DID resolve. Mirrors
    `egress_pool._refresh_container_extras`, which resolves this same field
    tolerantly on the refresh timer — this closes the gap where
    `apply_container_acl` used to be the one place that instead aborted the
    whole container (and, via `jailbee apply`'s per-container loop, every
    later container in the repo) on the first failing host.
    """
    from jailbee.egress import (
        EgressEntry,
        acl_raw_entries,
        parse_egress_entry,
        resolve_with_status,
    )
    from jailbee.tui import warn

    entries = acl_raw_entries(entries)
    specs = [parse_egress_entry(raw) for raw in entries]
    hostnames = sorted({s.target for s in specs if not s.is_literal})
    resolved, failed = resolve_with_status(hostnames)

    if failed:
        warn(
            f"'{name}': could not resolve for its egress override(s), "
            f"skipping — will retry next refresh: "
            f"{', '.join(f'{n} ({e})' for n, e in sorted(failed.items()))}"
        )

    out: list[EgressEntry] = []
    for raw, spec in zip(entries, specs, strict=True):
        destinations: list[str]
        if spec.is_literal:
            destinations = [spec.target]
        else:
            found = resolved.get(spec.target)
            if not found:
                continue
            destinations = found
        out.append(EgressEntry(destinations=destinations, port=spec.port, description=raw))
    return out


def _local_eth0(incus: Incus, name: str) -> dict[str, str] | None:
    """The container's own ``eth0`` device, or None when it inherits one.

    Reads `devices` (instance-local) from `incus list --format json`, NOT
    `expanded_devices` (profile-merged) — the whole question here is whether
    a local override already shadows the profile.
    """
    for raw in incus.list_containers():
        if raw["name"] == name:
            devices = raw.get("devices") or {}
            device = devices.get("eth0")
            return dict(device) if device else None
    return None


def _desired_eth0(cfg: Config, acl_names: list[str]) -> dict[str, str]:
    """The strict profile's ``eth0``, with the ACL list replaced.

    Derived from `profiles.net_profile_yaml`, a pure function of `cfg`, so
    the local copy cannot drift from what the profile would have given the
    container.
    """
    import yaml

    from jailbee.profiles import net_profile_yaml

    profile = yaml.safe_load(net_profile_yaml(cfg, "strict"))
    device: dict[str, str] = dict(profile["devices"]["eth0"])
    device["security.acls"] = ",".join(acl_names)
    return device


def apply_container_acl(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    mode: str,
    sync_bridge: bool = True,
) -> None:
    """Materialise (or tear down) one container's extra egress ACL.

    Then rebuild the repo's bridge-level union ACL, because the per-container
    ACL alone is not enough to let a packet out — see `sync_bridge_extras`.
    Pass ``sync_bridge=False`` when the caller loops over many containers and
    syncs once at the end (`jailbee apply`); every other caller wants the
    default, since forgetting the sync is exactly the silent failure the
    union exists to prevent.
    """
    _materialise_container_acl(cfg, incus, name, mode=mode)
    if sync_bridge:
        sync_bridge_extras(cfg, incus)


def _materialise_container_acl(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    mode: str,
) -> None:
    """Write one container's extra ACL and its ``eth0`` override.

    Idempotent and derived: the label is the source of truth, and this
    rebuilds the ACL and the ``eth0`` override from it every time.

    ``mode="loose"`` tears the override down. It must: `incus config device
    override` copies the profile's device onto the container, and a local
    ``eth0`` shadows whatever profile is assigned afterwards — leaving it in
    place would pin a "loose" container to `incusbr0` with the strict ACL
    still enforced, while `jailbee ls` reported loose.

    Resolution is tolerant (`_resolve_entries_tolerant`): a host that fails
    to resolve is dropped (with a warning naming it), not fatal to the whole
    call. This matters beyond this function — every caller either aborts a
    wider operation on an exception (`jailbee apply`'s per-container loop,
    `jailbee net strict`/`loose`'s `switch_network`) or retries forever
    without ever clearing the failing state (`loose_revert`'s TTL check), so
    one momentarily-unresolvable extra host must never raise here. If
    NOTHING resolves, the container's existing extra ACL (if any) is left
    completely untouched rather than pushed empty — that would cut off
    access the container already has — but the NIC/device sync below still
    runs against whatever ACL already exists, so `security.acls` stays
    correct for `mode` either way.
    """
    from jailbee.network import extra_acl_yaml, strict_nic_acls
    from jailbee.services_acl import ensure_services_acl

    if mode != "loose":
        ensure_services_acl(incus)

    # Wildcards live in the Squid fragment, not in an ACL: all-wildcard extras
    # mean "no ACL extras", which tears down an ACL left by earlier plain entries.
    from jailbee.egress import acl_raw_entries

    extras = acl_raw_entries(container_extras(incus, name))
    extra_name = extra_acl_name(name)

    if mode != "strict" or not extras:
        incus.config_device_remove(name, "eth0", missing_ok=True)
        drop_container_acl(incus, name)
        _warn_if_local_eth0_survived(incus, name)
        return

    entries = _resolve_entries_tolerant(name, extras)
    acl_already_exists = incus.network_acl_exists(extra_name)
    if entries:
        if not acl_already_exists:
            incus.network_acl_create(extra_name)
        incus.network_acl_set_yaml(extra_name, extra_acl_yaml(extra_name, entries))
    elif not acl_already_exists:
        # Nothing has ever resolved for this container: there is no ACL to
        # reference on the NIC yet, and creating an empty stub just to wire
        # it in buys nothing over leaving `eth0` alone for now. The next
        # refresh that resolves something creates the ACL and wires the NIC
        # in one pass.
        return
    # else: extras exist but nothing resolved THIS time, and a previous,
    # possibly-stale ACL is still in place — left untouched above. Fall
    # through to the NIC/device sync, which only depends on the ACL NAME,
    # not its content.

    desired = _desired_eth0(cfg, strict_nic_acls(cfg, extra_name))
    existing = _local_eth0(incus, name)
    if existing == desired:
        return
    if existing is None:
        incus.config_device_override(name, "eth0", desired)
    else:
        # In-place update: removing and re-adding would detach the NIC of a
        # running container for the duration.
        incus.config_device_set(name, "eth0", desired)


def _warn_if_local_eth0_survived(incus: Incus, name: str) -> None:
    """Warn when the ``eth0`` teardown above did not actually take.

    `config_device_remove(..., missing_ok=True)` swallows every
    `IncusError` — exhausted ETag retries, an unreachable daemon, "instance
    is busy" — not just "no such local device". Matching Incus's error text
    to narrow that swallow can't be verified without a live daemon in this
    environment, so instead: re-read the container's local `eth0` after the
    removal, and if it is still there, say so. A silently-failed teardown
    leaves a container pinned to `incusbr0` with the strict ACL enforced
    while it sits on the loose profile — `jailbee ls` would report loose
    with no hint that the wire says otherwise.
    """
    from jailbee.tui import warn

    if _local_eth0(incus, name) is not None:
        warn(
            f"'{name}' still has a local eth0 device after teardown — its "
            f"reported network mode may not match what is enforced. Try "
            f"`jailbee apply` again, or inspect with "
            f"`incus config device show {name}`."
        )


def drop_container_acl(incus: Incus, name: str) -> None:
    """Delete one container's extra ACL if it exists.

    Call only after the referencing NIC is gone — Incus refuses to delete an
    ACL still applied to an instance. The bridge never references this ACL
    (only the union does), so there is nothing to detach first.
    """
    extra_name = extra_acl_name(name)
    if incus.network_acl_exists(extra_name):
        incus.network_acl_delete(extra_name)


# ---- the bridge-level union ----------------------------------------------


def sync_bridge_extras(cfg: Config, incus: Incus) -> None:
    """Rebuild ``<prefix>-container-extras`` and keep it on `incusbr0`.

    A strict container's egress passes through two independent filters, and
    both must allow the packet:

    * the per-NIC chain in ``table bridge incus``, built from the device's
      ``security.acls`` — where `apply_container_acl` puts the container's
      own ``<container>-extra``;
    * the per-network chain ``acl.incusbr0`` in ``table inet incus``, built
      from ``incus network set incusbr0 security.acls`` — which ends in a
      reject, and which bridge-forwarded packets traverse anyway because
      ``bridge-nf-call-iptables=1`` (the kernel default, required by Docker).

    `init_command.ensure_acl_attached_to_bridge` puts the repo ACL into the
    second chain. Container-scope overrides had nothing there, so every
    ``jailbee net egress add <host> <container>`` reported success, produced
    a correct ACL and a correct nftables rule — and the destination stayed
    unreachable, rejected by the network chain before the NIC chain's allow
    could match.

    This ACL closes that gap with ONE name per repo instead of one per
    container: the network chain does not distinguish containers anyway (the
    repo ACL is already there for all of them), so per-container granularity
    buys nothing at that layer, while a per-container attachment would grow
    `incusbr0`'s ``security.acls`` without bound and turn a host-global
    read-modify-write string into something six commands and a systemd timer
    race over. Per-container isolation is unaffected: it comes from the NIC
    chain, and this ACL is **never** applied to a NIC.

    Content is read back from the per-container ACLs rather than re-resolved,
    so the union is exactly the set of destinations the NIC chains allow. A
    re-resolution could return a different GSLB answer and leave a NIC-allowed
    IP missing from the network chain — the same silent failure again.

    Empty union: the ACL is detached and deleted, so a repo that uses no
    container-scope override leaves no name on the shared bridge.
    """
    from jailbee.egress_pool import _apply_acl_with_nft_quirk
    from jailbee.init_command import attach_acl_to_bridge, detach_acl_from_bridge
    from jailbee.network import BRIDGE_EXTRAS_ACL_DESC, extra_acl_yaml

    union_name = bridge_extras_acl_name(cfg.container_prefix)
    entries = _union_of_container_extras(cfg, incus)

    if not entries:
        # Detach first: Incus refuses to delete an ACL a network references.
        detach_acl_from_bridge(incus, union_name)
        if incus.network_acl_exists(union_name):
            incus.network_acl_delete(union_name)
        return

    if not incus.network_acl_exists(union_name):
        incus.network_acl_create(union_name)
    _apply_acl_with_nft_quirk(
        incus,
        union_name,
        extra_acl_yaml(union_name, entries, description=BRIDGE_EXTRAS_ACL_DESC),
    )
    attach_acl_to_bridge(incus, union_name)


def _union_of_container_extras(cfg: Config, incus: Incus) -> list[EgressEntry]:
    """Every allow rule in this repo's live per-container extra ACLs.

    Read from Incus, not re-resolved — see `sync_bridge_extras`. Scoped to
    this repo by container-name prefix, and to *live* containers, so an
    orphan ACL awaiting `apply._sweep_orphan_extra_acls` contributes nothing.
    Entries sharing a raw description merge into one, so two containers
    allowlisting the same host produce one rule.

    A non-string `network_acl_show` payload is skipped — the same defensive
    guard `hosts._entries_from_live_acl` carries, so a unit test's MagicMock
    never reaches `yaml.safe_load`.
    """
    from jailbee.egress import EgressEntry
    from jailbee.network import entries_from_acl_yaml

    prefix = f"{cfg.container_prefix}-"
    from jailbee.network_generation import generation_of

    names = sorted(
        raw["name"]
        for raw in incus.list_containers()
        if raw["name"].startswith(prefix) and generation_of(cfg, raw) == "legacy"
    )

    merged: dict[str, EgressEntry] = {}
    for container in names:
        acl = extra_acl_name(container)
        if not incus.network_acl_exists(acl):
            continue
        payload = incus.network_acl_show(acl)
        if not isinstance(payload, str):
            continue
        for entry in entries_from_acl_yaml(payload):
            existing = merged.get(entry.description)
            if existing is None:
                merged[entry.description] = entry
                continue
            destinations = list(dict.fromkeys([*existing.destinations, *entry.destinations]))
            merged[entry.description] = EgressEntry(
                destinations=destinations,
                port=existing.port,
                description=entry.description,
            )
    return list(merged.values())
