<script setup lang="ts">
import {ref, watch} from 'vue'
import {apiFetch} from '../api'
import {settings} from '../settings'
import type {FileSession} from '../fileTypes'

const props = defineProps<{container: string; path: string; session?: FileSession; refresh: number}>()
const frame = ref<{url: string; scripts: boolean} | null>(null)
const error = ref('')
const previewErrors: Record<string, string> = {
    container_stopped: 'Container stopped.',
    not_found: 'The HTML file or one of its local assets is missing or unavailable.',
    invalid_path: 'The preview requires local assets to use relative paths without parent traversal or symlinks.',
    permission_denied: 'The container user cannot read the HTML file or one of its local assets.',
    too_large: 'HTML preview exceeds the size limit.',
    too_many_assets: 'HTML preview links to too many local assets.',
    preview_timeout: 'Loading the HTML preview took too long.',
}
watch([() => props.container, () => props.path, () => props.session?.prefix,
    () => props.session?.agent, () => props.session?.session_id, () => props.refresh,
    () => settings.runArtifactScripts],
    async ([container, path, prefix, agent, session_id, , scripts], _, cleanup) => {
        const abort = new AbortController()
        cleanup(() => abort.abort())
        frame.value = null
        error.value = ''
        try {
            const result = await apiFetch<{url: string}>(`/api/containers/${encodeURIComponent(container)}/files/artifact/frame`, {
                method: 'POST', signal: abort.signal, body: JSON.stringify({path, scripts, prefix, agent, session_id}),
            })
            if (!/^\/api\/artifact-frame\/(?:scripts|static)\/[A-Za-z0-9_-]+$/.test(result.url)) throw new Error('Invalid preview URL')
            if (!abort.signal.aborted) frame.value = {...result, scripts}
        } catch (cause) {
            if (abort.signal.aborted) return
            const code = /"code"\s*:\s*"([a-z_]+)"/.exec(String(cause))?.[1]
            error.value = (code && previewErrors[code]) || 'Unable to open the HTML preview.'
        }
    }, {immediate: true},
)
watch(() => settings.runArtifactScripts, enabled => {
    if (!enabled && frame.value?.scripts) frame.value = null
}, {flush: 'sync'})
</script>

<template>
    <div class="artifact-preview">
        <p v-if="!settings.runArtifactScripts" class="script-hint">Scripts are off. <RouterLink :to="{name: 'settings', hash: '#html-preview-scripts'}">Settings</RouterLink></p>
        <p v-if="error" role="alert">{{ error }}</p>
        <iframe v-else-if="frame" :key="frame.url" :src="frame.url" :sandbox="frame.scripts ? 'allow-scripts' : ''" referrerpolicy="no-referrer" :title="`HTML preview: ${path.split('/').pop()}`" />
        <p v-else role="status">Loading HTML preview...</p>
    </div>
</template>

<style scoped>
.artifact-preview iframe { display: block; width: 100%; height: var(--md-layout-image-full-height); border: 1px solid var(--md-outline-variant); }
.script-hint { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
</style>
