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
import {useSlowView} from "../composables/useSlowView"
import {useDashboard} from "../dashboard"
import {settings, updateSettings} from "../settings"

const props = withDefaults(defineProps<{refreshMs?: number}>(), {refreshMs: 60_000})

const dashboard = useDashboard()
const readableTop = ref(0)
const pager = usePager(() => readableTop.value)
const eink = computed(() => settings.displayProfile === "eink")
const wide = useMediaQuery("(width >= 900px)")
const layout = computed(() => settings.containerLayout ?? (wide.value && !eink.value ? "list" : "cards"))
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
const paneOpen = computed(() => docked.value ? settings.detailsPaneOpen : overlayOpen.value)
function selectCursor(name: string) {
    cursor.value = name
    if (!docked.value && settings.detailsPaneOpen) overlayOpen.value = true
}
watch([docked, layout], () => { overlayOpen.value = false })
const details = ref<ContainerDetailsView | null>(null)
const detailsError = ref('')
const cursorRow = computed(() => view.value?.repos.flatMap(repo => repo.containers).find(row => row.name === cursor.value))
watch([cursor, paneOpen, layout], ([name, open, currentLayout], _old, onCleanup) => {
    details.value = null
    detailsError.value = ''
    if (!name || !open || currentLayout !== 'list') return
    const cancel = dashboard?.containerDetails(name, (value, error) => { details.value = value; detailsError.value = error ?? '' })
    onCleanup(() => cancel?.())
})
function openContainer(name: string) { void router.push({name: 'container', params: {name}}) }
let stopResize: (() => void) | undefined
onBeforeUnmount(() => stopResize?.())
function resizePane(event: PointerEvent) {
    stopResize?.()
    const start = event.clientX, width = settings.detailsPaneWidth
    const move = (e: PointerEvent) => updateSettings({detailsPaneWidth: Math.max(280, Math.min(800, width + start - e.clientX))})
    const stop = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); window.removeEventListener('pointercancel', stop) }
    stopResize = stop
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', stop)
    window.addEventListener('pointercancel', stop)
}
const status = computed(() => dashboard?.state.status ?? null)
const connected = computed(() => dashboard?.state.connected ?? false)
</script>

<template>
    <div>
        <TitleBar @readable-top="readableTop = $event" title="JailBee" context="containers">
            <IconButton :icon="alternateLayout === 'cards' ? 'cards' : 'all'" :label="`Show ${alternateLayout}`"
                @click="updateSettings({containerLayout: alternateLayout})" />
            <ContainerFilter />
        </TitleBar>
        <div class="page">
            <IconButton v-if="eink" class="refresh" icon="refresh" label="Refresh" @click="refresh" />

            <p v-if="!connected" class="notice">Connecting…</p>
            <p v-else-if="status" class="notice">{{ status }}</p>

            <main class="workspace">
                <div class="list-area">
                    <p v-if="view === null" class="muted">Waiting for the first update…</p>
                    <RepoList v-else :view="view" :layout="layout" :cursor="cursor" :show-filter-notice="false" @cursor="selectCursor" @open="openContainer" />
                </div>
                <template v-if="layout === 'list'">
                    <aside v-if="docked && paneOpen" class="details-pane" aria-label="Container details" :style="{width: `${settings.detailsPaneWidth}px`}">
                        <div class="resize" @pointerdown.prevent="resizePane" />
                        <IconButton class="pane-toggle" icon="collapse-content" label="Collapse details" @click="updateSettings({detailsPaneOpen: false})" />
                        <ListDetails :name="cursor" :row="cursorRow" :details="details" :error="detailsError" @open="openContainer" />
                    </aside>
                    <IconButton v-else-if="docked" icon="expand-content" label="Expand details" @click="updateSettings({detailsPaneOpen: true})" />
                    <Dialog v-else v-model:open="overlayOpen" placement="drawer" title="Container details" close-label="Close details">
                        <template #trigger><IconButton icon="expand-content" label="Expand details" /></template>
                        <ListDetails :name="cursor" :row="cursorRow" :details="details" :error="detailsError" @open="openContainer" />
                    </Dialog>
                </template>
            </main>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
.workspace { display: flex; align-items: flex-start; gap: var(--md-space-16); }
.list-area { flex: 1; min-width: 0; }
.details-pane { position: sticky; top: calc(var(--title-bar-height) + var(--md-space-8)); flex: none; max-width: 40%; max-height: calc(100dvh - var(--title-bar-height) - var(--md-space-16)); overflow-y: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline); background: var(--md-surface-container-low); }
.resize { position: absolute; inset: 0 auto 0 0; width: var(--md-space-8); cursor: col-resize; touch-action: none; }
.pane-toggle { float: right; }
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
