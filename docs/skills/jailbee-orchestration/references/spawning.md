# Spawn options

## Fork warm paths

HEAD forks seed configured `fork.warm_paths` (Git-ignored build outputs) by btrfs reflink; repeatable `--warm PATH` replaces the list and `--no-warm` disables it (mutually exclusive, fork only). Other pools or a changed source skip with a note.

## Cancelling a queued spawn

To change the runner or prompt before a queued spawn or restart starts, cancel
it first, then resend under a new request id:

```bash
jailbee inbox send cancel --request spawn-20261025101500-a1b2 --wait
# Alternatively, select the queued entry by its child's short name:
jailbee inbox send cancel --child fix-issue-12 --wait
```

Supply exactly one of `--request` and `--child`. Cancellation uses the `spawn`
permission, frees the reserved name and releases any fork/PR commit pin. The
cancel request answers `done`; the original request gets a final `refused` with
`cancelled by orchestrator (cancel request <id>)`. Wait for cancellation before
resending. If it is no longer queued, cancellation is refused; an already-started
child needs `send stop` or `send destroy` instead. A queued spawn has no child
container yet, so `destroy` and `restart` point here rather than acting on it.

## Choosing the child's agent (`runner`)

A spawn may name an optional `runner`: `agent` (`claude` or `claude-jb`),
`profile` (LiteLLM profile, `claude-jb` only) and `model` (tier `fable`,
`opus`, `sonnet` or `haiku`).

- Run `jailbee inbox runners` first to see the user's default and the profiles
  and tiers you may name.
- Before choosing a model for a child runner or your own subagent, run
  `jailbee agent models` (or `--json`). Follow `model_policy` and the model's
  `label`, `use_for`, `avoid_for` and `notes`, alongside the session's explicit
  instructions. This effective repo guidance is live: host config edits appear
  on the next query without `apply` or restart. JailBee supplies no model
  opinions; an empty map gives a configuration hint.
- Omit `runner` to start the default when no user guidance calls for a change.
- Keep the default's agent and profile unless the user's guidance says
  otherwise; vary the `model` tier.
- A `restart` without `runner` keeps the child's previous runner;
  `--default-runner` puts it on the current default.
- If a runner is refused, tell the human; do not retry with another model.

Examples:

```bash
jailbee inbox runners          # or --json
jailbee inbox send spawn --branch fix/issue-12 --agent claude-jb --profile grok --model sonnet - <<'EOF'
...
EOF
jailbee inbox send restart --child fix-issue-12 --agent claude --model opus - <<'EOF'
...
EOF
jailbee inbox send restart --child fix-issue-12 --default-runner --text "Try again."
```

`--profile` and `--model` need `--agent`, and `--profile` needs `--agent
claude-jb`; `--default-runner` is for `restart`
only and excludes `--agent`. A model tier may have the exact lowercase suffix
`[1m]`, for example `--model 'opus[1m]'`; quote it to prevent shell globbing.
For `claude-jb`, the profile must serve the base tier.

A runner that cannot be honoured is `refused`, never replaced by the default.
The detail is one of:

- ``agent `claude` is not enabled in this repo``
- ``agent `claude` has no prompt_args, so it cannot take a prompt``
- ``agents.claude.command must start with `claude` or `claude-jb` to take a runner (it is `...`)``
- ``claude-jb needs LiteLLM enabled in this repo``
- ``LiteLLM profile `P` is not served (configured: ...; run `jailbee litellm up`)``
- ``LiteLLM profile `P` has no `M` tier``

Fix the request or tell the human; do not retry with another model.
