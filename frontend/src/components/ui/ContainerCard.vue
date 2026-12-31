<script setup lang="ts">
import {computed, inject, provide, ref, shallowRef, watch} from "vue"
import {routeLocationKey} from "vue-router"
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
import CardTitle from "./card/CardTitle.vue"
import CardUsage from "./card/CardUsage.vue"
import SessionChooser, {type CurrentSession} from "./SessionChooser.vue"
import {CARD_TARGETS_TABBABLE} from "./cardTargetFocus"
import {provideCard} from "./card/cardContext"
import {FOOTER_GRID} from "./card/footerTitle"
import {cardDestination, sessionsKnown} from "./card/cardSessions"
import type {MenuItem} from "./menuTree"
import {agentStatus, sortSessions} from "./status"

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
    hideActions?: boolean
    /** Outside the grid, also in another menu: the card's own menu keeps the container's ancestors. */
    includeAncestors?: boolean
    /** A one-link menu row that opens its submenu (`open`) instead of the full card. */
    breadcrumb?: boolean; current?: boolean; expanded?: boolean
    /** A ranking row with one metric instead of the full card. */
    density?: "row"; metric?: "cpu" | "memory"; metricScale?: number
    /** The session reader's floating card: its body always opens the session chooser. */
    reader?: boolean
    /** What the session being read is called, for its row in the chooser once it has ended. */
    sessionTitle?: string | null
    resetPosition?: () => void; cardSizeAction?: {item: MenuItem; run: () => void}
    /** In the grid, which is one tab stop: whether Tab reaches this card, and from it its controls. */
    gridFocus?: "none" | "card" | "controls"}>()
const emit = defineEmits<{select: [gesture: RowSelectionGesture]; navigate: []; open: [event: MouseEvent]}>()
const menuOpen = defineModel<boolean>("menuOpen", {default: false})
const dashboard = useDashboard()

const gestures = useContainerRowGestures(props, gesture => emit("select", gesture), {pressMenu: !props.reader})
const {selectClick, beginPress, movePress, cancelPress} = gestures
const actionOpen = computed({
    get: () => props.reader ? menuOpen.value : gestures.actionOpen.value,
    set: value => { if (props.reader) menuOpen.value = value; else gestures.actionOpen.value = value },
})
function contextMenu(event: MouseEvent) {
    if (!props.reader) gestures.contextMenu(event)
    else if (!props.hideActions && !(event.target as Element).closest("a:not([data-card-surface])")) {
        event.preventDefault()
        actionOpen.value = true
    }
}
const containerRoute = computed(() => ({name: "container", params: {name: props.row.name}}))
const sessions = computed(() => sortSessions(props.row.card?.sessions ?? []))
const destination = computed(() => cardDestination(sessions.value, props.prefix, containerRoute.value, !!props.reader))
const chooserOpen = ref(false)
const agentPill = shallowRef<HTMLElement>()
// Absent in a standalone mount without a router.
const route = inject(routeLocationKey, undefined)
/** The session whose transcript the page shows: the reader's own, live or ended, or one of this card's live ones. */
const currentSession = computed<CurrentSession | undefined>(() => {
    const {prefix, agent, sessionId} = route?.params ?? {}
    if (prefix !== props.prefix || typeof agent !== "string" || typeof sessionId !== "string") return undefined
    return props.reader || sessions.value.some(session => session.agent === agent && session.session_id === sessionId)
        ? {agent, session_id: sessionId, title: props.sessionTitle} : undefined
})

provide(CARD_TARGETS_TABBABLE, computed(() => props.gridFocus === undefined || props.gridFocus === "controls"))
const root = ref<HTMLElement>()
/** The card itself, when its session shortcut opened the chooser. */
const chooserOrigin = shallowRef<HTMLElement>()
watch(chooserOpen, open => {
    if (open) chooserOrigin.value = document.activeElement === root.value ? root.value : undefined
}, {flush: "sync"})
const surface = ref<{$el: HTMLElement} | HTMLElement | null>(null)
const surfaceElement = () => surface.value instanceof HTMLElement ? surface.value : surface.value?.$el
/** Where the card led when the pointer went down; undefined while no press began on it. */
let pressed: string | undefined
function pointerDown(event: PointerEvent) {
    pressed = destination.value.key
    beginPress(event)
}
/** While marking, a press focused the control it met without using it, so Escape need not back out of it. */
function leaveControl() {
    if (root.value?.contains(document.activeElement)) root.value.focus({preventScroll: true})
}
/** A cell that only explains itself. It leaves its clicks to the card, so it is no dead spot. */
const isInert = (event: MouseEvent) => !!(event.target as Element).closest("[data-card-target]")?.matches("span")
/** Browsers open no tab for a scripted `auxclick`, but they do for a `click` of the middle button. */
function giveToSurface({button, ctrlKey, metaKey, shiftKey, altKey}: MouseEvent) {
    surfaceElement()?.dispatchEvent(new MouseEvent("click", {bubbles: true, cancelable: true, button, ctrlKey, metaKey, shiftKey, altKey}))
}
function clickCard(event: MouseEvent) {
    const from = pressed
    pressed = undefined
    // The press began on a card that has left since, and this one took its place. A key has no press.
    if (event.detail && from === undefined) {
        event.preventDefault()
        event.stopImmediatePropagation()
        return
    }
    // Sessions came or went between press and release: this click meant another place.
    const moved = !!event.detail && from !== destination.value.key
    if (isInert(event)) {
        // As the surface first, so that marking and new tabs work as they do around it.
        if (props.selecting || !moved) giveToSurface(event)
        if (props.selecting && event.detail) leaveControl()
        return
    }
    if (selectClick(event)) {
        if (event.detail) leaveControl()
        return
    }
    const control = (event.target as Element).closest("a, button, input, select, textarea, summary, label, [tabindex]")
    const onSurface = !!control && control === surfaceElement()
    if (!onSurface && control !== agentPill.value) return
    if (moved) {
        event.preventDefault()
        event.stopImmediatePropagation()
    } else if (onSurface && destination.value.to && event.button === 0) emit("navigate")
}

/** A middle click opens a link in a tab, but while cards are being marked nothing navigates. */
function auxClick(event: MouseEvent) {
    if (event.button !== 1) return
    if (props.selecting) {
        event.preventDefault()
        event.stopImmediatePropagation()
        leaveControl()
    } else if (isInert(event) && destination.value.to && pressed === destination.value.key) giveToSurface(event)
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
    sessions,
    destination,
    chooserOpen,
    agentPill,
    quick,
    openQuick(key) {
        const item = quick(key)
        if (!item) return
        // Refused with its reason; the card led nowhere.
        partActions.select(item, props.row.name)
        if (!item.disabled) emit("navigate")
    },
    navigated: () => emit("navigate"),
})
</script>

<template>
    <CardDensityRow v-if="density === 'row'" :row="row" :metric="metric" :scale="metricScale" @navigate="emit('navigate')" />
    <CardMenuRow v-else-if="breadcrumb" :row="row" :current="current" :expanded="expanded" :working="workLabel" @open="emit('open', $event)" />
    <li v-else ref="root" class="row card list-row ui-state-layer ui-card-targets" :class="{nested: row.depth > 0, orchestrator: row.orchestrator, ineligible, reader, selected, stale: !!dashboard?.staleReason}"
        :tabindex="gridFocus && (gridFocus === 'none' ? -1 : 0)" :aria-label="gridFocus && row.short_name"
        :aria-disabled="ineligible || undefined" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @click.capture="clickCard" @auxclick.capture="auxClick" @pointerdown.capture="pointerDown" @pointermove="movePress" @pointerup="cancelPress" @pointercancel="cancelPress" @pointerleave="cancelPress" @contextmenu="contextMenu">
        <!-- Another destination is another element, so a native click cannot follow a link that changed under it. -->
        <router-link v-if="destination.to" ref="surface" :key="destination.key" :to="destination.to" class="card-surface list-row-link" data-card-surface tabindex="-1" aria-hidden="true" @mousedown.prevent />
        <button v-else ref="surface" key="chooser" type="button" class="card-surface list-row-link" data-card-surface tabindex="-1" aria-hidden="true" @mousedown.prevent @click="chooserOpen = true"></button>
        <CardHeader class="card-header" v-model:menu-open="actionOpen" :selecting="selecting" :selected="selected" :child-marker="childMarker" :include-ancestors="includeAncestors" :reader="reader" :hide-actions="hideActions"
            :reset-position="resetPosition" :card-size-action="cardSizeAction">
            <template #controls><slot name="controls" /></template>
        </CardHeader>
        <div class="card-fields">
            <CardAccess class="card-column" />
            <CardGit class="card-column" />
            <CardUsage class="card-column" />
        </div>
        <CardFooter class="card-footer" :style="FOOTER_GRID"><template #title><CardTitle /></template></CardFooter>
        <SessionChooser v-model:open="chooserOpen" :sessions="sessions" :incomplete="!sessionsKnown(row.card)" :name="row.short_name" :prefix="prefix" :current="currentSession" :anchor="agentPill" :origin="chooserOrigin" @navigate="emit('navigate')" />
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
    grid-template-columns: auto minmax(0, 1fr) auto;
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
    grid-template-areas: var(--footer-areas);
    grid-template-columns: var(--footer-columns);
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
/* The body's link or button lies under the cells; what is not a cell leads to it. */
.card-surface { grid-area: auto; position: absolute; inset: 0; border-radius: inherit; }
button.card-surface { width: 100%; height: 100%; margin: 0; padding: 0; border: 0; background: transparent; cursor: pointer; }
.card:focus { outline: none; }
/* Also over the outline of a selected card. */
.card.card:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
/* Only the active part lights up, not the card around it. */
.card:has([data-interactive]:is(:hover, :focus-visible))::before { opacity: 0; }
/* The orchestrator stands out with an accent border and a faint accent tint. Children stay neutral. */
.card.orchestrator { border-color: var(--md-primary); background: color-mix(in srgb, var(--md-primary-container) 35%, var(--md-surface-container-lowest)); }
/* Last known values: the boundary says so without moving anything inside it. */
.card.stale { border-style: dashed; border-color: var(--md-outline); }
.card.ineligible > * { opacity: var(--md-disabled-content-opacity); }
.card.selected { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-width)); background: var(--md-primary-container); color: var(--md-on-primary-container); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .card[data-context] { border-style: dashed; }
    /* Every card is dashed now; the context keeps its own mark. */
    .card.stale[data-context] { border-style: dotted; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .card[data-context] { border-style: dashed; }
    /* Every card is dashed now; the context keeps its own mark. */
    .card.stale[data-context] { border-style: dotted; }
}
</style>
