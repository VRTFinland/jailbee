<script setup lang="ts">
import {computed, shallowRef, ref, watch} from 'vue'
import {apiFetch, Locked, Unauthorized} from '../api'
import {settings} from '../settings'
import type {FileSession} from '../fileTypes'
import {useDashboard} from '../dashboard'

type RevisionWatch = {revision: string; dependencies: string[]; proof: string}
type IssuedFrame = {url?: string; revision?: string; watch?: RevisionWatch}
type PreviewFrame = {url: string; scripts: boolean; watch?: RevisionWatch}

const CHECK_INTERVAL = 4000
const MAX_CHECK_INTERVAL = 16000
const DEPENDENCY_GRACE_CHECKS = 3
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
    preview_absolute_path_required: 'Use an absolute container path, not ~/..., for HTML previews.',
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

function loadFrame(frame: PreviewFrame, signal: AbortSignal, receipt: () => Promise<boolean>): Promise<boolean> {
    return new Promise(resolve => {
        const absoluteUrl = new URL(frame.url, location.href).href
        const succeeded = (entries: PerformanceEntry[]) => entries.some(entry =>
            entry.name === absoluteUrl && delivered(entry as PerformanceResourceTiming),
        )
        // Observe this delivery even if a long-running dashboard filled its timing buffer.
        let verified = false
        const useTiming = window.isSecureContext && typeof PerformanceResourceTiming !== 'undefined'
            && 'serverTiming' in PerformanceResourceTiming.prototype && typeof PerformanceObserver !== 'undefined'
        const observer = useTiming
            ? new PerformanceObserver(list => { verified ||= succeeded(list.getEntries()) })
            : undefined
        observer?.observe({entryTypes: ['resource']})
        let settled = false
        const finish = (loaded: boolean) => {
            if (settled) return
            settled = true
            observer?.disconnect()
            clearTimeout(timer)
            signal.removeEventListener('abort', abort)
            finishLoad = undefined
            resolve(loaded)
        }
        const abort = () => finish(false)
        const timer = setTimeout(abort, REQUEST_TIMEOUT)
        finishLoad = url => {
            if (url !== frame.url) return
            if (observer) finish(verified || succeeded(observer.takeRecords())
                || succeeded(performance.getEntriesByName(absoluteUrl, 'resource')))
            else {
                // The load event also fires for HTTP errors. Confirm that the
                // server sent this ticket's authenticated, sandboxed response.
                finishLoad = undefined
                void receipt().then(finish, abort)
            }
        }
        signal.addEventListener('abort', abort, {once: true})
        candidate.value = frame
    })
}

const target = computed(() => JSON.stringify([props.container, props.path, props.session?.prefix,
    props.session?.agent, props.session?.session_id]))
const dashboard = useDashboard()
const containerRunning = computed(() => dashboard?.state.view?.repos
    .flatMap(repo => repo.containers).find(row => row.name === props.container)?.state === 'Running')
const retry = ref(0)
let stoppedRevision: string | undefined
watch(containerRunning, running => {
    if (running && error.value === previewErrors.container_stopped) retry.value++
})
watch([target, () => props.refresh, () => settings.runArtifactScripts, retry],
    ([identity, refresh, scripts, attempt], [previous, previousRefresh, previousScripts, previousAttempt], cleanup) => {
        const recovering = identity === previous && refresh === previousRefresh && scripts === previousScripts && attempt !== previousAttempt
        const knownRevision = recovering ? stoppedRevision : undefined
        stoppedRevision = undefined
        const controller = new AbortController()
        const {signal} = controller
        let timer: ReturnType<typeof setTimeout> | undefined
        let watched: PreviewFrame | null = displayed.value
        let busy = false
        let interval = CHECK_INTERVAL
        let dependencyChecks = 0
        cleanup(() => {
            controller.abort()
            clearTimeout(timer)
            document.removeEventListener('visibilitychange', visibilityChanged)
            candidate.value = null
        })
        if (identity !== previous || (!scripts && displayed.value?.scripts)) {
            displayed.value = null
            watched = null
        }
        error.value = ''
        const {container, path, session} = props
        const endpoint = `/api/containers/${encodeURIComponent(container)}/files/artifact`
        const init = () => ({method: 'POST', signal: AbortSignal.any([signal, AbortSignal.timeout(REQUEST_TIMEOUT)])})
        const request = <T,>(kind: 'frame' | 'revision', extra = {}) => apiFetch<T>(`${endpoint}/${kind}`, {
            ...init(), body: JSON.stringify({path, scripts, ...session, ...extra}),
        })
        const codeOf = (cause: unknown) => /"code"\s*:\s*"([a-z_]+)"/.exec(String(cause))?.[1] ?? ''
        const sessionLost = (cause: unknown) => cause instanceof Unauthorized || cause instanceof Locked
        const stop = (code: string) => {
            if (code === 'container_stopped') stoppedRevision = watched?.watch?.revision
            displayed.value = null
            watched = null
            candidate.value = null
            controller.abort()
            clearTimeout(timer)
            error.value = previewErrors[code] ?? 'Access to this HTML preview was lost.'
        }
        const backoff = () => { interval = Math.min(2 * interval, MAX_CHECK_INTERVAL) }

        async function replace(extra: {known_revision?: string; reload?: boolean; background?: boolean} = {}) {
            try {
                const result = await request<IssuedFrame>('frame', extra)
                if (signal.aborted) return
                if (extra.known_revision && result.revision === extra.known_revision && !result.url) return
                const mode = scripts ? 'scripts' : 'static'
                if (!result.url || !new RegExp(`^/api/artifact-frame/${mode}/[A-Za-z0-9_-]+$`).test(result.url)) {
                    throw new Error('Invalid preview URL')
                }
                const next = {url: result.url, scripts, watch: result.watch}
                const receipt = async () => {
                    const url = next.url.replace('/api/artifact-frame/', '/api/artifact-receipt/')
                    return (await apiFetch<{delivered: boolean}>(url, init())).delivered
                }
                if (!await loadFrame(next, signal, receipt)) throw new Error('Preview delivery failed')
                if (signal.aborted) return
                displayed.value = next
                watched = next
                interval = CHECK_INTERVAL
                dependencyChecks = 0
                error.value = ''
            } catch (cause) {
                if (signal.aborted) return
                const code = codeOf(cause)
                if (sessionLost(cause) || code === 'container_stopped' || (displayed.value && !watched?.watch && accessLossCodes.has(code))) stop(code)
                else {
                    error.value = previewErrors[code] ?? 'Unable to load the HTML preview.'
                    backoff()
                }
            } finally {
                if (!signal.aborted) candidate.value = null
            }
        }

        function schedule() {
            clearTimeout(timer)
            if (!signal.aborted && !busy && watched?.watch && document.visibilityState !== 'hidden') {
                timer = setTimeout(check, interval)
            }
        }

        function visibilityChanged() {
            if (document.visibilityState !== 'hidden') interval = CHECK_INTERVAL
            schedule()
        }

        async function check() {
            const current = watched
            if (!current?.watch || signal.aborted || document.visibilityState === 'hidden') return
            busy = true
            try {
                const {revision} = await request<{revision: string}>('revision', {...current.watch, scripts: current.scripts})
                if (signal.aborted) return
                dependencyChecks = 0
                if (!displayed.value || revision !== current.watch.revision || scripts !== current.scripts) {
                    await replace({known_revision: current.watch.revision, reload: !displayed.value || scripts !== current.scripts})
                } else {
                    error.value = ''
                    backoff()
                }
            } catch (cause) {
                if (signal.aborted) return
                const code = codeOf(cause)
                if (sessionLost(cause) || accessLossCodes.has(code)) stop(code)
                else if (code === 'dependency_not_found' || code === 'dependency_permission_denied') {
                    // Keep the running frame only for a bounded grace period.
                    // Continue following so a completed publish can recover.
                    if (++dependencyChecks >= DEPENDENCY_GRACE_CHECKS) displayed.value = null
                    error.value = previewErrors[code === 'dependency_not_found' ? 'not_found' : 'permission_denied']
                    backoff()
                } else {
                    error.value = 'Unable to check for HTML preview updates.'
                    backoff()
                }
            } finally {
                busy = false
                schedule()
            }
        }

        document.addEventListener('visibilitychange', visibilityChanged)
        busy = true
        void replace(recovering ? {background: true, known_revision: knownRevision, reload: !!knownRevision} : {}).finally(() => {
            busy = false
            schedule()
        })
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
