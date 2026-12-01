// One mapping from a container row's wire values to status chips (#167): the
// Incus state ("Running", "Frozen", "Stopped"), the dashboard core's row phase
// (booting, autostart, job, failed) and the agent state (`URGENCY`, with
// `error:<kind>`). `status-vocabulary.json` lists those values and is kept
// equal to the core's by tests/test_web_status_vocabulary.py. A value this
// mapping does not know becomes a neutral chip with its raw text.
import type {ContainerRow} from "../../protocol"
import type {StatusName} from "./StatusChip.vue"
import vocabulary from "./status-vocabulary.json"

export interface Status {
    status: StatusName | "unknown"
    label: string
    emphasis?: boolean
}

const STATES: Record<string, StatusName> = {Running: "running", Frozen: "frozen", Stopped: "stopped"}
const PHASES: Record<string, StatusName> = {booting: "booting", autostart: "autostart", job: "job", failed: "failed"}
const AGENTS: Record<string, {status: StatusName; label: string}> = {
    waiting: {status: "waiting", label: "waiting for you"},
    busy: {status: "busy", label: "working"},
    shell: {status: "shell", label: "shell"},
    idle: {status: "idle", label: "idle"},
}
const ERROR_PREFIX = "error:"

/** The container's chip: its row phase if it has one, else its Incus state. */
export function containerStatus(row: Pick<ContainerRow, "state" | "phase">): Status {
    if (row.phase !== null) {
        return Object.hasOwn(PHASES, row.phase)
            ? {status: PHASES[row.phase], label: row.phase}
            : {status: "unknown", label: row.phase}
    }
    return Object.hasOwn(STATES, row.state)
        ? {status: STATES[row.state], label: row.state.toLowerCase()}
        : {status: "unknown", label: row.state}
}

/** The agent's chip, or null without an agent. `error:<kind>` words its kind. */
export function agentStatus(agent: string | null): Status | null {
    if (agent === null) return null
    if (agent.startsWith(ERROR_PREFIX)) {
        return {status: "error", label: `API error: ${agent.slice(ERROR_PREFIX.length)}`}
    }
    return Object.hasOwn(AGENTS, agent) ? {...AGENTS[agent]} : {status: "unknown", label: agent}
}

/** Cards and page summaries share waiting-first precedence across live sessions. */
export function cardStatus(row: Pick<ContainerRow, 'agent' | 'card' | 'state' | 'phase'>): Status {
    const candidates = [agentStatus(row.agent), ...(row.card?.sessions ?? []).map(session => agentStatus(session.state))]
        .filter((state): state is Status => state !== null)
    for (const name of ['waiting', 'error', 'busy', 'shell', 'idle', 'unknown']) {
        const state = candidates.find(candidate => candidate.status === name)
        if (state) return state
    }
    return containerStatus(row)
}

/** A session is marked only while live; reuse the running icon and tonal pair. */
export function sessionStatus(session: {live: boolean}): Status | null {
    return session.live ? {status: "running", label: "live"} : null
}

/** A row's chips: the container's, then the agent's when there is one. */
export function rowStatuses(row: Pick<ContainerRow, "state" | "phase" | "agent">): Status[] {
    const agent = agentStatus(row.agent)
    return agent ? [containerStatus(row), agent] : [containerStatus(row)]
}

/** The terminal dashboard's AGENT marks (`lifecycle._AGENT_GLYPHS`) per agent status. */
const GLYPHS: Partial<Record<Status["status"], string>> = {waiting: "◆", busy: "●", shell: "◐", idle: "○", error: "✖"}
export function sessionGlyph(status: Status["status"]): string {
    return GLYPHS[status] ?? "?"
}

/** A coarse age, like the terminal dashboard's: 42s, 5m, 3h, 2d. */
export function compactAge(seconds: number): string {
    const s = Math.max(0, seconds)
    return s < 60 ? `${Math.floor(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`
}

/** Whole seconds (never negative) split into days, hours and minutes within them. */
export function durationParts(seconds: number): {s: number; d: number; h: number; m: number} {
    const s = Math.max(0, Math.floor(seconds))
    return {s, d: Math.floor(s / 86400), h: Math.floor(s / 3600) % 24, m: Math.floor(s / 60) % 60}
}

/** An exact age for a tooltip: 45s, 4m 12s, 1h 3m, 2d 5h. */
export function exactAge(seconds: number): string {
    const {s, d, h, m} = durationParts(seconds)
    return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m ${s % 60}s` : `${s}s`
}

/**
 * Sessions most urgent first, as the core's `rank_key`: the agent states in
 * `URGENCY` order (the vocabulary's `agents`), unknown states last; among
 * equal waiting states the longest wait first, among any other the latest
 * change first, undated last. Returns a new array.
 */
export function sortSessions<T extends {state: string; activity_age_seconds: number | null}>(sessions: readonly T[]): T[] {
    const rank = (state: string) => {
        const index = vocabulary.agents.indexOf(state.startsWith(ERROR_PREFIX) ? "error" : state)
        return index < 0 ? vocabulary.agents.length : index
    }
    const key = (session: T): [number, number, number] => {
        const age = session.activity_age_seconds
        if (age === null) return [rank(session.state), 1, 0]
        return [rank(session.state), 0, session.state === "waiting" ? -age : age]
    }
    return [...sessions].sort((a, b) => {
        const [x, y] = [key(a), key(b)]
        return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]
    })
}
