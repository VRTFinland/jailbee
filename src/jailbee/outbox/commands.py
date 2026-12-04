"""Shared discovery, target ownership and UI callback boundaries for outboxes."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, cast

from jailbee import config as config_api
from jailbee.config import ConfigError
from jailbee.incus import IncusError
from jailbee.lifecycle import list_containers
from jailbee.outbox.delete import DeletePlan, DeleteSelection, plan_delete
from jailbee.outbox.inspect import detail_json, overview_json, safe_text
from jailbee.outbox.io import READ_TIMEOUT
from jailbee.outbox.markdown_view import print_lines, render_markdown, render_width
from jailbee.outbox.models import (
    ContainerView,
    OutboxChanged,
    OutboxError,
    OutboxExecutionError,
    ProposalId,
    ProposalView,
)
from jailbee.outbox.publish import PublishOptions, publish_selected
from jailbee.outbox.service import (
    execute_delete,
    load_container,
    parse_retained_ref,
    retained_ref,
)
from jailbee.remote_ssh import repo_scope

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.lifecycle import ContainerInfo
    from jailbee.outbox.delete import ContainerClearPlan
    from jailbee.pr_outbox import ChooseMode, DraftPreview, PlanSink, PublishMode
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope


def _repo_roots(cfg: Config, scope: RemoteRepoScope) -> dict[str, Path]:
    # Keep missing registered roots: unlike the dashboard, inspection must report
    # their containers as unavailable rather than silently omitting the repository.
    import sqlite3
    from pathlib import Path

    from jailbee.db import state_dir

    roots: dict[str, Path] = {}
    database = state_dir() / "state.sqlite"
    if database.is_file():
        # mode=ro also closes the exists/connect race without creating a new DB.
        # Never bootstrap or migrate runtime state for an inspection command.
        try:
            connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
            try:
                rows = connection.execute(
                    "SELECT container_prefix, repo_root FROM registered_repo"
                ).fetchall()
            finally:
                connection.close()
        except sqlite3.Error as exc:
            raise OutboxExecutionError(f"repository registry is unreadable: {exc}") from exc
        roots = {prefix: Path(root) for prefix, root in rows if scope.allows(prefix)}
    if scope.allows(cfg.container_prefix):
        roots[cfg.container_prefix] = cfg.repo_root
    return roots


def _own_config(prefix: str | None, roots: Mapping[str, Path]) -> Config:
    if prefix is None or prefix not in roots:
        raise OutboxError("target repository is not registered; config is unavailable")
    root = roots[prefix]
    if not root.is_dir():
        raise OutboxError(f"repository root is unavailable: {root}")
    try:
        cfg = config_api.load_repo_config(root)
    except (ConfigError, OSError) as exc:
        raise OutboxError(f"{prefix}: config is unavailable: {exc}") from exc
    if cfg.container_prefix != prefix or cfg.repo_root.resolve() != root.resolve():
        raise OutboxError(f"{prefix}: repository config identity changed; refresh required")
    return cfg


def _inventory(
    cfg: Config, incus: Incus, *, all_repos: bool
) -> tuple[list[ContainerInfo], dict[str, Path]]:
    scope = repo_scope.scope_for_session()
    try:
        # --fast: names, profiles and status are all the outbox reads.
        containers = list_containers(
            cfg, incus, all_repos=all_repos, scope=scope, fast=True, timeout=READ_TIMEOUT
        )
    except IncusError as exc:
        raise OutboxExecutionError(str(exc)) from exc
    return containers, _repo_roots(cfg, scope)


def resolve_target(cfg: Config, incus: Incus, name: str) -> tuple[Config, str]:
    """Resolve public full/short names and fresh target-owned config before I/O.

    Browser callbacks must call this boundary again, not retain a Config in
    an immutable view. A missing config file can be a valid synthesized config;
    a missing root, failed load or changed prefix cannot fall back to the caller.
    """
    if parse_retained_ref(name) is not None:
        return _resolve_retained(cfg, incus, name)
    containers, roots = _inventory(cfg, incus, all_repos=True)
    item = _resolve_visible(cfg, name, containers)
    # The proposals live in the host outbox store: a stopped container is served too.
    return _own_config(item.repo, roots), item.name


def _live_uuids(incus: Incus) -> set[str]:
    """The ``volatile.uuid`` of every listed instance, whatever its repository."""
    try:
        raw = incus.list_containers(fast=True, timeout=READ_TIMEOUT)
    except IncusError as exc:
        raise OutboxExecutionError(str(exc)) from exc
    uuids = set()
    for item in raw:
        config = item.get("config")
        uuid = config.get("volatile.uuid") if isinstance(config, dict) else None
        if isinstance(uuid, str) and uuid:
            uuids.add(uuid)
    return uuids


def _owner_prefix(full: str, roots: Mapping[str, Path]) -> str | None:
    """The registered prefix a container name belongs to (the longest that fits)."""
    fits = [prefix for prefix in roots if full.startswith(f"{prefix}-")]
    return max(fits, key=len) if fits else None


def _retained(incus: Incus) -> dict[str, str]:
    """uuid -> full name of destroyed instances whose uncertain proposals were kept."""
    from jailbee.orchestration.store import StoreError
    from jailbee.outbox import publication_db, store_db

    try:
        retained = store_db.read_retained(publication_db.default_root())
    except StoreError as exc:
        raise OutboxExecutionError(f"outbox store is unreadable: {exc}") from exc
    if not retained:
        return {}  # the common case: no Incus listing needed
    live = _live_uuids(incus)
    return {uuid: full for uuid, full in retained.items() if uuid not in live}


def _resolve_retained(cfg: Config, incus: Incus, name: str) -> tuple[Config, str]:
    ref = parse_retained_ref(name)
    assert ref is not None
    full, uuid = ref
    if _retained(incus).get(uuid) != full:
        raise OutboxError(f"no destroyed container's retained outbox is named {name}")
    roots = _repo_roots(cfg, repo_scope.scope_for_session())
    return _own_config(_owner_prefix(full, roots), roots), name


def _retained_views(
    cfg: Config, incus: Incus, roots: Mapping[str, Path], *, all_repos: bool
) -> list[ContainerView]:
    """Views of destroyed instances' retained proposals in the listed scope."""
    result = []
    for uuid, full in sorted(_retained(incus).items(), key=lambda item: (item[1], item[0])):
        prefix = _owner_prefix(full, roots)
        if prefix is None or (not all_repos and prefix != cfg.container_prefix):
            continue
        ref = retained_ref(full, uuid)
        try:
            target = _own_config(prefix, roots)
        except OutboxError as exc:
            result.append(ContainerView(None, ref, False, str(exc), (), (), destroyed=True))
            continue
        result.append(load_container(target, incus, ref))
    return result


def _resolve_visible(cfg: Config, name: str, containers: Sequence[ContainerInfo]) -> ContainerInfo:
    # Only the scoped inventory can supply candidates; exact full names win.
    for candidate in (name, f"{cfg.container_prefix}-{name}"):
        item = next((c for c in containers if c.name == candidate), None)
        if item is not None:
            return item
    raise OutboxError(f"no such container in the visible repository scope: {name}")


def resolve_incarnation(cfg: Config, incus: Incus, name: str) -> tuple[str, str | None]:
    """The visible container `name` names: its full name and Incus ``volatile.uuid``.

    The uuid (which names this incarnation) is None when Incus reports none.
    Stopped containers resolve too; only the scoped inventory supplies candidates.
    """
    containers, _ = _inventory(cfg, incus, all_repos=True)
    item = _resolve_visible(cfg, name, containers)
    try:
        raw = next(
            (
                c
                for c in incus.list_containers(fast=True, timeout=READ_TIMEOUT)
                if c.get("name") == item.name
            ),
            None,
        )
    except IncusError as exc:
        raise OutboxExecutionError(str(exc)) from exc
    config = raw.get("config") if raw is not None else None
    uuid = config.get("volatile.uuid") if isinstance(config, dict) else None
    return item.name, uuid if isinstance(uuid, str) and uuid else None


def discover(
    cfg: Config, incus: Incus, name: str | None, *, all_repos: bool
) -> tuple[ContainerView, ...]:
    """Inspect all visible candidates, regardless of advisory probe counts."""
    if name is not None and all_repos:
        raise OutboxError("pass a container or --all-repos, not both")
    if name is not None and parse_retained_ref(name) is not None:
        target, ref = _resolve_retained(cfg, incus, name)
        return (load_container(target, incus, ref),)
    containers, roots = _inventory(cfg, incus, all_repos=all_repos or name is not None)
    if name is not None:
        containers = [_resolve_visible(cfg, name, containers)]
    result = []
    for item in containers:
        try:
            target = _own_config(item.repo, roots)
        except OutboxError as exc:
            result.append(ContainerView(None, item.name, False, str(exc), (), ()))
            continue
        result.append(load_container(target, incus, item.name))
    if name is None:
        result.extend(_retained_views(cfg, incus, roots, all_repos=all_repos))
    return tuple(result)


def _selected(
    cfg: Config,
    incus: Incus,
    name: str,
    proposal: ProposalId,
    *,
    revision: str | None = None,
) -> tuple[Config, ContainerView, ProposalView]:
    target, full = resolve_target(cfg, incus, name)
    container = load_container(target, incus, full, raise_errors=True)
    if not container.available:
        raise OutboxError(container.error or "container is unavailable")
    view = next((p for p in container.proposals if p.id == proposal), None)
    if view is None:
        raise OutboxError(f"{proposal}: proposal is not in the inspected outbox")
    if revision is not None and revision != view.revision:
        raise OutboxChanged("proposal changed; refresh required")
    return target, container, view


def _recheck_target(cfg: Config, incus: Incus, full: str, target: Config) -> None:
    fresh, resolved = resolve_target(cfg, incus, full)
    if resolved != full or fresh != target:
        raise OutboxChanged("target config changed; refresh required")


def drop_selected(
    cfg: Config,
    incus: Incus,
    name: str,
    proposal: ProposalId,
    *,
    selection: DeleteSelection,
    confirm: Callable[[DeletePlan], bool],
    expected_revision: str | None = None,
) -> int:
    target, container, _ = _selected(cfg, incus, name, proposal, revision=expected_revision)
    plan = plan_delete(container, proposal, selection)
    if not confirm(plan):
        return 0
    _recheck_target(cfg, incus, container.name, target)
    execute_delete(target, incus, container.name, plan)
    return 0


def apply_selected(
    cfg: Config,
    incus: Incus,
    name: str,
    proposal: ProposalId,
    *,
    options: PublishOptions,
    confirm: Callable[[int], bool],
    confirm_foreign: Callable[[str], bool] | None = None,
    expected_revision: str | None = None,
    choose_mode: ChooseMode | None = None,
    plan_sink: PlanSink | None = None,
) -> int:
    if proposal.kind == "issue" and options.draft:
        raise OutboxError("draft is only valid for PR publication")
    if proposal.kind == "issue" and options.force:
        raise OutboxError("force is only valid for PR publication")
    if parse_retained_ref(name) is not None:
        raise OutboxError(
            f"{name}: the container was destroyed; resolve its uncertain actions "
            "(jailbee outbox resolve) or drop the proposal"
        )
    target, container, view = _selected(cfg, incus, name, proposal, revision=expected_revision)
    if view.error:
        raise OutboxError(f"{proposal}: {view.error}")

    if (
        proposal.kind == "pr"
        and isinstance(manifest_data := json.loads(view.raw_text), dict)
        and "source" in manifest_data
    ):
        raise OutboxError(f"Use jailbee pr push {container.name} --source-manifest {proposal.name}")

    def checked_confirm(total: int) -> bool:
        accepted = confirm(total)
        if accepted:
            _recheck_target(cfg, incus, container.name, target)
        return accepted

    checked_mode: ChooseMode | None = None
    if choose_mode is not None:

        def checked_mode(total: int, preview: DraftPreview) -> PublishMode | None:
            mode = choose_mode(total, preview)
            if mode is not None:
                _recheck_target(cfg, incus, container.name, target)
            return mode

    _recheck_target(cfg, incus, container.name, target)
    return publish_selected(
        target,
        incus,
        container.name,
        proposal,
        options=options,
        confirm=checked_confirm,
        choose_mode=checked_mode,
        confirm_foreign=confirm_foreign,
        expected_revision=view.revision,
        raise_errors=True,
        plan_sink=plan_sink,
    )


def pr_creation(
    cfg: Config,
    incus: Incus,
    name: str,
    proposal: ProposalId,
    *,
    revision: str | None = None,
) -> dict[str, str] | None:
    """The `pr push` scope that publishes ``proposal``; None when `outbox apply` publishes it.

    A pinned source awaiting its push is published by `pr push
    --source-manifest`; a description awaiting its PR by the `pr push` (or
    `submodule pr push`) its listing's `create_scope` names. One awaiting its
    PR without a resolvable scope is refused with what to run instead.
    """
    if proposal.kind != "pr" or parse_retained_ref(name) is not None:
        return None
    _, container, view = _selected(cfg, incus, name, proposal, revision=revision)
    if view.error is not None or view.state not in ("awaiting-pr", "awaiting-push"):
        return None
    payload = overview_json((container,))
    _attach_create_scopes(cfg, incus, (container,), payload)
    rows = cast("list[dict[str, object]]", payload["containers"])
    proposals = cast("list[dict[str, object]]", rows[0]["proposals"])
    row = next((p for p in proposals if p.get("id") == str(proposal)), None)
    if row is None:
        raise OutboxChanged("proposal changed; refresh required")
    if row.get("state") == "pending":
        return None  # its PR is recorded since: the manifest publishes onto it
    scope = row.get("create_scope")
    if not isinstance(scope, dict):
        raise OutboxError(
            f"{proposal} awaits its PR, but no PR scope resolves for it; "
            f"open the PR with jailbee pr push {name} (or jailbee submodule pr push)"
        )
    return cast("dict[str, str]", scope)


def prepare_clear(
    cfg: Config, incus: Incus, names: Sequence[str]
) -> tuple[ContainerClearPlan, ...]:
    """Isolate unavailable targets while fixing the exact pre-question revisions."""
    from jailbee.outbox.delete import plan_clear

    plans: list[ContainerClearPlan] = []
    for name in dict.fromkeys(names):
        try:
            views = discover(cfg, incus, name, all_repos=False)
        except (OutboxError, OutboxExecutionError, IncusError, OSError) as exc:
            views = (ContainerView(None, name, False, str(exc), (), ()),)
        plans.extend(plan_clear(view) for view in views)
    return tuple(plans)


def clear_selected(
    cfg: Config,
    incus: Incus,
    names: Sequence[str],
    *,
    confirm: Callable[[Sequence[ContainerClearPlan]], bool],
    dry_run: bool = False,
    approved: Sequence[ContainerClearPlan] | None = None,
) -> int:
    """Clear only listed revisions, replanning each deletion against fresh neighbors."""
    from jailbee.outbox.delete import clear_plan_lines
    from jailbee.tui import info_plain, success_plain, warn_plain

    if approved is not None and tuple(names) != tuple(p.name for p in approved):
        raise OutboxError("approved snapshot containers must match the explicit full names")
    plans = approved if approved is not None else prepare_clear(cfg, incus, names)
    print_lines(clear_plan_lines(plans))
    kept = sum(len(plan.keep) for plan in plans)
    failed = sum(not plan.available for plan in plans)
    cleared = 0
    if not dry_run and any(plan.delete for plan in plans):
        if not confirm(plans):
            info_plain("Nothing deleted.")
            return 0
        for plan in plans:
            if not plan.available:
                continue
            deleted_prs = deleted_issues = 0
            container_kept = len(plan.keep)
            container_failed = 0
            for item in plan.delete:
                try:
                    target, full = resolve_target(cfg, incus, plan.name)
                    fresh = load_container(target, incus, full, raise_errors=True)
                    view = next((v for v in fresh.proposals if v.id == item.proposal), None)
                    if view is None or view.revision != item.revision:
                        kept += 1
                        container_kept += 1
                        warn_plain(
                            f"{plan.name}: kept {item.proposal}: changed since listing", stderr=True
                        )
                        continue
                    assert item.selection is not None
                    execute_delete(
                        target,
                        incus,
                        full,
                        plan_delete(fresh, item.proposal, item.selection),
                    )
                except (OutboxError, OutboxExecutionError, IncusError, OSError) as exc:
                    failed += 1
                    container_failed += 1
                    warn_plain(f"{plan.name}: failed {item.proposal}: {exc}", stderr=True)
                    continue
                cleared += 1
                if item.proposal.kind == "pr":
                    deleted_prs += 1
                else:
                    deleted_issues += 1
            summary = (
                f"{plan.name}: deleted {deleted_prs + deleted_issues} "
                f"({deleted_prs} PR, {deleted_issues} issue), "
                f"kept {container_kept}, failed {container_failed}."
            )
            if container_kept or container_failed:
                warn_plain(summary, stderr=True)
            else:
                info_plain(summary)
    summary = f"Cleared {cleared}, kept {kept}, failed {failed}."
    if kept or failed:
        warn_plain(summary, stderr=True)
        return 1
    success_plain(summary)
    return 0


def _attach_create_scopes(
    cfg: Config,
    incus: Incus,
    containers: Sequence[ContainerView],
    payload: dict[str, object],
    *,
    resolve: Callable[[str], tuple[Config, str]] | None = None,
) -> None:
    from jailbee.pr_flow import PR_LABEL_PREFIX, STACKED_LABEL_PREFIX, candidate_scopes
    from jailbee.pr_outbox import ManifestError, parse_manifest, scope_slug
    from jailbee.submodule_pr import SubmodulePrState, recorded_paths

    container_rows = payload.get("containers")
    if not isinstance(container_rows, list):
        return
    by_name = {c.name: c for c in containers}
    for row in container_rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        container = by_name.get(row["name"])
        proposals = row.get("proposals")
        if container is None or container.destroyed or not isinstance(proposals, list):
            continue  # a destroyed instance can neither push nor create a PR
        for proposal_row in proposals:
            if isinstance(proposal_row, dict) and proposal_row.get("state") == "awaiting-push":
                view = next(
                    (p for p in container.proposals if str(p.id) == proposal_row.get("id")), None
                )
                if view is not None and view.error is None and view.id.kind == "pr":
                    proposal_row["create_scope"] = {"kind": "source", "manifest": view.id.name}
        if not any(isinstance(p, dict) and p.get("state") == "awaiting-pr" for p in proposals):
            continue
        try:
            target_cfg, full_name = (
                resolve(container.name) if resolve else resolve_target(cfg, incus, container.name)
            )
            scopes = candidate_scopes(target_cfg, extra_paths=recorded_paths(incus, full_name))
            slugs = [(scope, scope_slug(scope)) for scope in scopes]
        except (OutboxError, OSError, RuntimeError, ValueError):
            continue
        views = {str(p.id): p for p in container.proposals}
        pr_store = next((s.as_dict() for s in container.stores if s.kind == "pr"), {})
        for proposal_row in proposals:
            if (
                not isinstance(proposal_row, dict)
                or proposal_row.get("state") != "awaiting-pr"
                or proposal_row.get("error") is not None
            ):
                continue
            view = views.get(proposal_row.get("id", ""))
            if view is None:
                continue
            try:
                manifest = parse_manifest(view.id.name, view.raw_text, pr_store)
            except ManifestError:
                continue
            matches = [scope for scope, slug in slugs if slug == manifest.repo]
            if len(matches) != 1:
                continue
            scope = matches[0]
            try:
                if scope.subpath is None:
                    recorded: str | int | None = None
                    for prefix in (PR_LABEL_PREFIX, STACKED_LABEL_PREFIX):
                        recorded = incus.config_get(full_name, prefix)
                        if recorded is not None:
                            break
                else:
                    recorded = SubmodulePrState(incus, full_name, scope.subpath).read().number
            except IncusError:
                continue
            if recorded is not None:
                proposal_row["state"] = "pending"
                continue
            if not any(
                action.kind == "description" and action.state == "pending"
                for action in view.actions
            ):
                continue
            proposal_row["create_scope"] = (
                {"kind": "submodule", "path": scope.subpath}
                if scope.subpath is not None
                else {"kind": "repo"}
            )


def show_overview(
    cfg: Config,
    incus: Incus,
    name: str | None,
    *,
    all_repos: bool,
    output: str,
) -> int:
    containers = discover(cfg, incus, name, all_repos=all_repos)
    if output == "json":
        payload = overview_json(containers)
        _attach_create_scopes(cfg, incus, containers, payload)
        print_lines((json.dumps(payload, ensure_ascii=True),))
    else:
        from rich.table import Table
        from rich.text import Text

        from jailbee.tui import console

        table = Table("Container", "Proposal", "State", "Actions / Note")
        for container in containers:
            label = container.name + (" (destroyed)" if container.destroyed else "")
            if not container.available or not container.proposals:
                table.add_row(
                    Text(safe_text(label)),
                    "",
                    "unavailable" if not container.available else "empty",
                    Text(safe_text(container.error or "No proposals")),
                )
            for proposal in container.proposals:
                table.add_row(
                    Text(safe_text(label)),
                    Text(str(proposal.id)),
                    proposal.state,
                    Text(safe_text(proposal.error or str(len(proposal.actions)))),
                )
            for snapshot in container.stores:
                for warning in snapshot.warnings:
                    table.add_row(
                        Text(safe_text(label)),
                        snapshot.kind,
                        "warning",
                        Text(safe_text(warning)),
                    )
                for rejected in snapshot.rejected:
                    table.add_row(
                        Text(safe_text(label)),
                        snapshot.kind,
                        "rejected",
                        Text(safe_text(rejected)),
                    )
        console.print(table)
    return 2 if any(not c.available for c in containers) else 0


def show_selected(
    cfg: Config,
    incus: Incus,
    name: str,
    proposal: ProposalId,
    *,
    output: str,
    color: bool | None = None,
) -> int:
    """Print one proposal; its Markdown bodies are laid out unless `render_width` says verbatim.

    The raw manifest that closes the table is always verbatim: it is the exact
    input, the thing to compare the rendered bodies against.
    """
    _, container, view = _selected(cfg, incus, name, proposal)
    if output == "json":
        print_lines((json.dumps(detail_json(container, view), ensure_ascii=True),))
        return 0
    width = render_width(color)

    def body(text: str | None, markdown: bool) -> list[str]:
        if not text:
            return []
        if markdown and width is not None:
            return render_markdown(text, width=width)
        return text.split("\n")

    lines = [f"{container.name}: {proposal} ({view.state})", f"Revision: {view.revision}"]
    if view.error:
        lines.append(view.error)
    if view.edit_block:
        lines.append(view.edit_block)
    for action in view.actions:
        lines.append(
            f"Action {action.index}: {action.kind} {action.repo} {action.target} [{action.state}]"
        )
        if action.title is not None:
            lines.append(f"Title: {action.title}")
        lines.extend(body(action.body, action.markdown))
        if action.receipt:
            lines.append(f"Receipt: {action.receipt}")
        for comment in action.comments:
            lines.append(f"Comment {comment.index}: {comment.label}")
            lines.extend(body(comment.text, True))
    for attachment in view.attachments:
        uses = ", ".join(
            f"action {use.action_index}"
            + (f" comment {use.comment_index}" if use.comment_index is not None else "")
            + f" line {use.line}"
            for use in attachment.uses
        )
        lines.append(
            f"Attachment {attachment.id}: {attachment.name} "
            f"({attachment.content_type}, {attachment.size} bytes)"
        )
        lines.append(f"SHA256: {attachment.sha256}; uses: {uses}")
    for upload in view.uploads:
        lines.append(
            f"Upload {upload.blob} to {upload.host}/{upload.repository_id}: "
            f"{upload.state}; URL: {upload.url or '-'}"
        )
    lines.extend(("Raw manifest:", view.raw_text))
    print_lines(lines, color=bool(color))
    return 0
