import {onBeforeUnmount, ref, watch, watchEffect, type Ref} from "vue"
import {useDashboard} from "../dashboard"
import type {ActionEntry, ActionMenuItem} from "../protocol"

/** Allow the state service's eight-second fast gather window. */
const CONFIRMATION_GRACE_MS = 10_000

export interface Expected<T> {
    /** What was asked for, for a control that shows it while the request runs. */
    value: T
    /** Whether the live readings show the change. Read reactively. */
    confirmed: () => boolean
    /**
     * A renewal can lead to about the state that was there before. Asked once the
     * command has succeeded, and only of a reading begun after that: whether it is
     * what was asked for. `finishedAt` is when this browser learned of the success.
     */
    renewed?: (finishedAt: number) => boolean
    /** Said when the command succeeded but no reading followed. */
    unconfirmed: string
}
interface Pending<T> extends Expected<T> {entryId: number | null; timer?: ReturnType<typeof setTimeout>; finishedAt?: number; firstRead?: string}

/**
 * Server actions, by key, whose result only a later live reading proves: a
 * command that merely finished is still pending, and a failure stays readable
 * until the next attempt.
 */
export function useConfirmedActions<T>(target: () => string, fallback: string) {
    const dashboard = useDashboard()
    const pending = ref(new Map()) as Ref<Map<string, Pending<T>>>
    const failures = ref(new Map<string, string>())
    /** Confirmed before the command finished: it may still report a failure. */
    const confirmed = new Map<string, number>()

    const failure = (entry: ActionEntry | undefined) => entry?.finished && (entry.error || entry.refused || entry.state !== "done" || entry.status)
        ? entry.error || entry.refused || entry.output?.trim() || fallback : null
    const find = (id: number) => dashboard?.state.actionEntries.find(entry => entry.entry_id === id)

    /**
     * Whether the reading was begun after the command finished. A reading is stamped when it
     * is complete, so the first one stamped later may have looked before; readings never
     * overlap, so the next one did not. Both times are the host's own.
     */
    function readAfter(entry: ActionEntry, request: Pending<T>) {
        const gathered = dashboard?.state.view?.gathered_at
        if (!gathered || !(Date.parse(gathered) > Date.parse(entry.timestamp ?? ""))) return false
        return gathered !== (request.firstRead ??= gathered)
    }

    function settle(key: string, reason?: string) {
        clearTimeout(pending.value.get(key)?.timer)
        pending.value.delete(key)
        if (reason) failures.value.set(key, reason)
    }
    function clear() {
        for (const key of [...pending.value.keys()]) settle(key)
        failures.value.clear()
        confirmed.clear()
    }

    watchEffect(() => {
        for (const [key, id] of confirmed) {
            const entry = find(id), reason = failure(entry)
            if (reason) failures.value.set(key, reason)
            if (entry?.finished) confirmed.delete(key)
        }
        for (const [key, request] of [...pending.value]) {
            if (request.entryId === null) continue
            const entry = find(request.entryId), reason = failure(entry)
            if (entry?.finished) request.finishedAt ??= Date.now()
            if (reason) settle(key, reason)
            else if (request.confirmed() || entry?.finished && readAfter(entry, request) && request.renewed?.(request.finishedAt!)) {
                if (!entry?.finished) confirmed.set(key, request.entryId)
                settle(key)
            } else if (entry?.finished && request.timer === undefined) {
                request.timer = setTimeout(() => settle(key, request.unconfirmed), CONFIRMATION_GRACE_MS)
            }
        }
    })

    async function run(key: string, item: ActionMenuItem, expected: Expected<T>) {
        if (!dashboard || item.disabled || pending.value.has(key)) return
        failures.value.delete(key)
        confirmed.delete(key)
        pending.value.set(key, {...expected, entryId: null})
        const request = pending.value.get(key)!
        const reply = await dashboard.runMenuItemTracked(item.id, {label: item.label, target: target()})
        if (pending.value.get(key) !== request) return
        if ("reason" in reply) settle(key, reply.reason)
        else request.entryId = reply.entryId
    }

    onBeforeUnmount(clear)
    return {pending, failures, run, clear}
}

/**
 * The moment a reading's time is up, from the seconds the server counted when
 * it sent the reading: it stays put while the time left counts down. The
 * reading's gather may be older than its message, so arrival is the reference.
 */
export function useDeadline(): (seconds: number | null | undefined) => number | null {
    const dashboard = useDashboard()
    let received = Date.now()
    watch(() => dashboard?.state.view, () => { received = Date.now() }, {flush: "sync"})
    return seconds => seconds == null ? null : received + seconds * 1000
}

/** Two deadlines read from different messages differ a little without having changed. */
const DEADLINE_SLACK_MS = 30_000

/** How far a renewed deadline may be from the end of the command plus the time asked for: the command's own run and the way of its result here. */
const RENEWAL_SLACK_MS = 60_000

/** Whether `deadline` is what a command that finished at `finishedAt` set when asked for `duration`. */
export function deadlineRenewed(deadline: number | null, finishedAt: number, duration: number): boolean {
    return deadline !== null && Math.abs(deadline - finishedAt - duration) <= RENEWAL_SLACK_MS
}

/** Whether a time limit is another one than before; null is "none". */
export function deadlineMoved(before: number | null, now: number | null): boolean {
    if (before === null || now === null) return before !== now
    return Math.abs(now - before) > DEADLINE_SLACK_MS
}
