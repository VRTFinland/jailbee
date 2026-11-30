# Upgrading to 2.0

JailBee 2.0 removes spellings that 1.x kept only for backward compatibility.
This page lists each removal and what to use instead. A removed command exits
with status 2 and prints the replacement; a removed flag fails with the usual
"No such option" error.

## Removed commands

Running one prints "`jb <old>` was removed in 2.0; use `jb <new>`" and exits 2.
Arguments after the command word carry over: `jb claude use alice` is answered
with `jb account use alice`.

| Removed | Use instead |
| --- | --- |
| `jb claude ls`, `use`, `park`, `rm` | `jb account ls`, `use`, `park`, `rm` |
| `jb claude group …` | `jb account group …` |
| `jb chrome-pool ls`, `prune` | `jb pool ls`, `prune` (`jb pool ls chrome-profile` for Chrome only) |
| `jb submodule checkout` | [`jb branch`](commands.md) (note the argument shape: the branch is the positional) |
| `jb net unregister` | `jb repo rm` |
| `jb net install` | `jb setup --yes --only timer` |

## Removed flags

| Removed | Notes |
| --- | --- |
| `jb new --claude-group` | Use `--credential-group`. |
| `jb dashboard`/`tui` `--interval`/`-i`, `--git-interval`, `--no-git` | They were already ignored. Set [`dashboard.refresh`](config.md#dashboardrefresh--how-often-the-dashboards-update) in the global config. |
| `jb remote ssh serve --shell`/`--no-shell` | Use `--console`/`--no-console`. |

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

## Unchanged

`jb list`, `jb egress` and `jb pr push --no-draft` keep working.
