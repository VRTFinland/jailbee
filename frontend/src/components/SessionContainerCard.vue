<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useReaderCardPosition} from "../composables/readerCardPosition"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import {readItem, writeItem} from "../storage"
import ContainerCard from "./ui/ContainerCard.vue"
import ContainerActions from "./ContainerActions.vue"
import AgentPill from "./ui/AgentPill.vue"
import CardTarget from "./ui/CardTarget.vue"
import Icon from "./ui/Icon.vue"
import {splitName} from "./ui/card/cardFormat"
import {stateLabel} from "./ui/card/cardSessions"
import {sortSessions} from "./ui/status"
import {viewportBounds, viewportListeners} from "./ui/viewportPlacement"

const props = defineProps<{container: string | null; preview?: 'expanded' | 'minimized'; previewOpacity?: number}>()
const emit = defineEmits<{constrained: [value: boolean]}>()
const dashboard = useDashboard()
// The last known card stays through a lost connection; a lock or a sign-out clears the view itself.
const repo = computed(() => dashboard?.state.view?.repos.find(entry => entry.containers.some(row => row.name === props.container)))
const row = computed(() => repo.value?.containers.find(entry => entry.name === props.container))
const actionsAvailable = computed(() => !!row.value && !!dashboard)
const card = ref<HTMLElement>()
const bounds = ref<HTMLElement>()
const minControl = ref<HTMLElement>()
const viewportInsets = ref({top: 0, bottom: 0})
const constrained = ref(false)
const small = ref(false)
const collapsed = ref(props.preview === 'minimized')
const menuOpen = ref(false)
const shown = computed(() => (settings.sessionContainerCard || !!props.preview) && !!row.value)
const {position, dragging, pressing, reset, down, click, touchmove, contextmenu} = useReaderCardPosition(card, small, () => shown.value && !props.preview)

function key() { return `jailbee.readerCardCollapsed.${small.value ? 'small' : 'large'}` }
function load(matches: boolean) {
    small.value = matches
    const saved = readItem(key())
    collapsed.value = saved === '1' ? true : saved === '0' ? false : matches
}
async function toggle(focus = '[data-row-menu]') {
    collapsed.value = !collapsed.value
    if (!props.preview) writeItem(key(), collapsed.value ? '1' : '0')
    await nextTick()
    if (focus) card.value?.querySelector<HTMLElement>(focus)?.focus({preventScroll: true})
}
/** A key keeps its place on the control that undoes it; a pointer leaves the card idle and translucent. */
const toggleDirectly = (event: MouseEvent) => toggle(event.detail ? '' : '[data-card-size]')
const name = computed(() => splitName(row.value?.short_name ?? ''))
const sessions = computed(() => sortSessions(row.value?.card?.sessions ?? []))
const agents = computed(() => sessions.value.length ? sessions.value.map(stateLabel) : [row.value?.card ? 'No live session' : 'Sessions unknown'])
const cardSizeAction = computed(() => ({item: {value: 'local:toggle-card-size', label: collapsed.value ? 'Expand card' : 'Minimize card', icon: collapsed.value ? 'expand-content' as const : 'collapse-content' as const}, run: () => void toggle()}))
watch([collapsed, () => row.value?.name, actionsAvailable, () => settings.sessionContainerCard], () => { menuOpen.value = false })
const onCompactChange = (event: MediaQueryListEvent) => load(event.matches)
function updateViewport() {
    const viewport = viewportBounds()
    viewportInsets.value = {top: viewport.top / viewport.scale, bottom: Math.max(0, window.innerHeight - viewport.bottom) / viewport.scale}
}
function measureBounds() {
    if (!bounds.value || !minControl.value) return
    const available = bounds.value.getBoundingClientRect().height
    const minimum = minControl.value.getBoundingClientRect().height
    constrained.value = available < minimum
}
watch([shown, constrained], () => emit('constrained', shown.value && constrained.value))
watch(constrained, value => { if (value) menuOpen.value = false })
let compact: MediaQueryList | undefined
let observer: ResizeObserver | undefined
onMounted(() => {
    if (props.preview) return
    compact = window.matchMedia?.('(width < 600px)')
    load(compact?.matches ?? false)
    compact?.addEventListener('change', onCompactChange)
    updateViewport()
    viewportListeners(updateViewport, true)
    if (typeof ResizeObserver !== 'undefined') observer = new ResizeObserver(measureBounds)
    watch(bounds, (element, previous) => {
        if (previous) observer?.unobserve(previous)
        if (element) observer?.observe(element)
        measureBounds()
    }, {flush: 'post', immediate: true})
})
onBeforeUnmount(() => {
    if (props.preview) return
    compact?.removeEventListener('change', onCompactChange)
    viewportListeners(updateViewport, false)
    observer?.disconnect()
})
</script>

<template>
    <div v-if="shown && row" ref="bounds" class="card-bounds" :data-preview="!!preview || undefined"
        :style="{'--card-viewport-top': `${viewportInsets.top}px`, '--card-viewport-bottom': `${viewportInsets.bottom}px`}">
        <span v-if="!preview" ref="minControl" class="card-control-measure" aria-hidden="true"></span>
        <aside v-if="!constrained" ref="card" class="reader-card"
            :data-minimized="collapsed || undefined" :data-dragging="dragging || undefined"
            :data-engaged="(pressing || menuOpen) || undefined"
            :style="{'--card-x': `${position.x * 100}%`, '--card-y': `${position.y * 100}%`, '--card-opacity': `${preview ? previewOpacity ?? 100 : settings.readerCardOpacity}%`}"
            data-session-container-card aria-label="Container" @dragstart.prevent @pointerdown.capture="down" @click.capture="click"
            @touchmove.capture="touchmove" @contextmenu.capture="contextmenu">
            <div v-if="collapsed" class="minimized" :class="{stale: !!dashboard?.staleReason}">
                <CardTarget action class="restore" data-card-size :label="`Expand card, ${row.short_name}`" :hint="agents.join('\n')" @activate="toggleDirectly">
                    <span class="mini-name"><span>{{ name[0] }}</span><span v-if="name[1]">{{ name[1] }}</span></span>
                    <AgentPill class="mini-agents" :sessions="sessions.map(session => ({state: session.state, age: session.state_age_seconds ?? null, recentIdle: session.recent_idle}))" :unknown="!row.card" brief />
                </CardTarget>
                <ContainerActions v-if="actionsAvailable" :name="row.name" v-model:open="menuOpen" :reset-position="reset" :card-size-action="cardSizeAction" viewport-anchor />
            </div>
            <ul v-else class="reader-rows">
                <ContainerCard :key="row.name" :row="row" :prefix="repo?.prefix" reader :hide-actions="!actionsAvailable" :reset-position="reset" :card-size-action="cardSizeAction" v-model:menu-open="menuOpen">
                    <template #controls><span class="size"><CardTarget action class="minimize" data-card-size label="Minimize card" @activate="toggleDirectly"><Icon name="collapse-content" size="small" /></CardTarget></span></template>
                </ContainerCard>
            </ul>
        </aside>
    </div>
</template>

<style src="./ui/state-layer.css"></style>
<style scoped>
.card-bounds {
    position: fixed;
    top: calc(max(var(--session-readable-top), var(--card-viewport-top)) + var(--md-space-8));
    right: max(var(--md-space-16), env(safe-area-inset-right));
    bottom: calc(max(var(--reader-controls-bottom), var(--card-viewport-bottom)) + var(--md-space-8));
    left: max(var(--md-space-16), env(safe-area-inset-left));
    pointer-events: none;
    z-index: var(--md-layer-sticky);
}
.card-control-measure { position: absolute; width: 0; height: var(--md-target-min); visibility: hidden; }
.reader-card {
    position: absolute;
    left: var(--card-x);
    top: var(--card-y);
    /* The same fraction of the card is subtracted from the fraction of the
       frame, so CSS clamps placement as either changes size. */
    translate: calc(-1 * var(--card-x)) calc(-1 * var(--card-y));
    width: var(--md-container-card-width);
    max-width: 100%;
    max-height: 100%;
    overflow: auto;
    scrollbar-width: thin;
    overflow-anchor: none;
    pointer-events: auto;
    cursor: grab;
    user-select: none;
    opacity: var(--card-opacity);
}
.reader-card:is(:focus-within, [data-engaged]) { opacity: 1; }
@media (any-hover: hover) {
    .reader-card:hover { opacity: 1; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .reader-card { opacity: 1; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .reader-card { opacity: 1; }
}
@media (forced-colors: active) {
    .reader-card { opacity: 1; }
}
.reader-card[data-dragging] { cursor: grabbing; }
.reader-card[data-minimized] { width: max-content; }
.card-bounds[data-preview] { position: relative; inset: auto; }
.card-bounds[data-preview] .reader-card { position: relative; inset: auto; translate: none; margin-inline-start: auto; cursor: auto; }
.reader-rows { list-style: none; margin: 0; padding: 0; }
.size { display: grid; flex: none; width: min(var(--card-control, var(--md-space-24)), 26cqi); }
.minimize { justify-content: center; }
/* The name, the agents' states and the menu, no wider than a phone can spare beside its text. */
.minimized {
    display: flex;
    align-items: stretch;
    max-width: var(--md-reader-card-minimized);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-full);
    background: var(--md-surface-container-lowest);
    color: var(--md-on-surface);
}
.minimized.stale { border-style: dashed; border-color: var(--md-outline); }
.restore { gap: var(--md-space-8); min-height: var(--md-target-min); padding-inline: var(--md-space-12) var(--md-space-4); border-radius: var(--md-shape-full); }
.mini-name { display: flex; min-width: 0; font: var(--md-type-title-small-weight) var(--md-type-title-small-size) / var(--md-type-title-small-line-height) var(--md-font-mono); white-space: nowrap; }
.mini-name > span { overflow: hidden; text-overflow: ellipsis; }
.mini-name > span:nth-child(2) { flex: none; }
.restore .mini-agents { flex: none; width: auto; margin-inline-start: auto; }
</style>
