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
 *
 * Every write is conditional: it carries the server revision of the stored
 * draft its content is based on (`seen`, or the revision of this tab's last
 * stored write), and the server refuses it as stale when another device stored
 * a newer draft since. A stale write ends the wait too, but is not kept: the
 * server's copy, which follows the ack, wins.
 */
export interface DraftSync {
    /** Per id: the newest local write the server has not settled. Reactive. */
    readonly pending: ReadonlyMap<string, number>
    /** Ids whose newest write the server refused. Reactive. */
    readonly refused: ReadonlySet<string>
    /** `id` changed here: share it after the delay, or (`now`) at once. */
    changed(id: string, now?: boolean): void
    cancel(id: string): void
    /** Send every write whose delay is still running, now. */
    flush(): void
    /** This tab's copy of `id` now matches the server's stored draft at `revision`:
     * later writes are based on it. */
    seen(id: string, revision: number): void
    /** The server revision `id`'s next write is based on; 0 when this tab knows of none. */
    base(id: string): number
    /** The server settled this tab's write `clientRevision` of `id`: stored at
     * `revision`, refused, or (`stale`) refused for an outdated base. True when
     * that ends `id`'s wait (no newer write of it is pending). */
    settle(id: string, clientRevision: number, refused: boolean, stale?: boolean, revision?: number): boolean
    /** Forget every id (the view moved to another session); flush first if wanted. */
    clear(): void
}

export function createDraftSync(dashboard: Dashboard | null, delay: number, write: (id: string) => DraftWrite): DraftSync {
    const pending = reactive(new Map<string, number>())
    const refused = reactive(new Set<string>())
    const timers = new Map<string, ReturnType<typeof setTimeout>>()
    const bases = new Map<string, number>()

    function stopTimer(id: string): void {
        const timer = timers.get(id)
        if (timer !== undefined) clearTimeout(timer)
        timers.delete(id)
    }

    function settle(id: string, clientRevision: number, isRefused: boolean, stale = false, revision = 0): boolean {
        // A stored write is what the server now holds, whether or not a newer one is pending.
        if (!isRefused && !stale && revision > 0) bases.set(id, revision)
        const newest = pending.get(id)
        if (newest === undefined || clientRevision < newest) return false
        pending.delete(id)
        if (isRefused && !stale) refused.add(id)
        return true
    }

    function send(id: string): void {
        stopTimer(id)
        const revision = pending.get(id)
        if (revision === undefined || dashboard === null) return
        const {key, content} = write(id)
        // The server would refuse it: settle it here rather than send it.
        if (content.length > MAX_DRAFT_CHARS) settle(id, revision, true)
        else dashboard.sendDraft(key, content, revision, bases.get(id) ?? 0)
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
        cancel(id) {
            stopTimer(id)
            pending.delete(id)
            refused.delete(id)
        },
        flush() {
            for (const id of [...timers.keys()]) send(id)
        },
        seen(id, revision) {
            bases.set(id, revision)
        },
        base: id => bases.get(id) ?? 0,
        settle,
        clear() {
            for (const id of [...timers.keys()]) stopTimer(id)
            pending.clear()
            refused.clear()
            bases.clear()
        },
    }
}
