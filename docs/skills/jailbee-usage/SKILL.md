---
name: jailbee-usage
description: Use when running or explaining day-to-day `jailbee` (`jb`) commands against an already-set-up repo — creating/entering/destroying branch containers, the host↔container git bridge (`jailbee git push`/`pull`/`fetch`/`checkout`/`diff`), network modes (`jailbee net strict|loose`), egress overrides (`jailbee net egress ls|add|rm|export`, short alias `jailbee egress`), port forwarding (`jailbee port ls`/`to-container`/`to-host`/`rm`), the optional remote SSH service (`jailbee remote ssh`), the optional web dashboard (`jailbee remote web`, `jailbee serve`), `jailbee dashboard`, `jailbee console` (the interactive `jb>` prompt), bare `jailbee` and the `default_command` setting, `jailbee config edit`, `jailbee agent use|show` (the repo's default Claude runner), `jailbee litellm up|down|status|login|logout|logs` and in-container `claude-jb`, snapshots, mounts, `jailbee ide`/`jailbee chrome`/`jailbee firefox`/`jailbee browser`/`jailbee apps ls`/`jailbee apps run`/`jailbee exec --detach`, background ops, reviewing PRs with `jailbee new --pr`, opening/updating PRs with `jailbee pr push`/`jailbee submodule pr push`, publishing an in-container agent's staged review comments with `jailbee review apply` and issue actions with `jailbee issue project|apply|resolve` (stage project additions, field updates or removal with `jailbee issue project N`; details in [the project-action reference](references/commands.md#in-container-outbox-commands)), browsing both with `jailbee outbox`, settling an uncertain PR or issue action with `jailbee outbox resolve`, and discarding proposals with `jailbee outbox clear`, listing published actions with `jailbee outbox sent ls`, stored agent logins and credential groups (`jailbee account`, `jailbee account group`), the shared RDP display (`jailbee display up|down|status`) and attaching the host display (`jailbee display attach`), native windows over `waypipe ssh`, the optional work network (`jailbee net migrate`), host-local config (`jailbee config edit --local`, `jailbee config migrate`) and silencing advisories (`jailbee dismiss`). Trigger on "how do I use jailbee", "jailbee new/shell/git/net/port/dashboard/config edit", "jailbee litellm", "claude-jb", "jailbee remote ssh", "jailbee remote web", "jailbee serve", "web dashboard", "connect to Jailbee over SSH", "how do I use gie", "gie new/shell/git/net/port/dashboard" (`gie` was jailbee's pre-1.0 command name, removed in 1.1.0 — users may still say it out of habit), "edit jailbee config interactively", "jailbee config edit keys", "spin up a container for this branch", "push/pull/merge the container branch", "switch the container to loose/strict", "allow this container to reach X", "add a host to the allowlist", "why can't the container reach X", "forward a port into/out of the container", "expose adb inside the container", "review this PR in a container", "open a PR for a submodule", "publish this submodule's commits as a PR", "post my review comments", "apply the review", "jailbee review apply", "what's pending in the PR outbox", "luo kontti tälle branchille", "vie/tuo muutokset kontista", "välitä portti konttiin", "salli kontille pääsy hostiin", "lisää host sallittujen listalle", "avaa PR alimoduulille", "vie alimoduulin muutokset PR:ksi", "postaa katselmointikommentit", "julkaise katselmointi", "jailbee account ls/use/park", "jailbee account group", "jailbee issue apply", "apply the staged issues", "jailbee outbox", "what has the agent staged", "jailbee net migrate", "jailbee config migrate", "julkaise issuet", "switch which account the container uses", "switch the Claude account", "change which Claude login the container uses", "store this login", "store this Claude login", "vaihda tili", "vaihda Claude-tili", "mikä tili kontissa on käytössä", "mikä Claude-tili kontissa on käytössä", "jailbee display attach", "GUI app from the shell does not open a window", "jailbee apps", "jailbee browser", "jailbee firefox", "launch a GUI app in the container", "run a command in the background in the container", "käynnistä selain kontissa", "avaa gui-sovellus kontissa". For first-time repo configuration instead (writing `.jailbee/config.yaml`, `install.d/` snippets, golden-image tailoring) use the jailbee-repo-setup skill.
---

# Using JailBee day-to-day

`jailbee` (short form `jb`) runs many isolated dev environments in parallel
on one Linux host. Each environment is an **Incus system container** cloned from a
prebuilt "golden image", carrying its own backend, frontend, Docker daemon, IDE,
and browser — no port/name/schema collisions between branches.

`gie` is the pre-1.0 name of this tool. The `gie` command was **removed in
1.1.0** and no longer exists — always use `jailbee` (or `jb`). If a user types
`gie`, tell them the command is now `jailbee`; if a repo still keeps its config
in `.gie/`, that directory is no longer read (removed in 2.0.0) and the
fix is `git mv .gie .jailbee`.

This skill is for **using** an already-configured repo (one that has
`.jailbee/config.yaml` and where `jailbee init` + `jailbee base build` have already run). If
the repo isn't set up yet, or you need to change `.jailbee/config.yaml`, use the
**jailbee-repo-setup** skill instead — unless the user just wants a quick,
throwaway container with no committed config at all, in which case `jailbee
new` already works as-is: see [Working without a repo config](#working-without-a-repo-config-scratch-directories)
below.

Goal: answer almost any "how do I do X with JailBee" question and run the right
command without falling back to `jailbee --help` for every step. The full flag-level
reference lives in [`references/commands.md`](references/commands.md) — read it
when you need an exact flag or an edge case this page doesn't cover.

**Omitted values.** Every command accepts its values as arguments, and asks
for any that are missing — but only on an interactive terminal. Inside a
container you have no terminal: a command with a value left out exits 2 with
`missing <value>; … Candidates: …`. Read the candidates from that message
and re-run with the value spelled out. `JAILBEE_NONINTERACTIVE=1` forces the
same behaviour on a terminal. Usage lines below write such values as `[NAME]`;
always pass them.

## Claude session resume

On normal `jailbee stop` and `jailbee restart`, interactive Claude sessions
resume in their own window with the original launcher and options, starting
in the container's repository root. This includes sessions started outside the
managed autostart window, such as SSH sessions. A restored session uses an
unused Claude autostart slot rather than opening an extra fresh Claude window;
exact saved window matches take priority, and extra restores do not replace
existing windows. Inline launcher environment assignments are restored only when
recognized as static shell words with unquoted keys; expansions, unquoted glob,
brace and tilde characters, quoted or escaped keys, escaped newlines, and escaped
dollar signs or backticks inside double quotes are skipped, not evaluated.
Complex shell syntax, including command substitutions containing whitespace, may
prevent launcher recognition. Prefer
`agents.<name>.env` for reliable restored environment values. Shell environment, non-Claude
processes and background sessions are not restored. A matching JailBee launcher marker
preserves the original `claude-jb` flags. Without a valid marker, a captured
process command line naming `claude` or `claude-jb` is used; otherwise resume
falls back to plain `claude`. Plain `claude` sessions do not need a marker. The `autostart.resume_agent_sessions` setting defaults
to `true`; setting it to `false` consumes a saved snapshot without resuming.
Entries stay pending until their agent launch succeeds or their session's
start/end hook acknowledges them, so failed earlier `on_start` stages or failed
launches do not lose sessions on retry, and manually resumed or ended sessions
are not relaunched. Re-entering autostart also skips registry sessions with a
matching live PID and process start time. This acknowledgement protocol ships
with the runtime code and needs no rebuild.
Older containers need a golden-image rebuild and recreation only to install
the original shutdown unit and launcher markers; `jailbee apply` alone does not
retrofit those. Unit tests cover the stop/start integration; a real-container
restart check remains unverified in this environment. For a host reboot, use
`jailbee stop --all` before it and `jailbee resume` afterwards: see
[host-wide lifecycle](references/commands.md#host-reboot). Both commands work
over remote SSH and web command policy within visible repositories only;
excluded repos and orphans remain untouched, with their saved entries left for
a local resume. Global offers Resume for eligible saved containers, or running
in-scope containers whose Incus start identity differs from the host's handled
boot record. Completed/skipped setup records that start and hides Resume until
the next boot, including after successful `jailbee apply` restarts. Running
containers without a record offer recovery once after upgrading; Resume verifies
or completes setup and backfills the record. Unregistered orphan groups never
offer Resume. A registered repo with an unloadable config offers local-only
Resume for saved containers or running containers needing setup, so the command
can report the config error and recovery hint. Refresh does not probe guest boot
markers. An unreadable journal keeps Resume available locally to report the error.
Actual host reboot and
raw `incus stop` smoke tests remain unverified.

## Repository services

Inside a container, use `jailbee service ls` and `jailbee service restart X`
instead of guessing how a configured service starts. `start`, `stop`,
`refresh`, and `logs X --follow` are also available. Refresh runs prepare;
if it requests elevated access, ask the orchestrator rather than attempting
to grant access yourself. The host or orchestrator can authorize it. On the host,
include the container before service names, e.g. `jb service restart C X`.
Automatic startup follows the selected services and dependencies. Repos can put
reserved `{stage: services}` entries in `on_start` after prerequisites, optionally
with disjoint `services: [names]` subsets. They inherit the detach boundary;
profiles preserve these slots. CLI/profile selection still controls which services
start, not the slots. Only stepless services stages are slots; legacy stages
with steps/chains stay ordinary work in either trigger. Slots reject network and
nonempty mounts; elevate service prepare steps instead. Multiple slots have
separate autostart status rows. See [service commands](references/commands.md#services).

### Status and log queries

`service ls` status probes are read-only; failures and timeouts do not change
lifecycle state. `service logs` reads tmux scrollback, not durable logs. Repeat
`--grep PATTERN` or `--filter NAME` for a union of matches; `-n` (default 30)
selects the last N matches across retained history before `-B`, `-A`, or `-C`
context is expanded. See the [full log-query reference](references/commands.md#status-and-log-queries).

For a one-shot line, start the wait in the background before the action, e.g.
`jailbee service logs api --wait 'ready' -A 40 --timeout 120 &`; save its PID
and wait for it after triggering the action. The wait
boundary is successful attachment to the tmux control output stream, not
command invocation; a short setup gap may be missed, and background launch
alone does not guarantee attachment. If the action already ran, use
`--grep PATTERN -n 5 -A 40` instead. Context before a hit may omit a short setup
gap. For errors, use `--filter errors -n 20 -A 30` if defined. Wait excludes
grep, filter, and follow; timeout defaults to 300 seconds (`0` is unlimited).
Exit codes are 0 match, 1 timeout, 2 invalid input, and 3 unusable pane.

### Health and waiting

Before long tests or service-dependent work, check `jailbee service ls` or run
`jailbee service wait api --until unhealthy` in the background. The latter also
matches stopped, failed, or exited. For connection refused, a blank UI, or HTTP
500, check `service ls` and logs first; fix the environment and restart the
service, rather than changing app code to mask a dead service. JailBee does not
automatically restart unhealthy services. On the host, put the container name
before the service name.

## Mental model (read this first — it explains every command)

Four ideas make the whole tool make sense:

1. **One container per branch.** `jailbee new feat/foo` provisions a container,
   clones the repo into it, and runs the repo's autostart steps. Slashes in the
   branch become dashes in the **container name**: `feat/foo` → container
   `feat-foo`. Incus resources are prefixed per-repo (`<container_prefix>-feat-foo`),
   so two repos coexist; you can always pass the **short** name (`feat-foo`) and
   JailBee resolves it.

2. **Clone mode vs mount mode.** Default is *clone*: the host repo is
   `git clone --shared`'d into `~/<container_prefix>` inside the container (e.g.
   `~/SampleApp`), giving the container its own working tree isolated from the
   host. *Mount* mode (`jailbee new <name> --mount`) bind-mounts the host working
   tree RW into the container instead — host and container share one tree. The
   git bridge below works only in clone mode (mount mode shares the tree, so
   there's nothing to bridge).

3. **The git bridge: the container is a git remote.** Because the container has
   its own clone, commits move between host and container over a tiny bridge
   instead of GitHub. `jailbee git fetch/checkout/pull` pull commits *from* the
   container; `jailbee git push` sends commits *to* the container. Each container
   records the **base branch** it was forked from (`user.jailbee.base_branch`, set at
   `jailbee new` time) — pulls merge into that base by default, and `jailbee ls`/`jailbee git
   diff` measure "how far ahead" against it.

4. **Network modes are a safety boundary.** Containers run **strict** by default:
   a kernel egress allowlist blocks everything except what `.jailbee/config.yaml`
   lists. **`github.com` is deliberately NOT allowed in strict mode** — so an
   unattended agent can't surprise-push. To push/fetch/use `gh`, switch to
   **loose** (full NAT) for the operation, then it auto-reverts.

## Global repository option

`--repo PREFIX` runs a command in an exact registered repo (never a path)
instead of the cwd's repo. It works before the command (`jb --repo x chrome
feat`), inside its path (`jb net --repo x egress add pypi.org feat`) or after
its arguments (`jb chrome feat --repo x`), but never after `--` (opaque
payload). Only one global selector is accepted; it cannot be combined with
`-c` / `--config`. Without it, local cwd / scratch behaviour is unchanged.
A leaf's own `--repo` keeps its meaning after its name: `net egress add` / `rm`,
`net refresh`, `console`. Put the global selector before
that leaf or group, e.g. `jb --repo x net egress add pypi.org --repo`.

## The daily loop

```bash
jailbee new feat/foo            # create container off the default branch, autostart everything
jailbee ls                      # see what's running + each container's git status
jailbee shell feat-foo          # drop into a shell (lands in ~/<repo>, the clone)
#   ... work, commit inside the container ...
jailbee git pull feat-foo       # merge the container's branch back into its base (e.g. main)
jailbee destroy feat-foo --force
```

Use `jailbee repo ls [--format table|json]` to inspect registered repos and
leftovers (profiles without registry rows). `jailbee repo rm [TARGET] [--yes]
[--dry-run] [--force] [--purge]` removes a repo by exact prefix or explicit
path (contains `/` or starts with `.` or `~`; use `./foo` for a relative path).
A bare `foo` always means the prefix, even if the current directory contains
`foo/`. Missing directories/configs and unregistered leftovers are supported.
The command prints a read-only cleanup plan first, including a warning when
container Git state could not be checked. Shared golden aliases are protected;
if another registered repo's config cannot load, golden objects are kept
conservatively. Resource cleanup matches exact names (never a prefix wildcard).
`--purge` removes only the repo-local override file and an unshared default
shared directory; overridden or overlapping/potentially shared paths and global
config references are kept. If the egress proxy is down, the result notes
that its fragment may remain and return on startup. `--force` bypasses
running-agent and work-loss guards; `--yes` skips the final confirmation, not
risk warnings.

`jailbee dashboard` (alias: `jailbee tui`) is the live, cross-repo version of
`jailbee ls` — an auto-refreshing TUI where you navigate containers and press Enter to act
(shell/ide/chrome/restart/stop/destroy, plus the workflow verbs — including
"Refresh from PR head" on a review container). Reach for it when juggling several
containers; reach for `jailbee ls` for a one-shot snapshot or scripting (`-o json`).
`jailbee ls` fits its columns to the terminal width, hiding low-priority ones with a
notice; `jailbee ls --wide` (`-w`) shows every column regardless.

Bare `jailbee` (or `jb`) on a terminal opens `default_command` from the host's
`global.yaml` (`dashboard` by default; also `gui`, `console`, `help`); off a
terminal it prints help and exits 0. `jailbee console` is an interactive
`jb[<prefix>]>` prompt for running jailbee commands without the prefix, with
completion and history: it starts in the repo containing the current directory
(or asks), `repos` lists the registered repos, `use [PREFIX]` switches repo, `dashboard` opens the dashboard,
`exit` leaves; locally it has no `remote.ssh` restrictions.
A repo with no `.jailbee/config.yaml` (a scratch directory) is listed and acted
on exactly like a configured one — no `--config` flag to pass, since the
dashboard runs each action's child process from that repo's own root. To adjust
one container's memory, use its **Memory** menu action in the dashboard;
the TUI picker uses `jailbee mem` behavior, including the
below-current-usage confirmation.
The refresh cadence is not a per-window setting: it comes from the global
config's `dashboard.refresh` and is shared by every dashboard through one
on-demand state service.
Each agent session that is not busy shows its prompt-cache state: nothing while warm, `⧗`
(cooling: answer soon) or `❆` (cold: the cache is lost) after the pill or AI
glyph, the exact age in the web tooltip and container details. A Claude session's TTL is the
one its transcript records (5 min or 1 h); otherwise the TTL per model comes
from `dashboard.prompt_cache_ttl` in `global.yaml` (defaults `claude-*` 5 min,
`gpt-*` and `o[0-9]*` 30 min, else 5). A known LiteLLM alias matches the routed
model, without its provider prefix.
The terminal dashboard includes known repositories with no containers by
default; toggle **Show empty repos** to hide or restore all such groups, or hide
an individual repository by prefix, in **Settings > Visibility** (its first row,
**Show system status**, hides or shows the host status bar).

The dashboard can also *create* a container. In the TUI, `n` asks for a
branch name and a base branch (pre-filled with the branch that repo's host
checkout is on) and then runs `jailbee new` in the terminal, so its own
questions — reusing an existing branch, and a branch autostart config that
widens network access — still get asked. Only those two fields are asked;
network, memory, cpu, mount and autostart come from the repo's config exactly as
they do for `jailbee new <branch> <base>` on the command line. The memory limit
comes from `defaults.memory` unless an explicit `--memory` override is supplied.
For review containers, select **New from PR…** in the TUI repo menu.
Enter a positive PR number; the dashboard runs `jailbee new --pr N` in that
repo and leaves the CLI's confirmations intact. A repo must have a usable
directory; orphan groups cannot create either kind of container.
An empty but registered repository can be targeted from its header: press `n`
in the TUI. Orphan groups remain view-only and cannot create containers.

## Creating containers — `jailbee new`

Repos may define `autostart.profiles` and `default_profile` to select stages.
`new --autostart-profile NAME` remembers that choice; later starts/restarts
run missing one-shot setup before the selected start stages. Built-in `none`
selects no configured repository stages or services unless an explicit service
selection overrides the profile; the generated `agents` stage remains selected.
On restart, `--autostart-profile none` alone preserves explicit services; use
`--reset-services` to clear that selection. `all` selects every
configured stage, while `--no-autostart` also skips agents. `autostart profile
CONTAINER` shows the choice; append NAME to switch (or `--no-run` to store
only). A running switch starts missing setup and newly selected start stages,
never stops existing work, and refuses during a detached run. One-shot stages
are attempted once even on failure; legacy containers count them all done.
Agent/app autostart remains independent. The terminal dashboard has a
Lifecycle picker and an opt-in PROFILE column (`autostart_profile`).

`jailbee new` figures out what to clone from whether `<branch>` already exists
upstream and whether you pass a `<base>`:

| Invocation | Result |
|---|---|
| `jailbee new feat/x` | branch doesn't exist → clone default branch, `checkout -b feat/x`; base = default branch |
| `jailbee new feat/x` | branch exists → clone it as-is (review/test an existing branch); base = default branch |
| `jailbee new feat/x feat/base` | branch doesn't exist → fork `feat/x` off `feat/base` |
| `jailbee new feat/x feat/base` | branch exists → clone it as-is with **base** `feat/base` (asks first; `-y` skips) |
| `jailbee new feat/x --current` | same, with the host's currently checked-out branch as the base |
| `jailbee new --current` | use the host's current branch as the work branch |
| `jailbee new mybox --mount` | mount mode — positional is the **container name**, not a branch; host tree bind-mounted RW |
| `jailbee new --pr 1234` | review PR #1234 (fetches the PR head, see "Reviewing a PR") |

A `<branch>` with none of `--current`/`--pr` is asked for on a terminal; without
one it exits 2 — always pass it (`jailbee new NAME`).

The `<base>` positional always names the container's **base branch** — the
branch `jailbee git pull` merges into and the target branch status resolves on
the host. The bridge anchor is still used by transport operations, but status
uses the host's live local branch (falling back to its last-fetched upstream
tracking ref). Forking off it is merely what happens when the work branch does
not exist yet. So the way to put an
existing branch on the right base is `jailbee new <existing-branch> <base>`; use
`jailbee git retarget` only to change a base after the fact.

Missing refs fail fast with the exact `git fetch` to run — JailBee does **not**
silently auto-fetch a base you don't have. A base that exists only as
`origin/<base>` is fine. By default it clones the *upstream* tip
(`origin/<default>`), not your possibly-stale local branch
(`new.clone_from`/`new.autofetch` control this).

In clone mode, `jailbee new` reads **only** the `autostart` section from the
target branch's committed `.jailbee/config.yaml` at the exact commit it clones —
every other config key still comes from your checkout. A deviation prints a
diff naming the ref or commit it read.

Privileges are checked separately, against the repo's reviewed baseline
(`refs/remotes/<upstream-remote>/<default_branch>`) rather than your
checkout — so a
checkout lagging the default branch is not treated as an escalation. A step
attaching an `optional_mounts` entry the baseline's same-named step doesn't
**always** asks for confirmation (defaulting to no; declining creates nothing).
A step widening network access from `strict` to `loose` asks only for an
untrusted head — a `--pr` whose head lives in a **fork**; an internal PR is a
branch in your own origin, so it warns and proceeds like any other branch.
`--yes`/`-y` accepts up front, on top of its existing job of skipping the
"branch already exists" prompt above. With `--background` the question is asked
*before* the run detaches, in your terminal; the answer is pinned to the commit
you were shown, and if the branch moves in between the worker aborts naming
that instead of provisioning an unseen config.

No committed branch config, or one that doesn't validate, falls back silently
(or with a warning) to your checkout's autostart. `--mount`/`--no-clone` are
unaffected, `--no-autostart` skips the read entirely (no steps run), and `jailbee
start`/`restart`/`apply` never read the branch — only creation does.
See [Configuration](../../config.md#where-does-the-autostart-config-come-from)
for the full diff format.

Useful flags: `--no-autostart` (skip the repo's autostart steps — fastest, lowest
risk), `--no-clone` (bare container, no repo), `--name` (override the derived
container name), `--memory`/`--cpu`/`--net`/`--storage` (one-off resource/network/storage-pool overrides; omit `--memory` to inherit `defaults.memory`),
`--background`/`-b` (provision detached, see below), `--tmux`/`--shell` (attach
to tmux / a shell once it's up; forces foreground), `--wait`/`--no-wait`
(override an `autostart` stage's `detach: true` for this run — see
[Background operations](#background-operations) below).

`--prompt FILE|-` starts the container's primary agent with an initial prompt
(`-` reads all of stdin, so add `-y` for an existing branch). The primary agent
is top-level `primary_agent` (`auto`: autostart agents first, `claude` first,
then by name; or an enabled agent name); its `agents.<name>.prompt_args` (preset
for claude, codex, opencode) say how the prompt is passed, else exit 2. Non-empty,
max 65536 bytes; conflicts with `--no-autostart`.

Submodules come along automatically (offline) and round-trip through pull/push;
the host repo's submodules must be initialised first or `jailbee new` hard-fails with
the fix. Only submodule refs travel, so never rebase or amend a submodule commit a
superproject gitlink already names (join parallel lines with a merge):
`fetch`/`checkout`/`pull`/`merge` warn about such dangling gitlinks, and `pull` then
skips its destroy cleanup so the container can still recover the old commit.

## Working without a repo config (scratch directories)

`jailbee new` (and every other command) works in a directory with **no**
`.jailbee/config.yaml` — no `jailbee config init` or `jailbee init` needed
first. Unless the host's `global.yaml` sets `scratch.enabled: false`,
JailBee synthesizes a config from that file's `scratch:` block, creates the
directory's Incus profiles on the fly, and registers it exactly like a
configured repo. `container_prefix` is still derived per-directory
(slugified from the directory name), but the golden image is pinned to one
alias — `jailbee-scratch-base` — shared by every scratch directory on the
host, so it's built once, not once per directory.

Four things to know before running `jailbee new` in a directory you haven't
seen configured before:

- **The first scratch directory on a host may prompt to build the shared
  image.** If `jailbee-scratch-base` doesn't exist yet, `jailbee new` asks
  to build it (a few minutes, one time); off a TTY it errors instead, naming
  `jailbee base build` to run manually. Every later scratch directory finds
  the image already there and skips straight to creating the container.
- **A non-git directory needs `--mount`.** Clone mode has nothing to clone
  from outside a git repo, so `jailbee new work` in a plain folder fails
  with a pointer at `jailbee new --mount work` — mount mode bind-mounts the
  directory into the container instead.
- **It prints a one-line notice** naming where the values came from
  (`global.yaml (scratch.config)`) and which base image is in use, so it's
  never a silent surprise which config a container actually got.
- **A name clash with a *configured* repo is refused.** If the directory
  name slugifies to a `container_prefix` a repo with a real
  `.jailbee/config.yaml` already owns, `jailbee new` refuses and names both
  directories — taking that registration over would silently re-render the
  configured repo's egress allowlist from scratch defaults. The fix is
  `jailbee config init` here with an explicit `container_prefix:`, or a
  rename. Two *scratch* directories with the same name still share a prefix
  (see below).

Inside a Jailbee container, `jailbee config validate` checks only the repo
layer, not host global or host-local layers. Host `jailbee config validate
--repo-layer` performs the same check. Host paths are not checked, and mount
references supplied only by host layers are reported as unchecked.

On the host, `jailbee config show` / `jailbee config validate` both work here too, and
report the same synthesized source instead of erroring on the missing file.
The one command that still needs a real config file is `jailbee net egress
export`: it prints a replacement for the repo config's `egress_allow:` key,
and there is none here to replace. Refused directories: `/`, `$HOME`, and any
ancestor of `$HOME` (`/home`, `/Users`).

For work that outlives an afternoon, point the user at `jailbee config
init` (the **jailbee-repo-setup** skill) instead of leaving it on scratch
defaults shared with every other directory on the host — see
[`scratch`](../../config.md#scratch) for the full config block and its
limitations (two same-named scratch directories under different parents
share one prefix, exactly like two clones of one repo do).

## The git bridge — moving commits host ↔ container

This is the subtlest part; get the direction right and everything else follows.
All of these refuse on **mount-mode** containers (they share the tree — just use
git on the host). Top-level aliases exist: `jailbee pull`/`push`/`diff`/`fetch`/`checkout`/`retarget`/`merge` ==
`jailbee git pull`/`push`/`diff`/`fetch`/`checkout`/`retarget`/`merge`. `jailbee merge` was
withheld at first — that verb used to name today's `jailbee git pull` — but the
merge target is never inferred, so the old one-argument shape asks which
container to merge into instead of quietly merging into the host.

**Container → host (pulling the container's work back):**

- `jailbee git fetch <name>` — fetch into `refs/jailbee/<short>/<branch>`,
  transport the submodule objects, then point the host branch **and every
  submodule's branch of the same name** at what the container has — **without
  switching the working tree**. A host branch that has diverged is left alone
  with a warning.
  - `--force` — overwrite a diverged host branch anyway; always refused for the
    branch currently checked out.
  - `--tags` / `--follow-tags` / `--no-tags` — override `pull.tags` (default
    `reachable`) for this run: `all` tags, tags reachable from the fetched
    branch (lightweight and annotated alike), or none. Same three flags on
    `checkout`/`pull`/`push` below.
  - Switch the tree onto what was just fetched with `jailbee branch <branch>`.
- `jailbee git checkout <name>` — fetch, then fast-forward (or create) the matching
  host branch **and switch onto it**. Refuses on divergence and points you at `jailbee git pull`.
  Always fast-forward-only — `pull.ff` does not reach this command.
  - `--as <branch>` — land it on a differently named host branch (the default is
    the container's branch, or its PR head when the container has one).
  - `-b <branch>` — read a different branch **from the container**; it never
    renames the host branch. Same meaning on `fetch`/`pull`/`push`.
  - `--tags` / `--follow-tags` / `--no-tags` — override `pull.tags` for this run.
- `jailbee git pull [<name>...]` — fetch, then **merge the container's branch into its base
  branch** (`user.jailbee.base_branch`, e.g. `main`). This is the usual "I'm
  done, integrate it" command. By default (`pull.ff: auto`) it fast-forwards
  when the host branch is strictly behind and writes a merge commit
  otherwise — the "Merge branch 'X' from container Y" line only appears in
  the latter case, since git skips `-m` on a fast-forward.
  - `--into <branch>` — merge into a different host branch instead of the base.
  - `--current` — merge into the host's currently checked-out branch instead of the
    base (mirror of `jailbee git push --current`); mutually exclusive with `--into`, and
    errors if the host is in detached HEAD.
  - `--ff` — fast-forward only; refuse if histories diverged. `--no-ff` — always
    write a merge commit (the pre-1.4.0 default; set `pull.ff: never` to keep
    it permanently). Neither flag reads `pull.ff` (`never`/`auto`/`always`).
  - `--checkout` — if the target branch isn't currently checked out, check it out,
    merge, then stay on it (refuses on a dirty host tree). A target that is
    **not** checked out and fast-forwardable is always fast-forwarded at ref
    level, regardless of `--ff`/`--no-ff`/`pull.ff` — that's a ref move, not a
    merge.
  - `--cleanup` / `--no-cleanup` — force or skip the post-merge destroy-container +
    delete-branch steps (otherwise governed by the `pull:` config block, which can
    `prompt`/`always`/`never` each step).
  - `--tags` / `--follow-tags` / `--no-tags` — override `pull.tags` for this run.
  - **No name + a TTY** → multi-select picker; pulls each selected container in
    order and stops at the first failure.
  - **Several names** → `jailbee git pull a b`: the same batch as the picker, no picker.

**Host → container (sending host commits in):**

- `jailbee git push [<name>...]` — send a host branch into the container's clone. Source and
  action come from flags, from configured defaults (`push.default_source` /
  `push.default_action`), or are asked interactively when those are `ask`.
  - `--merge` / `--rebase` / `--plain` — after transport, merge/rebase the pushed
    ref into the container's branch, or just transport it (`--plain`). Refuses on a
    dirty container tree; conflicts leave the container mid-merge/rebase — resolve
    inside `jailbee shell <name>`.
  - `--ff` / `--no-ff` (with `--merge`) — `--merge` fast-forwards when the
    container is already on the pushed branch, which `--pr` always is, and makes
    a merge commit otherwise. When the two have diverged, that fast-forward is
    impossible: you are shown both commit counts and asked whether to make a
    merge commit instead. `--no-ff` answers yes up front, `--ff` refuses and
    fails. Without a TTY the divergence is an error naming `--no-ff`.
  - `--from <branch>` (default: host default branch) / `--current` (host's current
    branch).
  - `--pr` (PR containers only) — re-fetch the PR head from GitHub first, pulling in
    commits the author pushed since the container was created.
  - `--from-local` / `--from-origin` / `--fetch`/`--no-fetch` — which *copy* of the
    source branch to send. By default JailBee fetches and pushes
    `refs/remotes/origin/<source>`, because a local `refs/heads/<base>` only
    advances on `git pull` and is therefore stale right after a plain
    `git fetch`. `--from-local` sends the host's local branch as-is (use it when
    the host has unpushed commits); `--current` always resolves locally, and
    `--pr` bypasses the choice entirely (it pushes `refs/jailbee/pr/<N>/head`, so
    `--from-local`/`--from-origin` are rejected with it).
    Configured by `push.push_from` / `push.autofetch`.
  - `--tags` / `--follow-tags` / `--no-tags` — override `push.tags` (default
    `none`) for this run: `all` tags, tags reachable from the pushed branch
    (computed with `git tag --merged`, not `--follow-tags`'s own git meaning,
    so lightweight tags survive), or none. Applies with `--merge`/`--rebase`/
    `--force` too. Never re-points a tag that already exists in the container,
    and never reaches the GitHub origin — `jailbee pr push` sends no tags, with no
    flag to change that. A tag that already exists in the container pointing
    elsewhere is not skipped — git rejects it, and that failure aborts the
    whole push (the merge/rebase included) before it runs; container → host
    `reachable` skips such a tag silently instead, since that leg is git's own
    automatic tag-following rather than an explicit per-tag refspec. Move a
    re-pointed tag with `git push --force` first if this happens.
  - **No name + a TTY** → multi-select picker; source/action chosen once, applied to
    all, failures don't stop the batch (summary at the end).
  - **Several names** → `jailbee git push a b`: the same batch as the picker, no picker.
    `--pr` and `--force` take exactly one name (several exit 2).

**Container → container (merging one container's branch into another):**

- `jailbee git merge <source…> --into <target>` — merge one container's branch
  into another **without a host checkout**: objects travel source → host →
  target, no host branch, index or superproject working tree is touched (a
  host sub-repo can still be created, for a submodule born in the source
  container). The merge runs inside the target on whatever it has checked
  out, so conflicts are resolved there, in `jailbee shell <target>`.
  - `--into <target>` — never inferred. Repeat it for several targets; each
    one takes every source. Omit it on a TTY and jailbee asks which containers
    to merge into.
  - Omit the sources too (`jailbee git merge`) and jailbee asks for those
    first, then the targets. Both prompts are checkboxes, and the sources are
    merged in the order the rows were **listed**, not the order they were
    ticked — the prompt says so. With `-b` the source prompt is single-select,
    since one branch cannot describe several sources; the target prompt stays
    a checkbox. Off a TTY both ends must be given.
  - **A container cannot be named at both ends** — merging a container into
    itself would merge a branch into that same container's checked-out branch,
    which its own `git merge` says better. Each prompt hides the rows the other
    end holds, and a typed collision (`--into` naming a source) is exit 2
    before anything is merged.
  - `-b <branch>` — read this branch from the source container (only valid with
    one source). **Not submodule-safe:** the submodule transport enumerates the
    source's *checked-out* state, so a submodule that exists only on `<branch>`
    (or a gitlink no local sub-repo branch reaches) may not travel, and the
    target's `submodule update` can fail *after* the merge commit is written.
    For a repo without submodules it is unaffected; otherwise check the branch
    out in the container first and merge without `-b`.
  - `--plain` — transport the refs only; run no merge. The summary then says
    "transported", not "merged" — `--plain` is not a kind of merge.
  - `--ff` / `--no-ff` — the merge fast-forwards when the target is on the
    branch read from the source, and writes a merge commit otherwise. Two
    containers on one branch with commits of their own cannot fast-forward:
    JailBee prints both commit counts and asks (off a TTY it errors naming
    `--no-ff`). `--no-ff` always writes a merge commit; `--ff` fails on
    divergence. Exit 2 with `--plain`.
  - Several sources are merged into each target **one at a time, in the order
    given**, and stop at that target's first conflict or failure — the next
    source would land on a tree left in merge state. Targets are separate
    containers, so **a target that stops does not stop the ones after it**.
    Every target reports what landed, what stopped it, what was not attempted,
    and the command to resume; a run with several targets closes with a
    roll-up naming the state of each one.
  - Each source that lands prints its own `── Submodules` block naming the
    gitlinks that merge moved, read **inside the target container** (the
    merge commit exists nowhere else, so the host cannot diff it).

  ```bash
  jailbee git merge                        # pick the sources, then the targets
  jailbee git merge c1 --into c4
  jailbee git merge c1 c2 c3 --into c4     # one at a time, stop on conflict
  jailbee git merge c1 --into c4 --into c5 # both targets take c1
  jailbee git merge c1                     # pick the targets only
  jailbee git merge c1 --into c4 --plain   # transport only
  jailbee git merge c1 --into c4 --no-ff   # always a merge commit
  jailbee git merge c1 --into c4 -b feat/x # read feat/x from c1
  ```

**Inspecting the difference:**

- `jailbee git diff <name>` — by default the direct committed-tree diff against
  the host's live target branch. `--incoming` selects the contribution-only
  three-dot diff; `--wt` is working-tree-only, `--all` combines WT with the
  default committed diff, and `--stat` summarizes either committed view.
  Missing target refs or unreadable target objects produce a clear error.

`jailbee ls` surfaces the same picture per container without a diff: **BASE** (base
branch), **WT** (uncommitted changes), **DIFF ±** (direct committed-tree line
diff from the sync target), **↑** (commits unique to the container), **↓**
(commits unique to the sync target), and **MERGE**. The sync target is the
host target branch, except for a PR-bound container, which compares with the
PR head the host last fetched (↑ = push needed, ↓ = someone else pushed; cells
marked dim `pr`, or yellow `pr?` when that ref is missing and the host branch
stands in). A successful PR push to its own head branch updates that ref
immediately, before the next git-status refresh. An orchestration child
compares with its orchestrator ahead of any PR (↑ = commits not yet imported,
↓ = orchestrator commits it lacks; dim `⑂`, or yellow `⑂?` when the
orchestrator is stopped or not yet seen by the dashboard and the host branch
stands in; plain `jb ls` has no gather pass, so a PR-bound child keeps its PR
head there and others show `⑂?`). A fork (`jailbee fork`) is not a child: it
follows its own PR head or host branch, never its fork source. Equal trees can still have
nonzero commit counts. Stopped and mount-mode containers show `—` in the git
columns.

Status snapshots the host's `refs/heads/<base>` once per branch and uses the
same SHA for all matching containers. If that local branch is absent, it falls
back to `refs/remotes/<upstream>/<base>` and marks BASE as tracking. If neither
exists or its selected commit object cannot be read, comparison-dependent
values are `?`—never a pinned-anchor or unrelated-default fallback. No fetch,
fast-forward, or anchor write happens during a listing. When both refs exist,
local wins; a tracking-ahead or diverged relation produces a notice describing
the last-fetched ref only, not the remote server's current state. Bridge anchors
remain for transport; container-to-container `jailbee git merge` does not
refresh the host target or trigger an anchor fan-out. The next status gather
after the host branch moves naturally reads its new tip.

The JSON `git_status` object exposes `target_diff`, `ahead_count`,
`behind_count`, `base_source`, `base_sha`, `tracking_relation`,
`upstream_ref`, `sync_target` and `host_ahead_count`/`host_behind_count` (counts are digits, `"?"` or `"missing"` when the container lacks the target commit). `ahead_diff` was removed; configured uses warn and explicit
`--fields ahead_diff` errors. Per-submodule `ahead_ins`/`ahead_del` are
replaced by `target_ins`/`target_del`; use `target_diff` for the direct line
diff or `jailbee git diff --incoming` for the former contribution view.

**MERGE**'s values, in priority order — a live state always outranks a
prediction:

| Value | Meaning |
|---|---|
| `conflict!` | Unresolved conflict in the container **right now** (unmerged paths). |
| `merging` / `rebasing` / `cherry-picking` / `reverting` | That operation is in progress — conflicts resolved, the commit is pending. |
| `conflict` | *Prediction only:* merging this branch into its base would conflict. Nothing is running. |
| `ok` | *Prediction only:* would merge cleanly. |
| `?` | The live state couldn't be probed. |
| `—` | No data — stopped or mount-mode container. |

So a container left mid-merge by `jailbee git push --current` reads
`conflict!`, not `ok`, even though a clean merge to base is still predicted —
that's the whole point of tracking the live state separately.

Opt-in **H↑**/**H↓** (`host_ahead`/`host_behind`) always count against the host branch, whatever the sync target (equal to ↑/↓ on host-synced rows).

Two more git-status columns exist but are **off by default** (opt in with
`--fields` or the `ls:` config block — see [Configuration](../../config.md#ls--remembered-columns)):
**LOCAL ±** (`local_diff`) and **L↑** (`local_count`) — the diff between the
container's HEAD and the *host's currently checked-out branch*, as opposed to
DIFF ±/↑/↓'s live target comparison. They show `?` when neither side happens
to hold the other's commit as an object — the probe never fetches or pushes to
force an answer out of a listing command. A `jailbee git pull` may make the
container's tip available on the host, but does not change which ref LOCAL
compares against.

The destroy guard's "commits not on the host" check (below) depends on the
container's HEAD sha and whether any remote-tracking ref contains it.
Neither is a `jailbee ls` column, but both appear in the `git_status` field's
JSON payload (`jailbee ls -o json`, keys `head_sha` / `remote_contained`) for
scripting. The same check covers the container's other local branches:
one whose tip is not on the host or behind a remote-tracking ref is listed
in the dashboard's context card and named in the destroy warning (no column).
The guard does not see reflog-only commits (abandoned detached-HEAD work),
`refs/stash`, tags off any branch or submodule branches; "behind a remote" means
any remote-tracking ref in the container, stale ones included; an unreadable
branch list shows as `other branches not checked`.

**Two more bridge commands:**

- `jailbee git retarget [<name>] [<new-base>] [--merge]` — re-point a container at a
  different base branch (rewrites `user.jailbee.base_branch`; `pull`/`push`/`ls`
  follow it). Without `<new-base>` it asks on a TTY — type the name, Tab completes from the host's
  other local and already-fetched upstream branches (error off one), just like
  the new-container base picker. Local branches take precedence; a remote-only
  base uses `refs/remotes/<upstream>/<new-base>` without creating a local branch.
  The dashboards' "Change base branch" entry uses the same suggestions.
  The stacked-PR tool: when a parent PR merges to `main`, retarget
  its dependent container from the parent branch onto `main`. `--merge` does
  **not** honour `push.tags` or `push.ff` — the merge it runs always behaves
  as `none` for tags and always writes a merge commit for `ff`, and there is
  no flag to change either.
- `jailbee branch [<branch>] [--container <name>] [--submodules-only]` — put the
  tree on one branch, superproject and submodules, when they land on a detached
  HEAD after clone/push/pull. No `--container` → the host repo; `--container
  <name>` → that container. On the host, a BRANCH argument checks that branch
  out in the superproject first and then aligns the submodules to it, so jumping
  the whole tree back to `master` is one command; `--submodules-only` keeps the
  superproject where it is. A container's branch is its identity, so BRANCH
  never switches it there, and `--submodules-only` combined with `--container`
  is rejected (exit 2). `jailbee branch <b>` removes submodules `<b>` lacks
  (refuses if they have local changes) and restores them on return. No `-c`
  short form: `-c` is `--config` on every jailbee
  command.

  ```bash
  jailbee branch                              # host, align to current branch
  jailbee branch master                       # host, whole tree to master
  jailbee branch master --submodules-only
  jailbee branch --container feat-foo         # container 'feat-foo', its branch
  jailbee branch master --container feat-foo
  ```

**Recipe — merging several containers through one.** Three features built in
parallel become one branch without resolving anything on the host, which is the
one place with no tests, no lint gate and no agent. The direct way, since all
three sources are themselves containers, is `jailbee git merge`:

```bash
jailbee git merge feat-a feat-b --into feat-c   # one at a time, stop on conflict
#   conflict? resolve inside container c, run the gates there, commit the merge
#   (resume from wherever it stopped — the summary names the exact command)
git checkout main
jailbee git pull feat-c --current               # all three land on main at once
```

The older, manual way — still what to use when a source is a plain host branch
with no container of its own — sends each branch through the target via
`push --current`:

```bash
jailbee git checkout feat-a          # host HEAD → feat/a, taken from its container
jailbee git push feat-c --current    # feat/a into container c, merged into its branch
#   conflict? resolve inside container c, run the gates there, commit the merge
jailbee git checkout feat-b          # repeat per feature
jailbee git push feat-c --current
git checkout main
jailbee git pull feat-c --current    # all three land on main at once
```

`--current` is load-bearing there: `push`'s default source is the container's
*base* branch, so without it you would send `main` into c. The action must be
a merge or rebase — `plain` transports the ref without applying it, so no
conflict ever appears. Containers a and b survive the last pull and are
destroyed by hand either way.
Full version with the cleanup rules: [Git bridge](../../git-bridge.md#merging-several-containers-through-one).

## Network modes — `jailbee net`

```bash
jailbee net loose feat-foo             # full NAT — e.g. for a fetch from an off-allowlist host
#   ... push or fetch over the network ...
# auto-reverts to the previous mode after ~15 min (loose_auto_revert)
jailbee net loose feat-foo --for 2h    # pick the TTL for this switch only
jailbee net loose feat-foo --no-revert # stay loose until switched manually
jailbee net strict feat-foo            # back to the egress allowlist now
```

`loose` auto-reverts to the previous mode after a TTL (default 15 min, see
`loose_auto_revert` config). Per switch, `--for <dur>` overrides that default
(`30s`, `45m`, `4h` — max 24h; `--for never` = `--no-revert`, and the two flags
are mutually exclusive). With neither flag JailBee **asks interactively** — only on
a TTY, with `JAILBEE_NONINTERACTIVE` unset and the policy enabled; anywhere else the
configured `after` applies silently. In a script, pass `--for` or `--no-revert`
rather than relying on either behaviour. A disabled policy schedules nothing and
never asks, but an explicit `--for` is still honoured.
`jailbee ls` shows the remaining TTL while any container is loose. The
**no-push-from-strict gate is intentional** — don't add `github.com:22` to the
strict allowlist to "fix" a failing push; push from the host (`jailbee git pull`
then `git push`, or `jailbee pr push`) or switch to loose for the op. `jailbee net
refresh` re-resolves the allowlist hostnames (useful after a CDN rotates IPs);
`jailbee net status` shows the refresh timer + per-repo pools.

**Two network generations.** By default strict containers sit on `incusbr0`
and loose ones move to the `jailbee-loose` bridge, so a mode switch replaces
the NIC and the address changes. `jailbee net migrate` (host-wide, asks first)
makes the `jailbee-work` network the default for **future** containers: a
fixed IPv4 address on one bridge, with strict/loose switched by swapping ACLs
on the NIC and loose egress scoped to the container's own address. Existing
containers stay where they are, and `jailbee net migrate --undo` makes legacy
the default again without moving anything. The work network is IPv4-only, and
switching back to strict does not cut a connection loose mode already opened.

## Egress overrides — `jailbee net egress`

For a host a container needs that isn't in `.jailbee/config.yaml`'s
`egress_allow`, and doesn't belong there (a one-off, not something the
whole team needs), add it without touching the config:

```bash
jailbee net egress add feat-foo pypi.org files.pythonhosted.org  # this container only
jailbee net egress add pypi.org feat-foo   # this container only
jailbee net egress add pypi.org --repo     # every container of this repo, this host
jailbee net egress ls feat-foo             # what applies, and where each entry came from
jailbee net egress rm pypi.org feat-foo    # undo it
```

Three facts that matter when explaining this:

- **Additive only.** An override can widen the strict-mode allowlist, never
  narrow it — `config.yaml` is always the floor. `rm` refuses an entry that
  exists only in `config.yaml`, pointing at the file instead.
- **Container scope is the default**, and dies with the container (stored
  in its own label). `--repo` is the wider, explicit opt-in: every
  container of the repo, on this host only.
- **Host-local, not committed** either way — repo-scoped entries are stored
  in `~/.config/jailbee/repos/<container_prefix>.yaml`, never shared with the
  team or seen by a reviewer or CI. That's also the risk: see
  [docs/security.md](../../security.md#egress-overrides) before suggesting
  one as a substitute for adding to `config.yaml`. If a host turns out to
  be needed permanently, `jailbee net egress export` prints a paste-over
  replacement for the config's `egress_allow:` key.

Wildcard entries (`*.example.com`, apex included, ports 80/443; `*.example.com:8443`
for one port) go through an on-demand Squid proxy container instead of the ACL.
They only reach tools that honour `HTTP_PROXY`/`HTTPS_PROXY`, and on the work network with `egress_proxy_always` (the default) the variables are always set and no new shell is needed; on a legacy container, or with the key off, a new shell is needed after the first wildcard. Container scope
(`jailbee net egress add '*.x.org' <name>`) needs the work network and is
refused (exit 2) on a legacy container; use `--repo` there. `jailbee net
egress ls` shows a `VIA` column, and `jailbee net status` / `jailbee doctor`
report the proxy.

Both `add` and `rm` accept several entries. An existing container name may
appear anywhere among them; two container names are an error. Use `--container`
to select the target explicitly, or `--repo` for repo scope. Entries are checked
as a batch before changes are stored; already allowed entries are harmless.

Also available as the short root alias `jailbee egress add|rm|ls|export`.
Full flag reference: [references/commands.md](references/commands.md#egress-overrides--jailbee-net-egress).

## The login is often shared between repos — `credentials`

Several repos on one host can share a **single login per agent** (Claude
today), and on a recently set-up host they usually do: a `global.yaml` written
by `jailbee config init --global` ships `credentials.group: default`, which
puts every repo on that host in one group. Hosts whose `global.yaml` predates
that key, or that set `group: null`, keep one login per repo.

Only the *credential* is shared. Each repo keeps its own `~/.claude`, so
project history, MCP config, sessions and skills never cross repos. Inside a
container of a member repo:

- `~/.claude` is this repo's own config home, as always
- `~/.claude-creds` is the **shared** directory, holding `.credentials.json`
  and the rotation lock, and `CLAUDE_SECURESTORAGE_CONFIG_DIR` points at it
- this repo's own `~/.claude/.credentials.json` does **not** exist — joining
  the group moved it out

You can tell from inside a container with `echo
$CLAUDE_SECURESTORAGE_CONFIG_DIR`: set means this repo is in a group, empty
means it keeps its own login.

**To change which account the group uses:** `/login` inside any member
container writes straight into the shared directory, and every other member
picks the new account up on its next Claude Code start. If the account is
already stored from an earlier `jailbee account park`, `jailbee account use
<email>` (see below) switches the whole group to it without a fresh login.

**"Why did my Claude account change?"** Almost always: someone ran `/login` in
a container of *another* repo in the same group. Point the user at the host —
`jailbee doctor` there names this repo's group and lists its other member
repos, and prints nothing at all when the repo shares no credential.

**The host-wide default** is `credentials.group` in
`~/.config/jailbee/global.yaml`; a repo-specific membership is
`credentials.group` in `~/.config/jailbee/repos/<prefix>.yaml`. Use
`jailbee account group set <name|none>` / `unset` to change this repo's local
choice. `jailbee config edit --local` edits the local file, and
`jailbee config show --layer local` inspects it. Two things about changing
membership are worth warning a user about:

- Joining **moves** this repo's credential into the group directory. If the
  group already holds a login and this repo has one too, `apply` asks which to
  keep and deletes the other — the two are independent grants, so the survivor
  is unaffected, but the loser is gone and needs a fresh `/login` to come back.
- Leaving does **not** restore anything. The join moved the credential out, so
  a repo that leaves has no credential at all and needs one `/login`.

Neither is reversible by jailbee, and neither can be run from inside a
container — there is no `jb` binary there.

`github.api_tokens` and `credentials.repos` in `global.yaml` are no longer read
in 2.0; repo-scoped egress rows in `state.sqlite` are still applied until
migrated (2.1.0 removes them). A command that loads the config fails (exit 1)
naming them until `jailbee config migrate` has moved them; `jailbee doctor`
still runs and lists them. It is a dry run by default; review the diff, then pass `--apply`.
Conflicts are left in place for manual resolution. The three moves are removed
in 2.1.0.

## Switching which account is in use — `jailbee account`

A *holder* is whatever directory a repo's containers read a credential from:
the credential group directory when `credentials` puts the repo in a group,
otherwise the repo's own config home. One holder has at most one live login
*per agent*; every other stored login sits parked in a host-wide store.

```bash
jailbee account ls                  # every login on the host, and where each is live
jailbee account use me@work.com     # switch this holder to a stored login
jailbee account park                # store the current one; next agent run asks /login
jailbee account rm old@work.com     # delete a stored login for good

jailbee account group ls            # the groups themselves, and what each holds
jailbee account group create staff  # name asked for when omitted; an empty credential group, before anything uses it
jailbee account group rm staff      # remove one nothing uses (parks any login it holds)
```

Five things worth knowing:

- **A switch is holder-wide.** In a credential group, every member repo moves
  with it. `jailbee account ls` is host-wide: one row per login, with the group
  it is live in, the repos sharing that holder, and the containers reading it —
  including a container moved by `jailbee account group use`, which is the only
  evidence a group no repo resolves to is in use.
- **`-a/--agent` picks the pool.** Every command acts on all enabled pooled
  agents by default; with more than one, `-a <agent>` narrows it. A typed
  account reference matching more than one agent's store is ambiguous, and off
  a TTY the error names the `-a` values to pass. `account group` commands take
  no `-a` — a group name is shared.
- **No restart.** Claude Code re-reads the credential when the file's mtime
  changes, so a session that is open right now picks the new account up on its
  next turn. The account shown by `/status` can lag until the session restarts;
  authentication does not.
- **Adding an account is `park` then `/login`.** There is no `add`: only a
  browser login creates a credential, and it lands in the holder by itself.
  Logging in as an account that is *already* parked is fine — the two grants
  are independent, so the new one is stored under a name with a `~<timestamp>`
  suffix (`me@work.com~20260828-104233`). Pass that full name to `use`/`rm`
  when a bare email is reported as ambiguous.
- **A login is never copied.** Every operation moves the file, because two
  copies of one login share a refresh-token lineage and the first rotation
  silently kills the other. That is also why `rm` is permanent.

If a container says "Not logged in" straight after a switch, run
`jailbee doctor` on the host: a holder with parked logins and no live one is
what a `park` leaves behind.

A login that has sat parked for a long time can also come back dead — Anthropic
can revoke the grant, and JailBee never contacts the token endpoint, so it
cannot tell in advance. The symptom is a `/login` prompt in the container right
after a switch that reported success. Logging in there fixes it, and the new
credential lands in the holder as usual.

## Unattended Claude sessions

`agents.claude.unattended: true` is the default for `claude` and `claude-jb`,
including children. Managed settings select bypass permissions without the
acceptance dialog and remove AskUserQuestion and EnterPlanMode. ExitPlanMode stays
for user-entered plan mode with Claude Code's normal approval dialog; the hook
leaves it undecided. The plugin's `PermissionRequest` hook auto-rejects other
permission prompts with guidance to use a safer command shape, or ask
the user if unavoidable. Managed-policy memory defines conversational questions:

```text
❓ **Q12** - **Title**: question text
a) first option
b) second option
➡️ a: rationale
```

Numbers are unique across the conversation. Options and recommendations are
optional; no options means an open question. A recommendation without a leading
letter recommends yes. Answer `12a`, `Q12a` or `Q12: a`; "yes" accepts the
recommendation. Do not use dialogs for questions. A clarifying follow-up to question 2 is numbered `Q2.1`, `Q2.2` and answered `2.1a` or `Q2.1: a`; other forms such as `Q2'` stay plain text.

For the old behaviour set `agents.claude.unattended: false` on the host, run
`jb apply`, restart running containers to switch the policy mounts, and start a
new session. The same settings file is delivered through the managed drop-in
and `--settings` on JailBee launches and shell-typed `claude`/`claude-jb` (rebuild
the base for the shell changes). Remote managed settings suppress drop-ins but
not the flag. IDE binary launches, managed-only settings (`allowedChannelPlugins`)
and organization policies blocking plugins or hooks remain outside its coverage.
`jb doctor` warns from the last fetched `remote-settings.json`; delete the
organization's Claude Code managed settings in the admin console to restore
drop-ins, rather than toggling a setting off. `agent_instructions: false` omits
only the question instruction, not the permission settings. Do not edit shared
Claude user settings to implement this switch.

## Host-wide agent instructions

`/etc/claude-code/CLAUDE.md` holds the host-wide instructions from the host's
`~/.config/jailbee/AGENTS.md` (`$XDG_CONFIG_HOME/jailbee/AGENTS.md` if set).
It is read-only in the container; to change it, edit that file on the host,
not the managed file or a shared `~/.claude/CLAUDE.md`. Run `jailbee ls` on
the host to refresh the copy; the next Claude session reads it, not an
already-running one. Existing repos need `jailbee apply` once and a restart
of running containers to add the mount. `agent_instructions: false` in the
host's `global.yaml` skips updates and removes the mounts after apply and
restart, but retains host staging. Only Claude is wired today.

## Claude Code through LiteLLM — `claude-jb`

On the host, enable `litellm.enabled: true` in `global.yaml`, then run
`jailbee litellm up`, `jailbee litellm login [ACCOUNT] [--provider chatgpt|xai]` (`logout`/`logs` likewise;
an omitted `ACCOUNT` or `--provider` is asked for on a terminal, exit 2 without one)
(ChatGPT device code; xAI in the host's browser), `jailbee litellm up` again (the first leaves an unlogged account
stopped), `jailbee base build` per repo and `jailbee apply` per repo. Inside a
container, `claude-jb` runs Claude Code through the proxy while plain `claude`
remains native. `claude-jb -C 1m` (or `--context 272k|1m|max|<tokens>`) picks the
session's context window up to the profile's ceiling — the built-in ChatGPT routes default to 1,050,000, `-C 272k` opts down, and
lowercase `-c` is still Claude's `--continue`; `claude-jb --help` lists the options.
On the host, `jailbee quota` shows Claude and ChatGPT subscription windows by
account, with observation age. Claude readings come from active sessions without
a request; ChatGPT costs one 1-token proxy request per account. Inside a container,
`jailbee quota [-P NAME] [--json]` selects the current agent;
`jailbee litellm quota [-P NAME] [--json]` retains its proxy-only behavior.
Web Quick settings and the reader's runner tooltip list every visible Claude and
codex account, with the current context's account first and highlighted. Each
compact line has the agent, short account label, 5h bar and 7d percentage; missing
or expired windows stay unknown. Labels use the email local part, adding domain
and organisation prefix only to disambiguate, with the full identifier in a
tooltip. Hover, focus or tap the runner label for cached quota plus an updating
spinner during on-demand refresh; Escape or outside tap dismisses it. Quota
remains account-scoped, not model-scoped; Accounts keeps its detailed rows.
Choose a gateway profile with `claude-jb -P NAME` (or `--profile NAME`), then
`JAILBEE_LITELLM_PROFILE`, then `litellm.default_profile` (`codex`), which a
repo's host-local override may change for its own containers. The host also
supports `jailbee litellm ls` (profiles and routes as `claude-jb` uses them,
globally and per repo override; read-only; allowed over remote SSH in the default commands mode, but refused when
`remote.ssh.excluded_repos` is set),
`jailbee litellm status`, `logs [ACCOUNT] [-f]`,
`logout [ACCOUNT] [--provider chatgpt|xai]` and `down [--purge]`. After `down`, run `jailbee apply` to
remove stale proxy settings from running dev containers. Several ChatGPT
accounts (`litellm.accounts`; a subscription route names its account via `routes.<r>.account`, default the first) and
API-key providers (keys in the host's `~/.config/jailbee/litellm/secrets.env`)
are supported. A repo can override routes, profiles, `default_profile` and
`autostart` in its host-local `~/.config/jailbee/repos/<prefix>.yaml` under
`litellm:` (never in the committed repo config); edit it on the host with
`jailbee config edit --local`, then run `jailbee apply` (`jailbee new` alone
does not update the proxy; route and profile edits reload into the running proxy,
and `apply --no-restart` defers only restarts (`extra` outside its `model_list`, settings, an
unconfirmed reload); an edit that only changes egress, such as a route's `egress`
list on an existing route or `litellm.egress`, needs `jailbee litellm up` because `apply` does not
notice it). `claude-jb` gives Claude Code per-tier names such as
`jb.codex.capable` (`jb.<profile>.<most-capable|capable|standard|cheap>`), not
route names. After `apply`, a route rename or remap therefore reaches open
sessions without breaking them; renaming a profile or unmapping a tier does
break them. By default, `claude-jb` appends a generated tier-to-backend model
map before the profile's `instructions` in Claude Code's system prompt. Set a
route's `description` to describe its strengths and intended use in the map;
set `model_map: false` on a profile to disable the map, without disabling its
instructions. If the map and instructions exceed 64 KiB, JailBee warns and
first drops descriptions; if still too large, it omits the map and preserves
instructions. These settings are written on the host and reach new sessions
after `jailbee apply`. They are guidance, not enforcement: the container's copy
is editable (sudo) until `jailbee apply` rewrites it.

With `litellm.autostart`, the Claude autostart window runs
`claude-jb`. Inside the container there is no key and no login: `claude-jb` only
reads `/etc/jailbee/litellm.json` and the proxy key for the account that serves the profile.
Full setup and limits:
[LiteLLM](../../litellm.md); exact CLI flags:
[commands](references/commands.md#litellm-proxy).

## Web dashboard actions

Host-global `remote.web.commands` defaults to `mode: full`, as for SSH (with
`auth.enabled: false`, unset commands and orchestration default off instead);
`mode: disabled` makes the web dashboard read-only. Its card and repository menus and quick-settings Actions section are
server-built from that policy. The ⋮ menu button shows running actions (ring)
and unread state (dot), and holds every notification (there is no separate
panel): grouped under Needs you, Running and Recent, with an Archive at the end.
A row's click answers a question, opens a waiting session or notice, or shows a
command/job log; Stop and × sit on the row, other actions in an icon or ⋮ menu.
× puts a question or waiting agent aside (still answerable) and acknowledges a
failure into the archive; running work has only Stop;
command questions use a dialog, with Cancel to abort and Later to leave
pending on this tab. Any permitted dashboard can answer, first answer wins.
Critical actions open expanded output; closing the browser leaves work running.
Shift/Ctrl-click or long-press selects cards for permitted bulk actions.
Accounts is read-only; egress additions, mounts and orchestration keep their
separate unlocks. The web Mounts editor follows live attachments and expiry;
its per-row spinner clears on live confirmation or reports the action error.
Attach-style shell/tmux/GUI actions and host editors stay
terminal-only. For policy setup, queue behaviour and e-ink details see
[web dashboard commands](references/commands.md#web-dashboard).

To tune the context warnings shared by both dashboards and the broker, set
`context_levels` in the host's `~/.config/jailbee/global.yaml`. See the
[config schema](../jailbee-repo-setup/references/config-schema.md#context_levels-host-global-only).

## The repo's default agent — `jailbee agent`

`jailbee agent use [PROFILE[/MODEL]] [--clear]` sets `agents.default_runner` in the
repo's host-local layer: `claude/opus` is plain Claude, any other profile runs
`claude-jb` on that LiteLLM profile (`grok/sonnet`; model optional). It applies to
every container's autostart unless a container carries its own runner label, and
resyncs the `claude-jb` default profile in running containers (running sessions are
untouched). The profile and tier are validated against the LiteLLM config; an omitted
argument is asked for on a terminal (exit 2 otherwise). `jailbee agent show` prints the
effective choice and its source (`label`, `local`, `repo`, `global`, `legacy`). The terminal dashboard's repo menu `Agent…` (key `g`) runs the same picker; the repo row shows `profile/model` (`(profile)` in parentheses while only the legacy launch applies and no runner is set).
`jailbee agent use ... --container NAME` sets one container's own runner label instead (`--clear`, or the picker's "repo default" row, removes it); it applies to the next session only. `jailbee agent open [NAME]` starts the effective agent in a new tmux window of a running container; `--agent claude|claude-jb` starts that runner instead (keeping the effective profile and tier when it is the same runner; `claude-jb` needs LiteLLM enabled), and `--resume SESSION_ID` reopens an earlier session with the agent's resume arguments (combine with `--agent` to resume with that runner). The dashboard's container menu groups `Agent for this container…` and `Open a new agent window now` (`Y`) under `Agent →` (`i`); the context card shows `agent X (this container)` or `(repo default, <source>)`.
A `claude-jb` default is ignored (warning) while `litellm.enabled` is off. The 1.x
`orchestration.default_runner` no longer loads; use `agents.default_runner`. Allowed in a restricted remote SSH session.

`jailbee agent restart [NAME] [SESSION_ID]` closes a live Claude session and starts a
fresh conversation with its recorded runner profile and recoverable model, without
changing container defaults. Use `--choose` or supply `--agent`, `--profile`,
`--model`, or `--resume`/`--fresh` to select a different runner and conversation;
missing choices are prompted. Resume keeps the session ID; fresh creates a new one. Explicit launch model IDs stay verbatim when unchanged. Built-in aliases stay
verbatim (including `[1m]`) when the first and latest observed response models match
the alias's family; a model switch keeps the launch context suffix. A same-family
switch before the first recorded response cannot be distinguished from the alias's
initial resolution. If the bounded transcript prefix cannot establish
the first model, restart pins the latest observed model instead. Plain Claude with
no recorded model restarts with its default. It confirms by default, including
through the dashboard prompt channel. Local scripts can supply all runner and
conversation choices and `--yes`. Missing session and container values use
destructive pickers even for one candidate;
the session picker lists only live Claude sessions. The `X` action is under Agent and
in the web session menu; closed sessions do not offer it. The web opens the exact new
session reported by the successful command only if the user has not left the source
view; the result remains in the action queue either way. Restart replaces the
process in the same tmux pane, preserving an attached terminal's view. The web
keeps the accepted restart across a brief disconnect (up to one minute), and a
repeat click reopens its pending question or progress dialog. Cancel releases the
browser wait silently; unavailable actions toast their reason. If the original launch cannot
be recovered safely (including a missing `claude-jb` profile), restart refuses without
closing it. Resume is unchanged.

`jailbee agent close [NAME] [SESSION_ID]` closes a live agent session by killing its tmux window: the agent
ends, its transcript stays readable. Missing values are always picked from a list (even one candidate), and a
session picked that way is confirmed first. The terminal dashboard's container menu has `Close an agent session…`
(`K`); the web session menu has `Close session…`.

`jailbee agent say [NAME] [TEXT] [--session ID]` sends a user turn to a live
Claude session; use `-` as TEXT to read stdin. If Claude waits at a terminal
dialog, sending is refused with `waiting_at_dialog` and the message `The agent is
waiting at a dialog in the terminal; answer it there first.` No paste or Enter is
sent; the command exits nonzero. A busy Claude queues the message as the next turn. A paste joins real text already
typed in the terminal; Claude replaces its ghost suggestion. The web transcript
reader displays pasted Claude user images as lazy thumbnails. Open one in the
file drawer to inspect it full size, open it in a new tab, or close it to return
to the same place. PNG, JPEG, GIF and WebP transcript images are supported. Sent
uploads also open in the drawer when their delivery record and original file are
still available. A filename by itself is not a trusted file reference. The file
reader also opens container files from transcript links or the container menu's
**Files** item; see the
[web dashboard reference](references/commands.md#web-dashboard). Markdown links
`[commit](commit:a1b2c3d)` and `[changes](commit:a1b2c3d..e4f5a6b)` open a
read-only commit or range view in that container's repository, with metadata,
changed-file counts and unified diffs. Binary changes have no diff; large diffs
expand on demand. File paths open the current checkout's file reader. Use
**jailbee-artifact** to link a local interactive HTML preview from a transcript.
Fenced `mermaid` blocks render as diagrams in web Markdown (files, transcripts and Outbox
previews), using a lazy bundled renderer and the current theme; invalid diagrams
keep their source. The terminal dashboard keeps Mermaid code blocks unchanged.
The reader uses the same send when
`remote.web.agent_chat` is enabled. Unset, it follows `commands.mode` (on for
the default web and SSH policies); explicit true or false overrides this.
`remote.ssh.agent_chat` separately gates the command over SSH. Controls except newline/tab are stripped; leading
`/` and `!` invoke Claude command and shell modes as at the terminal. The web
reader also offers numbered questions in a non-modal answer sheet, with
recommendations and shared drafts per source message (also retained in browser storage). It shows either the
sheet or the message field: **Write message** switches to text and the **Back to
questions (N)** question icon with its count badge switches back. After a successful free-message send, a new question set can reopen the sheet at the earliest unanswered question, including an older skipped one; an update to the current set alone does not. A new draft or outside focus defers the return. Note/discard controls
group on the left, navigation on the right; last Next becomes Send and requires
two activations to send completed answers. There is no separate summary.
New questions merge with edited drafts into one sequence in transcript order; a
pending follow-up appears directly after its pending parent in the same or nearest
earlier message, never a later message. The title marks older
sources with readable message labels, never raw message ids. A merge preserves the
section's open state, current question and input focus. Message-side Send includes only handled
questions (a choice, an edited answer/note or explicit confirmation), unless removed
through the answer chip. The chip counts included answers and questions left open;
incoming questions never remove handled answers from the message. Untouched
recommendations remain opt-in on the message side, but answer-side Send accepts
them. Message-side partial sends need no warning; answer-side Send warns for empty
questions and sends only questions with values if confirmed. Only sent unchanged
questions close, with the remaining drafts and handled state shared across devices.
A source ends when its last open question is sent; confirmed Discard dismisses the
whole sequence. Reload restores the merged drafts. Questionless follow-ups and
user messages never displace unanswered questions; newer sets keep older ones,
marked earlier.
The composer starts at one row, grows to six rows and then scrolls inside; deleting
text shrinks it. Enter sends and Shift+Enter adds a line, without an insert-newline
button. The phone keyboard Enter key is labelled Send. Sending appears on the Send control; a failure turns it into a retry button whose
reason appears on hover/focus or touch long-press. Editing or successful sending
clears the error. The footer spans the viewport, aligns its content with the
transcript column and respects the safe area. In answer-section free text,
Enter advances through questions; the last-question **Send** control requires
two activations to submit completed answers. The note/discard controls are grouped on the left, navigation on
the right. IME composition does not send. Opting out hides send controls. The composer starts
collapsed on mobile and expanded on desktop; explicit visibility choices are
remembered on the device. Hiding preserves its draft and leaves only a floating
edit icon with a pending-question badge. Programmatic text focus is limited to
fine-pointer devices; touch users choose when to open the keyboard. Interface scale
is a browser-only preference; no YAML setting is
needed. Quick settings exposes a dark/light toggle (hidden under e-ink) and scale controls. A per-device
Text width sets the transcript, composer, answer panel and file Markdown width (50–120 characters or Full width); source code stays full-width. The reader's Horizontal position setting moves the transcript, composer and answer panel together without changing their width. It is disabled at Full width.
The container card is on by default, including at Full width. It starts expanded on larger screens and minimized on phones. **Minimize card** on the card leaves the container name, the agents' state and the menu; clicking the name restores it, and the container action menu offers both too. Its surface chooses among the container's sessions. Move the card by dragging any part; **Reset card position** returns it to the upper right. Idle opacity defaults to 85%; settings can change it or turn the card off entirely; the title bar then provides the container menu. E-ink mode enables the monochrome theme and e-ink profile together, disables card dimming and restores the previous theme when turned off.
The sheet and message field share the card but are mutually exclusive modes.
Hiding the card or switching modes preserves answers and the message draft.
Both composer modes have one collapse-content **Hide composer** control. The first
time a question set becomes visible per page view, including on session open, it
shows and highlights the current question and pauses follow. A collapsed composer
waits until answers open; later edits/merges to the same set do not scroll again.
Streaming preserves the current step, answers and selected transcript highlight
without remounting. While answers are open, a transcript option in the open set
has a pointer cursor: clicking selects it and opens its question in the sheet.
Options outside the set do nothing, and closed answers have no pointer cursor.
The question title also shows its source when activated, as do explicit opening
and step changes. Short blocks end above the composer, tall blocks start below
the title bar; e-ink turns to the question's page. Recommendation-only questions
offer **Yes (recommended)** / **Other**; Other opens the note and uses it as the answer.
Optional notes otherwise stay behind an icon, active when they contain text.
Only the question area scrolls; header and footer stay visible. Footer icons
provide trash discard, note, previous and next with shortcut tooltips.
**Discard answers** requires inline confirmation with **Keep answers** or
**Confirm discard answers**. There are no step dots or separate fold control;
answer status shares the composer row.

Reader keyboard shortcuts: `j` opens Jump, `/` focuses the message field, `.`
opens answers, and `?` opens the shortcut reference (also in quick settings).
In answers, option letters or arrow keys select, `y` accepts a yes recommendation,
Enter advances; on the last step, Enter or Send arms confirmation and a second activation sends. Escape, an answer change or five seconds disarms it. Shift+Enter goes back.
Opening answers focuses the selected or first option without interrupting message
typing. Tab or Shift+Tab switches between a focused choice and the message field;
when a note is open, forward Tab from a choice reaches it instead. Note and
free-answer fields retain normal Tab navigation. In a free-text answer, Shift+Enter inserts a newline: press Esc, then
Shift+Enter to go back. Escape from a note focuses its question's answer control;
from a free answer it leaves the field, and elsewhere it hides the composer. During
discard confirmation, Escape means **Keep answers**. Escape from **Message agent**
focuses **Hide composer**. Hiding the card focuses the floating button; successful
answer sends focus the message field, which stays read-only and focusable while
waiting for transcript confirmation. Page shortcuts work with focus on options;
`/` also works on layouts requiring Shift. `/` and `.` do not consume keys without
an enabled target. In e-ink, `n`/`m` and PageUp/PageDown turn pages even with an
option focused; use arrows for options labelled `n` or `m`. Page shortcuts do not
run while typing, during composition, or over a dialog.

The reader opens at the bottom (last page on e-ink), or at the current question
when an answer set is visible. An explicit message anchor takes precedence;
usual follow behaviour applies afterwards. Its title-bar
down arrow is quiet while following, highlighted off the end and badged for
unseen/pending messages; tapping reveals pending entries and resumes follow at
the end. No jump control floats over transcript text. The live session's agent
state appears as an icon beside the title, with words in its tooltip and
accessible name (static on e-ink/reduced motion); past sessions have no live state.
Breadcrumb segments shrink evenly, keeping the current title bold. E-ink uses
margin taps and page keys without side/bar buttons. At 600 px and wider the
page counter, like `j`, opens the quick menu directly at its **Jump to** submenu.
The **Recent sessions** submenu lists every live session except the current one,
with a state dot, title and container name. Recently opened sessions come first;
never-opened sessions follow by activity. Opening history is browser-local, and
blocked storage still permits the activity-based list. Session rows navigate directly.
Its other daily rows are **Jump to**, **Keyboard shortcuts** and **Settings**;
container-list filters stay. Normal menus scroll; e-ink menus/submenus page.
Back or Escape returns from a submenu; Escape in the main view closes it.
Font sizes, theme, follow, thinking, agent context, device name and log out live
only in Settings. Verified user-facing progress appears as assistant prose even
when thinking is hidden; ordinary thinking still follows that setting. The title
bar is always visible; its former visibility
preference has been removed. No separate floating jump control is added.
For disabled reasons, delivery status and auditing,
see [web messaging](references/commands.md#web-dashboard).
The filtered web front page hides empty repository groups and offers one quiet-count
footer with **Show all**; a repository page is the front page scoped to one
repository (same layouts, details pane and settings) and keeps an empty repository.
On the front page, **Show cards** / **Show list** next to the filter switches
layouts and remembers the choice on this device. The default is list from 900 px
and cards on narrower screens or e-ink. Both layouts keep the same filter,
selection and folded repositories. In the list, a plain row click moves the cursor and opens details (pane or drawer); arrow keys update details only while they are open.
The details pane docks beside the table from 600 px after interface scaling,
when both surfaces fit. Otherwise **Expand details** opens a drawer. Pane visibility and width are remembered per
device. Double-click a row to open the container.
For container cards (hover, focus or long-press a part to inspect it; click or tap opens it), agent sessions from the card's surface and pill, the container view from its name, lifecycle actions from its phase icon, the whole menu by right-click or its menu button, shared details panel
settings (cards themselves are not configurable), and Claude
context meters, agent timelines and token totals/rate plots, read the
[web dashboard reference](references/commands.md#web-dashboard). Cards show
context, with fresh tokens in the meter's explanation; the timeline is in the details panel only. Family cards
use equal-size tiles under an orchestrator header, without terminal tree glyphs.
The reader's context strip shows agent activity, cooling or cold cache idle minutes,
weekly quota and five-hour quota when tighter or at least 70%. The quota figures
open the account breakdown; the runner label shows agent, profile and model.
For a live Claude or `claude-jb` session, use standalone `/model` or `/model <identifier>`, or the separate context-label model picker. Leave terminal input empty: drafts are not detected. Known dialogs may defer delivery; native confirmation may require the terminal. The dashboard never auto-sends a draft, and an outcome may be unverified. See [model changes](references/commands.md#web-dashboard).
Session names prefer a custom title, an AI title, the first typed prompt or the
agent/profile label. **Loading…** means the reader is fetching the transcript. Start another session
from the session breadcrumb when allowed; its choices are ready on first open.
Standalone command questions can maximize on desktop and open full-screen on phones.
The reader's bottom panel always reserves its context strip: unknown usage shows
an empty muted track and a dash, never zero percent, without moving the runner label.
Its quick menu shows display settings, compact quota without a heading, then all
notifications (Needs you, Running, Recent and the Archive), whose list scrolls
under the pinned shortcuts, quota and heading.
Unavailable actions explain their reason in a tooltip or a touch toast; **Hide
unavailable menu items** in Settings hides them and empty groups per browser
(default off). The logo menu starts with **Dashboard**, then Settings (including
Accounts and the unavailable terminal-only Global config), Actions and Help; on
the front page it also lists all Repositories in the menu order (Settings → Menu
order: Recently used by default, recorded per host user across devices; Agent
activity; Name). The repository
breadcrumb lists Open repository view, an **Actions** submenu with the repository
actions, then all repositories (current marked). The title bar's container
button opens the shared actions with a compact summary. The container breadcrumb
shows its current container's row, any Orchestrator or Child containers section, then Other
containers without repeats. Select a row for its action submenu; its pinned
card opens the container view from its name and the agent session (or a chooser) from its body; its actionable parts
act directly. The first action is focused on entry; Up reaches the card's main link,
and Enter opens it. Menus open on click; hover only highlights. Up/Down move between rows,
Right enters a submenu, Left or Escape goes back, and Escape at the root or an
outside click closes the menu. Focus returns to the opening row when going back. On phones the repo and session
triggers are icon-only; the container keeps its short name. Repository rows open
an in-place submenu with Open repository view,
container rows and New container…; Back returns to the list. There is
no recent cap or More row. Notifications remains in the three-dot menu. Side panels reach the
window bottom except above an open reader composer or answer panel. The container
page's Children section also uses container cards with their own action menus.
Both dashboards call the container merge action **Merge this container into…**.

## Port forwarding — `jailbee port`

A forward is an Incus proxy device wired directly into (or out of) the
container's network namespace — it bypasses the network ACL by construction,
so it works identically in **both** `strict` and `loose`, and doesn't need
`net loose` to set up or to use. `jailbee net status` prints an active
forward's own section ("Port forwards: N on M container(s) — the network ACL
does not see these"), separate from the allowlist/TTL info above.

The single rule that makes every invocation unambiguous: **the positional
argument is always the container-side port**, in both verbs, and
`--host-port` always names the host side. There is no `HOST:CONTAINER` colon
syntax anywhere.

The verb names the side a service becomes **available** on — not which end
opens the TCP connection. Those are opposite ends of the same forward, in
both directions:

- `jailbee port to-container [PORT] [NAME] [--host-port N] [--proto tcp|udp]`
  — a **host** service becomes reachable **inside** the container. The
  container listens on PORT; Incus's proxy connects out to
  `--host-port`/host on the host. This is the adb case: the host runs the
  adb server on `127.0.0.1:5037`, `jailbee port to-container 5037 <name>`
  makes plain `adb devices` work inside the container, and the *container*
  is the one that opens the outward connection even though the command name
  says "to-container".
- `jailbee port to-host [PORT] [NAME] [--host-port N|auto] [--proto tcp|udp]`
  — the mirror: a **container** service becomes reachable **on the host**.
  The host listens (on PORT, unless `--host-port` says otherwise);
  `--host-port auto` asks Incus/the OS for a free host port and prints the
  one it picked. The *host* opens the connection inward, even though the
  command name says "to-host".
- `jailbee port ls [NAME]` — list forwards; with no NAME, every container of
  the repo. It lists **every** proxy device on the container, including one
  added by hand with plain `incus config device add` — that one shows up
  with source `other` rather than `config`/`ad-hoc`.
- `jailbee port rm [HANDLE] [NAME]` — HANDLE is a device name, a `host_ports`
  config entry's `name`, or a container-side port number (rejected as
  ambiguous if more than one forward uses that port).

Config-declared forwards (the `host_ports:` block in `.jailbee/config.yaml`
— see the jailbee-repo-setup skill) are always the to-container direction
and apply to every container of the repo. `jailbee port to-host` has no
config equivalent by design — it's per-container and ad hoc, because a host
listener is a machine-wide resource that containers of the same repo would
otherwise fight over.

## Remote SSH access

The optional SSH service exposes JailBee rather than a host shell. It needs the
`jailbee[ssh]` extra, an authorized public key, and explicit enablement:

```bash
jb remote ssh key add
jb remote ssh enable
jb remote ssh status
```

`key add` with no argument prompts and reads one pasted public-key line; a
file path (`jb remote ssh key add ~/.ssh/id_ed25519.pub`) and piped stdin
(`cat ~/.ssh/id_ed25519.pub | jb remote ssh key add -`) also work.

Administration is `jb remote ssh enable|disable|restart|status|serve`; key
management is `jb remote ssh key add|ls|rm`. `rm` takes the full SHA256
fingerprint printed by `add` or `ls`. Key edits apply to new connections
without a restart. `disable` preserves keys and config; `restart` is needed
after changing `listen` or `port`; `serve` is the foreground diagnostic path.
`serve` also takes one-off `--listen`/`--port`/`--dashboard`(`/--no-dashboard`)
/`--console`(`/--no-console`)/`--exec`(`/--no-exec`)/`--commands`/`--allow`
/`--restrict-host`(`/--no-restrict-host`)/`--files`(`/--no-files`) overrides of
`remote.ssh`, for trying a policy without editing `global.yaml` (never written
there, and the systemd unit never passes them); the persistent setting for
`sftp`/`scp` into a container's repo dir is `remote.ssh.files` in
`global.yaml` (unset, it is on under `commands.mode: full` and off otherwise;
an explicit value wins), and changing it needs `jb remote ssh restart`; `--allow`,
given at least once, replaces the configured `commands.allow` list rather
than appending to it, e.g. `jb remote ssh serve --port 18022 --console
--commands allowlist --allow ls --allow new`.

Client forms at the default loopback endpoint:

```text
ssh -t -p 8022 jailbee@localhost dashboard
ssh -t -p 8022 jailbee@localhost console [--repo PREFIX]
ssh -p 8022 jailbee@localhost help
ssh -p 8022 jailbee@localhost repos
ssh -p 8022 jailbee@localhost COMMAND [ARGS...] [--repo PREFIX]
ssh -p 8022 jailbee@localhost -- --repo PREFIX COMMAND [ARGS...]
```

The `--` is for the client: OpenSSH keeps parsing its own options after the
destination while the next word starts with `-`, so a bare `--repo` fails with
`unknown option -- -`.

The exact `ssh … shell` and `ssh … shell --repo PREFIX` forms (the console's
former name) are refused with a message naming `console`; `ssh -t … shell NAME
--repo PREFIX` runs `jb shell NAME` in a container.

A commandless login prints the enabled forms and exits by default; set
`remote.ssh.default_entrypoint: dashboard` (or `console`, if enabled) in the
host's `global.yaml` to open that entry point instead. `ssh jailbee@host help`
always lists enabled forms and allowed command paths. Dashboard and the
restricted JailBee console need `-t`.

One-shot SSH execution accepts every JailBee command the remote console does,
under the same policy and host restrictions. The global `--repo PREFIX`
follows the placement rules above; the old `-- --repo PREFIX COMMAND` form
still works. A prefix is exact and registered, never a path; its root becomes
cwd. Without it, one visible repo is used automatically; with several,
`ssh -t` shows a picker and a non-PTY call exits 2 naming the candidates.
Command help needs no repo or picker. `repos` lists visible prefixes and roots
(requires `exec: true`); excluded repos are unavailable to listings, pickers
and selectors. A console line's global selector affects only that command,
not the selected repo: use `use` to switch persistently.

Started without `--repo`,
the console shows an arrow-key menu of registered repos (skipped when exactly
one is registered); Esc/Ctrl-C/Ctrl-D cancel it. The console's local commands
are `repos`, `use [PREFIX]` (bare `use` reopens the menu), `dashboard` (shown
only when enabled), `help`, and `exit`, rendered by `help` as a Rich panel
styled like `jb --help`. In `full` mode `help` then runs the real `python -m
jailbee --help`; in `allowlist` mode it renders a second panel listing each
allowed command with its own short help instead; in `disabled` mode it prints
a one-line note. Every other line is a JailBee argv checked against
`remote.ssh.commands`, tab-completed word by word. A hidden alias (`merge`,
`pull`, `push`, ...) is checked against the public command it aliases, so
allowing `git merge` also allows `merge`. A public group's own help (`git`,
`git --help`) is allowed on its own whenever some command under it is
allowed, and so is the bare top-level `--help`. A name matching no command at
all is rejected before a JailBee child starts. It
has no shell operators, expansion or executable lookup. In every mode, `full`
included, a remote command may not set a path-typed option or argument
(`--config`, `net refresh --repo`, ...) nor `new --mount`: the policy picks
commands, never host paths. The remote dashboard has no config editor, diff
pager or GUI app launches. The git bridge moves refs only: `git checkout`,
host `branch`, and `git pull`/`fetch` into the host's checked-out branch are
refused (use `--into`/`--as`), a mount-mode container cannot be entered
(`shell`/`tmux`/`exec`), and a branch-autostart privilege widening is
refused even with `--yes`. Host-management commands (`config edit`/`init`,
`remote ...`, `setup`, `init`, `apply`, `base build`/`prune`, `net loose`,
`net egress add` (both permitted when `remote.ssh.network` is on),
`port to-container`, `mount`, writing `account` commands, the GUI
launchers) are refused in every mode, `full` included. Publishing
(`pr`, `review apply`, `issue apply`) stays allowed but never with `--yes`,
and `pr push --web`/`pr open` are refused.
`remote.ssh.restrict_host: false` (or `serve --no-restrict-host`) lifts all
of these at once.
Over a restricted SSH session, `jb net loose`, `jb new --net loose` and `jb net egress add` (container scope) need `remote.ssh.network: true`; `net strict`, `new --net strict` (or no `--net`) and `net egress rm` always work; `--repo` egress changes are host-only.

The service runs as the same host UID as local JailBee, and every authorized
key has identical access to the configured surface across all registered
repos. By default, dashboard, console and one-shot execution are enabled on
`127.0.0.1:8022`; the shared command policy defaults to `full`, while host
restrictions remain on. Prefer exact-leaf allowlists for narrower command
access. `commands.mode: full` is high trust: in restricted sessions it admits
classified public commands and newly added or unclassified commands fail
closed. With `remote.ssh.restrict_host: false` and no inherited restricted
session marker, it admits public leaves including future ones except reserved
routes and hidden internal commands. See the full command behavior and security boundary in
[`references/commands.md`](references/commands.md#remote-ssh).

With `remote.ssh.rdp: true` (off by default) and `jailbee display up` run on the host, `jailbee
chrome`, `firefox`, `browser`, `ide` and `apps run` over an SSH session draw on one shared RDP
display (weston, one screen for every container) instead of being refused.
They print how to connect: tunnel `ssh -N -L 3389:127.0.0.1:13389 -p <port>
jailbee@<host>`, then an RDP client to `localhost:3389` (any login is
accepted). The tunnel can be opened before or after a launch; the launch waits
up to 120 s for a client. For an
arbitrary command use `jailbee exec <name> -d --gui -- <cmd>`; a plain `exec
-d` never touches the display. `display up|down` are host-only (not
available inside a container); `display status` works over SSH.

On the host, the Wayland display is attached to a container on its first GUI
launch (`gui.wayland: on-demand`, the default). A GUI app started from `jailbee
shell` needs `jailbee display attach <name>` first; one started at boot (an
autostart step) needs `gui.wayland: always`. `display attach` also replaces a socket left dead by a
host re-login; it is host-only.

GPG keys on a Linux or macOS client can also be forwarded: enable
`remote.ssh.gpg: true` in the host's `global.yaml`, keep repo `gpg.enabled`
on, and restart existing containers once. In the client's SSH Host block add
`RemoteForward /jailbee/gpg-agent <output of gpgconf --list-dirs agent-extra-socket>`.
Import client public keys into the host keyring. Every participating container
uses the newest live client forward, falling back to the previous one or host
on disconnect; SSH authentication stays on the host. Private keys stay on the
client, but any participating container can request operations. Prefer a card
with touch enabled; software keys or cards without touch may decrypt silently
while the agent cache is warm. Setup and caveats: `docs/commands.md`, section
"GPG keys over remote SSH".

On a Linux laptop with a Wayland session and waypipe installed, `waypipe ssh`
gives native windows instead (on by default via `remote.ssh.waypipe`; each container reaches only its own waypipe server). A Mac does the
same with the Cocoa-Way compositor (`COCOA_WAY_PRESENTATION=rootless
cocoa-way`) and Homebrew's `waypipe-darwin`, with `XDG_RUNTIME_DIR` and
`WAYLAND_DISPLAY` pointed at the socket under `$TMPDIR/cocoa-way/` (the
`cwaypipe` function in the docs' macOS guide does this): `waypipe ssh -t -p
<port> jailbee@<host> dashboard` and launch from the menu, or `waypipe ssh -p
<port> jailbee@<host> chrome <container> --repo <prefix>` (waits until the app
exits). Window titles carry a `[<container>] ` prefix; the client's `--compress`
is honoured; `--oneshot`, `--xwls` and `--remote-bin` are unsupported. Windows
close with the session. The first session after an upgrade re-provisions
`jailbee-display`, which takes about a minute. The direct form is for the GUI
launchers only (`exec --gui` detaches and its window closes with the session);
an attached `chrome` returns at once if Chrome already runs in that container;
add `-o ControlMaster=no` if your ssh config shares connections. See
`docs/remote-gui.md`.

## Orchestration grants — `jailbee orchestrate`

A grant is the right of one container to start and manage child containers.
It is stored on the container; nothing is granted by default. The host
broker acts on it: the container's agent writes manifests to spawn, message,
import, stop and destroy children, within the grant and the repo's caps.

- `jailbee orchestrate grant [NAME]` — store a grant. Without flags it is the
  `orchestration.default_profile` grant when one is set, else the built-in
  default: 4 running children; operations `destroy`, `import`, `message`,
  `restart`, `spawn`, `stop`; nothing grantable (no mounts, no loose, no
  egress). Flags: `--profile P`, `--children N`, `--allow OP`/`--deny OP`
  (`spawn`, `message`, `import`, `restart`, `stop`, `destroy`),
  `--mount M`/`--clear-mounts`, `--loose`/`--no-loose`,
  `--egress HOST`/`--clear-egress`, `--runner-agent` (`claude` or `claude-jb`),
  `--runner-profile`, `--runner-model`, and `--clear-runner`. The runner is a
  preference, not a right; profile and model require the runner agent. Applying
  `--profile` clears the container runner unless another is specified. Fields not given come from `--profile`
  if named, else the container's current grant, else `default_profile`,
  else the built-in defaults.
- `spawn` and `message` are always part of a grant: `--deny spawn|message` is
  refused. To take everything away use `jailbee orchestrate revoke [NAME]`.
- Refused: mount-mode containers, children (a container that was spawned by
  another never orchestrates), repos not registered on this host (run
  `jailbee apply`), and repos with `orchestration.allowed: false`. A grant
  above the repo's caps (`max_running_children`, `mounts`, `egress`,
  `loose`) is refused and each excess is named.
- `jailbee orchestrate show [NAME]` — the grant, what the repo's caps leave of
  it, and the running children. `jailbee orchestrate ls [--json]` — every
  grant in the repo. `jailbee orchestrate messages [NAME] [--all] [--json]` —
  the broker's stored messages (read-only; unread, or all with `--all`).
- `jailbee new` applies `orchestration.default_profile` to the new container
  when one is configured (not for mount-mode containers or children, nor when the repo's caps would refuse the grant).
- Profiles (`orchestration.profiles`, `default_profile`) live only in
  `~/.config/jailbee/global.yaml` or the host-local config file. A repo's
  `.jailbee/config.yaml` may only narrow: `allowed`, `max_running_children`,
  `mounts`, `egress`, `loose`. Details: [config](../../config.md#orchestration).
- Over remote SSH `revoke`, `show` and `ls` always work. `grant` is refused
  unless the host sets `remote.ssh.orchestration` to `ssh` (children may get
  what the session could do itself) or `orchestrator` (what the orchestrator
  permanently holds); the default is `ssh`.
- After a high-context alert from `broker`, a child sends `jailbee inbox send
  message --kind checkpoint --request ck-... --wait --text 'Resume from ...'`,
  with the request id from the alert, or declines (`--kind decline`)
  or defers it (`--kind defer`) with a reason. Text is required;
  it is not `done`, and the orchestrator finds it in its inbox: already read if the broker
  takes the action, unread otherwise. Configure child
  alerts, their waits and the number of attempts with the repo's `orchestration.checkpoint` block.
  `inbox send spawn` and `restart` accept `--checkpoint fresh|compact|none|off`
  as a per-child override; restart without it keeps the existing override.
  Alerts name the effective action after grant and capability limits. Unsupported
  compact falls back to fresh and retries while busy only within the 60-second
  start limit. A missed reply, newer work or an action that cannot start uses one of
  `max_attempts` (default 3); while some are left and context stays high, one message gives
  the reason and a new request with its own id and deadline. An unusable checkpoint is `refused`
  with `checkpoint not used: <reason>`, even without `--wait`. The orchestrator gets one unread
  `checkpoint` message from `broker` when a series or an action failed for good, not for single attempts; the user gets a
  dashboard notification for the orchestrator's own failed checkpoint and for a child's action
  that had begun and failed or is uncertain.
  `accepted` means accepted for the requested
  follow-up, not already applied. An orchestrator uses the same command without
  `--to` for its own checkpoint; its
  separate `self_action` defaults to `compact`. Unsupported self-session restart
  degrades to `none` with an explicit reason; ambiguous sessions stay untouched.
  Action changes cancel pending work, and oversized continuations
  fail explicitly.
- What an agent does with a grant is covered by two separate skills: an
  orchestrator agent uses `jailbee-orchestration`, a child agent uses
  `jailbee-orchestration-child`. Guide:
  [orchestration](../../orchestration.md).

## Golden Docker image seeding

For a repo that uses Docker and repeatedly pulls the same tagged images, check
whether its golden enables `golden.docker_seed`. The feature is opt-in by
config block; see the repo-setup skill for configuration, image filters and
host-local disable. A seeded golden contains the images' contents, which may
include private code or data. Confirm that this is acceptable before recommending
it. Shared goldens are skipped, and non-btrfs pools store full copies per
container.

On the host, `jailbee base seed` refreshes the current golden without rebuilding;
`jailbee base build` automatically seeds after building when configured, unless
`--no-docker-seed` is given. `--docker-from CONTAINER` uses a named running
container as a one-off source; otherwise JailBee makes a temporary source and
deletes it unless `--keep-seed` is used. Build success is independent of seed
success (warning only); explicit `base seed` exits 2 on preflight failure and 1
on seed failure. `jailbee upgrade` seeds only goldens built in that sweep, and
`--no-docker-seed` skips all automatic seeding. `jailbee base usage` shows the
latest outcome in `DOCKER`.

## Other day-to-day commands

- **Shell / run:** `jailbee shell [<name>]` (interactive, lands in the clone),
  `jailbee tmux [<name>]` (attach the autostart tmux session), `jailbee exec [<name>] -- <cmd>`
  (one-off, e.g. `jailbee exec feat-foo -- pnpm test`). `exec` takes the container name
  first, so the command must follow it (`jailbee exec NAME -- cmd`); with the name omitted
  and no terminal it exits 2 — always pass both. If `<name>` is omitted where a
  TTY exists, you get a picker.
- **After upgrading jailbee:** `jailbee upgrade [--force] [--dry-run] [--jobs N]` runs
  `base build` and `apply` in every registered repo and restarts nothing (`apply`
  names what needs a restart). By default a repo runs only what the release's
  upgrade notes owe it; `--force` runs both everywhere; `--dry-run` lists what
  would run; `--jobs N` builds up to N base images at once (output prefixed
  `[<alias>]`, default 1). Exit 1 if any repo failed.
- **Fork:** `jailbee fork <source> <name> [--branch <b>]` creates a container at `<source>`'s HEAD commit (same branch unless `--branch`); `<source>` must be running with no uncommitted changes. The fork remembers its source: BASE still shows the base branch, the dashboards name `<source>` in the container's details (`⑂ forked from <source>`), and `jailbee merge` offers `<source>` first. `--prompt FILE|-` starts the primary agent in the fork with an initial prompt (see `jailbee new`).
- **Rename:** `jailbee rename <name> <alias>` gives a container an alias at once, even while it runs; listings show it and every command accepts it (the real name never changes). `jailbee rename <name> --clear` removes it. When `<alias>` is omitted, the prompt starts with the current alias or the container's short name. Ctrl-R clears an existing alias immediately in that CLI prompt; the shortcut hint appears only when an alias exists. Empty text submitted with Enter is not a clear request in the CLI. The dashboard's **Rename…** uses the same default and stays a single menu action; the terminal dashboard's rename prompt also supports Ctrl-R and an empty Enter response to clear. **Clear name** is offered in the multi-selection menu, skipping containers without aliases; **Merge into…** leads that menu and Destroy stays last.
- **Lifecycle:** `jailbee start|stop|restart <name>`; `start`/`restart` re-run
  autostart; `restart` also accepts `--autostart-profile NAME` to store the boot
  profile, `--services NAMES` to explicitly select services, and
  `--reset-services` to clear that override so the profile's service selection
  applies. A profile flag alone preserves explicit services; `--services` and
  `--reset-services` are mutually exclusive. Built-in profiles are `none` (no
  configured repository stages or services unless explicit services override;
  the generated agents stage remains selected) and `all`; `--no-autostart` skips agents too.
  Both take `--background`/`-b` to detach that run and
  `--wait`/`--no-wait` to override a `detach: true` autostart stage for this
  run (see [Background operations](#background-operations) and
  [Autostart stages that keep running after the hand-off](#autostart-stages-that-keep-running-after-the-hand-off)).
  `stop` refuses while a detached autostart run is in flight (`--force`
  skips the check); `restart` refuses too, with no `--force` — cancel the
  run with `jailbee autostart cancel [<name>]` first. `jailbee destroy <name>
  --force`, or `jailbee destroy --all` (whole repo,
  one confirmation), `jailbee destroy --stopped` (only the stopped ones), or `jailbee destroy` with no args for an interactive checkbox (exit 2 listing
  the candidates without a terminal — name the container).
  Add `--background`/`-b` to detach. Before the confirmation, JailBee
  assesses what destroying would discard — a dirty working tree, a changed
  submodule, or commits that exist on neither the host nor a remote — and, if
  anything is at risk, shows a one-line summary per container above the one
  confirmation, which defaults to **No**. Nothing fires it for work already pulled
  to the host or pushed anywhere. Three outcomes: something at risk → the
  summary above the confirmation; a **running** container whose git
  status could not be read at all → treated the same way, with the reason
  "could not inspect the container" (unknown is never presented as safety);
  a container that was never probed to begin with — the normal state for a
  **stopped** one — just gets a note (mount mode is exempt:
  its working tree is the host's and survives the destroy). An unmeasurable
  commit count (`AHEAD ↑` = `?`) still warns when the container's HEAD is on
  neither the host nor a remote-tracking ref. `--force` skips the
  confirmation and the assessment itself, on the single-name, `--all` and
  interactive-picker paths alike. `jailbee git pull`'s post-merge
  cleanup destroy runs the identical guard (its `always` cleanup policy is
  its own `--force`-equivalent bypass).
- **GUI:** `jailbee ide <name>` (JetBrains; `--app webstorm` to override),
  `jailbee chrome <name> [URL]`, `jailbee firefox <name> [URL]`,
  `jailbee browser [<name>] [URL]` (whichever `browsers.default` names, or
  the single enabled browser). All require the matching `jetbrains`/
  `browsers.chrome`/`browsers.firefox` blocks enabled (usually in
  `~/.config/jailbee/global.yaml`; the pre-1.3.0 top-level `chrome:` block
  is gone). One JetBrains IDE runs at a
  time (shared profile); Chrome and Firefox are each per-container, from
  their own cache pool slot (`jailbee pool ls`/`prune chrome-profile` /
  `firefox-profile`). Firefox defaults to `source: image`
  (built into the golden image) — Ubuntu's own Firefox is a snap, not
  usefully mountable. A browser already open on another display (host,
  shared RDP, waypipe) is closed there and reopened here; `--move`/`--no-move`
  skip the question.
- **Other GUI apps:** anything registered under `apps:` (an AppImage, a
  vendor binary, a wrapper script) launches with `jailbee apps run [<name>]
  [<args>…] [--container <name>]`, or directly as `jailbee <name>` when the
  entry sets `top_level: true`. `jailbee apps ls [<name>]` lists every app
  the repo's config can launch — builtins plus `apps:` entries — and, given
  a container, probes each one for `present`/`missing`.
- **Background commands:** `jailbee exec <name> -d -- <cmd>` (alias
  `--detach`) runs any command detached — needed for a GUI app run by hand
  (`jailbee exec smoke -d -- some-gui-tool`), useful for anything
  long-running. It returns immediately; output goes to a log file inside
  the container. Over a remote SSH session with `remote.ssh.rdp` on add `--gui` for a GUI
  app so it draws on the shared RDP display.
- **Cache pools:** `jailbee pool ls [NAME]` / `jailbee pool prune [NAME]` — any
  cache configured with `pooled_caches`/`SharedCache.pool` (Gradle, Maven,
  Chrome and Firefox by default) gets one private slot per container instead
  of one cache shared by all of them, because those tools take a lock on the
  cache directory that a shared mount serialised across containers. Omit
  `NAME` for every pool.
  `ls`'s footer total is deduplicated (hardlinked files counted once); the
  per-slot sizes above it are not, and over-report when slots share files.
- **Snapshots:** `jailbee snapshot create <name> <tag>` / `restore [<name>] [<tag>]` /
  `ls` / `delete [<name>] [<tag>]` — cheap save/rollback of a container's state. A `restore`/`delete`
  tag left out is asked for on a terminal, even with only one snapshot; without one it exits 2 — pass it.
- **Optional mounts:** `jailbee mount [<kind>] [<name>] [--for <dur>|--no-revert]` /
  `jailbee unmount [<kind>] [<name>]` to attach/detach an `optional_mounts` entry
  (e.g. `aws`) on a live container. A mount normally detaches after its
  effective TTL. Explicit `--for`/`--no-revert` overrides the default.
  Otherwise, an active TTL default prompts on a terminal and applies directly
  without one; a disabled policy or per-mount `never` mounts without a deadline
  or prompt. Tell the user that `jailbee mount aws --for 1h` exposes credentials
  for one hour; `--no-revert` keeps them mounted until manually detached. Re-running `mount` on an attached
  kind only changes its TTL.
- **Lending a credential (API key, `~/.aws`, a token file).** When a task needs a
  secret, do not ask the user to paste it into the chat or to write it into the
  container or the repo. The pattern is an `optional_mounts` entry that keeps
  it on the host: the secret's **directory** (not the file — a file bind mount
  misses a host tool's atomic replace), `readonly: true`, a short
  `auto_unmount_after`. Propose the entry (in `~/.config/jailbee/global.yaml`
  for a personal credential, or the repo's config when a tool in the repo reads
  it from a fixed path), then ask the user to run, **on the host**,
  `jailbee mount <kind> <container>` — an agent inside the container cannot
  attach a mount. The MOUNT column in `jailbee ls` and the dashboards shows it
  attached and its time left (`● 12m`). While attached, anything in the
  container can read the secret; detaching removes the mount, not a copy made
  meanwhile, so do not copy it elsewhere. Guide:
  https://jailbee.gisgro.io/docs/security/#lending-a-container-a-credential
- **Housekeeping:** `jailbee disk-usage`, `jailbee prune` (stopped containers >30 days),
  `jailbee doctor` (host + repo diagnostics), `jailbee apply` (re-push config — profiles,
  ACL, /etc/hosts, dockerd proxy — after editing `.jailbee/config.yaml`; idempotent).
- **Advisory warnings:** `jailbee dismiss [KEYS…] [--all] [--clear]` marks a
  repeating advisory read so it stops appearing on `jailbee ls`/`new`/`shell`.
  Keys: `base-build` / `apply` (an owed action after an upgrade) and `update`
  (a newer JailBee release is on PyPI);
  `KEY@scope` picks one of several files raising the same notice. With no
  arguments it lists what applies and what has been dismissed. An owed action
  returns when a later release adds a **new** reason for it — upgrading alone
  does not; a dismissed `update` returns when a release newer than the
  dismissed one appears. The dashboard shows an owed action on the repo card too (`⚠` on the
  header, `[run …]` and `[dismiss]` links; repo menu `Run base build`,
  `Dismiss notice…`, `Upgrade all repos…`).
  `jailbee doctor` never respects a dismissal: it still reports both, marked
  with the version they were dismissed at, so nothing is hidden from it.
  Warnings that answer the command you just typed (what `jailbee config
  validate` reports, a deprecated
  alias) are deliberately not dismissible.
- **Update notice:** `jailbee ls`/`new`/`shell` print one stderr line on every
  run, and the dashboard shows a row with a clickable `[dismiss]`, while a
  newer JailBee is on PyPI and not dismissed (`jailbee dismiss update`),
  naming the upgrade command for the install at hand. The version is fetched
  by a detached background process at most once a day, never on the
  command's own path, and `update_check: false` in
  `~/.config/jailbee/global.yaml` (or `JAILBEE_NO_UPDATE_CHECK=1` for one
  command) turns it off. An editable install is never advised.
- **Background jobs:** `jailbee job ls [--all-repos]` (in-flight/failed jobs with
  phase, pid, age, error, log path), `jailbee job log [<name>] [--follow]` (print or
  follow the worker log until the job ends), `jailbee job clear [<name>] [--all]`
  (acknowledge a dead job; refuses one whose worker is still alive). See "Background operations"
  below.

## Shell completion

`jailbee setup` installs the completion scripts for both `jailbee` and `jb`
(once per machine; restart the shell after). Beyond commands/flags, TAB
dynamically completes:

- container names, on every command that takes one
- branch names, on `jailbee new` and `jailbee retarget`
- snapshot tags, on `jailbee snapshot restore`/`delete` (not `create` — that tag
  doesn't exist yet)
- fixed values, for `--format`/`--layer`/`--attach`/`--user`

Needs `.jailbee/config.yaml` in the cwd, like every other command; elsewhere it
offers nothing rather than erroring.

## Background operations

`jailbee new`, `jailbee destroy`, `jailbee start` and `jailbee restart` block
until done (minutes for `new`; for the boot commands it is the autostart run
afterwards that takes the time). Add `--background`/`-b` to detach and get the
shell back immediately:

```bash
jailbee new feat/foo --background      # returns at once; track with `jailbee ls`
jailbee restart feat-foo -b            # reboot + autostart, detached
```

`jailbee ls` shows a **JOB** column with the live phase (`creating` → `cloning` →
`autostart:<stage>`, or `starting` → `autostart:<stage>` for a boot, or
`destroying` / `failed`, or `stopping` while any `jailbee stop` runs) — `<stage>`
is whichever autostart stage a detached run is currently on; it clears when the
container is ready. `jailbee shell`/`tmux` refuse a container that is being stopped.
A failed background job leaves the container intact for inspection (`jailbee shell`,
then destroy). `jailbee shell`/`tmux` on an in-flight container **wait** for it to
finish, then attach — for a create and a boot alike, the wait ends early at
`autostart`, when the container is up and the steps are visible in tmux. Make it
the default with `new.background: true` / `destroy.background: true` /
`boot.background: true` (one key for both `start` and `restart`) in config;
`--no-background` forces one-off foreground.
A background boot refuses to start while another job for that container is
still live: two workers would interleave their autostart steps.
`--attach shell`/`--attach tmux`, `--tmux`, `--shell` force foreground
(overriding `new.background`) and conflict with an explicit `--background`;
`--attach none` / `--no-attach` don't force foreground and combine fine with it.

A `failed` job is a database record, not a container state — the container
(if one exists) is left running untouched. `jailbee job ls` shows the recorded
error and worker log path; `jailbee job clear <name>` is how the record is
acknowledged (the dashboards expose the same action as "Clear failed job").
A failed *boot* record clears itself: the next `jailbee start`/`jailbee restart`
that completes supersedes that boot and drops the row. A failed create's record
does not — the container's setup never finished, so it stays until acknowledged.

### Autostart stages that keep running after the hand-off

`autostart`'s `on_create`/`on_start` can be written as **stages**, and a
stage marked `detach: true` — plus every stage after it — runs in a
background supervisor once the CLI would otherwise wait for it, so
`jailbee new`/`start`/`restart` hand you the session after the *last
blocking* stage rather than after every one. This applies whether or not
`--background`/`-b` was used: it's a property of the config (or the
`--wait`/`--no-wait` override below), independent of whether the whole
command ran in the foreground or was backgrounded.

- `jailbee autostart run [<name>] --list` lists eligible stages; `--list --json`
  includes steps and last outcomes. Re-run with repeatable `--stage NAME`,
  `--step STAGE/STEP`, or `--failed`, or choose interactively. Use
  `--trigger on_create|on_start` for ambiguous stage names. Runs are detached
  by default; `--wait` waits. See [command details](references/commands.md#jailbee-autostart-runcancelstatus-name).
- The terminal dashboard has `Autostart →` (`u`) and `Services…` (`V`)
  menus for eligible containers. Remote SSH policy applies.
- `jailbee autostart status [<name>]` — one row per step, grouped by stage,
  for the run a detached supervisor is (or was) working through.
- `jailbee autostart cancel [<name>]` — SIGTERM the supervisor; it unwinds
  the stage it's on (interrupts the running step, best-effort; detaches the
  stage's mounts; restores the network) before marking the job failed with
  the cancellation as its reason. Refuses once the worker is already gone
  — `jailbee job clear <name>` is what drops that record.
- `--wait` / `--no-wait` on `new`/`start`/`restart` override `detach: true`
  for one run: `--wait` runs every stage in the foreground (the pre-1.4
  behaviour), `--no-wait` hands off after the first stage regardless of
  what the config says. Mutually exclusive.
- `jailbee stop` refuses while a detached run is in flight (`--force`
  cuts it off along with the confirmation); `jailbee restart` refuses too,
  with **no** `--force` escape hatch — cancel the run first. `jailbee net`
  only warns and proceeds: a detached stage's own network restore is
  compare-and-swap, so a mode you set by hand while it's running stands.
- `jailbee destroy` does **not** guard against a detached run — destroying
  mid-run tears the container down out from under its own supervisor.

`jailbee job log [<name>] [--follow]` prints a detached run's supervisor
output — there's no separate `jailbee autostart log`. See
[Configuration](../../config.md#detaching-a-run) for the full stage/chain
schema and [Security](../../security.md#autostart-and-the-network-exposure-window)
for the network-exposure details.

## Reviewing a pull request

```bash
jailbee new --pr 1234            # fetch PR #1234's head, create a container on it
jailbee shell <derived-name>     # review/test
jailbee git push <derived-name> --pr --rebase   # pull in commits the author pushed since
jailbee pr push <derived-name>        # publish your own commits (asks once: into PR #1234, or stacked)
jailbee destroy <derived-name> --force
```

Requires the `gh` CLI authenticated on the host (`gh auth login`). Fork PRs work
for *review*; `jailbee pr push` refuses to publish to a fork PR's head. The PR number is
stored as `user.jailbee.pr` on the container.

Neither step needs `jailbee net loose`: `jailbee git push --pr` fetches the PR head on the
**host** and moves it in over the bridge, and `jailbee pr push` publishes host-side too.
The first `jailbee pr push` asks — an arrow-key menu — what to publish, and records
the answer: the container's commits **into** PR #1234's head
(`user.jailbee.pr_adopted`), or a **new PR based on** that head (a stacked PR,
see below). Off a TTY the choice must come from a flag: `--yes` for the first,
`--stacked` for the second.

`git push --pr` with no name on a TTY selects one running clone-mode PR
container (or uses the only eligible one). Off a terminal it exits 2 with
`Candidates: …`: name the container explicitly.
The action flag is optional: without it the merge/rebase/plain choice follows
`push.default_action`, which is `ask` by default — a prompt on a TTY, an error
off one. Both dashboards carry it as **"Refresh from PR head"**, shown only on a
review container (a PR JailBee opened from the container's own branch has its
head downstream of the container, so refreshing could only be a no-op).

`jailbee new --pr` never touches your branches: the head is fetched into JailBee's own
`refs/jailbee/pr/<N>/head` and the container's clone is checked out at that exact
commit. So reviewing your own PR works with its branch checked out on the host
(git refuses to fetch into a checked-out branch), and a stale or diverging local
branch of the same name cannot leak into the container.

### A PR against the PR — `jailbee pr push --stacked`

Reviewing often produces work of its own. `--stacked` publishes it as a PR
whose **base is the reviewed PR's head branch**, instead of pushing into that
PR:

```bash
jailbee pr push <derived-name> --stacked --as fix/worktime-review
```

Five things to know when explaining it:

- **It needs a head branch of its own** — `--as`, or Claude's proposal
  confirmed on a TTY. Publishing under the reviewed PR's head is refused
  (exit 2): that would silently update the reviewed PR. `--stacked --no-ai`
  hits this, because the proposed name then defaults to the container's
  branch, which *is* that head.
- **The reviewed PR keeps `user.jailbee.pr`.** The stacked PR is recorded
  separately (`user.jailbee.stacked_pr` / `stacked_pr_branch` /
  `stacked_pr_author` / `stacked_pr_base`), so `jailbee ls`'s PR column and
  `jailbee git push --pr` ("Refresh from PR head") go on tracking the parent
  — which is what you want when the author pushes more commits.
- **It offers to retarget the container** onto the PR head
  (`--retarget`/`--no-retarget`; the default asks on a TTY and otherwise
  prints the command). Retargeting changes the recorded base, and status then
  resolves that branch against the host's live local (or last-fetched tracking)
  ref. A matching target is required to calculate status; without one the
  comparison is unknown rather than falling back to the PR anchor. When the
  parent merges, `jailbee git retarget <name> <base>` moves it on as usual.
- **Later runs need no flag.** They read the stacked labels, update that PR
  silently, and `jailbee pr open --stacked` opens it instead of the parent.
- **Refused** on a fork PR (its head is not a branch in your origin, so it
  cannot be a base — open the stacked PR in the fork instead), on a container
  that already publishes to a PR's head (that head is fixed), and on one never
  created from a PR (there `jailbee new <branch> <base>` is the way to base
  work on another branch).

`jailbee new --pr` fetches two things: the PR head, and the PR's base branch into
`origin/<baseRefName>`. The fetched branch supplies a tracking fallback when
there is no local target; if a local base branch exists, status deliberately
uses it instead. Status line diffs are direct tree comparisons, not a GitHub
three-dot PR view; use `jailbee git diff --incoming` for the contribution-only
three-dot patch. `--no-fetch` skips both fetches.

## Publishing a PR — `jailbee pr push`

The "I'm done, ship it" companion to `jailbee git pull`. `jailbee pr push <name>` publishes the
container's branch to GitHub and opens (or updates) a PR:

```bash
jailbee pr push feat-foo            # first run: open a DRAFT PR; later runs: push new commits to it
jailbee pr push feat-foo --ready    # open (or flip) it ready-for-review
jailbee pr push feat-foo --web      # …and open it in the browser
```

When source proposals are pending, a terminal run first offers the container's
own branch and each pending proposal (title, head, base and file). Cancel aborts;
picking a proposal uses the existing source publication confirmation and receipts.
The dashboard offers the same choice. It shows **Create PR** when it can confirm
that the unbound publish head has no matching open PR, **Update PR #N** for a
confirmed match, or **Push PR…** when it cannot determine the outcome or
`pr.autofetch` is off. Off a terminal, the own branch still publishes, with the
pending source count and explicit-publication hints on stderr. Only `--config`,
`--force` and `--yes` preserve the picker; other explicit options (including
`--no-ai`, `--no-outbox`, `--title`, `--base` and draft/ready flags) select the own
branch and print the note. Force and yes carry over to picked sources.
Own-branch descriptions are not separate sources; published receipts are skipped.
No pending sources means no extra question. An unreadable outbox never blocks the
own branch. `jailbee submodule pr push` is unchanged.

For an imported branch, publish its pinned source manifest explicitly:
`jailbee pr push <container> --source-manifest <file.json>`. Source proposals
live in the host outbox store (no `incus exec`); pending ones show
`awaiting-push`; `outbox apply` (or `p` in the outbox) hands them to that PR
push. One interrupted during the PR call shows `uncertain`:
check GitHub, then rerun the same push (it asks before publishing again). `jailbee pr ls` includes source
branch binding rows; `jailbee pr unbind <container> --head <branch>` removes
one such row without removing the ordinary binding. See the
[source schema](../jailbee-pr-review/references/manifest-schema.md#source-publication-examples).

To manage bindings without publishing, run `jailbee pr bind <container> N`
(which also moves the container's base to the PR's base unless you chose the
base yourself with `new --base`, `git retarget` or `--stacked`; a chosen
base stays until you change it with `git retarget`)
and `jailbee pr unbind <container>` on the host. Use `--stacked` on
`unbind` to remove a stacked binding. For a submodule use
`jailbee submodule pr bind <container> <path> N` or
`jailbee submodule pr unbind <container> <path>`. Use `jailbee pr open`
or `jailbee submodule pr open` to open a recorded PR. Forks inherit bindings. A bound PR's head
stays current in the dashboard by itself (`pr.autofetch`); `jailbee pr fetch
[container] [--all]` refreshes it by hand.

Key point: it publishes **host-side** — JailBee fetches the container's branch to the
host, then fast-forward pushes it under the **host's** `gh` credentials. So,
unlike `jailbee git push --pr`, you do **not** need `jailbee net loose` on the container
for `jailbee pr push`; you need `gh` authenticated on the host.

Before the superproject push, `jailbee pr push` offers submodules with commits ahead
of their own base, a recorded submodule PR, or a pending outbox description for
their repo. On a TTY, a checklist starts with all candidates ticked; `--yes`
takes all. Off a TTY without `--yes`, they are skipped with a warning.
`--no-submodules` opts out. `--no-ai`, `--no-outbox` and `--ready`/`--draft`
apply to the submodule PRs too; other flags apply only to the superproject.
A failed submodule does not stop the superproject PR, but the run exits 1.
Submodule outbox partial failures also exit 1, keeping the published PR's
recorded identity so a retry updates it rather than opening another PR.

Both `jailbee pr push` and `jailbee submodule pr push` refresh cross-links: a
`<!-- jailbee:submodule-prs -->` block in an authored superproject PR and a
`Part of …` block in authored submodule PRs. Only the managed blocks change;
an unchanged block causes no body edit. Foreign PR bodies are left untouched.
Merge the submodule PRs first, so the superproject's gitlink points at merged
commits; the merge order is advice, not a gate.

On a container created with `jailbee new --pr N`, `jailbee pr push` asks once
whether to push the container's commits to PR #N's head or open a stacked PR.
Choosing the former records `user.jailbee.pr_adopted` and updates that PR on
later runs; `--stacked` selects the latter. `--yes` selects the former without
prompting, and publishing to fork PRs is refused. Because the adopted PR is
not JailBee's own, two extra guards apply on **every** run: `--force` asks again
before overwriting that head (`--yes` skips), and the interactive "regenerate
the description?" offer is suppressed, so the PR author's text is never replaced
unless you pass `--description`/`--title`/`--body`.

The same applies when the container was **not** made from a PR but its branch
already has one (`jailbee new <existing-branch>` on a branch you already opened a PR
for). `jailbee pr push` checks GitHub for a PR on the container's branch before opening
anything and offers to push to it — `Push this container's commits to PR #77
instead of opening a new one? [Y/n]` — recording the same `pr` / `pr_branch` /
`pr_adopted` labels, and *not* `pr_author`, so the guards above stay on.
Declining exits without publishing; `--yes` skips the question. A closed/merged
PR or a fork PR falls through to opening a new PR (with a printed reason), and
`--as` skips the check entirely. Without it the AI-proposed head branch name
would publish the work under a new branch and open a duplicate PR.

That check is by **branch name** (`gh pr view <container branch>`), so it finds
nothing when the container's branch is named differently from the PR's head —
the usual case when the PR was opened from another branch. `--pr N` names the
PR outright:

```bash
jailbee pr push feat-foo --pr 77     # push this container's commits to PR #77's head
```

It resolves PR N, refuses a closed/merged or fork one (an explicitly named PR
must not be silently replaced by a new one), asks the same confirmation, and
records the same `pr` / `pr_branch` / `pr_adopted` labels — so the hands-off
guards apply here too. Re-running with the same number is a no-op; a
*different* number asks before retargeting, which is also how a mistyped
number gets corrected. `jailbee submodule pr push --pr N` does the same for one
submodule, resolved against the submodule's own repo and remote.

`--as` is rejected (exit 2) on **any** container that already has a PR — its
head is fixed, so a different branch name would leave the PR untouched.
`--pr` and `--as` together are a usage error (exit 2).

AI generation is off by default (`pr.ai_description: false`, `pr.ai_branch: false`).
Use `--ai` to enable both for one run without asking, or enable either config
flag to offer generation interactively (default No). When `pr.ai_description` is on and the container has an agent with
a one-shot (`headless`) mode, a new PR's **title and body are written by that
agent**, and `pr.ai_branch` proposes a convention-following head branch name
(confirmed interactively). Which agent is `pr.agent`: `auto` (default) is the
repo's own — the autostart agent, Claude preferred, `claude-jb` when
`litellm.autostart` is on; name one (`codex`, `claude-jb`, ...) to pin it. A
pinned agent that is not enabled or has no `headless` command is reported and the
placeholder is used — never another agent. `--no-ai` skips generation.
Explicit `--title` or `--body`, or a staged outbox description, skips the agent
run even with `--ai`. On creation, a missing explicit field uses the normal
fallback. `--as` fixes the head branch name. Updating an existing PR leaves the
description alone unless you pass `--description` (regenerate with the agent),
`--title`/`--body`, or accept the prompt — which is offered only for a PR JailBee
itself created.
`--force` force-pushes (with lease) a rebased/amended branch.

The generation reads the branch's commits and cumulative diff, plus
`.github/pull_request_template.md`, the spec or issue the branch implements, and
`CONTRIBUTING.md` / `CLAUDE.md` / `AGENTS.md`. It runs on `pr.model` (left unset:
`sonnet` for Claude and `claude-jb`, the agent's own default for any other;
an explicit `null` inherits the container's default model). A repo can state its
own PR conventions in `pr.prompt` — those instructions outrank JailBee's generic
guidance about the title and body.

It is explicitly told **not** to run the project's tests, build, linters or
installers, and to describe how the change was tested from the commits and the
CI config instead — the run has a fixed budget while a test suite's cost belongs
to the repository. `pr.timeout` (default 600 s) bounds the whole run;
on expiry `jailbee pr push` warns and falls back to a placeholder title/body, which
you can replace later with `jailbee pr push --description`. Raise the timeout for a
large tree, or when `pr.prompt` asks for slower work.

## The PR review outbox — `jailbee review`

A container's own `gh` is read-only by design (see "Reviewing a pull
request" above): an agent inside it that wants to post review comments,
reply to one, or rewrite a PR's description cannot call the GitHub API
directly. Instead it stages a JSON manifest in the host outbox store over the
broker socket —
the **container-side** contract, exact schema and worked examples live in
the **jailbee-pr-review** skill, not here. What matters on the host:

```bash
jailbee outbox ls                    # every container's pending manifests
jailbee outbox show <name> pr/001-review.json   # print every pending body in full (rendered on a terminal)
jailbee review apply <name> 001-review.json --dry-run   # print the plan, publish nothing
jailbee review apply <name> 001-review.json   # ask once, then publish to GitHub
jailbee outbox drop <name> pr/001-review.json   # delete a pending manifest unapplied
```

`review apply` is `jailbee outbox apply` for PR manifests only, and publishes
one manifest per run. Without `<name>` or the manifest (bare, or `pr/…`) a TTY
asks for them, offering only PR proposals; off a TTY a missing value exits 2
naming the candidates, as does nothing being pending. `apply` shows the whole plan — every comment, reply
and description body — before one confirmation (`-y` skips it; refused off a
TTY without `-y`). A manifest whose PR head moved since it was written is
held back (`--force` posts its line comments anyway, which GitHub then shows
as outdated). Each action is journaled in the host outbox store and recorded
in `jb outbox sent`; the manifest goes once every action landed. Re-running
`apply` skips anything already published, so nothing double-posts; an action
interrupted mid-call reads as uncertain and blocks a re-run until checked.

When a PR manifest has a pending review comment or reply, `apply` offers
**Publish**, **Publish as draft review**, and **Cancel** (Esc cancels too).
`--draft` preselects the draft choice; `--draft -y` publishes without asking,
while plain `-y` confirms normal publication. A draft keeps review summaries,
inline comments and replies in your pending review, visible only to the host's
GitHub account until submission. A summary is supported when creating a new
pending review. An existing pending review accepts inline comments with an
empty summary and replies, but a nonempty review summary is refused before
adding that action's comments. Add the summary in GitHub or stage an empty
summary; this restriction also covers reviews created earlier in the same
session. There is no proven atomic pending-only summary update, so JailBee
never risks editing a review that was concurrently submitted. A pending review
on another commit is refused until submitted or discarded on GitHub. If inline
appending fails partway, inspect that pending review before retrying because
some comments may already be there.

Draft mode holds general PR comments in the outbox for later normal
publication. A staged PR description is still edited on GitHub immediately and
is public. JailBee never submits the pending review: inspect or edit it and
submit it in GitHub's UI, choosing Comment, Approve or Request changes there.
The draft choice is offered only when a review comment or reply is pending;
`--draft` is invalid if none is available. See the host-only
[manual verification recipe](../../manual-testing.md#draft-review-publication).

**`jailbee pr push --no-outbox`** skips the outbox lookup entirely, including the
offer described below — use it when a stray or unwanted manifest should be
ignored for this run.

**Where the PR description comes from**, in order: an explicit
`--title`/`--body` you typed outrank everything; failing that, a pending
outbox description (a `pr: null` manifest, or one naming this PR) wins;
failing that, the repo's agent (`pr.agent`: by default the one it autostarts,
Claude preferred) generates one (unless `--no-ai`);
last resort is the placeholder text. **`--no-ai` does not disable the
outbox** — a manifest is text that already exists, not an AI run, so
`--no-ai` only turns off the *generation* step. On an update, a pending
outbox description also outranks `--description`: `jailbee pr push -d` with a
manifest pending applies the manifest and never calls an agent; `--no-outbox`
is what forces the regeneration `-d` asks for.

One more consequence worth calling out: `pr.ai_branch: false`
normally keeps the head branch name as the container's own, but it no
longer suppresses a rename when the outbox manifest itself proposes a
branch — the manifest's proposal is confirmed like an AI one regardless of
that toggle. Turn it off expecting no renames and a manifest can still
trigger one.

After a successful `jailbee pr push` (create or update), if the container still
has unapplied **non**-description actions (comments, replies), it offers to
post them: `Post N pending PR comment(s) now? [y/N]`. A pending
*description* is never included in that offer — it either just got consumed
above or is left for `jailbee review apply` to handle explicitly. Declining,
or running off a TTY, prints the count and the `jailbee review apply`
command that publishes them later.

`jailbee ls`'s PR column shows `✉N` for N manifests waiting (even before any
PR exists, since a container can hold a description ahead of `jailbee pr push`
opening one). The ISSUES column right after PR shows the same
`✉N` for the container's issue outbox (see **jailbee-issue-management**). The dashboards fold both into one OUTBOX column (`✉N` = PR plus issue manifests; their PR cell shows only the number), and the container menu offers "Apply N PR action(s)" and "Apply N issue action(s)" entries. `jailbee destroy`
warns about unapplied PR actions the same way it warns about an unpushed
commit, since destroying the container deletes its staged proposals from the
host outbox store (stopped and mount-mode containers included) — and about
unapplied issue actions the same way. Only a proposal whose publication outcome
is uncertain survives the destroy: `jailbee outbox` lists it as
`<container>@<uuid>` (destroyed) for `jailbee outbox resolve` and `jailbee outbox drop`.

See the **jailbee-pr-review** skill for the manifest format and how the
in-container agent is expected to use it — this section only covers
publishing what it already wrote.

## The issue outbox — `jailbee issue`

The same pattern for GitHub issues. An in-container agent stages issue
creates, edits, comments, label changes, closes and reopens as proposals
in the host outbox store — across the superproject and any declared
submodule, since each action names its own `repo` — and a human publishes
them from the host:

```bash
jailbee outbox ls                 # pending proposals across this repo's containers
jailbee outbox show feat-foo issue/001-triage.json   # the proposal in full, never truncated
jailbee issue apply feat-foo 001-triage.json   # one plan for that manifest, one confirmation
jailbee outbox drop feat-foo issue/001-triage.json   # discard unpublished
```

`issue apply` is `jailbee outbox apply` for issue manifests only; it publishes one
manifest per run and, on a terminal, asks for a missing container or manifest.
It refuses the whole manifest if any action's `expected` block (the issue
state the agent read) no longer matches GitHub, and checks again right before
it mutates anything. An action whose outcome could not be confirmed is
journaled `uncertain` and blocks its manifest until `jailbee outbox resolve
[CONTAINER] issue/MANIFEST [ACTION] --applied --url URL` (it did land) or `--retry`;
off a terminal the container, manifest, action, mode and URL must all be given. Pending
issue actions show in `jailbee ls`'s ISSUES column and the dashboards' OUTBOX column, as an "Apply N issue
action(s)" dashboard entry and in the pre-destroy warning. The manifest format
is the **jailbee-issue-management** skill's; flags are in
[`references/commands.md`](references/commands.md#issue-management-outbox).

## Browsing both outboxes — `jailbee outbox`

On the host, start with `jailbee outbox`: on a terminal it opens the
full-screen **outbox manager** over the PR **and** issue proposals of every
container in the current repo (`jailbee outbox CONTAINER` narrows it to one,
`jailbee outbox browse --all-repos` — or `a` inside — widens it to every
registered repo). The proposals form a tree beside a preview: `Space` marks
a row and everything under it, `d` deletes the marked after one "No"-first
question, `p` publishes the marked proposals (or the one under the cursor)
after one question showing each publication plan (a staged description awaiting its PR, or a pinned source, runs `pr push` in the terminal), `X`
clears the container's outbox, `v`/`m` toggle preview and raw manifest, `r`
refreshes, `q` quits. On a narrow terminal Enter on a leaf row (a description,
a reply, a comment) shows the preview in the list's place; Esc goes back. Off a terminal it prints the overview table. The
dashboard's container menu opens the same box for its container. Dashboard
publication uses the shared action runner, including over SSH. A question of an
action the dashboard started, or one of whose questions was answered there, opens
at once while the dashboard is on top (no other overlay, not handed off), even
after keys or clicks; it ignores key presses for its first half second. `Later`
on one of the action's questions stops that until one is answered there again.
Otherwise it waits in Notifications (`Q`). Select an awaiting entry to answer;
its modal shows the command, target and output tail. `Later` / Esc leaves the command waiting without a
timeout; `Abort command` / Ctrl-C in the question cancels it. A closed prompt
channel removes the command's question, even beneath another screen. Returning from
tmux opens the queue for new questions, not a question modal. Quitting asks
no extra confirmation and leaves actions and pending questions running.
Background actions run in the per-user
state service: entries and live output are shared across dashboards in the same
repo scope, including output so far on reconnect. Dismissing a finished entry
moves it to the shared archive everywhere; dismissing it there clears it. A running entry offers **Stop** instead (kills the
command; the entry turns interrupted everywhere). Background job rows in
Notifications offer the job log, **Cancel autostart…** for a live autostart
run and **Clear job** for a failed or dead one. Entries persist in the state database; entries left live
at a service restart become interrupted and count as failures needing attention.
Only the originating dashboard opens questions automatically under that rule;
other dashboards can answer them from the queue. Running actions do not block
terminal hand-offs. Each modal accepts its first answer or Later/Abort
choice only; repeated input queued for it cannot dismiss another screen.
Output, URLs and failure reasons stay in the
queue. PR creations use it too; only the standalone manager hands over a terminal. Over remote SSH the manager is
read-only. The scriptable forms address a proposal as `pr/<manifest>.json` or
`issue/<manifest>.json`:

```bash
jailbee outbox                         # the outbox manager (overview off a TTY)
jailbee outbox ls --all-repos
jailbee outbox show feat-foo pr/001-review.json
jailbee outbox drop feat-foo pr/001-review.json --action 0 --comment 1   # one inline comment
jailbee outbox apply feat-foo issue/001-triage.json
```

Selectors are zero-based, and `drop` can remove a whole manifest, one action
or one inline review comment. `apply` publishes one whole manifest through the
same gates as `review apply` / `issue apply`. Inspection is local, never calls
GitHub, and is read-only over remote SSH. Flags:
[`references/commands.md`](references/commands.md#unified-outbox).

To see what was already published, use the Sent log (local, never calls GitHub,
read-only over remote SSH except `clear`):

```bash
jailbee outbox sent ls [feat-foo] [--repo PREFIX] [-o table|json] [--limit N]
jailbee outbox sent show ID [-o table|json]
jailbee outbox sent clear [--repo PREFIX] [--before DATE] [-y]
```

Records carry publisher (`user`/`orchestrator`), state (`applied`/`uncertain`)
and the GitHub URL, and outlive the container. The terminal dashboard shows
them as a Sent tab in the Outbox box and a repo-header `Sent…` timeline (`†` =
destroyed or earlier container); `o` opens the URL.

To discard whole proposals across both stores without publishing anything:

```bash
jailbee outbox clear feat-foo feat-bar --dry-run  # preview delete/keep decisions
jailbee outbox clear feat-foo feat-bar            # confirm once, default No
```

Omit names to pick one container destructively on a terminal, even with only
one candidate; off-terminal, missing names exit 2. `--yes` (`-y`) skips only
the deletion confirmation, not selection or safety checks. `--dry-run` never
deletes or asks for deletion confirmation. Shared body files stay while
another pending manifest in that store uses them; settled issue journals are
archived automatically. Issue manifests with uncertain actions stay until
`jailbee outbox resolve` reconciles them. PR manifests with publication evidence
(including partial publication) stay: inspect with `jailbee outbox` or finish
with `outbox apply`. Changed-since-listing proposals stay and newly arrived
ones are not included. Exit 0 means no kept/failed items (also empty or declined);
exit 1 means anything kept, unavailable or failed, including in dry-run;
exit 2 means usage/missing selection.

The terminal dashboard alone offers **Clear outbox…** (`[X]`) in the container
menu and **N selected** list. It always confirms with **No** first, even when
general confirmations are disabled. See
[clearing outboxes](../../git-bridge.md#clearing-outboxes) for the safety rules.

## Publishing a submodule PR — `jailbee submodule pr push`

The counterpart of `jailbee pr push` for work done **inside a submodule**. A
submodule is its own GitHub repository, so it needs its own PR. `jailbee pr push`
offers to publish these before the superproject; `jailbee submodule pr push`
publishes one per run and can also run separately.

```bash
jailbee submodule pr push feat-foo              # auto-target, draft PR
jailbee submodule pr push feat-foo libs/foo     # explicit submodule (path is top-relative)
jailbee submodule pr push feat-foo --ready      # mark ready for review
jailbee submodule pr open feat-foo       # just open it in the browser
```

Without a path, the submodule with commits ahead of its own base is targeted
automatically; several ahead lists them and asks you to name one (two
submodules are two repositories and two PRs). None ahead is reported as a
plain fact, not an error.

On a TTY, `jailbee submodule pr push` is interactive: it asks which container even
when there is only one, offers a picker over every submodule instead of
erroring when several are ahead, and shows a plan block to confirm before
anything is transported or published — `--yes` skips that confirmation but
not the pickers. Naming NAME/PATH skips the corresponding picker. Off a TTY
none of this applies: the auto-targeting and several-ahead behaviour above
still runs and no exit code changes, but the several-ahead listing now
renders through the same code the picker uses, so it gains
`[dirty]`/`[gitlink stale]`/`[detached]` flags — a script grepping that
listing sees more than before.

The key thing to know: the signal is the submodule's **own** base anchor
(pinned when the container was created), not the superproject's gitlink diff
`jailbee ls` shows. So if you've committed inside the submodule but haven't
yet committed the gitlink bump in the superproject, `jailbee submodule pr push`
still sees exactly the commits to publish — `jailbee ls`'s AHEAD column would
read zero for the same container. That gap is reported as information, never
an error.

Base and head branch names come from the submodule's **own** git data, not
the superproject's: base is `--base` > the submodule's `.gitmodules` entry >
its own `<remote>/HEAD` > `main`; head is `--as` > the agent's proposal > the
branch the commits came from. The chosen head is remembered per submodule
path, so re-running updates that PR instead of opening a second one. Note
that `--branch/-b` means something different here than in `jailbee pr push`: it
selects which branch to read **from the submodule**, and is the escape hatch
for a detached submodule.

Both `jailbee pr push` and `jailbee submodule pr push` refresh cross-links: a
`<!-- jailbee:submodule-prs -->` block in an authored superproject PR and a
`Part of …` block in authored submodule PRs. Only the managed blocks change;
an unchanged block causes no body edit. Foreign PR bodies are left untouched.
Merge the submodule PRs first, so the superproject's gitlink points at merged
commits; the merge order is advice, not a gate.
Outbox partial failures exit 1 while keeping the published PR identity.

## Using `gh` from inside a container

`gh` is baked into every container. For it to authenticate, `github.enabled`
must be true in the global config and this repo's token must be set in
`~/.config/jailbee/repos/<container_prefix>.yaml` as `github.token`. With
`github.enabled`, `api.github.com:443` is on the strict allowlist, so `gh`
**reads** (`gh pr view`, `gh issue list`, `gh api`) work in strict mode.

Treat `gh` as read-only regardless of the token's actual permissions; do not
rely on `git push` from the container. Stage GitHub writes in the outbox instead — PR comments, replies and
descriptions with **jailbee-pr-review**, issue actions with
**jailbee-issue-management** — and publish commits by asking the host operator
for `jailbee git pull` / `jailbee pr push`.

## Inside a JailBee container

For container identity, service commands and host requests, use the **jailbee-container** skill.

## Checking what an agent preset resolved to

`jailbee config show` prints the merged effective config, including the
resolved `agents:` block — preset fields filled in whether or not the
repo's own config mentions them:

```bash
jailbee config show | less   # look for the `agents:` block
```

That's the way to answer "what did enabling `codex`/`claude`/… actually
turn on" instead of re-deriving it from the preset source by hand.
Configuring a new agent, not just inspecting one already on, is the
**jailbee-repo-setup** skill's job.

## When to point elsewhere

- Working inside a container, including services, identity and blocked network access → **jailbee-container** skill.

- Writing (not publishing) PR review comments/replies/descriptions from
  *inside* a container — the manifest format, the outbox contract, `gh`
  read-path recipes → **jailbee-pr-review** skill.
- Staging GitHub issue creates, edits, comments, labels, assignments, closes or reopens
  from *inside* a container → **jailbee-issue-management** skill.
- An agent inside a granted container managing child containers →
  **jailbee-orchestration** skill; an agent running as such a child →
  **jailbee-orchestration-child** skill.
- JailBee itself misbehaving (a traceback, a command contradicting these docs)
  and the user wants it reported → **jailbee-bug-report** skill.
- Changing what a container installs, its autostart steps, egress allowlist,
  resources, or any `.jailbee/config.yaml` field → **jailbee-repo-setup** skill.
- First-time host setup (`jailbee init`, UFW/subuid/keyring, `jailbee base build`) →
  the repo [`README.md`](../../../README.md) "Quick start".
- Exact flags / edge cases not on this page →
  [`references/commands.md`](references/commands.md).
