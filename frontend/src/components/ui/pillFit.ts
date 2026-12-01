// How many session pills a card's title row keeps (#200): the most urgent
// stay, the rest fold into a "+N" chip. Pure arithmetic over measured widths,
// so the thresholds are testable without a layout engine.
import type {CacheState} from "../../protocol"
import {agentStatus, compactAge, exactAge} from "./status"
import {CARD_PHONE_QUERY} from "./breakpoints"

/** A card narrower than this always shows one pill plus "+N". */
export const NARROW_CARD_PX = 300
/** The front page's phone breakpoint: there a card always shows one pill plus "+N". */
export const PHONE_QUERY = CARD_PHONE_QUERY

/** Whether a card of `width` px folds to one pill: narrow, or on a phone. */
export function narrowCard(width: number): boolean {
    return width < NARROW_CARD_PX || (typeof window.matchMedia === "function" && window.matchMedia(PHONE_QUERY).matches)
}

/**
 * The number of leading pills (most urgent first) to show. `budget` is the
 * width the pills and the chip may take together, `chip` the chip's width.
 * At least one pill stays when there is any; a narrow card shows exactly one.
 */
export function fitPills(input: {widths: readonly number[]; gap: number; chip: number; budget: number; narrow: boolean}): number {
    const {widths, gap, chip, budget, narrow} = input
    if (widths.length === 0) return 0
    if (narrow) return 1
    let used = 0
    let best = 1
    for (let count = 1; count <= widths.length; count++) {
        used += widths[count - 1] + (count > 1 ? gap : 0)
        const total = count < widths.length ? used + gap + chip : used
        if (total <= budget) best = count
    }
    return best
}

export interface SessionLike {
    agent?: string
    state: string
    activity_age_seconds: number | null
    cache_state?: CacheState | null
    cache_age_seconds?: number | null
}

/**
 * One session as the pill's tooltip words it: "agent: state, age", then a
 * cooling or cold prompt cache with the exact time since the last model call.
 */
export function sessionLabel(session: SessionLike): string {
    const age = session.activity_age_seconds == null ? null : compactAge(session.activity_age_seconds)
    const cache = session.cache_state === "cooling" || session.cache_state === "cold"
        ? `; prompt cache ${session.cache_state}${session.cache_age_seconds == null ? "" : `, last model call ${exactAge(session.cache_age_seconds)} ago`}`
        : ""
    return `${session.agent ? `${session.agent}: ` : ""}${agentStatus(session.state)!.label}${age ? `, ${age}` : ""}${cache}`
}

/** The "+N" chip's tooltip: every session, one per line. */
export function sessionsTooltip(sessions: readonly SessionLike[]): string {
    return sessions.map(sessionLabel).join("\n")
}
