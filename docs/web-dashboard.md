# Web dashboard

The web dashboard is a browser view of the same host state the terminal
dashboard shows: the front page of repositories and containers, per-repo and
per-container session lists, and a readable, live-following transcript of an
agent session. It runs on the host as the current user and comes with every
install. By default it has the same remote policy as remote SSH: reading plus
container, repository and bulk actions (`commands.mode: full`) and
orchestration bounded by the session (`orchestration: ssh`), with host access,
network widening, mounts and RDP off. Agent chat follows the command policy
unless explicitly configured separately. See [Run actions](#run-actions) to
narrow it.

Claude user messages show pasted PNG, JPEG, GIF and WebP images as lazy-loaded
thumbnails. Open a thumbnail to inspect the full image and close it to return to
the transcript. Image bytes are read from the transcript only after an authenticated
request. This transcript-image endpoint does not serve arbitrary container files or SVG;
the separate read-only [container file reader](#container-files) does.

Which container ran a session is recorded by the shared state service, which
runs only while some dashboard (terminal or web) is connected. A session
it never saw (one that started and ended with no dashboard open, or predates
the recorder) is attributed from its own transcript instead: the directory and
git branch it started in, and when. It belongs to a container whose branch
label (the branch the container was created on) is that branch, whose
repository directory holds that directory, and which already existed when the
session started; when several qualify (two containers on one branch) the
session stays unattributed rather than guessed. So a container recreated under the same name does not inherit
the older one's sessions. A recorded attribution always wins over this one. A
mount-mode container has no branch label and lists only recorded sessions, and
a session started after the branch was renamed inside its container names the
new branch and stays unattributed unless it was recorded.

The title prefers a custom name set with `/rename`, then the agent's AI title,
then the first typed prompt. A command-only session without an explicit title
uses the agent or profile label. Prompt lookup skips wrapper records, local
command output, caveats and injected context, and is bounded to 32 candidate
user records after encountering a command and the first 4 MiB of the transcript. Task
notifications, `!`-mode input/output and prompt hooks are agent metadata too.
A leading wrapper followed by typed text is split in the transcript: the wrapper
is shown as metadata, and only the typed text is shown as the prompt. Unknown
XML-like tags, such as `<example>`, remain part of the typed prompt. Claude's
"[Request interrupted by user]" notices are metadata and never become a title.
Compaction summaries stay hidden; a full-width **Context compacted** divider
shows automatic or manual compaction and the before/after token counts when
recorded. Human messages sent mid-turn appear where Claude absorbs them. Until
then they appear at the end as faded **queued** bubbles; absorption replaces
the bubble without a duplicate. Dequeued or cancelled items leave the pending
queue. Peer messages and task notifications never become human bubbles.

Conversation entries show a small, muted local `HH:MM` time on each user message
and at the start of each agent turn, aligned at the right edge of the conversation.
The model name remains on the left. Tool calls keep their time in a tooltip,
and a date divider marks each change of local calendar day. Visible times expose
the full local date and time in a tooltip. Entries without timestamps render
without a time. These times come from the transcript and do not change its format.

Session lists stay fast on large transcripts. A list row reads only the
opening of a transcript (title and start time) and its last 256 KiB (last
activity and recent model), so a model used only in the middle of a long
session is not named in the list; the transcript itself shows every entry's
model. What was read is kept in the state database (`session_info_cache`),
keyed by the file's path, size and modification time, so a restarted or
upgraded server rereads only transcripts that changed. A listing loads only
the stored rows of the project directories it lists. The server also reads
every visible repository's sessions in the background when it starts, after
dropping the stored rows of deleted transcripts; no request waits for it.
The fallback agent or profile label, such as **Claude session** or **Codex
session**, is shared by both dashboards. The web reader shows **Loading…**
while fetching the transcript and reserves a breadcrumb slot while resolving
the container.

Compact Markdown list indentation, including three spaces under ordered items, renders as nested items; fenced code stays verbatim. Conversation code and preformatted tool output have a **Copy code** button that copies raw text without highlighting markup; Mermaid diagrams are excluded. On fine pointers it appears on hover or focus, and on touch it remains visible. A check and **Copied** briefly confirm success.
Transcript HTTP(S) Markdown links and bare `http://` / `https://` URLs open in a new tab.
Sentence punctuation stays outside bare links, while balanced parentheses in a URL
are kept. Surrounding Markdown emphasis stays outside the link, including
`**see https://example.com**` and `*https://example.com*.`.
URLs in inline or fenced code remain text; path-like inline code can open
container files. Disallowed schemes such as `javascript:` and `data:` never
become clickable links.

`Edit`, `MultiEdit` and `Write` open inline as diffs, with a link to the
edited file when the session is attributed to a container. When folded, an edit
still shows its file path and added/removed counts. Other tool calls start folded.

Turn on **Compact transcript** in the reader's Quick settings to fold tool calls
and any visible thinking. You can still open individual entries. Turning Compact
off restores your diff preview and thinking defaults. Compact is remembered in
this browser independently of **Diff preview** and **Show thinking**.

The container session list defaults to **Live only**. The visible
switch changes to **All sessions** for this visit, revealing earlier sessions
(and the container's history search and pager). With no live sessions, **Show all
sessions** reveals the history in one tap. **Settings > Sessions** remembers the
default through **Show only live sessions**, on by default. A list never opens
a session on its own, however many are live.

**Close session…** in a live session's menu asks for confirmation, then runs
`jailbee agent close` through the action runner: the session's tmux window is
killed and the agent ends, while the transcript stays readable. It is a dedicated
request like New session, checked against `remote.web`; the menu offers it only
for a live session and while commands are enabled. The session breadcrumb popup offers: **Restart session**,
**Restart as…**, **Close session…**, **Jump to…**, **Jump to end**, **Recent sessions**.
**Restart as…** opens the command dialog to choose the runner, its LiteLLM
profile if applicable, model tier and whether to resume (preselected) or start
fresh. Both restart actions keep the same pane. A fresh restart opens the new
transcript; resuming stays in the same conversation. The container menu offers
both restart actions under **Agent**. The
breadcrumb also offers **New session** with the container’s default agent and
**New session with** entries for its other agents. These are ready on first open
and omitted when policy forbids starting a session. A successful start opens
the new session; a refusal is shown without leaving the current one.
Titles in these menus and Recent sessions wrap to at most two lines with an
ellipsis and retain their complete text in a tooltip.

The repository page (`#/repos/<repo>`) is the front page scoped to one
repository: the same table and card layouts, layout toggle, filter, keys and
menus (including the repository actions menu), the table's details pane, with the front page's own
settings, and no session list. The scope is not a filter: it raises no filter
notice, and a repository with no matching container stays visible. Sessions are listed on the container page. Session titles stay on one line
with an ellipsis and their complete name in a tooltip, on both session-list pages;
metadata stays below the title.

**Session history** is a page of its own, opened from the repository actions
menu (`#/repos/<repo>/sessions`; the breadcrumb leads back to the repository
page). It lists every session the repository's agent homes hold, newest first,
including those of containers that no longer exist (shown as `unattributed`);
a row opens the transcript. The **Live only** switch starts from the saved
preference and filters for this visit.

A container page shows its live sessions as soon as they are known (they come
from the state service's snapshot) and keeps them at the top, independently of
history paging or search. A live session whose agent has not written a
transcript yet opens as an empty session with a working message field; its
transcript appears there once the agent writes it.

**New session** above the list starts the container's effective agent in a new
tmux window (`jailbee agent open`); the menu beside it starts another runner
(`claude`, or `claude-jb` where LiteLLM serves profiles). **Resume** on a
session that is not live reopens it with the effective agent
(`agent open --resume`). The page then waits for the session to go live and
opens it. The control is a dedicated request,
not a generic action menu item: the server builds the command itself and checks
it against `remote.web` like any other action, and shows the control only where
that check passes and the container is running. Earlier sessions are recorded and attributed, newest
first, and fetched separately in pages of 20. **Previous** and **Next** buttons
work in both normal and e-ink display profiles; there is no infinite scroll.
If history shrinks while browsing, the list returns to and fetches the last valid page.
**Search earlier sessions** searches titles (the first prompt) and session IDs
on the server after a short typing pause, resets to the first page, and shows
**No matches** for an empty result. Clearing it restores the history. The history
endpoint `/api/containers/{name}/sessions/history` accepts `limit` (1–100,
default 20), `offset` (default 0) and `q` (case-insensitive substring); the response
includes the matching `total`, `limit` and `offset` alongside the sessions.
A repository lists only the sessions started in
its own containers' checkout (each container's repository directory, or below
it): repositories that share one agent config home by mistake do not list each
other's sessions. Claude names a session's project directory after its working
directory with every character but letters and digits turned into `-`, so
the directory name cannot tell `/home/dev/app-api` from a directory `api` below
`/home/dev/app`; the working directory recorded in the session itself decides,
and a repository `app` does not list `app-api`'s sessions.

Container cards look the same everywhere: on the front page, the container page
and its children, in list details, above a container's menu and in the session
reader. The header holds the container's phase, name (with an orchestrator icon,
or a child icon when the child's orchestrator is not listed), one agent pill, and
the menu. Below it, three columns show access (optional mounts, network mode, extra
egress), Git (commits against the sync target, then committed and uncommitted
changes) and usage (context, CPU, memory). The footer has places for the pull
request, a conflict, a failed job, children, unread inbox messages and
unpublished outbox proposals. Every fact keeps its place on every card: `?` is
unknown, `—` means it does not apply and `0` is a known zero.

**Access.** Each optional mount has a letter, in the order of the repository
configuration: grey when off, coloured by the time left when attached, with that
time (`∞` for no expiry) below it. When there are more than four, the first three
stay and `+N` counts the rest, with how many of those are attached. Activate the
cell for shortcuts to attach, extend or detach a mount; **All mount details** opens
the full Mounts panel, which also lists permanent mounts. Each names its access
mode (read-only, read-write or unknown). A lock alone is a strict network; a globe is a
loose one with its time left, on a narrow card only its largest unit; its
explanation has the exact time. Activate it to choose strict, a timed or an unlimited
loose network, or the egress settings. A shield counts extra egress entries and
opens their settings. Opening any of these changes nothing, choices you may not use
say why, and the card shows a change only after the state service has seen it.

**Git.** The arrows count commits ahead of and behind the sync target and open the
Git shortcuts. `Δ` counts committed lines against the same target and `WT` the
uncommitted changes to tracked files; each opens its own diff. A clean `Δ` says
nothing about `WT`.

**Agents.** `—` in the agent pill means that no session is live, and `?` that the
agents could not be read; the context meter follows it. When only some could be
read, the card shows their sessions and its explanation and session chooser say
that there may be more.

**Usage.** Each meter has its figure inside and fills to the share of its limit;
without a known limit there is no fill. The fill is neutral at normal levels, amber
for a warning and red when critical, and the figure is underlined as well (dotted,
then solid). The context meter shows the size and window the server chose, a mark for a
cooling (`⧗`) or cold (`❆`) prompt cache, and opens the session it was read
from. Inspect it for the percentage, the reason and the fresh tokens of all sessions.
In the container list, CPU and memory cells add a compact load bar and open their
recent history on hover or focus. Agent state and age, non-clean merge state,
linked pull requests, outbox counts, worktree additions and deletions, and active
children are highlighted in their respective columns. Other columns retain the
shared dashboard's text.

Cards count CPU in cores (`1.35/2`). The list shows a top-style percentage (380%
means 3.8 cores). Memory is bytes in use.
The list colours both values green below 50% of their container limit, yellow
from 50% through 90%, and red above 90%, with load words in the e-ink profile.
A card draws a meter instead, neutral until it turns amber and red at the same
limits; the part's explanation gives the load in words. Without a limit, the host capacity from the shared snapshot is used; unavailable readings
remain neutral. Cards show the current values even when history is empty.
Rest the pointer on a part of a card to see what it is: most parts explain
themselves after a moment, and CPU and memory preview that metric's history a
little later. Keyboard focus shows the same without the wait and Escape closes
it. On a touch screen, long-press a part to inspect it without opening it.
Click, tap or press Enter to go straight to a part's own page, such as the
container's resource history; everywhere else the card opens its agent session.
The phase icon opens the container's lifecycle actions, and right-clicking a card
opens its whole menu, wherever the card is: in the grid, on a container's page, in
the details or inside another menu. Where cards cannot be marked, a touch long
press on the card's body opens the menu too.

The Git column of the card starts with the terminal dashboard's SYNC reading: an icon naming the
[sync target](git-bridge.md#sync-target) (host branch, orchestrator, PR head) and
arrows for commits ahead of and behind it in distinct colours; a `?` after the icon marks the host branch standing in for a
stopped or unseen orchestrator or an unfetched PR head, and the tooltip names
what is compared. A `?` count means unavailable, not zero. PR and network indicators have their own colours; all
indicators are black in the e-ink theme or profile. The e-ink profile gives them
a neutral white backing so they remain legible with a dark theme too.
The footer shows the pull request number with an icon for its state (open, draft,
merged, closed or unknown) and links to GitHub when its repository is known. PR state refreshes require `pr.autofetch: true` and follow
`pr.autofetch_interval`; with autofetch off, the state is unknown until cached
metadata is available. A predicted merge conflict (merging with the sync target
would conflict) is an orange triangle and unresolved conflicts (files left
conflicted in the container now) a red circle; when both hold, the unresolved one
shows. A grey question mark means that conflicts are not known: the container's Git
state has not been read, or it does not have the target's commit yet. A failed job has its own mark, which explains the error and opens the job's
output. An orchestrator's children read as active of all, then waiting (`◆`) and
failed (`✖`), and open its Children section. The inbox count opens what needs
attention on the container page; the outbox count opens the outbox. Counts above 99
read `99+`, with the exact figure on inspection. When at least half of the footer
is free in one stretch, it shows the title of the container's most recently active
session, muted once that session has ended; it opens that session's transcript.
A session that never got a title of its own leaves the space empty. While a job or
command runs, a spinner takes the phase icon's place and opens its live
output. Card bodies stay neutral;
state and metric indicators carry the colour. Cards no longer repeat the terminal dashboard's column
headers and cells. A card keeps the same size whatever data it has, so cards do
not jump as data arrives. Every user sees the same card:
its fields and sync target are not configurable. CPU and memory open resource history. Actionable parts highlight on hover or keyboard focus. Hovering over a card does not open a detail panel. A part without an action explains itself but does not highlight, and clicking it does what the card's surface does. Container phase chips are icon-only, with their state in the
accessible name and hover or touch-long-press tooltip. E-ink distinguishes states
by shape rather than colour. Running containers precede stopped
ones inside each repository and orchestrator family in both dashboards; a family
is placed by its orchestrator's state.

Repository headings count waiting, working and error containers;
wide layouts use two card columns. These summaries count containers, not sessions.
The summaries use waiting-first precedence: waiting for the user,
error, working, shell, then idle.

Click a card's name to open the container view. Click its surface or its agent
pill to open the agent's session, which are one and the same action:

- One live session opens its transcript.
- Several open a chooser that lists every session with its state, how long the
  state has lasted, its title, its agent and its model, most urgent first. **Session
  history** at its end leads to the repository's ended sessions.
- None leaves a dim, empty pill, and the surface opens the container view.

For one session the pill shows how long its state has lasted, over a short name
of the model that last answered: `Opus`, or the LiteLLM route, with JailBee's own
route names shortened (`sol-high` as `sol-h`). `?` means the model or its route
is not known. Rest the pointer on the pill for the session's title, its last
activity, the state of its prompt cache and the full model id. When the model id
names only a tier, the route is marked as the profile's *current mapping*: it is
read from today's configuration and does not prove which model answered.

A session that has not reported its id, or is live in several containers, is
never guessed at: the chooser opens instead and says why the session cannot be
opened. A session that ends while the chooser is open stays in it, marked as
ended, so no row moves under the pointer. With several sessions the pill shows
the marks of the three most urgent and the number of the rest. Transcripts and
the name are ordinary links, so a modified or middle click opens them in a new
tab. While cards are being selected, a click only selects.

Nothing opens on hover. The card layout has no details pane:
the docked pane belongs to the table.

On the keyboard the whole card grid is one tab stop, the card or repository
heading that last had focus:

| Key | On a card or heading |
|---|---|
| `j` / `k` | Next or previous in reading order |
| Arrows | The nearest card in that direction as drawn; Up and Down keep the column across short rows |
| Enter | Open its menu, or the bulk menu while containers are marked |
| Shift+Enter | What a click on the card does: its session, the chooser or the container |
| A menu letter | Enter plus that letter |
| Space | Mark the card (a merge target in merge-target mode) |
| Tab / Shift+Tab | Into and through that card's own controls, then out of the grid |
| Escape | From a control back to its card; then cancel the selection; then clear focus |

While the pointer rests on a card, a card's menu is open or keyboard focus is in
the grid, cards keep their places; focus that a mouse click left behind does not
count. Readings stay live, containers still appear and leave, and filters apply
at once; the latest order is applied shortly after you leave.
A press on a card that leaves before the click does nothing.

Actionable card parts open their own shortcuts, editor or view. These parts
are keyboard- and touch-operable, with hover/focus feedback and an action tooltip;
the card body highlight dims while a part is active. An action that is refused now
says why; one that does not apply has no affordance. The address is `#/containers/<container>`; reload and shared links
open the same view, and browser Back returns to the list.
The
three-dot menu, right-click and long-press work as before.
The host bar's load and memory segments open ranked popovers on click, tap, Enter or Space, showing their summaries and up to five running containers by CPU or memory respectively; unknown readings are omitted. Select a row to open its container. Hover or focus shows a text tip only; moving the pointer away does not close an open popover. Activate the segment again, click outside, press Escape or move focus out to close it. The host bar is one tab stop: Left/Right and Home/End move between segments, and Tab moves into popover links; Escape from a link returns focus to the segment. Swap is not clickable and shows only a used/size tooltip, as pool and root also show text tips rather than rankings.

Both popovers fetch 12 hours of host history when opened. Load shows the 1-minute average with a dashed CPU-count reference. Memory shows used memory (total minus available) in GiB with a dashed total-capacity line. Hover the chart, or focus it and use Left/Right (Home/End for the ends), to read a sample in local time. Memory readouts show the percentage of capacity at the time, when known. The container lists always show current usage, even when history is unavailable.

The state service samples both metrics every 30 seconds while it runs, even with no dashboard open. It retains 24 hours in the host state database across restarts. It does not backfill: missing intervals appear as gaps, and the chart says "Collecting history…" until samples arrive.
The container view opens with **Details** collapsed; its summary puts the
exception count first, followed by uptime and fresh tokens. The count covers
attached mounts and extra egress, not loose network. Warnings, unread inbox and
loose network remain outside Details whenever present; the baseline strict
network is not an attention item, and network is not repeated in Exceptions.
This attention region intentionally ignores the panel field choices so those choices
cannot hide an active problem.
**Children (N)** opens by default when children exist. **Browse files** sits beside
**New session** in the sessions toolbar. Section links open Details before jumping.
The container view shows each agent session's state, activity age and latest task,
side-by-side CPU and memory history plots (stacked only at narrow widths), values
and limits, git and PR state, inbox, uptime, base image and mode, plus exceptions
and prompt-cache/context/token usage. History covers roughly ten minutes and lives
only in the state service's memory: restarting that service clears it. Cards
receive a bounded, downsampled history with the list; full history is fetched only
while the container view is open, without per-card details subscriptions. The
browser shares a cache and in-flight request per container. Relevant container
snapshot changes refresh it; card-age-only ticks do not trigger reads.

**Settings > Container details panel** has a switch for each field of the inline
details in the container view, in a fixed order. The choices are server-wide: every signed-in web user
and device shares the same selection, independently of terminal dashboard columns. **Reset to defaults** restores the
default fields. They do not affect container cards; card choices saved by earlier
versions are ignored. Newly introduced
fields take their defaults even when a selection was saved previously; once a
field has been seen, its saved on/off choice is preserved.

Claude sessions also expose agent usage (for other agents they are absent, and details
rows read `Context usage unknown`):

- **Context window** is on cards and, by default, in details. The card shows the
  fullest live session, for example `ctx 71% Warn` (the size when the window is unknown); each details session row
  shows its context and window with a thin meter. The absolute size is always
  shown, even for a 1M window. Four readings share their words, colours and
  limits with the terminal dashboard and the checkpoint broker:

  | Reading | Colour | Default limit | Meaning |
  |---|---|---|---|
  | normal | neutral | below every limit | Nothing to do. |
  | **Warn** | yellow | 150k tokens or 70% | A limit is approaching. |
  | **Optimize** | orange | 300k tokens | A smaller context would be faster and cheaper; the window may be mostly empty (300k is 30% of 1M). |
  | **Pressure** | red | 90% | The window is nearly full. It outranks Optimize. |

  The word is always visible, so the readings differ without colour and on
  e-ink; details show the reason, and elsewhere the tooltip and accessible name do.
  Sizes and percentages are rounded down. Usage that has not been measured is shown as unknown, never as zero.
  Adjust the limits with [`context_levels`](config.md#context_levels---context-severity-per-model).
  The window is the one Claude Code itself reports to its statusline, recorded
  by JailBee's managed statusline wrapper (so an alias such as `--model opus`
  that resolves to 1M shows 1M). Until
  the statusline has run, or for a headless session, the window is inferred: a
  `[1m]` model suffix on the process command line selects 1M; otherwise the
  window is 200k, with a context above 200k implying 1M. If the process cannot
  be read, only the size is shown unless that inference applies. Compaction lowers the current context; subagents'
  contexts are not added to the parent conversation.
- **Agent timeline** is a details field, not shown on cards. A state band covers the same
  ten-minute window as resource history, with the existing waiting/error/working/
  shell/idle states and gaps when no session exists. The aggregate uses the same state precedence
  as the container's agent state, so working wins over idle.
- **Tokens** are in the explanation of a card's context meter and, by default, in details. Details show fresh-token and cache-read
  totals, plus a fresh-token rate plot in tokens per second. Fresh tokens are input, cache creation
  and output; cache reads stay separate so they do not flatten the plot. Totals
  include subagents and count each assistant message once. They sum live sessions,
  so a session ending can lower the total. The rate counts changes only in
  sessions present in both samples: joining sessions do not add their previous
  history to the plot. Negative changes and missing readings in continuing
  sessions remain gaps. The card shows a compact total such as `1.2M tok`.

Usage history is volatile like CPU/memory history. Transcript totals are read
incrementally rather than rescanning long sessions on every update. For JSONL
records above 256 KiB, bounded head and tail buffers recover record metadata
without retaining the large content. User and tool-result records do not affect
totals; an assistant record whose usage cannot be recovered makes totals unknown
until the file is truncated or replaced. Context retains the latest real main
assistant usage even after large tool results or synthetic API errors.

The right-edge **⋮** (Quick settings) menu's **Show:** row (under **Containers**,
naming the current choice) filters front-page and repository container lists
by **All**, **Running** (Incus state Running), or **Active** (a non-grey
agent marker in the terminal dashboard: busy, waiting, shell, API errors, or
idle with a real event less than 30 minutes old). A live container creation also
matches both Running and Active; its card and container view show the current
creation phase. Failed or dead creations no longer count as active. Recent-idle membership is
independent of session count or cell width; a bold `idle 5m` label explains its
freshness in both normal and e-ink profiles. The server refreshes ages and filter
membership as time passes, even without a new state snapshot. Tooltips and accessible labels
name each button; the selected button stays pressed. The choice is remembered
in this browser and follows live snapshot updates (the e-ink display profile
keeps its normal slow/on-demand refresh). With a filter active, the front page
omits repositories with no visible containers and shows one footer counting hidden
repositories, quiet containers and stopped containers. **Show all** switches the
filter to **All**, restoring every repository and container. On a repository page
the footer counts only that repository's quiet and stopped containers. Card
ordering stays stable, including when quiet containers return.
On the front page and repository pages, the title bar's filter icon opens a
one-tap filter menu (**All**, **Running** or **Active**); its tooltip names the
current choice and a dot marks an active filter. The front page has no separate
device bar or filter notice, and the quick-settings icon has no filter dot.
Container filters are not repeated in Quick settings. Device name and **Log out**
live in Settings; logging out closes the live connection and returns to the login page.
Nonmatching listed orchestrators remain normal cards above matching children;
connector lines and nesting explain their context without dimming. The protocol
retains the context marker, and e-ink uses structural cues rather than opacity.
This does not change the terminal dashboard's list.

On the front page, **Show cards** / **Show list** next to the container filter
switches layouts. The browser remembers an explicit choice on this device. Until
you choose, the front page uses a list at 900 px and wider, and cards on narrower
screens or with the e-ink display profile. The list shows the dashboard columns in
a compact table, with a creation phase for containers still being created. Use the
chevron on a repository heading to fold or unfold its rows. The column headers
and container names stay visible while scrolling, and repository headings stay
at the left. Every enabled column stays in the table; scroll sideways to see
columns that do not fit. Right-click a row to open its menu at the pointer; the
always-visible three-dot button opens the same menu next to the button. Both start with the
container's card. Ctrl/Shift and touch long-press still select rows, except on a link: a modified click (Ctrl, Ctrl+Alt, Meta, Shift) on a name, PR or section link is left to the browser, for example to open a new tab.

A plain row click, outside its links, buttons and cell editors, moves the cursor
and keyboard focus to that row and opens the details: it expands the docked pane,
or opens the drawer when the pane cannot dock (see below). Clicking the name
opens the docked pane too; when it cannot dock the name link opens the container
page. The floating **Expand details** button opens the panel as a drawer when it
cannot dock. Double-click a row or choose **Open container** in details to open
the full page.

The details pane docks on the right of the table or under it. Choose the side
with **Details pane** next to **Show cards**, or in Settings under Display:

- **Right** (the default) docks it beside the table when the list has at least
  600 px after interface scaling and both surfaces fit side by side. A narrower
  window shrinks the pane to its minimum width first, then uses the drawer.
- **Bottom** docks it under the table when the workspace is tall enough for
  the table's header and five rows plus the pane's minimum height (560 px at
  the default text size). Otherwise the drawer is used.
- **Auto** docks on the right when the table fits beside the pane at its full
  minimum width, otherwise at the bottom when that fits, otherwise in the
  drawer. It follows the window as you resize it.

Below 600 px the drawer is always used. Collapse the pane with its button; the
pane stays collapsed or open when it changes side. Drag the right pane's left
edge, or the bottom pane's top edge, to resize it. With the handle focused, use
Left and Right (right pane) or Up and Down (bottom pane), and Home or End for
the minimum and maximum. The bottom pane starts at 40% of the workspace height
and never leaves the table fewer than five rows. The side, visibility, width
and height are remembered on this device.

The list scrolls within the viewport rather than scrolling the whole page. Its
scrollbar sits at the window's edge when the details pane is closed, and beside
the pane when it is open. The table remains usable while details are docked.
Scrollbars throughout the web dashboard are thin and themed, with black on white
in e-ink and system colours in forced-colours mode.

Hover over a state icon to read its label; a spinner shows the creation phase
or running action. Click a state that offers lifecycle actions to open them;
while the state cell shows a spinner, use the row menu for available actions.
Each AI dot opens a session: filled means working, a halo means waiting, a ring
means idle, and a blue corner marks a cold prompt cache. The tooltip shows the
session details. Click the outbox or child count to open its dialog. A merge
conflict icon leads to Git, with the full description in its tooltip. Other
Git and inbox cells jump to their matching section in the docked pane or full
container page. Select a Mounts cell to open its editor or a network cell to
open the Network menu, even when the cell is empty. A warning icon beside a
name lists the container's warnings on hover.

In list view, `j`/`k` or Up and Down
move the cursor, and with it keyboard focus, from anywhere in the list, including
a focused link or button in a row, and move on from the row holding keyboard
focus, else from the cursor row; they update the pane only while it is open.
The cursor covers repository heading rows as well as container rows, as in the
terminal dashboard. Enter opens the menu (container or repository) of the row
holding keyboard focus, or of the cursor row; while containers are marked it
opens the bulk menu instead, once the menu for the current marks has arrived.
Keys pressed on a focused control outside the list, such as a title-bar or
details-pane button, stay with that control, and a focused button in the
selection bar keeps Enter and Space. A menu letter typed
on the list is Enter plus that letter: an entry at the root of that menu runs,
or its submenu opens; while containers are marked only the bulk menu's letters
count, and a letter no entry owns does nothing. Double-click a row, click its
name, or choose the summary card at the top of its menu to open the container
page. Space toggles a container's bulk selection (a merge target in
merge-target mode), Escape clears it, and `/`
focuses the container filter. Only the cursor row is in the tab order, so Tab
leaves the rows in one step. These shortcuts do not intercept browser modifier shortcuts, keys
entered in fields, or an open menu or dialog; a closed menu button keeps Down for
opening its menu.

Drag headers to reorder columns with a mouse. Name stays first and cannot be
hidden. Hover or focus a header to reveal its three-dot menu; on touch it is
always visible. **Add column right** inserts a hidden column next to that header,
**Hide column** removes it, and **Columns…** opens the full chooser (including
reordering on touch).
For CPU, memory and context columns, **Display** picks **Number**, **Bar** or
**Both** (default), independently for each column. A reading without a known
total keeps its number even in bar mode. The web column selection and display
modes are shared across devices and independent of the terminal dashboard.

Select a sortable column title to order containers in each repository, and
select it again to reverse the direction. The arrow shows the current direction.
The header menu also offers **Sort ascending** and **Sort descending**. The
same order applies to cards, keeps orchestrator families together, and persists
across reloads.

In the list, the tree indents children under their orchestrator. On cards,
an orchestrator and its children form a labelled family group with an equal-width
grid. The orchestrator comes first; the header names it and counts children.
Unlisted parents leave ordinary cards with a child badge. Card names have no
terminal tree glyphs. Child counts and container pages include children across all
visible repositories; excluded repositories
never contribute to counts. The orchestrator card shows active / total children,
using the Active filter predicate; its tooltip breaks down orchestration states.
Each child shows its state and runner when known.
A `Child of` label links to the orchestrator even across repositories;
`orchestrator not listed` means it is absent from the entire visible snapshot,
not just the current repository. An orchestrator's repository and short name
come from its snapshot row, with prefix matching only when that row is absent.
An orchestrator in an excluded repository is labelled `hidden orchestrator`,
without its name or a link.

Container pages link to their children or back to their orchestrator, resetting
the page turn and scroll position when following a related-container link.
These relationships update with the live snapshot. Family grouping and the
`Child of` label distinguish nesting without colour; phase edge styles remain
reserved for booting, autostart, background jobs and failures, including nested
rows in the e-ink theme.

## Container files

Open a path link in an attributed transcript to read the running container's
file in a drawer, or choose **Files** on its page or in its card menu to browse
from its checkout. The folder browser shows one level, with sizes, ages and
symlink targets; hidden files are off until enabled. Folders appear first and
large listings are capped. Folders and files share one path header: select the
visible ancestor or open **Ancestor directories** (the … button) for earlier
folders. The current folder or file name is plain text. Long names truncate with a tooltip without widening the drawer or repeating the file name. A stopped container cannot be browsed and is not started automatically.

While a file is open, **Previous file** and **Next file** step through the
folder's visible, openable files in listing order, without wrapping. Unreadable
files are marked **(cannot open)** and skipped. A symlinked file keeps its listed
folder in the path header and when stepping. The counter shows the position
among the returned, openable files. Left and Right also work when focus is on
the file path header, but not in an open menu, another dialog, a text input, or
while text is selected. On a phone, swipe across an image to step.

A Markdown path link can be relative to the session working directory, absolute,
or start with `~/` for the container user's home. Links inside an opened Markdown
file resolve relative to that file's folder. For example, these links select lines:

```markdown
[line](src/app.py#L42)
[range](src/app.py#L42-L50)
```

The suffixes `:42` and `:42:7`
also select a line; the column is ignored. Path-like inline code and supported
file tool calls are linked too. Unattributed sessions have no container file links.

Markdown opens rendered or as source; a line reference opens source. Text and code
use the same reading width as rendered Markdown, wrap long lines with a hanging
indent, and keep line numbers aligned with each source line. Line-range links
still highlight and reveal the cited source lines. Supported images display inline.
In the e-ink display profile, the file drawer and full-page file view use the same
page-step setting, margin taps and `n`/`m` or PageUp/PageDown shortcuts as the
transcript; turns in a drawer leave the underlying transcript in place.
PDFs with a matching file signature open in the browser's inline PDF viewer.
Browsers without inline PDF support offer **Open** in a new tab and **Download**.
PDF previews go up to 50 MiB, or the download limit if that is lower, not the
text view limit. Other binary files, and files too large to preview, can be
downloaded up to the download limit.

A download goes straight from the container to disk through the browser's own
download manager, so its size is not bounded by memory on either side. Problems
known beforehand (too large, missing, stopped container) are shown in the page.
If the file changes or reading it stalls for 30 seconds during the transfer, the
browser reports a failed download, never a shortened file. A file that grows is
saved at the size it had at the start. A file that reports no size, as in `/proc`,
can be downloaded up to 1 MiB; a larger one is refused with a message that says so. Up to eight downloads run at a time. A
restart of the web server ends them, and so does a client that takes nothing for
ten minutes, such as one paused in the browser; they cannot be resumed.

Refresh reloads the file. The path and viewer actions stay visible as you scroll.
**Open in new tab** opens the current file or folder in a separate viewer,
including its Markdown mode and cited lines, without closing the drawer.
Modifier-click or middle-click a file or folder link to open it directly in another tab.
Minimize the drawer to keep the underlying view available, or maximize it for more
space; the browser remembers the normal/maximized choice. On phones it opens as a
maximized bottom sheet. Opening files and folders adds browser history entries;
stepping replaces the current file in the URL, so the displayed file can still
be bookmarked and Back can return to where the viewer was opened.

The reader is read-only, uses the existing web login and repository scope, and reads
as the container user, not root. Remote images in Markdown are links rather than
resources loaded on opening; SVG is served as an isolated image. Anyone with access
to a repository's web session can read files that its container user can read,
including outside the checkout. If authentication is disabled, anyone who can reach
the dashboard has that access. Configure `remote.web.files` in host-global
[`global.yaml`](config.md#remoteweb): `enabled` defaults to `true`, view and
download limits to 2 and 2048 MiB, and the folder limit to 2000 entries. Set
`enabled: false` to disable the reader and file links; restart the web server after
changing settings.

### Commits and commit ranges

In an attributed transcript or a Markdown file, open a `commit:` link to review
changes in the session's repository without leaving the dashboard:

```markdown
[commit](commit:a1b2c3d)
[changes](commit:a1b2c3d..e4f5a6b)
```

Transcript links resolve from the session's working directory; Markdown file links
resolve from the file's directory. Git finds the enclosing repository, including
nested repositories and submodules. Range drill-down and deferred diffs retain that
repository, and changed-file links start at its root, not the working directory.
Older commit URLs without a directory use the container's configured repository.

A commit view shows the subject, full message, author and time, followed by changed
files with status, added/removed line counts and highlighted unified diffs. A range
shows its commits first (each opens separately), then the combined diff between
its endpoints. Ranges are limited to 100 commits; larger ranges show a review-limit
error asking for a smaller range. File paths open the existing file reader at the
current checkout; deleted paths are listed without a link. Entries whose paths
cannot be decoded as UTF-8 are omitted without hiding other changed files.
Unknown revisions show an error instead
of an empty view. Safe branch and tag names work too; arbitrary Git revision
expressions and command options are not accepted.

Binary changes are listed without a diff. Large file diffs are initially collapsed;
**Show diff** fetches one on demand. The same read-only authentication, repository
scope and file-reader policy apply. The view works on phones; added and removed
lines keep their `+` and `-` markers in e-ink mode.

### HTML previews

An attributed Markdown link such as the following opens the HTML file in Preview:

```markdown
[Report](artifact:report.html)
```

An ordinary file link opens HTML source. Relative targets
resolve against the session's working directory; absolute container paths are
also supported. Preview and Source can be selected in the file panel. A plain
link reads the live file on open or manual refresh, with no background checks.
The file reader's session, repository scope, container-user permissions and
size limits apply.

Run `jb artifact update PATH` in the container after completing a set of edits.
The same link now opens the last complete publication. Open panels and tabs
show new publications automatically, not staged edits or unchanged republishes.
If a replacement fails to load, the previous preview stays visible and the
dashboard reports the failure and retries. Refresh can reset the artifact's
JavaScript state, whether it happens automatically or manually. Hidden tabs
pause revision checks. A missing or unreadable asset gets a short grace period:
a new publication can recover the preview even if the old frame has been
cleared. Closing the preview or losing access to its entry, publication, or
container stops following. Only the current revision is kept, not a browsable
history.

Previews also work on plain HTTP LAN dashboards. Where the browser does not
provide Server Timing, the dashboard checks a one-use server receipt after the
frame loads. The response's CSP enforces the same opaque-origin sandbox on
HTTP and HTTPS. Use HTTPS for transport protection. If a link uses `~/`, replace
it with an absolute container path to open HTML Preview.

Previews use an opaque-origin sandbox. Classic scripts run by default; disable
**Run scripts in HTML previews** in Settings to render without scripts. The
sandbox cannot access dashboard storage or the parent document, and CSP blocks
fetches and external subresources. Self-navigation, WebRTC ICE and speculative
connections are best-effort restrictions rather than guarantees; do not preview
untrusted HTML when those risks are unacceptable.

An artifact may be self-contained or reference local classic scripts,
stylesheets, images and fonts. Keep its entry point and intended assets in a
fresh dedicated directory. Use paths relative to the HTML or to the stylesheet
referencing them; symlinks and paths outside the entry directory are refused.
The dashboard bundles supported references within its preview limits, then
opens the bundle without giving it access to the file API. Module imports and
runtime requests for local files (including JSON) are not supported. The
`jailbee-artifact` skill includes authoring examples.

### Mermaid diagrams

Fenced `mermaid` blocks render as diagrams in web Markdown, including files,
transcripts and Outbox previews. The bundled renderer loads only when a diagram is
present, makes no CDN request, and follows the enclosing light, dark or e-ink
settings. Invalid diagrams keep their escaped source code block. The terminal
dashboard keeps Mermaid as a readable code block; it does not draw diagrams.

Mermaid measures diagrams in a dedicated opaque-origin sandbox, with no access to
app storage or the parent document. Only that bundled renderer document allows
inline styles; the main dashboard's CSP is unchanged. The sandbox cannot fetch
images, connect to services, submit forms or load frames. Its bundled JavaScript
assets allow credential-free CORS for module loading from the opaque origin;
API responses do not. Diagrams reach the dashboard only as inert SVG images,
not interactive SVG markup. A renderer or image failure leaves the source visible.

## Run actions

Web commands are enabled by default, with the same `commands.mode: full` and
`orchestration: ssh` defaults as `remote.ssh`. To take them away, narrow the
policy in the host-global configuration and restart the web server:

```yaml
remote:
  web:
    commands:
      mode: disabled   # or allowlist, with an allow list
```

The same [remote policy](security.md#remote-policy) applies to menus and to
execution. Agent chat follows the command switch unless `agent_chat` is
explicitly set. While commands are disabled, action controls are hidden and Settings
explains the switch; the container menu then offers only **Files** and **Sessions**. Repository exclusions and the `network`, `mounts` and
`orchestration` unlocks still apply. There is no free-form web command line.

In a container-scoped view, the borderless, fully rounded container button beside
Quick settings matches its neighbouring icon buttons. It opens the container menu
with the container's card and actions. In a
breadcrumb popup or child-container menu, click a container
card to open its action submenu. The normal container card stays pinned at the top
while the actions scroll, and each of its parts does what it does elsewhere. Its three-dot
button opens that container's own full menu, **Repository** and **Global** included, over
the menu that holds the card; Escape returns to the button, then level by level. The first action is focused on entry; press Up to focus
the card's main link, then Enter to open it. On a phone, use **Back** to return to the cards. The
current container is marked.

A container action the remote policy refuses (for example **Network: loose**
while `remote.web.network` is off) is not hidden: it stays in its place, drawn
disabled with the reason under its label ("disabled for remote use:
remote.web.network is off"; an action unavailable only because some
repositories are hidden from this session says "unavailable while repositories
are hidden from this session"). The server still refuses to run it.

Open a container card's action menu, or right-click it on desktop, to start a
permitted action. The card, container page and transcript reader use one context
menu tree from the shared dashboard core. Ordinary card menus omit ancestors;
title-bar menus and card nested menus retain **Repository** and **Global**
below a separator. A reader has a separate **Session** menu for its recent sessions,
Jump to, Jump to end, Restart session, Restart as… and Close session; it has no ancestors. Restart (`X`) always confirms,
starts a fresh Claude conversation with the recorded runner and recoverable model,
and opens that specific new session once it is live, unless the user has left the
source view. Container-level Restart targets the current session when the reader
is showing a session in that container; otherwise the CLI resolves or prompts for
the session. Restart replaces the process in the same tmux pane, keeping an
attached terminal on the new agent. An accepted restart survives a brief
disconnect (up to one minute). Repeated clicks reopen that restart's progress or
pending question instead of launching another one. Cancel on a question releases
the browser wait without a refusal toast. Unavailable or stale action targets
show their reason through the shared action-feedback toast. The action
queue retains the result either way. Unchanged explicit model IDs stay verbatim; aliases stay verbatim (including `[1m]`)
when the first and latest observed response models match the alias's family. Model
switches keep the launch context suffix; an unreadable baseline uses the latest model,
and plain Claude without a recorded model uses its default. A same-family switch
before the first response cannot be distinguished from an alias's initial resolution. Historical
sessions retain Resume instead. Repository menus show
repository actions inline followed by **Global**; the front page shows global
actions inline. On wide screens with a fine pointer, submenus open beside the
parent; on narrow or touch screens they replace it with a **Back** row and a
heading showing the path. Menus open on click; hover only highlights. Up and Down
move between rows, Right enters a submenu, and Left or Escape goes back one level.
Escape at the root or a click outside closes the menu; returning from a submenu
restores focus to its opening row. The terminal dashboard draws the same hierarchy
and keeps its existing Enter, F10 and table letters. Terminal-only operations
(attach, shell, app launches and host config editors) do not appear in the web.
**Credential group…** requires `remote.web.credential_groups: true` (off by
default) as well as command-policy permission, and asks through the command's
prompt channel. Repository exclusions still refuse it, and `--force` is always
refused remotely. The unlock exposes host credential holders read-write to
containers; see [Remote credential groups](security.md#remote-credential-groups). The menu starts with quick chips for **Files**, **Sessions**, **Outbox** (with its pending count) and available **Mounts**. It then groups actions under **Agent** (`i`), **Git & PR** (`g`), **Network** (`w`) and **Lifecycle** (`l`). Git & PR separates Git and Pull request actions; **Fetch PR from GitHub** (`F`) fetches the PR head, while **Refresh from PR head** updates the container. Lifecycle holds restart, stop and destroy followed by fork, rename, snapshots, autostart and memory. **Orchestration…** opens the grant editor. Eligibility and policy refusal reasons remain visible. A menu taller than the screen scrolls (or pages
whole rows on e-ink). Disabled entries retain their policy reason. Under a
read-only policy browser views remain available, never a hidden command path.
Quick chips show an icon and a short title. Their tooltips and accessible names
retain the full label and shortcut. Unavailable actions stay on one line with their reason in a tooltip;
a touch tap shows the reason as a toast and never runs the action, including on
hybrid touch/mouse devices. Unavailable items remain keyboard-focusable with an
accessible reason; Enter or Space shows the same toast, while hotkeys skip them. **Settings →
Hide unavailable menu items** (off by default) hides these actions and empty groups
in this browser across every menu. The terminal dashboard is unchanged.
The title bar's **Quick settings** menu includes display controls, a Settings
shortcut, account quota and notifications. It does not contain a container card.
Container actions live in the breadcrumb and card menus and, on container-scoped
pages without a floating card, in the **Container actions for …** title-bar menu.
Legacy `?details=<name>` links redirect to that container view, preserving the
section when supplied. The container page also uses container cards for its Children section, with their own
state and action menus. Both dashboards name the merge action **Merge this container into…**.
The pull request action uses the dashboard's available evidence for the actual
push target and head: **Create PR** when no open match is known to exist,
**Update PR #N** for a known matching open pull request, and **Push PR…** when
the target or status is uncertain. Opening the menu does not query GitHub; the
command checks again before acting.
After accepting the merge target picker or explicit confirmation, its source card
and three-dot action button show **Merging into target…** until the action finishes
or fails. This shared progress also appears after a reload or on another device.
The reader's agent-state indicator opens the session actions; its header and
tooltip give the state and age.
Repository headings offer repository actions grouped as creating (New container,
New from PR), configuring (a **Network** submenu with Egress, then Agent and
Apply), maintenance (a **Diagnostics** submenu with Doctor and Disk usage, then
Prune) and Build base image; the Network and Diagnostics submenus match the
terminal dashboard's repository menu. **New container…** opens a form for the
new branch and its base. The base starts at the repository's default branch;
choose a local or fetched branch from the suggestions, or type another name.
**Create** starts background creation with the configured autostart defaults.
Progress appears in the repository's container list. If creation cannot start,
the form keeps both fields and shows the reason so you can correct it.
Repository **Network → Egress…** opens a
read-only rules panel for that repository rather than starting a background
listing. The logo menu starts with **Dashboard**, highlighted on the front page,
then **Settings** (Settings, Accounts, Global config, Lock now when configured,
Keyboard shortcuts), **Actions** (Stop all, Resume) and Help, and, on the front
page only, a **Repositories** list in the menu order (see below). Global
config is unavailable on the web: its tooltip directs you to a local terminal. Notifications stays in the three-dot menu, not the logo
menu. Global actions remain available in the logo menu under the same policy;
Resume appears only when recovery candidates exist. The front-page filter is in
the title bar. A container card's status chip (stopped,
booting, ...) opens that container's lifecycle actions: the contextual Start
(stopped) or Stop, then the Lifecycle submenu's Restart, Restart with… and
Destroy, as the card's own menu offers them. A plainly running card shows an
icon-only running chip for the same menu, only when it has lifecycle actions. Resume appears only when recovery candidates exist. Shell, tmux, IDE, browser and app launches, config editors and opening
PRs in a host browser stay terminal-only.

Destroy asks once in the browser, then stops any running creation and runs the
same forced background removal as bulk Destroy. Other commands ask their own
questions: rename asks for a name,
and merge asks for a target through the same prompt channel the terminal
dashboard uses. The dialog supports confirmation, choices, multiple choices,
text and secrets. Its buttons are named by the question: **Yes** and **No** for
a confirmation, **OK** for a choice, text or secret. A question replaces the
progress dialog's body, or opens that dialog immediately if it was not yet
visible. When answered, the same dialog returns to the command output.
Action menus are pushed by the server when they change, so an open dashboard
does not re-request them. **Cancel** is available only on a question and
aborts it, recording a neutral **Cancelled** result without a
failure notice. A rejected cancellation raises an error toast. **Later** leaves
an arrived question waiting in the queue on this tab. Questions from an action started here open while you
are with that action. Questions from another tab or terminal dashboard wait in
the queue instead. Any permitted dashboard can answer; the first answer wins.
A read-only question explains why it cannot be answered here. Repo-free actions
such as Stop all are hidden entirely if they could touch repositories excluded
from this browser's current scope, including their output and questions.

Action state lives on the ⋮ menu button: a spinning ring while any action runs.
The title-bar container action button does not duplicate that spinner; the ⋮
accessible label and the container card's busy pill still identify busy work. It also has
a dot for the most severe unread important state: the primary colour for a
question or waiting agent, red for a failure (including a request the server
refused). Done, cancelled and message entries never count in the browser title
or colour the dot. Opening the menu marks the notifications it shows as read in
that tab; a waiting question or agent stays unread until answered or dismissed.
Under reduced motion or the e-ink display profile the ring is static and dashed,
and in e-ink the dot is black.

The ⋮ menu is the one place for notifications; there is no separate
notification panel. It starts with the display shortcuts, the compact quota rows
directly beneath them, then the **Notifications** heading. The shortcuts, quota
and heading stay in place; only the notification list scrolls. The list groups
its rows under small subheadings: **Needs you** (questions, waiting agents,
unacknowledged failures and a refused request), **Running** (running actions and
container jobs, with a spinner) and **Recent** (finished, cancelled and
informational rows not yet dismissed). Empty groups are left out. The
**Archive (N)** disclosure comes last. The global **Notifications** action
opens the menu at its notifications.

Each row ends in its controls: **Stop** and **×** whenever they apply, and its
other action as an icon button named in its tooltip (**Answer**, **Open** or
**Show log**); a row with several such actions gathers them in a per-row ⋮ menu,
so a row never shows more than three buttons. Clicking the row performs its
primary action: answer a command question, open a waiting session or notice, or
show a command's log in the progress dialog. Stop (danger-styled) asks
first (**Keep running** / **Stop**) and then kills the command; the entry then
reads interrupted in every dashboard. Background jobs (create, start/restart,
autostart, destroy) are rows too, running while their worker lives and failed
once it failed or died; their controls are the container menu's job entries,
under the same policy: the job log, **Cancel…** as Stop for a live autostart run
and **Clear failed job** as × for a failed or dead one. Clearing a finished job
from Notifications only hides that job record; it does not clear or stop the
underlying job. Notice rows show their creation time; action rows show their
start time while running and completion time when finished. Times are relative
through one day (for example, "2 min ago"), then a local date; hovering the
timestamp shows the exact local date and time. Older records without a timestamp
omit it; toasts have no timestamps.

Every row except running work has a **×**, and it never destroys work. It puts a
question or a waiting agent into the archive without answering or cancelling it:
the question stays answerable from the archive and from the container and
session views, no longer counts as attention and is not pushed again. It
acknowledges a failure into the archive, and moves a finished row whose
completion notice is still open there too. A terminal-started entry the web
policy may not remove is archived the same way. Finished entries with nothing
left to acknowledge, and archived finished work, are removed; a removal is
instant and comes back with an error if the server refuses. The state service
decides each outcome and shares it with every dashboard and device.
**Dismiss all (N)**, the delete-sweep icon button in the heading, applies every
active row's × at once; running work stays. The archive's **Clear archive**
removes its finished entries and one-shot notices but never an archived question
or waiting agent. Both show **Clearing…** until the server confirms; rejected
rows return with a reason. Archive entries automatically expire one hour after
they finish and enter the archive, with the host-global
[`dashboard.notifications.archive_expiry`](config.md#dashboardnotifications---archive-expiry-and-terminal-delivery)
setting controlling the duration (`s`, `m`, `h` and `d` are accepted; `0`, any
zero duration or `never` disables expiry). Important entries never expire. Failed
and interrupted actions are retained up to the 100 newest per repository, with
no age cutoff; `action_failed` notices are retained up to 100 globally. The list
also holds every unresolved [user notification](#user-notifications) that no
action row already stands for (waiting agents, question sets, agent messages,
child reports, and action notices whose entry is gone; a waiting session with a
waiting question set is one row). A waiting agent clears when the agent stops
waiting.
An expanded container card shows one descriptive busy pill per running action,
without a second indicator on its menu button. Separate actions keep separate
pills; global notifications and command dialogs remain available. With a
container or transcript open, other containers in the same repository offer
**Merge ‹context› into ‹other›** and the reverse direction under Git & PR. The
explicit endpoints leave only the merge confirmation; both must be running
clone-mode containers and remote command policy still applies.

The first Outbox load shows skeleton rows and a Refresh spinner until the
reply; manual Refresh also spins. The automatic 30-second refresh keeps loaded
content visible without a spinner. Their timeout comes from the server handshake; closing and reopening a
view does not queue behind the abandoned dialog's lock.
Start, restart, stop, create, destroy, merge, PR and Git mutations run in the
background. Accepted work appears in the usual busy indicators immediately.
**Show diff**, **Job log** and **Autostart Status** open their output directly,
even if the command finishes quickly. Open a background action's log from its
toast or notification. The dialog shows the target, equivalent `jb` command
and live output, including clickable HTTPS links. Its fixed size (a full-height
sheet on phones) does not change as output arrives. Scroll up to pause following
and back down to resume.

A command question still appears when its originating surface can take it.
After an answer is accepted, an automatically opened mutation question closes;
a later question can open again. An explicitly opened log stays open until you
close it. **Continue in background** closes the dialog without stopping the
command. Failures and their logs remain available in Notifications after
reconnecting. Closing the browser never aborts a running action or answers its
question.

When the browser loses its connection, or the web server loses the service that
gathers the state, the dashboard keeps the last known values in place. A notice
says that they are not up to date and why, and cards get a dashed border. Until
current state arrives, actions are disabled in card shortcuts, menus, the
selection bar and dialogs, and the server refuses them as well; links, details and
histories stay usable. Sending to an agent and changing its model wait too: the
composer keeps your message and attached files. You can still stop a running
command and answer its question. An open connection alone does not enable them again, and
nothing you tried meanwhile is sent afterwards. Permissions and repository scope
are checked again when you repeat the action.

Shift-click, Ctrl-click or long-press a card to enter selection mode. Click to
toggle cards, Shift-click to select a range, then choose a bulk action from
the bottom bar. While selecting, no click on a card opens anything: modified clicks
on its links select too, and a middle click does nothing. Selected cards have a filled check circle and a primary outline,
including inside orchestrator families; unselected cards have empty circles while
selecting. The bar shows the count and up to two common actions (Start, Restart,
Stop, in that priority); **More** contains the rest, with **Destroy** last and
marked as dangerous. Only actions allowed for every selected container appear.
Shared actions stay visible while the next selection or eligibility change is
resolved. State, alias, network, outbox, host-bound commits and mount mode changes
refresh them; ordinary snapshot updates do not. Reconnecting retries the current
selection's request, including a request whose reply was lost. A missing selected container is
retained for up to ten seconds; its return refreshes the actions, while a longer
absence removes it from the selection. Git actions run sequentially once per
repository; parallel lifecycle actions launch once per container without waiting for another container's question.

**Merge into…** (bulk letter `m`) enters merge-target mode, as in the terminal
dashboard: the selected containers become the sources (all in one repository)
and stay parked, rows that cannot take the merge (a source, another repository,
stopped, mount mode) are dimmed, and the bar reads **Merge N into…**. Click a row
or press Space on the cursor row to toggle it as a target. Enter or the bar's
**Merge** button runs `jailbee merge <sources> --into <target>…` over the picked
targets in listing order (none picked: the cursor row, if it can take the merge).
Escape, or the bar's close button, leaves the mode and gives the selection back.
The browser asks nothing itself: the CLI's own **Merge X into Y?** arrives as a
command question in this tab, as every command question does. The server
rechecks every target against the same rules and refuses one that has stopped,
vanished or moved out of reach in the meantime. With no eligible target the
mode does not start and a notice says why.
A bulk command shows one toast for the whole run, with success, failure and
not-run counts when it finishes. Its **Show output** button or notification
opens a log with the command line and one row per target. Select a row to read
that target's output.
For Git commands that run once per repository, **All output** shows the
invocation's shared setup and summary; the individual rows show only their
own output. A target the command never reached is marked **Not run**.
Escape first closes an open More menu or dialog; otherwise Escape or the close
button clears selection.

**Orchestration…** opens the orchestration grant editor, row for row the
terminal dashboard's Orchestration menu. Without a grant it offers **Grant with
defaults** and one button per orchestration profile; once the grant succeeds the
same dialog shows the editor: children limit, allowed operations, whether children
may be loose, grant mounts, egress for children, the default runner, the publish
rights (issue kinds, project boards, foreign issue rights, PRs, PR reviews and
comment edits, the hourly rate), re-applying a profile, **Save as profile**,
**Adopt container**, **Release child** and **Revoke** (after a confirmation).
Each change runs the same `jailbee orchestrate …` command the terminal editor
runs, as an entry in the shared action queue, so the terminal dashboard sees it
and its notice. One change runs at a time per orchestrator, across every
browser tab: the server refuses the next grant change while the previous one
runs, and after it succeeded until the dashboard has gathered the new grant (at
most 15 seconds), so two quick edits never undo each other. A change that takes
longer than a few seconds to start shows as still running, not refused. The
server checks each change against
`remote.web`: a right that would widen the grant past the web session's own
unlocks (loose and egress need `network`, a mount kind needs `mounts`, a publish
right or a higher rate needs the session to be able to publish it by hand) is
not offered and is refused if asked for, while turning a right off is always
allowed. `jailbee orchestrate grant` checks the same bound again.

Accounts is read-only: login management stays on the host. The egress panel
shows each rule's scope; container rules can be removed, while adding a rule
requires the network unlock. Repository rules are read-only. Snapshot,
service, mount, orchestration and per-container agent actions appear only when
the policy permits them. Mount-root allowances use the web policy independently
of SSH; host paths are not sent to the browser. Credential-group changes remain
host-only under the current remote policy.

**Outbox** opens a maximizable dialog, scoped to one container or to every
container of the repository from its repository menu. Browse the proposal,
action and inline-comment tree beside the Markdown preview. Kind chips,
monospace targets and a state column distinguish proposals at a glance. Pending
and Sent tabs show their counts. Use the leading carets to expand the tree and
checkboxes to mark rows; arrow keys move the cursor, Right/Left expand or
collapse, Space marks and Enter opens the preview. The footer shows the marked
count and the publication count (without marks, the cursor row is used).
Space and Enter on a focused row act on that row; on a caret they toggle its
expansion. The tree exposes its cursor, selection and expansion to assistive
technology. Marks on actions or comments alone cannot be published; a status
line explains that a whole proposal must be marked instead.
On a phone the preview replaces the list with a Back bar that preserves the
cursor. The footer keeps its single Publish button in the preview: **Publish
proposal** (nothing marked) publishes the whole proposal under the cursor, also
when an action or comment is previewed, and **Publish N proposals** publishes
the marked ones. With marks that hold no whole proposal, on a row that cannot
be published, or in the phone list outside the preview with nothing marked,
Publish is disabled and the footer reads *Mark proposals to publish*.
**Delete** removes only the previewed row and its dependent scope. **Manifest** remains available in
the phone preview; **Preview** returns to the rendered text.
Inspect the manifest, or switch to Sent for publication times, publishers,
published text and HTTPS links; † identifies a destroyed or recreated container
and ? an uncertain publication. E-ink uses outlined chips and selection rather
than colour alone. Deletion names dependent actions before it runs. Publication pins the
shown revision, warns about foreign targets, and runs in the shared action
queue, including PR creation. Closing the dialog does not stop publication.

**Mounts** opens one row per configured kind, with its description and
in-container path. It also names what cannot be switched here, each with its
reason: an attached kind that is no longer in the configuration, and the mounts
every container always has. No row shows a host path. Switches and expiry follow the same live state as the card's
mount letters, including changes made elsewhere and timed expiry. Toggling a
switch shows the requested position and a spinner on that row until the live
state confirms it. If the action fails, or a successful action is not confirmed
within ten seconds, the row reports what happened and shows the live position.
Disabled rows explain policy refusals. If the
container stops or disappears, a notice replaces the rows. The terminal
dashboard retains its Mounts submenu.

Action feedback and attention notifications share one stack of up to three
floating toasts. Selected notification types raise a toast once; questions,
waiting agents, failed actions and explicit agent messages default on. Existing
notifications on connection do not replay. Every toast expires after 10 seconds by default (Settings → Notifications → Toast duration: 5 s, 10 s, 20 s or until dismissed, saved per device), pausing while hovered or
focused and resuming with its remaining time; the stack limit can displace it
sooner. Open navigates to the notification's target. A background action still
running after one second shows a single toast with log access in the initiating
tab. A visible running toast becomes the result in place if that result type is
enabled. Fast actions skip running feedback. Successful action results are off
by default. A command question is not replaced by a running toast. No notification toast appears while the
⋮ menu is open at its notifications or while its target view is already visible. Action
feedback retains access to its log or pending question through Open or Answer.
Container labels on cross-repository surfaces use `repo/short` when the short
name is shared by containers in different visible repositories; routes and
command identities remain unchanged. Toast updates use a polite live region.
Notification details in the sheet and quick menu are clamped to two lines; their
tooltips retain the full text. A question opens immediately over its
originating surface while that surface remains on top, but waits in the queue
after navigation elsewhere. That holds for an action this tab started or one of
whose questions it answered; **Later** or **Continue in background** on one of
its questions sends the next ones to the queue until one is answered here.
Input in between does not hold it back; for its first
half second it ignores key presses, so typing meant for the page cannot answer it. Publish confirmations include the publication
plan. Action logs can be maximized; that preference is remembered per browser.

The e-ink display profile keeps the queue still: new output raises a notice
instead of repainting expanded output live, and completion notices are
suppressed. The mark on the ⋮ menu button still updates. ANSI and diff colours follow the theme,
including black-on-white e-ink output.

## User notifications

The state service produces user notifications for waiting agents, unanswered
question sets, explicit agent messages, child done or blocked reports, and
completed background actions. These are separate from the action list on the ⋮
button: that list retains command output, while user notifications tell you when attention
is needed. Waiting, questions, agent messages, child reports and failed actions
are enabled by default; successful actions and prompt-cache cooling (a waiting or idle session whose cache is about to expire, once per episode) are opt-in.
Waiting, questions and cache-cooling titles name the container without a session
UUID. When several agent sessions are live in that container, they also show a
shortened session title when one is available. That title stays stable until the
notice resolves, even if sessions start or stop or activity is temporarily missing.

Open **Settings → Notifications** to choose Toast and Desktop (browser and push)
independently for each type. The browser notifications master switch gates only
Desktop; Toast remains available without HTTPS or browser notification support.
The Notifications list retains every type regardless of these choices. Toasts
default to questions, waiting, failed actions and agent messages. Immediate menu
feedback (such as an unavailable-action reason or restart acknowledgement) is not
a notification type and remains visible regardless of Toast choices. Preferences belong
to the web login session, so your phone and computer can differ. Enabling browser
notifications asks for permission. A hidden dashboard
tab shows system notifications; a visible tab relies on its in-app indicators.
The tab title starts with a nonzero notification count, then the current view's
most specific title, its parent context and JailBee (for example,
`(3) Fix tests - work - JailBee`). A live session title updates in place, and
an open file drawer puts the file name first until the drawer closes. While a
title loads, safe context or JailBee is shown instead of a previous view's
title; the lock screen shows JailBee.
The count reflects what the notification list on the ⋮ menu shows as waiting for
you (every row but running actions) even without browser permission, and while
that count is above zero the favicon is the JailBee icon
with a honey-yellow dot. Whatever is counted can be found, opened and dismissed
in that list. Dismissing an action entry, from the web queue or the terminal
dashboard, resolves its notification, so the count clears. Clicking opens the relevant session, with its questions when
applicable, the container view when there is no session, or the dashboard
itself for an action that ran outside any repository.

Waiting and question notices clear when their cause ends; an unanswered
question set is dropped once its container has been gone for a few minutes
(also when a new container took its name). A dismissed question set stays
dismissed. One-shot notices
(agent messages, child reports, finished actions) clear when you open the item:
the session view clears that session's, the container view the container's
notices that name no session, and clicking a notification clears that one. Informational
archive notices follow the configured archive expiry. Failed/interrupted actions retain the 100 newest per repository without an age cutoff; `action_failed` notices retain 100 globally, and older failures may be evicted without dismissal.
Notifications that already
existed when the page loads are not shown again; only later ones are.

Browser notifications and Web Push require **HTTPS or localhost**. Over plain
HTTP on another machine, Settings explains the restriction and disables the
controls. For a non-loopback `listen`, `jb remote web status` prints this as a
`note:` (advice, not a problem): a plain-HTTP listener reached from other
machines needs an HTTPS reverse proxy for notifications. See the
[reverse proxy setup](#behind-a-reverse-proxy) for HTTPS access. On iOS Safari, install
the dashboard to the home screen and open that installed app to enable push;
Settings says so when it is opened in Safari instead.

With push enabled, the service worker can show notifications while the tab or
installed app is closed. Dashboard command questions use the Questions setting.
Opening one shows the pending command question. Maximize or restore it in the
header on desktop; progress and questions share the same window. On a phone the
dialog is already full-screen. Its notification includes the
command and question text, not the prompt default or answer. Answering, aborting
or stopping the command closes the push on every device. Later leaves it pending. Both browser and push notifications use the JailBee
app icon and a monochrome bee badge. Push payloads contain the short title,
body, navigation target and a dismissal proof scoped to that notice and login,
encrypted before they leave the host: the push service
cannot read their content. It can still observe delivery metadata. The host
keeps its VAPID private key locally; only the public key reaches the browser.
Turning notifications off, logging out or login expiry removes this device's
subscription. A subscription the push service reports gone (404 or 410) is
removed at once and never retried.

Notifications use stable tags. Updates replace an existing notification rather
than adding another. Resolution or dismissal also sends a close to each device
that was sent the push, even if the device has not displayed it, now hides the
type or has the dashboard open. Pushes and closes are marked high priority and
share an opaque topic so a close can replace an undelivered alert. The service
worker drops a cache-cooling warning if it arrives after that cache episode
expires. Other notices have no extra age cutoff beyond normal push retention.
A waiting notification resolves when the session stops waiting; a question
notification resolves when answered or discarded. Opening a one-shot item resolves it across devices; dismissing it
moves it to the archive on every device until the archive expiry or **Clear
archive**.
On browsers that report a swipe dismissal (such as Android Chrome), swiping
a one-shot notification marks it read. For a live question or waiting notice,
a swipe only closes the system notifications across devices and prevents
another push for that episode; it does not answer or dismiss the question in
the dashboard. While the device login is screen-locked, a swipe clears only
that device. Browsers that do not report the swipe do not sync it.
Container-sent messages remain plain text, carry the host-provided container
name, and cannot navigate outside that container. Rate limits fold excess
messages into a single “+N more” notification.

## Message the agent

Messaging follows `remote.web.commands.mode`: it is on by default (commands
default to `full`) and off when commands are disabled. To allow messaging without commands, set this in the host-global
configuration and restart the web server:

```yaml
remote:
  web:
    agent_chat: true
```

An explicit `agent_chat: false` disables messaging even when commands are enabled.
This right applies independently of command-running rights when explicitly set and
applies to every logged-in device. With login disabled, anyone who can reach the
server has it too. Repository visibility still applies: an excluded repository's
sessions cannot be messaged.

The transcript reader's **Message agent** field sends multi-line text to the
session being read, using the same boundary as
[`jailbee agent say`](commands.md). The message is pasted into that
Claude session's tmux pane as an ordinary user turn; Claude queues it as the
next turn while working and replaces its ghost suggestion with the pasted text.
If real text is already typed in the terminal, the paste joins that text.
There is no web marker in the transcript. Only Claude is supported, including
`claude-jb`; subagent transcripts cannot be messaged.

Use **Attach file** to add a file, with or without message text. The agent
receives its path under `/tmp/jailbee-uploads/` and can read it as the container
user. A failed send keeps the draft and attachment for retry. The server logs
the original filename, size, SHA-256 and container path, not file contents.
The host can disable uploads or change their limits in
[`remote.web.uploads`](config.md#remoteweb) (500 MiB per file and 1024 MiB per
message by default); restart the web server afterwards.
Behind a reverse proxy, its body size limit applies too: see
[Behind a reverse proxy](#behind-a-reverse-proxy). An upload waits on the host's
disk, in JailBee's state directory, until it has been written into the container,
so both need room for it. Sending returns once the files are in the container.
Four messages with files are written at a time, one per session; more wait their
turn. At most eight are received or waiting at once, and an upload that would leave
less than 512 MiB of the host's disk free is refused; both are reported in the
composer. That check covers the waiting copy only: if the containers' storage pool is
on the same disk, the copy in the container needs as much room again. So is an upload whose sender goes quiet for ten minutes. Messages without
files are not counted and do not wait for uploads to other sessions.

A message that waits for its turn is sent only if the page that sent it is still
connected and its login is still valid and unlocked. Closing the page gives up a
waiting message, and its place among the eight, within a few seconds. The login is
checked again before the message is pasted. If the message is refused before the paste
for any reason, the files already written are removed from the container. Once
delivery has begun, closing the page does not stop it. If the answer is lost on the
way, or the connection to the container breaks during the paste, the composer says
that the message was not confirmed: look at the conversation
before sending it again. If another program is submitting to the same agent for more
than 30 seconds, the message is refused.

Stopping or restarting the web server refuses waiting messages at once. A file being
written into a container gets 10 more seconds, after which the write is ended, the
partial files are removed and the message is reported as not sent. A message whose
paste into the agent has begun is always finished. Other requests that have not
ended within a minute are cut off.
Files remain until the container's `/tmp` is cleared. Pasted transcript images
and sent uploads open in the file drawer. Use **Open in new tab** to inspect a
copy without moving the transcript. A sent upload is readable only while its
successful delivery record is retained and the original container and file
are available. A filename by itself is not a file reference.

The message draft is shared by every browser and device signed in to the
dashboard: the state service keeps it per session, text typed on one device
appears in the field on the others within about half a second, and sending or
clearing the message clears it everywhere. A write replaces the shared draft
only when it is based on the latest one the server holds: when two devices type
at once, the first write the server receives wins and the other device takes
it. The browser also keeps the draft in its storage, so a draft typed while
disconnected survives and is sent on reconnect; if another device changed or
cleared the draft meanwhile, that newer state wins and the offline edit is
dropped, so a submitted answer session never comes back.
A draft the server cannot keep (over 262,144 characters) stays only in that
browser. The state service keeps at most 200 drafts, and 8 MiB of them, per
repository, dropping that repository's least recently written first. It drops
a draft left untouched for 30 days, or whose repository is gone; that never
empties a field typed in on the device itself, nor ends an answer session.

The composer field starts at one row, grows with text up to six rows, then scrolls
inside; deleting text shrinks it again. Enter sends and Shift+Enter adds a line.
There is no insert-newline button; the phone keyboard's Enter key is labelled Send.
While an input method is composing text, Enter does not send. In an answer
section's free-text field, Enter advances to the next question; on the last question
the last-question forward control becomes **Send** and requires two activations to
submit answers and any message draft together, without replacing the message field.
When permission is off, the composer and answer-section send controls are hidden;
questions remain readable in the transcript. The field stays editable when the
session is no longer live, the agent is unsupported, or its pane cannot be found;
Send is disabled in an error tone with the reason in its tooltip. The only agent-state refusal is a nonempty `waitingFor` in Claude's own
session record: permission prompts (`permission prompt`), plan and other dialogs
(`dialog open`), questions/MCP elicitation (`input needed`), `worker request`,
`sandbox request`, or `goal proposal` in Claude Code 2.1.332. Unattended mode removes
the AskUserQuestion and EnterPlanMode tools, but user-entered plan mode and other
dialogs can still occur. No screen contents, busy state, ghost text or typed draft
are used to block sending. A reported dialog returns `waiting_at_dialog` and the
message **The agent is waiting at a dialog in the terminal; answer it there
first.** No text is pasted and Enter is not sent; the CLI exits nonzero too.
A refusal keeps your text and exposes its reason on the Send control; hover or
focus shows it on fine-pointer devices. A touch tap opens a dialog with the reason,
Retry and Close; it never resends by itself. Mouse or keyboard activation retries
without moving the layout. Editing the text or a
successful send clears the error. The composer and answer panel form a full-width
footer whose content aligns with the transcript column and whose bottom padding
respects the device safe area. The status line is omitted. An explicit jump to a
question or reply temporarily adds room to align it beneath the header; returning
to the transcript end releases that room. Avoid typing into the same pane while
sending: the paste cannot lock out concurrent terminal typing.

Chat availability keeps its last known value across resubscriptions and reconnects;
a background probe updates it (up to 512 recently checked sessions are retained).
A check, a lost connection or out-of-date state lasting less than one second leaves
Send unchanged; a longer one shows its reason on the disabled error-toned Send icon.
Known unavailability disables Send at once with the reason in its tooltip, never
beneath the message field. Hover, keyboard focus or a touch tap on the unavailable control shows
the reason; there is no Retry until sending becomes available again. Escape, blur or
an outside tap closes the explanation. Both the message and answer Send controls
stay icon-only. Availability never authorizes a send: each message is checked again
on delivery, including during the visual grace period.

The composer starts collapsed on mobile widths and expanded on desktop. Use
**Message agent** to expand it and focus the field, or hide it without losing its
draft. An explicit show/hide choice is remembered on this device when browser
storage is available. The card shows either the answer sheet or the message field,
never both. **Write message** switches to the field without losing answers;
the **Back to questions (N)** question icon and count badge switch back. New questions open answer mode when the message draft is empty. A draft, including a word still being composed by an input method, keeps message mode and emphasizes the question button until opened; an open dialog or focus elsewhere also prevents an automatic switch. Clearing the draft by hand keeps message mode. After a successful free-message delivery, a genuinely new question set can reopen the sheet; it starts at the earliest unanswered question, including an older skipped question. Existing questions alone and updates to their current set do not trigger this return. A successful delivery can also reveal deferred questions.
When collapsed, only a floating edit icon remains at the reader's bottom-right,
with a badge counting pending questions; there is no bar or reserved status row. Unavailability reasons appear on expansion. If you hide the composer
during a send, expanding again shows its result only while it is still fresh
(within five seconds); no toast is shown. Programmatic text-field focus is limited
to fine-pointer devices; touch users choose when to open the keyboard.


Dashboard keyboard shortcuts: **Ctrl+K** (**Cmd+K** on macOS) opens the current
container's context menu in conversations (even from a draft), subagent
transcripts, container details, files and commits. On the main screen it opens
the focused container's menu when no bulk selection is active. Without a unique
target it opens Quick settings. Escape backs out of submenus before dismissing
the menu and restoring the draft's focus and selection. On
card pages, `j`/`k` move focus in reading order and arrows to the nearest card or
repository heading in their direction (Up, Down and `j`/`k` also from a focused
link or button inside a card), Shift+Enter opens the card's session, Enter opens the focused card's or heading's menu (the bulk menu
while containers are marked), a menu letter runs that menu entry as in list view,
and Escape returns from a control to its card, then cancels the selection, then
clears focus. In a menu, the displayed case-sensitive
keycaps activate entries; arrows and Enter also work. `?` opens the shortcuts
dialog in every view. Text fields and editable content own other keys; dialogs
and menus own their keys. Reader shortcuts apply only while no
menu is open.

Reader keyboard shortcuts: `j` opens Jump, `/` focuses the message field on fine-pointer
devices, `.` opens answers, and `?` opens the shortcut reference (also in quick settings).
In answers, option letters or arrow keys select, `y` accepts a yes recommendation,
Enter advances; on the last question, Enter or Send arms confirmation and a second activation sends. Escape, changing an answer or five seconds disarms it. Shift+Enter goes back.
Opening answers focuses the selected option or first option immediately. New
questions do not take focus from a non-empty message draft, other text entry,
dialogs or controls outside the composer; an empty message field can switch to answers.
Inside the sheet, Tab and Shift+Tab follow the normal control order, including
optional notes, discard and navigation. Tab from its last enabled control (or
Shift+Tab from its first) switches to the message field, keeping both drafts.
Tab or Shift+Tab from the message field focuses the selected answer without
moving the transcript or pausing follow. In a free-text answer, Shift+Enter inserts a newline instead: press
Esc, then Shift+Enter to go back. Escape from a note returns to that question's
answer control; from a free answer it leaves the field, and elsewhere it hides
the composer. During discard confirmation, Escape means **Keep answers**. Escape from
**Message agent** moves to **Hide composer** without losing the draft. Both modes
use a collapse-content icon for **Hide composer**; hiding keeps the draft. On phones,
the composer reaches the safe-area edges with tighter inner padding and gaps to
leave more room for the message; touch targets stay at least 48px. E-ink retains
its page-turn margins, and tablet/desktop spacing is unchanged. Hiding the
card focuses its floating button; sending answers focuses the message field, or a remaining question's answer if new or edited questions survive delivery. Neither moves focus from an open dialog or a control outside the composer.
Page shortcuts work while an option has focus, including `/` on layouts that
require Shift. `/` and `.` leave the key alone when their target is absent or
disabled. In e-ink, `n`/`m` and PageUp/PageDown turn pages, including with focus
on an option; use arrows for options labelled `n` or `m`. Page shortcuts do not
run while typing, during composition, or over a dialog.

While a message or answers are in flight, Send replaces its icon with a spinner;
its tooltip and accessible name say **Sending…** or **Waiting for transcript**.
The spinner is static and dashed in e-ink and with reduced motion, and adds no
status line. **Waiting for transcript** means the text was pasted; delivery is
confirmed when a matching ordinary user entry arrives in the live transcript. The field
stays read-only (and focusable) and the send button stays disabled while that
confirmation is pending. No separate
acknowledgement or queue is used. Confirmation is bounded: commands such as
`/compact` may not produce an ordinary user entry, so an unconfirmed paste does
not leave messaging locked indefinitely: after 30 seconds it reports
**Pasted; transcript confirmation unavailable** and unlocks. Reloading the transcript or reconnecting
also resets that wait, but an in-flight send still completes and clears its
text or answer set when delivery succeeds. The composer also works in the e-ink display profile.

A leading `/` invokes a Claude command and `!` invokes its shell mode, just as at
the terminal. Control characters except newline and tab are stripped before
pasting. Concurrent web and CLI sends to one pane are serialized, but terminal
typing cannot be locked out.

#### Live model changes

Select the model label beside the context meter, or send a standalone `/model`
without files or included answers, to open the same web picker. The account
quota and activity controls stay separate. The picker shows tiers only when it
can identify the live runner and, for claude-jb, its active profile. It does not
use the next-launch default or mark a model from transcript history as current.
Enter a model identifier in the picker if your choice is not listed. Esc or
Cancel closes the picker without sending and returns focus to the control that
opened it.

A standalone `/model <identifier>` without files or included answers skips the
picker and requests the same native change. **Leave the terminal
input empty.** The dashboard sends to the live foreground session, including
while it is working. If Claude reports a terminal dialog, the host waits up to
five minutes for it to close, even if you leave the reader or disconnect. The
same time limit applies if another send is holding the pane lock; behind an upload
to the same session it starts when the upload has ended. From any
authorized reader you can replace the unsent choice, select the last
dashboard-confirmed model to cancel it, or use **Cancel pending model change**
even with the composer collapsed. A transcript model alone is not treated as
current, and a manual terminal switch can make the last dashboard confirmation
stale. An out-of-date replacement or cancellation reports a conflict rather
than acting on the newer request.
Closing or restarting the agent drops the request; it never carries over to a
replacement session. The dashboard does not inspect terminal
drafts or prevent concurrent terminal typing. The native command can also change
the default for new sessions; JailBee does not edit its own defaults.

While the model change is pending or waiting for confirmation, the next draft
is editable but web messages, attachments and answers are blocked across devices.
Cancelling stops only an unsent change; it does not undo a submitted command. If Claude Code opens
**Switch model?**, accept or dismiss it in the terminal; the dashboard never
answers it. A matching local command result can confirm or reject a submitted
change; an unrecognized model label or uncertain delivery cannot confirm it. If
the result is ambiguous or no match arrives within 30 seconds, Send unlocks and
the dashboard reports the change as unverified. Check the terminal before
sending the next task. The dashboard does not retry the command on reconnect or
send your draft.

Retries of the same request are deduplicated for the life of the web server.
Request IDs expire after ten minutes and assume a reasonably synchronized device
clock. Restarting the web server drops request and receipt state. If the reader
sees a pending change disappear, it reports that the request was lost; check the
terminal before requesting another switch. An ordinary message already being
sent to the same session finishes before the model command is submitted, without
holding up unrelated sessions. The web audit log records model requests and
cancellations with the acting device and outcome.

In a disposable probe with Claude Code 2.1.348 and tmux 3.6, the idle and busy
prompts had the same cursor coordinates as a draft after pressing Home. A screen
capture is not a guard against later terminal typing. Valid native commands
sometimes opened **Switch model?** in either state. Idle acceptance produced a
linked `Set model to` transcript result; an invalid alias produced a linked
`API error: 400` result with `model not changed`. A busy switch did not always
produce a linked result, even when the next turn used the new model. A paste,
model label or unrelated response is not confirmation.

`jb remote web auth log` records sends and refusals with the device or token name,
session, outcome and sanitized text in the local state database. Messages have
separate retention and listing budgets so they cannot hide security events. Message text is not
printed to the server's audit logger. Treat that database as private transcript
data. `remote.ssh.agent_chat` is a separate right, on by default because SSH commands default to `full`, for
`jailbee agent say` over SSH.

### Answer numbered questions

When an assistant reply contains well-formed numbered ❓ questions, the composer
offers an answer sheet. Numbers are whole (`Q2`) or clarifying sub-numbers (`Q2.1`); the sent answer line reads `Q2.1: a`. Switch to **Write message** or hide the entire card to read on without losing
answers; discarding is separate. The conversation remains scrollable, and e-ink
uses hairlines without animation.

The sheet shows one question at a time. The first time an answer set is visible
in this page view, its current question is highlighted in the conversation and
following pauses. This also applies when opening a session with pending questions;
a collapsed composer waits until answers are opened. Updates to the same set do
not pull you back. As more questions stream in, the current question and selected
option stay highlighted, and the sheet keeps its answers and current step without
remounting. Opening the sheet yourself and moving between questions also shows the
current question. While the sheet is open, clicking an option in its transcript
question selects that option and opens that question in the sheet, including a
different question in the open set, without scrolling or turning an e-ink page.
Only options in that set have a pointer cursor; options outside it do nothing.
Closing the sheet removes the pointer cursor. In normal scrolling the full block's bottom sits just
one text line above the composer so earlier context stays visible; a question taller than the
reading area starts below the title bar instead. E-ink turns to the question's page.
Use the title-bar down arrow to return to the live end. Recommended lettered choices
are preselected and highlighted in the transcript immediately; a recommendation-only question offers **Yes (recommended)** and
**Other**; every lettered question also ends with **Other**. Other opens and focuses a text field whose text becomes the answer, and the note icon stays available beside a chosen letter. Options use round letter chips, with a dashed inner border on the recommended chip, a separate solid focus ring and a wider **Other** chip. E-ink inverts the selected chip to white text on black. While sending, disabled chips fade normally or use a strike-through in e-ink.
Questions without options or a recommendation keep a visible answer field with
**Type your answer…** as its placeholder and an accessible name, without an Answer label. Question
bodies and option text render as sanitised Markdown; raw HTML is neutralised using
the server's existing renderer. The browser requests rendering for combined question
content, including questions assembled across transcript entries and stored drafts.
The optional note is otherwise collapsed behind its icon; an existing note opens
automatically and marks the icon active.

The compact header reads "Q<n> - title", with the title bold and the full text in a tooltip when it truncates on one line, and never repeats the question body (the reading view already highlights it). The title is a button: activate it to show the current question
in the conversation; older sources are marked **earlier**. Beside it sit the progress (`3 / 7`) and, off phones, one dot per question (filled when answered, ringed when current); a dot opens its question. The body is never repeated in the panel; tapping the question title shows it in the conversation. In the reading view the composer and the answer panel form one bottom panel: full width, one panel colour, flush with the bottom edge (the safe-area inset stays). A 12px strip on its top edge shows the session's context usage and an activity LED. Hover over the LED or focus or tap the context figure for the agent state and age; it pulses while working unless reduced motion or e-ink is active. Cooling (⧗) and cold (❆) show whole cache-idle minutes without changing the context fill; warm has no marker. Unknown usage is a dash, not zero. The strip shows the account's 7-day usage and adds 5-hour usage when it exceeds the weekly figure or reaches 70%. The runner profile is hidden on phones; the model label also hides if the figures need the space, but its quota tooltip remains available. There is no separate fold control.
Only the question and its options scroll; the header and footer stay visible.
Footer controls are grouped: **Preview message**, note and **Discard answers** on the left, **Previous**
and **Next** on the right. The discard icon uses the error colour and retains its
inline **Keep answers** / **Confirm discard answers** confirmation. On the last
question, the forward control becomes primary **Send**. The **Preview message** eye
button toggles the outgoing preview above the footer, stays pressed while open and
takes no extra row while closed; it stays in place across steps. It lists attachment names and sizes too; a disabled Send explains an attachment validation or size failure. Sending from either mode combines the answer lines, a blank
line and the message draft, with any attachments. In message mode, only questions you handled join the message: choosing an option, editing an answer or note, or explicitly confirming a question marks it handled. A preselected recommendation alone does not. The **+ answers to N questions** chip stays visible when new questions arrive; **M left open** counts questions not included. Its remove control excludes answers without discarding them. Untouched recommendations show **+ add answers to N questions**, which opens answers for review. Message-side Send leaves other questions open without a partial-answer warning; sending answers without message text still requires two activations. Answer-side Send accepts untouched recommendations too. If some questions have no value or recommendation, the first activation warns and the second sends only the answered questions; edits disarm the warning, as does five seconds without confirmation. The warning stays visible on touch without requiring button focus. A delivered send completes only the unchanged questions actually sent. There is no separate summary or answer-page
pagination. Send failures retain the draft and expose retry and error details on
the Send control.

Editing an answer, or moving to another question, starts an answer session
keyed by session and source message. Like the message draft, it is shared by
every browser and device signed in to the dashboard: another device shows the
same answers, notes, handled state and "other" texts and opens the panel at the same question,
within about half a second. A partial send removes only the sent questions on every device;
unsent questions keep their drafts and source labels. The source session ends when its
last open question is sent; confirmed Discard ends the whole sequence. Scroll
position, whether the composer is expanded and focus stay per device.
Older question sets stay answerable, marked earlier, until dismissed or answered.
The browser also keeps the answer session in its storage, so closing the panel or
reloading preserves it and answers chosen while disconnected are sent on
reconnect. The browser retains at most 100 drafts and completion history for 100
sessions, with at most 100 dismissed question sets per session; blocked storage
falls back to an in-memory draft.
Questionless follow-up replies and user messages, including messages from the terminal,
never close offered unanswered questions. Sent numbered
answers in the expected `Q<n>: <choice>` format (with optional notes) render in the
transcript as an answer card. Unanswered rows read **(no answer)**; a free message after the answer block renders as Markdown below the card. Other pasted text shows its first three lines and a count of the remaining lines; expanding reveals the complete text. Short pastes need no expansion. A newer parsed
question set merges with every older set and edited draft into one sequence in
transcript order, with pending follow-ups placed directly after pending parents. If an
agent reuses a number across messages, only those outgoing answer lines include
an earlier/latest-message label to disambiguate them. Open questions retain their drafts until answered or discarded.
Merging preserves the section's open state, current question and input focus. The
title marks older questions with readable message labels, never raw message ids. Activating the question title reveals its own source, including
entries waiting in the e-ink new-message buffer. A newer-message notice warns that
the context may have moved on. One Send lists only the question numbers being answered;
confirmed Discard removes every source draft. Sending a free message (or a later user
message) keeps the offered questions answerable; every older set stays, marked
**earlier**, when the agent asks a newer one. All sent or discarded sources stay dismissed after reload,
while unsent drafts merge again from their per-message storage. Programmatic
focus of the composer and answer-note fields occurs only with a fine primary
pointer; touch users are not shown the keyboard until they choose a field.
Older questions without a retained
draft can always be answered by number in **Message agent**.

Malformed question blocks do not open a panel. The free-text composer remains
available, and a refused answer send keeps the draft and shows the reason just
like a free-text message.

## Install

The web dashboard comes with every JailBee install: its dependencies are part
of the package, and released wheels carry the built browser app. The old
`jailbee[web]` extra still installs, and adds nothing.

From a source checkout the browser app must be built (needs Node.js 22.22+ or
24.15+, and npm) before the package is installed. `make install` builds it
when npm is available, and `make install-web` fails without npm instead:

```bash
make install-web                    # builds frontend/, then installs
make web && uv sync                 # editable checkout: build once, in place
```

Without the built app, `jb remote web serve` exits with a message saying so.

The app entry point is served without caching and hashed assets are immutable.
Long-lived clients compare their build id with the server's WebSocket hello; on a
mismatch they reload, subject to the reload guard. A composer draft or answer
session not yet stored by the server (or, while disconnected, by browser
storage) defers the reload and shows a quiet update notice until the draft is
sent or cleared. This also detects development installs that replace built assets
without changing the package version. The build id arrives only in the hello, so an
open tab picks up a new build on its next connection or reconnection, such as
when the web server restarts; a tab that stays connected to the old server keeps
its build until then.

## Testing from a checkout

Run `make web-test` for the browser app's Vitest suite and `make web-e2e` to
build the app and exercise the real server in the system Chrome. The latter
installs the separate `e2e` dependency group; it needs Node.js, npm and Chrome,
but no Incus or live agent. Browser tests stay outside the ordinary pytest
suite. Failed browser tests retain Playwright traces and screenshots under
`_build/e2e-results/`. `make web-e2e-full` also compares the `/ui` gallery
against committed screenshots; `make web-e2e` is the everyday tier without
those comparisons. For a single change, run the related cases when you can
identify them, otherwise run the everyday tier. The everyday tier also gates
merged batches with changed web inputs. The full tier runs in CI and before
a [release with changed web inputs](releasing.md#cutting-a-release); the
"Tiers" section of `tests_e2e/README.md` in your checkout has the details.
For intended design changes, run `make web-e2e-snapshots`, review
the PNG diff and commit the references; see "Gallery screenshot references"
in `tests_e2e/README.md` of your checkout.

Before changing the browser app's look, read `frontend/DESIGN.md` in your
checkout: which UI primitive to use, the design token families, the e-ink
rules, and how to add a primitive.

The **Web dashboard** GitHub Actions workflow runs `make web-test` and
`make web-e2e-full` for pull requests and pushes to `main` or `dev` that
match the [workflow's path filters](https://github.com/VRTFinland/jailbee/blob/main/.github/workflows/web.yml).
It can also be started with
`workflow_dispatch`. It uses the runner's Chrome and uploads browser failure
evidence as the `web-e2e-failure` artifact. Unrelated changes do not trigger
this workflow; the ordinary CI gate stays separate.

### Sweeping your own sessions

`make web-e2e-sweep CLAUDE_HOME=<path>` (default `~/.claude`) renders every
session and subagent of a Claude home through the same test server and Chrome,
and writes a Markdown report under `.local/web-e2e-sweep/`. It reads the home
only, commits nothing and never runs in CI. The report starts with a summary
line and the unknown entry types across the home, then lists each session with
a finding: load errors, JS errors, CSP violations, renders slower than
`SWEEP_SLOW_MS` (default 2000) and entry types the transcript reader neither
renders nor knowingly skips, each with its first line in the file. Clean
sessions are only counted. Unlike the browser tests, the sweep records browser
errors in the report (`BrowserErrors.drain`) instead of failing on them. The
Makefile's comment on the target describes the
format in full.

### Writing browser tests

Each test's `server` has a fresh database and rate limits. `logged_in` performs
a real PIN login against that test's server (including a fixture override),
so logout and revocation cannot invalidate another test's token.

The security-key tests use Chrome's virtual WebAuthn authenticator, with no
physical key needed. `make_server(setup=True)` serves the real registration-only
`create_setup_app(SetupDeps)`: the dashboard itself has no setup API. Stopping
that server and calling `start()` serves `create_app(WebDeps)` at the same
origin over the same database. Tests register at `http://localhost` (a secure
WebAuthn context with a domain RP ID), log in with the key, and check that a
removed key is visibly refused. Console, page and CSP checks stay enabled.

The automatic `browser_errors` collector watches all pages and popups in
function-scoped contexts created through the synchronous Playwright API:
`browser.new_context()` and `browser.new_page()`, including on a second
launched browser. Close these pages/contexts in the test or its function-scoped
fixture teardown; closing them first settles pending reports. Creation from
module/session-scoped fixtures fails loudly rather than sharing a collector
between tests. `launch_persistent_context()` is rejected before launch; use
`browser.new_context()` instead. `page.set_content()` is also rejected: it
replaces the document without running init scripts and removes CSP listeners;
use `page.goto()` to navigate. The harness supports the sync API, not async
Playwright or direct Playwright internals.

It checks at the end of the test body and again at teardown after settling
pending browser events. Declare only intentional errors, by category, for
example:

```python
browser_errors.expect("console", "intentional message")
browser_errors.expect("page", re.compile(r"Error: exact message"), times=2)
browser_errors.expect("csp", "script-src", at_least=1)
```

Strings match literal substrings; compiled regexes must match the whole
message. Each declaration consumes one distinct hit by default; `times` sets
an exact count, while `at_least` sets a minimum with no upper limit. Overlapping
patterns are matched jointly, not greedily in declaration or arrival order.
Extra hits and unmet expectations fail the test.

The restart test in `tests_e2e/test_front_page_live.py` deliberately waits for a
refused WebSocket reconnect. It
allows only `WebSocket connection to 'ws://127.0.0.1:<server-port>/api/ws'
failed: Error in connection establishment: net::ERR_CONNECTION_REFUSED`,
matched as a whole message for that server's actual port. No other connection
failure shapes are excused, and ordinary tests do not suppress reconnect errors.
A failed stop is reported directly; the test starts the server again only
once stopping and observing the expected reconnect have succeeded.

`tests_e2e/test_sessions.py` exercises the hand-written fixture sessions at
both desktop and phone widths: repository/container lists, Markdown and code,
folded tools, subagent navigation, thinking settings, live appends and
restart catch-up without lost or duplicated replies. Reuse
`tests_e2e.sessions.open_session(page)` from a session list and
`append_entry(server, path, text)` to write a fixture entry and fire its fake
watch. Copy the fixture home to a temporary directory before appending; with
the server stopped the helper only writes, leaving reconnect to catch up.

`tests_e2e/test_display.py` covers visible themes and font sizes after a reload,
e-ink page turns, held transcript messages and manual snapshot refresh. It also
walks the front page, repository, container, transcript and settings at phone
width in both display profiles, and checks the linked PWA manifest and decoded
icons through the real server.

`test_front_page_live.py` covers snapshot additions, changes and removals without
navigation; phase labels and computed monochrome edges in the e-ink theme;
the connecting notice during downtime; and current state after a real server
restart. Its protocol-upgrade test forwards traffic to the real server but
rewrites the reconnect's auth version to simulate an outdated tab. The real
server's 4002 rejection must trigger one document reload and a fresh connection,
then render a subsequent state push before the reload count is checked.
`test_protocol_reload.py` keeps the client stale across that reload: a tab
reloads automatically at most once within a minute, then shows
"This page is out of date; reload" with a manual Reload button. If session
storage is unavailable, it offers manual reload immediately rather than risk
a loop. A connection that authenticates ends that window, so a later
server upgrade reloads again; the banner sits above a view's sticky header,
never over it.

`tests_e2e/test_corpus.py` walks the recorded corpus
(`tests/fixtures/transcripts/claude-corpus`, re-recorded with `make web-corpus`)
as the agent home of repository `toy`: every session opens from the list, every
tool call folds and expands, every subagent link opens its transcript and
thinking follows the setting. It parametrises over `corpus.json`, so a
re-recorded session is covered without editing the tests, and asserts content
only on the markers the recorder's prompts guarantee. Re-record it when Claude
Code's transcript format changes: `make web-corpus` needs a logged-in `claude`,
spends a little (haiku) quota on a throwaway toy repository, and refuses output
that still holds a host, account or credential. Review the diff before
committing it.

## Run it

```bash
jb serve                            # alias of `jb remote web serve`
jb remote web serve --port 8919     # one-run overrides: --listen, --port
```

`serve` stays in the foreground and prints the URL and a one-time login PIN
to stdout. Under the systemd service that output goes to the user journal, so
anyone who can read that journal (for example members of `systemd-journal` or
`adm`) can read the current PIN; turn PIN login off with
`jb remote web auth pin off` once a TOTP key exists.
The default address is `127.0.0.1:8910`. The flags apply to that run only and
are never written to `global.yaml`.

For a permanent service use the systemd user unit:

```bash
jb remote web enable                # install, enable and start jailbee-web.service
jb remote web status                # unit state and address
jb remote web open                  # open the browser already logged in
jb remote web disable
```

The service exits and is restarted by systemd when the installed JailBee
version changes, so an upgrade needs no manual restart.

Actions started from the browser run as you, with the web server's own
environment — the same as actions from the terminal dashboard, plus the
remote-session markers. With `jb serve` that is the shell you started it from.
A systemd user service starts with a minimal `PATH`, so `enable` records the
`PATH` of the shell you run it from in the unit; re-run `jb remote web enable`
after changing your `PATH` (a changed unit restarts a running server). Other
variables come from the systemd user manager: if a browser-started
`jb pr push` cannot reach your SSH agent, check `systemctl --user
show-environment` and add the variable with `systemctl --user
import-environment SSH_AUTH_SOCK` (or an `environment.d` file, which also
survives a reboot), then restart the service.

A dashboard action has no terminal, so git never asks for a username or
password there: a push that needs one fails at once and says so. Set up a
credential helper (`gh auth setup-git` for GitHub over HTTPS) or an SSH remote
with a loaded key, or run the push from a terminal.

`open` creates a one-time link that logs that browser in without a PIN. It is
the easy way to use the dashboard locally without turning authentication off.
The link is valid for 60 seconds and works once, for whoever presents it
first. It reaches the browser on its command line, where other accounts on the
same host can read it, so `open` assumes a single-user host. That is JailBee's
own assumption: driving Incus takes `incus-admin` membership, which is
equivalent to root, so other people with shells on the host are not a
boundary the dashboard defends. On a host shared with untrusted accounts, log
in with a PIN, TOTP or a security key instead.

## Logging in

Every request needs a login unless authentication is disabled (below). Methods
can be combined:

| Method | Set up with | Notes |
|---|---|---|
| PIN | on by default | A new one-time PIN is printed by `serve` (to the journal under systemd). `jb remote web auth pin off` refuses PIN logins; at least one TOTP key must exist first. |
| TOTP | `jb remote web auth totp add [--name NAME]` | Prints the secret and a QR code for an authenticator app. `totp ls` and `totp rm` manage keys. |
| FIDO2 security key or passkey | `jb remote web auth fido2 setup` | See below. `fido2 ls` and `fido2 rm` manage keys. |
| One-time link | `jb remote web open` | Single use, valid 60 seconds; assumes a single-user host (see above). |

A successful login gives the browser a session that slides for 30 days. The
login page asks for nothing but the secret: the server names the session after
the browser's User-Agent ("Firefox on Linux", "Safari on iPhone", "Chrome on
Android", or "Browser" when it recognises none). The name shows in the header,
in `jb remote web auth sessions ls` and in the audit log; rename the current
session under **Settings → This session** (`PUT /api/session`, audited as a
`rename` event, recording the old and new name). Older clients may still send a
`device_name`, which is kept. A name is 1-100 characters after trimming and may
not contain control or format characters (the server answers 422); the CLI also
prints any such character escaped.
PIN and TOTP attempts are limited to five a minute, and after five failures
in a row each further failure doubles the wait before the next attempt:
2 seconds after the fifth, 4 after the sixth, up to 30 minutes. A successful login by any method (PIN, TOTP, security key or link) resets
every method's wait. The waits are global, not per source, so an attacker who
reaches the login can keep both the PIN and TOTP at the 30-minute cap with a
few requests an hour, and the owner's own PIN or TOTP attempts are refused
until that lifts. The ways in that the waits do not touch are a security key,
`jb remote web open` (a localhost link, for example over SSH) and restarting
`serve`, which clears the waits; any successful login lifts the PIN and TOTP
waits at once. Links and security keys are not limited. An attempt during the
wait is refused unchecked with HTTP 429 and a `Retry-After` header; the login
page shows that remaining wait in seconds below a minute, otherwise in minutes
rounded up. It buys no guess, and an attempt
still being checked holds back a parallel one. An
owner who mistypes up to four times waits not at all, a fifth or sixth time a
few seconds. The waits are kept in memory, so a restart of `serve` clears
them; under systemd that happens only on an upgrade or a crash, nothing a
remote client can trigger.

A successful PIN login resets the count, which gives a patient attacker a
fresh run: an owner who logs in by PIN daily gives them about 30 % more
guesses a month than the table below.

Each wrong guess is spent: a wrong PIN is replaced by a new one, and a TOTP
code changes every 30 seconds, so every guess has the same small chance. At
the 30-minute cap an attacker who can reach the login gets about 1,450
guesses a month per method and can expect:

| Method on | One guess hits | Even odds after | Within 30 days |
|---|---|---|---|
| PIN (6 digits) | 1 in 1,000,000 | about 40 years | about 0.15 % |
| TOTP, one key | 3 in 1,000,000 (codes ±30 s accepted) | about 13 years | about 0.44 % |
| PIN and TOTP together | both waits run side by side | about 10 years | about 0.58 % |

Without the backoff, five guesses a minute gave even odds in about 32 days
for TOTP and 96 days for the PIN.

Each extra TOTP key adds another three codes to hit. The PIN is printed anew
after every failed attempt, and failed logins show in `jb remote web auth log`
and the journal, so a guessing run is visible long before it is likely to
succeed, but only if someone looks. For a dashboard reachable from the
internet, log in with FIDO2 security keys and turn the PIN off, or better,
do not expose the server at all and reach it over an SSH tunnel or a VPN.

```bash
jb remote web auth status           # methods on, devices logged in
jb remote web auth sessions ls      # logged-in devices, with a screen-lock column (lock off / lock on · 10 minutes idle)
jb remote web auth sessions revoke ID
jb remote web auth log [-n 50]      # logins, failures, backoffs, logouts, revocations, renames
```

Revoking a session refuses the device's next request and closes its open live
view.

Each lengthening of a PIN or TOTP wait is logged once as a `backoff` entry;
refused attempts during a wait go to the journal only, so a flood of them
cannot churn the audit log. The audit log keeps the newest 1000 entries.
Failed one-time-link and FIDO2
logins, which no attempt limit throttles, are kept apart (the newest 100), so
a flood of them cannot push earlier PIN or TOTP failures out of the log.
Agent-message entries have their own retention budget too, so chat cannot evict
login, revocation or security-key events.

Logins, TOTP secrets and sessions live in the JailBee state database
(`~/.local/state/jailbee/state.sqlite`). Its directory is kept `0700` and the
database `0600` (each JailBee process tightens them when it first opens
the database), so other local users cannot read
the TOTP secrets. This is defence in depth: JailBee assumes a single-user
host (see `open` above).

### Screen lock

A login lasts 30 days, so an unattended device that is still logged in gives
whoever picks it up the whole dashboard. **Settings → Screen lock** sets a PIN
(4-12 digits, entered twice) for the session of the device you are on, and an
idle time of 1, 5, 10 (default), 30 or 60 minutes. The lock is enforced by the
server, not just drawn over the page:

- The session locks when nobody has used the dashboard on that device for the
  idle time, or at once with **Lock now** (in Settings, and in Quick settings
  while the session has a lock). Only pointer, keyboard, scroll and touch input
  counts as use; the live connection, polling and background fetches do not.
  Reloading the page does not lock it.
- While locked, every API request except unlock, log out and lock status is
  refused with HTTP 423, open live views receive a `locked` message and then
  nothing until the session is unlocked, and push notifications to the device
  show no notice content (title "JailBee: new notification", no body, no link).
  Cache-cooling pushes still carry an encrypted expiry so the worker can discard
  late warnings without showing that timestamp. The browser drops all dashboard
  data and shows a lock screen with the device name and a PIN field. Unlocking
  in one tab unlocks every tab of the browser
  and restores the dashboard without a reconnect.
- A wrong PIN shows how many attempts remain; from the second wrong PIN the
  server makes the next attempt wait (2, 4, 8 seconds, up to a minute). The
  fifth wrong PIN in a row logs the device out: the session is revoked, the
  login page says why, and the audit log records a `lock_revoke` entry. The
  count survives a restart of `serve`; the wait does not.
- Changing the PIN or idle time (**Change…**) and removing the lock
  (**Remove lock…**) both ask for the current PIN, and wrong entries there
  count toward the same five.

The lock belongs to one session: other devices are unaffected. The PIN is
stored only as a salted scrypt hash on the session in the state database,
never in the browser. `jb remote web auth sessions ls` shows which sessions
have a lock; a forgotten PIN is recovered by revoking the session there (which
removes its lock) and logging in again. With authentication disabled there is
no lock and Settings does not offer one.

### FIDO2 setup mode

A security key works only for the domain it was registered at, and the domain
is taken from the browser's `Origin` header. Registration therefore has to
happen through the same HTTPS address you will log in at. `fido2 setup` runs a
temporary server that serves a registration page instead of the dashboard
(stop the dashboard first if it uses that port; `--listen` and `--port`
apply). During setup, open the dashboard's root URL in a fresh browser tab.
An already-open tab switches to the setup view by itself, even with a saved
session or a bookmarked login route: a signed-in page when its live connection
reconnects (the setup server closes it with code 4003), a login page within a
few seconds while visible or when brought back to the foreground. Enter the printed
**setup PIN** on that page and register the key, then press Ctrl-C and start the
dashboard again; the open setup view notices that (it polls within a few
seconds while visible) and moves to the login page without a reload. A server that is not accepting logins is reported as unavailable,
not as a wrong PIN. The setup PIN keeps only the five-a-minute limit, without
the backoff: setup mode runs only while you register a key, so do not leave it
running.

### Authentication disabled

```yaml
# ~/.config/jailbee/global.yaml
remote:
  web:
    auth:
      enabled: false
```

With `auth.enabled: false` the server serves everything without a login. It
refuses to bind a non-loopback address unless
`remote.web.auth.allow_unauthenticated_remote: true` is also set, because then
anyone who can reach the port sees the dashboard. Without that opt-in the
server also answers only requests whose `Host` header is `localhost`, a
loopback address or the `listen` address, so a web page cannot reach the
dashboard by pointing its own domain at `127.0.0.1` (DNS rebinding).
State-changing HTTP requests also reject foreign origins, including when login
is disabled, so a page on another site cannot send agent messages through the
local browser. Non-browser clients without an Origin header remain supported.
Authentication is never
skipped based on where a request comes from; see
[Web dashboard authentication](security.md#web-dashboard-authentication).

## Configuration

`remote.web` lives in the host-global `global.yaml`; the full reference is
[`remote.web`](config.md#remoteweb).

```yaml
remote:
  web:
    listen: 127.0.0.1               # IP address to bind
    port: 8910
    auth:
      enabled: true
      allow_unauthenticated_remote: false
    excluded_repos: []              # repos the web never shows, by container_prefix
```

Everything else under `remote.web` is the shared
[remote policy](security.md#remote-policy), with the same defaults as
`remote.ssh`: commands `full` and orchestration `ssh`. With
`auth.enabled: false` those default to off (commands `disabled`, orchestration
`off`, so chat is off too) unless set explicitly; see
[Security](security.md#web-dashboard-authentication).

## Themes and display profile

Open **Quick settings** from the **⋮** menu at the right edge of the title bar on any page.
Theme, scale and **Settings** buttons start the menu, followed by
the compact quota rows without a heading and then the notifications (see
[Run actions](#run-actions) for the grouped list, its row controls and the archive). The Settings button's tooltip
is **Settings · F2** and opens the existing Settings overlay. There are no inline
container commands and no container card: a container's actions live in the
breadcrumb and its card menus. **Keyboard shortcuts** and **Lock now** remain in the logo's Global menu.
The compact quota block lists every visible Claude and codex account on
one line each. The 5h and 7d usage bars share columns and show their figures
inside the bars. Account labels appear only when that agent has more than one
login. A window at 90% or above keeps a visible High label. The current
context's accounts come first and are highlighted; on a repository route these
are the accounts used by its containers. Labels use the email local part, adding
the domain and organisation prefix only to disambiguate within an agent; truncated
labels retain the full identifier in a tooltip. Missing or expired windows remain
unknown. Select an account to open Accounts, whose detailed quota rows are unchanged. In the transcript reader,
the bar shows context usage beside the quota figures and underlined runner
label. Hover or focus the context figure for context, activity and cache details;
the tooltip opens near the pointer when hovering. Hover, focus or tap the quota
figures to see the account breakdown, including reset times, even when the runner
label is hidden. The account verified for this live session comes first and is
highlighted, even if other sessions in the same container use a different
runner. Missing, ambiguous or stale session evidence and missing or expired
windows leave the strip unknown; the other visible accounts stay in the
breakdown. Cached values show while a spinner marks an on-demand refresh.
A request error leaves the previous values in place; a successful refresh
removes readings it can no longer verify, including after a proxy login changes.
Periodic gathers only reuse cached ChatGPT windows for the current login;
they never send completion requests. The runner label's own tooltip shows the
agent, profile and full model id when known.
In the transcript reader, the session breadcrumb lists sessions in the current container.
Select a row to open its transcript. The **Recent sessions** submenu lists every
live session except the current one, with a state dot, title and container name.
Recently opened sessions come first; never-opened sessions follow by activity.
Opening history stays in this browser only; blocked storage still allows the
activity-based list.

**Jump to** opens a submenu with Start, Latest answer, End and user
prompts. A back row or Escape returns to the session actions when opened
from the breadcrumb; Escape then closes it. The reader's **j** shortcut opens Jump to directly.
Closing resets the menu. Normal displays scroll long menus; e-ink pages each view
with whole-row pages, up/down buttons, PageUp/PageDown and **n**/**m**.

Font sizes, content width, interface scale, theme, follow, show thinking, agent context,
device name and log out live in Settings. Theme **Auto** follows the device's
colour scheme, including changes while the page is open. JailBee is the only palette.
**E-ink mode** enables the monochrome theme and e-ink display profile together
(page turns without animation, including hardware PageUp/PageDown keys). While
on, the theme choice is hidden; switching it off restores the previous theme. Settings also shows the key
and code of the last key pressed (kept in memory only) so a device's hardware
buttons can be checked. Interface scale applies
to the whole UI independently of the existing text-size settings, with text inputs
kept at an effective minimum of 16px on coarse pointers. Quick settings also offers
one-tap theme cycling (Auto, Light, Dark) and smaller/larger scale
controls; E-ink mode remains selectable only in Settings. **Content width** is a
50-120 character slider in steps of five, with Full width at its far end (80 characters
by default). It sets the transcript, composer, answer panel and file Markdown width,
including maximized file readers. Source code remains full-width. **Horizontal position**
moves the transcript, composer and answer panel together from left (0%) to right
(100%) without changing their width; it defaults to 50%. Full width disables the
control while retaining its browser-local preference. These settings change live.

The per-device **Container card in conversations** switch is on by default. The
card floats at the top right of the transcript, including at Full width. Click
its surface or agent pill to choose another of the container's sessions, with
the current one marked; the name opens the container and the three-dot button
its actions. The **Minimize card** button beside it leaves only the container's
name, the state of its agents and the menu; click the name to restore the card.
The menu has the same two actions. Drag either form by any part to
move it, which never opens that part; on touchscreens, hold briefly before dragging. It snaps near edges
and corners. **Reset card position** in the card menu returns it to the upper
right. Phones start minimized; the browser remembers placement and collapse state
separately for phone and larger layouts. A growing composer or answer panel
constrains the card temporarily without changing its saved placement.
**Container card opacity** adjusts the idle card from 30% to 100% (85% by default).
The card is opaque on hover, during use or with its menu open; e-ink and forced colours stay opaque.
When the card is turned off or there is not enough room above the composer,
**Container actions for …** in the title bar opens the same container actions.
The card returns with its saved position and collapse state when space allows.
An unknown container has no card.

Existing
named widths migrate to character widths. The dashboard keeps its own width. The desktop default scale is
90% for a fine primary pointer and 100% for a coarse pointer; a saved choice wins.
Follow edits the preference for the current display profile: on by default for
normal displays, opt-in for e-ink.

**Settings** opens a drawer on wide screens or a bottom sheet on phones without
leaving the current view. Close it with ×, Escape or browser Back; the transcript
and live follow remain in place. A direct `/settings` link still opens the settings
page. Settings include display profile and the login session's name.
Both surfaces edit one live settings store; display choices need no Save and are
stored in per-device localStorage (in memory when storage is blocked). Existing
container filter preferences are preserved. The desktop drawer has medium corners,
a quiet open-edge border and a level-2 shadow; e-ink uses a hairline and no shadow.
The phone bottom sheet is unchanged. Escape, the icon, or a click outside the quick
menu closes it and returns focus to the icon. Navigation closes it without returning
focus to the icon. Tab stays inside the open popover. Entering a submenu focuses
its first row; going back restores focus to its originating row.

**Diff preview** controls Edit, MultiEdit and Write calls in transcripts. The default
opens ten diff lines, excluding the file heading; choose Collapsed, 5, 10, 15, 20,
40 or All in Settings. A counted control reveals remaining lines and Show less folds
them again. Collapsed calls load their content when opened. Server-side truncation is
reported separately and cannot be undone by the preview control.

**Agent context** controls the agent's own wrapper records in a transcript:
task notifications, system reminders (including the ones Claude Code appends to
the end of a tool result; a tag elsewhere in the output is the tool's own text), command output and shell input/output.
*Hidden* (the default) sends none of them, so they cost neither bandwidth nor
page weight. *Collapsed* sends a one-line label (for example "Task
notification" or "Shell: ls") and loads the content from the server only when
you expand it. *Shown* sends and displays everything. A slash command you typed
(`/model`, `/clear`) and an interruption notice ("Request interrupted by user")
always appear as a one-line label, in every mode. Changing
the setting reloads the open transcript. The choice is a `meta=hidden|collapsed|shown`
query parameter on the session and subagent endpoints and a `meta` field on the
live `subscribe` message; a withheld record's content is served by
`GET /api/repos/{prefix}/sessions/{agent}/{session_id}/entries/{entry_id}`
(also under `.../subagents/{agent_id}/`). A whole wrapper record keeps its entry
id; context split off another entry (wrappers before a typed prompt, reminders
after a tool result) is a separate record with the id `<entry id>:meta`. A live
read whose records are all hidden still sends an `append`, with no entries and
the new offset.

The display profile **E-ink** is for e-paper readers and slow-refresh
screens: no animation, content moves in page turns instead of scrolling, live
visible transcript entries are held behind the title-bar down arrow's count badge
until you tap it, revealing them and moving to the end. **Follow new messages on e-ink** in Settings opts into automatic follow at
the transcript's end, using the pager's last content page rather than continuous
scrolling. It is off by default and remembered on this device. The front page refreshes every
minute, or immediately when you tap **Refresh**.

Opening, navigating to or reloading a session transcript starts at the bottom
(the last page on e-ink), unless an answer set is visible: then it shows the current
question. An explicit message anchor takes precedence.

A transcript loads its latest entries first. Older entries load as you scroll
towards the top, keeping the entry you were reading in place; on e-ink, and as
a fallback, **Show earlier entries** at the top loads the previous page. Jump
to lists every prompt of the session, and Start, Latest answer, a prompt or a
message anchor load back as far as they need. Thinking text and tool-call
inputs are fetched when you open them. On the wire, the session and subagent
endpoints return the tail page with a `start` cursor and the session's
`prompts`; `before=<start>` (with optional `limit` and `until=<entry id>`)
returns older pages, and the `entries/{entry_id}` endpoint above also serves a
thinking block's text and a tool call's arguments.
Verified user-facing progress updates appear as assistant prose regardless of
Show thinking; ordinary thinking remains governed by that setting.
After opening, the usual follow behaviour applies: new messages stay in view at
the end without pulling the reader down when they have scrolled up.

Session transcripts keep their title in a compact sticky breadcrumb bar while you
read. The title tooltip shows the agent, all models and session ID. Breadcrumb
segments share shrinking space evenly and ellipsize; the current title stays bold.
Breadcrumb links return to the repository or parent session.
A thin context-usage bar sits under the title bar for the open session, not a
container's latest session. It updates live, uses the same Warn, Optimize and
Pressure readings as the card context metric, and shows tokens, window, percentage
and the reason on hover, focus or tap. An unknown window shows the size and the
word without a fill (`320k / ? Optimize`); absent usage shows a dash. E-ink uses
black fill and keeps the word.

A down-arrow icon in the title bar shows the follow state without covering the
transcript. It is quiet at the end while following, highlighted when the end is
off-screen, and carries a count badge for unseen or held-back messages. Activating
it always reveals pending entries, scrolls to the end and resumes follow.
Scrolling up stops follow; reaching the end by hand restores it. Keyboard scrolling
and multi-frame touch or trackpad gestures follow the same rule. Blank jump-alignment
space is not unread content and is cleared on send or return to the end.
**Latest answer** remains available in **Jump to…**. In Settings, **Reader motion**
chooses Off, Fast (the default), Normal or Slow for nearby transcript jumps and
live follow. As new content arrives, follow moves to the latest transcript end
without restarting the animation. Longer moves are immediate. Reduced motion
and e-ink always disable the animation without changing the saved preference;
manual scrolling interrupts it.

The title bar also shows the live agent session's state as an icon-only chip;
its tooltip and accessible name retain the state words. Other status chips keep
their words. Working pulses gently except with the e-ink profile or reduced
motion. Past sessions have no live-state chip.

A truncated title retains its accessible heading name.
Page turns reserve the header, bottom controls and device safe-area inset, even
on short landscape screens. A partial keyboard or system scroll stays on its
current page so Next never skips unread text. Answer jumps start a new page at
the reply, with subsequent page turns continuing from there; end jumps stop on
the last content page, not in the blank space reserved for short answer jumps.

E-ink paging uses the left and right margin tap zones and the n/m keys, without
side or bar page buttons. Controls respect the device safe-area inset.
At viewport widths of at least 600 px, a compact **N / M** indicator in the title
bar opens **Jump to…**; narrower screens omit the counter. **Page step** selects
100, 90, 75, 66 or 50 percent of the readable height, and a turn up moves by the
same amount as a turn down. A partial step marks the previous page edge with a
hairline in both directions: after a turn down where the old bottom edge now
is, after a turn up where the old top edge now is. The guide stays put until the
next page turn or scroll. A new answer or message appended while you follow the
end ends with the latest content at the bottom of the readable area.

**Jump to** in the menu, the page counter or the `j` key opens the quick menu's
Jump to submenu, with user prompts and Start, Latest answer and End. There is no
separate Jump dialog. Reading positions are not remembered. The title bar is always
visible; the **Show title bar** preference has been removed. There is no separate
floating jump control. The context and prompt-cache strip sits on the top edge of
the bottom panel, also while the composer is collapsed and in subagent views.
When identified Claude subagents are active, a static ring surrounds the activity
indicator; the tooltip and accessible name give their count. The core alone pulses
while the main agent is working. Open the indicator for a compact list of running
work with its type, task and elapsed time. **Completed (N)** expands work that
finished this turn. A subagent row opens its live transcript. Escape or an
outside click closes the list.

While Claude shell work runs, a dashed ring sits outside the subagent ring: a
`run_in_background` Bash command (also one moved to the background when it hit
its timeout), a Monitor, or a foreground Bash command still waiting for its
result. The ring also shows for the `shell` agent state, so a session waiting on
a background job no longer looks idle; the tooltip then says "shell running".
Otherwise the tooltip and accessible name count subagents and shells
separately, for example "working · 3m · 2 subagents running · 1 shell running".
Selecting a shell reveals its tool call in the transcript without changing
reader settings. If the call isn't available, the row expands inline to show
the command, status, duration and exit code when known.
The list comes from the transcript's start, result,
task-notification and TaskStop records; a Monitor event does not end a monitor,
but its expiry notice does, and so does passing its timeout. Shells that a
resumed session reports as left over from the previous process are listed as
killed. An exited session lists only finished shells.

This list is not the terminal's estimate of recently written subagent files.
It requires an Agent/Task call linked to a readable child transcript and uses
recorded launch, result and task-notification events. A recognized turn-end
count of zero rules out earlier pending background agents but does not tell
when they finished; a positive count cannot say *which* agents are pending.
If a transcript omits notification provenance (for example, in a sanitized
export), prompt text alone cannot mark an agent finished. An attributed session
is also considered exited when its recorded owner is running, agent-state and
process reads succeeded, and no live mark exists. Within one follow, uncertain
or ambiguous snapshots preserve a confirmed exit until the session is live again.

## Install as an app

The dashboard serves a web app manifest, so a browser can install it
("Install" or "Add to Home screen") and open it in its own window on a phone
or desktop. Installing needs the page to be served over HTTPS or from
`localhost`.

## Behind a reverse proxy

The server is meant to sit at the **root of a domain** (`https://jb.example.com/`),
not under a path prefix. Put TLS and the public name in the proxy and keep
`remote.web.listen` on `127.0.0.1`. The proxy must

- upgrade WebSocket connections for `/api/ws` (the live view depends on it),
- pass the original `Host` and `Origin` headers (FIDO2 derives its domain from
  them, and a WebSocket whose `Origin` does not match `Host` is refused),
- keep the connection open long enough for a live view,
- accept request bodies as large as
  [`remote.web.uploads.max_request_mib`](config.md#remoteweb) (1024 MiB by
  default). nginx refuses bodies over 1 MiB unless `client_max_body_size` is
  raised, so an attached screenshot fails with "Request Entity Too Large"
  before it reaches the server,
- wait long enough for the answer to an upload. The server answers once it has
  written the files into the container, which it allows 30 seconds per file plus
  one second per MiB, after any uploads ahead of it. nginx gives up after 60
  seconds of silence unless
  `proxy_read_timeout` is raised, although the message may still be delivered.

```nginx
server {
    listen 443 ssl;
    server_name jb.example.com;
    # ssl_certificate / ssl_certificate_key ...
    client_max_body_size 1024m;  # match remote.web.uploads.max_request_mib

    location / {
        proxy_pass http://127.0.0.1:8910;
        proxy_set_header Host $host;
        proxy_set_header Origin $http_origin;
        proxy_read_timeout 1h;   # covers writing an upload into the container
        # Optional: pass uploads on as they arrive instead of storing each one
        # on the proxy's disk first.
        proxy_request_buffering off;
    }

    location /api/ws {
        proxy_pass http://127.0.0.1:8910;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header Origin $http_origin;
        proxy_read_timeout 1h;
    }
}
```

JailBee does not change an existing proxy: after an upgrade that raises the
defaults, or after raising a limit yourself, raise `client_max_body_size` and
`proxy_read_timeout` there by hand and reload it. Changes to `remote.web` need a
restart of the web server. Downloads need no extra setting: nginx's default
response buffering only means that a slow client's download may occupy up to 1 GiB
of the proxy's temporary disk space (`proxy_max_temp_file_size 0` turns that off).

Every response carries a `Content-Security-Policy` (`default-src 'self'`,
`frame-ancestors 'none'`, no inline scripts or styles), `X-Frame-Options: DENY`,
`X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. A proxy
that adds its own security headers should not loosen these; the dashboard
cannot be embedded in another page.

Keep authentication on behind a proxy. Every request the server sees comes
from the proxy, which is why [source addresses are never trusted](security.md#web-dashboard-authentication).
An SSH tunnel (`ssh -L 8910:127.0.0.1:8910 host`) works the same way.

The compact title bar keeps every breadcrumb level. Repository, container and
session triggers have icons; on phones the repository and session triggers show
only their icons, while the container keeps its short name. Repository and container
popups start with **Open repository view** or **Open container view**. The container
popup then shows the current container's row, whose submenu holds the container's
card and actions (the popup has no action rows of its own). Family rows
precede **Other containers**: a child's **Orchestrator**, when available, and
an orchestrator's **Child containers**, including stopped children. The remaining
containers in the repository have their own submenus, with no row
repeated. Category headings across menus use the same style as the
logo menu. The repository popup starts with **Open repository view** and an
**Actions** submenu holding the repository actions under their section headings,
then lists every repository in the menu order under **Repositories**, marking the
current one. The logo lists Dashboard and global actions; on the front page, where
no repository crumb exists, it also lists all repositories under **Repositories**.
Neither list has a recent-repository cap or a More row. Action keys still work at
the top of the container and repository popups, although the actions sit behind a
card menu or the Actions submenu. A repository row
opens a submenu with **Open repository view**, all its containers as
rows in the menu order and **New container…**. Back or Escape returns to
the list; the whole popup scrolls within the viewport. A container with children has
**Child containers (N)** first in its card's menu; it opens the children's rows in
activity order. Selecting a row opens that child's action submenu. Session popups
put actions before siblings.
Escape or an outside press closes a top-level popup; inside a repository submenu,
Escape returns to the repository list first.

**Menu order.** Repositories and containers in the breadcrumb and logo menus
(Other containers included) are listed most recently used first by default. Use
is your own activity: opening a repository, container or session view in the
web dashboard, starting a dashboard action on a container or repository from
either dashboard, and attaching, opening a shell or a tmux session on a container
from the terminal dashboard. Commands run outside a dashboard are not recorded. It is
recorded on the host for your user, so the order is the same on every device and
survives a restart of the shared dashboard state. Repositories and containers
removed for good leave the record. **Settings → Menu order** chooses, per
browser, **Recently used** (the default), **Agent activity** (the most recent
agent session activity first) or **Name**; items without recorded use follow in
agent-activity order, then by name. The setting changes only these menus; list
views and the terminal dashboard keep their own order. Both orders come from
shared dashboard state, not frontend gathering.

On a wide screen with a fine pointer,
submenus open beside the parent row, flipping left if needed. Click, Enter or
Right opens them; hover only highlights a row and never opens or closes a submenu.
Left or Escape backs out one level. On narrow or touch screens a submenu replaces
the menu and shows a Back control with its path. Quick-access chips show short
titles while keeping their full tooltip and accessible names.

Container labels throughout both dashboards omit the repository prefix, retaining
aliases as `alias (short-name)`. The full Incus name remains in the card title's
tooltip and the container details; routes still use that full identity. The
container menu's **Sessions** view has the key `e`. The web repository menu's
**Remove repo…** runs `jailbee repo rm` through the same action runner and prompt
channel as the terminal dashboard, retaining the command's confirmation and
refusals. Cards retain their PR link and agent sessions, direct-action card
parts, and a three-dot menu with the same container actions as the container view;
following a link or choosing a command closes the enclosing popup. The container page shows its card and
extended details inline. In a transcript, the title tooltip shows the agent,
models and session ID.

Remote repository removal requires `remote.ssh.repo_remove: true` or
`remote.web.repo_remove: true` (both default to `false`) and command-policy
permission. Only visible repository prefixes are accepted; paths, `--force`,
`--purge`, and `--yes` are refused remotely. The command still asks for its own
confirmation. `repo ls` remains host-only.
