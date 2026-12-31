"""On-demand domain reads owned by the state service, never by a web worker."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.incus import Incus
    from jailbee.lifecycle import ContainerInfo


def check_view_policy(policy: Any, view: str, *, transport: Any = "web") -> None:
    from jailbee.dashboard.commands import check_dashboard_command

    # account ls is host-wide and rightly refused by the CLI with exclusions.
    # This dedicated query exposes only scoped holders and sanitised usage.
    check_dashboard_command(
        ["account", "ls"]
        if view in {"accounts", "quota"}
        else ["outbox", "ls"]
        if view == "outbox"
        # The mount overview is inventory, not an attach: `ls --fields mounts`
        # exposes attachment state without requiring the mount-widening unlock.
        else ["ls", "--fields", "mounts"]
        if view == "mounts"
        else ["net", "egress", "ls"],
        policy.model_copy(update={"excluded_repos": []}),
        transport=transport,
        excluded_prefixes=frozenset(),
    )


def mount_rows(
    info: ContainerInfo, configured: Sequence[tuple[str, str, str]]
) -> list[dict[str, Any]]:
    """Every mount of ``info``, attached or offered: ``configured`` is the repo
    config's ``(kind, description, container path)``.

    ``attached`` is None while the container's devices are unread. ``mode`` is the
    device's own (None: not attached, or unreadable). No host path is included.
    """
    kinds = {kind for kind, _, _ in configured}
    rows: list[dict[str, Any]] = [
        {
            "kind": kind,
            "category": "optional" if kind in kinds else "unconfigured",
            "description": description,
            "path": path,
            "attached": kind in info.optional_mounts if info.mounts_known else None,
            "mode": info.mount_modes.get(kind),
        }
        for kind, description, path in [
            *configured,
            *((kind, "", "") for kind in info.optional_mounts if kind not in kinds),
        ]
    ]
    rows.extend(
        {
            "kind": mount.path,
            "category": "permanent",
            "description": mount.label,
            "path": mount.path,
            "attached": True,
            "mode": mount.mode,
        }
        for mount in info.permanent_mounts or ()
    )
    return rows


def outbox_rows(
    groups: Sequence[RepoGroup],
    name: str | None,
    argv: list[str],
    check: Callable[[list[str]], Any],
    *,
    incus: Incus | None = None,
    environment: dict[str, str] | None = None,
    transport: str = "none",
    excluded_prefixes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Quiet, scoped Outbox reads/drops. Long publications use RunAction instead."""
    from jailbee.dashboard.accounts import run_cli_quiet
    from jailbee.dashboard.outbox import read_sent

    group = next(
        (g for g in groups if g.prefix == name or any(c.name == name for c in g.containers)), None
    )
    if group is None or group.repo_root is None:
        raise ValueError("Outbox unavailable or outside repository scope")
    container = name if name != group.prefix else None
    if argv[:2] == ["outbox", "ls"]:
        expected = ["outbox", "ls", *([container] if container else []), "-o", "json"]
        if argv != expected:
            raise ValueError("Invalid Outbox listing scope")
    elif argv[:2] == ["outbox", "apply"]:
        from jailbee.dashboard.outbox import outbox_plan_argv

        if (
            len(argv) != 10
            or argv[2] not in {c.name for c in group.containers}
            or (container and argv[2] != container)
            or not argv[3]
            or argv[3].startswith("-")
            or not argv[7]
            or argv[7].startswith("-")
            or argv != outbox_plan_argv(argv[2], argv[3], argv[7])
        ):
            raise ValueError("Invalid Outbox plan scope")
        check(argv)
        import json

        from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_SESSION_ENV

        env = dict(environment) if environment is not None else None
        if transport == "web":
            if env is None:
                import os

                env = dict(os.environ)
            env[REMOTE_SESSION_ENV] = "1"
            env[REMOTE_EXCLUDED_REPOS_ENV] = json.dumps(excluded_prefixes or [])
        result = run_cli_quiet(argv, cwd=Path(group.repo_root), environment=env, python_cli=True)
        return [{"ok": result.ok, "message": result.message, "stdout": result.stdout}]
    elif argv[:2] == ["outbox", "drop"]:
        if (
            len(argv) < 4
            or argv[2] not in {c.name for c in group.containers}
            or (container and argv[2] != container)
            or "--revision" not in argv
            or "--force" in argv
        ):
            raise ValueError("Invalid Outbox deletion scope")
    else:
        raise ValueError("Only Outbox listing and revision-pinned deletion may run quietly")
    if argv[:2] == ["outbox", "drop"]:
        import argparse

        from jailbee.dashboard.outbox import outbox_drop_argv

        parser = argparse.ArgumentParser(exit_on_error=False, add_help=False)
        parser.add_argument("--revision", required=True)
        parser.add_argument("--yes", action="store_true", required=True)
        parser.add_argument("--action", type=int)
        parser.add_argument("--comment", type=int)
        parser.add_argument("--with-dependents", action="store_true")
        parser.add_argument("--archive-journal", action="store_true")
        try:
            options = parser.parse_args(argv[4:])
        except (argparse.ArgumentError, SystemExit) as exc:
            raise ValueError("Invalid revision-pinned deletion") from exc
        if (
            not options.revision
            or options.revision.startswith("-")
            or argv
            != outbox_drop_argv(
                argv[2],
                argv[3],
                options.revision,
                action=options.action,
                comment=options.comment,
                with_dependents=options.with_dependents,
                archive_journal=options.archive_journal,
            )
        ):
            raise ValueError("Invalid revision-pinned deletion")
        check(argv)
        result = run_cli_quiet(argv, cwd=Path(group.repo_root))
        return [{"ok": result.ok, "message": result.message, "stdout": result.stdout}]
    # Bound each read before starting a child: no unscoped inventory query.
    from jailbee.config.loader import load_repo_config
    from jailbee.incus import Incus
    from jailbee.outbox.commands import _attach_create_scopes
    from jailbee.outbox.inspect import overview_json
    from jailbee.outbox.service import load_container

    selected_containers = [
        info for info in group.containers if container is None or info.name == container
    ]
    for info in selected_containers:
        check(["outbox", "ls", info.name, "-o", "json"])
    cfg = load_repo_config(Path(group.repo_root))
    reader = incus if incus is not None else Incus()
    containers = [load_container(cfg, reader, info.name) for info in selected_containers]
    listing = overview_json(containers)
    _attach_create_scopes(cfg, reader, containers, listing, resolve=lambda name: (cfg, name))
    live = {c.name: c.uuid for c in group.containers}
    selected = next((c for c in group.containers if c.name == container), None)
    sent = read_sent(
        group.prefix, instance=container, uuid=selected.uuid if selected else None, live=live
    )
    records = []
    for item in sent:
        row = asdict(item.row)
        row["sent_at"] = item.row.sent_at.isoformat()
        records.append({"row": row, "gone": item.gone})
    return [{"listing": listing, "sent": records}]


def quota_rows(groups: list[RepoGroup], incus: Incus) -> list[dict[str, Any]]:
    """Refresh subscription windows on explicit request, returning scoped data only."""
    from jailbee.quota import scoped_rows
    from jailbee.state_service.gatherer import _collect_quota

    result: list[dict[str, Any]] = []
    for row in scoped_rows(_collect_quota(groups, incus, probe_codex=True), groups):
        result.append(
            {
                "agent": row.agent,
                "account": row.account,
                "group": row.group,
                "repos": list(row.repos),
                "containers": list(row.containers),
                "observed_at": row.observed_at.isoformat(),
                "windows": [
                    {
                        "name": w.name,
                        "used_percentage": w.used_percentage,
                        "resets_at": w.resets_at.isoformat(),
                    }
                    for w in row.windows
                ],
            }
        )
    from jailbee.accounts.models import account_display_labels

    for entry, label in zip(
        result,
        account_display_labels([(entry["agent"], entry["account"]) for entry in result]),
        strict=True,
    ):
        entry["display_label"] = label
    return result


def account_rows(groups: list[RepoGroup], incus: Incus) -> list[dict[str, Any]]:
    from jailbee.accounts.adapters.base import pooled_adapters
    from jailbee.accounts.overview import build
    from jailbee.config import load_repo_config
    from jailbee.global_config import default_global_config_path, load_global_config

    gcfg, _ = load_global_config(default_global_config_path())
    prefixes = {group.prefix for group in groups}
    containers = {c.name: c for group in groups for c in group.containers}
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    for group in groups:
        if group.repo_root is None:
            continue
        cfg = load_repo_config(Path(group.repo_root))
        for adapter in pooled_adapters(cfg):
            overview = build(
                adapter,
                cfg,
                gcfg,
                incus,
                allowed_prefixes=frozenset(prefixes),
                allowed_containers=frozenset(containers),
            )
            if overview.unreachable or not overview.containers_known:
                raise ValueError(
                    "Account usage unavailable; retry when repository and container state "
                    "is readable"
                )
            for row in overview.rows:
                repos = sorted(set(row.repos) & prefixes)
                names = sorted(set(row.containers) & containers.keys())
                if not repos and not names:
                    continue  # Host-wide parked/unrelated logins are not a scoped account view.
                key = (row.agent, row.group, row.prefix, row.name)
                if key in seen:
                    continue
                seen.add(key)
                quota = []
                for name in names:
                    for summary in containers[name].agent_status:
                        error = summary.activity.api_error if summary.activity else None
                        if (
                            summary.agent == row.agent
                            and error
                            and error.kind in {"quota", "rate_limit"}
                        ):
                            quota.append(
                                {
                                    "container": name,
                                    "kind": error.kind,
                                    "detail": error.detail,
                                    "resets_at": error.resets_at.isoformat()
                                    if error.resets_at
                                    else None,
                                }
                            )
                result.append(
                    {
                        "agent": row.agent,
                        "account": row.account,
                        "group": row.group,
                        "state": row.state,
                        "repos": repos,
                        "containers": names,
                        "quota": quota,
                    }
                )
    return result


def egress_rows(group: RepoGroup, name: str | None, incus: Incus) -> list[dict[str, Any]]:
    from jailbee.dashboard.egress_data import load_egress_rows

    if group.repo_root is None:
        raise ValueError("Repository unavailable")
    return [
        {"entry": row.entry, "source": row.source, "redundant": row.redundant}
        for row in load_egress_rows(Path(group.repo_root), incus, name)
        if name is not None or row.source != "container"
    ]
