<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import IconButton from "../components/ui/IconButton.vue"
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import ListDetails from "../components/ListDetails.vue"
import DetailsPane from "../components/DetailsPane.vue"
import DetailsSideMenu from "../components/DetailsSideMenu.vue"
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
import {
    MIN_PANE_HEIGHT, MIN_PANE_WIDTH, bottomPaneLimit, defaultPaneHeight, resolvePaneSide, rightPaneLimit,
} from "../detailsPaneSide"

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
// Fallbacks for the token-sized budgets where nothing is laid out (jsdom).
const TABLE_MIN_HEIGHT = 360
const viewportWidth = ref(window.innerWidth / rootZoom())
const workspaceHeight = ref(window.innerHeight / rootZoom())
const workspace = ref<HTMLElement>()
const dockBudget = ref<HTMLElement>()
const heightBudget = ref<HTMLElement>()
const paneMinBudget = ref<HTMLElement>()
const tableSpace = ref(0)
const tableMinHeight = ref(TABLE_MIN_HEIGHT)
const paneMinHeight = ref(MIN_PANE_HEIGHT)
const compact = computed(() => viewportWidth.value < 900)
const paneLimit = computed(() => rightPaneLimit({workspaceWidth: viewportWidth.value, tableSpace: tableSpace.value}))
const paneSide = computed(() => resolvePaneSide(settings.detailsPaneSide, {
    workspaceWidth: viewportWidth.value, workspaceHeight: workspaceHeight.value, tableSpace: tableSpace.value,
    paneWidth: settings.detailsPaneWidth, tableMinHeight: tableMinHeight.value, paneMinHeight: paneMinHeight.value,
}))
const docked = computed(() => paneSide.value !== "drawer")
function measureWorkspace() {
    const zoom = rootZoom()
    const box = workspace.value?.getBoundingClientRect()
    viewportWidth.value = (box?.width || window.innerWidth) / zoom
    workspaceHeight.value = (box?.height || window.innerHeight) / zoom
    tableSpace.value = (dockBudget.value?.getBoundingClientRect().width ?? 0) / zoom
    tableMinHeight.value = (heightBudget.value?.getBoundingClientRect().height || TABLE_MIN_HEIGHT * zoom) / zoom
    paneMinHeight.value = (paneMinBudget.value?.getBoundingClientRect().height || MIN_PANE_HEIGHT * zoom) / zoom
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
    openDetails()
}
watch([docked, layout], () => { overlayOpen.value = false })
const details = ref<ContainerDetailsView | null>(null)
const detailsError = ref('')
const detailsPane = ref<InstanceType<typeof DetailsPane>>()
const pane = computed(() => detailsPane.value?.element)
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
const paneSize = computed(() => paneSide.value === "bottom"
    ? {size: settings.detailsPaneHeight ?? defaultPaneHeight(workspaceHeight.value), min: paneMinHeight.value,
        max: bottomPaneLimit({workspaceHeight: workspaceHeight.value, tableMinHeight: tableMinHeight.value, paneMinHeight: paneMinHeight.value})}
    : {size: settings.detailsPaneWidth, min: MIN_PANE_WIDTH, max: paneLimit.value})
function savePaneSize(size: number) {
    updateSettings(paneSide.value === "bottom" ? {detailsPaneHeight: size} : {detailsPaneWidth: size})
}
const status = computed(() => dashboard?.state.status ?? null)
const connected = computed(() => dashboard?.state.connected ?? false)
</script>

<template>
    <div :class="{'front-list': layout === 'list'}">
        <TitleBar class="front-title" @readable-top="readableTop = $event" :title="scope ?? 'JailBee'" :crumbs="scope === null ? undefined : [{label: 'JailBee', to: {name: 'front'}}]" context="containers">
            <IconButton :icon="alternateLayout === 'cards' ? 'cards' : 'all'" :label="`Show ${alternateLayout}`"
                @click="updateSettings({containerLayout: alternateLayout})" />
            <DetailsSideMenu v-if="layout === 'list'" :resolved="paneSide" />
            <ContainerFilter />
        </TitleBar>
        <div :class="layout === 'list' ? ['list-layout', {compact, eink, 'pane-docked': paneSide === 'right' && paneOpen}] : 'page'">
            <IconButton v-if="eink" class="refresh" icon="refresh" label="Refresh" @click="refresh" />

            <!-- Once there are values to show, their staleness is the shared notice's to tell, over the page. -->
            <template v-if="view === null">
                <p v-if="!connected" class="notice">Connecting…</p>
                <p v-else-if="status" class="notice">{{ status }}</p>
            </template>

            <main ref="workspace" class="workspace" :class="{'pane-bottom': layout === 'list' && paneSide === 'bottom'}">
                <span v-if="layout === 'list'" ref="dockBudget" class="dock-budget" aria-hidden="true" />
                <span v-if="layout === 'list'" class="height-budgets" aria-hidden="true">
                    <span ref="heightBudget" class="table-min-height" />
                    <span ref="paneMinBudget" class="pane-min-height" />
                </span>
                <div class="list-area">
                    <p v-if="view === null" class="muted waiting">Waiting for the first update…</p>
                    <p v-else-if="scope !== null && view.repos.length === 0" class="notice ui-notice">Repository not found.</p>
                    <RepoList v-else ref="repoList" :key="scope ?? ''" :view="view" :keep-empty="scope !== null" :listed-containers="listedContainers" :layout="layout" :cursor="cursor" :docked="docked" :show-filter-notice="false" @selection-height="selectionHeight = $event" @show-details="showDetails" @cursor="selectCursor" @open="openContainer" />
                </div>
                <template v-if="layout === 'list'">
                    <DetailsPane v-if="docked && paneOpen" ref="detailsPane" id="list-details" label="Container details"
                        :side="paneSide === 'bottom' ? 'bottom' : 'right'" :size="paneSize.size" :min="paneSize.min" :max="paneSize.max"
                        @resize="savePaneSize" @collapse="updateSettings({detailsPaneOpen: false})">
                        <ListDetails :name="cursor" :row="cursorRow" :prefix="cursorRepo?.prefix" :details="details" :error="detailsError" @open="openContainer" />
                    </DetailsPane>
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
.list-layout .workspace.pane-bottom { flex-direction: column; }
/* Measure the bottom pane's budgets in the current zoom: clipped to nothing, still sized. */
.height-budgets { position: absolute; width: 0; height: 0; overflow: hidden; visibility: hidden; }
.height-budgets > span { display: block; width: 0; }
.table-min-height { height: var(--md-layout-list-table-min-height); }
.pane-min-height { height: var(--md-layout-details-min-height); }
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
