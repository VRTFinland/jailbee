import {commandQuestionTarget, notificationTarget} from './browserNotifications'
import type {FrontPageView, UserNotification} from './protocol'

export interface ToastRoute {name: unknown; params: Readonly<Record<string, unknown>>}

/** Previous includes every observed id, including suppressed and historical notices. */
export function attentionToasts(previous: readonly UserNotification[], next: readonly UserNotification[], drawerOpen: boolean, route: ToastRoute, view?: FrontPageView | null): UserNotification[] {
    const seen = new Set(previous.map(notice => notice.key))
    return next.filter(notice => {
        if (seen.has(notice.key) || notice.resolved || notice.archived || drawerOpen || commandQuestionTarget(notice) !== null) return false
        const target = notificationTarget(notice, view)
        if (typeof target !== 'object' || !('name' in target) || target.name !== route.name) return true
        const params = target.params ?? {}
        return !Object.entries(params).every(([key, value]) => String(route.params[key] ?? '') === String(value))
    })
}
