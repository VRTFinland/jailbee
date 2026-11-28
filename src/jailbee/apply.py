"""`jailbee apply` — re-apply config to profiles, ACL, and live container state.

Orchestrates the steps that take a repo from "config edited" to "every
container reflects the new config", or makes clear which manual step is
needed. Replaces `jailbee init --reapply` and `jailbee net refresh`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import yaml
from sqlmodel import Session

from jailbee.config import Config
from jailbee.db import get_engine
from jailbee.egress_pool import refresh_pool, register_repo
from jailbee.global_config import GlobalConfig
from jailbee.incus import Incus, IncusError
from jailbee.profiles import (
    base_profile_yaml,
    binds_profile_yaml,
    net_profile_yaml,
    profile_names,
)
from jailbee.tui import ConfirmFn, default_confirm

if TYPE_CHECKING:
    from jailbee.config.models_litellm import LiteLLMRepoView
    from jailbee.lifecycle import ContainerInfo
    from jailbee.litellm import ReconcileResult


@dataclass(frozen=True)
class ApplyResult:
    profiles_changed: list[str]
    profiles_unchanged: list[str]
    acl_changed: bool
    hosts_repinned: list[str]
    # Containers whose dockerd this run restarted, after asking. The proxy is
    # pushed to every running container, but the push disturbs nothing — only
    # a restart makes dockerd read it, and only a container whose CA or
    # drop-in really changed needs one. See `apply_docker_proxy`.
    docker_restarted: list[str]
    # Containers whose dockerd needs that restart and did not get one, because
    # the user declined it or passed `--no-restart`. They keep serving the old
    # registry proxy config until restarted; the next apply offers again.
    docker_restart_pending: list[str]
    restarted: list[str]
    restart_failures: list[tuple[str, str]]
    # Containers moved off the removed `<prefix>-net-offline` profile by
    # this run. Empty on every apply after the first one.
    offline_migrated: list[str] = field(default_factory=list)
    memory_defaulted: list[str] = field(default_factory=list)
    memory_low: list[str] = field(default_factory=list)
    # Containers whose port forwards this run added, replaced or removed.
    ports_changed: list[str] = field(default_factory=list)
    # (container, message) for containers whose port-forward reconciliation
    # failed. Reported and skipped rather than aborting the sweep — see
    # `run_apply`'s port-forward loop.
    port_failures: list[tuple[str, str]] = field(default_factory=list)
    # Pools whose root still holds both slots and loose cache content after
    # `preflight_pools` had its chance to ask. No container using one of
    # these can boot, so `run_apply` skips the restart offer entirely.
    unresolved_pools: list[str] = field(default_factory=list)
    # LiteLLM instances this run restarted on new routes, and the ones it
    # left on the old ones because of `--no-restart`.
    litellm_restarted: list[str] = field(default_factory=list)
    litellm_pending: list[str] = field(default_factory=list)
    # The proxy step failed or needs `jailbee litellm up`: a warning was
    # printed, so the CLI must not follow it with "already up to date".
    litellm_problem: bool = False

    @property
    def fully_successful(self) -> bool:
        return not self.restart_failures and not self.port_failures


def _profile_differs(incus: Incus, name: str, new_yaml: str) -> bool:
    """True if the rendered YAML differs semantically from Incus's stored profile.

    Compares ``config`` and ``devices`` keys as parsed dicts. Ignores any
    other keys Incus surfaces in `profile show` (e.g. project, used_by).
    """
    return _yaml_subset_differs(incus.profile_show(name), new_yaml, keys=("config", "devices"))


def _only_attaches_services_acl(existing: str, candidate: str) -> bool:
    """True if `candidate` differs from `existing` only by appending `jailbee-services`.

    That is the one change every strict net profile gets on the upgrade that
    introduces the shared services ACL. While no service container is up the
    ACL has no rules, so the attach changes nothing for a running container
    and a restart to pick it up would be pure disruption.
    """
    from jailbee.network import SERVICES_ACL

    if not isinstance(existing, str):
        return False
    old, new = yaml.safe_load(existing) or {}, yaml.safe_load(candidate) or {}
    if old.get("config") != new.get("config"):
        return False
    old_devices, new_devices = old.get("devices") or {}, new.get("devices") or {}
    if old_devices.keys() != new_devices.keys():
        return False
    attached = False
    for name, old_device in old_devices.items():
        new_device = new_devices[name]
        if old_device == new_device:
            continue
        old_acls = str(old_device.get("security.acls", "")).split(",")
        new_acls = str(new_device.get("security.acls", "")).split(",")
        rest_old = {k: v for k, v in old_device.items() if k != "security.acls"}
        rest_new = {k: v for k, v in new_device.items() if k != "security.acls"}
        if rest_old != rest_new or new_acls != [*[a for a in old_acls if a], SERVICES_ACL]:
            return False
        attached = True
    return attached


# Profile config keys Incus applies to a running container on the spot.
_LIVE_PROFILE_KEYS = frozenset({"limits.cpu.allowance", "limits.memory"})


def _only_changes_live_config(existing: str, candidate: str) -> bool:
    """True if `candidate` differs from `existing` only in `_LIVE_PROFILE_KEYS`.

    Such a change is already in force once the profile is written, so the
    restart offer would restart every running container — and re-run its
    autostart — for nothing.
    """
    if not isinstance(existing, str):
        return False
    old, new = yaml.safe_load(existing) or {}, yaml.safe_load(candidate) or {}
    if (old.get("devices") or {}) != (new.get("devices") or {}):
        return False
    old_config, new_config = old.get("config") or {}, new.get("config") or {}
    changed = {
        k for k in old_config.keys() | new_config.keys() if old_config.get(k) != new_config.get(k)
    }
    return bool(changed) and changed <= _LIVE_PROFILE_KEYS


def _acl_differs(incus: Incus, name: str, new_yaml: str) -> bool:
    """True if the rendered ACL YAML differs from Incus's stored ACL."""
    return _yaml_subset_differs(
        incus.network_acl_show(name),
        new_yaml,
        keys=("egress", "ingress", "config"),
    )


def _yaml_subset_differs(existing: str, candidate: str, *, keys: tuple[str, ...]) -> bool:
    existing_parsed = yaml.safe_load(existing) or {}
    candidate_parsed = yaml.safe_load(candidate) or {}
    for key in keys:
        if existing_parsed.get(key) != candidate_parsed.get(key):
            return True
    return False


# The `offline` network mode was removed. Containers created before that
# still carry `<prefix>-net-offline`; `jailbee apply` moves them to strict and
# deletes the profile. Spelled as a suffix rather than read from
# `ProfileNames` because the attribute no longer exists.
_STALE_NET_OFFLINE_SUFFIX = "-net-offline"


def _drop_offline_net_profile(cfg: Config, incus: Incus) -> list[str]:
    """Move any container off the removed offline net profile, then delete it.

    Returns the migrated container names.

    Deliberately not via ``switch_network``: that helper requires a
    *recognised* net profile to be attached, and `<prefix>-net-offline` is no
    longer in ``net_by_mode`` — it would raise "has no network profile
    attached — cannot switch" on exactly the containers being migrated.

    ``/etc/hosts`` is not re-pinned here either. The migrated containers then
    report ``network == "strict"``, so ``run_apply``'s running-container sweep
    re-pins them a few lines further down.
    """
    from jailbee.incus import IncusError
    from jailbee.tui import info, warn

    names = profile_names(cfg)
    stale = f"{cfg.container_prefix}{_STALE_NET_OFFLINE_SUFFIX}"

    migrated: list[str] = []
    for raw in incus.list_containers():
        # A container mid-destroy can be reported with "profiles": null,
        # which bypasses a `.get(..., [])` default (key present, value None).
        profiles = raw.get("profiles") or []
        if stale not in profiles:
            continue
        info(f"  Migrating {raw['name']} off {stale} → {names.net_strict}...")
        incus.profile_assign(
            raw["name"],
            [names.net_strict if p == stale else p for p in profiles],
        )
        migrated.append(raw["name"])

    if incus.profile_exists(stale):
        try:
            incus.profile_delete(stale)
            info(f"  Deleted stale profile {stale}")
        except IncusError as e:
            warn(f"Could not delete stale profile {stale}: {e}")

    return migrated


def run_apply(
    cfg: Config,
    incus: Incus,
    gcfg: GlobalConfig,
    *,
    assume_yes: bool = False,
    no_restart: bool = False,
    confirm_fn: ConfirmFn | None = None,
) -> ApplyResult:
    """Apply current config to profiles, ACL, and live container state."""
    from jailbee import egress_scope
    from jailbee.lifecycle import reconcile_under_repo_host_mounts, short_name
    from jailbee.network_generation import default_generation, generation_of
    from jailbee.tui import info, warn, warn_plain

    info("Applying configuration...")

    # Resolve the mirror's endpoint + CA before we mutate anything. Both are
    # best-effort: each warns and yields None rather than raising, so `apply`
    # proceeds without mirror wiring (nothing else it does depends on the
    # mirror, and a user whose mirror is down may be running `apply` to repair
    # something unrelated).
    info("Refreshing egress pool + ACL + /etc/hosts...")
    mirror_endpoint = _mirror_endpoint_or_warn(cfg, incus, gcfg)
    mirror_ca_pem = _read_mirror_ca_or_warn(gcfg) if mirror_endpoint else None
    litellm_result, litellm_problem = _reconcile_litellm_or_warn(
        incus, gcfg, restart=not no_restart
    )
    from jailbee.agent_default import litellm_default_profile

    litellm_payload = _litellm_payload_or_warn(
        incus, gcfg, cfg.litellm_view(), litellm_default_profile(cfg)
    )

    # Before `refresh_pool`, which writes the ACL with `incus network acl
    # edit` and fails against a name nobody created. `jailbee init` is where a
    # configured repo's ACL comes from, but a scratch directory never runs it:
    # `jailbee new` bootstraps one straight through `run_apply`.
    _ensure_repo_acl(cfg, incus)
    # Same bootstrap gap: `<prefix>-net-loose`, written below, names the
    # shared loose bridge, which only `jailbee init` used to create.
    from jailbee.init_command import ensure_loose_bridge

    ensure_loose_bridge(incus, quiet=True)

    from jailbee.golden import is_golden_instance_name

    raw_all = incus.list_containers()
    repo_prefix = f"{cfg.container_prefix}-"
    repo_instances = [
        raw
        for raw in raw_all
        if isinstance(raw.get("name"), str)
        and raw["name"].startswith(repo_prefix)
        # The stopped golden instance carries only `default`, so it would
        # read as a "legacy" instance and force legacy network maintenance.
        and not is_golden_instance_name(raw["name"])
    ]
    work_present = any(generation_of(cfg, raw) == "work" for raw in repo_instances)
    legacy_present = any(generation_of(cfg, raw) == "legacy" for raw in repo_instances)
    with Session(get_engine()) as session:
        host_default = default_generation(session)
        register_repo(session, cfg)
        refresh_result = refresh_pool(
            cfg,
            gcfg,
            incus,
            session,
            now=datetime.now(UTC),
        )

    if refresh_result.status == "dns_error":
        from jailbee.egress import NetworkResolveError

        raise NetworkResolveError(
            "egress refresh",
            Exception(refresh_result.error or "DNS failure"),
        )
    if refresh_result.status == "acl_error":
        raise IncusError(refresh_result.error or "ACL write failed")
    if refresh_result.status == "partial":
        warn(f"Some hostnames failed to resolve: {refresh_result.error}")

    if refresh_result.added or refresh_result.removed:
        info(f"  Pool: +{len(refresh_result.added)} added, -{len(refresh_result.removed)} evicted")

    # refresh_pool wrote the ACL whenever there was anything to resolve.
    # The added/removed counters are the closest "did anything change"
    # signal we have from the new pipeline.
    acl_changed_flag = bool(refresh_result.added or refresh_result.removed)

    # Ensure shared-dir tree exists. `jailbee init` would have created it,
    # but a user enabling claude/jetbrains after the initial init (or a repo
    # initialised before a given integration's mounts were added) needs the
    # integration subdirs to exist before the binds profile mounts them —
    # otherwise Incus rejects the profile edit/assign with "Missing source
    # path ...". `_ensure_integration_shared_dirs` is the shared source of
    # truth with `jailbee init` so the two can't drift. Idempotent — cheap to re-run.
    from jailbee.init_command import (
        _ensure_integration_shared_dirs,
        _ensure_shared_dirs,
        _ensure_user_shared_dirs,
    )

    assert cfg.shared_dir is not None  # set by load_config
    _ensure_shared_dirs(cfg.shared_dir)
    _ensure_user_shared_dirs(cfg)
    _ensure_integration_shared_dirs(cfg)

    from jailbee.pool import pools_for, preflight_pools

    # `apply` is the command the user runs from a terminal, so it is where a
    # polluted pool root gets offered a resolution rather than a lecture.
    # What it must never do is abort: the profiles, the ACL and the port
    # forwards still have to be written, or one cache directory wedges every
    # later `jailbee apply`.
    #
    # `--yes` is documented as "skip restart confirmation" — it does not
    # extend to relocating a user's cache content unasked, so it passes
    # `confirm=None` and the root is reported, not moved.
    unresolved_pools = preflight_pools(
        cfg, confirm=None if assume_yes else (confirm_fn or default_confirm)
    )

    if pools_for(cfg):
        info(
            "A pooled cache attaches when a container next boots — restart any "
            "container that was running just now (`jailbee restart <name>`) "
            "before trusting it to use its own slot."
        )

    from jailbee import container_app

    try:
        container_app.stage()
    except Exception as e:
        warn(f"jailbee app staging failed (continuing): {e}")

    # Refresh jailbee's bundled skills in each enabled agent's shared skills
    # directory so existing containers pick up a newer jailbee without
    # recreation. Non-fatal.
    from jailbee.agent_skills import sync_agent_skills

    try:
        sync_agent_skills(cfg)
    except Exception as e:  # non-fatal
        warn(f"jailbee-skills sync failed (continuing): {e}")

    # Stage instructions before rendering the binds profile that mounts them.
    from jailbee.agent_instructions import sync_global_instructions

    sync_global_instructions(cfg)
    from jailbee.claude_plugin import stage as stage_claude_plugin

    stage_claude_plugin(cfg)

    names = profile_names(cfg)
    profile_yamls = {
        names.base: base_profile_yaml(cfg),
        names.binds: binds_profile_yaml(cfg),
        names.net_strict: net_profile_yaml(cfg, "strict"),
        names.net_loose: net_profile_yaml(cfg, "loose"),
    }
    if host_default == "work" or work_present:
        from jailbee.profiles import work_profile_yamls

        profile_yamls.update(work_profile_yamls(cfg))
    offline_migrated = _drop_offline_net_profile(cfg, incus)

    from jailbee.services_acl import ensure_services_acl

    ensure_services_acl(incus)
    from jailbee.litellm import reconcile_services_acl

    try:
        if reconcile_services_acl(incus):
            info("Removed a stale LiteLLM service rule (its container no longer exists).")
    except IncusError as e:
        warn_plain(f"Could not reconcile the LiteLLM service rule: {e}")
    # Capture usage before profile updates can reclaim memory or OOM-kill.
    containers = _list_containers(cfg, incus)
    info("Checking profiles...")
    profiles_changed: list[str] = []
    # Profiles whose change a running container only picks up on restart. The
    # services-ACL attach is left out while LiteLLM is off: the ACL is empty
    # then, so users who never enable it are not asked to restart for nothing.
    restart_profiles: list[str] = []
    profiles_unchanged: list[str] = []
    for name, new_yaml in profile_yamls.items():
        if not incus.profile_exists(name):
            # Same bootstrap as the ACL above: `incus profile edit` does not
            # create, and `_profile_differs` cannot read a profile that isn't
            # there. Counted as changed — it is new content in Incus, and the
            # restart offer below should treat it as such.
            info(f"  Creating profile {name}...")
            incus.profile_create(name)
            incus.profile_set_yaml(name, new_yaml)
            profiles_changed.append(name)
            restart_profiles.append(name)
        elif _profile_differs(incus, name, new_yaml):
            info(f"  Updating profile {name}...")
            existing = incus.profile_show(name)
            incus.profile_set_yaml(name, new_yaml)
            profiles_changed.append(name)
            if not _only_changes_live_config(existing, new_yaml) and (
                gcfg.litellm.enabled or not _only_attaches_services_acl(existing, new_yaml)
            ):
                restart_profiles.append(name)
        else:
            profiles_unchanged.append(name)

    maintain_legacy = host_default == "legacy" or legacy_present
    if maintain_legacy:
        _ensure_acl_attached_to_bridge(cfg, incus)

    # Sync the mirror's config once, before re-applying per-container
    # dockerd proxy: the repo's extra upstream registries, plus the
    # host-global proxy tuning and the locked-down nginx.conf/unit — which is
    # why this runs even for a repo with no extra registries. sync_mirror_env
    # is a no-op when nothing changed.
    if mirror_endpoint is not None:
        info("Syncing registry mirror settings...")
        from jailbee.registry import sync_mirror_env

        sync_mirror_env(incus, cfg.docker_registry_mirror.extra_registries)

    info("Listing running containers...")
    hosts_repinned: list[str] = []
    docker_stale: list[str] = []
    mirror_port = mirror_endpoint[1] if mirror_endpoint else None

    from jailbee import egress_proxy

    _ensure_egress_proxy_or_warn(cfg, incus)

    from jailbee.ports import PortError, list_forwards, reconcile_config_ports

    # One `incus list` for every container's forwards, instead of one per
    # container inside the loop below — `reconcile_config_ports`'s `forwards`
    # kwarg exists for exactly this caller.
    port_forwards_by_container = list_forwards(incus, [ci.name for ci in containers])

    running_names: list[str] = []
    ports_changed: list[str] = []
    port_failures: list[tuple[str, str]] = []
    raw_by_name = {raw.get("name"): raw for raw in incus.list_containers()}
    from jailbee.memory_limit import below_usage, migrate_pinned

    # The base profile is already written: clearing a pin now inherits its cap.
    memory_defaulted = migrate_pinned(
        incus,
        [raw_by_name[ci.name] for ci in containers if ci.name in raw_by_name],
        default=cfg.defaults.memory,
        base_profile=names.base,
    )
    defaulted_names = set(memory_defaulted)
    memory_low = [
        ci.name
        for ci in containers
        if ci.state == "Running"
        # The lifecycle snapshot predates migration; those pins now follow default.
        and (not ci.memory_override or ci.name in defaulted_names)
        and below_usage(cfg.defaults.memory, ci.memory_usage)
    ]
    from jailbee.work_acl import apply_work_container_acl, reconcile_work_acl
    from jailbee.work_network import work_network_lock

    from jailbee.notification_spool import ensure_mount as ensure_notification_spool

    for ci in containers:
        ensure_notification_spool(incus, ci.name)
        # Reconcile forwards first, and for stopped containers too: a proxy
        # device on a stopped container takes effect on its next boot, so
        # skipping it would leave drift that only shows up later. This is
        # unconditional — even an empty `host_ports` must still clean up a
        # stale `port-cfg-*` device left behind after an entry is deleted.
        #
        # A translated failure here is reported and the sweep continues,
        # rather than aborting `jailbee apply` outright: this loop exists to
        # reconcile every container of the repo, and one container refusing a
        # proxy device (e.g. something already listening on its container-side
        # port) must not block the profile/ACL/hosts work already done this
        # run for the rest. Mirrors `restart_failures` below.
        try:
            port_result = reconcile_config_ports(
                cfg,
                incus,
                ci.name,
                forwards=port_forwards_by_container.get(ci.name, []),
            )
        except PortError as e:
            # Collected, not printed here: `cli.py`'s `apply` command reports
            # `port_failures` the same way it reports `restart_failures`, and
            # `fully_successful` (which gates the process exit code) already
            # accounts for it.
            port_failures.append((ci.name, str(e)))
        else:
            if port_result.changed:
                info(
                    f"  Port forwards on {short_name(cfg, ci.name)}: "
                    f"+{len(port_result.added)} ~{len(port_result.replaced)} "
                    f"-{len(port_result.removed)}"
                )
                ports_changed.append(ci.name)

        # Re-materialise from the label so a profile change cannot leave a
        # stale local `eth0` behind. Unconditional — for every container,
        # not just running ones: `incus config device override`/`set` work
        # on a stopped instance too, and skipping it here left a stopped
        # container's NIC frozen on whatever ACL/bridge was current the
        # last time it happened to be running, forever. Only the
        # `/etc/hosts` step below genuinely needs the container up.
        # `sync_bridge=False`: the repo's bridge-level union ACL is rebuilt
        # once after this loop instead of once per container — the rebuild
        # reads every container's extra ACL, so a per-container sync would
        # make it O(containers²) Incus calls for an identical result.
        raw = raw_by_name.get(ci.name)
        if raw is not None and generation_of(cfg, raw) == "work":
            with work_network_lock():
                apply_work_container_acl(cfg, incus, ci.name)
                reconcile_work_acl(cfg, incus)
        else:
            egress_scope.apply_container_acl(
                cfg, incus, ci.name, mode=ci.network or "strict", sync_bridge=False
            )

        # Under-repo host_mounts are per-container devices the binds profile
        # leaves out, so this is the only place a changed entry reaches an
        # existing container. Stopped ones too: the device applies at boot.
        try:
            mounts_changed = reconcile_under_repo_host_mounts(
                cfg, incus, ci.name, local_devices=(raw or {}).get("devices") or {}
            )
        except IncusError as e:
            warn(f"Could not update host mounts on {short_name(cfg, ci.name)}: {e}")
        else:
            if mounts_changed:
                info(f"  Host mounts on {short_name(cfg, ci.name)}: {', '.join(mounts_changed)}")

        if ci.state != "Running":
            continue
        running_names.append(ci.name)
        short = short_name(cfg, ci.name)
        if cfg.host_devices:
            # Re-ensure dev is in each host_devices group (e.g. kvm). Idempotent;
            # picks up entries added since the container was created. New shells
            # see the group; an already-open `jailbee shell` must be reopened.
            from jailbee.device_groups import ensure_device_groups

            ensure_device_groups(cfg, incus, ci.name)
        # A loose container has a block too when a mirror is in use: only the
        # mirror row, which no dnsmasq off `jailbee-loose` can answer for.
        if ci.network == "strict" or mirror_endpoint is not None:
            info(f"  Re-pinning /etc/hosts on {short}...")
            from jailbee.hosts import sync_hosts

            sync_hosts(cfg, incus, ci.name, ci.network, mirror_endpoint=mirror_endpoint)
            hosts_repinned.append(ci.name)
        # Every running container, whatever its mode or wildcards: with none
        # left, this unsets a proxy environment an earlier wildcard installed.
        egress_proxy.sync_container_env_only(
            cfg, incus, ci.name, ci.network, raws=list(raw_by_name.values())
        )
        if mirror_endpoint is not None and mirror_ca_pem is not None and mirror_port is not None:
            from jailbee.docker_daemon import apply_docker_proxy

            # apply_docker_proxy reads the mirror endpoint via MIRROR_DNS_NAME
            # internally; we only need to pass CA + port. Installing the files
            # disturbs nothing; it only reports whether the running dockerd
            # needs a restart to read them. That restart is offered once,
            # below, after the container restarts have had their chance.
            if apply_docker_proxy(incus, ci.name, mirror_ca_pem, mirror_port):
                docker_stale.append(ci.name)

        from jailbee.litellm import sync_container

        try:
            sync_container(incus, ci.name, litellm_payload)
        except (IncusError, OSError) as e:
            warn(
                f"Could not update LiteLLM settings on {short}: {e}; run `jailbee apply` to retry."
            )

        # A rotated GitHub token alters no Incus profile, so it never triggers a
        # restart; rewrite the profile.d file in place. Only new login shells
        # read it: open shells and running agents keep the old GH_TOKEN.
        from jailbee.autostart import inject_github_token

        try:
            inject_github_token(cfg, incus, ci.name, mirror_endpoint=mirror_endpoint)
        except (IncusError, OSError) as e:
            warn(f"Could not refresh GH_TOKEN on {short}: {e}; run `jailbee apply` to retry.")

    # The repo's Squid rules once, after every container's environment is set,
    # instead of a full rebuild per container.
    egress_proxy.sync_repo(cfg, incus)

    orphans = _sweep_orphan_extra_acls(cfg, incus)
    if orphans:
        info(f"Removed {len(orphans)} orphan egress ACL(s): {', '.join(orphans)}")

    # After the sweep, so a reclaimed orphan cannot leave its destinations in
    # the union. Without this, a container-scope grant reaches the NIC chain
    # and nothing else, and stays silently unreachable — see
    # `egress_scope.sync_bridge_extras`.
    if maintain_legacy:
        egress_scope.sync_bridge_extras(cfg, incus)

    restarted: list[str] = []
    restart_failures: list[tuple[str, str]] = []
    should_restart = bool(restart_profiles) and bool(running_names) and not no_restart
    if should_restart and unresolved_pools:
        # Every boot runs `pool.allocate_startup` -> `ensure_pool_dirs`, so
        # with a root still polluted each restart raises the very PoolError
        # the user was just shown — once per container. Don't offer what
        # cannot work.
        warn(
            f"{len(running_names)} running container(s) need a restart, but pool "
            f"{', '.join(unresolved_pools)} is unresolved — a restart would fail "
            f"on it. Resolve it, then re-run `jailbee apply`."
        )
        should_restart = False
    if should_restart and not assume_yes:
        prompt = (
            f"\n{len(running_names)} running container(s) need restart "
            f"to pick up profile changes:\n  "
            f"{', '.join(short_name(cfg, n) for n in running_names)}\nRestart now?"
        )
        fn = confirm_fn or default_confirm
        if not fn(prompt):
            should_restart = False

    if should_restart:
        for name in running_names:
            info(f"  Restarting {short_name(cfg, name)}...")
            try:
                _restart_one(cfg, incus, name, mirror_endpoint=mirror_endpoint)
                restarted.append(name)
            except Exception as e:
                restart_failures.append((name, str(e)))

    # A dockerd restart stops every Docker container running inside the
    # jailbee container, and a compose stack without a restart policy stays
    # down — so it is offered, never taken. Containers restarted wholesale
    # just above are already running dockerd on the new files.
    docker_pending = [n for n in docker_stale if n not in restarted]
    docker_restarted: list[str] = []
    if docker_pending and not no_restart:
        ok = assume_yes
        if not ok:
            fn = confirm_fn or default_confirm
            ok = fn(
                f"\n{len(docker_pending)} container(s) need a dockerd restart to pick "
                f"up the registry proxy change:\n  "
                f"{', '.join(short_name(cfg, n) for n in docker_pending)}\n"
                f"This stops every Docker container they are running. Restart dockerd now?"
            )
        if ok:
            from jailbee.docker_daemon import restart_dockerd

            for name in docker_pending:
                info(f"  Restarting dockerd on {short_name(cfg, name)}...")
                restart_dockerd(incus, name)
            docker_restarted = docker_pending
            docker_pending = []
    if docker_pending:
        warn_plain(
            f"dockerd still serves the old registry proxy config on: "
            f"{', '.join(short_name(cfg, n) for n in docker_pending)}. "
            f"Restart it (or the container) to pick the change up; "
            f"`jailbee apply` offers again until then."
        )

    return ApplyResult(
        profiles_changed=profiles_changed,
        profiles_unchanged=profiles_unchanged,
        acl_changed=acl_changed_flag,
        hosts_repinned=hosts_repinned,
        docker_restarted=docker_restarted,
        docker_restart_pending=docker_pending,
        restarted=restarted,
        restart_failures=restart_failures,
        offline_migrated=offline_migrated,
        memory_defaulted=memory_defaulted,
        memory_low=memory_low,
        ports_changed=ports_changed,
        port_failures=port_failures,
        unresolved_pools=unresolved_pools,
        litellm_restarted=litellm_result.restarted if litellm_result else [],
        litellm_pending=litellm_result.pending if litellm_result else [],
        litellm_problem=litellm_problem,
    )


def _sweep_orphan_extra_acls(cfg: Config, incus: Incus) -> list[str]:
    """Delete this repo's per-container extra ACLs whose container is gone.

    The `user.jailbee.egress_extra` label dies with its container, but the ACL
    is a standalone Incus object. `destroy_container` deletes it on the happy
    path; this covers an interrupted destroy and a container removed with
    `incus delete` directly.

    Scoped to this repo's own containers by construction: only names derived
    from a `<prefix>-<something>-extra` container are considered — a non-empty
    component is required between the prefix and the suffix, so the
    degenerate `<prefix>-extra` (no container name at all) is never swept.
    That means another repo's ACLs and a hand-made ACL, including one
    literally named `<prefix>-extra`, are never touched.
    """
    from jailbee import egress_scope

    live = {c["name"] for c in incus.list_containers()}
    expected = {egress_scope.extra_acl_name(name) for name in live}
    prefix = f"{cfg.container_prefix}-"
    suffix = "-extra"

    deleted: list[str] = []
    for acl in incus.network_acl_list():
        if not acl.startswith(prefix) or not acl.endswith(suffix):
            continue
        if len(acl) <= len(prefix) + len(suffix):
            continue  # no container-name component between prefix and suffix
        if acl in expected:
            continue
        incus.network_acl_delete(acl)
        deleted.append(acl)
    return deleted


def _apply_acl_with_nft_quirk(incus: Incus, name: str, acl_yaml: str) -> None:
    """Thin delegator to egress_pool._apply_acl_with_nft_quirk.

    Logic was moved to egress_pool so the refresh timer and `jailbee apply`
    share one nft-quirk-aware ACL writer. This wrapper stays for the
    apply.py code path's clarity (and for tests that may want to patch
    on apply rather than egress_pool).
    """
    from jailbee.egress_pool import _apply_acl_with_nft_quirk as impl

    impl(incus, name, acl_yaml)


def _ensure_repo_acl(cfg: Config, incus: Incus) -> bool:
    """Create the repo's `<prefix>-allowlist` ACL if it does not exist yet.

    Empty on creation — `refresh_pool` fills it moments later, and the
    `<prefix>-net-strict` profile written further down references it by name,
    so it has to exist before either. Returns True when it created one.

    Not `init_command.apply_allowlist_acl`: that one is deliberately
    first-time-only and raises when the ACL already exists, which is the
    normal case here. Creating an empty ACL is safe in both directions — an
    ACL with no rules denies everything, so a repo whose refresh then fails
    is left closed, not open.
    """
    from jailbee.network import acl_name
    from jailbee.tui import info

    name = acl_name(cfg)
    if incus.network_acl_exists(name):
        return False
    info(f"  Creating ACL {name}...")
    incus.network_acl_create(name)
    return True


def _ensure_acl_attached_to_bridge(cfg: Config, incus: Incus) -> None:
    """Idempotent. Wraps ``init_command.ensure_acl_attached_to_bridge``."""
    from jailbee.init_command import ensure_acl_attached_to_bridge

    ensure_acl_attached_to_bridge(cfg, incus)


def _reconcile_litellm_or_warn(
    incus: Incus, gcfg: GlobalConfig, *, restart: bool
) -> tuple[ReconcileResult | None, bool]:
    """Non-fatal: the proxy is shared host infrastructure, and a user may be
    running `apply` to repair something unrelated to it.

    The flag is True when a warning said the proxy was not brought in line.
    """
    from jailbee.litellm import litellm_reconcile
    from jailbee.tui import info, warn_plain

    try:
        result = litellm_reconcile(incus, gcfg, restart=restart)
    except Exception as e:  # non-fatal, see docstring
        warn_plain(f"Could not update the LiteLLM proxy: {e}; run `jailbee litellm up` to retry.")
        return None, True
    if result is None:
        return None, False
    for issue in result.issues:
        warn_plain(issue)
    if result.needs_up is not None:
        warn_plain(f"LiteLLM proxy not updated: {result.needs_up}. Run `jailbee litellm up`.")
    if result.restarted:
        info(
            f"Restarted LiteLLM instance(s) {', '.join(result.restarted)} on the new routes; "
            "their in-flight `claude-jb` requests were interrupted."
        )
    if result.reloaded:
        info(
            f"Reloaded the routes of LiteLLM instance(s) {', '.join(result.reloaded)} "
            "without a restart."
        )
    for account, problem in sorted(result.fallbacks.items()):
        if account in result.restarted:
            warn_plain(
                f"LiteLLM instance {account} could not reload live ({problem}); restarted it."
            )
    if result.awaiting_login:
        warn_plain(
            f"LiteLLM instance(s) {', '.join(result.awaiting_login)} not started: no login yet; "
            "run `jailbee litellm login <account>`, then `jailbee litellm up`."
        )
    if result.missing_xai_login:
        warn_plain(
            f"LiteLLM instance(s) {', '.join(result.missing_xai_login)} started without an xAI "
            "login; run `jailbee litellm login <account> --provider xai`."
        )
    # No flag is named: `jailbee new` skips restarts for a scratch bootstrap too.
    waiting = [a for a in result.pending if a not in result.stopped]
    if waiting:
        reasons = "; ".join(f"{a}: {result.fallbacks[a]}" for a in waiting if a in result.fallbacks)
        detail = f" ({reasons})" if reasons else ""
        warn_plain(
            f"LiteLLM instance(s) {', '.join(waiting)} still serve the previous routes{detail}; "
            "run `jailbee apply` again to restart them."
        )
    if result.stopped:
        warn_plain(
            f"LiteLLM instance(s) {', '.join(result.stopped)} not running; "
            "run `jailbee apply` again to start them."
        )
    return result, result.needs_up is not None


def _litellm_payload_or_warn(
    incus: Incus,
    gcfg: GlobalConfig,
    view: LiteLLMRepoView | None = None,
    default_profile: str | None = None,
) -> dict[str, object] | None:
    from jailbee.litellm import container_sync_payload, unserved_warning
    from jailbee.tui import warn

    try:
        payload = container_sync_payload(incus, gcfg, view=view, default_profile=default_profile)
    except IncusError as e:
        warn(f"Could not resolve LiteLLM settings: {e}; removing stale settings from containers.")
        return None
    message = unserved_warning(payload)
    if message is not None:
        warn(message)
    return payload


def _mirror_endpoint_or_warn(
    cfg: Config, incus: Incus, gcfg: GlobalConfig
) -> tuple[str, int] | None:
    """Resolve the mirror endpoint, or None when unwanted / unavailable.

    Warns rather than aborting: `apply` re-applies profiles, ACL, ports and
    container state, none of which depend on the mirror, and a user whose
    mirror is down may well be running `apply` to repair something else.
    Symmetric with `_read_mirror_ca_or_warn` below.
    """
    from jailbee.docker_daemon import mirror_wanted
    from jailbee.tui import warn

    if not mirror_wanted(cfg, gcfg):
        return None
    from jailbee.docker_daemon import compute_mirror_endpoint

    try:
        return compute_mirror_endpoint(incus, gcfg)
    except ValueError as e:
        warn(f"{e} Skipping mirror wiring this run.")
        return None


def _read_mirror_ca_or_warn(gcfg: GlobalConfig) -> str | None:
    """Return CA cert PEM string, or None if not present (with a warning)."""
    from jailbee.tui import warn

    ca_path = gcfg.docker_registry_mirror.data_dir / "ca" / "ca.crt"
    if ca_path.is_file():
        return ca_path.read_text()
    warn(f"Mirror CA cert not found at {ca_path}; skipping per-container docker-proxy reapply.")
    return None


def _ensure_egress_proxy_or_warn(cfg: Config, incus: Incus) -> None:
    """Start the Squid proxy when this repo needs it (``egress_proxy.proxy_needed``).

    Otherwise the proxy is left alone (never created for a repo that does not
    use it). A failure is a warning: apply has profiles, ACLs and ports to
    finish, and ``sync_container`` reports the missing proxy per container.
    """
    from jailbee import egress_proxy

    with Session(get_engine()) as session:
        needed = egress_proxy.proxy_needed(cfg, incus, session)
    if needed:
        egress_proxy.proxy_up_or_warn(incus, storage_pool=cfg.service_storage_pool())


def _list_containers(cfg: Config, incus: Incus) -> list[ContainerInfo]:
    """Wrap ``lifecycle.list_containers`` so tests can patch one symbol."""
    from jailbee.lifecycle import list_containers

    return list_containers(cfg, incus)


def _restart_one(
    cfg: Config,
    incus: Incus,
    name: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
) -> None:
    """Restart one container, re-pin /etc/hosts, and run on_start autostart.

    Wrapper called only by ``run_apply``. The GUI auto-launch part of
    ``cli._post_start_actions`` is intentionally skipped — `jailbee apply`
    should not pop up IDE/Chrome on every container — but the autostart
    shell steps (docker daemon, services, etc.) MUST run, otherwise the
    container comes back from restart with no services and is unusable.
    """
    from jailbee import egress_proxy
    from jailbee.autostart import (
        AutostartTrigger,
        inject_github_token,
        run_autostart,
    )
    from jailbee.autostart_profiles import profiled_config, resolve_profile
    from jailbee.boot_state import current_start, record
    from jailbee.branch_config import effective_autostart_config
    from jailbee.hosts import sync_hosts
    from jailbee.lifecycle import (
        boot_container,
        container_repo_dir,
        current_network_mode,
    )

    boot_container(cfg, incus, name, restart=True)
    boot_identity = current_start(incus, name)
    marker_written = record(incus, name, "started")
    mode = current_network_mode(cfg, incus, name)
    sync_hosts(cfg, incus, name, mode, mirror_endpoint=mirror_endpoint)
    egress_proxy.sync_container(cfg, incus, name, mode)
    repo_dir = container_repo_dir(cfg, incus, name)
    # Re-inject GH_TOKEN (infrastructure, not a user autostart step) so a
    # rotated PAT is picked up on `jailbee apply`.
    inject_github_token(cfg, incus, name, mirror_endpoint=mirror_endpoint)
    effective = effective_autostart_config(cfg, incus, name)
    effective = profiled_config(effective, resolve_profile(effective, incus, name))
    run_autostart(
        effective,
        incus,
        name,
        AutostartTrigger.ON_START,
        repo_dir=repo_dir,
        mirror_endpoint=mirror_endpoint,
        # `apply` is a maintenance command: its exit code has to mean
        # "every container is back up and its stages ran". Detaching here
        # would spawn one supervisor per container and make it lie.
        override="wait",
    )
    if marker_written and boot_identity is not None:
        record(incus, name, "handled", expected_start=boot_identity)
