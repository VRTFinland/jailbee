import type {RouteLocationRaw} from "vue-router"
import type {CardSession, ContainerCardData} from "../../../protocol"
import {sessionLabel} from "../sessionLabel"

export type {CardSession} from "../../../protocol"

/** Where the card's surface and its agent pill lead: always the same place. */
export type CardDestination =
    | {kind: "session"; key: string; to: RouteLocationRaw}
    | {kind: "container"; key: string; to: RouteLocationRaw}
    | {kind: "chooser"; key: string; to?: undefined}

/** Why the session's transcript cannot be opened, or undefined when it can. */
export function sessionRefusal(prefix: string | undefined, session: CardSession): string | undefined {
    if (session.identity === "ambiguous") return "This session is live in several containers, so it cannot be opened from here"
    if (session.identity !== "unique" || !session.session_id) return "The agent has not reported this session's id, so it cannot be opened"
    return prefix ? undefined : "The session's repository is unknown, so it cannot be opened"
}

/** The session's page, or undefined when it cannot be addressed without guessing. */
export function sessionRoute(prefix: string | undefined, session: CardSession | undefined): RouteLocationRaw | undefined {
    return session && !sessionRefusal(prefix, session)
        ? {name: "session", params: {prefix, agent: session.agent, sessionId: session.session_id!}} : undefined
}

/** One session keeps its key across updates; sessions without an id are told apart by order only. */
export function sessionKeys(sessions: readonly CardSession[]): string[] {
    const seen = new Map<string, number>()
    return sessions.map(session => {
        const name = JSON.stringify([session.agent, session.session_id ?? null])
        const count = seen.get(name) ?? 0
        seen.set(name, count + 1)
        return `${name}#${count}`
    })
}

/**
 * One live session opens itself, several open the chooser, none leads to the
 * container. In the reader even one session opens the chooser, and so does a
 * session that cannot be opened: the chooser says why.
 */
export function cardDestination(sessions: readonly CardSession[], prefix: string | undefined, container: RouteLocationRaw, reader: boolean): CardDestination {
    if (!sessions.length) return {kind: "container", key: "container", to: container}
    const to = sessions.length === 1 && !reader ? sessionRoute(prefix, sessions[0]) : undefined
    return to ? {kind: "session", key: `session ${sessionKeys(sessions)[0]}`, to} : {kind: "chooser", key: "chooser"}
}

/** "claude: working, 2m": the time is how long the state has lasted. */
export function stateLabel(session: CardSession): string {
    return sessionLabel({agent: session.agent, state: session.state, activity_age_seconds: session.state_age_seconds ?? null})
}

/** The session behind the card's context reading, when exactly one has the same figures. */
export function contextSession(card: ContainerCardData | undefined): CardSession | undefined {
    const context = card?.context
    const matches = context ? card.sessions.filter(({context: own}) => own
        && own.context_tokens === context.context_tokens && own.context_window === context.context_window) : []
    return matches.length === 1 ? matches[0] : undefined
}

/** The session behind the card's token total, which sums every Claude session: known only when there is one. */
export function tokenSession(card: ContainerCardData | undefined): CardSession | undefined {
    const sessions = card?.sessions.filter(session => session.agent === "claude") ?? []
    return sessions.length === 1 ? sessions[0] : undefined
}
