# Changelog

Each section is the difference between two released versions (the `v*` tags),
as a user upgrading between them sees it — not a log of the work. Changes that
were made and then corrected before ever being released appear only in their
final form. Maintainers: see [docs/releasing.md](docs/releasing.md#what-belongs-in-the-unreleased-section)
before editing `## Unreleased`.

## Unreleased

### Added

- Open Swap, Pool or Disk in the web host bar to see 12 hours of usage with a dashed capacity line, without container rankings.

- The web transcript reader adds a browser-local Compact mode and configurable edit previews ([#281](https://github.com/VRTFinland/jailbee/issues/281)). Edit previews show ten diff lines by default; Compact folds tools and visible thinking without changing the saved preview length. Expanded disclosures join their summary and body, and verified agent progress appears as assistant prose without enabling Show thinking. After a free-text send, newly requested answers can reopen the answer panel at the earliest unanswered question. The activity menu stays anchored to its indicator as the composer changes height.
- Web dashboard tabs identify the current view ([#281](https://github.com/VRTFinland/jailbee/issues/281)). The notification count, when nonzero, comes first, then the most specific label (such as a file, pasted image, attachment or subagent), its context and JailBee. Loading or locking never keeps a previous conversation's title.
- Open local HTML artifacts from a web transcript ([#281](https://github.com/VRTFinland/jailbee/issues/281)). `artifact:` links open a sandboxed preview with local styles, scripts, images and fonts; ordinary HTML links still open source. `jb artifact update` publishes a complete revision that open previews follow automatically. Turn off **Run scripts in HTML previews** to review without JavaScript. The file panel also opens linked pasted images and available sent attachments, and can open the same item in a new tab.
- The web transcript reader smooths nearby jumps and live follow ([#278](https://github.com/VRTFinland/jailbee/issues/278)). Live updates track the latest transcript end without restarting the animation, and manual scrolling interrupts it. Settings offers Off, Fast (default), Normal and Slow; reduced motion and e-ink keep movement instant.
- Change a live web session's model ([#276](https://github.com/VRTFinland/jailbee/issues/276)) from the context model control or a standalone `/model` command without restarting; the outcome is reported clearly, and known pending prompts can defer the change.
- The terminal dashboard's details panel can sit right of the table ([#268](https://github.com/VRTFinland/jailbee/issues/268)): `L` cycles its side between bottom (the default), right and auto, which picks right when the unscrolled table and the panel both fit the terminal. On the right the action menu opens at the top of the column above the details, and `+`/`-`/`=` and dragging the panel's left border change its width. The side and width persist with the other view settings.
- The web conversation reader keeps the current container's card and actions available even at Full width ([#275](https://github.com/VRTFinland/jailbee/issues/275)). The card starts expanded on larger screens and minimized on phones to the container's name, agent states and menu. A button on the card or its menu expands or minimizes it, and the card can be moved or dimmed (85% opacity while idle by default), with placement remembered per browser. Ctrl+K (Cmd+K on macOS) opens the active container's menu, even from the draft. A separate Horizontal position setting aligns the transcript, composer and answer panel without changing their text width. Dashboard cards stay at or below 26rem, open information on demand, and show one progress indicator per action.
- The web host bar's load popover draws the host load history ([#271](https://github.com/VRTFinland/jailbee/issues/271)): the 1-minute load average over the last 12 hours, with a dashed CPU-count reference line, local hour labels, gaps where no samples were collected, and a hover or arrow-key readout. The state service samples the load every 30 seconds while it runs, whether or not a dashboard is active, and keeps 24 hours in the host state database, so the history survives restarts.
- The web host bar's memory popover shows the last 12 hours of host memory use in GiB above current top consumers ([#277](https://github.com/VRTFinland/jailbee/issues/277)). It shows total capacity as a dashed reference and reports each sample's share of capacity at that time. The state service retains 24 hours of samples across restarts.
- Web menus share click, keyboard and dismissal behaviour ([#262](https://github.com/VRTFinland/jailbee/issues/262)).
  Container-card rows open action submenus with a pinned full card and keyboard-accessible link; Recent sessions
  lists other live sessions by opening history, then activity.
- The built-in LiteLLM `codex` profile now uses GPT-6.3 Astra for Fable and GPT-6.1 Terra at medium and low effort for Sonnet and Haiku. The `astra` route now points to GPT-6.3 Astra instead of GPT-6 Astra. Run `jailbee apply` to reconcile a running proxy and repo container model maps; run `jailbee litellm up` if the proxy is down or apply requests it. Explicit account bindings may need to include `terra-medium` and `terra-low`.
- Conversation reader refinements ([#258](https://github.com/VRTFinland/jailbee/issues/258)): pending questions follow transcript order, with pending follow-ups beside a parent in the same or an earlier message; user messages and agent-turn starts show local times aligned on the right, with an initial date divider, day changes and tool-call header times on hover; code blocks and tool output can be copied; turns without a model name are labelled Agent. Loading earlier transcript entries preserves the reader's position even when turn headers are present. Breadcrumb submenus open on click rather than hover, and the title-bar container button matches its neighbouring icon buttons.
- The web session activity indicator shows a static ring when subagents are running, with their count in its tooltip and accessible name, and opens a live list of running and recently finished subagents, with links to their transcripts. Interrupted rows with no known completion are dropped; foreground work ends at the next human message or turn end, and background work ends when no pending agents remain, consecutive complete group snapshots spanning at least five seconds have no live session mark, or the latest subagent transcript record (falling back to the session transcript), including an explicit resume, is over 24 hours old.
- The web session activity indicator also marks running Claude shells ([#269](https://github.com/VRTFinland/jailbee/issues/269)): a dashed ring outside the subagent ring while a background or timeout-backgrounded Bash command, a Monitor, or a foreground Bash command awaiting its result runs, and for the `shell` agent state, which no longer looks idle. Its tooltip counts subagents and shells. The compact menu puts running work first and folds finished work under Completed. Selecting a shell reveals its tool call, or shows the command, status, duration and known exit code if the call is unavailable. A Monitor ends on its expiry notice or timeout, and shells and subagents that a resumed session reports as orphaned end.
- Child context visibility and checkpoints ([#255](https://github.com/VRTFinland/jailbee/issues/255),
  [#256](https://github.com/VRTFinland/jailbee/issues/256)):
  `jailbee inbox children --json` reports context usage, and the orchestrator's
  inbox monitor alerts when a child reaches high context. The broker then asks
  the agent, a child or the orchestrator itself, for a checkpoint. The request
  tells a cost and speed threshold (a token count) from a nearly full window (a
  percentage), and states the usage, the effective action, the reply deadline and
  an id that the reply must name with `--request`. The agent sends a checkpoint,
  declines with a reason (`--kind decline`) and is asked again only after its
  context has grown by a step, or defers (`--kind defer`) and sends the
  checkpoint when it is ready. A window that becomes nearly full asks once more.
  - An accepted checkpoint allows one action, `fresh` (restart the agent) or
    `compact`, started within 60 seconds and only at the end of the turn that
    sent it. Newer work cancels it, and a compaction by someone else ends the
    request silently. `compact` keeps the session, may run beside background Bash
    commands and subagents on Claude Code 2.1.357 and later 2.1 releases (tested on
    2.1.357; later ones are trusted, not tested)
    ([#282](https://github.com/VRTFinland/jailbee/issues/282)), and is followed by
    a separate continuation with the checkpoint text once the compaction is
    confirmed, unless newer work has started. `fresh` still needs an idle agent.
    Neither touches a message that the user has typed but not sent: the action waits
    for an empty input box, and names the draft as the reason if it cannot start.
  - `orchestration.checkpoint` sets the actions (`action`, `self_action`) and
    their limits: `response_timeout` (10 minutes), `completion_timeout` (30
    minutes) and `max_attempts` (3). A missed reply, a cancelled checkpoint or an
    action that cannot start uses one attempt, and the next request follows with
    the reason. After the last attempt the next request waits until the context has
    grown by a step or dropped and risen again. `inbox send spawn` and `restart` accept `--checkpoint` for one
    child, and the web **Orchestration…** dialog edits an orchestrator's actions
    for children and for its own session.
  - Routine steps wake nobody. The orchestrator gets one final report when a
    child's attempts are used up or its action failed, whatever its wake filter
    is; the user gets a dashboard notification for the orchestrator's own failure
    and for a child that may be left waiting.
  - Negotiations survive a broker restart with their decisions, attempts and
    deadlines. A checkpoint that was not acted on is void and asked for again; a
    submitted compaction goes on, and an input or restart cut off by a crash is
    repeated at most once, only if nothing shows that it happened.
  - Both dashboards show the same decision as Warn (yellow), Optimize (orange) or
    Pressure (red), with the usage and the reason
    ([#283](https://github.com/VRTFinland/jailbee/issues/283)).
  - Orchestration skills describe checkpointing and how to keep child sessions lean.
- Web command feedback ([#251](https://github.com/VRTFinland/jailbee/issues/251),
  [#281](https://github.com/VRTFinland/jailbee/issues/281)): mutations run in the
  background, with a running toast in the initiating tab after one second.
  Bulk commands report one result and retain per-target logs. Questions still
  open when input is needed; Show diff, Job log and Autostart Status open their
  output directly. In both dashboards, PR actions say Create PR, Update PR with
  the number, or Push PR… when there is not enough evidence to tell.
  `pr.autofetch` also controls the background `gh pr list` and `gh repo view` lookups.
- Session restart and review ([#248](https://github.com/VRTFinland/jailbee/issues/248)):
  **Restart as…** in both dashboards and runner options on `jailbee agent restart`
  change the agent, profile or model tier in the existing pane, with a choice
  to continue the conversation or start fresh. Web transcripts show edit
  diffs by default, with a configurable preview for long changes.
- Web navigation ([#247](https://github.com/VRTFinland/jailbee/issues/247)):
  folders and files share one linked path header; step between visible sibling
  files with buttons, arrow keys or a swipe on an image. Container breadcrumb
  menus group orchestrators and children, and breadcrumb icons leave more room
  for the container name on phones. The title bar opens container actions with
  a compact summary. Breadcrumb cards open action submenus and mark the current
  container ([#252](https://github.com/VRTFinland/jailbee/issues/252)).
- `make test-loaded` runs suites under local CPU contention; `make web-e2e-gallery` runs gallery comparisons in bounded serial batches ([#245](https://github.com/VRTFinland/jailbee/issues/245)).
- The web session strip shows account quota, cache idle minutes and agent activity
  in place of the title-bar status pill. Quota follows the verified account
  of the live session, including after a runner switch in tmux, and stays
  unknown if the account cannot be verified ([#281](https://github.com/VRTFinland/jailbee/issues/281)).
  After upgrading, relaunch agents to record their quota identity and refresh quota once to restore the Codex account row.
  The quota figures open the full account breakdown, including when the model
  label is hidden; the model label shows
  runner details. The context tooltip opens near the pointer. The session
  breadcrumb shows permitted New session choices on first open and opens the
  new session after creation. Desktop command questions can maximize, and
  two-space Markdown list nesting renders correctly
  ([#243](https://github.com/VRTFinland/jailbee/issues/243)).

- Dashboard actions distinguish running from waiting for an answer, and can be
  stopped from their notifications after confirmation. The web title bar shows
  one running indicator for container actions; the card still shows its busy state.
  Quick settings lists running actions and container jobs without using up the important-notification
  slots. Repository removal opens its confirmation from the terminal dashboard.
  Web Push opens dashboard command questions directly and uses a JailBee icon
  and badge. Swiping a supported system notification clears it across devices
  without answering pending questions ([#237](https://github.com/VRTFinland/jailbee/issues/237)).
  High-urgency closes share an opaque topic with the original alert, so they can
  replace it while queued, and are sent to every device targeted by the alert.
  The service worker skips expired cache-cooling warnings
  ([#253](https://github.com/VRTFinland/jailbee/issues/253)).
- Menus by recent use, notifications in quick settings, dismiss everywhere
  ([#239](https://github.com/VRTFinland/jailbee/issues/239)): the web
  breadcrumb and logo menus list repositories and containers most recently used
  first by default (setting "Menu order": Recently used, Agent activity, Name).
  Use is recorded per user on the host from web views, dashboard actions and
  terminal-dashboard hand-offs, so the order follows the user across devices;
  the repository list no longer comes up empty. The container menu shows the
  container's card and its siblings instead of an action list; the repository
  menu groups its actions under an Actions submenu and lists every repository,
  the current one marked; the logo menu lists repositories only on the front
  page; a session no longer live gets a "No status" placeholder pill. The
  quick-settings menu holds every notification, grouped under Needs you,
  Running and Recent below the display shortcuts and quota, replacing the
  separate notification panel. Dismissing a notification in either dashboard
  archives it: a question or waiting agent stays answerable from the archive
  but no longer counts as attention or is pushed again, and a failure is
  acknowledged. Toasts stay 10 seconds by default, with a "Toast duration"
  setting.

- Web dashboard container list ([#183](https://github.com/VRTFinland/jailbee/issues/183)):
  wide screens default to a sortable table with foldable repositories,
  orchestration trees, configurable columns and a container details pane.
  Narrow screens and the e-ink profile still default to cards. The layouts
  share filters, selection and actions; the device remembers the chosen layout.
  The table keeps headers visible and provides cell shortcuts, row warnings and
  an optional Context column. Enabled columns stay visible through horizontal
  scrolling, with Name pinned. State and conflicts use icons, AI sessions use
  dots, and row actions are always visible. Each header menu can sort or hide
  its column, open the chooser, or change how a resource value is displayed
  ([#246](https://github.com/VRTFinland/jailbee/issues/246)). Card parts open
  mounts, egress, resource history or sessions directly, including from child
  cards in container menus; their action dialogs stay open when the menu closes.
  Activating host load or memory opens a popover listing the top five running
  containers ranked by CPU or memory; swap, pool and root show tooltips only
  ([#260](https://github.com/VRTFinland/jailbee/issues/260)). Drag headers to
  reorder columns, or insert a hidden column through Add column right. Mounts
  and network cells open their editors directly
  ([#252](https://github.com/VRTFinland/jailbee/issues/252)). The Mounts editor
  follows live attachments and expiry without a refresh. Each toggle waits for
  live confirmation and reports failures on its own row
  ([#265](https://github.com/VRTFinland/jailbee/issues/265)).
  Its context menu opens at the pointer, and the details toggle floats above
  the list controls ([#240](https://github.com/VRTFinland/jailbee/issues/240)).
  The list fills the viewport without scrolling the page; its details pane
  docks from 600 px of available width after interface scaling when both
  surfaces fit, and opens as a drawer otherwise. The web dashboard uses
  thin, themed scrollbars ([#244](https://github.com/VRTFinland/jailbee/issues/244)).
  The repository page is the front page scoped to one repository, with the
  same table, layout toggle and details pane. A plain row click opens the
  details pane, and the details pane links the pull request. Arrows and `j`/`k`
  move the cursor from anywhere in the list, repository rows included, on from
  the focused row; Enter
  opens the focused row's menu and a menu letter runs its entry, as in the
  terminal dashboard. A modifier click on a link stays the browser's. Merge on
  marked containers enters a merge-target mode: ineligible rows dim, a click or
  Space picks targets, and Enter or the bar's button merges after the CLI's own
  confirmation ([#267](https://github.com/VRTFinland/jailbee/issues/267)).
  A Details pane setting, next to the layout toggle and in Settings, docks the
  pane on the right, under the table, or automatically by window shape; the
  bottom pane resizes by drag or keyboard and remembers its height
  ([#268](https://github.com/VRTFinland/jailbee/issues/268)).
- Transcript reader fidelity
  ([#234](https://github.com/VRTFinland/jailbee/issues/234)): human messages sent
  mid-turn appear where Claude absorbs them, with a faded queued bubble while
  waiting. Context compactions show divider rows with their trigger and recorded
  token counts; synthetic summaries stay hidden. Pasted text previews its first
  three lines before a counted expansion control and expands to the full text,
  including in queued messages; queued pastes, answers and attachment chips use
  the same presentation as delivered prompts.
- Container creation, delegation and selection
  ([#235](https://github.com/VRTFinland/jailbee/issues/235)): live create jobs
  match Running and Active and sort as current busy activity, behind agents
  needing attention, in the shared dashboard core. Failed creates leave existing
  containers subject to their normal state and agent filters. Web cards show the
  creation phase, active/total child counts with a state
  breakdown, and a Child containers submenu of compact cards in activity order.
  Compact quota meters the weekly window and warns when either window is high.
  Selection and menus: shared actions stay
  visible between meaningful selection updates, refresh on eligibility changes,
  retry after reconnect and tolerate brief snapshot gaps.
  Selected cards have check circles and primary outlines, including inside
  orchestrator families. The selection bar shows two common lifecycle actions
  and a More menu with Destroy last; quick-menu notification rows directly
  answer questions, open sessions or show command logs.
- Dashboard layout and e-ink refinements
  ([#212](https://github.com/VRTFinland/jailbee/issues/212)): running containers
  precede stopped ones within repositories and orchestrator families in both
  dashboards. Web cards use accessible state icons, notification cards expose
  single actions directly and open questions or sessions on activation with
  action-specific accessible names, and side
  panels reserve bottom space only for a visible composer. A character-width
  slider controls every prose surface, including file Markdown, text and code.
  File source wraps with a hanging indent and aligned line numbers; the drawer
  and full-page file reader share transcript page steps, margin taps and keys in
  e-ink mode. PDFs preview inline where supported, with Open and Download as a
  fallback, up to 50 MiB
  ([#230](https://github.com/VRTFinland/jailbee/issues/230)). One E-ink mode
  switch restores the previous theme when turned off; solid progress fills and
  visible dashed disabled buttons improve monochrome readability.
- Web dashboard action feedback, Outbox management and reader refinements
  ([#214](https://github.com/VRTFinland/jailbee/issues/214)): container and
  repository Outbox dialogs with structured Markdown previews, review-comment
  cards, kind chips, state columns, checkbox marking and keyboard tree navigation.
  Counted tabs, monochrome selection and a phone preview with Manifest keep
  review usable across devices. The preview shows each action's state and
  receipt and an Attachments block when a proposal has attachments. Mark whole
  proposals for revision-pinned publication, or publish the previewed one with
  the footer's single Publish button when nothing is marked. The footer checks with GitHub
  without opening a job, shows the plan in place, and publishes only on the
  second click. Eligible selections can publish as draft reviews. The Publish
  button stays on the right, and rows and previews show relative staging or
  sending times with exact timestamps on hover
  ([#264](https://github.com/VRTFinland/jailbee/issues/264)).
  When publishing empties the outbox, Sent opens with new records highlighted
  and labelled HTTPS links ([#249](https://github.com/VRTFinland/jailbee/issues/249)).
  Deletion is audited and idle listings refresh less often. Command-only menu
  actions show lifecycle toasts; command confirmations open over their
  originating surface. Terminal question dialogs
  keep their header, answer controls and actions visible while output and detail
  scroll separately, including on small terminals
  ([#231](https://github.com/VRTFinland/jailbee/issues/231)). In the terminal
  dashboard, a running action shows in the queue and status line. In both
  dashboards a question of an action started there, or one of whose questions was
  answered there, opens when it arrives, even after key presses or clicks, until
  **Later** puts the action aside; for its first half second it ignores key
  presses, so a keystroke meant for the table cannot answer it
  ([#270](https://github.com/VRTFinland/jailbee/issues/270)). Cancelling a command question records a neutral
  cancelled result. The web server acknowledges each action request as soon as
  it reads it, and action menus are built once off the socket's receive loop
  for every tab and pushed only when they change, so starting, dismissing and
  details never wait behind a menu rebuild
  ([#226](https://github.com/VRTFinland/jailbee/issues/226)). Dismissals receive
  explicit removed/refused results, and only a refusal restores an optimistically
  dismissed row; browser-local notices stay dismissed, and a session that waits
  again raises its notice anew. Container views share a details cache and
  in-flight request, refreshing on container lifecycle changes rather than live
  resource samples or card-age ticks. Chat availability survives resubscriptions
  and reconnects while probes update it, and automatic Outbox refreshes keep
  loaded content without spinning Refresh; a Refresh click during one joins it. Both dashboards batch-clear finished
  actions, notices and job records without changing the underlying jobs. Outbox
  loads show skeletons and Refresh progress with a server-negotiated timeout,
  and read host stores directly instead of starting one CLI per container.
  Merge pickers reuse gathered state, and web context menus offer both explicit
  cross-container directions ([#225](https://github.com/VRTFinland/jailbee/issues/225)).
  Confirmed merges show their target on the source card and action-button spinner
  until completion or failure, including merges chosen from the card's target picker.
  Session restart replaces the agent in its existing tmux pane and follows the exact
  new session, including after a brief reconnect. Repeated restart clicks reopen the
  pending action; unavailable action clicks show their refusal reason
  ([#228](https://github.com/VRTFinland/jailbee/issues/228)).
  Action logs maximize,
  Mounts has a switch-based overview, and the transcript reader shows the recorded
  runner profile/model, compact answer pills, inline local images and highlighted
  code at the configured size in every theme. Answer sheets focus their selected
  option on opening without interrupting message typing, Tab switches between
  message and answers, and transcript options select their question's answer
  while the sheet is open. Streamed questions retain the current step, answers
  and transcript highlights
  ([#224](https://github.com/VRTFinland/jailbee/issues/224)). Selected inline code
  stays legible, new questions reopen answers from an empty message field, and
  Send shows delivery and transcript-confirmation phases. Answers and a free
  message can be sent together. Handled answers stay included when questions arrive
  during message typing, unless removed through the answer chip; untouched
  recommendations stay opt-in. Message-side Send includes only handled questions,
  with a count of questions left open and no partial warning. Answer-side Send
  still accepts recommendations and warns for empty questions. Only sent questions
  close; the rest retain drafts and source labels across turns and devices.
  Answer-only sends from the message field require two presses
  ([#230](https://github.com/VRTFinland/jailbee/issues/230),
  [#234](https://github.com/VRTFinland/jailbee/issues/234)). Commit and range Markdown links
  (`commit:<sha>` and `commit:<from>..<to>`) open metadata, changed-file counts
  and unified diffs, with binary changes listed and large diffs fetched on
  demand. Review ranges are capped at 100 commits, undecodable paths are omitted
  independently, and deleted paths stay unlinked. Mermaid fences render as lazy-loaded, theme-aware diagrams across web
  Markdown, with source retained on errors; agent guidance covers both features
  ([#220](https://github.com/VRTFinland/jailbee/issues/220)).
- Both dashboards share one context-menu hierarchy
  ([#213](https://github.com/VRTFinland/jailbee/issues/213),
  [#218](https://github.com/VRTFinland/jailbee/issues/218)): container actions
  start with quick-access controls, then Agent, Git & PR, Network and Lifecycle
  submenus, with aligned key hints. Compact-card menus retain Repository and
  Global ancestors; ordinary card and terminal context menus omit them.
  Web three-dot menus share one structure on every page: theme, scale and a
  Settings shortcut, content width, the current compact card where applicable,
  up to five important notifications (questions, waiting agents and failures),
  an icon-only Dismiss all (with the number it clears in its accessible name and
  tooltip), All notifications and compact quota
  last. Informational done, cancelled and message entries no longer count or
  colour the badge; the sheet keeps them in a collapsed Archive with Clear
  archive. They expire after one hour by default (actions count from completion),
  configurable through the global `dashboard.notifications.archive_expiry`
  duration (`s`, `m`, `h` or `d`; any zero duration or `never` disables it).
  Failures do not expire, but retain only the 100 newest failed/interrupted
  actions per repository and 100 failed notices overall. Questions and waiting agents never expire
  ([#232](https://github.com/VRTFinland/jailbee/issues/232)).
  The title bar is always visible; the Show title bar preference is removed and
  previously saved hidden values are ignored, keeping every action reachable.
  Container actions live in breadcrumb/card menus, and session actions in
  session breadcrumb menu. Repository Egress opens its
  rules panel and Credential group uses the command's policy-checked picker,
  requiring the new `remote.ssh.credential_groups` / `remote.web.credential_groups`
  unlock (off by default); `--force` is always refused remotely. Refused actions
  keep their place and explain their policy restriction. Repository Sent records
  are in the web Outbox dialog, not a separate terminal menu action.
  Web breadcrumbs expose per-level actions
  ([#219](https://github.com/VRTFinland/jailbee/issues/219)); repository popups
  start with Open repository view and repository actions, then list all other
  repositories in activity order under Repositories. Repository rows in both menus
  open in-place submenus
  with compact container cards and New container…; Back or Escape returns to the
  list. Container popups show Open container view and their own compact card
  before actions and other containers with live controls. Dashboard cards open the container
  view directly, retaining all details and exception-section links without an
  intermediate side panel; old `?details=` links redirect to that container view.
  Container Details starts collapsed with exception, uptime and token summaries;
  attention stays visible, Children starts open when populated, and Browse files
  joins the sessions toolbar
  ([#233](https://github.com/VRTFinland/jailbee/issues/233)).
  Menu category headings share one style
  ([#227](https://github.com/VRTFinland/jailbee/issues/227)). Session menus share
  one ordered action list, including Close from the breadcrumb;
  session menu titles clamp to two lines with full tooltips. Container-level
  Restart uses the same session restart path, targeting the open session when
  invoked from that container's reader, or the CLI's session picker elsewhere.
  Quick-menu digits 1–4 open available breadcrumb popups, Sessions has key `e`,
  and the web repository menu offers the command's confirmed Remove repo action.
  Remote repository removal requires the new `remote.ssh.repo_remove` or
  `remote.web.repo_remove` unlock (off by default), keeps repository scope checks
  and refuses paths, `--force`, `--purge` and `--yes`; `repo ls` stays host-only.
  Both dashboards use short container names (qualified by repository when
  ambiguous), show attention toasts once, and preserve full identities in
  tooltips/details, paths and quoted commands. Web notification details clamp to
  two lines and rows show relative event times with exact local timestamps on
  hover; notification toasts share the bounded action stack and announce politely.
  Every toast closes after five seconds, pausing while hovered or focused;
  actions show results rather than running toasts. Independent Toast and Desktop
  choices per notification type are stored per login, while Notifications retains
  every type. Agent notice titles name the container, adding a short session
  title when several sessions run. Web controls sit above the device safe-area
  inset. Terminal desktop notifications in JailBee remote SSH sessions default
  off, with an independent, persistent
  `dashboard.notifications.remote.enabled` switch available remotely via F8,
  Global > Desktop notifications: on/off and Settings > Notifications; other
  notification preferences remain read-only remotely
  ([#229](https://github.com/VRTFinland/jailbee/issues/229)).
  The logo lists Dashboard, Settings, Actions and Help, then all repositories by
  recent activity under Repositories (current marked), with no duplicate
  Notifications entry. Reader
  menus keep settings and notifications separate from container actions;
  unavailable actions use tooltip/touch explanations and an
  optional per-browser hide setting. Both dashboards clarify merge direction as
  **Merge this container into…**
  ([#223](https://github.com/VRTFinland/jailbee/issues/223)). Container pages
  show their card and details inline, with compact child cards and their menus.
  Side panels fill the viewport at every interface scale, and the reader reserves
  the context strip before usage arrives so the runner label stays fixed. Ctrl+K (Cmd+K on macOS), case-sensitive
  menu keycaps, arrow/j/k card focus and shortcut help make the web keyboard
  navigable ([#205](https://github.com/VRTFinland/jailbee/issues/205)). The
  reader's state indicator opens its session actions with the state duration.

- Both dashboards' Notifications offer a way out of a background job
  ([#210](https://github.com/VRTFinland/jailbee/issues/210)): **Cancel
  autostart…** for a live autostart run and **Clear job** for a failed or dead
  one. The web dashboard lists the background jobs in Notifications, as the
  terminal dashboard does. A running action entry offers **Stop** in both
  dashboards (confirmed on the web), under the same checks as a dismissal.
- Web dashboard: an optional, server-enforced screen lock per login session.
  **Settings → Screen lock** sets a PIN (4-12 digits) and an idle time (1, 5,
  10, 30 or 60 minutes) for the device you are on; the session locks after
  that long without pointer, keyboard, wheel or touch input, or at once with
  **Lock now** (also in Quick settings). A locked session gets HTTP 423 on
  every request but unlock, log out and lock status, its live views go quiet,
  push notifications to it carry no content, and the browser shows a lock
  screen with no dashboard data behind it. Five wrong PINs in a row (on the
  lock screen or when changing or removing the lock) log the device out and
  are recorded as `lock_revoke` in the audit log. `jb remote web auth sessions
  ls` shows a lock column. The browser and server speak protocol version 36.
- `jailbee agent close [CONTAINER] [SESSION]` ends a live agent session by
  killing its tmux window; the transcript stays readable. A container or session
  left out is picked from a list, and a picked session is confirmed.
  `jailbee agent restart [CONTAINER] [SESSION]` always confirms, then starts a
  fresh Claude session with the recorded runner and recoverable model. An
  unchanged explicit ID or alias with matching first/latest response models keeps
  the launch argument verbatim; switched models keep its context suffix. An unknown baseline uses the latest
  model, and plain Claude without a recorded model uses its default. Both
  dashboards offer restart (`X`) and close actions under the transport's command
  policy; historical sessions retain Resume instead of Restart. The web opens
  the replacement only while the user stays in the source view and keeps the
  result in the action queue otherwise.
- The web dashboard edits orchestration grants: **Orchestration…** opens an
  editor with the terminal dashboard's Orchestration menu rows (grant with
  defaults or a profile, children limit, operations, loose, mounts, egress,
  default runner, publish rights and rate, save as profile, adopt, release,
  revoke). Each change runs the terminal editor's `jailbee orchestrate …`
  command as a shared queue entry, one grant change per orchestrator at a time
  across tabs, so quick edits never undo each other; a right beyond what the web
  session may grant itself is not offered and is refused, while narrowing is
  always allowed.
- Web dashboard layout and reading view
  ([#207](https://github.com/VRTFinland/jailbee/issues/207)): the host status
  is a compact icon row in the sticky header of every view, or a thin strip
  when the title bar is hidden (load shown as load over cores, details in
  tooltips); the session's context fill and
  prompt-cache state (warm, cooling ⧗, cold ❆) are a strip on the top edge of
  the bottom panel, also while the composer is collapsed and in subagent views, and the composer and answer panel share one full-width,
  flush panel; the light theme has a warmer palette; the 3-dot menu's theme
  button switches dark and light in one tap (e-ink is chosen in Settings, and
  "auto" falls back to dark); a "Content width" setting (Narrow, Medium, Wide,
  Full), also a quick setting, sizes the reading page and bottom panel;
  Edit, Write and MultiEdit calls show as a collapsed `✎ path +n −m` line that
  expands to a diff; pasted text shows in a collapsible "Pasted text" block
  without its wrapper tag, verbatim (its first 20 lines); the optional answer note grows to several lines and
  keeps the question in view; the front page gutter is 28px on desktop and
  tablet; keyboard shortcuts render as keycaps; hovering or long-pressing a
  container card's CPU or memory figure opens that metric's history; the
  repository view is the front page scoped to one repository, without a
  session list; the repository's sessions, also those of destroyed
  containers, are on a separate Session history page opened from the
  repository actions menu.
- Web dashboard: a session's message draft and the answer session for its
  questions (answers, notes and the open question) are shared between every
  browser and device signed in to the dashboard. Text typed or answers chosen
  on one appear on the others within about half a second, and another device
  opens the answer panel at the same question. Sending the message, or
  submitting or discarding the answers, clears them everywhere. The state
  service keeps the drafts, so they survive a restart; a draft typed while
  disconnected stays in the browser and is sent on reconnect, unless another
  device changed or cleared the draft meanwhile
  ([#202](https://github.com/VRTFinland/jailbee/issues/202)).
- Both dashboards show each waiting or idle agent session's prompt-cache
  state: nothing while warm, an amber ⧗ once 80 % of the model's cache TTL has
  passed since the session's last real transcript event (answer soon), a dim
  blue ❆ once it has all passed (the cache is lost). The terminal dashboard's AI
  column draws the marker after the session's age; the web dashboard shows it
  on the session pill, with the exact age and the session's model in its
  tooltip and the side panel. A Claude session's TTL comes from its transcript
  (its latest cache-writing turn; 1 hour wins over 5 minutes), so a 1-hour
  session stays warm for the hour; otherwise known LiteLLM aliases use their
  routed model's TTL. Model rules come from `dashboard.prompt_cache_ttl` in
  `global.yaml` (`{match, minutes}` rows, first match wins; built-in `claude-*`
  5 min, `gpt-*` and `o[0-9]*` 30 min, else 5),
  read when the state service starts
  ([#200](https://github.com/VRTFinland/jailbee/issues/200)).
- A `cache_cooling` notification type, off by default and toggled with the other
  types in the web and terminal notification settings. It fires once per cooling
  episode when a waiting or idle session's prompt cache turns cooling, and
  clears when the session continues or the cache goes cold. In the web
  dashboard's notification list it shows only when enabled, as a dismissable
  hint that never counts in the tab title
  ([#200](https://github.com/VRTFinland/jailbee/issues/200)).
- The web dashboard's container action menus (card, container page and the
  session view's Container submenu) are built from the terminal dashboard's own
  menu tree: the same entries in the same order (a stopped container's Start
  first), Autostart, Git, PR, Lifecycle (Restart, Stop, Destroy) and Network
  grouped into submenus, and no extra More submenus. Repository
  menus nest Network (Egress) and Diagnostics (Doctor, Disk usage) as the
  terminal's do. An item the `remote.web` policy refuses stays in its menu,
  disabled, with the reason under its label (the `remote.web` switch that is
  off, or that repositories are hidden from the session), and is refused if
  run anyway. On the front page the ⋮ menu's **System** group holds Resume and
  Stop all; other pages leave them out. Clicking a card's status chip opens its
  lifecycle actions; a running card shows an icon-only running chip for them. A container's page has one three-dot title bar menu, which
  starts with a **Container** submenu holding those actions, instead of a
  separate container actions button. With this and the container page's New
  session and Resume requests, the browser and server speak protocol version
  32 (with the shared drafts and the container cards) and ship together. A command that asks for
  a value with suggestions shows them in a searchable list, and when the
  command requires one of them (`git retarget`'s base branch) only a
  suggestion can be answered; the prompt channel
  carries `must_match` with a text prompt's completions. Doctor and Disk usage
  open their live output in the log dialog as soon as they start (the server
  marks such menu items `show_output`); closing it leaves the entry in the
  notification queue. Drawers and side panels, the notification drawer included,
  run to the bottom of the page and end above the composer only where one shows.
- Web dashboard: the answer panel stands out from the transcript with a
  higher tonal surface in every theme, a compact bold question title and round
  letter chips. Recommendation borders remain distinct from focus rings;
  e-ink selections invert to white on black, and busy chips show a disabled state.
  Recommended answers highlight immediately in the transcript; question jumps
  leave a one-line gap above the panel. A pressed-state Preview message button in
  the answer-actions footer opens the labelled outgoing preview and scrolls it
  into view.
- The web dashboard's e-ink theme now also turns on the e-ink display profile, so
  page turns work without animation on a device (such as a Boox) whose volume
  keys send PageUp/PageDown; under that profile only the light and e-ink themes
  are offered, and a stored dark or automatic theme becomes e-ink. Settings gains a read-only
  row with the last key's `key` and `code`, to check what a device's buttons send
  ([#197](https://github.com/VRTFinland/jailbee/issues/197)).
- The web dashboard's tab icon is the JailBee icon with a honey-yellow dot while
  anything waits; the count stays in the tab title only. The tab count and the
  notification list on the ⋮ menu now come from the same rows: the list also
  shows unresolved user notifications (waiting agents, questions, agent
  messages, child reports). Each row has one three-dot menu (Answer, Show log,
  Open), or a direct icon-only action with a tooltip when there is only one,
  and, when it can be dismissed, a separate × (finished actions, notices
  and the refusal; not running work, a waiting agent or unanswered questions).
  Dismissing, from a row or from the output dialog, hides the item at once and
  restores it with an error if the server refuses, does not confirm or the
  connection is down. Clear finished removes the swept rows at once (skipping
  entries the web policy may not dismiss), and a short
  notice counts the rows that stayed because they need an answer. The title counts every
  listed row but running actions, so nothing is counted that the list cannot
  show or clear. A destroyed container's unanswered question set no longer
  stays unresolved.
- Web dashboard: a failed send is shown only on the send button (error state with a tooltip; a touch tap opens a dialog with the message, Retry and Close and never resends by itself), and the composer's Copy and the answer panel's last-step send are icon buttons. Unavailable Send controls use the same error tone, disabled with the reason on hover, focus or touch tap instead of under the field; checks under one second leave them unchanged. Answer sending requires two activations; Escape, an answer change or five seconds cancels confirmation.
- `jailbee git fetch`, `checkout`, `pull` and `merge`, and the orchestration
  import, warn when an incoming superproject commit records a submodule commit
  the host does not hold on a ref — typically one rebased or amended after the
  bump — naming the commit, submodule and gitlink and how to recover it.
  Commits published on the source's remote-tracking refs are not reported.
  The findings stay recorded on the source container and are rechecked by
  every later transfer until resolved; meanwhile `pull` cleanup, a child's
  `done` and an orchestrator `destroy` (without `force`) keep the container
  so the old commit can still be recovered there. The orchestration skills
  now forbid rewriting submodule commits a gitlink names
  ([#194](https://github.com/VRTFinland/jailbee/issues/194)).
- User notifications share one state-service producer across the web dashboard
  and terminal dashboard. Browser notifications and encrypted Web Push have
  per-device type settings, tab-title and favicon badges track unresolved items,
  and terminal notifications support desktop D-Bus and OSC. Agents can queue
  plain-text messages with `jailbee notify`; the Claude Code Notification hook
  refines waiting messages. The managed `PushNotification` tool hook sends
  independent agent messages through the same delivery path
  ([#221](https://github.com/VRTFinland/jailbee/issues/221)); run `jb apply` and
  restart Claude to enable it. Notifications clear across devices when resolved
  ([#192](https://github.com/VRTFinland/jailbee/issues/192)).
- Open container files from transcript links and the container's Files browser.
  The file drawer renders Markdown, highlighted source and images, supports
  line links, downloads, refresh, maximize/minimize and browser history, and
  becomes a full-height bottom sheet on phones. Its full-width sticky header
  shows the last directory and bold file name on one line, with earlier folders
  behind an ancestor menu. Folder listings include hidden
  file controls and symlink targets. Reads use the container user and existing
  repository scope, with configurable view, download and listing limits under
  `remote.web.files`. Downloads of up to 2 GiB by default stream straight to the
  browser's download manager, and an interrupted one is reported as failed rather
  than saved short
  ([#184](https://github.com/VRTFinland/jailbee/issues/184)).
- The web dashboard runs policy-filtered container, repository and bulk actions
  through the shared state service, with command questions, live output and a
  shared notification queue. Card menus, repository menus and quick settings
  expose permitted actions; critical actions open their output immediately in
  a wide, fixed-size output dialog that follows the newest line (scrolling up
  pauses it) and whose **Continue in background** becomes **Close** once the
  action has finished. Command questions answer with **OK**, or **Yes** and
  **No** for a confirmation.
  Accounts are read-only, and container egress changes follow the network unlock.
  `remote.web` has the same policy defaults as `remote.ssh` (`commands.mode:
  full`, `orchestration: ssh`, host restriction always on), so commands and
  agent chat work out of the box; unset agent chat follows the command switch,
  while an explicit chat setting overrides it. With `remote.web.auth.enabled:
  false` unset commands and orchestration default off instead. Actions run
  with the web server's environment, like the terminal dashboard's;
  `jb remote web enable` records the login `PATH` in the unit, and a dashboard
  push that would need a credential prompt fails at once with a remedy
  ([#163](https://github.com/VRTFinland/jailbee/issues/163)).
- The web transcript reader's quick menu offers three recent live sessions on
  this device, an all-live-session list grouped by state with a waiting count,
  and an in-place Jump to submenu. Normal menus scroll; e-ink keeps paging.
  Settings-only controls leave the quick menu, while container filters stay.
  Title-bar status is icon-only, breadcrumbs shrink evenly, and desktop Settings
  drawers gain a border and shadow. The answer sheet has one collapse control,
  a tappable question title, fixed header/footer and a question-only scroll area;
  trash discard keeps confirmation, and the message-mode question switch uses a
  compact count badge. Each answer set shows its current question once when first
  visible, including on session open, and pauses follow
  ([#182](https://github.com/VRTFinland/jailbee/issues/182)).
- The web transcript reader displays embedded images as lazy thumbnails with a
  full-size view. Its composer accepts file attachments through the picker,
  image paste and drag-and-drop, with removable chips and configurable streaming
  limits (500 MiB per file and 1 GiB per message by default; a reverse proxy
  needs matching [limits of its own](docs/web-dashboard.md#behind-a-reverse-proxy)).
  Files are written as the container user before sending their paths. A message
  waiting behind an upload is sent only if its page is still connected and its login
  still valid, a web server restart ends waiting uploads within seconds, and an
  upload that would leave the host's state disk nearly full is refused;
  trailing attachment lines appear as file-name chips in the transcript. Both
  composer modes preserve drafts when hidden.
  Phone composers reclaim side space for the message while keeping safe-area
  insets, e-ink page-turn margins and full-size touch targets in message and
  answer modes. Question jumps align the complete source block above the composer
  to retain earlier context; tall questions start below the title bar instead
  ([#179](https://github.com/VRTFinland/jailbee/issues/179)).
- Web container cards and details show Claude context sizes and window fullness,
  with warnings for large contexts. Details add a ten-minute agent-state timeline,
  fresh-token rate plot and live-session token totals including subagents, with
  cache reads counted separately. Card and Panel fields have independent defaults;
  new fields receive those defaults without overriding existing choices
  ([#178](https://github.com/VRTFinland/jailbee/issues/178)).
- The web transcript reader shows live agent state and a title-bar down arrow
  that indicates follow state and counts unseen or pending messages. Returning
  to the end reveals pending entries and resumes follow; no jump control covers
  transcript text. E-ink paging uses margin taps and keys without side or bar
  buttons; a title-bar page counter opens Jump on screens at least 600 px wide.
  Disabled e-ink icon buttons keep an empty slot rather than a dashed ring.
  Terminal replies end earlier question sets, and the last answer step guides
  users back to missing answers
  ([#177](https://github.com/VRTFinland/jailbee/issues/177)).
- The web dashboard front page shows compact container cards in as many
  columns as fit the page width (300 px at least; one on a phone). A card's
  title row carries one pill per agent session in urgency order, with the
  terminal dashboard's glyph and colour (◆ waiting, ● busy, ◐ shell, ○ idle —
  bright when recently idle — ✖ error) and its age, the state word in its
  tooltip; when the pills would take more than half of the row, the most urgent
  stay and the rest fold into a focusable "+N" chip listing every session (on a
  phone or a card narrower than 300 px, always one pill plus "+N"). A long name
  is cut with an ellipsis and the menu never wraps away; the container's phase
  shows only when it is not running. Cards show load-coloured CPU/memory
  values, distinct git and network indicators, the pull request as a `#N` link
  coloured by state (open, draft, merged, closed), conditional inbox badges and
  warnings, and an exception row when a container deviates from its baseline:
  a globe with the time left for a loose network (∞ with no expiry), the
  terminal dashboard's mount letters (coloured by time left, each with its own
  tooltip) and a shield with the count of extra egress entries. Card bodies
  stay neutral; e-ink indicators stay black with load words. The
  orchestrator's card has an accent border and the ⎈ glyph, its children's
  cards stay neutral, and family cards use equal-size tiles. Waiting containers
  stand out with an attention banner and repository counts; filtered front pages
  hide empty repository groups and aggregate quiet/stopped containers in one
  footer with Show all. Above the cards a host bar like the terminal dashboard's shows
  Mem, Swap (left out without swap), load with the CPU count, storage pools and
  the `/` disk, coloured ok, warn or crit with the terminal's thresholds and
  collapsed to percentages on a phone; a session limited to some repositories
  sees only its own containers' pools.
  Clicking a card opens the container view, whose details show per-session
  tasks, prompt-cache state and model, ten-minute in-memory CPU/memory history,
  the network mode and every mount and egress entry in full. The view is in the
  address, so a reload or link reopens it and Back returns to the cards. Clicking a session pill opens that agent
  session, and "+N" offers a picker of the folded sessions. Card histories are
  bounded without per-card subscriptions. Settings stores separate Card/Panel
  field choices shared by every web user and device. PR state refreshes follow
  `pr.autofetch` and its interval. The title-bar filter offers All / Running /
  Active; the old device bar, filter notice and menu dot are gone, while Quick
  settings keeps the filters
  ([#175](https://github.com/VRTFinland/jailbee/issues/175),
  [#200](https://github.com/VRTFinland/jailbee/issues/200)).
- Message a live Claude session with `jailbee agent say` or from the web
  dashboard's transcript reader. Messages arrive as ordinary user turns through
  tmux bracketed paste, including multi-line text and messages sent mid-turn.
  A message sent while the agent is busy queues as the next turn. A paste joins
  any real text already typed in the terminal, while Claude replaces its ghost
  suggestion. Only a nonempty `waitingFor` signal in Claude's own session record
  blocks sending on agent state; no screen parsing or busy/draft checks are used.
  A reported terminal dialog returns `waiting_at_dialog`: "The agent is waiting
  at a dialog in the terminal; answer it there first." No paste or Enter is sent
  and the CLI exits nonzero. Chat follows each transport's command mode unless
  `remote.web.agent_chat` or `remote.ssh.agent_chat` explicitly overrides it;
  the defaults leave web chat off and SSH chat on. Web chat follows
  repository visibility and records sends in the device audit log. Composer Enter
  sends and Shift+Enter adds a line, with a keyboard Enter hint of Send. The field
  starts at one row, grows to six rows, then scrolls inside; deleting text shrinks
  it. There is no insert-newline button or empty status row: a narrow status line
  appears only when needed, and the card sits above the device safe-area inset
  without extra bottom padding. Transcript trailing space follows the card's measured height.
  In answer-section free text, Enter advances to the next step; last Next fills
  the normal message field for review and Send. Option letters and arrows select
  answers, Shift+Enter goes back, and Escape hides the composer. A fresh send
  result takes precedence over an availability reason for five seconds. Disabling
  web chat hides its send controls. The composer starts collapsed on mobile and
  expanded on desktop, remembers explicit visibility choices on the device, and
  shows either the answer sheet or message field in the same card, with switches
  that preserve drafts. Collapsed, it leaves a floating edit icon with a
  pending-question badge, with no bar or reserved status row. Expanding shows unavailability reasons or
  a send result still within its five-second freshness window.
  The answer sheet is compact and full width: its header shows "Q<n> · title"
  with progress (`3 / 7`) and clickable question dots (count only on phones,
  where a "Show question" expander reveals the body), every lettered question
  ends with an "Other" free-text choice, and short options sit side by side.
  Clarifying questions numbered `Q2.1`, `Q2.2` reach it and the terminal's
  question notifications and are answered `Q2.1: a`.
  The answer sheet shares the status line, hides optional notes behind an icon,
  offers Yes/Other for recommendation-only questions, and uses compact footer
  icons with shortcut tooltips. Opening it or changing steps reveals the question
  above the composer (or via the e-ink pager) and pauses follow. **Discard answers** requires inline confirmation
  (**Keep answers** / **Confirm discard answers**). The reader opens at the latest
  messages (the last page on e-ink), except when pending answers are visible or a message anchor is specified;
  reading positions are not remembered. Numbered questions open a non-modal answer
  sheet with recommended choices and per-message drafts that survive reloads;
  questionless follow-ups no longer hide unanswered sets. New question sets keep edited drafts
  merged with the latest questions in question-number order, with older sources
  marked in the question title with readable labels. Reused numbers retain earlier-source
  order after reload and get message-qualified answer lines. Merging preserves the
  open section, current question and input focus. One send or confirmed discard handles
  the whole sequence; a newer parsed set replaces untouched older questions, and
  a free message sent meanwhile keeps every offered set (an older one marked earlier). In-flight sends remain authoritative
  across reconnects and transcript reloads. Bare HTTP(S) URLs in transcript prose
  become safe new-tab links, excluding trailing sentence punctuation, preserving
  surrounding Markdown emphasis, and leaving code unchanged. Reader shortcuts `/`,
  `.`, `?` and `j` focus messaging, open answers, show shortcut help and open Jump;
  answer and e-ink paging keys are listed in the help dialog. Shortcuts work from
  focused answer options and on layouts requiring Shift for `/`. Free answers
  accept Shift+Enter newlines (Esc, then Shift+Enter goes back); Escape keeps
  answers during discard confirmation. Hiding the card and sending answers
  preserve keyboard focus on the floating button and message field respectively;
  the field stays read-only and focusable while awaiting transcript confirmation
  ([#174](https://github.com/VRTFinland/jailbee/issues/174)).
  Claude containers also default to unattended mode for both `claude` and
  `claude-jb`: bypass permissions without the acceptance dialog, no
  AskUserQuestion or EnterPlanMode tools, automatic rejection of remaining
  permission prompts, and numbered ❓ questions, with `Q2.1` clarifying follow-ups, in managed-policy memory.
  ExitPlanMode remains available for user-entered plan mode. Run `jb apply`,
  restart running containers for the policy mounts, and start a new agent session;
  set `agents.claude.unattended: false` to retain the previous behaviour
  ([#171](https://github.com/VRTFinland/jailbee/issues/171)).
- Background dashboard actions run in the shared state service. Dashboards in
  the same repository scope share notification entries, live output, pending
  questions and dismissal; a newly connected dashboard sees the output so far.
  Any permitted dashboard can answer a question: the first answer wins and an
  open question elsewhere closes with a notice. Only the originating dashboard
  opens questions automatically under the interaction rule. Closing a dashboard cancels
  nothing, and the service stays alive while an action runs or a question waits.
  Remote start, answer, abort and dismissal requests follow the transport's host-side policy;
  disallowed questions remain visible read-only. The state database retains the
  newest 100 finished entries per repository for up to seven days, while live entries are never
  pruned; unfinished work after a service restart appears as interrupted and
  needs attention. The terminal dashboard's orchestration grant edits run there
  too, so the web dashboard sees them with their notices, and actions started in
  the terminal dashboard pair with their notices in the web dashboard.
  A newer dashboard can wait for an older service to drain or
  explicitly replace it and interrupt its work with a bounded cleanup grace period
  ([#169](https://github.com/VRTFinland/jailbee/issues/169)).
- `jailbee quota` reports Claude and ChatGPT subscription windows per account
  on the host and the current agent inside a container
  ([#221](https://github.com/VRTFinland/jailbee/issues/221)). Claude readings
  piggyback on the managed statusline, preserving the age of unchanged readings
  and known windows when a session has none; ChatGPT checks probe eligible routes
  with 1-token requests. The web three-dot menu lists all visible Claude and codex
  accounts in a compact final block: agent, short label, 5-hour bar and weekly
  percentage, with the context's accounts first and highlighted and a warning at
  90%. Labels add domain or organisation only on collision within an agent; full
  identifiers remain in tooltips. Host `jailbee quota` prints the short label and
  full identifier when they differ. Hovering, focusing or tapping the reader's
  runner label shows all cached accounts immediately, its context account first,
  with a spinner until refresh completes; Accounts retains its detailed rows. ChatGPT probes run only on demand
  (CLI, or web menu/runner tooltip/Accounts opening), with
  a 15-minute per-account cache; periodic gathers never probe. Host CLI and web
  share a cache; containers cache locally. Readings respect repository scope.
  `jailbee litellm quota [-P PROFILE] [--json]` remains available inside a
  container, including plan/reset details and exit 1 for routes without
  subscription quota. Run `jb apply` and restart Claude for recording, and
  rebuild the base for selected-profile propagation into agent shell commands.
- Background commands in the terminal dashboard leave questions in Notifications
  (`Q`) instead of interrupting another task. Select an awaiting entry to answer
  it; several commands can wait independently, without a timeout. Questions
  still open immediately while you are with the action (no interaction has
  followed dispatch or your previous answer).
  Each question shows the command, target and output tail, with `Later` (Esc)
  to keep it waiting and `Abort command` (Ctrl-C) to cancel explicitly; a closed
  command channel removes its question, including beneath another screen.
  Returning from tmux opens the queue for new questions, not a question modal.
  Rapid answer-key or Later/Abort bursts settle each question only once without
  closing another screen.
  The queue counts pending questions separately from failures: `?` and "awaiting
  answer" use the theme accent, while red `✗` stays reserved for failures
  ([#168](https://github.com/VRTFinland/jailbee/issues/168)).
- The web dashboard has a design system: Material 3 colours from the JailBee amber palette (the only
  palette) in both the light and dark themes (status colours readable at WCAG AA), the bundled
  Inter typeface and Material Symbols vector icons, brief transitions that stop
  under reduced motion and in the e-ink profile, shared buttons, switches, status
  chips (every container state, row phase and agent state, unknown values shown
  as neutral text) and list rows (optionally opened from anywhere on the row)
  with Material 3 hover, pressed and focus states, labelled fields and keyboard-accessible
  dialogs, menus and selects (Reka UI behaviour, responsive sheets/drawers and
  e-ink-safe overlays, shared field help/error announcements and dialog actions), icons in the surrounding text
  colour in every theme, a `/ui` gallery page behind login with per-group
  screenshot regression checks across themes, display profiles and phone/desktop
  widths, and Stylelint enforcement of design tokens (colours, sizes, shadows and
  motion) across the whole browser app without migration exceptions, and a design
  guide for contributors and agents in `frontend/DESIGN.md`. The title bar,
  front page, repository view and container lists now use the shared buttons,
  icons, rows and status chips, with shared list status wording, context and activity
  emphasis, opaque floating menu controls, and their layout, filters and live updates preserved.
  The container view uses the same rows, a labelled search field, tonal history
  paging buttons and vector live-session chips while preserving session ordering,
  search, pagination and orchestration links. Container and repository session titles
  stay on one line with ellipsis and full-name tooltips. Both dashboards prefer
  the user's custom title, then the agent's AI title, the first typed prompt or
  the agent/profile label. The web reader shows a placeholder while loading.
  Session lists default to live sessions, with a per-visit switch to all
  sessions; the default
  can be changed in Settings, and a list never opens a session on its own. Live status is included in session link
  names, filter labels stay stable, and newly started sessions without a transcript
  appear before recorded sessions.
  Login and security-key setup use the shared fields and buttons, preserving PIN,
  authenticator-code, one-time-link and security-key flows.
  The transcript reader uses tonal prompts and tool disclosures, syntax colours
  from the same accessible theme palette (black in e-ink), shared jump
  dialogs and buttons, vector page controls with full-size upward hit areas behind
  compact chrome, and preserves page steps and guide lines. Settings, quick preferences and prompt
  navigation share the same dialog and control primitives, with history and
  measured menu paging preserved, edge-to-edge title bars
  with complete, ellipsized navigation paths, padded menu surfaces with e-ink-safe
  elevation, 16px drawer corners and reduced-motion-aware sheet entry, and centred
  arrow controls for list pagination
  ([#167](https://github.com/VRTFinland/jailbee/issues/167)).
- Web dashboard reader improvements: compact breadcrumb title bars and session details,
  an in-context settings overlay, configurable e-ink page controls and page step,
  prompt navigation, and an optional title bar. On e-ink a turn up moves as far
  as a turn down; a partial step marks the old page edge in both directions and
  the guide stays put until the next turn or scroll; new answers end with the
  latest content at the bottom of the screen.

- `agents.models` and `agents.model_policy` describe user-defined model aliases
  and selection rules, with field-level repo overrides. In any container,
  `jailbee agent models [--json]` reads this guidance live through the broker;
  host config changes need no `apply` or restart. Unchanged layers are cached
  without git detection, and slow host-status refreshes cannot block model
  queries. The agent name `models` is reserved; existing agents with that name
  must be renamed. JailBee ships no model opinions
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- `jailbee host status [--json]` lets any container check live host load and CPU
  count, total/available memory, free space in its Incus storage pool, and the
  host-wide running JailBee container count before heavy work. The broker computes
  readings on demand, coalescing inventory and pool reads in a two-second cache
  on dedicated bounded workers so slow Incus calls cannot starve inbox or outbox
  operations, with per-field visibility rules for future live queries
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- Interactive Claude sessions can resume after an unclean container stop,
  including host crashes and forced Incus stops. The managed plugin keeps a
  live session registry, prunes dead processes, excludes headless runs, removes
  ended sessions even after a cancelled stop and replaces sessions on resume,
  fork or `/clear`. Clean stops capture only still-live known processes.
  Boot entries survive failed autostart stages and are acknowledged individually
  after a successful agent launch or a session start/end hook; autostart retries
  skip sessions whose recorded process is already live. No golden-image rebuild is needed
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- `jailbee stop --all` captures agent sessions and cleanly stops running development
  containers across repositories before a host reboot, with one confirmation
  (`--yes` for scripts). `jailbee resume` restores that saved set and autostart
  in containers Incus already rebooted, leaves handled/skipped boots and empty
  start plans alone, skips live jobs and retains failed or interrupted autostart
  for retry, even when tmux already exists. Boot setup is handled only after
  detached stages succeed; marker-write failures warn without failing the boot.
  Concurrent stop/resume commands report when waiting for each other;
  destroyed containers are dropped and unavailable repository configs receive a
  recovery hint. The terminal dashboard offers both in a global menu (F10
  or the title's ☰), alongside Accounts, Notifications, Global config, Settings,
  Help and Quit; Resume uses the shared state snapshot for eligible saved
  containers or running containers with an unhandled Incus start identity. Host-side
  completed/skipped boot records hide Resume in steady state, including after
  successful `apply` restarts; orphan groups never offer Resume, and a restart
  during a recovery probe cannot acknowledge a stale start. Records keep unplanned
  reboot recovery reachable without per-container boot probes; older starts without
  records offer one-time upgrade recovery. Unreadable journals and registered
  repos with unloadable configs keep local recovery visible so Resume can report
  the error; stale stopping entries do not count as saved work.
  Remote SSH and web command policy permit stop-all and
  resume within visible repositories, leaving excluded repos, orphans and their
  saved entries untouched; remote policy hides disallowed entries.
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- `jailbee --version` and `jailbee version` include the source commit when
  known, with `-dirty` for uncommitted source changes. Editable installs read
  their own checkout; wheels preserve build-time provenance, and containers
  report the staged host code without running Git. A commit-only change
  refreshes metadata without changing the code handshake or restarting services
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- Dashboard container creation asks for missing confirmations and retains pre-worker
  failures in the notification queue, with readable, unboxed failure notices; successful
  handoffs and cancelled questions leave no redundant parent entry
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- A child agent stuck on an API error (quota or usage limit exhausted, rate limit,
  authentication, provider overloaded) is no longer shown as `alive:busy`: once the
  agent gives up retrying, `jailbee inbox status` shows `alive:error:<kind>` with the
  error's detail and reset time in `--json`, the broker sends the orchestrator one
  `blocked` message per episode ("agent stopped on an API error (quota): …; resets at
  …") instead of a later, misleading `idle`, and the error no longer counts as agent
  activity. `jb ls` and the terminal, web and Qt dashboards show the state in the
  AGENT column (a red `✖` and the kind, ranked before waiting), with the kind, age,
  reset time and a short detail in place of the raw `API Error:` text
  ([#147](https://github.com/VRTFinland/jailbee/issues/147)).
- Container agents can stage closing or reopening pull requests with `jailbee pr state
  [N ...] closed|open`: a `state` action in the PR manifest, one manifest per PR, published
  with `jb outbox apply` or the dashboard. The plan warns `closes PR #N` / `reopens PR #N`,
  a PR that changed state since staging (or is merged) is refused, a foreign PR needs
  `--foreign`, and `--draft` holds the change back in the outbox. An orchestrator needs the
  new `publish.pr_state` right, which stands alone (no `pr_reviews`) and covers any PR of
  its own repository, no binding needed, and never another repository
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- The terminal dashboard's `Services…` menu returns to the service list after a
  start, stop, restart or refresh and refreshes it when the action ends, so the
  next service can be acted on at once
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- The terminal dashboard marks a container whose tree is stopped mid-merge with
  a white-on-red `⑂` after its name, so an unfinished merge is visible without
  opening the context card; it clears at the next refresh once the merge is
  concluded or aborted
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- A click outside the dashboard's Outbox box closes it, like a container menu,
  and then acts on what was clicked; the box stays modal only while a question
  is open or a publish is running. Marks are kept per container for the
  session (until the container is destroyed; hiding its repo does not drop them), however the box was closed, and
  restored when the box is reopened (marks of proposals that vanished or
  changed revision are dropped)
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- Publishing from the outbox reports each created issue or PR as `#N <title>`
  with its URL, in `jb outbox apply`, `jb pr push --source-manifest` and in the
  dashboard result notice. Dashboard publications use modal CLI questions and
  keep the full output in the notification queue, with only the outcome in the
  status notice. Declining or cancelling never reports success; closing the box
  with Esc leaves confirmed work running, including remaining PR creations
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- The terminal dashboard's PR number (column and details panel) is a terminal
  hyperlink (OSC 8) to the pull request, built from the repository `gh pr view` resolves (`upstream`, else the
  upstream remote);
  `JAILBEE_NO_HYPERLINKS=1` shows plain text, also in outbox Markdown links
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- Links in the Markdown bodies of `jailbee outbox show` and the dashboard
  outbox preview are clickable (OSC 8) when the target is `http` or `https`; a
  label that is not exactly the target's `scheme://host` is followed by
  ` → host`, and
  every other scheme is shown as text with its target
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).

- `jailbee pr bind` (and the adoption of an existing PR by the first `jailbee
  pr push`) now sets the container's base branch to the PR's base, as
  `jailbee new --pr` does, so BASE and the host comparison follow the PR. A
  base chosen with `new --base`, `git retarget`, a fork's source (including
  an orchestrator fork) or a stacked PR is kept — also for containers created
  before the marker existed, unless their base is the repo's default branch
  or missing; the PR-base
  fetch never prompts or hangs ([#145](https://github.com/VRTFinland/jailbee/issues/145)).

- Commits made on a branch other than the checked-out one inside a container
  are no longer invisible. The dashboard's context card lists such a branch
  (name and short sha) while its tip is on neither the host nor a
  remote-tracking ref, and `jailbee destroy` warns about it next to the
  "commits not on the host" line (or `other branches not checked` when the
  list could not be read; reflog-only commits, stashes, tags and submodule
  branches are not covered)
  ([#145](https://github.com/VRTFinland/jailbee/issues/145)).

- The dashboard's context card lists a running container's services with their
  state (`services web ready · db failed`), so the Services menu is not needed
  to see them. While a dashboard is connected, the state service probes each
  running container's `service ls` (its health/status checks) in the background
  at most every 30 seconds, without holding back the snapshot; a failed or
  hung probe reads `unknown`, and a container without an in-container jailbee
  shows no line
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).

- The dashboard's AGENT column draws one indicator per live agent session
  instead of one per state, ordered by urgency across agents, so two Claude
  sessions read `● 12s ●`; the age beside a glyph is that session's own. A cell
  wider than 24 columns drops the ages, then ends with `+N`
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- `jailbee upgrade --jobs N` (`-j`) builds up to N base images at once, each
  build's output prefixed with its alias; the default of 1 keeps the serial
  behaviour. `apply` and Docker seeding still run one repo at a time, and one
  failed build fails only the repos using that image. Ctrl-C starts no
  queued build and keeps the builds that already finished
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- A service in `.jailbee/config.yaml` takes an optional `description`: what it
  does and when it is needed
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)). In-container
  `jailbee service ls` prints it in a DESCRIPTION column (and `--json`), so an
  agent can tell which service to start; the dashboard shows it in the
  `Services…` list and the custom-services picker.

- Opt-in `host_ahead` / `host_behind` columns (**H↑** / **H↓**) always count commits
  against the host branch, whatever the row's sync target is
  ([#145](https://github.com/VRTFinland/jailbee/issues/145)); enable them in the
  dashboard's column settings, or with `ls.fields` / `jailbee ls --fields`.

- A PR-bound container's ↓ follows pushes made elsewhere to its PR
  ([#145](https://github.com/VRTFinland/jailbee/issues/145)): the dashboard's state
  service refetches each bound PR's head every `pr.autofetch_interval` seconds
  (default 300) while `pr.autofetch` is on, never prompting (git terminal prompt
  off, askpass programs disabled, `ssh -o BatchMode=yes`, 30 s timeout). A failure keeps the last known head;
  the card's PR row shows `fetched 3m ago`, `fetch failed 5m ago` or `autofetch off`.
  Turn autofetch off for passphrase or FIDO/YubiKey-backed remotes, or a `plink`/`sh -c`
  ssh wrapper, and refresh
  by hand with `jailbee pr fetch [<name>] [--all]` or the row menu's
  `Refresh PR head`; a failure note clears once a manual fetch moves the head.
- `agents.default_runner` makes a runner (`claude` or `claude-jb`, an optional
  LiteLLM profile and model tier) the repo's default for every container's
  autostart, layered local → repo → global
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)). A container's own
  runner label wins, and without either the existing `primary_agent` /
  `litellm.autostart` behaviour is unchanged. `jailbee agent use PROFILE[/MODEL]`
  (or `--clear`) writes it to the repo's host-local config, validated against the
  LiteLLM profiles, and resyncs the `claude-jb` default profile in running
  containers; `jailbee agent show` prints the effective choice and its source.
  The terminal dashboard's repo menu has `Agent…` (key `g`, also over remote
  SSH) which runs `jailbee agent use` as a two-step picker (profile, then tier,
  the current choice marked), and the repo row shows the effective agent as
  `profile/model` (`claude/opus`, `codex`; in parentheses, `(grok)`, while only the legacy launch applies).
  It replaces `orchestration.default_runner`, which no longer loads: that key
  affected only spawned children, so move it to `agents.default_runner` for
  every container or to a profile's `default_runner` to keep it children-only.
  A `claude-jb` default is ignored (with
  a warning) while `litellm.enabled` is off. `jailbee config edit` shows the key
  as its own fields rather than as an agent.
  One container can override the repo default: `jailbee agent use PROFILE[/MODEL] --container NAME`
  sets its own runner label (`--clear` returns it to the repo default) and applies to its
  next session only; `jailbee agent open [NAME]` starts the effective agent in a new tmux
  window of a running container now (`--agent claude|claude-jb` picks the runner for that
  window, `--resume SESSION_ID` reopens an earlier session). The container menu has `Agent for this container…`
  (key `i`, with a "repo default" row) and `Open a new agent window now` (key `Y`), and the
  context card says whether the agent comes from the container or the repo default; a
  default that autostart skips (`claude-jb` with LiteLLM off) is not shown or opened
  either. With a label set, the initial prompt and a service refresh target `claude`.
- The terminal dashboard colours a whole container row by its non-normal phase: orange
  while booting, teal during autostart, magenta for other live jobs and red for
  a dead job or failed autostart, in hues legible on light and dark terminals
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)). A Stopped row stays dim
  and a marked row keeps the mark's blue background without the phase colour. The web
  front page styles its rows by the same phases in every theme: a coloured edge and a
  phase label, in e-ink distinguished by edge style rather than colour; Stopped rows are
  dim (an open outline in e-ink).
- The terminal dashboard keeps a notification queue of the actions it runs
  in the background ([#151](https://github.com/VRTFinland/jailbee/issues/151)):
  each is an entry with its command, target, state, exit status and output,
  until dismissed (each keeps its last ~64 KB of output). Routine actions no
  longer pop up an output screen when they end: a short notice says they
  finished, with a `Q` hint and, for a failure, the last output line. Verbs run
  for their output (diff, job log, egress list, doctor,
  disk usage, and commands typed into the command line except merge, pull, PR
  push and `git push --merge`) open it automatically. The `⟳ running · ⚠ attention` badge
  sits at the top-right of the title, using the active theme's bold accent colour
  for running work and red/bold for non-zero attention; zero counts stay dim.
  Its running glyph advances once per refresh without redrawing the body and stops
  when idle. Narrow terminals shorten or hide the title before clipping the badge ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
  A click on the badge, or `Q`, opens the queue, where an entry expands to its full output. A
  running entry shows its last output line in the list, an expanded one
  follows the output live, and an entry waiting on a question reads
  "awaiting answer"; confirmation modals use compact "No" / "Yes" rows with a
  full-width highlight, while destructive questions keep their red frame and title.
  The Later, Abort command and read-only Close buttons also occupy a single row.
  Failed and awaiting entries count as needing attention,
  and returning from a tmux hand-off opens the queue when any do. The list
  keeps its cursor on the same entry while output streams, a background action
  keeps running during a tmux hand-off, and an action whose worker crashes
  settles instead of staying running. Quitting while a question is still mounting
  cancels it without a teardown traceback
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)). Background
  lifecycle jobs (create, start/restart, autostart, destroy), whoever started them, are listed
  there too as read-only rows with a way to open the job log; they count in the badge
  and go when the job does (a hidden repo's jobs are left out, and a failed job
  already listed does not reopen the queue after a hand-off). A bulk verb run in
  parallel (stop, outbox clear, …) is one entry per container, with its
  exit status and output; start, restart and destroy run as background jobs, so
  their progress and failure are the job row, not an entry. Creation retries
  an existing-branch confirmation through a dashboard modal; declining shows
  "Pick a different name", not a failure. Failures before the create worker
  starts (including spawn errors) stay as failed entries until dismissed
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
  Merge, pull and PR push run as ordinary background actions: inspect their
  output in the queue, and hand off the terminal while they run.
- The documentation site has a task-first "User guide" section in place of "Daily use"
  ([#150](https://github.com/VRTFinland/jailbee/issues/150)): Getting started, seven
  new guide pages (being written), Remote GUI, FAQ and Troubleshooting. Commands,
  git bridge, orchestration, project config and the web dashboard moved under
  Reference; page URLs are unchanged. The terminal dashboard has its own page
  with screenshots (including the notification queue), a keys cheat sheet, a menu map and the full reference that
  used to be one `commands.md` table cell; the built site now ships the images
  the published pages reference. The everyday-use page walks through creating,
  entering, stopping, snapshotting and destroying a container, services,
  strict and loose networking, egress overrides and port forwards.
- A container that lacks the comparison target commit altogether (for example a
  commit that lives only in another container, or a shared object store it cannot
  read) shows `↓•` — pull needed, count unknown — in the dashboard, its card and
  `jailbee ls`, sorting as the largest count, while DIFF, ↑ and MERGE stay `?`; JSON
  output carries `"missing"` in `behind_count` and `host_behind_count`
  ([#145](https://github.com/VRTFinland/jailbee/issues/145)).
- Interactive Claude Code sessions receive managed, non-acknowledging inbox
  notifications through `jailbee inbox follow`
  ([#135](https://github.com/VRTFinland/jailbee/issues/135)). The repo's
  `orchestration.follow` policy uses the `inbox wait` wake-token grammar;
  orchestrators default to every child message and failed/refused statuses,
  skipping routine success acks. Quiet-child notifications default to 120
  minutes and digests are off; both intervals can be tuned or disabled.
  Filtered items stay unread and ackable, and child followers stay unfiltered
  ([#141](https://github.com/VRTFinland/jailbee/issues/141)). The follower is
  not a background job in the AGENT column: an idle session whose only
  background processes are inbox waiters reads idle, not `shell`, in every
  dashboard and `jailbee ls`
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)). A follower announces
  each id only once across reconnects within its process; a new follower still
  announces the unread backlog. Notification excerpts prefer word boundaries,
  retaining a hard-cut preview when the first word exceeds the limit
  ([#166](https://github.com/VRTFinland/jailbee/issues/166)).
- Web dashboard: `jailbee remote web serve` (alias `jailbee serve`) runs a
  host-side, read-only browser dashboard, included in every install
  ([#109](https://github.com/VRTFinland/jailbee/issues/109)). The front page
  shows repositories and containers with the terminal dashboard's core columns
  and agent state. A top-right quick settings popover on every page offers live
  body/code font-size steppers, an Auto / Light / Dark / E-ink theme cycler and
  the full settings page, sharing one per-device store. Session menus add follow,
  thinking and agent-context controls; container pages have no contextual section.
  Short-screen menus paginate whole rows instead of scrolling, with large e-ink
  touch targets and no shadow. All / Running / Active filters live in the menu,
  with an accessible icon marker and a slim reset notice for non-All selections. They are
  remembered per browser, follow live snapshots and keep nonmatching parents
  dimmed above matching children, with tree prefixes recomputed for the visible rows. Active includes recently idle sessions independently
  of cell width or session count, with a bold idle-age label in the browser;
  both the label and filter membership update as time passes
  ([#152](https://github.com/VRTFinland/jailbee/issues/152)).
  Stopped rows include a readable state label alongside their
  distinct e-ink outline. Front-page and repository container lists nest children under
  their orchestrator, showing child counts across all visible repositories,
  states and runners; container pages link between children and their
  orchestrator and reset page turns when following those links. Nesting keeps
  e-ink phase edges distinct ([#152](https://github.com/VRTFinland/jailbee/issues/152)).
  A container or repository opens
  its agent sessions, and a session opens as a typeset transcript with rendered
  Markdown, folded tool calls, optional thinking, subagent transcripts and live
  updates. Following a subagent link or returning to its parent loads that
  transcript and switches the live subscription instead of retaining the previous
  document. Session titles use the first typed prompt rather than agent wrapper
  markup, falling back to the first slash command in command-only sessions;
  injected context, including a compaction summary or an interruption notice,
  is shown as context rather than as a prompt.
  Session lists read only each transcript's opening and end, keep what they
  read in the state database across server restarts (filled in the background
  at start-up), list only the sessions started in the repository's own
  containers, and a container page shows its live sessions before its history
  has loaded, keeps live sessions on top, and fetches earlier sessions in pages
  of 20 with Previous/Next controls and debounced server-side title/session-ID
  search, including in the e-ink profile; shrinking history returns to the last
  valid page. A container's history also lists sessions run while no dashboard
  was open, attributed by the branch, directory and time each started
  ([#152](https://github.com/VRTFinland/jailbee/issues/152)). A container page
  starts a **New session** (the effective agent, or another runner from its
  menu) in a new tmux window, or **Resume**s an ended one, where the web action
  policy allows `agent open`, then opens it once live; a live session opens writable before its agent has
  written a transcript ([#197](https://github.com/VRTFinland/jailbee/issues/197)). Session
  titles and connection notices stay visible while reading. One jump button
  offers **Latest answer**, **Scroll to bottom** or **New messages** as needed,
  stays hidden at the transcript's end and aligns answer starts below the header.
  Normal displays follow new entries at the end and stop when scrolled up,
  including multi-frame keyboard and touch gestures; manual end scrolling
  restores follow, while jumps to a long answer's start leave the reader there.
  E-ink counts visible held entries and a tap reveals them at the first new
  answer or the end. Optional per-device follow uses the pager's last content
  page. E-ink page turns never skip unread
  text after partial keyboard scrolling. The agent's own wrapper records (task
  notifications, system reminders, also those appended to tool results, command
  output) are hidden by default; the
  per-device **Agent context** setting can collapse them to a label that loads
  its content on expand, or show them, while typed slash commands and
  interruption notices always show as a label line
  ([#152](https://github.com/VRTFinland/jailbee/issues/152)). Themes
  (light, dark, e-ink) and an e-ink display profile with page turns are chosen
  per device. Page numbering stays stable as the transcript header becomes
  sticky, and page turns stop at the reachable last page rather than stalling
  on browser scroll limits; the front-page controls wrap at phone width even
  with e-ink margins. The app installs as a PWA with no CDN assets. The login
  page asks for no device name: sessions are named from the browser's
  User-Agent ("Firefox on Linux") and renamed in Settings
  ([#152](https://github.com/VRTFinland/jailbee/issues/152)). Login uses a
  one-time PIN, TOTP or a FIDO2 key (registered in a CLI-started setup mode),
  with 30-day device sessions managed only through `jailbee remote web auth`;
  `jailbee remote web open` logs the local browser in through a one-time link,
  including when the login page is already open. Open dashboard and login tabs
  switch automatically to the key-registration view during FIDO2 setup, including
  bookmarked routes and saved sessions, and the setup view returns by itself once the dashboard is running again:
  to the page the tab was on when it holds a session, otherwise to the login page. Login errors distinguish an unavailable
  endpoint from refused credentials and show the server's remaining rate-limit wait
  (minutes for long waits). A protocol mismatch reloads the tab at most once per
  minute until it connects again, then offers manual reload (above the session
  title bar) if assets stay stale
  ([#152](https://github.com/VRTFinland/jailbee/issues/152)).
  `remote.web` sets the listen address, port, auth and excluded repositories,
  and `enable|disable|status` manage a systemd user unit that restarts the
  server when JailBee is upgraded. Every response carries a strict
  Content-Security-Policy, `frame-ancestors 'none'` and `nosniff`; the audit
  log keeps unthrottled link and FIDO2 failures on their own budget so they
  cannot evict PIN or TOTP failures; PIN and TOTP logins back off
  exponentially after five failures in a row (2 seconds doubling to
  30 minutes, refused attempts answered with `Retry-After`; any
  successful login resets every method's wait), each step
  audited once; and because the state database now holds
  TOTP secrets, JailBee keeps its state directory `0700` and `state.sqlite`
  `0600`, tightening existing ones on first use.
- The inbox follower announces a change of the container's orchestration grant
  (revoked, or a field such as `max_running_children`) once, naming
  what changed, including a change made while the monitor was reconnecting, so an orchestrator agent can adapt
  ([#147](https://github.com/VRTFinland/jailbee/issues/147)).
- The outbox manager (dashboard overlay and `jailbee outbox browse`) reads the selected item full screen: `f` shows the preview alone at any width, scrollable, and `f` or Esc returns to the list with the cursor kept ([#144](https://github.com/VRTFinland/jailbee/issues/144)). Multi-item deletion shows per-item progress and removes successful rows immediately; navigation, marking and opening items stay usable, a second confirmed delete queues behind it, and refresh requests coalesce into the final listing. Whole-proposal batches no longer re-list before each drop; the shown revision guards staleness. The dashboard busy line explains that Esc leaves deletion running, while the standalone manager still refuses quit until completion. Queued batches share one final summary that leads with any failures, including in the closed box's notice; a finished proposal is released for another delete while other proposals are still running.
- Agents can correct their own issue and pull-request conversation comments:
  `jailbee issue comment-edit ID --body …` stages a `comment_edit` issue-outbox
  action, and the read-only `jailbee issue comments N` lists comment ids
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)). The host refuses
  the edit unless the publishing account wrote the comment and it is unchanged
  since staging, and the plan shows the change as a line diff. Orchestrator
  publication needs the new `comment_edit` issue kind. `jailbee pr comment-edit ID`
  does the same for a submitted PR review (line) comment or reply, as a
  `comment_edit` action in the PR manifest. Orchestrator publication of it needs
  its own right, `publish.pr_comment_edits` (`--publish-pr-comment-edits`),
  beyond `publish.pr_reviews`; a comment of a pending review is refused when staging,
  and one refused edit holds back the rest of its manifest. Turning `publish.pr_reviews`
  off also clears the edit right (the dashboard has a row for it too), and only pending
  edits need it.
- Native GitHub sub-issues and "blocked by" dependencies through the issue
  outbox: `jailbee issue sub-issue PARENT CHILD` and `jailbee issue blocked-by
  ISSUE BLOCKER` (`--remove` to drop a link) stage `sub_issue` and `dependency`
  actions, either side may be `@REF` for a create in the same batch, and
  `jailbee issue create --parent N|@REF --blocked-by N|@REF` stages the create
  followed by its links. The host refuses an add that already exists, a
  removal that does not, a child that already has another parent, a direct
  blocked-by cycle within a batch, and a pull request on either side. Orchestrator
  publication needs the new `sub_issue` and `dependency` issue kinds
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- Agents in containers are told to write local file references as Markdown links
  with a repository-root path and `#L<line>`, so the web dashboard's file reader
  opens them instead of showing bare file names. The instruction is in the
  built-in container preamble and the **jailbee-container** skill; running
  containers pick up the preamble in their next agent session.

### Changed

- Deliberate agent messages stand out in web toasts and the notification list with a yellow tone and a megaphone icon. They remain informational and expire as before.
- The web session card menu uses matching minimize and expand icons, and Compact transcript uses a density icon.
- Remote SSH uploads use fewer Incus execs, and the SFTP/SCP file-size limit
  rises from 2 GiB to 64 GiB by default. Override it with
  `remote.ssh.max_file_size` (bytes). The audit log names the reason when a
  write or resize exceeds the limit.
- Web container cards keep a stable height
  ([#267](https://github.com/VRTFinland/jailbee/issues/267)): the runner line and
  the metrics row are always drawn, with a dash where a value does not apply, and
  the agent timeline's area is reserved while its card field is enabled. Baseline
  exceptions move from their own row into the attention slot as an icon with a
  count; its tooltip names them, and a click opens the exception links in a
  popover. The icon shows whatever card fields are on.
- Terminal dashboard table shortcuts follow the container's root menu
  ([#248](https://github.com/VRTFinland/jailbee/issues/248)). `i` opens **Agent**.
  The old direct table shortcuts `s` (Start), `f` (Fork), `R` (Rename) and `c`
  (Credential group) no longer run those actions from a row. Open **Lifecycle**
  with `l` for Start, Fork or Rename, or **Agent** for Credential group.

- Dashboard actions: choose the base branch when creating a container in the
  browser; destroy a container even while it is being created; see the elapsed
  time, limit and settings when an autostart step times out; and review Outbox
  publication plans together before applying the approved proposals
  ([#242](https://github.com/VRTFinland/jailbee/issues/242)).
- The built-in Codex profile routes Astra and Sol to GPT-6.2. Egress add and
  remove take multiple entries in one validated batch, with the container
  before or after them. The web dashboard aligns the 5h and 7d quota bars,
  puts usage figures inside the transcript context bar, uses amber, orange
  and red for load indicators, and keeps content width in Settings only
  ([#238](https://github.com/VRTFinland/jailbee/issues/238)).
- Dashboard context menus use the same container actions in the web view and
  compact cards. Web submenus fly out beside their parent on wide screens with
  a fine pointer and replace the menu on narrow or touch screens; quick-action
  chips show short titles. In the terminal, menu headings are separate from
  actions, Snapshots, Mounts, Services and Orchestration drill into submenus,
  and `Q` opens Notifications over panels including the Outbox
  ([#236](https://github.com/VRTFinland/jailbee/issues/236)).
- `make install` installs runtime dependencies from `uv.lock`, including the
  SSH extra and excluding development and docs groups, instead of silently
  resolving newer versions on each reinstall. Package metadata also excludes
  OpenTelemetry API 1.46+, whose keyword-only logging API is incompatible with
  FastAPI 0.165.1. The dashboard and FIDO2 setup explicitly disable FastAPI's
  unused native telemetry, so an available or unrecognised OpenTelemetry provider
  cannot activate it and crash WebSocket connections.
- `jailbee inbox ls` lists only messages and failed/refused statuses by
  default, matching the dashboard INBOX count; `--all` adds the
  queued/started/done success acks, and a `status:<state>` filter still lists
  them. Each line ends with the item's age, `jailbee inbox read` output
  includes `created_at`, and the inbox monitor's announcements end with the
  item's age and the sending child's state, e.g. `(2d old; child destroyed)`
  ([#198](https://github.com/VRTFinland/jailbee/issues/198)).
- The web dashboard polishes its answer sheet and full-width footer, adds
  independently selectable interface scale and color palettes, groups container
  families into equal-size cards, and adds session context, maximized details,
  answer cards and conversation-level container actions. It also sanitizes question
  Markdown, improves failed-send recovery and reloads stale clients after a build
  change without discarding drafts ([#191](https://github.com/VRTFinland/jailbee/issues/191)).
- Claude launches also pass JailBee's managed settings with `--settings`, so
  remote organization settings no longer suppress the inbox follower, plugin
  hooks or unattended policy. Autostart, resume and the Claude AI PR preset
  work without a base rebuild; rebuild the base for hand-typed `claude` and
  `claude-jb`. Explicit settings flags are preserved and the plugin loads once;
  settings belonging to a later shell command do not suppress the fallback.
  `jb apply` syncs the updated in-container skill guidance separately.
  `jb doctor` and interactive login notices explain remaining IDE and managed-only
  policy limits and the admin-console remedy
  ([#170](https://github.com/VRTFinland/jailbee/issues/170),
  [#172](https://github.com/VRTFinland/jailbee/issues/172)).
- `jailbee inbox send message --kind done` refuses locally with exit 1 when
  called inside a linked worktree or while the container repository has linked
  worktrees registered. The controller removes them before reporting completion;
  other message kinds remain available. The child skill now puts subagent-to-controller
  reporting first, and the child preamble tells the controller to pass that rule on.
- `jailbee git retarget` accepts already-fetched upstream branches as bases,
  without creating a local host branch. Its CLI, dashboard and shell-completion
  candidates now match the new-container base picker (local branches first,
  then upstream-only branches); the current base is omitted from the picker.
- PR AI text and branch-name generation are opt-in: `pr.ai_description` and
  `pr.ai_branch` now default to `false`. `--ai` enables both for one run;
  explicitly enabled config retains the interactive offer (default No).
  Explicit `--title` or `--body`, or a pending outbox description for the PR,
  skips the agent run and its question, including in submodule PR flows.
- Successful broker destruction of a child marks read only the unread,
  broker-generated `idle` notices snapshotted for that child before destruction.
  Other messages, children and orchestrators are unaffected
  ([#166](https://github.com/VRTFinland/jailbee/issues/166)).
- Host-wide agent instructions start with a five-line JailBee preamble pointing
  to the container and child skills. Service, network and GitHub guidance lives
  in the container skill, including service descriptions, live host status and
  model guidance. `jailbee apply` refreshes the text for existing containers
  without a restart ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- The dashboards and `jailbee ls` show the sync comparison in one **SYNC**
  column: a fixed three-terminal-cell target-marker slot, aligned ↑/↓ commit
  counts, then the diff. PR-bound containers compare with the PR head the host
  last fetched (`refs/jailbee/pr/<N>/head`), so ↑ reads "push needed" and ↓
  "someone else pushed"; SYNC shows dim `pr`, or yellow `pr?` when the host
  branch stands in ([#145](https://github.com/VRTFinland/jailbee/issues/145)).
  A successful push to the PR's own head branch refreshes that comparison
  immediately, without waiting for the next automatic fetch
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
  Orchestration children (including PR children) compare with their
  orchestrator ahead of a PR binding: ↑ counts commits not yet imported, ↓ the
  orchestrator's commits they lack (its HEAD as the dashboard's previous
  pass saw it), and SYNC shows dim `⑂` or yellow `⑂?` when the host branch
  stands in. A fork (`jailbee fork`) is an independent line of work and
  compares with its own PR head or host branch, not its fork source
  ([#195](https://github.com/VRTFinland/jailbee/issues/195)). The target marker appears once per row, not in separate fields or
  MERGE. The legacy `target_diff`, `ahead_count` and `behind_count` columns
  remain explicitly selectable without markers; SYNC sorts by diff size and
  those count fields sort by their own values. Saved dashboard sets migrate
  once to SYNC, leaving explicit YAML lists and host-count columns unchanged.
  SYNC is table-only (`git_status` supplies structured JSON), remains among the
  last columns dropped in narrow listings, and truncates long diffs on phones.
  Clean Qt cards omit the git row; standalone cards pad only their own counts.
  Default JSON is unchanged. The details card shows a git row per target (host branch, PR
  head) with its ↑/↓ and short sha, the sync target marked, and JSON
  `git_status` gains `sync_target`, `host_ahead_count` and `host_behind_count`.
  The card also gains a `⑂ <orchestrator>` row with the orchestrator's sha and
  pass age. The web dashboard card's git indicator shows the same comparison:
  an icon naming the target (host branch, orchestrator, PR head), ↑/↓, the
  diff, a `?` when the host branch stands in, and the compared ref in its
  tooltip ([#195](https://github.com/VRTFinland/jailbee/issues/195)).
  Plain `jailbee ls` has no previous pass, so a PR-bound child there keeps
  comparing with its PR head.
- `jailbee review apply` and `jailbee issue apply` are now `jailbee outbox
  apply` limited to PR or issue proposals, with the same prompts, output and
  exit codes ([#144](https://github.com/VRTFinland/jailbee/issues/144)). Each
  run publishes one manifest, named as `[<container>] [<manifest>]` or picked
  when omitted, instead of every pending manifest at once. Script-visible
  exit codes change: with nothing pending both now exit 2 (they exited 0 with
  "Nothing pending"), and off a terminal a missing manifest exits 2 even when
  exactly one is pending, because the destructive picker never auto-takes it.
- `jailbee outbox resolve [<container>] [pr|issue/<manifest>] [<action>]` settles
  an uncertain PR or issue action in one place
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)): `--applied --url
  <url>` (plus `--issue <n>` for an issue create) records that it landed,
  `--retry` forgets the outcome. `jailbee review resolve` and `jailbee issue
  resolve` remain as aliases, and the hints printed after an uncertain
  publication, a refused clear or a destroyed container name the new command as
  a runnable line (`jailbee outbox resolve <container> pr/<manifest> <index> …`).
  It asks for the container first, then one picker over its uncertain PR and
  issue proposals, and asks a PR's mode and URL on a terminal like an issue's.
  Over remote SSH it is classified like its aliases.
- Publishing in the outbox manager covers PR creations too: `p` on a
  description awaiting its PR, or on a pinned source awaiting its push, runs
  `jailbee pr push` (or `submodule pr push`, `pr push
  --source-manifest`), and the separate `c` key is gone. The terminal dashboard
  publishes PR and issue proposals through its shared action runner, including
  over SSH: questions are modals, output stays in the dashboard and the
  notification queue retains success URLs or failure reasons. The standalone
  manager still hands over its terminal for PR creations. Marked rows of both
  kinds share one question; manifests publish first, then each PR creation in
  turn, and the first that fails or is cancelled stops the rest. `jailbee
  outbox apply` likewise hands such a proposal to `pr push` instead of exiting
  2 with a push hint ([#144](https://github.com/VRTFinland/jailbee/issues/144)).

### Removed

- The retired command spellings `jb claude …` (use `jb account …`), `jb
  chrome-pool …` (`jb pool …`), `jb submodule checkout` (`jb branch`), `jb net
  unregister` (`jb repo rm`) and `jb net install` (`jb setup --yes --only
  timer`). Running one exits 2 and names the replacement. See
  [Upgrading to 2.0](https://jailbee.gisgro.io/docs/upgrading-to-2.0/).
- The flags `jb new --claude-group`, the already-ignored dashboard
  `--interval`/`-i`, `--git-interval` and `--no-git`, and `jb remote ssh serve
  --shell`/`--no-shell`; they now fail as unknown options. An `ssh … shell`
  request to the remote SSH service is refused with a message naming `console`.
  See [Upgrading to 2.0](https://jailbee.gisgro.io/docs/upgrading-to-2.0/).
- `github.api_tokens` and `credentials.repos` in `global.yaml` are no longer
  read and fail the config load. Repo-scope egress overrides in `state.sqlite`
  stay applied until migrated, but a command that loads the repo's config exits
  1 naming them. Each error names `jailbee config migrate`, which moves them
  into the repo's host-local file and keeps doing so until 2.1.0. See
  [Upgrading to 2.0](https://jailbee.gisgro.io/docs/upgrading-to-2.0/#config-migrate).
- The Qt dashboard: `jb gui`, `jb dashboard --gui` and `--foreground`, and the
  `jailbee[gui]` install extra. `jb dashboard` (terminal) and `jb serve` (web)
  are the two dashboards; `jb gui` exits 2 and names them. A global
  `default_command: gui` still loads and opens the terminal dashboard with a
  notice, and `jb doctor` warns about it. The state database drops the stored
  Qt window state on first use. See
  [Upgrading to 2.0](https://jailbee.gisgro.io/docs/upgrading-to-2.0/).
- The 1.x config spellings that still loaded with a deprecation notice: the
  pre-1.0 `.gie/` config directory (`git mv .gie .jailbee`), the top-level
  `chrome:` block (`browsers.chrome`), `claude_credentials:` (`credentials:`),
  the `ai_pr_*`/`pr_prompt` keys on the Claude agent (`pr:`),
  `remote.ssh.shell` and `default_entrypoint: shell` (`console`),
  `remote.ssh.gui` (`rdp` and `waypipe`), a step's own `network:`/`mounts:` in
  autostart (set them on the stage), the `dashboard:` column keys
  (`fields`, `hide`, `auto_hide`, and the whole block in a repo or host-local
  file), `golden.python`, and `orchestration.default_runner`
  (`agents.default_runner`). A config holding any of them now fails to load
  with one error that lists every hit with its file and fix. `jailbee config
  migrate` no longer rewrites them, the dashboards no longer import columns
  from config, and the `ls` column aliases `claude`/`claude_group` are gone
  (use `group`). See
  [Upgrading to 2.0](https://jailbee.gisgro.io/docs/upgrading-to-2.0/#removed-config-keys).
- The hidden, deprecated `jailbee review ls`, `review show`, `review drop` and
  `issue show`. Use `jailbee outbox ls`, `outbox show` and `outbox drop`
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- Inside a container, `jailbee outbox drop`. `jailbee outbox discard
  issue/NAME` (or `pr/NAME`) now removes a staged proposal and `outbox discard
  --draft NAME [--kind issue|pr]` a draft; with no target it asks which one (a picker on a terminal, exit 2
  naming the candidates otherwise); there is no alias. The host's
  `jailbee outbox drop` is unchanged
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).

### Fixed

- Restoring a Claude session from another window no longer starts an extra fresh
  Claude window ([#286](https://github.com/VRTFinland/jailbee/issues/286)).

- Claude Code's updated Bash/Monitor wrappers are recognised around inbox
  waiters, including the `LD_LIBRARY_PATH` sanitizer and the newer `rm` guard.
  A child with only the waiter is no longer treated as busy for agent-only
  restarts. An opaque wrapper whose command is absent from argv still blocks
  restart with an explicit reason ([#257](https://github.com/VRTFinland/jailbee/issues/257),
  [#279](https://github.com/VRTFinland/jailbee/issues/279)).
- An orchestrator inbox no longer keeps the broker's obsolete agent-exit and
  API-error `blocked` notices unread: they are marked read when the child is
  destroyed, when its `done` report is delivered and when a restart of it is
  confirmed alive, so a new orchestrator session is not re-announced stale
  notices. Child-sent messages stay unread
  ([#198](https://github.com/VRTFinland/jailbee/issues/198)).
- Pulling a container into a fetched-only base no longer creates the host's
  local base branch at the container tip without checking the upstream history.
  It fast-forwards only when the fetched base is included; diverged histories
  require the existing `--checkout` merge flow. Base-anchor refresh on start
  also falls back to the fetched upstream ref when no local base exists.
- Container restarts stop successfully before detaching runtime sockets, so a
  failed or still-running shutdown no longer strands a running container's GUI
  or fails immediately on Incus's "busy running a stop operation" error.
  Conflicting instance operations get a bounded retry, a stuck stop includes
  diagnostics and a `--force` hint, and restart refuses while a live JailBee
  stop job is running.
- A newly spawned child's creating row appears beneath its orchestrator from the
  first dashboard refresh, rather than moving there after the instance appears
  ([#146](https://github.com/VRTFinland/jailbee/issues/146)).
- An own-branch PR source proposal no longer competes with "container branch"
  in the PR picker or fails an update by colliding with the container's own
  PR label. The PR menu and outbox publish use the same normal PR flow, push
  the tip with the staged description and preserve its binding; an older
  own-branch pin warns about newer commits. A matching source without a description
  remains retryable after a rejected push or reported PR lookup error; interruptions
  still require outbox resolution. Unselected own proposals and differing
  bases are reported; explicit source publication rejects conflicting branch and
  outbox flags. `pr source` now directs own-branch
  descriptions to `pr description --new`, with `--allow-same-commit` for a
  deliberately separate pinned head. Dashboard action exceptions remain in
  the notification and output log instead of leaving only the manifest text
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- **Successful background jobs no longer flash as dead.** A snapshot now keeps
  its gathered job liveness instead of rechecking an exited worker against an
  older phase. Autostart, create, start/restart and destroy stay consistent in
  the dashboards, `jailbee ls` and `jailbee job ls`; a worker killed mid-job
  still shows as dead ([#149](https://github.com/VRTFinland/jailbee/issues/149)).
- Deleting from the terminal dashboard's Outbox box or `jailbee outbox` no
  longer freezes the interface. Revision checks, drops and post-mutation
  reloads run in the background with a busy line; navigation stays usable,
  concurrent mutations are refused, and a closed dashboard box reports the
  result as a notice. PR-creation preflight listing is asynchronous too; a
  `pr push` whose box was closed meanwhile is not handed the terminal (a notice
  says so), and quitting `jailbee outbox` waits for a running mutation
  ([#144](https://github.com/VRTFinland/jailbee/issues/144)).
- **A dashboard left running across a JailBee upgrade stops instead of
  fighting the newer state service.** The "newer wins" rule only applied when
  both sides spoke the same protocol, so an older dashboard of a different
  protocol shut the newer service down and the two kept replacing each other.
  The older dashboard now stops with "jailbee was upgraded; restart this
  dashboard" ([#146](https://github.com/VRTFinland/jailbee/issues/146)).

- **`jailbee apply` refreshes the GitHub token in running containers.** A
  rotated token no longer waits for a profile change that restarts them
  ([#149](https://github.com/VRTFinland/jailbee/issues/149)), and removing the
  token or disabling `github` now deletes it from the containers on apply,
  start and restart. Shells and agents that are already open keep the old
  token until reopened.
- Attachment confirmations in PR creation, submodule PR creation, PR description
  updates and uncertain upload recovery now use the prompt channel instead of
  reading an unattended terminal. Non-interactive runs require explicit consent;
  upload recovery continues to support `--yes`.
- Queued child spawns and ordinary restarts check the current orchestration
  grant before each dispatch. Lowering `max_running_children` leaves running
  children untouched and holds queued work until the count falls below the
  new limit; raising it makes the additional slots available
  ([#142](https://github.com/VRTFinland/jailbee/issues/142)).
- A container created in the background no longer keeps showing as running
  after its autostart finished
  ([#210](https://github.com/VRTFinland/jailbee/issues/210)). The worker log
  now ends with `Autostart: done in …` (or how it failed or was cancelled),
  the job is released before the optional GUI autostart, and that launch is
  given up after five minutes with a log line of its own, stopping any
  `incus` call it still had running. A zombie worker, or a worker pid since
  reused by another process (told apart by the kernel's start time, not the
  clock), now reads as a dead job. The terminal dashboard no longer shows a
  detached create as running while a helper it started (an ssh connection
  master, a credential cache) holds its output open. The state service logs
  a gather that runs over a minute, while every dashboard shows the previous
  snapshot.

## 1.8.9 - 2026-11-17

Run `jailbee apply` after upgrading to refresh the installed issue, PR-review
and usage skills with the image-staging and upload-recovery workflows.

The LiteLLM proxy pin remains at 1.106.0; the Azure credential warning in
[1.8.8](#188---2026-11-16) still applies. The upstream fix in 1.106.9 has not
met the required seven-day minimum age or artifact review.

### Added

- GitHub issue and pull-request proposals can include PNG, JPEG, GIF and WebP
  images. Stage images with issue manifests or `--attach ID=PATH` on supported
  PR commands, then place them in Markdown with `attachment:ID`. Staging
  captures immutable copies; the host uploads them only after approval covering
  both the text and files. Upload receipts survive retries, and uncertain
  uploads must be reconciled with `jailbee outbox attachment-resolve` before
  retrying. Images are published as-is: remove sensitive content and metadata
  before staging. Dropping a proposal cannot retract an uploaded GitHub asset.

## 1.8.8 - 2026-11-16

The LiteLLM proxy pin remains at 1.106.0. Custom Azure deployments may be
exposed to
[GHSA-2rwg-2wh4-7c4f](https://github.com/BerriAI/litellm/security/advisories/GHSA-2rwg-2wh4-7c4f);
the built-in ChatGPT routes do not meet the advisory's prerequisites. See the
[security guidance](docs/litellm.md#security-and-limitations) before using an
Azure route. The upstream fix in 1.106.9 still needs the required age and
artifact review before the pin can move.

### Added

- In-container agents can stage adding issues and pull requests to GitHub
  Projects v2 boards, changing their fields, and removing them with
  `jailbee issue project`. Commands use the committed `github.project` default
  when no board is specified, support same-batch `@REF` targets, and stage
  multi-field changes atomically. Publication checks for changed membership and
  field values before applying a proposal; retries retain partial progress.
  Staging can read only configured or explicitly granted boards. Orchestrators
  can receive board-scoped publish rights, editable in the terminal dashboard
  ([#115](https://github.com/VRTFinland/jailbee/issues/115),
  [#116](https://github.com/VRTFinland/jailbee/issues/116)).
- Orchestrators can cancel a queued spawn or restart with `jailbee inbox send
  cancel --request ID` (or `--child SHORT`) before resending with a different
  runner. Cancellation frees the name and settles the original request as
  `refused`; already-started children still need `stop`/`destroy`
  ([#113](https://github.com/VRTFinland/jailbee/issues/113)).
- `jailbee inbox send stop` accepts `--until done` and `--json`, like `spawn`
  and `restart`, for scripted waits
  ([#122](https://github.com/VRTFinland/jailbee/issues/122)).

### Fixed

- The dashboard swap meter excludes swap-cached and zswap-resident pages,
  reporting memory actually swapped out rather than all occupied swap slots.
- `jailbee inbox wait --timeout none` no longer mistakes a long broker round
  (child imports, destroys, inventory calls) for an unreachable broker when
  its individual steps finish within the watchdog timeout. Keepalives are
  sent between steps; a single step that blocks longer than the watchdog can
  still interrupt the wait with exit 4
  ([#123](https://github.com/VRTFinland/jailbee/issues/123)).
- `jailbee inbox send restart --agent-only` accepts a live idle agent whose only
  background commands are childless inbox waiters, including the container's
  Python wrapper. Parent shells must contain a single waiter invocation.
  Claude Code's Bash-tool wrapper is recognised across setup-prefix changes;
  queued work, compound-command waiters and unparseable wrappers refuse.
  Process and session evidence is rechecked immediately before replacing the
  agent window. Other
  work, subagents, permission prompts and changed/unreadable state still refuse
  relaunch with a reason
  ([#121](https://github.com/VRTFinland/jailbee/issues/121)).
- An immediate `jailbee inbox send restart` after a successful `send stop --wait`
  no longer reads the broker's stale running state and refuses with "stop it
  first"
  ([#122](https://github.com/VRTFinland/jailbee/issues/122)).
- Container PR and issue staging commands now print a valid single-proposal
  publish hint: `jb outbox apply <container> pr/<name>` or `issue/<name>`,
  instead of a positional manifest argument rejected by `jb review apply`
  and `jb issue apply`
  ([#112](https://github.com/VRTFinland/jailbee/issues/112)).
- Vanished publishers no longer leave accepted-request records indefinitely or
  pass their hourly publish budget to a new container with the same name.
- The broker drops vanished containers' status probes, failed socket-attach
  retries, orphaned socket listeners and diagnostic caches even during idle
  rounds. Reusing a name no longer inherits probe delays or suppresses warnings
  from the new instance.
- A plain container reusing a destroyed child's name could be refused as a child
  when staging issue or PR actions. The broker now keys its prepared-role cache
  by instance UUID and drops vanished instances, so a new container cannot
  inherit the old child's role
  ([#114](https://github.com/VRTFinland/jailbee/issues/114)).

## 1.8.7 - 2026-11-10

### Fixed

- Fresh installs and upgrades picked up typer 0.29.0 (released 2026-11-09),
  which removed internals Jailbee relies on. Commands launched from a remote
  SSH dashboard session crashed with
  `ModuleNotFoundError: No module named 'typer._click.types'`. Jailbee now
  requires `typer<0.29`. An existing install recovers with
  `uv tool upgrade jailbee` once this release is out, or right away with
  `uv tool install --force jailbee --with 'typer<0.29'`.

## 1.8.6 - 2026-11-09

### Added

- A committed `.jailbee/config.yaml` may set `github: {enabled: false}` to
  disable GitHub integration for that repo even when enabled globally. A
  host-local override still takes precedence; all other GitHub settings remain
  host-only
  ([#104](https://github.com/VRTFinland/jailbee/issues/104)).

### Fixed

- New tmux windows and splits opened after `jailbee tmux`,
  `jailbee new --attach tmux`, or a dashboard tmux attach start in the
  repository checkout again, rather than
  `/home/dev`. This fixes a regression introduced in 1.8.1
  ([#105](https://github.com/VRTFinland/jailbee/issues/105)).
- `jailbee start` / `restart` now use a clone-mode container's committed
  `autostart` and `services` config instead of the host checkout's. This restores
  legacy startup steps when the host has migrated to services, and keeps profile
  and services-stage selection consistent. Foreground start/restart commands ask
  before widening network or mount privileges (`--yes` accepts). Background and
  dashboard boots, apply restarts, and explicit autostart reruns use the same
  source but fall back to the host config if additional approval would be needed
  ([#107](https://github.com/VRTFinland/jailbee/issues/107)).
- `jailbee net refresh`, run by the `jailbee-net-refresh.timer` every minute,
  listed every Incus instance about a dozen times per registered repo. Each
  listing makes incusd build every instance's full state, so on a host with
  many repos the timer kept incusd busy permanently. One refresh now lists
  instances once per repo
  ([#106](https://github.com/VRTFinland/jailbee/issues/106)).

## 1.8.5 - 2026-11-08

### Added

- `jailbee inbox send spawn|restart --wait --until done` waits for child readiness
  through queued and started statuses within one `--timeout`, so a follow-up message
  can be sent after exit 0. Both commands also support `--json` status output
  ([#90](https://github.com/VRTFinland/jailbee/issues/90)).
- `jailbee inbox send publish --wait --until done` waits for the final publication
  status within `--timeout`. `--json` returns structured issue action receipts,
  including created issue numbers and URLs in manifest order. `jailbee issue
  create --json` returns the staged manifest name for scripting
  ([#86](https://github.com/VRTFinland/jailbee/issues/86)).
- `jailbee inbox ls --wake-on TOKENS` filters unread items with the same kind/state
  syntax as `inbox wait`. `jailbee inbox read --ok-statuses` acknowledges all unread
  queued/started/done status replies in one call, leaving child messages and failures
  untouched ([#88](https://github.com/VRTFinland/jailbee/issues/88)).

### Changed

- The outbox moved to the host.
  **Before upgrading**, with the version you run now:
  - Drain the old outboxes through `jb outbox`: publish or drop every pending
    issue and PR proposal, and resolve uncertain publications. The old
    `~/.jailbee/{issue,pr}-outbox` directories are ignored afterwards.
  - Note that the old Sent history in `state.sqlite` is dropped, not carried over.
  - Do not plan to roll back to an older `jb` afterwards: `broker.db` then has a
    newer schema than that version understands, so downgrading is unsupported.

  After upgrading there is nothing to run: the broker restarts itself on the
  new version, re-stages the in-container app and skills, and attaches the
  socket device to running containers (`jb new` does so for new ones). If
  `jb doctor` reports the broker as not running, run `jb setup`.

  Every container now stages issue and PR proposals
  (and draft batches) over its broker socket into the host outbox store
  (`broker.db`), which also keeps each publication's per-action journal and the
  Sent log. Host commands (`jb outbox`, `jb issue`, `jb review`, `jb pr`) read and
  write that store without `incus exec`, so `jb outbox` is fast and works on
  stopped containers too, as do `jb review ls|apply`; an agent cannot edit
  publication progress. `jailbee review resolve` settles an uncertain PR action
  like `jailbee issue resolve` does for issues. Staging exits 4 when the broker
  is unreachable. Proposals are bound to the Incus instance, so a fork or a
  restored snapshot does not carry them. Destroying a container keeps only
  proposals with an uncertain publication outcome; `jb outbox` lists them as
  `<container>@<uuid>` until they are resolved and dropped
  ([#89](https://github.com/VRTFinland/jailbee/issues/89)).

### Fixed

- `jailbee inbox wait --timeout none` no longer hangs silently when the broker
  stops or hangs: keepalives detect stalled connections, and two minutes of
  continuous unavailability exits 4. Reconnects resolve the socket path again
  without repeating a waiter takeover
  ([#102](https://github.com/VRTFinland/jailbee/issues/102)).
- Broker sockets survive container reboots: the mount moves outside `/run`,
  where systemd's boot-time tmpfs hid it. The broker automatically re-attaches
  devices at the old mount path; no image rebuild or `jb apply` is needed
  ([#101](https://github.com/VRTFinland/jailbee/issues/101)).
- A message sent immediately after spawning a child is refused with a clear
  "still being created; message was not queued" reason and exit 1 until startup
  is confirmed, including before the child appears in Incus. Wait for the spawn's
  final readiness status before retrying; an early message is no longer mistaken
  for a message to a non-child ([#85](https://github.com/VRTFinland/jailbee/issues/85)).
- A competing `jailbee inbox wait` names the existing waiter's container PID,
  wait start time and command. `wait --replace` takes over an orphaned or lost
  waiter cleanly; the old wait exits 1 without consuming unread messages
  ([#87](https://github.com/VRTFinland/jailbee/issues/87)).
- The dashboard INBOX count includes only actionable unread messages and
  failed/refused statuses. Successful broker acknowledgements remain readable but
  no longer make an orchestrator look behind ([#88](https://github.com/VRTFinland/jailbee/issues/88)).

## 1.8.4 - 2026-11-07

### Added

- `jailbee repo ls` lists registered repositories and leftover Incus profiles, and
  `jailbee repo rm` removes a repository's containers, profiles, ACLs, state and
  unshared golden image after one confirmation (`--dry-run`, `--force`, `--purge`).
  The terminal dashboard offers it as `Remove repo…` (`R`). `jailbee net unregister`
  is deprecated in its favour.
- `jailbee inbox grant` summarizes the orchestration grant available to the container.
- Optional Docker image seeding for Docker-enabled golden images, with `jailbee base seed` and upgrade integration.
- `jailbee orchestrate messages` lists the messages the broker stores for a container, unread or with `--all` also read ones.
- `orchestration.message_retention_days` (default 30) sets how long the broker keeps read messages.

### Changed

- Every command, option and argument of the in-container `jailbee` (`issue`,
  `pr`, `outbox`, `service`, `config`, …) now has a description in `--help`.
- `jailbee destroy` also removes the container's host-side leftovers: its background
  job logs, orchestration queue and reservation entries, PR lock and published issue
  journals. Journals whose publication outcome is unknown are kept.
- The terminal dashboard switches a container's network (`Network: strict|loose`,
  `Extend loose…`) in the background instead of blanking the screen, and cuts a long
  BASE column at 20 cells like NAME.
- A restricted remote SSH session may save orchestration profiles when
  `remote.ssh.orchestration` allows orchestration, and the dashboard's Orchestration
  menu shows why grant edits are refused.
- `jailbee inbox wait` prints the woken message's id; the obsolete `--path` also prints the id.
- Orchestrators and children talk to the host broker over a per-container socket, and the broker's messages, spawn/restart queue and reservations, watch/supervision state, publication state and results, and manifest deduplication journal live in `broker.db`. Broker-bound inbox commands exit 4 when the broker is unreachable; invalid arguments exit 2, and `runners` lists local runners without grant filtering when the socket is absent. Send refusals are reported synchronously with exit 1, including without `--wait`; wait replies are not reported twice. Queries return the last completed state during long-running handlers. Durable host state is imported automatically on first use, with legacy files retained as `.migrated`. The file transport has no compatibility window: upgrade only when no orchestration is in progress; file waiters and unread messages are not carried over.

### Fixed

- A child that keeps using CPU while stalled (a hung build or test JVM) now produces a
  quiet-child wakeup: CPU use no longer counts as activity for `--quiet-after`
  ([#76](https://github.com/VRTFinland/jailbee/issues/76)).
- A Claude session resumed after a restart no longer opens beside an empty autostart
  agent when a client was attached with `jailbee tmux`.
- A child's own subagents no longer message the orchestrator: the `jailbee-orchestration-child` skill and the child spawn prompt say subagents report only to the child's agent, and that the child's agent runs long builds and tests itself as its container's controller.
- A broker `stop` whose clean shutdown runs out of its 120s budget now forces the child off and reports `done`, saying the stop was forced, instead of refusing and leaving a child only the host could stop.
- A `spawn --new --base` whose base does not resolve is refused at once instead of being queued and failing at creation.
- A reply to a relayed message now carries the id the recipient gave its own message in `in_reply_to`, whether the replier names the host item id or the original one; relayed items show that original id as `origin_id`.
- The broker no longer logs a traceback every round for a child Incus reports as busy; repeated per-child failures are logged once until they clear.
- `jailbee orchestrate show` prints the publish grant once, and container usage lines name `jailbee` instead of `python -m jailbee.container_main`.

## 1.8.3 - 2026-11-05

### Added

- Service health probes: a service with a `health` command whose probe fails
  is shown as `unhealthy` in `jailbee service ls` and the terminal dashboard
  (JailBee does not restart it). `jailbee service wait --until STATE` waits
  for a state, for agents inside the container and for scripts on the host
  ([#73](https://github.com/VRTFinland/jailbee/issues/73)).
- Service runtime arguments: `jailbee service start|restart` take
  `--env KEY=VALUE` and, for a service with `args: true`, `-- ARGS`. They
  apply once, or on every start with `--persist`; `--reset-args` clears them
  ([#74](https://github.com/VRTFinland/jailbee/issues/74)).
- Service status and log queries: an optional `status` command's output is
  shown by `jailbee service ls`, and `jailbee service logs` gains repeatable
  `--grep` and named `--filter`s (`logs.filters`), context lines
  (`-A`/`-B`/`-C`) and `--wait PATTERN` for output that has not appeared yet
  ([#75](https://github.com/VRTFinland/jailbee/issues/75)).
- Interactive Claude sessions resume after a normal JailBee stop and restart,
  with their original launcher, arguments and working directory. Needs
  `jailbee base build`.
- `jailbee autostart run` re-runs selected stages or steps (`--stage`,
  `--step`, `--failed`) in a running container. Each step's last outcome is
  recorded, containers with a failed step are marked `⚠`, and the terminal
  dashboard gains Autostart and Services menus.
- `claude-jb` sessions receive a generated profile model map before their
  instructions. Routes can describe model strengths with `description`, and
  profiles can opt out with `model_map: false`.
- A `jailbee-container` skill guides agents working inside a JailBee container.
  Staged host-wide instruction files contain a built-in JailBee preamble for
  agents configured with such a file (currently Claude Code). Set
  `agent_instructions: false` to omit the preamble.
- Forks (`jailbee fork` and orchestrator fork spawns) can seed Git-ignored
  build outputs from the source by btrfs reflink, configured with
  `fork.warm_paths` and overridden with repeatable `--warm PATH` or
  `--no-warm`. Other storage pools skip seeding with a note
  ([#72](https://github.com/VRTFinland/jailbee/issues/72)).
- Outbox Sent log: every review, reply, issue action, PR description and source
  PR published from an outbox (by you or by an orchestrator's publish grant) is
  recorded locally with its GitHub URL. Browse it with `jailbee outbox sent
  ls|show|clear`, the terminal dashboard's Sent tab and repo `Sent…` timeline
  (`o` opens the URL), or the Qt outbox dialog's Sent toggle.
- Opt-in orchestrator publish grants: request host-broker publication of the
  orchestrator's own issue actions, source PRs and bound-PR reviews, with
  per-kind/repository rights, repo caps, a sliding-hour rate budget and an
  audit log. Children never receive publish rights. Upgrade the host CLI and
  broker together: the optional `publish` grant-label key is not understood
  by older brokers. The staged container helper needs no base-image rebuild.
  The terminal dashboard's `Orchestration…` menu shows and edits the publish
  rights alongside the other grant fields.
- Built-in `none` and `all` autostart profiles are available alongside configured
  profiles. Restart commands and the dashboard can choose a profile and reset
  explicit service selections; `none` skips repository startup while preserving
  agent startup.
- In-container `jailbee issue`, `jailbee pr` and `jailbee outbox` commands
  stage and inspect GitHub proposals and batches for host review.
- Issue assignment: `jailbee issue assign ISSUE|@REF` stages assignee changes
  (`--me`, `--unassign-me`, repeatable `--add` and `--remove`) for host review.
  `@me` is the publishing account, resolved on the host at publish time, and
  the host refuses a change whose assignees no longer match the staged state.
  Orchestrator publish grants take two new issue kinds: `assign_self` (the
  publisher's own login only) and `assign` (any login, implies `assign_self`).

### Changed

- `jailbee ls` and the terminal dashboard show `⎈` before an orchestrator's
  name (a container holding an orchestration grant).
- The terminal dashboard's fitted column widths cap the NAME column at 20
  cells; a longer name ends in `…` and keeps its failed-autostart `⚠`. The
  details panel's title shows the whole label (`⎈`, alias and name) uncut.
- The terminal dashboard draws a stopped container's row dim.
- Child containers no longer stage GitHub writes; they send their orchestrator
  the exact proposal instead. Children with pending GitHub outbox proposals
  are kept for inspection. An externally stopped child without a recorded
  stop-time outbox check has unknown outbox state and is kept until restarted
  for inspection or explicitly force-destroyed.

## 1.8.2 - 2026-11-04

### Fixed

- A spawned child whose creation finished while the broker was refreshing its
  container list is no longer reported as `stopped unexpectedly during
  autostart` and left unsupervised. A creation or restart that really stops
  without an error now says whether the child was kept running (so a `stop`
  must come before a `restart`), and the broker log names the worker's log
  ([#71](https://github.com/VRTFinland/jailbee/issues/71)).

## 1.8.1 - 2026-11-03

### Added

- **Managed repository services.** A repo's `services:` block declares
  long-running processes with dependencies; `jailbee service` (inside a
  container) and `jb service` (on the host) list, start, stop, restart,
  refresh and tail them in tmux, in dependency order. Services are prepared
  and started automatically by reserved `services` stages placed among the
  `on_start` stages (several disjoint subsets allowed). `jb new --services`
  creates a light container that starts only the named services, and
  orchestrators can spawn children the same way. An elevated refresh, authorized
  on the host or by an orchestrator's grant, pauses a running agent, runs the
  prepare steps with the extra rights and resumes the same agent session.

- **In-container jailbee.** Containers carry a `jailbee` of their own, running
  the host's code mounted read-only at `/opt/jailbee/app`, so an agent can
  run `jailbee config validate` against the repo configuration it edits.

- **GPG keys over remote SSH.** With `remote.ssh.gpg`, a `jb remote ssh`
  client can forward its gpg-agent with one `RemoteForward` line; while
  connected, `gpg.enabled` containers decrypt and sign with the client's keys
  (for example a YubiKey), falling back to the host's agent when it closes.

- **Named autostart profiles.** Repos can select startup stages with
  `autostart.profiles` and `default_profile`; `new --autostart-profile` remembers
  the choice and `autostart profile` switches it later, starting missing setup
  and newly selected services without a restart. The terminal dashboard adds
  a Lifecycle picker and optional PROFILE column; orchestration spawn/restart
  requests accept the same selection. Configured profile names `none` and `all`
  are rejected at config load; `all` was already reserved.

- **Adopting and releasing children.** `jb orchestrate adopt ORCHESTRATOR
  CHILD...` brings existing containers of the same repo, running or stopped,
  under an orchestrator; `jb orchestrate release` detaches them again and
  revokes the rights the orchestrator gave them. Both are in the dashboard's
  Orchestration menu.

- **Orchestration profiles from a grant.** `jb orchestrate profile save
  CONTAINER PROFILE` (and the dashboard's Orchestration menu) saves a
  container's grant as a global profile, and a profile can carry a
  `default_runner` for its holder's children.

- **Runtime rights for children.** Orchestrators can grant and revoke a child's
  network, optional mounts and egress rights at runtime, timed or permanent;
  children can relinquish their own access. Loose permission includes narrower
  egress within the repo cap. `jailbee net egress add --for` also schedules
  per-container egress expiry.

- **Reusing and resuming children.** `jailbee inbox send restart --agent-only`
  relaunches the agent of an idle running child with a new runner and prompt,
  without a container boot or `on_start`; busy children are refused and
  services stay running. `--resume ID|last` continues a recorded agent
  session of that child instead of starting a fresh one, and
  `jailbee inbox children` shows each child's latest session. Runner models
  accept the `[1m]` suffix (for example `--model 'opus[1m]'`).

- **More flexible updates.** `jailbee inbox send update --ref REF` transports
  any ref or commit from the orchestrator's repo, and `--base BRANCH` a host
  base branch as spawn resolves it; without either, the orchestrator's current
  branch is sent as before. `--merge` merges the update into the child's branch
  after a conflict-free `merge-tree` check; a conflict refuses the update.

- **Waiting on children.** `jailbee inbox wait --wake-on` filters wakeups
  (by kind, or `msg:`/`status:` prefixes) without marking any message read; a
  child's first report after spawn or restart always wakes. `--timeout none`
  waits without a deadline. The `--quiet-after` watchdog names running children
  that have not reported done and show no activity (messages, agent events,
  commits or CPU). The broker reports a live prompted agent that sits awaiting
  input as `idle` — after 15 minutes by default, repeated at the same interval
  (`orchestration.idle_after_seconds`) — with the child's last message and
  recent output; detection uses the agent's session signal (currently Claude),
  not pane silence. Concurrent `send --wait` replies are reserved for their
  sender, and a second ordinary waiter is rejected.

- **Child status at a glance.** `jailbee inbox status` shows each child's agent
  state, activity, CPU, memory, latest commit, longest-running command and last
  message exchange without messaging it, and `jailbee inbox wait --digest
  DURATION` wakes the orchestrator once per period with that table
  ([#64](https://github.com/VRTFinland/jailbee/issues/64)).

- **Outbox: publish several proposals at once.** In the Outbox box and
  `jailbee outbox`, `Space` marks a row together with everything under it,
  and `p` publishes every marked proposal after one question showing each
  publication plan. Without marks `p` publishes the proposal under the cursor
  as before. A manifest is no longer limited to 50 actions.

### Changed

- **`jailbee inbox` replaces the `jailbee-inbox` helper** in containers, with
  the same subcommands and options. Run `jailbee base build` and
  `jailbee apply`; the bundled skills use the new name.

- **The built-in ChatGPT routes default to a 1,050,000-token context window**
  (was 272,000 since 1.7.0), which a ChatGPT subscription includes at no extra
  cost. `claude-jb -C 272k` still picks a smaller window for a session, and
  `context_window` on a route overrides the default. Run `jailbee apply` to
  update running containers.

- `jailbee tmux` and the dashboard attach through their own tmux session
  grouped with `autostart` (`tmux new-session -t autostart`), so each attached
  terminal keeps its own current window. The grouped session is removed on
  detach, and the next attach returns to the window last used.

- **Child containers message sparsely.** The child skill and spawn preamble tell
  children to message their orchestrator only when it must act or decide
  (question, blocked, scope change, done), not with progress notes that each
  cost the orchestrator a turn. ([#62](https://github.com/VRTFinland/jailbee/issues/62))

- The dashboard lists orchestration children indented under their
  orchestrator; plain forks are no longer indented.

- PR agent generation now requires consent: one No-default question covers the
  configured title/description and branch-name proposal. `--ai` skips the
  question; `--no-ai` skips generation. Non-interactive runs require `--ai`,
  including `--description` updates. Existing outbox text needs no AI consent.
  The policy covers submodule PRs, dashboards and remote SSH; Qt opens PR flows
  in a terminal for the question.

- `jailbee pr push` and the dashboards' **Create/update PR** offer pending source
  PR proposals from the outbox alongside the container's own branch. Explicit
  own-branch options skip the picker; non-interactive runs retain the own branch
  and print a pending-source hint on stderr.

- `jailbee ls` drops low-priority columns until its default table fits the
  terminal, with a notice listing hidden columns. Use `--wide` / `-w` to keep
  every column; explicit `--fields`, configured `ls.fields`, piped output and
  JSON are unchanged.

### Fixed

- An orchestrator now hears about a child agent that ends without reporting
  done, including a clean exit or a signal, and every child restart is
  verified to bring the agent up
  ([#56](https://github.com/VRTFinland/jailbee/issues/56)).
- An autostart stage naming an optional mount that is already attached no
  longer fails on the duplicate device, and leaves the mount attached when it
  ends.
- Scrolling a short Outbox preview in a narrow terminal no longer crashes the
  terminal dashboard.

## 1.8.0 - 2026-10-29

### Added

- **PR bindings.** `jailbee pr bind` / `unbind` and their submodule equivalents
  manage existing PR targets without pushing; both dashboards offer binding and
  unbinding. Forks inherit PR bindings, and PR creation offers targets named
  by pending outbox manifests. `jailbee pr ls` lists bindings, and
  `jailbee pr push --source-manifest <file>` publishes a pinned branch and
  commit from a PR outbox manifest as its own PR, independently of the
  container's own PR.
- **Container orchestration.** Grant a container bounded rights to spawn and
  manage child containers, exchange messages and import their commits through
  a host-side broker. Named profiles, repo-level restrictions, runner
  selection, dashboard controls and bundled orchestrator/child skills support
  the workflow. Grants made over remote SSH are bounded by
  `remote.ssh.orchestration` (defaults to the session's SSH permissions).
  The broker installs the `jailbee-inbox` helper into granted containers and
  their children; `jailbee base build` bakes it into new images. Run
  `jailbee apply` for the skills. A child's `done` imports its work into the
  orchestrator and, unless spawned with `on_done: keep`, destroys the finished
  child; `update` brings the orchestrator's branch into a child. Children can
  be spawned from a pull request or an explicit commit, and an imported branch
  can be staged for publication as its own PR. `orchestration.default_runner`
  (global, repo or local config) and `jailbee orchestrate grant --runner-agent
  … [--runner-profile …] [--runner-model …]` set the runner children start
  with when the orchestrator names none. The broker restarts itself when
  another jailbee version is installed. Spawn and restart confirm the prompted
  agent is alive after setup; the broker reports any later exit without accepted
  `done`, including exit 0 and signals, with status and recent output when available.
- **Any terminal works in containers.** `jailbee shell` and `jailbee tmux`
  teach the container the host's `$TERM` from the host's terminfo, and fall
  back to `xterm-256color` when that is not possible; before, a terminal the
  image did not know made tmux refuse to start with "missing or unsuitable
  terminal". The golden image ships Ghostty's `xterm-ghostty` (run
  `jailbee base build` to pick it up), and `jailbee tmux` lets image protocols
  pass through tmux and enables truecolor and hyperlinks for Ghostty and kitty.
- **Memory limit controls.** `jailbee mem` and the dashboard's Memory action
  set a container's memory limit; `default` clears its override. Limits below
  current use require confirmation.
- **Initial prompts for new and forked containers.** `jailbee new` and
  `jailbee fork` accept `--prompt FILE|-` to launch the primary agent with a
  task after all autostart stages finish. `primary_agent` selects that agent
  and also steers automatic PR-text generation; custom agents can define
  `prompt_args`.
- **Bulk cleanup.** `jailbee destroy --stopped` removes the repo's stopped
  containers after one confirmation. The terminal dashboard offers
  **Destroy orphans…** for marked orphan rows.
- **Outbox manager.** `jailbee outbox` and the terminal dashboard's Outbox entry open one list-based manager instead of the old picker chain: one-line summaries, expandable actions and comments, a rendered preview, deleting proposals/actions/comments with one confirmation, publishing (or publishing as a draft review) and clearing without leaving the dashboard, with a `Publishing n/total` indicator while actions are published. `jailbee outbox browse --all-repos` (or `a` in the manager) covers every registered repo. `outbox apply --dry-run -o json` prints the plan.
- **Draft PR review publication.** `jailbee outbox apply` and `jailbee review apply` can stage review comments and replies in an unsubmitted GitHub review for the host user to inspect and submit on GitHub; general comments stay in the outbox. Summaries are supported when creating a review. Existing pending reviews accept empty-summary inline comments and replies, but refuse nonempty summaries before adding that action's comments to avoid public edits after concurrent submission; add the summary in GitHub or stage an empty summary.
- **`jailbee outbox clear`** deletes eligible unpublished proposals in one or
  more containers' PR and issue outboxes, with a dry-run preview and protection
  for uncertain or partially published work. The terminal dashboard offers
  **Clear outbox…** (`[X]`) for a container or the marked ones, always confirmed.

### Changed

- **Breaking:** `jailbee pr` and `jailbee submodule pr` are command groups.
  Use `jailbee pr push <container>` instead of `jailbee pr <container>`,
  and `jailbee pr open` instead of `--open`; the submodule group follows the
  same pattern. The `jailbee git pr` alias is removed.
- **Containers inherit `defaults.memory` from the base profile** unless
  `--memory` sets an override. `jailbee apply` updates inherited limits live;
  forks without an override follow the default rather than their source's
  limit. Run `jailbee apply` after upgrading.
- **Dashboard layout and mount visibility.** Resize the details panel with
  `+`/`-`, reset it with `=`, or drag its top border; the height is remembered.
  Forks stay indented under their source regardless of sorting. MOUNT shows
  one letter per optional mount, coloured by attachment and remaining time;
  details list every available mount. The system line shows the host's load
  average.
- `jailbee review ls|show|drop` and `jailbee issue ls|show|drop` are deprecated in favour of `jailbee outbox ls|show|drop`; they still work and print a hint.
- **Dashboard: the agent's last message is rendered as Markdown.** The details
  panel keeps the message's line breaks and lays out its lists, headings,
  emphasis, code and quotes, with the clock on the first line and the rest
  hanging under it, instead of one quoted run of text. It is kept up to 3000
  characters (was 1000). HTML is shown as written and terminal controls are
  dropped, as in `jailbee outbox show`; history entries and the Qt tooltip stay
  one line.
- **`claude-jb`: the `codex` profile's Sonnet tier runs on GPT-6.1 Terra.** It
  maps to the new built-in route `terra-high` (`chatgpt/gpt-6.1-terra`, fixed
  `high`, 272,000-token window) instead of `sol-medium`, which stays built in
  for profiles that name it. To keep the old mapping, set
  `litellm.profiles.codex.sonnet: sol-medium`. Run `jailbee apply` to
  reload a running proxy.

### Fixed

- **Orphan commands work outside a repository**, including when launched by
  the dashboard from the home directory.
- **`jailbee apply` reconciles host mounts targeting paths inside the repo**
  on existing containers, including stopped ones, instead of applying changes
  only to newly created containers.
- **Container memory usage excludes reclaimable cache**, so the displayed
  usage better reflects pressure against the container's memory limit.

## 1.7.8 - 2026-10-23

### Added

- **`jailbee mac setup` (experimental): JailBee on a Mac in one command.** It
  builds a kernel with what strict containers need, creates an Apple
  `container` machine, installs Incus and JailBee in it and wires the Mac to
  it; re-running it resumes an interrupted setup or upgrades the layers whose
  input changed, and `jailbee mac doctor` lists the ones out of date. Apple
  silicon only, run end to end on one Mac. The hand recipe it automates is in
  the new [Apple container machine](https://jailbee.gisgro.io/docs/apple-container-machine/) page.
- **`jailbee orphan ls|tmux|shell|start|stop|destroy`** reach containers whose
  repo can no longer be found (directory moved or deleted, or its config no
  longer loads). In the terminal dashboard, Enter on an orphan row opens a
  small menu with the same actions instead of doing nothing.
- **`/etc/jailbee/container.json` in new containers** records the container's
  name, prefix, mode, branch, base, PR and fork source, so an agent inside can
  tell you which host command to run.
- **A `jailbee-bug-report` agent skill.** An in-container agent that finds
  JailBee itself misbehaving can stage a bug report against the JailBee
  repository through the issue outbox; a human publishes it on the host. The
  skill is copied into each agent's skills directory by `jailbee apply`.
- **`jailbee doctor` checks the kernel for strict containers:** bridge
  connection tracking (without it a strict container fails to start on an
  nftables `Protocol error`), AppArmor that is enabled but unusable, and
  btrfs POSIX ACLs while a btrfs pool exists.

### Changed

- **Containers use the golden image's fonts** instead of a bind mount of the
  host's `/usr/share/fonts`, so rendering no longer depends on the host
  distribution. A `host_mounts` entry adds host fonts beside the image's
  ([config](https://jailbee.gisgro.io/docs/config/)). Run `jailbee apply`.
- **Dashboard: a confirmation dialog dims the frame behind it.**

### Fixed

- **`jailbee branch` reports submodule alignment failures without a traceback.**
  If the superproject already switched branches, the error names that partial
  state and explains how to retry. Submodule update errors no longer assume
  that a commit is missing or a submodule is uninitialized.
- **`docker pull` keeps working after `jailbee net loose` on the work
  network.** The switch, and the timer's revert at the end of a loose period,
  removed the registry mirror's `/etc/hosts` row, so dockerd failed with
  `lookup jailbee-registry-mirror.incus ... no such host`.
- **Hosts without `/etc/localtime` or `/usr/share/fonts` can start
  containers.** The mounts pointed at missing sources and every start failed,
  as on a minimal VM image. The golden image now carries a UTC zone file
  instead of an empty placeholder. Run `jailbee base build` and
  `jailbee apply`.
- **A terminal without kitty's terminfo on the host works in containers.** The
  golden image ships `xterm-kitty` itself; the host-file mount stays until
  2.0.0 for containers built from older images. Run `jailbee base build`.
- **`jailbee base build` no longer fails when the dev GID is already taken by
  a system group** (GID 20 from a macOS account is Ubuntu's `dialout`); that
  group is renamed to `dev`.
- **The first `jailbee display up` on a fresh cloud image finds weston and
  waypipe.** Provisioning waits for cloud-init's first boot before
  refreshing apt.
- **`/etc/hosts` is readable by every user again.** Rewrites left it
  root-only, so non-root programs in a strict container ignored its pinned
  IPs. Run `jailbee apply` to fix existing containers.

## 1.7.7 - 2026-10-20

### Changed

- **The LiteLLM proxy is pinned to 1.106.0** (was 1.106.0rc1, now a stable
  release). An instance without `litellm.version` is reinstalled on the next
  `jailbee litellm up`; `jailbee apply` says when one is due.

### Fixed

- **Dashboard: expanding or collapsing a repo card's details no longer
  crashes the TUI.** The scrollbar thumb was sized from a line count measured
  at the panel's full width, then recomputed one column narrower for the
  actual render; when that narrower count landed exactly on the panel's row
  count, the position math divided by zero.

## 1.7.6 - 2026-10-20

### Added

- **Dashboard: clock times in the agent activity.** The tool line, the last
  message and each history row on a container card lead with a dim local
  `HH:MM`, so you can tell when each step happened.

### Changed

- **Dashboard: cards wrap and scroll instead of cutting.** A long line on a
  container or repo card continues on the next line, and a card taller than
  its room shows a window of its content with a scrollbar — the `… +N more
  submodules`, `- … N more` and message `…` rows are gone. Scroll with the
  wheel over the card, `PgUp`/`PgDn`, or a click on the scrollbar.
- **Dashboard: every scrollbar is a thin line.** The table, menus and pickers
  use the same `┃` thumb on a `│` track as the cards, instead of Textual's
  block bar.
- **Dashboard: the container card's footer holds only what no other row says.**
  The base branch, age, memory and CPU are gone (the git table, the table and
  the summary already show them); the mode, credential group and a fork's
  source stay.

### Fixed

- **Dashboard: the `[run …]` and `[dismiss]` links on the repo card react at
  once.** They are underlined under the pointer, and a dismissed notice
  disappears immediately instead of when the next refresh arrives.

## 1.7.5 - 2026-10-20

### Added

- **`/tmp` is disk-backed by default; a capped tmpfs is opt-in.** The golden
  image no longer mounts Ubuntu's RAM-backed `/tmp`, whose default size is half
  the host's RAM and which is charged to the container's memory. Set
  `container.tmpfs.enabled` (and `container.tmpfs.size`, default `1G`) to get a
  tmpfs back. Run `jailbee base build` and `jailbee apply` to pick it up.
- **Containers commit as the identity the host repo uses.** `jailbee new`
  and every start write `user.name` and `user.email` into the container's
  `~/.config/git/config`, as `git config` resolves them in the host repo, so a
  per-repo identity or an `includeIf` rule carries over. The signing settings
  follow when `gpg.enabled`. The new `git` block can override either field
  (`git.user`, refused in a repo's committed file) or turn the feature off
  (`git.identity: off`). `jailbee doctor` reports the resolved identity and
  fails when the name or email is missing.
- **More time in loose from the dashboard.** A loose container's
  `Network →` menu offers `Extend loose…`, which asks for a new TTL counted
  from now — no detour through strict. A bulk `Network: loose…` now extends
  the marked containers that are already loose instead of skipping them.

- **`jailbee base build` builds the golden image on the configured pool.**
  Which storage backend that is depends on your Incus setup; when the pool's
  driver is btrfs, the golden image is kept as a pool-native instance and
  `jailbee new` copies it, so a fresh container shares its blocks with the
  golden instead of duplicating them. Other drivers behave as before. Every
  rebuild keeps one golden version only and removes old dated golden
  archives. `jailbee base usage` and `jailbee disk-usage` report the golden
  instance. Run `jailbee base build` to pick it up; see
  [Storage](docs/storage.md).
- **`defaults.cpu_share` lowers containers' CPU weight against the host.**
  A percentage (1–100) written to the base profile as `limits.cpu.allowance`,
  so busy containers cannot starve the desktop while the CPUs are contended;
  an idle host still gives them every core. `jailbee apply` updates running
  containers live. See [Configuration](docs/config.md#defaults).
- **Dashboard: host status and per-container load.** A system status row shows
  host memory and storage-pool usage as htop-style bars (toggle it on the
  Visibility tab), and each container card lists its top CPU and memory
  processes, with memory and CPU bars in its summary row.
- **Dashboard: upgrade and deprecation advice on the repo card.** Owed
  `jailbee base build` / `jailbee apply` runs and config deprecation notices
  show on the repo card with run and dismiss links, and the menu offers
  "upgrade all".
- **Dashboard: bulk mounts and calmer actions.** Optional mounts can be
  mounted or unmounted over the marked containers. Start, stop and restart run
  detached and show the transition. Destroy and merge ask for confirmation,
  yes/no questions float mid-screen and answer to `y`/`n`, and `←`/`→` fold and
  unfold a repo.
- **`jailbee new` suggests fetched upstream branches as the base.** TAB
  completion and the dashboards' base prompts list local branches first, then
  the upstream branches already fetched.
- **Aliases may contain uppercase letters** and are matched
  case-insensitively.

### Changed

- **The BASE column always shows the base branch.** For a fork it used to show
  `⑂ <source>`; the source now appears in the container's details.
- **`jailbee init` no longer seeds a `~/.gitconfig` mount.** Existing entries
  keep working. Because git reads `~/.gitconfig` last, a mounted one overrides
  the per-repo identity, and `jailbee doctor` says so.
- **Remote SSH: waypipe and file transfer on by default, the RDP display opt-in.**
  `remote.ssh.gui` is split into `remote.ssh.rdp` (the shared RDP display,
  off by default) and `remote.ssh.waypipe` (native windows over
  `waypipe ssh`, on by default). `remote.ssh.files` now defaults to on when
  `commands.mode` is `full` and off otherwise. An existing `gui` keeps its
  meaning (`true` = both, `false` = neither); `jailbee config migrate`
  rewrites it. See [Configuration](docs/config.md#remotessh).

### Security

- **Each container reaches only its own waypipe server.** waypipe server
  sockets moved out of the shared display directory into one directory per
  container, mounted read-only into that container alone, so a container can
  no longer open windows through another container's `waypipe ssh` session.
  See [Security](docs/security.md#remote-gui).

## 1.7.4 - 2026-10-15

### Added

- **The outbox can publish a PR manifest to another repository.** A numbered
  PR manifest that names a repository which is neither the superproject nor
  one of its submodules was refused with no way through. `jailbee outbox
  apply`, the terminal outbox browser and both dashboards' Outbox entries now
  publish it after a warning that the repository is not the container's; the
  confirmation, or `--foreign` with `-y`, is the consent. A `pr: null`
  manifest is never sent elsewhere, and `jailbee pr` and `jailbee review
  apply` keep the repository lock.

### Changed

- **`agents.claude.plugins_enabled` no longer opens the npm registry.**
  `registry.npmjs.org` was on the allowlist of every strict-mode container
  with Claude enabled, although a GitHub-sourced plugin of skills, hooks and
  commands never reaches it — and since the egress filter sees only the
  hostname, an open npm registry lets a container upload anything with
  `npm publish`. A repo whose Claude plugins install from npm adds
  `registry.npmjs.org:443` to `egress_allow`; run `jailbee apply` to drop it
  from existing containers.
- **The registry mirror no longer reaches hosts other than registries.**
  Through the mirror's port, which every strict container with Docker can
  reach, a container could open a tunnel to any host or have the mirror fetch
  any URL — bypassing strict mode. The mirror now serves only its registries
  (rpardini's defaults and `extra_registries`), read-only. A registry outside
  those now fails to pull (`Forbidden`) until it is listed in
  `docker_registry_mirror.extra_registries`. `jailbee apply`, `jailbee new` or
  `jailbee registry up` update an existing mirror, and `jailbee doctor`
  reports whether it is locked down. `extra_registries` entries must now be
  exact hostnames: a wildcard (`*.example.com`) or a `:port` is a config
  error, since the mirror would admit every host under the wildcard and
  cannot serve a registry on another port.
- **The registry mirror runs rpardini/docker-registry-proxy 0.7.0** (was
  0.6.5). Pulls from gcr.io work again — 0.6.5 failed on its relative blob
  redirects — and Docker Hub's longer certificate chain verifies. The next
  `jailbee apply`, `jailbee new` or `jailbee registry up` switches an existing
  mirror over.
- **The update notice stays until you upgrade or dismiss it.** A newer
  release on PyPI is now named on every `jailbee ls` / `new` / `shell`, not
  once a day, and the dashboard shows it on a row of its own with a clickable
  **[dismiss]** that does the same as `jailbee dismiss update`.
- **The warning for a PR the container does not own is printed directly
  above the confirmation** in `jailbee outbox apply` and `jailbee review
  apply`, instead of at the top of the plan where a long description diff
  scrolled it out of sight.
- **The dashboards show a repo's warnings where they belong.** "local target
  behind fetched …" and "diverged from fetched …" used to sit in the dashboard's
  bottom border whichever repo was in view. They now appear in the affected
  container's details panel (terminal) or card (Qt) and on its repo heading,
  which carries a `⚠` and lists them in its details panel or tooltip. The same
  goes for a repo's own configuration notice. `jailbee ls` still prints the
  fetched-target notice once per repo and base.

### Fixed

- **Submodules that exist on only some branches.** `jailbee branch`,
  `jailbee git checkout` and pulls that check out or merge now remove a
  submodule the target branch does not have (keeping its git data and any
  ignored files) and bring it back on return; before, its directory stayed
  behind as untracked. The switch is refused if that submodule has uncommitted
  or untracked changes. `jailbee git push` sends the submodules of the commit
  being pushed rather than of the host's checked-out branch, and
  `jailbee git pull` no longer clones a new submodule into the host working
  tree when the host is on a branch without it. New submodule objects are
  stored under `.git/modules/<declared name>` without creating a checkout on
  the current branch; nested submodules are fetched parent-first, including
  ancestors of a selected leaf, and existing host submodule remotes remain
  unchanged.

## 1.7.3 - 2026-10-14

### Fixed

- **`jailbee destroy` asks only once.** Before, `jb destroy <name>`, `jb destroy --all` and the cleanup prompt after `jb git pull` asked "Destroy container …?", then checked git status, and asked a second time ("Destroying loses this. Continue?") if the container had unpushed work. Now the git check runs first and prints what would be lost, then the single "Destroy …?" prompt follows.

## 1.7.2 - 2026-10-13

No user-facing changes in this range, so there are no entries to add under Unreleased. Both commits are internal: a docs comparison note and a flaky-test fix.

## 1.7.1 - 2026-10-13

### Fixed

- **`jb base build` and the scratch first run work on a host that never ran `jailbee init`.** The missing `jailbee-loose` bridge is now created before the build container launches or the scratch profile is applied. Before, both failed with "Network not found". Declining the build still exits before changing anything.

## 1.7.0 - 2026-10-13

### Added

- An issue-outbox action can target any GitHub repository with
  `"repo": "github:<owner>/<name>"`, e.g. an upstream bug report. The plan and
  both dashboards mark it as a foreign repository, and `jailbee issue apply` /
  `jailbee outbox apply` ask a separate confirmation for it, or need
  `--foreign` with `-y`.
- **Remote SSH sessions can attach optional mounts.** `remote.ssh.mount_roots`
  lists the host directories a restricted session may bind (exact paths,
  read-only by default, optionally per repo), and `remote.ssh.mounts: true`
  allows every `optional_mounts` entry. `jailbee doctor` warns when a writable
  mount sits above a listed directory.
- **`jb pr` offers submodule PRs before publishing the superproject.** A
  checklist selects candidates on a terminal, `--yes` takes all and
  `--no-submodules` opts out. Both PR commands maintain reciprocal links in
  authored PR bodies, leaving foreign bodies untouched. Submodule failures
  do not stop the superproject PR but make the run exit 1.
- **Create/update submodule PR… in the dashboard's PR menu** when the
  container has submodule changes.
- **A details panel in the terminal dashboard.** A panel under the table
  describes the selected container: a summary, a line marking with a red `●`
  what the container is allowed beyond its repo's defaults (loose network,
  attached mounts with their remaining time, its own `jailbee net egress add`
  entries), its git state (including submodule changes) and the rest of its
  details. It is on by default; `v` hides or shows
  it, and the choice is remembered. The panel is dropped when the terminal is
  too short for it.
- **Agent activity in the dashboard's details panel.** For a container with a
  live Claude session (the one with the most recently written readable
  transcript) the panel shows its state with duration, how many subagents and
  shell commands run, the last tool call and the last message (wrapped, up to
  1000 characters), then, when there is room, the last events newest first.
  The Qt dashboard shows state, tool and a short message in the agent tooltip.
  `dashboard.refresh.agent_activity: false` turns it off (no transcript is read).
- **Bulk actions in the dashboards.** In the terminal dashboard Space,
  Shift+↑/↓ or Ctrl+click marks containers (`●`), and the menu then acts on all
  marks: start, stop, restart, network, clear name and destroy run in parallel
  with one notice per batch; destroy asks once and lists the risks; git push,
  pull and merge run once per repo. Esc clears the marks. The Qt dashboard
  selects several rows and offers the same menu on right-click. `jailbee git
  push` and `jailbee git pull` likewise take several container names.
- **Sorting and column order in both dashboards.** `<`/`>` pick the sort
  column, `I` reverses it and a header click sorts (▲/▼); rows sort inside each
  repo group. Shift+↑/↓ in Settings > Fields moves a column, and dragging a Qt
  header reorders them. Order and sort are remembered per front-end.
- **`jailbee rename`.** Gives a container an alias without stopping it: `ls`,
  the dashboards and every command show and accept the alias, while the real
  name never changes. `--clear` (or an empty answer) removes it. The dashboards
  have Rename… and a bulk "clear name".
- **`jailbee fork SOURCE [NAME]`.** Creates a container from another
  container's committed HEAD (the source must be running and clean), on
  `--branch` (default: the source's branch), with the usual `--net`, `--memory`,
  `--cpu`, `--storage` and `--credential-group` options. `jailbee ls` shows the
  source as the fork's base, and `jailbee git merge` starts its target picker
  on it. A fork of a PR review container keeps its untrusted head. The
  dashboard has Fork….
- **Optional mounts detach themselves.** `jailbee mount` takes `--for DURATION`
  (at most 24h; `never` or `--no-revert` keeps it), asks on a terminal, and
  retimes a mount that is already attached. The default comes from the new
  `mount_auto_revert` block (`enabled`, `after`, default `15m`; global and per
  repo) or an `optional_mounts.<kind>.auto_unmount_after`. `jailbee ls`, the
  details panel and the Qt cards show what is mounted and for how long.
- **`dashboard.refresh`** (`interval`, `git_interval`, `git`, `agent_activity`)
  in `global.yaml` sets the cadence of every dashboard, TUI and Qt, which now
  share one background state service that exits shortly after the last
  dashboard closes.
- **Native windows over `waypipe ssh`.** With `remote.ssh.gui: true`, a Linux
  laptop running Wayland can run `waypipe ssh -t -p <port> jailbee@<host>
  dashboard` and get a container's GUI apps as native windows on its own
  desktop; they close with the session. `jailbee display up` provisions
  waypipe in `jailbee-display`. See
  [Remote GUI over SSH](docs/remote-gui.md#native-windows-with-waypipe).
- **`jailbee new --storage POOL`** overrides `defaults.storage_pool` for one
  container (`jailbee fork` takes it too). The helper containers (egress proxy,
  LiteLLM and its state volume, registry mirror, shared display) are created on
  the pool `global.yaml`'s `defaults.storage_pool` names; `jailbee litellm up
  --recreate` and `jailbee net egress proxy up --recreate` move one. See
  [Storage pools](docs/storage.md).
- **`claude-jb -C 272k|1m|N|max|default` picks the session's context window**,
  up to a route's new `max_context_window`; `claude-jb --help` lists each
  profile's window and ceiling. Run `jailbee base build` to get it.
- **`jailbee litellm login --provider xai` accepts a pasted authorization
  code** (or the loopback callback URL) when the browser shows a code instead
  of redirecting.
- `--repo PREFIX` works anywhere on the command line (`jb chrome feat --repo x`),
  and the remote SSH top level accepts every command the remote console does,
  with `repos` and a `help` that lists the allowed commands.
- **`jailbee upgrade`.** After upgrading jailbee, runs `base build` and `apply`
  in every registered repo without restarting any container, dockerd or LiteLLM
  instance. A repo runs only what the release's upgrade notes owe it; `--force`
  runs both everywhere and `--dry-run` shows what would run.
- **Wildcard `egress_allow` entries and an always-on egress proxy.** `*.example.com`
  allows the domain and every subdomain, on ports 80 and 443
  (`*.example.com:8443` for one port), in strict mode, in `egress_allow` and with
  `jailbee net egress add`. They go through a Squid proxy container
  (`jailbee net egress proxy up|down|status`), so they reach
  tools that honour `HTTP_PROXY` and `HTTPS_PROXY`; other tools stay blocked. On
  the work network every container gets those variables from its first boot,
  in strict and loose mode, so adding or removing an entry works in shells and
  agents that are already running; `egress_proxy_always: false` limits the
  proxy to containers with a wildcard. Container-scope wildcards need the work
  network. `jailbee net egress ls` gains a `VIA` column, and `jailbee net
  status` and `jailbee doctor` report the proxy.
- **`jailbee console`.** An interactive `jb[<prefix>]>` prompt on your own
  terminal, with tab completion and history. It starts in the registered repo
  containing the current directory (or asks which), `use` switches repo,
  `dashboard` opens the dashboard and `exit` leaves. It applies no
  `remote.ssh` restrictions locally.
- **`default_command`.** A host-level key in `global.yaml` choosing what bare
  `jailbee` opens on a terminal: `dashboard` (default), `gui`, `console` or
  `help`. A broken `global.yaml` falls back to the dashboard with a warning.
- **`remote.ssh.network`.** Lets a remote SSH session widen a container's
  network — `jailbee net loose`, `jailbee new --net loose` and
  container-scope `jailbee net egress add` — which can open the host's LAN to
  it, so it is off by default.
  `jailbee net egress rm` on a container now works over SSH without it;
  `--repo` egress changes stay host-only.
- `jb chrome`, `jb firefox`, `jb browser` and `jb apps run` move a browser
  that is already open on another display (host, shared RDP display or a
  waypipe session) to the one you launch from, instead of opening the
  window on the old display. Asks on a terminal; `--move`/`--no-move`
  decide up front.

### Changed

- **A LiteLLM account belongs to the route, not the profile.** A subscription
  route (`chatgpt/` or `oauth: true`) sets `litellm.routes.<route>.account`,
  defaulting to the first account, and a profile is served by its routes'
  account, so a single-account setup never names one and renaming the only
  account no longer requires rebinding `codex`. A profile can mix providers
  (an xAI OAuth Haiku tier with ChatGPT tiers) but not two accounts.
  `profiles.<p>.account` is rejected with a pointer to the new key; with one
  account, delete the line; with several, move it to the routes.
- **The xAI subscription route is no longer experimental.** An `xai/` route
  with `oauth: true` (`jailbee litellm login --provider xai`) is now tested
  against a live SuperGrok subscription. The docs also name Claude Code as the
  recommended agent, and `claude-jb` through LiteLLM as the recommended way to
  use non-Anthropic models (tested with ChatGPT and SuperGrok subscriptions).
- **A menu's letters work in the terminal dashboard's table, without Enter.**
  With a container highlighted `g` opens `Git →`, `l` `Lifecycle →`, `t` attaches
  tmux, and so on; a repo header answers the repo menu's letters the same way.
  The separate quick keys `u`, `d`, `D`, `i`, `c`, `p` and `P` are gone — they
  are `g` `u`, `g` `d`, `l` `D`, `a` `i`, `a` `c`, `p` `p` and `p` `P` — and
  "Open shell" is now a menu entry (`s`). A few keys moved to make room:
  refresh is `F5`/`Ctrl-R` (was `r`), optimize is `O`, mouse is `M`, and in the
  menus Snapshots is `N`, autostart status `T`, prune `X` and Stop `H`. The
  *N selected* list has letters too, so `D` or `u` over marked rows still acts
  on all of them.

- **The terminal dashboard runs on Textual and takes the mouse.** Click a row to
  select it, double- or right-click it to open its menu, click `▾`/`▸` to fold a
  repo and `‹`/`›` to scroll the columns; menu, picker and suggestion entries and
  the settings tabs are clickable, and the row under the pointer is shaded. The
  wheel scrolls the table or list under the pointer without moving the selection
  (Shift or a horizontal wheel steps the columns), and a table taller than the
  terminal shows a scrollbar instead of "↑ N more" lines. Text questions and the
  `!` line edit like ordinary fields (←/→, Home/End, Ctrl-A/E/W/U/K, selection).
  Keys typed faster than the screen redraws — over a slow SSH link, or pasted —
  act in order, each on what the key before it opened. Menu and picker lists wrap
  from the last entry to the first; suggestion lists and the container table
  stop at their ends. `m` turns the mouse off for the session, and
  `dashboard.mouse: false` in `global.yaml` turns it off by default; with it
  on, most terminals still select text with Shift-drag.
- **The terminal dashboard scrolls sideways instead of hiding columns.** Every
  column keeps its width at any terminal size. When they do not fit, the first
  column stays put and `←`/`→` scroll the rest one column at a time; a dim
  `‹`/`›` marks columns out of view and the column at the edge is truncated
  with `…`. Columns no longer disappear or shrink as the terminal is resized.
- **The dashboards' default columns changed.** `mem` became `USED` and `MEM%`,
  `issues` became `OUTBOX`, `doing` is gone, and a new `LOOSE` column shows the
  remaining loose time. State, network and age cells are compact, with
  tooltips that explain them. A stored column set is migrated once, with one
  notice. `o` fits the column widths.
- **Dashboard menus regrouped.** The container menu gains a Lifecycle submenu
  and every entry a fixed key. Outbox leads the menu, as "Outbox (N pending)",
  while a manifest is pending. Egress changes and new containers run detached,
  so the dashboard stays usable and reports the outcome. Retarget and the
  new-container base take a typed branch with suggestions and Tab completion.
- **The default `loose_auto_revert.after` is 15 minutes**, up from 5.
- **The LiteLLM proxy is pinned to 1.106.0rc1** (was 1.103.1). An instance
  without `litellm.version` is reinstalled on the next `jailbee litellm up`;
  `jailbee apply` says when one is due.
- **A new or rotated LiteLLM API key no longer restarts the proxy.** `jailbee
  apply` and `jailbee litellm up` load a key that a route (or `litellm.extra`'s
  `model_list`) uses into the running instance, like any other route change, so
  open `claude-jb` streams keep going; an account's first `oauth` route is a
  reload too. Only a secret named by `extra` outside its `model_list` still
  restarts. The first `apply` after upgrading restarts each instance once.
- **Bare `jailbee` opens the dashboard on a terminal.** It used to print the
  help text; `default_command` picks something else. Without a terminal (a
  pipe, a script, `JAILBEE_NONINTERACTIVE`) it still prints help and exits 0.
- **Every command runs without arguments.** A value left out — a container,
  snapshot, port forward, job, manifest, group, key, or a free-text value such
  as `jailbee new`'s name or `jailbee exec`'s command — is asked for on a
  terminal. Off a terminal (or with `JAILBEE_NONINTERACTIVE` set) the command
  exits 2 naming the missing value and its candidates; the "which container?"
  error that exited 1 now exits 2 like any other missing argument.
  Destructive commands (`snapshot restore/delete`, `port rm`, `job clear`,
  `autostart cancel`, `issue resolve`, `outbox drop/apply`,
  `account group rm`, `remote ssh key rm`) ask even when there is only one
  candidate.
- **`jailbee net loose` and `jailbee new --net loose` over remote SSH need
  `remote.ssh.network: true`.** They were allowed by default, although loose
  mode can reach the host's LAN.
- **The host's Wayland display is attached on demand.** A container gets the
  host compositor socket on its first GUI launch (`jailbee ide`, `chrome`,
  `firefox`, `browser`, `apps run`, `exec -d --gui`) instead of on every boot,
  so a container that never opens a window cannot reach it. A GUI app started
  from `jailbee shell` needs the new `jailbee display attach` first; one started
  at boot (an autostart step) needs `gui.wayland: always`, the old behaviour. Each launch
  also replaces a socket a host re-login left dead, which used to need a
  container restart.
- **A container's agent can stage PR actions for a PR the container does not
  own.** A description fix, comment, reply or review naming any other PR of
  the same repository used to be refused outright. `jailbee review apply` and
  `jailbee outbox apply` now publish it after a warning at the top of the plan
  that names the PR and its author. The confirmation under that warning is
  the consent, so with `-y` such a manifest also needs the new `--foreign`.
  The repository check is unchanged. `jailbee pr`'s post-push offer still
  holds such a manifest back, and `jailbee review ls` lists it as `not bound`.

### Deprecated

- **`dashboard.auto_hide.hide_first`** in `global.yaml` has no effect: the
  terminal dashboard no longer hides columns, it scrolls (see Changed). The key
  still loads; `jailbee config validate` reports it so it can be deleted.
- The remote SSH `shell` entry point is now `console`: `remote.ssh.shell`,
  `remote.ssh.default_entrypoint: shell`, `ssh … shell` and
  `jailbee remote ssh serve --shell` move to `remote.ssh.console`,
  `default_entrypoint: console`, `ssh … console` and `serve --console`. The old
  spelling still works and is removed in 2.0.0; `jailbee config migrate --apply`
  renames the keys in `global.yaml`.
- The dashboards' `--interval`/`-i`, `--git-interval` and `--no-git` flags are
  ignored; set `dashboard.refresh` in `global.yaml`.

### Fixed

- **`GH_TOKEN` reaches the first tmux window of a new container.** The token
  was written after the autostart session existed, so `gh` in window 0 was
  unauthenticated.
- **`jailbee restart` no longer hangs for up to 10 minutes** on a container
  that will not stop. It stops through the same bounded path as `stop`, names
  what holds the container up, then starts it.
- **The `DIFF` cell no longer turns into `?` when a branch adds or removes a
  submodule.** The gitlink counts as one changed line.
- **`jailbee outbox show` renders Markdown bodies** like `review show` instead
  of printing them raw.
- **`jailbee git merge` can merge two containers on the same branch.** When
  both containers had their own commits on that branch, the merge always failed
  with git's "Not possible to fast-forward". It now works like `jailbee git push
  --merge`: it shows how many commits each side has and asks whether to make a
  merge commit; off a TTY it stops and names `--no-ff`. The new `--ff`/`--no-ff`
  flags decide in advance. The fast-forward hint also names the actual ref
  instead of `refs/jailbee/from/<source>/<branch>`.
- **opencode's model catalogue is reachable in strict mode.** Current opencode
  fetches it from `models.opencode.ai` rather than `models.dev`, which the
  `opencode` preset did not allow. Run `jailbee apply` to pick it up.
- **The `AGENT` column's duration follows the session you just used.** With two
  live sessions in one state, the column showed the one in that state the
  longest, so a session left idle since yesterday read `idle 18h` while another
  had just finished. Only `waiting` still shows its longest wait; every other
  state shows its latest change.
- **The `AGENT` column understands Claude Code's `shell` state.** Newer Claude
  Code reports `shell` when it is idle but a background shell job it started is
  still running; the compact column showed it as `? shell`. It is now `◐`,
  ranked between busy and idle.
- **Submodule branch placement uses the superproject's gitlink.** After
  `jailbee git checkout`, `pull` or a container-side update, each submodule is
  now compared against the commit its superproject records, not against the
  submodule's own HEAD. When `git submodule update` had skipped a submodule
  (for example `submodule.<name>.update = none`), jailbee used to call that
  stale HEAD "the gitlink" and warn that it needed a bump; it now places the
  branch at the real gitlink, or leaves the submodule as is with a warning when
  that commit is not present there.
- **Submodules declared `update = none` are pushed and pulled like the rest.**
  `jailbee new` left such a submodule as an empty directory in the container,
  and `push`, `pull` and `checkout` never moved its working tree to the new
  gitlink. Every `submodule update` jailbee runs now passes `--checkout`, which
  overrides the configured update mode.
- **DNS on the work network no longer drops out every few seconds.** With
  work containers from more than one repo, each repo's egress refresh
  rewrote `jailbee-work`'s attached ACL list just to put its own allowlist
  first, and every rewrite restarted the bridge's dnsmasq. Downloads and
  `docker build` steps in those containers failed at random with "Could not
  resolve host". The list is now rewritten only when its members change.

## 1.6.0 - 2026-10-02

### Added

- **`sftp` and `scp` into a container's repo, over the remote SSH service.**
  `remote.ssh.files: true` (or `jb remote ssh serve --files` for one run) lets
  an authorized key browse the running containers and read and write files
  under each one's repository directory with stock `sftp` and `scp`. It is off
  by default and one switch covers both directions. Nothing outside the repo is
  reachable: not the host, not the rest of the container, and a symlink that
  leaves the repo is refused rather than followed. Rsync is not supported.
- **`jailbee pr` can use any agent, not just Claude.** A new `pr:` block
  (`agent`, `ai_description`, `ai_branch`, `model`, `prompt`, `timeout`) says
  how the PR title, body and branch name are written. `pr.agent: auto`, the
  default, uses the repo's own agent: the one it autostarts (Claude preferred,
  and `claude-jb` when `litellm.autostart` is on), so a repo that runs codex
  gets codex. Name an agent to pin it — in `global.yaml` for every repo, or per
  repo. A pinned agent that cannot be used is reported rather than quietly
  swapped for another. Agents opt in through the new `agents.<name>.headless`
  setting, the one-shot command line `jailbee pr` runs; presets exist for
  `claude`, `codex`, `gemini` and `opencode` (only Claude's is exercised in
  production), while `aider` and `grok` have none. Claude's behaviour is
  unchanged, including its `sonnet` default for PR text.

- **Host-wide agent instructions.** Write `~/.config/jailbee/AGENTS.md` once on
  the host and every container of every repo with Claude enabled gets it
  read-only as Claude Code's managed-policy memory
  (`/etc/claude-code/CLAUDE.md`), loaded before the shared `~/.claude/CLAUDE.md`
  and the project's own. Edits reach the next session after a refresh such as
  `jailbee ls`, without another `jailbee apply`; existing repos need one apply
  and running-container restart to add the mount. `agent_instructions: false`
  in `global.yaml` turns it off while retaining host staging.

- **Create PR review containers from either dashboard.** Select **New from PR…**
  in a repo's TUI menu or the Qt dashboard's Container menu / repo header;
  enter a PR number to run `jailbee new --pr N` in that repo.

- **Manage credential groups and stored logins from the terminal dashboard.**
  `A` opens an Accounts panel below the table with every credential group and
  stored login on the host. `Enter` on a row offers what applies to it — use a
  stored login in a group, park a group's live login, delete a parked login,
  remove an unused group (the last two ask first, "No" preselected) — and `n`
  creates a group. The repo and container menus gain **Credential group…** to
  choose which group a repo, or a single container, follows. Every change runs
  the real `jailbee account …` command; a refusal such as a still-running
  agent is shown whole below the table, and `!` with `--force` overrides it.

- **Apply, diagnose, snapshot and mount from the terminal dashboard.** A
  repo's menu gains **Apply config...** (with or without restarts; `apply`'s
  own restart question is asked in the terminal), **Diagnostics →** (`doctor`
  and `disk-usage`; over remote SSH `doctor` prints and pauses instead of
  paging) and **Prune stale containers...**. A container's menu gains
  **Snapshots...** (create with a timestamp or a typed tag; restore and delete
  ask first, "No" preselected), **Mount...**/**Unmount...** for the repo's
  `optional_mounts`, and, while it has an autostart run, **Autostart status**
  and **Cancel autostart...**. Each entry runs the real `jailbee` command. Over
  remote SSH an entry is shown only when the session's policy permits its
  command, so `apply` and `mount` stay hidden under `restrict_host: true`.

- **Pick a PR container for `jb push --pr`.** On a TTY, omitting the name
  offers a single-select list of running clone-mode PR containers (or uses
  the only eligible one). Scripts still pass an explicit name.

- **Host-local per-repo configuration.** Per-host overrides now live outside
  the checkout in `~/.config/jailbee/repos/<container_prefix>.yaml`, above
  the committed repo layer in configuration precedence. Use `jailbee config
  edit --local` / `jailbee config show --layer local` to edit or inspect it, and
  `jailbee config migrate` to preview and move legacy per-repo settings (pass
  `--apply` to write). Local files are private (`0600`); egress additions
  append to lower-layer lists, while `egress_allow: []` clears them.

- **Every agent in a container knows JailBee, not just Claude.** JailBee's
  own `jailbee-usage`, `jailbee-repo-setup` and `jailbee-pr-review` skills
  used to be copied into Claude Code's shared skills directory alone, so a
  container running codex, gemini or opencode got none of them. Each agent
  now declares the directory it reads user-level skills from
  (`agents.<name>.skills_dir`, set by the `claude`, `codex`, `gemini` and
  `opencode` presets), and `jailbee new` / `jailbee apply` copy the skills
  into every enabled agent's own shared copy of it. `install_jailbee_skills`
  is a generic per-agent key now rather than a Claude-only one — the
  existing `agents.claude.install_jailbee_skills` spelling is unchanged, and
  so is Claude's destination. An agent whose `skills_dir` no mount covers is
  warned about and skipped, never fatal. Run `jailbee apply` once per repo
  to reach existing containers.

- **Agent accounts are generic.** The stored-login pool is managed with
  `jailbee account ls|use|park|rm` and `jailbee account group
  ls|create|rm|set|unset|use|reset`, and configured with a host-level
  `credentials:` block (`group` plus per-repo `repos:`) whose name is
  agent-agnostic: each enabled agent keeps its own login in the group, and a
  holder can have one live login per agent. The `jailbee ls` column is
  `GROUP`, the `jailbee new` flag is `--credential-group`, and the container
  label is `user.jailbee.credential_group`. Account commands take an optional
  `-a/--agent` (the `account group` subcommands take none, since a group name
  is shared). Omitting it acts on every enabled pooled agent; naming one
  reaches that agent's pool even in a repo that keeps it disabled, because the
  pool is host-wide. A typed account reference that matches several agents is
  an error naming the `-a` values to pass, or a picker on a TTY.

  The old spellings keep working until 2.0.0. `jailbee claude ...`,
  `--claude-group` and a `claude_credentials:` block in `global.yaml` warn once
  per invocation, and any write jailbee makes to a config file renames the
  block to `credentials:` in place. The `user.jailbee.claude_group` label and
  the `claude` / `claude_group` column names are still read, silently. See
  [docs/config.md](https://jailbee.gisgro.io/docs/config/#credentials) and
  [docs/commands.md](https://jailbee.gisgro.io/docs/commands/).

- **Optional authenticated SSH access to JailBee.** Install `jailbee[ssh]`,
  authorize client public keys and run `jb remote ssh enable` to start the
  per-user service on `127.0.0.1:8022`. It offers the dashboard of the
  registered repositories, a restricted JailBee console and policy-controlled
  one-shot commands. A commandless login lists the enabled forms;
  `remote.ssh.default_entrypoint` can open the dashboard or console instead.
  `jb remote ssh serve` takes one-off `--listen`, `--port`, `--dashboard`,
  `--shell`, `--exec`, `--commands`, `--allow` and `--restrict-host` overrides
  for trying a policy; the systemd service never passes them, and it restarts
  itself when JailBee is upgraded under it.

  What it does not expose: password login, host shells, file transfer and
  forwarding. Client environment requests (`SendEnv`) are accepted but
  ignored. The remote dashboard has no config editor, diff pager or GUI
  launches, and every process the service starts runs with `LESSSECURE=1`.

  What the command policy (default `full`, fail-closed) refuses, in every mode:
  path-typed options and arguments (`--config`, ...) and `new --mount`; entering
  a mount-mode container, which shares the host's tree; and host-management
  commands (`config edit`, `remote ...`, `setup`, `apply`, `net egress add`,
  `port to-container`, GUI launchers, ...). The git bridge moves refs but never
  the host's checked-out tree. Publishing to GitHub (`pr`, `review apply`,
  `issue apply`, `outbox apply`) needs each action confirmed (`--yes` refused), and a branch's
  privilege-widening autostart config cannot be approved remotely.
  `remote.ssh.restrict_host: false` lifts all of these host restrictions at
  once. `remote.ssh.excluded_repos` (in `global.yaml` only; requires
  `restrict_host: true`) lists registered `container_prefix` values to hide
  from SSH entirely: routes, listings and aggregate views. New channels pick
  up edits; running sessions keep their snapshot.

- **Host-gated GitHub issue management: containers stage, a human applies.**
  An in-container agent can create, edit, comment on, label, close or reopen
  issues across the superproject and its declared submodules, without ever
  writing to GitHub. Each action is staged as a JSON manifest in
  `~/.jailbee/issue-outbox/` (the container side is documented in the new
  `jailbee-issue-management` skill), and `jb issue ls|show|apply|drop|resolve`
  reviews and publishes it from the host. `apply` builds one plan across every
  selected manifest and repository and asks once. A stale `expected` block, meaning the issue changed
  since it was proposed, refuses the whole batch, checked again right before
  anything mutates. An outcome that cannot be confirmed is journaled
  `uncertain` and blocks its manifest until `jb issue resolve
  --applied|--retry`. See [Issue
  management](https://jailbee.gisgro.io/docs/git-bridge/#issue-management).
  Pending manifests show as an ISSUES column in `jailbee ls`, an "Apply N issue
  action(s)" entry in both dashboards, and a line in the pre-destroy warning.

- **Claude Code on other providers' models: `claude-jb` and
  `jailbee litellm`.** A LiteLLM proxy runs in a dedicated `jailbee-litellm`
  container, and `claude-jb` (installed in the golden image) starts Claude Code
  against it, while plain `claude` stays native. Enable it with
  `litellm.enabled: true` in `global.yaml`, run `jailbee litellm up` and
  `jailbee litellm login`, rebuild the image with `jailbee base build` and
  `jailbee apply` each repo. The built-in `codex` profile maps Claude Code's
  four tiers to ChatGPT-subscription models with fixed or minimum reasoning
  effort; routes can instead use any LiteLLM provider with an API key kept in
  `~/.config/jailbee/litellm/secrets.env`. An `xai/` route marked `oauth: true`
  uses a SuperGrok or X Premium+ subscription instead
  (`jailbee litellm login --provider xai`; experimental). Several ChatGPT accounts run side by
  side, one proxy instance each, and a profile names the account that serves
  it. A repo overrides routes, profiles, `default_profile` and `autostart` in its
  host-local file; `litellm.autostart` starts the Claude window with
  `claude-jb`; a profile's `instructions` are appended to the system prompt.
  Route edits are loaded into the running proxy by `jailbee apply` without a
  restart, so open sessions keep going. The proxy state lives in an Incus
  volume, never on the host filesystem; its egress is default-deny and limited
  to the hosts the routes need, and the install is pinned and hash-locked.
  `jailbee litellm ls|status|logs|logout|down` and `jailbee doctor` inspect
  it. See [Claude Code through LiteLLM](https://jailbee.gisgro.io/docs/litellm/).

- **A shared RDP display for GUI apps launched over SSH.** With
  `remote.ssh.gui: true`, `jb ide`, `jb chrome`, `jb firefox`, `jb browser`,
  `jb apps run` and `jb exec -d --gui` from an SSH session — and the same
  launches from the remote dashboard — draw on a `jailbee-display` container
  (weston, RDP backend) instead of being refused. `jb display up|down|status`
  manage it; you forward its port through the existing SSH connection
  (`-L 3389:127.0.0.1:13389`; the server admits that one destination for any
  authorized key while the flag is on) and open it in any RDP client. There is
  one screen and one clipboard for every container. The display checks no
  credentials, so it relies on the tunnel; see
  [Remote GUI over SSH](https://jailbee.gisgro.io/docs/remote-gui/). Off by
  default; launches from a local terminal are unchanged.

- **Browse and manage staged PR and issue proposals in one place.**
  `jailbee outbox` opens a terminal browser over both outboxes of a container
  (the Qt dashboard has a native window for it); `outbox ls`, `show` and
  `drop` list, inspect and delete exactly, down to one action or one inline
  review comment, and `outbox apply` publishes one manifest through the same
  gates as `review apply` / `issue apply`. Inspection is local, read-only over
  SSH and never calls GitHub. New containers create both outbox directories
  before any agent runs. See
  [Unified proposal management](https://jailbee.gisgro.io/docs/git-bridge/#unified-proposal-management).

- **An optional, stable-address work network: `jb net migrate`.** The new
  `jailbee-work` bridge gives containers a fixed address and switches strict and
  loose mode by swapping ACLs on the NIC instead of replacing it, with loose
  egress scoped to the container's own source address. Nothing changes on
  upgrade: existing containers stay on the legacy bridge, and `jb net migrate`
  asks before making the new network the default for future containers
  (`--undo` reverts the default only). `jailbee apply` maintains both
  generations. The work network is IPv4-only, and returning to strict does not
  cut a connection that loose mode already established. Strict containers also
  get a shared `jailbee-services` ACL, which is how they reach the LiteLLM
  proxy. See
  [work-network activation](https://jailbee.gisgro.io/docs/installation/#optional-work-network-activation-and-rollback).

- **See what each container's agent is doing.** `jailbee ls`, both dashboards
  and the Qt cards gain an `AGENT` column (and a compact `agent_compact`
  variant with state marks and coarse durations) built from the agent's own
  session files matched to live container processes; the Qt card shows the
  reason as a tooltip. The dashboards also show `CPU` and `DOING`.

- **`DIFF` and the commit counts in `jailbee ls` compare with the host's live
  target branch.** `DIFF ±` is the direct diff of the container's committed tree
  against the host's local target branch, falling back to its last-fetched
  upstream ref (marked on `BASE`; nothing is fetched). `↑` and `↓` count the
  commits unique to the container and to the target. The `LOCAL ±` and `L↑`
  columns, which compare with the checked-out HEAD, stay opt-in.
  `jailbee git diff` follows the same target.

- **Terminal dashboard additions.** Create containers in the background; `D`
  destroys the highlighted container after a confirmation; `!` opens an inline
  command line that completes command paths, options and container names;
  `Space` folds a repo; the container menu offers interactive `merge` and
  `git retarget` ("Change base branch"); columns adapt to the terminal width;
  egress overrides are managed from the **Network →** submenu; and empty repos
  and per-repo visibility can be shown, hidden and remembered. The Qt dashboard shares the Git and
  PR submenus and the visibility controls.

- **`jailbee config edit` edits multi-line strings** such as a prompt or
  profile instructions in a multi-line prompt (Ctrl-S commits), and writes them
  back as YAML literal blocks.

### Changed

- **The host's own agent skills are now opt-in.** `jailbee setup`'s skills
  step used to copy JailBee's bundled skills into `~/.claude/skills` on
  every run. It installs nothing now unless `install_host_skills: true` is
  set in `~/.config/jailbee/global.yaml` — and once it is, it serves every
  skill-capable agent it finds on the host (`claude`, `codex`, `gemini`,
  `opencode`), each in that agent's own directory. **Containers are
  unaffected**: their skills ride the shared mounts and need no host action
  at all, which is why the host half is the user's call. A host that had
  the skills installed before this release keeps the files; they simply
  stop being refreshed until the flag is set, and `jailbee setup --status`
  says so. `jailbee doctor`'s `claude skills (host)` check is renamed
  `agent skills (host)` and no longer depends on the Claude integration
  being enabled for the repo you happen to be standing in.

- **The host's session D-Bus and PulseAudio sockets are opt-in.** Every
  container used to get both alongside the Wayland display. The session bus
  is the host desktop's control channel and the pulse socket its
  microphone, and neither is needed to draw a window, so they are now
  attached only with `gui.dbus: true` / `gui.audio: true`. The Wayland
  socket is unchanged. GUI apps keep working without them, minus desktop
  notifications, portals and sound. Takes effect on each container's next
  start; set the keys to keep the old behaviour.

- **Terminal dashboard: inline questions, a reordered menu, a quieter
  title.** `n` asks for the branch and base in a prompt below the table
  instead of handing the terminal over, and Esc or Ctrl-C cancels just that
  question (elsewhere Ctrl-C still quits). Pending outbox applies ("Apply N PR
  action(s)", "Apply N issue action(s)") lead a container's menu, and the
  git-bridge entries (`Git →`) come before the PR ones (`PR →`). The
  refresh-age counter (`↻ Ns/Ms`) is gone from the title.

- **The container GitHub token recipe is now read-only.** The PAT guidance in
  `docs/config.md`, `docs/git-bridge.md` and the `jailbee-repo-setup` skill
  asks for read-only Contents, Issues, Pull requests and Metadata, because the
  container's `gh` never writes: every write goes through the PR or issue
  outbox. `jailbee doctor` shows a reminder of the expected scope; it cannot
  verify a token's real permissions.

- **The `opencode` preset no longer shares opencode's config and data
  directories between containers.** opencode keeps its whole session state,
  auth tokens included, in a SQLite database under `~/.config/opencode` and
  `~/.local/share/opencode`, so the shared mounts handed every container of a
  repo the others' sessions and credentials. Only the binary store and the
  skills directory (`~/.config/opencode/skills`) are shared now, so each
  container configures opencode and logs in on its own. `jailbee apply` drops
  the old mounts; the shared copies stay in `<shared_dir>/opencode-config` and
  `<shared_dir>/opencode-data` until you delete them, which you should, since
  they hold tokens. To use ChatGPT or other providers' models with one login
  across containers, run Claude Code through `claude-jb` instead.

- **`jailbee net egress add` and `rm` prompt when the entry is omitted** on a
  TTY: `add` asks for the destination, `rm` lists the stored overrides to pick
  from.

### Deprecated

- `agents.claude.ai_pr_description`, `ai_pr_branch`, `ai_pr_model`,
  `ai_pr_timeout` and `pr_prompt` (and the same keys under the legacy `claude:`
  block) move to `pr.ai_description`, `pr.ai_branch`, `pr.model`, `pr.timeout`
  and `pr.prompt`. The old spelling still loads, per file and with a notice
  naming that file, and is removed in 2.0.0; `jailbee config migrate --apply`
  moves the keys in `global.yaml` and the host-local files.
- `github.api_tokens`, `credentials.repos`, and repo-scope egress overrides
  stored in `state.sqlite` are deprecated and will be removed in 2.0.0.
  `jailbee config migrate --apply` moves these values into the host-local
  per-repo config files; conflicting values are left for manual resolution.

### Fixed

- **Claude Code's session registry and background daemon no longer mix
  between containers; agent view is off by default.** Every container of a repo shares `~/.claude`, and
  Claude Code keeps per-process state there: its live-session registry
  (`sessions/`) and the agent-view daemon's roster, dispatch queue and job
  state (`daemon/`, `jobs/`, `daemon.lock`). Daemons in two containers took
  each other's lock, ran one background job twice and declared the other
  container's jobs dead. `sessions/`, `daemon/` and `jobs/` are now per
  container, and agent view (`claude agents`, `--bg`, `/background`) is off
  by default together with its daemon, whose lock file cannot be made per
  container. Set `agents.claude.agent_view: true` to keep it if you run one
  container of a repo at a time. Memory, settings, skills, plugins and
  `/resume` across containers are shared as before. Run `jailbee apply` and
  restart running containers.
- **`jailbee snapshot` no longer misreads a `-`-prefixed tag as an option.**
  A tag like `-x` or `--config` after the explicit `--` separator
  (`jailbee snapshot create NAME -- --config`) was passed to incus as a flag
  instead of a tag name; it now reaches incus as an operand and is rejected
  by its own name check. Before, `snapshot create NAME -- --help` reported
  "created" although no snapshot was made.
- **`jailbee ls` AHEAD no longer goes stale after `jailbee checkout`.**
  Checking a container's branch out onto the host left its AHEAD ±/↑ — and
  that of every other container based on the same branch — counting against
  the old base, even when the host branch was already at the container's tip.
  `jailbee checkout`, `jailbee git fetch` and `jailbee git pull` now re-point
  the AHEAD base of every running container based on the branch they leave in
  place and name those containers; `jailbee git pull` used to do this only for
  the container it merged, and only when merging into its own base. A stopped
  container catches up when it starts.
- **Claude autostart no longer fails with "No such file or directory" on
  `claude update`.** `ensure-claude` could point the launcher at a partial or
  non-executable file in the shared version store, such as another container's
  download in flight. Only a runnable, semver-named release is linked now, and
  the link is retried once if the release is pruned before the update runs.
- **The dashboards no longer stop refreshing on a non-UTF-8 process name or
  cgroup path.** The `CPU` and `DOING` sampling crashed on one; it now skips
  what it cannot decode.

## 1.5.0 - 2026-09-21

### Added

- **The dashboards show what a container is actually doing.** Two new
  columns: `CPU`, the share of a core the container is burning right now
  (`182%·4` — 1.8 cores of the 4 it is allowed), and `DOING`, the programs
  burning it (`claude, pytest x8`). Only programs above 5% of a core are
  listed, so an idle container reads `—` rather than a list of daemons.
  Both are read from the host's own `/proc`, so they cost no command inside
  the container and nothing at all for a container that is idle. They are
  live rates rather than readings, so they appear in `jailbee dashboard`
  and the Qt window by default and in `jailbee ls` only on request
  (`--fields cpu,doing`, which costs one extra 0.2 s reading).

- `jb submodule pr` now consumes matching PR descriptions from the container's
  review outbox, and `jb review apply` can publish comments staged for a
  submodule repository.

- **Autostart runs in stages, and can hand the rest to the background.** An
  `on_create` / `on_start` trigger may now be a list of **stages** instead of
  a flat list of steps. A stage holds **chains** that run in parallel, each
  chain's own steps still in order, and the stage — not the step — owns the
  network profile and the `optional_mounts` for everything inside it: it
  switches the network once on entry and restores it once on exit, which is
  what makes running chains side by side safe. `steps:` on a stage is
  shorthand for a single chain named `main`.

  A stage marked `detach: true` moves itself and every stage after it into a
  background supervisor, so `jailbee new` / `start` / `restart` hand you the
  session as soon as the last blocking stage finishes rather than after the
  whole run. `jailbee autostart status <name>` shows how far the detached
  stages have got, step by step, and `jailbee autostart cancel <name>`
  unwinds the one in flight — interrupting its step, detaching its mounts and
  restoring the network without stepping on a `jailbee net` run made since.
  `jailbee stop` refuses while a run is in flight (`--force` cuts it off) and
  `jailbee restart` refuses outright; `jailbee job log` follows the
  supervisor like any other worker. `--wait` (every stage in the foreground,
  the old behaviour) and `--no-wait` (hand over after the first stage)
  override the config per invocation.

  **The flat list of steps still works exactly as before**, and a config with
  no `detach: true` anywhere blocks stage by stage as it always did. A step's
  own `network` / `mounts` keys are legal only in that flat form — inside a
  stage they are a config error, because the stage owns both. Two known gaps
  are documented: `jailbee destroy` carries no guard against a detached run,
  and on `jailbee new --background` the GUI autostart apps wait behind the
  whole deferred run. See
  [docs/config.md](https://jailbee.gisgro.io/docs/config/#stages-and-chains).
- **JailBee tells you when a newer release is out.** `jailbee ls` / `new` /
  `shell` print one stderr line naming the version and the upgrade command
  for the install at hand (`uv tool upgrade jailbee`, `pipx upgrade
  jailbee`, …), and `jailbee doctor` reports the same under `update check`.
  The version comes from PyPI, fetched by a detached background process at
  most once a day — never on a command's own path, and carrying nothing that
  identifies you or your repos. An install running from a checkout is never
  advised. `update_check: false` in `~/.config/jailbee/global.yaml` (or
  `JAILBEE_NO_UPDATE_CHECK=1` for one command) turns it off; `jailbee
  dismiss update` silences one release. See
  [docs/config.md](https://jailbee.gisgro.io/docs/config/#update_check).
- **`jailbee dismiss`** — mark a repeating advisory read so it stops
  appearing on `jailbee ls` / `new` / `shell`: an owed `jailbee base build` /
  `jailbee apply` (`base-build`, `apply`), a newer release on PyPI (`update`), or a
  deprecated config spelling (`legacy-config-dir`, `legacy-chrome-block`). With no arguments it lists
  what applies and what has been dismissed. An owed action returns when a
  later release adds a new reason for it; a dismissed `update` returns when
  a release newer than the dismissed one appears; a deprecation stays
  dismissed until the config changes. `jailbee doctor` reports them either way —
  marked with the version they were dismissed at, under `upgrade actions`
  and the new `dismissed notices` check — so a dismissal never hides
  anything from it.
- **Per-repo `PATH` additions.** A repo can put its own script directories on
  `PATH` inside the container with the new `container.path` key, so
  `deploy-staging` works as a bare command instead of
  `./scripts/deploy-staging`. Entries resolve container-side — a relative one
  against the repo checkout, `~` against the container user's home, absolute
  as given — and land in the Incus base profile, so they reach `jailbee
  shell`, `jailbee exec`, tmux windows, autostart steps and GUI launches
  alike. `jailbee apply` picks them up with no image rebuild. See
  [docs/config.md](https://jailbee.gisgro.io/docs/config/#containerpath).
- **`jailbee git merge` takes several targets**, not just several sources:
  repeat `--into` (`jailbee git merge c1 c2 --into c4 --into c5`) and every
  source is merged into every target. The interactive target prompt is a
  checkbox too, so a bare `jailbee git merge` now picks both ends that way —
  the sources first, the targets second. Each target is merged into
  independently: its sources still stop at its first conflict (the next one
  would land on a tree left in merge state), but the targets after it are
  attempted regardless, and each prints its own summary and resume command.
  A run with several targets closes with a roll-up naming what every target
  ended with.

### Changed

- **A scratch directory's `container_prefix` is now unique to its path.**
  A directory with no `.jailbee/config.yaml` derived its prefix from the
  directory *name* alone, so two of them under different parents —
  `~/a/test-repo` and `~/b/test-repo` — resolved to one identity: the same
  profile set, the same container names, the same egress ACL, and a single
  registry row, each directory silently overwriting the other's. The prefix
  is now `<slug>-<digest>`, where the digest is six hex characters of
  `sha256` over the directory's resolved path (`test-repo-4f2ab1`); reaching
  a directory through a symlink still gives the same prefix, and repos with
  a config file are unaffected.

  **Scratch containers created before this release are orphaned by the
  change** — their prefix no longer matches any directory. `jailbee
  dashboard` lists them as their own group under the old prefix; nothing
  removes them automatically, and the removal recipe is in
  [`docs/config.md`](https://jailbee.gisgro.io/docs/config/#removing-a-scratch-directorys-containers).
  The shared `jailbee-scratch-base` image is not affected and does not need
  rebuilding. The same applies from now on whenever a scratch directory is
  *moved*: its identity follows the path.
- **`jailbee git merge` refuses a container named at both ends.** Merging a
  container into itself merged a branch into that same container's
  checked-out branch — something the target's own `git merge` does better,
  and now the one arrangement the command will not accept. Each prompt hides
  the rows the other end already holds, and a typed collision
  (`jailbee git merge c1 --into c1`) exits 2 before anything is merged.

### Fixed

- **A PR adopted by number ignored the description its own agent wrote.**
  `jailbee pr` suppresses the "regenerate the description with Claude?" offer
  on a PR it did not open, and the outbox lookup shared that one flag — so a
  container whose PR was bound with `jailbee pr --pr N` (your own PR, opened
  from another container) silently dropped a staged description and reported
  `description unchanged`, with nothing on screen to say a manifest existed.
  The two are now separate decisions. On such a PR the lookup is *narrowed*
  to a description that names that PR number, and applying it asks once
  (`Replace PR #N's description with the one <manifest> proposes?`; off a TTY
  the answer is no, and declining consumes nothing). A `pr: null`
  description — "the PR this container would open", which that PR is not —
  stays withheld, and is now named rather than passed over in silence.
  `jailbee review apply` no longer refuses it either: a `pr: null` manifest
  resolves to the container's own PR when exactly one is bound to it, which
  previously left such a description publishable by neither command. Every
  description `jailbee pr` leaves pending, for any reason, is now named in
  the offer it makes once the PR is up.
- **The `codex` agent preset could not install itself.** It ran `npm i -g
  @openai/codex`, but npm is in the golden image only when
  `golden.stacks.node` is on — so on any image without the node stack
  enabling `codex` did nothing at all: the install step died with `npm:
  command not found`, which `jailbee new` reports as a warning and walks
  past, and the agent's autostart window then died with `codex: not found`.
  The preset now runs the vendor's own installer
  (`curl -fsSL https://chatgpt.com/codex/install.sh | sh`, the same line for
  install and update), which drops a static binary into `~/.local/bin` and
  needs no toolchain. The install step asks for `loose` while it runs,
  because all four of the installer's hosts are CDN-fronted and rotate their
  IPs; `docs/agents.md` has the recipe for pinning it back to strict. The
  ~300MB payload lands inside the preset's existing `~/.codex` shared mount,
  so it is fetched once per repo rather than per branch. If you added the
  node stack solely to get `codex` working you can drop it again, and an
  existing `npm i -g @openai/codex` install should be removed — `/etc/profile.d`
  puts `~/.npm-global/bin` ahead of `~/.local/bin`, so the old copy would
  shadow the new one. `gemini` still installs through npm and still needs
  `golden.stacks.node`; that requirement is now documented.

  The same preset shared one more thing than it should have. Codex keeps its
  app-server control socket and daemon pid files under `$CODEX_HOME`, which
  the preset mounts into every container of the repo — and a *pathname*
  AF_UNIX socket is not confined by a network namespace, so one container's
  Codex frontend could connect to another container's daemon. The protocol
  passes the working directory as a string and every container clones the
  repo to the same path, so the daemon then edited files and committed in the
  wrong clone. `agents.<name>.shared[]` gains a `private` list naming
  subpaths that stay per container, and the `codex` preset ships with
  `private: [app-server-control, app-server-daemon]`. Everything else in
  `~/.codex` stays shared, so one login, one `config.toml` and one session
  history still serve every container. Existing containers pick the carve-out
  up on their next `jailbee start`; no `jailbee apply` is needed.
  `jailbee doctor` now reports any socket it finds in a shared agent mount
  that is not carved out — `gemini`, `opencode` and `grok` share a whole home
  directory too and ship unverified.
- **`opencode` installed through npm, which most images do not have.** Same
  silent no-op as `codex` above: the preset's `npm i -g opencode-ai@latest`
  needs `golden.stacks.node`, and without it the install step died with
  `npm: command not found` — a warning `jailbee new` walks past — and the
  agent's autostart window then died with `opencode: not found`. The preset
  now runs the vendor's own installer
  (`curl -fsSL https://opencode.ai/v2/install | bash`), which drops a static
  binary and needs no toolchain. That installer hardcodes `~/.opencode/bin`,
  which is on no PATH jailbee sets, so the preset also links the binary into
  `~/.local/bin` — without it `opencode` would install and still not be
  found. `~/.opencode` joins the preset's shared mounts, so the 88MB download
  (198MB on disk) happens once per repo rather than once per branch, and a second branch
  relinks instead of re-downloading. The install step asks for `loose` while
  it runs, because both of the installer's hosts (`opencode.ai`,
  `registry.npmjs.org`) are CDN-fronted and rotate their IPs;
  `docs/agents.md` has the recipe for pinning it back to strict. The preset's
  `egress_allow` gains opencode's own two hosts — `opencode.ai:443` (the
  built-in "zen" gateway and the self-update version pointer) and
  `models.dev:443` (the model catalogue it fetches at startup); opencode is a
  multi-provider client, so the inference host for whichever provider you
  configure stays yours to add. If you added the node stack solely to get
  `opencode` working you can drop it again, and an existing
  `npm i -g opencode-ai` install should be removed — `/etc/profile.d` puts
  `~/.npm-global/bin` ahead of `~/.local/bin`, so the old copy would shadow
  the new one.
- **Both dashboards opened on an empty table.** `jailbee dashboard` and the
  Qt window drew their frontend first and only then asked Incus what was
  there, so the first thing on screen was a blank view — and the snapshot
  that finally filled it was the git-inclusive one, the slowest tier there
  is. Both now gather the cheap tier before the frontend appears (behind a
  `Surveying containers…` spinner in the TUI) and let the git columns land on
  the worker's first tick. A survey that fails now says so on your own
  terminal instead of flashing the alternate screen and handing it straight
  back.
- **`jailbee config validate` deleted the name of the thing it was warning
  about.** Runtime warnings name their subject in square brackets, and they
  were printed through the markup parser, which read
  `autostart.on_create[legacy-bootstrap].network` as a style tag and dropped
  the half that says *which* step to fix. `host_mounts[0].host does not
  exist` lost its index the same way. Both now print literally.
- **`jailbee config edit` labelled a collection inside an entry
  `(default)`.** A list nested one level down — `autostart ▸ on_start ▸ 0 ▸
  chains`, or `agents.<name>.shared` — is not in the resolved origin map, and
  the help pane fell back to reporting it as an unset default, showing
  `Now: [] (default)` directly above `In this layer: 2 entries` on a screen
  listing both. Such a field is now labelled `set` / `default` from its own
  value, like the rows of an entry form. Fields that do have a layer to name
  still say `(repo)` / `(global)`.
- **Autostart stole the screen from whoever was attached.** Every step
  window was created with plain `tmux new-window`, which makes the new window
  the session's current one — so a run still starting steps yanked the view
  of anyone sitting in `jailbee tmux` from one step to the next. Step windows
  are now created detached; `jailbee tmux` still lands you in the agent's
  window, because it selects that one explicitly.
- **Dead windows piled up in the tmux window list.** The session set
  `remain-on-exit on` globally so a failed step's output could be read, but
  that kept *every* window that ever exited in the list as `[dead]` —
  including the shells and agents you quit yourself, which nothing ever
  cleared. The option is now set on each step's own window and only for a
  failing exit: a step that fails still keeps its output on screen, while a
  step that succeeds, and every window you open yourself, closes on exit. A
  container that was already running when you upgraded is healed the next
  time jailbee touches its session — the old setting was server-wide and
  would otherwise have outlived the upgrade until the container restarted.
- **A scratch directory was told to run the `apply` that `jailbee new` had
  just run for it.** The first container in a directory with no
  `.jailbee/config.yaml` creates that directory's profile set through an
  implicit `apply`, but the run was never recorded as one — so the upgrade
  hint kept advising `jb apply` on every later `jailbee ls`/`new`/`shell`
  there, and printed once more in the creating command itself, ahead of the
  profiles it was talking about. The implicit run now records its watermark
  like `jailbee init` and `jailbee apply` do, and `jailbee new` asks for the
  advice after the pre-flight rather than before it.

## 1.4.0 - 2026-09-15

### Added

- **PR review outbox.** A container's `gh` is read-only by design, so an
  agent reviewing a PR from inside it cannot post comments, replies, or a
  description rewrite directly to GitHub. It now stages each as a JSON
  manifest under `~/.jailbee/pr-outbox/` (documented for the container side
  in the new `jailbee-pr-review` skill), and the host reviews and publishes
  them with the new `jailbee review apply|ls|show|drop` command group —
  `apply` shows the full plan and asks once, `ls`/`show` inspect without
  publishing, `drop` discards unapplied. `jailbee pr` also consumes a
  pending description manifest in place of its own Claude run (outranked
  only by an explicit `--title`/`--body`; `--no-outbox` opts out), and
  offers to publish any comments/replies still pending once the PR is up.
  `jailbee ls`'s PR column and both dashboards gain a `✉N` marker for N
  pending manifests, and `jailbee destroy`'s guard now warns when a
  container it would remove is still holding unapplied PR actions.
- **The documentation is now a website**, at
  [jailbee.gisgro.io/docs](https://jailbee.gisgro.io/docs/) — navigable and
  searchable, with the same Markdown still readable in the repository's
  `docs/`. There is one source: the site is generated from those files on every
  release, and a link or heading anchor that no longer resolves fails CI rather
  than shipping.
- **Tags now travel the git bridge under an explicit, configurable policy.**
  `pull.tags` (default `reachable`) governs `jailbee git fetch`/`checkout`/`pull`
  (container → host); `push.tags` (default `none`) governs `jailbee git push`,
  including its `--merge`/`--rebase`/`--force` modes (host → container). Each
  is `none` (nothing crosses), `reachable` (tags reachable from the branch
  being transferred, lightweight and annotated alike), or `all` (every tag on
  the source side). Override per-invocation with the new `--tags`/
  `--follow-tags`/`--no-tags` flags, mutually exclusive and always beating the
  config key. No policy ever re-points an existing tag — moving one is still a
  deliberate manual `git push --force`. `jailbee git merge` (container →
  container) transports no tags on either leg, and `jailbee pr` never sends
  tags to the GitHub origin, with no flag to change either.
- **A new container no longer asks for a login it already has.** Claude
  Code's first-run wizard is gated on its own `hasCompletedOnboarding` flag
  and never looks at the credential mounted from the repo's credential
  group, so every fresh Claude config home walked the user through `/login`
  for the account already sitting there. `jailbee init`/`jailbee apply` now
  mark a never-used config home as onboarded, and accept the trust dialog
  for the repo's in-container path, whenever that group already holds a
  login — the new `claude.seed_onboarding` key (default `true`) turns it
  off. A group holding no login still gets the wizard, which is what walks
  the first login in; a config home Claude Code has already written is never
  touched. Most visible in a directory with no `.jailbee/config.yaml`, which
  has no repo state to inherit and paid this on every new scratch
  environment.
- **`jailbee git pull` gains `--ff`/`--no-ff`**, the same tri-state shape
  `jailbee git push --merge` already had, backed by a new `pull.ff` config key
  (`never`/`auto`/`always`, default `auto`). See the behaviour change below.
- `autostart` stages and chains: a stage owns the container's network
  profile and optional mounts, its chains run in parallel, and a stage
  marked `detach: true` (plus everything after it) finishes in a
  background supervisor while `jailbee new` / `jailbee start` hand you the
  session. `jailbee autostart status` / `cancel` inspect and stop it;
  `--wait` / `--no-wait` override the config per run.

### Changed

- **Every CLI flag and positional argument now carries help text.** A long
  tail of them had none, so `--help` listed the flag and said nothing about
  it: `jailbee new`'s `--from-base`, `--name`, `--net`, `--memory`, `--cpu`,
  `--no-clone` and `--no-autostart`, the `--force` on `destroy` and `stop`,
  `--yes-to-all` on both prune commands, the snapshot and mount positionals,
  the egress entry, and the container positional on some thirty-five
  commands. The container positional is now one shared definition, so the
  commands whose omitted-argument behaviour actually differs — `git pull` /
  `git push` / `destroy` open a picker, `submodule checkout` falls back to
  the host repo, `net egress ls|export` and `port ls` deliberately never
  prompt — say so individually instead of all claiming the same thing. A test
  fails when a parameter is added without `help=`.
- **`jailbee git pull` now fast-forwards when it can.** It used to write a merge
  commit unconditionally; it now behaves like `git merge` itself, writing one
  only when the histories have actually diverged. The `Merge branch 'X' from
  container Y` line is therefore absent when the host branch was simply behind.
  Set `pull.ff: never` to keep the old behaviour, or pass `--no-ff` for one run.
- **A flat `autostart` list now switches the network profile once per run
  of consecutive steps sharing a mode, not once per step.** Existing
  `on_create`/`on_start` lists are internally folded into stages behind the
  scenes; a run of several `network: loose` steps in a row previously
  swapped strict↔loose around each one and now swaps once for the whole
  run. Ordering and per-step `mounts` are unaffected.

### Fixed

- **A repo whose trunk is not called `main` was told it was.** The default
  branch was `git symbolic-ref refs/remotes/<remote>/HEAD` or, on any failure,
  the hardcoded name `main` — never checked against the repo. A `master` repo,
  or one fetched by hand so the symref was never written, got a default branch
  that existed nowhere, which is what `jailbee new`, the ahead/behind columns,
  the container diff and `jailbee pr`'s base all resolve against. jailbee now
  reads a branch that exists: the symref, then `main`/`master` on the remote,
  then `main`/`master` locally, then the currently checked-out branch, with the
  literal `main` only for a detached HEAD or a repo with no commits. The
  conventional names deliberately outrank the current branch, so working on a
  feature branch never re-anchors the diff base.

- **A repo with no remote could not get a container at all.** `new.clone_from`
  defaults to `origin`, and `upstream_remote` falls back to the literal name
  `origin` whether or not such a remote exists — so in a local-only repo
  (`git init`, no remote) `jailbee new` insisted on
  `refs/remotes/origin/<default branch>`, failed to find it, and aborted with
  advice to `git fetch` from a remote that was not there. Its message also
  claimed there was no local branch of that name, while the branch sat in
  `refs/heads/`. `jailbee new` now starts from the local branch when the repo
  has no such remote — there is no upstream tip to prefer — and when the
  branch exists nowhere it says exactly that, pointing at `--base` instead of
  at a fetch that cannot work. Most visible in a scratch directory, which is
  usually exactly this shape.

- **`jailbee apply` stopped every Docker container in every running jailbee
  container**, even when it changed nothing. Wiring dockerd to the registry
  mirror ended in an unconditional `systemctl restart docker`, and `apply`
  runs that step once per running container — so a single `jailbee apply`
  took down each container's whole `docker compose` stack, with nothing to
  bring it back and nothing in the output saying it had happened. `apply` now
  restarts nothing without asking: it installs the mirror CA and the proxy
  drop-in as before, then, only if the *running* dockerd predates them, offers
  the restart in its own prompt that says what it will stop. `--yes` accepts
  it, `--no-restart` skips it, and declining is safe — the offer returns on
  every apply until dockerd actually picks the change up, so no container is
  left silently serving the old config. In practice the question rarely comes
  up at all: the proxy drop-in names the mirror by DNS, not by its changing
  IP, so it stays byte-identical across mirror restarts. A run that changed
  nothing now also reports itself as one, instead of counting the per-
  container push as work.
- **Chrome aborted on launch in every container on an Ubuntu 24.04+ host**
  (`FATAL:sandbox/linux/services/credentials.cc … Permission denied`), and so
  did anything else the dev user ran that creates a user namespace — bwrap,
  rootless podman, `unshare -U`. Those hosts only let an unprivileged process
  create one through an AppArmor profile, and Incus looks that profile up in
  the container's own AppArmor namespace, which nothing in the golden image
  ever loaded policy into. The image now installs `apparmor`, which loads
  Ubuntu's profiles there on every boot, including the ones for Chrome's and
  Firefox's install paths: Chrome starts with its sandbox intact, with no
  `--no-sandbox` and no AppArmor confinement lifted from the container.
  **Run `jb base build`**; `jb` shows the advice after the upgrade. Containers
  created from an older image stay broken until recreated — or until
  `sudo apt-get install apparmor` is run inside one, which takes effect
  immediately. A Chromium-based app under `apps:` at a path Ubuntu ships no
  profile for needs one on both the host and in the image; `docs/config.md`
  shows how.
- **`jailbee git pull --ff --checkout` silently ignored `--ff` when the target
  branch had diverged.** That path always wrote a merge commit regardless of
  the flag; it now raises the same divergence error the non-`--checkout` path
  already gave, instead of merging against the fast-forward-only request.
- **Shell completion offered deprecation notices as if they were container
  names.** A TAB press runs a fresh `jailbee` whose stdout *is* the completion
  protocol, so any advisory the config loader printed on the way to producing
  candidates — the pre-1.0 `.gie/` notice, the legacy `chrome:` notice — was
  read back by bash as a candidate of its own, and anything on stderr was
  painted over the half-typed command line. Completion callbacks now discard
  both streams for the duration of the TAB press.
- **`jailbee ls --format json` was unparseable in a repo still using the
  pre-1.0 `.gie/` directory**: the deprecation notice for that directory went
  to stdout, ahead of the JSON. It now goes to stderr, like every other
  advisory and like the matching notice for a legacy `chrome:` block.

### Deprecated

- `network` and `mounts` on an individual `autostart` step. Move them to
  the enclosing stage; they are removed in 2.0.0.

## 1.3.1 - 2026-09-10

### Added

- **`jailbee registry verify [--purge]` finds and removes corrupt entries in
  the registry mirror's cache.** Every blob and manifest the mirror caches is
  stored under the digest its content must hash to, but nginx never checks:
  a single damaged cache file made every pull of that layer, from every
  container on the host, fail with `unexpected commit digest` — and because
  rpardini revalidates expired entries against the stored ETag, the bad copy
  never aged out. `verify` hashes each digest-keyed entry inside the mirror,
  lists mismatches by image and digest, and on confirmation removes them; the
  next pull fetches them from upstream again. `--purge` removes without
  asking.
- **`jailbee doctor` checks the registry mirror's cache, not just that the
  mirror runs.** The new `registry cache` row runs the same verification with
  live progress while every other row is already on screen; Ctrl+C skips only
  that row (shown as SKIPPED, not a failure).

### Fixed

- **A cold-cache image pull through the registry mirror could time out and
  fail autostart.** On a host without IPv6 egress the mirror still has an
  IPv6 default route, so nginx tried every AAAA upstream (6–9 of them) before
  any IPv4 one on each cache miss; and with nginx's default 60 s connect
  timeout, one unresponsive upstream address held the first response header
  past dockerd's patience (`net/http: timeout awaiting response headers`). A
  retry then succeeded from cache, which made it read as a flake. jailbee now
  sets rpardini's `DISABLE_IPV6=true` and 5 s `PROXY_CONNECT_TIMEOUT` /
  `PROXY_CONNECT_CONNECT_TIMEOUT` in the proxy's env file. `jailbee registry
  up`, `jailbee new` and `jailbee apply` now keep that file in sync even for a
  repo with no `extra_registries`, and restart the proxy only when it
  changed. Run `jailbee apply` once to bring an existing mirror up to date.
- **The two config deprecation notices now name the file they are about.**
  `jailbee claude ls` and the dashboards load every registered repo's config,
  so both notices routinely fire for a repo the user is not standing in — and
  neither said which. The `.gie/config.yaml` line ended "run `git mv .gie
  .jailbee` in this repo", naming a directory that does not exist in an
  already-migrated checkout; it now names the repo root to run it in. The
  legacy `chrome:` line said only "in config", while the block it is about
  usually lives in `~/.config/jailbee/global.yaml`; it now names the file, and
  a block in both the global and the repo layer gets a line each. Both notices
  are still capped at one line per file per process.

## 1.3.0 - 2026-09-09

### Added

- **`jailbee merge` now exists as a top-level alias for `jailbee git merge`**,
  like `jailbee pull` / `push` / `fetch` / `checkout` / `diff` / `retarget`
  before it. It was withheld when the command landed because that bare verb
  used to name today's `jailbee git pull`, and a second command answering to it
  looked like a way to resurrect the ambiguity. It is not: the merge target is
  never inferred, so the old command's `jailbee merge <name>` shape asks which
  container to merge *into* on a TTY, and off one exits 1 naming `--into
  <target>` — it can never quietly merge into the host the way the old verb
  did.
- **`browsers.url` — one URL for every browser.** Most repos have a single
  app URL, and writing it once per browser was the only way to say so. A
  browser's own `browsers.<name>.url` still wins where it is set, which is
  also what keeps a legacy `chrome.url` (folded to `browsers.chrome.url`)
  ahead of a newly added shared one. The one thing the shared field cannot
  express is a browser opting back out: `url: null` on a browser reads the
  same as not setting it, so it inherits — set the URL per browser instead
  when one of them should launch bare.

### Changed

- **`-b`/`--branch` is documented as not submodule-safe** on `jailbee git
  merge`, `fetch`, `pull` and `checkout`. Behaviour is unchanged; the
  limitation is pre-existing and was undocumented. Both submodule transports
  enumerate the sender's *checked-out* state (`git submodule status
  --recursive`) and move only what each sub-repo's `HEAD` and local branches
  reach, so naming a branch the container does not have checked out can leave
  a gitlink's objects behind. The superproject merge still succeeds — a
  gitlink is a tree entry git does not verify — and the failure surfaces one
  step later in `submodule update --init --recursive`, after the merge commit
  has been written. `jailbee git push` can reach the same mismatch with no
  flag, since `--source` defaults to the host's default branch rather than its
  checkout. The remedy in every case: check the branch out in the container
  (or on the host) and run the command without the override.
- **Every legacy spelling now names one removal release: 2.0.0.** The four
  pre-1.3.0 spellings still accepted disagreed about how long they had.
  `chrome:` promised removal in 1.4.0 — one minor release of grace for a
  block that lives in `~/.config/jailbee/global.yaml` on every host that
  ever enabled Chrome, where a hard error breaks every command in every
  repo at once. `.gie/config.yaml` promised 2.0.0. `jailbee chrome-pool`
  and `jailbee submodule checkout` named no release at all, so their
  notices told users to migrate without saying by when. All four now
  interpolate `constants.LEGACY_REMOVAL_VERSION`, so they cannot drift
  apart again, and grep on that name enumerates what the release drops.

  `golden.python`, `dashboard:` and `global.dashboard` deliberately keep
  no removal release: those keys are already ignored rather than honoured,
  so nothing changes the day they stop being read — the advice is "delete
  the key", not "you have until X".

### Fixed

- **`jailbee push --pr --merge` could not merge a diverged PR head.** The
  merge ran `--ff-only` whenever the container was already on the branch
  being pushed — and a `--pr` push sends the PR head, so a review container
  is on that branch by construction. The moment the container had commits of
  its own and the PR head had moved on, the command was a dead end with no
  flag and no prompt to get past it:

      ✗ git merge failed in container 'feature-15319-…':
        fatal: Not possible to fast-forward, aborting.

  `--merge` now checks whether the fast-forward is possible *before* running
  git, and when it is not, reports both commit counts and asks whether to
  make a merge commit instead. `--no-ff` answers that up front and `--ff`
  refuses it, failing on divergence as `--ff-only` always did. Off a TTY the
  divergence is an error naming `--no-ff`, never a silent choice. A probe
  that cannot be read falls through to the old `--ff-only` behaviour rather
  than guessing "no divergence" — a failed probe must not write a merge
  commit into the container's history.

- **`jailbee net egress add <host> <container>` actually opens the hole
  now.** The default (container) scope reported success, stored the label,
  wrote a correct `<container>-extra` ACL and produced correct nftables
  rules — and the destination stayed unreachable, failing instantly with
  `curl: (7) Could not connect`. A strict container's egress passes two
  independent filters and both must allow the packet: the per-NIC chain in
  `table bridge incus`, and the per-network chain `acl.incusbr0` in `table
  inet incus`, which ends in a reject and which bridge-forwarded packets
  traverse anyway because `bridge-nf-call-iptables=1` (the kernel default,
  required by Docker). Only the repo ACL was ever attached to the bridge,
  so container-scope grants were rejected at the network chain before the
  NIC chain's allow could match. `--repo` scope was unaffected, because it
  writes into the repo ACL. Fixed with one union ACL per repo,
  `<repo>-container-extras`, attached to the bridge network and never to a
  NIC — the bridge chain does not distinguish containers anyway, and
  per-container isolation still comes from the NIC chain. Run `jailbee
  apply` once per repo after upgrading to wire up existing containers.

- **The first `jailbee new` in a scratch directory no longer dies with
  "Network ACL not found".** A scratch directory has never run
  `jailbee init`, so `jailbee new` bootstraps its profiles through
  `run_apply` — but `run_apply` was an update-only path that assumed
  `<prefix>-allowlist` and the four profiles already existed. The first
  thing it does is refresh the egress pool, which writes the ACL with
  `incus network acl edit`, and against an ACL nobody created that fails
  outright:

      refresh_pool: ACL write failed for <repo>: `incus network acl edit
      <repo>-allowlist` failed: Error: Network ACL not found

  The profile loop right behind it had the same defect one step later
  (`incus profile edit` does not create, and the diff check cannot read a
  profile that does not exist). `jailbee apply` now creates the repo's ACL
  before the refresh and creates any profile that is missing, so it
  completes a first-time or half-finished repo instead of failing on it.
  The egress refresh recreates a repo ACL that has gone missing as well,
  which repairs the timer path — it runs with no `apply` in front of it.

- **A malformed `loose_auto_revert.after` no longer crashes `jailbee net
  loose` with a traceback.** The field is typed `str | int` and parsed
  only by `LooseAutoRevert.duration()`, so a value like `30min` or `30h`
  loads as a valid config and breaks at the first thing that reads it.
  On a TTY that was the interactive prompt, which offered the
  unparseable value as its pre-selected default and raised
  `ValueError` out of `_prompt_loose_ttl` the moment it was accepted;
  without a TTY it was `_switch`, *after* `switch_network` had already
  run — leaving the container in loose with no TTL label and no
  auto-revert. `jailbee net loose` now parses the effective policy once,
  before it touches the network, and reports a fixable error (exit 2)
  naming the file to edit; `--for` and `--no-revert` decide the TTL
  themselves and keep working regardless. `jailbee config validate` also
  flags the value now, so it can be found before a switch fails.

- **`jailbee new` no longer fails on compositors that don't use
  `wayland-0`.** jailbee decided a host was Wayland from
  `$WAYLAND_DISPLAY` and then bind-mounted `/run/user/<uid>/wayland-0`
  regardless of that variable's value, so on Hyprland or Sway
  (`wayland-1`) Incus rejected the device add with `Missing source path`
  and the create died with a leftover instance behind it. The mount and
  the base profile's `environment.WAYLAND_DISPLAY` now both name the
  host's actual socket, and a socket that isn't on disk — a stale
  `$WAYLAND_DISPLAY` inherited by a long-lived tmux session, or the
  absolute path the Wayland spec also allows — is skipped with a warning
  instead of aborting the create. Existing containers pick the profile
  half up on `jailbee apply`. ([#17](https://github.com/VRTFinland/jailbee/issues/17))

- **A renumbered compositor socket no longer needs a `jailbee apply`.** The
  profile's `WAYLAND_DISPLAY` is only ever an apply-time snapshot of the
  session that ran it, while the socket mount is recomputed on every boot —
  so a reboot that renumbers the socket left the two disagreeing, and a GUI
  app started by hand from `jailbee shell` looked for the wrong one. Each
  container start now pins `WAYLAND_DISPLAY` on the instance alongside the
  mount that decides it, and clears it when no socket was mounted. A
  `WAYLAND_DISPLAY` set in `container.env` still wins.

- **The grok agent preset now includes SuperGrok's auth and chat-proxy
  hosts.** Strict mode already allowed `api.x.ai` and `x.ai`; SuperGrok
  also needs `auth.x.ai` and `cli-chat-proxy.grok.com` for login,
  inference, and hosted web search. Existing grok containers pick this
  up on `jailbee apply`.

- **A repo whose containers used two credential groups could park a login
  under the wrong account's name.** `jailbee claude park`/`use` named a
  parked slot from whichever container's config home had run Claude most
  recently, even when that container belonged to a different credential
  group than the one being parked from — silently mislabeling the stored
  login. Parking and switching now only trust a container's config home
  when it is an *authoritative* member of the group in question.

- **A submodule created inside a container now lands on the host in git's
  normal layout, as of the next `jailbee git pull`/`checkout`.** Cloning a
  sub-repo out of a container over `ext::` used to leave a legacy `.git`
  directory instead of git's usual gitdir-file-plus-`.git/modules/<name>`
  layout. `jailbee git pull`/`checkout` now absorbs it into
  `<repo>/.git/modules/<name>` between `submodule update --init` and branch
  placement; sub-repos cloned by earlier versions are healed the same way on
  their next `jailbee git pull`/`checkout`. `jailbee submodule pr` does not
  run this step, so a submodule it first materialises on the host keeps the
  legacy layout until the following `jailbee git pull`/`checkout`.

- **Such a submodule's `origin` is no longer left pointing at the dead
  `ext::incus exec …` transport URL**, which would have pushed the host's
  commits into a container that no longer exists. The upstream now comes
  from the container's `.gitmodules`, else the container sub-repo's own
  `remote.origin.url`; when neither names one, `origin` is removed and the
  fix is printed instead of silently leaving a broken remote behind.

- **A `jailbee new` that fails after the container is created no longer
  leaves it behind.** The instance was created before `incus profile assign`,
  so an assign that failed — a `host_mounts` entry whose source path has gone
  does this — left an instance carrying only the `default` profile. `jailbee
  ls` selects on profile membership and so could not show it, while the next
  `jailbee new` refused because it existed: the tool denied having the
  container and blocked itself on it at once. A failed assign now deletes the
  instance it just created (best-effort, never replacing the original error),
  and "already exists" distinguishes a leftover from a real container and
  points it at `jailbee destroy <name> --force`.

- **`jailbee new` on a repo that never ran `jailbee init` now says so**, and
  refuses before creating anything, instead of reaching `profile_assign` and
  surfacing Incus's "Profile not found". Scratch directories are unaffected —
  their profiles are bootstrapped through `run_apply` first.

- **The autofetch failure no longer sends a scratch directory to a file it
  does not have.** It advised setting `new.autofetch=false` in
  `.jailbee/config.yaml` — the one file a synthesized config is defined by
  lacking, as `jailbee new` reports two lines earlier. It now names
  `scratch.config.new.autofetch` in `global.yaml`, with the path spelled out.

- **`jailbee config init --global` now documents every browser.** The
  generated file carried only `browsers.chrome`, so nothing in it revealed
  that Firefox or `browsers.default` exist. Firefox ships present but
  disabled, the same way `github` does, since it defaults to `source: image`
  and enabling it would promise a browser no golden image has installed yet.

- **`jailbee doctor`'s uid-delegation fix is now sized to the host's own user
  namespace.** It prescribed `root:1000000:1000000000` unconditionally;
  inside an unprivileged container that range does not fit, and appending it
  stops every container from starting — nesting or not — with `newuidmap:
  write to uid_map failed: Operation not permitted`. The advice is now
  computed from `/proc/self/uid_map` and capped at the documented billion, so
  an ordinary host sees no change.

- **`jailbee ls` and both dashboards now show a container sitting in an
  unresolved merge or rebase** (`conflict!`, `merging`, `rebasing`,
  `cherry-picking`, `reverting`), instead of only ever predicting whether
  merging into the base branch *would* conflict. Previously a container left
  mid-merge by `jailbee git push --current` still read `ok` — the live state
  now outranks the prediction, and `conflict` keeps meaning "would conflict
  if merged", never "is conflicted right now".

### Changed

- **`jailbee claude group` is now a command group with no status view of its
  own.** Bare `jailbee claude group` prints its help. Everything it used to
  print lives where it belongs: which holder this repo reads is `jailbee
  claude ls`, per-container labels are `jailbee ls`'s `CLAUDE` column, and an
  override that only repeats this repo's group is a new `jailbee doctor`
  check. Four partial views of the same state could only disagree.
- **A container override that only repeats the repo's credential group is
  now dropped instead of kept.** The override is an instance-local
  `claude-creds` device plus a label, and both outrank the profile — so a
  container overridden to `X` while the repo moved to `X` looked exactly
  like one following the repo, right up to the *next* `jailbee claude group
  set`, which silently left it behind on `X`. Three commands now clear such
  an override: `jailbee claude group use <the repo's own group>` clears it
  rather than writing one, `jailbee claude group set`/`unset` clear every
  override their change made redundant (after the binds profile is
  re-rendered, so the credential is never unmounted in between), and
  `jailbee new --claude-group <the repo's own group>` creates none at all.
  With `claude.enabled: false` the label is the only thing mounting the
  credential, so it is not treated as redundant. Overrides that already
  exist are untouched until one of those commands runs, and `jailbee claude
  group` names them so they can be found.
- **`jailbee claude group use`/`reset` no longer discard the repo's recorded
  account when nothing moved.** Both invalidated `oauthAccount`
  unconditionally, which is right when the container changes holder and
  wrong when it does not: the name is then lost until some container runs
  Claude again, and nothing else on the host can supply it. They now
  invalidate only when the container's effective group actually changed.
- **`jailbee claude ls` now lists every login on the host and which holder
  each one is live in.** It was a *holder* view: one `live` row — the
  calling repo's — above the host-wide parked store. Which account a
  credential group held was answerable only by naming that group with `-g`,
  a group nothing but one container's temporary override used was not
  discoverable at all, and a group created and never filled looked
  identical to one that did not exist. The table now carries a `GROUP`
  column and a row per login file: every credential group with the account
  it holds (`empty` when it holds none), every repo keeping its own login,
  and every parked login. A new `USED BY` column names the repos resolving
  to each holder and its containers — container *names* where no repo
  resolves to the holder, which is exactly the `jailbee claude group use`
  case and the only evidence such a group is in use. The row this repo
  reads is bold and named under the table. An unreachable Incus daemon
  degrades the container column to `containers ?` instead of failing the
  listing, which it used to do.
  - `-g/--group` on `ls` now **filters** the host-wide table (keeping the
    parked rows) rather than pointing the command at another holder; on
    `use`, `park` and `rm` it keeps its old meaning. Nothing needs `-g` to
    *see* a group any more. `-g none` filters to the holders that share no
    group, the same word the writing commands use for that.
  - `-o json` gains `group`, `repos` and `containers`, and now emits one
    row per holder rather than one live row: a script that assumed a single
    `state: live` row, or that identified a row by `account` alone, needs
    updating — two holders can be logged into the same account, so the pair
    `group` + `account` is what identifies a row. `--fields` accepts
    `group`, `account`, `org`, `state`, `used_by`, `repos`, `containers`.
  - `jailbee claude group` no longer prints its own list of the host's group
    names. It was a second place claiming to describe them and could not say
    which account any of them held; it now points at `jailbee claude ls`.

- **`~/.config/jailbee/global.yaml` is now generated from the schema
  instead of templated.** The ~230-line hand-maintained template
  (`config_init._GLOBAL_TEMPLATE`) was a third independent copy of facts
  already stated in `docs/config.md` and the `Config`/`GlobalConfig`
  models, and could drift from either. `jailbee config init --global` now
  renders the file from two `config_writer.render_documented()` passes —
  one against `Config` for the per-repo-overlay blocks, one against
  `GlobalConfig` for the host-level `claude_credentials` block — so every
  comment is the field's own schema description and cannot go stale. The
  generated file ships with exactly the same integrations enabled as
  before: `gpg`, `ssh`, `jetbrains`, `chrome`, and `agents.claude` all
  default to on, `github` is present but disabled, `claude_credentials`
  defaults to the shared `"default"` group, and the host uid/gid and the
  `~/.gitconfig` bind-mount are still substituted/seeded exactly as they
  were.
- **The dashboard title row no longer jumps.** The `⟳` marker that toggled
  on and off with every gather re-centred the whole title, and the refresh
  timing lived in the subtitle. The title is now left-aligned and ends in a
  fixed-width refresh field (`↻ 12s/3s`, age clamped to two digits), so its
  width no longer changes between frames; the subtitle carries a transient
  notice and nothing else.
- **BREAKING (narrow): `--submodules-only` combined with a container is now
  a usage error (exit 2)** on both `jailbee branch` and the `jailbee
  submodule checkout` alias. It was previously accepted and silently
  ignored — a container's branch is never switched, so there was nothing
  for it to opt out of.

### Added

- **`jailbee config edit` — an interactive editor for both config layers.**
  jailbee exposes 85 settings on the global layer and 77 on a repo config,
  and until now there was no way to change one except by hand against a
  1968-line reference. The editor generates its forms from the pydantic
  models themselves, so every field appears in it with its own help text and
  a new field cannot be forgotten; a closure test in CI
  holds that property up. It shows where each value actually comes from
  (`default` / `global` / `repo`), marks what you have staged and what saving
  will do to it, and — because a repo-level list is *appended* to the global
  one rather than replacing it — shows the global entries you would be adding
  to. `/` searches names and descriptions across every section. `r` resets a
  field by deleting the key, so it keeps following jailbee's own default
  instead of freezing at today's value.

  A save is validated by running the real config loader over the staged file
  first, so the editor cannot write something the CLI would then reject, and
  the previous contents are kept in a `.bak` sibling. The repo's
  `.jailbee/config.yaml` is written with a minimal diff, since it is committed
  and read as a PR diff; `~/.config/jailbee/global.yaml`, which jailbee owns,
  is regenerated with comments taken from the schema. Set
  `config_edit.write_policy` in the global config, or pass
  `--write patch|regenerate`, to choose. A regenerate that would drop
  hand-written comments always shows the diff and asks first.

  Open it with `jailbee config edit` (`--global` for the user-level file),
  with `e` / `E` in `jailbee dashboard`, or from the **Config** menu in the Qt
  GUI. `jailbee config init` now offers to open it. A directory with no
  `.jailbee/config.yaml` is refused for the repo layer rather than shown
  wrongly: its settings come from `global.yaml`'s `scratch.config`, and saving
  a file here would stop that layer being used at all — run `jailbee config
  init` there first. See [`config_edit`](docs/config.md#config_edit).
- **Every remaining config field is editable in `jailbee config edit`.**
  Structured lists — `host_mounts`, `host_ports`, `host_devices`,
  `shared_caches`, `optional_mounts`, `agents`, and the `autostart` steps —
  now open a screen of their own: `n` adds an entry, `x` removes one, `J`/`K`
  reorder, and `Enter` opens an entry's own form, generated from its model the
  same way the top-level fields are. An entry is validated against its model
  when you leave it, so an incomplete one is caught where you made it rather
  than at save time. The nesting is recursive, so an agent's `shared` mounts
  are reachable too.

  Editing one field of one entry addresses that entry's content by index, so
  the other entries and any comments among them are preserved — but a save
  re-emits the file with jailbee's own block-sequence indentation, so a
  config written with indented sequences (`  - `) is normalised on its first
  save. Adding, deleting or reordering rewrites the list, because those
  change what the indices mean.

  `github.api_tokens` can now be set from the editor. Values are never
  displayed — the key list shows a fixed mask, the input is hidden, and a
  token typed this session is redacted from the diff preview the same way one
  already on disk is. `scratch.config`, which has no schema to generate a form
  from, is edited as a YAML block and checked before it is staged.

  A repo config's lists are *appended* to the global ones by jailbee's merge
  rules, so a repo-layer screen shows the inherited entries above your own,
  read-only, and says so: they cannot be removed from a repo config, only
  discarded wholesale by emptying the list.
- **`jailbee claude group ls`** lists the credential groups on this host and
  what each one holds — the same rows and columns as `jailbee claude ls`,
  narrowed to rows that *are* a group (a parked login belongs to none, and an
  ungrouped holder is one repo's own). One builder behind both, so the two
  tables cannot disagree. It is also the signpost the group's help was
  missing once its status view went away.
- **`jailbee claude group create <name>`** creates an empty credential group
  before anything is assigned to it. `set`, `use` and `claude use -g` all
  create the directory on demand, so this is for the case where the group
  should exist first; it is idempotent, and the new group shows up in
  `jailbee claude ls` as `empty` / `unused`.
- **`jailbee claude group rm <name> [--yes]`** removes a credential group
  nothing uses — until now nothing could, and an unused group's only trace
  was a directory to delete by hand. It refuses (with no `--force`) while a
  repo resolves to the group, while the group is the host's default, or while
  a container has been moved into it, naming what to fix in each case; when
  the containers cannot be listed it refuses rather than guessing, since a
  stopped container keeps its label. A login the group still holds is
  **parked** into the host-wide store rather than deleted, so `jailbee claude
  rm` stays the only command that destroys a credential, and the directory is
  removed with `rmdir`, never recursively.
- **`jailbee doctor` now checks the `/etc/subuid` delegation `raw.idmap`
  needs.** Every container maps the host user's own uid/gid into its
  namespace, and `newuidmap` installs no segment `/etc/subuid` has not
  delegated to root. `incus admin init` writes the shifted range and never
  the single-id hole, so on a fresh host every container is created and
  stays `STOPPED` — with the reason only in `incus info --show-log <name>`.
  The new `uid delegation` check reads both files and names the missing
  line. Reported from a new Ubuntu 26.04 install where `jailbee registry up`
  hit exactly this.
- **`jailbee doctor` now diagnoses each bridge by symptom.** The old check
  reported one symptom (no IPv4 lease) on the loose bridge only. The three
  openings a firewalled host needs per bridge fail independently and look
  nothing alike from inside a container, so `network <bridge> reachability`
  walks them in order — lease, then DNS to the bridge's own dnsmasq, then
  egress to a destination the applied ACL already permits — for both
  `incusbr0` and `jailbee-loose`, and names the rule to add. Probes run only
  against containers that are already running: with nothing on a bridge the
  check stays silent rather than launching a container of its own, and only
  a dropped packet accuses the firewall (a refusal is a different fault and
  is reported as no verdict).
- **The TUI dashboard now names itself in the terminal's title bar.**
  `🐝 <repo>/<container>` follows the selected row, so a window switcher
  or a tab strip says which repo you are looking at instead of `bash`. The
  terminal's own title is pushed on the xterm title stack at launch and
  restored on quit. The Qt window's title gained the same bee.
- **`jailbee tui` launches the terminal dashboard**, mirroring `jailbee gui`
  for the Qt one. `jailbee dashboard` is unchanged.
- **`jailbee pr --pr N` binds a container to an existing PR by number.**
  JailBee could already adopt a PR it found for the container's branch, but
  that lookup is by name — it finds nothing when the container's branch is
  named differently from the PR's head branch, and the run then opened a
  *second* PR for the same work. `--pr N` names the PR outright: same
  confirmation and same `pr` / `pr_branch` / `pr_adopted` labels (so the
  foreign-head guards stay on), but a closed/merged or fork PR is refused
  rather than falling through to a new PR — an explicitly named PR is not
  something to silently replace. Re-running with the same number is a no-op;
  a different number asks before retargeting, which is also how a mistyped
  number is corrected. `--pr` with `--as` is a usage error.
  `jailbee submodule pr --pr N` does the same for one submodule, resolved
  against the submodule's own repo and remote.
- **`jailbee pr --stacked` opens a PR *against* the PR a container was
  created from.** A `jailbee new --pr N` container could only ever publish
  into PR #N's head: `jailbee pr` asked yes/no and exited on "no", so work
  done while reviewing had no way to become a PR of its own without leaving
  JailBee for `jailbee git checkout --as` plus a hand-rolled `gh pr create`.
  The first run on a review container now asks what to publish — an
  arrow-key menu — and `--stacked` picks "a new PR based on that head"
  non-interactively (`--yes` keeps meaning "into PR #N"). The stacked PR is
  JailBee's own, so it takes a head branch of its own (`--as`, or Claude's
  proposal; publishing under the reviewed head is refused) and is recorded
  under `user.jailbee.stacked_pr*` — `user.jailbee.pr` goes on naming the
  reviewed PR, which keeps `jailbee ls`'s PR column and `jailbee git push
  --pr` ("Refresh from PR head") pointed at the parent, exactly what a
  stacked container wants when the author pushes more commits. Opening one
  also offers to retarget the container's base branch onto the PR head
  (`--retarget`/`--no-retarget`), anchored from `refs/jailbee/pr/<N>/head`,
  so `jailbee ls` AHEAD counts the stacked work alone instead of folding in
  the whole reviewed PR. Refused on a fork PR, whose head is not a branch in
  your origin and so cannot be a base.
- **Both dashboards can create containers.** In the TUI, `n` asks for a
  branch and a base branch and runs `jailbee new` in the handed-over
  terminal; in the Qt dashboard, `&Container → New…` (Ctrl+N) and the
  repo-group context menu open a dialog and launch the same command in a
  terminal window. The base branch is a field, pre-filled with the branch
  that repo's host checkout is on, because `jailbee new` forks a new branch
  off `default_branch` when no base is given. Everything else — network,
  memory, cpu, mount, autostart — comes from the repo's config, as it does
  for a bare `jailbee new <branch> <base>`. Neither front-end passes
  `--yes`: `jailbee new` keeps asking about branch reuse and about a branch
  autostart config that widens network access.
- **`jailbee claude group` manages which Claude credential group a repo, or
  one container, uses.** `status` shows the repo's group and any container
  deviating from it; `set <name>|none` and `unset` change the repo's
  permanent group (written to `global.yaml`, followed by every container
  that has no override of its own); `use <name>|none [<container>]` and
  `reset [<container>]` set or clear a *temporary* override on a single
  container, stored on the Incus instance rather than in any file, so it
  dies with the container and never reaches a teammate. `jailbee new
  --claude-group <name>` applies that same per-container override at
  creation time. A running Claude session blocks a group change unless
  `--force` is passed, since a live token refresh could otherwise overwrite
  the target group's login.
- **`jailbee new` (and every other command) now works in a directory with no
  `.jailbee/config.yaml`.** A new `scratch:` block in `global.yaml`
  (`enabled: true` by default, seeded by `jailbee config init --global`) lets
  JailBee synthesize a repo config from `scratch.config` instead of exiting
  with "run `jailbee config init`" — layered over the same built-in defaults
  and global-config overlay every repo already gets. Every such directory
  gets its own `container_prefix` (slugified from the directory name) and
  Incus profiles, created on first use, but shares one golden image across
  the whole host — alias `jailbee-scratch-base`, built once and offered
  interactively the first time it's missing. A non-git directory needs
  `jailbee new --mount <name>`; the filesystem root, `$HOME` and any ancestor
  of `$HOME` (`/home`, `/Users`) are refused outright, and a scratch directory
  whose derived prefix collides with a *configured* repo's is refused rather
  than taking its registration over. `jailbee net egress export` is the one
  command that still needs a real config file — there is no `egress_allow:`
  key to replace. `jailbee config validate`/`show` report the synthesized source as
  `global.yaml (scratch.config)` instead of dying on the missing file — the
  former also no longer prints an unhandled traceback in a config-less
  directory, which it did before this change. The registry's
  `RegisteredRepo` gained `synthetic_config` (schema v10), so a scratch
  repo's egress pool keeps refreshing instead of being pruned as soon as its
  (nonexistent) config file goes missing. See
  [`scratch`](docs/config.md#scratch).
- **A generic GUI app registry, plus Firefox as a first-class browser
  alongside Chrome.** `chrome:` becomes `browsers.chrome` (see below), and a
  new `browsers.firefox` block adds Firefox as an equal citizen: its own
  master switch, URL, dark-mode, autostart, and per-container profile pool
  (`firefox-profile`, same pooling machinery Chrome's `chrome-profile` has
  always used) so two containers running Firefox never fight over one
  profile directory or see "Firefox is already running". Unlike Chrome,
  Firefox **defaults to `source: image`**: on Ubuntu the host's Firefox is a
  snap, and `/snap/firefox` is not usefully mountable into a container, so
  `jailbee base build` now installs it (and, when asked, Chrome too) from
  each browser's own upstream apt repository via new `70-chrome.sh` /
  `70-firefox.sh` provisioning snippets, auto-staged from
  `browsers.<name>.source: image` with no separate `enable_snippets` toggle
  to keep in sync. Changing `source` needs `jailbee base build` (`image`)
  or `jailbee apply` (`host`) to take effect.

  Browsers, the JetBrains IDE, and now any number of user-defined
  applications all resolve to one **app registry** (`AppSpec`), read by
  every surface that used to hardcode "IDE" and "Chrome": `jailbee apps ls
  [<container>]` lists every app a repo can launch — config only without a
  container, a live `present`/`missing` probe with one — and
  `jailbee apps run <app> [<args>…] [--container <name>]` launches one by
  name (app name first, container behind `--container` — deliberately not
  the container-first shape `jailbee chrome [<container>] [<url>]` uses,
  since an optional app name plus variadic arguments can't be told apart
  from an optional container in the middle). A new `apps:` config block
  defines a GUI app beyond the builtins (an AppImage, a vendor binary, a
  wrapper script — command, args, cwd, env, description, autostart); an
  entry with `top_level: true` is also promoted to a bare `jailbee <name>
  [<args>…]`, which keeps `apps run`'s own shape — name another container
  with `--container <name>`, never as a positional, and an argument that
  starts with a dash needs a `--` separator (`jailbee figma -- --flag`).
  A name colliding with a built-in command is reported by `jailbee config
  validate` as a config error. `jailbee browser [<container>] [<url>]`
  launches whichever browser `browsers.default` names, or the single
  enabled one. Both dashboards' action menus and quick-launch surfaces now
  read the same registry instead of two hardcoded IDE/Chrome switches.

  `jailbee exec` gained `--detach`/`-d`: runs any command in the background
  — the same detached-`incus exec` mechanism every registry launch already
  used — so it returns immediately and logs to a file inside the container
  instead of the terminal. Needed for a GUI app run by hand
  (`jailbee exec <name> -d -- firefox`), useful for anything long-running.

  The top-level `chrome:` block is **deprecated**: it is folded into
  `browsers.chrome` at load time with a hint on stderr (once per process),
  and is removed in 2.0.0 — the same release that drops
  `.gie/config.yaml`. See [`browsers`](docs/config.md#browsers) and
  [`apps`](docs/config.md#apps).
- **`jailbee branch [BRANCH] [--container NAME] [--submodules-only]`** puts
  the whole tree, superproject and submodules, on one branch. Replaces
  `jailbee submodule checkout`, which stays as a hidden deprecated alias with
  its original argument shape. There is no `-c` short form for
  `--container`: `-c` is `--config` on every jailbee command.
- **`jailbee submodule pr` is now interactive on a TTY:** it asks which
  container (even when there is only one), offers a picker over every
  submodule instead of erroring when several are ahead, and confirms a plan
  block before transporting or publishing anything. `--yes` skips the
  confirmation but not the pickers. `--open` is unaffected. Off a TTY nothing
  is asked and no exit code changes; the several-ahead listing gains
  `[dirty]`/`[gitlink stale]`/`[detached]` flags from the same rendering the
  new picker uses, so a script grepping that listing sees more than before.
- **`jailbee git merge <source…> --into <target>`** merges one container's
  branch into another through the host, submodules included, **without a
  host checkout** — objects travel source → host → target and no host
  branch, index or superproject working tree is touched (a host sub-repo can
  still be created, for a submodule born in the source container). Neither
  end is ever inferred, but either may be omitted on a TTY and is then asked
  for — the sources first (a checkbox over the running clone-mode containers,
  which merges in the order the rows were *listed*, not ticked; single-select
  under `-b`, since one branch cannot describe several sources), the target
  second. Off a TTY both must be given and the error names the missing ones.
  Several sources are merged one at a time, in the order given; the run
  stops at the first conflict or failure and always reports what landed,
  what stopped it, what was not attempted, and the command to resume.
  Conflicts are resolved inside the target with `jailbee shell <target>`.
  Each source that lands prints its own `── Submodules` block naming the
  gitlinks its merge moved, read inside the target container — the merge
  commit exists nowhere else, so the host can resolve neither end of that
  diff. `--plain` transports the refs only and reports "transported", not
  "merged". There is no top-level `jailbee merge` alias — that bare verb
  used to name today's `jailbee git pull`, and reusing it here would
  resurrect the ambiguity.
- **`jailbee git fetch` now places the host branch and every submodule
  branch of the same name at the container's state, without switching the
  working tree.** Previously it only landed the fetch under
  `refs/jailbee/<short>/<branch>`, leaving nothing to switch onto until
  `jailbee git checkout` ran; now `jailbee branch <branch>` moves the whole
  tree onto what was just fetched. New `--as <name>` writes a
  differently-named host branch; new `--force` overwrites one that has
  diverged, except the branch currently checked out (always refused there,
  since moving it would desync the index and working tree).

## 1.2.2 - 2026-08-28

### Fixed

- **A polluted cache pool root is now resolvable from the command line
  instead of by hand.** When a pool root (e.g. `caches/gradle`) held both
  `slots/` and loose cache content, every command that boots a container
  refused with "Move or delete the loose entries by hand, then re-run" —
  and there was no supported way to do it. `jailbee apply` and `jailbee
  init` now offer to move the loose entries to a timestamped sibling
  directory, which unblocks the pool without deleting anything: a pool root
  is a cache directory, but `~/.gradle` also holds `gradle.properties` and
  `init.d/`. `--yes` never moves anything.
- **`jailbee apply` no longer offers a restart that cannot succeed.** With a
  pool root still unresolved, every restart hit the same error once per
  container, after the user had already been shown it. Apply now says so in
  one line and skips the restarts.
- **`jailbee new` fails before creating anything, not half-way through.** An
  unresolved pool root surfaced from `allocate_startup`, by which point the
  container existed with its GUI sockets and port forwards attached — and in
  background mode it arrived as a traceback in a log file. `new`, `start`
  and `restart` now check the pools up front, in the terminal the user is
  still sitting at. `jailbee doctor`'s advice for this state is true again.
- **A restart failure no longer leaves the upgrade hint nagging.** `jailbee
  apply` recorded its watermark only when every restart and port forward had
  also succeeded, so `jb ls` went on advising an `apply` that had in fact
  written the profiles, ACL, `/etc/hosts` and dockerd proxy. Those failures
  are still reported and still exit non-zero.

## 1.2.1 - 2026-08-28

### Fixed

- **The upgrade hint no longer attributes a release's changes to an older
  version.** When jailbee has never observed `jb base build` (or `jb apply`)
  run in a repo, its watermark is the version the repo was *first seen* under,
  and that assumption survives later upgrades. The hint printed that watermark
  as the release that changed things, so 1.2.0's golden-image changes were
  announced as "jailbee 1.1.0 changed what `jb base build` produces". The line
  now names the releases the listed reasons actually come from.

## 1.2.0 - 2026-08-28

### Added

- **`jailbee claude` switches which stored Claude login a repo's containers
  use.** `jailbee claude park` stores the login in use and empties the holder
  — the credential group directory, or the repo's own config home when it
  shares none — so the next `claude` in a container prompts `/login` and a
  second account enters the pool. `jailbee claude use <email>` then swaps
  between them: the live credential is parked, the target is activated, and
  every member repo's recorded account is repointed at it. The account record
  travels *with* the grant — parking copies Claude Code's own `oauthAccount`
  into the parked file, activating writes it back — so `jailbee claude ls`
  names the live account straight away and two switches in a row keep both
  filenames. Without a record to restore (a login that entered through
  `/login`, never parked by jailbee) the field is cleared instead and Claude
  Code repopulates it from the credential it now finds. A running Claude session adopts the new
  login on its next turn — the credential file's mtime is what invalidates its
  cached token — so nothing needs restarting; only the account name shown in
  `/status` can lag. `jailbee claude ls` lists the store with the live account
  first, `jailbee claude rm` deletes one for good. Both `use` and `rm` take the
  account as an *optional* argument: run either bare and it offers the stored
  logins as an arrow-key menu, like `jailbee shell`/`jailbee tmux` do for
  containers, with TAB completion over slot names when you'd rather type. The switch runs under Claude
  Code's own advisory locks, so a concurrent token refresh cannot overwrite it,
  and it carries the machine-shared credential keys (`mcpOAuth`,
  `pluginSecrets`, …) across from the live file rather than restoring the
  target's stale copies. A login is always **moved**, never copied: two copies
  share one refresh-token lineage and the first rotation would silently log
  the other out. No `cswap`, no database table, no golden-image rebuild —
  the store is `<xdg_data_home>/jailbee/claude-credentials/_parked/` and the
  filesystem is the only state. `jailbee doctor` reports the live account and
  the parked count once anything is stored.
- **Several repos on one host can now share a single Claude Code login.**
  `claude_credentials` in `~/.config/jailbee/global.yaml` names a `group`
  every repo on the host defaults into, with a per-repo `repos:` map
  (keyed by `container_prefix`) to override it — an explicit `null` there
  opts one repo out while the rest of the host still shares. The block is
  host-level only; setting it (or the derived `claude_credentials_dir`) in a
  repo's committed `.jailbee/config.yaml` is rejected, since a group name is
  a property of this one machine. `jailbee apply` does the work: it creates
  `<xdg_data_home>/jailbee/claude-credentials/<group>/` and **moves** this
  repo's stored credential into it. When the repo *and* the group already
  hold one, only one login can be shared and the other becomes unused, so
  `apply` asks which to keep — the group's, this repo's (which re-points
  every member repo), or cancel — and deletes the loser; the two are
  independent grants, so nothing the survivor depends on is touched. Without
  a TTY to ask on, it refuses rather than silently discarding a login. Only
  the credential is shared — each repo keeps its own `~/.claude`, so
  project history, MCP config and sessions stay per-repo — and no golden
  image rebuild is needed: the mount and the
  `CLAUDE_SECURESTORAGE_CONFIG_DIR` env var reach existing containers on the
  next `jailbee apply`. `jailbee doctor` reports the group, its directory,
  and the other member repos, and catches the one broken state (group
  configured but `apply` not yet run). A `global.yaml` generated by
  `jailbee config init --global` now ships `group: default`, so a fresh host
  shares one login with no configuration at all; an existing `global.yaml` is
  never rewritten, so hosts that predate the key keep every repo on its own
  credential until they opt in. Turning sharing on for a host whose repos are
  already logged in is a migration — every `jailbee apply` after the first
  asks which login to keep — which is exactly why the default lives in the
  template rather than in the schema.
- **`jb setup` installs the post-install steps a package install cannot.**
  Shell completions for both console scripts, the `jailbee-net-refresh` user
  timer, and jailbee's Claude Code skills in `~/.claude/skills` used to be
  inlined in this repo's `make install`, which meant a `uv tool install
  jailbee` never performed them and nothing said so. `jb setup` is the
  machine-level counterpart to the per-repo `jb init`: interactive by default
  (one question per step, defaulting to yes for a missing step and no for one
  already in place), `--yes` for scripts, `--only` to pick steps and
  `--shell` to override shell detection. It needs no repo config, so it works
  from the directory a fresh install starts in, and every step is idempotent
  — re-run it after upgrading. Completions go where each shell already looks,
  so bash and fish need no rc edit; zsh's `compinit` line is offered
  interactively and only ever printed under `--yes`. Host prerequisites
  (Incus, the firewall, UID delegation) are deliberately out of scope: the
  command ends by pointing at `jb doctor` and
  [docs/installation.md](docs/installation.md).
- **The commands you run daily say once when a setup step is missing.**
  `jb ls`, `jb new` and `jb shell` print a one-shot hint on stderr naming the
  missing steps and `jb setup`. It fires at most once per machine — running
  `jb setup` silences it too, declined steps included — so a long-time user
  whose install predates this sees it once and never again. `jb doctor` is
  where the state stays visible: it grew `shell completions` and
  `claude skills (host)` checks (the latter only when the Claude integration
  is enabled), and its inactive-timer advice now names `jb setup` rather than
  `jb init`, which is per repo and refuses to run twice.
- **`jailbee net egress ls|add|rm|export`** (short alias `jailbee egress`)
  widens one container's, or this host's copy of the repo's, strict-mode
  allowlist without editing committed config. `add`/`rm` default to
  container scope (the entry lives in the container's own
  `user.jailbee.egress_extra` label and dies with it); `--repo` scopes to
  every container of the repo on this host instead (host-local state, not
  in git). Both materialise against the container's **current** network
  mode — adding to a `loose` container stores the label but changes no ACL
  until it returns to `strict`. Overrides are additive only: `rm` refuses
  an entry that exists only in `config.yaml`, pointing at the file, but
  removes one that is *also* stored as an override, which is what makes
  the promote-then-clean-up workflow below actually work. `ls` shows every
  applicable entry with its source; `export` prints a complete replacement
  for the config's `egress_allow:` key (existing entries plus promotable
  overrides) to paste over the whole key rather than append — a second
  `egress_allow:` key would make `yaml.safe_load` silently keep only the
  last one. `jailbee net status` gained a section listing every
  egress override on the host.
- **jailbee now tells you when a release needs `jb base build` or `jb apply`
  re-run.** Some releases change what the golden image contains
  (`provision/install.sh`, `install.d.available/` snippets, provisioning env)
  or what `jb apply` writes (profiles, ACL); neither is re-run automatically,
  so a user who upgrades the tool could keep a stale image or stale profiles
  indefinitely with nothing to say so. Each release now declares its
  requirements in `UPGRADE_NOTES`, jailbee records per repo the version at
  which `jb base build` and `jb apply` last ran, and the difference is
  reported as a non-blocking hint on stderr from `jb ls`, `jb new` and
  `jb shell`, plus an `upgrade actions` check in `jb doctor`. The hint names
  the reason, not just the command, and repeats until the action actually
  runs — a partly failed `jb apply` (a restart or port-forward failure) does
  not count as having run. Repos are backfilled silently on first sight, so
  no backlog is invented for history jailbee never observed; only the
  release that introduces the tracking can advise about itself. An install
  whose version jailbee cannot read at all (it reports `0.0.0+unknown`, which
  means the package metadata is missing) is silently excluded — there is
  nothing to compare. Editable installs are not excluded: they report the
  version in `pyproject.toml` and take part like any other.
- **Generic agent support: `agents:` config key.** Claude Code's integration
  — shared credentials/settings mount, strict-mode egress, install/update at
  `jailbee new` time, autostart launch, `jailbee doctor` check — is now a
  declarative mapping any terminal coding agent can use, not code specific to
  Claude. Six presets ship (`claude`, `codex`, `gemini`, `aider`, `opencode`,
  `grok`); enabling one is usually two lines
  (`agents: {codex: {enabled: true, autostart: true}}`), and every preset
  field is overridable. Only `claude` is exercised in production — the other
  five are untested templates whose package names, config paths and
  especially host lists are best-effort, corrected by whoever adopts one. An
  agent name outside the shipped six works too, with no preset base. See
  [docs/agents.md](docs/agents.md).
- **`agents.claude` is the preferred spelling** of Claude's config block. The
  existing top-level `claude:` block remains a supported legacy alias —
  translated into `agents.claude` at load — and defining both at once is a
  `ConfigError`.
- **`jailbee submodule pr [CONTAINER] [PATH]`** opens or updates a pull
  request in a submodule's own GitHub repository, for commits made inside
  that submodule in a container. A submodule is a separate repo, so it needs
  its own PR — `jailbee pr` publishes only the superproject branch and the
  two commands are independent, with one PR produced per run. Target
  selection is automatic when exactly one submodule has commits ahead of its
  own base anchor (`refs/jailbee/base/<super-base>`, pinned at container
  creation) — deliberately not the superproject's gitlink diff `jailbee ls`
  uses, so commits made inside a submodule are seen even before the gitlink
  bump lands in the superproject; several candidates are listed and require
  `PATH`. Base and head branch names are resolved from the submodule's own
  data (`.gitmodules`, its own remote's `HEAD`, or Claude's proposal when
  `claude.ai_pr_branch` is on), not inherited from the superproject, and the
  chosen head is remembered per submodule path so a re-run updates the same
  PR. Flags mirror `jailbee pr` (`--title`, `--body`, `--base`, `--as`,
  `--ready`/`--draft`, `--description`, `--no-ai`, `--force`, `--yes`,
  `--web`, `--open`), with `--branch/-b` repointed to mean "read from the
  submodule" rather than the superproject. The whole decision matrix
  (AI title/branch generation, PR adoption, foreign-head guards, outcome
  rendering) is shared with `jailbee pr` via a new internal `pr_flow` module
  — `jailbee pr`'s own behaviour is unchanged. See
  [Submodule pull requests](docs/git-bridge.md#submodules).
- TUI dashboard: fold repo groups with `Space` (or `Enter` on a group
  header), and a settings overlay on **F2** / `S` for columns and folding.
  Repo headers are now cursor stops.
- GUI dashboard: **View ▸ Columns**. The two front-ends keep independent
  settings.
- **BREAKING: `jailbee submodule checkout -b <branch>` now switches the host
  superproject too.** It used to align the submodules and leave the
  superproject wherever it was, so moving the whole tree took two commands
  (`git checkout <branch>`, then this one) and a bare `-b` quietly produced a
  superproject/submodule mismatch instead. `-b` now means "put the tree on
  this branch": the superproject checkout runs first — it is what rewrites the
  gitlinks the alignment places branches at — and a refused checkout (dirty
  tree, unknown branch) fails without touching the submodules. Pass
  `--submodules-only` for the old behaviour; it is also the way to align
  submodules from a detached HEAD or to keep a deliberate mismatch. A
  container's branch is its identity, so `jailbee submodule checkout <name> -b`
  is unchanged: pure submodule placement, no branch switch.
- **BREAKING: Claude Code's `~/.claude.json` moved inside the shared `~/.claude`
  mount.** The golden image now exports `CLAUDE_CONFIG_DIR=$HOME/.claude`, so
  Claude Code reads and writes `~/.claude/.claude.json` instead of
  `~/.claude.json`, and the separate file-level bind mount
  (`<shared_dir>/claude.json`, Incus device `claude-json`) is gone. A
  file-level bind cannot survive an atomic rewrite: temp-file + rename
  replaces the inode and the container keeps the old, unlinked one — so any
  host-side write to that file was invisible inside the container.
  **To upgrade:** run `jailbee base build` (for the new environment variable)
  and `jailbee apply` in each repo (to move the existing file and drop the
  device), then re-create containers from the new image. `jailbee apply` moves
  `<shared_dir>/claude.json` to `<shared_dir>/claude/.claude.json`
  automatically; it never overwrites an existing destination.
  `CLAUDE_CONFIG_DIR` is also set as a base-profile environment variable, so
  between `jailbee apply` and re-creating a container, existing containers
  already get it on every `incus exec` — no window where `claude` writes to
  the wrong path, even before the image is rebuilt or the container re-created.
  `jailbee new` performs the same migration in a repo that has not been
  re-`apply`ed yet, so the pre-move file is never orphaned by a fresh
  container onboarding into the destination first.
- **The Claude install/update step now runs bounded, with its output kept.**
  It used to run through an unbounded `incus.exec` call; it now runs through
  the same autostart step pipeline every other agent's install/update uses,
  bounded by `autostart.step_timeout` (default 600s) and landing in a
  persistent tmux window instead of being captured and discarded. A stuck
  install is therefore capped at `autostart.step_timeout` instead of hanging
  `jailbee new` indefinitely, and its output is inspectable afterwards via
  `jailbee tmux`.
- **Every agent install/update command runs in its own `bash -c` child
  shell.** A command spanning multiple lines — which every bundled install
  script and any user `install: |` block scalar is — used to be pasted
  verbatim into the shell line that records the step's exit code, so a `set -e`
  trip, an explicit `exit`, or just the script's trailing newline stopped that
  bookkeeping from ever running. The step then sat until
  `autostart.step_timeout` elapsed and reported a timeout regardless of what
  actually happened.
- **`ensure_agents` starts the container's autostart tmux session even under
  `--no-autostart`.** Agent installs are infrastructure rather than user
  autostart commands (the same reasoning `inject_github_token` already
  follows), so they run either way and need the session to run in. Visible
  consequence: `jailbee tmux` on a `--no-autostart` container now finds a
  session with an `install-<agent>` window in it rather than nothing.
- **The Docker registry mirror is now opt-in by detection.**
  `docker_registry_mirror.enabled` defaults to `auto`: the mirror is wired only
  into repos that ask for it — a golden image that would contain Docker
  (`golden.stacks.docker`, an `enable_snippets` / `install.d` `50-docker`, a
  `golden.extra_apt_packages` entry starting with `docker`, minus
  `disable_snippets`), a non-empty per-repo
  `docker_registry_mirror.extra_registries`, or `golden.stacks.ecr`. Repos
  without any of those no longer need the mirror container to exist at all. Set
  `enabled: true` in `~/.config/jailbee/global.yaml` to force the previous
  behaviour for every repo; `false` still disables it everywhere.
  **Upgrade note:** if a repo's image has Docker by a route jailbee cannot
  detect — a differently-named `install.d` snippet, a custom
  `golden.provision_script` without `golden.stacks.docker`, or Docker installed
  by hand inside a container — its strict containers lose the `/etc/hosts`
  mirror pin and the ACL rule on the next refresh while their dockerd keeps
  proxying to the now-unresolvable mirror host, so `docker pull` inside the
  container fails. Set `docker_registry_mirror.enabled: true` (or declare the
  stack and rebuild the golden image).
- The dashboards no longer show **IP** by default, matching `jailbee ls`.
  MEM remains the one deliberate difference between the two default column
  sets. Enable IP in the dashboard settings (F2 / View ▸ Columns) or ask for
  it with `ls --fields ip`.
- **`dashboard:` in `global.yaml` and `.jailbee/config.yaml` is deprecated.**
  Each dashboard front-end now remembers its own columns, editable in the UI.
  Your global block is imported into each front-end's own settings the first
  time you open that dashboard after upgrading; the key is still accepted but
  ignored, and can be deleted once both the TUI and the GUI have been opened.
  **A repo-level `dashboard:` block is dropped, not imported** — the setting
  is personal and cross-repo, so only the global file is read this way.
  `jailbee config validate` reports both, and — like the existing
  `golden.python` deprecation — this now makes `config validate` exit 2 for a
  config that previously validated clean, so upgrading can turn a green CI or
  pre-commit hook red until the block is removed.
- **Generic cache pools: `pooled_caches`, and Gradle/Maven join Chrome as
  per-container instead of shared.** A repo's containers used to share one
  `~/.gradle` (and one `~/.m2`) through a single profile-level bind mount, so
  Gradle and Maven's own inter-process lock on the cache directory was
  shared across containers too — a build in one container made every other
  container's build wait on that lock, or fail once it timed out, which in
  practice surfaced as an agent process timing out inside a container. The
  mechanism `chrome_pool.py` already used for Chrome's profile is now
  generic (`pool.py`), and applies to any cache named in the new
  `pooled_caches: {name: bool}` config key or carrying its own `pool:`
  block on a `shared_caches` entry (`SharedCache.pool`). `POOL_PRESETS`
  ships built-in specs for `gradle`, `m2`, `npm`, `pnpm-store` and
  `chrome-profile`; `gradle`, `m2` and `chrome-profile` default on, while
  `npm` and `pnpm-store` ship a preset but leave pooling to an explicit
  `pooled_caches: {npm: true}` / `{pnpm-store: true}`. A pooled cache is
  not a shared mount: each container gets its own slot directory under
  `<shared_dir>/<host_subpath>/slots/`, attached as a disk device named
  `<cache name>-slot`, allocated at container creation and on every boot (or
  on demand, for Chrome) and released at `jailbee destroy`. A fresh slot is
  seeded by copying the warmest existing slot, with each preset's
  `link_paths` subtrees hardlinked instead of copied — a multi-gigabyte
  Gradle module cache or Maven repository costs almost nothing per extra
  container this way. `link_paths` may only name subtrees written once and
  later deleted whole, never rewritten in place: hardlinking a lock file
  would restore exactly the cross-container sharing pooling exists to
  remove. `jailbee pool ls [NAME]` / `jailbee pool prune [NAME]` replace
  `jailbee chrome-pool ls/prune`, which remains a hidden, deprecated alias
  scoped to the Chrome pool; `pool ls`'s footer prints the deduplicated
  on-disk total, since summing per-slot sizes counts every hardlinked file
  once per slot and over-reports severalfold. `jailbee init` and
  `jailbee apply` create the pool layout and migrate a pre-existing cache
  sitting directly under the pool root into `slots/slot-0`, so it stays warm
  as the first seed rather than being discarded; a pooled cache attaches
  when a container next boots, so restart any container that was running
  during `jailbee apply` before trusting it to be using its own slot.
  `jailbee doctor` reports a pool root that still needs migrating.
  See [`pooled_caches`](docs/config.md#pooled_caches).

### Fixed

- **A container boot no longer hijacks the host's gpg-agent and PulseAudio
  sockets.** The `gpg-socket` and `pulse-socket` devices bind-mount the host's
  own `/run/user/<uid>/gnupg` and `/run/user/<uid>/pulse` *directories* into
  the container, and the golden image enables linger — so the container runs
  its own `systemd --user`, whose `gpg-agent.socket`, `dirmngr.socket` and
  `pulseaudio.socket` listen on paths *inside those mounts* and unlink
  whatever file is already there before binding. Every container boot
  therefore deleted the host's live sockets: the host gpg-agent logged
  `socket file has been removed - shutting down` and the container's agent
  answered in its place — with no smartcard access, so a YubiKey silently
  disappeared from `ssh-add -l` on the *host*, mid-session, until the
  container's agent was killed and the host's socket units restarted by hand.
  Both devices are now mounted read-only, which turns that unlink into
  `EROFS`; connecting to a unix socket needs no writable filesystem, so agent
  forwarding and audio are unaffected, and the mount is read-only from the
  container's side alone, leaving the host free to re-create its own sockets.
  `install.sh` additionally masks those user socket units (`systemctl
  --global`), so the container does not even try and no failed units
  accumulate in its user session. The read-only flag is what covers gpg's own
  agent autostart, which never goes through systemd. Existing containers pick
  the flag up on their next `jb start`/`jb restart` (every boot path detaches
  and re-attaches these devices); the masking needs a `jb base build`.

- **A successful `jb start`/`jb restart` clears the failed boot record it
  supersedes.** A background boot that failed leaves a `failed` job row
  behind, and only `jb job clear` used to remove it: a foreground
  `jb restart` brought the container back up, ran autostart, and left
  `jb ls` still flagging the container while the attach guards kept
  pointing at `jb job clear`. A foreground boot that completes (autostart
  included) now clears that row itself. Only *boot* records: a failed
  `jb new` means the container's setup — clone, credential wiring, first
  autostart — never finished, which a reboot does not complete, so its
  record survives to keep saying so, and `jb job clear` stays the way to
  acknowledge it. A live job's record is left alone too, since its worker
  is still writing to the container. Background boots already behaved
  this way; the row is overwritten on spawn and deleted on success.
- **`jb doctor` reports when the refresh timer runs a different jailbee.**
  `install_systemd_units` bakes `which("jailbee")` into
  `jailbee-net-refresh.service` at install time and rewrites the unit only
  when its rendered content changes, so a path that stops being the current
  install sticks — and that unit fires every minute, unprompted, carrying the
  `loose` TTL auto-revert with it. A stale one therefore means old code on a
  schedule (which is how the state database used to get reset) and a TTL that
  quietly stops honouring `jb net loose --for`. The new `net refresh binary`
  check compares the unit's `ExecStart` with the `jailbee` on PATH and points
  at `jb init` when they differ. It reports nothing when there is nothing to
  compare — no unit (the timer check already says so) or no `jailbee` on PATH
  (a `uv run` dev invocation is not a broken unit).
- **The state database is opened once per process, not once per call.**
  `get_engine` built a fresh engine — new connection pool, full
  `_ensure_schema` including `create_all` — on every call, and the dashboards
  call it on every refresh tick. Besides the per-tick cost, that is what gave
  the reset above its reach: a dashboard left open across an upgrade kept
  re-asserting its own (older) idea of the schema over a database a newer
  jailbee had already migrated, several times a minute, for as long as the
  window stayed open. The engine is now cached per database path for the
  lifetime of the process, so the schema is checked once, at startup: a stale
  process serves the schema it started with and simply does not see rows and
  tables added since, until it is restarted.
- **An older jailbee no longer wipes the state database.** `_ensure_schema`
  reset the whole database whenever the on-disk schema version was one it
  could not reach by forward migration — which includes the everyday case of
  running an older jailbee against a newer database (a rollback, or a
  maintainer moving between branches). The reset was justified with "pool data
  is regenerable from DNS", but it dropped every table: `registered_repo` in
  particular is the dashboard's only way to map a container back to its repo
  and the refresh timer's only work list, and nothing rebuilds it. The visible
  result was a dashboard where every repo except the current directory's
  rendered as a view-only `(orphan)` group, plus egress pools that quietly
  stopped being refreshed — with no error anywhere. A newer database is now
  used as-is (migrations are additive, so it is a superset) and its version is
  left alone. A genuine gap in the migration chain still resets, but copies
  the database aside first — `state.sqlite.bak-v<version>`, via SQLite's own
  backup API so WAL contents come along — and logs where it went. Re-register
  a repo the old behaviour dropped by running `jb apply` in it.
- **A background `jb new` no longer dies with its job row.** Every phase
  update, failure record and cleanup of a detached `new`/`destroy` worker went
  straight to the state database with nothing catching a write failure. So the
  reset above cost more than bookkeeping: an older jailbee dropping
  `background_op` under a live worker ended the whole operation with
  `sqlalchemy.exc.OperationalError: no such table: background_op` in the job
  log — before the container was even created — and the fix for the reset
  cannot help here, because the process doing the dropping is the *old* build
  still running. Job rows are bookkeeping for `jb ls` / `jb job`, not part of
  the container, so each write is now guarded: a failure warns on stderr, into
  the job log where the traceback used to be, and the create or destroy
  carries on. The same guard covers the foreground's own insert (which runs
  after the worker is already spawned) and the engine lookup itself, so an
  unwritable state dir costs tracking instead of the container.
- **Claude Code no longer re-onboards in every new container after the
  `.claude.json` relocation.** The relocation has two halves: `jailbee new`
  retires the `shared-claude-json` device (the whole repo's, since it rewrites
  `<prefix>-binds`), while the replacement — `CLAUDE_CONFIG_DIR`, pointing
  Claude Code at the shared `~/.claude` mount — was written only by
  `jailbee apply` and `jailbee base build`. Upgrading jailbee and carrying on
  with `jailbee new` therefore left neither in place: Claude Code resolved the
  container-local `$HOME/.claude.json`, found nothing, and asked for a login
  in every container, each time. The upgrade advice is a non-blocking hint, so
  nothing stopped it. `jailbee new` now sets `environment.CLAUDE_CONFIG_DIR` on
  `<prefix>-base` when nothing declares it yet — one key, not a profile
  rewrite, and never over an existing value, so a `container.env` override and
  `jailbee apply`'s own rendering both stay authoritative. Incus injects
  `environment.*` into every `incus exec` whatever the image holds, so this
  repairs the repo's existing containers too, with no rebuild. `jailbee apply`
  (and `jailbee base build`, for shells jailbee does not spawn) remain the
  documented upgrade actions.
- **`jailbee pr` no longer looks like it hangs on the container fetch.** The
  fetch summary and the dirty-tree warning are now printed *before* the push
  to the upstream remote, followed by an explicit
  `Pushing '<branch>' to origin…` line. `git push` inherits its output and
  prints nothing until the remote answers, so a push blocked on remote
  authentication left git's own fetch output as the last thing on screen and
  read as a stalled fetch — several steps earlier than where the command
  actually was. The container-side `git status --porcelain` probe that runs
  between the two is also bounded by a 60-second timeout now, so a stalled
  `incus exec` reports instead of waiting forever.
- **`claude` no longer breaks in one container when another container
  updates it.** The Claude version store (`~/.local/share/claude/versions`)
  is a bind mount shared by every container of a repo, but
  `~/.local/bin/claude` is a per-container symlink pinned to one exact
  version at `jailbee new` time — and Claude's own updater prunes old
  releases from the shared store. A `claude update` in any container could
  therefore delete the version another container pointed at, leaving a
  dangling launcher (`-bash: .../claude: No such file or directory`) that
  never healed, because the relink only ran at `jailbee new`. The golden
  image now ships `/etc/profile.d/jailbee-claude.sh`, which repoints a
  missing or dangling launcher at the newest usable release in the store on
  every login shell — the path every in-container `claude` invocation takes.
  A healthy pin is left alone, so `claude.auto_update: false` keeps its
  version. Requires a base-image rebuild (`jailbee base build`); existing
  containers can be repaired in place with
  `ln -sfn ~/.local/share/claude/versions/$(ls -1 ~/.local/share/claude/versions | sort -V | tail -1) ~/.local/bin/claude`.
- **A stopped or missing registry mirror is no longer fatal.** `jailbee init`
  (which the docs tell you to run *before* `jailbee registry up`) and
  `jailbee apply` now warn and continue instead of aborting, and the background
  egress refresh logs instead of raising. `jailbee start` / `jailbee restart`
  never aborted on this and still don't: they skip the `/etc/hosts` mirror pin
  silently. `jailbee doctor` no longer reports a red mirror line for repos that
  don't use Docker, and one repo's failed refresh no longer skips every other
  registered repo in the same cycle. `jailbee new` still refuses in strict mode,
  where the mirror is the container's only route to Docker Hub.
- **`jailbee net strict` warns when the mirror a repo wants is unavailable.**
  Going strict is what removes the container's direct route to Docker Hub, so
  the switch is the last point at which the remedy
  (`jailbee registry up && jailbee apply`) can still be named — previously it
  was silent, and a container created with `--network loose` while the mirror
  was down became a strict container with a broken `docker pull` and no
  indication why.
- **`jailbee net refresh` exits non-zero again when a repo's refresh raises.**
  The new per-repo error handling in the 60-second refresh loop dropped the
  failed repo from the results, so the command (verbatim the systemd unit's
  `ExecStart`) printed nothing and exited 0. Failures are now recorded as an
  `error` result and reported as `FAIL`.
- **Listing a container no longer takes git's index lock.** The git-status
  probe behind `jailbee ls`, the `jailbee git push` picker and both dashboards'
  periodic refresh only reads — but `git diff`, `git diff --cached` and
  `git submodule foreach 'git diff'` refresh the index and write it back, which
  takes `.git/index.lock`. A refresh landing on the same container as a write
  therefore makes the write fail — the shape of a failure seen in the wild,
  where `jailbee git push --merge` died with `error: Unable to create
  '/home/dev/<repo>/.git/index.lock': File exists` mid-fast-forward and
  succeeded on an immediate retry. The probe and the dirty-tree preflight now
  run with `GIT_OPTIONAL_LOCKS=0`, so they neither take the lock nor fail on
  one — at the cost of not persisting the refreshed stat cache, which nothing
  here reuses.
- **A container-side `git merge` / `rebase` / `reset --hard` blocked by
  `.git/index.lock` is retried instead of reported.** These refuse to start
  while another git process holds the lock, and they refuse before changing
  anything, so `jailbee git push` now retries three times with a linear backoff
  — enough for the short-lived git command that causes the contention in
  practice (an editor, a coding agent, another `jailbee` invocation). A lock
  that outlives the budget is reported as what it is, naming the lock file and
  how to inspect it, rather than as a wall of `incus exec` command line plus
  git's own advice.

## 1.1.0 - 2026-08-20

### Added

- **The workflow commands are in both dashboards' action menus.** `pr` (create
  or update the PR — not just `pr --open`, which only views one), `git push`
  ("update from base"), `git pull` ("send commits to host"), `git diff` and
  `job log` were reachable only from the command line, which meant leaving the
  view that told you they were needed. Every entry is gated on whether it would
  do something: the PR and git-bridge verbs need a running clone-mode container,
  `git pull` needs commits ahead of the base, `git diff` needs something to
  show, `job log` needs a job row. A git status that is merely unknown — under
  `--no-git`, or before the first git-tier refresh — hides nothing, because a
  missing column is not evidence of a clean tree.
- **Output from those commands survives long enough to read.** In the TUI
  `git diff` opens in `$PAGER` (`less -R`, then `more`) with colour forced past
  the pipe, and `pr`/`git push`/`git pull`/`job log` wait for Enter before the
  dashboard repaints over them. Their own prompts keep working, since the TUI
  hands over the real terminal.
- **`jailbee git diff --color/--no-color`** to force colour either way. The
  default still follows stdout; the dashboard's pager path needs the override
  because a pipe is not a TTY.
- **The Qt dashboard runs those commands as a GUI, not in a terminal.** Only
  `shell` and `tmux` still open a host terminal emulator, because they need a
  real TTY. The printing verbs stream into a JailBee window with Stop and Copy
  buttons and the exit code on its status line — non-modal, so the dashboard
  keeps refreshing behind it and several commands can be watched at once. Stop
  exists because `job log` on a live job follows the worker's log until it is
  stopped. The questions those commands would ask on a TTY are asked up front in
  Qt dialogs and passed as flags, since the GUI's child process has no stdin:
  `git push`'s merge/rebase choice (only when the repo's `push.default_action`
  is `ask`), `pr`'s draft/description/adoption choices, and a confirmation for
  `git pull`, which is the one bridge command that writes to the host's own
  working tree.
- **"Refresh from PR head" in both dashboards' action menus.** A container
  created with `jailbee new --pr N` falls behind whenever the PR's author
  pushes; the entry dispatches `jailbee git push <name> --pr`, which catches it
  up. It appears only on a review container — one whose PR JailBee did not open
  from its own branch, the `#123↓` case in the PR column — because an authored
  PR's head is downstream of the container and the refresh could only be a
  no-op. Like the base update it sits beside, it needs a running clone-mode
  container. The Qt dialog asks only the merge/rebase/plain question here: `--pr`
  is itself the source, so there is nothing to ask about `push.default_source`.
- **Quick-action keys in `jailbee dashboard`.** `t` attaches tmux, `s` opens a
  shell, `i` the IDE, `c` Chrome, `p` the PR, `P` creates or updates the PR,
  `u` updates the container from its base and `d` shows the diff, straight from
  the highlighted row without going through the action menu. A key only fires
  when that action is one the row's own menu would offer — a stopped container
  has no tmux, the IDE and Chrome follow the repo's `jetbrains`/`chrome` config,
  `P`/`u`/`d` need a running clone-mode container, and orphan rows
  stay view-only — and when it declines, the footer says why rather than going
  silent. `git pull` and `job log` are deliberately menu-only: the first writes
  to the host's own working tree, and the second's command varies with
  `--follow`. `h` (or `?`) opens a keybinding help overlay.
- **`jailbee --version`** alongside the existing `jailbee version` subcommand.
- **`host_ports` config for forwarding a host service into every container.**
  A `.jailbee/config.yaml` block like `host_ports: [{ name: adb, port: 5037 }]`
  attaches an Incus proxy device to every container of the repo, so e.g. a
  host adb server on `127.0.0.1:5037` is reachable inside the container
  without an `ADB_SERVER_SOCKET` override. Only the host-to-container
  direction is configurable here — a host-side listener is machine-wide, so
  declaring the reverse per repo would make the repo's containers fight over
  it; that direction is `jailbee port to-host`, run per container instead.
  Entries are attached at `jailbee new` and reconciled by `jailbee apply` —
  no image rebuild, no container restart. This supersedes the
  adb-over-a-bind-mounted-socket recipe in
  [`project-config.md`](docs/project-config.md#sharing-host-sockets) for the
  common case (a TCP adb server), which remains the way to reach a host adb
  server that only ever speaks over a unix socket — `host_ports` forwards
  TCP/UDP only.
- **`jailbee port` command group.** `jailbee port to-container PORT [NAME]`
  makes a host service reachable inside the container (the adb case);
  `jailbee port to-host PORT [NAME]` is the mirror, making a container
  service reachable on the host (`--host-port auto` picks a free host port
  and prints it). Both take the container-side port as the positional
  argument and `--host-port` for the host side — there is no `HOST:CONTAINER`
  syntax. `jailbee port ls [NAME]` lists every forward on a container (or
  every container of the repo), including one added directly with `incus`.
  `jailbee port rm HANDLE [NAME]` removes one by device name, config entry
  name, or container port. A forward bypasses the network ACL by
  construction, so it works the same in `strict` and `loose`, and shows up
  in its own section of `jailbee net status`.
- **`claude.pr_prompt` — a project's own PR standard.** `jailbee pr` generated
  its title and body from a prompt hardcoded in JailBee, so a repo with its own
  conventions had no way to reach the model. Set `claude.pr_prompt` in the
  repo's `.jailbee/config.yaml` (a YAML block scalar) and those instructions
  are embedded in JailBee's prompt as a delimited section that **outranks** the
  generic title/body guidance. It is placed before the JSON response contract,
  which it cannot override — so a project can dictate the shape of its
  descriptions without having to restate, and risk breaking, the format
  JailBee has to parse back.
- **`claude.ai_pr_model`** selects the model used for PR-text generation. An
  alias (`sonnet`, `opus`, `haiku`) or a full model ID; `null` inherits the
  container's own default.

### Changed

- **`--help` renders arguments in Typer's new style.** Typer 0.27 deliberately
  dropped ALL-CAPS metavars, so a usage line now reads
  `jailbee snapshot restore [OPTIONS] {name} {tag}` instead of
  `... [OPTIONS] NAME TAG` — braces for a required positional, brackets for an
  optional one — and the type column in the Arguments panel shows the Python
  type (`<str>`) rather than Click's `TEXT`. Only the help output changed; the
  arguments themselves, their order, and every command's behaviour are
  untouched. JailBee follows Typer's house style here rather than pinning 51
  explicit metavars against it.
- **A failed background job no longer locks you out of the container.**
  `jailbee shell`/`tmux`/`ide`/`chrome` used to refuse outright when the
  container's `jailbee new --background` job had ended in `failed` — the
  common case being an autostart step that errored — and demanded `--force`
  to get in. That inverted the point: the failed container is exactly what
  you asked to look at. The commands now report what failed, name
  `jailbee job clear`, and ask `Continue anyway? [Y/n]` (default yes) before
  attaching. Ctrl-C out of the wait gets a similar offer once the container
  exists, replacing the other half of what `--force` used to do — on stricter
  terms, since an interrupt is an explicit cancel: that one defaults to no,
  is asked even under `--force`, and is skipped without a TTY. `--force`
  survives as "don't ask", the same meaning it already has on
  `jailbee destroy`; a non-interactive stdin is treated the same way. Both
  dashboards pass it, since their JOB column already showed the failure.
  Attaching is still refused, without a prompt, when there is no container to
  attach to or a destroy is actively tearing it down. The autostart failure
  message drops its `--force` hint — it rendered for foreground failures too,
  where no background job exists and the flag never did anything.
- **`jailbee pr` now generates its description on Sonnet**, not on whatever
  model the container defaults to (typically Opus). Writing a PR description is
  a bounded job — read a diff, follow a template, emit JSON — and pinning it
  means the generation no longer competes for the same budget as the coding
  work that just happened in that container. Set `claude.ai_pr_model: null` to
  restore the previous inherit-the-default behaviour, or name any model you
  prefer. `haiku` works, but its smaller context window may not hold a large
  cumulative diff.
- **The AI PR prompt now looks at what the project already documents.** Its
  only nod to project context used to be a single line asking Claude to read
  "any obviously relevant spec, plan, or README file". It now names
  `.github/pull_request_template.md` (and `.github/PULL_REQUEST_TEMPLATE/`) as
  the required shape when the repo ships one, searches named locations for the
  spec or plan the branch implements — describing the change against that
  intent and stating what it deliberately leaves out — reads `CONTRIBUTING.md`
  / `CLAUDE.md` / `AGENTS.md` for PR-writing rules rather than only for branch
  naming, and looks up an issue referenced by the branch name or a commit
  message to add a `Closes #N` line.
- **A failed PR-text generation says why.** "Claude PR-text generation failed;
  using a placeholder" was printed whether `claude` was missing, the run timed
  out, or the configured model does not exist. The underlying reason is now
  reported alongside it.
- **The dashboard's action menu opens inline, under the table.** Pressing
  `Enter` used to hand the terminal to a separate prompt, which took the whole
  dashboard off screen — you picked an action for a container you could no
  longer see. The menu is now drawn below the container rows, which stay
  visible and keep refreshing behind it; `↑/↓` move the menu cursor, `Enter`
  runs the entry, `Esc`/`q` closes it. `Ctrl-C` still quits the dashboard
  outright, even with the menu open. The keybinding hint moved from the panel
  border into the panel itself, where it can wrap instead of being clipped.
- **The submodule conflict report is grouped by what you have to do about
  it.** Every unresolved submodule used to be listed the same way, so one that
  was skipped untouched — a dirty sub-repo needing a stash and a re-run — read
  exactly like one git had left mid-merge, needing `git add && git commit`.
  The block now separates `auto-merged`, `in merge state — resolve these`, and
  `skipped, not touched`, each with a count and a reason in plain terms.
  `jailbee git push --merge` prints the same block as `jailbee pull`; it used
  to format the same information its own way.

### Fixed

- **Incus 7.3 and newer are supported.** `incus profile assign` took its
  profiles as one comma-joined argument up to 7.2 and as separate arguments
  from 7.3 on; JailBee always sent the comma list, so on a 7.3+ client every
  multi-profile assignment — `jailbee new`, `jailbee apply`, network-mode
  switches — failed with `Profile not found`. The wrapper now probes the client
  version once per process (`incus --version`, bounded by a timeout, no daemon
  contact) and picks the matching syntax; a version it cannot read falls back
  to the comma-joined form, which is correct on the documented 6.0 LTS floor
  and everything up to 7.2. `jailbee doctor` reports the detected version.
- **The golden image no longer ships Ubuntu's automatic apt machinery.**
  `install.sh` masks `apt-daily{,-upgrade}.timer`, their services and
  `unattended-upgrades`. The timer fires within minutes of every boot — that
  is, right on top of the golden build's own apt run and of yours inside a
  branch container — and an upgrade still in flight at shutdown blocks
  systemd, the most likely explanation for a build container that would not
  stop. Masked rather than disabled, so reinstalling the packages cannot
  quietly bring it back. Takes effect on the next `jailbee base build`.
- **A container that will not shut down no longer costs ten silent minutes.**
  Every jailbee stop passed no `--timeout`, and incusd reads that as a
  600-second clean-shutdown budget: a container whose init hangs froze the
  command with no output and then failed with `Failed shutting down instance,
  status is "Running": context deadline exceeded`. In `jailbee base build`
  that discarded a complete, successful provisioning run at the very last
  step, and pointed at `incus info --show-log` for a container it deleted one
  line later. Stops now use a 120-second budget with the elapsed time on
  screen, and an expired budget first asks the still-running container what is
  holding it up — pending systemd jobs, processes in uninterruptible sleep,
  the tail of the console log where `A stop job is running for …` appears.
  Disposable containers (the golden-image build container, the registry
  mirror, anything `jailbee destroy` is about to delete anyway) are then
  force-stopped so the work completes; `jailbee stop` on a container holding
  your own work still reports rather than pulling the plug, and says how to
  inspect it and how to force it.
- **`jailbee exec` finds per-user tools again.** It ran the command under a
  non-login `bash -c`, and `incus exec` supplies only a bare default PATH, so
  anything installed per-user was invisible: `~/.local/bin` (added by
  `/etc/profile.d/local-bin.sh`) and `~/.npm-global/bin` (added by the nodejs
  install.d snippet) are both login-shell-only. Both examples the command
  documents — `jailbee exec smoke -- claude` and `jailbee exec smoke -- pnpm
  test` — therefore died with "command not found". It now uses `bash -lc`, the
  shell `jailbee shell` and the PR-text bridge already use; a non-interactive
  login shell adds nothing of its own to stdout, so piped output is unchanged.
- **`jailbee pr` no longer runs your test suite to write a PR description.** The
  prompt asked the body to say "how it was tested", and since the generation gets
  an unrestricted shell it answered that by running the project's tests. Measured
  in JailBee's own repo on a 21-file diff: 59 s of a 165 s run went to
  `uv run pytest`, against a hard-coded 180 s cap — so a repo whose suite is
  slower than JailBee's fully-mocked one could not finish at all, and the only
  symptom was `In-container Claude could not generate the PR text: ... timed out
  after 180s` followed by a placeholder description. The prompt now forbids
  running tests, builds, linters and installers, and asks it to describe testing
  from the commits and the CI config; the same run takes 109 s. A project that
  genuinely wants more can still ask for it in `claude.pr_prompt`, which outranks
  the guard.
- **A timed-out PR-text generation now says where to look.** Because
  `--output-format json` emits nothing until the run finishes, an expiry reached
  the user as a bare "timed out" with no output on either stream — while Claude's
  own transcript of the attempt sat in the container the whole time, unmentioned
  and hard to find (`claude --resume` lists only the sessions of the directory it
  is run from). `jailbee pr` now pins the session id up front and names it, the
  container and the effective budget on expiry, so `jailbee shell <name>` +
  `claude --resume <id>` shows how far the run actually got. Failures that leave
  nothing to resume — a missing `claude`, a rejected `claude.ai_pr_model` — say
  nothing about a transcript, which is why `incus.py` now raises an
  `IncusTimeoutError` subclass rather than making callers pattern-match the message.
- **The PR-text timeout is configurable** as `claude.ai_pr_timeout`, default
  600 s (was hard-coded at 180 s, with neither `jailbee pr` call site able to
  override it). Generation is an agentic run of a dozen-plus turns over the log,
  the diff, the PR template, the branch's spec and the CI config, so its cost
  scales with the repository rather than with the diff alone. Raise it for a
  large tree; `ai_pr_description: false` is still how you switch generation off.
- **The dashboards notice repos registered while they are open.** Both
  `jailbee dashboard` and `jailbee gui` resolved the list of registered repos
  once at launch and reused it for the whole session. A repo that registered
  later — the first `jailbee new` in it, or a re-registration after the pool
  timer dropped a repo whose config file briefly disappeared — was not merely
  missing: its containers still showed up, but under a view-only `(orphan)`
  group, where right-clicking them opened no action menu at all until the
  window was restarted. The repo list is now re-resolved on every refresh.
- **A view-only container says why it has no actions.** Right-clicking a
  container in an `(orphan)` group used to do nothing whatsoever in the Qt
  dashboard, which is indistinguishable from a broken menu. It now opens with
  a disabled entry naming the repo whose config could not be loaded — the same
  sentence the TUI dashboard prints.
- **Conflicting gitlinks in nested submodules are resolved too.** `git merge`
  exits non-zero when its only conflict is a submodule pointer, so a submodule
  whose *own* gitlink conflicted was classified as a content conflict and left
  to the user — the recursion meant to handle it could never run. JailBee now
  classifies by what the submodule's index actually contains, so a chain of
  conflicting gitlinks is merged all the way down in a single `jailbee pull`
  or `jailbee git push --merge`.
- **A missing `incus` binary is now reported, not a traceback.** On a host
  where Incus was not installed (or not on `PATH`), every command that talks
  to it ended in a raw `FileNotFoundError` traceback — including `jailbee
  doctor`, which detected the missing binary, recorded the failure, and then
  crashed before printing it. The wrapper now raises `IncusError` like it
  does for timeouts, the CLI prints it as a one-line message and exits 1, and
  `doctor` skips the checks that need the binary rather than repeating one
  root cause a dozen times.
- **The upstream remote no longer has to be called `origin`.** Every host-side
  git operation assumed that name, so a repo whose upstream had been renamed
  (`git remote rename` is ordinary) saw `jailbee new --pr` and branch
  publishing fail outright, while `jailbee git push` silently pushed the local
  ref instead of the fetched upstream one, `jailbee git checkout` created host
  branches with no upstream, and default-branch detection fell back to the
  literal `main`. jailbee now resolves the name — see [Which remote is the
  upstream?](docs/config.md#which-remote-is-the-upstream). Repos that do have
  an `origin` are unaffected; `jailbee doctor` reports which remote was
  resolved.
- **The autostart privilege gate no longer degrades silently.** Its baseline
  is the reviewed config on the upstream's default branch, and a remote under
  another name made that ref unresolvable — so the baseline became the
  caller's own checkout permanently, with nothing printed. The ref now follows
  the resolved remote, and a baseline that cannot be read at all is warned
  about instead of only noted.
- **Container branch tracking is no longer copied verbatim from the host.**
  The in-container clone's only remote is `origin`, but `branch.<b>.remote`
  was taken from the host, so a host using another name left the container
  tracking a remote that does not exist there and `git push` inside it failed.

### Removed

**The `gie`-era compatibility surface is gone**, on the schedule 1.0.0
announced. Five of the six pieces go in this release; the sixth is kept and
described under Deprecated below. The migrator only ever shipped in 1.0.x, so
a still-unmigrated install has to be walked forward on a 1.0.x version before
upgrading past it — this release cannot do it. See
[`docs/migrating-from-gie.md` as of 1.0.0](https://github.com/VRTFinland/jailbee/blob/v1.0.0/docs/migrating-from-gie.md).

- **The `gie` console script.** `pip`/`uv` installed `jailbee`, `jb` and `gie`
  as three names for the same CLI. The third is no longer declared, so an
  upgrade leaves `gie` behind as a command not found. Anything scripted
  against it — aliases, cron entries, editor run configs — needs the name
  changed to `jailbee` or `jb`. One leftover to clean up by hand if you ever
  ran `make install`: `~/.local/share/bash-completion/completions/gie` stays
  on disk and now completes a command that does not exist. It is inert, and
  `rm` clears it.
- **`claude.install_gie_skills` as a config alias.** The key is
  `claude.install_jailbee_skills`. The old name is now a retired key, so a
  config still using it fails to load with an error naming the replacement
  rather than being silently ignored — check `~/.config/jailbee/global.yaml`
  if `jailbee` suddenly refuses to start.
- **`jailbee migrate`.** The whole command and its module. `jailbee doctor`'s
  "pre-1.0 gie state" check goes with it, replaced by a narrower "legacy repo
  config" check for the one thing still worth reporting (below). That check no
  longer needs the `incus` binary, so it now also runs on a host without Incus.
- **The legacy `/etc/hosts` sentinel.** `jailbee net refresh` recognised the
  pre-rename `# BEGIN gie-managed allowlist` markers so it would replace such
  a block instead of appending a second one beside it. A container old enough
  to still carry those markers must be recreated.
- **The `<data>/gie` compatibility symlink.** `jailbee migrate` used to leave
  `~/.local/share/gie` pointing at `~/.local/share/jailbee` so that
  absolute disk-device sources baked into pre-rename containers kept
  resolving. Nothing creates it any more; an existing one is inert and can be
  deleted once no container depends on it.

Two pre-1.0 cleanups that ran on every `apply` go too, having nothing left to
clean: the container-side removal of the `gie-registry-mirror` CA certificate
and keytool alias, and `make install-skill`'s removal of the old
`gie-repo-setup`/`gie-usage` Claude skills.

### Deprecated

- **`.gie/config.yaml` is the one piece of pre-1.0 compatibility kept.** A
  repo whose config still lives in `.gie/` is read, with a warning naming the
  `git mv` that fixes it, because that file is committed to shared
  application repos and every branch has to be renamed before the fallback
  can go. It is removed in **2.0.0**. `jailbee doctor` reports whether the
  repo you are in still relies on it.

## 1.0.0 - 2026-08-13

### Added: first public release

**JailBee** runs isolated, per-branch development environments in Incus system
containers. Each branch gets a full system container — its own services,
Docker daemon, IDE and browser — cloned copy-on-write from one golden image,
so several stacks run in parallel on a single host without port, Docker-name
or database collisions. Every repo configures itself through
`.jailbee/config.yaml`; the golden image ships stack-neutral, with language
toolchains available as opt-in stacks. The CLI is `jailbee`, or `jb` for short.

The release covers:

- **Container lifecycle** — `jailbee new/shell/tmux/exec/start/stop/restart/destroy`,
  snapshots, optional mounts, background create/destroy with `jailbee job`
  inspection, and interactive pruning of stale containers. `jailbee new --tmux`
  (or `--shell`) lands straight in the new container once it is ready.
- **Host↔container git bridge** — the container is a git remote:
  `jailbee git push/pull/fetch/checkout/diff/retarget`, base-branch-aware
  merges, stacked-PR maintenance, submodule placement.
- **GitHub integration** — `jailbee pr` creates and updates PRs (AI-generated
  head name and description when Claude is enabled), `jailbee new --pr` builds a
  review container from a PR, and `gh` works inside containers via scoped PATs.
- **Networking** — per-container egress allowlist with `strict` and `loose`
  (auto-reverting) modes, a shared Docker registry mirror, and `/etc/hosts`
  pinning.
- **Desktop integration** — JetBrains IDE (`jailbee ide`) and Chrome
  (`jailbee chrome`) passthrough to the host Wayland session, plus a live TUI
  dashboard (`jailbee dashboard`) and an optional Qt dashboard (`jailbee gui`) that
  span every repo on the host.
- **Host tooling** — `jailbee init`/`apply` for profiles, ACLs and shared state,
  `jailbee base build/prune/usage` for the golden image, `jailbee doctor`,
  `jailbee disk-usage`, and shell completion for containers, branches and tags.
- **Experimental macOS support** — drive a Linux VM (Colima/Lima) from an
  Apple Silicon Mac with the repo shared from macOS.

### Fixed: a submodule created in the container kept a container-bound `origin` on the host

Pulling a submodule that was added *inside* a container already worked —
`transport_submodules_to_host` clones a sub-repo the host is missing — but the
clone came over `ext::incus exec … git upload-pack …`, and git recorded that as
its `origin`. `git submodule update --init` does not repair it (only
`git submodule sync` would), so the host was left with a submodule whose remote
pushed into a container and broke as soon as that container was destroyed.

The clone's origin is now set to the URL the container's `.gitmodules` records
for that path — the same upstream any other clone of the superproject gets, and
the mirror of what the host → container direction does. Nested submodules read
their own level's `.gitmodules`. An existing host sub-repo is untouched: its
remotes are the user's. A failure to rewrite the remote warns instead of
failing the pull, since the objects are already across by then.

### Fixed: `jailbee git push` with a submodule the container doesn't have yet

Adding a submodule on the host and pushing broke the transport: the container
has no repo at that path, so `git receive-pack <repo_dir>/<path>` failed with
"does not appear to be a git repository" and the push died on an unhandled
`GitError` traceback — after some submodules had already been transported.

`transport_submodules_to_container` now creates the missing sub-repo first
(`git init`, `origin` seeded from the host sub-repo's upstream) and leaves it
on the pushed tip, so the container-side `submodule update --init` finds a
current revision and needs no network. This mirrors the container → host
direction, which already cloned sub-repos the host was missing. An existing
container sub-repo is only pushed into — its HEAD and working tree, which may
carry in-container work, are never touched. `jailbee git push` also exits 1 with
the message on any other git failure instead of printing a traceback.

### Added: `jailbee git checkout --as`, and a real error for a branch the container lacks

`jailbee git checkout` can now land the container's work on a differently named
host branch: `jailbee git checkout compose-4 --as compose-4-1`. The host name was
previously not choosable at all — it was the container's branch name, or its
`user.jailbee.pr_branch` label when set (`--as` outranks that label). `-b/--branch`
keeps its meaning on every bridge command: it selects the branch read *inside
the container*, never the host-side name.

Passing `-b` for a branch the container doesn't have used to reach `git fetch`
and surface as an unhandled `GitError` traceback ("couldn't find remote ref").
It is now caught before the fetch, with the container's actual branch names
listed, and `jailbee git fetch`/`checkout` exit 1 on any other git failure instead
of printing a traceback (`jailbee git pull` already did).

### Changed: dropped the `offline` network mode; `jailbee net loose` gains a TTL override

The third network mode, `offline` (no network device attached), is gone.
`strict` (default-deny egress allowlist) already covers "no unexpected
egress" without a second, harder deny-all mode alongside it. `jailbee net
offline` no longer exists, and `defaults.network` /
`autostart.steps[].network` accept only `strict | loose` (the step field
stays nullable); loading a config that still says `offline` fails with
`network mode 'offline' was removed — use 'strict' (default-deny egress
allowlist)`.

Containers created by an older `jailbee` and still carrying the stale
`<prefix>-net-offline` profile are migrated automatically: `jailbee apply`
moves them onto `<prefix>-net-strict` and deletes the now-unused profile.

**Upgrade note:** that migration only touches container profiles, not
config files. If `.jailbee/config.yaml` or `~/.config/jailbee/global.yaml` still
has `defaults.network: offline` (or an autostart step with `network:
offline`), `jailbee` refuses to load it at all — `jailbee apply` never gets a
chance to run and migrate anything. Edit that line to `strict` by hand
*before* upgrading.

Separately, `jailbee net loose <name>` now takes `--for <duration>` (e.g.
`30s`, `45m`, `4h`; capped at 24h; `never` disables the auto-revert for
this switch, same as `--no-revert`). Omit both `--for` and `--no-revert`
on a TTY and jailbee prompts for how long to stay loose, defaulting to the
configured `loose_auto_revert.after`; the Qt dashboard asks via its own
dialog since its detached actions have no stdin to prompt on. With
`loose_auto_revert.enabled: false`, jailbee schedules no TTL of its own and
asks nothing — but an explicit `--for` is still honoured and still
auto-reverts.

### Added: `LOCAL ±`/`L↑` columns, remembered column preferences, and a destroy guard

`jailbee ls` and both dashboards can now show **LOCAL ±** (`local_diff`) and
**L↑** (`local_count`) — the diff/commit-count between a container's HEAD
and the host's *currently checked-out* branch, as opposed to `AHEAD ±`/`↑`,
which is measured against the container's pinned base branch. Both are off
by default (opt in with `--fields` or the new `ls:`/`dashboard:` config
block). The underlying probe is opportunistic and read-only: it never
fetches or writes a ref, so a `?` in either column just means neither side
happened to already hold the other's tip as a commit object — a `jailbee git
pull` resolves it by putting the container's tip on the host.

New `ls:`/`dashboard:` config blocks (in `~/.config/jailbee/global.yaml` — the
normal home, since column choice is personal — and per-repo
`.jailbee/config.yaml`, merged field-by-field: a repo block that sets only
`hide` still inherits the global `fields`, and vice versa) let a column set
be remembered: `fields` picks an explicit ordered list (naming a column
always shows it, even one that's off by default or would otherwise be
hidden), `hide` subtracts from the built-in default set. `hide` *replaces*
the list it is set in rather than extending it, so `dashboard: {hide: [ip]}`
brings REPO / FULL NAME / GIT STATUS / CREATED / TTL back into the table —
copy the documented default list and append if you meant "one more". Both
apply to table output only — `jailbee ls --format json` keeps its built-in field
set regardless, so a personal preference can't silently narrow a script's
expected shape — and an explicit `--fields` flag beats both in every format.
The dashboards resolve `dashboard:` against the repo you launched from,
falling back to the global file, since they render one shared table across
every repo; the Qt dashboard's Compact card style renders a hardcoded field
selection and ignores `fields`. An unknown column name, `fields: []`, or a
name repeated in `fields` is never fatal at load time, in either file: a
column choice is a personal display preference, and a typo in it must not
break an unrelated command. Both `global.yaml` and a repo's
`.jailbee/config.yaml` recover from it the same way (the bad name dropped, or
`fields` reset to the built-in default set) and print a warning naming the
file it came from; `jailbee config validate` is where all three are still
reported as errors, for both files, with the allowed names listed for an
unknown one.

`jailbee destroy` (and, now, `jailbee git pull`'s post-merge cleanup destroy) warns
before discarding anything a fresh probe shows is at risk — a dirty working
tree, a changed submodule (named as `(added)`, `(committed +n -m)` and/or
`(uncommitted +n -m)`, never as a bare `+0 -0`), or commits held on neither
the host nor a remote — with a summary and a second confirmation defaulting
to No. Unknown never reads as safety: an unmeasurable commit count still
warns ("commits not on the host (count unknown)") when the container's HEAD
is on neither the host nor a remote-tracking ref, and a container whose git
status could not be read at all gets a "could not inspect the container"
reason. A container that was never probed (the normal case for a stopped
one) gets a note instead of silence, with no extra prompt — except in mount
mode, where the working tree *is* the host's directory and survives the
destroy, so there is nothing to warn about. `--force` skips the guard
entirely on every path, matching the existing confirmation skip. The Qt
dashboard (`jailbee gui`) runs the identical assessment, with the identical
wording, in its own dialog, since its destroy launches as a detached,
already-`--force`d background process that has no terminal to prompt on.

### Fixed: `jailbee registry up` repairs a half-provisioned mirror

`jailbee registry up` provisioned the `jailbee-registry-mirror` container exactly
once, on the run that created it. If that run died partway — a network drop
during `apt-get install podman` is enough — the container still existed and
still booted, so every later `jailbee registry up` merely started it, waited 60
seconds for a proxy service that had never been installed, and failed.
Recovery meant reaching past `jailbee` to `incus delete jailbee-registry-mirror`.

`up` now reinstalls the proxy when the container is missing its Quadlet unit
file (the signature of an interrupted install), and once more if the service
still doesn't come up. Reinstalling no longer truncates
`/etc/jailbee-registry-proxy.env`, so per-repo upstreams survive the repair. For
damage a reinstall can't fix, `jailbee registry up --recreate` deletes the
container and rebuilds it from the image; the host-side cache and CA
directories are preserved, so no user container loses its trust in the
mirror's CA.

### Added: `jailbee new` provisions with the target branch's own autostart config

In clone mode, `jailbee new <branch>` now reads the `autostart` block from the
target branch's committed `.jailbee/config.yaml`, at the exact commit it clones —
so a container runs the startup steps its branch actually ships, instead of
whatever the operator's checkout happened to have. Every other config key
(mounts, network defaults, resource limits, `container_prefix`, host-level
keys) still comes from the operator's checkout; a branch cannot change how
containers are run.

A deviation from the checkout prints a compact diff naming the ref or commit it
read (added/removed/changed steps, `step_timeout`/`env` changes).

Whether the branch *gains* anything is a separate comparison, made against the
repo's reviewed baseline — `refs/remotes/origin/<default_branch>` — rather than
the checkout, which is only ever one snapshot of one branch and may lag origin,
run ahead of it, or carry local edits. It prints its own `branch autostart
widens privileges beyond …` block, and falls back to comparing against the
checkout when that ref has no usable config.

Two kinds of widening are reported, weighed differently. A step attaching an
`optional_mounts` entry the baseline's same-named step does not **always** asks
for confirmation before anything is created, defaulting to no: those are
typically personal credential directories (`~/.aws`, `~/.m2`), the step's
command line comes from the same branch, and attaching the mount is what
creates the asset. A step widening network access from `strict` to `loose` asks
only for an untrusted head — `jailbee new --pr N` where the PR's head lives in a
**fork**, i.e. code nobody with push access to the repo has vouched for.
Everything else warns and proceeds, since once the container runs the branch's
code `strict` is an egress allowlist of registries and forges that all accept
uploads — no boundary against that code — while `loose` is the ordinary way a
step installs dependencies. A PR number is not the signal: an internal PR's head
is a branch in the operator's own origin, byte-identical to what
`jailbee new <branch>` clones, and gating one spelling and not the other would only
teach the operator to click through the mount prompt. A new step the baseline
has no counterpart for counts as widening in both cases.

`--yes`/`-y` now covers this prompt too, on top of its existing job of skipping
the "branch already exists" confirmation, and `--no-autostart` skips the branch
config entirely — none of its steps run, so there is nothing to diff or confirm.

With `jailbee new --background`, the ref resolution (including autofetch) and the
whole branch-config check run in the foreground *before* the run detaches, so
the question is asked in the terminal the operator is still at — a detached
worker has no stdin and could only ever answer "no". Declining creates no
container and records no job. The answer is pinned to the commit it was given
for: if the branch moves between confirmation and provisioning, the worker
aborts naming the move instead of provisioning a config nobody saw. With no
terminal at all, `jailbee new` says so and points at `--yes`.

A branch with no committed `.jailbee/config.yaml` falls back silently to the
checkout's autostart; one that fails to validate, or references an
`optional_mounts` key the checkout doesn't define, warns and falls back the
same way. `--mount` and `--no-clone` are unaffected — they share the host
working tree, so there is no distinct target branch. `jailbee start`, `jailbee
restart`, and `jailbee apply` are unaffected too: only container creation reads
the branch.

### Deprecated

JailBee was called `gie` (`gisgro-incus-env`) before this release. Six
pieces of pre-1.0 compatibility exist so that an install from before the
rename keeps working while it migrates, and all six are removed in
**1.1.0**. See [`docs/migrating-from-gie.md` as of 1.0.0](https://github.com/VRTFinland/jailbee/blob/v1.0.0/docs/migrating-from-gie.md)
for the full migration guide (what `jailbee migrate` does, what it refuses
to do, and how to upgrade).

- The **`gie` console script** — an alias for the same `jailbee` entry
  point, installed alongside `jailbee` and `jb`.
- The **`.gie/config.yaml` fallback** — `jailbee` still reads a repo's
  config from `.gie/` if `.jailbee/` doesn't exist, with a one-time
  deprecation warning naming the `git mv` to run.
- **`claude.install_gie_skills` as a config alias** for
  `claude.install_jailbee_skills`.
- The **legacy `/etc/hosts` sentinel** — `jailbee net refresh` still
  recognizes the pre-1.0 `# BEGIN/END gie-managed allowlist` markers left
  by containers it hasn't migrated yet, so it replaces the old block
  instead of leaving it behind.
- The **`<data>/gie` compatibility symlink** — `jailbee migrate` leaves
  `~/.local/share/gie` pointing at `~/.local/share/jailbee` after moving
  it, because Incus disk devices store absolute source paths. `jailbee
  apply` rewrites the profile-level ones; per-container devices are
  attached once at creation and never refreshed, so a container created
  before the rename relies on the symlink for as long as it lives.
- **`jailbee migrate` itself** — the one-shot command that moves a pre-1.0
  install's host directories, container labels, git refs, systemd units,
  shared bridge, registry mirror, and bundled skills into the `jailbee`
  namespace. It repoints each repo's `<prefix>-net-loose` profile at
  `jailbee-loose` and deletes `gie-loose` (renaming is impossible while a
  profile references it), and refuses — naming both paths — rather than
  skipping a directory move whose target already exists.
