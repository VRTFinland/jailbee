// Protocol builders for component tests, mirroring `tests/web_fakes.py`.
//
// Defaults are what the real server sends for the Python builders' defaults:
// `test-builders.test.ts` compares them with `test-data/protocol-samples.json`,
// which `tests/web_samples.py` records from the server. Only the fields a test
// names differ from the server's output.
import type {
    ActionEntry,
    ActionMenuItem,
    ActionMenus,
    CardGit,
    ChatAvailability,
    ContainerCardData,
    ContainerRow,
    FrontPage,
    FrontPageView,
    PendingCommandQuestion,
    RenderedAssistant,
    RenderedEntry,
    RenderedSubagent,
    RenderedThinking,
    RenderedToolCall,
    RenderedToolResult,
    RenderedUser,
    RepoRow,
    TranscriptView,
} from "./protocol"
import {PROTOCOL_VERSION} from "./protocol"
import samples from "./test-data/protocol-samples.json"

/** `tests.web_fakes.START`: the fake clock's time and every snapshot's `gathered_at`. */
export const START = "2026-11-21T12:00:00Z"

type CardOverrides = Partial<Omit<ContainerCardData, "git">> & {git?: Partial<CardGit>}
export type ContainerOverrides = Partial<Omit<ContainerRow, "card">> & {card?: CardOverrides}

const EMPTY_DASH_COLUMNS = new Set(["base", "mem_used", "mem_pct", "cpu", "agent_compact", "wt", "sync", "conflict"])
const STATE_GLYPH: Record<string, string> = {Running: "▶", Stopped: "■"}

/** A front-page row as `front_page_view` renders `web_fakes.container(name, repo)`. */
export function container(name: string, repo = "alpha", overrides: ContainerOverrides = {}): ContainerRow {
    const {card, ...row} = overrides
    const state = row.state ?? "Running"
    const short = name.startsWith(`${repo}-`) ? name.slice(repo.length + 1) : name
    return {
        agent: null,
        agent_recent_idle: null,
        cells: samples.front_pages.none.columns.map(({name}) => {
            if (name === "name") return short
            if (name === "mode") return "cln"
            if (name === "state") return STATE_GLYPH[state] ?? state
            return EMPTY_DASH_COLUMNS.has(name) ? "—" : ""
        }),
        child: null,
        child_count: 0,
        active_child_count: 0,
        waiting_child_count: 0,
        error_child_count: 0,
        unknown_child_count: 0,
        child_states: {},
        create_phase: null,
        job: null,
        depth: 0,
        name,
        short_name: short,
        orchestrator: false,
        phase: null,
        new_session: null,
        state,
        actions_key: JSON.stringify([true, state, null, "strict", "clone", 0, 0, null, null, null]),
        ...row,
        card: {
            cache_read_tokens: null,
            context: null,
            context_session: null,
            conflicts_known: false,
            cpu: {limit_cores: null, load_level: "ok", percent: null},
            exceptions: {egress: [], loose: false, loose_seconds_left: null, mounts: [], egress_known: true, loose_expiry_known: true, mounts_known: true, mounts_access: state === "Running" ? "live" : "configured"},
            fresh_tokens: null,
            latest_session: null,
            history: [{agent_state: null, at: START, cpu_percent: null, fresh_token_delta: null, fresh_tokens: null, memory_bytes: null}],
            inbox_unread: 0,
            outbox_pending: 0,
            memory: {limit_bytes: null, load_level: "ok", used_bytes: null},
            network: "strict",
            pr: null,
            sessions: [],
            sessions_known: true,
            warnings: [],
            ...card,
            git: {ahead: null, applicable: true, behind: null, diff: null, fallback: false, ref_label: null, target: null, target_missing: false, wt: null, ...card?.git},
        },
    }
}

/** `web_fakes.repo_group(prefix, *containers)`. */
export function repoGroup(prefix: string, ...containers: ContainerRow[]): RepoRow {
    return {containers, prefix}
}

/**
 * `web_fakes.snapshot_of(*groups)` as the `front_page` message. The filter
 * rows follow the server for agentless containers: Running ones are visible
 * under "running", none under "active".
 */
export function snapshotOf(groups: RepoRow[] = [], {seq = 1, columns, stale = null}: {seq?: number; columns?: FrontPageView["columns"]; /** Why the state is retained. */ stale?: string | null} = {}): FrontPage {
    const rows = groups.flatMap(group => group.containers)
    const filter = (visible: Set<string>) => {
        const hidden = rows.filter(row => !visible.has(row.name))
        return {
            aggregate: {
                hidden_repositories: groups.filter(group => !group.containers.some(row => visible.has(row.name))).length,
                quiet_containers: hidden.length,
                stopped: hidden.filter(row => row.state.toLowerCase() === "stopped").length,
            },
            context: [],
            visible: rows.filter(row => visible.has(row.name)).map(row => row.name),
        }
    }
    const view: FrontPageView = {
        columns: columns ?? samples.front_pages.none.columns,
        filters: {
            active: filter(new Set()),
            running: filter(new Set(rows.filter(row => row.state === "Running").map(row => row.name))),
        },
        gathered_at: START,
        host: null,
        quota: [],
        repos: groups,
        repository_activity_order: groups.map(group => group.prefix).sort(),
        recent_repositories: [],
        recent_containers: {},
        seq,
        stale: stale !== null,
        stale_reason: stale,
    }
    return {type: "front_page", v: PROTOCOL_VERSION, view}
}

// ---- transcripts ----

/** Rendered entry ids are `<record uuid>:<block>`, as for `tests_e2e` `record(n, ...)` (`entry-n`). */
const at = (record: number) => `2026-11-02T10:00:${String(record).padStart(2, "0")}Z`

export function userEntry(record: number, text: string, overrides: Partial<RenderedUser> = {}): RenderedUser {
    return {answers: null, expandable: false, html: `<p>${text}</p>`, id: `entry-${record}:0`, image: null, kind: "user", label: null, message_id: null, meta: false, pasted: null, text, timestamp: at(record), ...overrides}
}

/** An assistant text block; `text` is the raw Markdown the client parses questions from. */
export function assistantEntry(record: number, text: string, overrides: Partial<RenderedAssistant> & {block?: number} = {}): RenderedAssistant {
    const {block = 0, ...rest} = overrides
    return {html: `<p>${text}</p>`, id: `entry-${record}:${block}`, kind: "assistant", message_id: `entry-${record}`, model: "claude-opus-5-5", text, timestamp: at(record), ...rest}
}

export function thinkingEntry(record: number, block = 0, overrides: Partial<RenderedThinking> = {}): RenderedThinking {
    return {id: `entry-${record}:${block}`, kind: "thinking", message_id: `entry-${record}`, model: "claude-opus-5-5", redacted: false, timestamp: at(record), ...overrides}
}

export function toolCallEntry(record: number, block: number, call_id: string, name: string, summary: string, overrides: Partial<RenderedToolCall> = {}): RenderedToolCall {
    return {call_id, description: null, id: `entry-${record}:${block}`, kind: "tool_call", message_id: `entry-${record}`, model: "claude-opus-5-5", name, summary, timestamp: at(record), ...overrides}
}

export function toolResultEntry(record: number, call_id: string, output: string, overrides: Partial<RenderedToolResult> = {}): RenderedToolResult {
    return {call_id, full_length: output.length, html: `<pre class="tool-output">${output}</pre>`, id: `entry-${record}:0`, images: [], is_error: false, kind: "tool_result", message_id: null, timestamp: at(record), truncated: false, ...overrides}
}

export function subagentEntry(record: number, call_id: string, agent_id: string, description: string, overrides: Partial<RenderedSubagent> = {}): RenderedSubagent {
    return {agent_id, agent_type: "general-purpose", call_id, description, id: `entry-${record}:0:agent`, kind: "subagent", message_id: null, timestamp: at(record), ...overrides}
}

export const CHAT_AVAILABLE: ChatAvailability = {available: true, code: "available", message: ""}

/** A tail page holding `entries`, as `GET /api/repos/{prefix}/sessions/{agent}/{id}` answers. */
export function transcriptView(entries: RenderedEntry[], overrides: Partial<TranscriptView> = {}): TranscriptView {
    const prompts = entries.filter((e): e is RenderedUser => e.kind === "user" && !e.meta && !!e.text).map(e => ({id: e.id, text: e.text!}))
    const models = [...new Set(entries.flatMap(e => "model" in e && e.model ? [e.model] : []))]
    return {
        agent: "claude",
        agent_state: null,
        profile: null,
        awaiting_transcript: false,
        chat: {available: false, code: "no_live_session", message: "No live session"},
        entries,
        last_activity: entries.at(-1)?.timestamp ?? null,
        models,
        offset: 0,
        prompts,
        session_id: "33333333-3333-4333-8333-333333333333",
        start: 0,
        title: prompts[0]?.text ?? "Claude session",
        title_is_fallback: true,
        ...overrides,
    }
}

// ---- actions ----

/** One queue entry as `action_state` carries a state-service `ActionEntry`. */
export function actionEntry(entry_id: number, argv: string[], overrides: Partial<ActionEntry> = {}): ActionEntry {
    return {argv, batch_id: null, batch_members: [], dismissable: true, display_command: ['jb', ...argv].join(' '), entry_id, error: null, finished: false, origin: "Phone", output: "", refused: null, started_at: null, state: "running", status: null, target: argv.at(-1) ?? "", transport: "web", timestamp: null, merge_targets: [], request_id: null, ...overrides}
}

/** A pending command question (`ActionQuestion` on the state service). */
export function commandQuestion(entry_id: number, question_id: number, question: string, overrides: Partial<PendingCommandQuestion> = {}): PendingCommandQuestion {
    return {can_answer: true, entry_id, prompt: {id: question_id, kind: "text", options: [], question}, question_id, reason: null, show_now: true, ...overrides}
}

/** An `action_menus` message offering `items` on each named container. */
export function actionMenus(containers: Record<string, ActionMenuItem[]>, overrides: Partial<ActionMenus> = {}): ActionMenus {
    return {containers, disabled: false, type: "action_menus", v: PROTOCOL_VERSION, ...overrides}
}

/** One action menu item as the server sends it; `overrides` adds `icon`, `job_action`, … */
export function menuItem(id: string, label: string, overrides: Partial<ActionMenuItem> = {}): ActionMenuItem {
    return {id, label, section: "", danger: false, ...overrides}
}
