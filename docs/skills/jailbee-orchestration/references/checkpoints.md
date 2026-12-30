# Context checkpoints

## Child context checkpoints

Use `send spawn --checkpoint fresh|compact|none|off` to override the repository
checkpoint action for one child. `send restart --checkpoint ACTION` replaces
that override; omitting it preserves the existing one.

At high context, the broker negotiates with the child. The request names its
effective action after grant and capability limits. The request itself does not
wake you. A report that may need your attention arrives as one unread `checkpoint`
message from `broker`, also through `inbox wait`. Every ended attempt stays in your
inbox history as an already read note from `broker`. The child sends a `checkpoint` message
with text to resume from and ends its turn. If the broker carries out the action, that text
is already read history. An unread `checkpoint` message from a child means that the broker does nothing
with it (action `none`, or an unsolicited, late or refused reply): read it and decide whether to act.
It is not `done` and never triggers destroy-on-done. A child may instead decline (`--kind decline`) or defer (`--kind defer`) with a reason.
Both are normal outcomes: no action and no alert follow. A child that declined is asked
again only after its context has grown; one that deferred may send its checkpoint
at any later time and is reminded after growth, or once before its prompt cache is
expected to expire. The broker keeps the reason in your inbox history as an
already read note from the child. If the child does not answer within
`orchestration.checkpoint.response_timeout` (default `10m`), no action is forced, and a
reply received after expiry does not trigger one. `accepted`
means accepted for the requested follow-up, not already applied. If a checkpoint
cannot be used (no open request, or the named one expired, was replaced or was
used), the sender sees `refused` with `checkpoint not used: <reason>`, even
without `--wait`, and you get its text as an unread message. If the grant was lost or the
action changed, you get only the broker's report, which quotes the text.

`orchestration.checkpoint.action: fresh` (the default) restarts the child's
agent without resuming, using its checkpoint text. `compact` waits for the main agent's prompt, submits the agent's compact
command, and types the continuation with the checkpoint text as soon as that very compaction
is confirmed. Newer work in the child (a user or inbox message, a task notification) takes the
place of the continuation, and there is nothing to do; a local command such as `/context` does not. A compaction by the user or the harness ends the request silently.
`orchestration.checkpoint.completion_timeout` (default `30m`) counts from the
submission. At that deadline the compact gets one final check and is never submitted again.
Both actions degrade to `none` without the current `restart` grant; a busy
agent is never interrupted. The [background-work and blocker rules](#check-background-work)
apply to children too. Unsupported compact falls back to fresh, retrying while
busy only within the 60-second start limit.

A failure is reported once, in a message from `broker`. Read which step failed:

- `did not start`: nothing was compacted or closed, and the child was told to continue. After
  the last attempt the message lists the reason of each one. Usually there is nothing to do; if the
  same blocker returns, resolve it or restart the child yourself at a good moment.
- `compacted, but the continuation was not sent`: the child has its checkpoint text in its inbox
  if it still runs the same agent. Check that it goes on.
- `compaction failed`: the child kept its context and got its checkpoint text with the reason.
  Check that it goes on.
- `start uncertain`, `compaction not confirmed` or `the continuation is uncertain`: check whether
  the child is working, and send it a message to resume if it is not. The broker does not try again.
  After a failed restart the child may have no agent. If the report says that `no new one runs`,
  start one with `send restart --agent-only` and the checkpoint text that it quotes. The same report comes with the reason if
  the child was stopped, restarted or released after the compact command, or if the broker
  restarted during the action.
- `cancelled before it started`: the action or the session changed while the child waited.

The user gets a dashboard notification only for an action that had begun and may have left a
running agent waiting.

A checkpoint allows one action at the end of the turn that sent it, started
within 60 seconds of acceptance; newer work in the child cancels it. In both cases
the broker also tells the child to continue in its session. The permission ends at once,
but the note follows about 5 seconds after newer work, and up to
5 minutes later if the child may be compacting its context. A missed reply, a cancelled
permission and an action that could not start each use one of
`orchestration.checkpoint.max_attempts` (default 3, the first request included). While
some are left the child gets the reason and a new request in one message, and you hear
nothing. After the last one the child is told to continue and you get the report. A new series
starts after its context has grown by 50,000 tokens or 5% of the window, whichever is
smaller, or after a drop and a new crossing; a window that becomes nearly full does not start one sooner. Deferring neither uses nor returns attempts; after a decline the next
request has a full budget. An action that began, or may have begun, is not repeated,
except once if a broker crash left no trace of it; the next request waits for the
same growth, as it does after a lost grant or a changed action. `checkpoint-fallback` reports the effective
action once in a series.
A policy change cancels pending work; you hear of it only if a child was waiting for its action. Ambiguous
sessions are left untouched. With multiple live agent sessions in a container,
`inbox children` reports unknown context, no high-context or checkpoint alert is
emitted, and an accepted checkpoint that has not started is cancelled at the cost of one
attempt. Open and deferred requests, and a compact that was already submitted, stay; the
series goes on once the context is known again. If context is still high after compact, the
next request comes after a growth step from the
new context. A window that becomes nearly full escalates once with a new request, even
after a decline or defer, but not after the last attempt; it can be declined too.
An oversized continuation fails explicitly. `none` leaves the follow-up to you:
if the effective action is still `none` at the deadline, an unanswered request
uses no attempt, is not repeated, and no failure is reported. If an action is
possible again at the deadline, the normal attempt rules apply. `off` emits
`high-context` to your follower instead of alerting the child.

To intervene once the child is idle, omit `--resume` and include the checkpoint
text or progress pointer in a fresh-session prompt:

```bash
jailbee inbox send restart --child C --agent-only --text 'Continue on branch B from the progress recorded in PATH.'
```

## Your own context checkpoint

When your session reaches high context, read the inbox alert from `broker`. It says
whether an optimization threshold fired (a smaller context is faster and cheaper; the
window need not be full) or the window is nearly full.
At the next clean boundary, save the orchestration state and enough information
for the next turn to pick up outstanding work. Send a checkpoint without `--to`
and end your turn so the broker can verify that the agent is idle:

```bash
jailbee inbox send message --kind checkpoint --request ck-... --wait --text 'Read the saved orchestration state and resume there.'
```

Copy the request id from the broker's latest message. It authorizes only the action that request
offered; a missing, replaced or already used id is refused with the reason and
leaves an open request open. If the reason says that the broker restarted, send the same answer
again with the current id that it names. If it says that the broker is still starting, repeat it
unchanged.

Run the checkpoint as its own command with the request id written out, and end your turn
right after it. It allows one action, only at the end of that very turn and within 60
seconds of its acceptance. Anything newer cancels it: another tool call, a new or queued
user message, a new inbox message, a background task that reports back, or a new turn.
The broker then tells you to continue in this session. Its note can take from a few
seconds to 5 minutes longer, in case your context is being compacted; no action comes in
the meantime. If you or Claude Code compact the
context meanwhile, the request ends without a note.

After a `compact`, the broker types a continuation that quotes your checkpoint text. If newer
work reached you first, that work goes on instead and no continuation comes. A broker note
that quotes your checkpoint text means that the continuation was not typed, that the compaction
failed, or that it is not known whether your context was compacted: resume from the text if you no longer remember the
work, otherwise carry on.

### Check background work

Work that merely keeps running does not cancel the checkpoint, but it can block the action.
The inbox monitor or waiter is always fine. With `compact` on Claude Code 2.1.357 or a later
2.1 release, ordinary background Bash commands and background subagents may also keep
running: they survived when tested on 2.1.357, and their result reached the same session; later
2.1 releases are trusted to do the same, not tested. `fresh`, and `compact` on
any other version, need them stopped. A running workflow, a Monitor command of your own,
a background command of a subagent or an unrecognised process blocks both actions. Do not
checkpoint while a WebSocket Monitor, a remote agent, a teammate or a background MCP call runs:
the broker may not notice such work, and with `fresh` it does not. If you have such work, let it finish first, or defer until it is
done, or decline. The broker's note names the blocker; the broker does not switch actions.

The broker does not look at your input box: an unsent draft there can be submitted together
with the command, or lost at a `fresh` restart.

### Decline or defer

To keep your context instead, for example to finish a nearly complete task or
retain working context that is expensive to rebuild, decline with a short reason
and continue working:

```bash
jailbee inbox send message --kind decline --request ck-... --wait --text 'Only the last test run is missing.'
```

A decline closes the request without an action. The next one comes only after your
context has grown by 50,000 tokens or 5% of the window, whichever is smaller. A
decline without a reason or the current id is refused and leaves the request open.

If you are in a critical step, defer with a short reason, finish it, and then send
the checkpoint yourself with the same request id:

```bash
jailbee inbox send message --kind defer --request ck-... --wait --text 'Mid-migration; checkpointing after it.'
```

A defer stops the reply deadline and authorizes nothing. A reminder may follow after
the same growth, or once before your prompt cache is expected to expire. It has a new
request id and deadline, replaces the old request, and can be deferred again.

### Self policy and outcomes

`orchestration.checkpoint.self_action` is independent of the child action.
The default, `compact`, continues in the same session after compaction. `fresh`
restarts the idle agent in its own pane with the current runner and checkpoint
text, without resuming. An unsupported self-session restart degrades to `none`
with an explicit reason. Ambiguous sessions are left untouched. `none` alerts
without acting; `off` disables your own alert. The live `restart` grant, idle
checks, the 60-second start limit and `orchestration.checkpoint.response_timeout` and
`completion_timeout` still apply. Your follower does not announce your own
checkpoint: broker notes in your inbox tell you what to do, and a final failure or an uncertain
outcome goes to the user as one dashboard notification. If your own checkpoint action times
out waiting for idle or newer work cancels it, continue in this session. The attempt counts
against the same `max_attempts` budget as for a child: while some are left, the broker sends
a new request, with the reason and its own id and deadline. Answer that one with a new
checkpoint, a defer or a decline; the old id is spent. After the last one, continue; you are
asked again after the same growth as for a decline. Acceptance means
accepted for the requested follow-up, not already applied; an unusable
checkpoint is refused with `checkpoint not used: <reason>`.
