import {ref, watch, onScopeDispose, type Ref} from "vue"

const drafts = new Map<symbol, boolean>()
export const hasUnsentWork = ref(false)
export const updateReady = ref(false)

/** Track only live, unsent input; disposing a reader releases its contribution. */
export function trackUnsentWork(source: Ref<boolean>): void {
    const id = Symbol()
    function update(value: boolean) {
        drafts.set(id, value)
        hasUnsentWork.value = [...drafts.values()].some(Boolean)
    }
    watch(source, update, {immediate: true, flush: "sync"})
    onScopeDispose(() => {
        drafts.delete(id)
        hasUnsentWork.value = [...drafts.values()].some(Boolean)
    }, true)
}
