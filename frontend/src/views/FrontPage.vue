<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import IconButton from "../components/ui/IconButton.vue"
import {computed, onBeforeUnmount, ref, watch} from "vue"
import {useRouter} from "vue-router"
import ListDetails from "../components/ListDetails.vue"
import Dialog from "../components/ui/Dialog.vue"
import type {ContainerDetailsView} from "../protocol"
import RepoList from "../components/RepoList.vue"
import PageNav from "../components/PageNav.vue"
import {usePager} from "../composables/usePager"
import {useMediaQuery} from "../composables/usePhoneWidth"
import {useContainerLayout} from "../composables/useContainerLayout"
import {rootZoom} from "../composables/rootZoom"
import {useSlowView} from "../composables/useSlowView"
import {useDashboard} from "../dashboard"
import {settings, updateSettings} from "../settings"

const props = withDefaults(defineProps<{refreshMs?: number}>(), {refreshMs: 60_000})

const dashboard = useDashboard()
const readableTop = ref(0)
const repoList = ref<InstanceType<typeof RepoList>>()
const tableViewport = () => repoList.value?.tableViewport ?? null
const pager = usePager(
    () => tableViewport()?.querySelector('thead')?.getBoundingClientRect().height ?? readableTop.value,
    undefined, undefined, tableViewport,
)
const eink = computed(() => settings.displayProfile === "eink")
const pageNavInset = computed(() => {
    const right = pager.bounds.value?.right
    return eink.value && right !== undefined ? Math.max(0, (window.innerWidth - right) / rootZoom()) : 0
})
const layout = useContainerLayout()
const alternateLayout = computed(() => layout.value === "list" ? "cards" : "list")
// E-ink: the list is a displayed copy refreshed slowly or on demand.
const {shown: view, refresh} = useSlowView(
    () => dashboard?.state.view ?? null,
    () => eink.value,
    () => props.refreshMs,
)
const router = useRouter()
const cursor = ref<string | null>(null)
const docked = useMediaQuery('(width >= 1200px)')
const overlayOpen = ref(false)
const selectionHeight = ref(0)
const paneOpen = computed(() => docked.value ? settings.detailsPaneOpen : overlayOpen.value)
const sectionRequest = ref<{name: string; section: string} | null>(null)
function selectCursor(name: string) {
    sectionRequest.value = null
    cursor.value = name
}
function showDetails(name: string, section?: string) {
    selectCursor(name)
    if (section) sectionRequest.value = {name, section}
    updateSettings({detailsPaneOpen: true})
}
watch([docked, layout], () => { overlayOpen.value = false })
const details = ref<ContainerDetailsView | null>(null)
const detailsError = ref('')
const pane = ref<HTMLElement>()
watch([sectionRequest, details, pane], ([request, loaded, surface]) => {
    if (!request || loaded?.name !== request.name || !surface) return
    const target = Array.from(surface.querySelectorAll<HTMLElement>('[data-section]'))
        .find(element => element.dataset.section === request.section)
    if (!target) return
    target.scrollIntoView?.({block: 'nearest'})
    sectionRequest.value = null
}, {flush: 'post'})
const cursorRepo = computed(() => view.value?.repos.find(repo => repo.containers.some(row => row.name === cursor.value)))
const cursorRow = computed(() => cursorRepo.value?.containers.find(row => row.name === cursor.value))
function openDetails() {
    if (docked.value) updateSettings({detailsPaneOpen: true})
    else overlayOpen.value = true
}
watch([cursor, paneOpen, layout], ([name, open, currentLayout], _old, onCleanup) => {
    details.value = null
    detailsError.value = ''
    if (!name || !open || currentLayout !== 'list') return
    const cancel = dashboard?.containerDetails(name, (value, error) => { details.value = value; detailsError.value = error ?? '' })
    onCleanup(() => cancel?.())
})
function openContainer(name: string) { void router.push({name: 'container', params: {name}}) }
const minPaneWidth = 280
const maxPaneWidth = 800
const draftPaneWidth = ref<number | null>(null)
const paneWidth = computed(() => draftPaneWidth.value ?? settings.detailsPaneWidth)
const clampPaneWidth = (width: number) => Math.round(Math.max(minPaneWidth, Math.min(maxPaneWidth, width)))
let stopResize: (() => void) | undefined
onBeforeUnmount(() => stopResize?.())
watch([docked, paneOpen, layout], () => stopResize?.())
function resizePane(event: PointerEvent) {
    if (event.button !== 0) return
    stopResize?.()
    const start = event.clientX
    const width = (event.currentTarget as HTMLElement).parentElement?.getBoundingClientRect().width
    const zoom = rootZoom()
    const initial = width ? width / zoom : settings.detailsPaneWidth
    const proposed = (e: PointerEvent) => clampPaneWidth(initial + (start - e.clientX) / zoom)
    const move = (e: PointerEvent) => {
        if (e.pointerId === event.pointerId) draftPaneWidth.value = proposed(e)
    }
    const release = (e: PointerEvent) => {
        if (e.pointerId !== event.pointerId) return
        if (draftPaneWidth.value !== null) updateSettings({detailsPaneWidth: proposed(e)})
        stopResize?.()
    }
    const cancel = (e: PointerEvent) => {
        if (e.pointerId === event.pointerId) stopResize?.()
    }
    stopResize = () => {
        draftPaneWidth.value = null
        window.removeEventListener('pointermove', move)
        window.removeEventListener('pointerup', release)
        window.removeEventListener('pointercancel', cancel)
        stopResize = undefined
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', release)
    window.addEventListener('pointercancel', cancel)
}
function resizePaneKey(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return
    const widths: Record<string, number> = {
        ArrowLeft: paneWidth.value + 16, ArrowRight: paneWidth.value - 16,
        Home: minPaneWidth, End: maxPaneWidth,
    }
    if (!Object.hasOwn(widths, event.key)) return
    event.preventDefault()
    stopResize?.()
    updateSettings({detailsPaneWidth: clampPaneWidth(widths[event.key])})
}
const status = computed(() => dashboard?.state.status ?? null)
const connected = computed(() => dashboard?.state.connected ?? false)
</script>

<template>
    <div :class="{'front-list': layout === 'list'}">
        <TitleBar @readable-top="readableTop = $event" title="JailBee" context="containers">
            <IconButton :icon="alternateLayout === 'cards' ? 'cards' : 'all'" :label="`Show ${alternateLayout}`"
                @click="updateSettings({containerLayout: alternateLayout})" />
            <ContainerFilter />
        </TitleBar>
        <div class="page" :class="{'list-layout': layout === 'list'}">
            <IconButton v-if="eink" class="refresh" icon="refresh" label="Refresh" @click="refresh" />

            <p v-if="!connected" class="notice">Connecting…</p>
            <p v-else-if="status" class="notice">{{ status }}</p>

            <main class="workspace">
                <div class="list-area">
                    <p v-if="view === null" class="muted">Waiting for the first update…</p>
                    <RepoList v-else ref="repoList" :view="view" :layout="layout" :cursor="cursor" :docked="docked" :show-filter-notice="false" @selection-height="selectionHeight = $event" @show-details="showDetails" @cursor="selectCursor" @open="openContainer" />
                </div>
                <template v-if="layout === 'list'">
                    <aside v-if="docked && paneOpen" id="list-details" ref="pane" class="details-pane" aria-label="Container details" :style="{width: `${paneWidth}px`}">
                        <div class="resize ui-focus-ring" role="separator" tabindex="0" aria-orientation="vertical"
                            aria-label="Resize container details" aria-controls="list-details" :aria-valuemin="minPaneWidth"
                            :aria-valuemax="maxPaneWidth" :aria-valuenow="paneWidth" :aria-valuetext="`${paneWidth} pixels`"
                            @pointerdown.prevent="resizePane" @keydown="resizePaneKey" />
                        <IconButton class="pane-toggle" icon="collapse-content" label="Collapse details" @click="updateSettings({detailsPaneOpen: false})" />
                        <ListDetails :name="cursor" :row="cursorRow" :prefix="cursorRepo?.prefix" :details="details" :error="detailsError" @open="openContainer" />
                    </aside>
                    <IconButton v-if="!paneOpen" class="floating-details" :class="{'clear-page-nav': eink}" :style="{'--selection-height': `${selectionHeight}px`, '--page-nav-inset': `${pageNavInset}px`}" variant="tonal" icon="expand-content" label="Expand details" @click="openDetails" />
                    <Dialog v-if="!docked" v-model:open="overlayOpen" placement="drawer" title="Container details" close-label="Close details">
                        <ListDetails :name="cursor" :row="cursorRow" :prefix="cursorRepo?.prefix" :details="details" :error="detailsError" @open="openContainer" />
                    </Dialog>
                </template>
            </main>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
.workspace { display: flex; align-items: flex-start; }
.details-pane { margin-inline-start: var(--md-space-16); }
.list-area { flex: 1; min-width: 0; }
.front-list { height: calc(100dvh / var(--interface-scale, 1) - var(--app-banner-height, 0px) - var(--safe-area-bottom)); display: flex; flex-direction: column; }
.list-layout { flex: 1 1 auto; width: 100%; min-height: 0; display: flex; flex-direction: column; }
.page.list-layout { padding-inline: 0; padding-bottom: 0; }
:global(:root[data-profile="eink"] .page.list-layout) { padding-inline: 0; padding-bottom: 0; }
.list-layout .workspace { flex: 1 1 auto; min-height: 0; align-items: stretch; }
.list-layout .list-area { display: flex; flex-direction: column; min-height: 0; }
.list-layout .details-pane { position: relative; top: auto; min-height: 0; max-height: 100%; }
.details-pane { position: sticky; top: calc(var(--title-bar-height) + var(--md-space-8)); flex: none; max-width: 40%; max-height: calc(100dvh - var(--title-bar-height) - var(--md-space-16)); overflow-y: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline); background: var(--md-surface-container-low); }
.resize { position: absolute; inset: 0 auto 0 0; width: var(--md-space-8); cursor: col-resize; touch-action: none; }
.pane-toggle { float: right; }
.floating-details { position: fixed; right: max(var(--md-space-16), env(safe-area-inset-right)); bottom: calc(max(var(--md-space-16), var(--safe-area-bottom)) + var(--selection-height) + var(--md-space-16)); z-index: var(--md-layer-sticky); }
.floating-details.clear-page-nav { right: calc(max(var(--md-space-16), env(safe-area-inset-right)) + var(--page-nav-inset) + var(--md-layout-page-tap-zone)); }
/* No content cap: the card grid fills the width, inside the page gutters. */
.page {
    margin: 0 auto;
    padding: var(--md-space-16);
}
/* Desktop and tablet: a wider page gutter (28px at the 16px root), no family overhang. */
@media (width >= 600px) {
    .page {
        padding-inline: var(--md-space-28);
    }
}
.notice {
    margin: var(--md-space-16) 0;
    padding: var(--md-space-8) var(--md-space-16);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    border-radius: var(--md-shape-medium);
}
.muted {
    color: var(--md-on-surface-variant);
}
</style>
