import type {RouteLocationRaw} from "vue-router"
import type {ContainerCardData} from "../../../protocol"

export type CardSession = ContainerCardData["sessions"][number]

/** The session's page, or undefined when it cannot be addressed. */
export function sessionRoute(prefix: string | undefined, session: CardSession | undefined): RouteLocationRaw | undefined {
    return prefix && session?.session_id
        ? {name: "session", params: {prefix, agent: session.agent, sessionId: session.session_id}} : undefined
}

/** The session behind the card's context reading: the first with the same figures. */
export function contextSession(card: ContainerCardData | undefined): CardSession | undefined {
    const context = card?.context
    return context ? card.sessions.find(({context: own}) => own
        && own.context_tokens === context.context_tokens && own.context_window === context.context_window) : undefined
}

/** The session behind the card's token total, which sums every Claude session: known only when there is one. */
export function tokenSession(card: ContainerCardData | undefined): CardSession | undefined {
    const sessions = card?.sessions.filter(session => session.agent === "claude") ?? []
    return sessions.length === 1 ? sessions[0] : undefined
}
