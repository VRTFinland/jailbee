import {watch, type Ref} from "vue"
import {readItem, removeItem, writeItem} from "../storage"

const namespace = "jailbee:message-draft:"

/** Keep the free-message draft per session in browser storage (best effort). */
export function useMessageDraft(key: () => string[], draft: Ref<string>): void {
    const storageKey = () => namespace + JSON.stringify(key())
    // Restore synchronously on a session switch so the change is never written under the wrong key.
    watch(storageKey, id => { draft.value = readItem(id) ?? "" }, {immediate: true, flush: "sync"})
    watch(draft, value => {
        if (value) writeItem(storageKey(), value)
        else removeItem(storageKey())
    }, {flush: "sync"})
}
