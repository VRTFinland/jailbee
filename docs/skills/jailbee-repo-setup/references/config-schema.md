# JailBee configuration schema — full reference

Distilled from `docs/config.md` of the JailBee repo. Read this when SKILL.md doesn't cover a field you need.

## File locations

- Per-repo: `<repo>/.jailbee/config.yaml` (required for a repo you configure with this skill; a directory with no such file still works via the host's `scratch:` block — out of this skill's scope, see the jailbee-usage skill)
- Global: `~/.config/jailbee/global.yaml` (optional, user-level, applies to every repo)

Both files are deep-merged at load time. Repo wins on scalars, repo list appends to global list (`[]` resets), dicts merge recursively per key.

## Top-level keys

| Key | Type | Default | Where it lives by convention |
|---|---|---|---|
| `container_user` | `{uid, gid}` | host uid/gid | global |
| `container` | `{env}` | `env: {}` | repo |
| `shared_dir` | path | `~/.local/share/jailbee/shared/<repo-name>` | repo (auto-derived) |
| `gpg` | `{enabled}` | `enabled: false` (opt-in) | global |
| `git` | `{identity, user: {name, email}}` | `identity: host` | `identity` any layer; `user` global or local only (refused in the repo file) |
| `ssh` | `{enabled, seed_from_host}` | `enabled: false`, `seed_from_host: true` | global |
| `jetbrains` | `{enabled, ide, userprefs_from_host, autostart, toolbox_host_path}` | `enabled: false` (opt-in), rest see below | mixed (see per-key table) |
| `browsers` | `{default, url, chrome, firefox}`, each browser `{enabled, source, host_path, url, dark_mode, autostart}` | `enabled: false` (opt-in), rest see below | mixed (see per-key table) |
| `host_mounts` | list of `{host, container, readonly}` | `[]` | global for personal, repo for stack |
| `optional_mounts` | dict of name → `{host, container, readonly, description}` | `{}` | repo |
| `host_devices` | list of `{path, source, type, mode, gid, uid, group}` | `[]` | repo |
| `host_ports` | list of `{name, port, host_port, proto, host_address, container_address}` | `[]` | repo |
| `shared_caches` | list of `{name, host_subpath, container_path, pool}` | `ssh` only (see below) | repo (rarely overridden) |
| `pooled_caches` | dict of `name` → bool | `{}` | repo, or global for a personal override |
| `share_local` | bool | `true` | repo |
| `egress_allow` | list of strings | `[]` | global for cross-cutting, repo appends |
| `egress_proxy_always` | bool | `true` | global or repo; on the work network every container gets the `HTTP(S)_PROXY` variables from first boot, strict and loose, so no new shell is needed; `false` limits them to strict containers with a wildcard |
| `defaults` | `{memory, cpu, cpu_share, network, storage_pool}` | `16GiB/8/unset/strict/unset` | repo; `cpu_share` and `storage_pool` are host preferences, so leave them out of a committed config |
| `golden` | see below | see below | repo |
| `autostart` | see below | empty triggers | repo |
| `docker_registry_mirror.extra_registries` | list of exact hostnames | `[]` | repo |
| `container_prefix` | string | `repo_root.name` | repo (only if name doesn't match regex) |
| `agents` | dict of name → `{enabled, autostart, command, install, install_check, update, auto_update, install_network, shared, egress_allow, env, skills_dir, install_jailbee_skills, global_instructions, headless}` | `{}` (six presets available: `claude`, `codex`, `gemini`, `aider`, `opencode`, `grok`) | global for the master switch, repo appends |
| `claude` | **legacy alias for `agents.claude`** — same fields, plus Claude-only ones (`plugins_enabled`, `agent_view`, `seed_onboarding`) | `enabled: false`, rest see below | global |
| `pr` | `{agent, ai_description, ai_branch, model, prompt, timeout}` — how `jailbee pr push` writes PR text; see the `pr` section below. The old `claude.ai_pr_*` / `claude.pr_prompt` keys are gone (a load error naming the `pr.*` replacement) | `agent: auto`, rest see below | global for `agent`/`timeout`/`model`, repo for `prompt` |
| `github` | `{enabled, token, project}` | `enabled: false` (opt-in) | Opt in globally; committed repo config may set `github.project` and/or `github: {enabled: false}`; `token` only in host-local `repos/<prefix>.yaml` |
| `terminal` | `{kitty: {enabled, host_terminfo_path}}` | `kitty.enabled: "auto"` | global |
| `loose_auto_revert` | `{enabled, after}` | `enabled: true`, `after: "15m"` | global/repo |
| `ls` | `{fields, hide}` | `fields: null`, `hide: []` | global (personal display preference) |
| `pull` | `{destroy_container, delete_branch}` | both `prompt` | mixed |
| `confirm` | `{auto_target}` | `auto_target: true` | global (personal preference) |
| `push` | `{default_action, default_source, push_from, autofetch}` | `ask` / `base` / `origin` / `true` | mixed |
| `new` | `{clone_from, autofetch, background, submodules}` | `origin/true/false/true` | repo |
| `destroy` | `{background}` | `background: false` | repo |
| `after_new` | enum `shell\|tmux\|none` | `none` | repo |

The schema is **fail-closed** — unknown keys are rejected at load. An empty file (`{}`) is valid and yields full defaults.

## `orchestration.checkpoint` (per repo)

These are repository defaults. An orchestrator's live grant can override
`action` and `self_action` independently; a child's explicit checkpoint label
wins for that child only.

| Key | Type | Default | Effect |
|---|---|---|---|
| `action` | `fresh` \| `compact` \| `none` \| `off` | `fresh` | `fresh` restarts the child's agent; `compact` compacts and continues the same idle session, falling back to `fresh` for unsupported agents. Busy fallback retries only within the fixed 60-second start limit. Both actions require the current `restart` grant and otherwise degrade to `none`. `none` leaves follow-up to the orchestrator. `off` alerts only the orchestrator. |
| `self_action` | `fresh` \| `compact` \| `none` \| `off` | `compact` | Applies only to the orchestrator's own session. `fresh` starts a new session in the same pane with the current runner; `compact` continues the existing session. Both require the current `restart` grant. Unsupported self-session restart degrades to `none` with an explicit reason; ambiguous sessions are left untouched. `none` alerts without acting; `off` sends no self-alert. |
| `timeout` | Positive duration | unset | Legacy fallback: when set, supplies `response_timeout` and `completion_timeout` where those are not set. Accepts seconds or `s`, `m`, `h`, like `orchestration.follow`. |
| `response_timeout` | Positive duration | `10m` | Wait for an answer, counted from each checkpoint request. Same format as `timeout`, which replaces the default when set. Expiry uses one attempt and forces no action; a late reply triggers no automatic action. |
| `completion_timeout` | Positive duration | `30m` | Wait for a submitted compaction to complete, counted from its submission. Same format as `timeout`, which replaces the default when set. A submitted action is never repeated on expiry. An accepted checkpoint must start within 60 seconds, which is not configurable. |
| `max_attempts` | Positive integer | `3` | Attempts in one series of requests, the first request included. A missed answer, a permission cancelled by newer work or a broker restart and an action that could not start (oversized continuation text, for example) each use one; the agent gets the reason and a new request in one message while context stays high, and after the last attempt it is told to continue and one final report lists the reasons; a new series waits until the context has grown. With the follow-up action `none`, a missed answer uses no attempt and is not asked for again. Deferrals and their reminders use none. This also applies to the orchestrator's own checkpoint. |

## `remote.ssh.max_file_size` (host-global)

Maximum extent of an SFTP/SCP write or requested resize, in integer bytes.
Default: `68719476736` (64 GiB). Valid range: 1 to 9223372036854775807.
Set it under `remote.ssh` in the host's `~/.config/jailbee/global.yaml`.
New transfer channels pick up changes without a restart.

## `remote.web.files` (host-global)

Read-only container files in the web dashboard. This is a block, unlike the
`remote.ssh.files` SFTP/SCP boolean; a boolean here is rejected. Changes require a web server restart.

```yaml
remote:
  web:
    files:
      enabled: true
      max_view_mib: 2
      max_download_mib: 2048
      max_dir_entries: 2000
```

Limits are positive integers; `max_download_mib >= max_view_mib`. Text and image
previews use `max_view_mib`; downloads use `max_download_mib`. PDF and attachment
previews go up to 50 MiB, or `max_download_mib` if that is lower.
Reads run as
the configured `container_user`, never root, and require the web session's
repository scope. Disabled endpoints return 404 and transcript paths stay inert.

## `remote.web.uploads` (host-global)

Files attached to agent messages: `enabled` (`true`), `max_file_mib` (500),
`max_files` (10) and `max_request_mib` (1024). The request limit must be at least
the file limit; set on its own to a lower value, it also lowers the file limit.
A reverse proxy's body size limit and read timeout must be raised by hand to
match. Changes require a web server restart.

## Remote web actions

`remote.web` is host-global and always restricts host-only operations. Its
policy defaults match `remote.ssh`: `commands.mode: full` and
`orchestration: ssh`. With `auth.enabled: false` (no login), unset `commands`
and `orchestration` default to `disabled`/`off` (chat follows), because SSH has
no unauthenticated mode; explicit values are honoured and exposed to anyone
reaching the port. `commands.mode: disabled` hides browser action controls;
any other policy enables server-built menus and state-service actions,
subject to command checks, repository exclusions and the separate `network`,
`mounts`, `credential_groups`, `repo_remove` and `orchestration` unlocks.
Browser requests never supply argv or a working directory. Remote repository
removal requires `remote.ssh.repo_remove: true` or `remote.web.repo_remove: true`
(both default to `false`) and command-policy permission. Only visible repository
prefixes are accepted; paths, `--force`, `--purge`, and `--yes` are refused
remotely. The command still asks for its own confirmation; `repo ls` remains
host-only. Attach-style commands and config editors remain unavailable.
Session restart uses `agent restart` under the same command policy, always
confirms through the command prompt channel, and preserves the selected live
session's recorded agent, runner and model rather than current repo defaults.
Restart the web server after policy changes. Critical actions open expanded with
inline command questions; output actions show retained output with theme-token
ANSI colours and diff highlighting. Running job logs follow through the shared
action host. The Outbox dialog previews, marks, publishes and drops proposals
with revision checks; commands disabled also refuses opening it. Its GitHub
publication check is quiet and shows the plan in the footer for confirmation.
Repository Configure → Outbox (`o`) opens the repository dialog; container Mounts
(`m`) opens an inventory overview checked against `ls`, with each attach/detach
separately policy-checked. Mount toggles stay busy until their action finishes.
`mem` asks for a memory limit as on the CLI. E-ink output updates only on request.
Repository headings offer creation and policy-permitted maintenance commands;
New from PR runs `new --pr 0`, asking for the number through the command's prompt
channel. The shared context tree places container actions inline and adds
Repository and Global ancestors (Session in a reader). Global contains scoped
Stop all and Resume (only for a visible resumable repository), Notifications,
the read-only Accounts overview and browser Settings/help. Credential group
assignment requires `remote.web.credential_groups: true` (default `false`;
SSH has the same `remote.ssh.credential_groups` switch), plus full or explicit
allowlist permission for `account group set` / `use`. Exclusions still refuse
both; `--force` is always refused remotely. This unlock exposes any host group's
credential holder read-write to containers, and reconciliation can delete logins.
Other account mutations remain host-only. Repository Egress opens its
read-only rules panel. Keyboard navigation is browser-local, not a YAML field.

## Remote agent chat

Host-global `remote.web.agent_chat` and `remote.ssh.agent_chat` are optional
booleans. Unset, chat follows `commands.mode`: disabled means off, all other
modes mean on. Web and SSH both default to full commands, so chat is on.
An explicit true or false overrides this default; SSH also requires the
command policy to permit `agent say`. Restart the web server after changes.

## `container_user`

```yaml
container_user:
  uid: 1000
  gid: 1000
```

UID/GID of the `dev` user inside the container. Default = host uid/gid so bind-mounted files are readable. Username is hardcoded to `dev` (not configurable).

## `container`

```yaml
container:
  env:
    NODE_OPTIONS: "--max-old-space-size=4096"
    EXAMPLE_VAR: "bar"
  path:
    - scripts           # -> /home/dev/<container_prefix>/scripts
    - ~/bin             # -> /home/dev/bin
    - /opt/vendor/bin   # used as given
```

Container-wide settings applied via the base Incus profile.

- `env` (map, default `{}`) — env vars injected into every process Incus starts in the container: `jailbee shell`, `jailbee tmux`, autostart steps, and any nested tmux/shell window. Values are passed through verbatim (no shell expansion). Key names must match `[A-Za-z_][A-Za-z0-9_]*`. Per-step `autostart.env` and step `env` override on collision.
- `path` (list, default `[]`) — container-side directories prepended to `PATH`, in the order written. This is where a repo's own `scripts/`/`bin/` goes so its commands work unqualified. A relative entry resolves against the container's repo checkout, a leading `~` against `/home/dev`, and an absolute entry is used as given; the host never resolves them, so a typo is silent. An entry may not be blank or contain `:` or a newline. Empty (the default) means no `PATH` is set at all; set it and the profile replaces `PATH` with these entries plus `/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`. A `container.env.PATH` entry overrides the whole thing (`jailbee config validate` flags that combination). Layered like other lists: global entries first, repo's appended.

`jailbee apply` re-applies the profile and prompts to restart running containers so they pick up the new env. `environment.*` is read at `incus exec` time, so a restart is not actually required for these two keys.

## `shared_dir`

Host path bind-mounted into every container under `/mnt/shared`. Holds caches, JetBrains config, Chrome pool, Claude state. A `.owner` stamp file is written here on first `jailbee init`; two repos with conflicting `shared_dir` paths fail on the second `jailbee init`.

## `host_mounts`

```yaml
host_mounts:
  - { host: ~/.gnupg, container: /home/dev/.gnupg, readonly: true }
```

Each entry is bind-mounted into every container. `readonly: false` is allowed but rare for credentials.

Fonts come from the golden image. For host fonts, mount them beside the image's
rather than over them: `{ host: /usr/share/fonts, container: /usr/local/share/fonts, readonly: true }`.

## `optional_mounts`

```yaml
optional_mounts:
  aws:
    host: ~/.aws
    container: /home/dev/.aws
    readonly: true
    description: "AWS creds for ECR pulls"
```

Named, not attached by default. Attach per-container with `jailbee new --mount aws`, or for an autostart run with `mounts: [aws]` on a **stage** (attached for the whole stage, detached when it ends). `description` shows in `jailbee new --help` listings.

## `host_devices`

```yaml
host_devices:
  - { path: /dev/kvm }                        # Android emulator / KVM VMs
  # - { source: /dev/bus/usb/001/004, path: /dev/bus/usb/001/004 }
```

Pass arbitrary host character/block devices into every container as Incus `unix-char` / `unix-block` devices (the same mechanism as the GPU render-node passthrough). Fields: `path` (in-container, absolute, required), `source` (host path, absolute, defaults to `path`), `type` (`unix-char` default, or `unix-block`), `mode` (octal string, default `"0666"`), `gid`/`uid` (Incus profile-device owner), `group` (container group the `dev` user is added to; auto-derived from the host node when unset). Layered like `host_mounts`; `[]` resets.

A device whose host `source` is absent is **skipped** (JailBee does not fail); `jailbee config validate` reports it as an advisory, so a team-shared config still works on hosts lacking the device.

**Access is via group membership, not `mode`.** Devices with a udev `static_node` rule (`/dev/kvm`, `/dev/net/tun`, `/dev/fuse`, …) get reset to their distro default (e.g. `root:kvm 0660`) by the container's `systemd-udevd` on every boot, overriding the profile `mode`. So JailBee adds the `dev` user to the device's owning group — auto-derived from the host node (`/dev/kvm` → `kvm`), or set `group:` to override. Applied on `jailbee new` and `jailbee apply`; a new `jailbee shell`/`jailbee tmux` session picks the group up (an already-open shell must be reopened — check with `id`). `mode`/`gid`/`uid` still apply to the profile device and matter for non-`static_node` devices (e.g. render nodes keep `0666`).

**Security:** opt-in, default empty. Containers are unprivileged, so `/dev/kvm` doesn't grant escape on its own, but each device widens the host-kernel attack surface (KVM ioctls run in host-kernel context). List only what the repo needs.

## `host_ports`

```yaml
host_ports:
  - { name: adb, port: 5037 }                  # host adb server, reachable inside
  # - { name: api, port: 3000, host_port: 9000 }
```

Make a host TCP/UDP service reachable **inside** every container of the repo. Each entry becomes one Incus `proxy` device named `port-cfg-<name>`: the container listens on `container_address:port` and Incus's forkproxy connects to `host_address:host_port` on the host. So `port`/`container_address` describe the container-side listener, `host_port`/`host_address` the host service it reaches. Fields: `name` (handle, `[a-z0-9][a-z0-9-]*`, max 40 chars, unique — also the `jailbee port rm` key), `port` (container-side, 1–65535, required), `host_port` (defaults to `port`), `proto` (`tcp` default, or `udp`), `host_address` (default `127.0.0.1`), `container_address` (default `127.0.0.1`). Both addresses must be IP literals — a hostname is rejected rather than resolved once and pinned into the device. Layered like `host_mounts`; `[]` resets.

**Only this direction is configurable.** A host-side listener is machine-wide, so a repo declaring one would make every branch container of that repo fight over the same host port. The reverse — a container service reachable on the host — is `jailbee port to-host`, run per container. A `direction:`/`to_host:`/`bind:` key in an entry is rejected with that explanation, not a generic "unknown field".

Entries are attached by `jailbee new` and reconciled by `jailbee apply` (added / replaced / removed to match the config) — proxy devices hotplug, so no image rebuild and no restart. Reconciliation only touches `port-cfg-*` devices; a forward added by hand with `jailbee port` is left alone.

**Security:** a forward is a hole through the `net strict` ACL's egress half by construction — forkproxy connects straight out of the container's netns, so the bridge ACL never sees the traffic. Opt-in, default empty; list only what the repo's workflow needs.

## `shared_caches`

Bind-mounts from `<shared_dir>/<host_subpath>` into the container at `container_path`. `container_path` may start with `~` (expands to `/home/dev`). The literal default (`shared_caches:` unset) is stack-neutral — `ssh` only:

| name | host_subpath | container_path |
|---|---|---|
| `ssh` | `ssh` | `~/.ssh` |

Everything else here is **auto-added**, not part of the literal default, by
`Config.effective_shared_caches()`:

| name | host_subpath | container_path | added when |
|---|---|---|---|
| `pnpm-store` | `caches/pnpm-store` | `~/.local/share/pnpm/store` | `golden.stacks.node` enabled |
| `npm` | `caches/npm` | `~/.npm` | `golden.stacks.node` enabled |
| `gradle` | `caches/gradle` | `~/.gradle` | `golden.stacks.java` enabled |
| `m2` | `caches/m2` | `~/.m2` | `golden.stacks.java` enabled |
| `jetbrains-config` | `jetbrains-config` | `~/.config/JetBrains` | `jetbrains.enabled: true` |
| `jetbrains-data` | `jetbrains-data` | `~/.local/share/JetBrains` | `jetbrains.enabled: true` |
| `chrome-profile` | `chrome-pool` | `~/.config/google-chrome` | `browsers.chrome.enabled: true` |
| `firefox-profile` | `firefox-pool` | `~/.mozilla/firefox` | `browsers.firefox.enabled: true` |

> The claude shared caches (`claude`, `claude-install`) are auto-added the
> same way, when `claude.enabled: true`. See `## claude` below.

A manual entry in `shared_caches:` whose `name` matches an auto-add
suppresses it — write your own `host_subpath`/`container_path` for that
name to override just it. Override the whole list with `shared_caches: [...]`, or `shared_caches: []` to disable defaults and auto-adds alike. `name` must match `[a-z0-9][a-z0-9-]*` and be unique. `container_path` must be absolute or start with `~`.

## `pooled_caches`

Turns a `shared_caches` entry into a per-container **pool** instead of a
plain shared mount: each container gets its own slot directory under
`<shared_dir>/<host_subpath>/slots/`, attached as a disk device named
`<cache name>-slot`, seeded from the warmest existing slot. This is for
caches whose tool takes an inter-process lock on the cache directory —
sharing one mount meant one container's lock blocked or failed every other
container's build.

```yaml
pooled_caches:
  gradle: true    # explicit, though gradle already defaults on
  npm: true       # opt in to a shipped-but-off-by-default preset
  m2: false       # opt out of a default-on preset, keep it a shared mount
```

| Key | Type | Default | Description |
|---|---|---|---|
| `pooled_caches` | dict of `name` → bool | `{}` | `true`/`false` overrides pooling for a `shared_caches` entry using its builtin preset (`POOL_PRESETS[name]`). A key naming a cache with no builtin preset is a `ConfigError` unless that cache's own `shared_caches` entry carries an explicit `pool:` block. `chrome-profile: false` and `firefox-profile: false` are also a `ConfigError`: each one's `host_subpath` *is* its pool root, so an un-pooled mount would point every container at the pool's own `slots/` and `by-container/`. Turn a browser off with `browsers.chrome.enabled: false` / `browsers.firefox.enabled: false` instead. |

Builtin presets and their `default_on` (absent keys follow this):

| name | `default_on` | hardlinked (`link_paths`) |
|---|---|---|
| `gradle` | `true` | `caches/modules-2/files-2.1`, `wrapper/dists` |
| `m2` | `true` | `repository` |
| `chrome-profile` | `true` | none (Chrome rewrites its state files in place) |
| `firefox-profile` | `true` | none (Firefox rewrites `places.sqlite`/`prefs.js` in place) |
| `npm` | `false` | `_cacache` |
| `pnpm-store` | `false` | `v3/files` |

It's a dict, not a list, so global and repo config merge it per key
(the generic dict deep-merge rule) instead of one appending to the other.

For a cache with no preset — including a custom `shared_caches` entry —
pool it by giving that entry its own `pool:` block (`SharedCache.pool`)
instead of a `pooled_caches` key:

```yaml
shared_caches:
  - name: my-tool-cache
    host_subpath: my-tool
    container_path: ~/.cache/my-tool
    pool:
      link_paths: [blobs]      # written once, deleted whole — safe to hardlink
      stale_globs: ["*.lock"]  # cleaned on release, excluded from seeding
```

**`link_paths` may only name subtrees whose files are written once and
later deleted whole, never modified in place** — hardlinking a lock file or
an in-place-rewritten file would restore exactly the cross-container
sharing pooling exists to remove.

**An explicit `pool:` block always overrides `pooled_caches`** — even
`pooled_caches: {my-tool-cache: false}` doesn't un-pool an entry that
carries its own `pool:` block, and setting `pool:` on one of the five
presets above replaces its builtin `PoolSpec` rather than merging into it.

`jailbee pool ls [NAME]` / `jailbee pool prune [NAME]` inspect and clean
slots. `jailbee init`/`jailbee apply` create the pool layout and migrate a
pre-existing cache into `slots/slot-0` so it stays warm as the seed source;
a container already running when a pool is created keeps its old shared
mount until it next restarts.

## `egress_allow` — strict-mode allowlist

Entry forms (eight variants):

| Form | Meaning |
|---|---|
| `<hostname>` | All TCP ports to IPv4(s) of that hostname |
| `<hostname>:<port>` | Single TCP port to that hostname |
| `<ipv4>` | All TCP ports to that IPv4 |
| `<ipv4>:<port>` | Single TCP port to that IPv4 |
| `<cidr>` | All TCP ports to that CIDR |
| `<cidr>:<port>` | Single TCP port to that CIDR |
| `*.<domain>` | The domain and all subdomains (apex included), ports 80 and 443, via the egress proxy |
| `*.<domain>:<port>` | Same, single TCP port |

Wildcards are enforced by a Squid proxy container (`jailbee-egress-proxy`), not an ACL: they apply only to tools honouring `HTTP_PROXY`/`HTTPS_PROXY` (on the work network with `egress_proxy_always`, default `true`, set in every container's environment from first boot; on a legacy container, or with the key off, set in strict containers with a wildcard and a **new shell** is needed to see them), there is no TLS interception, and `*` is only allowed as the leading label with at least two labels after it. Loose mode keeps the variables on an always-on container (the proxy passes it unfiltered) and clears them elsewhere. LiteLLM route `egress` lists do not accept wildcards (validation rejects them).

Resolution: hostname entries are DNS-resolved to IPv4 at `jailbee init` / `jailbee apply` time. All A records returned are inserted. If a CDN rotates, `jailbee apply --no-restart` re-resolves and updates the ACL live.

Errors: if any hostname fails to resolve, the entire apply aborts (non-zero exit); previous ACL stays. Treat broken entries as real errors.

Limitations: IPv6 unsupported (`:` clash). UDP egress beyond DNS to the bridge is not user-configurable.

`loose` network mode ignores this list (everything reachable).

For a host-local, uncommitted addition instead of editing this list, see
`jailbee net egress add` in the jailbee-usage skill. The command accepts multiple
entries and an optional container name in any position; `rm` does likewise.

## Network modes

Two hardcoded modes, not user-extendable:

| Mode | Behaviour |
|---|---|
| `strict` | Default-deny ACL on `incusbr0`. Only `egress_allow` destinations reachable. |
| `loose` | Wider egress on dedicated `jailbee-loose` bridge. |

Per-container default: `defaults.network`. Per-stage override:
`autostart.<trigger>[].network` on a **stage** (restored once the stage's
chains finish) — step-level `network` is gone; see `## autostart` below.

## `defaults`

```yaml
defaults:
  memory: 16GiB
  cpu: 8
  network: strict
```

`storage_pool` (the Incus pool new containers are created on) is also accepted, but pool names differ per host: do not put it in a committed config. A host that wants a specific pool sets it in `global.yaml` or passes `jailbee new --storage <pool>`. Unset, the `default` profile's root pool is used.

`cpu_share` (1–100 %, unset = Incus's default 100) lowers the containers' CPU weight against the host's own work, so a busy container does not slow the desktop. It is a host preference too: leave it out of a committed config; the user sets it in `global.yaml` or the repo's local layer.

## `golden`

```yaml
golden:
  alias: ""                       # defaults to <container_prefix>-base
  ubuntu_version: "26.04"
  java: amazon-corretto-17
  node: 24
  # (no `python:` key — the container Python is the base image's system
  #  python3, determined by ubuntu_version; `golden.python` is a load error)
  provision_script: null          # null = bundled install.sh
  provision_env: {}
  extra_apt_packages: []
  disable_snippets: []
  enable_snippets: []             # low-level: opt-in snippets from install.d.available/ (by name)
  stacks: {}                      # recommended: see "Stacks" section below
  docker_seed: null               # opt-in: see Docker image seeding below
```

- `java` / `node`: version pins. Only take effect once the matching snippet is staged (via `stacks` or `enable_snippets`). `amazon-corretto-N` maps to apt package `java-N-amazon-corretto-jdk`; anything else is passed through as a literal apt package name.
- `provision_script`: relative paths resolve against repo root. When set, `install.d/` snippets are not staged.
- `provision_env`: extra env vars for the provisioning script. Reserved keys (`CONTAINER_UID`, `CONTAINER_GID`, `JAVA_PACKAGE`, `NODE_MAJOR`, `PYTHON_VERSION`, `EXTRA_APT_PACKAGES`, `JAILBEE_USER_HOME`, `JAILBEE_PROVISION_DIR`) raise `ConfigError`.
- `extra_apt_packages`: validated against `[a-z0-9][a-z0-9+\-.]*` (Debian package grammar).
- `disable_snippets`: names to drop from the resolved snippet set — logical name (`"registry-mirror-ca"`), numbered name (`"90-registry-mirror-ca"`), or full filename (`.sh` optional); also drops snippets `stacks` auto-added.
- `enable_snippets`: low-level escape hatch. Names of opt-in snippets from `install.d.available/` to install (friendly name like `nodejs`/`docker`, or full filename `30-nodejs`); unioned with the snippets `stacks` implies; complements `disable_snippets`.
- `stacks`: recommended high-level toggles — see below.
- `docker_seed`: `null` disables seeding; when present, `enabled` defaults true. Use this only with Docker in the golden. Fields: `enabled` (bool), `autostart_profile` (optional existing profile), `timeout` (positive minutes, default 60), and `images` (optional fnmatch globs over tagged `repo:tag` names; default `[]` selects all tagged images).

**Data exposure:** a seeded golden contains full Docker image contents, including private code or data baked into those images. Only enable seeding when the contents may be distributed to all containers from the golden. A host-local override may set `golden.docker_seed.enabled: false`. Shared goldens are skipped. On non-btrfs storage every container gets a full copy of the image data.

## Stacks (`golden.stacks`)

The recommended way to enable a language runtime or cloud helper — one
field pins the version *and* stages the snippet, plus the shared caches
and `JAVA_PACKAGE`/`NODE_MAJOR` build-env values it needs:

```yaml
golden:
  stacks:
    java: corretto-17    # or "openjdk-17" | true (→ default-jdk, openjdk snippet)
    node: 24              # or true (→ major 24)
    python: true
    docker: true
    ecr: true
```

| Key | Type | Values | Effect |
|---|---|---|---|
| `java` | bool \| string | `false` (default) \| `true` \| `"openjdk-N"` \| `"corretto-N"` | `true`/`"openjdk-N"` stage `20-openjdk` (apt `default-jdk`/`openjdk-N-jdk`); `"corretto-N"` stages `20-corretto` (apt `java-N-amazon-corretto-jdk`). Adds the `gradle`/`m2` shared caches. |
| `node` | bool \| int | `false` (default) \| `true` \| `N` | Stages `30-nodejs`; `NODE_MAJOR` is `N`, or `24` when `true`. Adds the `npm`/`pnpm-store` shared caches. |
| `python` | bool | `false` (default) \| `true` | Stages `40-python`. |
| `docker` | bool | `false` (default) \| `true` | Stages `50-docker`. |
| `ecr` | bool | `false` (default) \| `true` | Stages `80-ecr-helper`. |

`java` + `docker` together auto-stage `90-registry-mirror-ca` (imports
the registry mirror's CA into the JDK truststore) — opt out with
`golden.disable_snippets: ["90-registry-mirror-ca"]`.

`golden.enable_snippets`/`disable_snippets`/`shared_caches` (and bare
`golden.java`/`golden.node` version pins) remain available directly as
the low-level escape hatch for anything `stacks` doesn't cover.

## Master switches: every host-tooling block is opt-in

`gpg`, `ssh`, `jetbrains`, and `chrome` all ship with `enabled: false`. A blank or `{}` config has none of them turned on — the container is minimal until the user explicitly enables an integration, typically in `~/.config/jailbee/global.yaml`. The `jailbee config init --global` template flips all four to `enabled: true` to give new users a working starting point.

## `gpg`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | RO bind-mount `~/.gnupg`, attach the `gpg-socket` runtime device (read-only), and set `SSH_AUTH_SOCK` in the base profile. `false` skips all three and the doctor `gpg-agent socket` check. |

## `git`

| Key | Type | Default | Description |
|---|---|---|---|
| `identity` | `host` \| `off` | `host` | `host` writes the identity `git config --get` gives in the host repo (repo-local config, `includeIf`, global) into the container's `~/.config/git/config` on `jailbee new` and on every start. Signing keys (`user.signingkey`, `commit.gpgsign`, `tag.gpgsign`, `gpg.format`) follow only when `gpg.enabled`. `off` leaves the file alone. |
| `user.name` / `user.email` | string | unset | Per-field override of the host value. Personal: `load_config` refuses `git.user` in a repo's `.jailbee/config.yaml`. |

Don't add a `~/.gitconfig` host mount for the identity: git reads `~/.gitconfig` after the XDG file, so a mount overrides the per-repo identity.

## `ssh`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | Bind-mount `<shared_dir>/ssh` as `~/.ssh` and enforce `0700` on each `jailbee init`. |
| `seed_from_host` | bool | `true` | First-init copy of host `~/.ssh/{config, known_hosts, config.d/}`. Keys never seeded. Ignored if `enabled: false`. |

## `jetbrains`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | Master switch. When `false`, `jailbee ide` exits 2, autostart skips the IDE launch, the userprefs / toolbox auto-mounts are omitted, and JetBrains license hosts are not auto-added to `egress_allow`. |
| `ide` | enum | `idea` | Which JetBrains binary `jailbee ide` (no `--app`) and autostart launch. Supported: `idea \| webstorm \| pycharm \| goland \| clion \| phpstorm \| rider \| rubymine \| datagrip \| rustrover \| aqua \| dataspell`. |
| `userprefs_from_host` | bool | `true` | RW bind-mount `~/.java/.userPrefs/jetbrains/`. Auto-extends strict-mode `egress_allow` with JetBrains license hosts. Ignored when `enabled: false`. |
| `autostart` | bool | `false` | Launch the IDE after autostart steps. No-op without a graphical session or when `enabled: false`. |
| `toolbox_host_path` | path \| null | `~/.local/share/JetBrains/Toolbox` | Host path RO-mounted to `/opt/jetbrains-toolbox`. `null` disables the auto-mount. Ignored when `enabled: false`. |

When `userprefs_from_host` is on, `egress_allow` is auto-extended (in strict-mode ACL only — YAML field unchanged) with `account.jetbrains.com`, `data.services.jetbrains.com`, `plugins.jetbrains.com`, `download.jetbrains.com` (all port 443).

## `browsers`

Chrome and Firefox, each the same `BrowserConfig` shape under
`browsers.chrome` / `browsers.firefox`, plus `browsers.default` and
`browsers.url`.

| Key | Type | Default | Description |
|---|---|---|---|
| `default` | `chrome` \| `firefox` \| `null` | `null` | Which browser `jailbee browser` opens. `null` resolves at command time: the single enabled browser, or an error naming what to set if more than one (or none) is enabled. |
| `<name>.enabled` | bool | `false` | Master switch. When `false`, `jailbee chrome` / `jailbee firefox` exits 2, the browser is hidden from `jailbee apps ls`, autostart skips its launch, and the `host_path` auto-mount is omitted. |
| `<name>.source` | `host` \| `image` | `host` (Chrome), `image` (Firefox) | `host` RO-mounts an existing host install; `image` installs it into the golden image during `jailbee base build`. **Changing this needs `jailbee base build` (image) or `jailbee apply` (host) to take effect.** Firefox defaults to `image` because Ubuntu's own Firefox is a snap, not usefully mountable. |
| `<name>.host_path` | path \| null | `/opt/google/chrome` (Chrome), `null` (Firefox) | Host path RO-mounted into the container under `source: host` (must be `null` under `source: image`). The container-side mount target is hardcoded per browser (`/opt/google/chrome`, `/opt/firefox`). `null` disables the auto-mount. Ignored when `enabled: false`. A manual `host_mounts` entry with a matching `container:` wins. Setting this on Firefox without a `source` implies `source: host`. |
| `url` | string \| null | `null` | URL every enabled browser opens, unless that browser sets its own. Prefer this over writing the same URL twice. A browser cannot opt back out of it — `url: null` on a browser inherits. |
| `<name>.url` | string \| null | `null` | URL this browser opens, overriding the shared `browsers.url`. `jailbee chrome <name> <URL>` / `jailbee firefox <name> <URL>` override both. |
| `<name>.dark_mode` | bool | `false` | Asymmetric: Chrome gets `--force-dark-mode --enable-features=WebContentsForceDark` (darkens page content too); Firefox gets `GTK_THEME=Adwaita:dark` instead (browser UI only — Firefox has no page-darkening flag). |
| `<name>.autostart` | bool | `false` | Launch this browser after autostart steps. Ignored when `enabled: false`. |

Each enabled browser gets its own per-container profile pool
(`chrome-profile` / `firefox-profile`), so two containers never fight over
one profile directory. The top-level `chrome:` block from before 1.3.0
is gone (a load error); write `browsers.chrome`.

## `apps`

User-defined GUI applications beyond the built-in browsers and JetBrains
IDE — an AppImage, a vendor binary, a wrapper script. Keyed by app name.

| Key | Type | Default | Description |
|---|---|---|---|
| `command` | list[string] | required | Container-side command. A string is shell-split; a list is taken as-is. Not resolved on the host. |
| `args` | list[string] | `[]` | Extra arguments appended after `command`, before any passed on the `jailbee apps run` command line. |
| `cwd` | string | `"repo"` | `repo`, `home`, or an absolute container path. |
| `env` | map[string, string] | `{}` | Extra env vars, merged over jailbee's own GUI environment. |
| `description` | string | `""` | One-line summary shown in `jailbee apps ls`. |
| `top_level` | bool | `false` | Promote to `jailbee <name>` directly. A name colliding with a built-in command is a config error — rename the app or set this `false` and use `jailbee apps run <name>`. |
| `autostart` | bool | `false` | Launch after autostart steps complete. |

```yaml
apps:
  figma:
    command: /opt/figma-linux/figma-linux
    top_level: true
    description: "Figma desktop app"
```

No pool and no auto-mount is generated for an `apps:` entry — that is
deliberate (YAGNI): model an app as a builtin instead if it needs either.
`jailbee apps ls [<container>]` lists builtins and `apps:` entries
together, in that order.

`apps:` merges across the two layers per app name and, within one app, per
key — so a repo can set `autostart: true` on an app defined in
`~/.config/jailbee/global.yaml` without restating its `command`. Two keys
differ: a repo's `command` **replaces** the global one (a second binary
path would otherwise become an argument to the first), while `args`
**appends** to it, the way every other list-valued config key does.

## `services`

Repo service names start with a lowercase letter or digit, contain lowercase
letters, digits, `_` or `-`, and have at most 63 characters. Each has required
nonempty `run`, optional `description` (string, `""`: what the service does and
when an agent needs it; shown by `service ls` and the dashboard) and optional `prepare` (list), `ready` (command), `ready_timeout`
(positive seconds, 120), `status` (read-only command), `status_timeout` (integer
seconds, minimum 1, default 5), `logs.filters` (named regex map, `{}`) and
`logs.history_limit` (tmux scrollback lines, 50000, minimum 1000), `stop` (command), `stop_timeout`
(positive seconds, 10), `working_dir` (repo-relative, `""`), `env` (`{}`), and
`depends_on` (`{}`). Dependency keys name defined services, form an acyclic
graph, and must be ready before start; `{restart: true}` cascades restarts.
`service ls` reports status probe output or errors without changing service
lifecycle state. `logs.filters` maps lowercase names matching
`[a-z][a-z0-9_-]*` to regex strings validated at config load. For example,
`errors: 'error|failed|exception'` can be selected with
`jailbee service logs api --filter errors`. Each service's `logs.history_limit`
contributes to the session setting; JailBee uses the maximum configured value
for newly created windows. Existing panes are not resized and logs are not durable.

Prepare steps have `run`, `network` (`strict`, `loose`, or unset), `mounts`
(list), `env`, `working_dir`, `timeout` (default autostart step timeout), and
`continue_on_error` (false). Loose network or nonempty mounts require host or
orchestrator authorization. Selected services prepare once per container and
start automatically. Convert long-running `background: true` steps to services.

Place stepless `{stage: services}` slots in `autostart.on_start` after setup.
A stage named services with steps/chains remains ordinary work in either trigger
and can coexist with slots; two ordinary services stages are still duplicates.
Do not put a services subset list on an ordinary stage. A stepless services stage
in on_create is invalid: move it to on_start or add work. Slots reject network and
nonempty mounts; elevate service prepare steps instead. Optional `services: [names]` places a subset of the selected
services; names must exist and cannot repeat across slots. Multiple disjoint
slots are allowed, plus at most one bare/null slot for selected services not
explicitly placed. With only subset slots, unplaced services start at the old
generated position before agents (last without agents); no slots keeps the old
behavior. Slots inherit the detach boundary, including `detach: true` on the
slot. Dependencies start with dependents even if placed later. Selection via
CLI/profile/orchestration still decides which services run; slots only place
the selected dependency-closed plan. An empty list at a slot starts none.
Legacy flat steps named services stay ordinary steps. Slots use occurrence keys
in branch diffs, and multiple service-start stages have separate status rows
(services#1, services#2, ...). A legacy container plan without depends_on metadata
runs the full selected plan, including prepare, rather than partition unsafely.

### Health and waiting

Optional `health` is a shell command and `health_timeout` is an integer of at
least 1 second (default 5). A failed or timed-out health check marks a live ready
service unhealthy on status reads; if omitted, `ready` is reused, and with
neither there is no probe. Prefer a health endpoint that checks critical
dependencies over a static `UP` response. Health failures do not trigger an
automatic restart. Use `jailbee service wait` to wait for state changes.

### Runtime arguments

Set `services.<name>.args: true` to permit positional arguments supplied after
`--` to service start/restart (default: false). Forward them in the service
command, for example `run: './scripts/dev/restart "$@" && exec tail -f /dev/null'`.
`--env KEY=VALUE` works without enabling args. Overrides are one-off unless
`--persist` saves them; plain restart uses persisted defaults and `--reset-args`
clears stored args and env before applying new options. Status hides env values.


## `autostart`

IDE and browser launches are controlled by `jetbrains.autostart` /
`browsers.<name>.autostart` (and, for a plain GUI app, `apps.<name>.autostart`),
not here. The `autostart` block describes the in-container shell work, as
**stages** of **chains** of **steps**.

Optional `profiles` maps names to `all` or `{stages: [NAME, ...]}`;
`default_profile` is required with profiles and invalid without them.
Profiles require stage-form triggers, nonempty lists and known stage names
(`agents` and reserved services slots are never filtered; ordinary services
stages still follow stage selection); `all` is not a legal profile name. A name selects that stage in both triggers in config order.
`new --autostart-profile NAME` stores a selection; `autostart profile C NAME`
switches it later, starting missing one-shot stages and newly selected start
stages on a running container. Attempted one-shot stages are never rerun,
even on failure; a lighter profile stops nothing. Agent/app autostart stays
independent. Repos without profiles behave as before.
`restart C --choose-options` asks for a profile or custom services through the
same prompt backend as the terminal/dashboard; a profile choice resets explicit
services, while custom services retain the stored profile. This is opt-in and
cannot accompany explicit autostart choices. `autostart profile C --choose`
opens the profile picker without changing the default show-only meaning of an
omitted profile. `mem C --show` is read-only usage/limit output; it does not
change `defaults.memory` or a container override.

```yaml
autostart:
  on_create: []         # list of Stage (or, legacy, list of Step — do not mix)
  on_start: []          # list of Stage (or, legacy, list of Step — do not mix)
  step_timeout: 600     # default per-step timeout in seconds
  env: {}               # global env merged into every step
```

**Write new configs in the stage form.** A stage owns the network profile
and the mounts for everything it runs; a stage's chains run in parallel,
a chain's steps run in order:

```yaml
- stage: setup                 # required, unique within the trigger
  network: loose                # strict|loose|null — switched once for the whole stage
  mounts: []                    # optional_mounts keys, attached for the whole stage
  detach: false                 # true: this stage + everything after it moves to the background
  chains:                       # OR `steps:` below — never both
    - name: deps
      steps:
        - { name: install, run: "pnpm install" }
    - name: assets
      steps:
        - { name: build-assets, run: "pnpm build:assets" }
```

`steps:` on a stage is shorthand for one chain named `main` — use it for
the common case of a stage that just runs things in order:

```yaml
- stage: dev
  steps:
    - { name: server, run: "pnpm dev", background: true }
```

A stage may set `chains` or `steps`, never both. Step schema (unchanged):

```yaml
- name: dev                    # required, unique across the WHOLE trigger, not just its chain
  run: "pnpm dev"              # required, shell command as dev user
  env: {}                      # per-step env (merged on top of autostart.env)
  working_dir: ""              # relative to repo_dir; empty = repo_dir itself
  background: false            # detach in tmux window; don't wait
  timeout: null                # per-step override; null = step_timeout
  continue_on_error: false     # non-zero exit warns instead of aborting
```

**`network` and `mounts` are stage keys only.** A step that sets either
(inside a stage or in a flat list) is a load error naming the enclosing
stage; see [Removed config keys](../../../upgrading-to-2.0.md#removed-config-keys).

`jailbee config validate` also rejects: a duplicate stage name in one
trigger, a duplicate chain name in one stage, a duplicate step name
anywhere in one trigger, and a step name that collides with an
autostarting agent's own launch-window name (see `agents:` below).

**The reserved `agents` stage** (stage form only) is where `jailbee` puts
the generated per-agent launch steps for every `agents.<name>.autostart:
true`. Leave it out and `jailbee` inserts one itself at the right spot; if
you write `{stage: agents, ...}` yourself (to pin its position, `network`,
`mounts` or `detach`), it must not carry `chains`/`steps` of its own —
`jailbee` fills those in. It only ever gets filled under `on_start`; an
explicit one under `on_create` is simply dropped (agents never autostart at
creation time).

A plain list of Step under `on_create`/`on_start`, with no `stage:` keys
anywhere, still works as one implicit stage with no network switch and no
mounts:

```yaml
- name: dev                    # required, unique within trigger
  run: "pnpm dev"              # required, shell command as dev user
  env: {}
  working_dir: ""
  background: false
  timeout: null
  continue_on_error: false
```

To switch the network or attach mounts, wrap the steps in a `- stage:`
entry.

Steps run inside a container-local tmux session named `autostart`. Attach with `jailbee tmux <container>`. Step windows are created detached, so a run in flight never steals focus from an attached user; a failed step keeps its window (and its output) open, a successful one closes it. Background steps keep running until the container stops.

**Detaching a run.** A stage marked `detach: true` — and everything after
it — moves to a background supervisor once the CLI would otherwise wait
for it, so `jailbee new`/`start`/`restart` hand back the session (or a
shell/tmux attach) after the last blocking stage rather than after every
stage. `jailbee autostart status <container>` / `jailbee autostart cancel
<container>` inspect and stop a detached run; `--wait` (foreground
everything) / `--no-wait` (hand off after the first stage) override the
config per invocation on `new`/`start`/`restart`. `jailbee job log
<container>` prints the supervisor's own output; `--follow` streams it until
the job ends. There's no separate autostart log command. Two narrow gaps worth
knowing: `jailbee destroy` does not refuse while a detached run is in flight
(`stop`/`restart` do), and on `jailbee new --background` autostart GUI apps launch
after every deferred stage finishes rather than right at the hand-off.

**Source, in clone mode:** `jailbee new <branch>` reads this block from the target branch's committed `.jailbee/config.yaml` at the commit it clones, not from the operator's checkout. Every other key in this document stays operator-controlled regardless of branch. A branch step that widens `network` to `loose` prompts for confirmation (`--yes` skips); no committed config, or one that fails validation, falls back to the operator's own autostart. See `docs/config.md#where-does-the-autostart-config-come-from` in the JailBee repo.


## `push`

Policy for `jailbee git push`'s interactive default-picker. Layered: `~/.config/jailbee/global.yaml` sets a user-wide default; a repo's `.jailbee/config.yaml` may override.

```yaml
push:
  default_action: ask    # "merge" | "rebase" | "plain" | "ask"
  default_source: base   # "default-branch" | "current" | "base" | "ask"
  push_from: origin      # "origin" (default) | "local"
  autofetch: true        # fetch origin/<source> on the host first
```

`default_source: "base"` (the default) resolves to each container's recorded base branch (`user.jailbee.base_branch`); `"default-branch"` always uses the repo's default branch regardless of the container's base; `"current"` uses the host's currently checked-out branch; `"ask"` opens an interactive picker every time. `default_action` defaults to `"ask"`; `"plain"` is transport-only (no merge/rebase applied in the container).

`default_source` picks *which branch*, `push_from` picks *which copy of it*. With `push_from: origin` + `autofetch: true` (the defaults) the host fetches and pushes `refs/remotes/origin/<source>`, mirroring `new.clone_from: origin` — a local `refs/heads/<base>` only advances on `git pull`, so after a plain `git fetch` it is the stale copy, and pushing it force-moves the container's `refs/jailbee/base/<base>` anchor backwards. `push_from: local` restores the reverse order. Per-invocation overrides: `--from-local`, `--from-origin`, `--fetch`/`--no-fetch`. `--current` always resolves locally; `--pr` ignores these keys entirely and pushes `refs/jailbee/pr/<N>/head`.

## `fork`

```yaml
fork:
  warm_paths:
    - .gradle
    - "*/build"
    - app/bibleview-js/node_modules
```

Default `[]`. Repo-relative globs select existing Git-ignored build outputs.
`*`/`?` match within a segment; `**` matches zero or more segments. Absolute
paths, `..`, and `.git` roots are refused. Warm paths seed HEAD forks only,
using btrfs reflinks; other pools, dirty sources, and non-HEAD `--ref` forks
are skipped with a note. `--warm PATH` replaces the list (repeatable), while
`--no-warm` disables seeding for one fork. The flags are mutually exclusive.

## `new`

Defaults for `jailbee new`.

```yaml
new:
  clone_from: origin    # "origin" (default) | "local"
  autofetch: true       # git fetch before cloning so origin/<default> is current
  background: false     # provision detached by default (like always passing -b)
  submodules: true      # bring the repo's submodules along into the clone
```

- `clone_from`: `origin` clones the **upstream** tip (`origin/<default>`); `local` clones your possibly-stale local branch.
- `autofetch`: when `origin`, fetch first so the clone is current. `--no-autofetch` skips per-invocation.
- `background`: makes detached provisioning the default; `jailbee new --no-background` forces foreground for one run.
- `submodules`: `false` skips submodule handling entirely.

## `destroy`

```yaml
destroy:
  background: false     # detached destroy by default (like always passing -b)
```

`jailbee destroy --no-background` forces foreground for one run.

## `boot`

```yaml
boot:
  background: false     # detached start/restart by default (like always passing -b)
```

One key for both `jailbee start` and `jailbee restart`: what takes the time in
either is the autostart run that follows the boot. `--no-background` forces
foreground for one run.

## `ls` / `dashboard`

Which columns `jailbee ls` shows by default. The dashboard (`jailbee
dashboard`) doesn't read this block — see below.

```yaml
ls:
  fields: null      # explicit ordered list, or null for the built-in default
  hide: []          # subtractive; applies only when `fields` is null
```

`fields`, when set, wins outright and may name a column that's off by
default (`local_diff`, `local_count`) or would otherwise be hidden by a
dynamic rule (e.g. `pr` with nothing open) — naming a column is a request
for exactly that column. Setting `ls.fields` also disables automatic terminal
width fitting, as do `--fields` and `--wide` / `-w`. With default columns,
`jailbee ls` drops low-priority columns to fit a terminal; piped output and
JSON are unaffected. `hide` only prunes the *built-in* default set.

Allowed names: `name`, `full_name`, `alias`, `repo`, `mode`, `base`, `state`,
`created`, `job`, `network`, `ttl`, `loose_until`, `ip`, `memory_limit`,
`mem`, `wt`, `target_diff`, `ahead_count`, `behind_count`, `conflict`,
`host_ahead`, `host_behind`, `local_diff`, `local_count`, `git_status`, `pr`, `context`. Three things are problems: an unknown
name (reported with the allowed set listed), `fields: []` (no columns at
all — use `fields: null` for the built-in default set), and a name repeated
inside `fields`. None of these is fatal at load time, in either file — a
column choice is a personal display preference, and a typo must never break
an unrelated command. Both `~/.config/jailbee/global.yaml` and a repo's
`.jailbee/config.yaml` recover the same way (unknown name dropped, duplicate
collapsed, an empty/emptied `fields` reset to the default set — `hide`
itself is never reset, since an explicitly empty `hide` is a real value) and
print a warning naming the file it came from. `jailbee config validate` is
where all three are still errors, for both files.

Applies to **table** output only — `jailbee ls -o json` always emits its own
built-in field set regardless of this block, so a personal display
preference can't silently narrow a script's expected JSON shape. An
explicit `--fields` flag on the CLI beats this block in every format.

Status compares directly with the host's local ref for the recorded base
branch, falling back to the configured upstream's last-fetched tracking ref
when the local branch is absent. It never fetches. When both refs exist the
local ref wins; tracking-ahead/diverged notices describe only the fetched ref,
not the remote server. Missing refs or an unreadable selected commit produce
unknown comparison values rather than using a pinned anchor. Explicit JSON
`git_status` exposes `target_diff`, `ahead_count`, `behind_count`, `base_source`,
`base_sha`, `tracking_relation`, `upstream_ref`, `sync_target`,
`host_ahead_count` and `host_behind_count` (the DIFF/↑/↓/MERGE columns compare
with the sync target: the PR head for a PR container, otherwise the host
branch; the `git_status` text column and picker titles carry a `pr` marker
for a PR-head comparison); `behind_count` is digits, `"?"` or `"missing"` (the
container lacks the target commit: behind, count unknown); its submodule line fields
are `target_ins`/`target_del` (with `ahead_commits`/`behind_commits` for graph
counts).

The former `ahead_diff` column was retired because it represented a three-dot
contribution diff. Configured `ahead_diff` values warn during migration, and
explicit `--fields ahead_diff` errors. Use `target_diff` for the direct tree
comparison or `jailbee git diff --incoming` for the former contribution patch.

`ls:` lives in either layer, merged field-by-field like `loose_auto_revert`
— *not* through the general deep-merge pipeline, which appends lists and
would concatenate the two `fields` lists. A repo `fields` replaces the
global one; `fields: null` in the repo restores the built-in default set.
Column choice is a personal preference, so the normal home is
`~/.config/jailbee/global.yaml`; setting the block in a repo's
`.jailbee/config.yaml` overrides it for everyone working there — deliberate
and rare.

### The dashboards remember their own columns

`jailbee dashboard` does **not** read column preferences from config.
It remembers its own columns and its own folded repo groups in
`state.sqlite`'s `view_prefs` table, one row per front-end (terminal and web). Change it in the TUI with
`F2` (or `S`): `↑`/`↓` move, `Shift+↑`/`Shift+↓` moves a column, `Space` toggle, `Tab` switch between Fields and
Repos, `Esc` close — changes apply and persist immediately. Column order and
row sort (`<`/`>`/`I`, header click) are remembered per front-end too. Enabling a column still means "show it when it has
something to say": the four dynamic columns (`job`, `ttl`, `pr`, `mode`)
appear only when they apply, unlike `ls --fields`, where naming a column
forces it on.

**`dashboard.fields`, `dashboard.hide` and `dashboard.auto_hide` in global
config, and any `dashboard:` block in repo or host-local config, are gone** (a
load error; see [Removed config keys](../../../upgrading-to-2.0.md#removed-config-keys)).
Dashboards start from the default columns.

### `dashboard.notifications` (host-global only)

Terminal dashboard desktop delivery, stored in `~/.config/jailbee/global.yaml`.
Change from **F2 / S > Notifications**; changes apply immediately to that
session and persist for future sessions. Remote sessions may change only
`remote.enabled`, also via **F8** or Global > **Desktop notifications: on/off**.
In local shells and ordinary SSH logins those shortcuts toggle `enabled`; the
remote switch is independent. F8 reports the new state and its scope. Ordinary
SSH logins retain full notification-settings editing.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `archive_expiry` | duration / `0` / `never` | `1h` | Resolve informational archive entries after their age since completion/archiving exceeds this duration; units are `s`, `m`, `h`, `d`, and `0`, any zero duration, or `never` disables expiry. To apply changes, close every terminal dashboard and browser tab showing the web dashboard, then wait about a minute for the state service to exit; the next dashboard starts it with the new setting. Failed/interrupted actions retain the 100 newest per repo without an age cutoff; `action_failed` notices retain 100 globally. **Dismiss all (N)** sweeps eligible failures even when unseen; **Clear archive** clears only informational history. |
| `enabled` | bool | `true` | Enable local terminal desktop delivery. |
| `remote.enabled` | bool | `false` | Enable JailBee remote SSH delivery instead of the local switch (`JAILBEE_REMOTE_SESSION` or `JAILBEE_REMOTE_TRANSPORT`); uses the same types and method. Editable remotely, host-global across JailBee remote SSH sessions. |
| `method` | `auto` / `dbus` / `osc` / `off` | `auto` | Display (`DISPLAY` or `WAYLAND_DISPLAY`) plus `DBUS_SESSION_BUS_ADDRESS`: `notify-send`; otherwise OSC, and always OSC over SSH (`SSH_CONNECTION` or `SSH_TTY`). |
| `osc9` | bool | `false` | OSC 9 instead of OSC 777 when using terminal delivery. |
| `types` | list | `[waiting, questions, child, action_failed, agent]` | Enabled types; also accepts `action_succeeded` and `cache_cooling` (opt-in). An empty list disables all types. |

D-Bus tools are optional. `gdbus` enables close-on-resolution and capability
probing; actions can focus an X11 terminal with `wmctrl` and `WINDOWID`.
Otherwise delivery is informational. OSC text is sanitized; OSC cannot close
resolved notifications. Reconnects do not replay already delivered keys within
one dashboard run. No base rebuild or apply is required for these preferences.

### `dashboard.prompt_cache_ttl` (host-global only)

The prompt-cache TTL per model, for the cache marker on each agent session in
both dashboards (none while the session is busy): nothing while warm, an amber `⧗` once 80 % of the TTL has
passed since the session's last real transcript event (answer soon to keep the
cache), a dim blue `❆` at 100 % (the cache is lost). The pill tooltip and the
side panel give the exact age; the model id is the session's latest real
(non-synthetic) reply. A Claude session's transcript comes first: the TTL of its
latest cache-writing turn (1 hour wins over 5 minutes) is used. The rows are the
fallback when the transcript records none: a list of `{match, minutes}` rows, tried in order
before the built-in rows `claude-*` 5, `gpt-*` 30 and `o[0-9]*` 30 (OpenAI o-series); the first
shell-style glob matching the model id wins, and an unknown or unmatched model
gets 5 minutes. Read when the dashboard state service starts: to apply a
change, close every terminal dashboard and every browser tab showing the web
dashboard, then wait about a minute for the service to exit; the next dashboard
starts it with the new rows.

```yaml
dashboard:
  prompt_cache_ttl:
    - match: "claude-opus-*"   # e.g. a 1-hour cache
      minutes: 60
```

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `match` | string (glob) | required | Matched against the session's model id. |
| `minutes` | number > 0 | required | Cache lifetime of matching models. |

## `context_levels` (host-global only)

Set this ordered list in `~/.config/jailbee/global.yaml`. The broker and both
dashboards use the same levels for a session's measured context.

```yaml
context_levels:
  - model: 'claude-opus-*'
    warn: [500k, '70%']
    high: [800k, '90%']
  - model: '*'
    warn: [150k, '70%']
    high: [300k, '90%']
```

The first case-sensitive shell glob matching the session's actual model id
wins. Put `'*'` last to cover unmatched or unknown models. Without a matching
rule, warn starts at 150k tokens or 70%, and high at 300k tokens or 90%.

`warn` and `high` each accept a positive whole token count (`300000`, `300k`,
`1M`), a whole percentage (`1%` to `100%`), or a list with one of each. The
first reached applies; percentage thresholds need a known context window.
A `high` percentage means the window is nearly full; a `high` token count is a
cost and speed threshold, whatever share of the window is used. A reached `high`
percentage outranks a `high` token count, and both outrank `warn`. The dashboards
show these as Pressure (red), Optimize (orange) and Warn (yellow).
For each unit used in `high`, `warn` must provide that unit at or below it,
so high cannot precede warn at any window size. The state service reads these
rules at startup; restart it to apply changes.

## `pull`

Post-merge cleanup policy for `jailbee git pull`. Each step is `prompt` (ask, the default), `always`, or `never`.

```yaml
pull:
  destroy_container: prompt    # destroy the container after a successful merge?
  delete_branch: prompt        # delete the merged host branch after the merge?
```

`jailbee git pull --cleanup` forces both; `--no-cleanup` skips both, overriding this block.

## `confirm`

Confirmation for `push`/`pull`/`checkout` when JailBee picks the target container
itself (exactly one exists, no name given) rather than the user naming it or
picking it from a list.

```yaml
confirm:
  auto_target: true    # ask before push/pull/checkout when only one container exists
```

With `confirm.auto_target` on (the default), the command prints a plan block
— both branch names, both tips, the action — and asks `[Y/n]` before doing
anything. `--confirm` / `--no-confirm` override it per invocation. Off a TTY,
`pull` and `checkout` print the plan block and only skip the prompt; `push`
needs an explicit container name off a TTY in the first place, so it never
reaches this confirmation there.

## `loose_auto_revert`

Controls how `jailbee net loose` reverts to the previous mode.

```yaml
loose_auto_revert:
  enabled: true    # auto-revert loose → previous mode after the TTL
  after: "15m"     # duration string ("5m", "30s", "1h") or bare integer minutes
```

`after` is only the **default** TTL: `jailbee net loose <name> --for <dur>` sets it per invocation (`30s`/`45m`/`4h`, max 24h, or `never`), and `--no-revert` stays loose indefinitely. Given neither flag, JailBee asks on a TTY (with `JAILBEE_NONINTERACTIVE` unset and `enabled: true`) and otherwise applies `after` silently. `enabled: false` means JailBee schedules no TTL and never asks — an explicit `--for` is still honoured. `jailbee ls` shows the remaining TTL while any container is loose.

## `share_local`

```yaml
share_local: true
```

When `true` (default) and a `.local/` directory exists at the repo root, it's bind-mounted RW into the clone at `~/<container_prefix>/.local` — a git-excluded host⇄container scratch channel. Set `false` to disable.

## `after_new`

```yaml
after_new: none        # "none" (default) | "shell" | "tmux"
```

What `jailbee new` does after a successful provision: `none` returns to the host prompt; `shell` opens an interactive bash login shell in the container; `tmux` attaches the autostart tmux session (creating it on demand). Override per-invocation with `jailbee new --attach <mode>`, the `--tmux` / `--shell` shorthands, or `jailbee new --no-attach`. `--attach shell`/`--attach tmux`, `--tmux`, and `--shell` force foreground provisioning (overriding `new.background`); `--attach none` / `--no-attach` don't, since there's nothing to attach to, and — like those — this config default yields silently to a background run rather than erroring.

## `github`

GitHub CLI (`gh`) integration inside containers.

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | Master switch. Enable globally; a committed repo config may contain only `github: {enabled: false}` to override it. When `true`: auto-adds `api.github.com:443` to strict-mode egress, writes `/etc/profile.d/jailbee-github.sh` (exports the token) on boot and `jailbee apply` (removed again when disabled or the token is gone), and enables the `github` doctor checks. The `gh` binary is always in the golden image regardless. |
| `token` | PAT | unset | This repo's fine-grained personal access token. A `SecretStr` (masked in config dumps). **Set only in the host-local file `~/.config/jailbee/repos/<container_prefix>.yaml`**, mode `0600` — `load_config` rejects tokens in the committed repo file and `github.token` in `global.yaml`. |

With `enabled`, `api.github.com:443` is on the strict allowlist, so `gh` reads work in strict mode. Writes do not: the token is read-only (below), and `github.com` itself is reachable only over HTTPS when Claude's plugins add it, with no write credential.

**This token must be scoped read-only:** Contents: Read, Issues: Read,
Pull requests: Read, Metadata: Read — no write permission at all. The container's
`gh` only ever reads; every issue or PR write an in-container agent proposes
is staged as a proposal (in the host outbox store, for issues and PRs)
for a human to apply from the host with `jailbee issue apply` / `jailbee
review apply` / `jailbee outbox apply`, using the host's own `gh`. jailbee cannot verify a
fine-grained PAT's effective permissions, so a token scoped wider than
read-only silently bypasses that review step. See the
`jailbee-issue-management` and `jailbee-pr-review` skills.

## `terminal`

Terminal-emulator integrations. Currently only kitty.

```yaml
terminal:
  kitty:
    enabled: auto              # "auto" (default) | true | false
    host_terminfo_path: null   # explicit host path, or null to autodetect
```

When you run `jailbee shell`/`jailbee tmux` from a kitty terminal, `TERM=xterm-kitty` propagates into the container. The golden image ships that terminfo entry; this block also RO bind-mounts the host's file, for containers built from older images (planned for removal in 2.0.0).

- `kitty.enabled`: `"auto"` and `true` mount the host file when found (none found is not an error); `false` disables.
- `kitty.host_terminfo_path`: explicit path, else autodetect probes `/usr/share/terminfo/x/xterm-kitty`, `~/.local/kitty.app/lib/kitty/terminfo/x/xterm-kitty`, `~/.terminfo/x/xterm-kitty` in order.

## `container_prefix`

Defaults to `repo_root.name`. Must match `[a-z0-9][a-z0-9-]*`. Override when the directory has uppercase, dots, or underscores. Prefix appears on every `jailbee`-owned Incus resource (containers `<prefix>-<branch-slug>`, profiles `<prefix>-net-strict`, ACLs `<prefix>-strict`).

## `docker_registry_mirror.extra_registries`

```yaml
docker_registry_mirror:
  extra_registries:
    - 803520778560.dkr.ecr.eu-north-1.amazonaws.com
```

Exact hostnames: no wildcard (`*.x`, `.x`), no `:port` (the mirror serves registries on 443 only), no scheme, no path. Required for every registry outside rpardini's defaults (Docker Hub, registry.k8s.io, gcr.io, quay.io, ghcr.io): the mirror refuses unlisted registries (dockerd reports `Forbidden`). Pushes into rpardini mirror's `REGISTRIES` env on next `jailbee new` / `jailbee apply`; second pull hits the cache.

## `agents.models` and `agents.model_policy`

Optional user-authored model guidance, normally in `~/.config/jailbee/global.yaml`:

```yaml
agents:
  models:
    haiku:
      label: "Small coding model"
      use_for: "Well-scoped coding subagents"
      avoid_for: "Architectural reviews"
      notes: "Our coding backend alias"
    opus: {}
  model_policy: "Prefer haiku for coding; use opus for difficult reviews."
```

The example is a user's policy, not a JailBee recommendation. Defaults are
`models: {}` and `model_policy: ""`. Every model field (`label`, `use_for`,
`avoid_for`, `notes`) is an optional string defaulting to `""`; unknown fields
are rejected. Keys name runner model tiers or aliases; this advisory map neither
changes runner validation nor grants model access. A repo layer can override a
single field without losing other fields or models; host-local
`repos/<prefix>.yaml` overrides repo, which overrides global.

Both keys have separate config-editor fields, not agent entries. `models` is
reserved: rename any agent with that name and update its references.
`models: null` is accepted as an empty map. In any
container, `jailbee agent models [--json]` reads the effective map and policy
live through the broker. Host edits appear on the next query with no `apply`
or restart. Consult the command and follow `model_policy` when selecting models
for subagents or child runners. An empty map gives a configuration hint.

## `agents`

Generic hook for terminal coding agents. A mapping keyed by agent name
(`{codex: {...}, gemini: {...}}`), not a list — this is what lets the repo
layer tweak one field of an agent the global layer already turned on
without the deep-merge pipeline's list-append rule producing a duplicate
entry. Six presets ship built in: `claude`, `codex`, `gemini`, `aider`,
`opencode`, `grok`. **`claude` is the recommended integration** — the
other five are best-effort templates with varying verification (`codex` and
`opencode` install and run with a real account; host lists are best-effort
for all five), correct as needed.

An agent name matching one of the six presets is deep-merged over that
preset, with the same append/reset rules as every other list field; any
other name is used as-is with no preset base. Two merges, not three:
global.yaml and the repo config combine with each other first, and the
preset is merged under that single combined result — so an
`egress_allow: []` reset only sticks in whichever layer has the last word
for that agent (usually the repo layer). `docs/agents.md` has the worked
example.

Install and update run **only at `jailbee new`** — enabling an agent for an
existing container and running `jailbee apply` attaches the mount and
widens egress but never installs the binary, so the autostart window fails
with exit 127 until the container is recreated. `<agent>` and
`install-<agent>` are also effectively reserved autostart tmux window
names: a step of either name has its window killed when the agent runs.
`jailbee config validate` rejects a hand-written step named after an
autostarting agent (a config error, not just a warning — with parallel
chains a collision can kill a *running* sibling step); `install-<agent>` is
not checked, so still avoid that name yourself. The `install-<agent>` step
is bounded by `autostart.step_timeout` (default 600s) and its window
survives the run, so a failed or stuck install is read with `jailbee tmux`.
Installs also run under `jailbee new --no-autostart` — they are
infrastructure, not user autostart steps — while the agent's own launch
window is skipped there.

Every autostarting agent's launch step is generated for you, into
`on_start`. In the stage form (see `## autostart` above), it lands in the
reserved `agents` stage — write one yourself to pin its position/network/
mounts/detach, or leave it out and `jailbee` places it right before
whatever would otherwise be deferred. In the legacy flat form, generated
steps are simply appended after your own `on_start` steps; there is no
reserved slot there, and a step named `agents` is ordinary.

```yaml
agents:
  codex:
    enabled: true
    autostart: true
```

| Field | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | Master switch. Gates the shared mount, the strict-mode egress add, install/update at `jailbee new` time, and the `jailbee doctor` shared-dir check. |
| `autostart` | bool | `false` | Launch `command` in a background autostart tmux window. Requires `enabled: true`. |
| `command` | string | `""` | The command line the autostart window execs; also the default source for `install_check`. Required when `enabled: true`. |
| `install` | string \| null | `null` | Shell command run at `jailbee new` time when `install_check` fails. |
| `install_check` | string \| null | `null` | Probe deciding install-vs-update. Defaults to `command -v <first token of command>`. |
| `update` | string \| null | `null` | Shell command run at `jailbee new` time when `install_check` succeeds and `auto_update` is true. |
| `auto_update` | bool | `true` | `false` leaves an existing install untouched; a missing one is still installed. |
| `install_network` | `strict` \| `loose` | `strict` | Network mode for the install/update step only. |
| `shared` | list of `{subpath, path, type, seed, private}` | `[]` | Bind mounts from `<shared_dir>/<subpath>` to `<path>`. `type: dir` (default) or `file`; `seed` (file only) is written once if the target is absent. Share the agent's auth/settings surface only — never a cache, history, log, or a generically-named file like `~/.env`. `private` (dir only) names subpaths inside the mount that stay per container. |
| `egress_allow` | list[string] | `[]` | Strict-mode allowlist entries added while this agent is enabled. Same grammar as top-level [`egress_allow`](#egress_allow--strict-mode-allowlist). |
| `env` | map[string, string] | `{}` | Env vars passed to the install/update step and the autostart launch step. |
| `skills_dir` | string \| null | preset | Container-side directory the agent reads user-level skills from (`~/.codex/skills`, …). When set and covered by a `shared` mount, `jailbee new` / `jailbee apply` copy the bundled jailbee skills (`jailbee-container`, `jailbee-usage`, `jailbee-artifact`, `jailbee-repo-setup`, `jailbee-pr-review`, `jailbee-issue-management`, `jailbee-bug-report`, `jailbee-orchestration`, `jailbee-orchestration-child`) into the shared copy of it. The four skill-capable presets set it (`claude` `~/.claude/skills`, `codex` `~/.codex/skills`, `gemini` `~/.gemini/skills`, `opencode` `~/.config/opencode/skills`); `aider` and `grok` have none. Rejected at load if empty or carrying a `.` / `..` segment — the value is joined onto a host-side path. |
| `install_jailbee_skills` | bool | `true` | `false` keeps this agent's shared skills directory untouched by jailbee's bundled skills. Does nothing when `skills_dir` is unset or no `shared` mount covers it. A disabled agent gets nothing either way. |
| `global_instructions` | `{dir, file}` \| null | preset | Where the agent reads the host's `~/.config/jailbee/AGENTS.md`. jailbee mounts a staged directory holding only `file` read-only at `dir` in every container. `dir` is absolute or `~`-relative without `.`/`..`, must not overlap a `shared` mount or be `/`, `/etc`, `/usr`, `/home` or the home directory; `file` is a bare file name. Only the `claude` preset sets it (`/etc/claude-code`, `CLAUDE.md`). Turn the whole feature off with `agent_instructions: false` in `global.yaml`. |

`jailbee config validate` additionally rejects: an agent name outside
`[a-z0-9-]+`; `enabled: true` with an empty `command`; `autostart: true`
without `enabled: true`; a `shared` subpath colliding with a built-in
shared subdir or with a different mount target another agent already
claimed; and a `private` entry on a `type: file` mount or one that is
absolute or escapes the mount with `..`.

A shared directory is mounted into **every** container of the repo, so it
must not carry an IPC socket, a pid file or a lock: a pathname AF_UNIX
socket is not confined by a network namespace, and a PID means nothing
across a PID namespace, so one container could drive a daemon running in
another. Name such subpaths in `private` and each is mounted over with a
per-container directory — that is why the `codex` preset ships with
`private: [app-server-control, app-server-daemon]`. `jailbee doctor`
reports a socket found in a shared agent mount that is not carved out.

A full custom (non-preset) entry:

```yaml
agents:
  my-agent:
    enabled: true
    autostart: true
    command: my-agent
    install: "npm i -g my-agent-cli"
    update: "npm i -g my-agent-cli@latest"
    shared:
      - { subpath: my-agent, path: "~/.config/my-agent" }
    egress_allow:
      - api.my-agent.example:443
```

Full field-by-field detail, the preset table, and the "which paths to
share" rule live in `docs/agents.md` of the JailBee repo — read that if
this summary doesn't cover what you need.

## `claude`

**`agents.claude` is the preferred spelling of this block.** A top-level
`claude:` block is still accepted as a **legacy alias**: it is translated
into `agents.claude` at config-load time, before validation. Defining
**both** `claude:` and `agents.claude` in the merged config (global + repo
combined) is a `ConfigError` naming both spellings — pick one, and prefer
`agents.claude`. Everything below applies identically under either
spelling, and `claude` also carries every generic field from the `agents`
table above (`install`, `update`, `install_check`, `install_network`,
`shared`, `egress_allow`, `env`, `skills_dir`), not repeated here.
`install_jailbee_skills` is repeated below, because this file is the
in-container agent's only schema reference and that key is what puts it
there.

Claude Code CLI integration. Defaults to disabled — opt-in via
`~/.config/jailbee/global.yaml`.

| Key | Type | Default | Description |
|---|---|---|---|
| `claude.enabled` | bool | `false` | Master switch. When `true`, JailBee mounts `<shared_dir>/claude` → `~/.claude` and `<shared_dir>/claude-install` → `~/.local/share/claude` as shared caches, auto-extends strict-mode `egress_allow` with `api.anthropic.com:443` + `platform.claude.com:443` (the `/login` token exchange) + `mcp-proxy.anthropic.com:443` (claude.ai connectors) + `code.claude.com:443` + `claude.ai:443` + `downloads.claude.ai:443` (the last two cover the `install.sh` bootstrap and the native CLI's self-update), creates an empty `<shared_dir>/claude` on `jailbee init`, and includes it in `jailbee doctor` checks. Claude Code's global config (`.claude.json`) lives **inside** the shared `~/.claude` mount: the golden image exports `CLAUDE_CONFIG_DIR=$HOME/.claude`, and Claude Code reads `(CLAUDE_CONFIG_DIR || $HOME)/.claude.json`. Host `~/.claude` is **not** read — Claude Code runs its onboarding flow inside the first container from a clean state, unless `claude.seed_onboarding` adopts a login the repo's credential group already holds. |
| `claude.plugins_enabled` | bool | `true` | When `true`, `effective_egress_allow` also opens the Claude plugin-marketplace hosts so the in-container CLI can install plugins. |
| `claude.autostart` | bool | `false` | When `true` (and `enabled`), `run_autostart` launches the `claude` CLI as an autostart step. |
| `claude.command` | string | `"claude"` | Command line executed in the `claude` autostart step. |
| `claude.auto_update` | bool | `true` | When `true`, `jailbee new` runs `claude update` inside the container so the CLI is current. |
| `claude.agent_view` | bool | `false` | When `false`, containers get `CLAUDE_CODE_DISABLE_AGENT_VIEW=1` (no `claude agents`, `--bg`, `/background` or background daemon): the daemon's lock is in the `~/.claude` all containers of the repo share, so two containers' daemons kill each other's jobs. Set `true` only if one container of the repo runs at a time. |
| `claude.install_jailbee_skills` | bool | `true` | When `true` (requires `enabled`), `jailbee new` and `jailbee apply` copy the bundled jailbee skills (`jailbee-container`, `jailbee-usage`, `jailbee-artifact`, `jailbee-repo-setup`, `jailbee-pr-review`, `jailbee-issue-management`, `jailbee-bug-report`, `jailbee-orchestration`, `jailbee-orchestration-child`) into this agent's own shared skills directory so the **in-container agent understands JailBee** and can help edit `.jailbee/config.yaml`. A generic `agents.<name>` field, not Claude-only: every enabled skill-capable agent (`claude`, `codex`, `gemini`, `opencode`) gets the same treatment, each into its own `skills_dir` (claude's target stays `<shared_dir>/claude/skills/`; see the `skills_dir` row in the `agents` table above). Set it `false` to opt one agent out. Host-side file copy only, no network. **This is the mechanism that makes these very skills available inside a container** — the in-container CLI exposes only a subset of host commands. |
| `claude.seed_onboarding` | bool | `true` | When `true` (requires `enabled`), `jailbee init` / `jailbee apply` mark a **fresh** `<shared_dir>/claude/.claude.json` as already onboarded and accept the trust dialog for the repo's in-container path — but only when the repo's credential group already holds a login. Claude Code's first-run wizard is gated on that flag alone and never inspects the mounted credential, so without this a new container asks for a `/login` the shared credential has already answered. With no shared login the wizard runs as before, and a config home Claude Code has already written is never touched. |
Example global config:

```yaml
claude:
  enabled: true
```

### `pr`

How `jailbee pr push` writes a pull request's title, body and head branch name. Valid
in `global.yaml` and the repo config; the repo layer wins field by field.

| Key | Type | Default | Description |
|---|---|---|---|
| `pr.agent` | string | `auto` | Which in-container agent writes the PR text. `auto` = the repo's own agent: among enabled agents the `autostart` ones first, then all enabled; Claude first, then by name; the first with a `headless` command. With `litellm.autostart` on, Claude runs as `claude-jb`. Name an agent (`claude`, `codex`, ...) to pin it, or `claude-jb` to run Claude through the LiteLLM wrapper. A pinned agent that is not enabled or has no `headless` command is reported and the placeholder used — never another agent. No usable agent under `auto` just means AI generation is off. |
| `pr.ai_description` | bool | `false` | Opt in to an offer to generate PR title/body with the agent (interactive confirmation defaults to No). `--ai` enables generation for one run even with this off; `--no-ai` skips it. Explicit `--title` or `--body`, or a staged outbox description, skip the agent run. |
| `pr.ai_branch` | bool | `false` | Opt in to an agent-proposed head branch name for a new PR, independently of `ai_description`. `--ai` enables it for one run; `--as` fixes the name. Explicit title/body or a staged description skip the agent run; a staged branch proposal can still be used. |
| `pr.autofetch` | bool | `true` | The dashboard's state service refetches each PR-bound container's PR head every `autofetch_interval` seconds (never prompting; failure keeps the old head). Also enables the background `gh pr list` and `gh repo view` lookups for the PR action label. With autofetch off, the action is always labeled **Push PR…**. Turn off for passphrase or FIDO/YubiKey-backed remotes and use `jailbee pr fetch`. |
| `pr.autofetch_interval` | int | `300` | Seconds between autofetches of one PR (minimum 30). |
| `pr.model` | string \| null | agent's own | Model passed as `--model`. Unset: `sonnet` for Claude/`claude-jb`, the agent's own default for any other. An alias or full model ID; an explicit `null` inherits the container's default model on every agent. Must be a single whitespace-free token or config load fails. |
| `pr.prompt` | string \| null | `null` | Project-specific PR-writing instructions, embedded in JailBee's prompt as a section that outranks its generic title/body guidance. A repo-level key — this is where a project's PR standard belongs. Max 20 000 characters. |
| `pr.timeout` | int | `600` | Seconds `jailbee pr push` gives the agent to produce the PR text before falling back to a placeholder. Generation is an agentic run over the log, the diff, the PR template, the branch's spec and the CI config — a dozen-plus turns, so cost scales with the repository, not just the diff (109 s in JailBee's own repo on a 21-file diff). Raise it for a large tree, or when `prompt` asks for slower work. Must be positive; to disable generation keep both AI flags false. |

The agent runs its `agents.<name>.headless` command: a one-shot command line run in
a `bash -lc` login shell in the repo directory, with the prompt in
`$JAILBEE_PR_PROMPT` and the model (empty when none applies) in `$JAILBEE_PR_MODEL`
— read both from the environment, never interpolate them. Presets set it for
`claude`, `codex`, `gemini` and `opencode` (only Claude's is exercised in
production); `aider` and `grok` have none.

Example global config, picking the agent for every repo:

```yaml
pr:
  agent: codex
```

Example repo-level PR standard in `.jailbee/config.yaml`:

```yaml
pr:
  prompt: |
    Body sections, in this order and with these exact headings:
      ## Why      — the user-visible problem, one paragraph
      ## What     — bullets, each naming the file or symbol it changed
      ## Testing  — the commands you actually ran, verbatim
```

`jailbee pr push` already reads `.github/pull_request_template.md`, the spec or
issue the branch implements, and `CONTRIBUTING.md` / `CLAUDE.md` /
`AGENTS.md` on its own. Reach for `pr.prompt` only for rules that live in
none of those files, and never restate the JSON response format in it —
JailBee owns that and states it after the project block.

The claude shared caches are not present in the `shared_caches:` default
list — they are auto-added by `Config.effective_shared_caches()` when
`claude.enabled` is `true`. Manual entries in `shared_caches:` with names
`claude` or `claude-install` suppress the auto-add (same precedent as
`effective_host_mounts`).

## install.d snippet resolution

The golden image is **stack-neutral by default**. Bundled snippets are split
into two libraries, both shipped in the wheel, plus two override tiers.
Resolution order (later tier overrides earlier by filename):

1. Bundled, always-on: `src/jailbee/provision/install.d/*.sh` — stack-neutral plumbing only (locale, prompt, GUI libs, GitHub CLI, extra apt packages). No language runtime or cloud helper lives here.
2. Bundled, opt-in: `src/jailbee/provision/install.d.available/*.sh` — language runtimes and cloud helpers, staged via `golden.stacks` (recommended) or named directly in `golden.enable_snippets` (by logical name, e.g. `nodejs`, or full filename, e.g. `30-nodejs`).
3. User: `~/.config/jailbee/install.d/*.sh` — overrides bundled by filename.
4. Repo: `<repo>/.jailbee/install.d/*.sh` — overrides user (and bundled) by filename.

After resolution, names listed in `golden.disable_snippets` are dropped
(suffix `.sh` optional); `disable_snippets` wins over `enable_snippets` for
the same name. Empty (zero-byte) snippet files are skipped at runtime —
useful for low-effort disable via shadow.

### Bundled snippets (`install.d/` — always on)

| Name | Installs | Env consumed |
|---|---|---|
| `05-extra-apt.sh` | `golden.extra_apt_packages` | `EXTRA_APT_PACKAGES` |
| `10-locale.sh` | `en_US.UTF-8` locale | — |
| `15-prompt.sh` | Bash prompt branch indicator (`$JAILBEE_BRANCH`) | `CONTAINER_USER` |
| `60-gui-libs.sh` | JetBrains/Chrome runtime libs + fonts | — |
| `75-github-cli.sh` | GitHub CLI (`gh`) from `cli.github.com` | — |

### Opt-in snippets (`install.d.available/`)

Low-level escape hatch — `golden.stacks` (above) is the recommended way
to enable these. Bundled but off by default; stage one directly by
adding its logical name (or full filename) to `golden.enable_snippets`:

```yaml
golden:
  enable_snippets: [nodejs, docker]
```

| Name | Logical name | Installs | Env consumed |
|---|---|---|---|
| `20-openjdk.sh` | `openjdk` | OpenJDK from the Ubuntu archive | `JAVA_PACKAGE` |
| `20-corretto.sh` | `corretto` | Amazon Corretto JDK | `JAVA_PACKAGE` |
| `30-nodejs.sh` | `nodejs` | Node.js + per-user `~/.npmrc` | `NODE_MAJOR`, `JAILBEE_USER_HOME`, `CONTAINER_USER` |
| `40-python.sh` | `python` | `python${PYTHON_VERSION}` + venv + pip | `PYTHON_VERSION` |
| `50-docker.sh` | `docker` | Docker Engine + AppArmor override; dev user → docker group | `CONTAINER_USER` |
| `80-ecr-helper.sh` | `ecr-helper` | `amazon-ecr-credential-helper` | — |
| `90-registry-mirror-ca.sh` | `registry-mirror-ca` | Imports `/opt/jailbee-mirror-ca.crt` into Java truststore (no-op if absent) | — |

Unknown names in `enable_snippets` are ignored with a warning at
`jailbee base build` time.

**Dependency note:** `90-registry-mirror-ca.sh` (`registry-mirror-ca`) needs
`keytool` from a JDK — either `20-openjdk.sh` (`openjdk`) or
`20-corretto.sh` (`corretto`) — enable one of them too, or
`registry-mirror-ca` will fail at build time. `golden.stacks` auto-stages
`registry-mirror-ca` whenever both `java` and `docker` are on.

## Layered config — merge rules

| Source type | Merge rule | How to reset |
|---|---|---|
| Scalar (str/int/bool/path/enum) | Repo replaces global | `null` in repo clears |
| List | Repo appends to global | `[]` in repo replaces with empty |
| Map / dict | Recursive deep-merge per key | `{}` in repo replaces with empty |

Example: global `host_mounts` entry + repo `host_mounts` entry → two mounts after merge. To *exclude* a global mount, repo must `host_mounts: []` and re-list everything it wants.

### Host-level vs per-repo `docker_registry_mirror`

The key is ambiguous between the two layers:
- In global file: `GlobalConfig` shape (`{enabled, port, image, data_dir}`). Not merged into Config.
- In repo file: `Config.docker_registry_mirror` shape (`{extra_registries}`).

There is no global default for `extra_registries`; set it per-repo.

`enabled` in the global file is three-valued: `auto` (default) wires the mirror
only into repos that ask for it —
- a golden image that would contain Docker: `golden.stacks.docker`, an
  `enable_snippets` / `install.d` `50-docker`, or a `golden.extra_apt_packages`
  entry starting with `docker`, minus `disable_snippets`;
- a non-empty `docker_registry_mirror.extra_registries` in the repo file;
- `golden.stacks.ecr` (it stages a Docker credential helper).

`true` forces it on for every repo on the host (use it when a repo installs
Docker under a name jailbee cannot detect), `false` disables it everywhere.
Both are host-level, so neither is something to reach for in a repo config: the
per-repo way to opt a single repo in is `extra_registries` (or declaring the
stack). Adding `golden.stacks.docker: true` to a repo is also what turns the
mirror on for it.

## Computed (non-YAML) Config attributes

Set at load time by `_build_config_from_dict`:

- `repo_root` — directory containing `.jailbee/`
- `upstream_remote` — the remote jailbee treats as the upstream. Resolved
  in order: the sole remote / `origin` / `remote.pushDefault` /
  `branch.<current>.remote` / the one remote with a `refs/remotes/<r>/HEAD`
  symref. Fallback `origin`. Not a YAML key — git already holds the answer,
  and each submodule resolves against its own directory
- `default_branch` — `git symbolic-ref refs/remotes/<upstream_remote>/HEAD`,
  fallback `main`
- `container_prefix` (when omitted) — `repo_root.name`
- `shared_dir` (when omitted) — `~/.local/share/jailbee/shared/<repo-name>`
- `golden.alias` (when omitted) — `<container_prefix>-base`

## Inspecting layers

- `jailbee config show --layer global` — raw user-level YAML
- `jailbee config show --layer repo` — raw repo YAML
- `jailbee config show` (or `--layer effective`) — merged result

## Initialising files

- `jailbee config init` — write `<cwd>/.jailbee/config.yaml`
- `jailbee config init --global` — write `~/.config/jailbee/global.yaml`
- `--force` overwrites an existing file

## Editing files

- `jailbee config edit` — edit the repo config interactively
- `jailbee config edit --global` — edit `~/.config/jailbee/global.yaml`

The built-in LiteLLM `codex` profile maps Fable to `astra` (GPT-6.3 Astra,
high), Opus to `sol-high` (GPT-6.2 Sol, high), Sonnet to `terra-medium`
(GPT-6.1 Terra, medium), and Haiku to `terra-low` (GPT-6.1 Terra, low).
Same-named route entries overlay these defaults field by field. When accounts
are explicitly bound, bind both new Terra routes to the profile's account.
Run `jailbee apply` to reconcile running proxies and repo container model maps;
run `jailbee litellm up` if the proxy is down or apply requests it.

Quota reporting uses the existing host-local `litellm` profiles and accounts;
no separate quota configuration is required. Each ChatGPT account check sends
one 1-token request. Native Claude readings are collected from statuslines.
