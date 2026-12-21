<script setup lang="ts">
import {computed, shallowRef, ref, watch} from 'vue'
import {apiFetch, Locked, Unauthorized} from '../api'
import {settings} from '../settings'
import type {FileSession} from '../fileTypes'

type RevisionWatch = {revision: string; dependencies: string[]; proof: string}
type IssuedFrame = {url?: string; revision?: string; watch?: RevisionWatch}
type PreviewFrame = {url: string; scripts: boolean; watch?: RevisionWatch}

const CHECK_INTERVAL = 4000
const REQUEST_TIMEOUT = 25000
const props = defineProps<{container: string; path: string; session?: FileSession; refresh: number}>()
const displayed = shallowRef<PreviewFrame | null>(null)
const candidate = shallowRef<PreviewFrame | null>(null)
const frames = computed(() => [displayed.value, candidate.value].filter(frame => frame !== null))
const error = ref('')
let finishLoad: ((url: string) => void) | undefined
const previewErrors: Record<string, string> = {
    container_stopped: 'Container stopped.',
    feature_disabled: 'Container files are disabled.',
    not_found: 'The HTML file or one of its local assets is missing or unavailable.',
    invalid_path: 'The preview requires local assets to use relative paths without parent traversal or symlinks.',
    permission_denied: 'The container user cannot read the HTML file or one of its local assets.',
    too_large: 'HTML preview exceeds the size limit.',
    too_many_assets: 'HTML preview links to too many local assets.',
    preview_timeout: 'Loading the HTML preview took too long.',
}
const accessLossCodes = new Set(['container_stopped', 'feature_disabled', 'not_found', 'permission_denied', 'invalid_path', 'unsupported_type'])

// Resource Timing reports the browser's own delivery result for the unique URL.
// A load event by itself reports HTTP/network failures too. No document message
// or access to the sandboxed document participates in this decision.
function delivered(entry: PerformanceResourceTiming): boolean {
    const receipt = entry.serverTiming?.find(metric => metric.name === 'jailbee-preview')
    return entry.initiatorType === 'iframe' && (entry.responseStatus === undefined || entry.responseStatus === 200)
        && receipt !== undefined && entry.decodedBodySize === receipt.duration
}

function loadFrame(frame: PreviewFrame, signal: AbortSignal): Promise<boolean> {
    return new Promise(resolve => {
        const absoluteUrl = new URL(frame.url, location.href).href
        const succeeded = (entries: PerformanceEntry[]) => entries.some(entry =>
            entry.name === absoluteUrl && delivered(entry as PerformanceResourceTiming),
        )
        // Observe this delivery even if a long-running dashboard filled its timing buffer.
        let verified = false
        const observer = new PerformanceObserver(list => { verified ||= succeeded(list.getEntries()) })
        observer.observe({entryTypes: ['resource']})
        const finish = (loaded: boolean) => {
            observer.disconnect()
            clearTimeout(timer)
            signal.removeEventListener('abort', abort)
            finishLoad = undefined
            resolve(loaded)
        }
        const abort = () => finish(false)
        const timer = setTimeout(abort, REQUEST_TIMEOUT)
        finishLoad = url => {
            if (url === frame.url) finish(verified || succeeded(observer.takeRecords())
                || succeeded(performance.getEntriesByName(absoluteUrl, 'resource')))
        }
        signal.addEventListener('abort', abort, {once: true})
        candidate.value = frame
    })
}

const target = computed(() => JSON.stringify([props.container, props.path, props.session?.prefix,
    props.session?.agent, props.session?.session_id]))
watch([target, () => props.refresh, () => settings.runArtifactScripts],
    ([identity, , scripts], [previous], cleanup) => {
        const controller = new AbortController()
        const {signal} = controller
        let timer: ReturnType<typeof setTimeout> | undefined
        let loading = false
        let retryAt = 0
        cleanup(() => {
            controller.abort()
            clearTimeout(timer)
            candidate.value = null
        })
        if (identity !== previous || (!scripts && displayed.value?.scripts)) displayed.value = null
        error.value = ''
        const {container, path, session} = props
        const endpoint = `/api/containers/${encodeURIComponent(container)}/files/artifact`
        const request = <T,>(kind: 'frame' | 'revision', extra = {}) => apiFetch<T>(`${endpoint}/${kind}`, {
            method: 'POST', signal: AbortSignal.any([signal, AbortSignal.timeout(REQUEST_TIMEOUT)]),
            body: JSON.stringify({path, scripts, ...session, ...extra}),
        })
        const codeOf = (cause: unknown) => /"code"\s*:\s*"([a-z_]+)"/.exec(String(cause))?.[1] ?? ''
        const sessionLost = (cause: unknown) => cause instanceof Unauthorized || cause instanceof Locked
        const stop = (code: string) => {
            displayed.value = null
            candidate.value = null
            controller.abort()
            clearTimeout(timer)
            error.value = previewErrors[code] ?? 'Access to this HTML preview was lost.'
        }

        async function replace(known_revision?: string) {
            loading = true
            try {
                const result = await request<IssuedFrame>('frame', {known_revision})
                if (signal.aborted) return
                if (known_revision && result.revision === known_revision && !result.url) return
                const mode = scripts ? 'scripts' : 'static'
                if (!result.url || !new RegExp(`^/api/artifact-frame/${mode}/[A-Za-z0-9_-]+$`).test(result.url)) {
                    throw new Error('Invalid preview URL')
                }
                const next = {url: result.url, scripts, watch: result.watch}
                if (!await loadFrame(next, signal)) throw new Error('Preview delivery failed')
                if (signal.aborted) return
                displayed.value = next
                retryAt = 0
                error.value = ''
            } catch (cause) {
                if (signal.aborted) return
                const code = codeOf(cause)
                if (sessionLost(cause) || (displayed.value && !displayed.value.watch && accessLossCodes.has(code))) stop(code)
                else {
                    error.value = previewErrors[code] ?? 'Unable to load the HTML preview.'
                    retryAt = Date.now() + 2 * CHECK_INTERVAL
                }
            } finally {
                if (!signal.aborted) candidate.value = null
                loading = false
            }
        }

        function schedule() {
            if (!signal.aborted && displayed.value?.watch) timer = setTimeout(check, CHECK_INTERVAL)
        }

        async function check() {
            const current = displayed.value
            if (!current?.watch || signal.aborted) return
            try {
                const {revision} = await request<{revision: string}>('revision', {...current.watch, scripts: current.scripts})
                if (!signal.aborted && displayed.value === current && !loading && Date.now() >= retryAt) {
                    if (revision !== current.watch.revision || scripts !== current.scripts) {
                        void replace(scripts === current.scripts ? current.watch.revision : undefined)
                    } else {
                        error.value = ''
                    }
                }
            } catch (cause) {
                if (signal.aborted) return
                const code = codeOf(cause)
                if (sessionLost(cause) || (displayed.value === current && accessLossCodes.has(code))) stop(code)
                else if (displayed.value === current) error.value = 'Unable to check for HTML preview updates.'
            } finally {
                schedule()
            }
        }

        if (displayed.value?.watch) {
            schedule()
            void replace()
        } else {
            void replace().then(schedule)
        }
    }, {immediate: true},
)
watch(() => settings.runArtifactScripts, enabled => {
    if (!enabled) {
        if (displayed.value?.scripts) displayed.value = null
        if (candidate.value?.scripts) candidate.value = null
    }
}, {flush: 'sync'})
</script>

<template>
    <div class="artifact-preview">
        <p v-if="!settings.runArtifactScripts" class="script-hint">Scripts are off. <RouterLink :to="{name: 'settings', hash: '#html-preview-scripts'}">Settings</RouterLink></p>
        <p v-if="error" role="alert">{{ error }} <span v-if="displayed">The previous preview is still open.</span></p>
        <p v-else-if="!displayed" role="status">Loading HTML preview...</p>
        <iframe v-for="frame in frames" :key="frame.url" :src="frame.url" :sandbox="frame.scripts ? 'allow-scripts' : ''"
            referrerpolicy="no-referrer" :title="`HTML preview: ${path.split('/').pop()}`"
            :class="{'pending-frame': frame === candidate}" :inert="frame === candidate"
            @load="finishLoad?.(frame.url)" />
    </div>
</template>

<style scoped>
.artifact-preview { position: relative; }
.artifact-preview iframe { display: block; width: 100%; height: var(--md-layout-image-full-height); border: 1px solid var(--md-outline-variant); }
.pending-frame { position: absolute; inset: 0; visibility: hidden; }
.script-hint { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
</style>
