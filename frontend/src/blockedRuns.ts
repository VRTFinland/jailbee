// Menu entries while changes are blocked: a run keeps its place and says why it
// is closed; what only opens a view stays usable.
import {toRaw} from "vue"
import type {ActionMenuEntry, ActionMenuItem} from "./protocol"

/** The views that change something as soon as they are chosen. */
const RUN_VIEWS = new Set<ActionMenuItem["view"]>(["close-session", "restart-session", "restart-as"])

export const isRun = (item: ActionMenuItem): boolean => item.view === undefined || item.view === null || RUN_VIEWS.has(item.view)

/** The server's entry behind each one closed here, so that its own state returns untouched. */
const originals = new WeakMap<object, ActionMenuEntry>()

/** Whether `item` is closed only because the state is not current. */
export const isBlockedRun = (item: ActionMenuItem): boolean => originals.has(toRaw(item))

/** `entries` with every run closed for `reason`, or as the server sent them when it is null. */
export function blockRuns<T extends ActionMenuEntry>(entries: readonly T[], reason: string | null): T[] {
    return entries.map(shown => {
        const entry = (originals.get(toRaw(shown)) ?? toRaw(shown)) as T
        if (reason === null) return entry
        let closed: ActionMenuEntry
        if ("items" in entry) closed = {...entry, items: blockRuns(entry.items, reason)}
        else if (!entry.disabled && isRun(entry)) closed = {...entry, disabled: true, reason: `Unavailable: ${reason}`}
        else return entry
        originals.set(closed, entry)
        return closed as T
    })
}
