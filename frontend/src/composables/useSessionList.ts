import {ref, watch} from "vue"
import {useRoute} from "vue-router"
import {settings} from "../settings"

/** Per-visit filtering of a session list: the saved preference applies again on each visit. */
export function useSessionList() {
    const route = useRoute()
    const liveOnly = ref(settings.liveSessionsOnly)
    watch(() => route.path, () => { liveOnly.value = settings.liveSessionsOnly }, {flush: "sync"})

    return {liveOnly}
}
