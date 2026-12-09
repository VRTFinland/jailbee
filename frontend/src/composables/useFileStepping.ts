import {computed, ref, watch, type Ref} from "vue"
import {apiFetch} from "../api"
import type {FileEntry} from "../fileTypes"

export function useFileStepping(path: Ref<string>, container: Ref<string>, hidden: Ref<boolean>, metadata: Ref<FileEntry | null>, navigate: (path: string) => void, enabled: () => boolean) {
    const siblings = ref<string[]>([])
    const truncated = ref(false)
    const status = ref("")
    const revision = ref(0)
    const resolvedPath = computed(() => metadata.value?.path ?? path.value)
    const folder = computed(() => {
        if (!path.value || metadata.value?.kind === "directory" || (!path.value.startsWith("/") && !metadata.value)) return null
        const file = path.value.startsWith("/") ? path.value : resolvedPath.value
        return file.slice(0, file.lastIndexOf("/")) || "/"
    })
    const index = computed(() => siblings.value.indexOf(path.value.startsWith("/") ? path.value : resolvedPath.value))
    let cache: {key: string; result: Promise<FileEntry>} | undefined
    watch([folder, container, hidden, revision], async ([directory, name, showHidden], _, onCleanup) => {
        if (!directory || !name) {
            if (!path.value || metadata.value?.kind === "directory") cache = undefined
            siblings.value = []
            status.value = ""
            truncated.value = false
            return
        }
        const key = JSON.stringify([name, directory, showHidden, revision.value])
        if (cache?.key !== key) {
            const query = new URLSearchParams({path: directory, show_hidden: String(showHidden)})
            cache = {key, result: apiFetch<FileEntry>(`/api/containers/${encodeURIComponent(name)}/files/entry?${query}`)}
        }
        const request = cache
        let cancelled = false
        onCleanup(() => { cancelled = true })
        siblings.value = []
        status.value = "Loading file navigation..."
        truncated.value = false
        try {
            const result = await request.result
            if (cancelled) return
            if (result.kind !== "directory") throw new Error("Not a directory")
            siblings.value = result.entries.filter(item => item.type === "file").map(item => `${directory === "/" ? "" : directory}/${item.name}`)
            truncated.value = result.truncated
            status.value = siblings.value.includes(path.value.startsWith("/") ? path.value : resolvedPath.value) ? "" : "File not in folder listing."
        } catch {
            if (cache === request) cache = undefined
            if (!cancelled) status.value = "File navigation unavailable. Refresh to retry."
        }
    }, {immediate: true})
    function step(delta: number) {
        const next = index.value >= 0 ? siblings.value[index.value + delta] : undefined
        if (!next || !enabled()) return false
        navigate(next)
        return true
    }
    function onKeydown(event: KeyboardEvent) {
        if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
        const target = event.target
        if (target instanceof Element && target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="menu"], [role="navigation"], nav, [data-radix-popper-content-wrapper], [data-reka-popper-content-wrapper]')) return
        if (target instanceof Element && target.closest('[role="dialog"]') && !(event.currentTarget instanceof Element)) return
        if (window.getSelection()?.toString()) return
        const delta = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0
        if (delta && step(delta)) { event.preventDefault(); event.stopPropagation() }
    }
    return {siblings, index, truncated, status, step, onKeydown, refresh: () => { revision.value++ }}
}
