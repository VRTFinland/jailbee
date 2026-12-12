import {readItem, writeItem} from "./storage"
import {agentStatus} from "./components/ui/status"
import type {FrontPageView} from "./protocol"

export interface SessionKey {prefix: string; agent: string; id: string}
export interface LiveSession extends SessionKey {container: string; state: string; age: number | null; title: string}
interface Opened extends SessionKey {at: number}
const KEY = "jailbee.recentSessions"
const LIMIT = 100
const same = (a: SessionKey, b: SessionKey) => a.prefix === b.prefix && a.agent === b.agent && a.id === b.id

function history(): Opened[] {
    try {
        const value: unknown = JSON.parse(readItem(KEY) ?? "[]")
        return Array.isArray(value) ? value.filter((v): v is Opened => v && typeof v.prefix === "string" && typeof v.agent === "string" && typeof v.id === "string" && typeof v.at === "number").slice(0, LIMIT) : []
    } catch { return [] }
}
export function recordSession(key: SessionKey, at = Date.now()): void {
    writeItem(KEY, JSON.stringify([{...key, at}, ...history().filter(item => !same(item, key))].slice(0, LIMIT)))
}
export function liveSessions(view: FrontPageView | null): LiveSession[] {
    return (view?.repos ?? []).flatMap(repo => repo.containers.flatMap(container => (container.card?.sessions ?? []).flatMap(session => {
        // Card marks are live; only marks with an ID can open a transcript.
        if (!session.session_id || agentStatus(session.state)?.status === "unknown") return []
        return [{prefix: repo.prefix, agent: session.agent, id: session.session_id, container: container.name, state: session.state, age: session.activity_age_seconds, title: session.title ?? session.agent}]
    })))
}
export function recentSessions(live: LiveSession[], current: SessionKey | null): LiveSession[] {
    const opened = history()
    return live.filter(s => !current || !same(s, current)).sort((a, b) => {
        const ai = opened.findIndex(item => same(item, a))
        const bi = opened.findIndex(item => same(item, b))
        if (ai !== -1 || bi !== -1) return (ai === -1 ? Infinity : ai) - (bi === -1 ? Infinity : bi)
        return (a.age ?? Infinity) - (b.age ?? Infinity)
    })
}
