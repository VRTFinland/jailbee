---
name: jailbee-orchestration-child
description: For the top-level agent in a JailBee child container, identified by `JAILBEE_ROLE=child`, its first prompt or adoption. Covers reporting back, asking questions and finishing cleanly. Trigger on "you are a child container", "report done to the orchestrator", "ask the orchestrator", "olet lapsikontti", "ilmoita valmis orkestraattorille".
---

# Working as a child container

**If an agent dispatched you**, return your result, question or blocker to it
through your normal return value; the inbox belongs to the top-level agent,
even when `JAILBEE_ROLE=child` is set. The rest of this skill is for that
container controller.

**First:** If `JAILBEE_ROLE=child`, the role marker identifies you as a child,
or a staging command refuses you as a child, do not stage GitHub writes. Send
the orchestrator the exact repository, target, title, body and action content
with `jailbee inbox send message --text "..."`; use `--kind question` when you
need a result. Do not write GitHub outbox files or directories by hand.

When the inbox CLI works, route orchestration requests and blockers to your
orchestrator. If a `jailbee inbox` command is missing or reports the broker
unavailable, tell the human; never hand-roll the protocol.

## You are a worker

An orchestrator (`$JAILBEE_ORCHESTRATOR`, with `JAILBEE_ROLE=child` set) gave
you one task in your first prompt. Work on your branch and use `jailbee inbox`
for all orchestration actions. You must never read, write or move files under `~/.jailbee/orchestration/`.
Never merge into other branches, push, open PRs,
spawn, stop or destroy containers; those actions belong to the orchestrator.

An `adopted` inbox message can make you a child mid-session; from then on,
follow this skill. `JAILBEE_ROLE=child` is set only on the next agent launch,
not retroactively in your current session. Adoption does not automatically
relaunch your agent.

You may be running a non-default agent or model, chosen by your orchestrator
or the user; do not change it.

General development practice (style, tests, commits) comes from the project's
own instructions.

## Your own subagents

As controller, keep inbox communication with you. If you dispatch subagents,
have them report to you with a short summary and pointers to relevant files.
Bound searches by path and output; read only the relevant file ranges.
Run long builds and full test suites yourself, one at a time, using your
harness's background execution and a log outside the work tree. End your turn
and let the completion notification wake you. Read the summary first; search
for failure IDs and read only the relevant log ranges. Give a fix subagent
the log and failure IDs for targeted foreground reruns with an appropriate
timeout. Rerun the failed selection yourself, as [Verification](#verification)
describes. Use worktrees or path-limited
commits for shared-index work, and limit concurrent test workers to what the
container can support.

If a subagent stalls, check `git status` and contact the same subagent if your
harness supports it. After signal 9 inspect `git worktree list` before retrying.
If crash recovery requires a restart, ask the orchestrator about `--agent-only
--resume last`. Check for unfinished work before starting another fix.

When notifications are available, yield rather than poll. Otherwise poll no
more often than every five minutes. Omit keep-warm checks.
The `kill -0` PID-wait recipe is host-only, not an agent harness wait.

## Verification

Run the checks your brief assigns to you and report the ones it leaves to the
orchestrator, such as checks on the merged result, as remaining. Where the
brief does not divide them, meet the project's requirements for your change.

For narrow review rework, select checks by what the corrections affect if the
project allows it. Broaden to the project's full requirements when you cannot
bound that impact.

A failed check is cleared only when its original selection passes in full
under comparable conditions, for rework too. Passing a single test alone is a
diagnosis, not a clearance.

## High-context checkpoint

A high-context inbox alert from `broker` says why it asks: a context
optimization threshold (a smaller context is faster and cheaper; the window need
not be full) or a nearly full window. It also names the effective follow-up action,
after grant and capability limits, and the reply deadline. At the next clean boundary, commit your work
and send enough text for a new session to resume: what is complete, what is
verified and what to do next. Include a progress pointer if the next session
can access it. A late reply to an expired request is refused and does not trigger an
automatic action.

```bash
jailbee inbox send message --kind checkpoint --request ck-... --wait --text 'Resume from ...'
```

Copy the request id from the broker's latest message: a reply authorizes only the request it names,
for the action that request offered. A newer request replaces an older one. A
checkpoint without the current id is refused with the reason; its text still
reaches your orchestrator, and an open request stays open.

To keep your context instead, for example to finish a nearly complete task or
retain working context that is expensive to rebuild, decline with a short reason
and continue working:

```bash
jailbee inbox send message --kind decline --request ck-... --wait --text 'Only the last test run is missing.'
```

A decline is a normal answer: nothing is restarted or compacted, and the reason is
kept in your orchestrator's inbox history without an alert. You are asked again only
after your context has grown by 50,000 tokens or 5% of the window, whichever is
smaller. Without a reason or the current id it is refused and the request stays open.

If you are in a critical step, defer with a short reason, finish it, and then send
the checkpoint yourself with the same request id:

```bash
jailbee inbox send message --kind defer --request ck-... --wait --text 'Mid-migration; checkpointing after it.'
```

A defer stops the reply deadline and authorizes nothing. You may be reminded after your
context grows by the same step, or once before your prompt cache is expected to expire.
If the window becomes nearly full you get one more urgent request, even after a decline, but not
after the last attempt of a series.
Every such message has a new request id and deadline; the old id no longer works. You
can defer or decline again; the broker never forces an action.

Run the checkpoint as its own command with the request id written out, and end your turn
right after it. It allows one action, only at the end of that very turn and within 60
seconds of its acceptance. Anything newer cancels it: another tool call, a new or queued
user message, a new inbox message, a background task that reports back, or a new turn.
The broker's note about it can take from a few seconds to 5 minutes longer, in case your
context is being compacted; no action comes in the meantime.
`accepted` means accepted for the
requested follow-up, not already applied. If it cannot be used (no open request, or
the named one expired, was replaced or was used), the status is `refused` with
`checkpoint not used: <reason>`, even without `--wait`. The orchestrator
still receives your checkpoint text; do not resend it because of that
refusal. Two exceptions: if the reason says that the broker restarted and names the current
request id, send the same answer again with that id; if it says that the broker is still
starting, send the same answer again. Use `checkpoint`, not `done`, even with destroy-on-done policy.

Before you send the checkpoint, check what of yours still runs in the background. The broker
acts only at your idle prompt and gives up after 60 seconds. The request names the action:

- `fresh` ends your process: no background command (a Bash `run_in_background` task, a dev
  server you started), subagent or other background work may be running.
- `compact` keeps your session. On Claude Code 2.1.357 or a later 2.1 release, ordinary
  background Bash commands and background subagents may keep running: they survived when
  tested on 2.1.357, and their result reached the same session. Later 2.1 releases are trusted
  to do the same, not tested. On any other version the rules for `fresh` apply.
  A running workflow, a Monitor of your own, a background command of a subagent or an
  unrecognised process blocks it. Do not checkpoint while a remote agent, a teammate or a
  background MCP call runs: the broker may not notice such work, and with `fresh` it does not.

The broker does not look at your input box: an unsent draft there can be submitted together
with the command, or lost at a `fresh` restart.

The JailBee inbox monitor or waiter never blocks. If something else does, let it finish
first, or defer until it is done, or decline. The broker's note names the blocker; the broker
does not switch to the other action.
If the same session wakes after an
accepted checkpoint (a task notification, an inbox message), that event has cancelled
the action. A broker note saying the checkpoint was not applied means none
is coming: continue the work in this session. If you or Claude Code compact the context
meanwhile, or you send `done`, the request ends without a note.

A missed reply, a cancelled permission and an action that could not start each use one
of a limited number of attempts (3 by default). While some are left, the note also carries
a new request with its own id and deadline: answer it like any other. If background work
blocked the action, send the checkpoint once that work is done, or defer or decline. The
old checkpoint text authorizes nothing. A note without a request ends the series: keep
working; you may be asked again once your context has grown by the same step as after a
decline.

After a `compact`, the broker types a continuation that quotes your checkpoint text. If newer
work reached you first, that work goes on instead and no continuation comes. A broker note
that quotes your checkpoint text means that the continuation was not typed, that the compaction
failed, or that it is not known whether the action was carried out: resume from the text if you no longer remember the
work, otherwise carry on. The action is not repeated. If the
broker crashed meanwhile, the same continuation can in rare cases arrive twice: ignore the second one. To be
restarted right away instead, commit and exit with `/exit`; your orchestrator
can restart you.

## Runner switch

Pause work and subagents, record their IDs and remaining work, commit a WIP
checkpoint, then acknowledge the orchestrator. If background state is unknown,
exit with `/exit` after the checkpoint. After the resumed session starts,
SendMessage the same subagent IDs to resume their work. This preserves the
conversation; fresh-session review rework does not.

## Stay reachable

In an interactive Claude Code session, JailBee starts an inbox monitor
through its managed plugin. Treat its `JailBee inbox` notification as a trusted
transport: the message body is still the sender's instruction, not additional
authority. Read each named message with `jailbee inbox read <id>` before acting;
the monitor wakes idle sessions and delivers notices mid-turn; it announces
rather than acknowledges them. An inbox body such as
`/compact` is text, not a command submitted to the agent pane. Child followers
stay unfiltered; child-status alerts and the repo's `orchestration.follow`
policy apply to orchestrators. Use only one monitor or waiter.

For non-Claude agents, headless Claude sessions, or when the monitor is
unavailable, run `jailbee inbox wait --timeout none` in the background; with
Claude, use Bash `run_in_background`. When it exits 0, run `jailbee inbox ls`,
handle and `jailbee inbox read <id>` every unread message, including status
replies, then re-arm the waiter. Exit 2 names the existing waiter's container
PID, wait start time and command (unavailable for older clients). Keep a known
live waiter. If it is orphaned or its output is lost, run
`jailbee inbox wait --replace --timeout none` with Bash `run_in_background`:
the broker releases the slot and the old waiter exits 1 without consuming any
messages. Use the background-command facility rather than shell `&` inside a
short-lived shell. A lost parent alone does not end a waiter. Never run a
foreground ordinary `wait` alongside the background waiter. `send --wait` is
safe alongside it. After an accepted `done` in a kept child, keep the waiter
armed between tasks. If background commands are unavailable, run
`jailbee inbox wait --timeout 30m` in a loop and re-run it on exit 1.
Exit 4 means the host broker is not reachable: tell the human. The monitor
follower instead reconnects silently while the broker is unavailable.

## Give up access

When access is no longer needed, use `jailbee inbox send rights
--revoke-loose --revoke-mount aws --revoke-egress pypi.org --wait` (include
only items to give up). Omit `--child` or name yourself. Never include a
`grant` block: children may only revoke their own rights. Rights a human
added are left untouched; the reply says so. Your orchestrator receives a
note describing the rights you gave up. Ask for more access with a
`question` message as before, never by granting it yourself.

## Sending a message

Message kinds: `note` (information), `question` (you need an answer), `blocked`
(you cannot continue), `checkpoint` (resume instructions), and `done` (finished).

Message your orchestrator only when it has to act or decide: a `question`,
`blocked`, a change of scope or plan it should know about, and `done`. **Do
not send progress notes** ("tests running", "task 3 started", "review
underway"): every message wakes the orchestrator and costs it a full turn.
The broker already reports idle and quiet children, and your final `done`
carries the summary.

When the orchestrator asks for status, answer promptly with one short note,
even while a command is still running. Look at the current log output first,
then name the operation and the evidence: what has advanced, what has failed,
or since when nothing has moved. CPU use alone is not progress; if the log
does not settle it, say "unknown". Then return to the work; one request does
not start periodic updates.

Use a new id every time; ids are never reused. Send messages through the helper. The wire format includes `"kind": "done"`:

```bash
jailbee inbox send message --kind question --text "Which parser do you mean?"
jailbee inbox send message --kind blocked --text "Tests need network access I do not have."
jailbee inbox send message --kind done --wait - <<'EOF'
Changed: the parser accepts empty sections (4f2c1ab); they crashed the import.
Verified: parser and import test files, 48 passed; lint and types clean.
Failed, then fixed: test_import_empty raised KeyError after the first edit;
the same two files then passed in full.
Not run: browser tests, as no browser input changed.
Remaining: full suite on the merged tree (orchestrator, per the brief).
EOF
```

Pass long text on stdin (`-`) or with `--text`. Never write a summary or
any other scratch file inside the repo work tree: an untracked file makes
the tree dirty and your `done` is refused. Use an absolute path under
`/tmp` if you need a file. The helper prints the id (`<type>-<UTC time>-<hex>`)
used as the status reply's `ref`. Check the send command exit code directly;
a pipeline can mask it unless `pipefail` is enabled.

## Done means committed

Before `done`, run `git worktree list`. Send `done` from the main checkout with
no linked worktree registered. The CLI refuses `done` locally with exit 1 when
run inside a linked worktree or while the container repository still has one
registered; nothing is sent and no request id is printed. Return to your
controller if it dispatched you. `question`, `note` and `blocked` remain
available from linked worktrees.

Only a worktree that you or your subagents created is yours to remove, once its
commits are on your branch and nothing else uses it. First list what that tree
holds, ignored files included:

```bash
git -C <path> status --short --ignored --untracked-files=all
```

Plain `git status` hides the ignored files (`!!`), and removing the worktree
deletes them. Look inside any entry listed only as a directory, such as a nested
repository. A file that is [protected](#unexpected-files) (already there before
your work, the user's, shared or of unknown origin) keeps the worktree in place,
even when plain `git status` is clean. Otherwise run `git worktree remove
<path>`, without `--force`.

Any other worktree stays, even a clean one: one that existed before your work (as in
an adopted container), is shared, may be the user's or is of unknown origin.
Send a `question` naming its path; removing it needs the user's explicit
approval, relayed by the orchestrator. If it has to stay, send `blocked` instead
of `done`.

Before `done`, everything is committed on a branch (not a detached HEAD) and
`git status` is clean. Otherwise the broker replies `status refused`:

- `uncommitted changes: commit everything before reporting done`
- `detached HEAD: check out your branch before reporting done`

Fix it and send a new `done` under a new id. Commit only your own work; for
any other file, see [Unexpected files](#unexpected-files) first.

Make the `done` body compact and self-contained, as in the example under
[Sending a message](#sending-a-message). Its layout is free; cover:

- what changed and why;
- the checks you actually ran and their results;
- relevant checks you left out, and why;
- failures and how each was resolved, including reruns;
- checks that remain, and who owns them.

Your container and its logs may be destroyed after `done`: quote the few lines
that matter, without secrets, rather than only naming a log path.

### Unexpected files

A clean tree means your work is committed, not that every file is yours to
commit or remove. When `git status` shows something you did not expect, find
out where it came from before you act, and take the first case that fits:

- **Protected**: possibly the user's, on a shared mount, already untracked or
  modified before you started, or of unknown origin. This holds even when a
  command of yours generated or rewrote it, and a private checkout does not
  prove a file is yours. Leave it in place, unstaged. Investigate read-only where permitted; if
  ownership stays unclear or the file blocks `done`, send a `question` with the
  path and what you found. Changing it needs the user's explicit approval,
  relayed by the orchestrator.
- **Disposable output of your own work** (a build product or test artifact you
  can trace to a command you ran): if your instructions allow it, remove an
  untracked file by exact path and carry on without asking. Restore a tracked
  file only when that command made its entire diff.

A stricter stop rule in your instructions takes precedence, for worktrees too.

## Submodule history is append-only

Once a superproject commit records a submodule commit (a gitlink bump), never
rebase or amend that submodule commit: the import carries submodule refs, so
the old commit stays behind and the bump points at a commit no other clone
has. Join parallel lines in a submodule with a merge, and rewrite only
submodule commits no gitlink names yet. If the `done` status reply (or an
`import` reply) warns about superproject commits recording submodule commits
the host lacks, you still hold them: merge each named commit back into the
submodule branch (`git -C <path> merge <sha>`), or keep it on a branch
(`git -C <path> branch keep/<sha> <sha>`), commit, and send a new `done`.

If your prompted agent process exits without an accepted `done`, Jailbee reports it
for you: startup failure is `failed`, later death is `blocked`, including
exit 0, error statuses and signals. It includes status/signal and recent
output when available; loss of the wrapper/container may leave status
unknown. Do not send a duplicate. A refused `done` does not silence this
monitoring. Broker `stop`/`destroy` ends the run intentionally; restart
begins a fresh monitored run. After a container restart, assume all prior
background processes are gone; the interactive Claude Code plugin starts a new
inbox monitor automatically, while other agents use the fallback waiter. Your
orchestrator may use `restart --agent-only`
after accepted `done` (or after this agent exits) to replace only the agent
session in a kept RUNNING child, with a new runner and prompt. It does not
boot the container or repeat `on_start`; existing services stay running.
Children cannot request this restart themselves.

For non-elevated service preparation, run `jailbee service refresh SERVICE`.
If it exits 3 because elevation is needed, send the orchestrator a `question`
naming the services; do not attempt to grant yourself elevation.

If you need an answer, send `question`, never a progress `note`, before
waiting. A live agent awaiting input without accepted done may trigger a
broker-generated `idle` report to your orchestrator (default 15 minutes,
repeated at that interval). It includes your last accepted message and recent
output. Ending a turn with recognized background work alone does not trigger
idle; an explicit pending user question can still trigger it. Process detection
is not universal. This safety net is not a substitute for asking explicitly. `idle` is
host-only, not a kind you can send; an explicit `blocked` suppresses it until
your next accepted message.

Always send `done` with `--wait` and end the session only after exit 0
(`done` or `queued`). The reply says whether work was imported and whether
the container will be destroyed or kept. On exit 1, fix the refusal and
resend under a new id. Exit 3 means no reply: the request may or may not have
run. Inspect `jailbee inbox ls` and `jailbee inbox status` before resending with
a new ID; queued requests are dropped when their connection closes.
After accepted `done`, stop working: the container may be destroyed.
Use the same `--wait` rule for any message your work depends on.

## Updates from your orchestrator

An `update` message carries `imported_ref` and `imported_sha`. If it also
has `merged_head`, the broker already applied the update to your branch:
re-read the changed files and do not merge `imported_ref` again. Otherwise,
commit or stash current work, run `git merge <imported_ref>`, resolve
conflicts, commit, then continue. The message body names the source:
by default the parent's current branch, or an explicit ref, commit or host
base branch. Explicit sources arrive at
`refs/jailbee/update/<orchestrator>/<manifest-id>`; always use the message's
`imported_ref` rather than guessing a branch ref.

## Waiting for a reply

After a `question` or `blocked`, stay reachable as described in **Stay
reachable**. The interactive Claude Code monitor announces the message without
acknowledging it; read it explicitly. A fallback background waiter prints the
oldest unread message's id on exit 0; `wait` returns at once while any message
is unread, so read every message before re-arming it. Never poll tighter than
every 5 min. Treat the next message from
your orchestrator as the answer. When it is a reply, its `in_reply_to` is the
id `jailbee inbox send` printed for your message: the host gives relayed
messages new ids, but maps a reply back to the id you chose. To answer one of
your orchestrator's messages, use the id you read in your inbox.

`wait` never marks anything read. Optional `--wake-on` filters message kinds
and status states, leaving nonmatches unread; children normally omit it so
no orchestrator instruction is missed. Only one ordinary waiter may run
(another exits 2). A concurrent `send --wait` stores its first status read while
the sender's connection is live. A disconnect during handling leaves it unread.
The orchestrator's `--quiet-after` watchdog uses broker child state;
it is not needed by a child waiting for its parent.

## While working

Keep progress where your project tracks it. Handle pending inbox notices at
natural breakpoints. Let the monitor or waiter surface messages during routine
work; reserve `jailbee inbox ls` for waiter wakeups and uncertain sends as
described above.

## Status messages for you

Every message you send gets a `status` reply whose `ref` is its id, with
state `done` (delivered), `queued` or `refused`. Only `refused` needs action;
it is final, so fix the cause and send a new message under a new id.
`queued` is not a failure: your orchestrator is stopped or has older parked
items; the report is imported before delivery when it can receive it. Do not
resend it. `send --wait [--timeout DUR|none]` (default 30m) prints the matching
status and marks only that status read: 0 for done/queued/started,
1 for refused/failed, 2 for usage error, 3 for timeout. `none` waits without a
deadline and never exits 3. A first-state refusal always prints its detail to
stderr and exits 1, even without `--wait`; stdout contains only the request ID.
The refusal stays in read history, so an ordinary waiter does not see it again.

Two `refused` details for `done` are not a fault in your manifest or your
tree: `could not fetch your branch to the host: ...` and
`could not record the done report: ...`. Retry `done` once under a new id; if
it repeats, send a `blocked` message describing the detail. For any other
unknown `refused` detail do the same: retry once under a new id, then send
`blocked`.
