"""Upgrade advice: which releases need `jb base build` / `jb apply` re-run.

Some releases change what `jailbee base build` produces (`provision/install.sh`,
`provision/install.d.available/`, the provisioning env) or what `jailbee apply` writes
(profiles, ACL). Neither is re-run automatically, so a user who upgrades the
tool keeps a stale golden image or stale profiles with nothing to tell them.

A release *declares* its requirements in `UPGRADE_NOTES`. Per repo, jailbee
records the version at which each action last ran (`RepoUpgradeState`); the
difference between that watermark and the running version is the advice.

Only release-shaped versions take part: `parse_version` rejects anything but
`X.Y.Z`, and an unparseable version produces no advice at all. In practice
that is `0.0.0+unknown`, the `__init__.py` fallback for an install with no
package metadata. An editable install is *not* excluded — `pyproject.toml`
carries a static version, so `uv tool install -e .` reports the last released
number and participates like any other install.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from datetime import datetime

    from sqlmodel import Session

    from jailbee.config import Config
    from jailbee.db.models import RepoUpgradeState
    from jailbee.notices import Dismissal

Action = Literal["base_build", "apply"]

ACTIONS: tuple[Action, ...] = ("base_build", "apply")
"""Iteration order, and the order actions appear in a hint."""

ACTION_COMMANDS: dict[Action, str] = {
    "base_build": "jb base build",
    "apply": "jb apply",
}

ACTION_KEYS: dict[Action, str] = {
    "base_build": "base-build",
    "apply": "apply",
}
"""The CLI spelling of each action, as `jailbee dismiss` takes and stores it.

Kebab-case because the `dismissed_notice` key column is shared with the
deprecation notice ids (`legacy-per-repo-map`), and one column holding both
`base_build` and `legacy-per-repo-map` would be two conventions in one place.
The mapping lives here, beside `ACTION_COMMANDS`, so the two spellings of an
action cannot drift apart.
"""

KEY_ACTIONS: dict[str, Action] = {key: action for action, key in ACTION_KEYS.items()}

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_version(raw: str) -> tuple[int, int, int] | None:
    """`"1.2.3"` -> `(1, 2, 3)`; anything else -> `None`.

    Strict on purpose: only a release-shaped version can be compared against
    release-numbered notes. The one version this project actually produces
    that fails here is `0.0.0+unknown` — the `__init__.py` fallback when the
    package metadata cannot be read — and `None` is how the mechanism stays
    silent for it. This does *not* exclude editable installs: `pyproject.toml`
    pins a static `X.Y.Z`, so those parse and take part like any other.
    """
    m = _VERSION_RE.match(raw.strip())
    if m is None:
        return None
    return (int(m[1]), int(m[2]), int(m[3]))


@dataclass(frozen=True)
class UpgradeNote:
    """One release's declaration that an action must be re-run.

    `reason` is shown to the user and is load-bearing, not decoration: "run
    base build" alone does not let anyone judge whether it matters to them,
    while "install.sh now installs ripgrep and fd" does. One line, no
    trailing period, phrased as what changed.

    Write one entry per reason, naming only the actions that reason needs;
    several may share a version. `reason` renders under every action the
    entry declares, so one entry listing both `base_build` and `apply` shows
    each action the other's reasons. Check the wording by rendering it with
    `advice_lines`, not by reading the manifest.
    """

    version: tuple[int, int, int]
    actions: frozenset[Action]
    reason: str


UPGRADE_NOTES: tuple[UpgradeNote, ...] = (
    UpgradeNote(
        version=(1, 2, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "install.sh masks Ubuntu's apt-daily timers and heals a pruned "
            "`claude` launcher at login"
        ),
    ),
    UpgradeNote(
        version=(1, 2, 0),
        actions=frozenset({"base_build", "apply"}),
        reason="Claude Code's global config moves into the shared `~/.claude` mount",
    ),
    UpgradeNote(
        version=(1, 2, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "install.sh masks the user gnupg/pulse socket units that hijacked "
            "the host's agent sockets on every container boot"
        ),
    ),
    UpgradeNote(
        version=(1, 2, 0),
        actions=frozenset({"apply"}),
        reason=(
            "the Gradle and Maven caches move into per-container pool slots, "
            "so two containers no longer share one set of lock files"
        ),
    ),
    UpgradeNote(
        version=(1, 2, 3),
        actions=frozenset({"apply"}),
        reason=(
            "the base profile's WAYLAND_DISPLAY now names the host's own "
            "compositor socket instead of a hardcoded wayland-0"
        ),
    ),
    UpgradeNote(
        version=(1, 2, 3),
        actions=frozenset({"apply"}),
        reason=(
            "container-scope egress grants reach incusbr0's ACL chain via a new "
            "`<repo>-container-extras` ACL — before this they were silently rejected"
        ),
    ),
    UpgradeNote(
        version=(1, 3, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "browsers set to `source: image` are installed into the golden image "
            "by new provisioning snippets"
        ),
    ),
    UpgradeNote(
        version=(1, 3, 0),
        actions=frozenset({"apply"}),
        reason="Firefox adds a host mount and a per-container profile pool slot",
    ),
    UpgradeNote(
        version=(1, 3, 1),
        actions=frozenset({"apply"}),
        reason=(
            "the registry mirror stops trying unreachable IPv6 upstreams and fails "
            "over from an unresponsive one after 5 s instead of 60 s"
        ),
    ),
    UpgradeNote(
        version=(1, 3, 2),
        actions=frozenset({"apply"}),
        reason=(
            "the `jailbee-pr-review` skill is new and `jailbee apply` syncs it "
            "into the shared skills mount"
        ),
    ),
    UpgradeNote(
        version=(1, 3, 2),
        actions=frozenset({"base_build"}),
        reason=(
            "install.sh installs AppArmor, without which Chrome and anything else "
            "needing an unprivileged user namespace aborts in the container"
        ),
    ),
    UpgradeNote(
        version=(1, 3, 2),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` seeds a never-used Claude config home as already "
            "onboarded, so a container stops asking for a `/login` its credential "
            "group already holds"
        ),
    ),
    UpgradeNote(
        version=(1, 5, 0),
        actions=frozenset({"apply"}),
        reason=(
            "the base profile carries the new `container.path` entries as "
            "`environment.PATH` — nothing to re-apply unless you set that key"
        ),
    ),
    UpgradeNote(
        version=(1, 5, 0),
        actions=frozenset({"apply"}),
        reason=(
            "the `codex` agent preset allows `auth.openai.com` and `chatgpt.com` "
            "too, without which `codex login` fails in a strict container — "
            "nothing to re-apply unless you enable that agent"
        ),
    ),
    UpgradeNote(
        version=(1, 5, 0),
        actions=frozenset({"apply"}),
        reason=(
            "the `opencode` agent preset allows `opencode.ai` and `models.dev`, "
            "which its built-in models and model catalogue need in a strict "
            "container — nothing to re-apply unless you enable that agent"
        ),
    ),
    # 1.6.0 owes `apply` for four reasons and `MAX_REASONS` shows four: a
    # fifth would fall into "... and N more". Fold a new `apply` reason into
    # the closest existing one instead of appending it.
    UpgradeNote(
        version=(1, 6, 0),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply`/`jailbee new` sync the bundled skills, including the "
            "new `jailbee-issue-management`, into every enabled skill-capable "
            "agent's shared skills directory (`codex`, `gemini`, `opencode`, not "
            "just `claude`), and the `opencode` preset stops sharing its config and "
            "data homes, whose session database holds auth tokens; existing "
            "containers pick both up on the next `apply` or on re-creation"
        ),
    ),
    UpgradeNote(
        version=(1, 6, 0),
        actions=frozenset({"apply"}),
        reason=(
            "work-network profiles and bridge ACL provisioning changed; existing "
            "legacy containers remain on legacy networking"
        ),
    ),
    UpgradeNote(
        version=(1, 6, 0),
        actions=frozenset({"apply"}),
        reason=(
            "Claude Code's agent view and its background daemon are off in "
            "containers by default (`agents.claude.agent_view`), and its session "
            "registry, daemon and job state move to a per-container directory; "
            "`jailbee apply` also mounts host-wide agent instructions from "
            "`~/.config/jailbee/AGENTS.md` at `/etc/claude-code`; "
            "restart each running container after `jailbee apply` so the new "
            "mounts land"
        ),
    ),
    UpgradeNote(
        version=(1, 6, 0),
        actions=frozenset({"apply"}),
        reason=(
            "strict network profiles list the new host-wide `jailbee-services` ACL, "
            "through which containers reach `jailbee litellm`, and `jailbee apply` "
            "installs or removes the per-container LiteLLM settings and key when "
            "the proxy is enabled or disabled"
        ),
    ),
    UpgradeNote(
        version=(1, 6, 0),
        actions=frozenset({"base_build"}),
        reason="the golden image ships `claude-jb`, Claude Code through `jailbee litellm`",
    ),
    # 1.7.0 owes `apply` for three reasons; with 1.6.0's four, an upgrade from
    # 1.5.x already overflows `MAX_REASONS`. Fold, don't append.
    UpgradeNote(
        version=(1, 7, 0),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` starts the egress proxy where it is needed (work-network "
            "containers and `*.example.com` entries in `egress_allow`) and sets or "
            "clears the proxy variables in running containers; the default "
            "allowlist names the hosts Claude Code's `/login` reaches, which the "
            "proxy matches by name"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 0),
        actions=frozenset({"apply"}),
        reason=(
            "the `opencode` agent preset allows `models.opencode.ai`, where current "
            "opencode fetches its model catalogue — nothing to re-apply unless you "
            "enable that agent"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 0),
        actions=frozenset({"apply"}),
        reason=(
            "Claude Code through `jailbee litellm` gets the smallest context window of "
            "its profile's routes (the built-in `luna-high` drops to 272,000 tokens) "
            "and the ceiling `claude-jb --context` may raise it to "
            "(`max_context_window`) — nothing to re-apply unless you use "
            "`jailbee litellm`"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "`claude-jb` takes `--context`/`-C` to raise the session's context window, "
            "`-P` as the short form of `--profile`, and prints its own options in "
            "`--help` — nothing to rebuild unless you use `jailbee litellm`"
        ),
    ),
    # 1.7.4's `apply` reasons are folded into one entry: from 1.6.x an upgrade
    # already shows four (`MAX_REASONS`).
    UpgradeNote(
        version=(1, 7, 4),
        actions=frozenset({"apply"}),
        reason=(
            "egress is narrower: `agents.claude.plugins_enabled` no longer opens "
            "`registry.npmjs.org` (add it to `egress_allow` if a Claude plugin "
            "installs from npm), and the registry mirror (now rpardini 0.7.0, which "
            "fixes gcr.io pulls) refuses every host but its registries — list "
            "other registries in `extra_registries`"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 5),
        actions=frozenset({"base_build"}),
        reason=(
            "on a btrfs pool the golden becomes a pool-native instance that new "
            "containers are instant snapshots of, and every rebuild keeps one "
            "version only — rebuilding also removes old dated golden archives"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 5),
        actions=frozenset({"base_build", "apply"}),
        reason=(
            "`/tmp` is ordinary disk instead of a RAM-backed tmpfs; set "
            "`container.tmpfs.enabled` to get one back, capped by `container.tmpfs.size`"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 8),
        actions=frozenset({"apply"}),
        reason=(
            "containers use the golden image's fonts instead of a mount of the "
            "host's `/usr/share/fonts`; a `host_mounts` entry brings host fonts back"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 8),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image's `/etc/localtime` is a UTC zone instead of an empty "
            "file, for hosts that have no `/etc/localtime` to mount over it"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 8),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image ships kitty's `xterm-kitty` terminfo, so a kitty "
            "terminal works in containers even when the host lacks the file"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 8),
        actions=frozenset({"apply"}),
        reason=(
            "the /etc/hosts pin is rewritten readable by every user — it was left "
            "root-only, so non-root programs in strict containers ignored the pinned IPs"
        ),
    ),
    UpgradeNote(
        version=(1, 7, 8),
        actions=frozenset({"apply"}),
        reason=(
            "the `jailbee-bug-report` skill is new and `jailbee apply` syncs it "
            "into the shared skills mount"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 0),
        actions=frozenset({"apply"}),
        reason=(
            "`defaults.memory` now lives in the base profile, so containers follow it; "
            "per-container limits are set with `jailbee mem`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image ships `jailbee-inbox`, the helper agents use to wait for "
            "and send container-orchestration messages, with inotify-tools and spawn "
            "support for explicit refs and pull requests"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 0),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the new `jailbee-orchestration` and "
            "`jailbee-orchestration-child` skills, including default runner and model "
            "selection guidance, and the updated `jailbee-pr-review` skill into the "
            "shared skills mount"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 0),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image ships Ghostty's `xterm-ghostty` terminfo, so a Ghostty "
            "terminal works in containers instead of tmux refusing to start"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image no longer ships the `jailbee-inbox` helper; agents use "
            "`jailbee inbox` from the in-container jailbee"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills that use `jailbee inbox` "
            "instead of `jailbee-inbox`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the updated orchestration, usage "
            "and repo-setup skills (runtime rights and "
            "autostart profiles) into the shared skills mount"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing verified agent "
            "startup and reporting every unfinished prompted-agent exit"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing wake filters "
            "and the quiet-child watchdog for inbox waits"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing idle running "
            "worker reuse with `restart --agent-only` and per-task runners"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing explicit "
            "update refs, commits and host base branches"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing live-agent idle "
            "reports and including idle in the recommended wake filter"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills telling children to keep "
            "a background `jailbee inbox wait --timeout none` running"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the usage skill describing `orchestrate profile save` "
            "and dashboard orchestration menu improvements"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing conflict-checked update merges"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing children "
            "adopted with `jb orchestrate adopt`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing resuming a child's agent session"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason="`jailbee apply` syncs orchestration skills describing service refresh requests",
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs skills describing autostart services and light spawn "
            "(`--services`)"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"base_build"}),
        reason=(
            "the in-container jailbee venv adds questionary and prompt-toolkit "
            "for `jailbee service` pickers"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason="`jailbee apply` syncs skills describing `services:` and `jailbee service`",
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"base_build"}),
        reason=(
            "the golden image carries an in-container `jailbee` "
            "(dependency venv, launcher, context marker)"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` mounts the host's jailbee code read-only into containers "
            "at /opt/jailbee/app"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs skills describing `jailbee config validate` inside containers"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills telling children to message "
            "only when the orchestrator must act, without progress notes"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills explaining that a child's "
            "`running` is its container state and `done` is reported separately"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"apply"}),
        reason=(
            "the built-in ChatGPT routes default to a 1,050,000-token context window "
            "(was 272,000), which a ChatGPT subscription includes — `jailbee apply` "
            "renders it into running containers' LiteLLM profile; nothing to re-apply "
            "unless you use `jailbee litellm`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 1),
        actions=frozenset({"base_build"}),
        reason=(
            "`claude-jb` words its larger-context-window notice neutrally (quota or "
            "billing, depending on the provider) — cosmetic, rebuild only if you want "
            "the new text"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 3),
        actions=frozenset({"base_build"}),
        reason=(
            "Claude sessions are resumed after a restart: the golden image gains a "
            "shutdown snapshot unit and `claude-jb` records its launcher"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 4),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills that keep the orchestrator role "
            "for the session, using subagents for light work and children for work "
            "needing its own development environment, and updates issue and review "
            "skills to query grants through `jailbee inbox grant`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 8),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs skills describing GitHub Projects actions and "
            "board-scoped grants, queued request cancellation, and updated stop "
            "and agent-only restart behavior"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 9),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs issue, PR-review and usage skills for immutable "
            "image attachments, exact Markdown placement and uncertain-upload recovery"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs skills describing container file links and the web file reader"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason="Claude's JailBee inbox plugin needs a managed settings mount",
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` stages the managed Claude statusline that records the live "
            "context window and quota windows (and still runs your own statusline); "
            "restart Claude to load it"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing configurable "
            "low-noise inbox followers, child context alerts and fresh-session rework"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` stages the short agent-instructions preamble, which points "
            "to the container skill on demand, and syncs that skill's service, network, "
            "GitHub and live host/model guidance"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the container and usage skills describing "
            "`jailbee litellm quota`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the child skill that front-loads subagent reporting "
            "to the controller and requires linked-worktree cleanup before done"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs the container and usage skills describing agent messaging, "
            "the web answer panel and source-bound answer drafts"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "Claude sessions default to unattended bypass mode with automatic permission "
            "rejection and numbered questions; set agents.claude.unattended: false to opt out"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"base_build"}),
        reason=(
            "Claude login shells and `claude-jb` pass JailBee settings on the command line "
            "when remote managed settings suppress drop-ins"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "syncs skills describing the Claude --settings fallback and its limits "
            "when remote managed settings suppress drop-ins"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "attaches per-instance notification spools and stages the notify command and "
            "Notification hook; restart Claude after apply to load the hook (no base rebuild)"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason="stages the PushNotification hook; restart Claude after apply to load it",
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"base_build"}),
        reason=(
            "`claude-jb` records and exports its resolved profile for session quota. "
            "Relaunch agents to record their quota identity and refresh quota once "
            "to restore the Codex account row."
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "the built-in Codex profile routes to GPT-6.3 Astra, GPT-6.2 Sol and GPT-6.1 Terra — "
            "nothing to re-apply unless you use `jailbee litellm`"
        ),
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason="`jailbee apply` syncs the new `jailbee-artifact` skill into containers",
    ),
    UpgradeNote(
        version=(1, 8, 10),
        actions=frozenset({"apply"}),
        reason=(
            "`jailbee apply` syncs orchestration skills describing how to answer a "
            "checkpoint request: checkpoint, decline or defer, with its request id"
        ),
    ),
)
"""What each release requires, ascending by version. Maintained by hand.

Add an entry whenever a change alters what `jailbee base build` produces or
what `jailbee apply` writes — see the rule in `CLAUDE.md`. Use the *upcoming*
release's version number; an entry above the running version is invisible
until that version ships, so adding it early is safe, but if the release
number changes before publication the entry is wrong.

One release may carry **several** entries, one per thing that changed, rather
than one entry listing every action it touches. `reason` is rendered under the
action it belongs to, so a single entry declaring both actions would tell the
user running `jailbee apply` about golden-image changes that have nothing to
do with `apply`. Split by reason, and let each entry name only the actions
that reason actually requires.

    UPGRADE_NOTES = (
        UpgradeNote(
            version=(1, 2, 0),
            actions=frozenset({"base_build"}),
            reason="install.sh now installs ripgrep and fd",
        ),
    )
"""


@dataclass(frozen=True)
class Watermark:
    """The version at which an action last ran in one repo.

    `observed` separates a run jailbee actually saw from the assumption
    written when a repo is first seen (see `load_or_backfill`). It sets the
    lower bound of the comparison: **exclusive** when observed — that
    version's own notes are satisfied — and **inclusive** when assumed,
    because at first sight the upgrade has just happened and an image built
    by that version cannot exist yet.
    """

    version: tuple[int, int, int]
    observed: bool


@dataclass(frozen=True)
class PendingAction:
    """One action that is owed, with the reasons and the watermark it beat.

    `releases` are the versions of the notes behind `reasons`, ascending and
    deduplicated. An assumed watermark survives upgrades — a repo first seen
    under 1.1.0 keeps that watermark while 1.2.0 runs — so the watermark alone
    cannot say which release changed anything, and rendering it as if it could
    advertises the new release's changes under the old release's number.
    """

    action: Action
    watermark: Watermark
    reasons: tuple[str, ...]
    releases: tuple[tuple[int, int, int], ...]


@dataclass(frozen=True)
class Pending:
    """Everything owed in one repo. Falsy when nothing is."""

    actions: tuple[PendingAction, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.actions)


def pending(
    current: str,
    watermarks: dict[Action, Watermark],
    *,
    notes: tuple[UpgradeNote, ...] | None = None,
    dismissals: dict[Action, tuple[int, int, int]] | None = None,
) -> Pending:
    """Return the actions owed in a repo with these watermarks.

    `notes` defaults to `UPGRADE_NOTES` and is resolved here rather than in
    the signature, so a test can pass its own manifest without the real one's
    contents — which change every release — leaking into the assertions.

    `dismissals` maps an action to the highest note version the user has
    marked read, and drops every note at or below it. A new reason always
    arrives carrying a new release number, so that single version is a
    complete record of which reasons were read — which is why `UpgradeNote`
    needs no identifier of its own. Omit it for the unfiltered view: the hint
    path passes it, `jailbee doctor` deliberately does not.
    """
    if notes is None:
        notes = UPGRADE_NOTES
    if dismissals is None:
        dismissals = {}
    now = parse_version(current)
    if now is None:
        return Pending()

    owed: list[PendingAction] = []
    for action in ACTIONS:
        mark = watermarks.get(action)
        if mark is None:
            continue
        floor = dismissals.get(action)
        firing = tuple(
            note
            for note in notes
            if action in note.actions
            and note.version <= now
            and (note.version > mark.version if mark.observed else note.version >= mark.version)
            and (floor is None or note.version > floor)
        )
        if firing:
            owed.append(
                PendingAction(
                    action=action,
                    watermark=mark,
                    reasons=tuple(note.reason for note in firing),
                    releases=tuple(sorted({note.version for note in firing})),
                )
            )
    return Pending(tuple(owed))


MAX_REASONS = 4
"""Reasons shown per action before collapsing into "... and N more".

A user who skipped several releases should get a readable hint, not a wall.
"""


def _dotted(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def fingerprint(item: PendingAction) -> str:
    """The dismissal fingerprint of one owed action: its highest firing release.

    Dismissing acknowledges the reasons shown *now*, so a later release that
    adds one above this brings the advice back. Shared by every surface that
    records or compares a dismissal, so they cannot disagree on the key.
    """
    return _dotted(item.releases[-1])


def format_advice(
    owed: Pending,
    *,
    max_reasons: int = MAX_REASONS,
    dismissed: dict[Action, str] | None = None,
    footer: bool = True,
) -> list[str]:
    """Render `owed` as plain lines for `tui.hint`.

    Returns lines rather than printing, so the wording is testable without
    capturing output and the caller owns the output stream.

    `dismissed` maps an action to the jailbee version it was marked read at.
    Only `jailbee doctor` passes it, and passing it changes the footer rather
    than hiding anything: doctor reports a dismissed action exactly as loudly
    as an undismissed one, which is what makes a dismissal that lasts until a
    new reason appears safe to offer at all.

    `footer=False` omits the "Run `...`" line and the dismiss/dismissed line,
    leaving only the header and reasons, for callers that render their own
    call to action.
    """
    lines: list[str] = []
    for item in owed.actions:
        command = ACTION_COMMANDS[item.action]
        version = _dotted(item.watermark.version)
        if item.watermark.observed:
            lines.append(f"Since this repo last ran `{command}` (jailbee {version}):")
        else:
            # No run was ever observed, so claiming "since this repo last ran"
            # would be a fabrication. Name the releases the reasons come from
            # instead — never the watermark, which is only where the repo was
            # first seen and is older than those releases after any upgrade.
            verb = "produces" if item.action == "base_build" else "writes"
            span = _dotted(item.releases[0])
            if item.releases[-1] != item.releases[0]:
                span = f"{span}-{_dotted(item.releases[-1])}"
            lines.append(f"jailbee {span} changed what `{command}` {verb}:")
        shown = item.reasons[:max_reasons]
        lines.extend(f"    - {reason}" for reason in shown)
        hidden = len(item.reasons) - len(shown)
        if hidden:
            lines.append(f"    - ... and {hidden} more (see the CHANGELOG)")
        if not footer:
            continue
        lines.append(
            f"    Run `{command}` in this repo (or `jb upgrade` for every repo) to pick these up."
        )
        if dismissed is not None and item.action in dismissed:
            lines.append(f"    Dismissed at {dismissed[item.action]} — still owed.")
        else:
            lines.append(f"    Or `jb dismiss {ACTION_KEYS[item.action]}` to stop repeating this.")
    return lines


def _bootstrap_row(prefix: str, version: str, now: datetime) -> RepoUpgradeState:
    """Construct the assumed-bootstrap row: both watermarks at `version`,
    neither observed. This is the single place the bootstrap shape is defined,
    so all callers that need to create a fresh row share the same structure.

    The `RepoUpgradeState` import is local on purpose: it keeps `db.models`
    (and the SQLModel metadata it registers) off this module's import graph,
    so the pure comparison helpers above stay importable without a DB.
    """
    from jailbee.db.models import RepoUpgradeState

    return RepoUpgradeState(
        container_prefix=prefix,
        base_build_version=version,
        base_build_observed=False,
        apply_version=version,
        apply_observed=False,
        updated_at=now,
    )


def _set_watermark(row: RepoUpgradeState, action: Action, version: str, *, observed: bool) -> None:
    """Write one action's watermark onto `row`. The only place the
    action-to-column mapping lives, shared by the repair path and `record`."""
    if action == "base_build":
        row.base_build_version = version
        row.base_build_observed = observed
    else:
        row.apply_version = version
        row.apply_observed = observed


def load_or_backfill(
    session: Session,
    prefix: str,
    current: str,
    *,
    now: datetime,
) -> dict[Action, Watermark]:
    """Return this repo's watermarks, writing the assumed row on first sight.

    First sight means an upgrade has just happened, so an image built by
    `current` cannot exist — the row is stored with `observed=False`, which
    keeps the comparison's lower bound inclusive so `current`'s own notes
    still fire. Anything older is deliberately water under the bridge: a repo
    that predates this bookkeeping gets no retroactive backlog.

    The row is written once, at first sight, and thereafter only read — the
    stored watermark is the record of history and a later run must never
    overwrite it. The single exception is the repair below.

    An action whose stored version does not parse cannot be compared against
    release-numbered notes, and since the row is otherwise never rewritten,
    simply dropping it would silence that action's advice for the life of the
    repo. It is repaired instead: rewritten as an assumed watermark at
    `current`, exactly the state a first sight under this version would have
    produced. (Such a version can only come from an install with no package
    metadata — `0.0.0+unknown`. Under one of those `pending` returns nothing
    anyway, so the repair is invisible until a real release runs.)
    """
    from jailbee.db.models import RepoUpgradeState

    row = session.get(RepoUpgradeState, prefix)
    if row is None:
        row = _bootstrap_row(prefix, current, now)
        session.add(row)
        session.commit()

    # Reading the columns into a plain dict here is load-bearing, not
    # stylistic: `commit()` above expires the instance, so these attribute
    # accesses are what re-SELECT them while the session is still open.
    # Deferring them past the caller's `with Session(...)` would raise
    # DetachedInstanceError.
    stored: dict[Action, tuple[str, bool]] = {
        "base_build": (row.base_build_version, row.base_build_observed),
        "apply": (row.apply_version, row.apply_observed),
    }
    marks: dict[Action, Watermark] = {}
    repaired = False
    for action, (raw, observed) in stored.items():
        version = parse_version(raw)
        if version is None:
            version = parse_version(current)
            if version is None:
                continue
            observed = False
            _set_watermark(row, action, current, observed=False)
            repaired = True
        marks[action] = Watermark(version=version, observed=observed)
    if repaired:
        row.updated_at = now
        session.add(row)
        session.commit()
    return marks


def record(
    session: Session,
    prefix: str,
    action: Action,
    version: str,
    *,
    now: datetime,
) -> None:
    """Mark `action` as observed at `version` for this repo.

    Called only after the action actually succeeded — a half-finished run must
    not silence the advice.

    When no row exists yet (a first-ever `base build` on a fresh install), one
    is created: the action that ran is observed, and the other gets the same
    assumed semantics `load_or_backfill` would have given it.
    """
    from jailbee.db.models import RepoUpgradeState

    row = session.get(RepoUpgradeState, prefix)
    if row is None:
        row = _bootstrap_row(prefix, version, now)
    # Assignment is no-op on freshly-bootstrapped path (where version was just
    # set), but load-bearing on existing-row path (where version may differ).
    _set_watermark(row, action, version, observed=True)
    row.updated_at = now
    session.add(row)
    session.commit()


def record_action(cfg: Config, action: Action, version: str, *, now: datetime) -> None:
    """Record that `action` just ran successfully in this repo, in the state DB.

    Opens its own session around `record`. Bookkeeping for the advice, and a
    courtesy like the advice itself: a state-DB problem must not turn a
    successful `base build` / `apply` / create into a failed command, hence
    the broad except.
    """
    from sqlmodel import Session

    from jailbee.db import get_engine

    try:
        with Session(get_engine()) as session:
            record(session, cfg.container_prefix, action, version, now=now)
    except Exception:  # bookkeeping only; must never fail a successful command
        return


def load_dismissals(session: Session, prefix: str) -> dict[Action, Dismissal]:
    """This repo's upgrade dismissals, by action.

    The `dismissed_notice` table is host-wide and shared with the deprecation
    family, so both filters are load-bearing: another repo's `apply` must not
    silence this one, and a deprecation notice's row is not an action at all.
    """
    from jailbee import notices

    rows: dict[Action, Dismissal] = {}
    for (key, scope), entry in notices.load_all(session).items():
        action = KEY_ACTIONS.get(key)
        if action is None or scope != prefix:
            continue
        rows[action] = entry
    return rows


def dismissal_bounds(rows: dict[Action, Dismissal]) -> dict[Action, tuple[int, int, int]]:
    """The comparison bound each dismissal sets, skipping any that cannot parse.

    An unparseable fingerprint is dropped rather than read as "dismiss
    everything": the failure mode of a bad row must be one advisory too many,
    never an action silenced for the life of the repo.
    """
    bounds: dict[Action, tuple[int, int, int]] = {}
    for action, entry in rows.items():
        version = parse_version(entry.fingerprint)
        if version is not None:
            bounds[action] = version
    return bounds


def advice_lines(
    session: Session,
    prefix: str,
    current: str,
    *,
    now: datetime,
    notes: tuple[UpgradeNote, ...] | None = None,
) -> list[str]:
    """The hint path: backfill if needed, compare, drop what was marked read."""
    marks = load_or_backfill(session, prefix, current, now=now)
    bounds = dismissal_bounds(load_dismissals(session, prefix))
    return format_advice(pending(current, marks, notes=notes, dismissals=bounds))


def doctor_lines(
    session: Session,
    prefix: str,
    current: str,
    *,
    now: datetime,
    notes: tuple[UpgradeNote, ...] | None = None,
) -> list[str]:
    """`jailbee doctor`'s read path: the same advice with nothing dropped.

    A dismissal silences the hint that decorates `jailbee ls` / `new` /
    `shell`; it never silences doctor. doctor is the place a user can always
    come back to, and that promise is the reason a dismissal is allowed to
    last until a new reason appears rather than expiring on the next upgrade.
    """
    marks = load_or_backfill(session, prefix, current, now=now)
    rows = load_dismissals(session, prefix)
    return format_advice(
        pending(current, marks, notes=notes),
        dismissed={action: entry.version for action, entry in rows.items()},
    )
