"""Repository-scoped inputs and dispatch for the web New container form."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import run_in_threadpool

from jailbee.config import ConfigError, load_repo_config
from jailbee.dashboard.commands import check_dashboard_command
from jailbee.dashboard.menus import host_branches, new_container_argv
from jailbee.dashboard.model import RepoGroup, RepoTarget
from jailbee.dashboard.notifications import new_entry_id
from jailbee.remote_ssh.router import RouteError
from jailbee.state_service.protocol import RunAction
from jailbee.web import auth_admin
from jailbee.web.actions import host_environment
from jailbee.web.deps import Context, RequireSession
from jailbee.web.state import StaleStateError

router = APIRouter(prefix="/api/repos/{prefix}/new-container")
_ADMISSION_TIMEOUT = 5.0
_MAX_PENDING_CREATIONS = 128

BranchInput = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)
]


class NewContainerInput(BaseModel):
    branch: BranchInput
    base: BranchInput


class BranchChoices(BaseModel):
    default_branch: str
    branches: tuple[str, ...]


class CreationAction(BaseModel):
    entry_id: int
    initiated: bool = False


async def _repository(ctx: Context, prefix: str) -> RepoGroup:
    if not ctx.scope.allows(prefix) or prefix in ctx.deps.action_policy.excluded_repos:
        raise HTTPException(404, "Unknown repository")
    snapshot = await ctx.snapshot()
    group = next((g for g in snapshot.groups if g.prefix == prefix), None) if snapshot else None
    if group is None or group.repo_root is None:
        raise HTTPException(404, "Unknown repository")
    return group


def _check_policy(ctx: Context, argv: list[str]) -> None:
    try:
        check_dashboard_command(
            argv,
            ctx.deps.action_policy.policy,
            transport="web",
            excluded_prefixes=ctx.scope.excluded,
        )
    except RouteError as exc:
        raise HTTPException(403, str(exc)) from exc


def _branch_choices(group: RepoGroup) -> BranchChoices:
    target = RepoTarget.of(group)
    assert target is not None
    cfg = load_repo_config(target.repo_root)
    return BranchChoices(default_branch=cfg.default_branch, branches=host_branches(group.repo_root))


@router.get("")
async def branch_choices(prefix: str, ctx: Context, _auth: RequireSession) -> BranchChoices:
    group = await _repository(ctx, prefix)
    await run_in_threadpool(_check_policy, ctx, ["new"])
    try:
        return await run_in_threadpool(_branch_choices, group)
    except (ConfigError, ValueError, OSError) as exc:
        raise HTTPException(409, "Could not read the repository's branches") from exc


@router.post("")
async def new_container(
    prefix: str, payload: NewContainerInput, ctx: Context, auth: RequireSession
) -> CreationAction:
    subscriber = ctx.hub.attach()
    try:
        group = await _repository(ctx, prefix)
        assert group.repo_root is not None
        # Like other remote actions, address the repository by its checked cwd,
        # not a --config path. The default autostart choice adds no options.
        target = RepoTarget(Path(group.repo_root), config_path=None)
        argv = new_container_argv(target, payload.branch, payload.base)[1:]
        await run_in_threadpool(_check_policy, ctx, argv)
        source = ctx.hub.source
        key = (prefix, payload.branch)
        entries = source.action_entries()
        pending = ctx.pending_creations.get(key)

        initiated = False
        for pending_key, (_, pending_id) in list(ctx.pending_creations.items()):
            if pending_id in entries or source.action_rejection(pending_id) is not None:
                del ctx.pending_creations[pending_key]
        if pending is not None and key not in ctx.pending_creations:
            base, entry_id = pending
            if entry_id in entries and base == payload.base:
                return CreationAction(entry_id=entry_id)
            pending = None
        active = next(
            (
                entry
                for entry in entries.values()
                if not entry.finished
                and entry.prefix == prefix
                and entry.target == payload.branch
                and entry.argv[:3] == ["new", "--background", "--"]
            ),
            None,
        )
        if pending is None and active is not None:
            if active.argv != argv:
                raise HTTPException(409, "This branch already has a creation in progress")
            return CreationAction(entry_id=active.entry_id)
        if pending is not None:
            base, entry_id = pending
            if base != payload.base:
                raise HTTPException(409, "This branch already has a creation awaiting admission")
        else:
            if len(ctx.pending_creations) >= _MAX_PENDING_CREATIONS:
                raise HTTPException(
                    503, "Too many creations are awaiting admission; check the action queue"
                )
            try:
                ctx.hub.require_current()
            except StaleStateError as exc:
                raise HTTPException(503, str(exc)) from exc
            entry_id = new_entry_id()
            request = RunAction(
                entry_id=entry_id,
                argv=argv,
                cwd=group.repo_root,
                target=payload.branch,
                origin=auth.session.device_name,
                transport="web",
                repo_root=group.repo_root,
                prefix=prefix,
                excluded_prefixes=sorted(ctx.scope.excluded),
                environment=host_environment(),
                owner_id=source.dashboard_id,
            )
            try:
                source.run_action(request)
            except (RuntimeError, OSError) as exc:
                raise HTTPException(503, "Could not reach the dashboard runner") from exc
            ctx.pending_creations[key] = (payload.base, entry_id)
            initiated = True
            await run_in_threadpool(
                auth_admin.record_event,
                ctx.deps.engine,
                "action_run",
                clock=ctx.deps.clock,
                device_name=auth.session.device_name,
                source=" ".join(argv),
            )
        # A send is not admission. Keep the ID on timeout so even a retry
        # after a fast completion receives the original result.
        async with asyncio.timeout(_ADMISSION_TIMEOUT):
            while entry_id not in source.action_entries():
                if reason := source.action_rejection(entry_id):
                    raise HTTPException(409, reason)
                await subscriber.wait()
        if ctx.pending_creations.get(key) == (payload.base, entry_id):
            del ctx.pending_creations[key]
        return CreationAction(entry_id=entry_id, initiated=initiated)
    except TimeoutError as exc:
        raise HTTPException(504, "Creation could not be confirmed; check the action queue") from exc
    finally:
        ctx.hub.detach(subscriber)
