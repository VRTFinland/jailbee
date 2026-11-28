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
]
export function defaultNotificationSettings(): NotificationSettings {
    return {browser_enabled: false, enabled_types: ['waiting', 'questions', 'agent', 'child', 'action_failed']}
}
export function notificationTarget(notice: UserNotification): RouteLocationRaw {
    if (notice.session && notice.agent && notice.prefix && ['waiting', 'questions', 'agent'].includes(notice.type)) {
        return {name: 'session', params: {prefix: notice.prefix, agent: notice.agent, sessionId: notice.session}, query: notice.type === 'questions' ? {answers: '1'} : {}}
    }
    return {name: 'container', params: {name: notice.container}}
}

/** One connection's delivery history. Snapshots and reconnects never replay unchanged notices. */
export class BrowserNotifications {
    private seen = new Map<string, string>()
    private shown = new Map<string, Notification>()
    constructor(private open: (target: RouteLocationRaw) => unknown, private resolve: (key: string) => void) {}

    update(notices: UserNotification[], settings: NotificationSettings, pushActive = false): void {
        const active = new Set(notices.filter(n => !n.resolved).map(n => n.key))
        for (const [key, notification] of this.shown) {
            if (!active.has(key) || !settings.browser_enabled || !settings.enabled_types.includes(notices.find(n => n.key === key)!.type)) {
                notification.close()
                this.shown.delete(key)
            }
        }
        for (const notice of notices) {
            const signature = JSON.stringify([notice.title, notice.body, notice.created_at, notice.resolved])
            if (this.seen.get(notice.key) === signature) continue
            this.seen.set(notice.key, signature)
            if (pushActive || notice.resolved || !settings.browser_enabled || !settings.enabled_types.includes(notice.type)
                || !document.hidden || !globalThis.isSecureContext || typeof Notification === 'undefined' || Notification.permission !== 'granted') continue
            try {
                this.shown.get(notice.key)?.close()
                const notification = new Notification(notice.title, {body: notice.body ?? '', tag: notice.key})
                notification.onclick = () => {
                    window.focus()
                    void this.open(notificationTarget(notice))
                    if (['agent', 'child', 'action_failed', 'action_succeeded'].includes(notice.type)) this.resolve(notice.key)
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
