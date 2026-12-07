<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import IconButton from "../components/ui/IconButton.vue"
import {computed, onBeforeUnmount, ref, watch} from "vue"
import {useRouter} from "vue-router"
import ContainerDetails from "../components/ui/ContainerDetails.vue"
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
const details = ref<ContainerDetailsView | null>(null)
const detailsError = ref('')
const cursorRow = computed(() => view.value?.repos.flatMap(repo => repo.containers).find(row => row.name === cursor.value))
watch([cursor, () => settings.detailsPaneOpen, layout], ([name, open, currentLayout], _old, onCleanup) => {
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
                    <RepoList v-else :view="view" :layout="layout" :cursor="cursor" :show-filter-notice="false" @cursor="cursor = $event" @open="openContainer" />
                </div>
                <template v-if="layout === 'list'">
                    <aside v-if="settings.detailsPaneOpen" class="details-pane" aria-label="Container details" :style="{width: `${settings.detailsPaneWidth}px`}">
                        <div class="resize" @pointerdown.prevent="resizePane" />
                        <button class="pane-toggle" type="button" @click="updateSettings({detailsPaneOpen: false})">Collapse details</button>
                        <template v-if="cursor">
                            <h2>{{ cursor }}</h2>
                            <p v-if="cursorRow">{{ cursorRow.state }}<template v-if="cursorRow.child?.orchestrator"> · Orchestrator: {{ cursorRow.child.orchestrator }}</template><template v-if="cursorRow.orchestrator"> · Children: {{ cursorRow.child_count }}</template></p>
                            <a v-if="cursorRow?.card?.pr?.slug" :href="`https://github.com/${cursorRow.card.pr.slug}/pull/${cursorRow.card.pr.number}`" target="_blank" rel="noopener noreferrer">PR #{{ cursorRow.card.pr.number }}</a>
                            <button type="button" @click="openContainer(cursor)">Open container</button>
                            <ContainerDetails v-if="details" :details="details" />
                            <p v-else>{{ detailsError || 'Loading details…' }}</p>
                        </template>
                        <p v-else>Select a container to see its details.</p>
                    </aside>
                    <button v-else type="button" aria-label="Expand details" @click="updateSettings({detailsPaneOpen: true})">Expand details</button>
                </template>
            </main>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
.workspace { display: flex; align-items: flex-start; gap: var(--md-space-16); }
.list-area { flex: 1; min-width: 0; }
.details-pane { position: sticky; top: 0; flex: none; max-width: 50%; max-height: 90vh; overflow-y: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline); background: var(--md-surface-container-low); }
.resize { position: absolute; inset: 0 auto 0 0; width: 8px; cursor: col-resize; touch-action: none; }
.pane-toggle { float: right; }
@media (width < 700px) { .workspace { flex-wrap: wrap; } .list-area { flex-basis: 100%; } .details-pane { position: relative; max-width: 100%; } }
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
