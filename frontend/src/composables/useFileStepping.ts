import {computed, onBeforeUnmount, shallowRef, ref, watch, type Ref} from "vue"
import {apiFetch} from "../api"
import type {FileEntry} from "../fileTypes"

type Listing =
    | {state: "loading" | "error"}
    | {state: "ready"; files: string[]; truncated: boolean}

export function useFileStepping(path: Ref<string>, container: Ref<string>, hidden: Ref<boolean>, metadata: Ref<FileEntry | null>, navigate: (path: string) => void, enabled: () => boolean) {
    const revision = ref(0)
    // Keep a file's requested name and parent; the resolved path can point
    // across directories through a symlink. Directory views show the resolved path.
    const headerPath = computed(() => metadata.value?.kind === "directory" ? metadata.value.path : path.value)
    const folder = computed(() => {
        if (metadata.value?.kind === "directory") return null
        if (!path.value.startsWith("/") && !path.value.startsWith("~/")) return null
        const parent = path.value.slice(0, path.value.lastIndexOf("/"))
        return parent === "~" ? "~/" : parent || "/"
    })
    const key = computed(() => folder.value && container.value
        ? JSON.stringify([container.value, folder.value, hidden.value, revision.value]) : null)
    const listing = shallowRef<{key: string; result: Listing} | null>(null)
    const current = computed(() => listing.value?.key === key.value ? listing.value.result : null)
    const siblings = computed(() => current.value?.state === "ready" ? current.value.files : [])
    const truncated = computed(() => current.value?.state === "ready" && current.value.truncated)
    const index = computed(() => siblings.value.indexOf(headerPath.value))
    const status = computed(() => {
        switch (current.value?.state) {
            case "loading": return "Loading file navigation..."
            case "ready": return index.value < 0 ? "File not in folder listing." : ""
            case "error": return "File navigation unavailable. Refresh to retry."
            default: return ""
        }
    })
    let controller: AbortController | undefined
    watch([key, metadata], async ([nextKey, entry]) => {
        if (listing.value?.key === nextKey) return
        controller?.abort()
        listing.value = null
        // The reader clears metadata as the route changes. Reuse an existing
        // same-folder listing, but don't start a new one until the entry is known.
        const directory = folder.value
        if (!nextKey || !entry || !directory) return
        const request = controller = new AbortController()
        listing.value = {key: nextKey, result: {state: "loading"}}
        try {
            const query = new URLSearchParams({path: directory, show_hidden: String(hidden.value)})
            const result = await apiFetch<FileEntry>(`/api/containers/${encodeURIComponent(container.value)}/files/entry?${query}`, {signal: request.signal})
            if (request.signal.aborted) return
            if (result.kind !== "directory") throw new Error("Not a directory")
            const files = result.entries.filter(item => item.type === "file" && item.navigable !== false)
                .map(item => `${directory.endsWith("/") ? directory : directory + "/"}${item.name}`)
            listing.value = {key: nextKey, result: {state: "ready", files, truncated: result.truncated}}
        } catch {
            if (!request.signal.aborted) listing.value = {key: nextKey, result: {state: "error"}}
        }
    }, {flush: "post"})
    onBeforeUnmount(() => controller?.abort())
    function step(delta: number) {
        const next = index.value >= 0 ? siblings.value[index.value + delta] : undefined
        if (!next || !enabled()) return false
        navigate(next)
        return true
    }
    function onKeydown(event: KeyboardEvent) {
        if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
        const target = event.target
        if (target instanceof Element) {
            if (target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="menu"], [data-radix-popper-content-wrapper], [data-reka-popper-content-wrapper]')) return
            const navigation = target.closest('nav, [role="navigation"]')
            if (navigation && !navigation.hasAttribute('data-file-path-header')) return
            const dialog = target.closest('[role="dialog"]')
            if (dialog && dialog !== event.currentTarget) return
        }
        if (window.getSelection()?.toString()) return
        const delta = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0
        if (delta && step(delta)) { event.preventDefault(); event.stopPropagation() }
    }
    return {headerPath, siblings, index, truncated, status, step, onKeydown, refresh: () => { revision.value++ }}
}
