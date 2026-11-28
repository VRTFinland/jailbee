<script setup lang="ts">
import {ref, watch} from "vue"
import {apiFetch} from "../api"

const props = defineProps<{container: string; path: string}>()
export type FileEntry = {path: string; kind: string; size: number; mtime: number; text: string}
const entry = ref<FileEntry | null>(null)
const error = ref("")
const messages: Record<string, string> = {
    not_found: "File not found.", permission_denied: "Permission denied.",
    too_large: "This file exceeds the view size limit.", container_stopped: "Container stopped.",
    feature_disabled: "Container files are disabled.", invalid_path: "Invalid file path.",
    unsupported_type: "This entry is not a regular file.",
    invalid_output: "The container returned invalid file data.",
}
watch(() => [props.container, props.path], async (_, __, onCleanup) => {
    let stale = false
    onCleanup(() => { stale = true })
    entry.value = null
    error.value = ""
    try {
        const query = new URLSearchParams({path: props.path})
        const data = await apiFetch<FileEntry>(`/api/containers/${encodeURIComponent(props.container)}/files/entry?${query}`)
        if (!stale) entry.value = data
    } catch (cause) {
        if (stale) return
        const code = /"code"\s*:\s*"([a-z_]+)"/.exec(String(cause))?.[1]
        error.value = messages[code ?? ""] ?? "Unable to read this file."
    }
}, {immediate: true})
</script>

<template>
    <p v-if="error" role="alert">{{ error }}</p>
    <pre v-else-if="entry" class="container-file-text">{{ entry.text }}</pre>
    <p v-else role="status">Loading file...</p>
</template>

<style scoped>
.container-file-text {
    font-family: var(--md-font-mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
