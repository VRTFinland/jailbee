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

## Unchanged

`jb list`, `jb egress` and `jb pr push --no-draft` keep working.
