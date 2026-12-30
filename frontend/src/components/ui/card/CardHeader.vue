<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from "vue"
import ContainerActions from "../../ContainerActions.vue"
import StatusMenu from "../../StatusMenu.vue"
import BusyPill from "../BusyPill.vue"
import Icon from "../Icon.vue"
import IconButton from "../IconButton.vue"
import SessionPillPlaceholder from "../SessionPillPlaceholder.vue"
import SessionPillStrip from "../SessionPillStrip.vue"
import Spinner from "../Spinner.vue"
import StatusChip from "../StatusChip.vue"
import type {MenuItem} from "../menuTree"
import {fitPills, narrowCard} from "../pillFit"
import {containerStatus, sortSessions} from "../status"
import {splitName} from "./cardFormat"
import {useCard} from "./cardContext"

/** The container's phase, its name (the card's main link), its sessions and its menu. */
const props = defineProps<{
    selecting?: boolean; selected?: boolean; childMarker?: boolean; compact?: boolean; reader?: boolean; hideActions?: boolean
    resetPosition?: () => void; cardSizeAction?: {item: MenuItem; run: () => void}
    /** Ids for the parts that describe the card's link. */
    phaseId: string; sessionsId: string
}>()
const emit = defineEmits<{statusNavigate: []}>()
const menuOpen = defineModel<boolean>("menuOpen", {default: false})
const {row, prefix, containerRoute, workLabel, navigated} = useCard()

const running = computed(() => !row.value.phase && row.value.state === "Running")
const status = computed(() => containerStatus(row.value))
const name = computed(() => splitName(row.value.short_name))
/** The full name and the relations the fixed layout has no room for. */
const facts = computed(() => [row.value.name, row.value.child && `State: ${row.value.child.state}`].filter(Boolean).join(" · "))
const sessions = computed(() => sortSessions(row.value.card?.sessions ?? []))

/** Pills kept in the header; the rest fold into the "+N" chip (#200). Null until measured. */
const shownPills = ref<number | null>(null)
const pillsEl = ref<HTMLElement | null>(null)
const scrollEdges = ref({left: false, right: false})
function updateScrollEdges() {
    const el = pillsEl.value
    if (el) scrollEdges.value = {left: el.scrollLeft > 1, right: el.scrollLeft + el.clientWidth < el.scrollWidth - 1}
}
function fitSessions() {
    const pills = pillsEl.value
    const card = pills?.closest<HTMLElement>("[data-container]")
    if (!pills || !card) return
    const widths = [...pills.querySelectorAll<HTMLElement>(".session-pill")].map(pill => pill.offsetWidth)
    const chip = pills.querySelector<HTMLElement>("[data-pill-more]")?.offsetWidth ?? 0
    const gap = parseFloat(getComputedStyle(pills.querySelector(".session-strip") ?? pills).columnGap) || 0
    if (pills.clientWidth > 0) shownPills.value = fitPills({widths, chip, gap, budget: pills.clientWidth, narrow: narrowCard(card.offsetWidth)})
    void nextTick(updateScrollEdges)
}
let observer: ResizeObserver | undefined
onMounted(() => {
    fitSessions()
    if (typeof ResizeObserver !== "undefined" && pillsEl.value) { observer = new ResizeObserver(fitSessions); observer.observe(pillsEl.value) }
})
onBeforeUnmount(() => observer?.disconnect())
watch(sessions, () => nextTick(fitSessions), {flush: "post"})
</script>

<template>
    <div class="fixed-header">
        <span class="fixed-leading">
            <span v-if="selecting || selected" class="selection-mark" :data-selection-mark="selected ? 'checked' : 'empty'" aria-hidden="true">{{ selected ? '✓' : '' }}</span>
            <span v-else :id="phaseId" class="fixed-phase">
                <span v-if="workLabel" class="fixed-phase-chip" aria-hidden="true"><Spinner /></span>
                <StatusChip v-else-if="compact" v-bind="status" icon-only />
                <StatusMenu v-else class="fixed-phase-chip" :name="row.name" :status="status" :optional="running" icon-only @navigate="emit('statusNavigate')" />
            </span>
        </span>
        <component :is="reader ? hideActions ? 'span' : 'button' : 'router-link'" :type="reader && !hideActions ? 'button' : undefined" :to="reader ? undefined : containerRoute" class="list-row-link"
            :data-submenu="reader && !hideActions ? row.name : undefined" :aria-expanded="reader && !hideActions ? menuOpen : undefined" :aria-current="selected ? 'true' : undefined"
            :aria-label="reader ? hideActions ? undefined : `Actions for ${row.short_name}` : row.short_name" :aria-describedby="`${phaseId} ${sessionsId}`" @click="reader && !hideActions && (menuOpen = true)">
            <span class="fixed-title">
                <span class="heading">
                    <span v-if="row.orchestrator" class="role helm" data-role-icon role="img" aria-label="Orchestrator" title="Orchestrator">⎈</span>
                    <span v-else-if="childMarker && row.child" class="role" data-role-icon role="img" :aria-label="`Child of ${row.child.orchestrator_short_name}`" :title="`Child of ${row.child.orchestrator_short_name}`"><Icon name="child" size="small" /></span>
                    <span class="name fixed-name" :title="facts" aria-hidden="true"><span>{{ name[0] }}</span><span v-if="name[1]">{{ name[1] }}</span></span>
                </span>
                <BusyPill v-if="workLabel" :label="workLabel" compact />
            </span>
        </component>
        <span class="fixed-header-end">
            <span :id="sessionsId" ref="pillsEl" class="fixed-sessions pills" :data-scroll-left="scrollEdges.left || undefined" :data-scroll-right="scrollEdges.right || undefined" @scroll="updateScrollEdges">
                <SessionPillStrip v-if="sessions.length" :sessions="sessions" :prefix="prefix" :name="row.short_name" :shown="shownPills ?? 1" @navigate="navigated()" />
                <SessionPillPlaceholder v-else />
            </span>
            <slot name="controls" />
            <span v-if="!hideActions" class="fixed-menu" @click.stop>
                <ContainerActions :name="row.name" hide-progress :include-ancestors="compact" :viewport-anchor="reader" :reset-position="resetPosition" :card-size-action="cardSizeAction" v-model:open="menuOpen" @select="navigated()">
                    <template #trigger="{label}"><IconButton data-row-menu icon="more-horiz" :label="label" title="Context menu (Ctrl+K / Cmd+K)" /></template>
                </ContainerActions>
            </span>
        </span>
    </div>
</template>

<style src="../pill.css"></style>
<style scoped>
.fixed-header { display: grid; grid-template-columns: subgrid; }
.fixed-leading { position: relative; z-index: var(--md-layer-raised); display: flex; align-items: center; }
.list-row-link {
    display: flex;
    align-items: center;
    min-width: 0;
    overflow: hidden;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: var(--md-type-title-small-weight) var(--md-type-title-small-size) / var(--md-type-title-small-line-height) var(--md-font-body);
    text-align: left;
    text-decoration: none;
    white-space: nowrap;
}
button.list-row-link { cursor: pointer; }
/* The link's hit area is the whole card; the reader's card is dragged by its body instead. */
a.list-row-link::after { content: ""; position: absolute; inset: 0; border-radius: inherit; }
.list-row-link:focus-visible { outline: none; }
.fixed-header-end :deep(:is(a, button, [tabindex], [data-status-gesture])) { position: relative; }
.fixed-title { display: grid; grid-template-rows: auto auto; min-width: 0; align-self: stretch; align-content: start; }
.heading { display: flex; align-items: center; gap: var(--md-space-4); min-width: 0; max-width: 100%; }
.role { display: inline-flex; flex: none; color: var(--md-on-surface-variant); }
.helm { color: var(--md-primary); }
.name { display: flex; min-width: 0; max-width: 100%; overflow: hidden; font-family: var(--md-font-mono); white-space: nowrap; }
.name > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.name > span:nth-child(2) { flex: none; max-width: 78%; overflow: hidden; text-overflow: ellipsis; }
.fixed-phase { display: flex; align-items: center; justify-content: center; width: var(--card-control, var(--md-space-24)); height: 100%; }
.fixed-phase-chip { display: inline-flex; align-items: center; justify-content: center; }
.fixed-phase :deep(.status-chip) { width: var(--card-control, var(--md-space-24)); min-height: var(--card-header); padding: 0; justify-content: center; border: 0; background: transparent; }
.fixed-header-end { display: flex; align-items: center; gap: var(--md-container-card-inset); min-width: 0; }
/* Session pills still fold, while any remaining overflow stays reachable. */
.pills { position: relative; display: flex; align-items: center; justify-content: safe flex-end; flex: 1 1 0; min-width: 0; height: 100%; overflow-x: auto; scrollbar-width: none; }
.pills::-webkit-scrollbar { display: none; }
.pills[data-scroll-right] { mask-image: linear-gradient(to right, var(--md-on-surface) calc(100% - var(--md-space-12)), transparent); }
.pills[data-scroll-left] { mask-image: linear-gradient(to right, transparent, var(--md-on-surface) var(--md-space-12)); }
.pills[data-scroll-left][data-scroll-right] { mask-image: linear-gradient(to right, transparent, var(--md-on-surface) var(--md-space-12), var(--md-on-surface) calc(100% - var(--md-space-12)), transparent); }
/* A folded pill (or an unused chip) stays in the DOM, out of flow, so it can still be measured. */
.pills :deep([data-folded]) { position: absolute; visibility: hidden; pointer-events: none; }
.pills :deep(.session-strip) { flex: none; min-height: 100%; }
.fixed-menu { display: flex; flex: none; align-items: center; justify-content: center; width: var(--card-header); height: var(--card-header); }
.fixed-menu :deep([data-row-menu]) { width: var(--card-header); height: var(--card-header); }
.selection-mark { display: grid; place-items: center; width: var(--md-icon-medium); height: var(--md-icon-medium); border: var(--md-focus-ring-width) solid var(--md-outline); border-radius: var(--md-shape-full); background: var(--md-surface-container-lowest); }
.selection-mark[data-selection-mark="checked"] { color: var(--md-on-primary); background: var(--md-primary); border-color: var(--md-primary); }
@media (pointer: coarse) {
    .pills :deep(.pill-link), .pills :deep([data-pill-more]) {
        min-height: var(--card-header);
        min-width: var(--md-target-min);
        align-items: center;
        justify-content: center;
    }
}
</style>
