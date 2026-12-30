<script setup lang="ts">
import {computed, inject, ref} from "vue"
import type {ContainerRow, QuickKey} from "../../protocol"
import {containerProgress, useDashboard} from "../../dashboard"
import {useContextActions} from "../../composables/contextActions"
import {useContainerRowGestures, type RowSelectionGesture} from "../../composables/useContainerRowGestures"
import ContextActionViews from "../ContextActionViews.vue"
import CardAccess from "./card/CardAccess.vue"
import CardDensityRow from "./card/CardDensityRow.vue"
import CardFooter from "./card/CardFooter.vue"
import CardGit from "./card/CardGit.vue"
import CardHeader from "./card/CardHeader.vue"
import CardMenuRow from "./card/CardMenuRow.vue"
import CardUsage from "./card/CardUsage.vue"
import {provideCard} from "./card/cardContext"
import type {MenuItem} from "./menuTree"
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
const dashboard = useDashboard()

const gestures = useContainerRowGestures(props, gesture => emit("select", gesture))
const {selectClick, beginPress, movePress, cancelPress} = gestures
const actionOpen = computed({
    get: () => props.reader ? menuOpen.value : gestures.actionOpen.value,
    set: value => { if (props.reader) menuOpen.value = value; else gestures.actionOpen.value = value },
})
function contextMenu(event: MouseEvent) {
    if (!props.reader) gestures.contextMenu(event)
    else if (!props.hideActions && !(event.target as Element).closest("a")) {
        event.preventDefault()
        actionOpen.value = true
    }
}
const containerRoute = computed(() => ({name: "container", params: {name: props.row.name}}))
const surface = ref<{$el: HTMLElement} | null>(null)
/** What the card's body does: open the container, or the menu in the reader. Later destinations belong here. */
function activateSurface(event: MouseEvent) {
    if (props.reader) { if (!props.hideActions) actionOpen.value = true }
    else {
        const {ctrlKey, metaKey, shiftKey, altKey} = event
        surface.value?.$el.dispatchEvent(new MouseEvent("click", {bubbles: true, cancelable: true, ctrlKey, metaKey, shiftKey, altKey}))
    }
}
function clickCard(event: MouseEvent) {
    if (selectClick(event)) return
    const control = (event.target as Element).closest("a, button, input, select, textarea, summary, label, [tabindex]")
    if (control && control === surface.value?.$el) emit("navigate")
    // A cell that only explains itself leaves the click to the card, so it is no dead spot.
    else if (control?.matches("span[data-card-target]") || (props.reader && !(event.currentTarget as Element).contains(control))) activateSurface(event)
}

const ownPartActions = useContextActions()
// Cards rendered by a menu disappear when a part closes it; its host owns the dialogs.
const partActions = inject<ReturnType<typeof useContextActions> | null>("compact-context-actions", null) ?? ownPartActions
const quick = (key: QuickKey) => dashboard?.state.cardActions[props.row.name]?.find(item => item.quick === key)
const workLabel = computed(() => [props.row.create_phase && `Creating · ${props.row.create_phase}`,
    ...dashboard ? containerProgress(dashboard.state, props.row.name, !!props.row.create_phase) : []].filter(Boolean).join(" · "))
provideCard(() => props.row, {
    prefix: computed(() => props.prefix),
    containerRoute,
    workLabel,
    quick,
    openQuick(key) {
        const item = quick(key)
        if (!item || item.disabled) return
        partActions.select(item, props.row.name)
        emit("navigate")
    },
    navigated: () => emit("navigate"),
})
</script>

<template>
    <CardDensityRow v-if="density === 'row'" :row="row" :metric="metric" :scale="metricScale" @navigate="emit('navigate')" />
    <CardMenuRow v-else-if="breadcrumb" :row="row" :current="current" :expanded="expanded" :working="workLabel" @open="emit('open', $event)" />
    <li v-else class="row card list-row ui-state-layer ui-card-targets" :class="{nested: row.depth > 0, orchestrator: row.orchestrator, compact, ineligible, reader, selected}"
        :aria-disabled="ineligible || undefined" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @click.capture="clickCard" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress" @pointercancel="cancelPress" @pointerleave="cancelPress" @contextmenu="contextMenu">
        <router-link v-if="!reader" ref="surface" :to="containerRoute" class="card-surface list-row-link" tabindex="-1" aria-hidden="true" @mousedown.prevent />
        <CardHeader class="card-header" v-model:menu-open="actionOpen" :selecting="selecting" :selected="selected" :child-marker="childMarker" :compact="compact" :reader="reader" :hide-actions="hideActions"
            :reset-position="resetPosition" :card-size-action="cardSizeAction">
            <template #controls><slot name="controls" /></template>
        </CardHeader>
        <div class="card-fields">
            <CardAccess class="card-column" />
            <CardGit class="card-column" />
            <CardUsage class="card-column" />
        </div>
        <CardFooter class="card-footer" />
        <ContextActionViews v-if="partActions === ownPartActions" :actions="ownPartActions" />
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
    --md-icon-extra-small: var(--md-container-card-icon);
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
    padding-inline: var(--md-container-card-column-inset);
}
.card-column + .card-column { border-inline-start: 1px solid var(--md-hairline); }
.card-footer {
    grid-template-areas: 'pr conflict failure children inbox outbox';
    grid-template-columns: minmax(0, 20fr) minmax(0, 10fr) minmax(0, 10fr) minmax(0, 32fr) minmax(0, 14fr) minmax(0, 14fr);
    height: var(--card-footer-row);
    border-block-start: 1px solid var(--md-hairline);
}
/* Access keeps room for its letters when the card is narrow. */
@container (max-width: 19rem) {
    .card-fields { grid-template-columns: minmax(0, 34fr) minmax(0, 27fr) minmax(0, 39fr); }
}
/* A small card gives the numbers what the two marks do not need. */
@container (max-width: 16rem) {
    .card-footer { grid-template-columns: minmax(0, 24fr) minmax(0, 8fr) minmax(0, 8fr) minmax(0, 30fr) minmax(0, 15fr) minmax(0, 15fr); }
}
/* Six full slots do not fit beside each other below this (the card's own inset excluded). */
@container (max-width: calc(14rem - 22px)) {
    .card-footer {
        height: auto;
        grid-template-areas: 'pr conflict failure' 'children inbox outbox';
        grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr) minmax(0, 1fr);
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
/* The body's link lies under the cells; what is not a cell leads to it. */
.card-surface { grid-area: auto; position: absolute; inset: 0; border-radius: inherit; }
.card[data-keyboard-focus]:focus { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
/* Only the active part lights up, not the card around it. */
.card:has([data-interactive]:is(:hover, :focus-visible))::before { opacity: 0; }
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
