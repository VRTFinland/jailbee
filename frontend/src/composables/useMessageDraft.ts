import {onScopeDispose, ref, watch, watchEffect, type Ref} from "vue"
import type {Dashboard} from "../dashboard"
import type {DraftKey} from "../protocol"
import {readItem, removeItem, writeItem} from "../storage"
import {createDraftSync} from "./draftSync"

const namespace = "jailbee:message-draft:"
/** Typing pauses this long before the draft goes to the server. */
export const DRAFT_SEND_DELAY_MS = 500

/** The local copy: `dirty` while edited here and not yet stored by the server. */
interface LocalDraft {text: string; dirty: boolean}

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
            return {text: (value as LocalDraft).text, dirty: (value as LocalDraft).dirty !== false}
        }
    } catch {
        // A draft stored as plain text by an older build: never synced.
    }
    return {text: raw, dirty: true}
}

/**
 * The free-message draft of a session, shared with the user's other devices
 * through the dashboard connection, with browser storage as the offline copy.
 *
 * Edits go to the server after a pause (a clear at once); another device's
 * draft fills the field unless this tab holds a newer edit the server has not
 * settled (that edit is sent and wins by server order). A dirty local copy
 * is sent whenever the connection comes (back). The server holding nothing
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

    function keep(local: LocalDraft): void {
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
                // This tab's newer edit is (or is about to be) on its way and wins by server order.
                if (sync.pending.has(MESSAGE)) return
                if (revision === 0 && editedHere) return
                editedHere = false
                apply(content)
                keep({text: content, dirty: false})
            },
            onAck(clientRevision, refused) {
                // A refused write stays only in browser storage, still marked unsynced.
                if (sync.settle(MESSAGE, clientRevision, refused) && !refused) keep({text: draft.value, dirty: false})
            },
        })
        if (local?.dirty) sync.changed(MESSAGE, true)
    }

    // Restore synchronously on a session switch so the change is never written under the wrong key.
    watch(() => storageId(key()), () => open(key()), {immediate: true, flush: "sync"})
    watch(draft, value => {
        if (applying) return
        editedHere = true
        keep({text: value, dirty: true})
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
