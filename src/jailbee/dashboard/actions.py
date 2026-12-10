"""Terminal-dashboard entries for existing `jailbee` verbs: argv, gating, questions.

The repo menu gains `apply`, `doctor`, `disk-usage` and `prune`; the container
menu gains the autostart run, snapshots and optional mounts. Everything here
is pure. `jailbee.dashboard.tui.session` wires it into `DashboardSession`, and every command runs as
a real `jailbee` child, so the CLI stays the one place that validates a tag, a
mount kind or a restart. This module only decides which entries a row offers
and which argv each one runs.

Visibility follows the remote-SSH policy exactly. An entry is offered only
when `dashboard.commands.permitted` accepts the argv shape it will run, and
the spawn re-checks the real argv anyway. Locally (`transport` is `none`) the
policy is never consulted.

Must not import `jailbee.dashboard.tui`, which imports this module.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import takewhile
from typing import TYPE_CHECKING, Literal

from jailbee.dashboard.commands import Transport, insert_options_before_separator, permitted
from jailbee.dashboard.overlays import Picker, PickerEntry, TextPrompt

if TYPE_CHECKING:
    from jailbee.orchestration.grant import CheckpointAction
    from jailbee.config.models_remote import RemotePolicy
    from jailbee.dashboard.model import RepoAdvisory, RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration.runner_model import Runner

Leaf = tuple[str, str]
"""A menu entry, ``(label, verb)``. The verbs below are handled by `run()` itself."""

REPO_APPLY = "apply"
REPO_DOCTOR = "doctor"
REPO_DISK_USAGE = "disk-usage"
REPO_PRUNE = "prune"
REPO_BASE_BUILD = "base-build"
REPO_DISMISS_ADVISORIES = "dismiss-advisories"
REPO_UPGRADE_ALL = "upgrade-all"
REPO_SENT = "sent"
REPO_REMOVE = "repo-remove"
REPO_AGENT = "agent"


def repo_remove_argv(prefix: str) -> list[str]:
    return ["repo", "rm", prefix]


def agent_use_argv() -> list[str]:
    """`jailbee agent use`, no argument: its profile and tier questions are the picker."""
    return ["agent", "use"]


def container_agent_argv(name: str) -> list[str]:
    """The same picker for one container, with a "repo default" row first."""
    return ["agent", "use", "--container", name]


def agent_window_argv(name: str) -> list[str]:
    return ["agent", "open", name]


def agent_restart_argv(name: str) -> list[str]:
    """The restart command owns the destructive session picker and confirmation."""
    return ["agent", "restart", name]


def agent_close_argv(name: str) -> list[str]:
    """`jailbee agent close`, no session: its pick and confirmation are the dialogs."""
    return ["agent", "close", name]


DIAGNOSTICS_LABEL = "Diagnostics →"

APPLY_RESTART = "restart"
APPLY_NO_RESTART = "no-restart"


def apply_argv(*, no_restart: bool) -> list[str]:
    """`jailbee apply`, never with `--yes`: its restart question is the user's.

    That question is also why it runs in the foreground: `apply` asks before
    restarting a container or its dockerd, and only a terminal can answer.
    """
    return ["apply", *(["--no-restart"] if no_restart else [])]


def base_build_argv() -> list[str]:
    """`jailbee base build`: long-running, so it runs in the foreground terminal."""
    return ["base", "build"]


def upgrade_all_argv() -> list[str]:
    """`jailbee upgrade`: every repo's owed base build and apply."""
    return ["upgrade"]


def doctor_argv() -> list[str]:
    return ["doctor"]


def disk_usage_argv() -> list[str]:
    return ["disk-usage"]


def prune_argv() -> list[str]:
    """`jailbee prune` without `--yes-to-all`: its per-container questions confirm it."""
    return ["prune"]


@dataclass(frozen=True)
class RepoExtras:
    """The repo-menu entries this module adds, already filtered by the SSH policy.

    ``diagnostics`` lands in the ``Diagnostics →`` submenu by verb (see
    ``menus._REPOSITORY_GROUPS``), omitted when empty; a new diagnostics leaf
    needs its verb added there.
    """

    apply: Leaf | None
    diagnostics: tuple[Leaf, ...]
    prune: Leaf | None


def repo_extras(
    ssh_policy: RemotePolicy | None, *, transport: Transport, keep_refused: bool = False
) -> RepoExtras:
    """What an actionable repo's menu adds; each entry hidden when its command would be refused.

    ``keep_refused`` keeps the refused entries too, for a caller that shows
    them disabled (the web menus check each leaf itself afterwards).
    """

    def offer(leaf: Leaf, argv: list[str]) -> Leaf | None:
        return leaf if keep_refused or permitted(argv, ssh_policy, transport=transport) else None

    diagnostics = (
        offer(("Doctor", REPO_DOCTOR), doctor_argv()),
        offer(("Disk usage", REPO_DISK_USAGE), disk_usage_argv()),
    )
    return RepoExtras(
        apply=offer(("Apply config…", REPO_APPLY), apply_argv(no_restart=False)),
        diagnostics=tuple(leaf for leaf in diagnostics if leaf is not None),
        prune=offer(("Prune stale containers…", REPO_PRUNE), prune_argv()),
    )


def apply_picker(prefix: str) -> Picker:
    """Whether `apply` may restart what it changes. Esc runs nothing."""
    return Picker(
        "repo-apply",
        f"Apply config — {prefix}",
        (
            PickerEntry("Apply (asks before restarting anything)", APPLY_RESTART),
            PickerEntry("Apply without restarting (--no-restart)", APPLY_NO_RESTART),
        ),
        target=prefix,
    )


def upgrade_all_picker(prefix: str, builds: int, applies: int) -> Picker:
    """Confirm `jb upgrade`, which can build images in many repos. Esc runs nothing."""
    return Picker(
        "repo-upgrade-all",
        "Upgrade all repos",
        (PickerEntry("Run jb upgrade", "yes"), PickerEntry("Cancel", "no")),
        target=prefix,
        detail=(
            f"base build in {builds} repo(s), apply in {applies} repo(s)",
            "Image builds can take a long time. Nothing is restarted.",
        ),
    )


def dismiss_picker(prefix: str, advisories: Sequence[RepoAdvisory]) -> Picker:
    """Which of a repo's notices to dismiss; the entry value is the advisory key."""
    return Picker(
        "repo-dismiss-advisory",
        f"Dismiss notice — {prefix}",
        tuple(PickerEntry(a.summary, a.key) for a in advisories),
        target=prefix,
    )


def addressed(argv: Sequence[str], flags: Sequence[str], *, transport: Transport) -> list[str]:
    """``argv`` pointed at its repo: ``flags`` (``--config``) go before any ``--``.

    Remote commands cannot take host config paths. Local commands receive them
    only when their resolved leaf declares the option.
    """
    if transport != "none" or not flags:
        return list(argv)
    from jailbee.remote_ssh.router import RouteError, command_leaf

    try:
        _, command = command_leaf(argv)
    except RouteError:
        return list(argv)
    if not any("--config" in param.opts for param in command.params):
        return list(argv)
    return insert_options_before_separator(list(argv), flags)


def command_label(argv: Sequence[str]) -> str:
    """The words of ``argv`` up to its first option or ``--``, for an exit notice."""
    return " ".join(takewhile(lambda word: not word.startswith("-"), argv))


AUTOSTART_RERUN = "autostart-rerun"


CUSTOM_SERVICES = "\x00custom"


def autostart_choice_entries(group: RepoGroup) -> tuple[PickerEntry, ...]:
    default = group.autostart_default_profile or "all"
    names = (default, *(name for name in group.autostart_profiles if name != default))
    return (
        *(PickerEntry(f"{name}  (default)" if name == default else name, name) for name in names),
        *((PickerEntry("Custom services…", CUSTOM_SERVICES),) if group.autostart_services else ()),
    )


def autostart_service_entries(
    group: RepoGroup, checked: Sequence[str] = ()
) -> tuple[PickerEntry, ...]:
    """The custom-services toggle rows: Done, then one checkbox row per service."""

    def label(name: str) -> str:
        text = f"[{'x' if name in checked else ' '}] {name}"
        description = group.service_descriptions.get(name)
        return f"{text} — {description}" if description else text

    return (
        PickerEntry("Done", "\x00done"),
        *(PickerEntry(label(name), name) for name in group.autostart_services),
    )


def autostart_choice_args(
    group: RepoGroup, *, profile: str | None, services: Sequence[str] | None, creating: bool
) -> list[str]:
    args: list[str] = []
    if profile is not None and not (
        creating and profile == (group.autostart_default_profile or "all") and services is None
    ):
        args.extend(("--autostart-profile", profile))
        if not creating and services is None:
            args.append("--reset-services")
    if services is not None:
        args.extend(("--services", ",".join(services)))
    return args


AUTOSTART_STATUS = "autostart-status"
AUTOSTART_CANCEL = "autostart-cancel"
AUTOSTART_PROFILE = "autostart-profile"
# A web prompt-command leaf's verb: this prefix, then the terminal verb it
# stands for where there is one (``extra:autostart-profile``), see
# `container_prompt_commands`.
PROMPT_COMMAND_PREFIX = "extra:"
SNAPSHOTS = "snapshots"
MOUNTS = "mounts"
SERVICES = "services"
ORCHESTRATION = "orchestration"
CONTAINER_AGENT = "container-agent"
AGENT_WINDOW = "agent-window"
AGENT_CLOSE = "agent-close"
AGENT_RESTART = "agent-restart"
AGENT_RESTART_AS = "agent-restart-as"
CONTAINER_VERBS = frozenset(
    {
        CONTAINER_AGENT,
        AGENT_WINDOW,
        AGENT_CLOSE,
        AGENT_RESTART,
        AGENT_RESTART_AS,
        AUTOSTART_RERUN,
        AUTOSTART_STATUS,
        AUTOSTART_CANCEL,
        SNAPSHOTS,
        MOUNTS,
        SERVICES,
        ORCHESTRATION,
    }
)

SNAPSHOT_FIELDS = "name,created"

# States in which a container exists to snapshot or to give a disk device; a
# mid-creation background row ("—") has no instance yet.
_EXISTING_STATES = frozenset({"Running", "Stopped"})


def service_ls_argv(name: str) -> list[str]:
    return ["service", "ls", name, "--json"]


def service_op_argv(op: str, name: str, service: str) -> list[str]:
    return ["service", op, name, service]


def service_logs_argv(name: str, service: str) -> list[str]:
    return ["service", "logs", name, service, "-n", "200"]


@dataclass(frozen=True)
class ServiceRow:
    name: str
    state: str
    description: str = ""


def parse_service_rows(stdout: str) -> tuple[ServiceRow, ...]:
    try:
        data = json.loads(stdout)
        if not isinstance(data, list):
            raise ValueError
        rows = []
        seen: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                raise ValueError
            name, state = item.get("name"), item.get("state")
            if (
                not isinstance(name, str)
                or not name
                or not name.isprintable()
                or name in seen
                or state not in ("ready", "starting", "stopped", "failed", "exited", "unhealthy")
                or not all(
                    k in item and (item[k] is None or isinstance(item[k], str))
                    for k in ("window", "since")
                )
                or not isinstance(item.get("detail"), str)
            ):
                raise ValueError
            seen.add(name)
            description = item.get("description")
            rows.append(
                ServiceRow(
                    name,
                    state,
                    " ".join(description.split()) if isinstance(description, str) else "",
                )
            )
        return tuple(rows)
    except (ValueError, TypeError) as exc:
        raise ValueError("unexpected output from 'jailbee service ls'") from exc


def services_picker(container: str, rows: Sequence[ServiceRow]) -> Picker:
    return Picker(
        "container-services",
        f"Services — {container}",
        tuple(
            PickerEntry(
                f"{r.name}  ({r.state})" + (f" — {r.description}" if r.description else ""),
                str(i),
            )
            for i, r in enumerate(rows)
        ),
        target=container,
        carry=tuple(json.dumps([r.name, r.state]) for r in rows),
    )


def service_action_picker(container: str, service: str, state: str) -> Picker:
    ops: tuple[str, ...] = (
        ("stop", "restart") if state in ("ready", "starting", "unhealthy") else ("start",)
    )
    ops += ("refresh", "logs")
    return Picker(
        "container-service-action",
        f"Service {service} — {container}",
        tuple(PickerEntry(op.title() + ("…" if op == "refresh" else ""), op) for op in ops),
        target=container,
        carry=(service,),
    )


def autostart_list_argv(name: str) -> list[str]:
    return ["autostart", "run", name, "--list", "--json"]


def autostart_rerun_argv(
    name: str,
    *,
    stages: Sequence[str] = (),
    steps: Sequence[str] = (),
    failed: bool = False,
    trigger: str | None = None,
) -> list[str]:
    argv = ["autostart", "run", name]
    for stage in stages:
        argv += ["--stage", stage]
    for step in steps:
        argv += ["--step", step]
    if failed:
        argv.append("--failed")
    if trigger is not None:
        argv += ["--trigger", trigger]
    return argv


@dataclass(frozen=True)
class RerunStep:
    step: str
    state: str | None
    at: str | None


@dataclass(frozen=True)
class RerunRow:
    trigger: str
    stage: str
    state: str | None
    at: str | None
    steps: tuple[RerunStep, ...]


class RerunLoadError(ValueError):
    """The public autostart listing could not be loaded."""


def parse_rerun_rows(stdout: str) -> tuple[RerunRow, ...]:
    """Validate the public stage/steps JSON, including identities and outcome types."""
    from datetime import datetime

    def bad() -> RerunLoadError:
        return RerunLoadError("unexpected output from 'jailbee autostart run --list'")

    def name(value: object) -> str:
        if not isinstance(value, str) or not value or not value.isprintable():
            raise bad()
        return value

    def outcome(value: dict[str, object]) -> tuple[str | None, str | None]:
        if "state" not in value or "at" not in value:
            raise bad()
        state, at = value["state"], value["at"]
        if state is None and at is None:
            return None, None
        if not isinstance(state, str) or state not in ("start", "ok", "fail"):
            raise bad()
        if not isinstance(at, str):
            raise bad()
        try:
            datetime.fromisoformat(at)
        except ValueError as exc:
            raise bad() from exc
        return state, at

    try:
        data = json.loads(stdout)
    except ValueError as exc:
        raise bad() from exc
    if not isinstance(data, list):
        raise bad()
    rows: list[RerunRow] = []
    seen: set[tuple[str, str]] = set()
    for row in data:
        if not isinstance(row, dict):
            raise bad()
        trigger, stage = name(row.get("trigger")), name(row.get("stage"))
        if trigger not in ("on_create", "on_start") or (trigger, stage) in seen:
            raise bad()
        seen.add((trigger, stage))
        state, at = outcome(row)
        children = row.get("steps")
        if not isinstance(children, list):
            raise bad()
        steps: list[RerunStep] = []
        step_names: set[str] = set()
        for child in children:
            if not isinstance(child, dict):
                raise bad()
            step = name(child.get("step"))
            if step in step_names:
                raise bad()
            step_names.add(step)
            child_state, child_at = outcome(child)
            steps.append(RerunStep(step, child_state, child_at))
        rows.append(RerunRow(trigger, stage, state, at, tuple(steps)))
    return tuple(rows)


def rerun_picker(container: str, rows: Sequence[RerunRow]) -> Picker:
    """Failures lead, with whole-stage rows kept next to their children.

    Capture each argv beside its opaque value; stage names may contain colons.
    """
    from datetime import datetime

    symbols = {None: "·", "ok": "✓", "fail": "✗", "start": "…"}
    failed_states = {"fail", "start"}
    entries: list[PickerEntry] = []
    commands: list[str] = []

    def add(label: str, value: str, argv: list[str]) -> None:
        entries.append(PickerEntry(label, value))
        commands.append(json.dumps(argv))

    failures = sum(step.state in failed_states for row in rows for step in row.steps)
    if failures:
        add(
            f"Re-run failed steps ({failures})",
            "failed",
            autostart_rerun_argv(container, failed=True),
        )
    for row in sorted(rows, key=lambda r: not any(s.state in failed_states for s in r.steps)):
        ambiguous = len({r.trigger for r in rows if r.stage == row.stage}) > 1
        trigger = row.trigger if ambiguous else None
        label = row.stage + (f"  [{row.trigger}]" if ambiguous else "")
        label += f"  {symbols[row.state]}"
        if row.at is not None:
            label += " " + datetime.fromisoformat(row.at).strftime("%H:%M")
        add(
            label,
            f"stage:{row.trigger}:{row.stage}",
            autostart_rerun_argv(container, stages=(row.stage,), trigger=trigger),
        )
        for step in sorted(row.steps, key=lambda s: s.state not in failed_states):
            add(
                f"  {step.step}  {symbols[step.state]}",
                f"step:{row.trigger}:{row.stage}/{step.step}",
                autostart_rerun_argv(
                    container, steps=(f"{row.stage}/{step.step}",), trigger=trigger
                ),
            )
    return Picker(
        "container-autostart-rerun",
        f"Re-run autostart — {container}",
        tuple(entries),
        target=container,
        carry=tuple(commands),
    )


def rerun_confirm_picker(container: str, label: str, argv: Sequence[str]) -> Picker:
    return Picker(
        "container-autostart-rerun-confirm",
        f"Re-run {label.strip().removeprefix('Re-run ')} — {container}?",
        (PickerEntry("No", "no"), PickerEntry("Yes, re-run", "yes")),
        target=container,
        carry=tuple(argv),
    )


def autostart_status_argv(name: str) -> list[str]:
    return ["autostart", "status", name]


def autostart_cancel_argv(name: str) -> list[str]:
    return ["autostart", "cancel", name]


def snapshot_ls_argv(name: str) -> list[str]:
    return ["snapshot", "ls", name, "-o", "json", "--fields", SNAPSHOT_FIELDS]


def snapshot_create_argv(name: str, tag: str | None) -> list[str]:
    """Create a snapshot. A typed tag follows ``--``, so ``--yes`` is a tag, never an option.

    No tag lets the CLI pick its sortable timestamp tag.
    """
    return ["snapshot", "create", "--", name, *([tag] if tag else [])]


def retarget_argv(name: str, base: str) -> list[str]:
    """Re-point ``name`` at ``base``. Both follow ``--``: a typed name is never an option."""
    return ["git", "retarget", "--", name, base]


def snapshot_restore_argv(name: str, tag: str) -> list[str]:
    return ["snapshot", "restore", "--", name, tag]


def snapshot_delete_argv(name: str, tag: str) -> list[str]:
    return ["snapshot", "delete", "--", name, tag]


def mount_argv(kind: str, name: str, ttl: str | None = None) -> list[str]:
    """`jailbee mount [--for TTL] -- KIND NAME`: options before the separator."""
    return ["mount", *(("--for", ttl) if ttl is not None else ()), "--", kind, name]


def unmount_argv(kind: str, name: str) -> list[str]:
    return ["unmount", "--", kind, name]


def scoped_rights_entries(
    scopes: Sequence[tuple[str, Sequence[str]]], *, add_label: str, widen: bool
) -> tuple[PickerEntry, ...]:
    """Build the outer list for a scoped-rights editor."""
    entries = [PickerEntry(f"{name} ({', '.join(rights)})", name) for name, rights in scopes]
    if widen:
        entries.append(PickerEntry(add_label, "add"))
    return tuple(entries)


def scoped_action_entries(
    rights: Sequence[str],
    kinds: Sequence[str],
    *,
    widen: bool,
    implications: dict[str, str],
    remove_label: str,
) -> tuple[PickerEntry, ...]:
    """Build the inner action list, including rights implied by another right."""
    entries = []
    for kind in kinds:
        implied_by = implications.get(kind)
        implied = kind not in rights and implied_by is not None and implied_by in rights
        if kind not in rights and not implied and not widen:
            continue
        state = f"on (via {implied_by})" if implied else "on" if kind in rights else "off"
        entries.append(PickerEntry(f"{kind}: {state}", kind))
    entries.append(PickerEntry(remove_label, "delete"))
    return tuple(entries)


def orchestrate_grant_argv(
    name: str,
    *,
    profile: str | None = None,
    children: int | None = None,
    allow: Sequence[str] = (),
    deny: Sequence[str] = (),
    mounts: Sequence[str] | None = None,
    loose: bool | None = None,
    egress: Sequence[str] | None = None,
    runner: Runner | None = None,
    clear_runner: bool = False,
    publish_issues: Sequence[str] | None = None,
    publish_project: tuple[str, Sequence[str]] | None = None,
    publish_foreign: tuple[Sequence[str], Sequence[str]] | None = None,
    publish_prs: bool | None = None,
    publish_pr_reviews: bool | None = None,
    publish_pr_comment_edits: bool | None = None,
    publish_rate: int | None = None,
) -> list[str]:
    """`jailbee orchestrate grant`: options before the separator, in signature order.

    ``None`` leaves a field as it is. An empty ``mounts`` / ``egress`` clears
    the list (``--clear-mounts`` / ``--clear-egress``); an empty
    ``publish_issues``, or ``publish_foreign`` with no repositories, clears
    those rights (``none``). ``publish_foreign`` is ``(repos, kinds)``.
    """
    options: list[str] = []
    if profile is not None:
        options += ["--profile", profile]
    if children is not None:
        options += ["--children", str(children)]
    for op in allow:
        options += ["--allow", op]
    for op in deny:
        options += ["--deny", op]
    if mounts is not None:
        options += [item for m in mounts for item in ("--mount", m)] or ["--clear-mounts"]
    if loose is not None:
        options.append("--loose" if loose else "--no-loose")
    if egress is not None:
        options += [item for h in egress for item in ("--egress", h)] or ["--clear-egress"]
    if runner is not None:
        options += ["--runner-agent", runner.agent]
        if runner.profile is not None:
            options += ["--runner-profile", runner.profile]
        if runner.model is not None:
            options += ["--runner-model", runner.model]
    if clear_runner:
        options.append("--clear-runner")
    if publish_issues is not None:
        options += ["--publish-issues", ",".join(publish_issues) or "none"]
    if publish_project is not None:
        board, actions = publish_project
        options += ["--publish-project", f"{board}={','.join(actions) or 'none'}"]
    if publish_foreign is not None:
        repos, kinds = publish_foreign
        entries = [f"{repo}:{','.join(kinds)}" for repo in repos] or ["none"]
        options += [item for e in entries for item in ("--publish-foreign-issues", e)]
    if publish_prs is not None:
        options.append("--publish-prs" if publish_prs else "--no-publish-prs")
    if publish_pr_reviews is not None:
        options.append("--publish-pr-reviews" if publish_pr_reviews else "--no-publish-pr-reviews")
    if publish_pr_comment_edits is not None:
        options.append(
            "--publish-pr-comment-edits"
            if publish_pr_comment_edits
            else "--no-publish-pr-comment-edits"
        )
    if publish_rate is not None:
        options += ["--publish-rate", str(publish_rate)]
    return ["orchestrate", "grant", *options, "--", name]


def parse_foreign_issue_answer(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``owner/name[, owner/name]: kind[, kind]`` as ``(repos, kinds)``; blank is ``((), ())``.

    Repositories are casefolded and both lists sorted, as the grant stores
    them. Raises ``ValueError`` with a readable reason for a malformed answer.
    """
    from pydantic import ValidationError

    from jailbee.orchestration.grant import ISSUE_ACTION_KINDS, ForeignIssueRights

    answer = text.strip()
    if not answer:
        return (), ()
    repos_part, sep, kinds_part = answer.partition(":")
    if not sep:
        raise ValueError("Write the repositories, a colon, then the kinds: owner/name: comment")
    repos = tuple(sorted({r.casefold() for r in repos_part.replace(",", " ").split()}))
    kinds = tuple(sorted(set(kinds_part.replace(",", " ").split())))
    if not repos:
        raise ValueError("Name at least one owner/name repository, or *")
    if not kinds:
        raise ValueError("Name at least one issue action kind")
    unknown = [k for k in kinds if k not in ISSUE_ACTION_KINDS]
    if unknown:
        raise ValueError(
            f"Unknown issue action {unknown[0]!r}; known: {', '.join(ISSUE_ACTION_KINDS)}"
        )
    try:
        ForeignIssueRights.model_validate({"repos": repos, "actions": kinds})
    except ValidationError as e:
        raise ValueError(str(e.errors()[0]["msg"]).removeprefix("Value error, ")) from e
    return repos, kinds


def orchestrate_checkpoint_argv(
    name: str, target: Literal["children", "self"], action: CheckpointAction | None
) -> list[str]:
    flag = "--checkpoint-self-action" if target == "self" else "--checkpoint-action"
    return ["orchestrate", "grant", flag, action or "inherit", "--", name]


def orchestrate_profile_save_argv(name: str, profile: str, *, force: bool = False) -> list[str]:
    return ["orchestrate", "profile", "save", *(["--force"] if force else []), "--", name, profile]


def orchestrate_revoke_argv(name: str) -> list[str]:
    return ["orchestrate", "revoke", "--", name]


def orchestrate_adopt_argv(orchestrator: str, child: str) -> list[str]:
    return ["orchestrate", "adopt", "--", orchestrator, child]


def orchestrate_release_argv(child: str) -> list[str]:
    return ["orchestrate", "release", "--", child]


def adoptable_rows(rows: Sequence[ContainerInfo], orchestrator: str) -> list[ContainerInfo]:
    parents = {row.child.orchestrator for row in rows if row.child is not None}
    return [
        row
        for row in rows
        if row.name != orchestrator
        and row.grant is None
        and row.child is None
        and row.mode != "mount"
        and row.name not in parents
    ]


def orchestration_grant_permitted(
    container: ContainerInfo, ssh_policy: RemotePolicy | None, *, transport: Transport
) -> bool:
    """Whether ``orchestrate grant`` (every edit but revoke) may run for this container."""
    return permitted(orchestrate_grant_argv(container.name), ssh_policy, transport=transport)


def orchestration_offered(
    container: ContainerInfo,
    ssh_policy: RemotePolicy | None,
    *,
    transport: Transport,
    rows: Sequence[ContainerInfo] = (),
) -> bool:
    """Offer orchestration when a permitted action applies to this container."""
    if not (
        container.state in _EXISTING_STATES
        and container.child is None
        and container.mode != "mount"
    ):
        return False
    if orchestration_grant_permitted(container, ssh_policy, transport=transport):
        return True
    if container.grant is None:
        return False
    if permitted(orchestrate_revoke_argv(container.name), ssh_policy, transport=transport):
        return True
    if permitted(
        orchestrate_profile_save_argv(container.name, "x"), ssh_policy, transport=transport
    ):
        return True
    return any(
        permitted(orchestrate_adopt_argv(container.name, row.name), ssh_policy, transport=transport)
        for row in adoptable_rows(rows, container.name)
    ) or any(
        row.child is not None
        and row.child.orchestrator == container.name
        and permitted(orchestrate_release_argv(row.name), ssh_policy, transport=transport)
        for row in rows
    )


def autostart_worker_live(container: ContainerInfo) -> bool:
    """Whether the container's job row has a worker still running."""
    from jailbee import background

    return (
        container.job_phase is not None
        and container.job_pid is not None
        and not background.clearable(
            container.job_phase, container.job_pid, live=container.job_live
        )
    )


@dataclass(frozen=True)
class ContainerExtras:
    """Terminal-only container entries, already filtered by row state and SSH policy.

    ``after_job`` goes right after the job entries. ``before_network`` goes just
    before ``Credential group…`` and the ``Network →`` group.
    """

    after_job: tuple[Leaf, ...]
    before_network: tuple[Leaf, ...]


def container_extras(
    container: ContainerInfo,
    mount_kinds: Sequence[str],
    ssh_policy: RemotePolicy | None,
    *,
    transport: Transport,
    remote_mountable: Sequence[str] = (),
    rows: Sequence[ContainerInfo] = (),
    services: Sequence[str] = (),
) -> ContainerExtras:
    """What one container's menu adds; each entry hidden when its command would be refused.

    ``Snapshots…`` needs `snapshot ls` (the listing *is* its picker). The
    create/restore/delete entries inside are gated one by one when it opens.
    """
    from jailbee import background

    name = container.name

    def allowed(argv: list[str]) -> bool:
        return permitted(argv, ssh_policy, transport=transport)

    after_job: list[Leaf] = []
    if (
        container.state == "Running"
        and container.autostart_rerunnable
        and not container.job_live
        and allowed(autostart_rerun_argv(name, failed=True))
        and allowed(autostart_list_argv(name))
    ):
        after_job.append(("Re-run…", AUTOSTART_RERUN))
    if container.job_kind == background.JOB_AUTOSTART and container.job_phase is not None:
        if allowed(autostart_status_argv(name)):
            after_job.append(("Autostart status", AUTOSTART_STATUS))
        if autostart_worker_live(container) and allowed(autostart_cancel_argv(name)):
            after_job.append(("Cancel autostart…", AUTOSTART_CANCEL))
    before: list[Leaf] = []
    if container.state in _EXISTING_STATES:
        if allowed(snapshot_ls_argv(name)):
            before.append(("Snapshots…", SNAPSHOTS))
        if mount_entries(
            container,
            mount_kinds,
            ssh_policy,
            transport=transport,
            remote_mountable=remote_mountable,
        ):
            before.append(("Mounts…", MOUNTS))
    if services and container.state == "Running" and allowed(service_ls_argv(name)):
        before.append(("Services…", SERVICES))
    if orchestration_offered(container, ssh_policy, transport=transport, rows=rows):
        before.append(("Orchestration…", ORCHESTRATION))
    if container.state in _EXISTING_STATES and allowed(container_agent_argv(name)):
        before.append(("Agent for this container…", CONTAINER_AGENT))
    if container.state == "Running" and allowed(agent_window_argv(name)):
        before.append(("Open a new agent window now", AGENT_WINDOW))
    if (
        container.state == "Running"
        and any(a.session_ids for a in container.agent_status)
        and allowed(agent_restart_argv(name))
    ):
        before.append(("Restart session…", AGENT_RESTART))
        before.append(("Restart as…", AGENT_RESTART_AS))
    if container.state == "Running" and allowed(agent_close_argv(name)):
        before.append(("Close an agent session…", AGENT_CLOSE))
    return ContainerExtras(tuple(after_job), tuple(before))


def container_prompt_commands(
    container: ContainerInfo,
    group: RepoGroup,
    policy: RemotePolicy | None,
    *,
    transport: Transport,
    include_refused: bool = False,
) -> dict[str, tuple[str, list[str]]]:
    """Extra menu leaves whose missing values are supplied by the CLI prompt channel.

    Keys are server-side verbs, not command text: configured mount/profile names
    remain individual argv values even when they contain spaces or punctuation.
    """
    name = container.name
    commands: dict[str, tuple[str, list[str]]] = {}

    def add(key: str, label: str, argv: list[str]) -> None:
        if include_refused or permitted(argv, policy, transport=transport):
            commands[PROMPT_COMMAND_PREFIX + key] = (label, argv)

    if container.state not in _EXISTING_STATES:
        return commands
    add("restart-with", "Restart with…", ["restart", "--choose-options", name])
    if group.autostart_profiles:
        add(AUTOSTART_PROFILE, "Profile…", ["autostart", "profile", "--choose", name])
    for op, label in (
        ("ls", "List snapshots"),
        ("create", "Create snapshot"),
        ("restore", "Restore snapshot…"),
        ("delete", "Delete snapshot…"),
    ):
        add("snapshot:" + op, label, ["snapshot", op, name])
    if container.state == "Running" and (container.services or group.autostart_services):
        for op, label in (
            ("ls", "List services"),
            ("start", "Start services…"),
            ("stop", "Stop services…"),
            ("restart", "Restart services…"),
            ("logs", "Service logs…"),
        ):
            add("service:" + op, label, ["service", op, name])
        add("service:follow", "Follow service logs…", ["service", "logs", "--follow", name])
    for kind in group.optional_mounts:
        # Each direction retains its own policy: revocation remains possible
        # without the widening unlock, just as in the terminal dashboard.
        if transport != "web" or (
            policy is not None and (policy.mounts or kind in group.web_mountable)
        ):
            add("mount:" + kind, f"Mount {kind}…", mount_argv(kind, name))
        if kind in container.optional_mounts:
            add("unmount:" + kind, f"Unmount {kind}", unmount_argv(kind, name))
    # Orchestration is one browser leaf opening the grant editor
    # (`web.orchestration`), not prompt commands.
    add("agent", "Agent for this container…", container_agent_argv(name))
    if container.state == "Running":
        add(AGENT_WINDOW, "Open a new agent window now", agent_window_argv(name))
        add(AGENT_CLOSE, "Close an agent session…", agent_close_argv(name))
        if any(a.session_ids for a in container.agent_status):
            add(AGENT_RESTART, "Restart session", agent_restart_argv(name))
            add(AGENT_RESTART_AS, "Restart as…", [*agent_restart_argv(name), "--choose"])
    # Keep this candidate even when refused, so the shared menu can show its reason.
    commands["credential-group"] = (
        "Credential group…",
        ["account", "group", "use", "--container", name],
    )
    extras = container_extras(
        container,
        group.optional_mounts,
        policy,
        transport=transport,
        rows=group.containers,
        services=group.autostart_services,
    )
    argv_for = {
        AUTOSTART_RERUN: autostart_rerun_argv(name),
        AUTOSTART_STATUS: autostart_status_argv(name),
        AUTOSTART_CANCEL: autostart_cancel_argv(name),
    }
    for label, verb in extras.after_job:
        add(verb, label, argv_for[verb])
    return commands


_MOUNT_VALUE = "mount:"
_UNMOUNT_VALUE = "unmount:"


def mount_directions(
    container: ContainerInfo,
    kinds: Sequence[str],
    ssh_policy: RemotePolicy | None,
    *,
    transport: Transport,
    remote_mountable: Sequence[str] = (),
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The configured kinds ``container`` may mount, and those it may unmount.

    Mounting ignores whether the kind is attached already: `jailbee mount` on
    an attached kind sets a new TTL. Unmounting needs it attached. Each
    direction is gated on its own argv, so an SSH allowlist that permits
    `unmount` and not `mount` leaves only the attached kinds. In a restricted
    SSH session a kind is mountable only when `remote_mountable` names it, the
    same rule `jailbee mount` applies there.
    """
    from jailbee.remote_ssh.session import is_restricted_session

    can_add = permitted(mount_argv("kind", container.name), ssh_policy, transport=transport)
    can_remove = permitted(unmount_argv("kind", container.name), ssh_policy, transport=transport)
    restricted = transport != "none" and is_restricted_session()
    addable = tuple(
        kind for kind in kinds if can_add and (not restricted or kind in remote_mountable)
    )
    removable = tuple(kind for kind in kinds if can_remove and kind in container.optional_mounts)
    return addable, removable


def mount_entries(
    container: ContainerInfo,
    kinds: Sequence[str],
    ssh_policy: RemotePolicy | None,
    *,
    transport: Transport,
    remote_mountable: Sequence[str] = (),
) -> tuple[PickerEntry, ...]:
    """One entry per configured kind: attached ones unmount, the rest mount."""
    addable, removable = mount_directions(
        container, kinds, ssh_policy, transport=transport, remote_mountable=remote_mountable
    )
    entries: list[PickerEntry] = []
    for kind in kinds:
        if kind in container.optional_mounts:
            if kind in removable:
                entries.append(PickerEntry(f"● {kind} — unmount", _UNMOUNT_VALUE + kind))
        elif kind in addable:
            entries.append(PickerEntry(f"○ {kind} — mount", _MOUNT_VALUE + kind))
    return tuple(entries)


def mount_choice(value: str) -> tuple[str, bool]:
    """The kind a Mounts… entry names, and whether choosing it unmounts."""
    if value.startswith(_UNMOUNT_VALUE):
        return value.removeprefix(_UNMOUNT_VALUE), True
    return value.removeprefix(_MOUNT_VALUE), False


def mounts_picker(container: str, entries: Sequence[PickerEntry]) -> Picker:
    return Picker("container-mounts", f"Mounts — {container}", tuple(entries), target=container)


def autostart_cancel_picker(container: str) -> Picker:
    """Confirm the cancel. "No" comes first, so a stray Enter stops nothing."""
    return Picker(
        "container-autostart-cancel",
        f"Cancel the autostart run of {container}?",
        (PickerEntry("No", "no"), PickerEntry("Yes, cancel it", "yes")),
        target=container,
    )


@dataclass(frozen=True)
class SnapshotRow:
    """One row of `jailbee snapshot ls -o json`: the tag, and its creation time as printed."""

    name: str
    created: str | None


class SnapshotLoadError(Exception):
    """`jailbee snapshot ls` failed, or printed something that is not a snapshot list."""


def _bad_snapshots() -> SnapshotLoadError:
    return SnapshotLoadError("unexpected output from 'jailbee snapshot ls'")


def parse_snapshot_rows(stdout: str) -> tuple[SnapshotRow, ...]:
    try:
        data = json.loads(stdout)
    except ValueError as exc:
        raise _bad_snapshots() from exc
    if not isinstance(data, list):
        raise _bad_snapshots()
    rows: list[SnapshotRow] = []
    for item in data:
        if not isinstance(item, dict):
            raise _bad_snapshots()
        name, created = item.get("name"), item.get("created")
        if not isinstance(name, str) or not name:
            raise _bad_snapshots()
        rows.append(SnapshotRow(name, created if isinstance(created, str) and created else None))
    return tuple(rows)


CREATE_TIMESTAMP = "create:timestamp"
CREATE_NAMED = "create:named"
RESTORE = "restore"
DELETE = "delete"

# Listed snapshots carry this prefix in their picker value, so a snapshot that
# happens to be named `create:named` can never be read as the create entry.
_SNAPSHOT_VALUE = "snapshot:"


def snapshot_value(tag: str) -> str:
    return _SNAPSHOT_VALUE + tag


def snapshot_tag(value: str) -> str | None:
    """The tag a picker value names, or None for a create entry."""
    return value.removeprefix(_SNAPSHOT_VALUE) if value.startswith(_SNAPSHOT_VALUE) else None


def _created_label(created: str) -> str:
    """``2026-09-30T08:15:00.123Z`` as ``2026-09-30 08:15``; anything shorter as printed."""
    return created[:16].replace("T", " ") if len(created) >= 16 else created


def snapshot_picker(container: str, rows: Sequence[SnapshotRow], *, can_create: bool) -> Picker:
    """The two create entries (when permitted), then the snapshots in listing order."""
    create = (
        (
            PickerEntry("Create a snapshot (timestamp tag)", CREATE_TIMESTAMP),
            PickerEntry("Create a snapshot named…", CREATE_NAMED),
        )
        if can_create
        else ()
    )
    listed = tuple(
        PickerEntry(
            f"{row.name}  ({_created_label(row.created)})" if row.created else row.name,
            snapshot_value(row.name),
        )
        for row in rows
    )
    return Picker(
        "container-snapshots", f"Snapshots — {container}", (*create, *listed), target=container
    )


def snapshot_action_picker(
    container: str, tag: str, *, can_restore: bool, can_delete: bool
) -> Picker:
    entries: list[PickerEntry] = []
    if can_restore:
        entries.append(PickerEntry("Restore this snapshot…", RESTORE))
    if can_delete:
        entries.append(PickerEntry("Delete this snapshot…", DELETE))
    return Picker(
        "container-snapshot-action",
        f"Snapshot {tag} — {container}",
        tuple(entries),
        target=container,
        carry=(tag,),
    )


def snapshot_confirm_picker(container: str, action: str, tag: str) -> Picker:
    """Confirm a restore or a delete. "No" comes first, so a stray Enter changes nothing."""
    if action == RESTORE:
        question = f"Restore {container} to {tag}? Changes made since then are lost"
        yes = "Yes, restore"
    else:
        question = f"Delete snapshot {tag} of {container}?"
        yes = "Yes, delete"
    return Picker(
        "container-snapshot-confirm",
        question,
        (PickerEntry("No", "no"), PickerEntry(yes, "yes")),
        target=container,
        carry=(action, tag),
    )


def snapshot_tag_prompt(container: str) -> TextPrompt:
    return TextPrompt(
        "container-snapshot-tag", f"New snapshot — {container}", "Snapshot tag", target=container
    )


def mem_argv(name: str, size: str, *, force: bool = False) -> list[str]:
    """Set or clear an override without interpreting positional values as options."""
    return ["mem", *(["--force"] if force else []), "--", name, size]
