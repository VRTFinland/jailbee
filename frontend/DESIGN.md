# Web dashboard design guide

For agents and contributors building or changing a screen of the browser app.
The decisions behind it are in [ADR 0007](../docs/adr/0007-web-dashboard-design-system.md):
Material 3 with tonal surfaces (menu surfaces and desktop drawers use level-2 shadow elevation), a theme choice (JailBee is the only palette), Reka UI as a
headless behaviour library only inside the primitives, Inter and Material
Symbols bundled. The `/ui` gallery (logged in, linked from no menu) shows every
token and primitive under each theme and display profile. It is the visual
reference.

The rules in short:

- Build screens from the primitives below. A view never imports `reka-ui`.
- Style with `--md-*` tokens only. Stylelint rejects raw colours, sizes,
  radii, z-indexes, spacing, shadows and durations outside `tokens.css`.
- On a primitive's root, a view may set layout only (margin, grid placement,
  flex), never appearance (colour, border, opacity, type weight). Add a primitive
  prop and a gallery sample instead; never override primitive internals.
- A theme or profile difference is a token, or a rule scoped without `:root`.
- Mockups in design sessions use the real token names and the real
  primitives' class names, so the look reaches the implementer.

## Which primitive for which job

All live in `src/components/ui/`.

| Job | Primitive | Notes |
|---|---|---|
| A container list value | `ListCell` | Renders a named dashboard column from its server-formatted text and optional card data; unknown columns retain their text. Resource and context cells use `displayMode` (`number`, `bar` or default `both`) and a shared load track (amber ok, orange warn, red crit, solid ink in e-ink; context fills use the context readings under `ContextMeter`). Without a usable track, the number or unknown marker stays visible. State is icon-only; busy labels name a `Spinner`. Conflict text names the icon-only link. Diff additions use positive ink (green); deletions and conflicts use negative ink (red). Context shows the server's text, which ends in the reading's word; bar mode keeps that word beside the bar. Without a known window it is a compact token count. Signs, values and icons carry meaning without colour. The List cells gallery covers the variants. |
| A contextual tooltip | `Tooltip` | Teleported tooltip anchored to a trigger or captured pointer x, flipped and clamped within the viewport with its theme and profile, also when its content grows. The caller owns hover, focus, touch and Escape interaction and wires `aria-describedby`. |
| A compact busy indicator | `BusyPill` | Displays an action in progress with its label (`compact`: the words alone, ellipsized, whose owner explains them in full), using the same small monospace typography as adjacent card session pills. |
| A collapsible tool summary | `Disclosure` | `label`, optional `detail` summary, `error`, `v-model:open`; bundled chevron, monospace summary and tonal surface. Labels share body typography with or without a summary. The optional `body` slot joins an expanded body to the header with square inner corners and a hairline; transcript tools and thinking opt in, while other disclosures retain their existing appearance. Container views use a collapsed Details summary (exceptions first, then uptime and tokens) and a separate Children disclosure, initially open when populated. |
| A pasted transcript image | `TranscriptImage` | Lazy authenticated fetch, bounded thumbnail with a minimum touch target, and a scrollable original-pixel image in a `Dialog` preserving reader scroll when no `href` is provided. With a trusted `href`, the thumbnail is an anchor that emits `open` for the caller to handle ordinary activation; modified clicks retain native navigation. The Images gallery group shows both variants in every theme and profile; images are not recoloured or animated for e-ink. |
| A transcript entry | `TranscriptEntry` | `kind` user/assistant/thinking/orphan/queued and `meta`; user prompts use primary-container, meta uses a quiet hairline. Queued human prompts carry a small "queued" label, reduced emphasis and a dashed border (full-contrast dashed outline in e-ink). Sanitised Markdown remains document content in its slot, not primitive internals. Selected question options own inline-code contrast, including linked paths: inherited text with an on-colour tint, or a thin outline in e-ink. Answer chips show only letters, not option HTML. The containing view owns outer entry spacing. |
| A context compaction boundary | `CompactionDivider` | Full-width quiet hairlines around "Context compacted", optional `trigger`, `preTokens` and `postTokens`. Known counts use compact token figures; unknown counts are omitted, never zero-filled. The Reader gallery shows automatic and manual boundaries. |
| A pasted block in a prompt | `PastedText` | `html` (server-rendered, wrapper already removed), `v-model:open`. A small "Pasted text" label precedes the verbatim text. The first three lines have a faded edge and a counted "Show N more lines" control below; expanded text ends with "Show less". Short pastes have no control. The server sends the full escaped text, never Markdown; the primitive renders it as inert `pre-wrap` text. Never shows the `<pasted_content>` or bracketed-paste tag; answer-shaped pastes render as `AnswerCard` instead. The Reader gallery shows short, collapsed and expanded pastes. |
| A list metric's history | `MetricPopover` | A standalone CPU or memory figure opens its `ResourceSparkline` on delayed hover, keyboard focus or touch long-press; Escape or blur dismisses it. The popover is teleported to `body` and clamped to the viewport. A card's figure is a `CardTarget` instead and shows the same `resourceSeries`. |
| A sent answer set | `AnswerCard` | Parsed server-owned answers as inert question/value rows with optional source and note; unanswered rows say `(no answer)`. A leading answer block stays a card when followed by free Markdown, rendered separately; no pasted-content chrome. The Reader gallery shows this state. |
| The host's memory, swap, load and disk | `HostBar` | `host` from the shared dashboard view, shown in every view's header (the always-visible `TitleBar` row beneath the breadcrumbs). While there is no host data there is no row: `html[data-no-host]` collapses `--host-row-height` and so `--title-bar-height`. Segments the server classified `ok`/`warn`/`crit` with the terminal dashboard's thresholds (never classified in the browser), each with a label, the full figure and a short percentage. Each segment is its own 12px chip (`--md-surface-container-highest`, `--host-chip-*` tokens) with the kind's icon pinned at its left edge and the figure centred in monospace at one weight for every level; a segment with a `fraction` draws a full-height translucent fill that long in the level's load role (`--host-fill-*-mix`). Load has no fill and a narrower chip. E-ink draws white chips outlined in black, a solid black fill, with the figure and icon inverted at its edge, and underlines a `crit` figure (as the mockup: `ok` and `warn` share one look there, the share told by the fill length). The row is one tab stop; arrow keys, Home and End move between segments. Load and memory open ranked popovers on click, tap, Enter or Space, with up to five running containers ranked by CPU or memory; unknown readings are omitted. Rows open the container. Hover or focus shows only a text tooltip. A second activation, outside press, Escape or focus leaving closes the popover; pointer departure does not. Swap, pool and root open chart-only history popovers on activation; pool history is specific to the displayed pool. The popover follows its metric and stays within the row's width. Under 600 px only the short form shows. The Host bar gallery group shows it with and without swap. |
| A conversation's context usage and prompt cache | `ContextBar` | Session-owned nullable `context`, optional `cache`/`cacheAge` and `agentState`/`agentAge`. A host-row-height bar on the top edge of the session's bottom panel (the `AgentComposer` `strip` slot). The activity LED, bold used/window with the reading's word, cooling/cold cache minutes, weekly quota, five-hour quota when tighter or ≥70%, and runner sit over the same fill. Every figure shares the load-track treatment, including negative rendering in e-ink and system colours in forced colours. The context figure exposes the LED state and age by focus or tap, even before usage is known. Error uses a square instead of a dot; only working pulses and never in e-ink or reduced motion. Hover, focus or tap the figure for the percentage, reason and cache state. It shows with the composer expanded or collapsed (collapsed it overlays the bottom edge as its own thin panel) and in subagent views, which have no composer. Not in the title bar. Fills use the context readings (see `ContextMeter`); e-ink uses black. An unknown window keeps the size (`320k / ?`) and the word, which then carries the colour, without a fill. The strip always reserves space, including before model/context data arrives: an empty muted track and a dash stand for unknown usage, never 0 %. The runner stays at the same x-position when the fill arrives; its profile remains hidden on narrow screens. When measured content no longer fits, the model text hides but its quota target remains, and phone cache age shortens. The runner is a dotted-underlined button: hover, keyboard focus or touch tap shows runner details. With `changeModel` it stays available at narrow widths and exposes `aria-haspopup="dialog"`; activation closes strip overlays and emits `changeModel` with its trigger for focus restoration. Without `changeModel`, activation only inspects the runner. `modelLabelKind` identifies the last transcript model or last dashboard-confirmed model; neither establishes the current selection. Quota and activity never open the picker. The quota figures show account quota immediately, with `Spinner` while its cancellable on-demand refresh runs. Escape, outside press, blur, navigation and unmount dismiss/cancel it; the tooltip is hoverable and carries its nearest theme/profile through a portal, clamped to the viewport under root zoom. Its hit area extends upward and left to the minimum target without moving the label or covering composer controls. The tooltip can receive focus to scroll overflow; Escape returns focus to the quota figures. The containing reader lists all visible accounts, with the verified live session's account first and highlighted when it has a current window. Missing, ambiguous or stale session evidence and missing or expired windows leave session quota unknown; neither the model nor the container's default runner selects an account. A successful refresh drops readings that no longer match the current login. When subagents run, a static tertiary ring matching the LED shape surrounds it; its tooltip and accessible name include the running count, and only the core pulses. When identified activity exists, the LED opens an upward `Menu` anchored to its visible indicator, including with a collapsed composer. Running rows show a type icon, description and locally ticking duration; **Completed (N)** folds finished work. Fine-pointer activity rows use 32px minimum height as a list-density exception, while other pointers keep the ordinary menu row target. Subagents link to their transcripts. Shell rows reveal their matching tool call without changing reader preferences or expand inline with the command, status, duration and known exit code when unavailable. A static dashed ring in `--md-on-surface-variant` appears outside the subagent ring while background commands, monitors or foreground commands run, including the `shell` state without parsed rows. The accessible name counts subagents and shells separately. E-ink draws the dashed ring in `--md-indicator-surface`, forced colours in `CanvasText`, and it never moves. The Container details gallery shows every level, unknown usage and the subagent and shell variants. |
| Sent transcript attachments | `TranscriptAttachments` | Renders trailing upload lines in user-message HTML as linked chips only when the original `text` supplies matching upload paths. Links open the shared file drawer on ordinary activation and preserve native navigation for modified clicks. Without a trusted path, filenames stay inert. Other text and code stay literal. The Reader gallery shows both states. |
| A command with a text label | `Button` | `variant`: `primary` (one per screen), `tonal`, `text`, `danger`. Optional leading `icon`. `type="submit"` inside a form. `split="start"` and `split="end"` join two independently focusable segments, as in the Outbox Publish control. |
| Send or retry a message or answer set | `SendControl` | `label`, optional `error`, `description`, `busy`, `disabled` `iconOnly` and `armed`; emits `click` for ordinary activation. Owns the stable-size error-container state, corner badge and described tooltip on hover or focus. `busy` replaces the glyph with `Spinner`; callers name the sending or transcript-confirmation phase in `label` and `description`, without visible status text. A touch tap in the error state opens a dialog with the message, Retry and Close and never resends by itself; a mouse or keyboard activation retries. The error appears only here, never under the message field. A disabled error control instead exposes the reason on hover, wrapper focus or a touch tap, with no Retry; Escape, blur or an outside tap closes it. Its glyph keeps the error foreground instead of disabled fading (black with a dashed outline in e-ink). Callers clear delivery errors on edit or delivery. Availability reasons remain until available, with a one-second visual grace for checks and no field error. The answer panel's last-step send uses it `iconOnly`, as does the composer; the composer's Copy is an `IconButton` labelled "Copy message". The armed icon-only state changes shape, tone and glyph. Send controls gallery shows ready, armed, busy, failed and unavailable states. |
| A menu trigger that carries notification state | `MenuButton` | `IconButton` (default icon `menu`) with an optional `severity` dot (`info`: `--md-indicator-info`, `attention`: primary, `failed`: error) and a `running` ring. Both are decorative: put the state in `label`. The ring spins only where motion is allowed; reduced motion and the e-ink profile draw it static and dashed, and e-ink draws the dot black. The container filter reuses it (icon `filter`, `attention` dot while a filter is active). The Notification trigger gallery group shows every state. |
| Account quota | `QuotaRow` | Accounts-view account, agent and group, five-hour and weekly usage with reset tooltips and observation age; missing or expired windows remain unknown. Optional `action` emits `click`. The Quota gallery shows known, unknown and high usage. |
| Compact quota block | `CompactQuotaList` | Aligns its `rows` on one shared grid and shows account labels for agents with multiple logins. Optional `action` retains full row targets and emits `click`. Quick settings places it last. The Compact quota gallery covers both windows, weekly-only, high, missing and expired readings. |
| Compact account quota row | `CompactQuota` | Shows the agent, an account label only if that agent has multiple rows (ellipsis, full identifier in a native tooltip), and full-width 5h and 7d meters with overlaid percentages. A window shows High from 90%; its own fill follows the load levels. Missing and expired windows remain unknown. Context-selected accounts come first with a highlighted row. Never invent model-specific windows. High usage has a visible word as well as a status colour; forced colours preserve the meter. Optional `action` emits `click`; the compact quota rows use 4px vertical padding and a 32px minimum height. Quick settings places it last; Accounts retains `QuotaRow`. The Compact quota gallery covers both windows, weekly-only, high, missing and expired readings. |
| Loading placeholders | `Skeleton` | Decorative row or text placeholder. Use a named status around the set; reduced motion and e-ink disable animation, with dashed outlines in e-ink. The Skeleton gallery group shows both variants. |
| Work in progress, icon-sized | `Spinner` | A small ring whose primary arc turns; static and dashed under reduced motion and e-ink. Decorative unless `label` names it (`role="img"`); `inheritColor` uses a containing control's foreground so it stays visible on inverted button surfaces. Used by the quick menu's running notification rows; shown in the Notification trigger gallery group. |
| State that is no longer current | `StaleNotice` | `reason` is `Dashboard.staleReason`: **Disconnected**, or **Not up to date** with the cause, and always that the last known values are shown and changes are disabled. Never colour alone: an icon, words and a dashed border. Not placed by views: see Last known state. The Last known state gallery shows both. |
| Transient action feedback | `Toast` | Running, done, failed, waiting, agent message (`kind="message"`, question tone and campaign icon) and informational (`kind="info"`, dismiss only, no nonexistent Open action) states; optional `detail` preserves a notification's wording and `notification` selects Open instead of an action question's Answer. Attention notifications share the action stack (at most three), once per id, and with `expire` close after `duration` milliseconds (default 10 s, `Infinity` until dismissed; the caller passes the Toast duration setting through `toastDurationMs`, the primitive reads no settings), pausing while hovered or focused and resuming with remaining time; background commands can show Running and transition in place, with a fresh result timeout. The quick menu open at its notifications and the already visible target suppress redundant result attention. Open or Answer and dismiss controls preserve access to the underlying notification. E-ink uses distinct borders without motion or shadow. The Toasts gallery shows notification feedback too. |
| A notification's event time | `NotificationTime` | `at` is a notice's `created_at` or an action's server-owned timestamp (start while running, finish when terminal). Relative text through one day, or under seven days with `relativeDays`; a local date when older, exact local time in the hover tooltip. Missing/invalid times are omitted, never invented. `now` pins gallery samples; live rows use the same second tick as quota ages. Used in notification lists, never toasts; the Notification rows gallery shows it. |
| A notification row's leading mark | `NotificationMark` | `kind` (`running`, `question`, `waiting`, `message`, `failed`, `done`) is the one mapping to a symbol and colour role: the `Spinner` for running, primary for a question, a waiting agent or an agent message (campaign icon), error for a failure, quiet `on-surface-variant` for done. Decorative unless `label` names it. Used by the quick menu's notification rows; shown in the Notification trigger gallery group. |
| A single-choice filter row | `FilterChips` | `label` names the group, `options` carry `value`, `label` and an optional `count` shown after the label; `v-model` is the chosen value. Each chip is a toggle with `aria-pressed`; the chosen one is tonal (bold with a thicker hairline in e-ink). Shown in the Notification trigger gallery group. |
| A command shown only as an icon | `IconButton` | `label` is required and becomes the accessible name. The hit target is `--md-target-min`. The default slot holds decorations drawn over the icon (`MenuButton`'s dot and ring). `variant="text"` is transparent; `variant="tonal"` gives floating controls an opaque surface and an e-ink hairline; `variant="attention"` marks unseen questions with a static primary fill and on-primary glyph. `inheritSpinnerColor` opts busy controls on inverted surfaces into their foreground colour; other spinners retain primary. In the e-ink theme or profile a disabled icon button keeps its glyph and draws a dashed border with normal-weight black content. |
| Counted tabs within one view | `TabStrip` | `label`, `tabs` (`value`, `label`, optional `count`), `v-model` selected value; underlined active tab, roving focus and Left/Right/Home/End navigation. The Status chips gallery includes counted Outbox tabs. |
| An on/off setting | `Switch` | `v-model` boolean, `label` required. Not for a one-off action: use a `Button`. The Notification settings gallery group (`data-group="notification-settings"`) shows the shared type-by-Toast/Desktop table, including disabled Desktop controls. |
| An outbox proposal kind | `OutboxKindChip` | `kind` identifies PR or issue; the Status chips gallery shows both. |
| A container, phase or agent state | `StatusChip` | Never map wire values by hand: `containerStatus`, `agentStatus`, `sessionStatus` and `rowStatuses` in `components/ui/status.ts` turn wire values into chips. Use the mapper's label casing everywhere. `emphasis` owns strong weight. An unknown value becomes a neutral chip with its raw text. `plain` is a state pill: words only (the default slot, or the status words), neutral and fully rounded, with no `data-status`. `action` renders the chip as a button (pointer cursor, focus ring, no `img` role when icon-only) for a status that opens something, e.g. `StatusMenu`'s lifecycle menu; the caller gives it an `aria-label`. `iconOnly` keeps the words as the accessible name and as a hover or touch long-press tooltip, as in the container list. `bare` is the icon alone in its status's colour, with no surface or tooltip, for a cell that names it and takes its presses: the phase on a `ContainerCard`, whose `CardTarget` opens the lifecycle `Menu`. The Status chips gallery group shows the `action` variant. |
| A session title in a menu | `SessionTitle` | `title`; two-line ellipsis clamp and the complete native tooltip. Shared by breadcrumb siblings and Recent sessions. The Breadcrumb popups gallery shows a long title. |
| One agent session in a menu or list | `SessionPill` | `state` (wire agent state), `age` seconds, `recentIdle`, `agent`. The terminal dashboard's glyph in its `--md-agent-*` hue (◆ waiting, ● busy, ◐ shell, ○ idle, bright on-surface when `recentIdle`, ✖ error, ? unknown) plus a compact age; the state word is only in the tooltip and accessible name (`role="img"`). Fixed `--md-pill-height`, so a `marker` slot never changes the height. `cache` (`cooling`/`cold`) and `cacheAge` draw the prompt-cache marker there (⧗ in `--md-cache-cooling`, ❄ in `--md-cache-cold`, nothing when warm) and add the exact age to the tooltip (`sessionLabel` in `sessionLabel.ts`). Glyph shape alone tells states apart in e-ink. Order a card's sessions with `sortSessions` (`status.ts`, the core's `rank_key`). The Session pills gallery group shows every state. |
| A session row without a state | `SessionPillPlaceholder` | No props. An empty outlined pill in the same box as a `SessionPill` (pill classes, an empty glyph box and an invisible two-character age), so a no-longer-live session lines up with its siblings; `role="img"` named "No status", also its tooltip. Used by the session breadcrumb menu; the Session pills gallery group shows it. |
| Git comparison | `SyncBadge` | Shared by cards and the table; shows the target, fallback mark, ahead/behind (including zero), and diff. `fixed` is a card cell's form without the diff: muted zeros, `?` unknown, `—` not applicable. |
| Added and removed lines | `ChangeCount` | `sign` (Δ, WT), `diff` in wire form and `applicable`. Signs always stay; large counts shorten (`compactNumber`) and stack. Known zeros are muted. The Card readings gallery shows each form. |
| Pull request | `PrBadge` | Shows the PR number and state, each state with its own icon (`fork` open, `commit` draft, `merge` merged, `close` closed, `question` unknown), with an external link when its repository is known (`prLink`). `plain` is the mark alone for a card target that carries the link. |
| Orchestrator's children | `ChildCountPill` | Shows the helm and active/total counts, with state counts in the tooltip. |
| Children on a card | `ChildSummary` | Active of all, then waiting `◆` and failed `✖` children; null counts read `?`, known zeros are left out. |
| A count in a card's footer | `CountBadge` | `icon` and `count`; above 99 it reads `99+`, null reads `?`. A count of something waiting takes the attention colour (`--md-agent-waiting`); unknown is muted. Its target names the exact figure. |
| A container's name on one line | `SplitName` | `name`. In monospace text; a name that does not fit is cut in the middle and keeps its last seven characters, with no gap before them; without room for those, it keeps as much of its end as fits after an ellipsis. Used by the card and the minimized reader card; the full name belongs in the owner's hint. The Fixed container cards gallery shows it. |
| A compact capacity meter | `Meter` | 12px on screen with the `icon` (or a `mark` in its place) and figure inside, the digits centred by their ink whatever the font (`text-box`). `share` null draws no fill: an unknown limit is not an empty one. `level` `normal` is neutral, `warn` and `crit` colour the fill and underline the figure, dotted and solid. E-ink fills black and inverts the figure. |
| An optional mount | `MountLetter` | The server's letter in the colour of its level; `known` false claims neither on nor off. The rows with their actions are `components/MountRows.vue`, fed by `useMountActions` for the Mounts drawer and, with `quick`, the card's shortcuts; `useConfirmedActions` keeps an action pending until a gather proves it and keeps its failure until the next attempt. |
| Unread inbox | `InboxBadge` | Shows the mail icon and unread count. |
| Baseline deviations | `ExceptionLinks` | Shows loose network time left, mount levels and extra egress in the table and container details. The List cells gallery shows all five shared badge primitives. |
| A container's agents on its card | `AgentPill` | `sessions` (`agentReading`: state, state age, `recentIdle` and `model`, most urgent first), `unknown`, `choice`, `brief`. Presentation only, inside the card's `CardTarget`. One session: its state's symbol at a place that never moves, after a right-aligned stack of the state age (11px) over the model (9px); only the model varies in width, and it ellipsizes. Its text is `modelLabel` in `card/sessionModel.ts`: a recognised native family (`Opus`), or the route with only a built-in key contracted (`sol-h`), or `?`. `modelEvidence` words the full evidence for the inspection, a mapping read today as a current mapping. Waiting and error are filled, the rest quiet, and an unknown age is `?`. Several: three marks, a count (`+N` beyond three) and a chevron. None: a dashed empty pill with `—`, or `?` when the agents could not be read. `choice` adds the chevron to one session, for the reader. `brief` leaves the state marks alone, without age, model or chevron, for the minimized reader card. The cell has one width (`--md-container-card-agent`). Where large text meets a narrow card it drops, by the card's size alone, first the further marks and the chevron, then the model, then the age; the name and hint keep them, and the freed room goes to the container's name. The Agent pills gallery shows every form. |
| Choosing among a container's sessions | `SessionChooser` | A popover `Dialog` with one `ListRow` per session, whatever its state, and **Session history** last. Openable rows are native links; a session with a missing or ambiguous identity has no link and says why. `current` (`agent`, `session_id`, `title`) marks the session being read, which keeps a row of its own once it has ended. Rows hold their places while it is open: an ended session stays as an ended row that opens its own transcript, new ones come last. With `incomplete` (some agents could not be read) it says that there may be more, and a row whose session is not among the live ones reads "live or ended". Focus returns to `anchor`, or to `origin` when a shortcut opened it. The Overlays gallery shows it open with an ended current row and a refused identity, and once incomplete. |
| Agent sessions in a table or menu | `ListCell` | Shows one linked activity dot per session, with waiting outlined, idle ring, error square and a cold-cache corner; the accessible name and tooltip include available session metadata. Recent sessions (`RecentSessionRows`) shares these state dots and names each state for assistive technology. Without a session to show it is `?` when the agents could not be read. The List cells gallery shows the dot states. |
| One cell of a card | `CardTarget` | A single native element that fills its allocated cell: a link with `to` or `href`, a button with `action` (emits `activate`), or an inspect-only figure with none of them. `label` is the exact accessible name; `hint` is the accessible description and the rest of the tooltip; the `preview` slot replaces the hint text with a rich preview. Hints wait 350 ms and previews 650 ms; keyboard focus inspects at once and a touch long press inspects without activating (`useInspection`). Escape closes a pointer's hint first, except from within an overlay, which keeps its own Escape. Leaving, blur, Escape, scrolling or dragging the target, another overlay, navigation and removal cancel it. `disabled` refuses activation but stays inspectable, so put the reason in `hint`; with `reading` the content is a figure rather than a control's name and keeps its full strength. `description` replaces the accessible description when it must say more than the hint shows. `underline` marks a text target such as the card's name. It works as a `Menu` trigger. Never nest a link or control inside it, and put `ui-card-targets` on the card for its faint outline. The Card targets gallery shows each form. |
| A container card | `ContainerCard` | The one public card, the same on the front page, the container page, children, list details, menu summaries, pinned menu headers and the session reader (`reader`). Outside the grid pass `include-ancestors`, so that the card's own menu keeps **Repository** and **Global**; its phase, right-click and, where cards cannot be marked, touch long press act as in the grid, also inside another menu, which closes only once something is chosen. Structured `row.card` facts. The shell owns the preferred width (`--md-container-card-width`, 377px at the default fine-pointer interface scale of 90%), the tracks and what the card does as a whole; it never stretches and shrinks to fit. The regions in `ui/card/` (`CardHeader`, `CardAccess`, `CardGit`, `CardUsage`, `CardFooter`) read shared facts through `useCard()` and never size themselves. The header reserves phase, name, session and menu space, with a middle-ellipsized name, `⎈` for an orchestrator and `child` for a child whose orchestrator is not listed beside it; the agents are one `AgentPill` of fixed width. Quiet dividers separate access, Git and usage (30/28/42); a footer reserves PR, conflict, failed job, children, inbox and outbox positions. Fields never move, whatever data arrives, and there are no field, sizing or sync preferences. `?` is unknown, `—` is inapplicable and known zero stays numeric. `sessions_known` and `conflicts_known` false are unknown, not none, on every surface that shows the fact: word them with `SESSIONS_UNKNOWN`, `MORE_SESSIONS` and `unknownConflicts`. Reserved space does not imply an action or a missing reading. Every live fact is one `CardTarget` that fills its cell: with a destination it is a link or button, without one it only explains itself and gives its click, also a modified or middle one, to the card's surface. The card's surface lies under the cells and leads where the agent pill leads (`cardDestination`): a link to the only openable live session or, without sessions, to the container; otherwise a button for the `SessionChooser`, which the reader uses even for one session. It is hidden from assistive technology, since the pill and the name offer the same. Each destination is an element of its own, so a press that began before an update is dropped instead of redirected. In the reader any part but a menu trigger can start a drag. CPU and memory preview their history on a plain hover, focus or long press. In the front page grid `RepoList` owns every card key and passes `grid-focus`, which makes the grid one tab stop: only the focused card's `CardTarget`s are tabbable, so every control of a card must be a `CardTarget`. Automatic reordering waits while `useOrderHold` says the user is on the grid. The mounts cell keeps the server's letters and order: up to four, or three and `+N` with the hidden attached count, each attached one with its time left; it opens a `Dialog` popover with `MountRows`. Letters and levels are never derived in the browser. The network cell is a lock, or a globe with the time left (∞ with no expiry; a narrow card shows its largest unit and leaves the rest to the hint), and opens a `Menu`; the shield beside it opens the egress settings. Actions come from the server by key (`useCard().quick`): absent means it does not apply, disabled shows its reason, and the browser decides nothing. The Git cell names its automatic target with an icon (`call-split` host branch, `hub` orchestrator, `merge` PR head). Work in progress shows a spinner in the phase's place, leading to the live output, and `BusyPill` under the name. Footer places and their shares live in `footerTitle.ts`, which also gives the card its footer tracks (a small card tilts them a little for the numbers); the widest free run of at least half the footer is offered to the footer's `title` slot, so a new occupant takes part by joining that table. The card puts `CardTitle` there: one small line with the actual title of the most recently active session, muted and italic once it ended, that opens that very transcript. An opening prompt or a generic name is not a title and leaves the span empty. Indicator tokens map load `ok`/`mid`/`hi`; e-ink adds load words and black indicators. Coarse pointers enlarge the rows. Two smaller forms share its name: `breadcrumb` is a menu row, one button with state, name, orchestration state and first session that opens its submenu; `density="row"` shows only the state, name and selected CPU or memory value and load bar (Host bar gallery). The Container cards and Fixed container cards gallery groups show the samples. |
| Full container status | `ContainerDetails` | `details` from the shared per-container store backed by query-only WebSocket responses, not display cells. The container view reuses cached details and in-flight requests; meaningful snapshot changes refresh them without card-age ticks. `fields` applies the panel selection to inline details; payloads remain complete. Session rows retain their own state/age/task and `ContextMeter`, or say that context usage is unknown; separate CPU/MEM history, git/PR and inbox share the body on desktop and touch. Metadata groups mode/uptime/base image. `part="attention"` renders warnings, unread inbox and loose network outside the container view's collapsed Details; that view intentionally passes no panel fields to attention, so field preferences cannot hide active problems. Baseline strict network does not create attention. `part="details"` renders the remaining sections. Network appears only in attention, not Exceptions; the Details summary counts attached mounts and extra egress only. |
| A resource's recent history | `ResourceSparkline` | `label`, timestamped nullable `samples`, current `value`, `limit` and `unit`. Separate CPU/MEM plots avoid dual axes; details place them side by side, stacking only when narrow. The Tokens plot uses fresh tokens per second from server deltas of sessions present in consecutive samples and `hideLimit` to omit resource-capacity wording; null, negative or nonpositive-time intervals remain gaps. Timestamp gaps stay gaps. Pointer/arrow-key inspection and a sample table expose values without colour or motion. `decimals` sets the fraction digits of values (1 unless given; CPU cores use 2). The `compact` variant uses bounded downsampled list history, never a details subscription per card; missing history leaves the current value visible. Its plot keeps a full-size hit target; activate it to inspect the sample table, then use Escape, outside press or the same trigger to close. CPU/MEM stay paired in two columns even on phones, wrapping their own value and load words when needed. |
| The host's load and memory history | `LoadHistoryChart` | The memory variant shares the load chart below: `capacity` contains total-byte change points instead of `cpus`; samples are used bytes, the dashed line is labelled Total memory, and the readout shows GiB and the share of capacity at the sample's time. For load, `samples` (null while loading) and `cpus` come from the query-only host history response, along with the load segment's `level`, `now` (ms) and optional `error`. Drawn above the load popover's top five in `HostBar`, fetched each time that popover opens through `HostBar`'s `history` source (the dashboard's by default; the Host popover gallery seeds one) and ending at the reply's `now`, the host's clock, so a skewed browser clock does not shift it; the box keeps one height while loading, empty ("Collecting history…"), unavailable (`error`) or drawn, so the popover never resizes. The Load history states gallery group shows the first three and a drawn chart with a lone sample. A line over the 12 hours up to `now`, so a stretch without samples at the end stays empty and samples outside the window are not drawn, in the load level colour the load segment uses (`--md-indicator-load-ok`/`-mid`/`-hi` for `ok`/`warn`/`crit`), broken where samples are more than three 30 s intervals apart, a lone sample drawn as a separate round-capped `.load-history-dot` path, three times the line's `--md-chart-stroke` wide (about 6 px, non-scaling so it stays round) in the line's colour in every theme, e-ink and forced colours; a dashed `--md-outline` step line labelled CPUs steps at the CPU-count change points the reply carries, starting at the first one (the left edge if it is older than the window), and the y-axis runs from 0 to the larger of the peak and the CPU counts in effect within the window. Local hour labels every three hours (body-small, kept clear of the edges). Pointer hover and Left/Right/Home/End on the focusable plot move a readout ("2.31 at 14:05") that is also the `aria-live` text; the accessible name gives the time range, peak and CPU count. E-ink draws everything in black ink (the dash marks the CPUs line, the placeholder is a dashed border on an in-flow box (an outline or positioned frame there shifts phone text rasterisation page-wide)); forced colours use `CanvasText` lines and text with a `Highlight` cursor. Nothing animates. |
| A Claude session's context | `ContextMeter` | `context` is the server's judgment: tokens, nullable window and percentage, urgency, its word and its reason; the browser never compares limits or computes the percentage. The four readings, here and in `ContextBar`, `ContainerCard` and `ListCell`: normal is neutral (`--md-on-surface-variant`) and unlabelled, **Warn** yellow (`--md-indicator-caution`), **Optimize** orange (`--md-indicator-load-mid`, a cost and speed limit, never worded as a full window), **Pressure** red (`--md-indicator-load-hi`, nearly full). The word is always visible, so the readings hold without colour, in e-ink and without a known window. Always show the compact figure; draw a thin fill only for a known window. The accessible name includes size, known percentage, word and reason. `context-samples.ts` has one sample per reading. Its reason follows on its own line. Sizes round down (`contextSize`), so a figure never claims a limit early. |
| Recent agent states | `AgentTimeline` | Timestamped nullable `samples`. Shown in container details, never on cards. Uses the card's state roles, named states, pointer/arrow-key inspection and a sample table. Nulls and long timestamp gaps remain empty. |
| Repository activity counts | `RepoCounts` | `waiting`, `working`, `error` container counts; zero values omitted. Icons and words carry each semantic hue without relying on colour. |
| A row of a list (container, repo, setting) | `ListRow` | `title`/`secondary` props or slots, a default body slot, a `trailing` slot for controls. `to` makes the whole row a route link; `href` makes it a native anchor and emits `activate` without intercepting modified clicks. Use `action` for a full-row button when there is no link destination. `linkLabel` names the target. The List rows gallery shows `href` and `action`. Controls in the body and trailing slots stay their own targets. The `leading` slot holds a mark or control outside that route anchor; `pillLeading` gives it at least a session pill's width, so the titles of a list line up. `ended` subdues and slants the title of something that is over. `linkLabel` preserves status and supporting context in that link's accessible name when needed. Height follows `--md-target-row`. `context` gives supporting ancestors reduced prominence, or a dashed hairline in e-ink. `wrap` keeps long names readable and trailing chips above the body without view overrides of primitive internals. `oneLine` instead keeps title and trailing on one line: the title is cut with an ellipsis, trailing takes at most half the row, the body goes below. `clampSecondary` opts into a two-line secondary-text clamp with an ellipsis and full native tooltip; notification rows in the quick menu use it. The Notification rows gallery shows long detail text. |
| A glyph | `Icon` | `name` from `material-symbols/paths.ts`, `size` extra-small/small/medium/large; extra-small is for breadcrumb separators. Takes `currentColor`, or a colour role through `tone` (`primary`, `error`, `neutral`) for a status symbol. Without `label` it is decorative (`aria-hidden`). |
| A modal question or form, or a side drawer | `Dialog` | `title` required, `description` optional, `placement="drawer"` for a side panel; `placement="sheet"` stays at the bottom even on wide coarse-pointer devices. The `#leading` slot adds a header control before the title; `#title` customizes its visible content while the required `title` prop supplies the accessible name. Body in the default slot; buttons in the `#actions` slot, whose `close` slot prop closes it. A trigger in `#trigger`, or drive `v-model:open`. `placement="popover"` anchors a paginated preferences form below its trigger (it remains a focus-trapped dialog, not an action menu); `hideHeader` keeps its accessible title without a visible header; `popoverAnchor` places a programmatically opened preferences popover beside its invoking control and restores focus there, or to `returnFocus` when a shortcut opened it from elsewhere. `preserveScroll` lets a live document keep following beneath an overlay. `closeLabel` names the dismissal icon; a `#controls` slot adds header buttons before it; `positioned` lets measured pagination run after placement. Drawer/sheet opt into named size controls with `maximizable` and `minimizable`; `v-model:size` is `normal \| maximized \| minimized` (default normal). A centred dialog with `maximizable` can also toggle size. Its non-fixed variant leaves a small inset when maximized, pins the header during scrolling, and fills the viewport without a toggle below 48rem; popovers ignore size. `fixed` makes a wide dialog of fixed height (a full-height sheet on a phone) whose body fills it and scrolls inside while the header and `#actions` footer stay put, so a body that grows (live command output) never resizes the dialog. Maximized drawers fill below the desktop title bar; sheets and phone drawers fill the screen. Minimized is a non-modal right-edge bar (bottom on phones and for sheets): title, Restore and Close, no scrim, focus trap or `aria-modal`. Restore returns to the previous normal/maximized size with mounted body state and scroll preserved. Closing still unmounts the body. The Overlays gallery has interactive drawer/sheet samples; screenshot coverage opens every size under every theme/profile. |
| A row in a preferences popover | `MenuRow` | `action` for a button, `to` for a route link, `as="label"` for an embedded switch; `selected` exposes pressed state and a tonal selection; `current` marks the current destination with `aria-current` and the same tonal selection. `sectionStart` separates groups; `heading` is the only category heading style, shared by dropdown groups, breadcrumb headings and session-list groups; `headingSemantics="false"` keeps that style without a document heading role inside a labelled dropdown group (shown by the Overlays gallery's headed Container actions menu); `icon` adds a leading icon as in `Menu` rows. Uses the same padded `--md-target-row` geometry as Menu, without menu-role keyboard semantics. |
| Multi-container selection | `SelectionBar` | `count`, server-owned `actions` (`verb`, `label`, `danger`), `pending` and `blocked`, the reason why nothing may be changed now, which disables every verb and explains itself; emits `select` or `close`, with no browser confirmation. A single-line tonal rounded bar shows up to two full-size verb controls in Start, Restart, Stop priority, then a More menu in server order with Destroy last and dangerous. At phone width the visible count is numeric, with the full selection count accessible; narrow controls retain full hit targets. Empty intersection appears only after a settled reply. The Actions gallery shows populated and empty states in every theme/profile. Lists position it floating at the bottom and reserve trailing space; Escape backs out of an open menu or dialog before it resets selection, and close resets selection. Shared actions refetch on the server's per-row eligibility fingerprint or phase/job changes, not snapshot sequence alone, and retry after reconnect. Cards suppress navigation/details gestures while selecting, draw empty leading circles in selection mode and filled check circles with a 2px primary outline when selected, including inside orchestrator families. The Container cards gallery includes selected-in-family samples. |
| Container actions in the title bar | `ContainerActionTrigger` | Borderless, fully rounded icon button with a container icon and chevron (icon only below 600px), matching neighbouring title-bar controls; `label` names the menu and `disabled` reserves its place before the container's menu arrives. It never duplicates the running spinner: the quick-settings ring and its accessible label carry action state, while the card retains its busy pill. The Title bar gallery shows the enabled and loading states. |
| A container action trigger | `ActionMenu` | Server-owned opaque `items` (`id`, `label`, `section`, `danger`, optional `icon` key, mapped to a bundled symbol by `ui/menu-icons.json`; an unknown key renders no icon) and `sections` (`ActionMenus.sections`: per slash-separated path a `label`, `icon` key and `kind` `group` or `submenu`); a menu entry is a leaf or a server group (`label`, `icon` key, `items` of leaves: the terminal dashboard's Git, PR, Lifecycle, Network and Autostart groups and the Snapshots, Mounts and Services submenus that stand for its picker entries, and the repository menu's Network and Diagnostics) drawn as a submenu with its leaves' icons, at the top level or, when the group names a `section`, among that section's leaves; `flatMenuItems` resolves a selected id across groups; `select` emits only the id. A full-size labelled more button over `Menu`, built by `actionMenuEntries` (`ui/menuTree.ts`): sections render in first-appearance order, a `group` section with its heading and dividers, a `submenu` section (nesting to any depth) behind a chevron row; an undescribed section falls back to a submenu. A container menu names no section: its tree is the terminal dashboard's (`jailbee.dashboard.menus`), and all context placement, sections and case-sensitive hotkeys live in `jailbee.dashboard.context_menu`, so regrouping a menu is a shared-core change. Ancestor groups recurse to any depth; `hotkey` renders as an inert keycap and selects a row case-sensitively. Submenus use the shared responsive navigation described below. A server group with `child_containers` renders compact child cards in the server's activity order, resolving each child's own repository. Opening a pinned card submenu focuses its first action; Up from that action reaches the card's primary link, while Tab reaches its links and controls. Back restores the originating row, and focused actions remain visible below the sticky card. A menu taller than the screen scrolls (`.ui-popup` caps at the available height). Drive `v-model:open` for card right-click. The Actions gallery shows its trigger and section data in every theme/profile. |
| A list of actions behind a button | `Menu` | `label`, `items` (`MenuEntry[]` from `ui/menuTree.ts`: a `MenuItem` row — `value`, `label`, optional leading `icon`, `disabled`, `hint` (the disabled reason in a native tooltip and accessible description; unavailable items remain focusable and Enter/Space or a touch pointer raises a reason toast without selecting; `actionMenuEntries` fills it from a server leaf's `reason`), `variant: "danger"` — a `submenu` (`label`, `icon`, `items`, nesting freely) or a `group` (optional `heading`, `items`); dividers separate a group from its neighbours), `select` event with the value. A flat item list stays flat. An item `description` shows supporting text below the label, as in Outbox’s draft-review option. A group with `selected` shows one row of radio choices, as in the Display section of a column menu. `containerItems` gives the entries of a child container opened inside the menu. The trigger goes in `#trigger`. |
| One level of a `Menu` (internal) | `MenuEntries` | Rendered only by `Menu`, recursively for each submenu: rows with leading icons, a disabled row's `hint` in its tooltip (touch: reason toast), headed groups with dividers, submenu triggers with a chevron. Quick groups use six icon-and-short-title chips on one row, with the full label and shortcut in the tooltip and accessible name. Not used directly. The Overlays gallery's open menu shows unavailable rows; Actions shows the quick chip row. The browser-local hide-unavailable setting filters disabled leaves and empty groups in the shared menu-tree mapper. |
| A text submenu trigger (internal) | `MenuSubmenuRow` | The same `MenuRow` button, label, keycap and chevron in dropdown and popover shells. Click, Enter and Space activate the button; `useSubmenus` sends ArrowRight through that same click path. |
| Submenu panels (internal) | `SubmenuLevels` | Keeps the root visible with non-overlapping flyouts on wide fine-pointer displays, or shows only the active level when replacing content. Shared by menus, breadcrumbs and Quick settings. |
| Back and submenu path (internal) | `SubmenuBack` | Inline header in replace mode; returns one level and restores focus to the opener. |
| A non-modal question set | `AnswerPanel` | Content-height sheet with a fixed header and footer around the question-only scroll area, capped by `--md-layout-answer-max`; one step per question, round letter chips with a dashed inner border on the recommendation and a separate solid outer focus ring; selected chips invert to black with white text in either e-ink scope, and disabled chips fade normally or strike through without greys in e-ink, collapsed optional notes and grouped footer controls (preview/note/discard left, previous/next right). Preview message is an eye IconButton with `aria-pressed` and a tonal open state; it toggles the preview region above the footer without a closed disclosure row. The header is the Show Q<n> in conversation action ("Q<n> - title", with a bold title, one-line ellipsis, full tooltip and the older-source marker; the question body is never repeated in the panel), a "3 / 7" progress count and, off phones, one clickable dot per question (filled = answered, ring = current; 44px hit targets, black ink on e-ink); phones show the count only and a "Show question" expander that reveals the body. Lettered and yes-only questions end with Other, which opens a text field whose text is the answer; the note toggle stays beside a chosen letter. Chips sit side by side and wrap as needed. Free answers have no visible Answer label, only an accessible name and a Type your answer… placeholder. In answer mode the panel spans the composer's full width instead of the transcript column. There is no folded header-only state. Discard uses the error-coloured trash icon and inline confirmation. Last Next becomes icon-only Send; its first activation arms confirmation and the second sends. Escape, answer changes or five seconds disarm it. Question bodies and options use the server's existing sanitised Markdown renderer; the browser requests rendering for the combined question content, including questions assembled across transcript entries and stored drafts. `v-model:answers` supports externally owned drafts. The reader supplies one transcript-ordered sequence over the latest source and edited drafts, placing a pending follow-up directly after its pending parent; source-aware steps mark older questions with readable message labels in tooltips and accessible labels, never raw ids. Reused numbers qualify only duplicate-number lines in the send preview. Merge updates retain open state, the current source/number step and input focus; never key the component by sequence membership. Send covers only questions with values (including untouched recommendations on the answer side); confirmed Discard covers the whole sequence. Handled state and completed question numbers persist per source, so partial sends leave other questions and drafts open across devices. The composer owns placement and the reader reserves transcript space; this primitive never traps focus. |
| A shared action queue entry | `QueueEntry` | Command, target, explicit origin label, state, last three output lines, error/refusal and finished-only Dismiss. `v-model:expanded` shows retained full output and follows its bottom on initial expanded mount, appended output and layout resize; collapsing or unmounting stops that follow. `progress` displays the shell-quoted `jb` command with full output; `asking` hides output while a question is presented. A notification row’s Show log reopens the progress dialog. `question` exposes Answer through the existing command-question dialog; `newOutput` exposes an explicit update, with `refresh`, `answer` and `dismiss` events. The caller freezes both collapsed and expanded output under the e-ink display profile. The Queue entries gallery covers every state, empty output, expanded output, questions and new-output notice in every theme/profile. |
| Retained command output | `CommandOutput` | `text` is rendered as text, never HTML; HTTPS links use safe anchors. ANSI SGR foreground/emphasis maps to semantic indicator tokens; other controls and incomplete escape sequences are stripped. `diff` marks additions, removals, headers and hunks (the `ui-output-added`/`-removed`/`-hunk`/`-heading` roles live in `styles/output.css`, shared with the transcript's Edit/Write diffs, which the server renders with the same classes); `collapsed` keeps the last three lines without losing earlier SGR state. The Command output gallery covers colours, diff and inline critical questions in every theme/profile. E-ink indicator tokens provide black ink on a white backing. |
| A command's prompt-channel question | `CommandQuestion` | All five `CommandPrompt` kinds, original titles/defaults/detail/error, choice ids as answers, password input for secrets. `answer`, `cancel` (abort), `later` (tab-local defer); `canAnswer`/`reason` and `pending` disable submissions without hiding the reason. Place in `Dialog` for desktop-centred/full-screen mobile presentation; the standalone dialog can maximize on desktop and starts at normal size for each new question. Pending, output and questions share the same dialog. closing the dialog means Later, never Cancel. The Actions gallery covers every kind, denied authorization, pending submission and prompt validation errors in every theme/profile. A text prompt with `completions` renders a combobox: typing filters the inline suggestion list (substring match), arrows and Enter or a click pick a row, and with `must_match` only a suggestion can be answered (the Answer button stays disabled and the field shows an error). The Actions gallery shows a must-match sample. No answer persistence. |
| A file browser’s path title | `FilePathHeader` | `path` and optional `href`, a function resolving the parent path to a browser URL. Normal activation emits `navigate`; modified clicks follow the native link. The last directory and bold current name retain full tooltips. The … button lists earlier ancestors, including the parent if `href` is omitted, without widening the drawer. The File path headers gallery covers root, shallow, deep and long paths. |
| A text input | `Field` | `v-model`, `label`, `help`, `error`, `type`. Error text is announced and wires `aria-invalid`. With `multiline auto-grow`, starts at one row, grows to six rows, then scrolls internally; resizing or deleting text remeasures it. |
| A choice from a fixed list | `Select` | `v-model`, `label`, `options` (`SelectOption`), `placeholder`, `help`, `error`. `native` keeps the platform picker for measured preference pages, with the same field visuals and label/error wiring. |
| A label, help and error around another control | `FieldFrame` | The frame `Field` and `Select` are built on. Bind the default slot's `controlAttrs(attrs)` onto the control; it sets the id, `aria-labelledby`, `aria-describedby` and `aria-invalid`. Never hand-roll label/help/error markup. |

Host load, memory, swap, pool and root expose named, non-modal history regions on activation, not hover or focus; only load and memory include ranked rows. The segment exposes its expanded state and controls relationship. The Host popover gallery group covers the open state.

`IconButton` accepts `inlineHeader` for a 18px inline table-header control on fine pointers; coarse pointers retain the full 44px target. Header menus reveal on hover or keyboard focus.

`IconButton` also accepts `target="row"` for a floating touch control that needs
at least a 48px target (56px on coarse pointers), without changing the ordinary
44px minimum. `target="phone-row"` applies that larger target below 600px only;
composer Attach, Hide and Send controls use it without changing desktop geometry.
The Buttons and Reader gallery groups show these targets.

`components/ContainerFileReader.vue` shares the transcript's reading width for
Markdown, text and code. Source rows wrap with a hanging indent; line numbers
occupy a fixed-width column aligned with the first visual line. The file drawer
and full-page file view reuse `usePager` and `PageNav` in the e-ink display profile,
including the page-step setting, margin taps and reader keys. File stepping uses
navigable sibling files in listing order and reuses the listing within a folder.
The header and stepping keep the requested name and parent of symlinked files.
Left and Right also work on the file path header, but not inside a menu, another
dialog or a text input, or while text is selected. PDF previews use an
authenticated Blob URL in the browser's own iframe viewer, or Open and Download
controls when inline PDF support is unavailable. PDF and image drawers leave their
edges and keys to the native viewer instead of drawing file page-turn zones.
An HTML artifact replacement loads out of view and outside the tab order. Keep
showing the working frame until delivery succeeds; use an inline reader alert on
failure. Confirmed access loss removes the frame. The File reader gallery group
uses the real reader with inert source and Markdown samples, covering width,
wrapping and syntax highlighting in every theme/profile.

`components/CommitReview.vue` is shared by the commit route and the Commit review gallery group. It accepts a structured `commit`, `container` and an optional `fetchDiff` callback. Range entries link to individual commits before the combined endpoint diff; changed paths link to the current-checkout file reader except for deleted files, which remain plain text. Binary files never render patches. Deferred files load only through their Show diff button, retain the fetched patch when collapsed, and ignore results after navigation. Unified diffs preserve literal `+`/`-` prefixes alongside semantic git indicator colours, so e-ink does not depend on colour. Long headers wrap; patches scroll horizontally inside their own focusable region, never the phone page. Only server-highlighted, validated patches enter its HTML slot.

The transcript timeline uses `.date-divider` before the first stamped entry and
at each local-day change. `.entry-meta` holds a muted `.entry-time` immediately
above its user entry or tool/thinking turn, with the larger gap before the row;
assistant prose keeps its model at the left and time at the conversation column's right edge, aligned with user-message times. The Reader gallery
shows the timeline pattern.

The reader's `components/TranscriptMarkdown.vue` renders assistant HTML, hydrates local images with authenticated `TranscriptImage` controls and splits question options for selection and highlighting. External and rejected image paths remain links. Conversation preformatted blocks, including tool output but excluding Mermaid diagrams, receive a `Copy code` icon button. It copies raw text and briefly shows a check and Copied; fine pointers reveal it on hover or focus, coarse pointers always show it.

Transcript Markdown is rendered and sanitised on the server, including bare
HTTP(S) URLs and container file links in Markdown, path-like inline code and supported
file tool calls when a session link base is available. External non-fragment links open
in a new tab with `noopener noreferrer nofollow`; fenced code stays unlinked.
Bare links leave closing emphasis and sentence punctuation outside
the URL. Scheme checks inspect only the preceding token, never rescan all earlier prose.
The browser renders that HTML without a second linkification pass. Edit, MultiEdit
and Write calls open by default with the linked file path and server-rendered diff.
The disclosure summary keeps the path and line counts when folded. Diffs preview
10 lines by default (excluding the file heading) with a counted reveal and Show less;
Settings offers Collapsed, 5, 10, 15, 20, 40 and All. Other calls start folded.
Server truncation remains separate from local folding. Compact transcript folds
all tool calls and visible thinking without changing the saved preview length.
The reader-only pressed icon sits immediately before Settings in Quick settings;
when the full targets do not fit, a named toggle row replaces the icon. The Reader
gallery shows both default and Compact disclosure states.
Numbered-question
content is sent to the existing server sanitizer for rendering after the browser
combines related question fragments and stored drafts; it is not delivered as HTML
fields over the transcript WebSocket.

In dialogs and confirmation rows, place the Cancel text button first and the single primary
action last. Each surface has at most one primary button.

`Button` and `IconButton` also accept `compact` for the transcript reader's
compact gallery controls. Drawn chrome is compact, but a pseudo-element extends
the hit area upwards to `--md-target-min`. Leave
that area clear of other targets; do not use this density for ordinary forms.
`Button`'s `narrow` option removes wide pill insets for compact labels
without shrinking the hit target. `Button`'s `truncate` option keeps prompt excerpts to one line with an ellipsis
while preserving their full accessible names. The Reader gallery group shows
these controls and the transcript primitives.

Shared helper classes are prefixed `ui-` so no view class collides with them:
`ui-state-layer` (Material 3 hover/pressed overlay) and `ui-focus-ring` in
`state-layer.css`; `ui-field`, `ui-field-label`, `ui-field-help`,
`ui-field-error`, `ui-input` in `fields.css`; `ui-dialog`, `ui-dialog-scrim`,
`ui-popup`, `ui-option`, `ui-overlay-scope` in `overlays.css`; `ui-pill` (the session pill's look, also `AgentPill`'s) and `ui-session-mark` (a state glyph's hue) in `pill.css`. Option rows of
a menu or select are `--md-target-row` high. Portalled overlays carry the
nearest `data-theme`/`data-profile` with them (`overlayScope.ts`), so a dialog
opened from a gallery panel keeps that panel's look.

### Last known state

While the connection or the state service is lost, views keep the last known
values in their places and order. `Dashboard.mutationsBlocked` is the one reason
why nothing may be changed; `Dashboard.staleReason` is the same reason once there
are values on screen. Only a page with `stale: false` clears them; an open
connection or a repeated page with older ages does not.

- `StaleNotice` is the only wording of it. `ActionToasts` shows it last in the
  toast stack, over the page, so nothing moves. A dialog that changes something
  repeats it below its content. Views add no connection banner of their own.
- A `ContainerCard` gets a dashed boundary (e-ink: a context card is then dotted).
  Its readings are neither cleared nor greyed.
- Runs in every menu are closed centrally (`blockedRuns.ts`), with the reason, as
  the menus enter the dashboard state. Items that open a view stay usable.
  Buttons outside menus bind `:disabled` to `mutationsBlocked`; with
  `v-bind="closedFor(…)"` they also give the reason.
- `Dashboard` refuses every run it is asked for while blocked and keeps none for
  later. The server refuses on its own; the browser only says so earlier.

See the Last known state gallery group.

### Action feedback

Code-block copy feedback keeps focus on the copy button and announces successful
copies through a persistent status region beside it; failed copies show no success.

Ordinary mutations stay in the background. The existing card and notification
indicators reflect the request and its shared state. After one second a still
running command can show one toast with **Show output**, only in the tab that
started it. A pending question clears the running toast even when attendance
keeps the question in the queue. A visible toast transitions in place to the
result when allowed by the user's result preferences. For bulk actions the
initiating tab gets one aggregate result; an observing tab may show the first
eligible failure as normal notification feedback, at most once per batch.
All target results stay in the shared queue, and retained logs do not expire
with the toast. Show diff, Job log, Autostart Status and other explicit output
requests open `ActionLogDialog` immediately and keep it open when they finish.

The dialog also handles manually opened logs and command questions. An automatic
mutation question closes after the server resolves it; a manually opened log
stays open and the next attended question can still appear. Continue in
background only closes the log; Later defers a question and only a question
offers Cancel. Bulk rows select output for a target. See the Toasts and Command
progress gallery groups.

Confirmed merges reuse `BusyPill` on each source card without a second running
ring on the expanded card's action menu. Their label names the merge target and lasts through
connection interruptions until the action finishes, fails or disappears from an
authoritative replay. Resolve CLI short names within the action's repository,
not across repositories. Refused dispatches use `Dashboard.reportActionNotice`,
which retains the notification and shows the shared reason toast on every click,
including another click with the same reason after dismissal. Views do not watch
notice strings or render a second local refusal. Session restart recovers accepted runs after a brief reconnect and reopens the
existing progress dialog on a repeated click.

### Message composer

The composer card shows one explicit mode at a time: the answer sheet or the message
field. New questions select answer mode when the message draft is empty, including while its field is focused; dialogs and focus outside the composer still block the switch. With a draft (including active IME composition or uncommitted field text), message mode stays and Back to questions uses the static attention variant until answers are opened. Clearing that draft by hand never switches modes; a delivered send can reveal deferred questions. The sheet's Write message
icon and the field's pending-question chip switch modes without losing drafts.
Both modes send one outgoing text: included answer lines, a blank line and the message draft, with attachments. Message mode includes only handled questions with a value: a choice, an edited value or note, or explicit confirmation marks the question handled; a prefilled recommendation alone does not. Incoming questions never suppress handled answers. Untouched recommendations show an opt-in **+ add answers to N questions** chip that opens the answers for review. Included answers have a remove action; removal excludes rather than discards answers. The chip reads **+ answers to N questions · M left open** when some questions are not included. Sending only answers from an empty message field requires two activations, as in the answer panel. The outgoing preview includes attachment names and sizes, and a disabled Send explains attachment validation or size failures. The Reader gallery shows the real deferred-question composer with its opt-in chip and outlined attention count badge, plus a reviewed message-mode set with included answers. Message-side partial sends need no warning; answer-side Send accepts untouched recommendations and warns for empty questions on first activation, sending only questions with values on the second. Edits disarm confirmation. Delivered sends complete only included unchanged questions and clear only the matching message draft; remaining questions keep their drafts and source labels across new turns, reloads and devices. Both modes use the `collapse-content` icon for **Hide composer**; hiding preserves drafts. The pending-question mode switch is a question icon with a count badge and the accessible name **Back to questions (N)**. The hidden floating edit button retains its pending-count badge. Opening answers
focuses the selected option or free answer; option letters and arrows select,
Enter advances and the last-question Send requires a second activation to submit
completed answers; Shift+Enter goes back, and Escape leaves a field or hides the
composer. There is no summary step or answer-page pagination. E-ink reserves n and m for the transcript pager. The same
card is used at every width. Recommendation-only questions offer Yes (recommended)
and Other; every lettered question also ends with Other. Other focuses the note field and uses it as the answer. Optional notes stay
collapsed behind an active-when-filled icon. Footer icons have accessible names
and native shortcut tooltips. User-initiated sheet opening and step changes place and
highlight the question, pausing follow. In both display profiles its full source block
ends one transcript line above the composer, with the selected recommendation highlighted immediately, retaining context above it; a block taller than the
reading area starts below the title bar instead. The first visible appearance of each answer set per page view also shows its current question and pauses follow, including session open with pending questions; collapsed composers wait until answers open. Updates or new sources merged into an already shown set do not repeat that automatic jump; every merged source is marked shown. Streamed question changes re-apply the current question and selected-option highlight without remounting the panel or resetting its answers and step. While the panel is open, only its open sequence's transcript options use a pointer cursor; activating one selects it and shows its source-aware question in the panel without scrolling or turning an e-ink page. Options outside the open sequence are inert. A disjoint set can jump again. If an opening question has no rendered destination, the reader falls back to the transcript end. The expanded composer uses `Field` with `multiline auto-grow`: one initial row,
six visible rows maximum, no manual resize or insert-newline button. Enter sends,
Shift+Enter inserts a newline and `enterkeyhint="send"` stays. The composer and
answer panel sit in a full-width footer with content aligned to the transcript
column; there is no general composer status line. Live model-change feedback and the pending Cancel action stay in the footer even when the composer is collapsed. A failed send styles the stable-size Send
control as a retry action; hover/focus exposes the reason, and a touch tap opens its Retry/Close dialog. Unavailability uses the same error tone with Send disabled and a tap-to-show reason tooltip, never a field error; checks under one second leave the control unchanged.
Below 600px, the footer content uses compact side padding and control gaps. Answer-panel headers and bodies use the same compact side
padding, with full-size step/header/footer targets; e-ink keeps its page tap-zone offsets. Larger screens keep
16px outer offsets and 8px inner padding/gaps. The card has no bottom padding beyond
the device safe-area inset; the reader measures its actual height for trailing
transcript clearance. In both display profiles, explicit question jumps temporarily
reserve alignment space only when needed to reach their destination. Explicit reply
jumps reserve alignment space unconditionally. This space
is released on return to the transcript end or session change.
When uploads are enabled, the message field offers an attach control and a
removable name-and-size chips above the controls; oversized attachments and
count or request limit errors appear on the affected chip. Safe raster images
have previews. A failed send retains both files and draft. The Reader
gallery shows the attachment state in every theme and profile.
The Reader gallery includes empty, multiline, overflowing,
status and collapsed samples in every theme and display profile. Page shortcuts
`j`, `/`, `.` and `?` open the quick menu's Jump to submenu, focus messaging, open answers and show the
shortcut reference. The reference uses `Dialog` and the same registry as the
page handler; the logo menu offers it too. In answers, letters and arrows select,
`y` accepts a yes recommendation, Enter advances or arms Send on the last step; Enter again sends, and Shift+Enter
goes back. Opening answers focuses the selected or first option without interrupting text entry, dialogs or controls outside the composer. Tab follows the panel's normal control order, including notes, discard and navigation; forward Tab from its last enabled control or Shift+Tab from its first switches to the message field. Tab or Shift+Tab from the message field focuses the selected answer without placing the transcript or pausing follow. Shift+Enter inserts a newline in a free
answer; Esc, then Shift+Enter goes back. Escape from a note returns to its answer
control; from a free answer it focuses the section; elsewhere it collapses the composer.
During discard confirmation Escape keeps answers. Message-field Escape focuses
Hide composer; hiding focuses the floating button; successful answer send focuses
the message field, or the remaining question's answer when a newer or edited set survives delivery, without taking focus from a dialog or an outside control. While waiting for transcript confirmation the message field
is read-only, not disabled, so it retains focus. Page shortcuts allow focused
radios/checkboxes but not text entry; punctuation is matched by `event.key` even
when Shift is needed, and absent/disabled targets never consume the key.
E-ink reserves `n`, `m`, PageUp and PageDown for page turns, even from a radio.

## Token families

All tokens are defined in `src/styles/tokens.css`, which holds only custom
property declarations and `@font-face`; every other rule goes in `base.css` or
a component. The names are Material 3 roles under the `md` prefix.

| Family | Tokens | Use |
|---|---|---|
| Surfaces | `--md-surface`, `--md-surface-container*` (`-lowest`, `-low`, plain, `-high`, `-highest`) | Page and card backgrounds; tonal elevation instead of shadows. |
| Content on surfaces | `--md-on-surface`, `--md-on-surface-variant` | Text and icons; variant for secondary text. |
| Command progress output | `--md-command-output-*` | Background, text and HTTPS link colors for the progress output panel. |
| Bottom panel | `--md-panel-bg` | Shared background of the session composer and answer panel, in light, dark and e-ink. |
| Keycaps | `--md-keycap-shadow` | Bottom shadow of the global `kbd` keycap style; none in e-ink. |
| Outlines | `--md-outline`, `--md-outline-variant` | Strong and quiet borders, dividers. |
| Scrollbars | `--md-scrollbar-*` (`size`, `thumb`, `thumb-hover`, `track`) | Global base style; scrollbars appear with overflow. E-ink uses black on white and forced-colours uses system colours. The Scrollbars gallery shows the real browser control. |
| E-ink hairline | `--md-hairline` | Quiet outline role for card and surface separation, with stronger black hairlines in the e-ink theme. |
| Scrim | `--md-scrim` | The dimming behind a modal: transparent in the e-ink theme, and overlays in the e-ink profile drop it too. |
| Primary | `--md-primary`, `--md-on-primary`, `--md-primary-container`, `--md-on-primary-container` | Accent, primary buttons, selection, notices. |
| Tertiary | `--md-tertiary` | Quiet subagent activity ring; black in the e-ink theme and profile. |
| Error | `--md-error`, `--md-on-error`, `--md-error-container`, `--md-on-error-container` | Failures, danger buttons, field errors. |
| Selected code | `--md-selected-code-*` | On-colour tint strength and e-ink outline width for inline code in a selected question option. |
| Phase colours | `--md-phase-*`, `--md-on-phase-*` (booting, autostart, job, failed: a colour, a `-container`, and `--md-on-phase-…-container` on it) | The terminal dashboard's phase hues. Reach them through `StatusChip`. |
| Indicators | `--md-indicator-*` (`load-ok`, `load-mid`, `load-hi`, `caution`, `git-ahead`, `git-behind`, `pr`, `network`, `info`) | Colour identifies a metric or load level, never decoration. Load roles use the theme amber for ok, orange for warn and red for crit; normal text over the shared load fills reaches WCAG AA. Indicator inks reach WCAG AA against `surface-container`. E-ink theme and profile map them to black; the profile supplies a neutral white indicator backing so dark theme combinations retain contrast. Keep icons, values and load words. Card bodies remain neutral. |
| Load bars | `--md-load-*` | Shared 12px chip inside a 16px host row, with tint strengths for ok, warn and crit fills. E-ink uses solid ink instead of tint. |
| Fonts | `--md-font-body`, `--md-font-mono` | Inter, and the platform monospace stack. |
| Type scale | `--md-type-*` (`title`/`body`/`label` × `large`/`medium`/`small`, each `-size`, `-line-height`, `-weight`) | Every font size. In rem, so the body-size setting scales them. |
| Icon sizes | `--md-icon-*` (`extra-small`, `small`, `medium`, `large`) | Via `Icon`'s `size`. |
| Shape | `--md-shape-*` (`none`, `extra-small` 4px, `small` 8px, `medium` 12px, `large` 16px, `extra-large` 28px, `full`) | Every border radius. |
| Spacing | `--md-space-*` (`4`, `6`, `8`, `12`, `16`, `24`, `28`, `32`) | Every margin, padding, gap and inset. See the naming rule below. |
| Content layout | `--md-layout-content-max`, `--md-layout-full`, `--md-layout-center`, `--md-layout-page-tap-zone`, `--md-layout-answer-*`, `--md-layout-reader-min`, `--md-layout-details-width`, `--md-layout-drawer-width`, `--md-layout-image-height`, `--md-layout-image-full-height` | Maximum readable content width, full-width and centered layout values, and the e-ink edge tap-zone inset; answer-section viewport cap, the sample-table cap, and the desktop drawer width. |
| Fixed card geometry | `--md-container-card-*`, `--md-reader-card-minimized` | Preferred width, row heights, insets, touch target and data type scale, and the greatest width of the minimized reader card. |
| List layout | `--md-layout-list-table-min`, `--md-layout-list-table-compact-min`, `--md-layout-list-table-min-height`, `--md-layout-details-min-height` | Minimum table allocation beside docked details, in full and compact list layouts; under a bottom details pane, the table's minimum height (a header and five rows) and the pane's own minimum height. |
| Resource charts | `--md-chart-height`, `--md-chart-stroke` | Compact resource-history plot height and non-scaling stroke thickness, with ordinary surface text/outline roles rather than a new categorical palette. |
| Marks | `--md-badge-dot-size`, `--md-activity-led-size`, `--md-logo-size`, `--md-pill-height` | The state dot on a `MenuButton` (also the container filter's active-filter dot), the session activity LED, the title-bar logo image and the height of `SessionPill` and `AgentPill`. |
| Agent states | `--md-agent-*` (`waiting`, `busy`, `shell`, `idle`, `error`) | The terminal dashboard's agent glyph hues (yellow, green, cyan, dim, red) for `SessionPill` and `AgentPill`. Black in the e-ink theme, where the glyph shape carries the state. |
| Prompt cache | `--md-cache-cooling`, `--md-cache-cold` | `SessionPill`'s cache markers and the container details' cache line: amber ⧗ cooling, dim blue ❄ cold. Black in e-ink, where the glyph shape carries the state. |
| Mount TTL | `--md-mount-*` (`short`, `hour`, `hours`, `long`, `unbounded`) | Attached mount letters on a card, the terminal MOUNT column's hues by time left: cyan under 15 min, green under 1 h, yellow under 4 h, orange longer, red with no expiry. Black in e-ink, where the underline carries the level (dotted short, dashed hour, solid hours, wavy long, double unbounded; an off letter is plain grey, never struck through); the tooltip carries the time. |
| Hit targets | `--md-target-min`, `--md-target-row`, `--md-target-inline-header` | `min` 44px: the smallest any control may be. `row` 48px with a fine pointer, 56px with a coarse one. `inline-header` is an 18px exception for the table header menu on fine pointers only. |
| Header drag | `--md-column-drag-opacity`, `--md-column-drop-width` | The dragged column fades and a 3px primary drop marker shows its insertion point. |
| Layers | `--md-layer-*` (bottom to top: `raised`, `sticky`, `panel` (the session bottom panel), `scrim`, `dialog`, `popover`) | Every z-index. A menu or select opened from a dialog sits above it. |
| State layers | `--md-state-*` (`hover-opacity`, `pressed-opacity`) | Through `ui-state-layer`; zero in e-ink. |
| Emphasis | `--md-type-emphasis-weight` | Strong weight for meaningful supporting status, such as recent activity; owned by `StatusChip`'s `emphasis` prop. |
| Context | `--md-context-opacity` | Reduced visual prominence for supporting context rather than primary results. `ListRow`'s `context` prop owns this treatment; e-ink keeps full black ink and uses a dashed hairline instead of grey. |
| Disabled | `--md-disabled-*` (`content-opacity`, `container-opacity`) | Material 3 fading; none in e-ink (no greys). |
| Card targets | `--md-card-outline-active`, `--md-card-target-active`, `--md-on-card-target-active`, `--md-card-target-edge` | The faint outline of the card in use, and the fill, content and edge of its active cell. E-ink replaces the fill with a black edge; forced colours use the system highlight. All are drawn inside the box, so nothing moves. |
| Focus ring | `--md-focus-ring-*` (`width`, `offset`) | Through `ui-focus-ring`; kept in every theme. |
| Toast geometry | `--md-toast-*` | Width and border widths for ordinary, running, question and failed action feedback. |
| Motion | `--md-motion-*` (`duration`, `sheet-duration`, `activity-pulse`, `easing`) | State transitions: 150ms; drawer entry and scrim fade: 280ms with emphasized easing. Both durations are 0ms in the e-ink profile and under reduced motion. The activity LED has a 1.6s pulse only while working and motion is allowed. |
| Menu elevation | `--md-elevation-level-2` | Shared menu/select/preferences surface shadow; none in the e-ink theme. The e-ink profile drops shadows and adds a hairline too. Desktop drawers share this elevation; other surfaces draw no shadow. |
| Switch geometry | `--md-switch-*` (`track-width`, `track-height`, `handle-inset`) | `Switch` only. |

Only `--md-*` design tokens are supported; the migration aliases have been
removed. `tokens.test.ts` rejects legacy declarations and references anywhere
in the app sources. App metrics at the end of `tokens.css`
(`--title-bar-height`, `--safe-area-bottom`, …) are layout values set by code,
not design tokens. Generated syntax highlighting uses semantic colour roles under `.highlight`, including the file source container. Names, attributes, operators and punctuation are mapped as well as keywords, strings and numbers; e-ink uses bold keywords and italic comments and strings. File source, transcript code and command output use `--font-size-code`.

### Spacing naming rule

A spacing token is named by its px size at the default 16px root:
`--md-space-4` 0.25rem, `--md-space-6` 0.375rem, `--md-space-8` 0.5rem, `--md-space-12` 0.75rem,
`--md-space-16` 1rem, `--md-space-24` 1.5rem, `--md-space-28` 1.75rem (the page gutter), `--md-space-32` 2rem. Choose by
value, never by index. `tokens.test.ts` fails on any `--md-*` name the sources
use that `tokens.css` does not define.

## Themes and the e-ink display profile

The E-ink mode setting switches the e-ink theme and display profile together;
turning it off restores the previous theme. The theme sets colours and the
display profile sets behaviour. An e-ink page is paper-coloured
to the bottom of the viewport: a rule that paints the root must be scoped to
the element it means, never a bare `:global([data-…])`.

The e-ink theme is black on white: no greys for text, no tints, no state
layers, black `--md-hairline` borders, underlined links. Shape, type, spacing and hit targets
carry over unchanged. The e-ink theme ignores the warm palette. The e-ink profile never animates (`--md-motion-duration` is
0ms), turns pages instead of scrolling, and has no dimming backdrops: the
overlay primitives drop the scrim and draw a hairline border instead. No
component draws a shadow in the e-ink theme or profile. Menu-family surfaces
and desktop drawers use the shared level-2 elevation in light/dark. Under
`prefers-reduced-motion` nothing moves either; `base.css` stops every transition.

### Chrome and pagination

- Place `TitleBar` outside a view's constrained `.page` content: its surface and
  hairline span the viewport and meet the top (or the update banner), while
  the primitive owns its content inset. E-ink tap-zone insets apply to `.page`,
  never the body or header.
- The transcript reader places a down-arrow follow indicator in the title bar: quiet while following, tonal when paused or away or messages are unseen or held, with a count badge. It jumps to the end and applies held entries. Never float separate jump controls over transcript text. The title bar is always visible; there is no hide-title preference.
- `SessionContainerCard` floats at the upper right between the reader header and
  composer, without reserving transcript width. It starts expanded on larger
  layouts and minimized on phones; the browser remembers each layout's choice.
  The reader card surface opens the session chooser without taking over inner links.
  Every part supports dragging after deliberate movement, preceded by
  a hold on touch, and a drag never activates the part; ordinary pans still scroll.
  One click on **Minimize card** leaves the name, the agents' states (`AgentPill` `brief`)
  and the menu trigger, at most `--md-reader-card-minimized` wide; one click on the name restores
  the card. The menu offers both too.
  The preferred
  position is browser-local per screen class; bounds respond to the header and
  composer without rewriting it. The shared menu appends a local Reset card
  position action. Idle opacity defaults to 85% and is a browser setting, overridden by hover,
  focus, dragging, an open menu, e-ink or forced colours. Readers use the
  title-bar container actions button when the card is turned off or there is
  no room for its controls above the composer. The Reader gallery shows both
  card forms, including a translucent minimized sample.
- Action state has no title-bar control of its own, never a worded chip or
  count badge: phone title bars cannot spare the width. The ⋮ Quick settings
  trigger (`MenuButton`) carries it as a running ring and an unread-severity
  dot, with the counts in its accessible name; an empty queue marks nothing.
  A pending question with no entry yet still counts as a waiting question.
- The front page supplies `ContainerFilter` in the title bar's default slot:
  a labelled icon-and-word menu using the same browser preference as the View
  controls in QuickSettings. Other pages leave that slot empty. Container-scoped views also offer a borderless, fully rounded container actions icon button between the follow control and QuickSettings, matching its neighbours; it stays disabled in place until the container and its actions resolve, and hides its chevron on phones. Its menu starts with the container's card and has the container action tree. The menu begins with theme, scale and Settings controls, then the compact quota rows without a heading, then the notifications (`QuickNotifications`): there is no separate notification panel and no container card. The shortcuts, quota and the Notifications heading (with a delete-sweep icon button named Dismiss all (N), N counting the active rows with an ×) stay pinned; only the notification list scrolls (the menu's root level is a flex column bounding it). Rows sit under small subheadings, Needs you (questions, waiting agents, unacknowledged failures, the refusal), Running and Recent, with empty groups omitted, and a collapsed Archive disclosure with Clear archive last. No filter chips. `Dashboard.notificationListOpen` means this menu open at its notifications; every former panel entry point opens it there and focus lands in the notifications. Clicking a row runs its primary Answer/Open/Log action; Stop asks first; failed jobs use their server-owned log and clear items. Dismiss all and Clear archive keep focus in the heading when their control disappears. Done, cancelled and message entries do not count or colour the badge. The Notification rows gallery shares the real `NotificationArchive` and `NotificationRowControls` components. Container actions belong to breadcrumb and card menus, not the quick settings surface. Card menus in the grid omit ancestors; those of cards elsewhere, also inside a menu, retain them. Settings, Lock now (only with a configured lock) and Keyboard shortcuts belong to Global. In the transcript reader, Quick settings has a Session submenu between the quota and notifications. It renders the server's ordered actions: Restart session, Restart as…, Close session…, Jump to…, Jump to end, and Recent sessions. Recent sessions lists all other live sessions with a transcript, newest browser-local open first and then by activity for sessions not yet opened. Each menu row shows an accessible state dot, the session title and the container short name. The session breadcrumb dispatches Close through confirmation and offers New session for the default and alternate agents, and menu titles clamp to two lines with complete tooltips. Both restart actions confirm through the command prompt channel. Restart as… chooses runner and conversation mode before confirming; the reader follows the resulting session. The container actions target the current session when reading a session in that container; otherwise the CLI resolves or prompts for the session. `SubmenuLevels` and
  `useSubmenus` share navigation between dropdowns, breadcrumb popups and quick
  settings. At 48rem or wider with a fine pointer, a flyout opens beside its
  parent (left if needed), aligned to the opening row where height permits.
  Narrow or coarse-pointer screens, and paths without side room, replace the
  contents with a Back control showing the path. Click, Enter and ArrowRight
  open a submenu. Hover highlights without moving keyboard focus or changing
  levels. ArrowUp and ArrowDown wrap through the visible controls on the
  focused panel. ArrowLeft and Escape back out one level, restoring focus to
  the originating row; root Escape and an outside click dismiss the shell.
  A card submenu uses the whole non-interactive card body, while its links and
  controls keep their own activation. Normal menus scroll; quick
  settings retains measured whole-row pagination in the e-ink profile, with
  Back available on every in-place page. The Overlays gallery shows adaptive
  menus and a forced in-place sample. Quick settings starts with icon controls
  for theme, interface scale and Settings, then compact quota and notifications.
  Content width lives only in Settings. Jump to also opens from the session
  breadcrumb; Recent sessions opens within that breadcrumb using the same
  ordered rows as Quick settings. The Breadcrumb popups gallery shows it.
  E-ink remains selectable only in Settings.
  Interface scale applies across UI type, spacing,
  icons and controls. Existing font-size settings layer on top, and text inputs remain
  at least 16px on coarse pointers. These are browser preferences, not YAML config
  fields.
- Container-card context ancestors keep normal prominence. Use the card's tree
  connectors and nesting, plus the e-ink context hairline, rather than `ListRow`'s
  dimmed `context` treatment. Web family groups use a header and equal-width grid
  of same-size cards, with no tree glyphs in names; the terminal dashboard retains
  its tree markers. Filtered front pages omit repositories without visible
  containers and show one quiet/stopped aggregate footer with Show all. An empty
  repository with server-offered actions retains its heading so New container
  remains reachable. Repository heading menus reuse `Menu` + `IconButton` with
  server-owned ids and sections (through `actionMenuEntries`), in both the front page and repository view; no new primitive.
  The logo popup starts with Dashboard (current on the front page), then the
  server-owned Settings and Actions groups and Help, and finally all repositories
  under a Repositories heading in activity order (current marked).
  Global config remains an unavailable terminal-only leaf. Notifications belongs
  to the three-dot summary, not the logo. Repository popups use the same
  Repositories heading style. Global
  Accounts opens a read-only state-service query view using `ListRow`, with visible
  repository/container usage, credential groups and observed quota/rate-limit errors
  (unknown is never reported as unused quota). Container Egress opens a `Dialog`
  drawer of scoped `ListRow` rules: repository rows are read-only, container Remove
  and network-unlocked Add use server-owned opaque action ids. Launching a mutation
  closes the drawer so the command's own question can take attention; no web form
  duplicates its prompt. Disconnect/scope changes clear stale rows and display the
  query's refusal or failure reason. Both views offer an explicit refresh.
  Repository pages retain local quiet-container expansion. Preserve surviving cards' order
  across snapshot updates. At 48rem
  (`--md-layout-content-max`; media queries repeat its value because `var()` is
  unavailable there), independent cards use two columns. Family groups span the
  grid and contain normal-size cards. Tree rows remain full-width so connectors do
  not cross columns.
- Container cards have no preferences. The **Container details panel** field
  selection is shared by every web user and device on the server, unlike the browser-local
  display settings. The server supplies field names, labels, defaults and fixed
  order. A null list uses defaults, while an empty list deliberately hides all
  selectable fields. Saved selections record the vocabulary they have seen:
  unseen fields receive their default, while seen fields keep the user's
  choice. Legacy selections have seen only the pre-usage vocabulary. A card
  always shows the same fields in the same places; an absent PR and an empty
  inbox or outbox leave their footer place empty.
- Claude usage shares the volatile ten-minute history. Cards show context, with
  fresh tokens in its hint; the timeline is a details panel field only. Keep the fullest session's absolute context and known percentage
  together on cards; details show each main session's figure and meter. Context
  readings use the roles listed for `ContextMeter` and always show their word,
  never colour alone; a card's meter underlines its figure instead and says the word
  on inspection. Agent timelines reuse state colours and labels with gaps
  for absent sessions. Token plots reuse resource chart interaction and time
  handling, with fresh-token and cache-read totals shown separately. No per-card
  queries: compact history stays bounded to 32 samples. Unknown data stays absent.
- Keep every breadcrumb level: root, repo, known container, session, subagent.
  Repository popovers start with Open repository view and repository actions,
  then list all other repositories in activity order under Repositories. There is
  no recent cap or More row.
  In both logo and repository popovers, a repository row opens a submenu
  with Open repository view, its container menu rows in activity order and
  New container…; Back returns to the list. The whole popup scrolls, with no inner
  repository-list scroll. Container popovers start with Open container view and the highlighted current container's menu row. Each row is one button that opens its container submenu with the full card pinned above the actions; the card's body navigates to the container, while its parts keep their own targets. Menu rows use a chevron and do not tint orchestrators.
  Container popovers group the current orchestrator's children, including stopped
  children, under Child containers; a child's available parent appears first under
  Orchestrator. Other containers excludes these cards and the current container.
  Each section retains the selected menu order and uses the same menu rows. Session popovers put actions before siblings.
  Siblings and activity come from shared dashboard state, never frontend
  gathering. Open each breadcrumb popover with its own trigger; Quick settings
  does not bind digits to breadcrumb navigation.
  Container labels use the server's `short_name`, qualified as `repo/short` on cross-repository surfaces when the label is not unique across visible repositories; routes and action
  identities keep `name`, available in the title tooltip and details metadata.
  Use the session summary's optional `container`, not a guessed route/name.
  Repository, container and session crumbs use folder, deployed-code and chat icons.
  Below the breadcrumb container's 26rem threshold, repository and session labels
  are visually hidden but remain accessible; the container keeps its short name.
  This applies to fallback links as well as popup triggers, while file-path crumbs
  remain text. Elsewhere labels share shrinking space with ellipsis. The current title stays bold and body-sized; tooltip and
  accessible name retain the complete prompt (the tooltip also retains session
  metadata). Container-card phase StatusChips are icon-only, with state words
  in its tooltip and accessible name; status chips elsewhere keep their words.
- Notification rows end in `NotificationRowControls` (`components/`, built from `Menu` and `IconButton`, no new primitive): Stop whenever the row can be stopped, an icon-only directly actionable button with a tooltip and accessible action name when there is one other action, a three-dot menu when there are several, and a × whenever the row can be dismissed: at most three buttons. Only running work omits × (it has Stop); a row already in the archive with nothing left to remove omits it too; a row without actions omits the action control. Neither reserves an empty slot: the remaining controls sit at the card's right edge. Full-card activation is named for its action (`Answer: …` for a question, `Open: …` for a session), with trailing controls outside that button. Removing finished work is optimistic (the store's pending-dismiss set hides the row at once and restores it with an error on refusal); archiving a question, a waiting agent or a failure goes through the state service, and the row moves to the archive when it publishes. The Notification rows gallery group shows the combinations.
- Menu, Select and preferences use extra-small corners, level-2 elevation and
  8px list padding; rows share padded `--md-target-row` geometry. Preferences
  remain a dialog because they contain form controls, not menu actions.
- Desktop drawers use medium (12px) inner corners, an outline-variant open-edge
  border and level-2 elevation, slide from their edge over 280ms and fade the
  scrim. E-ink uses a hairline and no shadow. Mobile drawers remain unchanged
  bottom sheets with large corners. Dismissal stays immediate:
  the history-driven reader closes and restores focus without an exit delay.
- List pagination is a centred flex row with `--md-space-16` gaps: back/forward
  tonal `IconButton`s, a live `Page N of M` counter between, and descriptive
  Previous/Next accessible labels and disabled states. The Pagination gallery
  group is the reference. E-ink `PageNav` uses margin taps and keyboard shortcuts
  without side or bar controls. With page-step fraction `s` below 100%, two
  quiet hairlines stay fixed at `(1 - s)` and `s` of the readable area (below the
  title and above the composer or device safe area). At 50% they merge into one line;
  at 100% neither is drawn. PageDown brings text at the lower line to the readable
  top; PageUp brings text at the upper line to the readable bottom. Both directions
  use the same integer-pixel step, and the guides use that rounded distance too.
  The merged 50% line stays at the exact midpoint, within one device pixel of
  either rounded turn destination on odd or fractional readable heights.
  They remain visible through turns, jumps and manual scrolling; the last turn
  stops at the readable content end. The reader's title bar shows a page counter at
  viewport widths of at least 600px; activating it opens Jump to. The menu keeps
  Jump to available at every width. QuickSettings keeps its own page turner only on the e-ink display profile; normal menus scroll. The page indicator and Jump shortcut open the quick menu directly at its Jump to view, not a separate dialog.

### Scoping convention

Custom properties inherit from the nearest `[data-theme]` / `[data-profile]`
element, so a gallery panel shows its own theme and profile whatever the
page's. Therefore:

1. Express a theme or profile difference as a token in `tokens.css` first.
2. Failing that, scope the rule without `:root`:
   `[data-profile="eink"] .x { … }` or `[data-theme="eink"] .x { … }`.
3. Never write `:root[data-…] .x`. No gallery panel can scope it, and a root
   e-ink rule leaks into the normal-profile panels.

`:root` is only for once-per-page things (body padding, page controls). The
e2e test `test_gallery_panels_follow_their_own_theme_and_profile_not_the_page`
checks the gallery under light/normal, e-ink/e-ink and dark/e-ink pages.

## Adding or changing a primitive

1. **Tokens only.** Write the component in `src/components/ui/` with values
   from `tokens.css`. If the design needs a value no token has, add a
   design-scale token to `tokens.css` (with its light, dark and e-ink values
   where it differs), not a one-off value or a private custom property:
   Stylelint rejects a custom property that introduces raw numbers outside
   `tokens.css`. Keep `tokens.css` to design-scale values; component geometry
   stays in the component. Behaviour from Reka UI is imported only here.
   Icons take `currentColor`; a new icon is added to `material-symbols/paths.ts`
   and the table in `material-symbols/NOTICE.md`.
2. **Gallery entry.** Show every variant and state in a `.group` with a
   `.group-title` in `src/views/GalleryView.vue`, inside the per-panel loop, so
   it renders under every theme and profile. Document a new prop or variant
   (e.g. `Dialog`'s `fixed`, a `Menu` row's `hint`, `StatusChip`'s `action`) in
   the component table above in the same change.
3. **Vitest.** Test through the component's public surface (props, slots,
   events, roles and accessible names) with Vue Test Utils (`mount`), beside the
   existing ones (`primitives.test.ts`, `overlays.test.ts`, `status.test.ts`).
   Add browser behaviour that jsdom cannot show (real layout, focus, portals)
   to `tests_e2e/`.
4. **Snapshots.** Regenerate the gallery references and review the PNG diff
   before committing it with the change:

   ```bash
   make web-e2e-snapshots   # rewrites only the groups that changed
   make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py  # verify, no update
   ```

   Details, budgets and failure evidence: "Gallery screenshot references" in
   `tests_e2e/README.md`. Do not loosen the budgets to accept a change.

## Running the checks

```bash
make web-test                         # npm ci, Stylelint, then Vitest
cd frontend && npm run lint:styles    # Stylelint alone
cd frontend && npm test               # Vitest alone
cd frontend && npm test -- src/x.test.ts  # one file
make web-e2e E2E_FILES="tests_e2e/test_x.py"  # build, then the e2e files your change touches
make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py  # snapshots, for visual changes
make web-e2e                          # the everyday tier (once per batch of merged work)
make web-e2e-full                     # every e2e test (CI; releases with web changes)
```

Stylelint checks the entire browser app, including generated syntax
highlighting, without a file exception list. Only token declarations in
`tokens.css` may define raw design values. Never exempt a file to get past the
linter. The rule itself is `stylelint/design-tokens.mjs`.

## Mockups

Mockups made in design sessions (visual companion, artifacts) use the real
token names from `tokens.css` and the real `ui-` class names, not invented
ones, and copy the token values instead of approximating them. A mockup's
look then reaches the implementer through names the code already has; a look
that lives only in mockup CSS is lost.
