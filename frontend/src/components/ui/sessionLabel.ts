// How a session's state reads in one line: tooltips, accessible names and menus.
import type {CacheState} from "../../protocol"
import {agentStatus, compactAge, exactAge} from "./status"

export interface SessionLike {
    agent?: string
    state: string
    activity_age_seconds: number | null
    cache_state?: CacheState | null
    cache_age_seconds?: number | null
}

/** "Prompt cache cold, last model call 6m 2s ago"; undefined while the cache is warm or unknown. */
export function cacheSentence({cache_state: cache, cache_age_seconds: age}: Pick<SessionLike, "cache_state" | "cache_age_seconds">): string | undefined {
    return cache === "cooling" || cache === "cold" ? `Prompt cache ${cache}${age == null ? "" : `, last model call ${exactAge(age)} ago`}` : undefined
}

/**
 * One session as the pill's tooltip words it: "agent: state, age", then a
 * cooling or cold prompt cache with the exact time since the last model call.
 */
export function sessionLabel(session: SessionLike): string {
    const age = session.activity_age_seconds == null ? null : compactAge(session.activity_age_seconds)
    const cache = cacheSentence(session)
    return `${session.agent ? `${session.agent}: ` : ""}${agentStatus(session.state)!.label}${age ? `, ${age}` : ""}${cache ? `; ${cache[0]!.toLowerCase()}${cache.slice(1)}` : ""}`
}

/** Every session, one per line. */
export function sessionsTooltip(sessions: readonly SessionLike[]): string {
    return sessions.map(sessionLabel).join("\n")
}
