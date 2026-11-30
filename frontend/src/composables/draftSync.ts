import {reactive, watch} from "vue"
import type {Dashboard} from "../dashboard"
import type {DraftKey} from "../protocol"

/** Longest draft the state service stores. A JS length (UTF-16 units) never undercounts its code points. */
export const MAX_DRAFT_CHARS = 256 * 1024

// One counter for the tab, shared by every draft, so a write's revision never repeats on any key.
let tabRevision = 0

/** What a draft write sends: its key and its content as it is now. */
export interface DraftWrite {key: DraftKey; content: string}

/**
 * The sending side of a view's shared drafts, by an id of the caller's
 * choosing: each change gets the tab's next revision and goes to the server
 * after `delay` (or at once), again whenever the connection comes back, until
 * the server settles it. A settled write is stored, or refused (too long, not
 * allowed): either way it stops waiting, so a refusal never leaves the view
 * ignoring other devices; a refused id is kept only locally until changed again.
 */
export interface DraftSync {
    /** Per id: the newest local write the server has not settled. Reactive. */
    readonly pending: ReadonlyMap<string, number>
    /** Ids whose newest write the server refused. Reactive. */
    readonly refused: ReadonlySet<string>
    /** `id` changed here: share it after the delay, or (`now`) at once. */
    changed(id: string, now?: boolean): void
    /** Send every write whose delay is still running, now. */
    flush(): void
    /** The server settled this tab's write `clientRevision` of `id`. True when
     * that ends `id`'s wait (no newer write of it is pending). */
    settle(id: string, clientRevision: number, refused: boolean): boolean
    /** Forget every id (the view moved to another session); flush first if wanted. */
    clear(): void
}

export function createDraftSync(dashboard: Dashboard | null, delay: number, write: (id: string) => DraftWrite): DraftSync {
    const pending = reactive(new Map<string, number>())
    const refused = reactive(new Set<string>())
    const timers = new Map<string, ReturnType<typeof setTimeout>>()

    function stopTimer(id: string): void {
        const timer = timers.get(id)
        if (timer !== undefined) clearTimeout(timer)
        timers.delete(id)
    }

    function settle(id: string, clientRevision: number, isRefused: boolean): boolean {
        const revision = pending.get(id)
        if (revision === undefined || clientRevision < revision) return false
        pending.delete(id)
        if (isRefused) refused.add(id)
        return true
    }

    function send(id: string): void {
        stopTimer(id)
        const revision = pending.get(id)
        if (revision === undefined || dashboard === null) return
        const {key, content} = write(id)
        // The server would refuse it: settle it here rather than send it.
        if (content.length > MAX_DRAFT_CHARS) settle(id, revision, true)
        else dashboard.sendDraft(key, content, revision)
    }

    if (dashboard !== null) {
        watch(() => dashboard.state.connected, connected => {
            if (connected) for (const id of [...pending.keys()]) if (!timers.has(id)) send(id)
        }, {flush: "sync"})
    }

    return {
        pending,
        refused,
        changed(id, now = false) {
            if (dashboard === null) return
            pending.set(id, ++tabRevision)
            refused.delete(id)
            stopTimer(id)
            if (now) send(id)
            else timers.set(id, setTimeout(() => send(id), delay))
        },
        flush() {
            for (const id of [...timers.keys()]) send(id)
        },
        settle,
        clear() {
            for (const id of [...timers.keys()]) stopTimer(id)
            pending.clear()
            refused.clear()
        },
    }
}
