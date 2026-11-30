import {onScopeDispose, ref, watch, watchEffect, type Ref} from "vue"
import type {Dashboard} from "../dashboard"
import type {DraftKey} from "../protocol"
import {readItem, removeItem, writeItem} from "../storage"
import {createDraftSync} from "./draftSync"

const namespace = "jailbee:message-draft:"
/** Typing pauses this long before the draft goes to the server. */
export const DRAFT_SEND_DELAY_MS = 500

/** The local copy: `dirty` while edited here and not yet stored by the server; `base` is the
 * server revision of the stored draft it is based on (0: none known). */
interface LocalDraft {text: string; dirty: boolean; base: number}

/** The one draft this composable syncs, by `createDraftSync` id. */
const MESSAGE = "message"

function storageId(key: DraftKey): string {
    const parts = [key.prefix, key.agent, key.session_id]
    return namespace + JSON.stringify(key.message_id === null ? parts : [...parts, key.message_id])
}

function readLocal(id: string): LocalDraft | null {
    const raw = readItem(id)
    if (raw === null) return null
    try {
        const value: unknown = JSON.parse(raw)
        if (value && typeof value === "object" && typeof (value as LocalDraft).text === "string") {
            const base = (value as LocalDraft).base
            return {
                text: (value as LocalDraft).text, dirty: (value as LocalDraft).dirty !== false,
                base: Number.isSafeInteger(base) && base > 0 ? base : 0,
            }
        }
    } catch {
        // A draft stored as plain text by an older build: never synced.
    }
    return {text: raw, dirty: true, base: 0}
}

/**
 * The free-message draft of a session, shared with the user's other devices
 * through the dashboard connection, with browser storage as the offline copy.
 *
 * Edits go to the server after a pause (a clear at once); another device's
 * draft fills the field unless this tab holds an edit the server has not
 * settled. Every write names the stored revision it is based on (the last
 * draft applied here, or this tab's own last stored write; kept with the local
 * copy, so it survives a reload), and the server decides a race: the first
 * write stored wins, and a write based on an older revision is refused as
 * stale, its edit dropped here and the stored copy that follows applied
 * instead, even an empty one at revision 0. So a dirty local copy, sent
 * whenever the connection comes (back), never overwrites a newer draft
 * written elsewhere while this device was offline. The server holding nothing
 * (revision 0: never written, or dropped by retention) is no clear: it leaves
 * a field edited in this tab alone. `saved` tells whether a reload would lose
 * nothing: the server holds the text, or, while disconnected or after the
 * server refused it, browser storage does.
 */
export function useMessageDraft(key: () => DraftKey, draft: Ref<string>, saved: Ref<boolean>, dashboard: Dashboard | null): void {
    let current: DraftKey = key()
    const stored = ref(true)
    let applying = false
    /** Edited here since the draft opened or last took another device's text. */
    let editedHere = false
    let unwatch: () => void = () => {}
    const sync = createDraftSync(dashboard, DRAFT_SEND_DELAY_MS, () => ({key: current, content: draft.value}))

    function keep(text: string, dirty: boolean): void {
        const local: LocalDraft = {text, dirty, base: sync.base(MESSAGE)}
        const id = storageId(current)
        // Without a server nothing needs a cleared draft remembered.
        if (!local.text && (!local.dirty || dashboard === null)) {
            removeItem(id)
            stored.value = true
        } else stored.value = writeItem(id, JSON.stringify(local))
    }

    function apply(text: string): void {
        applying = true
        draft.value = text
        applying = false
    }

    function open(next: DraftKey): void {
        sync.flush()
        unwatch()
        sync.clear()
        current = next
        editedHere = false
        const local = readLocal(storageId(next))
        apply(local?.text ?? "")
        stored.value = true
        if (dashboard === null) return
        unwatch = dashboard.watchDraft(next, {
            onDraft(content, revision) {
                // This tab's edit is (or is about to be) on its way; the server decides between the two,
                // so the base stays where it was and a stale ack brings the winner back here.
                if (sync.pending.has(MESSAGE)) return
                if (revision === 0 && editedHere) return
                editedHere = false
                sync.seen(MESSAGE, revision)
                apply(content)
                keep(content, false)
            },
            onAck(clientRevision, refused, stale, revision) {
                // A refused write stays only in browser storage, still marked unsynced.
                const settled = sync.settle(MESSAGE, clientRevision, refused, stale, revision)
                if (settled && stale) {
                    // Another device stored a newer draft first: this edit is dropped, and the
                    // stored copy that follows (none, at revision 0) replaces it.
                    editedHere = false
                    keep(draft.value, false)
                } else if (settled && !refused) keep(draft.value, false)
                // An earlier write stored under a newer edit: its revision is the base a resend after a reload needs.
                else if (!settled && !refused && !stale && revision > 0) keep(draft.value, true)
            },
        })
        // A resend is conditional on the server draft the copy was based on.
        if (local) sync.seen(MESSAGE, local.base)
        if (local?.dirty) sync.changed(MESSAGE, true)
    }

    // Restore synchronously on a session switch so the change is never written under the wrong key.
    watch(() => storageId(key()), () => open(key()), {immediate: true, flush: "sync"})
    watch(draft, value => {
        if (applying) return
        editedHere = true
        keep(value, true)
        sync.changed(MESSAGE, !value)
    }, {flush: "sync"})
    watchEffect(() => {
        const connected = dashboard?.state.connected ?? false
        saved.value = connected && !sync.refused.has(MESSAGE) ? !sync.pending.has(MESSAGE) : stored.value
    }, {flush: "sync"})
    onScopeDispose(() => {
        sync.flush()
        unwatch()
    })
}
