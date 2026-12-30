# JailBee

Isolated per-branch development containers, the agents working in them, and
the host-side machinery that lets those agents reach GitHub only through a
human or a granted orchestrator.

## Outbox

**Outbox**:
The per-container queue of GitHub actions an agent has proposed and nobody has
published yet.
_Avoid_: queue, pending writes

**Proposal**:
One staged manifest in the outbox: a named, ordered set of issue or PR actions
that is published or dropped as a whole.
_Avoid_: manifest (for the queued item), request

**Draft**:
A proposal still being assembled from several commands; it enters the outbox
only when submitted.
_Avoid_: batch (for the stored object)

**Journal**:
The host's record of each action's publication outcome for one proposal:
prepared, applied or uncertain.
_Avoid_: progress file, receipt log

**Sent record**:
A durable host-side entry for one action that reached GitHub, kept after its
proposal is gone.
_Avoid_: applied log, history entry

## Broker roles

**Plain container**:
A container with a broker socket but no orchestration role; it may use the
outbox but not the inbox.
_Avoid_: ordinary container, normal container

**Orchestrator**:
A container holding a live grant of a permit with an orchestration concession;
it may create and direct child containers.

**Child**:
A container created by an orchestrator; it may not stage outbox proposals.
_Avoid_: worker, sub-container

## Permits

**Baseline**:
What the repository's configuration gives every container of the repo without
anyone giving anything: its egress allow list, always-on mounts, strict
network.
_Avoid_: default rights

**Concession**:
One widening of what a container may do beyond its baseline, of one type:
egress entries, loose network, an optional mount, a port forward to the host,
a secret, publish rights, orchestration. Forwarding a container port to the host
is not one: it widens what the host reaches, not what the container may do.
_Avoid_: right, privilege, permission

**Permit**:
A named, configured bundle of concessions that can be given to a container.
_Avoid_: profile, permission profile, orchestration profile

**Grant**:
One giving of one permit to one container, with its giver and validity. A
container may hold several grants at once; what it may do is its baseline plus
every concession of its live grants.
_Avoid_: grant (for the permit itself), child rights

**Grantable permit**:
A permit an orchestration concession lets its holder give, whole, to the
children it creates.
_Avoid_: grantable (for loose mounts or egress)

**Repo cap**:
The repository's ceiling on each concession type, whichever permit carries it,
for permits an orchestrator gives on; such a permit above the cap is refused,
never silently narrowed. The host user is not bound by it.

## Dashboards

**Archive**:
Notifications the user has put away by dismissing them; they do not count as
attention and informational ones are subject to expiry. Dismissed done,
cancelled and message notifications land here, and so do dismissed important
notifications: archived questions and waiting agents, and acknowledged
failures. These stay actionable (an archived question is still answerable) but
are not pushed again; a new question or wait arrives active. Until dismissed,
informational notifications are listed as recent, not as attention.

**Important notification**:
A question, waiting agent, failed action or refusal that needs the user's attention.

**Terminal dashboard**:
The full-screen dashboard that runs in a terminal, locally or over remote SSH.
_Avoid_: TUI dashboard, TUI (for the dashboard)

**Web dashboard**:
The browser frontend of the dashboard, served from the host, reachable from any
device that can log in.
_Avoid_: web UI, web app, web GUI

**Context menu**:
The shared-core action tree for a session, container, repository or global
context. Container actions are grouped into Agent, Git & PR, Network and
Lifecycle after a quick-access group. Container and repository surfaces choose whether to include Repository and
Global ancestor submenus; session contexts do not support ancestors. Both dashboards
draw its per-level hotkeys, section headings and disabled-action reasons.

**Theme**:
The colours and typography a dashboard frontend is drawn with. E-ink mode
selects the e-ink theme; otherwise the user chooses the theme.

**Display profile**:
How the web dashboard behaves for one kind of screen: normal or e-ink.
E-ink mode switches the e-ink profile and theme together.

**E-ink mode**:
The web dashboard setting that enables the e-ink theme and display profile
together, restoring the previous theme when turned off.

**Design token**:
A named value of the web dashboard's design system — a colour role, type
size, shape, spacing, hit target, layer or motion duration — defined once in the
token file under a Material 3 role name (`--md-*`).
_Avoid_: CSS variable (for a design value), theme variable

**UI primitive**:
One of the web dashboard's shared building blocks (a button, row, chip,
dialog, menu, field and the like) styled only with design tokens, from which
every view is composed.
_Avoid_: widget, component (for a shared building block)

**Gallery**:
The web dashboard's `/ui` page that shows every design token and UI primitive
under each theme and display profile; the visual reference the dashboard is
checked against.
_Avoid_: style guide, storybook

**Container card**:
A small container summary with separate targets for the container, sessions,
and available details or actions. Its name opens the container. Its surface and its one agent
pill share a destination: the only live agent session's transcript, a chooser of every session
when several are live (and always in the session reader), or the container when none is. Every user sees the same fields. Its fixed layout aligns access, Git and
usage in columns with a reserved indicator footer. The container page, its children, list
details, pinned menu headers and the session reader show the same card; embedded cards
retain the full container action menu, including applicable ancestors.
_Avoid_: compact card (an entry in a menu is a menu row, not a card)

**Last known state**:
What a dashboard shows after it lost the current state: the same values in the
same places, marked as not up to date. Nothing can be run from it.
_Avoid_: Offline mode, cached state

**Sync target**:
The reference a container's committed changes and commit counts are compared
against; chosen automatically from its orchestrator (for an orchestrated
child), PR head, or host branch. A fork follows its own PR head or host branch,
not its fork source.
_Avoid_: base — that is `base_branch`

**Prompt channel**:
The private connection over which a dashboard action's child command puts its
questions to the action host and receives answers. Background dashboard actions
are hosted by the state service, which shares pending questions with dashboards;
commands run directly in a terminal keep their terminal prompts.
_Avoid_: askpass, prompt hook

**Pending question**:
A prompt-channel question from a background action that waits in the
notification queue until the user answers it, defers it again or aborts the
command.
_Avoid_: deferred prompt, notification (for the question itself)

## Inbox

**Inbox follower**:
The non-acknowledging `jailbee inbox follow` stream. In interactive Claude Code
sessions, the managed JailBee plugin runs it as a monitor; agents still read
announced messages explicitly. Other agents and headless Claude sessions use
`jailbee inbox wait`.
_Avoid_: inbox waiter (for the follower)

## Context checkpoints

**Checkpoint request**:
The broker's question to one agent session whose context is high: whether it
offers a checkpoint. It has its own id, and only the newest one is open.
_Avoid_: checkpoint window, high-context alert (for the request)

**Checkpoint**:
An agent's reply that its progress is saved, with the text to resume from. It
is not a report that the work is done.
_Avoid_: snapshot (that is a container's), checkpoint note (for its text)

**Decline**:
A reply that closes a checkpoint request without a checkpoint; the next one waits
for a growth step.

**Defer**:
A reply that keeps a checkpoint request open without a deadline, for a
checkpoint that the agent sends when it is ready.
_Avoid_: postpone, snooze

**Checkpoint permission**:
What an accepted checkpoint allows: one checkpoint action, only at the end of the
turn that sent it. Newer work voids it.
_Avoid_: authorization, grant (for this)

**Checkpoint action**:
What the broker does with a checkpoint: `fresh` replaces the agent session,
`compact` shortens its context.

**Continuation**:
The input that the broker types after a confirmed compaction so that the agent
resumes from its checkpoint.
_Avoid_: resume prompt

**Checkpoint series**:
The checkpoint requests that share one budget of attempts. It ends with a decline,
an action, a drop in context or the last attempt.
_Avoid_: checkpoint cycle, episode

**Attempt**:
One checkpoint request of a series that ended without a reply in time or without
its action starting. A declined or deferred request is not one, and neither is an
unanswered request whose follow-up action is `none`.
_Avoid_: retry

**Growth step**:
How much a session's context must grow before the broker asks again: 50,000 tokens or
5% of the window, whichever is smaller.

## Agent sessions

**Agent session**:
One run of an agent in a container, identified by the agent's own session id.
_Avoid_: conversation, chat

**Transcript**:
The agent's own record of one agent session: the prompts, replies, tool calls
and their results.
_Avoid_: log, chat log, history

**Transcript source**:
The per-agent reader that finds and interprets one agent's transcripts.
_Avoid_: transcript adapter, parser

**Transcript reader**:
The web dashboard view that shows one transcript as a document.
_Avoid_: reading view, session page

**Session attribution**:
The recorded link between an agent session and the container it ran in.

## Remote access

**Remote transport**:
A way of reaching the host's JailBee from another machine: remote SSH or the
web dashboard.
_Avoid_: remote mode, channel

**Remote policy**:
What one remote transport may see and do: commands, repository visibility,
mounts, orchestration, network unlock, files and display.
_Avoid_: SSH policy, permissions
