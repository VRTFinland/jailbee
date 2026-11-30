# Upgrading to 2.0

JailBee 2.0 removes spellings that 1.x kept only for backward compatibility.
This page lists each removal and what to use instead. A removed command exits
with status 2 and prints the replacement; a removed flag fails with the usual
"No such option" error.

## Removed commands

Running one prints "`jb <old>` was removed in 2.0; use `jb <new>`" and exits 2.
Words after the command carry over only where they still mean the same:
`jb claude use alice` is answered with `jb account use alice`, but `jb claude
login` (no such command now) with just `jb account`.

| Removed | Use instead |
| --- | --- |
| `jb claude ls`, `use`, `park`, `rm` | `jb account ls`, `use`, `park`, `rm` |
| `jb claude group …` | `jb account group …` |
| `jb chrome-pool ls`, `prune` | `jb pool ls`, `prune` (`jb pool ls chrome-profile` for Chrome only) |
| `jb submodule checkout` | [`jb branch`](commands.md) (the old positional was a container: `jb branch [BRANCH] --container NAME`; `-b` is dropped) |
| `jb net unregister` | `jb repo rm` |
| `jb net install` | `jb setup --yes --only timer` |
| `jb gui` | `jb dashboard` (terminal) or `jb serve` (web) |

## Removed flags

| Removed | Notes |
| --- | --- |
| `jb new --claude-group` | Use `--credential-group`. |
| `jb dashboard`/`tui` `--interval`/`-i`, `--git-interval`, `--no-git` | They were already ignored. Set [`dashboard.refresh`](config.md#dashboardrefresh--how-often-the-dashboards-update) in the global config. |
| `jb remote ssh serve --shell`/`--no-shell` | Use `--console`/`--no-console`. |
| `jb dashboard --gui`, `--foreground` | The Qt dashboard is gone; use `jb dashboard` or `jb serve`. |

## The Qt dashboard

The Qt dashboard and its install extra are gone: `uv tool install 'jailbee[gui]'`
no longer adds anything, and `pip` warns that the extra does not exist. The
terminal dashboard (`jb dashboard`) and the web dashboard (`jb serve`) cover what
it did.

- A global config with `default_command: gui` still loads. Bare `jb` opens the
  terminal dashboard and prints one notice; `jb doctor` warns. Set
  `default_command: dashboard` (or `console`, `help`) to clear both.
- The stored Qt window state (`gui_state`) and the Qt view preferences are removed
  from the state database on first use. Terminal and web view preferences are
  untouched.
- Container GUI apps (`jb exec --gui`, `jb ide`, `jb chrome`, `jb firefox`) are
  unrelated and unchanged.

## Removed config keys

Config spellings that 1.x still read with a deprecation notice now stop every
command that loads the config. JailBee scans the global config, the repo's
`.jailbee/config.yaml` and the host-local `repos/<prefix>.yaml` first, and
names every retired key it finds in one error, each with its file and its fix.

| Removed | Use instead |
| --- | --- |
| `.gie/config.yaml` (the pre-1.0 directory) | `.jailbee/config.yaml`: run `git mv .gie .jailbee` in the repo. |
| Top-level `chrome:` | [`browsers.chrome`](config.md#browsers). The old block meant `source: host`, which is still the Chrome default. |
| `claude_credentials:` | [`credentials:`](config.md#credentials), same content. |
| `ai_pr_description`, `ai_pr_branch`, `ai_pr_model`, `ai_pr_timeout`, `pr_prompt` under `agents.claude` or `claude:` | [`pr:`](config.md#pr) `ai_description`, `ai_branch`, `model`, `timeout`, `prompt`. |
| `remote.ssh.shell` | `remote.ssh.console`. |
| `remote.ssh.default_entrypoint: shell` | `remote.ssh.default_entrypoint: console`. |
| `remote.ssh.gui` | `remote.ssh.rdp` and `remote.ssh.waypipe`, both set to the old value. |
| `network:` / `mounts:` on an autostart step | The same keys on the enclosing stage: turn a flat `on_create`/`on_start` list into `- stage: <name>` entries with the steps under `steps:`. A flat list without them keeps working. |
| `dashboard:` in a repo or host-local config | Delete it. The dashboards keep their own columns (Settings in `jb dashboard`). |
| `dashboard.fields`, `dashboard.hide`, `dashboard.auto_hide` in the global config | Delete them. `dashboard.refresh`, `dashboard.notifications` and `dashboard.mouse` stay. |
| `golden.python` | Delete it. The container's Python comes from the base image (`golden.ubuntu_version`). |
| `orchestration.default_runner` (1.8) | [`agents.default_runner`](config.md#agentsdefault_runner), which applies to every container, or `default_runner` on an orchestration profile to keep it for children only. |

`jailbee config migrate` no longer rewrites any of these; edit the files by
hand. The `ls` column names `claude` and `claude_group` are gone too: use
`group`, in `ls:` blocks and in `jb ls --fields`.

## Remote SSH

An `ssh … shell` request (`shell` or `shell --repo PREFIX`) is refused with a
message naming `console`. Change authorized-key command lines and scripts to
`ssh … console`. `ssh … shell NAME --repo PREFIX`, which runs `jb shell NAME` in
a container, is unchanged.

## config migrate

Three per-repo settings that 1.x still read from their old homes are now
errors, so a token, a credential group or an allowed host is never dropped
silently. The two `global.yaml` keys are no longer read; the egress rows are
still applied until migrated, and 2.1.0 removes them:

| Old home | Moves to | `config migrate` id |
| --- | --- | --- |
| `github.api_tokens` in `global.yaml` | `github.token` in the repo's host-local file | `github-api-tokens` |
| `credentials.repos` in `global.yaml` | `credentials.group` in the repo's host-local file | `credentials-repos` |
| Repo-scope egress overrides in `state.sqlite` | `egress_allow` in the repo's host-local file | `egress-db-rows` |

The two `global.yaml` keys are listed with every other retired key when any
config loads. The egress rows are reported where the database is read: a command
that loads a repo's config exits 1 naming the repo's rows until they are moved,
and `jailbee doctor` lists them under "pending config migrations". They are
reported there, not by `load_config`, because loading a config reads no
database (the dashboards load every repo's config on each refresh, and a
container has no state database). Until they are moved the rows stay in the
allowlist, so the egress refresh timer, which loads no config through the CLI,
keeps their hosts.

Run `jailbee config migrate` to preview the move and `jailbee config migrate
--apply` to write it (existing files are kept as `.bak`; conflicts are reported
and left in place). Then run `jailbee apply` in the affected repos.

These three moves, and the `egress_override` table they read, are removed in
**2.1.0**. Upgrade through 2.0 and run the migration before moving on to 2.1.

## Unchanged

`jb list`, `jb egress` and `jb pr push --no-draft` keep working.
