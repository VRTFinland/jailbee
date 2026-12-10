"""The orchestration grant editor as data: what a dashboard shows and which command an edit runs.

The terminal dashboard's Orchestration picker (`tui.session.open_orchestration`)
is the reference: the same rows, offered under the same gates, and every edit
runs the same `jailbee orchestrate ...` command its picker runs. The web
dashboard draws :func:`editor_view` as a dialog and turns each change the
browser sends into a command with :func:`edit_argv`, which re-checks the
remote policy bounds on the server: a browser can ask for anything, so a
widening the session may not grant is refused here before the CLI (which
checks again) ever runs.

Frontend-agnostic: no Textual, no web server imports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from jailbee.dashboard import actions as dact
from jailbee.dashboard.commands import check_dashboard_command, permitted
from jailbee.orchestration.grant import CheckpointAction
from jailbee.remote_ssh.router import RouteError

if TYPE_CHECKING:
    from jailbee.config.models_remote import RemotePolicy
    from jailbee.dashboard.commands import Transport
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration.view import GrantView
    from jailbee.remote_ssh.orchestration_policy import GrantBound

# The operations an orchestrator may be allowed beyond its spawn/message baseline.
TOGGLE_OPERATIONS = ("import", "refresh", "restart", "stop", "destroy")
# Publish issue kinds, in the order the editor lists them.
PUBLISH_ISSUE_KINDS = (
    "create",
    "edit",
    "comment",
    "comment_edit",
    "labels",
    "state",
    "assign_self",
    "assign",
    "sub_issue",
    "dependency",
)
PROJECT_ACTIONS = ("add", "set", "remove")

EditKind = Literal[
    "grant",
    "limit",
    "operation",
    "loose",
    "mount",
    "egress",
    "runner",
    "checkpoint",
    "publish_issues",
    "publish_project",
    "publish_foreign",
    "publish_prs",
    "publish_pr_reviews",
    "publish_pr_comment_edits",
    "publish_rate",
    "save_profile",
    "revoke",
    "adopt",
    "release",
]


class GrantEditError(ValueError):
    """An edit the session may not make, or one that no longer applies; the text says why."""


class GrantEdit(BaseModel):
    """One change asked for in the editor: the desired value, never a toggle.

    ``name`` is the operation, mount kind, profile, board or child the edit
    concerns; ``on`` the wanted state of a switch; ``items`` a whole new list
    (egress hosts, issue kinds, board actions); ``text`` a typed answer
    (foreign issue rights); ``value`` a number. A runner edit with no
    ``agent`` inherits the repository default.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: EditKind
    name: str | None = Field(default=None, max_length=256)
    on: bool | None = None
    value: int | None = None
    items: list[str] | None = Field(default=None, max_length=256)
    text: str | None = Field(default=None, max_length=4096)
    force: bool = False
    agent: str | None = Field(default=None, max_length=64)
    profile: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=128)
    checkpoint: CheckpointAction | None = None


def publish_widening_permitted(
    container: str, right: str, policy: RemotePolicy | None, *, transport: Transport
) -> bool:
    """Whether a session may add publish ``right``: it could publish that by hand.

    Mirrors the CLI's remote check (`orchestrate grant` remotely refuses a new
    publish right the session's own policy would not let it publish); always
    true locally.
    """
    argv = {
        "issues": ["issue", "apply", container],
        "prs": ["pr", "push", container, "--source-manifest", "publish.json"],
        "reviews": ["review", "apply", container],
    }[right]
    return permitted(argv, policy, transport=transport)


def publish_rate_raise_permitted(
    container: str, grant: GrantView, policy: RemotePolicy | None, *, transport: Transport
) -> bool:
    """Whether a higher rate passes the CLI's remote check: every held right is publishable."""
    held = []
    if (
        grant.publish_issues
        or grant.publish_projects
        or (grant.publish_foreign_repos and grant.publish_foreign_actions)
    ):
        held.append("issues")
    if grant.publish_prs:
        held.append("prs")
    if grant.publish_pr_reviews:
        held.append("reviews")
    return all(
        publish_widening_permitted(container, right, policy, transport=transport) for right in held
    )


def mount_kinds(group: RepoGroup, info: ContainerInfo) -> tuple[str, ...]:
    """The optional-mount kinds a grant may name for ``info``."""
    return info.configured_mounts or group.optional_mounts


def bound_for(
    group: RepoGroup, info: ContainerInfo, policy: RemotePolicy | None, *, transport: Transport
) -> GrantBound | None:
    """The most a remote session may grant children (None: locally, no bound)."""
    if transport == "none" or policy is None:
        return None
    from jailbee.remote_ssh.orchestration_policy import grant_bound, rights_from_info

    return grant_bound(policy, mount_kinds(group, info), rights_from_info(info))


def _refusal(argv: list[str], policy: RemotePolicy | None, transport: Transport) -> str | None:
    try:
        check_dashboard_command(argv, policy, transport=transport)
    except RouteError as exc:
        return str(exc)
    return None


def _children(group: RepoGroup, name: str) -> list[ContainerInfo]:
    return [r for r in group.containers if r.child is not None and r.child.orchestrator == name]


def _inherited_runner(group: RepoGroup) -> str:
    inherited = group.default_runner or "agent default"
    if group.default_runner_source:
        inherited += f" from {group.default_runner_source}"
    return inherited


def runner_choices(group: RepoGroup) -> list[dict[str, Any]]:
    """The runner picker's choices, as the terminal lists them."""
    from jailbee.orchestration.runner_model import RUNNER_TIERS

    choices: list[dict[str, Any]] = [
        {"label": f"Inherit ({_inherited_runner(group)})", "agent": None},
        {"label": "claude (agent default)", "agent": "claude", "profile": None, "model": None},
    ]
    choices += [
        {"label": f"claude {tier}", "agent": "claude", "profile": None, "model": tier}
        for tier in RUNNER_TIERS
    ]
    for profile in group.runner_profiles:
        choices.append(
            {
                "label": f"claude-jb -P {profile} (profile default)",
                "agent": "claude-jb",
                "profile": profile,
                "model": None,
            }
        )
        choices += [
            {
                "label": f"claude-jb -P {profile} {tier}",
                "agent": "claude-jb",
                "profile": profile,
                "model": tier,
            }
            for tier in RUNNER_TIERS
        ]
    return choices


class CheckpointRow(TypedDict):
    effective: CheckpointAction
    override: CheckpointAction | None
    default: CheckpointAction
    source: Literal["repo-default", "override"]


def checkpoint_rows(
    group: RepoGroup, grant: GrantView
) -> dict[Literal["children", "self"], CheckpointRow]:
    """The two independent checkpoint settings shared by both dashboard editors."""

    def row(default: CheckpointAction, override: CheckpointAction | None) -> CheckpointRow:
        return {
            "effective": override if override is not None else default,
            "override": override,
            "default": default,
            "source": "override" if override is not None else "repo-default",
        }

    return {
        "children": row(group.checkpoint_action, grant.checkpoint_action),
        "self": row(group.checkpoint_self_action, grant.checkpoint_self_action),
    }


def editor_view(
    group: RepoGroup, info: ContainerInfo, policy: RemotePolicy | None, *, transport: Transport
) -> dict[str, Any] | None:
    """The editor's rows for ``info``; None when orchestration is not offered for it.

    Each row is present exactly when the terminal picker shows it. A switch
    that would widen the grant past the session's bound carries
    ``can_enable: false``: turning a field off narrows, so it is always
    offered.
    """
    from jailbee.dashboard.details import orchestration_summary

    name = info.name
    if not dact.orchestration_offered(info, policy, transport=transport, rows=group.containers):
        return None
    grant = info.grant
    editable = dact.orchestration_grant_permitted(info, policy, transport=transport)
    view: dict[str, Any] = {
        "name": name,
        "display_name": info.display_name,
        "detail": list(orchestration_summary(info)),
        "granted": grant is not None,
        "editable": editable,
        "unavailable": None
        if editable
        else _refusal(dact.orchestrate_grant_argv(name), policy, transport),
        "profiles": list(group.orchestration_profiles) if editable else [],
        "grant": None,
        "save_profile": False,
        "revoke": False,
        "adopt": [],
        "release": [],
        "checkpoint": checkpoint_rows(group, grant) if grant is not None else None,
    }
    if grant is not None and editable:
        view["grant"] = _grant_rows(group, info, grant, policy, transport=transport)
    if grant is not None:
        view["save_profile"] = permitted(
            dact.orchestrate_profile_save_argv(name, "x"), policy, transport=transport
        )
        view["existing_profiles"] = list(group.orchestration_profiles)
        view["revoke"] = permitted(dact.orchestrate_revoke_argv(name), policy, transport=transport)
        view["adopt"] = [
            {"name": r.name, "label": r.display_name}
            for r in dact.adoptable_rows(group.containers, name)
            if permitted(dact.orchestrate_adopt_argv(name, r.name), policy, transport=transport)
        ]
        view["release"] = [
            {"name": r.name, "label": r.display_name}
            for r in _children(group, name)
            if permitted(dact.orchestrate_release_argv(r.name), policy, transport=transport)
        ]
    return view


def _grant_rows(
    group: RepoGroup,
    info: ContainerInfo,
    grant: GrantView,
    policy: RemotePolicy | None,
    *,
    transport: Transport,
) -> dict[str, Any]:
    name = info.name
    bound = bound_for(group, info, policy, transport=transport)
    rows: dict[str, Any] = {
        "limit": grant.limit,
        "operations": [{"name": op, "on": op in grant.operations} for op in TOGGLE_OPERATIONS],
        "loose": None,
        "mounts": [],
        "egress": list(grant.egress),
        "runner": {
            "current": grant.default_runner,
            "label": grant.default_runner or f"inherit ({_inherited_runner(group)})",
            "choices": runner_choices(group),
        },
    }
    if grant.loose or bound is None or bound.loose:
        rows["loose"] = {"on": grant.loose}
    for kind in mount_kinds(group, info):
        if kind not in grant.mounts and bound is not None and kind not in bound.mounts:
            continue
        rows["mounts"].append({"name": kind, "on": kind in grant.mounts})

    def widen(right: str) -> bool:
        return publish_widening_permitted(name, right, policy, transport=transport)

    issues_ok = widen("issues")
    publish: dict[str, Any] = {
        "issues": None,
        "projects": None,
        "foreign": None,
        "prs": None,
        "pr_reviews": None,
        "pr_comment_edits": None,
        "rate": {
            "value": grant.publish_rate,
            "can_raise": publish_rate_raise_permitted(name, grant, policy, transport=transport),
        },
    }
    if grant.publish_issues or issues_ok:
        kinds = []
        for kind in PUBLISH_ISSUE_KINDS:
            if kind not in grant.publish_issues and not issues_ok:
                continue
            implied = (
                kind == "assign_self"
                and kind not in grant.publish_issues
                and "assign" in grant.publish_issues
            )
            kinds.append({"name": kind, "on": kind in grant.publish_issues, "implied": implied})
        publish["issues"] = kinds
    if grant.publish_projects or issues_ok:
        publish["projects"] = {
            "boards": [
                {
                    "board": board,
                    "actions": [
                        {
                            "name": action,
                            "on": action in actions,
                            "implied": action == "add"
                            and action not in actions
                            and "set" in actions,
                        }
                        for action in PROJECT_ACTIONS
                        if action in actions or issues_ok
                    ],
                }
                for board, actions in grant.publish_projects
            ],
            "can_add": issues_ok,
            "default_board": group.default_project
            if group.default_project
            and group.default_project.casefold() not in dict(grant.publish_projects)
            else None,
        }
    if grant.publish_foreign_repos or issues_ok:
        text = ""
        if grant.publish_foreign_repos:
            text = (
                f"{', '.join(grant.publish_foreign_repos)}: "
                f"{', '.join(grant.publish_foreign_actions)}"
            )
        publish["foreign"] = {"text": text}
    if grant.publish_prs or widen("prs"):
        publish["prs"] = {"on": grant.publish_prs}
    if grant.publish_pr_reviews or widen("reviews"):
        publish["pr_reviews"] = {"on": grant.publish_pr_reviews}
    if grant.publish_pr_comment_edits or (grant.publish_pr_reviews and widen("reviews")):
        publish["pr_comment_edits"] = {"on": grant.publish_pr_comment_edits}
    rows["publish"] = publish
    return rows


def edit_argv(
    group: RepoGroup,
    info: ContainerInfo,
    edit: GrantEdit,
    policy: RemotePolicy | None,
    *,
    transport: Transport,
) -> list[str]:
    """The `jailbee orchestrate ...` command ``edit`` runs, as the terminal editor builds it.

    Raises :class:`GrantEditError` when the editor would not offer the edit: the
    container is not an orchestration candidate, the command is refused by
    policy, or the edit widens the grant past what this session may grant
    (`remote.<transport>.orchestration`, its network/mount unlocks, and the
    session's own publish permission).
    """
    name = info.name
    if not dact.orchestration_offered(info, policy, transport=transport, rows=group.containers):
        raise GrantEditError("Orchestration is not available for this container")
    grant = info.grant
    if edit.kind in ("save_profile", "revoke", "adopt", "release"):
        if grant is None:
            raise GrantEditError("Orchestration is not granted for this container")
        argv = _lifecycle_argv(group, name, edit)
    elif edit.kind == "grant":
        if edit.name is not None and edit.name not in group.orchestration_profiles:
            raise GrantEditError(f"Unknown orchestration profile '{edit.name}'")
        argv = dact.orchestrate_grant_argv(name, profile=edit.name)
    else:
        if grant is None:
            raise GrantEditError("Orchestration is not granted for this container")
        argv = _field_argv(group, info, grant, edit, policy, transport=transport)
    refusal = _refusal(argv, policy, transport)
    if refusal is not None:
        raise GrantEditError(refusal)
    return argv


def _lifecycle_argv(group: RepoGroup, name: str, edit: GrantEdit) -> list[str]:
    if edit.kind == "revoke":
        return dact.orchestrate_revoke_argv(name)
    if edit.kind == "save_profile":
        from jailbee.config.models_orchestration import PROFILE_NAME_RE

        profile = edit.name or ""
        if not PROFILE_NAME_RE.fullmatch(profile):
            raise GrantEditError(
                f"invalid profile name '{profile}': use lowercase letters, digits and dashes, "
                "starting with a letter"
            )
        if profile in group.orchestration_profiles and not edit.force:
            raise GrantEditError(f"Profile '{profile}' exists; confirm to replace it")
        return dact.orchestrate_profile_save_argv(
            name, profile, force=profile in group.orchestration_profiles
        )
    child = edit.name or ""
    if edit.kind == "adopt":
        if child not in {r.name for r in dact.adoptable_rows(group.containers, name)}:
            raise GrantEditError(f"'{child}' cannot be adopted")
        return dact.orchestrate_adopt_argv(name, child)
    if child not in {r.name for r in _children(group, name)}:
        raise GrantEditError(f"'{child}' is not a child of this orchestrator")
    return dact.orchestrate_release_argv(child)


def _need(value: Any, what: str) -> Any:
    if value is None:
        raise GrantEditError(f"Missing {what}")
    return value


def _field_argv(
    group: RepoGroup,
    info: ContainerInfo,
    grant: GrantView,
    edit: GrantEdit,
    policy: RemotePolicy | None,
    *,
    transport: Transport,
) -> list[str]:
    name = info.name
    bound = bound_for(group, info, policy, transport=transport)
    beyond = "is beyond what this session may grant"

    def widen(right: str) -> bool:
        return publish_widening_permitted(name, right, policy, transport=transport)

    kind = edit.kind
    if kind == "limit":
        limit = _need(edit.value, "children limit")
        if not 1 <= limit <= 64:
            raise GrantEditError("Children limit must be 1-64")
        return dact.orchestrate_grant_argv(name, children=limit)
    if kind == "operation":
        op = _need(edit.name, "operation")
        if op not in TOGGLE_OPERATIONS:
            raise GrantEditError(f"Unknown operation '{op}'")
        on = _need(edit.on, "state")
        return (
            dact.orchestrate_grant_argv(name, allow=(op,))
            if on
            else dact.orchestrate_grant_argv(name, deny=(op,))
        )
    if kind == "loose":
        on = _need(edit.on, "state")
        if on and not grant.loose and bound is not None and not bound.loose:
            raise GrantEditError(f"Loose for children {beyond}")
        return dact.orchestrate_grant_argv(name, loose=on)
    if kind == "mount":
        mount = _need(edit.name, "mount kind")
        on = _need(edit.on, "state")
        if mount not in mount_kinds(group, info) and mount not in grant.mounts:
            raise GrantEditError(f"Unknown mount kind '{mount}'")
        if on and mount not in grant.mounts and bound is not None and mount not in bound.mounts:
            raise GrantEditError(f"Mount '{mount}' {beyond}")
        current = list(grant.mounts)
        new = [*current, mount] if on and mount not in current else current
        if not on:
            new = [m for m in current if m != mount]
        return dact.orchestrate_grant_argv(name, mounts=tuple(new))
    if kind == "egress":
        from jailbee.orchestration.grant import egress_covered

        hosts = tuple(h for item in _need(edit.items, "egress hosts") for h in item.split() if h)
        if bound is not None and bound.egress is not None:
            for host in hosts:
                if not egress_covered(host, bound.egress) and not egress_covered(
                    host, grant.egress
                ):
                    raise GrantEditError(f"Egress '{host}' {beyond}")
        return dact.orchestrate_grant_argv(name, egress=hosts)
    if kind == "checkpoint":
        if (
            edit.name != "children" and edit.name != "self"
        ) or "checkpoint" not in edit.model_fields_set:
            raise GrantEditError("Checkpoint edits need a target and an explicit value")
        return dact.orchestrate_checkpoint_argv(
            name, "self" if edit.name == "self" else "children", edit.checkpoint
        )
    if kind == "runner":
        if edit.agent is None:
            return dact.orchestrate_grant_argv(name, clear_runner=True)
        from pydantic import ValidationError

        from jailbee.orchestration.runner_model import Runner

        try:
            runner = Runner.model_validate(
                {"agent": edit.agent, "profile": edit.profile, "model": edit.model}
            )
        except ValidationError as e:
            raise GrantEditError(f"Invalid runner: {e.errors()[0]['msg']}") from e
        return dact.orchestrate_grant_argv(name, runner=runner)
    if kind == "publish_issues":
        kinds = tuple(sorted(set(_need(edit.items, "issue kinds"))))
        unknown = [k for k in kinds if k not in PUBLISH_ISSUE_KINDS]
        if unknown:
            raise GrantEditError(f"Unknown issue action '{unknown[0]}'")
        if set(kinds) - set(grant.publish_issues) and not widen("issues"):
            raise GrantEditError("Adding issue rights needs issue publish permission")
        return dact.orchestrate_grant_argv(name, publish_issues=kinds)
    if kind == "publish_project":
        from jailbee.issue_manifest import valid_project

        board = _need(edit.name, "project board").casefold()
        if not valid_project(board):
            raise GrantEditError("Project must be a valid owner/number")
        actions = tuple(sorted(set(_need(edit.items, "board actions"))))
        unknown = [a for a in actions if a not in PROJECT_ACTIONS]
        if unknown:
            raise GrantEditError(f"Unknown project action '{unknown[0]}'")
        held = set(dict(grant.publish_projects).get(board, ()))
        if set(actions) - held and not widen("issues"):
            raise GrantEditError("Adding project rights needs issue publish permission")
        return dact.orchestrate_grant_argv(name, publish_project=(board, actions))
    if kind == "publish_foreign":
        try:
            repos, kinds = dact.parse_foreign_issue_answer(edit.text or "")
        except ValueError as e:
            raise GrantEditError(str(e)) from e
        pairs = {(r, k) for r in grant.publish_foreign_repos for k in grant.publish_foreign_actions}
        if {(r, k) for r in repos for k in kinds} - pairs and not widen("issues"):
            raise GrantEditError("Adding foreign issue rights needs issue publish permission")
        return dact.orchestrate_grant_argv(name, publish_foreign=(repos, kinds))
    if kind in ("publish_prs", "publish_pr_reviews", "publish_pr_comment_edits"):
        on = _need(edit.on, "state")
        held_right = {
            "publish_prs": grant.publish_prs,
            "publish_pr_reviews": grant.publish_pr_reviews,
            "publish_pr_comment_edits": grant.publish_pr_comment_edits,
        }[kind]
        right = "prs" if kind == "publish_prs" else "reviews"
        if on and not held_right and not widen(right):
            raise GrantEditError("Adding this publish right needs manual publish permission")
        if kind == "publish_prs":
            return dact.orchestrate_grant_argv(name, publish_prs=on)
        if kind == "publish_pr_reviews":
            return dact.orchestrate_grant_argv(name, publish_pr_reviews=on)
        return dact.orchestrate_grant_argv(name, publish_pr_comment_edits=on)
    if kind == "publish_rate":
        rate = _need(edit.value, "publish rate")
        if not 1 <= rate <= 500:
            raise GrantEditError("Publish rate must be 1-500")
        if rate > grant.publish_rate and not publish_rate_raise_permitted(
            name, grant, policy, transport=transport
        ):
            raise GrantEditError(
                "Raising the publish rate needs manual publish permission in this session"
            )
        return dact.orchestrate_grant_argv(name, publish_rate=rate)
    raise GrantEditError(f"Unknown edit '{kind}'")
