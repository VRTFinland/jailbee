# Inbox operations

## The inbox loop

The interactive Claude Code monitor wakes idle sessions and delivers notices
mid-turn without acknowledging them. For orchestrators it surfaces every child
message and failed/refused statuses, while routine success acks stay unread. Quiet-child
notifications default to 120 minutes; digests are off. The monitor announces
high-context crossings for children whose checkpoint action is `off`. The host repo's
`orchestration.follow` block configures `wake_on` (the `wait` token grammar),
`quiet_after` and `digest` (positive duration or `off`); reconnect the monitor
after the broker loads changes. `jailbee inbox wait` leaves those interval
events disabled unless requested. One monitor process announces each message id
once across reconnects; restarting the monitor announces the unread backlog again.
Each announcement ends with the item's age and, for a child's message, the
child's state, e.g. `(2d old; child destroyed)`: an old notice from a child the
broker destroyed is history that an earlier session already handled or
skipped, not a live request. No state means the broker cannot tell (a
released child still exists). Read it to clear it, check `git log` and `jailbee inbox children`,
and ask the user only if it is still actionable.
Successful broker destruction of a child (explicit
or `on_done: destroy`) marks that child's obsolete `idle` notices and its
broker-written `blocked` notices (agent exit, API error) read; an accepted
`done` and a restart confirmed alive also mark its earlier broker-written
`blocked` read. Questions, notes, done reports and a `blocked` the child sent
itself remain unread.
The monitor also announces a change of your own grant (`your orchestration grant
changed (...)`, e.g. `max_running_children: 2 -> 5`, `grant revoked`) once per
change, never on an unchanged republish. Adapt to the change, for example by
spawning more children when the cap rises. The broker forgets the last grant
it saw on restart, so a change during a disconnect may not be announced.

`wait` exits 0 on a wakeup, 1 on timeout and 2 on a usage error. Keepalives
detect a hung broker: two minutes of continuous unavailability ends the waiter
with exit 4, even with `--timeout none`.

`inbox ls` lists unread child messages and failed/refused statuses, with each
item's age last; `ls --all` adds the success acks. Replies to several manifests
arrive as a burst. Inspect useful success details (for example published issue
URLs) before clearing acks. `read --ok-statuses` prints the number of unread
queued/started/done acks it marked read; child messages and failures stay
untouched. The dashboard INBOX count excludes informational success acks.
Add `--digest 55m` to a background waiter for a periodic `inbox status` table.

Use `--wake-on`, not wrappers that read or discard messages: **wait never
consumes anything**, including nonmatches. It returns the oldest matching
unread message; without a filter any unread message matches. A bare word
matches a message kind or a status state (`done` is both, so a bare `done`
wakes on `delivered to` acks); `msg:<kind>` matches only messages and
`status:<state>` only status replies. A child's first message after
spawn/restart overrides the filter even if it is a note; read history prevents
later notes from overriding again. The broker's own `checkpoint` report also overrides it. Explicitly read messages by id, not filename,
or a matching unread message keeps waking you. `inbox ls --wake-on TOKENS`
uses the same bare/prefixed filter for listing only matching unread items
(`status:done` lists `delivered to` acks; a bare `done` lists only done
reports); it does not apply the waiter's first-child-message override or mark
anything read.

`--quiet-after 60m` also returns exit 0 with `quiet-child CHILD` (not a path)
when a running child that has not reported done shows no activity for an hour.
Activity is a message from the child (read or unread), an agent event or a
commit; CPU use is not activity, because a hung process keeps using some. A
child with none is timed from its start. A long silent build or test run also
wakes you: check `LONGEST` before concluding the child is stuck.
[Check that child](#checking-on-children); the watchdog repeats until activity,
stop or restart.
Stale child state makes `--quiet-after` exit 2, so check the host broker
instead of assuming all is well.

`--digest 60m` is an optional extra: when an hour has passed since the last
digest and a child is running, `wait` exits 0 printing `digest` on the first
line, then the `jailbee inbox status` table. That is one wakeup per period for
all running children. A real message due at the same time, or a `quiet-child`
wakeup, wins; the digest comes at the next wait. A `blocked` or `idle` report
from the broker counts as a message from the child.

`jailbee inbox children` (`--json` for the raw entries) shows each child's
state. `running` is the **container** state: a child that sent
`done` with `on_done: keep` stays `running: true` until it is stopped or
destroyed, and its services stay available. `done: true` means its `done` was
accepted (its agent has usually exited). Never report a child as stopped
because it is done.

Only one ordinary `wait` may run per container; another exits 2, naming the
existing waiter's container PID, wait start time and command (older clients may
have no identity). If that waiter is orphaned or its output is lost, start the
replacement with `jailbee inbox wait --replace` plus the desired wait options,
using the agent's background-command facility. The broker releases the old slot
and tells the old waiter to exit 1; no PID is signalled and no messages are marked
read. A lost parent alone does not end a waiter. Avoid shell `&` inside a
short-lived command: its wakeups can disappear with the shell's output.
Concurrent `send --wait` is supported: its first status is stored read while the sender's
connection is live. A disconnect during handling leaves that status unread.
After a wake, handle every unread message, including filtered notes.

## Checking on children

Before messaging a child to ask how it is doing, run `jailbee inbox status`
(`--child C` for one, `--json` for the raw fields). It costs the child nothing.
Columns: `NAME STATE AGENT ACTIVE CPU MEM HEAD DIRTY LONGEST LAST-MSG`; `?`
means unknown, and a stopped child shows little more than `HEAD`. A stale
snapshot only warns on stderr there and still prints (exit 0), unlike
`wait --quiet-after/--digest`, which exit 2.

- Fine: a recent `ACTIVE` (agent events or commits), recent commits, agent
  `alive:busy`.
- Look at it: agent alive but no `ACTIVE` change for about 30 minutes, even
  with some CPU (a hung process still burns CPU); one
  process in `LONGEST` (the longest-running tool process of the agent, by
  process name) running for hours; agent `dead` without done (also reported as
  `blocked`; `starting` means the agent is not launched yet, not dead); `waiting` (also reported as `idle`).
- Act now: agent `alive:error:<kind>` (also reported once as `blocked`, "agent
  stopped on an API error"). The agent is alive but its model provider keeps
  failing; it will not move on its own. On `error:quota` or a persistent
  `error:rate_limit`, switch the child's runner (`restart --agent-only` with
  another runner or profile, e.g. the Claude runner instead of an exhausted
  LiteLLM profile) or wait until the `resets_at` time the message names. On
  `error:auth`, ask the human/operator to log the agent in again. On
  `error:overloaded` or `error:other`, retry later with a short prompt
  (`restart --agent-only`) or tell the human. A stuck agent can still look
  busy to the idle check; when `--agent-only` refuses, stop the child and
  restart it with the new runner.
- Only then message the child. Ask what it is running and what its log shows; it
  answers with one note, possibly before the command finishes. "Unknown" is a
  valid answer, not proof of a hang. The answer is a `note`, which a filter that
  does not match note messages can hide. `note` and `msg:note` both match them:
  - Fallback waiter whose `--wake-on` list has neither: add `msg:note` until the
    answer arrives.
  - Interactive monitor whose `orchestration.follow.wake_on` list has neither: the
    note may not be announced or wake you. When you next take a turn, run
    `jailbee inbox ls` and `jailbee inbox read <id>`, with no waiter beside the
    monitor and no polling loop.

CPU is measured container-wide and is shown for information only: it never
counts as activity, so `--quiet-after` fires for a child whose agent is stuck on
a busy process. Judge such a child by `ACTIVE`, commits and `LONGEST`.

## Status messages

Every manifest you send gets a `status` reply whose `ref` is its id:

- `queued`: accepted, waiting for a running slot to free up. Applies to
  `spawn` and `restart` alike.
- `started`: the child is being created, or a queued restart has now begun.
- `done`: the action completed (the detail says what). A spawn's final
  `done` reads ``child `<short>` is ready; agent is alive``.
- `failed`: final. The action was accepted but did not complete. The detail
  says why, for example ``creation of child `<short>` failed: <error>``
  (followed by ` — the child was removed` when the child no longer exists),
  ``creation of child `<short>` stopped unexpectedly during <phase>`` or
  ``creation of child `<short>` ended without a container``. `see the worker log` stands in for a missing error.
  A worker that stopped unexpectedly also says what it left: ` — the child was
  removed`, ` — the child was kept, stopped`, or `` — the child was kept
  running; `stop` it before a `restart` ``; a running child refuses `restart`
  until you `stop` it. The broker log on the host names the worker's log.
- `refused`: final, including an original queued request cancelled by `cancel`.
  Read `detail`, fix the request, and send it again under a new id.

Use `send --wait` for `spawn`, `update` and `destroy`. It prints and marks
only the matching status read: exit 0 for done/queued/started, 1 for
refused/failed, 2 for usage errors, 3 for timeout (`--timeout`, default 30m;
`none` waits without a deadline and never exits 3).
A first-state refusal prints its reason to stderr and exits 1 even without
`--wait`; stdout contains only the request ID, and the refusal is stored read.
A timeout means the request may or may not have run: queued requests are dropped
if their connection closes. Inspect `jailbee inbox ls` and `jailbee inbox status`
before resending with a new ID. If repeated attempts get no reply, tell the human;
the host broker may be unavailable. The broker is not instant; expect seconds, not milliseconds.

Spawn and restart get `queued` or `started`, then final `done`
(``child `<short>` is ready; agent is alive``) or `failed`. `started` is not
proof the agent is working: the broker checks the real process twice, at
least two seconds apart, after setup. A never-started agent fails after a
120-second startup grace; immediate exits and failed setup also fail. A child
that reports done before readiness is confirmed still gets a final `done`
(``child `<short>` is ready; it already reported done``).
On `failed`, read the detail and tell the human; respawn under a new id only
when the cause is fixed. Wait for the spawn's final readiness `done` before
sending follow-up messages. While startup is unconfirmed, `send message`
is refused with ``child `<short>` is still being created; message was not queued``
and exits 1; the reason is on stderr, not a JSON status on stdout, even with
`--wait`. Use `send spawn --wait --until done` (or `send restart --wait --until done`)
before the first follow-up message: exit 0 confirms the startup gate has cleared.
The child accepts messages; if it already finished and stopped, they queue until
it runs again. If an early message was refused, retry it with a new id after readiness.
This also applies before the child appears in Incus; `started` only acknowledges
the creation worker, not message readiness. The completion wait passes through
`queued` and `started` to `done` or `failed`; a queued request may wait for a free
slot. One `--timeout` covers acceptance and readiness (default `30m`; `none` is
unlimited). Exit 1 means failed/refused, 3 means timeout; inspect the inbox before
retrying a timed-out request. Plain `--wait` still returns the first status.
Add `--json` for one JSON status object.

After readiness the broker reports any prompted-agent exit without accepted
`done` as `blocked`: exit 0, errors and signals alike. It includes the exit
status/signal and a bounded tmux output tail when available; disappearance
of the wrapper or container is reported with unknown status. Only accepted
`done` and successful broker `stop`/`destroy` suppress this; a refused `done`
does not. Read the detail, then use `restart --agent-only` on the still-running
idle child with a new prompt, or tell the human. Stop then ordinary restart
is still available when container startup needs repeating. Either launches a
fresh monitored run. A transient probe failure is retried.

A live prompted agent awaiting input also yields a broker-generated `idle`
message after 15 minutes (repo `orchestration.idle_after_seconds`, default
900; also the repeat interval). It names the child, elapsed idle time, last
accepted child message kind/first line and recent pane output when available.
Read the last message and answer the child or tell the human; `idle` is not
completion or permission to interrupt a live agent with `restart --agent-only`.
Activity or accepted child traffic resets the episode. Accepted `done`,
broker stop/destroy and agent-exit `blocked` end monitoring; a child-sent
`blocked` suppresses idle until its next accepted message. A refused `done`
does not silence it. Detection uses the prompted process's adapter session
signal (currently Claude), not unchanged pane output; unsupported agents or
unknown signals rely on the separate quiet-child watchdog.
