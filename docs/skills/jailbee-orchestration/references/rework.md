# Child rework and restart

## Review rework

Start review rework in a fresh session. Give the child the accepted findings in
its brief or point to a file it can access. Fork from the merged state or use
`--ref` for an unmerged import. For a kept child on the desired branch and
revision, use a fresh `--agent-only` restart without `--resume` rather than
sending rework into the finished session. For independent PRs, use the ref or
[PR workflow](publishing.md#one-pr-per-child).

State the checks in the brief. Where the project allows, narrow corrections can
use checks chosen by impact; ask for the project's full requirements when the
impact is broad or uncertain. If the rework fixes a failed check, name its
original selection and conditions: that selection must pass in full under
comparable conditions, however narrow the correction.

## Updating a kept child

For an existing `keep` child, `jailbee inbox send update --child C --wait`
transports your branch and tells the child which ref to merge. To send a
different source without switching your branch, add `--ref refs/heads/topic`
(or a full 40-hex commit or imported `refs/jailbee/from/...` ref), or use
`--base release/1` for a host-resolved base as with spawn `--new --base`.
`--ref` and `--base` are mutually exclusive. Explicit sources land at
`refs/jailbee/update/<orchestrator>/<manifest-id>`, separate from branch and
child-import refs; omitted selectors preserve today's branch transport.
Plain update leaves the child to merge it. Prefer `--merge` when the child is
idle or between tasks: the broker checks conflicts first, then fast-forwards,
creates a merge commit, or leaves an already-contained source unchanged. A dirty
worktree, merge in progress, detached HEAD, mount-mode or stopped child, or any
conflict (including conservatively detected gitlink conflicts) refuses the
request. There is no idle gate; coordinate with the child. A message with
`merged_head` means the branch has moved and the child must re-read files, not
merge the imported ref again. Use plain update while the child is mid-task.

## Agent-only restart

For an idle RUNNING child, launch another session without repeating heavy startup:

```bash
jailbee inbox send restart --child fix-issue-12 --agent-only --agent claude --model haiku --on-done keep --text "Merge the imported ref, then implement the next task."
```

Accepted `done`, an ended monitored agent (reported/reportable as `blocked`),
or freshly proven live-agent idleness permits relaunch. For a live agent, the
broker checks the matching session and process tree under the mutation lock:
`idle` requires no background processes; `shell` permits only exact
`jailbee inbox wait ...` commands (including the Python module wrapper), each
without descendants. Python `-m` waiters require `-P` (safe-path mode) in shell
text and process leaves. Plain `bash`, `sh` or `dash -c` waiters remain supported.

### Shell wrappers and process checks

Claude Code's `bash`/`sh -c SCRIPT` wrapper is recognised semantically: prefixes
may use setup builtins (`shopt`, `set`, `unalias`, `unset`, `export`,
`declare`/`typeset`, `cd`, `true`/`false`, `:`, `umask`, `hash`, `alias`), optionally
via `builtin`/`command`, source a file directly under `.claude/shell-snapshots/`
in the user's home, or group those commands in braces. Claude Code's
`LD_LIBRARY_PATH` sanitizer group (`{ 'eval' '<sanitizer>' 2>/dev/null || :; }`)
is accepted only as its exact text. Nonbuiltin calls, other
sources, prefix `eval`/`exec`/`trap`, command rebinding (`hash -p`, alias
definitions), subshells, substitutions, pipes and backgrounding refuse.
Setup arguments containing `=` refuse for every builtin, including `:`/`cd`/`set`,
since shell keyword/POSIX modes can turn them into environment assignments.
`export`/`declare`/`typeset` accept only bare names and `-r`/`-x`/`-p` flags
(or combinations), never assignments or function/nameref flags. Even bare names
refuse for `PATH`, `LD_*`, `PYTHON*`, `BASH_ENV`, `ENV`, `IFS`, `CDPATH`,
`SHELLOPTS`, `BASHOPTS`, `PS4` and `PROMPT_COMMAND`, also for `unset`;
`readonly`/`local` refuse. A refusal names the busy process or an unrecognised shell wrapper (`busy: non-waiter
process \`COMM\` (pid N)`, `busy: unrecognised shell wrapper \`COMM\` (pid N)`); `process state unknown` means the process tree
changed while it was probed.
Exactly one top-level plain waiter or quoted waiter
`eval` is required, with only `/dev/null` redirections or stderr merged into
stdout, and at most one following cwd capture (`pwd [-P]` redirected to a path).
Queued work, compound-command waiters and unparseable wrappers refuse; setup
text may vary across Claude versions. Residual trust: Claude's shell-snapshot
contents are trusted, including functions/aliases shadowing `jailbee` or `eval`
that could hide work after the waiter; sourced function bodies are not inspected.
Executable paths/symlink targets named `jailbee`/`python*` and processes forging
their own command lines are also outside the probe's guarantees. Both paths
require readable activity proving no subagents remain. Immediately before the old window is
killed, the broker rechecks process identities, child sets, commands and
session/activity evidence; any change or unreadable evidence refuses relaunch.
`busy`, `waiting` (including permission prompts), any other background command
(including `inbox send --wait` or `service logs --wait`), unreadable evidence and
active startup workers are refused with a reason. Never interrupt work or retry
with force. The old agent window and its inbox waiter end; the fresh session
gets the child preamble and new prompt.

Container boot, setup and every `on_start` action are skipped; services remain
running. See [runner selection](spawning.md#choosing-the-childs-agent-runner). `--on-done` is allowed;
`--autostart-profile` is incompatible. No additional slot or reservation is
needed, even at capacity, and agent-only restart never queues. It returns
`started`, then ready-and-alive `done` or startup `failed`; later unfinished
agent exit yields `blocked`. Without `--agent-only`, stop the child first;
ordinary restart runs boot/autostart and can queue.

## Switching runners

For a runner switch, warn the child; ask it to pause subagents, record their
IDs and outstanding work, commit a WIP checkpoint and acknowledge. If background
state is unknown, have it `/exit` after checkpoint. Wait for acknowledgement
before restarting, then ask it to SendMessage the same IDs after relaunch.
Use `jailbee inbox send restart --child C --agent-only --resume UUID --agent
claude --model opus --text "Continue."` when switching to that runner. This
resumes the conversation, unlike fresh-session review rework.

## Resuming a conversation

To resume a conversation, find the child's latest session with
`jailbee inbox children` (or `children --json`), then restart with a new prompt:

```bash
jailbee inbox send restart --child fix-issue-12 --resume last --agent-only --text "Continue the task."
```

Use `--resume ID` for a specific session; only sessions recorded for that child
are accepted. Omit `--agent-only` for a stopped child, and optionally select a
runner using the same flags as above. The prompt becomes a new turn in the
resumed conversation. Unsupervised children do not record new sessions.

`claude` and `claude-jb` are the same Claude Code harness (`claude-jb` only routes
through LiteLLM), so sessions are shared across runners and profiles: `jailbee
inbox send restart --child C --agent-only --resume last --agent claude --model
opus --text "Continue."` continues a conversation started on `--agent claude-jb
--profile codex`, for example when a provider quota runs out. If the new runner's
context window is smaller than the session, Claude Code compacts the conversation
on resume; it still works but some detail is summarised away.

## Stopping before ordinary restart

Before replacing a running child's brief, use `send stop --child SHORT --wait
--until done --json` and check its exit code. Stop has one final status, so
`--until done` is equivalent to `--wait`; stdout is one JSON status object
and stderr carries the request ID. After stop reports `done`, send restart
immediately; no broker-round delay is needed. When changing restart options,
see [startup services](services.md#selecting-startup-services),
[runner selection](spawning.md#choosing-the-childs-agent-runner), or the
[checkpoint override](checkpoints.md#child-context-checkpoints).
