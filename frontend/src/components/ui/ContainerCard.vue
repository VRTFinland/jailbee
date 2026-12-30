<script setup lang="ts">
import {computed, inject, ref, useId} from "vue"
import {useRouter} from "vue-router"
import type {ContainerRow} from "../../protocol"
import {containerProgress, useDashboard} from "../../dashboard"
import {containerActions, presentContextActions, useContextActions} from "../../composables/contextActions"
import {useContainerRowGestures, type RowSelectionGesture} from "../../composables/useContainerRowGestures"
import ContextActionViews from "../ContextActionViews.vue"
import Tooltip from "./Tooltip.vue"
import CardAccess from "./card/CardAccess.vue"
import CardDensityRow from "./card/CardDensityRow.vue"
import CardFooter from "./card/CardFooter.vue"
import CardGit from "./card/CardGit.vue"
import CardHeader from "./card/CardHeader.vue"
import CardMenuRow from "./card/CardMenuRow.vue"
import CardUsage from "./card/CardUsage.vue"
import {provideCard, type CardPart} from "./card/cardContext"
import {flatMenuItems, type MenuItem} from "./menuTree"
import {agentStatus} from "./status"

/**
 * One container. This shell owns the card's size, its grid and what happens to
 * the card as a whole: navigation, selection and the context menu. The regions
 * in `card/` draw the facts and get their place from here.
 */
const props = defineProps<{row: ContainerRow; context?: boolean
    /** The repository prefix, which session links need. */
    prefix?: string; selectionEnabled?: boolean; selecting?: boolean; selected?: boolean
    /** Merge-target mode: this card cannot take the merge, drawn dimmed. */
    ineligible?: boolean
    /** Mark the card as a child whose orchestrator is not listed beside it. */
    childMarker?: boolean
    /** Outside the grid: status is not a lifecycle menu, and the menu includes the container's ancestors. */
    compact?: boolean; hideActions?: boolean
    /** A one-link menu row that opens its submenu (`open`) instead of the full card. */
    breadcrumb?: boolean; current?: boolean; expanded?: boolean
    /** A ranking row with one metric instead of the full card. */
    density?: "row"; metric?: "cpu" | "memory"; metricScale?: number
    /** The session reader's floating card: its body opens the menu. */
    reader?: boolean; resetPosition?: () => void; cardSizeAction?: {item: MenuItem; run: () => void}}>()
const emit = defineEmits<{select: [gesture: RowSelectionGesture]; navigate: []; open: [event: MouseEvent]}>()
const menuOpen = defineModel<boolean>("menuOpen", {default: false})
const router = useRouter()
const dashboard = useDashboard()

const gestures = useContainerRowGestures(props, gesture => emit("select", gesture))
const {selectClick, beginPress, movePress, cancelPress} = gestures
const actionOpen = computed({
    get: () => props.reader ? menuOpen.value : gestures.actionOpen.value,
    set: value => { if (props.reader) menuOpen.value = value; else gestures.actionOpen.value = value },
})
function contextMenu(event: MouseEvent) {
    if (!props.reader) gestures.contextMenu(event)
    else if (!props.hideActions && !(event.target as Element).closest("a, [data-resource-action]")) {
        event.preventDefault()
        actionOpen.value = true
    }
}
const containerRoute = computed(() => ({name: "container", params: {name: props.row.name}}))
function clickCard(event: MouseEvent) {
    const target = event.target as HTMLElement
    if (!props.reader && target.closest(".list-row-link")) emit("navigate")
    if (selectClick(event) || !props.reader || props.hideActions || event.defaultPrevented) return
    if (!(event.currentTarget as HTMLElement).contains(target.closest("a, button, input, select, textarea, summary, label, [tabindex], [data-status-gesture]"))) actionOpen.value = true
}
function statusNavigate() {
    if (props.selectionEnabled && props.selecting) emit("select", {shiftKey: false, ctrlKey: false})
    else void router.push(containerRoute.value)
}

const ownPartActions = useContextActions()
// Cards rendered by a menu disappear when a part closes it; its host owns the dialogs.
const partActions = inject<ReturnType<typeof useContextActions> | null>("compact-context-actions", null) ?? ownPartActions
const availableParts = computed(() => flatMenuItems(presentContextActions(containerActions(dashboard?.state.actionMenus[props.row.name] ?? []))))
const partItem = (part: CardPart) => availableParts.value.find(entry => entry.view === part && !entry.disabled)
const tip = ref("")
const tipTrigger = ref<HTMLElement | null>(null)
const tipId = useId()
function hideTip() { tip.value = ""; tipTrigger.value = null }
const workLabel = computed(() => [props.row.create_phase && `Creating · ${props.row.create_phase}`,
    ...dashboard ? containerProgress(dashboard.state, props.row.name, !!props.row.create_phase) : []].filter(Boolean).join(" · "))
provideCard(() => props.row, {
    prefix: computed(() => props.prefix),
    containerRoute,
    workLabel,
    partAvailable: part => !!partItem(part),
    openPart(part) {
        const item = partItem(part)
        if (!item) return
        partActions.select(item, props.row.name)
        emit("navigate")
    },
    navigated: () => emit("navigate"),
    tip: {id: tipId, trigger: tipTrigger, hide: hideTip,
        show(event, label) { tipTrigger.value = event.currentTarget as HTMLElement; tip.value = label }},
})
const phaseId = useId()
const sessionsId = useId()
</script>

<template>
    <CardDensityRow v-if="density === 'row'" :row="row" :metric="metric" :scale="metricScale" @navigate="emit('navigate')" />
    <CardMenuRow v-else-if="breadcrumb" :row="row" :current="current" :expanded="expanded" :working="workLabel" @open="emit('open', $event)" />
    <li v-else class="row card list-row ui-state-layer" :class="{nested: row.depth > 0, orchestrator: row.orchestrator, compact, ineligible, reader, selected}"
        :aria-disabled="ineligible || undefined" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @click.capture="clickCard" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress" @pointercancel="cancelPress" @pointerleave="cancelPress" @contextmenu="contextMenu">
        <CardHeader class="card-header" v-model:menu-open="actionOpen" :selecting="selecting" :selected="selected" :child-marker="childMarker" :compact="compact" :reader="reader" :hide-actions="hideActions"
            :reset-position="resetPosition" :card-size-action="cardSizeAction" :phase-id="phaseId" :sessions-id="sessionsId" @status-navigate="statusNavigate">
            <template #controls><slot name="controls" /></template>
        </CardHeader>
        <div class="card-fields">
            <CardAccess class="card-column" />
            <CardGit class="card-column" />
            <CardUsage class="card-column" />
        </div>
        <CardFooter class="card-footer" />
        <ContextActionViews v-if="partActions === ownPartActions" :actions="ownPartActions" />
        <Tooltip :open="!!tip" :passive-escape="tip === 'Open resource history'" :trigger="tipTrigger ?? undefined" :id="tipId" @dismiss="hideTip">{{ tip }}</Tooltip>
        <slot />
    </li>
</template>

<style src="./state-layer.css"></style>
<style scoped>
/* The card owns its geometry. A view can position it, but should not size its
   parts or make the card wider than its preferred width. The regions fill the
   tracks below and never size themselves. */
.card {
    --card-header: var(--md-container-card-header);
    --card-data-row: var(--md-container-card-data-row);
    --card-footer-row: var(--md-container-card-footer);
    box-sizing: border-box;
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) min(47%, var(--md-layout-card-max));
    grid-template-rows: var(--card-header) auto;
    column-gap: var(--md-space-4);
    width: var(--md-container-card-width);
    max-width: 100%;
    padding: var(--md-container-card-inset) var(--md-space-8);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-large);
    background: var(--md-surface-container-lowest);
    color: var(--md-on-surface);
    container-type: inline-size;
}
.card > * { grid-column: 1 / -1; }
.card-header { height: var(--card-header); }
.card-fields, .card-footer {
    display: grid;
    min-width: 0;
    color: var(--md-on-surface-variant);
    font: var(--md-type-label-medium-weight) var(--md-container-card-figure) / var(--md-type-label-small-line-height) var(--md-font-mono);
    font-variant-numeric: tabular-nums;
}
.card-fields {
    grid-template-columns: minmax(0, 30fr) minmax(0, 28fr) minmax(0, 42fr);
    height: calc(var(--card-data-row) + var(--card-data-row));
}
.card-column {
    display: grid;
    grid-template-rows: repeat(2, minmax(0, 1fr));
    min-width: 0;
    min-height: 0;
    padding-inline: var(--md-space-4);
}
.card-column + .card-column { border-inline-start: 1px solid var(--md-hairline); }
/* Controls paint above the link that covers the card. */
:is(.card-fields, .card-footer) :deep(:is(a, button, [tabindex])) { position: relative; }
.card-footer {
    grid-template-areas: 'pr conflict failure children inbox outbox';
    grid-template-columns: minmax(var(--md-container-card-pr-min), 20fr) minmax(var(--md-icon-small), 10fr) minmax(var(--md-icon-small), 10fr) minmax(3.5rem, 32fr) minmax(2.2rem, 14fr) minmax(0, 14fr);
    height: var(--card-footer-row);
    border-block-start: 1px solid var(--md-hairline);
}
/* Track minima total 12.7rem; account for the card's fixed-width inset. */
@container (max-width: calc(14rem - 22px)) {
    .card-footer {
        height: auto;
        grid-template-areas: 'pr conflict failure failure' 'children inbox inbox outbox';
        grid-template-columns: minmax(0, 1fr) calc(var(--md-icon-small) + var(--md-space-4)) var(--md-icon-small) var(--md-space-4);
        grid-template-rows: repeat(2, var(--card-footer-row));
    }
}
@media (pointer: coarse) {
    .card {
        --card-header: var(--md-container-card-touch-target);
        --card-data-row: var(--md-container-card-touch-target);
        --card-footer-row: var(--md-container-card-touch-target);
        --card-control: var(--md-container-card-touch-target);
        padding-block: var(--md-container-card-touch-inset);
    }
}
.card[data-keyboard-focus]:focus, .card:has(.list-row-link:focus-visible) { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
/* Hovering or pressing a control does not light the card. */
.card:has(:is(.fixed-header-end, .card-fields, .card-footer) :is(a, button, [tabindex]):is(:hover, :focus-visible))::before { opacity: 0; }
/* The orchestrator stands out with an accent border and a faint accent tint. Children stay neutral. */
.card.orchestrator { border-color: var(--md-primary); background: color-mix(in srgb, var(--md-primary-container) 35%, var(--md-surface-container-lowest)); }
.card.ineligible > * { opacity: var(--md-disabled-content-opacity); }
.card.selected { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-width)); background: var(--md-primary-container); color: var(--md-on-primary-container); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .card[data-context] { border-style: dashed; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .card[data-context] { border-style: dashed; }
}
</style>
