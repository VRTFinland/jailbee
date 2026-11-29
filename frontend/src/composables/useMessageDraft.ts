import {watch, type Ref} from "vue"
import {readItem, removeItem, writeItem} from "../storage"

const namespace = "jailbee:message-draft:"

/**
 * Keep the free-message draft per session in browser storage (best effort);
 * `saved` tells whether storage holds the current draft, so a reload loses nothing.
 */
export function useMessageDraft(key: () => string[], draft: Ref<string>, saved?: Ref<boolean>): void {
    const storageKey = () => namespace + JSON.stringify(key())
    // Restore synchronously on a session switch so the change is never written under the wrong key.
    watch(storageKey, id => {
        const stored = readItem(id)
        draft.value = stored ?? ""
        if (saved) saved.value = stored !== null
    }, {immediate: true, flush: "sync"})
    watch(draft, value => {
        const stored = value ? writeItem(storageKey(), value) : (removeItem(storageKey()), false)
        if (saved) saved.value = stored
    }, {flush: "sync"})
}
