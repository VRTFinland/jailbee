import {displayNotification} from './containerNames'
import type {RouteLocationRaw} from 'vue-router'
import type {FrontPageView, UserNotification, UserNotificationType} from './protocol'

export interface NotificationSettings {
    browser_enabled: boolean
    enabled_types: UserNotificationType[]
    toast_types: UserNotificationType[]
}
export const notificationTypes: {type: UserNotificationType; label: string}[] = [
    {type: 'waiting', label: 'Agent waiting'}, {type: 'questions', label: 'Questions'},
    {type: 'agent', label: 'Agent messages'}, {type: 'child', label: 'Child reports'},
    {type: 'action_failed', label: 'Failed actions'}, {type: 'action_succeeded', label: 'Successful actions'},
    {type: 'cache_cooling', label: 'Prompt cache cooling'},
]
export function defaultNotificationSettings(): NotificationSettings {
    return {browser_enabled: false, enabled_types: ['waiting', 'questions', 'agent', 'child', 'action_failed'], toast_types: ['questions', 'waiting', 'action_failed', 'agent']}
}
export function commandQuestionTarget(notice: UserNotification): string | null {
    if (notice.type !== 'questions' || notice.session !== null) return null
    try {
        const key: unknown = JSON.parse(notice.key)
        if (!Array.isArray(key) || key.length !== 3 || key[0] !== 'command_question' ||
            !key.slice(1).every(id => typeof id === 'string' && /^(0|[1-9]\d*)$/.test(id) && Number.isSafeInteger(Number(id)))) return null
        return `${key[1]}:${key[2]}`
    } catch { return null }
}

export function notificationTarget(notice: UserNotification, view?: FrontPageView | null): RouteLocationRaw {
    const question = commandQuestionTarget(notice)
    if (question !== null) return {name: 'front', query: {commandQuestion: question}}
    if (notice.session && notice.agent && notice.prefix && ['waiting', 'questions', 'agent', 'cache_cooling'].includes(notice.type)) {
        return {name: 'session', params: {prefix: notice.prefix, agent: notice.agent, sessionId: notice.session}, query: notice.type === 'questions' ? {answers: '1'} : {}}
    }
    const action = notice.type === 'action_failed' || notice.type === 'action_succeeded'
    const container = view?.repos.some(repo => repo.containers.some(row => row.name === notice.container))
    if (action && !container) {
        if (!notice.prefix && !notice.repo_root) return {name: 'front'}
        if (notice.container === notice.prefix || view?.repos.some(repo => repo.prefix === notice.container)) {
            return {name: 'repo', params: {prefix: notice.prefix || notice.container}}
        }
    }
    return notice.container ? {name: 'container', params: {name: notice.container}} : {name: 'front'}
}

/** Notices with no ongoing cause: opening their item is what resolves them. */
export const oneShotTypes: readonly UserNotificationType[] = ['agent', 'child', 'action_failed', 'action_succeeded']

export type OpenedItem = {session: string; prefix: string; agent: string} | {container: string}

/** The unresolved one-shot notices that opening ``item`` acknowledges: a
 *  session's own, or a container's notices that name no session. */
export function openedNotices(notices: UserNotification[], item: OpenedItem): UserNotification[] {
    return notices.filter(notice => !notice.resolved && oneShotTypes.includes(notice.type) && ('session' in item
        ? notice.session === item.session && notice.prefix === item.prefix && (notice.agent === null || notice.agent === item.agent)
        : notice.session === null && notice.container === item.container))
}

/** One connection's delivery history. Snapshots and reconnects never replay unchanged notices. */
export class BrowserNotifications {
    private seen = new Map<string, string>()
    private shown = new Map<string, Notification>()
    constructor(private open: (target: RouteLocationRaw) => unknown, private resolve: (key: string) => void,
        private displayName: (name: string) => string = name => name,
        private view: () => FrontPageView | null | undefined = () => undefined) {}

    /** History present at the first replay after page load: seen, never shown. */
    prime(notices: UserNotification[]): void {
        for (const notice of notices) this.seen.set(notice.key, this.signature(notice))
    }

    private signature(notice: UserNotification): string {
        return JSON.stringify([notice.title, notice.body, notice.created_at, notice.resolved])
    }

    update(notices: UserNotification[], settings: NotificationSettings, pushActive = false): void {
        // An archived notice (#239) is still pending but no longer attention: not shown.
        const active = new Set(notices.filter(n => !n.resolved && !n.archived).map(n => n.key))
        for (const [key, notification] of this.shown) {
            if (!active.has(key) || !settings.browser_enabled || !settings.enabled_types.includes(notices.find(n => n.key === key)!.type)) {
                notification.close()
                this.shown.delete(key)
            }
        }
        for (const notice of notices) {
            const signature = this.signature(notice)
            if (this.seen.get(notice.key) === signature) continue
            this.seen.set(notice.key, signature)
            if (pushActive || notice.resolved || notice.archived || !settings.browser_enabled || !settings.enabled_types.includes(notice.type)
                || !document.hidden || !globalThis.isSecureContext || typeof Notification === 'undefined' || Notification.permission !== 'granted') continue
            try {
                this.shown.get(notice.key)?.close()
                const display = displayNotification(notice, this.displayName)
                const notification = new Notification(display.title, {
                    body: display.body ?? '', tag: notice.key,
                    icon: new URL('icon-192.png', document.baseURI).href,
                    badge: new URL('badge-96.png', document.baseURI).href,
                })
                notification.onclick = () => {
                    window.focus()
                    void this.open(notificationTarget(notice, this.view()))
                    if (oneShotTypes.includes(notice.type)) this.resolve(notice.key)
                    notification.close()
                    this.shown.delete(notice.key)
                }
                this.shown.set(notice.key, notification)
            } catch {
                // Some mobile browsers expose Notification but require worker delivery.
            }
        }
    }

    dispose(): void {
        for (const notification of this.shown.values()) notification.close()
        this.shown.clear()
        this.seen.clear()
    }
}
