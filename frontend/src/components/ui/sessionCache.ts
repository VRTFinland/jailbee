import type {CacheState, FrontPageView} from "../../protocol"

export interface SessionCache {state: CacheState; age: number | null}

/**
 * The prompt-cache reading of one session, as the front-page view carries it
 * for the session pills (the thresholds live server-side in the shared
 * prompt-cache module). Null when the session is unknown or has no reading
 * (a busy session has none).
 */
export function sessionCache(view: FrontPageView | null, sessionId: string): SessionCache | null {
    for (const repo of view?.repos ?? []) {
        for (const row of repo.containers) {
            const session = row.card?.sessions.find(item => item.session_id === sessionId)
            if (session?.cache_state) return {state: session.cache_state, age: session.cache_age_seconds ?? null}
        }
    }
    return null
}
