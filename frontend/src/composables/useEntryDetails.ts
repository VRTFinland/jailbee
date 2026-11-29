// What the transcript list leaves out (withheld agent context, thinking text,
// tool inputs), fetched per entry the first time it is opened and kept for the
// session. All HTML is the server's sanitised rendering.
import {ref, type Ref} from "vue"

import {apiFetch} from "../api"
import type {EntryContent} from "../protocol"

export interface EntryDetails {
    /** Fetched HTML by entry id. */
    content: Ref<Record<string, string>>
    /** Entry ids whose fetch failed (retried on the next open). */
    failed: Ref<Record<string, boolean>>
    /** Fetch an entry's detail unless already held; resolves once settled. */
    load(id: string): Promise<void>
    reset(): void
}

/** `path` is the transcript's REST path without the leading `/api/repos/`. */
export function useEntryDetails(path: () => string): EntryDetails {
    const content = ref<Record<string, string>>({})
    const failed = ref<Record<string, boolean>>({})
    const inflight = new Map<string, Promise<void>>()
    let generation = 0

    function load(id: string): Promise<void> {
        if (id in content.value) return Promise.resolve()
        const running = inflight.get(id)
        if (running) return running
        const current = generation
        const request = apiFetch<EntryContent>(`/api/repos/${path()}/entries/${encodeURIComponent(id)}`)
            .then(body => {
                if (current !== generation) return
                content.value[id] = body.html
                failed.value[id] = false
            })
            .catch(() => {
                if (current === generation) failed.value[id] = true
            })
            .finally(() => inflight.delete(id))
        inflight.set(id, request)
        return request
    }

    function reset() {
        generation++
        inflight.clear()
        content.value = {}
        failed.value = {}
    }

    return {content, failed, load, reset}
}
