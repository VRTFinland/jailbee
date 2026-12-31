# JailBee command reference

Flag-level reference for every `jailbee` command. The SKILL.md body covers the
mental model and the common workflows; come here for an exact flag or an edge
case. This is a distillation of `jailbee <cmd> --help` plus the behaviour documented
in the repo's `CLAUDE.md` smoke-test recipes — the **code is the source of
truth**; if a flag here disagrees with `jailbee <cmd> --help`, trust the CLI.

Common conventions:

- **`<name>`** is a container name. The **short** form (`feat-foo`) resolves to
  `<container_prefix>-feat-foo` automatically; full names from other repos also
  work. Omitting `<name>` where a TTY exists opens an interactive picker; without
  a TTY (you, inside a container) it exits 2 with `missing <value>; … Candidates: …`.
  Every omitted value behaves so — pass them all explicitly. Usage lines write
  such values as `[NAME]`.
- **`-c` / `--config <path>`** overrides the `.jailbee/config.yaml` location on nearly
  every command (omitted from the tables below).
- Container names derive from branches by replacing `/` with `-`
  (`feat/foo` → `feat-foo`).

## In-container outbox commands

Inside a non-child container, stage GitHub proposals with `jailbee issue
create|edit|comment|comment-edit|labels|assign|state|project|sub-issue|blocked-by`
and `jailbee pr
comment|comment-edit|reply|state|description|source`. `jailbee pr state [N ...] closed|open` stages closing or reopening PRs, one manifest per PR; a numbered PR needs no binding (refused on a merged PR; the host guards the staged state). `jailbee issue comment-edit ID` replaces the
body of an issue or PR conversation comment the publishing account wrote, and
`jailbee pr comment-edit ID` that of a submitted PR review comment; the
read-only `jailbee issue comments ISSUE [--json]` lists comment ids. `jailbee issue assign ISSUE|@REF` takes `--me`
(the publishing account, `@me`), `--unassign-me`, and repeatable `--add LOGIN` /
`--remove LOGIN`; at least one is required. Use `--body` or `--body-file`; issue
commands accept `--repo` (default `.`), while PR source and new descriptions
accept `--repo owner/name`. `jailbee pr source --ref REF --sha SHA` also
accepts `--head` as an alias for `--ref`; new PRs need a description body.
`jailbee issue project ISSUE|@REF --project OWNER/NUMBER --add` stages adding
an issue or pull request to a Projects v2 board; the project owner and positive
board number are required. Omit `--project` to use committed `github.project`.
Repeat `--set FIELD=VALUE` or `--clear FIELD` to change fields; set adds an
item if absent, while `--remove` removes it. Batch actions may target a prior
create with `@REF`.
`jailbee issue sub-issue PARENT CHILD` and `jailbee issue blocked-by ISSUE
BLOCKER` stage native sub-issue and "blocked by" links (`--remove` drops one;
either side may be `@REF`), and `jailbee issue create --parent N|@REF
--blocked-by N|@REF` stages those links after the create.

Use `--batch NAME` to collect actions, `jailbee outbox ls [--json]` and
`jailbee outbox show issue/NAME` or `pr/NAME` to inspect staged proposals,
`jailbee outbox submit NAME --kind issue|pr` to submit a batch, and
`jailbee outbox discard --draft NAME --kind issue|pr` to discard a draft. Remove a
staged proposal with `jailbee outbox discard issue/NAME` or `pr/NAME`; with no target it asks which (off a terminal it exits 2 listing the candidates). For
issue batches, create with `--ref REF` and address it later as `@REF`;
expected values come from that earlier create. Existing issue changes fetch
current state for host staleness checks. `jailbee outbox sent [--json]
[--limit N] [--kind issue|pr]` lists what the host published from this
container (its own Sent log records only), newest first.

Inline reviews use `jailbee pr review add N --file PATH --line LINE --body
TEXT` followed by `jailbee pr review submit N`; either command accepts repeatable
`--attach ID=PATH` options for PNG/JPEG/GIF/WebP images (up to 10 MB each).
There is no fixed attachment-count or aggregate-byte quota; existing manifest
and body size limits still apply. Use Markdown `![alt](attachment:ID)` references. Generic
outbox submit refuses review drafts, because review submit fetches a fresh PR
head. Discard with `jailbee pr review discard N`.

For issue proposal images, stage a JSON manifest and its referenced files with
`jailbee outbox stage issue proposal.json --slug NAME`; image paths are relative
to the manifest file. PR source manifests and initial or updated PR descriptions can also carry
image attachments. An explicit `--body` or `--body-file` passed to `jb pr push`
or `jb submodule pr push` takes precedence over staged text; those staged
attachments are not consumed. Known upload receipts are reused for the same
image and repository. If PR creation is uncertain, inspect and reconcile with the
host operator before retrying; never blindly repeat creation. Uploads preserve
bytes without redaction or metadata removal, so sanitize files
before staging. Human approval covers the text and attachments together; no
upload occurs before approval, and dropping a proposal cannot retract a
published image. For uncertain uploads, the host operator can run
`jb outbox attachment-resolve CONTAINER PROPOSAL BLOB REPOSITORY_ID --url URL`
to attest an upload, or use `--retry-duplicate` only after considering that a
duplicate may leave a permanent orphan. Inspect all retained upload receipts with
`jb outbox attachments CONTAINER --json`, including receipts whose proposals and
local bytes are already gone; a destroyed instance uses `full-name@uuid`.
None of the container commands publish
to GitHub; a human inspects and applies on the host. Do not write outbox files
or create outbox directories by hand. Children cannot stage GitHub writes: send
the orchestrator exact content using `jailbee inbox send message --text "..."`,
or `--kind question` when a result is needed.

For interactive Claude Code, the managed JailBee plugin automatically runs
`jailbee inbox follow`, a non-acknowledging notification stream; read announced
items with `jailbee inbox read ID`. Each id is announced once per follower process,
even after reconnects; a new follower announces unread items again, each with
its age and the sending child's state, e.g. `(2d old; child destroyed)`
(`destroyed` only for a destroy the broker recorded; otherwise no state).
Successful broker destruction of a child settles only its obsolete `idle` and
broker-written `blocked` notices; an accepted `done` or a restart confirmed
alive settles its earlier broker-written `blocked` too. `jailbee inbox ls`
lists messages and failed/refused statuses with each item's age last (`--all`
adds success acks); `jailbee inbox read` output includes `created_at`.
Its handlers are
`jailbee inbox hook session-start`, `jailbee inbox hook session-end` and
`jailbee inbox hook stop`. Start/end hooks maintain the live Claude session
registry for normal and unclean-stop recovery; clean-stop capture checks known
PIDs against their recorded start times. A session ended after a cancelled stop
is removed from the frozen snapshot too; shutdown end hooks preserve it while
`/run/nologin` exists or within five minutes of the host's pre-stop capture. Boot skips sessions without transcripts and keeps entries
pending until each agent launch succeeds or a session start/end hook acknowledges
the id, so a failed earlier autostart stage leaves them available for retry.
Re-entry skips pending sessions whose registry PID and process start time still
match a live process. Headless `claude -p` / `--print` runs are never
registered for interactive recovery. Headless Claude sessions and other agents
use `jailbee inbox wait`. The packaged marketplace
lives in `jailbee/claude_marketplace`; its read-only managed-settings drop-in
mounts at `/etc/claude-code/managed-settings.d` independently of
`agent_instructions`. JailBee also passes that drop-in's `50-jailbee.json`
with `--settings` on Claude launches, including resumed and headless runs;
the rebuilt base covers shell-typed `claude` and `claude-jb`. This preserves
plugin loading when remote managed settings suppress drop-ins. IDE binary
launches and organization restrictions remain outside this fallback; see
`jb doctor` for detection and the admin-console remedy.

The plugin's `Notification` hook runs the hidden container adapter
`jailbee hook notification`. It reads bounded JSON from stdin and silently queues
Claude's message (at most 300 characters), session id and notification type. All
errors exit 0. The host updates the matching waiting notice without changing its
key; wording survives subsequent gathers until the wait resolves. For a known
session not yet waiting, wording is held for 30 seconds, then expires if no wait
appears. Unknown sessions follow ordinary agent-message rate limits. This cache
never consumes explicit `jailbee notify` messages. The plugin and handler ship
through the live staged package: `jb apply`, then restart Claude; no base rebuild.
The same plugin matches `PushNotification` in `PostToolUse` and runs
`jailbee hook push-notification`. Its tool input's message becomes an independent,
rate-limited agent notification in both dashboards, desktop notifications and web
push, even when the session is not waiting. Malformed input stays silent.

## Services

In a container: `jailbee service [ls] [--json]`, `jailbee service
start|stop|restart|refresh [SERVICE...]`, `jailbee service logs [SERVICE]
[-n N] [--follow]`, and `jailbee service plan [SERVICE...] --op
start|restart|refresh --json`. Group option `--repo PATH` selects the repo.
On the host: `jb service ls [CONTAINER] [--json]`, `jb service
start|stop|restart|refresh [CONTAINER] [SERVICE...]`, and `jb service logs
[CONTAINER] [SERVICE] [-n N] [--follow]`. Pickers require a terminal.
Start includes dependencies; restart cascades only on `restart: true`;
refresh prepares named services only. Elevated refresh requires the host or
orchestrator; container refusal exits 3. It pauses an idle managed agent and
resumes its session after confirmed restoration; background commands other
than inbox waiters refuse it. `--force` skips only the idle and
background-command checks; host `--yes` consents only to foreign agents remaining active. Restricted
SSH cannot run refresh, even with network and mount unlocks. The dashboard's
Services menu appears only for running containers in repos with configured
services; it uses gathered service choices without reading configuration in the
frontend.

### Runtime arguments

`jailbee service start` and `restart` accept repeatable `--env KEY=VALUE`
and arguments after `--`, for exactly one explicitly named service. On the
host, put the container name first. Arguments require `services.<name>.args:
true` and are passed to `run` as positional parameters. For example, use
`run: './scripts/dev/restart "$@" && exec tail -f /dev/null'`.

Overrides are one-off by default. `--persist` saves supplied arguments and
merges supplied environment values into the persisted defaults. A plain
restart uses those defaults again; `--reset-args` clears persisted arguments
and environment before applying other options. Status displays environment
keys, not values; avoid putting secrets in positional arguments.

### Status and log queries

`service ls` can run the optional read-only `status` probe and reports its
result, timeout, or error without changing lifecycle state. `service logs`
reads tmux scrollback, not durable logs. Options: repeat `--grep PATTERN` and
`--filter NAME` (union of matches); `-n N` (default 30, last N matches across
all retained history before context); `-B N`, `-A N`, or `-C N` for context.
Ranges merge when overlapping or adjacent; separated ranges use `--`. Filters
are per-service definitions in `services.<name>.logs.filters`.

`--wait PATTERN` reads new complete lines and accepts context options, but
excludes grep, filter, and follow. Its boundary is successful attachment to the
tmux control output stream, not command invocation; a short setup gap before
attachment may be missed. Start it in the background before a one-shot action (append `&` and save
`$!` to wait for the command after triggering the event); background launch
alone does not guarantee attachment. If the action already
ran, use `--grep PATTERN -n 5 -A 40` instead. Context before a hit may omit a
short setup gap. It stops after two seconds of silence. `--timeout` is valid
only with wait, defaults to 300 seconds, and `0` means unlimited. Exit codes:
0 match, 1 timeout, 2 invalid input, 3 pane unusable before a buffered hit.
`logs.history_limit` configures tmux scrollback for subsequently created
windows, not existing panes, and is not durable logging.

### Health and waiting

`jailbee service wait api --until unhealthy` watches for unhealthy, stopped,
failed, or exited; on the host use `jb service wait CONTAINER api --until
unhealthy`. `--until ready` is the default; the other lifecycle states are also
accepted. Multiple names return the first match. `--interval` defaults to 10
seconds (minimum 1); `--timeout 0` means no limit. Exit codes: 0 match, 1
timeout, 2 invalid input, 3 stopped/failed/exited while waiting for ready.
`--json` prints the matching status. Each tick synchronously reads fresh
status before checking the deadline, so a scan may overrun the overall timeout;
lock acquisition and the probe are each bounded separately by `health_timeout`.
Health checks use `health`, falling back to `ready`; no command means no probe. Unhealthy services are not
restarted automatically.

For autostart, `new --services`, profile services, and orchestration spawn/restart
`--services` select the dependency-closed plan. Reserved `on_start` services slots
place it without broadening selection. Slots may name disjoint `services: [names]`
subsets; at most one bare slot starts the remainder. With only subset slots,
unplaced services keep the default before-agents position (last without agents).
Dependencies start with dependents even when placed later; slots after a detach
boundary run detached. Profiles retain service slots like agents. Only stepless
on_start services stages are slots; stages with steps/chains remain ordinary work
and obey profile stage selection. Slots reject network/nonempty mounts (elevate
service prepare instead). Multiple slots get separate services#N status rows.
Old container plans without dependency metadata run all selected services and
prepare work rather than partitioning.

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

## Table of contents

- [Setup & host (`setup`, `init`, `apply`, `doctor`, `base`, `registry`, `display`)](#setup--host)
- [Default agent runner (`agent use|show`)](#default-agent-runner)
- [LiteLLM proxy (`litellm up|down|status|login|logout|logs`)](#litellm-proxy)
- [Remote SSH (`remote ssh`)](#remote-ssh)
- [Web dashboard (`remote web`, `serve`)](#web-dashboard)
- [Config (`config show|validate|init|edit|migrate`)](#config)
- [Create & lifecycle (`new`, `start`, `stop`, `restart`, `destroy`, `autostart run|status|cancel`)](#create--lifecycle)
- [Inspect (`ls`, `dashboard`, `job`, `disk-usage`, `prune`)](#inspect)
- [Enter & run (`shell`, `console`, `tmux`, `exec`)](#enter--run)
- [Git bridge (`git fetch|checkout|pull|push|merge|diff|retarget`)](#git-bridge)
- [PR publishing (`pr`)](#pr-publishing)
- [PR review outbox (`review apply|resolve`)](#pr-review-outbox)
- [Issue management outbox (`issue apply|resolve`)](#issue-management-outbox)
- [Unified outbox (`outbox`, `outbox ls|show|drop|clear|apply`)](#unified-outbox)
- [Branch placement (`branch`)](#branch-placement)
- [Submodules (`submodule pr`)](#submodules)
- [Orchestration grants (`orchestrate grant|revoke|show|ls|profile save`)](#orchestration-grants)
- [Network (`net strict|loose|refresh|status|unregister|install|migrate`, `net egress ls|add|rm|export`)](#network)
- [Accounts (`account ls|use|park|rm`, `account group …`)](#accounts)
- [GUI (`ide`, `chrome`, `firefox`, `browser`, `apps ls`, `apps run`, `exec --detach`)](#gui)
- [Cache pools (`pool`)](#cache-pools)
- [Mounts (`mount`, `unmount`)](#mounts)
- [Snapshots (`snapshot create|restore|ls|delete`)](#snapshots)

## Setup & host

These mutate host-level Incus state or take minutes — don't run them
speculatively.

| Command | What it does |
|---|---|
| `jailbee setup [--yes] [--status] [--only completions\|timer\|skills] [--shell bash\|zsh\|fish]` | Per-*machine* post-install steps, the counterpart to the per-repo `jailbee init`: completion scripts for `jailbee` and `jb`, the `jailbee-net-refresh` user timer, and — when `install_host_skills: true` is set in `~/.config/jailbee/global.yaml` (host-level, default `false`) — the bundled jailbee skills for every skill-capable agent found on the host (`claude`, `codex`, `gemini`, `opencode`), each into its own skills directory (`~/.claude/skills`, `~/.codex/skills`, …). Interactive by default (one question per step, defaulting to yes for a missing step and no for an installed one); `--yes` asks nothing and never edits a shell rc; `--status` reports each step's state and installs nothing (the only view showing all three, since `jailbee doctor` omits the timer). `--status` and `--yes` contradict each other and are rejected together. Idempotent — re-run after upgrading jailbee. Needs no repo config, so it works from any directory. On a terminal, `jailbee ls` and `jailbee dashboard` offer to run this when steps are missing, once; `jailbee new` / `jailbee shell` only print the same notice. Does **not** touch host prerequisites (Incus, firewall, UID delegation): `jailbee doctor` reports those. |
| `jailbee init` | First-time setup: create per-repo Incus profiles, egress ACL, the `jailbee-loose` bridge, shared dirs; install the `jailbee-net-refresh` user timer. Errors if profiles already exist. |
| `jailbee apply [-y] [--no-restart]` | Re-push current config (profiles, ACL, `/etc/hosts`, dockerd proxy) to running containers. Replaces the old `jailbee init --reapply`. Idempotent; prompts to restart containers if profiles changed (`-y` to skip prompt, `--no-restart` to never restart). |
| `jailbee base build [--docker-from CONTAINER] [--no-docker-seed] [--keep-seed]` | Build the golden from `install.d/` snippets. 10–15 min, one-time (re-run after changing `golden.*` or snippets). Runs on `defaults.storage_pool` (else the default profile's root pool). On btrfs the golden is a stopped instance `<alias>--golden` that `jailbee new` copies with `incus copy`; on other drivers it is a published image `<alias>`. One version only: a rebuild replaces it and removes dated archives. If configured, Docker images seed after promotion; seed failure warns but does not change build exit status or undo the plain golden. `--no-docker-seed` skips once; `--docker-from` selects an existing running source; `--keep-seed` retains the temporary source container. |
| `jailbee base seed [--docker-from CONTAINER] [--keep-seed]` | Seed Docker images into the current golden without rebuilding. The default temporary `docker-seed` source is deleted afterward unless `--keep-seed`; `--docker-from` uses an existing running container. Refuses shared goldens. Preflight failure exits 2; a seed failure exits 1. |
| `jailbee base prune [--all] [--days N] [--yes-to-all]` | Remove dated golden-image archives (`<alias>-YYYY-MM-DD`) left by jailbee before 1.7.5 (builds now remove them, so normally nothing to prune). Lists all candidates up front and confirms once — a single batch confirmation, not per-archive — printing the total count + size before prompting. The live base image is always kept; archives currently in use by a container are skipped (batch continues, exit 0). `--all` prunes archives for every registered repo, not just the current one. `--days N` limits removal to archives older than N days (omitted: every dated archive is a candidate). `--yes-to-all` skips the confirmation prompt entirely. |
| `jailbee base usage [--all]` | Show disk usage of golden base images: each live base (image or golden instance) and any leftover dated archive with its size, a per-repo subtotal, a prunable figure (archives only, i.e. what `jailbee base prune` would reclaim), a grand total, and the latest Docker-seed result in the `DOCKER` column. `--all` includes every registered repo, not just the current one. |
| `jailbee doctor` | Host- and repo-level diagnostics: Incus running, bridges, `uid delegation` (the `/etc/subuid` + `/etc/subgid` lines `raw.idmap` needs — without them containers are created but stay `STOPPED`), `network <bridge> reachability` (probes each bridge's DHCP lease, DNS and egress from a running container, to tell a host firewall's three missing openings apart; silent when no container runs on that bridge), keyring limits, registry mirror, registry cache integrity (every digest-keyed cache entry hashed against its digest — minutes on a large cache, with live progress; Ctrl+C skips just that row, which then shows SKIPPED and does not fail doctor), GitHub token perms, agent setup, port forwards, the `jailbee setup` steps (`shell completions`, `agent skills (host)`), and `upgrade actions` — whether this repo still owes a `jailbee base build` / `jailbee apply` after a jailbee upgrade. Exits non-zero if any check fails, a pending upgrade action included. Not purely read-only: the first run in a repo inserts that repo's upgrade-watermark row. |
| `jailbee registry up [--recreate]\|down\|status\|verify [--purge]` | Control the Incus-hosted Docker registry mirror (rpardini proxy; caches all upstreams). `up` is idempotent and self-repairing: if an earlier provisioning run died partway (a network drop during `apt-get install`), it reinstalls the proxy rather than failing forever. `--recreate` deletes and rebuilds the container for damage reinstalling can't fix; the host-side cache and CA survive. `status`: `running`/`stopped`/`degraded`/`missing`. `verify` checks cached blobs/manifests against their digests and removes corrupt ones on confirmation (`--purge`: without asking) — the fix when a pull fails with `unexpected commit digest`. Host-only: the container has no `jailbee`. |
| `jailbee display up [--recreate]\|down\|status\|attach [name]` | Shared RDP display for GUI apps launched over remote SSH. `up` provisions the `jailbee-display` container (weston) and prints how to connect; `down` stops it and revokes SSH forwarding to it; `--recreate` rebuilds it. Only meaningful with `remote.ssh.rdp: true`. `up` and `down` are host-only (the container has no `jailbee`); `status` also works over remote SSH. `attach` (host only) attaches the host's Wayland display to a running container, for GUI apps started from a shell; the GUI launchers do it themselves (see `gui.wayland` in `docs/config.md`). On a Linux laptop or a Mac (Cocoa-Way), `waypipe ssh` gives native windows instead (on by default via `remote.ssh.waypipe`; titles carry a `[<container>] ` prefix); see `docs/remote-gui.md`. |
| `jailbee version` / `jailbee --version` | Print package version plus source commit when known, e.g. `1.8.9 (abc1234)` or `1.8.9 (abc1234-dirty)` for uncommitted source changes. Editable installs read their checkout; wheels retain build-time identity; containers report the staged host code, not their repo HEAD. Without build info, print just the version. |

## Default agent runner

| Command | What it does |
|---|---|
| `jailbee agent use [PROFILE[/MODEL]] [--clear]` | Write `agents.default_runner` to the repo's host-local config (`claude/opus` = plain Claude, other profile = `claude-jb` on it; model optional), validated against the LiteLLM config, then resync `claude-jb`'s default profile in running containers. `--clear` removes it. Allowed in a restricted remote SSH session. |
| `jailbee agent use [PROFILE[/MODEL]] --container NAME [--clear]` | Set or remove one container's own runner label (outranks the repo default at its next autostart; running sessions untouched). Without an argument the picker starts with a "repo default" row. |
| `jailbee agent open [NAME] [--agent claude\|claude-jb] [--resume SESSION_ID]` | Start the effective agent, or the `--agent` runner, in a new tmux window of a running container; `--resume` reopens that session. |
| `jailbee agent restart [NAME] [SESSION_ID] [--choose] [--agent AGENT] [--profile PROFILE] [--model TIER] [--resume/--fresh] [--yes]` | With options, choose a runner and resume the conversation or start fresh; missing choices are prompted. Without options, close a live Claude session and start a fresh conversation in the same container with its recorded runner profile and recoverable model. Unchanged explicit model IDs stay verbatim. Built-in aliases stay verbatim when the first and latest response models match the alias's family; a switch keeps the launch context suffix. A same-family switch before the first response cannot be detected for aliases. If the bounded transcript prefix cannot establish a baseline, the latest observed model is used. Without a recorded model, plain Claude uses its default. Confirms by default (including on dashboard prompt channels); local scripts pass `NAME`, `SESSION_ID`, `--agent`, `--profile` (only for `claude-jb`), `--model` (a tier, optionally with `[1m]`, or `default`), `--resume` or `--fresh`, and `--yes`; omitted values use destructive pickers even for one candidate. Closed sessions and launches whose runner cannot be recovered safely are refused without closing anything. Restarts launch from the repository root; if the transcript belongs to another directory, use `--fresh` instead of `--resume`. Does not change container defaults. Exit codes: `0` success, `1` declined, `2` missing or invalid arguments, `3` container not running, `4` no live session, `5` runner or resume unavailable, `6` no tmux pane, `9` unknown launcher or restart failed. |
| `jailbee agent close [NAME] [SESSION_ID]` | Close a live agent session: kills its tmux window, so the agent process ends; the transcript stays readable. Destructive, so a missing name or session is always asked for in a picker (even with one candidate), and a session picked that way is confirmed (default no) before it is closed. Exit codes: 0 closed, 2 missing value off a terminal, 3 stopped container, 4 no live session, 6 no tmux window for the session, 9 tmux error. |
| `jailbee agent say [NAME] [TEXT] [--session ID]` | Send a user turn to a live Claude tmux session; use `-` as TEXT to read stdin. If Claude is waiting at a terminal dialog, sending is refused with `waiting_at_dialog` and `The agent is waiting at a dialog in the terminal; answer it there first.` No paste or Enter is sent, and the command exits nonzero. Busy Claude queues the turn. A paste joins real text already typed in the terminal, while Claude replaces its ghost suggestion. |
| `jailbee agent show` | Effective default runner and its source (`local`/`repo`/`global`/`legacy`); lists containers whose own runner label overrides it. Host-only. |

## LiteLLM proxy

Host commands for the dedicated `jailbee-litellm` Incus proxy. Several ChatGPT
accounts and API-key providers are supported. Setup,
security and the `claude-jb` wrapper are described in [LiteLLM](../../../litellm.md).

| Command | What it does |
|---|---|
| `jailbee litellm up [--reinstall]` | Create/repair the proxy, render the configuration, and start it. An account stays stopped only when a mapped subscription route needs a login it lacks (ChatGPT or xAI), until `login` and a second `up`. `--reinstall` forces package installation. Requires `litellm.enabled: true` in the host's `global.yaml`. |
| `jailbee litellm down [--purge]` | Stop the proxy; the container and its state volume (logins, settings) are kept. `--purge` deletes both. Run `jailbee apply` per repo afterward. |
| `jailbee litellm up --recreate` | Delete the proxy container and build it again (e.g. on another storage pool); the state volume is kept. |
| `jailbee litellm status` | Show container, IP, version, and per account the service health and login presence; nonzero when absent or unhealthy. |
| `jailbee litellm ls` | List profiles as `claude-jb` uses them (default profile, autostart, aliases, per tier route/model/effort/context window), globally and for each repo with a LiteLLM override. Read-only; allowed over remote SSH in the default commands mode, but refused when `remote.ssh.excluded_repos` is set (it lists every repo). |
| `jailbee litellm login [ACCOUNT] [--provider chatgpt\|xai]` | Login for an account in `litellm.accounts` (`ACCOUNT` is asked for on a terminal when omitted and there is more than one; exit 2 without one — pass it): ChatGPT by device code, xAI in the host's browser. `--provider` is optional while the account's routes need one kind. |
| `jailbee litellm logout [ACCOUNT] [--provider chatgpt\|xai]` | Delete that account's token for the provider in the proxy's state volume (the proxy must be running). |
| `jailbee litellm logs [ACCOUNT] [-f]` | Show the instance's last 200 journal lines; optionally follow. |

In a dev container, `claude-jb [-P NAME] [-C SIZE] [Claude Code args…]` selects
the gateway (`-P` is `--profile`). Plain `claude` remains native. A name that is
not a profile lists every profile and its window instead of starting. `-C`/`--context SIZE` (`272k`, `1m`, a
token count, `max`, `default`) sets the session's context window up to the profile's
`max_context_window` ceiling (1,050,000 for the built-in codex routes) (the built-in
default is also 1,050,000, so `-C 272k` opts down; a window above the
default can use more quota or billing, depending on the provider); lowercase `-c` is Claude's `--continue`. `claude-jb --help` lists these
options and the profiles, then Claude's help. Profile selection: flag, then
`JAILBEE_LITELLM_PROFILE`, then `default_profile` (`codex`; the repo's
host-local `litellm:` override may change it for that repo's containers).
Overrides are edited on the host (`jailbee config edit --local`) and take effect
with `jailbee apply`, which reloads route and profile changes into the running proxy and restarts an
instance only for secrets, `extra` outside its `model_list`, settings or an unconfirmed reload
(`--no-restart` defers only the restarts). By default, a generated tier-to-backend
model map precedes the profile's `instructions` in the appended system prompt;
your own `--append-system-prompt[-file]` is merged after them. Set a route's
`description` to describe its strengths and intended use in the map, or set
`model_map: false` on a profile to disable the map while keeping instructions.
If the combined text exceeds 64 KiB, JailBee warns and drops descriptions;
if it still does not fit, it omits the map and preserves instructions. Changes
reach new sessions after `jailbee apply`. `litellm.autostart` starts the Claude
autostart window with `claude-jb`.

## Remote SSH

The optional SSH service runs as a systemd user unit and exposes JailBee, not
a host shell. Install the `jailbee[ssh]` extra separately; neither package
installation nor `jailbee setup` enables the service.

| Command | What it does |
|---|---|
| `jb remote ssh enable` | Check for the optional dependency and installed `jailbee` executable, create/preserve the private Ed25519 host key and authorized-key file, install the user unit, and enable/start it. An empty authorized-key file admits nobody. |
| `jb remote ssh disable` | Stop and disable the unit. Leaves global config, client keys and host key intact. |
| `jb remote ssh restart` | Restart an installed unit. Required after changing `remote.ssh.listen` or `.port`; active sessions close. |
| `jb remote ssh status` | Print installed/enabled/active state, configured listener, enabled entry points, authorized-key count and each problem. Missing/disabled/inactive and no authorized keys are informational; invalid global config or an unsafe/missing host key exits nonzero. |
| `jb remote ssh serve [--listen ADDR] [--port N] [--dashboard\|--no-dashboard] [--console\|--no-console] [--exec\|--no-exec] [--commands disabled\|allowlist\|full] [--allow CMD]... [--restrict-host\|--no-restrict-host] [--files\|--no-files]` | Run the same listener in the foreground for diagnostics. Stop the unit or use another port first. Prints the listening address, host key fingerprint and a connect example on startup. Every flag is a one-off override of `remote.ssh` for this run only — unset flags keep following `global.yaml`, nothing is ever written there, and the systemd unit's `ExecStart` never passes any of them. `--allow`, given at least once, REPLACES `commands.allow` rather than appending to it. The merged result is validated exactly like `global.yaml`; an invalid combination fails cleanly. `--files` turns on `sftp`/`scp` into a container's repo directory for this run (see Security → File transfer); the persistent setting is `remote.ssh.files` in `global.yaml` (unset, it follows `commands.mode`: on with `full`, off otherwise), and changing it needs `jb remote ssh restart`. |
| `jb remote ssh key add [PATH\|-]` | Read one plain OpenSSH public key — from `PATH`, from stdin with `-`, or pasted at a prompt (no argument, terminal) / piped stdin (no argument, no terminal) — reject options/certificates/duplicates, add atomically, and print `<fingerprint>  <algorithm>  <comment>`. |
| `jb remote ssh key ls` | Print one line per authorized key in the same stable format. Works without starting the service. |
| `jb remote ssh key rm [SHA256:FINGERPRINT]` | Atomically remove the exact full fingerprint. New connections see the change immediately; an existing authenticated connection remains open. |

Uploads and file resizes through `sftp` and `scp` default to a 64 GiB per-file
limit. Set `remote.ssh.max_file_size` (integer bytes) in the host's
`~/.config/jailbee/global.yaml`; new transfer channels read it without a restart.
If the client only reports `Failure`, check the SSH service journal for
`reason='file too large'`.

The fixed username is `jailbee`. At the default loopback listener, client
grammar is exactly:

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

A commandless login prints help listing enabled forms and allowed command paths and exits
zero by default. `remote.ssh.default_entrypoint` in the host's `global.yaml`
can select `dashboard` or `console` instead (the selected entry point must be
enabled). Explicit `help` always prints the list. `dashboard` and the
restricted console require a PTY. One-shot commands
do not require one at the SSH layer, though a selected JailBee command may.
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

Text this server writes itself (help, rejections) is CRLF-terminated whenever a PTY
was negotiated, LF otherwise; JailBee child command output is unaffected.

The console either takes `--repo PREFIX`, or shows an arrow-key menu of live
registered repos (skipped, starting directly, when exactly one is
registered); Esc, Ctrl-C and Ctrl-D all cancel the menu, exiting the console
cleanly at startup. Local commands are `repos`, `use [PREFIX]` (bare `use`
reopens the menu), `dashboard` (listed only when enabled), `help`, and
`exit`/EOF, rendered by `help` as a Rich panel styled like `jb --help`. In
`full` mode `help` then runs the real `python -m jailbee --help`; in
`allowlist` mode it renders a second panel with each allowed command's own
short help instead; in `disabled` mode it prints a one-line note. Other input
is parsed as
a JailBee argv, checked against the same command policy as one-shot
execution, run, and returned to the prompt; tab completion covers local
commands, allowed JailBee command paths word by word, and repo prefixes after
`use`. There are no pipes, redirections, shell operators, glob/variable/command
expansion, aliases or executable lookup — the shell kind of alias, not to be
confused with the JailBee command aliases below.

Policy lives only in host-global `remote.ssh`. Defaults are
`127.0.0.1:8022`, with dashboard, console and one-shot execution enabled,
`commands.mode: full`, and host restrictions on. Entry-point switches are
separate from command policy: `exec: false` disables one-shot execution and `repos`, not console navigation.
`commands.mode: disabled` blocks dashboard actions that run commands, while
dashboard navigation and console-local navigation remain available. An
allowlist names exact public leaves (`git pull`, not `git`); in restricted
sessions, `full` admits classified public leaves and newly added or unclassified
commands fail closed. With `restrict_host: false` and no inherited restricted
session marker, `full` admits public leaves including future ones except
reserved routes and hidden internal commands. All authorized keys share the
same policy and every registered repo. Treat the dashboard and broadly
configured command access as host-capable access, not a read-only view.

In every mode, `full` included, a remote command may not set a path-typed
option or argument (`--config`, `net refresh --repo`, ...) nor `new --mount`;
the command's own parser decides, so `-c/path`, `--config=/path` and `-bm`
are refused too. The remote dashboard has no config editor (`e`/`E`), no diff
pager and no GUI app launches. The git bridge moves refs only: `git checkout`, host
`branch`, `git pull` into the checked-out branch or with `--checkout` and a
`git fetch` moving the checked-out branch are refused (pull `--into` / fetch
`--as` another branch instead), a submodule new in the container is skipped
with a warning rather than cloned into the host tree,
`shell`/`tmux`/`exec` and the GUI launchers refuse a mount-mode container
(it shares the host's working tree), and a branch-autostart privilege widening is refused even with `--yes`.
Host-management commands — `config edit`/`init`/`migrate`, `remote ...`, `setup`,
`init`, `apply`, `base build`/`prune`, `net migrate`/`refresh`,
`net loose`, `net egress add`, `registry up`/`down`, `display up`/`down`/`attach`,
`litellm up`/`down`/`login`/`logout`/`logs`, writing `account` commands,
`mount`, `port to-container`, `gui`/`ide`/browsers/`apps run` — are refused
in every mode, `full` and allowlists included (except that `ide`, the browsers and `apps run`
are permitted when `remote.ssh.rdp` is on (they draw on the shared display) or inside a `waypipe ssh` session with `remote.ssh.waypipe` on (native windows); `net loose`, `new --net loose` and container-scope `net egress add` are permitted when `remote.ssh.network` is on; `mount` is permitted when `remote.ssh.mount_roots` or `remote.ssh.mounts` unlocks it); the startup log names any
allowlisted one. Publishing (`pr`, `submodule pr`, `review apply`, `issue
apply`, `outbox apply`) stays allowed but refuses `--yes`, and `pr push --web`/`pr open` are
refused as host browsers. `remote.ssh.restrict_host: false` (or `serve
--no-restrict-host`) lifts these host restrictions; credential-group `--force`
remains refused remotely. `account group set` and `use` have their own
`remote.ssh.credential_groups` unlock (default `false`) while restrictions apply.
A server started from inside a restricted session stays restricted regardless.

A hidden top-level spelling that is a byte-identical alias of a public leaf
(`merge` → `git merge`, `pull` → `git pull`, `push` → `git push`, `fetch` →
`git fetch`, `checkout` → `git checkout`, `retarget` → `git retarget`, `diff`
→ `git diff`, `egress ...` → `net egress ...`) is
policy-checked against its canonical public leaf: allowing `git merge` also
allows `merge`, and `full` allows every one of these. A hidden command with no
such public twin — `_remote-console` and the internal `_*-worker` commands — stays unknown to both the console and one-shot exec
regardless of mode, and is never a valid `commands.allow` entry.

A public *group*'s own help — the bare group path, or that path plus
`--help`/`-h` — is permitted on its own: `full` allows it outright, and
`allowlist` allows it whenever some allowed leaf lies under that group (`git`
is allowed if `git pull` is; `net` is not, on the same allowlist). The bare
top-level `--help`/`-h` works the same way, allowed whenever any command is
reachable at all. This never applies to a group that would run an action
instead of printing help when invoked bare — only that group's `--help` form
counts then — though no group in this codebase currently does that.

A command name matching nothing at all, at any visibility, is not rejected by
the console or one-shot exec themselves (outside `disabled` mode): it is run
through to `jailbee`, which reports its own "No such command" error with
suggestions, in its own style, instead of a generic router message.

## Web dashboard

Host-side only; included in every install. Full guide: `docs/web-dashboard.md`.
The browser tab shows a nonzero notification count first, then the current view's
most specific title and parent context, with JailBee last. While a title loads,
or on the lock screen, it uses safe context or JailBee rather than an old title.

Actions follow `remote.web.commands.mode`, which defaults to `full` as for SSH;
`disabled` hides them. With `remote.web.auth.enabled: false` (no login), unset
`commands` and `orchestration` default to `disabled`/`off` instead; explicit
values are honoured. Change the policy in host-global configuration, then
restart the web server. Chat follows the same switch unless `agent_chat`
explicitly overrides it.
The server builds policy-filtered card, container, repository and global menus;
there is no browser command line. Right-click or the card menu opens container
actions. Shift/Ctrl-click or long-press enters bulk selection; Escape closes an
open menu or dialog first, otherwise it clears selection.
Selected cards show a check circle and primary outline, including in families;
unselected cards show empty circles during selection. The bottom bar retains its
shared actions between updates and offers only verbs permitted for every selected
container: up to two Start/Restart/Stop controls in that priority and a More menu
for the rest, with Destroy last and dangerous. Eligibility changes (including
alias, network, outbox, host-bound commits and mount mode) refresh shared actions;
reconnect retries the current selection even with unchanged rows.
While the browser or the web server has lost the current state, the dashboard
shows the last known values with a notice and dashed cards. Actions are disabled
and refused by the server until current state arrives; they are never replayed.

The ⋮ menu button carries action state (a running ring, a dot for the most
severe unread state), and the menu itself is the notification list: rows grouped
under Needs you (questions, waiting agents, unacknowledged failures, a refusal),
Running and Recent, then a collapsed Archive with Clear archive. Shortcuts, quota
and the Notifications heading (with Dismiss all) stay pinned; only the list
scrolls. The global Notifications action opens the menu there. Each row shows
Stop and × whenever they apply and its one other action (Answer, Open or Show
log) as an icon, or several in a per-row ⋮ menu: at most three buttons. Clicking
a row performs its primary action: question rows open the answer dialog
(`Answer: …` accessible name), session rows the transcript (`Open: …`). × never
destroys work: it archives a question or waiting agent (still answerable, no
longer attention, not pushed again), acknowledges a failure into the archive and
removes finished work with nothing to acknowledge. Missing controls reserve no
empty slots; the remaining controls sit at the row's right edge. Notification rows show
relative creation times (actions: start while running, completion when finished),
a local date after one day and exact local time on hover. Missing timestamps are
omitted; toasts stay timestamp-free.
Panels fill the viewport height except for a visible reader composer.
One shared context tree groups container actions under Agent, Git & PR, Network
and Lifecycle after quick-access chips. Ordinary card menus omit ancestors;
title-bar and card nested menus retain Repository and Global below a
separator; the reader has a separate session action list without ancestors. Repository menus end with Global.
Accounts and Notifications occur only at global level, as do Stop all and Resume. Quick settings
stay above the hierarchy. The conversation reader keeps the current container's actions on its floating card, or in the title bar when the card is disabled.
Repository Egress opens a read-only scoped rules panel. Repository Configure →
Outbox (`o`) opens the repository Outbox dialog; container Outbox (`o`) and
Mounts (`m`) open their dialogs. Credential group uses the
command's group picker when the remote policy permits it; refused rows keep their
reason. Ctrl+K (Cmd+K on macOS) opens the current container's menu when the target is unambiguous. In the reader, it works from the draft and restores the draft selection on dismissal. With no unique container, it opens Quick settings.
The card grid is one tab stop: j/k follow reading order and arrows go to the nearest card or
repository heading (Up/Down/j/k also from a link or button inside a card), Tab enters the
focused card's controls, Shift+Enter opens its session, Enter opens the focused menu (the bulk menu while containers are
marked), a menu letter is Enter plus that letter, Escape returns to the card, then cancels selection, then clears focus, and
? opens shortcut help everywhere. Menu keycaps are case-sensitive terminal keys;
arrows/Enter work too and Escape steps back then closes. Dialogs retain keyboard ownership. Every breadcrumb level lists siblings, highlights the
current destination and shows its own menu without ancestors. Repository and
container popups start with Open view; legacy `?details=<name>` links redirect
to the container view, preserving the section when supplied; the container popup then shows its current
container's row (its submenu pins the full card above the container actions; the popup has no action
rows), then Orchestrator or Child containers when applicable (including stopped
children), followed by Other containers without repeats. On phones the repository
and session triggers are icon-only; the container trigger keeps its short name.
Menu category headings share the logo menu's heading style. Repository menus
list all repositories in the menu order, without a recent cap or More row. The
logo lists Dashboard and global actions, plus repositories only on the front
page; the repository breadcrumb lists Open repository view, an Actions submenu
(the repository actions under their section headings; flyout on desktop, Back
on narrow/touch), then all repositories with the current one marked. Action
keys still work from the top of the container and repository popups. Each
repository opens a submenu:
Open repository view, all its containers as rows in the menu order, then
New container…. Back or Escape returns to the list; the whole popup scrolls.
**New container…** asks for the new branch and its base in one form. The
repository's default branch is prefilled; pick a host branch or type another
name. **Create** starts background creation with the configured autostart
defaults. A refusal keeps both inputs and shows the reason in the form.
The menu order (repositories and containers, Other containers included) is most
recently used first: web views opened and dashboard actions started on a
container or repository, recorded per host user so every
device agrees. Settings → Menu order (per browser) offers Recently used
(default), Agent activity and Name; unused items follow by agent activity, then
name.
Other containers excludes the current container and any cards already shown in
a family section. Session popups
put actions before siblings. Session surfaces share the
server's order: Restart session, Restart as…, Close session…, Jump to…,
Jump to end, Recent sessions. Restart as… chooses the runner, its LiteLLM
profile if applicable, model tier and conversation mode (Resume by default).
Close from the session breadcrumb asks for confirmation. Container-level
restart actions target the current session in a reader for the same container;
otherwise the CLI resolves or prompts for the session. Titles in session menus
and Recent sessions clamp to two lines and keep their full tooltip. Inside the quick menu,
1–4 open the logo, repository, container and session popups when present; outside
it digits are unbound. Sessions has key `e`. Remove repo… in the web repository
menu runs `repo rm` with its existing command confirmation and refusals.
Container labels throughout both dashboards omit the repository prefix, keeping
aliases as `alias (short-name)`; cross-repository surfaces qualify ambiguous
labels as `repo/short`. Full names remain in tooltips/details and routes;
quoted commands and paths keep their literal identities.
Notification details are clamped to two lines with the full tooltip. New
notifications selected in Settings > Notifications > Toast appear once, sharing
the action stack (at most three) on the web. Questions, waiting agents, failed
actions and agent messages default on; successful actions, child reports and
cache cooling default off. The independent Desktop column controls browser/push
notifications and requires the Browser notifications master switch. A push
close is sent to every device that was sent the alert, even if it has not shown
it yet. A cache-cooling push arriving after the cache expires is dropped.
Toast choices work without HTTPS or browser notification support; the
Notifications list keeps every type regardless of either column. Every toast expires after 10 seconds by default (Settings → Notifications → Toast duration: 5, 10, 20 s or until dismissed; per device),
pausing while hovered or focused and resuming with its remaining time. A web
background action still running after one second shows one toast in its
initiating tab. A visible toast becomes the result in place if that result type
is enabled. Open navigates to the target. The ⋮ menu open at its notifications or
the already visible target suppresses web notification toasts; the terminal
dashboard suppresses them while its notification panel is open. Existing feeds
do not replay on connection. Cards keep live PR/session links, direct-action
parts and a nested full menu. Links and chosen commands close the enclosing popup
without stealing the selected target.
Commands ask their own confirmations and missing values
through the prompt-channel dialog; Answer, Cancel and Later mean answer, abort
and leave pending on this tab. The first answer across dashboards wins. Critical
actions (`merge`, `git push --merge`, `git pull`, `pr push`) open in an expanded
dialog with inline command questions. Output actions (`git diff`, `mem`, `job log`,
`service logs`, `outbox browse`, snapshot/service listings and autostart status)
also open expanded. The Memory limit entry retains its CLI picker. Running job logs follow live;
service selection uses the command's question. ANSI colours use theme tokens,
diffs are highlighted, and the Outbox dialog supports previews, marking,
revision-pinned publication and deletion, and Sent links. It reloads idle listings
at a slower fallback interval, not on every snapshot. Continue in
background leaves work running in the state service, even after the browser
disconnects, and defers a visible question only in this tab.
E-ink suppresses completion notices and live output repaint, with a new-output
notice instead. Accounts is read-only. Container egress add requires `network`,
remove does not widen access, and repository rules stay read-only. Mount and
orchestration widening requires its unlock; mounts also support exact permitted
`mount_roots`. Reading the Mounts overview follows `ls` (mount inventory) policy,
not the mount-widening unlock. Independently allowed unmount/revoke actions remain available.
More groups snapshots, services, mounts, orchestration and autostart; their missing
values use CLI questions. Per-container Agent is available when allowed, while
Credential group permits only `account group set` and `account group use`
with `remote.web.credential_groups: true` (default `false`) and full or explicit
allowlist permission. SSH uses `remote.ssh.credential_groups`. Repository
exclusions still refuse both, and `--force` is always refused remotely, even
without host restrictions. The unlock exposes any host group's login read-write
to containers, and reconciliation can delete a login. Other account mutations
remain host-only. Shell, tmux, IDE, browser,
app launches, config editors and host-browser PR opening remain terminal-only.

HTTP(S) links open in a new tab. In an attributed transcript, path links and
path-like inline code open container files in a drawer. Relative paths use the
session working directory; absolute and `~/` paths work too. Markdown file links
resolve relative to that file's folder. Line targets include `#L42`, `#L42-L50`,
`:42` and `:42:7` (column ignored). **Files** (container menu or page) on a running container opens a
folder browser at its checkout; the drawer can be minimized or maximized, opens
maximized on phones, and browser Back traverses opened files. The path and
controls stay visible while scrolling. **Open in new tab** keeps the drawer open
and preserves the current file, Markdown mode and cited lines. Modifier-click or
middle-click a file or folder link to open it directly in another tab. Folders
and files share one path header: use the visible ancestor link or the … menu for earlier
folders. The current name is plain text. With a file open, use Previous file and
Next file, Left and Right (outside editing and text selection), or swipe an
image on a phone. The position counts visible files in listing order and stepping
replaces the current file URL without wrapping. Markdown supports
rendered and source views. Text and code follow the reading width, with hanging
wraps and aligned line numbers; line-range links still highlight and reveal the
source. In e-ink mode the drawer and full-page file reader share the transcript's
page step, margin taps and `n`/`m` or PageUp/PageDown shortcuts. PDFs preview inline
where the browser supports them, otherwise offer Open in a new tab and Download;
PDFs preview up to 50 MiB rather than the text view limit. Other large or binary
files can be downloaded within the download limit; the browser streams them to disk.

`remote.web.files` is host-global: `enabled` defaults to true, `max_view_mib` to
2, `max_download_mib` to 2048 and `max_dir_entries` to 2000. Limits are positive;
the download limit must be at least the view limit. Legacy booleans are accepted
with a deprecation warning and map to `files.enabled` with default limits.
Restart the web server after changes. Disabling it removes file links and makes endpoints return 404. Reads use
the container user, existing web authentication and repository scope, and never
start stopped containers. The full guide covers listing, security and navigation.
The transcript reader can message its live Claude session when
`remote.web.agent_chat` is enabled. Unset, it follows `commands.mode` and is on
under the default web policy; explicit true or false overrides it. Messages use the same tmux paste
boundary as `jailbee agent say`, including multi-line text and busy sessions.
The composer field starts at one row, grows to six rows, then scrolls inside;
deleting text shrinks it. Enter sends and Shift+Enter adds a line. There is no
insert-newline button; the phone keyboard Enter key is labelled Send. In answer-section free text,
Enter advances through questions; the last-question forward control becomes Send
and requires two activations to submit completed answers. Note and discard are grouped on the
left, previous and next on the right. Enter does not send during IME composition.
Chat availability retains its last known value across resubscriptions and
reconnects while a background probe updates it (the server retains up to 512
recently checked sessions). Checks under one second leave Send unchanged. Longer
checks, known unavailability and browser disconnects show a disabled error-toned
Send icon with the reason in its tooltip, never beneath the field. Hover, keyboard
focus or a touch tap shows the reason; Escape, blur or an outside tap closes it.
The message and answer Send controls stay icon-only. Every send still rechecks
availability, including during the visual grace period. When chat is opted out, send controls are hidden. The full-width footer aligns its
contents with the transcript column and respects the safe-area inset. A failed send
turns Send into an error-styled retry control without changing layout; hover or focus
on fine pointers exposes the reason. A touch tap opens a reason dialog with Retry
and Close without sending; mouse or keyboard activation retries. Editing text or a successful
send clears the error. The previous status line is removed.
Collapsed, it leaves only a floating edit icon with a pending-question badge with no bar or status row; expand
to see unavailability reasons or a still-fresh send result (five seconds).
The composer starts collapsed on mobile and
expanded on desktop, remembers explicit show/hide choices on the device, and
preserves its draft when hidden. The answer sheet and message field are exclusive
modes in the same card. Write message switches to the field; the pending-question
button switches back, retaining drafts. Sending from either mode combines included
answers first, then a blank line and the message draft, with attachments. The
answers chip removes them from that send without discarding the answer draft. Message mode includes only edited answers/notes or a set explicitly opened since arrival; unseen questions never join automatically. Untouched recommendations show **+ add answers to N questions**, opening answers for review. Sending only answers with an empty message field requires two activations.
Partial answers require a second activation after a warning, visible on touch without focus; edits or five seconds disarm it. The answer preview lists attachment names and sizes; disabled Send explains validation and size failures. An active input-method composition counts as a draft. Clearing a deferred draft by hand keeps message mode; successful delivery can reveal deferred questions. After a successful free-message send, a new question set triggers return at the earliest unanswered question, including an older skipped one; an update to the current set alone does not. After an answer delivery, a surviving set focuses its answer; otherwise the message field takes focus, unless a dialog or outside control owns it.

Reader keyboard shortcuts: `j` opens Jump, `/` focuses the message field on fine-pointer devices, `.`
opens answers, and `?` opens the shortcut reference (also in quick settings).
In answers, option letters or arrow keys select, `y` accepts a yes recommendation,
Enter advances; on the last step, Enter or Send arms confirmation and a second activation sends. Escape, an answer change or five seconds disarms it. Shift+Enter goes back. Opening
answers focuses the selected or first option without interrupting text entry,
dialogs or controls outside the composer. Tab follows the sheet's normal control
order, including notes, discard and navigation; Tab from its last enabled control
or Shift+Tab from its first switches to the message field. Tab or Shift+Tab from
the message field focuses the selected answer without moving the transcript or
pausing follow. Escape leaves a text field or folds answers. In e-ink, `n`/`m` and
PageUp/PageDown turn pages; use arrows for options labelled `n` or `m`. Page
shortcuts do not run while typing, during composition, or over a dialog.

Delivery is confirmed when the ordinary user entry reaches the followed
transcript; Send shows a spinner while sending and waiting, with the phase in its tooltip and accessible name (static and dashed in e-ink). No separate Delivered status is shown in the composer. A send while Claude waits at a terminal dialog is refused with `waiting_at_dialog`
and the message `The agent is waiting at a dialog in the terminal; answer it there first.`
No paste or Enter is sent; the CLI exits nonzero. Claude queues sends while busy
and replaces its ghost suggestion; pasted text joins real text already typed in
the terminal.
Repository visibility applies, and the audit log records the message and device name.
`remote.ssh.agent_chat` separately gates the host command over SSH and is on by default because SSH commands default to full. The answer panel and composer share a viewport-wide footer aligned to the transcript column; programmatic text focus runs only for a fine primary pointer. Quick settings toggles dark and light in one tap (hidden under e-ink, which is chosen in Settings) and steps interface scale. Scale is a browser preference, independent of theme and not a YAML configuration field. The conversation context bar reflects the open session and updates live; details can maximize into a route that browser Back restores. A leading
`/` or `!` enters Claude command or shell mode; controls except newline/tab are
stripped before paste and auditing; text blank after stripping is refused.
A static ring around the activity indicator marks running Claude subagents; its
tooltip and accessible name give their count, while only the main agent's core pulses.
Open it for a compact list of running work and select a subagent to open its
transcript. Expand **Completed (N)** for work finished this turn. A foreground
subagent is no longer shown after a later human message or turn end. These
foreground and background retirement rules apply to unfinished rows only. Two
consecutive complete group snapshots spanning at least five seconds without a live
session mark hide all unfinished rows, on an existing or newly opened follow.
A failed gather interrupts that consecutive sequence, even if its error display
is coalesced with recovery. The confirmed clear persists until live evidence arrives
or a new follow starts; unknown or incomplete evidence alone never establishes exit.
Independently, unfinished background or resumed rows expire after 24 hours without
activity: an explicit resume counts as activity, and the session transcript supplies
the fallback when the child's last 4 MiB contain no timestamp.
Interrupted rows without a known completion time are dropped rather than shown as
finished.
A dashed ring outside it marks running Claude shells (background or
timeout-backgrounded Bash, Monitors, foreground Bash awaiting its result) and the
`shell` agent state; the tooltip counts subagents and shells separately. Select a
shell in the same list to reveal its transcript tool call, without changing
reader settings. If the call is unavailable, the row shows the command, status,
elapsed time and any known exit code. An exited session lists only finished shells.
Same-pane sends are serialized, not terminal typing. Transcript confirmation has
a bounded wait and resets on reconnect/reload, without cancelling in-flight sends.

Numbered questions open an answer sheet with one step per question. Question bodies
and option texts render as sanitised Markdown using the server's existing renderer;
the browser requests rendering for combined question content, including questions
assembled across transcript entries and stored drafts. Raw HTML is neutralised. Sent numbered
answers render in the transcript as answer cards, including unanswered rows labelled `(no answer)`; a trailing free message renders as Markdown below the card. Other pasted text previews three lines before a counted expansion control; expanding reveals the complete text, with Show less at its end. Short pastes have no control.
Human mid-turn Claude messages appear at absorption, with a faded queued bubble
at the end while pending; delivery or cancellation removes that bubble. Peer
messages and task notifications never appear as human messages. Context compaction
shows a divider with its trigger and recorded token counts, never a synthetic
summary prompt. These timeline events follow the same live/e-ink buffering as
ordinary entries. The first
visible appearance of each set per page view shows its current question and pauses
follow, including opening a session with pending questions. A collapsed composer
waits until answers open; edits and merges to the same set do not repeat the jump.
Streamed questions preserve the current step, answers and transcript highlights
without remounting the sheet. While answers are open, clicking a transcript option
of any question in the open set selects it and opens that question in the sheet
without scrolling or turning an e-ink page. Only those options have a pointer
cursor; options outside the set are ignored. The cursor disappears when answers
are closed.
Explicit opening, title activation and step changes also place and highlight the
question: short blocks end one transcript line above the composer, tall blocks
start below the title bar, and e-ink turns to the question's page. The compact
header reads Q<n> - title, with a bold title, ellipsis and full tooltip. Round
letter chips mark the recommendation with a dashed inner border, distinct from
the solid outer focus ring; its selected line highlights in the transcript as
soon as answers open. E-ink inverts selected chips to white on black; disabled
chips fade normally or strike through in e-ink. Free answers have no visible Answer
label and use the Type your answer… placeholder with an accessible name. Recommendation-only questions offer Yes (recommended) and Other;
Other opens and focuses the note and uses its text as the answer. Optional notes
otherwise stay behind an active-when-filled icon. Open questions retain a visible
text field. Session-list titles stay on one line with ellipsis and a tooltip;
the terminal dashboard's picker rows also remain single-line. Notification rows
use an icon-only direct action with a tooltip and accessible name, or a menu
for multiple actions; dismiss stays separate. The question title shows the
question in the conversation; the footer offers
preview, discard, notes, previous and next controls. Last Next becomes primary Send.
The **Preview message** eye button is pressed while the outgoing preview above the
footer is open; closed, the preview takes no extra row. There is no answer-page pagination.
Discard requires inline confirmation with **Keep answers** or **Confirm discard
answers**. Answer failures retain the draft and expose retry details on Send; there is no composer status row.
Edited answers persist in this browser per session and source message;
a newer reply merges its questions and edited drafts into one sequence in transcript
order, with older sources marked in the title and readable message labels in
tooltips and accessible labels (never raw ids). Pending follow-ups appear directly
after their pending parent in the same or nearest earlier message; they never attach
to a later message. Reused numbers carry message labels in the outgoing
text; unique numbers keep plain `Q<n>:` lines. Merging retains the section open
state, current question and input focus. Questionless follow-ups keep the latest unanswered set; a newer
question set replaces untouched older questions. One Send answers all sources;
confirmed Discard or sending a free message dismisses them all. Reload restores the merged drafts, and
**Show in conversation** reveals the current question's own source, including
buffered e-ink entries. Storage history is bounded; blocked storage degrades to
an in-memory draft. Older questions remain answerable by number in free text.
The reader opens at the transcript bottom (the last e-ink page), or at the current
question when answers are visible. Explicit message anchors take precedence.
It does not pull the reader away
when scrolled up; e-ink follow remains opt-in. Settings offers Reader motion
Off, Fast (default), Normal and Slow for nearby explicit jumps. Long jumps,
reduced motion and e-ink are immediate; manual scrolling interrupts movement.

Session lists prefer a custom name set with `/rename`, then an AI title, then
the first typed prompt, then the agent or profile label. Agent wrappers and
injected context are not typed prompts. After a slash command, the search for
a prompt is bounded to 32 candidate user records. A leading agent
wrapper and typed text in one record are displayed separately as metadata and a
prompt; unknown XML-like tags remain typed text.
For a live Claude or `claude-jb` session, standalone `/model` or `/model <identifier>` and the separate context-label model picker request a model change. Leave terminal input empty: drafts are not detected. Known dialogs may defer delivery; native confirmation may require the terminal. The dashboard never auto-sends a draft, and an outcome may be unverified.
Transcript user messages and agent-turn starts show muted local `HH:MM` times
aligned at the conversation's right edge; the model stays on the left. Conversation
code and preformatted tool output offer **Copy code**, copying raw text and briefly
showing **Copied**; Mermaid diagrams are excluded. The button appears on hover or
focus with a fine pointer and stays visible on touch;
tool-call times appear on the header on hover, and local-date dividers mark the
first stamped entry and day changes. Visible
times expose the full local date and time in a tooltip. Entries without timestamps
omit the time. This uses the existing transcript timestamp and does not change the
protocol. Transcripts follow live entries at the end (opt-in on e-ink). Scrolling up,
including keyboard or touch momentum, stops follow; reaching the end by hand
restores it. The title-bar down arrow is quiet while following, highlighted off
the end and badged for unseen/pending entries. It reveals pending entries and
resumes follow at the end; no jump button floats over transcript text.
Question/answer-start jumps leave long replies in place to read. The live session's
agent state is shown as an icon beside the title, static on e-ink/reduced motion and
absent for past sessions.
The right-edge ⋮ (Quick settings) menu is available on every page. Its Settings
link opens an overlay (drawer on wide screens, bottom sheet on phones); Escape,
× or browser Back closes it without leaving the current transcript. `/settings`
remains available as a direct page. Both edit per-device preferences without Save,
including fonts, content width (a shared 50-120 character slider, five-character steps, then Full width; transcript, composer, answers and file Markdown, including maximized readers; source code stays full-width), interface scale, theme, follow, thinking and agent context. The slider is only in Settings; old named widths migrate.
Diff preview offers Collapsed, 5, 10 (default), 15, 20, 40 or All for Edit, MultiEdit and Write. The file heading does not count; a counted reveal and Show less fold locally, independently of server truncation. Collapsed content loads on opening.

E-ink mode enables the monochrome theme and e-ink profile together, hides theme choice while on, and restores the previous theme when off. Existing e-ink theme/profile choices migrate to this switch. Settings shows the last key's key/code for checking hardware buttons.
Quick settings also offers a dark/light toggle (Auto follows the system scheme, dark when none is reported; the toggle is hidden under e-ink) and scale controls; these browser-only
settings have no YAML fields. Session menus offer
Recent sessions and Jump to; container pages offer filters. Escape
or an outside click closes the menu and restores focus to its icon.
Navigation closes the menu without restoring icon focus. On e-ink, short screens paginate whole menu rows with up/down buttons,
PageUp/PageDown (also n/m on e-ink), never a scrolling popover; e-ink has no shadow.

In the transcript reader, Quick settings offers Compact transcript. It folds tool
calls and visible thinking without hiding assistant prose. Individual items still
open on request. The browser remembers Compact independently of Diff preview and
Show thinking.

Breadcrumbs link to parent views; title tooltips expose the agent, models and
session ID. E-ink pages through margin taps and keys, without
side or bar buttons. Page step offers 100, 90, 75, 66 or 50 percent, with an overlap
marker on forward turns; controls sit above the device safe-area inset. Jump to… or `j` lists prompts
and links to Start, Latest answer and End. A title-bar page indicator also opens
the quick menu directly at that submenu on screens at least 600 px wide, hidden
on narrower screens. Reading positions are not remembered. The title bar is always
visible; its former visibility preference has been removed. No separate floating
jump control is shown.
Both dashboards order running containers before stopped ones within repositories
and orchestrator families; a family follows its orchestrator's state. Front-page
container cards, container pages, children, list details, pinned menus and the
session reader use the same fixed card: a header (icon-only phase, name, agent
pill, menu), columns for access (optional mount letters with time left, network,
extra egress), Git (commits against the sync target, then committed `Δ` and
uncommitted `WT` changes) and usage (context, CPU in cores and memory as meters), and
a footer (PR, predicted or unresolved conflict, failed job, children, unread inbox,
unpublished outbox). At least half a footer free in one stretch shows the latest session's
title, muted when ended, and opens that transcript. Every fact keeps its place; `?` is unknown, `—` does not apply. Hover, focus or long-press a part to
inspect it (CPU and memory preview their history); click or tap opens it.
In the container list, CPU and memory have compact load bars and hover/focus
history; agent state and age, non-clean merge state, linked PRs, outbox counts,
worktree additions/deletions and active children have dedicated cell renderings.
Other columns keep the shared dashboard's plain text.
CPU has a mini history; CPU and memory use green below 50%, yellow
at 50-90% and red above 90% of the container limit (host capacity when unset).
Git ahead, behind, PR and network have distinct indicator colours. Card bodies
stay neutral; the e-ink theme and profile keep indicators black, with levels told by
underlines on cards and by load words in the list.
Unknown readings/counts show `?`, never an invented zero, and empty history leaves
the value visible. Cards do not repeat the terminal dashboard's columns; the
terminal dashboard is unchanged. On a card, mounts open attach, extend and
detach shortcuts with a way to the full Mounts panel; the network mark opens strict and
loose choices; the egress count opens the egress panel; the arrows open Git
shortcuts; `Δ` and `WT` open their own diffs; CPU and memory open resource history;
context opens its session; a failed job opens its output; children, inbox and outbox
open their own places. Opening never changes anything, a refused choice says why, and
a change shows only after the state service has gathered it. A running job or command
puts a spinner in the phase icon's place that opens its live output. PR, inbox and
outbox values appear only when valued. PR state refreshes require
`pr.autofetch: true` and follow `pr.autofetch_interval`; when disabled, an uncached
state is unknown. Counts use waiting > error > working > shell
> idle precedence across sessions. The front page adds a waiting
banner, per-repository waiting/working/error counts and two columns on wide screens.
Click a card's name to open the container view (`#/containers/<container>`). Click its
surface or agent pill to open the only live session's transcript; several live sessions
open one chooser of all of them plus **Session history**, and without a live session the
surface opens the container view. A session whose id is missing, or live in several
containers, is never opened by guess: the chooser says why. In the session reader the
chooser opens even for one session and marks the current one. The pill of one session
shows its state's duration over its last observed model (`Opus`) or LiteLLM route
(built-in keys contracted: `sol-high` as `sol-h`; `?` when unknown). A route resolved
from a tier alias is today's mapping, not proof of what ran.
Reload and shared links retain that view; Back returns to the list. Actionable card
parts open directly: mounts, egress, resource history, or the session, as indicated
by the part. They are keyboard- and touch-operable, with hover/focus feedback and
a tooltip naming the action; unavailable actions have no affordance. **Details** is collapsed by default,
with attached-mount/extra-egress exception count first, then uptime and fresh tokens.
Attention (warnings, unread inbox and loose network) stays outside it when present,
regardless of panel field preferences; strict network is baseline, not attention.
Exceptions does not repeat network. Section links expand Details before jumping. **Children (N)** starts
open when children exist. **Browse files** is beside **New session**. Details show session
states/ages/tasks, side-by-side CPU/memory sparklines with limits (stacking only
when narrow), git/PR, inbox, uptime, base image and mode. Full history is requested
only while the container view is open; cards carry bounded downsampled samples without details
subscriptions. History is kept for ~10 minutes in state-service memory, never in
the database. Restarting the service clears it.
Settings > Container details panel stores field toggles for the container view's
inline details on the server, shared by every signed-in web user and device.
Reset to defaults restores the default fields. Newly introduced fields take their
defaults for saved selections too; a field the user has already seen keeps its
saved choice. These choices never change container cards, which show the same
fields and automatic sync target for everyone, or terminal columns.

Claude-only usage fields share these settings. Context window defaults on for both
surfaces: the card shows the fullest live session (`ctx 71% Warn`), details show
each session's size/window and meter. Both dashboards say Warn (yellow) from
150k or 70%, Optimize (orange) from 300k tokens, a cost and speed limit that does
not mean a full window, and Pressure (red) from 90% of the window. The window is what Claude reports to its statusline,
recorded by JailBee's managed statusline wrapper. Before that (or headless), a
process model suffix `[1m]` or context above 200k implies 1M; otherwise a
readable process means 200k. An unreadable process leaves the window unknown
unless the >200k rule applies. Context excludes subagents and falls after compaction.
Agent timeline, a ten-minute state band, is a panel field and not shown on cards.
Tokens are, by default, in the panel: fresh-token total, separate cache-read total,
and a fresh-token rate sparkline in tokens per second. On a card the fresh-token
total is in the context meter's explanation (hover, focus or long-press). Fresh means input + cache creation + output, including subagents and
counting each assistant message once. Totals cover live sessions only; ended
sessions can lower them. The server calculates rates only from sessions present
in both samples, excluding a joining session's history. Negative changes and
missing readings in continuing sessions remain gaps. Other agents show no invented
zero. Usage history is in-memory, like CPU/memory; transcript totals are read
incrementally. Records above 256 KiB retain only bounded metadata buffers: user
and tool-result records are skipped, assistant usage is recovered where possible.
Unrecoverable assistant usage makes totals unknown until file replacement or
truncation. Context retains the latest real main usage across large tool results
and synthetic errors. E-ink context
warnings include Warn/High words, and timeline states use distinct line patterns.
The front page and repository menus have three container filters: All,
Running (Incus state Running), and Active (the terminal dashboard's non-grey
agent marks, including idle sessions with an event less than 30 minutes old,
regardless of session count or cell width). Live create jobs also match Running
and Active and sort as running and busy now, behind agents needing attention;
their cards show **Creating · phase**. Failed or dead create placeholders stay
in All with a failed chip instead. Existing containers still match their normal
Incus state and agent filters after creation fails. A bold `idle 5m` label explains
recent-idle freshness, including on e-ink. The choice is remembered
per browser and follows snapshots. The filtered front page omits repositories
without visible containers and has one footer counting hidden repositories, quiet
containers and stopped containers; Show all switches to All. A repository page is
the front page scoped to one repository (table or cards, details pane, same layout
and filter settings); it keeps an empty repository visible and counts only its own
quiet containers.
Orchestrator context cards retain normal emphasis; nesting
and connectors explain the tree without dimming. Card order stays stable.
The front page shows the current filter as an icon and word in the title bar;
tap it for All / Running /
Active. The front page has no separate device bar or filter notice, and the menu
icon has no filter dot.
The filter control also works on e-ink. The Settings overlay shows the device name and
Log out, which returns to login. The terminal dashboard is unchanged.
On the front page, **Show cards** / **Show list** next to the filter switches
layouts and remembers the choice in this browser. Until set, the default is list
at 900 px and wider, cards on narrower screens or in the e-ink display profile.
The list uses the dashboard columns and indents children under their orchestrator.
Repository chevrons fold or unfold their rows; container name links open their
pages. List rows reuse the card actions, context menu, multi-select and bulk bar.
Switching layouts preserves the filter, selection and folded repositories. Click
a list row to move the cursor and update open details; double-click the row to
open the container. The **Details pane** control next to the layout toggle
(also in Settings) docks details on the right (default), at the bottom, or
`auto`: right when the table fits beside the pane, else bottom when the
workspace is at least 560 px tall, else the drawer; below 600 px wide it is
always the drawer. Drag the docked pane's table-facing edge or focus its resize
handle and press Left/Right (right pane) or Up/Down (bottom pane) to resize it.
Home and End set the minimum and maximum. Side, visibility, width and height
are remembered on this device. The table keeps every enabled column and scrolls horizontally with the
container name pinned. The list scrolls inside the viewport, not the page; its
scrollbar reaches the window's edge when no pane is docked.

Click the name to open docked details when the list is at least 600 px wide
at the current interface scale and both surfaces fit. Otherwise the name link
opens the container page. **Expand details** opens a dismissible drawer when
the pane cannot dock.
State icons open available lifecycle actions; busy spinners name the active work
in a tooltip. AI dots link to individual sessions and show activity, model,
context and cache details on hover. The conflict warning links to Git and shows
the description on hover. Git and inbox cells link to their matching sections; Mounts and network cells
open the Mounts dialog and Network menu directly, even when empty; outbox and child counts open dialogs. Right-click opens the
table menu at the pointer; its card has live links.

A plain row click (outside links, buttons and cell editors) moves the cursor and
focus to the row and opens details: the docked pane, or the drawer when it cannot dock.
In list view, `j`/`k` and Up/Down move the cursor over repository heading and container
rows from anywhere in the list, a focused link or button included (moving on from the focused
row, else the cursor row), and update the pane only
while it is open. Enter opens the focused (else the cursor) row's menu, or the bulk menu while
containers are marked; keys on a focused control outside the list stay with it, and a focused
selection-bar button keeps Enter and Space; a menu letter is Enter plus that letter (root entries only; with marks only bulk
letters; unknown letters do nothing). Double-click, the name link or the menu's summary
card opens the container page. Space toggles bulk selection, and `/` focuses the filter. Only the cursor row is
in the tab order. Fields, open menus and dialogs and browser modifier shortcuts retain
their normal keys.

Drag headers to reorder columns with a mouse; Name stays first and cannot be
hidden. Each header's three-dot menu
appears on hover or focus, or is always visible on touch. It offers **Add column right**, **Hide column**
(except Name), **Columns…** (the full chooser, with touch reordering), explicit sort directions on sortable columns and
**Display** (Number, Bar or Both) on CPU, memory and context columns. The web
column selection and display modes sync across devices and remain separate from
the terminal dashboard.

Click a sortable column title to sort within repositories; click again to
reverse. The arrow shows direction. The order also applies to cards, keeps
families together, and persists across reloads.
In the card layout, orchestrators and children appear in equal-size cards under
a family header naming the orchestrator and child count, without terminal tree
glyphs. Orchestrator cards show active/total children,
using the Active filter predicate, with orchestration state counts in the tooltip.
Their context menus begin with **Child containers (N)**, a submenu of
child rows in activity order; selecting a row opens its action submenu.
Each child shows its state/runner, and absent-parent children remain labelled.
`orchestrator not listed` means absent from the entire visible snapshot;
excluded repositories never contribute to counts. Container pages link between
parent and children across repositories and reset page turns and scroll when
following those links. Their Children section uses container cards with live state
and each child's own action menu. Activate host load or memory by click, tap,
Enter or Space to open a 12-hour history chart above the top five running
containers by CPU or memory. Hover over the chart or focus it and use Left,
Right, Home or End to inspect samples. Memory shows used GiB and the percentage
of total capacity at that time, if known. The state service samples while it
runs and retains up to 24 hours of history. Rows open the container; hovering or
focusing the host reading alone shows only a text tip. Pointer departure
keeps the popover open; a second activation, outside click, Escape or focus leaving
closes it. Swap is not clickable and shows a used/size tooltip; pool and root also
retain text tips rather than container rankings.
Three-dot menus share theme, scale and Settings controls, compact quota and then
every notification, grouped Needs you, Running,
Recent and Archive. Container
and session actions remain in breadcrumb and container card menus. Compact
cards use the same container actions as the container view. On a wide display
with a fine pointer, submenus fly out beside the opening row; on narrow or touch
screens they replace the menu and show a Back control and path. Submenus open on
click, Enter or Right; hover only highlights a row. Up/Down move between rows;
Left or Escape goes back, restoring focus to the opening row. Escape at the root
or an outside click closes the menu. A card submenu pins the normal container card
above its scrolling actions: the card body opens the container view, while its
actionable parts act directly. Recent sessions lists all live sessions except the
current one, recently opened first, then never-opened sessions by activity. Rows
show a state dot, title and container name. Opening history is browser-local; if
storage is blocked, the list still follows activity. Quick-access chips have short
visible titles, with full names in their tooltips. Unavailable menu leaves put reasons in
tooltips and accessible descriptions; arrow keys can focus them, Enter/Space or
a touch tap (including hybrid devices) shows a reason toast without running them,
and hotkeys skip them. The browser-local **Hide
unavailable menu items** setting hides them and empty headings, default off.
The logo offers Dashboard, Repositories, Settings, Actions and Help; Notifications
is in the three-dot summary, and Global config directs users to a local terminal.
The context strip is reserved before usage arrives, with a dash instead of zero.
Its activity LED shows state and age on hover, and the strip shows cooling or cold
cache idle minutes, weekly quota and five-hour quota when tighter or ≥70%.
Open the quota breakdown from the figures, or the runner details from the model
label. Session names prefer a custom title, an AI title, the first typed prompt,
or the agent/profile label, in that order. The reader shows **Loading…** while
fetching the transcript.
When policy allows a new session, options are present from the first breadcrumb
menu open. A successful start opens it.
Standalone command questions can maximize on desktop and open full-screen on phones.
Side panels fill the window except above an open reader composer/answer panel.
The shared container merge label is **Merge this container into…**. The hierarchy follows live snapshots; nesting uses
indentation and a `Child of` label, not the e-ink job-phase edge style.

| Command | What it does |
|---|---|
| `jailbee serve` / `jailbee remote web serve [--listen IP] [--port N]` | Run the server in the foreground; prints the URL (default `127.0.0.1:8910`) and a one-time PIN. Flags apply to this run only. |
| `jailbee remote web enable` / `disable` / `status` | Install+start / stop / inspect the `jailbee-web.service` systemd user unit. It restarts itself when the JailBee version changes. `enable` records the current shell's `PATH` in the unit (browser-started actions run with the server's environment); re-run it after a `PATH` change. Dashboard actions never get a git credential prompt — a push needing one fails; use a credential helper (`gh auth setup-git`) or an SSH key. |
| `jailbee remote web open` | Open the browser already logged in (one-time localhost link). |

The app entry point is served without caching and hashed assets are immutable.
Long-lived clients compare their build id with the server's WebSocket hello and
reload on mismatch under the reload guard. An unsent composer or answer draft
defers reload until sent or cleared, including after development installs that do
not change the package version.
| `jailbee remote web auth status` / `log [-n N]` | Which login methods are on, devices logged in; audit log. |
| `jailbee remote web auth pin on\|off` | Allow or refuse PIN login (off needs a TOTP key). |
| `jailbee remote web auth totp add [--name N]` / `ls` / `rm` | Authenticator-app keys. |
| `jailbee remote web auth fido2 setup` / `ls` / `rm` | Security keys; `setup` serves a registration page until Ctrl-C. |
| `jailbee remote web auth sessions ls` / `revoke [ID]` | Logged-in devices, named automatically from the browser ("Firefox on Linux"; rename in the web app's Settings); revoke ends a session and its live view. `ls` ends each line with a screen-lock column: `lock off`, or `lock on · 10 minutes idle` (the idle time the session locks after). |

For FIDO2 setup, stop the dashboard first if it uses the same port, run
`jailbee remote web auth fido2 setup`, and open the dashboard's root URL in a
fresh tab at the same HTTPS address used for login. Open dashboard tabs
switch to registration when their live connection reconnects; login tabs
within a few seconds while visible, or when brought forward. Enter the setup PIN there, register the key,
then Ctrl-C and restart the dashboard. A missing or unavailable login endpoint
is not a wrong PIN.

Config: `remote.web.listen`, `port`, `auth.enabled`,
`auth.allow_unauthenticated_remote`, `excluded_repos` and the shared remote
policy. Source addresses are never trusted: behind a proxy or tunnel every
request is local. `remote.web.uploads` controls agent-message attachments:
`enabled` defaults true, `max_file_mib` 500, `max_files` 10 and
`max_request_mib` 1024. Limits must be positive and the request limit at least
the file limit; restart the web server to apply changes. An existing reverse
proxy keeps its own limits: raise its body size (nginx `client_max_body_size`)
and read timeout by hand. At most eight uploads are received or waiting at once,
and one that would leave under 512 MiB of host disk free is refused. A server restart
refuses queued messages and ends a container write after 10 seconds.

## Config

| Command | What it does |
|---|---|
| `jailbee config init [--global]` | Write a fully-commented `.jailbee/config.yaml` (or `~/.config/jailbee/global.yaml` with `--global`). The template comments ARE the schema docs. |
| `jailbee config show [--layer global\|repo\|local\|effective]` | Print the merged effective config (global + per-repo + host-local, the default `effective`) as YAML, or one layer's raw YAML. Use to check active `push.default_*`, `new.background`, etc. Prints the resolved `agents:` block too — preset fields filled in whether or not the repo's own config mentions them, so it's the way to check what a `claude`/`codex`/… preset actually resolved to rather than re-deriving it by hand. |
| `jailbee config validate` | Schema + cross-field + runtime-path checks. Fail-closed: unknown keys, bad `container_prefix`, malformed `egress_allow`, reserved `provision_env` keys, duplicate autostart step names, and unknown `optional_mounts` references are rejected. |
| `jailbee config migrate [--apply]` | Move `github.api_tokens`, `credentials.repos` (both no longer read in 2.0) and repo-scope egress overrides (still applied until moved; 2.1.0 removes them) from `global.yaml`/`state.sqlite` into each repo's host-local file. Shows the diff only; `--apply` writes (keeping `.bak` copies). Conflicts are reported and left in place. Host-only. |

The three layers, lowest first: `~/.config/jailbee/global.yaml` (personal,
every repo), the committed `.jailbee/config.yaml`, and the host-local
`~/.config/jailbee/repos/<container_prefix>.yaml` (personal, this repo,
never committed — the home of `github.token`, a per-repo
`credentials.group` and personal `egress_allow`). The committed file may
contain exactly `github: {enabled: false}` to opt out of GitHub integration;
all other `github` forms, `credentials` and `litellm` are rejected there.

### `jailbee config edit`

Interactive editor for any config layer, with each field's own help text.

```bash
jailbee config edit                      # this repo's .jailbee/config.yaml
jailbee config edit --global             # ~/.config/jailbee/global.yaml
jailbee config edit --local              # this repo's host-local overrides
jailbee config edit --config <path>      # a specific repo's config
jailbee config edit --write regenerate   # override the write policy once
```

Keys: `↑/↓` (or `j`/`k`) move · `Enter` opens a section, a structured list's
drill-down screen, or an entry within one, then edits a field · `Space`
toggles a true/false field · `r` resets a field — or a whole list, to just its
inherited entries — to whatever it inherits (by deleting the key, so it keeps
following jailbee's default rather than freezing at today's) · `/` searches
names and descriptions across every section and ignores the basic/advanced
filter · `a` shows every field, not just the curated set · `d` previews the
diff (`n` or `Esc` closes it) · `s` or `Ctrl-S` saves · `Esc` goes back · `q`
quits (twice, if there are unsaved edits). **`Ctrl-C` abandons the editor
immediately and unconditionally — unlike `q`, it has no unsaved-changes
guard, so any staged edits are silently discarded.** Inside the modal that
opens on `Enter`, a single-line field commits with `Enter`; a multi-line one
(a list or map) commits with `Ctrl-S`, since `Enter` there inserts a new row
instead.

A structured list (`host_mounts`, `host_ports`, `host_devices`,
`shared_caches`, `optional_mounts`, `agents`, the `autostart` steps) opens its
own drill-down screen instead of a modal: `n` new, `x` delete, `J`/`K`
reorder, `Enter` opens the entry under the cursor. An entry's form is
generated from its model the same way the top-level fields are, and the
nesting is recursive — an agent's `shared` mounts are reachable from inside
its own entry. Leaving an entry validates it against its model; a second
`Esc` on one that fails discards it outright if `n` just created it this
session, or, on a pre-existing entry merely edited into an invalid state,
discards only its staged edits and keeps the entry itself. A map (`agents`,
`optional_mounts`) asks for the
new key's name before creating the entry. Editing one field of one entry
addresses that entry's content by index, so the other entries and any
comments between them are preserved — but a save re-emits the file with
jailbee's own block-sequence indentation, so a config written with indented
sequences (`  - `) is normalised on its first save. Add, delete and reorder
rewrite the whole list, since those change what the indices mean.

Two staging rules worth knowing: typing into an entry cancels a pending reset
of its collection, and resetting a collection discards any pending edits
staged inside it — the editor names this on the message line when it
happens.

A save is validated through the real config loader before anything is
written, so the editor cannot produce a file the CLI would reject, and the
previous contents are kept in a `.bak` sibling.

Two refusals to know about. It needs a real terminal at *both* ends —
`jailbee config edit > out.txt` would paint a full-screen application into the
file, so it declines. And a directory with no `.jailbee/config.yaml` is
refused for the repo layer: its config is synthesized from `global.yaml`'s
`scratch.config`, a layer the editor cannot show, and saving here would create
a config file that stops that layer being used at all. Run `jailbee config
init` there first, or edit the global layer, where those settings live.

`github.token` shows in the `--local` editor as a masked, read-only row: the
editor never paints a token on a terminal, so edit the host-local file by
hand and keep it at mode `0600`. A `github.api_tokens` map (retired in 2.0) is masked the same way. At the repo layer (plain
`jailbee config edit`), only `github.enabled: false` is allowed; token fields
remain blocked, and validation rejects enabling the integration there.
`scratch.config` has no schema to build a form from;
it is edited as a YAML block and checked before it is staged.

A repo config's lists are *appended* to the global ones by jailbee's merge
rules, so a repo-layer drill-down screen shows the inherited global entries
above your own, read-only, and says so: they cannot be removed from a repo
config, only discarded wholesale by emptying the list — deleting every entry
of your own down to none stages an explicit `[]`, which overrides the merge
instead of appending to it.

Reachable from the terminal dashboard: `e` (repo) and `E` (global) in
`jailbee dashboard`.

## Create & lifecycle

### `jailbee new [NAME] [BASE]`

`NAME` left out (without `--current`/`--pr`) is asked for on a terminal or dashboard prompt channel; without either it exits 2. `--pr 0` asks for a positive PR number through the same prompt channel (used by the web repository menu's New from PR). Scripts should pass a positive number directly.

`BASE` names the container's **base branch** (`user.jailbee.base_branch`):
`jailbee git pull` merges into it, and status resolves the corresponding live
host target. `refs/jailbee/base/<base>` remains a transport anchor, not the
status baseline.
`NAME` is forked off it only when `NAME` does not exist in the source repo; when
it does, that branch is cloned as-is and `BASE` is just the anchor — JailBee prints
`Branch 'X' already exists in source repo.` and asks `Use existing branch 'X'
with base 'BASE'?` (`--yes`/`-y` skips, declining exits 0). `BASE` may exist only
as `refs/remotes/origin/<base>`; a missing one errors with the exact `git fetch`.
Without `BASE` the base is the repo's default branch. To change the base later,
use `jailbee git retarget`.

| Flag | Effect |
|---|---|
| `--current` | Use the host's currently checked-out branch. Alone → it's the work branch; with a `NAME` positional → it's the `BASE`. Mutually exclusive with the `BASE` positional; errors on detached HEAD. |
| `--pr <N>` | Fetch GitHub PR #N's head into the source repo as `refs/jailbee/pr/<N>/head` (never a branch, so a checked-out or diverging branch of the head's name is irrelevant) and check the container's clone out at that exact commit. Also fetches `origin/<baseRefName>` as a possible status fallback; an existing local base still takes precedence, and status uses a direct tree diff rather than GitHub's three-dot view. Stores `user.jailbee.pr`. Needs `gh` authed. `--no-fetch` uses the copy already on the host (`refs/jailbee/pr/<N>/head`, else a local branch of the head's name) and skips both fetches. |
| `--mount` / `-m` | Mount mode: bind-mount the host repo RW instead of cloning. The positional becomes the **container name** (no slashes). Incompatible with `BASE`, `--current`, `--pr`. The git bridge refuses on mount-mode containers. Autostart always comes from your checkout in this mode — there is no distinct target branch to read. |
| `--name <n>` | Override the derived container name. |
| `--net <mode>` | Initial network mode for this container (`strict`/`loose`). |
| `--memory <m>` / `--cpu <n>` | One-off resource overrides (else `defaults.memory`/`defaults.cpu`). `--memory` is an explicit instance override; `jailbee apply` updates the inherited profile limit live. A fork does not copy the source's memory override unless `--memory` is supplied. |
| `--storage <pool>` | Incus storage pool the container is created on (else `defaults.storage_pool`, else the `default` profile's pool). Exit 2 listing the pools if it does not exist. |
| `--from-base <alias>` | Clone from a non-default golden image alias. |
| `--credential-group <name>\|none` | Put this container in a credential group other than the repo's default (or, with `none`, no group at all), for the container's lifetime. Same effect as `jailbee account group use` run right after creation — naming the repo's *own* group creates no override, since one that repeats the repo would outrank a later `account group set`. See `jailbee account group` below. |
| `--no-clone` | Bare container, no repo clone (`jailbee shell` then falls back to `$HOME`). Same as `--mount`: no target branch, so autostart comes from your checkout. |
| `--services <names>` | Start only comma-separated services and dependencies; `--services ''` starts none. Overrides profile services and is remembered for later starts. Omission uses the profile's list or all services. Prepare runs once per service/container. |
| `--no-autostart` | Skip the repo's autostart steps — fastest, least-risk way to get a container. Also skips reading the target branch's autostart config (see below): nothing runs, so there is nothing to diff or confirm. Enabled agents are still installed (that is infrastructure, not a user step), so `jailbee tmux` on such a container finds a session holding an `install-<agent>` window — but not the agent's own launch window. |
| `--yes` / `-y` | Skip the "branch already exists" confirmation above, and accept a target branch's autostart config that widens network access or attaches a host mount (see below) without asking. Required when there is no TTY. |
| `--background` / `-b` | Provision detached; return immediately. Track via `jailbee ls` JOB column, or `jailbee job ls`. Overrides `new.background`. `--no-background` forces foreground. Can't combine with `--attach shell`/`--attach tmux`, `--tmux`, or `--shell`, which force foreground on their own; `--attach none` / `--no-attach` are fine to combine. The ref resolution (incl. autofetch) and the branch-autostart check run **in the foreground first**, so a confirmation is asked in your terminal rather than declined by the stdin-less worker; declining creates nothing. With no TTY, pass `--yes`. |
| `--attach <mode>` / `--tmux` / `--shell` / `--no-attach` | What to do once the container is up: `--attach shell\|tmux\|none`, or the `--tmux` / `--shell` shorthands. Overrides the `after_new` config key. All four are mutually exclusive. `--attach shell`/`--attach tmux` (and the `--tmux`/`--shell` shorthands) also force foreground provisioning, so `--tmux` works in a repo with `new.background: true` without adding `--no-background`; `--attach none` / `--no-attach` don't need to, since there's nothing to attach to. `--tmux` lands in the autostart tmux session (created on demand, and focused on the `claude` window when `claude.autostart` is set). |
| `--wait` | Run every `autostart` stage in the foreground, ignoring any `detach: true` (the pre-1.4 behaviour). Mutually exclusive with `--no-wait`. |
| `--no-wait` | Run only the first `autostart` stage before handing the session over; every later stage runs in the background regardless of the config's own `detach:`. Mutually exclusive with `--wait`. |

A fork's `--memory` is explicit-only: without it, the fork inherits `defaults.memory`, not the source container's memory override.

Clone source: defaults to the **upstream** tip (`origin/<default>`), controlled by
`new.clone_from` (`origin`|`local`) and `new.autofetch`. Submodules are brought
along automatically unless `new.submodules: false`; the host's submodules must be
initialised first. If `.local/` exists at the repo root it's bind-mounted RW into
the clone at `~/<prefix>/.local` (a host⇄container scratch channel, git-excluded);
disable with `share_local: false`.

**Autostart config source.** In clone mode, `jailbee new` reads the `autostart`
section from the target branch's committed `.jailbee/config.yaml` at the exact
commit it clones — every other key (mounts, network defaults, resource
limits, `container_prefix`, host-level keys) still comes from your checkout.
A deviation from your checkout prints a compact diff naming the ref or commit
it read (`+`/`-`/`~` for added/removed/changed steps, `!` for
`step_timeout`/`env` changes — step names are trigger-qualified, e.g.
`on_create[build]` vs `on_start[build]`).

Privileges are a **separate** comparison, against the repo's reviewed baseline
`refs/remotes/<upstream-remote>/<default_branch>` rather than your checkout (a checkout
lagging the default branch grants nothing, and used to be treated as an
escalation); it prints its own `branch autostart widens privileges beyond …`
block with `⚠ network access 'loose' in: …` / `⚠ attaches host mount(s): …`
lines, and falls back to comparing against your checkout when that ref has no
usable config. A step attaching an `optional_mounts` entry (typically a
credential directory like `~/.aws`) the baseline's same-named step does not
**always** asks for confirmation before anything is created (default no;
`--yes` accepts) — attaching the mount is what creates the asset. A step
widening network access from `strict` to `loose` asks only for an untrusted
head: a `--pr` whose head lives in a **fork**. An internal PR is a branch in
your own origin (same content, same push rights), so it warns and proceeds like
any other branch — `strict` is no boundary against code the container already
runs. A new step the baseline has no counterpart for counts as widening in both.

No committed branch config, or one that fails to validate or references an
`optional_mounts` key your host config doesn't define, falls back silently or
with a warning to your checkout's autostart. `--no-autostart` skips the branch
config entirely — no steps run, so there is nothing to diff or confirm.
For existing clones, `jailbee start`/`restart`, `apply` restarts, and
`autostart run` read `autostart` + `services` from the container checkout's
committed HEAD (`.jailbee/config.yaml`),
not uncommitted edits. Mount-mode containers retain the host working-tree config.
Start/restart ask before any network or mount privilege widening against the
reviewed baseline; `--yes` accepts in the foreground. Without an interactive
terminal, including dashboard/background boots, they warn and fall back to the
host config instead. Apply restarts and reruns never ask for branch privilege
approval and use the same warning/fallback policy; `apply --yes` does not
approve widening. Profiles and services-stage/selection decisions use the
effective config. Service definitions still follow the container working tree,
bounded by the stored approved service-elevation envelope.
See [Configuration](../../../config.md#where-does-the-autostart-config-come-from).

### Host reboot

On the host, `jailbee stop --all` lists all running development containers
across repositories and asks one confirmation; scripts must pass `--yes` or
exit 2. It captures agent sessions, cleanly stops each container, and records
successful stops in `$XDG_STATE_HOME/jailbee/resume-set.json` (default
`~/.local/state/jailbee/`). Mount-mode containers and children are included;
JailBee service containers are excluded. Live background jobs are skipped with
a warning: repeat the stop after they finish. `--all` excludes NAME and `--force`.

After reboot, `jailbee resume` restores the saved set plus running containers
needing boot setup. A volatile `/run` marker records handled setup (including
empty plans) or intentional `--no-autostart` skips; these boots stay untouched.
New setup writes `started` before autostart and marks the boot handled only after
all stages, including detached stages, succeed. Interrupted or failed setup is
retryable even if tmux exists. Marker-write failures warn without failing boot.
Older boots without a marker fall back to the `autostart` tmux session or an
empty start plan. It uses normal start setup and waits for all `on_start` stages,
including services and agent session restore. Failed/incomplete resumes remain
retryable even if an earlier stage already created tmux. Resume skips live jobs
and exits non-zero for those skips or failures, continuing with other containers.
A no-op exits 0. Vanished containers are dropped with an info line; `destroy`
also removes their entries. Unavailable configs are reported once per repository
per invocation, retaining entries for existing containers: restore the config
and retry, or use `jailbee orphan destroy`. Journal updates are locked. Concurrent
`stop --all` and `resume` runs print a waiting message before waiting for the other
operation. Over remote SSH and web command policy, both commands affect only
visible repositories; excluded repos and orphans are untouched. Remote resume
preserves out-of-scope saved entries for a local resume. Allowlists must name
`stop` / `resume`; local invocations remain host-wide.

`jailbee mem [NAME] --show` prints current usage and the configured limit without
asking for a new size or changing it. Plain `mem [NAME]` remains the interactive
limit editor. `autostart profile [CONTAINER] --choose` asks for a profile even
when the container is explicit; without `--choose` an omitted profile still
shows the current selection. `--no-run` stores a chosen profile without running
stages. The browser's Restart with and Profile actions use these opt-in CLI
questions, never a separate web form.

### `jailbee start|stop|restart [NAME]`

`start` and `restart` re-run autostart (`on_start`). Only `restart` can store
an autostart profile or override/reset its service selection. `stop` halts. All
accept a picker when `NAME` is omitted with a TTY. Both `start` and `restart`
refuse while a foreground `autostart run --wait` owns the rerun lock.

`autostart run NAME --stage STAGE`, `--step STAGE/STEP`, or `--failed` reruns
current effective-profile-eligible ordinary steps, detached unless `--wait` is set.
Any nonempty in-progress claim blocks a rerun, including foreground `1` and
unknown/dead markers. Failure counts ignore removed/renamed or profile-excluded
steps. Restricted SSH refuses stage or legacy-step network/mount changes;
`--list` is read-only and may still show them.

| Flag (`start` / `restart`) | Effect |
|---|---|
| `--no-autostart` | Boot only — no `on_start` steps or agent startup. The `/etc/hosts` pin and the `GH_TOKEN` write still happen (infrastructure, not user steps). |
| `--yes` / `-y` | Accept branch autostart privilege widening without asking on a foreground start/restart. Background boots still fall back to the host config when approval is required. |
| `--background` / `-b` | Detached boot + autostart; track via `jailbee ls`. Overrides `boot.background`. `--no-background` forces foreground. |
| `--wait` | Run every `autostart` stage in the foreground, ignoring `detach: true`. Mutually exclusive with `--no-wait`. |
| `--no-wait` | Hand off after the first stage, whatever the config says. Mutually exclusive with `--wait`. |

| Flag (`restart` only) | Effect |
|---|---|
| `--choose-options` | Ask for an autostart profile or Custom services before restarting (also through dashboard prompt channels). Choosing a profile resets the remembered service override; custom services preserve the stored profile. Cannot be combined with explicit autostart choices. |
| `--autostart-profile NAME` | Store a profile for this and later boots. `none` selects no configured repository stages or profile services, while the generated `agents` stage remains selected. An explicit service selection also remains in effect unless cleared. `all` selects every configured stage. |
| `--services NAMES` | Explicit service selection (comma-separated; `''` selects none), overriding the profile's service set. Cannot be combined with `--reset-services`. |
| `--reset-services` | Clear the remembered explicit service selection so the selected profile controls services. |

| Flag (`stop`) | Effect |
|---|---|
| `--force` | Pull the plug instead of a clean shutdown, and skip the check for a detached autostart run still in flight — that run is cut off mid-step. |

The autostart run, not the boot itself, is what makes these slow, so
`--background` is worth reaching for on a container with heavy `on_start`
work. The job appears in `jailbee ls` as `starting` → `autostart:<stage>`
(`<stage>` names whichever stage a *detached* continuation is on — while
still blocking it's just `autostart`), and `jailbee shell`/`tmux` on it
waits only until the container is up and about to start running
`on_start` — the same point the phase first reads `autostart` — not until
any stage, blocking or detached, has actually finished. A second
background boot of the same container is refused while the first is still
live.

`jailbee restart` reboots a running container and falls back to a plain start
on a stopped one; `jailbee start` never reboots — on a running container it
fails, rather than quietly restarting it.

**Guard against a detached run.** `stop` refuses while a container's
autostart is still running in a detached supervisor, naming
`jailbee autostart cancel` (`--force` skips the check, at the cost of
cutting the run off mid-step). `restart` refuses the same way and has
**no** `--force` escape — a restart also stops the container first, so it
carries the identical exposure; cancel the run before retrying. Neither
guard fires for a run that is already blocking the foreground (nothing can
race a stage the CLI itself is waiting on).

### `jailbee fork [SOURCE] [NAME] [--branch B]`

Creates a container from another container's committed state. SOURCE's HEAD
commit is fetched to the host (`refs/jailbee/<source>/<branch>`) and pinned
under the new container's own name (`refs/jailbee/<name>/HEAD`, removed by
`jailbee destroy <name>`), so the fork keeps working after SOURCE is destroyed;
the new container is an ordinary clone-mode `jailbee new` pinned to it, on
SOURCE's branch unless `--branch` names a new one. Only commits carry over
by default. `fork.warm_paths` optionally seeds Git-ignored build outputs by
btrfs reflink (HEAD forks only); other pools skip with a note. Repeatable
`--warm PATH` replaces that list; `--no-warm` disables it for this fork.
The flags are mutually exclusive. SOURCE must be running, in clone mode, and have no uncommitted changes
(tracked or untracked), else exit 2; a failed fetch is exit 1. The fork
records SOURCE in `user.jailbee.fork_of`: BASE still shows the base branch,
the dashboards name SOURCE in the container's details (`⑂ forked from SOURCE`)
and `jailbee merge` offers SOURCE first. NAME is slugified into the
container name like `jailbee new`'s; SOURCE and NAME are asked for on a TTY
when omitted. Forwards `--net`, `--memory`, `--cpu`, `--storage`,
`--credential-group`, `--yes`, `--background`/`--no-background`,
`--attach`/`--no-attach`/`--tmux`/`--shell` and `--no-autostart` to `jailbee
new`. Over remote SSH, `--net loose` needs `remote.ssh.network`, as for `new`.

### `jailbee rename [NAME] [ALIAS] [--clear]`

Gives a container an alias instantly, running or not; the real Incus name never
changes. Listings and the dashboard show the alias and every command accepts
it; `jailbee ls --format json` carries it as `alias` (`null` when unset), with
`name` still the short name. `--clear`, or an alias equal to the container's own short name, removes it.
An alias is letters, digits and `-`; its case is shown but ignored when
matching, and it cannot equal another container's name, short name or alias
in any case. `ALIAS` is asked for on a TTY when
omitted; `--clear` and `ALIAS` are mutually exclusive.

### `jailbee autostart run|cancel|status [NAME]`

`jailbee autostart run [NAME] --list [--json]` lists eligible stages (JSON
includes steps and outcomes). Re-run with repeatable `--stage NAME`,
`--step STAGE/STEP`, and/or `--failed`, or select interactively. Use
`--trigger on_create|on_start` when a stage name is ambiguous. Execution requires
a running container; `--list` also works while stopped. Runs detach by default;
`--wait` runs in the foreground.

Re-runs use restart's host-effective config and stored profile, not branch-only
additions. Agents and generated/reserved service slots are excluded; ordinary
`services` stages with steps remain eligible. A legacy flat group normalized as
`agents` is excluded too: rename its first step or use restart. A background
step restarts its tmux window; stage network/mount wrappers and cleanup apply.
Steps colliding with configured agent/service window identities (after tmux name
sanitization) are protected. Their stages are omitted from listing, the picker
and `--failed`; explicit selections containing them are refused. Creation-only
configs remain valid; safe steps in those stages can be selected with `--step`.
Failed and started-but-unfinished outcomes count for `--failed`; missing or
unreadable records count as no outcome. Last outcomes are stored best-effort in
`${XDG_STATE_HOME:-~/.local/state}/jailbee/autostart-last/<full-container-name>.json`.
Avoid concurrent foreground restart/apply and re-runs: the re-run lock does not
coordinate them. A live autostart run is refused.

In the terminal dashboard, `Autostart →` (`u`) offers `Re-run…` (`r`),
`Status` (`T`), `Cancel…` (`C`) and `Profile…` (`p`) when applicable; failures
lead the picker and a confirmation precedes execution. `Services →` (`V`)
lists services for running containers with state-dependent start, stop/restart,
refresh and logs; no services produces a notice. SSH policy controls entries,
and elevated refresh may require the host.

Inspect and stop a container's **detached** autostart run — the part of
`on_create`/`on_start` that kept going in a background supervisor after a
`detach: true` stage handed the session back (see
[Configuration: Detaching a run](../../../config.md#detaching-a-run)).

| Command | Notes |
|---|---|
| `jailbee autostart status [NAME]` | One row per step, grouped by stage, in the order the run reached them. A step recorded as started but never finished renders `running` while the worker is alive and `interrupted` once it's dead (it was cut off and will never report a result). Notes below the table point at `jailbee job clear` once the worker is gone. |
| `jailbee autostart cancel [NAME]` | SIGTERM to the supervisor, which unwinds the stage it's on: best-effort interrupt of the step in flight (does not wait for it to die), the stage's optional mounts come off, its network mode is restored (compare-and-swap — a mode you set by hand meanwhile stands), and `user.jailbee.autostart_in_progress` is cleared. The job row survives, marked failed with the cancellation as its reason, until `jailbee job clear` drops it. Refuses when the worker is already gone, naming `jailbee job clear` instead. |

`jailbee ls`'s **JOB** column renders a live detached run as
`autostart:<stage>`. Once the supervisor has died the `autostart:` prefix
drops — it reads the bare `<stage> (dead)`, the stage it was on when
it died, not `autostart:<stage> (dead)`. `jailbee job log <name>
[--follow]` prints its output — there is no separate `jailbee autostart
log`. `jailbee net <mode> <name>` only warns while a detached run is live,
since its own restore is compare-and-swap and therefore cannot undo a mode
you just chose.

### `jailbee destroy [NAME]`

| Flag | Effect |
|---|---|
| (no args) | Interactive checkbox of this repo's containers. Off a terminal: exit 2, `missing container; … Candidates: …` — name the container. |
| `--all` | Destroy every container in this repo (one confirmation, or none with `--force`). Mutually exclusive with a `NAME`. |
| `--force` | Skip confirmation. |
| `--background` / `-b` | Detached destroy; track via `jailbee ls`. Overrides `destroy.background`. `--no-background` forces foreground. |

A container mid-background-destroy refuses attach (`jailbee shell` reports it's being
destroyed). When you name a background creation that is still running, `destroy`
stops its worker before deleting any partial container. If neither a container nor
its create worker exists, `destroy NAME` clears the stale job record, if any, and
exits 1 with `Nothing to destroy`.

Unlike `stop`/`restart`, `destroy` has **no guard** against a detached
autostart run — destroying a container mid-run tears it down out from
under its own supervisor. Cancel first with `jailbee autostart cancel` if
that matters to you.

### `jailbee orphan ls|tmux|shell|start|stop|destroy [NAME]`

An **orphan** is a jailbee container whose repo can no longer be found — the
directory was deleted or moved, or its config no longer loads. Every ordinary
command resolves names through the current repo's prefix and cannot reach one;
these take the **full container name** and read no repo. `ls` lists them (the
rows the dashboard files under `(orphan)`).

| Command | Effect |
|---|---|
| `tmux` / `shell [--user dev\|root]` | Attach to a running orphan (the repo dir comes from its `user.jailbee.repo_dir` label, else the dev home). A stopped one is refused with the `start` command to run. |
| `start` / `stop [--force]` | Change its state; no autostart steps, those were the lost repo's. |
| `destroy [--force]` | Stop, delete, drop its egress ACL and background-job row. Always picks from a list when `NAME` is omitted; asks unless `--force` (off a terminal without `--force`: exit 2). |

`destroy` leaves what needs the lost repo: `refs/jailbee/*` transfer refs there,
and pooled cache slots (the pool reclaims them itself). A `NAME` that belongs to
a repo that does load exits 1 — use the ordinary command from that repo. All six
are host commands over remote SSH. The terminal dashboard's orphan rows run
these.

**The destroy guard.** Before the confirmation above, JailBee assesses what the
destroy would discard: a dirty working tree, a changed submodule, commits
that exist on neither the host nor a remote-tracking ref (`remote_contained
is not True` counts as at risk — unknown is not safe), unapplied PR
actions still staged for the container in the host outbox store (see [PR
review outbox](#pr-review-outbox) — the store counts every container, running
or not and in any mount mode, and a destroy deletes the container's unpublished
proposals), or unapplied issue actions staged there (see [Issue management
outbox](#issue-management-outbox) — listed right after the PR reason).
Nothing here fires for work already pulled to the host
(`jailbee git pull`), pushed to a remote (`jailbee git push`, `jailbee pr push`,
a plain push from inside), or already published (`jailbee review
apply`/`jailbee issue apply`). Three outcomes:

- **Something at risk** → a one-line summary per container (e.g. `feat-foo:
  working tree +3 -1 · 2 unapplied PR actions · 2 unapplied issue actions ·
  2 commits not on the host`)
  A local branch other than the checked-out one whose tip is on neither the
  host nor a remote-tracking ref adds `commits not on the host in branch
  <name> (<sha>)` (unknown remote containment counts as at risk).
  The guard does not see reflog-only commits (abandoned detached-HEAD work),
  `refs/stash`, tags off any branch, or submodule branches. "Behind a remote"
  means any remote-tracking ref in the container, stale ones included; when
  the branch list could not be read, destroy says `other branches not checked`.
  and `Destroying loses this.`, printed above the one `Destroy …?`
  confirmation, which defaults to **No** (the interactive picker, whose
  ticking is the selection, asks `Destroying loses this. Continue?` instead). A submodule is named by which of its signals is set —
  `submodule sub/bar (added)`, `(removed)`, `(committed +40 -2)`,
  `(uncommitted +1 -0)`, or a combination — never as a bare `+0 -0`. When the
  commit count itself is unmeasurable (`AHEAD ↑` shows `?`, e.g. a
  PR-review container whose base ref never made it into the clone), the
  commit check still runs off the container's HEAD and reads `commits not on
  the host (count unknown)`; a container sitting on a commit the host or a
  remote-tracking ref already holds stays silent. The PR-action count is
  deliberately generic — it says a number of manifests would be lost, not
  what they contain (comments, a description, or both).
- **A running container whose git status could not be read at all** (every
  probed field came back unmeasured — an `incus exec` failure/timeout) →
  the same treatment, with the reason `could not inspect the container`.
- **Never probed** (`git_status is None` — the normal state for a **stopped**
  container) → a `git status unknown for: …` note above the confirmation; the guard never reads silence as safety, but it also never
  invents a risk it has no evidence for. **Mount-mode containers are
  excluded**: their working tree *is* the host directory, bind-mounted in, so
  it survives the destroy and there is nothing unknown to report.

`--force` skips both the confirmation and the guard's assessment
entirely, on the single-name, `--all` **and** interactive-picker paths. On
the single-name and `--all` paths the underlying git-status probe is
skipped along with it — nothing downstream would use it — so `--force`
there means no `incus exec` at all. The picker is the one exception: its
checkbox rows render the git columns regardless of `--force`, so that probe
still runs — it serves the listing, not just the guard. `jailbee git pull`'s
post-merge cleanup destroy (`pull:
destroy_container: prompt`) runs the identical guard; setting that policy to
`always` is this call's own `--force` equivalent and bypasses it the same
way.

## Inspect

### `jailbee ls`

Default tables on terminals drop low-priority columns until they fit, keeping
NAME and listing hidden headers below the table. Explicit `--fields` or
configured `ls.fields` disables fitting. Piped output and JSON keep their
full selected field sets.

| Flag | Effect |
|---|---|
| `--all` | Containers from every jailbee-managed repo (adds a REPO column). Default: cwd repo only. |
| `--wide` / `-w` | Show every selected column without fitting to terminal width. |
| `-o` / `--format <fmt>` | `table` (default) or `json`. |
| `--fields <list>` | Comma-separated columns. Allowed: `name, full_name, alias, repo, mode, base, state, created, job, network, ttl, loose_until, mounts, ip, memory_limit, mem, mem_used, mem_pct, wt, sync, target_diff, ahead_count, behind_count, conflict, host_ahead, host_behind, local_diff, local_count, git_status, pr, issues, outbox, group, autostart_profile, role, children, inbox, cpu, doing, agent, agent_compact, context`. Wins outright over the `ls:` config block, and applies to every `--format`. |

Git-status columns: **BASE** (base branch), **WT** (uncommitted: `+adds -dels`),
**SYNC** (target marker, right-aligned ↑/↓ unique-commit counts, then the direct
committed-tree diff), **MERGE** (see below). SYNC's target marker occupies a
fixed three-terminal-cell slot and appears once per row: dim `pr` for a PR head,
yellow `pr?` when that ref is missing and the host branch stands in; dim `⑂`
for an orchestration child's orchestrator, yellow `⑂?` when the orchestrator
cannot be used, and blank for the host branch (a fork included: it follows its
own PR head or host branch, not its fork source). On orchestrator targets, ↑
means not yet imported and ↓ counts orchestrator commits the child lacks. The counts align across visible rows and the variable-
width diff comes last. Legacy `target_diff`, `ahead_count` and `behind_count`
fields remain explicitly selectable without markers; MERGE is unmarked too.
A plain `jailbee ls` has no gather pass, so a PR-bound child keeps its PR head
there and other children show `⑂?`. The **JOB** column shows in-flight and failed
background-job phases (`jailbee new`/`jailbee destroy --background`), and
renders a detached autostart run as `autostart:<stage>` (`<stage>` is
whichever stage the supervisor is on) — see `jailbee job` and `jailbee
autostart status|cancel` below to inspect or clear one. **TTL** appears
only while a container is in loose mode. Stopped/mount-mode containers show
`—` in the git-status columns.

Status snapshots the host's local `refs/heads/<base>` once per branch and
shares that SHA across matching containers. If absent, it uses
`refs/remotes/<configured-upstream>/<base>` and marks BASE as tracking; it does
not fetch or update anchors. If neither ref resolves or its commit object is
unreadable in a container, comparison fields show `?`. Local always wins when
both refs exist; tracking-ahead/diverged notices describe the last-fetched
ref, not the remote server. Equal trees can have nonzero ↑/↓ commit counts. The opt-in legacy `target_diff`,
`ahead_count` and `behind_count` fields are independently sortable and do not
show target markers. `sync` is table-only; use `git_status` for structured
JSON. Default JSON is unchanged. Saved dashboard column sets migrate once to
SYNC, removing separate ahead/behind counts; explicit YAML field lists and
user-added host counts stay unchanged. Settings can restore legacy columns.
JSON `git_status` names the direct line diff `target_diff` and includes
`behind_count`, `base_source`, `base_sha`, `tracking_relation`,
`upstream_ref`, `sync_target` (`kind`, `label`, `sha`, `ref`, `fallback`) and
`host_ahead_count`/`host_behind_count` (against the host branch; a count is digits, `"?"` or `"missing"` when the container lacks the target commit); old `ahead_diff` field selection was retired (configured uses
warn, explicit selection errors). Submodule line fields are `target_ins` /
`target_del` rather than `ahead_ins` / `ahead_del`.

**CPU** and **DOING** say what a container is working on right now. CPU is
the share of a core it is burning, `top`-style — `182%·4` is 1.8 cores of
the 4 it is allowed — and DOING names the programs burning it
(`claude, pytest x8`, where `x8` counts processes of that name). Only
programs above 5% of a core are listed, so an idle container reads `—`
rather than a list of daemons. Both are read from the host's own `/proc`,
so they cost no command inside the container.

**AGENT** says whether an agent session inside the container needs you:
`claude: waiting 4m` (it is waiting for input, and has been for four
minutes), `claude: busy 12s`, `claude: shell 20m` (idle, but a background
shell job it started is still running; the JailBee plugin's inbox follower and
other inbox waiters do not count, so a session running only those reads idle),
`claude: idle 2h`; `·2` counts several
sessions of one agent, and `—` means none is running. **AGENT_COMPACT** shows
each state as a mark with only the largest unit of its duration: `◆ 4m`
(waiting), `● 12s` (busy), `◐ 20m` (shell), `○ 2h` (idle). It names no agent and draws one
mark per live session: only the first of each state carries the age (`◆ 4m ● 12s ●`), the
rest are bare glyphs. In the dashboard a cell wider than 24 columns drops the ages, then keeps
as many glyphs as fit and ends with `+N` for the rest. A long idle time says
how cold the agent's prompt cache is. These columns read the session files and trust a file only
while a process of *that* container still matches it, so a crashed session
never reads as live. Under `ls --all`, only the current repo's rows are filled
in.

The default table is NAME, BASE, STATE, CREATED, NETWORK, WT, SYNC and MERGE. **IP**, **MEM**, **CPU**, **DOING**, **AGENT** and **AGENT_COMPACT** are *not* in
it — reach any of them from `ls` with `--fields ip,mem,mem_used,mem_pct,cpu,doing,agent,agent_compact,outbox`.
The dashboards' own default set adds **USED** and **MEM%** (`mem_used`, `mem_pct`), **CPU**, **AGENT_COMPACT** and **OUTBOX**, and drops **ISSUES** (OUTBOX counts PR and issue manifests together); **MEM**, **DOING** and **ISSUES** stay selectable in the dashboard settings;
choose either agent column in dashboard settings. **IP** is off by default in
both — enable it in the dashboard settings (see below) if you want it there
instead. CPU and DOING are *rates*, measured between two readings, so `ls`
takes a second reading (about 0.2 s) when you ask for either by name. Agent
status is not a rate: either `--fields agent` or `--fields agent_compact` takes
one reading and no pause. **MODE** is dynamic like JOB, TTL and PR: it appears
only once a mount-mode container exists, since on a clone-only host every row
would read `clone`.

**MERGE values**, in priority order — a live state always outranks a
prediction, because it describes what the container is doing *right now*,
not what would happen if you ran something:

| Value | Meaning |
|---|---|
| `conflict!` | Unresolved conflict in the container right now (unmerged paths). |
| `merging` / `rebasing` / `cherry-picking` / `reverting` | That operation is in progress in the container — conflicts already resolved, the commit (or `--continue`) is pending. |
| `conflict` | Prediction only: merging this branch into its base *would* conflict. Nothing is running. |
| `ok` | Prediction only: would merge cleanly. |
| `?` | The live state couldn't be probed. |
| `—` | No data — container stopped or in mount mode. |

`conflict!` and the four in-progress states win even when the *prediction*
against base is clean — a container left mid-merge by `jailbee git push
--current` shows `conflict!`, not `ok`, until you finish or abort it in
`jailbee shell <name>`.

Two more git-status columns exist, **off by default** (plus **H↑**/**H↓** — `host_ahead`/`host_behind` — which always count against the host branch, unlike ↑/↓ on a PR-bound row): **LOCAL ±**
(`local_diff`) and **L↑** (`local_count`) — the diff/commit-count between
the container's HEAD and the *host's currently checked-out branch*, as
opposed to SYNC's comparison against the sync target.
Opt in with `--fields` or the `ls:` config block. Either can show `?`: the
comparison needs one side to already hold the other's commit as an object
in the same repository, and JailBee never fetches or pushes to force an answer
out of a listing command — `?` means neither side happened to have the
other's tip; `jailbee git pull <name>` puts the container's tip on the host and
resolves it. `head_sha` and `remote_contained` are not columns, but appear
in the `git_status` field's JSON payload (`-o json`) for scripting — they
also feed the destroy guard's "commits not on the host" check (see `jailbee
destroy` above).

The two pairs count submodules differently, which is worth knowing when they
sit side by side. SYNC's diff (`target_diff`) excludes gitlink lines
(`--ignore-submodules=all`) and instead folds in each submodule's *own*
committed diff, so a pointer bump contributes the submodule's real content
delta. `LOCAL ±` uses `--ignore-submodules=dirty` with no per-submodule pass
(as does its host-side fallback), so the same bump contributes only the
gitlink's `+1 -1`. The two columns therefore report different numbers for
the same commit — intended, not a bug.

The column set for the table is configurable per repo or globally (`ls:` in
`~/.config/jailbee/global.yaml` / `.jailbee/config.yaml`) — see [Configuration:
`ls:`](../../../config.md#ls--remembered-columns).
It narrows the **table** only: `-o json` keeps its own built-in field set
regardless of `ls.fields`/`ls.hide` (an explicit `--fields` flag still
narrows JSON too). A repo block overrides the global one field by field
(`hide` alone in the repo keeps the global `fields`); a `hide` list
*replaces* rather than extends.

### `jailbee dashboard` (alias: `jailbee tui`)

Both dashboards use compact presentation, without changing `ls` or JSON:
ST = state (▶ Running, ■ Stopped, Ⅱ Frozen), LOOSE = empty for strict, red ● plus the remaining auto-revert time (`● 45m`, `● ∞` = no deadline) for loose,
AGE = elapsed container age, AI = compact agent status (✖ API error with its kind, ◆ waiting, ● busy,
◐ shell = idle with a background job other than the inbox follower, ○ idle) plus the age of the latest real event across live sessions,
not the time spent in that state. Assistant text, thinking, tool calls and tool
results count; prompts and metadata do not. Unknown event ages have no duration.
A bright ○ has activity under 30 minutes old. Container details show activity age
and the selected session's state duration separately, e.g. `active 14s ago (busy for 23m)`.
USED / MEM% = memory in use and its share of the limit; OUTBOX = `✉N` staged PR and issue manifests (the dashboards' PR cell shows only `#N` / `#N↓`). BASE ↗ means tracking; MODE uses cln/mnt; WT/SYNC/L DIFF
use ✓ for clean. SYNC compares against the sync target and shows its marker
once, followed by aligned ↑/↓ counts and the diff last; separate legacy fields
are unmarked. L DIFF compares against checked-out host HEAD. A PR-bound container's details card adds a git row per
target (host branch, PR #N head) with its ↑/↓ and short sha, the sync target
marked. TUI details retain network expiry times. DOING uses ×N process counts. JOB
shortens working verbs and uses auto:stage, while failed and (dead) remain distinct.
Full AGENT and MERGE stay unchanged. `h` shows the TUI legend.

Live, auto-refreshing TUI of all JailBee containers across registered repos + the cwd
repo, grouped by repo. Keys: `↑/↓` or `j/k` move (spans repos; repo headers
are cursor stops, not skipped), `Enter` action menu (on a repo header, a repo
menu with New container, New from PR, Credential group, `Network → Egress…`, Apply config, `Diagnostics →` (doctor, disk usage), Prune stale containers and Fold/Unfold (orphan repos
only offer Fold/Unfold; on a container, its action menu),
`Space` on a container marks it (and moves down), on a repo header it folds/unfolds
(in the settings overlay: toggle the selected setting); Shift+↑/↓ marks while moving,
Esc clears the marks, `v` show/hide the details panel (the highlighted row's full
details at the bottom of the full-screen frame, growing into spare rows with a busy agent's full last message and recent steps; the action menu opens to its right; persisted; long lines wrap, and a card taller than its room scrolls with the wheel, `PgUp`/`PgDn` or its scrollbar; `+`/`-` make it bigger/smaller and `=` resets its size (height at the bottom, width on the right), and dragging its top border (bottom) or left border (right) resizes it with the mouse; height and width persist; `L` cycles its side bottom → right → auto (persisted; right: a column beside the table, a third of the width within 40–80 columns, the table keeping its first column plus 20 and scrolling sideways; auto: right when the unscrolled table plus the panel fits the terminal, else bottom; on the right an open menu sits above the details at the top of the column, widening it if needed)),
`F2`/`S` settings overlay (Fields, Repos, Visibility and Notifications tabs: columns, folding, which repos show; on Fields, `Shift+↑`/`Shift+↓` moves an enabled column — never across `name`, which is always first and cannot be turned off; newly enabled columns are appended), `<`/`>` sort the rows by the previous/next shown column (with a "default order" stop: newest first), `I` reverses the sort, and a click on a column header sorts by it (the first click uses the column's first direction — most numeric columns (`created` (AGE), `cpu`, memory, git diffs and counts) largest first, text columns, `pr`, `ttl` and `loose_until` ascending, and `state`, `network`, `job` and `agent` by rank rather than alphabetically — running first, loose first, live jobs first, the agent most in need of you first — a second click flips); the sort column's header carries `▲`/`▼`, rows with no value go last in either direction, and rows sort inside each repo group (groups never move); forks (`jailbee fork`) are then listed directly under the container they were forked from, indented with `└` whatever the sort, and a fork whose source is gone is marked `⑂`; a sort column that is not enabled, or not shown because every value in it is empty, sorts by the default order (the sort is kept and applies again when the column is shown); sort and column order are remembered per front-end. `o` optimize the column widths once
from unfolded visible data (widths are also fitted on opening and once more on the
first refresh; settings changes restore the default widths; session-only; retained on refresh and resize; press again to recompute — which selected columns show is recomputed on every refresh: a column with content appears, an all-empty one goes),
`←`/`→` scroll the columns sideways when they do not fit the terminal: the first
column stays put, a dim `‹`/`›` marks columns out of view, and a column cut by
the edge ends in `…` (session-only; reset by `O` and settings changes), `F5`/`Ctrl-R` force refresh, `h`/`?` keybinding
help, `q`/`Ctrl-C` quit. The action menu opens *inline below the table* — the
dashboard stays visible and keeps refreshing behind it; a table taller than the screen scrolls to keep the cursor visible (with a scrollbar; the wheel scrolls without moving the selection); `↑/↓` then move the
menu cursor, `Enter` runs the entry — or press the key shown in brackets beside it (`[g] Git & PR →`, then `[u]` inside; keys are per menu level) — `Esc`/`q` closes it (`Ctrl-C` quits from
the plain view, menus and panels; at an inline prompt or picker it cancels just
that question).

Container actions group network mode switches and `Egress…` under `Network →`;
a loose container also gets `Extend loose…`, which asks for a new TTL counted
from now (the same as re-running `jailbee net loose`); stopped containers retain the read-only Egress view even though they have no
mode switch. The inline Egress panel lists classified config, repo-local,
legacy and container entries. Press `a` to add or `r` to remove the selected
override; config entries and inherited repo entries in a container panel are
not removable. Repo-level removal removes all stored copies of an entry, so a
duplicate local/legacy entry is not presented as a single-source deletion.
Changes run through the CLI from the selected repo, preserving DNS validation,
ACL updates and repo `jailbee apply` advice. A change that works closes the
panel and the menu behind it; a failed one keeps the panel open for a retry.
Over SSH, the read panel requires `net egress ls`; add/remove require their own permitted command leaves, and
`restrict_host: true` keeps them unavailable even under a full command policy.

`A` (or `Accounts` under `Global ▸`, not the repository menu) opens the credential-group overlay — every credential group and stored
login on the host, as `jailbee account ls` lists them. `Enter` on a row offers
what applies to it: use a stored login in a group, park a group's live login,
use a parked login in a group, delete a parked login, or remove an unused group
(deleting and removing ask for confirmation, with "No" first). `n` creates a
group. The repo and container menus carry `Credential group…` to change which
group a repo (`account group set`/`unset`) or a single container (`account
group use`/`reset`) follows. Changes run the real `jailbee account …` commands
in the selected row's repo; a refusal (for example a running agent) is shown
as a notice — use `!` with `--force` to override, while a change that works
closes the overlay. `Esc` backs out of each question to the overlay, and
closes the overlay itself.

The repo menu also carries `Apply config…` (runs `jailbee apply` in the terminal, optionally with `--no-restart`; its restart question is asked there), `Diagnostics →` (`doctor`, paged locally and printed with a pause over remote SSH; `disk-usage`) and `Prune stale containers…` (`jailbee prune`, which asks about each container). While a repo owes `jailbee base build` or `jailbee apply` after an upgrade (the advice `jailbee ls` prints on stderr), its header shows `⚠` and its card lists the notice with clickable `[run jb apply]` / `[run jb base build]` and `[dismiss]` links, plus `[run jb upgrade (all repos)]` when two or more repos owe something; the repo menu mirrors them as `[b] Run base build`, `[i] Dismiss notice…` (same effect as `jailbee dismiss`) and `[U] Upgrade all repos…`, each shown only while it applies. Deprecation notices scoped to the repo's config (such as a retired key) appear on the same card with `[dismiss]` only, no run link. Over remote SSH the run links and menu entries follow the session's policy, and `[dismiss]` / `Dismiss notice…` are hidden. The container menu adds `Snapshots →` (create with a timestamp or a typed tag, restore or delete after a confirmation), `Mounts →` for the repo's `optional_mounts` (one panel listing every configured kind: choosing an unattached kind mounts it, an attached one unmounts it), `Orchestration →` (`G`; grant by profile or with defaults (the menu stays open after granting so the new grant can be edited in place), edit the limit, operations, mounts, loose and egress in place, edit the [publish rights](https://jailbee.gisgro.io/docs/orchestration/#publish-the-orchestrators-own-outboxes) — a `Publish issues…` sub-menu of per-kind toggles, foreign issue rights typed as `owner/name, …: kind, …` (empty clears), PR and PR-review toggles and the hourly rate; over remote SSH a right is offered for adding only when the session could publish it by hand, while turning one off is always offered — re-apply a profile, save the grant as a named profile, or revoke after a confirmation; each change runs as a notification-queue entry in the shared state service, so the web dashboard sees it too; the web dashboard's `Orchestration…` opens the same editor as a dialog, with the same rows, commands and remote bounds (checked on the server against `remote.web`) — hidden for child containers and mount-mode containers, and over remote SSH when the session's policy forbids `orchestrate`), and `Autostart →` for eligible re-run, status, cancel and profile actions. Over remote SSH an entry appears only when the session's policy permits its command; `apply` and `mount` manage the host, so `restrict_host: true` keeps them hidden.

The terminal dashboard's notification badge separates running actions (`⟳`),
pending questions (`?`, theme accent, omitted when zero) and failures (`✗`, red).
Queue rows show questions as "awaiting answer" in the accent colour, not as errors.
Click any badge count or press `Q` to open the queue. Background actions are
hosted by the shared state service. Entries, live output and dismissal are shared
by dashboards in the same repo scope; reconnecting includes output so far.
A service restart marks unfinished entries as "interrupted", in the failure
colour and count. Merge, pull and PR push run as ordinary background actions:
output stays in the queue, failures show a notice with the last output line and
a failed entry, and running actions do not block terminal hand-offs. The service
publishes pending questions to dashboards in scope;
a dashboard that started the action, or answered one of its questions, opens
one at once while it is on top (no other overlay, not handed off; user input
does not defer it, and the modal ignores key presses for its first half second)
until `Later` there puts the action aside; other dashboards leave them pending. Answering or aborting from an allowed
dashboard settles the current question once; a modal answered elsewhere closes
with a notice. `Later` remains local and does not answer the command. Neither
questions nor their answers are persisted. Finished informational history retains the
newest 100 entries per repository and follows the configured archive expiry; failed
and interrupted entries retain a separate newest 100 per repository with no age cutoff.
Older failures can be evicted without dismissal. Running and awaiting entries are never pruned. Closing a dashboard does not cancel its actions or questions and asks
no quit confirmation. The service's idle timer starts only after no clients or
live work remain. Remote start, answer, abort and dismissal requests are checked against
the transport's host-side policy; a disallowed question is read-only with
"answer in a local dashboard". When upgrading with live actions in an older
service, wait and drain is the local dashboard's default; replacement explicitly
interrupts its action process groups. Remote dashboards cannot replace or drain
the shared service. Accepted bulk actions keep running after the initiating
dashboard closes. Git batches run sequentially, once per repository; parallel
web verbs launch once per container without waiting for other children or their
questions. Repo-free queue entries and questions are hidden when the action's
stored exclusions do not cover the viewer's current repository exclusions.

The menu, in order: `Attach tmux`, then `Launch →` with one "Launch
`<name>`" entry per app the repo's GUI registry declares (browsers, the
JetBrains IDE, and any `apps:` entries, in that order — empty repos get none),
then `Outbox` (on a running container, left out while both its PR and
issue outbox are empty — it moves to the very top as "Outbox (N pending)" while the PR or issue outbox
holds staged manifests; it opens the Outbox box: the proposals as a tree
beside a preview, with `Space` mark (a row and everything under it), `d` delete
(one "No"-first question naming exactly what goes), `p` publish the marked
proposals, or the one under the cursor (CLI questions open as modals; marked proposals share a plan preview;
a description awaiting its PR or a pinned source runs `pr push` /
`submodule pr push` through the shared action runner, after the manifests, the first failure
stopping the rest; output, URLs and failures stay in the notification queue), `X` clear, `v`/`m` preview and raw
manifest, `f` full-screen preview reader (`f`/Esc back), `r` refresh and Esc back; keys the SSH policy refuses are not
offered). The container context menu starts with Attach, Shell and Outbox,
then Agent (`i`), Git & PR (`g`), Network (`w`) and Lifecycle (`l`).
Lifecycle holds snapshots, autostart and memory; Git & PR includes Fetch PR
from GitHub (`F`) and Bind / Unbind (`B` / `U`).
`!shell` opens it. Each entry appears only
when it would do something:

- `job clear`/`job log` need a background-job row (`job log` follows a live
  worker's log and prints a finished one once);
- `pr open` needs a known PR;
- `pr`, `git push`, `git push --pr`, `git pull` and `git diff` need a **running
  clone-mode** container (a stopped or `--mount` container has no clone to
  publish from);
- `git push --pr` ("Refresh from PR head") also needs a **review** PR — one
  JailBee did not open from the container's own branch, the `#123↓` case in the
  PR column. On an authored PR the head is downstream of the container, so the
  refresh could only be a no-op;
- `git pull` also needs commits ahead of the base, and `git diff` something to
  show. A git status that is merely *unknown* — while the
  service has not yet run its first git probe, or with `dashboard.refresh.git: false` — hides nothing: a missing column is not evidence of a
  clean tree.

A builtin's "Launch `<name>`" entry (a browser or the IDE) dispatches a bare
`jailbee <name> <container>` — each is a real top-level command that takes
the container as a plain positional. An `apps:` entry's "Launch" entry
dispatches `jailbee apps run <name> --container <container>` instead — the
same command `apps run` documents above, with the container passed as its
`--container` option rather than a positional — regardless of whether the
entry set `top_level: true`, so it launches correctly either way.

The terminal draws the shared context menu tree. A container menu ends with
`Repository ▸` (`,`), then `Global ▸` (`.`); a repository menu ends with
`Global ▸` (`.`). Repository sections are Create, Configure, Maintenance and
Base image; global sections are System, Views and Settings. Stop all and Resume
are available under Global from every context (Resume only when eligible).
Accounts and Notifications are global; the separate repository Accounts and
Sent entries are removed (the repository Outbox slot is reserved for its dialog).
Headed sections indent their actions and the cursor skips the headings.
Snapshots, Mounts, Services and Orchestration open as submenus. `Q` opens
Notifications over any dashboard panel, including Outbox; `Esc` restores
that panel. Use `F6` while typing in an inline input. Refused actions stay visible but disabled with their reason. Esc returns one
submenu level, or to the table when opened there by a direct letter. Enter,
F10 and existing table letters keep their meanings; no Ctrl+K binding is added.

A row's actions are its menu's letters; most work in the table without
Enter: `g` opens Git & PR → on a container or the Agent picker on a repo row.
F10 / the title's left-edge ☰ opens Global: Stop all…, Resume…,
Accounts (`A`), Notifications (`Q`), Desktop notifications: on/off (`F8`),
Global config (`E`), Settings (F2), Help, Quit.
Stop all and Resume run `jailbee stop --all` / `jailbee resume` through the
action runner, with CLI questions waiting in Notifications (`Q`) until selected
(Enter or click opens the question modal) and results kept there too; no
selected repo is needed. Resume uses the state service snapshot: eligible saved
containers offer it, as do running in-scope containers whose Incus `last_used_at`
start identity differs from the host's completed/skipped boot record. A matching
record hides Resume in steady state, including after successful `jailbee apply`
restarts. After upgrading from an older version, running containers without a
record offer it once; Resume verifies or completes setup and records that start.
Unregistered orphan groups never offer Resume. Registered repos with unloadable
configs offer local-only Resume for saved containers or running containers
needing setup, so the command can report the error and recovery hint. No guest
boot marker is probed on refresh. Stale interrupted-stop entries for running
containers do not count as saved work. An unreadable journal offers local-only
Resume so the command can report the error. Remote policy disables refused menu actions and
limits stop/resume to visible repositories. Escape or
an outside click closes it.
With a container highlighted, `l` opens `Lifecycle →`, `t`
attaches tmux, `s` opens a shell (or starts a stopped container), `p` opens
`PR →`, `a` `Launch →`, `w` `Network →`, `f` forks, `R` renames, and so on; the
menu's own letters then carry on inside the level (`Enter` `g` `u` updates from base,
`l` `D` destroys, `a` `i` launches the IDE). Enter opens the same menu to show
the letters. A letter fires only when its entry is offered for that container
— the gate is the menu itself, so a Stopped container has no `t`, `a i`/`a c`
need `jetbrains.enabled`/`browsers.chrome.enabled`, `p` needs a known PR,
`g u`/`g d` need a running clone-mode container, and orphan rows have none of
them; a letter nothing owns does nothing. With marks, the letters are those of
the *N selected* list (`m` merge, `u` push, `l` pull, `s` start, `r` restart,
`H` stop, `n`/`w` network strict/loose, `R` clear name, `o` mounts, `D` destroy). The
dashboard keeps only the keys no menu has: movement, `Space`, `n` new container,
`e`/`E` config, `A` accounts, `O` optimize, `F5`/`Ctrl-R` refresh, `v`, `L`, `M`,
`S`/`F2`, `<`/`>`/`I`, `h`/`?`, `!`, `q`. Letters that would clash move in the
menu (`N` snapshots, `T` autostart status, `X` prune stale containers, `H`
stop).

`n` creates a container in the repo the selected row belongs to. It asks for
a branch name and a base branch — the base is a separate field because
`jailbee new` forks a new branch off `default_branch` when its second
positional is omitted, so leaving it implicit would fork off the wrong branch
— then asks for the autostart profile and runs `jailbee new --background`
detached without releasing the terminal. If preflight needs an answer (reusing
an existing branch or widening network access), the shared create runner retries
the command through the prompt channel and queues its question in Notifications
(`Q`); selecting the entry opens its modal. It
never adds `--yes`. Declining reuse shows the CLI's "Pick a different name"
hint and is not a failure. A failure before the background worker starts,
including an inability to spawn the command, stays in Notifications (`Q`) with
its output until dismissed; a successful worker is tracked by its job row.
A row in an orphan group (no repo config) gets a notice explaining why nothing
happened.

Prompt-channel confirmations show two compact rows, "No" then "Yes", with
only a full-width highlight marking the answer Enter chooses. Up/Down, Left
and Right switch rows; y/n answers immediately. Without action buttons, Tab
switches rows and Shift-Tab focuses overflowing details (or switches rows when
they fit). With action buttons, Tab moves through the controls.
Esc means `Later`, leaving the action question pending; Ctrl-C means
`Abort command`. The highlight starts on the command's default ("No"
if absent). Destructive questions always start on "No" and have a red frame
and `DESTRUCTIVE:` title, not a red answer row.

The repo-header menu's **New container…** runs this same flow; orphan repo
headers only offer Fold/Unfold because there is no directory to create in.

`F2` (or `S`) opens a settings overlay drawn below the live table: `↑`/`↓`
move, `Space` toggles the row under the cursor, `Tab` switches between the
Fields, Repos, Visibility and Notifications tabs, `Esc` closes. The Visibility tab's first row, **Show system status**, shows or hides the one-row host memory, storage pool and root filesystem bar above the table (on by default, persisted); **Show empty repos** follows it. On Fields, `Shift+↑`/`Shift+↓`
moves an enabled column (never across `name`, which is always first). Changes apply and persist immediately
— there is no OK/Cancel. This is where the TUI's own column set and folded
repo groups live now, with its column order and row sort (in `state.sqlite`'s `view_prefs` table); the `dashboard:`
column keys are gone in 2.0 (see
[Configuration](../../../config.md#ls--remembered-columns)).

Archive entries expire one hour after they finish and enter the archive by default.
Set host-global `dashboard.notifications.archive_expiry` in
`~/.config/jailbee/global.yaml` to a duration using `s`, `m`, `h` or `d` (for example `30m`, `24h` or `7d`), or
`0`, any zero duration such as `0s` / `0m` / `0h` / `0d`, or `never` to disable expiry. To apply changes, close
every terminal dashboard and every browser tab showing the web dashboard, then
wait about a minute for the state service to exit; the next dashboard starts it
with the new setting. Questions and waiting agents do not expire. Failed/interrupted
actions retain the 100 newest per repository without an age cutoff; `action_failed`
notices retain 100 globally, and older failures may be evicted without dismissal.
Resolved notices retain the existing seven-day / 100-entry limit; informational
command history keeps its 100-entry cap. Archive entries never raise a badge. The
web three-dot menu lists up to five important notifications plus running actions
and jobs, with spinners. Answer reopens a pending question. Stop asks for
confirmation; in the terminal notification list use `s` on the selected action.
Supported browsers sync system swipes across devices: one-shot notices are
marked read, but a question stays pending. Push notifications for dashboard
command questions open Answer; Later does not close the push. Swipes on a
screen-locked login affect only that device. **Dismiss all (N)**
clears all eligible archive entries, failures and failed job rows, including unseen
rows, never unanswered questions, waiting agents or running work. N is the number
of swept rows and appears in the accessible name. The sheet keeps informational
rows in a collapsed **Archive (N)** with **Clear archive**.

The **Notifications** settings tab controls desktop notifications: enabled,
`auto` / `dbus` / `osc` / `off`, OSC 9 (otherwise OSC 777), and each type
(`waiting`, `questions`, `child`, `action_failed`, `agent` on by default;
`action_succeeded` and `cache_cooling` off). Changes persist under `dashboard.notifications` in
host-global config, not `view_prefs`, and apply immediately to this dashboard.
Remote SSH notifications default off, independently of local `enabled`.
**F8**, Global > **Desktop notifications: on/off** and the Notifications tab
persist `dashboard.notifications.remote.enabled` remotely; all other notification
preferences stay read-only there. Locally F8 and the menu toggle `enabled` instead.
The remote switch is host-global across JailBee remote SSH sessions
(`JAILBEE_REMOTE_SESSION` or `JAILBEE_REMOTE_TRANSPORT` set), and shares the local
type list. Ordinary SSH logins (`SSH_CONNECTION` or `SSH_TTY` only) keep the local
`enabled` switch and full notification-settings editing. F8 reports the new state
and its local/remote scope. Auto selects `notify-send` with `DISPLAY` or
`WAYLAND_DISPLAY` plus a session bus, OSC otherwise and always over either kind
of SSH; only JailBee remote sessions need the separate remote opt-in.
Optional `gdbus` closes resolved desktop notifications and detects actions;
a supported click attempts X11 terminal focus through `wmctrl`/`WINDOWID`.
OSC is sanitized, informational and cannot withdraw resolved notices. Notices
present when the dashboard starts are not shown; reconnects do not repeat
already delivered keys during a dashboard run. In the web dashboard, one-shot
notices (agent messages, child reports, finished actions) clear when their
session or container is opened or the notification is clicked. Informational
archive notices follow the configured archive expiry. Failed/interrupted actions retain the 100 newest per repository without an age cutoff; `action_failed` notices retain 100 globally, and older failures may be evicted without dismissal.

Inside a container, `jailbee notify [TITLE] [--body TEXT]` queues a plain-text
notification and exits 0 without waiting for delivery. Title/body limits are
80/300 characters (truncated with a warning). The host names the container,
fixes the target and folds excess beyond 1/10s or 20/hour into `+N more`
(updated at most once a minute).
Use for long work finishing or blockers, not routine progress. `jb apply`
attaches the spool to existing containers; no base rebuild is needed.

Output is not lost when an action prints something. `git diff` opens in
`$PAGER` (`less -R`, then `more`), with colour forced past the pipe; `pr`,
`git push`, `git pull` and `job log` run in the foreground and then wait for
Enter, because the dashboard repaints over the screen the moment it returns.
Prompts those commands would normally ask (`git push`'s merge/rebase picker,
`pr`'s branch-name confirmation) use the shared prompt channel for background
actions. The terminal dashboard shows the running action in its queue and status
line until its first question arrives. In the web dashboard, mutations normally
run in the background. **Show diff**, **Job log** and **Autostart Status** open
output directly. Command questions can open automatically; the dialog closes
when a mutation answer is accepted unless you opened the log yourself.
**Continue in background** closes the log without stopping the command.
**Show output** on the toast or the notification list reopens retained output.
The initiating tab shows one bulk toast with success, failure and not-run counts.
Other tabs may show a normal failure notice once per batch. Each target has a
selectable log; **All output** retains shared setup and summary text for
multi-container Git commands. The shared PR menu says **Create PR** for known
absence, **Update PR #N** for a known matching open PR, and **Push PR…** when
the target or status cannot be verified or background lookups are disabled
with `pr.autofetch: false`. The command rechecks the target and status when
run. Web action menus are pushed when
they change, never re-requested. Cancel on a question records **Cancelled**,
not a failed action; Stop in the notification list records **interrupted**. **Clear archive** clears finished informational
history; **Dismiss all (N)** batches eligible archive entries, dismissable failed
actions and failed job records, including rows not visible in the five-item menu.
N is the total swept count and appears in the button's accessible name. Job
dismissal is view-only and never changes the underlying job. The web sidebar hides rows immediately,
shows **Clearing…**, and restores rejected rows with their reason. Terminal-started
finished entries can also be dismissed from the web within repository scope. Slow
confirmations never restore dismissed rows; explicit refusals show their reason.
Dismissing a browser-local notice is final.
Web **Dismiss all (N)** is unavailable with commands disabled and audits each accepted
or refused row. **Clear archive** remains separate and clears only informational
history. Closing a question or choosing **Later** leaves it pending.

The first Web Outbox load shows skeleton rows and a Refresh spinner; manual
Refresh spins too, but the automatic 30-second refresh is silent and retains the
content. Reads use the timeout advertised by the server and do not serialize
retries behind a closed dialog.
View reads are bounded (four globally, two per connection in each server); a busy
error means retry after another view finishes, including a read whose dialog or
connection has closed. Reads do not consume database or answer-policy workers.
With a container/transcript open, another same-repository container's Git menu
offers both concrete merge directions; normal running/clone and remote command
checks still apply, and the explicit merge asks only confirmation. After accepting
the card's target picker or an explicit confirmation, the source card and its
three-dot action button show **Merging into target…** until the action finishes or
fails, also after reload or on another device. Session restart replaces the process
in the existing tmux pane and follows the exact new session. An accepted restart
survives a brief disconnect (up to one minute); repeat clicks reopen its pending
question or progress dialog. Unavailable action clicks show a reason toast.
Every dashboard shows
what one shared background service (`jailbee _state-service`, started on demand,
exits 30 s after the last dashboard closes) gathers; the pace comes from
`dashboard.refresh` (`interval` 3s, `git_interval` 10s, `git`, `agent_activity`) in the *global*
config (`agent_activity: false` stops the service reading an agent's
transcript, so the details panel shows no activity lines), and the service log is `~/.local/state/jailbee/state-service.log`.
A dashboard running `tmux`/`shell` does not
make the service gather. Requires a TTY on stdin, stdout and stderr (`jailbee dashboard 2>file` is refused). Orphan containers (jailbee-managed but
repo not registered) get a small menu in the terminal dashboard — Attach tmux, Open shell, Start/Stop, Destroy — running `jailbee orphan …`; remote SSH sessions show them view-only.

`Space` toggles a container's mark without moving the cursor. Marked rows show `●`;
while anything is marked, Enter on a container opens an *N selected*
menu and `D`/`u` act on the marks. Start, stop, restart, network and destroy run in
parallel (one notice at the end; succeeded rows are unmarked, failed or skipped stay
marked; destroy asks once, "No" first). Git push and pull run once per repo in the
terminal through the CLI's multi-name form. The TTL picked for a bulk `net loose` is passed
as `--for` to every marked container, including those of repos configured not to revert. In
the terminal dashboard, `Mounts…` (`o`) lists each `optional_mounts` kind the marked
containers' repos configure, as `mount (N)` — `renew TTL (N)` for those already attached —
and `unmount (N)`; the chosen one runs in parallel with one TTL asked once. In
the terminal dashboard, with marks present, Enter or right-click on any container row opens
the *N selected* menu for the marks, even if the cursor row is unmarked.

**Merge this container into…** (`Git & PR →` `m`) picks its targets in the
terminal dashboard's table. The *N selected* menu deliberately keeps **Merge into…**
for multiple sources. With every column in view, the sources (the
highlighted container, or the marked ones — all in one repo) show `◆`, rows that
cannot be a target (another repo, stopped, mount mode) are dimmed and skipped by
`↑/↓`. Entry keeps an eligible highlighted row; otherwise it moves to the next
eligible row, or the previous one if none follows. `Space` toggles a target's mark
without moving the cursor, `Enter` runs
`jailbee merge <sources> --into <t>…` over the marked targets (none marked: the
highlighted row), `Esc` cancels and gives the bulk marks back; a successful
merge unmarks its sources. A line under the table names the sources and targets
throughout, and a source that disappears in a refresh ends the mode. The web
dashboard's bulk **Merge into…** has the same mode in its list (dimmed rows,
click or Space picks, Enter or **Merge** runs, Escape gives the selection back);
it runs the merge with `--confirm`, so the CLI's own question arrives as a
command question in that tab.

Mouse (on by default; `M` toggles it for the session, `dashboard.mouse: false` in
the global config turns it off): click selects a row, double- or right-click opens
its menu, Ctrl+click marks a row (a Ctrl double-click is two toggles), `▾`/`▸` folds a repo, `‹`/`›` scroll the columns, menu and picker entries,
suggestions and settings tabs are clickable; the wheel scrolls the view, never the
selection; Shift-drag still selects text. The `!` line and every question edit like a
text field, and keys typed ahead act in order on what the key before them opened.

### `jailbee job`

Job liveness is sampled with its tracking row, consistently with `jailbee ls`
and the dashboard snapshot. A worker finishing successfully does not turn an
older snapshot into a dead-job warning between refreshes. A worker killed
mid-job still shows as dead on the next snapshot while its tracking row remains.

| Command | Notes |
|---|---|
| `jailbee job ls [--all-repos] [-o json] [--fields …]` | List in-flight and failed background jobs with phase, pid, age, error and log path |
| `jailbee job log [NAME] [--follow] [--started-at TIME]` | Print the worker log of a background job, including a detached autostart run. `--follow` streams the log until the job ends. `--started-at` (ISO time) refuses when the current job is not the one that started then. The exit status reports whether the log was read, not whether the job succeeded. |
| `jailbee job clear [<name>] [--all]` | Acknowledge a dead background job — clears the `failed`/stale record without touching the container. Refuses a job whose worker is still alive. Leftover *boot* records need no acknowledging: a `jailbee start`/`jailbee restart` that completes clears its own |

A `failed` job is a database record, not a container state: the container
(if one was created) is left running untouched. `jailbee job clear` is how you
acknowledge it; besides `jailbee destroy`, the only other thing that drops a
record is a `jailbee start`/`jailbee restart` that completes, which clears the
leftover *boot* record it supersedes (a failed create's record survives — the
container's setup never finished, and a reboot doesn't finish it).

### `jailbee disk-usage` / `jailbee prune`

`disk-usage`: breakdown by component. Golden-image sizes come from the Incus
API; container/snapshot sizes live on root-only storage-pool paths, so they
show `n/a` unless you run `sudo jailbee disk-usage`. `prune`: interactively delete
stopped containers older than 30 days (`--yes-to-all` to skip prompts).

## Enter & run

| Command | Notes |
|---|---|
| `jailbee shell [NAME]` | Interactive shell, lands in `~/<container_prefix>` (the clone); falls back to `$HOME` if there's no clone. Waits if the container is being created in the background. |
| `jailbee console [--repo PREFIX]` | Interactive `jb[<prefix>]>` prompt on your own terminal: run jailbee commands without the prefix, with completion and history. Starts in the registered repo containing the cwd (or asks); `repos` lists the registered repos, `use [PREFIX]` switches repo; a line's global `--repo` runs only that command elsewhere without changing the selection. `dashboard` opens the dashboard, `help` lists commands, `exit` leaves. Unrestricted locally; not runnable as a one-shot over remote SSH. Bare `jailbee` on a terminal opens `default_command` (`dashboard` default, or `gui`/`console`/`help`) from `global.yaml`; off a terminal it prints help, exit 0. |
| `jailbee tmux [NAME]` | Attach the autostart tmux session (where `background: true` steps run). |
| `jailbee exec [NAME] -- CMD...` | Run a command as the dev user. `NAME` comes first, so the command must follow it (`jailbee exec NAME -- cmd`); both are asked for on a terminal and are required arguments for you (exit 2 otherwise). `jailbee exec feat-foo -- pnpm test`. `--cwd home` runs from `$HOME` instead of the clone. Preserves `container.env` (routes via `incus exec`, not sudo). |

Tmux attaches (including the dashboard's tmux action) use a per-client grouped
session. New windows and splits start in the repository directory, even when
the attach command runs from elsewhere.
See [the attach behavior](https://jailbee.gisgro.io/docs/agents/#where-the-generated-launch-steps-go)
for window selection and detach behavior.

**Attaching over a failed background job.** `shell`, `tmux`, `ide` and
`chrome` all wait on an in-flight `jailbee new --background`. When that job
ended badly — an autostart step failed, or its worker died — but the
container is up, the command reports the failure, points at `jailbee job
clear NAME`, and asks `Continue anyway? [Y/n]` before going in: the failed
container is exactly what you asked to look at. `--force` (and a
non-interactive stdin) skips the question; both dashboards pass it, since
they already show the job state in the JOB column. Ctrl-C out of the wait
gets a similar offer for a container that exists but is still unfinished —
on stricter terms, since the interrupt is an explicit cancel: `Attach
anyway?` defaults to no, is asked even under `--force`, and is skipped
(exit 1) without a TTY.

The command still refuses, without asking, when there is nothing to attach
to (a create that died before the container existed) or when a destroy is
actively tearing the container down.

## Git bridge

All refuse on mount-mode containers. `jailbee pull`/`push`/`diff`/`fetch`/`checkout`/`retarget`/`merge`
are top-level aliases for the `jailbee git` forms. `jailbee merge` came last: the
bare `merge` verb used to name today's `jailbee git pull`, so it was withheld
until it was clear the ambiguity cannot bite — the merge target is never
inferred, so `jailbee merge <name>` asks which container to merge into (or, off
a TTY, errors naming `--into`) rather than merging into the host. With exactly one eligible container and no
NAME given, `push` / `pull` / `checkout` print a plan block (both branches,
both tips, the action) and ask `[Y/n]` before doing anything, so JailBee
choosing the container silently never means the direction is a surprise
(`confirm.auto_target`).

### Container → host

| Command | Behaviour |
|---|---|
| `jailbee git fetch [NAME] [-b BRANCH] [--as NAME] [--force]` | Fetch into `refs/jailbee/<short>/<branch>`, transport the submodule objects, then point the host branch **and every submodule's branch of the same name** at what the container has — **without switching the working tree**. Container must be running. `-b` = which branch to read from the container; `--as` = the host branch to write (default: the container's branch, or its PR head branch when set). A diverged host branch is left alone with a warning; `--force` overwrites it, except when it's the branch currently checked out (always refused there). Picker if no NAME. Switch the tree onto what was just fetched with `jailbee branch <branch>`. |
| `jailbee git checkout [NAME] [-b BRANCH] [--as NAME] [--confirm\|--no-confirm]` | Fetch + fast-forward (or create) the matching host branch, **and switch onto it**. Refuses on divergence → use `jailbee git pull`. `-b` = which branch to read **from the container**; `--as` = the branch written **on the host** (default: the container branch, or `user.jailbee.pr_branch` when set, which `--as` outranks). With one eligible container and no NAME, shows the plan-and-confirm block first (`confirm.auto_target`, default true); `--no-confirm` skips it. Off a TTY the block prints and nothing is asked. |

On every container → host command `-b BRANCH` names a branch **inside the
container**. A branch the container doesn't have is rejected before the fetch,
listing the container's actual branch names — it does not create anything.

### `jailbee git pull [NAME...]`

Fetch + **merge the container's branch into its base branch**
(`user.jailbee.base_branch`), default a `--no-ff` merge commit.

Several names are pulled in order, stopping at the first failure.

| Flag | Effect |
|---|---|
| `-b` / `--branch <b>` | Override branch detection. |
| `--ff` | Fast-forward only; refuse on divergence. |
| `--into <branch>` | Merge into this host branch instead of the recorded base. |
| `--current` | Merge into the host's currently checked-out branch (= `--into <checked-out branch>`); mirrors `jailbee git push --current`. Mutually exclusive with `--into`; errors on detached HEAD. |
| `--checkout` | If the target branch isn't checked out, check it out, merge, restore the original. Refuses on a dirty host tree. |
| `--cleanup` / `--no-cleanup` | Force both / neither of the post-merge steps (destroy container, delete merged branch). Otherwise governed by the `pull:` config block (`destroy_container`, `delete_branch` ∈ `prompt|always|never`). Cleanup failures are warnings. Cleanup is skipped when the pulled commits record submodule commits the host lacks (dangling gitlinks). |
| `--confirm` / `--no-confirm` | Show / skip the plan-and-confirm block shown when JailBee picks the container itself (one candidate, no name). Default: `confirm.auto_target` (true). Off a TTY the block prints and nothing is asked. |
| (no NAME, TTY) | Multi-select picker; pulls in order, **stops at the first failure** (remaining listed, not attempted). |

Conflicts leave the host tree in merge state — resolve and `git commit` (or
`git merge --abort`). Conflicting submodule gitlinks are merged automatically
first, at every nesting level; if that clears everything the merge commit is
made for you. Whatever is left prints in the `── Submodules` block grouped as
`auto-merged`, `in merge state — resolve these`, and `skipped, not touched`
(dirty sub-repo, or a gitlink on one side only). Every submodule is attempted
in one pass, so one run reports them all. `jailbee git push --merge` prints the
same block for the container side.

### `jailbee git push [NAME...]`

Send a host branch into the container's clone. Source/action from flags, config
defaults (`push.default_source`, `push.default_action`), or interactive when those
are `ask`. CLI flags always win.

Several names are pushed to in order with source and action resolved once; `--pr` and
`--force` take exactly one (exit 2 otherwise).

| Flag | Effect |
|---|---|
| `--from <branch>` | Host branch to send (default: host default branch). |
| `--current` | Send the host's current branch. Implies the local ref (no fetch). |
| `--merge` / `--rebase` | After transport, merge/rebase the pushed ref into the container's branch. Refuse on a dirty container tree; conflicts leave the container mid-op → resolve in `jailbee shell`. |
| `--plain` | Transport only, no apply. |
| `--ff` / `--no-ff` | How `--merge` merges; `--merge` only (exit 2 with `--rebase`/`--plain`/`--force`). `--no-ff` always writes a merge commit; `--ff` demands a fast-forward and fails on divergence. Default is neither: a fast-forward when the container is already on the pushed branch (which `--pr` always is), a merge commit otherwise — and when that fast-forward is impossible, JailBee prints both commit counts and asks whether to make a merge commit instead. Without a TTY it errors and names `--no-ff` rather than deciding. |
| `--pr` | PR containers only: re-fetch the PR head from GitHub into `refs/jailbee/pr/<N>/head` and push that exact ref. The fetch runs host-side, so the container needs no `jailbee net loose`. Refused on non-PR containers. Without a NAME, a TTY offers a single-select list of the running clone-mode PR containers (or uses the only eligible one); scripts pass the name. Mutually exclusive with `--from`, `--current`, `--from-origin` and `--from-local` (the ref is fixed). Both dashboards expose it as "Refresh from PR head". |
| `--from-local` | Push the host's local `refs/heads/<source>` and skip the host fetch. Use when the host has commits not yet pushed to origin. |
| `--from-origin` | Force `refs/remotes/origin/<source>` (overrides `push.push_from: local` and the `--current` default). |
| `--fetch` / `--no-fetch` | Run/skip `git fetch origin <source>` on the host before resolving. Default: `push.autofetch` (true). Only applies when pushing the origin ref. |
| `--confirm` / `--no-confirm` | Show / skip the plan-and-confirm block shown when JailBee picks the container itself (one candidate, no name). Default: `confirm.auto_target` (true). Unlike pull/checkout, this never triggers off a TTY: without an explicit NAME, `push` requires a TTY in the first place and errors before it lists containers, so the block is never reached there. |
| (no NAME, TTY) | Multi-select picker; source/action chosen once, applied to all. Failures **don't** stop the batch — ✓/✗ summary at the end, non-zero exit if any failed. |

`push.default_source` defaults to `base` (push the container's base branch in
without prompting); set to `ask` for the source picker.

**Which copy of the branch travels.** By default (`push.push_from: origin`,
`push.autofetch: true`) the host fetches `origin/<source>` and pushes that ref,
not `refs/heads/<source>`. `git fetch` only moves `refs/remotes/origin/*`; the
local branch advances on `git pull`, so for a branch nobody checks out on the
host (typically the base branch) the local ref is stale exactly when the user
just fetched — and pushing it would force-move the container's
`refs/jailbee/base/<base>` transport anchor backwards. That anchor is no longer
the status baseline. `--current`
always resolves locally; `--pr` sidesteps the question by pushing
`refs/jailbee/pr/<N>/head` verbatim. If the origin ref is pushed while the local
branch has commits it lacks, JailBee prints the count and points at `--from-local`.

**What lands in the container.** Always `refs/jailbee/host/<source>`
(force-updated). Plus `refs/jailbee/base/<base>` when the pushed source *is* the
container's base branch. Plus the container's own `refs/heads/<source>`, when it
can be fast-forwarded — otherwise an in-container `git rebase <base>` would use
a stale base, and the container can't refresh it itself (its `origin` is the
real upstream URL, so `git fetch` there needs network and credentials). That
last update is strictly fast-forward, never fails the push, and:

- **skips HEAD's own branch** — moving it would desync the index and working
  tree, and `receive.denyCurrentBranch` refuses a push into it anyway. Applies
  to a container forked from the base branch itself and to every `--pr` push (a
  PR container is checked out on the head ref); `--merge`/`--rebase` advance
  that branch themselves.
- **creates the branch when absent** — `git clone` gives the container only the
  host's HEAD branch, so a container created off `dev` from a host on `main`
  has no local `dev` until the first push.
- **reports a diverged branch and leaves it alone** — container commits on that
  branch are never discarded. Reconcile in `jailbee shell`, or compare against
  `refs/jailbee/host/<source>`.

The summary prints one line for created/fast-forwarded, a warning for
diverged/failed, and nothing when the branch was already current or is HEAD's.

### `jailbee git merge [SOURCES...] [--into TARGET]`

Merge one container's branch into another, **without a host checkout** —
objects travel source → host → target and no host branch, index or
superproject working tree is touched (a host sub-repo can still be created,
for a submodule born in the source container). The merge runs inside the
target on whatever it has checked out, so conflicts are resolved there, in
`jailbee shell <target>`.

| Flag | Effect |
|---|---|
| `--into <name>` | Container to merge INTO. Never inferred, but asked for when omitted on a TTY. |
| `-b` / `--branch <b>` | Read this branch from the source container. Only valid with exactly one SOURCE. **Not submodule-safe** — the transport enumerates the source's *checked-out* state, so a submodule that exists only on `<b>` never travels and the target's `submodule update` fails after the merge commit is written. Check the branch out in the container and merge without `-b` instead. |
| `--plain` | Transport the refs only; run no merge. The report says "transported", not "merged" — `--plain` is not a kind of merge. |
| `--confirm` | Ask once before merging, including one source into one target (`Merge c1 into c3?`, default No). Dashboards pass it for selected endpoints; without it no initial confirmation is asked. |
| `--ff` / `--no-ff` | How the merge runs; exit 2 with `--plain`. `--no-ff` always writes a merge commit; `--ff` demands a fast-forward and fails on divergence. Default is neither: a fast-forward when the target is on the branch read from the source, a merge commit otherwise — and when that fast-forward is impossible (both containers have commits of their own), JailBee prints both commit counts and asks whether to make a merge commit instead. Without a TTY it errors and names `--no-ff`. |

Several sources are merged **one at a time, in the order given**. The run
stops at the first conflict or failure and always prints what landed, what
stopped it, what was not attempted, and the command to resume where it left
off — that report is why multi-source is allowed at all. Each source that
lands also prints a `── Submodules` block naming the gitlinks its merge moved
(read inside the target container, since the merge commit exists nowhere
else); `--plain` merges nothing and prints none.

Either end may be omitted on a TTY and is then asked for — **sources first,
target second** — over the running, clone-mode containers only (mount mode and
a stopped container are refused at both ends anyway). The source prompt is a
checkbox that merges in the order the rows were **listed**, not the order they
were ticked, and says so; with `-b` it is single-select, because one branch
cannot describe several sources. Each picker excludes the other end's containers;
a container cannot merge into itself. Off a TTY both ends must be given.
Interactive pickers reuse state-service rows gathered within 30 seconds; reading
that existing snapshot has a 250 ms budget and never starts or upgrades the
service. With missing or stale state, containers are listed without git probes.
The selected endpoints are still checked by the merge's normal preflight.

```bash
jailbee git merge                        # pick the sources, then the target
jailbee git merge c1 --into c4
jailbee git merge c1 c2 c3 --into c4     # one at a time, stop on conflict
jailbee git merge c1                     # pick the target only
jailbee git merge c1 --into c4 --plain   # transport only
jailbee git merge c1 --into c4 --no-ff   # always a merge commit
jailbee git merge c1 --into c4 -b feat/x # read feat/x from c1
```

### `jailbee git diff [NAME]`

Default: direct committed-tree diff against the host's live target branch.
`--incoming` selects the contribution-only three-dot diff. `--wt` is
working-tree-only, `--all` combines WT with the default committed diff,
`--stat` summarizes either committed view, and `-b` overrides branch detection.
`--against COMMIT` (7-64 hex digits) compares the committed tree with that commit
instead, which the container must already have; it does not combine with `--wt`.
If the target ref or commit object is unavailable, the command errors rather
than using a pinned anchor or another branch.
Colour follows stdout; `--color`/`--no-color` forces it either way, which is how
`jailbee dashboard` keeps the diff coloured while piping it into a pager.

### `jailbee git retarget [NAME] [NEWBASE] [--merge]`

Re-point a container at a new base branch (also top-level `jailbee retarget`). Rewrites
`user.jailbee.base_branch`, so `jailbee git pull` and status' live host-target
resolution follow the new base. Built for **stacked-PR
chains**: when a parent PR (say `feat/a`) merges to `main`, retarget the dependent
container from `feat/a` to `main`.

The base may be a local branch or an already-fetched upstream branch, as with
`jailbee new`. Local wins when both exist; a remote-only base is anchored from
`refs/remotes/<upstream>/<NEWBASE>` without creating a local branch. The CLI,
terminal dashboard offer the same base candidates, excluding
the current base. Retarget itself does not fetch from the network.

| Flag | Effect |
|---|---|
| `--merge` | After retargeting, merge the new base into the container's branch (equivalent to a follow-up `jailbee git push <name> --merge`). Without it, JailBee just flips the label and prints the `jailbee git push --merge` command to run. |

## PR publishing

### `jailbee pr push [NAME]`

On a terminal, pending source proposals add a source picker: the container's own
branch first, then each proposal's title, head, base and file name. A selected
manifest follows the existing source publication gates and confirmation; cancel
publishes nothing. Own-branch descriptions and already-published source receipts
are not separate candidates. No sources means no extra prompt. The dashboard's
PR action offers the choice. It shows **Create PR** when it can confirm that the
unbound publish head has no matching open PR, **Update PR #N** for a confirmed
match, or **Push PR…** when it cannot determine the outcome or `pr.autofetch` is off.

Off a terminal, publish the own branch as before and print the pending count and
`--source-manifest <file>` / `jailbee outbox NAME` hints on stderr. Any explicit
own-branch option skips the picker but keeps that note: `--title`, `--body`,
`--base`, `--branch`, `--as`, `--pr`, `--stacked`, `--retarget`/`--no-retarget`,
`--ready`/`--draft`/`--no-draft`, `--description`, `--web`, `--ai`, `--no-ai`, `--no-outbox`
and `--no-submodules`. Only `--config`, `--force` and `--yes` preserve the picker;
force and yes carry over unchanged. An unreadable outbox does not block the own
branch. This selection does not apply to `jailbee submodule pr push`.

For a pinned imported source use `jailbee pr push NAME --source-manifest
FILE.json`. It publishes that ref at its recorded SHA independently of the
container's own PR. An existing PR supplies its actual head and base; a
conflicting manifest branch is refused. `--title`, `--body`, `--base`,
`--as`, `--pr`, `--stacked`, `--branch` and `--no-outbox` cannot be combined with this option.
A matching own-branch source uses the ordinary branch flow; if it has no description,
its numbered PR must match the container's bound PR. A rejected push or a reported
PR lookup error is retryable with the same command. An interrupted PR operation
remains uncertain: resolve it in the outbox before retrying. A differing proposal base is
warned about, and the resolved base is used. An unselected own-branch proposal is
named in a warning.
Non-fast-forward updates require `--force`. Pending source rows show
`awaiting-push` and `create_scope`; `outbox apply` (and `p` in the outbox)
hands them to this PR push. An already-published
source awaiting cleanup can remain `applied`; retry the same source push.
`jailbee pr ls` includes source branch binding rows; `jailbee pr unbind
NAME --head BRANCH` removes one such binding. `jailbee pr fetch [NAME] [--all]` refreshes a
PR-bound container's PR head on the host (the ↓ target) interactively; the
dashboard does it unattended every `pr.autofetch_interval` s while `pr.autofetch` is on.

Create or update the container's GitHub PR. Publishes the
container's branch to the GitHub `origin` by **fetching it to the host, then
fast-forward pushing under the host's credentials** — so, unlike `jailbee git push
--pr`, the network call happens host-side and needs no `jailbee net loose` on the
container. No PR yet → opens a **draft** PR; PR exists → the push updates it. On a
`jailbee new --pr N` container it asks once, as an arrow-key menu, what to
publish: the container's commits **into** PR #N's head, or a **new PR based on**
it (`--stacked`, below). The answer is recorded (`user.jailbee.pr_adopted` for
the first) and later runs need no flag; off a TTY the choice must come from
`--yes` or `--stacked`. Cross-repository (fork) PRs are refused with a
manual-push recipe. Once adopted (a PR JailBee did not create) the PR
description is never regenerated unless you ask — the interactive "update the
description?" offer is suppressed — and `--force` takes a second confirmation.

A container with no PR label gets the same treatment when its **branch** already
has one: before opening anything JailBee runs `gh pr view <container branch>` and, on
an open same-repo PR, asks `Push this container's commits to PR #N instead of
opening a new one?` (`--yes` skips; declining exits without publishing and points
at `--as`). Adopting records `pr` / `pr_branch` / `pr_adopted` but **not**
`pr_author`, so the hands-off rules above apply. A closed/merged or fork PR falls
through to opening a new PR with a printed reason; `--as` skips the lookup; the
lookup itself is best-effort (no `gh`/network → ordinary create path).

That lookup is by **name**, so it finds nothing when the container's branch is
not named like the PR's head branch. `--pr N` names the PR outright: it resolves
PR N, refuses a closed/merged or fork one (an explicitly named PR is not
something to silently replace with a new one), asks the same confirmation, and
records the same `pr` / `pr_branch` / `pr_adopted` labels — so the hands-off
rules apply here too. Already bound to N → no `gh` call and no prompt; bound to
a *different* number → confirms a retarget, which is also how a mistyped number
is corrected.

**`--stacked`** publishes to a PR whose **base is the reviewed PR's head
branch** instead of pushing into that PR — the "PR against a PR" case. It needs
a head branch of its own (`--as`, or Claude's proposal); publishing under the
reviewed head is exit 2, which is what `--stacked --no-ai` hits since the
proposed name then defaults to the container branch, which *is* that head. The
stacked PR is recorded under `user.jailbee.stacked_pr` / `stacked_pr_branch` /
`stacked_pr_author` / `stacked_pr_base`, leaving `user.jailbee.pr` — and with it
`jailbee ls`'s PR column and `jailbee git push --pr` — pointed at the parent.
Opening one also offers to retarget the container's base branch onto the PR head
(`--retarget`/`--no-retarget`), anchored from `refs/jailbee/pr/<N>/head`, so
the status commit count and `jailbee git diff` use the retargeted host target. Refused on
a fork PR (its head is not a branch in your origin, so it cannot be a base), on
a container already publishing to a PR's head, and on one never created from a
PR. Later runs update it silently; `jailbee pr open --stacked` opens it instead of the parent.

Before the superproject push, `jailbee pr push` offers submodules with commits ahead
of their own base, a recorded submodule PR, or a pending outbox description for
their repo. On a TTY, a checklist starts with all candidates ticked; `--yes`
takes all. Off a TTY without `--yes`, they are skipped with a warning.
`--no-submodules` opts out. `--ai`/`--no-ai`, `--no-outbox` and `--ready`/`--draft`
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

Requires `gh` authenticated on the host. No NAME + a TTY → picker.

| Flag | Effect |
|---|---|
| `--title <t>` / `--body <b>` | Set PR title / body (override AI per field). Default on create: last commit subject / placeholder. |
| `--base <branch>` | PR base branch (default: the container's recorded base branch). |
| `--ready` / `--draft` | Mark ready for review / move back to draft. Default: draft on create, unchanged on update. (`--no-draft` is a hidden back-compat alias for `--ready`.) |
| `--description` / `-d` | Update only: request a description update; agent generation still needs consent (`--ai` off-TTY). A description already staged for the container in the outbox wins over this — add `--no-outbox` to regenerate anyway. |
| `--as <branch>` | Explicit PR head branch name (overrides AI naming). **New PRs only** — exit 2 on any container that already has a PR (authored or adopted): its head is fixed, and a different branch would leave the PR untouched. On an undecided review container the rejection waits for the adopt-or-stack choice: legal with `--stacked`, refused (before any push or label write) when the run adopts. |
| `--stacked` | On a `jailbee new --pr` container: open a NEW PR based on the reviewed PR's head instead of pushing into it. See above. Mutually exclusive with `--pr N` (exit 2). |
| `--retarget` / `--no-retarget` | Move (or don't) the container's base branch to the stacked PR's base after opening it. Default: ask on a TTY, otherwise skip and print the command. Only acted on when a stacked PR is opened. |
| `--pr N` | Push to existing PR N instead of opening a new one, when the container's branch is not named like N's head branch. Mutually exclusive with `--as` (exit 2). Refuses a closed/merged or fork PR; retargeting from another number takes a confirmation. |
| `--yes` / `-y` | Answer the confirmations asked on a `jailbee new --pr` container: the one-time publish choice (adopt PR #N's head — its meaning before `--stacked` existed) and the `--force` overwrite gate. Required when there is no TTY, unless `--stacked` settles the choice. |
| `--ai` | Enable PR AI generation for this run without asking, overriding both disabled config flags. Mutually exclusive with `--no-ai`. |
| `--no-ai` | Skip AI generation of the title/body (even when `pr.ai_description` is on); keep the container branch name as-is. Does **not** ignore a description already staged for the container in the outbox — that is `--no-outbox`. |
| `--no-submodules` | Skip the submodule PR checklist and publishing; publish only the superproject. |
| `--no-outbox` | Ignore a PR description staged for the container in the outbox. See [PR review outbox](#pr-review-outbox). |
| `--force` | Force-push the PR head with `--force-with-lease` (rebased/amended branch); refuses if the remote moved. Requires an explicit NAME. On a PR JailBee did not create it first asks to confirm overwriting that head (`--yes` skips; no TTY → error). |
| `--web` | Open the PR in the browser afterwards. |
| `-b` / `--branch <b>` | Override branch detection. |

AI generation is off by default (`pr.ai_description: false`, `pr.ai_branch: false`).
Use `--ai` to enable both for one run, or enable either config flag to offer
generation interactively (default No). When `pr.ai_description` is on and the container has an agent with a
`headless` command, a new PR's title/body come from that agent — `pr.agent`,
default `auto` = the repo's own autostart agent (Claude preferred, `claude-jb` when
`litellm.autostart` is on); a pinned agent that cannot be used is reported, never
swapped. `pr.ai_branch` similarly proposes the head branch name (confirmed
interactively). On an existing PR the
description is left untouched unless you pass `--description`, `--title`/`--body`,
pass `--ai`, or accept the interactive prompt — an unsolicited update is only
offered for a PR JailBee itself created.

Before running the agent, one confirmation names it and the features actually
needed (title/description, branch-name proposal, or both). The default is **No**:
running an agent costs time/money and sends code to a model. Declining behaves
like `--no-ai`. `--ai` skips the question; `--no-ai` skips generation without
asking. `--ai` overrides disabled config for this run. `--yes` and `--description` are
not AI consent. Off-TTY or with `JAILBEE_NONINTERACTIVE`, no agent runs without
`--ai`; a single stderr info line explains the flag. Explicit `--title` or `--body` skips the agent run entirely, even with `--ai`;
the missing field uses the normal fallback on creation. Existing outbox descriptions
are used without this confirmation or an agent run. The same policy applies to submodule PRs,
the terminal dashboard and remote SSH.

Generation reads the commits and cumulative diff, `.github/pull_request_template.md`,
the spec or issue the branch implements, and `CONTRIBUTING.md` / `CLAUDE.md` /
`AGENTS.md`, and links a referenced issue with `Closes #N` when it can reach
`gh`. It runs on `pr.model` (unset: `sonnet` for Claude/`claude-jb`, the agent's
own default for others; `null` inherits the container's default). `pr.prompt` adds project-specific instructions that
outrank JailBee's generic title/body rules — see the config-schema reference in
the `jailbee-repo-setup` skill.

The prompt forbids running the project's tests, build, linters or installers —
testing is described from the commits and the CI config, because the run's budget
is fixed while a suite's cost is the repository's. `pr.timeout`
(default 600 s) bounds the run; on expiry you get a warning plus a placeholder
description, fixable afterwards with `jailbee pr push --description`. The warning also
names the container and the session id of the attempt, so you can see how far it
got: `jailbee shell <name>`, then `claude --resume <id>` — Claude writes its
transcript as it works, so a run that ran out of budget is still on disk. (Only
Claude and `claude-jb` leave one; for any other agent the warning just says to
raise `pr.timeout`.)

## PR review outbox

A container's `gh` cannot write to GitHub; an in-container agent stages
review comments, replies, general comments and description rewrites as JSON
manifests in the host outbox store instead, over the broker socket (the
manifest schema is normative in the **jailbee-pr-review** skill, not here).
These commands publish what it staged (inspect and drop it with
[`jailbee outbox`](#unified-outbox)); the host never reads the container for
it, so this works on stopped containers too.

### `jailbee review apply [NAME] [MANIFEST] [-y] [--dry-run] [--draft] [--force] [--foreign]`

`jailbee outbox apply` for PR manifests only: the same code, prompts, output
and exit codes, with `MANIFEST` given bare (`001-review.json`) or as
`pr/001-review.json`. It publishes **one** manifest per run: show the plan
(comments, replies and descriptions alike), ask once
(`Publish N pending actions?`, with ` as a draft review` under `--draft`),
then publish. A `NAME` or `MANIFEST` left out is asked for on a terminal —
a picker even for one candidate, offering only PR proposals; off a terminal
it exits 2 naming the candidates, and with no PR proposal pending anywhere
it exits 2 (`no container has pending proposals`). A PR source manifest is
refused with a hint to run `jailbee pr push <container> --source-manifest
<name>`. `-y`/`--yes` skips
the confirmation; without it and without a TTY the command refuses (exit 2)
rather than publish silently. `--dry-run` prints the plan and exits 0
without publishing anything. `--force` posts a `review` action's line
comments even though the PR head moved since the manifest was written — the
one refusal it relaxes; GitHub then shows those as outdated comments. A
manifest fully applied is deleted (with any `body_file` no other pending
manifest still references) and its actions are
recorded in the Sent log (`jailbee outbox sent ls`); re-running `apply` afterwards finds
nothing left to publish for it — nothing double-posts. A manifest naming a
PR of the same repo that the container does not own is published only after
a warning directly above its confirmation; with `-y` (nobody reads that warning) it is
a refusal unless `--foreign` is also given. A repo mismatch or a malformed
field is always a refusal (exit non-zero). A `pr: null` manifest resolves to the container's
own PR when exactly one is bound to it (opened by `jailbee pr push`, or adopted
with `jailbee pr bind <container> N`); with none bound — or with both a PR and a stacked
PR — it is left as a deferral for `jailbee pr push` to consume, not a refusal.

### Interaction with `jailbee pr push`

- **`--no-outbox`** on `jailbee pr push` skips own-branch outbox descriptions
  and the post-publish offer described below. Pending source proposals are still
  counted for the stderr hint; this option skips their picker.
- **Description precedence**, most specific first: explicit
  `--title`/`--body` → a pending outbox description (`pr: null`, or one
  naming this PR) → the container's Claude CLI (unless `--no-ai`) →
  placeholder text. On an update, a pending outbox description also
  outranks `--description`/`-d` — `-d` regenerates with Claude only once
  `--no-outbox` removes the manifest from consideration.
- **`--no-ai` does not disable the outbox.** A manifest is text that
  already exists, not an AI run; `--no-ai` only turns off the *generation*
  step.
- **On a PR jailbee did not open** — `jailbee new --pr N`, or your own PR
  adopted with `jailbee pr bind <container> N` — the outbox is narrowed and confirmed
  rather than skipped: only a description that *names* that PR number is
  considered (a `pr: null` one is not, and is reported as withheld), and
  applying it asks once, `Replace PR #N's description with the one
  <manifest> proposes? [y/N]`. Off a TTY the answer is no. Declining
  consumes nothing — `jailbee review apply` still publishes it.
- **`pr.ai_branch: false` does not suppress a rename the manifest
  itself proposes.** The branch field in a `description` action is
  confirmed like an AI-proposed name regardless of that toggle.
- After a successful create or update, if non-description actions
  (comments, replies) are still pending, `jailbee pr push` offers to publish
  them: `Post N pending PR comment(s) now? [y/N]`. A pending description is
  never part of that offer, but it is always *named* in it — a description
  the run did not use prints `<manifest> still holds a description this run
  did not use.` with the `jailbee review apply` command that publishes it,
  so a staged description is never ignored in silence. Declining, or running
  off a TTY, prints the count and the same command to run later.

### Elsewhere this shows up

- `jailbee ls`'s PR column shows `✉N` for N pending manifests (visible even
  with no PR yet, since a container can hold a description ahead of
  `jailbee pr push`). Both dashboards show the same marker on their cards and add
  an "Apply N PR action(s)" (`review apply`) entry, shown for any running
  container with something pending regardless of network mode.
- `jailbee ls`'s ISSUES column, right after PR, shows the same `✉N` for the
  container's issue outbox; both dashboards add an "Apply N issue
  action(s)" (`issue apply`) entry alongside the PR one.
- `jailbee destroy`'s guard treats unapplied PR actions as something the
  destroy would discard, alongside a dirty tree and commits not on the
  host/a remote — see the destroy guard under [Create &
  lifecycle](#create--lifecycle). Unapplied issue actions get the same
  treatment, right after the PR reason.

## Issue management outbox

A container's `gh` cannot write to GitHub either; an in-container agent
stages issue creates, edits, comments, label changes and state changes as
proposals in the host outbox store instead (the manifest schema is
normative in the **jailbee-issue-management** skill, not here). Unlike the
PR review outbox, there is no top-level `repo` on the manifest — every
action names its own, so one manifest may freely mix the superproject
(`repo: "."`) and any number of declared submodules. See [Issue
management](../../../git-bridge.md#issue-management) in `git-bridge.md` for
the full host-side workflow (stale-`expected` refusal, stop/resume,
`uncertain` reconciliation, journal archival); this section is the flag
reference.

### `jailbee issue apply [NAME] [MANIFEST] [-y] [--dry-run] [--foreign]`

`jailbee outbox apply` for issue manifests only: the same code, prompts,
output and exit codes, with `MANIFEST` given bare or as `issue/<name>` (the
hidden `--manifest NAME` option is still accepted). It publishes **one**
manifest per run: show one plan for that manifest and every repository it
touches, ask once, then apply. Order is fixed: a read-only preflight builds
the plan (refusing the whole manifest if any mutating action's `expected`
block already disagrees with a live `gh issue view`); the plan is printed;
one confirmation is asked; a second, narrower re-check re-reads only what
could have gone stale since the first read; only then does anything mutate
GitHub. `--dry-run` stops right after the plan — no confirmation, no
recheck, no journal write, no mutation. `-y`/`--yes` skips only the
confirmation; the recheck always runs regardless. A `NAME` or `MANIFEST` left
out is asked for on a terminal — a picker even for one candidate, offering
only issue proposals; off a terminal it exits 2 naming the candidates, and
with no issue proposal pending it exits 2. A run stops at the first action it
cannot durably resolve one way or the other (nothing later in that manifest
is attempted); re-running `apply` resumes, skipping actions the
journal already shows applied and restoring a `create` action's issue
number for any `issue_ref` still ahead of it. An action left `uncertain` by
an earlier run blocks the whole manifest until `jailbee outbox resolve`
reconciles it.

Pending issue proposals are listed with `jailbee outbox ls` and discarded
unpublished with `jailbee outbox drop` (`--archive-journal` keeps settled
progress); inspect one with `jailbee outbox show`.

### `jailbee outbox resolve [CONTAINER] [PROPOSAL] [ACTION] (--applied --url URL [--issue N] | --retry) [-y]`

The one command for uncertain PR and issue actions. `PROPOSAL` is
`pr/<manifest>.json` or `issue/<manifest>.json`. Omitted, the container is
asked first, then one picker lists that container's uncertain `pr/` and
`issue/` proposals together; with nothing uncertain it prints "Nothing
pending" and exits 0. For a PR the mode and URL are asked for too, as for an
issue. `jailbee issue resolve [NAME] [MANIFEST] ...` and `jailbee review
resolve [NAME] [MANIFEST] [ACTION] (--applied URL | --retry)` are aliases of it
for one kind; `--yes` only applies to issue proposals.

Reconcile one action an earlier `apply` left `uncertain` (its GitHub
outcome could not be determined for certain). On a terminal the container,
manifest, action, mode (`--applied`/`--retry`) and URL are asked for when omitted;
off a terminal they must all be given as arguments and flags (exit 2 otherwise). Exactly one of:

- `--applied --url <github-issue-url> [--issue <n>]` — durably records a
  human's own confirmation, read off GitHub's UI, of what actually landed.
  `--issue` is required (and must agree with the URL's number) for a
  `create` action's resolution; forbidden for every other action kind.
- `--retry` — forgets the uncertain record; the action becomes `pending`
  again and is attempted on the next `apply`.

Prints the manifest's current proposal and journal state first, then —
absent `-y` — a confirmation naming the exact action. Refuses off a TTY
without `-y`.

## Unified outbox

The web dashboard's container **Outbox (N pending)** and repository **Outbox
(N)** menus open a maximizable tree/preview dialog, not command output. Mark
whole proposals to enable **Publish N**, or proposal/action/comment rows to
delete after reviewing the dependent scope. Without marks, Delete uses the
cursor row. Manifest shows the raw staged text. The web tree uses kind chips,
monospace targets, a state column and checkbox marks; arrows navigate, Right/Left
expand or collapse, Space marks and Enter opens the Markdown preview.
Pending/Sent tabs show counts. Space and Enter act on the focused row, and on a
caret both toggle expansion; the tree announces cursor and expansion changes.
Marks on actions or comments alone show why publication needs a whole proposal.
On phones Back preserves the cursor, and Manifest/Preview switches between raw
and rendered text. The footer's one Publish button reads **Publish N
proposals** with marks and **Publish proposal** without, publishing the whole
proposal under the cursor (also when previewing an action or comment, whose
Delete still removes only that row and its dependent scope). It is disabled,
with *Mark proposals to publish*, when marks hold no whole proposal, on an
unpublishable row, and in the phone list outside the preview with nothing marked.
When each marked proposal contains a draftable review comment or reply, the
Publish menu also offers **Publish as draft review**. GitHub keeps a draft
review private until you submit it there. The footer checks with GitHub without
opening a job, reports batch progress or check failures, and shows the plan
in place. A second Publish confirms it; Cancel leaves the marks intact. Rows
and previews show relative staging or sending times when available, with the
exact local time on hover.

Publication runs in the shared action queue with revision pinning and
foreign-target consent. Closing the dialog leaves confirmed publication and
its retained results running. When publication empties the outbox, the dialog
opens Sent and highlights the new records until you switch tabs or close it.
Sent shows time, publisher, target and labelled HTTPS links, with † for
destroyed/recreated containers and ? for uncertain records. E-ink outlines
chips and the current row. Web **Mounts** follows live attachments and expiry
without a refresh. Each toggle stays busy until the live state confirms it;
a failure restores the live position and shows the reason on that row.
Policy refusals explain disabled switches. The terminal submenu is unchanged.

`jailbee outbox` covers both outboxes of a container — PR review manifests
and issue manifests — in one place. A proposal is named `pr/<manifest>.json`
or `issue/<manifest>.json`. Inspection is local and never calls GitHub; over
remote SSH it is read-only. See [Unified proposal
management](../../../git-bridge.md#unified-proposal-management).

In the terminal manager and dashboard Outbox box, drops and post-mutation reloads
run in the background. Deletion shows `Deleting 2/5…` and removes each successful
row immediately. Navigation, opening, marking and preview keys work; repeated
refresh requests coalesce into the final reload. Another confirmed delete queues
behind the running drops; deleting or publishing a proposal with running or
queued drops is refused by name until that proposal's own drops finish. A
finished proposal can be queued again while other proposals are still running.
Publish, clear and scope changes wait for the delete queue; other mutations
still refuse concurrent mutations. All queued batches share one final summary,
leading with any failures and naming their proposals before the deletion count.
Closing the dashboard box leaves the work running (the delete busy line says so)
and reports that same summary as a notice.
PR-creation verification is background work too. Dashboard publications run through
the prompt channel, locally and over SSH: CLI questions wait in Notifications
until selected, without interrupting another task. A question asks immediately
while the user is with its action: no key, click or other overlay followed
dispatch or the previous answer.
Refreshes do not count. Several questions can wait independently without a
timeout; a short notice names each command and `Q`, without a bell. Each
question modal shows the command, target and output tail. Its middle region
scrolls long output and detail by mouse wheel or by keyboard after focusing it
with Shift-Tab from the answer control. It is skipped when there is nothing to
scroll. Choices and action controls stay visible, and long lists scroll independently. `Later` / Esc leaves
the question pending; `Abort command` / Ctrl-C within the question cancels
that command. A closed prompt channel removes its pending question, even
beneath another screen. Returning from tmux opens the queue for new questions, never a
question modal. Quitting asks no extra confirmation and leaves actions and
pending questions in the shared state service. Declining
or cancelling never reports success, and the full output stays in the notification
queue while the status notice shows only the outcome. Closing the dashboard box
with Esc leaves confirmed publications running, including later PR creations in
the batch. The standalone manager still uses terminal hand-offs and refuses Esc,
`q` and Ctrl-C while a mutation runs: quitting waits for it to finish.

| Command | What it does |
|---|---|
| `jailbee outbox [CONTAINER]` / `outbox browse [CONTAINER] [--all-repos]` | The full-screen outbox manager on a TTY — this repo's containers, the named one, or (`--all-repos`, `a` inside) every registered repo's, as a tree with a preview: `Space` mark a row and everything under it, `d` delete the marked, `p` publish the marked proposals (or the one under the cursor) after one approval showing their plans; approved revisions are applied without repeat confirmations (a PR creation runs `pr push`), `X` clear, `v`/`m` preview/raw, `f` full-screen reader, `r` refresh, `q` quit — and the overview table off one. A container with `--all-repos` is exit 2. `browse` is the unambiguous spelling for a container named like a subcommand. Read-only over remote SSH. |
| `jailbee outbox ls [CONTAINER] [--all-repos] [-o table\|json]` | List proposals, including containers whose outbox cannot be read. |
| `jailbee outbox show [CONTAINER] [PROPOSAL] [-o table\|json] [--color\|--no-color]` | The complete proposal, with zero-based action and inline-comment indices. Markdown bodies are rendered on a terminal, verbatim in a pipe unless `--color`. |
| `jailbee outbox drop [CONTAINER] [PROPOSAL] [--action N [--comment M]] [--with-dependents] [--archive-journal] [-y] [--revision TOKEN]` | Delete locally — the whole proposal, one action, or one inline review comment — after showing the exact scope. `--with-dependents` takes issue `create` actions others refer to; `--revision` refuses if the proposal changed since you inspected it. `-y` only confirms. |
| `jailbee outbox clear [CONTAINER...] [--dry-run] [-y\|--yes]` | Discard eligible whole PR and issue proposals in the named containers without publishing. Omitted names open a destructive single-container picker even with one candidate (exit 2 off-terminal). Shows delete/keep reasons; `--dry-run` only previews, `-y` skips only deletion confirmation. Uncertain issue actions, PR publication evidence and changed revisions are protected; newly arrived proposals are excluded. Settled issue journals are archived and shared body files retained. Exit 0: no kept/failed items or declined confirmation; 1: kept/unavailable/failed (also in dry-run); 2: usage/missing selection. See [clearing outboxes](../../../git-bridge.md#clearing-outboxes). Terminal dashboard only: **Clear outbox…** (`[X]`) in the container and **N selected** menus, always confirmed with **No** first, regardless of general confirmation settings |
| `jailbee outbox apply [CONTAINER] [PROPOSAL] [--dry-run] [--force] [--foreign] [-y] [--revision TOKEN]` | Publish one whole manifest through the same code as `review apply` / `issue apply`, which are its kind-scoped aliases. `--force` is the PR stale-anchor override and `--foreign` admits a PR the container does not own — here even in a repository that is not the container's — under `-y`; both are invalid for issues. A PR creation (a description awaiting its PR, a pinned source) hands over to `jailbee pr push` / `submodule pr push` / `pr push --source-manifest` instead, its questions reaching you; `-y` skips only the publish confirmation (for `submodule pr push` it is passed on); the choices `pr push` makes, such as pushing into a foreign PR head or which submodules to publish, are still asked, and off a terminal they exit 2 naming the missing choice, and `--draft`/`--force`/`--foreign` are refused for it. |
| `jailbee outbox sent ls [<container>] [--repo PREFIX] [-o table\|json] [--limit N]` | The Sent log: what JailBee published to GitHub from the outbox (reviews, replies, issue actions, PR descriptions, source PRs), newest first, with publisher (`user` or `orchestrator`), state (`applied` or `uncertain`) and GitHub URL. Records outlive the container; a record of a destroyed container is marked `†`. `<container>` shows only that container's current incarnation. Local, never calls GitHub |
| `jailbee outbox sent show <id> [-o table\|json]` | One published action in full, with its URL |
| `jailbee outbox sent clear [--repo PREFIX] [--before DATE] [-y]` | Delete Sent log records (GitHub is untouched); confirms unless `-y`. An omitted `--repo` is picked from a list (always asks); `--before` takes an ISO date or datetime (naive = UTC) |

## Branch placement

### `jailbee branch [BRANCH] [--container NAME] [--submodules-only]`

Put the tree — superproject and submodules, recursively — on one branch.
Submodules can end up on a detached HEAD after clone / `jailbee git
push`/`pull`. With **no `--container`** it works on the **host** repo; with
`--container NAME` on that **container's** submodules. There is no `-c` short
form: `-c` is `--config` on every jailbee command.

```bash
jailbee branch                              # host, align to current branch
jailbee branch master                       # host, whole tree to master
jailbee branch master --submodules-only
jailbee branch --container feat-foo         # container 'feat-foo', its branch
jailbee branch master --container feat-foo
```

On the host, a BRANCH argument checks that branch out in the **superproject**
first and then aligns the submodules to it — one command for jumping the
whole tree between `master` and a container's branch (towards a container,
use `jailbee git checkout <container>`, which already aligns submodules).
`--submodules-only` skips the superproject checkout, which is the only way to
align submodules from a detached HEAD or to keep a deliberate mismatch. With
`--container NAME`, BRANCH is pure submodule placement: a container's branch
is its identity and is never switched here — and `--submodules-only` combined
with `--container` is rejected outright (exit 2), since there is nothing for
it to opt out of.

Placement never rewinds a submodule branch. A submodule whose local branch is
ahead of the superproject's recorded gitlink keeps that newer branch checked
out and warns — bump the pointer with `git add <sub> && git commit` in the
superproject. A dirty or genuinely diverged submodule is left on its detached
HEAD, also with a warning.

## Local HTML artifacts

Inside a container, `jb artifact update PATH` publishes the HTML entry and its
supported local references as one bounded revision. Run it after completing
all edits and paste the printed stable Markdown link into the transcript.
The command caps total source bytes and rendered preview at 2 MiB to fit the
default viewer. The remote viewer still enforces its own file policy.
Later edits or a failed update leave the last good revision in place. Open
previews follow successful changes automatically. A plain `artifact:` link
without a published revision reads live files on open or manual refresh, with
no background checks. Classic scripts are on by default; turn off **Run scripts
in HTML previews** in dashboard Settings to review without JavaScript. Both
modes work on plain HTTP LAN dashboards with the same preview sandbox as HTTPS;
use HTTPS for transport protection. See the `jailbee-artifact` skill for
authoring guidance. No grant, upload, or host action is needed.

## Container notifications

Inside a container, `jailbee notify [TITLE] [--body TEXT]` queues a plain-text
notification for the user and exits 0 once written, without waiting for delivery.
A missing title is prompted for; without an interactive prompt it exits 2.
Titles over 80 characters and bodies over 300 are truncated with a warning on
stderr. Markdown and links remain literal text. Use this for long work finishing
or a blocker, not routine progress.

The host adds the container name and fixes the click target to that container.
Messages are limited per container to one per 10 seconds and 20 per hour;
excess messages update one `+N more` notice. The host state service reads the
per-instance spool during its normal gather interval. While nothing consumes
it, the spool holds at most 500 queued names: `jailbee notify` then exits 2
until the host catches up. `jb apply` attaches this
mount to existing containers and stages the current CLI/plugin; no base rebuild
is needed when the container already has the launcher. New containers and starts
also ensure the mount. Restart Claude after plugin changes.

## Submodules

Module paths containing spaces cannot be transported: the path is part of a
Git ref namespace, and Git ref names cannot contain spaces. Declared module
names containing spaces or `=` work when their paths have no spaces.

### `jailbee submodule pr push [NAME] [PATH]`

Create or update a GitHub PR in a **submodule's own** repository, from commits
made inside it in a container — a separate repo from the superproject, so a
separate PR from `jailbee pr push`. One PR per run; it can also run separately
(neither command is a precondition for the other).

```bash
jailbee submodule pr push feat-foo              # auto-target, draft PR
jailbee submodule pr push feat-foo libs/foo     # explicit submodule
jailbee submodule pr push feat-foo --ready      # mark ready for review
jailbee submodule pr open feat-foo       # just open it in the browser
```

**Off a TTY** (or with NAME and PATH both given), without PATH the submodule
that has commits ahead of its own base is targeted automatically; several
ahead prints a table (path, commits, last subject) and exits 2 asking you to
name one — two submodules are two repositories and two PRs. None ahead is
reported as a fact (exit 0), not an error; name one with PATH to publish it
anyway.

**On a TTY**, this command is interactive instead: a container picker runs
when NAME is not given (even with only one container), a submodule picker
runs when PATH is not given (offering **every** submodule, not only the ones
ahead of their base), and a plan block (base, head, commit count) is shown
for confirmation before anything is transported or published. `--yes` skips
only that last confirmation — it does not skip the pickers. Naming NAME/PATH
still skips the corresponding picker. `jailbee submodule pr open` is unaffected: it does not publish or transport commits. Off a TTY, none of this applies — nothing is asked and no exit code
changes — but the several-ahead table above now renders through the same
code the picker uses, so it gains `[dirty]`/`[gitlink stale]`/`[detached]`
flags; a script grepping that table sees more than before.

The candidate signal is deliberately the submodule's **own**
`refs/jailbee/base/<super-base>` anchor (seeded at container creation), not
the superproject's gitlink diff `jailbee ls` uses. This matters: when commits
were made inside the submodule but the gitlink bump has not been committed in
the superproject yet, the gitlink diff reads zero while the anchor sees
exactly the commits the PR is for — reported as an info line ("commits not
yet in the superproject's gitlink"), never as an error.

| Flag | Effect |
|---|---|
| `--title <t>` / `--body <b>` | Set PR title / body (override AI per field). |
| `--base <branch>` | PR base branch (default: the submodule's own default — see below). |
| `--ready` / `--draft` | Mark ready for review / move back to draft. Default: draft on create. |
| `--description` / `-d` | Update only: request a description update; agent generation still needs consent (`--ai` off-TTY). |
| `--as <branch>` | Explicit PR head branch name. **New PRs only** — exit 2 once the path has a recorded PR. |
| `--pr N` | Push to the submodule's existing PR N instead of opening a new one, when its branch is not named like N's head branch. Resolved against the **submodule's own** repo and remote. Mutually exclusive with `--as` (exit 2); refuses a closed/merged or fork PR; retargeting from another number takes a confirmation. |
| `--yes` / `-y` | Skip confirmations, including the plan-block confirmation above. Required when there is no TTY. Does **not** authorize AI generation or skip the container/submodule pickers, nor the AI-proposed branch-name prompt on a TTY (Enter accepts the proposal) — that prompt only skips when stdin is not a TTY, or the proposal equals the branch the commits came from. |
| `--ai` | Enable PR AI generation for this run without asking, overriding both disabled config flags. Mutually exclusive with `--no-ai`. |
| `--no-ai` | Skip AI generation of the title/body/branch. |
| `--no-outbox` | Skip staged PR descriptions and the outbox publication offer. |
| `--force` | Force-push with `--force-with-lease`; a foreign (adopted) head asks first (`--yes` skips). |
| `--web` | Open the PR in the browser afterwards. |
| `-b` / `--branch <b>` | **Different meaning than in `jailbee pr push`:** which branch to read **from the submodule** in the container — the escape hatch for a detached submodule or for publishing a branch other than the one checked out there. |
| `jailbee submodule pr open` | Read the recorded PR for PATH and open it; no preflight, no transport, no `gh` mutation. Requires PATH when PRs are recorded for more than one path. No recorded PR is exit 1. |

Base branch: `--base` > `submodule.<name>.branch` declared in `.gitmodules`
(unless `.`) > the sub-repo's `<remote>/HEAD` > `main`. The declaring
`.gitmodules` is found by descending from the repo root level by level —
correct for both a top-level submodule (`libs/foo`, declared by
`repo_root/.gitmodules`) and a nested one (declared by its immediate
parent's `.gitmodules`). The remote is resolved **per submodule**, since a
submodule may name its upstream something the superproject does not — this
cannot reuse the container-side submodule-default logic, which hardcodes
`origin` for its own callers.

Head branch (the name pushed to the submodule's upstream): `--as` > Claude's
proposal (`pr.ai_branch`, confirmed interactively) > the branch the
commits were read from (`--branch`, else the submodule's current branch in
the container). A detached submodule with no `--branch` still publishes (from
its `HEAD` ref) but needs `--as` or the AI to name the branch; without either,
exit 2 explains why. The chosen head is remembered in one container config
key, `user.jailbee.sub_pr` (a JSON map keyed by submodule path), so a re-run
updates that PR instead of opening a second one for the same work.

Both `jailbee pr push` and `jailbee submodule pr push` refresh cross-links: a
`<!-- jailbee:submodule-prs -->` block in an authored superproject PR and a
`Part of …` block in authored submodule PRs. Only the managed blocks change;
an unchanged block causes no body edit. Foreign PR bodies are left untouched.
Merge the submodule PRs first, so the superproject's gitlink points at merged
commits; the merge order is advice, not a gate.
Outbox partial failures exit 1 while keeping the published PR identity.

Exit codes: 2 for usage errors (ambiguous target with no PATH, unknown PATH,
`--as` once a PR is recorded, a detached submodule with no resolvable head
name, `jailbee submodule pr open` with PRs recorded for more than one path); 1 for operational
failures (including outbox partial failures, preflight, a non-GitHub submodule upstream, publish failure, `gh`
failure, `jailbee submodule pr open` with no PR recorded, `--force` onto a foreign/adopted PR
head with no TTY to confirm on, first-run adoption of an existing PR with no
TTY to confirm on); 0 for success and for "no submodule has commits ahead of
its base."

## Orchestration grants

Use `jailbee orchestrate grant NAME --checkpoint-action ACTION` to override the
child checkpoint default or `--checkpoint-self-action ACTION` for the
orchestrator itself. Use `inherit` to clear either override. Both edit an
existing grant and use the same permission as the grant editor. A child's
explicit `--checkpoint` action still takes precedence.

A grant lets a container start and manage child containers. Inside the
orchestrator, `jailbee inbox send cancel (--request ID | --child SHORT)
[--wait] [--timeout DUR]` removes its queued spawn or restart using the existing
`spawn` permission. Exactly one selector is required. The cancel answers `done`,
the original request gets final `refused`, and the name is free to resend with
a different runner. If already started, use `send stop`/`send destroy` instead.
See [orchestration](https://jailbee.gisgro.io/docs/orchestration/#lifecycle).

A child answers a broker high-context alert with `jailbee inbox send message
--kind checkpoint --request ck-... --wait --text 'Resume from ...'`. The id in
the alert names the one request the reply authorizes. `--kind decline --request ck-...
--text REASON` keeps the current context instead; the child is asked again only after
its context has grown. `--kind defer` with the same options defers the checkpoint
without a deadline. A missed answer, or a checkpoint whose action could not start, is
followed by a new request with its own id, up to `orchestration.checkpoint.max_attempts`
(default 3) in one series; an expired or replaced id is refused. A checkpoint requires text and
appears in its orchestrator's inbox history without marking the child done; it is unread only if
the broker takes no action on it.
Use `checkpoint` or `msg:checkpoint` in inbox wake filters. With repo action
`compact`, the broker submits the agent's compact command at the end of the turn that sent
the checkpoint, then continues the same session once the compaction is confirmed.
Both turns require a current `restart` grant. A final failure reaches the orchestrator as one
unread `checkpoint` message from `broker`; the follower announces a fallback to `fresh` for an
unsupported agent once in a series.
When a container has multiple live agent sessions, `inbox children` reports
unknown context, no high-context or checkpoint alert is emitted, and an accepted
checkpoint that has not started is cancelled at the cost of one attempt. Open and
deferred requests, and a compact that was already submitted, stay.

| Command | Notes |
|---|---|
| `jailbee orchestrate grant [NAME] [--profile P] [--children N] [--allow OP]... [--deny OP]... [--mount M]... [--clear-mounts] [--loose\|--no-loose] [--egress HOST]... [--clear-egress] [--runner-agent AGENT] [--runner-profile P] [--runner-model MODEL] [--clear-runner]` | Store a grant on the container. Fields not given come from `--profile` if named, else the container's current grant, else the `orchestration.default_profile` grant, else the built-in defaults: 4 running children, operations `destroy`, `import`, `message`, `restart`, `spawn`, `stop`; nothing grantable. `OP` is `spawn`, `message`, `import`, `restart`, `stop` or `destroy`. `--deny spawn\|message` is refused: both are part of every grant (use `revoke`). `--mount` and `--clear-mounts`, `--egress` and `--clear-egress` are mutually exclusive; a `--mount` must be a configured `optional_mounts` name. Refused (exit 1) for a mount-mode container, a child, an unregistered repo (run `jailbee apply`), a repo with `orchestration.allowed: false`, and for a grant above the repo's caps (every excess is named). Over remote SSH it is refused unless `remote.ssh.orchestration` is `ssh` or `orchestrator`; `revoke` never needs it. |
| `jailbee orchestrate revoke [NAME]` | Remove the grant. Always asks which container (exit 2 off a terminal). |
| `jailbee orchestrate show [NAME]` | The grant, the effective grant when the repo's caps narrow it, and the running-children count. A malformed stored grant exits 1. |
| `jailbee orchestrate ls [--json]` | Every container of the repo holding a grant. `--json` prints name, grant, problem and running_children. |
| `jailbee orchestrate messages [NAME] [--all] [--json]` | The broker message store, read-only: unread messages, plus acknowledged ones with `--all` (newest last). Omit NAME for every container; never asks. |
| `jailbee orchestrate profile save [CONTAINER] [PROFILE] [--force]` | Save a container's grant in global.yaml's `orchestration.profiles` only; `--force` replaces a global profile. A host-local profile of the same name blocks saving. Restricted remote SSH requires `remote.ssh.orchestration: ssh` (the default, also `true`) or `orchestrator`; allowlist mode also needs the exact `orchestrate profile save` leaf in `commands.allow`. The dashboard's Orchestration menu offers Save as profile when permitted and explains policy refusals that hide grant edits. |

`jailbee new` applies the configured `default_profile` to the new container
(not for mount-mode containers or children, nor when the repo's caps would refuse the grant). Profiles are defined in
`~/.config/jailbee/global.yaml` or the host-local config file only; see
[config](../../../config.md#orchestration) in the project docs for the keys.

## Network

| Command | Behaviour |
|---|---|
| `jailbee net strict [NAME]` | Egress allowlist (default mode). Clears any loose TTL. **No push to GitHub by design** — only HTTPS GitHub hosts are ever added (`api.github.com` with `github.enabled`, `github.com` with Claude's plugins) and the container's token is read-only; don't add `github.com:22`. Push from the host or use loose. |
| `jailbee net loose [NAME] [--for DUR\|--no-revert]` | Full NAT (the `jailbee-loose` bridge; on the work network, a source-scoped ACL swap on the same NIC instead). Auto-reverts to the previous mode after a TTL (default 15 min, `loose_auto_revert` config). `--for` sets that TTL for this switch only: `30s`/`45m`/`4h`, max 24h, or `never` (= `--no-revert`); the two flags are mutually exclusive and a bad value exits 2. With neither flag JailBee asks — only on a TTY, with `JAILBEE_NONINTERACTIVE` unset and the policy enabled; otherwise `loose_auto_revert.after` applies with no prompt. With `enabled: false` JailBee schedules no TTL and never asks, but an explicit `--for` is still honoured and still auto-reverts. |
| `jailbee net refresh [--json]` | Re-resolve `egress_allow` hostnames, merge into the per-repo pool, push ACL + `/etc/hosts`. Useful after CDN IP rotation. |
| `jailbee net status` | Refresh-timer health, registered repos, per-repo pool sizes, per-container loose expiry, and (new) an "Egress overrides" section listing every host-local override on this host. |
| `jailbee net migrate [--undo] [--yes]` | Host-wide opt-in to the `jailbee-work` network for **future** containers: a fixed IPv4 address per container on one bridge, strict/loose switched by swapping NIC ACLs. Asks first; `--yes` confirms an unverified host firewall setup. Existing containers stay on the legacy bridges; `--undo` makes legacy the default again (moves nothing). Host-only. |

Switching a container's network while a detached autostart run is live
(`jailbee ls` showing `autostart:<stage>`) warns and proceeds rather than
refusing — a detached stage's own restore is compare-and-swap, so it
cannot clobber a mode you set by hand afterwards. See [`jailbee autostart
status|cancel`](#jailbee-autostart-runcancelstatus-name) above.

### Egress overrides — `jailbee net egress`

Also available as the short root alias `jailbee egress` (hidden from
`jailbee --help`, works identically). `NAME` resolves the same way as every
other container command (short branch name, full name, or an interactive
picker on a TTY); add/rm also accept `--container NAME`, which explicitly
selects that target when `ENTRY` is omitted (or alongside a supplied entry).
It names the container; it does not select repo scope. `--repo` always
short-circuits container resolution — a repo-scope change touches no one
container.

| Command | Behaviour |
|---|---|
| `jailbee net egress add [ENTRY or NAME]... [--container NAME] [--repo]` | Allow one or more hosts. An existing container name may appear anywhere among entries; two are rejected. The complete batch is validated and resolved before storing. On a TTY, omitting `ENTRY` prompts for a destination. Defaults to container scope (stored in the container's `user.jailbee.egress_extra` label — dies with the container); `--container NAME` explicitly targets a container when `ENTRY` is omitted, while existing `ENTRY [NAME]` remains supported. `--container` names the target; it does not select repo scope. `--repo` stores a host-local, uncommitted override applying to every container of this repo on this host instead and skips container resolution. Rejects before storing anything: a malformed `ENTRY` (exit 2) or a hostname that fails to resolve (exit 1) — two different failures, two different codes. A no-op (exit 0, informational) if the entry is already covered by `config.yaml` or already stored at that scope. A wildcard entry (`*.domain[:port]`, apex included, default ports 80/443) is not resolved: it is enforced by the Squid egress proxy, which `add` starts if needed, and only reaches tools honouring `HTTP_PROXY`/`HTTPS_PROXY` — on the work network with `egress_proxy_always` (default) the variables are always set and no new shell is needed; on a legacy container, or with the key off, open a new shell after the first wildcard. A container-scope wildcard needs the work network and exits 2 on a legacy container (use `--repo`). |
| `jailbee net egress rm [ENTRY or NAME]... [--container NAME] [--repo]` | Remove one or more overrides. An existing container name may appear anywhere among entries; two are rejected. All entries must exist before any are removed. On a TTY, omitting `ENTRY` offers only stored overrides at the selected scope; `--container NAME` explicitly targets a container, and non-interactive use requires an explicit entry. Existing `ENTRY [NAME]` remains supported. `--repo` selects repo scope and skips container resolution. **Refuses** (exit 1, points at the config file) an entry that exists *only* in `config.yaml` — overrides can only widen the allowlist, never narrow config. Removes normally if the same entry is *also* stored as an override — that's the row that goes away, config is untouched. |
| `jailbee net egress ls [NAME] [--format table\|json]` | Show every applicable entry with its source (`config`, `repo-override`, `container`) and a `redundant` note when an override duplicates a wider-scoped entry that already covers it — a repo-override row against `config.yaml`, or a container row against either `config.yaml` or a repo-scope override. With no `NAME`, shows repo scope only (config + repo overrides) — a read command must not prompt for a container — and prints a one-line stderr hint that container-scope entries are hidden; pass `NAME` to include that container's own overrides. A `VIA` column (`proxy` for a wildcard, `acl+proxy` otherwise) appears once any entry is a wildcard. |
| `jailbee net egress export [NAME]` | Print a **complete replacement** for the repo config's `egress_allow:` key — existing file entries plus promotable overrides — sourced from the repo config file itself, never from the global config layer or jailbee's feature auto-added hosts (those track releases and would go stale frozen into a file). Paste over the *whole* key, don't append one below it: a second `egress_allow:` mapping key makes `yaml.safe_load` silently keep only the last one, discarding the first. With no `NAME`, repo-scope overrides only; pass `NAME` to include that container's overrides too. After pasting and `jailbee apply`, the now-redundant overrides can be dropped with `jailbee net egress rm`. |

Overrides are **additive only** — neither scope can revoke what
`config.yaml` grants. See [docs/security.md](../../../security.md#egress-overrides)
for the security posture: an override widens a boundary that never passes
code review, and no container can reach these commands to grant itself
egress (no `jailbee` binary, no Incus socket inside a container).

`--repo` add/rm only store or remove the override row — they never touch a
container's ACL or `/etc/hosts` themselves. `jailbee apply`, or the next
`jailbee net refresh` timer tick, is what actually materialises a `--repo`
change. Container-scope add/rm are the opposite: they materialise
immediately (against the container's current network mode, per the table
above), with no separate apply step needed.

## Accounts

### `jailbee account ls [-o json] [--fields agent,group,account,org,state,used_by,repos,containers] [-a/--agent <agent>] [-g/--group <name>]`

**Every stored login on this host, and which holder each one is live in.** One
row per login file:

- a **credential group** with the account it currently holds — every group on
  the machine, not just this repo's;
- a **repo keeping its own login** (`GROUP` reads `(no group)`), one row per
  such repo, because those holders are separate;
- every **parked** login in the host-wide store (`GROUP` reads `-`), each
  activatable into any holder.

`AGENT` names the agent whose pool holds the login. `-a/--agent` narrows the
table to one agent (default: every enabled pooled agent); a name with no
account pool is refused by name.

`STATE` is `live`, `parked`, or `empty` — a credential group whose directory
exists but holds no login, which is what a freshly created group looks like
until a `/login` or an `account use` fills it. An `empty` row has no account,
so `ACCOUNT` reads `(no login)` and `-o json`'s `account` is `null`.

`USED BY` says who reads a holder: the repos resolving to it, then its
containers. **Container names are printed only when no repo resolves to the
holder** — the temporary-override case (`jailbee account group use`), where a
container is the only thing keeping that group in use and naming it is what
makes the group discoverable at all. Where repos are named, a count is enough:
a switch moves the repos. An unreachable Incus daemon degrades the column to
`containers ?` with a warning rather than failing the listing — an empty
container column there does not mean a holder is unused.

The row for the holder **this repo** reads is bold, and the line under the
table names it explicitly — the repo's prefix, its credential group (or "no
credential group") and the holder directory.

`-g/--group <name>` narrows the table to one credential group, keeping the
parked rows (they are what an `account use -g` would activate into it). `-g
none` narrows to the holders that share no group — the same word `group set`,
`group use` and `new --credential-group` use for that. `-g` here does **not**
point the command at another holder the way it does on `use`, `park` and `rm` —
reading is host-wide now, so there is nothing to point at. Naming a group
nothing on the host uses says so instead of failing.

The `ACCOUNT` column shows the **email** and `ORG` the truncated organization,
because the org is parsed back out of the slot name and printing both repeated
it in every row; `ORG` is hidden entirely when no account has an organization.
A `~<disambiguator>` stays in `ACCOUNT` — it is what tells two grants of one
account apart. **`-o json`'s `account` field carries the full slot name**
(`<email>[#<org8>][~<disambiguator>]`), the reference to feed back to
`account use`/`account rm`, and its `group`, `repos` and `containers` fields
carry the holder as data rather than as the rendered `USED BY` sentence. Two
holders can be logged into the same account, so in JSON it is `group` plus
`account` that identifies a row, not `account` alone.

### `jailbee account use [<email|slot>] [-a/--agent <agent>] [-g/--group <name>]`

Park the live login and activate a stored one. Holder-wide — every repo sharing
the credential group moves with it. Pass the bare email unless two stored
accounts share it, in which case the error names the full slot names
(`<email>#<org8>`) to choose between. A session that is already running adopts
the new credential on its next turn; only the account name in `/status` can lag
until it restarts.

`-a/--agent` picks the agent's pool when several are enabled and the reference
is ambiguous; off a TTY that ambiguity is an error naming the `-a` values to
pass.

`-g/--group <name>` acts on that group's holder instead of the repo's own —
the only way to fill a group that no repo permanently uses (one only a
container override, see `jailbee account group use` below, ever puts to use).
Note this is a *different* `-g` from `account ls`'s, which only filters a
host-wide table.

**Omit the account entirely to pick from an arrow-key menu** of the stored
logins — the same affordance `jailbee shell`/`jailbee tmux` offer for
containers. The live login is never a candidate (`use` would refuse it), so a
holder whose only login is the live one reports that there is nothing to switch
to rather than opening an empty menu. Without a TTY the menu is impossible, so
the error names the candidate references for a script to pass explicitly.

### `jailbee account park [-a/--agent <agent>] [-g/--group <name>]`

Store the live login and leave the holder empty, so the next agent run in a
container of this holder prompts `/login`. This is how a second account enters
the pool — there is no `add`, because only a browser login creates a credential.
Several agents can be live in one holder at once, so `-a` (or a picker on a
TTY) names which one to park; off a TTY with several live, the error names the
candidates.

`-g/--group <name>` parks that group's live login instead of the repo's own,
the same escape hatch `account use` offers above.

**How the parked file gets its name, with and without `-g`.** JailBee names it
after the account, read from `oauthAccount` in a member repo's `~/.claude` —
and with `-g <group>` **this repo is not a member of that holder**: its own
`~/.claude` describes the login of the group it really uses, so it is neither
read nor written by a `-g` command (which is why `-g` cannot disturb the name
or the login of the group this repo does use). What names the file instead is
the note JailBee keeps beside a login it activated itself, so an
`account use -g X` followed by an `account park -g X` keeps the account name.

A login that arrived by `/login` in a container of a group no repo resolves to
has neither source, and is parked as `unknown-<timestamp>`. The login is
intact — only the record of which account it holds is missing. To give it its
real name: activate it (`jailbee account use`), let one container run the agent
once so a config home records the account, then park it again.

### `jailbee account rm [<email|slot>] [-a/--agent <agent>] [--yes]`

Delete a stored login permanently; refuses the live one. Omit the account to
pick from the same menu `account use` offers. JailBee never contacts the
vendor, so this cannot be undone except by logging in again.

### `jailbee account group`

A command group, not a command: bare `jailbee account group` prints its help.
The three views it used to print live where each belongs — which holder this
repo reads is `jailbee account ls`, per-container labels are `jailbee ls`'s
`GROUP` column, and an override that only *repeats* this repo's group is
reported by `jailbee doctor` (nothing clears those but the commands below,
and until then they would outrank the next `account group set`).

### `jailbee account group ls [-o json] [--fields …]`

The credential groups on this host and what each one holds: the same rows and
the same columns as `jailbee account ls`, narrowed to rows that *are* a group.
A parked login belongs to no group and an ungrouped holder is one repo's own,
so neither appears here — that wider question is `account ls`, which this
command names under its table.

Use it before `create`, `rm` or `set`: those act on groups, and this is the
list of what there is to act on. An `empty` / `unused` row is a group nothing
holds and nothing reads, which is exactly what `rm` will let you remove.

### `jailbee account group create [NAME]`

Create an empty credential group. Nothing has to exist first — `set`, `use`
and `account use -g` all create the directory on demand — so this is for the
case where the group should exist before any of them runs. Idempotent: an
existing group is reported, not an error. One group name is one `0700`
directory per enabled agent; the group shows up in `jailbee account ls` as
`empty` / `unused` until something is assigned to it.

### `jailbee account group rm [NAME] [--yes]`

Remove a credential group nothing uses. There is no `--force`: it refuses
while

- **a repo resolves to it** — naming those repos. The next `jailbee apply`
  would recreate the directory, and until it ran their containers would
  mount an empty one;
- **it is the host's default** (`credentials.group`) — checked
  separately, because a host with no registered repo still resolves every
  repo to it;
- **a container has been moved into it** — naming those containers. Read from
  the label, so a container of a repo the registry never saw counts too. When
  the containers cannot be listed at all, the command refuses rather than
  guessing: a stopped container keeps its label and would come back reading a
  directory that is gone.

A login the group still holds is **parked**, never deleted: `--yes` (or a
confirmation on a TTY) moves it into the host-wide store, where `jailbee
account ls` lists it as `parked` and `account use` can activate it into any
other group. `jailbee account rm` remains the only command that destroys a
credential. The directory itself is removed with `rmdir`, never recursively —
anything else left in it is named instead of deleted.

### `jailbee account group set [NAME|none] [--force]` / `jailbee account group unset [--force]`

Permanent, repo-wide. `set` writes this repo's group into `global.yaml`
(`none` keeps this repo on its own login instead of sharing); `unset`
removes the entry so the host's default group applies again. Every
container of the repo follows the change except one with its own `use`
override — and an override the change has made **redundant** (it names the
group the repo now uses) is dropped, so that container really does follow the
repo again instead of being pinned to a value that would outrank the next
change. The overrides are cleared after the binds profile is re-rendered:
the container's own device is what mounts its credential until the profile
carries the same one. Refuses while an agent is running in any of the repo's
containers unless `--force` is passed, because a live session can overwrite the
target group's login on its next token refresh. Restart the agent in the
containers afterwards to pick up the new login.

### `jailbee account group use [NAME|none] [<container>] [--force]` / `jailbee account group reset [<container>] [--force]`

Temporary, single-container. `use` moves one container into another
credential group (or, with `none`, out of grouping entirely) for as long
as that container exists — it never touches `global.yaml` and never
affects any other container. `reset` drops the override so the container
inherits the repo's group again; destroying the container also drops it.
Omit `<container>` to pick from this repo's containers. `use --container NAME`
selects the container while leaving the group omitted for the command's picker;
the old positional form remains valid. Supplying different positional and
`--container` targets is refused. Same `--force`
gate and same "restart the agent to pick up the new login" caveat as
`set`/`unset`.

**Naming the repo's own group is a `reset`.** `use` then clears the override
rather than writing one that repeats the repo — such a label outranks the
profile and would keep the container behind at the next `account group set`.
Both commands also leave the repo's recorded account alone when the
container's *effective* group did not change: invalidating it there would
throw away a name nothing can supply again until a container runs the agent.

**Compatibility.** The `user.jailbee.claude_group` container label is the
pre-rename spelling of the group label: read, never written.

## GUI

| Command | Notes |
|---|---|
| `jailbee ide [NAME] [--app idea\|webstorm\|pycharm\|...]` | Launch a JetBrains IDE in the container. Needs `jetbrains.enabled`. One IDE at a time across containers (shared profile). |
| `jailbee chrome [NAME] [URL]` | Launch Chrome (per-container profile slot, seeded from the most recent). Needs `browsers.chrome.enabled` (the pre-1.3.0 top-level `chrome.enabled` still works too, with a deprecation hint). URL falls back to `browsers.chrome.url`, then to the shared `browsers.url`. |
| `jailbee firefox [NAME] [URL]` | Launch Firefox (per-container profile slot). Needs `browsers.firefox.enabled`. URL falls back to `browsers.firefox.url`. Defaults to `source: image` — installed into the golden image, since the host's Firefox is normally a snap and not usefully mountable. |
| `jailbee browser [NAME] [URL]` | Launch the default browser: `browsers.default` when set, otherwise the single enabled browser. Errors and names what to set if that's ambiguous (none, or more than one, enabled). |
| `jailbee apps ls [NAME] [-o json] [--fields ...] [--force]` | List every GUI app this repo's containers can launch — builtins (browsers, JetBrains IDE) plus `apps:` entries, in registry order. Without `NAME` this is config only; with it, a STATUS column probes each app for real (`present`/`missing`). |
| `jailbee apps run [APP] [ARGS...] [--container NAME] [--force]` | Launch a GUI app by name — `APP` comes first and is asked for on a terminal when omitted (exit 2 without one; see `jailbee apps ls`); the container is named with `--container`, not a second positional, because `APP` optional-in-form plus variadic `ARGS` can't be told apart from a middle container slot. An `apps:` entry with `top_level: true` also runs as bare `jailbee <name> [ARGS...] [--container NAME]` — the argv after the name is passed through to `apps run` unchanged, so the container is still named with `--container` and a dash-leading argument still needs a `--` separator (`jailbee <name> -- --some-flag`). A bare `jailbee <name> NAME` silently launches in the *default* container and hands `NAME` to the app as an argument. |
| `jailbee exec [NAME] -- CMD [ARGS...] [--cwd repo\|home\|PATH] [-d\|--detach [--gui]]` | Run any command in the container as the dev user. `-d`/`--detach` backgrounds it — needed for a GUI app run by hand (`jailbee exec smoke -d -- some-gui-tool`), useful for anything long-running; it returns immediately and logs to a file inside the container instead of the terminal. `--gui` (only with `-d`, else exit 2) marks it a GUI app: in a remote SSH session with `remote.ssh.rdp` on it draws on the shared RDP display (started and awaited first); a plain `-d` never touches that display. |

## Cache pools

Any cache pooled via `pooled_caches` or `SharedCache.pool` — `gradle`, `m2`,
`chrome-profile` (when `browsers.chrome.enabled`) and `firefox-profile`
(when `browsers.firefox.enabled`) default on; `npm` and `pnpm-store` ship a
preset but need an explicit opt-in (see
[`config-schema.md` `pooled_caches`](../../jailbee-repo-setup/references/config-schema.md#pooled_caches))
— gets one private slot directory per container instead of one mount
shared by all of them, seeded from the warmest existing slot.

| Command | Notes |
|---|---|
| `jailbee pool ls [NAME] [--format table\|json] [--fields ...]` | List every slot of every pool, or just `NAME`'s. Fields: `pool`, `slot`, `container` (or `(free)`), `warmth_mtime`, `size_bytes`/`size`, `path`. The table footer's "total on disk (deduplicated)" counts each inode once — per-slot sizes above it don't, and over-report once slots share hardlinked files. |
| `jailbee pool prune [NAME]` | Delete every slot with no container attached, for `NAME`'s pool or all of them. |

## Mounts

| Command | Notes |
|---|---|
| `jailbee mount [KIND] [NAME]` | Attach an `optional_mounts` entry (e.g. `aws`) to a live container. |
| `jailbee unmount [KIND] [NAME]` | Detach it. |

(For always-on mounts, list them under `host_mounts` in config instead — that's
the jailbee-repo-setup skill's domain.)

An optional mount is also how a container borrows a credential for a while:
the secret's directory, read-only, with a short `auto_unmount_after`, attached
from the host for the task that needs it. See SKILL.md, "Lending a credential".

## Snapshots

| Command | Notes |
|---|---|
| `jailbee snapshot create [NAME] [TAG]` | Snapshot a container's state (cheap, COW). |
| `jailbee snapshot restore [NAME] [TAG]` | Roll back to a snapshot. `TAG` left out is asked for on a terminal even with one snapshot; exit 2 off one. |
| `jailbee snapshot ls [NAME]` | List snapshots. |
| `jailbee snapshot delete [NAME] [TAG]` | Delete a snapshot. `TAG` asked for like `restore`. |

### Agent quota

`jailbee quota` reports agent subscription windows. On the host it collects live
Claude records and, on demand, probes each ChatGPT account's cheapest eligible
proxy route with a 1-token request (another route only when no headers arrive).
Successful results are cached per account for 15 minutes for on-demand requests.
Host CLI and web share one cache tied to the current ChatGPT login; each
container keeps a separate local proxy-identity cache. In a container
it reports the current agent; `-P PROFILE` selects LiteLLM and `--json` emits
JSON. `jailbee litellm quota` remains the proxy-only command. Claude collection
uses the managed statusline, costs no requests and binds each observation to
the current account grant. Unchanged renders keep their observation time; sessions
without windows do not hide known readings for the same grant. Absent windows
are unknown and expired ones omitted.

Web Quick settings (Ctrl+K / Cmd+K when there is no unique container target) lists all visible Claude and codex accounts
directly beneath its shortcuts, without a heading, with the current context's account first and highlighted. The menu starts with theme, scale
and Settings controls (Settings opens the existing overlay; tooltip Settings · F2),
then quota, then the notifications. It has no container card.
Container and session actions stay in breadcrumb and container card menus,
not inline in Quick settings. **Dismiss all (N)** applies the × of every active
row at once (questions and waiting agents are archived, failures acknowledged,
finished work archived or removed; running work stays); N appears in its
accessible name. Failed/interrupted actions retain
the 100 newest per repository without an age cutoff, and `action_failed` notices
retain 100 globally; older failures may be evicted without dismissal.
Each compact quota line shows agent, short label, a 7-day bar and 5-hour percentage.
Either window at 90% or above warns on the bar and shows High;
missing and expired windows stay unknown. Labels use the email local part, adding
the domain and organisation prefix only on collision within the same agent; the full identifier remains
in a tooltip. Click an account for the unchanged full Accounts view. A
current-context window at least 90% marks the trigger. In the reader, hover, focus
or tap the quota figures to see all visible accounts immediately. The verified
live session's account comes first and is highlighted when a window is known.
Missing, ambiguous or stale session evidence and missing or expired windows
leave session quota unknown, without guessing from the container or model.
A spinner marks the on-demand refresh; Escape or an outside tap closes it.
A request error preserves cached values, but a successful refresh drops readings
that no longer match the current login. Opening the menu, quota breakdown or
Accounts requests quota on demand. Periodic state-service gathers check login
evidence and serve cached ChatGPT windows without sending completion requests.
Claude statusline collection continues in the background. Web repository scope
removes excluded accounts and memberships before delivery.
The host `jailbee quota` command uses the same short account labels, followed by
`(full identifier)` when they differ, for example `claude dev (dev@example.test)`.
On repository routes, accounts used by that repository's containers are current
and sorted first. The terminal dashboard has no quota surface.

Remote repository removal requires `remote.ssh.repo_remove: true` or
`remote.web.repo_remove: true` (both default to `false`) and command-policy
permission. Only visible repository prefixes are accepted; paths, `--force`,
`--purge`, and `--yes` are refused remotely. The command still asks for its own
confirmation. `repo ls` remains host-only.
