import {onScopeDispose, ref, watch, watchEffect, type Ref} from "vue"
import type {Dashboard} from "../dashboard"
import type {DraftKey} from "../protocol"
import {readItem, removeItem, writeItem} from "../storage"

const namespace = "jailbee:message-draft:"
/** Typing pauses this long before the draft goes to the server. */
export const DRAFT_SEND_DELAY_MS = 500

/** The local copy: `dirty` while edited here and not yet stored by the server. */
interface LocalDraft {text: string; dirty: boolean}

// One counter for the tab, so a write's revision never repeats on any key.
let tabRevision = 0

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
 * acknowledged (that edit is sent and wins by server order). A dirty local copy
 * is sent whenever the connection comes (back). `saved`
 * tells whether a reload would lose nothing: the server holds the text, or,
 * while disconnected, browser storage does.
 */
export function useMessageDraft(key: () => DraftKey, draft: Ref<string>, saved: Ref<boolean>, dashboard: Dashboard | null): void {
    let current: DraftKey = key()
    /** Revision of the newest local edit the server has not acknowledged. */
    const pending = ref<number | null>(null)
    const stored = ref(true)
    let timer: ReturnType<typeof setTimeout> | undefined
    let applying = false
    let unwatch: () => void = () => {}

    function keep(local: LocalDraft): void {
        const id = storageId(current)
        // Without a server nothing needs a cleared draft remembered.
        if (!local.text && (!local.dirty || dashboard === null)) {
            removeItem(id)
            stored.value = true
        } else stored.value = writeItem(id, JSON.stringify(local))
    }

    function send(): void {
        if (timer !== undefined) clearTimeout(timer)
        timer = undefined
        if (pending.value === null || dashboard === null) return
        dashboard.sendDraft(current, draft.value, pending.value)
    }

    function apply(text: string): void {
        applying = true
        draft.value = text
        applying = false
    }

    function open(next: DraftKey): void {
        if (timer !== undefined) send()
        unwatch()
        current = next
        const local = readLocal(storageId(next))
        apply(local?.text ?? "")
        stored.value = true
        pending.value = local?.dirty && dashboard !== null ? ++tabRevision : null
        if (dashboard === null) return
        unwatch = dashboard.watchDraft(next, {
            onDraft(content) {
                // This tab's newer edit is (or is about to be) on its way and wins by server order.
                if (pending.value !== null) return
                apply(content)
                keep({text: content, dirty: false})
            },
            onAck(clientRevision) {
                if (pending.value === null || clientRevision < pending.value) return
                pending.value = null
                keep({text: draft.value, dirty: false})
            },
        })
        send()
    }

    // Restore synchronously on a session switch so the change is never written under the wrong key.
    watch(() => storageId(key()), () => open(key()), {immediate: true, flush: "sync"})
    watch(draft, value => {
        if (applying) return
        pending.value = dashboard === null ? null : ++tabRevision
        keep({text: value, dirty: true})
        if (dashboard === null) return
        if (timer !== undefined) clearTimeout(timer)
        timer = undefined
        if (!value) send()
        else timer = setTimeout(send, DRAFT_SEND_DELAY_MS)
    }, {flush: "sync"})
    watch(() => dashboard?.state.connected, connected => { if (connected && timer === undefined) send() }, {flush: "sync"})
    watchEffect(() => {
        const connected = dashboard?.state.connected ?? false
        saved.value = connected ? pending.value === null : stored.value
    }, {flush: "sync"})
    onScopeDispose(() => {
        if (timer !== undefined) send()
        unwatch()
    })
}
