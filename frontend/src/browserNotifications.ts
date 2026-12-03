import type {RouteLocationRaw} from 'vue-router'
import type {UserNotification, UserNotificationType} from './protocol'

export interface NotificationSettings {
    browser_enabled: boolean
    enabled_types: UserNotificationType[]
}
export const notificationTypes: {type: UserNotificationType; label: string}[] = [
    {type: 'waiting', label: 'Agent waiting'}, {type: 'questions', label: 'Questions'},
    {type: 'agent', label: 'Agent messages'}, {type: 'child', label: 'Child reports'},
    {type: 'action_failed', label: 'Failed actions'}, {type: 'action_succeeded', label: 'Successful actions'},
    {type: 'cache_cooling', label: 'Prompt cache cooling'},
]
export function defaultNotificationSettings(): NotificationSettings {
    return {browser_enabled: false, enabled_types: ['waiting', 'questions', 'agent', 'child', 'action_failed']}
}
export function notificationTarget(notice: UserNotification): RouteLocationRaw {
    if (notice.session && notice.agent && notice.prefix && ['waiting', 'questions', 'agent', 'cache_cooling'].includes(notice.type)) {
        return {name: 'session', params: {prefix: notice.prefix, agent: notice.agent, sessionId: notice.session}, query: notice.type === 'questions' ? {answers: '1'} : {}}
    }
    // A repo-free action names no container: its notice opens the dashboard root.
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
        private displayName: (name: string) => string = name => name) {}

    /** History present at the first replay after page load: seen, never shown. */
    prime(notices: UserNotification[]): void {
        for (const notice of notices) this.seen.set(notice.key, this.signature(notice))
    }

    private signature(notice: UserNotification): string {
        return JSON.stringify([notice.title, notice.body, notice.created_at, notice.resolved])
    }

    update(notices: UserNotification[], settings: NotificationSettings, pushActive = false): void {
        const active = new Set(notices.filter(n => !n.resolved).map(n => n.key))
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
            if (pushActive || notice.resolved || !settings.browser_enabled || !settings.enabled_types.includes(notice.type)
                || !document.hidden || !globalThis.isSecureContext || typeof Notification === 'undefined' || Notification.permission !== 'granted') continue
            try {
                this.shown.get(notice.key)?.close()
                const display = (text: string) => notice.container ? text.replaceAll(notice.container, this.displayName(notice.container)) : text
                const notification = new Notification(display(notice.title), {body: display(notice.body ?? ''), tag: notice.key})
                notification.onclick = () => {
                    window.focus()
                    void this.open(notificationTarget(notice))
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
