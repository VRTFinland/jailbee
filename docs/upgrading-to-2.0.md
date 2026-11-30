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

## Remote SSH

An `ssh … shell` request (`shell` or `shell --repo PREFIX`) is refused with a
message naming `console`. Change authorized-key command lines and scripts to
`ssh … console`. `ssh … shell NAME --repo PREFIX`, which runs `jb shell NAME` in
a container, is unchanged.

## config migrate

Three per-repo settings that 1.x still read from their old homes are now
errors, so a token, a credential group or an allowed host is never dropped
silently:

| No longer read | Moves to | `config migrate` id |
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
container has no state database). Nothing is applied from the old rows in 2.0.

Run `jailbee config migrate` to preview the move and `jailbee config migrate
--apply` to write it (existing files are kept as `.bak`; conflicts are reported
and left in place). Then run `jailbee apply` in the affected repos.

These three moves, and the `egress_override` table they read, are removed in
**2.1.0**. Upgrade through 2.0 and run the migration before moving on to 2.1.

## Unchanged

`jb list`, `jb egress` and `jb pr push --no-draft` keep working.
