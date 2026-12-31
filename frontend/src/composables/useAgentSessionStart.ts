import {onBeforeUnmount, ref, type InjectionKey} from "vue"
import {useRouter} from "vue-router"
import {apiFetch} from "../api"
import {useDashboard} from "../dashboard"
import type {ContainerSessionList} from "../protocol"
import {showInfo} from '../menuFeedback'

/** How often the container's live sessions are read while a started agent comes up. */
export const SESSION_POLL_MS = 1500
/** How long a started agent may take to show its session before the wait gives up. */
export const SESSION_WAIT_MS = 90_000

/** Session menu I/O may be supplied by a parent, e.g. for an interactive preview. */
export const SESSION_MENU_IO: InjectionKey<{
    start(agent: string | null): void
}> = Symbol('session-menu-io')

const key = (s: {agent: string; session_id: string}) => `${s.agent}/${s.session_id}`

/**
 * New session and Resume in one container: send the request, then wait for
 * the session to be live in the container's sessions and open it.
 *
 * A New session is the first live session that was not live just before the
 * request was sent (read then, not at page load, so a session that went live
 * meanwhile is not taken for it); a Resume is the resumed id, or a new one if
 * the agent gave the resumed session a fresh id. A refused request or a failed
 * run ends the wait with a notice.
 */
export function useAgentSessionStart(container: () => string) {
    const dashboard = useDashboard()
    const router = useRouter()
    const starting = ref(false)
    const notice = ref<string | null>(null)
    let generation = 0
    // Card menus can disappear as soon as their action is selected. Restart
    // follows the shared run, not the lifetime of that transient menu.
    let followingRestart = false
    onBeforeUnmount(() => { if (!followingRestart) generation++ })

    const sessionsOf = (name: string) => apiFetch<ContainerSessionList>(`/api/containers/${encodeURIComponent(name)}/sessions`)
    const report = (message: string) => {
        notice.value = message
        if (dashboard) dashboard.reportActionNotice(message)
    }

    const inform = (message: string) => { notice.value = message; showInfo(message) }

    async function start(options: {agent?: string | null; sessionId?: string | null}) {
        if (!dashboard) return
        const refusal = dashboard.runRefusal()
        if (refusal !== null) { report(refusal); return }
        if (starting.value) { report('A session action is already running.'); return }
        const current = ++generation
        const name = container()
        notice.value = null
        starting.value = true
        const finish = (message: string | null) => {
            if (current !== generation) return
            starting.value = false
            if (message) report(message)
            else notice.value = null
        }
        let before: Set<string>
        try {
            before = new Set((await sessionsOf(name)).sessions.filter(s => s.live).map(key))
        } catch {
            return finish("Could not read the container's sessions; nothing was started. Try again.")
        }
        if (current !== generation) return
        const reply = await dashboard.openAgentSession(name, options.agent ?? null, options.sessionId ?? null)
        if (current !== generation) return
        if ("reason" in reply) return finish(reply.reason)
        const deadline = Date.now() + SESSION_WAIT_MS
        while (Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, SESSION_POLL_MS))
            if (current !== generation) return
            let list: ContainerSessionList
            try {
                list = await sessionsOf(name)
            } catch {
                continue
            }
            if (current !== generation) return
            const live = list.sessions.filter(s => s.live)
            const found = (options.sessionId ? live.find(s => s.session_id === options.sessionId) : undefined)
                ?? live.find(s => !before.has(key(s)))
            if (found) {
                finish(null)
                await router.push({name: "session", params: {prefix: list.repo, agent: found.agent, sessionId: found.session_id}})
                return
            }
            const run = dashboard.state.actionEntries.find(entry => entry.entry_id === reply.entryId)
            if (run?.finished && run.status !== 0) return finish(run.refused || run.error || "The agent could not be started.")
        }
        finish("The session has not appeared yet; it is listed here once the agent starts.")
    }

    async function restart(options: {sessionId?: string; menuId?: string; choose?: boolean; label?: string}) {
        if (!dashboard) return
        if (!options.sessionId && !options.menuId) { report('The session is unavailable; refresh and try again.'); return }
        const name = container()
        if (!dashboard.beginRestart(name, options.sessionId)) return
        if (starting.value) {
            dashboard.finishRestart(name, options.sessionId)
            report('A session action is already running.')
            return
        }
        const current = ++generation
        const prefix = dashboard.state.view?.repos.find(repo => repo.containers.some(c => c.name === name))?.prefix
        notice.value = null
        starting.value = true
        followingRestart = true
        const source = router.currentRoute.value.fullPath
        let stayedInView = true
        // A transient menu may unmount without leaving the view. A successful
        // navigation, even away and back, relinquishes this restart's redirect.
        const stopFollowingRoute = router.afterEach((to, _from, failure) => {
            if (!failure && to.fullPath !== source) stayedInView = false
        })
        try {
            const reply = options.sessionId
                ? options.choose
                    ? await dashboard.restartAgentSession(name, options.sessionId, true)
                    : await dashboard.restartAgentSession(name, options.sessionId)
                : await dashboard.runMenuItemTracked(options.menuId!, {label: options.label ?? 'Restart session', target: name, restart: true})
            if (current !== generation) return
            if ("reason" in reply) { followingRestart = false; starting.value = false; if (!reply.cancelled) report(reply.reason); return }
            // Confirmation may be deferred in the shared action queue indefinitely.
            // Do not mistake a different newly opened session for this restart.
            let missingSince: number | null = null
            let disconnectedSince: number | null = null
            let resultDeadline: number | null = null
            while (current === generation) {
                await new Promise(resolve => setTimeout(resolve, SESSION_POLL_MS))
                if (current !== generation) return
                if (!dashboard.state.connected) {
                    disconnectedSince ??= Date.now()
                    if (Date.now() - disconnectedSince >= 60_000) { report("Connection unavailable; check the container's sessions."); return }
                    continue
                }
                disconnectedSince = null
                if (prefix && dashboard.state.view && !dashboard.state.view.repos.some(repo => repo.prefix === prefix)) {
                    report("Repository unavailable; check the container's sessions.")
                    return
                }
                const run = dashboard.state.actionEntries.find(entry => entry.entry_id === reply.entryId)
                if (!run) {
                    missingSince ??= Date.now()
                    if (Date.now() - missingSince >= 10_000) {
                        report("Restart action is no longer available; check the container's sessions.")
                        return
                    }
                    continue
                }
                missingSince = null
                if (!run.finished) continue
                if (run.status !== 0) {
                    followingRestart = false
                    // The shared entry already owns its failure notification; cancellation is not a refusal.
                    if (!run.cancelled) notice.value = run.refused || run.error || "The session was not restarted."
                    return
                }
                for (const line of (run.output ?? '').split('\n')) {
                    try {
                        const result = JSON.parse(line).jailbee_agent_restart
                        if (result?.container !== name || typeof result.session_id !== 'string' || !/^[0-9a-f-]{36}$/.test(result.session_id)) continue
                        const deadline = Date.now() + SESSION_WAIT_MS
                        while (Date.now() < deadline) {
                            try {
                                const list = await sessionsOf(name)
                                const exact = list.sessions.find(s => s.live && s.session_id === result.session_id && (!result.agent || s.agent === (result.agent === 'claude-jb' ? 'claude' : result.agent)))
                                if (exact) {
                                    followingRestart = false
                                    if (stayedInView) {
                                        if (dashboard.state.activeAction === run.entry_id) dashboard.backgroundAction()
                                        await router.push({name: "session", params: {prefix: prefix || list.repo, agent: exact.agent, sessionId: exact.session_id}})
                                    } else {
                                        inform("Session restarted; open the container's sessions to continue.")
                                    }
                                    return
                                }
                            } catch { /* Startup and state-service registration can lag the launch. */ }
                            await new Promise(resolve => setTimeout(resolve, SESSION_POLL_MS))
                        }
                        followingRestart = false
                        report("The restarted session has not appeared yet; check the container's sessions.")
                        return
                    } catch { /* Ordinary command output is not a result record. */ }
                }
                // Finish can arrive before the last pipe output. Allow two polls
                // for the result record before falling back to manual navigation.
                resultDeadline ??= Date.now() + 2 * SESSION_POLL_MS
                if (Date.now() < resultDeadline) continue
                inform("Restart finished; open the container's sessions to continue.")
                return
            }
        } finally {
            dashboard.finishRestart(name, options.sessionId)
            stopFollowingRoute()
            followingRestart = false
            starting.value = false
        }
    }

    return {start, restart, starting, notice}
}
