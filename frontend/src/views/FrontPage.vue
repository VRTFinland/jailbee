<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import IconButton from "../components/ui/IconButton.vue"
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import ListDetails from "../components/ListDetails.vue"
import Dialog from "../components/ui/Dialog.vue"
import type {ContainerDetailsView} from "../protocol"
import RepoList from "../components/RepoList.vue"
import PageNav from "../components/PageNav.vue"
import {usePager} from "../composables/usePager"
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
    const bounds = pager.bounds.value
    return eink.value && bounds ? Math.max(0, (window.innerWidth - bounds.right) / rootZoom() + bounds.scrollbarWidth) : 0
})
const layout = useContainerLayout()
const alternateLayout = computed(() => layout.value === "list" ? "cards" : "list")
// E-ink: the list is a displayed copy refreshed slowly or on demand.
const {shown, refresh} = useSlowView(
    () => dashboard?.state.view ?? null,
    () => eink.value,
    () => props.refreshMs,
)
const router = useRouter()
const route = useRoute()
// The repository route is this page scoped to one repository: a route parameter,
// not a user filter, so it raises no filter notice and keeps an empty repository.
const scope = computed(() => route.name === "repo" ? String(route.params.prefix) : null)
const view = computed(() => {
    const full = shown.value
    const prefix = scope.value
    if (!full || prefix === null) return full
    const repos = full.repos.filter(repo => repo.prefix === prefix)
    const rows = repos.flatMap(repo => repo.containers)
    // The server's quiet counts cover every repository; a scoped page counts its
    // own (and names no hidden repository: it is about this one).
    const filters = full.filters && Object.fromEntries(Object.entries(full.filters).map(([mode, selection]) => {
        const visible = new Set(selection.visible)
        const hidden = rows.filter(row => !visible.has(row.name))
        return [mode, {...selection, aggregate: selection.aggregate && {hidden_repositories: 0,
            quiet_containers: hidden.length,
            stopped: hidden.filter(row => row.state.toLowerCase() === "stopped").length}}]
    })) as typeof full.filters
    return {...full, repos, filters}
})
// A child marker names its orchestrator only when it is listed nowhere on the dashboard.
const listedContainers = computed(() => scope.value === null ? undefined
    : shown.value?.repos.flatMap(repo => repo.containers.map(row => row.name)))
const cursor = ref<string | null>(null)
const minPaneWidth = 280
const maxPaneWidth = 800
const viewportWidth = ref(window.innerWidth / rootZoom())
const workspace = ref<HTMLElement>()
const dockBudget = ref<HTMLElement>()
const tableSpace = ref(0)
const compact = computed(() => viewportWidth.value < 900)
const paneLimit = computed(() => Math.min(maxPaneWidth, Math.floor(viewportWidth.value - tableSpace.value)))
const docked = computed(() => viewportWidth.value >= 600 && paneLimit.value >= minPaneWidth)
function measureWorkspace() {
    const zoom = rootZoom()
    viewportWidth.value = (workspace.value?.getBoundingClientRect().width || window.innerWidth) / zoom
    tableSpace.value = (dockBudget.value?.getBoundingClientRect().width ?? 0) / zoom
}
let workspaceObserver: ResizeObserver | undefined
onMounted(() => {
    measureWorkspace()
    window.addEventListener('resize', measureWorkspace)
    if (typeof ResizeObserver !== 'undefined') {
        workspaceObserver = new ResizeObserver(measureWorkspace)
        if (workspace.value) workspaceObserver.observe(workspace.value)
        if (dockBudget.value) workspaceObserver.observe(dockBudget.value)
    }
})
watch(dockBudget, (current, previous) => {
    if (previous) workspaceObserver?.unobserve(previous)
    if (current) workspaceObserver?.observe(current)
    measureWorkspace()
}, {flush: 'post'})
onBeforeUnmount(() => {
    window.removeEventListener('resize', measureWorkspace)
    workspaceObserver?.disconnect()
})
watch([compact, () => settings.interfaceScale, () => settings.bodyFontSize], measureWorkspace, {flush: 'post'})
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
const draftPaneWidth = ref<number | null>(null)
const clampPaneWidth = (width: number) => Math.round(Math.max(minPaneWidth, Math.min(paneLimit.value, width)))
const paneWidth = computed(() => clampPaneWidth(draftPaneWidth.value ?? settings.detailsPaneWidth))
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
        <TitleBar class="front-title" @readable-top="readableTop = $event" :title="scope ?? 'JailBee'" :crumbs="scope === null ? undefined : [{label: 'JailBee', to: {name: 'front'}}]" context="containers">
            <IconButton :icon="alternateLayout === 'cards' ? 'cards' : 'all'" :label="`Show ${alternateLayout}`"
                @click="updateSettings({containerLayout: alternateLayout})" />
            <ContainerFilter />
        </TitleBar>
        <div :class="layout === 'list' ? ['list-layout', {compact, eink, 'pane-docked': docked && paneOpen}] : 'page'">
            <IconButton v-if="eink" class="refresh" icon="refresh" label="Refresh" @click="refresh" />

            <p v-if="!connected" class="notice">Connecting…</p>
            <p v-else-if="status" class="notice">{{ status }}</p>

            <main ref="workspace" class="workspace">
                <span v-if="layout === 'list'" ref="dockBudget" class="dock-budget" aria-hidden="true" />
                <div class="list-area">
                    <p v-if="view === null" class="muted waiting">Waiting for the first update…</p>
                    <p v-else-if="scope !== null && view.repos.length === 0" class="notice ui-notice">Repository not found.</p>
                    <RepoList v-else ref="repoList" :key="scope ?? ''" :view="view" :keep-empty="scope !== null" :listed-containers="listedContainers" :layout="layout" :cursor="cursor" :docked="docked" :show-filter-notice="false" @selection-height="selectionHeight = $event" @show-details="showDetails" @cursor="selectCursor" @open="openContainer" />
                </div>
                <template v-if="layout === 'list'">
                    <aside v-if="docked && paneOpen" id="list-details" ref="pane" class="details-pane" aria-label="Container details" :style="{width: `${paneWidth}px`}">
                        <div class="resize ui-focus-ring" role="separator" tabindex="0" aria-orientation="vertical"
                            aria-label="Resize container details" aria-controls="list-details" :aria-valuemin="minPaneWidth"
                            :aria-valuemax="paneLimit" :aria-valuenow="paneWidth" :aria-valuetext="`${paneWidth} pixels`"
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
.list-area { flex: 1; min-width: 0; }
.front-list { height: calc(100dvh / var(--interface-scale, 1) - var(--app-banner-height) - var(--safe-area-bottom)); display: flex; flex-direction: column; }
.front-title { flex: none; }
.list-layout {
    --list-gutter: var(--md-space-28);
    --docked-table-min: var(--md-layout-list-table-min);
    --pane-gap: var(--md-space-16);
    flex: 1 1 auto;
    min-height: 0;
    display: flex;
    flex-direction: column;
    padding-top: var(--md-space-16);
}
.list-layout.compact {
    --list-gutter: var(--md-space-16);
    --docked-table-min: var(--md-layout-list-table-compact-min);
}
.list-layout.eink { --list-gutter: var(--eink-page-inset); }
.list-layout .workspace { position: relative; flex: 1 1 auto; min-height: 0; align-items: stretch; }
.list-layout .list-area { display: flex; flex-direction: column; min-height: 0; }
.pane-docked { --list-table-min: var(--docked-table-min); }
/* Measure the table's minimum track, both gutters, scrollbar and pane gap in the current zoom. */
.dock-budget { position: absolute; width: calc(var(--docked-table-min) + var(--list-gutter) * 2 + var(--md-scrollbar-size) + var(--pane-gap)); max-width: 100%; height: 0; visibility: hidden; contain: strict; }
.list-layout .notice, .list-layout .waiting, .list-layout .refresh { margin-inline: var(--list-gutter); }
.list-layout .refresh { align-self: flex-start; }
.details-pane { position: relative; flex: none; min-height: 0; margin-inline-start: var(--pane-gap); overflow-y: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline); background: var(--md-surface-container-low); }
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
