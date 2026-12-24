# Container orchestration

A human can give one container the right to **orchestrate**: its agent then
starts child containers, talks to them, brings their commits into its own
repo and cleans up after them, without asking anyone each time. The grant is
set on the host and bounds everything the agent can do.

## Child GitHub proposals

Children cannot stage GitHub writes, including after adoption when the role
marker identifies them as children. They send the exact repository, target and
content to their orchestrator with `jailbee inbox send message --text "..."`
(or `--kind question` when a result is needed). The orchestrator stages the
proposal in its own outbox with `jailbee issue` or `jailbee pr`; the human
reviews and publishes on the host. Never write GitHub outbox files or create
outbox directories by hand. See [container commands](commands.md#in-container-outbox-commands).

On done, pending child GitHub proposals cause the broker to keep the child and
report the leftovers even when its policy is already keep. Broker stop records
the pending count; an externally stopped child without a recorded count has
unknown outbox state and is conservatively kept for inspection.

## Overview

The motivating workflow is a bug backlog. An orchestrator container reads the
tickets from GitHub (the container's `gh` is read-only, which is enough),
starts one child per bug, each with its own prompt, and waits for the
children's "done" messages. For each one it imports the child's branch,
merges it, and destroys the child to free a slot for a queued one. At the end
it offers the combined work as a pull request through the existing
[PR outbox](commands.md), which a human publishes.

The container never gets host access. Every action is a manifest the agent
sends through the container's broker socket; a host-side
[broker](#the-broker) validates it against the grant and acts. Manifests are
narrow, validated schemas, never shell strings.

Roles:

- **Orchestrator**: a container that holds a grant. It may do what the grant
  permits.
- **Child**: a container the broker created for an orchestrator or the host
  user adopted into its topology. It can only send messages to that
  orchestrator. A child never orchestrates.
- **Ordinary container**: neither. Nothing changes for it.

A grant permits orchestration; it does not request it. This matters most
when `default_profile` grants every new container. Once the user asks for
child containers and the `jailbee-orchestration` skill is loaded, the agent
keeps the orchestrator role for the session, saving its context for watching
children, merging work, reviews and conversation with the user.

For each new task, it investigates in its own container, using a subagent
for anything beyond a few lookups, then chooses the implementation vehicle.
All code, test and config changes go to a child, including small feature
requests and review findings; a cheap runner is fine and one child may group
findings. The child implements, tests and commits; the orchestrator merges
or stages its work on `done`. Its branch receives code changes only through
child merges and their conflict resolutions; apart from resolving those
conflicts, it makes no direct code changes in its own container unless the
user explicitly asks. Light text changes (docs, skill wording, tickets or
plans) go to a fresh subagent (or a forked copy of the agent's own session, not a `fork` child
container) when saving context matters; tiny text edits can be done inline.
No-run text edits may use a subagent in a separate git worktree when they
would collide with the orchestrator's tree. Beyond those tiny text edits,
the orchestrator does other work itself only when it needs its own live
environment or the user asks. Subagents remain the tool for investigation
and review here, and for plan tasks inside a child.

## Grants

A grant is stored in the orchestrator's Incus config
(`user.jailbee.orchestration.grant`), which the container cannot write, so it
cannot widen its own grant. It holds:

```yaml
max_running_children: 4
operations: [spawn, message, import, restart, stop, destroy, rights, refresh]
grantable:
  mounts: [data, docs]                  # names of the repo's optional mounts
  loose: false                          # may set a child to loose network
  egress: ["pypi.org", "*.npmjs.org"]   # extra egress hosts for children
```

`spawn` and `message` are implied by any grant. A new grant without
`--profile` starts from the configured
[`orchestration.default_profile`](config.md#orchestration), so the defaults are
yours to set. Without one, fields you omit default to 4 running children,
operations `spawn message import restart stop destroy rights refresh`, nothing grantable.
Leave `destroy` out with `--deny destroy`.

```bash
jb orchestrate grant bugs --children 4 --mount data --egress pypi.org
jb orchestrate grant bugs --profile bugfixer     # start from a configured profile
jb orchestrate show bugs      # the grant, what this repo leaves of it, running children
jb orchestrate ls             # every container of this repo with a grant (--json)
jb orchestrate messages [bugs] [--all]  # the broker's stored messages, read-only (--json)
jb orchestrate revoke bugs
jb orchestrate adopt bugs worker1 worker2
jb orchestrate release worker1
```

`grant` takes `--profile`, `--children`, `--allow OP` / `--deny OP`,
`--mount M` / `--clear-mounts`, `--loose` / `--no-loose` and `--egress H` /
`--clear-egress`; each repeatable flag can be given several times. Fields you
do not name keep their current value (or the profile's, or the defaults).
Granting again edits the grant. A missing container is picked
interactively, as for every command; `revoke` always shows the picker.
`jb orchestrate grant` also makes sure the [broker service](#the-broker) is
running.

Over remote SSH, `grant` needs the host's `remote.ssh.orchestration` setting
(`ssh` by default; `off` refuses it). `ssh` limits the grantable mounts, loose network and egress
to what the session could do itself (`remote.ssh.mounts`, `remote.ssh.network`;
`mount_roots` never); `orchestrator` limits them to the orchestrator's
permanent rights. The child limit and operations are always adjustable,
narrowing is always allowed, and elements the stored grant already holds are
kept. The check happens when the grant is made, so later turning the remote
settings off does not narrow stored grants. See
[Security](security.md#remote-ssh) and [config](config.md#remotessh).

Revoking stops new spawns and other operations and drops queued spawns.
Existing children are untouched and stay children.

### Publish the orchestrator's own outboxes

Publishing is opt-in, separate from child `operations`. A grant without
`publish` has no publish rights; children never receive them. The broker uses
the host user's GitHub/git credentials and the same locks, freshness checks,
expected fields, receipts and journals as manual publication.

```yaml
publish:
  issues: [create, edit, comment, comment_edit, labels, assign_self, state, sub_issue, dependency]  # own repo and submodules
  projects:
    - board: acme/7
      actions: [add, set, remove]                    # set implies add; set covers clear
  foreign_issues:
    repos: [someorg/upstream-lib]               # case-insensitive owner/name, or ["*"]
    actions: [comment]
  pull_requests: true
  pr_reviews: false
  pr_comment_edits: false                       # edit submitted PR review comments
  pr_state: false                               # close and reopen any own-repo PR
  max_actions_per_hour: 30                      # 1..500
```

```bash
jb orchestrate grant bugs --publish-issues comment,state --publish-prs
jb orchestrate grant bugs --publish-project acme/7=add,set
jb orchestrate grant bugs --publish-project acme/7=none  # remove this board's rights
jb orchestrate grant bugs --publish-foreign-issues someorg/upstream-lib:comment
jb orchestrate grant bugs --publish-pr-reviews --publish-rate 10
jb orchestrate grant bugs --publish-pr-state
jb orchestrate grant bugs --no-publish
```

Project rights are board-scoped and separate from issue rights: `projects`
contains `{board: owner/number, actions: [add|set|remove]}` entries. No
wildcard applies. `set` implies `add` and covers clearing a field; each project
action uses one publish-rate slot. Foreign issue grants do not grant project
rights, and project grants do not grant rights to foreign issue actions. The
terminal dashboard exposes **Publish projects** beside the other publish-rights
editors; its board picker supports adding a board and editing its action rights.

Closing or reopening a PR is a `state` action in the PR manifest and needs
`publish.pr_state`. The right stands alone: it neither needs nor is implied by
`publish.pr_reviews`, and it is capped by the repo cap and narrowed for children
like the other publish rights. A manifest of only `state` actions publishes for any
numbered PR of the orchestrator's own repository, bound or not, so an orchestrator
can close old PRs or reopen several (`jailbee pr state 12 15 closed` stages one
manifest per PR; publish each). A PR in another repository is refused. A manifest
that mixes `state` with comments, replies or a description still needs what those
actions need (`pr_reviews`, a bound PR); the state action does not widen them.

`comment_edit` covers editing the body of an existing issue or PR conversation
comment. Publication still refuses a comment written by any account other than the
host's publishing account, or one changed since staging. `comment` does not
imply it. Editing a submitted PR review (line) comment is a `comment_edit` action in
the PR manifest and needs its own right, `publish.pr_comment_edits`, which requires
`publish.pr_reviews`: `pr_reviews` does not imply it, and a PR manifest containing a
`comment_edit` is refused at the publish gate without it. Replies and comments
are unaffected, and an edit an earlier run already published no longer needs the
right. The repo cap narrows it like the other rights. Turning `pr_reviews` off
(`--no-publish-pr-reviews`, or the dashboard toggle) also clears
`pr_comment_edits`, and `grant` says so; explicitly requesting the edit right
without reviews is refused, while an inherited default that holds edits without
reviews is narrowed to no edits. The dashboard's orchestration menu has a
"Publish PR comment edits" row beside "Publish PR reviews".

`sub_issue` and `dependency` cover adding and removing native sub-issue and
"blocked by" links. `create` does not imply them: a create staged with
`--parent` or `--blocked-by` carries its links as separate actions, so
publishing it needs those kinds too.

Assignment has two kinds. `assign_self` covers only assignees changes whose
logins all equal the publishing account, compared case-insensitively after
`@me` is resolved. That includes removal: `assign_self` lets the orchestrator
unassign the host user (`remove: ["@me"]`), also from issues the user
claimed by hand. `assign` covers any login and implies `assign_self`. A
repo cap can narrow `assign` to `assign_self`. Publishing needs `assign` when
an action adds or removes another login, or when no publisher login is known.
Over remote SSH, adding either kind, or going from `assign_self` to `assign`,
counts as widening.

`--publish-issues none` clears issue rights. Repeatable
`--publish-foreign-issues REPO:KINDS` replaces the foreign block; every listed
repository must use the same kinds. `--publish-foreign-issues none` clears the
foreign block alone. `--publish-prs/--no-publish-prs` and
`--publish-pr-reviews/--no-publish-pr-reviews` and
`--publish-pr-comment-edits/--no-publish-pr-comment-edits` toggle their rights.
`--no-publish` clears everything and is exclusive with other publish flags.
A bare `grant` keeps existing publish rights. `show` and `ls` display them;
the terminal dashboard's `Orchestration…` menu shows and edits them too.
Profiles may carry the same block; the repo cap intersects rights and takes
the smaller rate, while `publish: false` forbids publication.

Every publication the broker performs is recorded in the Sent log with publisher
`orchestrator` (`jb outbox sent ls`; see
[git-bridge](git-bridge.md#the-sent-log)).

After staging a manifest in its own issue or PR outbox, the orchestrator sends:

```bash
jailbee inbox send publish --issue close-12.json --wait --until done --json
jailbee inbox send publish --pr imported-branch.json --wait --until done
```

The version-1 protocol request is
`{"version":1,"type":"publish","id":"publish-unique","outbox":"issue","manifest":"close-12.json"}`.
The target is a bare JSON file name, never a path or `.progress.json` file.
The broker checks every pending action before acceptance and again under the
domain lock. Any uncovered kind or repository refuses the whole request.

Acceptance replies `started`; a later `done` lists result URLs and created
issue numbers in manifest order. `--wait --until done` waits for the final
`done` or `failed`, bounded by `--timeout` (default `30m`; `none` is unlimited).
It can run alongside the ordinary inbox waiter. Exit codes are 0 for done,
1 for failed/refused and 3 for timeout; a timeout does not cancel publication.
Plain `--wait` still returns the first status, possibly `started`.

`--json` prints one JSON object. With `--wait`, this is the matching status;
its `results` array contains applied issue actions in manifest order with
`index`, `kind`, `repo`, `issue` and `url`. Filter `kind == "create"` for
new issue numbers. Failed statuses can contain partial receipts; PR statuses
currently contain an empty array. Without `--wait`, JSON contains the request
`id` and initial `state`. For staging scripts, `jailbee issue create --json`
prints `{"name": "001-....json"}` (not supported with `--batch`).
A worker failure replies `failed`. An uncertain outcome, including a broker restart during
publication, is never retried automatically: ask the human to inspect
`jb outbox` on the host. Use a new request id for a deliberate retry.

Source publication cannot force-push, use the default/base branch as head,
or overwrite an existing upstream head unless it belongs to a PR bound to
this container. New PRs use the default base; bound updates keep that PR's
base. Updates require an authored `BranchPrMap` binding created by this
container's source publication; review-only PR/stacked labels and adopted
bindings do not authorize pushes. PRs opened here retain authorship for later
updates. Updating any PR opened some other way remains a host step. Review comments and replies target only bound PRs in the own repository,
never foreign repositories or submodules. Description rewrites additionally
require an authored, non-adopted source-PR binding; review-only labels do not
authorize editing someone else's title or body.

Only one publish runs per orchestrator. Its full pending-action count is
reserved against a sliding-hour cap before starting, including failed or
partially applied attempts. A publish that the in-lock policy refuses before
any GitHub mutation gets its reservation back; failed or partly applied
attempts keep theirs. One source
publish costs one action. Revocation or `--no-publish` refuses new requests;
an already accepted worker finishes and reports its result.
The broker writes finished requests, action kinds/repos, URLs and outcome to
`publish-log.jsonl` under its state root (`~/.local/state/jailbee/orchestration/`).
Existing outbox receipts and history remain available through `jb outbox`.
A worker shutdown that leaves a review outcome uncertain also leaves a
host-side block for that instance and manifest name: further broker requests
for it are refused until the human resolves the outbox on the host. A manual
host publication is not subject to this broker block. Do not rename and
resubmit an uncertain manifest. The broker waits up to 25 seconds for workers
on shutdown/upgrade; later recovery never automatically retries a cut request.

Over SSH, granting publish rights requires the session's command policy to
permit the equivalent manual operation: `issue apply`, `pr push
--source-manifest`, or `review apply`. The same router policy checks these
permissions; enabling `orchestrate grant` alone does not unlock publishing.

### Adopt running containers

The host user can adopt existing containers into an orchestrator's topology,
including stopped containers. The orchestrator must hold an effective grant;
each child must belong to the same repo and must not be mount-mode, hold a
grant, have children, or already belong to a different orchestrator. Adoption is
refused if the resulting number of running children exceeds the effective cap.
An existing child of the same orchestrator is left unchanged.

Adoption clears stale child-state labels, records the parent and sets the
on-done policy to keep. It sends an `adopted` inbox message to each side, but
does not create an import baseline or runner, relaunch an agent, or start
supervision. Destruction therefore requires an import first or `--force`.
To supervise a hand-started agent, ask the user to close it before using
`jailbee inbox send restart --child C --agent-only`; otherwise a second agent
may be launched. `JAILBEE_ROLE=child` is set on the next agent launch, not in
the existing session.

`jb orchestrate release` removes the relationship, child-state labels, watch
and pending state. It revokes orchestrator-owned rights but leaves user-owned
rights intact, and refuses while an autostart run is live. Release removes the
child role marker before clearing the parent label. A stopped child retains
its relationship: start it and retry release so marker cleanup can be verified.
Cleanup failures likewise retain the parent for retry. An agent launched with
`JAILBEE_ROLE=child` must be relaunched after release to drop its old environment.
If no child is
named, release always prompts and is refused without an interactive terminal.
Over remote SSH, adoption requires `remote.ssh.orchestration` to be enabled;
release is allowed as a narrowing action without that setting.

### Profiles

Named profiles and an optional default live in the `orchestration:` block of
the global config and the host-local config (`jb config edit --local`):

```yaml
orchestration:
  profiles:
    bugfixer:
      max_running_children: 5
      grantable: { mounts: [data] }
      default_runner: { agent: claude, model: opus }
  default_profile: bugfixer   # applied to every new container when set
```

A profile may set `default_runner` for children of its holder; the runner is
copied into the container preference along with the profile's rights.
A profile is copied into the grant when it is applied. Editing the profile
later does not change grants already given; running `jb orchestrate grant
--profile` again does. `default_profile` is applied when a container is
created, never to a child, and not to a mount-mode container. Where a local
profile has the same name as a global one, the local one wins.

Save a container's stored grant as a profile with `jb orchestrate profile save
bugs reviewer`. The profile is written to `global.yaml`; `--force` replaces an
existing global profile. Saving is refused while `repos/<prefix>.yaml` defines
that name, because the host-local profile would override it.

The repo layer (`.jailbee/config.yaml`) is different: it can only **narrow**.
It cannot define profiles or a default, but may set:

```yaml
orchestration:
  allowed: false              # no container of this repo may orchestrate
  max_running_children: 2     # cap
  mounts: [docs]              # only these mounts may ever be granted to children
  egress: ["pypi.org"]        # only these egress entries
  loose: false                # children may never be loose in this repo
```

The reason is that a mount-mode container can write the host checkout's repo
config, so a widening there would let a container raise its own rights. The
cap applies when the grant is made and again at every broker check;
`jb orchestrate show` prints the effective grant when it differs.

A grant is refused for a mount-mode container (it can neither fork nor
import), for a child, and for a container of a repo that is not registered
(`jb apply` registers it).

### Child rights

When the orchestrator spawns a child it names the child's rights: `mounts`,
`loose` and `egress`. The broker refuses the spawn if any right exceeds the
grant:

- each mount must be in `grantable.mounts` and be one of the repo's optional
  mounts;
- `loose` only if `grantable.loose` is true;
- each egress host must match a `grantable.egress` entry (the same matching as
  `egress_allow`), or effective `grantable.loose` must be true and the entry
  covered by the repo's egress cap (if one is set). Loose implies narrower
  egress permission for both spawn and runtime grants.

All of it is also subject to the repo's cap. A child gets exactly these rights
and nothing else: it inherits only git commits from the orchestrator. Mounts
are attached persistently and loose is its network mode, with no timeout.

The child's own head is treated as untrusted. If the branch it starts from
contains an [autostart](config.md) step that wants `network: loose` or a
mount, the spawn is accepted only when the child's rights already include that
mount, and, for a loose step, `loose`. Otherwise the spawn is refused with the
reasons, so an orchestrator cannot commit its way to more than its grant.

### Change runtime rights

The `rights` operation (included in new grants by default) lets an orchestrator
change its own child's rights, never its own. Granting uses the current grant
and repo cap, just like spawn; revoking requires an active grant but not the
`rights` operation. A removed grant disables both.

```bash
jailbee inbox send rights --child fix-12 --egress pypi.org --for 5m --wait
jailbee inbox send rights --child fix-12 --mount aws --for never --wait
jailbee inbox send rights --child fix-12 --revoke-mount aws --wait
```

Every grant requires `--for`: a positive duration, at most 24h, or `never`.
One duration covers all granted items. Prefer an egress host over loose, a
bounded duration over `never`, and revoke when the need ends. The existing
60-second refresh timer takes timed rights back, including timed egress;
clock deadlines survive host restarts. Stopped containers keep the changes
for their next start, and mounts are attached as instance devices.

Revocation touches only rights orchestration gave, not rights a human added
by hand; a right whose live expiry no longer matches the recorded deadline
counts as the human's. A grant never touches a right held by hand (it is
reported as `held by hand; left as is`). A timed grant never shortens a right
orchestration owns: the later deadline wins, and `never` removes an expiry. Spawn and permanent
runtime rights live in the child rights label; timed provenance is separate.
There is no restart-time escalation check. Requests are preflighted before
changes, revoke before grant, and roll back on application failure (best effort).
Applied requests are journalled; no human notification is sent. Existing
network/mount views reflect the changes.

A child may send a revoke-only `rights` manifest for itself (omit `--child`
or name itself). It cannot include `grant` or name another child; the refusal
is `children may only revoke their own rights`. Successful relinquishment
sends its orchestrator a note. Requests for additional access stay `question`
messages.

## Primary agent and initial prompt

A child starts its work from an initial prompt. The prompt goes to the repo's
**primary agent** as its first message, on the command line at launch. It is
sent once: later starts of the container run the plain agent command, so a
restart never repeats a task.

- `primary_agent: auto` (default) or an agent name picks which agent that is.
- `agents.<name>.prompt_args` says how the agent takes a first message. The
  presets for `claude`, `codex` and `opencode` set it.
- `jb new <branch> --prompt FILE|-` and `jb fork <source> <branch> --prompt
  FILE|-` use the same mechanism by hand.
- The prompted agent launches only after every autostart stage, deferred
  ones included, has run, so a child never starts its task before its
  container is ready. A failed stage stops the run before the agent
  launches, and the spawn is reported `failed`.

An agent without `prompt_args` cannot take a prompt; the request is refused
up front. See [Primary agent and initial
prompt](agents.md#primary-agent-and-initial-prompt) and the
[`primary_agent`](config.md#primary_agent) key. For a child, the broker
prepends a short fixed preamble naming its orchestrator and the child skill,
and sets `JAILBEE_ROLE=child` and `JAILBEE_ORCHESTRATOR=<name>` in the
agent's environment.

## Fork warm paths

Fork spawns seed the source's Git-ignored build outputs from `fork.warm_paths`
using btrfs reflinks, before mounts, caches and autostart. They seed HEAD forks
only: a dirty source, a source that moved past the pinned fork commit, a non-HEAD
`--ref`, or another storage driver is skipped with an advisory. A reflink failure
never falls back to a full copy and never fails the fork. While warming runs,
the source's entire repository snapshot is visible read-only to the child,
including ignored secrets such as `.env`; fork only to trusted children.
Paths equal to or below later mount targets are skipped rather than copied
into storage that would immediately be hidden.

For `jailbee inbox send spawn`, repeatable `--warm PATH` replaces the configured
list; `--no-warm` disables it. The flags are mutually exclusive and are refused
with `--new` or `--pr`. The version-2 fork manifest field is `warm_paths`:
omitted uses configuration, `[]` disables seeding, and a non-empty list replaces
configuration. Patterns are repo-relative globs of ignored paths (`*` does not
cross `/`; `**` matches zero or more segments). Unmatched patterns get a note.
See [`fork`](config.md#fork).

## Autostart stage selection

`spawn` and `restart` accept optional `autostart_profile: "NAME"`, also
available as `jailbee inbox send spawn|restart --autostart-profile NAME`.
Names are validated against the host repo's [autostart profiles](config.md#profiles).
Spawn passes the choice to creation; restart stores it before booting, runs
missing one-shot stages, then the selected start stages in a background boot
worker. Ordinary restarts return `started` with a log path, keeping the
broker responsive and reserving the child's capacity while it boots. A later
setup failure is also recorded in the job and log and reaches the orchestrator
as a second status, `failed` (``restart of child `x` failed: ...``), for the same ref;
it does not free a running child's slot.
Queued requests
remember the selection and revalidate it before starting. An unknown name is
refused with ``autostart profile `NAME` is not defined``. This field selects
stages, not the agent or its LiteLLM profile; omit it to use the creation
default or keep a child's existing choice on restart.

For a light child, `jailbee inbox send spawn --branch task --services web --wait`
starts only `web` and its dependencies; restart also accepts `--services`.
The equivalent manifest field is `services: ["web"]` (at most 32 names).
An empty list or `--services ''` starts none. Omission uses the profile or all
services on spawn and preserves an explicit selection on restart. An explicit
selection overrides the profile's service set only; nonservice stages still follow
the profile. Services are prepared once per container and service, including
newly selected dependencies. Child preparation cannot exceed its stored rights.
For ordinary containers, preparation cannot exceed the elevation approved at
creation; legacy containers fall back to host-effective declarations. Re-assess
the configuration and use an accepted host or orchestrator refresh to widen
approval for successfully prepared services. An in-place profile switch starts safe services but
defers unprepared elevated services and their dependents until the next restart. Neither `services` nor `--services` can be combined with
`agent_only` / `--agent-only`.

## Refresh a child's services

After `update --merge` changes dependencies or migrations, or when a child asks,
use `jailbee inbox send refresh --child C --services db,web --wait`. The
`refresh` operation must be granted. For an existing grant without it, run
`jb orchestrate grant ORCHESTRATOR --allow refresh` on the host; a bare grant
preserves the existing operations. Final status reports per-service outcomes,
including cascaded restarts. The
accepted plan may contain child-edited commands: the orchestrator authorizes
their execution within the grant and repository cap. Restricted SSH cannot run
host service refresh, even with network and mount unlocks.

If a managed agent is running, an elevated refresh requires its known session and
idle state, pauses it, restores the network and mounts, then resumes the same
session, even if prepare failed. A failed prepare skips later prepares and the
restart; the resumed agent receives the outcomes and a continuation prompt.
Unknown agent state or session, insufficient rights, a busy child, background
commands other than inbox waiters or a foreign live agent causes refusal. A
waiting agent (for example at a permission prompt) is refused too unless its
transcript proves no background subagent or workflow runs, so one with
subagent or workflow history usually needs `--force`. Use `--force` only after
the child confirms its work is paused or stopped; it bypasses only the idle and
background-command checks. It never permits interrupting a working child. On the host `--yes` only consents to foreign
agents remaining active during elevation; it does not force the idle check.

If restoration cannot be confirmed, resume is withheld and the failure reports
recovery commands such as `jb net strict` and, when needed, mount removal. If
supervision registration fails after restoration, resume is also withheld; the
failure preserves service outcomes and reports a recovery command. Once safe,
recover supervision with `jailbee inbox send restart --child C --agent-only
--resume SESSION --text 'Continue your task.'`.

The detached refresh worker continues across a broker restart; a final status
for a stopped orchestrator is parked for delivery. A retry of a saved final
status retries delivery only, not prepare. If execution was interrupted and its
outcome is uncertain, inspect the child and its services manually before sending
another refresh: prepare commands such as migrations might already have run.
Durability across host power loss is not guaranteed.

## Reuse a running worker without autostart

Use `jailbee inbox send restart --child C --agent-only --text "Next task"`
(or manifest `"agent_only": true`) for a persistent worker kept with
`on_done: "keep"`. The child must be RUNNING. Relaunch is allowed after accepted
`done`, after its previous monitored agent has ended (reported/reportable as
`blocked`), or when a fresh probe under the mutation lock proves the live agent
idle. Live-agent acceptance requires a matching session in `idle` with no
background processes, or `shell` with only exact `jailbee inbox wait ...`
commands below its background shells. Python module entry points, including the
container's `python -P -m jailbee.container_main inbox wait ...` wrapper, are
recognised only with `-P` (safe-path mode), in both shell text and process leaves. Plain `bash`, `sh` or `dash -c` waiter invocations remain supported.
Claude Code's Bash-tool wrappers (`bash` or `sh` with exactly `-c SCRIPT`) are
recognised semantically: prefix commands may use a fixed set of setup builtins
(`shopt`, `set`, `unalias`, `unset`, `export`, `declare`/`typeset`, `cd`,
`true`/`false`, `:`, `umask`, `hash`, `alias`), optionally via `builtin` or
`command`, or source a file directly under the user's `.claude/shell-snapshots/`.
Explicit command rebinding (`hash -p`, alias definitions) is refused.
Setup arguments containing `=` refuse for every builtin: shell keyword/POSIX
modes can turn even `: NAME=value` into a persistent environment assignment.
`export`/`declare`/`typeset` accept only bare variable names and `-r`/`-x`/`-p`
flags (or combinations); assignments and function/nameref flags refuse.
Even bare names refuse for `PATH`, `LD_*`, `PYTHON*`, `BASH_ENV`, `ENV`, `IFS`,
`CDPATH`, `SHELLOPTS`, `BASHOPTS`, `PS4` and `PROMPT_COMMAND`, and `unset`
refuses the same names.
`readonly` and `local` are not allowed setup commands.
Brace groups of those commands are allowed, and so is Claude Code's
`LD_LIBRARY_PATH` sanitizer group (`{ 'eval' '<sanitizer>' 2>/dev/null || :; }`,
Claude Code 2.1.345 and later), but only as its exact text. A refusal names the
first busy process or an unrecognised shell wrapper (`busy: non-waiter process
\`COMM\` (pid N)`, `busy: unrecognised shell wrapper \`COMM\` (pid N)`); `process
state unknown` is left for a process tree that changed while it was probed.
Nonbuiltin calls, other sources,
`eval`/`exec`/`trap`, subshells, substitutions, pipes and backgrounding refuse.
Exactly one top-level plain waiter or single-quoted waiter `eval` is required.
The waiter may redirect only to/from `/dev/null` or merge stderr into stdout.
After it, only one cwd capture (`&& pwd [-P] >| PATH` or `; pwd [-P] > PATH`)
is permitted; queued work, compound-command waiters and unparseable wrappers
refuse. Setup text can vary across Claude versions without an exact-text update.
Residual trust: Claude's shell-snapshot contents are trusted; snapshot-defined
functions or aliases named `jailbee` or `eval` could hide work after the waiter.
The probe does not inspect sourced function bodies, verify executable paths or
symlink targets named `jailbee`/`python*`, or detect processes forging their own
command lines. Each waiter must have no descendants, and both cases require
readable activity proving no subagents remain: for Claude, every
background-work count on the latest turn-end record (background agents,
workflows) is zero (finished or paused subagents and the inbox monitor are
not counted), or the session never started a subagent or workflow. A turn that
ended with input still queued, or just taken from the queue, refuses too: that input
is about to start the next turn. Only
known session metadata may follow that record; any other record, including a
metadata type a newer Claude Code adds, makes the evidence unknown and the
restart refuses until JailBee learns the type (workaround: exit the agent). Process identities,
child sets, commands and matching session/activity evidence are checked again
immediately before killing the old window; changed or unreadable evidence
refuses relaunch. `busy`, `waiting` (including permission
prompts), other background commands, and unknown/unreadable evidence are refused
with a reason. `inbox send --wait` and `service logs --wait` are not idle waiters.
There is no force option. Active startup workers also prevent relaunch.
Without the flag, a running child is still refused with "stop it first".
A kept worker stays reachable between tasks. Interactive Claude Code sessions
receive the automatic JailBee inbox monitor; non-Claude agents, headless Claude
sessions and sessions without the monitor keep `jailbee inbox wait --timeout
none` in the background, re-arming it after handling messages.

Only the agent tmux window is replaced. Container boot, setup stages and all
`on_start` actions are skipped; existing services stay running. The fresh
session receives the prompt with the usual child preamble as its first input.
Runner options work exactly as ordinary restart: omit to keep, name
`--agent`/`--profile`/`--model` to change, or use `--default-runner`.
`--on-done` may change the completion policy. `--autostart-profile` is refused
with `--agent-only`, since no autostart runs.

The child already occupies its running slot, so this action adds no slot or
reservation and never queues, even at the running-child limit. It returns
`started`, followed by `done` after ready-and-alive confirmation; an early
failure returns `failed`, and later exit without accepted child `done` sends
`blocked`, just like spawn/restart. For shared-state rework, send `update`
first and include merging the imported ref in the new task; the broker never
merges it itself.

## Runner: which agent a child runs

A `spawn` or `restart` manifest may carry an optional `runner`: `agent`
(`claude` or `claude-jb`), `profile` (a LiteLLM profile, `claude-jb` only) and
`model` (`fable`, `opus`, `sonnet` or `haiku`). It rewrites the Claude
command of the repo's `agents.claude.command` for that child. When omitted on
spawn, the container default applies, then the local, repo, or global
`agents.default_runner`, in that order; without any default the child
runs the repo's primary agent as configured. Set the container preference with
`jb orchestrate grant bugs --runner-agent claude-jb --runner-profile grok --runner-model sonnet`;
`--runner-profile` and `--runner-model` require `--runner-agent`. Use
`--clear-runner` to remove the container preference and fall back to config.
Reapplying `--profile` also clears the container preference unless a runner is
specified or the profile names one. `jb orchestrate show` and `ls` display the
effective preference; the dashboard offers a default runner entry. This preference grants no rights.
On `restart`, an absent `runner` keeps the child's previous one, while
`"runner": null` selects the current effective default, or clears the runner
if no default is configured. The runner is stored on the child as a label and
shown on its dashboard card.

`claude` and `claude-jb` are the same Claude Code harness and share one session
store, so a restart with `--resume` can switch runner, for example from
`claude-jb --profile codex` to `claude` when a provider quota runs out. If the
new runner's context window is smaller than the session, Claude Code compacts it
on resume.

A runner that cannot be honoured (Claude not enabled, no `prompt_args`, a
command that is not `claude`/`claude-jb`, LiteLLM disabled, an unserved
profile or a tier the profile lacks) is refused with the reason; it never falls
back to the default. Orchestrators run `jailbee inbox runners` first to see
the configured default and available profiles and tiers. Omitting `runner` on
spawn starts the default. They may choose a cheaper tier for routine,
well-specified work or a stronger tier for hard or open-ended work, following
the user's model guidance; when in doubt they use the default. They keep the
default's agent and profile unless the guidance says otherwise. A restart
without `runner` keeps the child's runner; `--default-runner` selects the
current default. A refusal is reported to the human, not retried with another
model. Without a configured default, the command shows `default: omit runner`
and the launch agent, or `unknown` when that agent is not known.

## The broker

The broker is a systemd user service, `jailbee-broker.service`. `jb init` /
`jb setup` install and enable it, and `jb orchestrate grant` starts it if it
is not active. It is always on: every ~5 seconds it checks each running
orchestrator and child for new manifests, and with no running orchestrator or
child it slows to one check every 60 seconds. `jb doctor` reports whether the
unit is active. Container-creation workers it starts outlive a broker restart.
When a different jailbee version is installed, the broker finishes its round
and exits with status 75, and systemd starts it again on the new code;
`make install` restarts it as well, which also covers a reinstall of the same
version. A unit written by an older `jb setup` restarts it too, but logs the
exit as a failure until `jb setup` rewrites the unit.

Every container gets its broker socket device when `jb new` creates it, but
the socket itself appears only when a broker round binds a listener in that
directory. While such a fresh directory (under two minutes old) is not yet
served, the broker starts its next round about 5 seconds after the last one
instead of waiting out the 60-second idle interval; a round only serves a
running container. Container commands (`jailbee issue`, `jailbee pr`,
`jailbee outbox`, `jailbee inbox`) retry a missing or refused socket for 10
seconds (`JAILBEE_BROKER_RETRY_SECONDS` overrides it) before exiting 4, so
staging right after a container boots normally waits for that round rather
than failing. With the broker stopped they exit 4 after the retry.

The broker logs to the user journal (`journalctl --user -u jailbee-broker`).
Each creation or restart worker it starts writes its own output to
`~/.local/state/jailbee/logs/<container>-<timestamp>.log` (`$XDG_STATE_HOME`
when set). A `failed` status whose worker left no error does not name that
file, since statuses reach the container; the broker log does.

For each manifest the broker validates it, acts on it at most once, deletes
it, and answers with a `status` message in the sender's inbox: `queued`,
`started`, `done`, `failed` or `refused`, with a detail. Spawn and restart
return `started` (or `queued`, then `started`), followed by `done`
(``child `<short>` is ready; agent is alive``) only after setup finishes and
the actual prompted process survives two observations at least two seconds
apart. Failure to start within 120 seconds after setup, an immediate exit,
or a failed boot/setup returns a final `failed` for the same ref. A child that
already reported done before readiness was confirmed still gets a final `done`
(``child `<short>` is ready; it already reported done``), so the ref always ends.

Use `jailbee inbox send spawn --wait --until done` or `jailbee inbox send restart
--wait --until done` to wait for readiness before sending a follow-up message.
An early message is refused with ``child `<short>` is still being created; message
was not queued``; after the completion wait returns 0, messages pass the startup
gate. If the child has already finished and stopped, messages are queued until it
runs again.
The wait passes through `queued` and `started` to final `done` (exit 0) or
`failed`/`refused` (exit 1). A queued request may wait for a free running slot.
One `--timeout` covers acceptance and readiness (default `30m`; `none` is
unlimited); expiry returns 3 and does not cancel startup. Inspect the inbox before
retrying. Plain `--wait` keeps its first-status behavior. `--json` prints one JSON
object: the matching status with `--wait`, or the request ID and state without it.

The broker continues monitoring that process. Any exit without an accepted
child `done` sends the orchestrator a `blocked` message, including exit 0,
nonzero exits and signals. The detail includes the exit status and signal
name when known, and up to 4096 characters from the last 30 tmux output
lines when the pane survives. If the wrapper itself or the container dies,
the broker reports that the process disappeared; an unavailable exit status
is explicitly unknown. Accepted `done` and successful broker `stop`/`destroy`
end monitoring; a restart starts a fresh run. External kills/stops are not
silenced. A refused `done` does not finish the run. Transient probe errors
are retried, not misreported as death. Existing children need a broker
restart request to acquire the new supervision. At most 32 manifests per
container are read per round.

A live prompted agent that waits for input without accepted `done` also
triggers an `idle` message. The default threshold is 15 minutes, configured
per repo with `orchestration.idle_after_seconds` (positive seconds, default
900); the same interval controls repeats. The body names the child, elapsed
idle duration, last accepted child message kind and first line (at most 240
characters, or `none`), plus the same bounded tmux tail as `blocked` when
available. Read that message and answer the child; this is not completion
or restart authorization. Agent-only restart independently checks the stricter
[live-agent idle conditions](#reuse-a-running-worker-without-autostart).

The broker matches its prompted PID and process start to the account
adapter's session, currently Claude. `waiting` is input required; `idle`
counts only with readable transcript evidence that no background subagent
or workflow is running: the transcript's latest turn-end record counts none
(Claude Code 2.1.160 or later), or the session never started one. A turn under way, an
interrupted turn or an older Claude version is unknown and suppresses plain
`idle`; a genuine `waiting` state still reports input required.
`busy` and `shell` do not count. Adapter or probe failures and unsupported
agents are unknown, not idle. An unchanged pane is deliberately not used:
a silent tool call could still be working. For those agents the separate
message-silence watchdog remains available. The episode resets on activity
or accepted child messages; timestamps survive a broker restart. Accepted
`done`, successful broker stop/destroy and agent-exit `blocked` end it. An
accepted child-sent `blocked` suppresses idle until its next accepted message.
A refused `done` does not suppress monitoring. `wait` only filters these
messages; it neither detects idle nor configures the threshold.

#### API errors

An agent whose model provider keeps failing does not exit: Claude Code
retries the request silently for a few minutes, then writes one error into
its transcript and sits at the prompt, its session often still `busy`. The
broker reads that error from the transcript of the prompted session. While
no real model reply has followed it (prompts, task notifications, further
retries and other metadata do not count), the agent is stuck, and the broker
sends the orchestrator one `blocked` message for the episode:

```text
[jailbee] child `proj-kid` agent stopped on an API error (quota): The usage limit has been reached; resets at 2026-11-24 03:39 UTC
```

The kind is `quota` (usage limit or quota exhausted, even when the provider
answers 429), `rate_limit`, `auth` (401/403), `overloaded` (503/529) or
`other`. The detail is a short cleaned summary, never the raw response body;
the reset time appears only when the provider gave one. The episode is keyed
on the error record and kept across broker restarts, so it is reported once;
a later real reply closes it, and a new error afterwards is a new episode. An
error the agent recovered from on its own is never reported. While an
episode is open the `idle` report is held back. The error does not count as
agent activity for `activity_at` or `--quiet-after`. `jailbee inbox status`,
`jb ls` and the dashboards' AGENT column show the state as `error:<kind>`,
ranked before `waiting`. Unsupported agents report no API errors.

The broker is non-interactive. Anything that would prompt the operator (the
autostart escalation gate for an untrusted source, an autofetch that needs a
hardware-key touch) is refused with that reason; the broker never answers a
prompt for you. Messages for a stopped recipient are normally inserted directly
into the broker's durable store and can be viewed on the host immediately. Pending
spool entries appear there after successful processing. The recipient can read
them when it runs again and connects to the broker, including after a restart.

Orchestrators and children use `jailbee inbox` to communicate with the broker.
In interactive Claude Code sessions, the managed JailBee plugin starts the
`jailbee inbox follow` monitor. For orchestrators it announces all child messages
and failed/refused statuses, skipping routine success acks without marking them
read. Quiet-child notifications default to 120 minutes and digests are off;
tune both and the wake filter through the repo's
[`orchestration.follow`](config.md#orchestration) policy on the host. The
broker alerts a running, unfinished child when its context first reads `high`
and again after an observed drop to `ok` or `warn`. A missing measurement
alone does not count as a drop. The request states the measured usage, the
[threshold](config.md#context_levels---context-severity-per-model) that fired,
its purpose, the effective action and the reply deadline. A `high` token count
is described as a chance to make the session faster and cheaper; only a `high`
percentage is described as a nearly full window. The orchestrator's follower stream
carries `checkpoint-requested`, then `checkpoint-overdue` if the child has not answered
within `response_timeout` of the request. The child sends `jailbee inbox send
message --kind checkpoint --request ck-... --wait --text 'Resume from ...'`. The
id from the alert binds the reply to that request, its session and the action it
offered; a missing, expired, replaced or used id is refused and never consumes the
current request. Instead of checkpointing, the agent may answer `--kind decline
--request ck-... --text REASON`. This closes the request without an action or an
alert; the broker keeps the reason as an already read note in the orchestrator's
inbox history. It asks again only when the measured context has grown since the
decision by the smaller of 50,000 tokens and 5% of the window (50,000 when the window
is unknown), or after a drop below `high` and a new crossing. Changing the action keeps that wait. Time alone never
reopens a declined request. With `--kind defer --request ck-... --text REASON` the agent
keeps the request open without a deadline and sends the checkpoint for it later. The
broker reminds a deferred agent after the same growth step, or when its prompt cache
starts to cool, whichever comes first. Cooling uses the [prompt-cache
lifetime](config.md#dashboardprompt_cache_ttl--prompt-cache-marker-per-model) the dashboards show (80% of it), only for an idle session with
activity since the decision, and wakes the agent at most once per growth step. A reminder is
a new request with its own id and deadline. When the window first becomes nearly full (the
`high` percentage) while a request is open, deferred or declined, one more urgent
request replaces it. Staying above the percentage does not repeat that; later requests
follow the growth step until the context drops below `high` or is compacted, by anyone. The same choices apply to the orchestrator's own
session. A checkpoint message enters
its orchestrator's inbox history and does not finish the child: already read if the broker takes
the action itself, and [unread otherwise](#who-hears-about-a-checkpoint). The
`checkpoint-requested` alert names the effective action after grant and
capability limits. An accepted checkpoint allows one action, at the end of the turn
that sent it. The broker looks for that end in the agent's transcript about once a second,
one waiting agent at a time, and
starts the action within 60 seconds of acceptance or not at all. A new or queued user message, a new inbox message
(read or not), a background task that reports back, another tool call or a new turn cancels the permission
at once, and so does a transcript the broker cannot interpret by the time the 60 seconds
are over. A task that merely keeps running is not new work, but can still block the action
([what may keep running](#background-work-during-a-checkpoint)). The broker repeats these checks right before the input or restart, with the agent's
pane locked against other input. A passing change in the idle state, or a container that
could not be read, is checked again within the limit as long as nothing was typed or closed. A child's `done`, or a compaction by
the user or the harness, ends the request without a note (a child resumed in the same session
after `done` is asked again after a growth step); after any other cancellation the
agent is told to continue, also when its orchestrator loses its grant or is destroyed, even after a
compact was submitted. The permission is void
at once, but the note, the `checkpoint-failed` event and the new request wait for about 5 seconds after
newer work, because a `done` or a compaction may be on its way. If the turn has ended and the
session is still busy at the 60-second limit without a record that says why, it may be
compacting, which leaves no record until it ends: the note then waits until the session
settles, at most 5 minutes. With `compact`, the broker types the agent's compact
command alone, and [the continuation](#continuation-after-a-compact) separately once the
compaction is confirmed. It checks the effective `restart` grant before each input.
A fallback to `fresh` for an unsupported agent retries while busy only
until the start limit.

Requests form a series with one budget, `max_attempts` (3 by default, the first
request included). A reply that does not come in time, a permission that newer work or a broker
restart cancelled and an action that could not start each cost one attempt, for either action
and for the orchestrator's own checkpoint. So does a restart that is refused before
anything was closed. As soon as the attempt is over, one message gives the reason and a new
request with its own id and deadline. This stays quiet: see [who hears about a
checkpoint](#who-hears-about-a-checkpoint). After the last attempt the agent
is told to continue, and one final report gives the reason of every attempt. A new series, with a
full budget, starts when the context has grown by the same step since then, or after a drop below
`high` and a new crossing. Until then a window that becomes nearly full does not start one either. A deferral, its reminders and a
repeated request neither use attempts nor give any back. A decline ends the series; the
request after new growth has a full budget. If the context is no longer high when an
attempt ends, there is no new request, and the next crossing starts a new series. If it
is unknown (also when a missing window size hides whether it is still high), or the session
could not be identified, the series goes on after the next
usable reading. A missing grant or a changed action ends the series, and the next request waits for the
same growth step or, once, for a nearly full window.
With the effective action `none`, also after a lost grant or for an agent that supports no other,
an unanswered request is neither repeated nor reported as a failure. The next one comes after a drop
below `high` and a new crossing, or once if the window becomes nearly full. If the configured
action is possible again when the time to answer runs out, for example because the grant could not
be read for a moment, the unanswered request costs an attempt and the series goes on.
An action that began, or may have begun, is not repeated (a [broker
crash](#checkpoints-across-a-broker-restart) is the one exception) and costs no attempt:
when the broker cannot tell whether it started, it says so to the agent and quotes the
checkpoint text, in case the context was compacted after all. The next request then waits for a
growth step, as it does when a compaction was not confirmed in time. Once a restart has begun to close the
old agent, it has 120 seconds; if it fails or runs out of time, `checkpoint-applied` reports
the outcome `uncertain`, and the child may have no agent. `accepted` means accepted for the
requested follow-up, not already applied. If a checkpoint cannot be used (for
example, no request is open, or the named one expired, was replaced or was used), the
sender sees `refused` with `checkpoint not used: <reason>`, even
without `--wait`. The follower stream carries a quiet `checkpoint-not-used`, or
`checkpoint-late` for an expired solicited reply, and the orchestrator gets the child's text as an
unread message, unless [a report](#who-hears-about-a-checkpoint) quotes it. The follower announces
a fallback to another action once in a series. If a compaction leaves the context high, the broker asks again after a growth step measured
from the first fresh reading of the compacted context (at a 1M window, a reduction from
700k to 320k allows the next request at 370k).
Action changes cancel pending work with an event. When a container has multiple
live agent sessions, its context is unknown in `inbox children`; no high-context
or checkpoint alert is emitted, and an accepted checkpoint that has not started is
cancelled, at the cost of one attempt, rather than choosing a session. An open or deferred
request and an already submitted compact are kept. Unsupported self-session restart degrades to `none` with an explicit
reason. Oversized continuation text fails explicitly. With an effective child
action of `off`, only the orchestrator receives a `high-context` event. The
broker remembers the crossing for the `high-context` event across follower reconnects until it
restarts; [a checkpoint negotiation](#checkpoints-across-a-broker-restart) survives that too.
Child followers stay unfiltered.

### Continuation after a compact

The broker looks for the result of its compact command about once a second. Only the agent's
own transcript confirms it: a manual compaction of the same session, after the submission,
with the echo of that very command. A lower token count or an idle session does not count.
If the user or the harness compacted the session instead, the request ends without a word
and without a continuation.

Then the broker types one continuation with the branch and the quoted checkpoint text, as soon
as the main agent is at its prompt. Background work that [may keep running](#background-work-during-a-checkpoint)
does not delay it, and no notification is needed for it. Newer work takes precedence: a user
message, an inbox message or a task notification that was queued or began after the command
suppresses the continuation for good, also if its turn is over by then. That is
a success (`checkpoint-applied` with the outcome `done` and a `detail`), and
the agent gets no note, because it is already working. A command that Claude Code runs by
itself, such as `/context` or `/model`, starts no turn and is not newer work: the transcript
shows its output instead of a turn, and the continuation follows it. Queued input
that cannot be identified yet, or that the user took back to edit, holds the continuation
until its own records show what it is, at most until the deadline. The broker repeats all checks with the
pane locked. Input that arrives between the last check and the paste cannot be seen; the
continuation is then queued behind it.

If the agent's transcript shows that the compact command ended without a compaction (too few
messages, cancelled with Esc, an API error), the checkpoint fails at once: the agent gets its
note and the reason, and goes on with its context as it was.

`completion_timeout` counts from the submission. When it passes, the same checks run a last
time. The compact command is not typed again. If tmux does not answer when an input is submitted, the
broker asks it once whether the input went out. If so, the checkpoint goes on as usual;
otherwise the input is uncertain. The failure event names in `stage` what went
wrong, and `uncertain` says whether the input may have arrived all the same:

| `stage` | `uncertain` | Meaning | What the agent is told |
|---|---|---|---|
| `start` | absent or `false` | The action did not start | The reason, often with a new request |
| `start` | `true` | The command may have been typed | The checkpoint text, in case the context was compacted |
| `completion` | `false` | The agent carried out the command, but the compaction failed or was refused | The reason and the checkpoint text, unless it has newer work |
| `completion` | `true` | Nothing confirmed the compaction in time | The checkpoint text, in case the context was compacted, unless it has newer work |
| `continuation` | `false` | The context was compacted, but the continuation was not typed | The checkpoint text, in its inbox, unless the child is finished, has a new owner, or its agent was replaced |
| `continuation` | `true` | The continuation may have arrived; it is not sent twice | Nothing: look at the agent |

If the action is turned off or changed, or the grant is lost, after the command was typed, no
continuation is typed. The agent gets its checkpoint text in its inbox instead, unless it has newer
work or someone else compacted the session. After a lost grant that note comes once the compaction
is confirmed or has failed, at the latest at the deadline. Once the continuation is delivered, the
broker does not watch what the agent does with it.

### Who hears about a checkpoint

Negotiation is routine, so requests, single failed attempts, declines, deferrals
and checkpoints that worked wake neither the orchestrator nor the user. The follower stream
still carries the events, marked `quiet`, and `jailbee inbox follow` prints nothing for them.
The broker also keeps a note about every ended attempt and action in the orchestrator's inbox
history, already read.

An ending that somebody may have to act on is reported once. The orchestrator gets one unread
message of the kind `checkpoint` from `broker`. `inbox wait`, the monitor and `follow` all deliver
it, whatever their filter is, and it waits in the inbox if nobody listens or the broker restarts. The matching event stays in
the stream, `quiet`. If the message cannot be stored, the event is announced instead.

| Ending | Orchestrator | Dashboard notification |
|---|---|---|
| A child's series used up its attempts, or a child's action was refused for good before it began (grant lost, action changed) | Yes | No |
| The action was changed or turned off, or the session was replaced, while a child waited for its accepted checkpoint | Yes | No |
| The same change while no checkpoint was accepted | No | No |
| A child's action had begun, and failed or is uncertain: an uncertain start or restart, a failed or unconfirmed compaction, a missing or uncertain continuation, also after a lost grant or changed action | Yes | Yes, unless the agent has newer work |
| The child was lost after the compact command: its container restarted, it was released or adopted, or another container has the same instance id | Yes | Yes |
| The child's container was stopped after the compact command, or the orchestrator restarted its agent | Yes | No: no agent is waiting |
| Any failure of the orchestrator's own checkpoint after its reply | No: its agent gets a note where one applies | Yes, except for a permission cancelled by a changed action or session |
| The child is done or was destroyed, or its transcript shows that it worked on after the command | No | No |

A child's own checkpoint text is already read history when the broker takes the action (`fresh` or
`compact`). It is an ordinary unread message when the orchestrator may have to act: with the action
`none`, and for an unsolicited, late or otherwise refused reply. So an unread `checkpoint` message from a child
always means that the broker takes no action on it. A reply that is refused because the grant was
lost or the action changed ends the series: its text is history too, and the one report gives the
reason and quotes the text.

A child that is released, or whose instance id becomes ambiguous, before its action began is told
that nothing is coming. An orchestrator that lost its role gets no more events; the user is still
alerted if a compact command had been submitted. The report says which step failed: `did not start`,
`start uncertain`, `compaction failed`, `compaction not confirmed`, or `compacted, but the
continuation was not sent` or `is uncertain`. Dashboards show one shared notification, however many
are open. An agent's own `jailbee notify` messages and their rate limit never hide it.

### Checkpoints across a broker restart

The broker keeps each negotiation in `broker.db`, which only the host user can read. That
includes an accepted checkpoint text, until its action is over. Decisions, growth
thresholds, used attempts, the used cooling reminder and deadlines go on after a restart as if
nothing had happened. Permissions do not:

| At the restart | Afterwards |
|---|---|
| A request is open or deferred | It stays open with the same deadline, but gets a new id, and nobody is woken for that. While it is open, a reply with the old id is refused with the new one: send the same reply again. A child's text sent that way is kept as already read. Once the request is closed or too late, the old id gets the same answer as the new one. |
| The deadline passed meanwhile | The attempt counts as missed, and the next request follows as usual. |
| A checkpoint was accepted, its action had not begun | The permission is void. After about 5 seconds the agent gets the reason, with a new request in the same message if its context is known to be still high. Without a current reading it is told to continue, and a request can follow in a second message. This uses one attempt. |
| The compact command is known to be submitted | The broker waits on, or types the continuation, under the original `completion_timeout`. It never repeats the command, also not after an ordinary timeout. |
| The broker crashed right at an input or an agent restart | It looks for proof and traces first, and may [repeat it once](#an-input-or-a-restart-cut-off-by-a-crash). |

A child that became `done`, a compaction by someone else, a replaced agent or session, a new
owner, a lost grant or a changed action is noticed at the start and handled as always.
Each message is stored with the state behind it before it is sent, so a crash or a
second restart neither loses nor repeats it. The broker records an input or an agent restart
right before it happens; if that cannot be stored, it does not act.

Deadlines count on the host's monotonic clock, so a change of the wall clock does not matter. A
reboot of the host also restarts the containers. That starts a new run of every agent, so its
negotiation ends, with its decisions, thresholds and used attempts. The stored state goes when the
agent's run, its container or the orchestrator does. An agent that the orchestrator restarted just
before a crash gets no note about the one before it.

Until the broker has read the stored state, it refuses checkpoints, declines and deferrals with
`the broker is still starting; send it again`. A stored negotiation that it cannot read is dropped
and logged by its key only, without the checkpoint text; the others go on. If the agent of a dropped
one waits for its action and its session can still be read, it is told that nothing is coming or, if
the action may have begun, that this is not known.

#### An input or a restart cut off by a crash

The broker records what it is about to type or close, for which agent process and session, and
until when it must be complete. The text and Enter go to tmux in one command, which also marks
the input buffer as submitted. If the broker crashes before it can record the result, it reads
that mark after the restart, and stores what it says before it removes the buffer:

- **Marked compact command:** it is submitted. The broker waits for the compaction under the
  original `completion_timeout`, also if the transcript shows no trace of it yet, and never types
  the command again.
- **Marked continuation:** it is delivered, and the checkpoint is complete.

The command first leaves copy mode, or any other mode of the pane: that would take the Enter.
If tmux gives no answer about the mark, the broker asks again until the time limit and never
repeats the input meanwhile. Without the mark, or without an answer, the broker looks for
traces for at least 5 seconds:

- **Compact command:** the transcript shows the compaction or its failure, and the command was the
  broker's: the checkpoint goes on from there. If the session is busy, it may be compacting, so
  the broker waits, at most until `completion_timeout`.
- **A `/compact` that the user typed meanwhile:** without the mark the broker's own command was
  not typed, so the compaction is the user's, and the checkpoint ends without a word. If tmux gives no answer, a command entered more than 60 seconds
  after the broker's intent is the user's. Otherwise its origin stays open: the broker types no
  continuation, and at the end of `completion_timeout` the agent gets its checkpoint text in a
  note that fits both cases.
- **Continuation:** a turn after the compaction means that the agent works on, and the
  checkpoint is complete.
- **`fresh`:** if a new agent runs, the restart is complete and is never repeated.

If tmux says that there is no mark, and there is no trace, the broker repeats the input or the restart once. The same process and
session must be ready for it, with no newer or queued work, the current grant and action must
allow it, and the original time limit must not have passed: 60 seconds from acceptance for the
compact command and for `fresh`, `completion_timeout` for the continuation. The limit is checked
last before the input. The broker
records the repetition before it makes it, so there is only one, however often it restarts. It is no
attempt of the series.

What the broker cannot settle is [reported once](#who-hears-about-a-checkpoint) as
uncertain, with the reason `the broker restarted while the action was under way`. While the broker
is finding out which agent runs, the usual supervision of the child stays silent. After a compact
command that may have been typed, the agent gets its checkpoint text. If its old agent was never
closed, a `fresh` counts as not begun, which uses one attempt.

If the old agent of a child was closed and no new one runs, the broker starts none: it could not
check an agent first, and might make two. The report then says that `no new one runs` and quotes
the checkpoint text. Start the agent with `send restart --agent-only`.

If tmux cannot say at all whether an input was submitted, the broker does not repeat it. At the
end of `completion_timeout` it reports the input as uncertain. Input into a terminal still
cannot be guaranteed to arrive exactly once: if the marked buffer is deleted by hand before the
broker has read it, the agent can get the same compact command or continuation twice. A repeated
continuation needs no action.

### Background work during a checkpoint

A `fresh` restart ends the agent's process, so it needs the same idle agent as
[`--agent-only`](#reuse-a-running-worker-without-autostart). `compact` keeps the process and
the session, and so does its continuation. Both are typed only at the main agent's prompt:
its transcript must show that the turn has ended, with no input queued, no newer record
and no open dialog. The session status alone is not enough: it is `busy` at a prompt whose
subagent still runs, and can look idle just before that subagent reports back.

| Still running | `compact` | `fresh` |
|---|---|---|
| JailBee inbox monitor or waiter | allowed | allowed |
| Background Bash command, background subagent and the command it waits for | allowed on Claude Code 2.1.357 and later 2.1 releases | refused |
| Workflow | refused | refused |
| Any other process: a Monitor command of the agent's own, a background command of a subagent, a stdio MCP server | refused | refused |
| Work without a process: a WebSocket Monitor, a remote agent or teammate, an MCP call moved to the background | refused if recognised in the transcript | not detected |

For `compact`, each running command must be the one that a transcript records: a background Bash by
its task id, a command of a subagent by an unanswered Bash call and an id that no transcript
mentions. If the records do not tell which is which, the action waits. The running subagents
must be as many as the last turn end counted, and none may have given its final answer.
Work without a process shows only in the record of its launch. Remote agents, teammates and
MCP calls are recognised by the names and messages in Claude Code 2.1.358 itself; none was tried
live. A kind of work that JailBee does not know, or such work started by a subagent, can go
unnoticed.

Survival across `/compact` was [tested on Claude Code 2.1.357](manual-testing.md#background-work-across-compact-live-claude-code).
Later 2.1 releases are trusted to behave the same; a record or count they add refuses until
JailBee learns it. Any other version gets the `fresh` rules for `compact` as well.

Both actions also need an empty input box, on every version. Typed text would join a draft that
the user has not sent, and a restart would lose it. JailBee looks at the agent's terminal just
before it types, or before the final checks of a restart. A suggested prompt that nobody typed
does not count. A draft, a draft stashed with Ctrl+S, an open view of a subagent, and a screen
that is not recognised all block the action, each with its own reason. The limits are listed with
[what the input box shows](manual-testing.md#what-the-input-box-shows). Queued input that the user took back with Up may
be in the box as well: it blocks until the user's next message.

A task that finishes is new work: before the command it cancels the checkpoint, and
after the command it [takes the place of the continuation](#continuation-after-a-compact). A blocked action is checked again until
the 60-second limit. The agent and the orchestrator then get the blocker by name, for example
`workflow still running (1)`. The broker never switches to the other
action. The agent can stop or finish the work and checkpoint again, defer until it is
done, or decline.

In the web dashboard, open the orchestrator's **Orchestration…** dialog to
see the effective child and self actions and their sources. If your session can
edit the grant, choose an action to override the repository default for that
orchestrator, or choose **Inherit** to clear the override. On the host, use
`jb orchestrate grant NAME --checkpoint-action ACTION` for children or
`--checkpoint-self-action ACTION` for the orchestrator itself. Both take
`fresh`, `compact`, `none`, `off`, or `inherit`. An existing grant is required;
reapplying a profile preserves these overrides, while revoking the grant removes
both. A child's explicit `--checkpoint` label takes precedence over the
orchestrator's child override. Self uses its own override or repository default,
never a child setting.
Within one follower process, each message id is announced only once, including
across broker reconnects. A newly started follower announces the unread backlog
again; following never acknowledges a message. Long message excerpts end at a
word boundary with an ellipsis. Each announcement ends with what the broker
knows about the item: its age and, for a message from one of your children,
the child's state, e.g. `(2d old; child destroyed)` for a backlog item whose
sender the broker has since destroyed. `child destroyed` appears only for a
destroy the broker recorded (`destroy` or `on_done: destroy`); a child that
left the children view otherwise (released by adoption, or destroyed on the
host with `jb destroy`) gets no state. Treat an old item from a
destroyed child as history, not as a live request.
When the broker successfully destroys a child, explicitly or through
`on_done: destroy`, it marks that child's unread `idle` notices and its
broker-written `blocked` notices (agent exit, API error) read in its
orchestrator's inbox, including parked notices. Other messages and statuses
stay unread. Failed or refused destruction leaves the notices unread. Cleanup
intent is saved before destruction; a storage failure afterwards is retried on
later broker rounds, including after a broker restart.
The broker-written `blocked` notices are also marked read when the child's
`done` report is delivered (those stored before it) and when a `restart` of
the child is confirmed alive. A refused or failed restart settles nothing, and
a notice from the restarted run stays unread. Child-authored messages,
including a `blocked` the child sent itself, are never settled automatically.
An orchestrator follower also gets one `grant-changed` notification when its
effective grant changes (revoked, or a field such as `max_running_children`,
including a repo cap that clamps it), naming the changed fields; a revoke is
announced just before the follower's connection ends with `NOT_ORCHESTRATED`.
"grant added" appears only for a container that already has a follower
context (a child) and gains a grant; a plain container cannot follow. An
unchanged republish stays silent. The broker remembers the last grant seen per
container until it restarts, so a change between two connections is announced
on the next one; after a broker restart or monitor reconnect, re-check
`jailbee inbox grant`, because the first connection after a restart only
records the baseline.
`jailbee inbox wait` keeps both interval options disabled by default.
Read each notification with `jailbee inbox read <id>` and treat the body as
sender instructions, not new authority. Headless Claude
sessions and other agents use `jailbee inbox wait` instead. `jailbee inbox grant`
shows the effective grant; `jailbee inbox children [--json]` shows each child's
running and done state and latest agent session. The JSON includes
`context: {tokens, window, level, urgency, threshold}` per child, using the same measurements as
the dashboard. Any unknown field is `null`. After `wait`, run `ls` and
handle every unread message with `read <id>`. `wait` uses a broker socket
long-poll and returns immediately when a matching unread message is already
present.
Use `send --wait` for spawn, update and destroy, and always for a child's done
report: it consumes only that manifest's first status, returning 0 for
done/queued/started, 1 for refused/failed and 2 for usage errors. A first-state
refusal always prints its reason to stderr and exits 1, even without `--wait`;
stdout contains only the request ID. The refusal is retained as read history,
so an ordinary waiter does not see it again. Other `--wait` replies print the
status after the ID. Exit 3 means no reply before the timeout (default 30m);
`--timeout none` waits without a deadline. The request may or may not have run:
requests whose connection closes while still queued are dropped as flood defense.
Inspect `jailbee inbox ls` and `jailbee inbox status` before resending with a new
ID. If handling already began, its status remains unread after disconnection.

For lower-noise orchestration, use the helper directly, not a wrapper that
reads and discards progress notes:

```bash
jailbee inbox wait --wake-on msg:done,question,blocked,checkpoint,idle,status:failed,status:refused --quiet-after 60m --timeout 30m
```

For a background orchestrator waiter, use `--timeout none` only together with
`--quiet-after` so silent children still wake it.

`--wake-on` accepts comma-separated message kinds (`note`, `question`, `done`,
`blocked`, `checkpoint`, host-generated `idle`) and status states (`queued`, `started`, `done`, `failed`, `refused`).
`done` is both a kind and a state, so a bare word matches either: a plain
`done` also wakes on the `delivered to <child>` status ack that every
`inbox send message` gets. Prefix a token to say which you mean: `msg:<kind>`
matches only a message (including the broker's `idle`/`blocked` reports),
`status:<state>` only a status reply; an unknown kind or state after a prefix is a
usage error (exit 2). The recommended filter above wakes on child reports and
on failed or refused manifests, but not on successful acks, which `send --wait`
already returns.
It prints the oldest matching unread message's id; use `jailbee inbox read <id>`
to inspect it. The obsolete `--path` option also prints the ID. **Nothing is marked
read**, even when a message does not match. Omit the filter for any unread
message. Two kinds of message wake regardless of the filter: the broker's own `checkpoint`
[report](#who-hears-about-a-checkpoint), and the first message from a child after each spawn/restart; read history prevents later notes from counting as first again, except what the broker stored as already read (a decline, a deferral, a checkpoint that it handles itself).
After waking, list and handle all unread child messages, including filtered
notes, and failed/refused statuses. Inspect useful success details (such as
publish results with issue numbers and URLs), then run
`jailbee inbox read --ok-statuses` to mark all unread queued/started/done
statuses read in one call. It prints the count and leaves child messages and
failed/refused statuses untouched. No success status is automatically marked
read: the dashboard INBOX count simply counts actionable unread items (all
messages plus failed/refused statuses), excluding informational success acks.

`jailbee inbox ls` prints one tab-separated line per unread item: id, type,
sender (or the status's ref), kind (or state), the first 60 characters of the
text, and the item's age (`40s`, `5m`, `3h`, `2d`; `-` from an older broker).
`jailbee inbox read` output includes `created_at`, when the broker stored the
item (ISO 8601 UTC). Like the dashboard INBOX count, `ls` lists only messages
and failed/refused statuses by default; `--all` adds the queued/started/done
success acks. `jailbee inbox ls --wake-on TOKENS` filters the list with the
same bare-word, `msg:<kind>` and `status:<state>` syntax as `wait`; a
`status:<state>` token (or bare `queued`/`started`) also lists those success
acks without `--all`, while a bare `done` means the message kind. For example,
`jailbee inbox ls --wake-on msg:done,question,blocked,checkpoint,idle,status:failed,status:refused`
shows the recommended wake categories. Listing never marks items read and has
no first-child-message override.

`--quiet-after` returns exit 0 with `quiet-child CHILD` instead of a path when
a running child that has not reported done shows no activity for that duration.
Activity is the latest of a message from the child (read or unread), an agent
event and a commit on the child's branch (CPU use is not activity: a hung
process keeps using some), taken from the `status` object below (the broker's own `idle`/`blocked` reports
from `child.short` count as messages from the child, for `LAST-MSG` too); with
no activity, time is measured from the child's start. A child whose `status` is missing (an older broker) is timed by
messages alone. Stop or restart resets monitoring, and an overdue child keeps
waking until activity or a lifecycle change. The broker supplies child state
for quiet monitoring and the first-report override.

`--digest DURATION` makes `wait` print `digest` and the `jailbee inbox status`
table when the period has elapsed and a child is running and not done. A due
message or `quiet-child` wakeup takes precedence. The broker tracks the last
digest time across waits and restarts.

### Transport: a per-container socket

Every container talks to the broker over a Unix socket that the host
keeps for that container only. A container with no orchestration role is
*plain*: it connects, but every inbox and orchestration operation answers
`not_orchestrated`. Every role can use the outbox read operations and
`jailbee host status [--json]`; plain containers can also stage outbox proposals.
Host status reads load (one-minute average and CPU count), total/available
memory, free bytes in the caller's actual Incus root-disk storage pool, and
the host-wide number of running JailBee containers across all Incus projects
(not just the caller's repository). Counted containers have both a `*-base`
profile and JailBee's `user.jailbee.repo_dir` label, excluding unrelated base
profiles. Load and memory are read for each request; inventory and storage-pool
readings share a two-second, single-flight cache, refreshed on demand rather
than at the next broker round. Live queries have dedicated bounded workers
and one queued or running query per container, leaving inbox and outbox workers
available during slow Incus calls. Unavailable readings are null in JSON;
Incus failures return a clear error instead of partial capacity information.
This is read-only information, available without an orchestration grant.
The command shares the socket client's connection retry and exits 4 for an
unreachable broker or a broker reply timeout (reported separately). Gaining or losing a grant or a parent changes only which
operations are allowed, never the socket. The broker creates
`~/.local/state/jailbee/orchestration/sock/<instance uuid>.<random>/` (directory mode
0700, socket `broker.sock` mode 0600, owned by your user) and attaches it to
the container as a read-only disk device named `jailbee-orchestration`,
mounted at `/opt/jailbee/orchestration/`. This stays outside `/run`, whose
boot-time tmpfs would hide a device Incus mounts before init. The broker
re-attaches devices with an older mount path on its next round after an
upgrade; no image rebuild or profile re-apply is needed. The device is created
per instance, so the broker knows who is calling from which socket was used;
nothing in a request names the sender. `jb new` attaches the device (with a
fresh directory the broker then binds in) before the container's first agent
starts; the broker's rounds only repair drift, and serve running containers of
registered repos. The device is `required=false`, so a container still starts
when the host directory is missing.

A copy would otherwise reach the original's socket, so the device is stripped
from copies. Only Jailbee's own copies (`Incus.copy`, used by `jb new` from the
golden instance and by the Docker seed) strip it immediately. A raw `incus copy`
done by hand, including a copy from a snapshot, keeps the device until the
broker's next round. Every round the broker checks that the device's source
names the container's own `volatile.uuid`, and removes the device if it does
not; this check covers every Incus project, so a copy made with
`--target-project`, or an instance with the same uuid in another project, is
caught too. When idle that is up to a minute. If the copy's device names the source's
live socket directory, the broker also moves the source's socket to a new
directory, deletes the old one and re-attaches the source's device: the source's
client reconnects on its own, and the copy keeps at most a mount of a deleted
directory, even when Incus could not remove its device.

**Residual identity window:** a started raw copy can act as the source owner
until detection and rotation: up to `ACTIVE_INTERVAL` (5 seconds) plus one
broker round while an orchestration container is running. This is not an
instantaneous identity boundary. Do not run raw `incus copy` on orchestration
containers; use JailBee's copy paths, which strip the device before starting
the copy. In particular, do not start a hand-made copy before its device is
gone. If the broker cannot inventory every project, it cannot detect new
copies; a broker restart still refuses to reuse an unverified directory and
attaches the owner to a fresh generation instead.

The broker attaches a fresh device if the copy becomes an orchestrator or
child. A retired generation is never reused, including when deleting it
failed. A snapshot restore that puts the owner's device back on an old
generation is repaired from the next round's device listing, without a broker
restart.

The broker keeps its durable host-side state in `broker.db` in the state
directory (`~/.local/state/jailbee/orchestration/`, or `$XDG_STATE_HOME`). It
stores delivered messages and statuses (read and unread), the spawn/restart
queue and reservations, watch/supervision state, publication in-flight state,
known and accepted requests, the hourly budget and results, and the manifest
deduplication journal. This lets the broker resume safely after a restart.
`publish-log.jsonl` remains the append-only publication audit log, and
`publish-review-uncertain/` remains the human-resolution block for uncertain
publication outcomes; neither is part of the database migration. Socket,
lock, and the host-only pending delivery spool remain file-based.

On first use of each state area, existing data is imported automatically into
`broker.db`. Successfully imported files or directories are renamed with a
`.migrated` suffix and retained. Invalid/corrupt
legacy data is warned about and quarantined with a `.corrupt` suffix. An
unreadable file that cannot be read or renamed is warned about and retained for
a retry; a database write failure fails closed rather than proceeding without
saved state. Journal imports preserve valid records before a torn final line
and quarantine wholly malformed journals. Import markers are transactional, so
a restart does not import successfully migrated state a second time.

Messages and statuses are retained unread and read alike, so `jailbee inbox
ls` shows unread messages and a broker or container restart loses nothing.
Read messages are kept for `orchestration.message_retention_days` (default 30,
see [config](config.md#orchestration)); unread messages are never purged
while their container exists. When a container is gone from every Incus
project (`incus list --all-projects`, so a project switch hides nothing) for
two hourly checks, its read messages and send records are removed, and its
unread messages once they are older than its repo's retention.
`jb orchestrate messages [CONTAINER] [--all] [--json]` lists them on the host
(read-only; `--all` includes read ones).

The host-only `pending/` spool holds deliveries until they can be inserted into
the store, including for stopped or unlabelled recipients. Its versioned envelope
binds the recipient UUID and original item, and can hold a completed finish.
Identity-free old spool entries and namesake UUID mismatches are quarantined
as `.bad`, not migrated. A completed finish and its stable ID are persisted
before insertion, so retries do not duplicate it.

Upgrade only when no orchestration is in progress. The old file transport has
no compatibility window: its waiters and unread messages are not carried over.
Durable host-state imports into `broker.db` remain available.

If the broker is stopped or the socket is missing, every `jailbee inbox`
command that needs it retries the connection for 10 seconds (a broker restart
on upgrade takes a few) and then exits 4 with "the host broker is not
reachable"; tell the human, who starts it (`systemctl --user start jailbee-broker`, or `jb doctor`).
When the socket is absent, `jailbee inbox runners` instead lists local runners
without a grant-derived default or grant filtering. A stale socket still requires
a reachable broker. Invalid command arguments exit 2 before connecting.
`jailbee inbox wait` reconnects on its own if the broker restarts while it
waits, using backoff from 0.5 s up to 5 s and resolving the socket path again
on each attempt. After an established connection drops, two minutes of
continuous unavailability ends the waiter with exit 4, even with `--timeout
none`; a shorter caller timeout still wins. This recovery bound is separate
from the first-connect retry budget (#92), not an extra two-minute startup wait.
A successful keepalive resets the outage bound; accepting a socket without
answering does not.

New waiters opt into no-op keepalive frames, sent when registered and every
30 s by the broker executor. A broker round (imports, destroys, inventory
calls) can block the executor for minutes, so the round also sends a keepalive
between its steps once the last one is 5 s old: a busy broker keeps its
waiters armed, while a hung one sends none. A 40 s read watchdog treats a
missing keepalive as a drop and reconnects. Keepalives neither satisfy a wake nor consume an
inbox message, and cannot extend a finite caller timeout. A broker predating
keepalives may accept the request but leave it silent: the same watchdog and
outage bound end that wait with exit 4. Upgrade/restart the broker rather than
assuming the background waiter is still armed; there is no legacy polling
fallback. Existing clients do not receive unsolicited keepalive frames.

Exit 4 from a background waiter means **broker unavailable**, not a normal
timeout. Tell the human and re-arm it after the broker recovers. `--quiet-after`
and `--digest` run in the broker and cannot replace this liveness check.
See the [protocol reference](orchestration-protocol.md#socket-transport).

#### Cost with many containers

One selector thread and four query workers serve every socket, so threads do
not grow with the number of containers. A container costs one listening file
descriptor, plus one per open connection (at most 8). Measured with the real
`Listener` (200 containers, unit-style script, not a benchmark): opening a
listener takes about 0.1 ms, 1 fd and a few KiB each; 50 containers each
holding 8 connections used 850 fds in total. Even 50 containers with every
connection in use stay under the common 1024-fd soft limit (the broker's own
limit applies; `jailbee-broker.service` inherits systemd's default). A
settled container costs no per-round Incus call. Each round also reads the
registered repos' configs (previously only while an orchestrator or child
existed), so an idle broker does that once a minute.

### Child status

`jailbee inbox status [--child C] [--json]` shows how each child is doing
without asking it. It queries the broker and prints one line per child:
`NAME STATE AGENT ACTIVE CPU MEM HEAD DIRTY LONGEST LAST-MSG`. `STATE` is
`running`, `stopped` or `done` (done wins); `AGENT` is `alive:<state>` (`alive:error:quota`
and the like for an agent stuck on an [API error](#api-errors)), `starting`
(the agent has not been launched yet: create or restart still running), `dead`
(a recorded agent is gone) or `?`; `ACTIVE` is the age of `activity_at`; `LAST-MSG` shows the age of the
last message from the child (`↑`) and the last
delivery to it (`↓`). Unknown values print `?`. `--json` prints the items as
published plus `last_from_child_at`. An unavailable or invalid snapshot, or an
unknown `--child`, exits 1; a usage error exits 2. A stale (but valid) snapshot
only warns on stderr and still prints with exit 0, unlike `wait --quiet-after`
and `wait --digest`, which exit 2.

Each child item returned by the broker carries `status` (an object for a running
child; for a stopped one `{"head", "last_to_child_at"}`, either value possibly
`null` (a stopped child that was never observed or messaged has `status: null`;
`version` stays 1 and every field is additive and optional, so older and newer
readers and brokers interoperate):

| Field | Meaning |
|---|---|
| `observed_at` | Epoch seconds the object was last refreshed. |
| `agent` | `{"alive", "state", "session_state", "since", "last_event_at", "last_tool", "error"}`: the prompted agent's liveness and session state (currently Claude). `alive` is `null` with `state: "starting"` while no agent has been recorded yet. When the agent's latest turn ended in an API error it gave up retrying, `state` is `error:<kind>` and `error` is `{"kind", "at", "detail", "resets_at"}` (kind `quota`, `rate_limit`, `auth`, `overloaded` or `other`; times in epoch seconds, `resets_at` only when the provider said so); otherwise `error` is `null`. `session_state` always holds the agent session's own state. |
| `cpu_percent` | Container CPU over the last sample, in % of one core. |
| `memory_bytes` | Container memory in bytes, net of page cache. |
| `longest_command` | `{"command", "seconds"}`: the process name (not the command line) of the longest-running non-shell process a shell started below the agent, excluding the agent and any `jailbee inbox wait` or `inbox send --wait` waiter (recognised by its command line, e.g. `python -m jailbee.container_main inbox wait`); `null` if none or the agent is unknown. |
| `head` | `{"sha", "time", "subject"}` of the newest commit on the child's branch (committer time), or `null` without commits. |
| `dirty` | Uncommitted changes in the work tree, or `null` if unknown. |
| `last_busy_at` | Last time `cpu_percent` was at least 5. Kept across broker restarts. Informational only: it does not feed `activity_at`. |
| `last_to_child_at` | Last time the broker accepted a message, update or restart for the child. |
| `activity_at` | Latest of `agent.last_event_at`, `head.time` and the start time (CPU use does not count); never decreases for one child instance. Child-supplied times later than now + 5 s are ignored by the broker, and `wait` ignores an `activity_at` later than now + 5 s. |

Host-side fields, including the agent session fields, refresh at most every 30
seconds per child; the liveness probe (`agent_watch.probe`) and the git probe
run at most every 60 seconds; between refreshes the last values are republished
with their `observed_at`. A session that cannot be read keeps the last known
`last_event_at`. A stopped child publishes only `head` and `last_to_child_at`
(each `null` when unknown; the whole `status` is `null` only for a child never
observed running or messaged). Commit subjects and process names come from the
child and are untrusted: they are cut to 120 and 160 characters and control
characters are replaced, in the broker and again when printed.

`cpu_percent` and `last_busy_at` are container-wide and shown for information
only. CPU use never counts as activity, so a hung build or test JVM cannot
keep `--quiet-after` from firing. The converse holds too: a child in one long
silent build or test run wakes the waiter after the quiet period; `LONGEST`
shows what it is running.

One ordinary waiter per container is enforced by the broker. A second exits 2
with the existing waiter's container PID, wait start time and command line
(client-reported diagnostic information; unavailable for older clients).
`jailbee inbox wait --replace` takes over the slot and tells the old waiter to
exit 1, without signalling a PID or consuming messages. Use it with your desired
wait options and a tracked background command when an orphaned waiter's output
is lost. Parent exit alone does not end a waiter. Automatic reconnects do not
repeat a takeover, so they cannot displace a newer explicit waiter.
It may overlap `send --wait`: the first status is stored already read while the
sender's connection remains live. A disconnect during handling leaves that
status unread for the ordinary waiter. `ls` and explicit `read` remain
administrative operations; ordinary wait never consumes a reply. Status delivery
uses the same per-recipient pending gate as messages, so a newer status cannot
jump ahead of older parked items.

For multi-session work, spawn with `--on-done keep`; `update --child C`
brings the parent's latest committed branch into the existing child. Add
`--ref REF` to send a full ref or 40-hex commit from the parent's repo, or
`--base BRANCH` to send a host-resolved base without switching the parent's
branch. The two options are mutually exclusive. Plain update transports a ref
for the child to merge manually; use `--merge` when the child is idle or between
tasks to check for conflicts and apply it automatically. A clean fast-forward
advances HEAD, divergent histories create a merge commit, and an already-contained
source leaves HEAD unchanged. The broker refuses a stopped or mount-mode child,
detached HEAD, dirty worktree, merge in progress, or conflicts, including gitlink
conflicts conservatively even when Git might resolve them. There is no idle gate,
so coordinate with the child. An update message with `merged_head` means the
branch was already updated: the child must re-read files, not merge the
`imported_ref` again. Prefer a fresh fork for rework so it starts from the latest
merged state.

## Lifecycle

- **Spawn.** `kind: fork` (from the orchestrator's committed work) or `kind:
  new` (from a base), plus the prompt and rights. A `new` spawn whose `--base`
  does not resolve is refused at once, not queued: orchestrator creation never
  fetches, so the check is final. Only **running** children
  count against `max_running_children`; a child being created counts as
  running. During creation, a child counts from the `started` reply until
  it is running and its create has finished, or its create has failed.
  Beyond the limit the spawn is queued in order, reported as
  `queued at position N`, and started when a slot frees. A queued fork pins
  its source commit when it is queued. Queued spawns and ordinary restarts
  check the current grant before each dispatch: lowering the limit leaves
  running children untouched and holds the queue until the running count is
  below the new limit. Raising the limit makes the extra slots available.
- **Cancel queued work.** `jailbee inbox send cancel --request ID --wait`
  removes a queued spawn or restart; alternatively use `--child SHORT` (exactly
  one selector). It uses the existing `spawn` permission, frees the reserved
  name and releases any fork/PR pin. The cancel request answers `done`; the
  original request gets final `refused` with detail
  `cancelled by orchestrator (cancel request <id>)`. Wait for cancellation, then
  resend with the desired runner or prompt under a new id. If draining already
  started the request, cancel is refused: use `stop`/`destroy` for a live child.
  Unknown requests and another orchestrator's queue entries are refused too.
  `destroy`/`restart` on a queued spawn point to `send cancel`, since no child
  container exists yet.
- **Done.** A child reports `done` when finished. If its work tree is dirty or
  its HEAD is detached, the broker refuses with `uncommitted changes` (or
  `detached HEAD`) and does not relay it. Otherwise the broker fetches the
  branch to the host, imports it into the orchestrator, then delivers `done`
  with `imported_ref` and `imported_sha`. Merge that ref yourself. The default
  `on_done: destroy` removes the child after delivery and its status reply;
  `on_done: keep` leaves it available for another session. A grant without
  `destroy` defaults to `keep` and refuses an explicit `destroy` policy.
  Import failures arrive as `import_error`, keep the child, and can be retried
  with `import` after fixing the cause. When the import succeeded but the
  child is kept anyway (the grant lost `destroy`, or the destroy marker could
  not be set), the report carries `on_done: keep` and `on_done_reason`
  instead. An import whose superproject commits name submodule commits the
  host does not hold on a ref (a submodule commit rebased or amended after a
  bump recorded it; see [git-bridge.md](git-bridge.md#submodules)) still
  succeeds, but the warning is appended to the `done` body and to the child's
  status reply, and the child is kept so it can recover the old commits.
  `import` returns the same warning in its status detail. While the finding
  is open, a `done` at an already imported SHA transports and checks again
  instead of reusing the import (a recovery on a submodule branch leaves the
  superproject SHA unchanged), and `destroy` refuses without `force: true`.
- **Import.** `import` brings a running child's branch into the orchestrator
  at `refs/jailbee/from/<child>/<branch>`, without merging. The orchestrator
  merges or cherry-picks from that ref itself; conflicts are its to solve.
  A stopped child is refused ("restart it first"). The orchestrator needs a
  branch and must not be a mount-mode container; its tree may be dirty or
  have an in-progress merge because the transport only writes refs and objects.
- **Update.** `update` (allowed by the `import` operation) brings the
  orchestrator's current branch into a running child at
  `refs/jailbee/from/<orchestrator>/<branch>`. The child receives an `update`
  message with `imported_ref`/`imported_sha`. Without `--merge`, the child
  merges that ref itself. With `--merge`, a message with `merged_head` means
  the branch was already updated: the child re-reads files and must not merge
  `imported_ref` again. Optional `ref` selects a full `refs/` name or 40-hex commit in the parent's
  repository, with spawn's validation; optional `base` selects a host branch
  using spawn `--new --base` resolution (including `new.autofetch`). They
  cannot be combined. Explicit sources land at
  `refs/jailbee/update/<orchestrator>/<manifest-id>`, never overwriting the
  parent's current-branch ref or a child's imported ref. Without `--merge`,
  no worktree, index, local branch or base anchor is moved by the broker. Detached parent HEAD
  is refused only when neither selector is supplied.
- **Stop** a child (a clean shutdown that outlives the 120s budget escalates
  once to a forced stop, and the outcome says so; if the forced stop fails
  too, the stop is refused); **restart** a stopped child with a new prompt (it counts
  against the limit and is queued if the limit is full). A running child is
  refused ("stop it first"). Once `send stop --child SHORT --wait` reports
  `done`, an immediate restart sees the child as stopped. Stop also accepts
  `--wait --until done --json`: its single final status makes `--until done`
  equivalent to `--wait`, and `--json` prints one JSON status object on stdout
  with the request ID on stderr.
- **Destroy** (needs `destroy` in the grant) works on a running or stopped
  child; a done `keep` child needs only `destroy`, not `stop` first. It is
  refused for uncommitted changes or commits never imported: HEAD must equal
  the last import. Unreadable status also keeps the child. A
  child's starting commit counts as imported, so one that never committed
  is destroyed without `force`. A
  stopped child's HEAD is the one recorded when the broker stopped it; a
  child stopped any other way is refused until restarted.
  `force: true` overrides the guard.
- **Messages** go both ways with replies (`note`, `question`, `blocked`,
  `done`). A child can only message its orchestrator, and an orchestrator only
  its own children. The broker relays each message under a fresh `h-<hex>`
  id and keeps the sender's own id in `origin_id`; a reply naming the relayed
  id reaches the other side with `in_reply_to` set to that original id.

If the orchestrator is stopped, `done` waits as an ordered finish item:
import, delivery and cleanup run when it returns. If it is destroyed, the
child is kept and told the report cannot be imported; the fetched branch
remains on the host. A child that commits or edits after `done` is also kept
instead of destroyed, with a notice to the orchestrator.

## Typical workflows

In both, one child takes one whole unit of work: a ticket or a plan. Inside
its own container the child is free to use its own subagents for the steps
of that unit; the orchestrator never splits a plan's tasks across children.

**A bug backlog.** The user asks the orchestrator to work through clear bug
tickets on GitHub. The orchestrator reads them with the read-only `gh`,
spawns one child per ticket (`fix/issue-<n>`) whose prompt carries the
ticket text and the acceptance tests, and lets each child investigate, fix
and test. Each `done` arrives after auto-import; the orchestrator merges its
`imported_ref`, while default cleanup frees the slot for the next ticket. Forking
each new child from the orchestrator's latest merged HEAD keeps later
fixes from conflicting with earlier ones.

**A series of plans.** The user hands over a higher-level plan that orders
several implementation plans (for example written with the superpowers
`writing-plans` skill), some independent and some depending on others. The
orchestrator spawns a child per plan whose dependencies are met, one per
free slot. When a child is done it merges the already-imported result, resolves
any conflicts itself, commits, and only then forks the plans that depended
on it, so they start from the merged work. It continues step by step until
the higher-level plan is complete.

A child inherits only git commits, so a plan must reach it either committed
in the repo or in a directory every container sees through a host mount
(`host_mounts`), such as a shared `.local/`. A plan in a gitignored
directory without such a mount is not there in the child; it would have to
travel in the prompt, which is capped at 64 KiB. When children share such a
directory, each should write only its own files in it.

## Protocol reference

The wire schema behind `jailbee inbox` is documented in the
[orchestration protocol reference](orchestration-protocol.md). Agents use the
inbox commands; the schema page is for protocol development and review.

## Skills

Two skills teach the agents the inbox workflow, so they cooperate without help:

- `jailbee-orchestration` for the orchestrator: start with the operational
  `SKILL.md` for grant checks, child briefs, the inbox loop and integration.
  Its links lead to the bundled `references/` for the active branch of the
  workflow, such as a checkpoint, service refresh, restart or publication.
- `jailbee-orchestration-child` for the child: that it is a worker, how to use
  inbox commands to send
  `note`, `question`, `blocked` and `done`, and that everything must be
  committed before `done`.

They are bundled in `docs/skills/` and copied to every enabled agent by
`jb apply` and `jb new`, like the other [bundled
skills](agents.md#10-the-bundled-jailbee-skills).
