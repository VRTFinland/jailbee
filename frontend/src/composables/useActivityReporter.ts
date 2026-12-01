// Reports real interaction to the session lock (#206), so the server can lock
// an idle device. Only pointer, key, wheel and touch events count. A scroll event does not: the app scrolls
// itself (following a live session, the e-ink pager) and would keep a device
// unlocked. WebSocket
// traffic, polling and background fetches are not interaction and never come
// through here. Nothing is sent while locked or when the session has no lock.
//
// A locked session cannot be seen from outside until a request fails, and an
// idle dashboard makes none. So after the idle time passes without local
// interaction the reporter asks the server for the lock status once.
import {onBeforeUnmount, onMounted} from "vue"
import type {SessionLockStore} from "../sessionLock"

/** One report per this long at most. */
export const ACTIVITY_THROTTLE_MS = 30_000
/** The server counts idle from the last report, so look a moment after the idle time. */
const IDLE_CHECK_SLACK_MS = 1_000

export const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "touchmove"] as const

export interface ActivityReporterOptions {
    throttleMs?: number
    now?: () => number
}

export function useActivityReporter(lock: SessionLockStore, options: ActivityReporterOptions = {}): void {
    const throttleMs = options.throttleMs ?? ACTIVITY_THROTTLE_MS
    const now = options.now ?? (() => Date.now())
    let lastReportAt: number | null = null
    let lastInteractionAt = now()
    let timer: ReturnType<typeof setTimeout> | null = null
    let offUnlocked: (() => void) | null = null

    const idleMs = () => (lock.state.status?.idle_seconds ?? 0) * 1000

    function checkIdle(): void {
        timer = null
        if (lock.state.status?.state !== "unlocked") return
        const remaining = lastInteractionAt + idleMs() + IDLE_CHECK_SLACK_MS - now()
        if (remaining > 0) {
            timer = setTimeout(checkIdle, remaining)
            return
        }
        // Idle: let the server say whether it has locked; if not (another tab
        // is in use), look again after another idle time.
        void lock.refresh().catch(() => undefined).then(() => {
            lastInteractionAt = now()
            arm()
        })
    }

    function arm(): void {
        if (timer !== null || lock.state.status?.state !== "unlocked") return
        timer = setTimeout(checkIdle, idleMs() + IDLE_CHECK_SLACK_MS)
    }

    function onInteraction(): void {
        if (lock.state.status?.state !== "unlocked") return
        const at = now()
        lastInteractionAt = at
        arm()
        if (lastReportAt !== null && at - lastReportAt < throttleMs) return
        lastReportAt = at
        void lock.reportActivity()
    }

    onMounted(() => {
        for (const type of ACTIVITY_EVENTS) document.addEventListener(type, onInteraction, {capture: true, passive: true})
        // A fresh unlock restarts the server's idle time: the next report is not due yet.
        offUnlocked = lock.onUnlocked(() => {
            lastReportAt = now()
            lastInteractionAt = lastReportAt
            arm()
        })
    })
    onBeforeUnmount(() => {
        for (const type of ACTIVITY_EVENTS) document.removeEventListener(type, onInteraction, {capture: true})
        offUnlocked?.()
        if (timer !== null) clearTimeout(timer)
        timer = null
    })
}
