<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import type {ContainerCardData, ContainerRow} from "../../protocol"
import {containerProgress, useDashboard} from "../../dashboard"
import {useRouter} from "vue-router"
import AgentTimeline from "./AgentTimeline.vue"
import {compactNumber, contextLabel, contextSize, contextUrgencyText} from "./context"
import ContainerActions from "../ContainerActions.vue"
import {useContainerRowGestures, type RowSelectionGesture} from "../../composables/useContainerRowGestures"
import ListRow from "./ListRow.vue"
import Icon from "./Icon.vue"
import MetricPopover from "./MetricPopover.vue"
import Tooltip from "./Tooltip.vue"
import StatusMenu from "../StatusMenu.vue"
import SessionPillStrip from "./SessionPillStrip.vue"
import StatusChip from "./StatusChip.vue"
import BusyPill from "./BusyPill.vue"
import {fitPills, narrowCard} from "./pillFit"
import {agentStatus, containerStatus, sortSessions} from "./status"
import {exceptionSummary, hasExceptions} from "./exceptions"
import SyncBadge from './SyncBadge.vue'
import PrBadge from './PrBadge.vue'
import ChildCountPill from './ChildCountPill.vue'
import InboxBadge from './InboxBadge.vue'
import ExceptionLinks from './ExceptionLinks.vue'
import Dialog from './Dialog.vue'
import {containerActions, presentContextActions, useContextActions} from '../../composables/contextActions'
import {flatMenuItems} from './menuTree'
import ContextActionViews from '../ContextActionViews.vue'

/**
 * The card's slots in their fixed order, each with the card fields it shows
 * and its column width. Settings pick fields; a slot shows while any of its
 * fields is selected, and order and widths never change.
 */
const SLOTS = [
    {name: "context", fields: ["context"], width: "8.5rem"},
    {name: "tokens", fields: ["tokens"], width: "4.5rem"},
    {name: "resources", fields: ["cpu", "memory"], width: "10.5rem"},
    {name: "sync", fields: ["git"], width: "7.5rem"},
    {name: "attention", fields: ["inbox", "warnings", "network"], width: "minmax(4rem,1fr)"},
] as const
type SlotName = typeof SLOTS[number]["name"]


const props = defineProps<{row: ContainerRow; context?: boolean
    /** The repository prefix, which session links need. */
    prefix?: string; selectionEnabled?: boolean; selecting?: boolean; selected?: boolean
    /** Merge-target mode: this card cannot take the merge, drawn dimmed. */
    ineligible?: boolean
    /** Mark the card as a child whose orchestrator is not listed beside it. */
    childMarker?: boolean; compact?: boolean; hideActions?: boolean; breadcrumb?: boolean; current?: boolean; expanded?: boolean
    /** Optional orchestration runner metadata, shown as supporting text. */
    runner?: string | null; density?: 'row'; metric?: 'cpu' | 'memory'; metricScale?: number; reader?: boolean; resetPosition?: () => void; cardSizeAction?: {item: import('./menuTree').MenuItem; run: () => void}}>()
const emit = defineEmits<{select: [gesture: RowSelectionGesture]; navigate: []; open: [event: MouseEvent]}>()
const menuOpen = defineModel<boolean>('menuOpen', {default: false})
const gestures = useContainerRowGestures(props, gesture => emit('select', gesture))
const {selectClick, beginPress, movePress, cancelPress} = gestures
const actionOpen = computed({
    get: () => props.reader ? menuOpen.value : gestures.actionOpen.value,
    set: value => { if (props.reader) menuOpen.value = value; else gestures.actionOpen.value = value },
})
const surfaceMenu = computed(() => props.breadcrumb || props.reader && !props.hideActions)
function activate(event: MouseEvent) {
    if (props.reader) actionOpen.value = true
    else emit('open', event)
}
function contextMenu(event: MouseEvent) {
    if (!props.reader) gestures.contextMenu(event)
    else if (!props.hideActions && !(event.target as Element).closest('a, [data-resource-action]')) {
        event.preventDefault()
        actionOpen.value = true
    }
}
function rowClick(event: MouseEvent) {
    if (!props.breadcrumb && !props.reader && (event.target as HTMLElement).closest('.list-row-link')) emit('navigate')
    if (selectClick(event)) return
    const target = event.target as HTMLElement
    if (target.closest('[data-resource-action], [data-session-action]')) return
    if (target.closest('[data-metric-trigger]')) {
        void router.push(containerRoute.value)
    }
}
function statusNavigate() {
    if (props.selectionEnabled && props.selecting) emit('select', {shiftKey: false, ctrlKey: false})
    else void router.push(containerRoute.value)
}
const descriptionId = useId()
const dashboard = useDashboard()
const ownPartActions = useContextActions()
const parentPartActions = inject<ReturnType<typeof useContextActions> | null>('compact-context-actions', null)
// Cards rendered by a menu disappear when a part closes it; its host owns the dialogs.
const partActions = parentPartActions ?? ownPartActions
const availableParts = computed(() => flatMenuItems(presentContextActions(containerActions(dashboard?.state.actionMenus[props.row.name] ?? []))))
function partAction(view: 'mounts' | 'egress') {
    const item = availableParts.value.find(entry => entry.view === view && !entry.disabled)
    if (!item) return
    partActions.select(item, props.row.name)
    emit('navigate')
}
const progress = computed(() => dashboard ? containerProgress(dashboard.state, props.row.name, !!props.row.create_phase) : [])
const router = useRouter()
function shows(name: string): boolean {
    const prefs = dashboard?.state.cardSettings
    if (!prefs) return true
    return prefs.card === null ? !!prefs.fields.find(field => field.name === name)?.card_default : prefs.card.includes(name)
}
// The attention slot also holds the exception icon, which no field selection hides.
const visibleSlots = computed(() => SLOTS.filter(slot => slot.fields.some(shows) || slot.name === "attention" && !!exceptions.value))
const slotColumns = computed(() => visibleSlots.value.map(slot => slot.width).join(" "))
function filled(name: SlotName, card: ContainerCardData | undefined): card is ContainerCardData {
    if (!card) return false
    switch (name) {
        case "context": return !!card.context
        case "tokens": return card.fresh_tokens != null
        case "attention": return shows("inbox") && !!card.inbox_unread || shows("warnings") && !!card.warnings?.length || !!exceptions.value
        default: return true
    }
}
const containerRoute = computed(() => ({name: 'container', params: {name: props.row.name}}))
const resourceRoute = computed(() => ({...containerRoute.value, query: {section: 'activity'}}))
const contextSession = computed(() => {
    const context = props.row.card?.context
    const matches = props.row.card?.sessions.filter(s => s.context && s.context.context_tokens === context?.context_tokens && s.context.context_window === context.context_window) ?? []
    return matches[0]
})
const tokenSession = computed(() => {
    const sessions = props.row.card?.sessions.filter(s => s.agent === 'claude') ?? []
    return sessions.length === 1 ? sessions[0] : undefined
})
function sessionRoute(session: typeof contextSession.value | undefined) {
    return props.prefix && session?.session_id ? {name: 'session', params: {prefix: props.prefix, agent: session.agent, sessionId: session.session_id}} : null
}
const tip = ref('')
const tipTrigger = ref<HTMLElement | null>(null)
const tipId = useId()
function showPartTip(event: Event, label: string) { tipTrigger.value = event.currentTarget as HTMLElement; tip.value = label }
function showContextTip(event: Event) {
    const context = props.row.card?.context
    if (!context) return
    const action = sessionRoute(contextSession.value) ? 'Open session' : null
    const reading = context.context_urgency === 'normal' ? null : contextUrgencyText(context)
    if (action || reading) showPartTip(event, [action, reading].filter(Boolean).join(' · '))
}
function hidePartTip() { tip.value = ''; tipTrigger.value = null }
function showResourceTip(event: MouseEvent | FocusEvent) {
    if (!(event instanceof MouseEvent && event.shiftKey)) showPartTip(event, 'Open resource history')
}
function navigatePart(route: NonNullable<ReturnType<typeof sessionRoute>> | typeof resourceRoute.value) {
    void router.push(route)
    emit('navigate')
}

/** The baseline deviations, only when there is one (#200); shown whatever the field selection, so none is lost. */
const exceptions = computed(() => hasExceptions(props.row.card?.exceptions) ? props.row.card!.exceptions! : null)
/** The attention slot's exception icon: its count and the words its tooltip and label use. */
const exceptionInfo = computed(() => {
    if (!exceptions.value) return null
    const {count, parts} = exceptionSummary(exceptions.value)
    const words = parts.join("; ")
    return {count, label: `${count} ${count === 1 ? "exception" : "exceptions"}: ${words}`, tip: words.charAt(0).toUpperCase() + words.slice(1)}
})
const exceptionsOpen = ref(false)
function showExceptionsTip(event: Event) { showPartTip(event, 'Show exceptions') }
function exceptionPartAction(view: 'mounts' | 'egress') {
    exceptionsOpen.value = false
    hidePartTip()
    partAction(view)
}
const rowValue = computed(() => props.metric === 'memory' ? props.row.card?.memory.used_bytes : props.row.card?.cpu.percent)
const rowScale = computed(() => props.metricScale ?? (props.metric === 'memory' ? props.row.card?.memory.limit_bytes : (props.row.card?.cpu.limit_cores || 1) * 100))
const loadWords = {ok: "normal load", mid: "moderate load", hi: "high load"} as const
const cpuLoad = computed(() => props.row.card?.cpu.percent === null ? "load unavailable" : loadWords[props.row.card?.cpu.load_level ?? "ok"])
const memoryLoad = computed(() => props.row.card?.memory.used_bytes === null ? "load unavailable" : loadWords[props.row.card?.memory.load_level ?? "ok"])
/** The container's own phase, only when it is not plainly Running. A failed
 * job's phase follows the warnings field, like its warning. */
const phase = computed(() => {
    if (!props.row.phase && props.row.state === "Running") return null
    const status = containerStatus(props.row)
    return status.status === "failed" && !shows("warnings") ? null : status
})
/** A plainly running container: its icon-only status opens Lifecycle, and is
 * drawn only when it has lifecycle actions to open. */
const running = computed(() => !props.row.phase && props.row.state === "Running")
const sessions = computed(() => shows("agent") ? sortSessions(props.row.card?.sessions ?? []) : [])
/** Pills kept on the title row; the rest fold into the "+N" chip (#200). Null
 * until measured, and while there is no layout, every pill shows. */
const shownPills = ref<number | null>(null)
const rowEl = ref<{$el: HTMLElement} | null>(null)
const pillsEl = ref<HTMLElement | null>(null)
const statusesEl = ref<HTMLElement | null>(null)
const scrollEdges = ref({left: false, right: false})
function updateScrollEdges() {
    const el = pillsEl.value
    if (el) scrollEdges.value = {left: el.scrollLeft > 1, right: el.scrollLeft + el.clientWidth < el.scrollWidth - 1}
}
function fitSessions() {
    if (props.compact) { shownPills.value = null; return }
    const row = rowEl.value?.$el, pills = pillsEl.value, statuses = statusesEl.value
    if (!row || !pills || !statuses) return
    const style = getComputedStyle(row)
    const inner = row.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
    if (!(inner > 0)) { shownPills.value = null; return }
    const widths = [...pills.querySelectorAll<HTMLElement>(".session-pill")].map(pill => pill.offsetWidth)
    const chip = pills.querySelector<HTMLElement>("[data-pill-more]")?.offsetWidth ?? 0
    const phaseEl = pills.querySelector<HTMLElement>(".phase")
    const actions = statuses.lastElementChild as HTMLElement | null
    const gap = parseFloat(getComputedStyle(pills).columnGap) || 0
    const outer = parseFloat(getComputedStyle(statuses).columnGap) || 0
    const budget = inner / 2 - (actions?.offsetWidth ?? 0) - outer - (phaseEl ? phaseEl.offsetWidth + gap : 0)
    shownPills.value = fitPills({widths, gap, chip, budget, narrow: narrowCard(row.offsetWidth)})
    void nextTick(updateScrollEdges)
}
let observer: ResizeObserver | undefined
onMounted(() => {
    fitSessions()
    if (typeof ResizeObserver !== "undefined" && rowEl.value) { observer = new ResizeObserver(fitSessions); observer.observe(rowEl.value.$el) }
})
onBeforeUnmount(() => observer?.disconnect())
watch(sessions, () => nextTick(fitSessions), {flush: "post"})
function bytes(value: number | null): string {
    if (value === null) return "?"
    if (value < 1024) return `${value} B`
    const units = ["KiB", "MiB", "GiB", "TiB"]
    let scaled = value / 1024
    let i = 0
    while (scaled >= 1024 && i < units.length - 1) { scaled /= 1024; i++ }
    return `${Number(scaled.toFixed(1))} ${units[i]}`
}
</script>

<template>
    <div v-if="density === 'row'" class="density-row" data-row-density :data-container="row.name">
        <router-link :to="containerRoute" class="density-link ui-focus-ring" @click="emit('navigate')">
            <StatusChip v-bind="containerStatus(row)" icon-only />
            <span class="density-name" :title="row.name">{{ row.short_name }}</span>
            <span class="density-value">{{ metric === 'memory' ? bytes(row.card?.memory.used_bytes ?? null) : row.card?.cpu.percent == null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}</span>
            <span v-if="row.card && rowValue != null && rowScale != null && rowScale > 0" class="density-bar ui-load-track" :data-level="(metric === 'memory' ? row.card.memory.load_level : row.card.cpu.load_level) === 'hi' ? 'crit' : (metric === 'memory' ? row.card.memory.load_level : row.card.cpu.load_level) === 'mid' ? 'warn' : 'ok'" aria-hidden="true"><span class="ui-load-fill" :style="{width: `${Math.min(100, Math.max(0, 100 * rowValue! / rowScale!))}%`}" /></span>
        </router-link>
    </div>
    <ListRow v-else ref="rowEl" :selected="selected || current" :action="surfaceMenu" :direct-surface="reader" :submenu="surfaceMenu ? row.name : undefined" :expanded="reader ? actionOpen : expanded" @activate="activate" @click.capture="rowClick" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress" @pointercancel="cancelPress" @contextmenu="contextMenu" one-line :to="breadcrumb || reader ? undefined : containerRoute" :link-label="reader ? `Actions for ${row.short_name}` : row.cells[0]" :link-description="descriptionId" :context="false"
        class="row" :class="{nested: row.depth > 0, orchestrator: row.orchestrator && !breadcrumb, compact, ineligible, reader}" :aria-disabled="ineligible || undefined" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-timeline="!compact && shows('agent_timeline') || undefined" :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @pointerleave="cancelPress">
        <template v-if="selecting || selected" #leading><span class="selection-mark" :data-selection-mark="selected ? 'checked' : 'empty'" aria-hidden="true">{{ selected ? '✓' : '' }}</span></template>
        <template #title><span class="heading"><span v-if="row.orchestrator" class="role helm" data-role-icon role="img" aria-label="Orchestrator" title="Orchestrator">⎈</span><span v-else-if="childMarker && row.child" class="role" data-role-icon role="img" :aria-label="`Child of ${row.child.orchestrator_short_name}`" :title="`Child of ${row.child.orchestrator_short_name}`"><Icon name="child" size="small" /></span><span class="name" :title="row.name">{{ row.short_name }}</span></span></template>
        <template #trailing><div ref="statusesEl" class="statuses"><span :id="descriptionId" ref="pillsEl" class="pills" :data-scroll-left="scrollEdges.left || undefined" :data-scroll-right="scrollEdges.right || undefined" @scroll="updateScrollEdges"><ChildCountPill v-if="row.orchestrator && row.child_count" :row="row" /><template v-if="progress.length || row.create_phase"><BusyPill v-if="row.create_phase" :label="`Creating · ${row.create_phase}`" /><BusyPill v-for="(label, index) in progress" :key="index" :label="label" /></template><StatusChip v-else-if="compact && phase" v-bind="phase" /><StatusMenu v-else-if="phase" class="phase" :name="row.name" :status="phase" icon-only @navigate="statusNavigate" /><StatusChip v-else-if="compact && running" status="running" label="running" icon-only /><StatusMenu v-else-if="running && !compact" class="phase" :name="row.name" :status="{status: 'running', label: 'running'}" icon-only optional /><SessionPillStrip v-if="sessions.length" :sessions="sessions" :prefix="prefix" :name="row.cells[0]" :shown="shownPills" :compact="compact" @navigate="emit('navigate')" /></span><Icon v-if="breadcrumb" name="forward" size="small" /><slot name="controls" /><span v-if="!hideActions && !breadcrumb" class="card-actions" @click.stop><ContainerActions :name="row.name" hide-progress :include-ancestors="compact" :viewport-anchor="reader" :reset-position="resetPosition" :card-size-action="cardSizeAction" v-model:open="actionOpen" @select="emit('navigate')" /></span></div></template>
        <p class="runner"><span v-if="!(current || compact && row.child || runner)" class="slot-empty" aria-hidden="true">—</span><template v-if="current">this container<template v-if="compact && row.child || runner"> · </template></template><template v-if="compact && row.child">State: {{ row.child.state }}</template><template v-if="runner">{{ compact && row.child ? ' · ' : '' }}Runner: {{ runner }}</template></p>
        <div class="metrics">
            <div class="metrics-line">
            <div class="slots-box"><div class="slots" :style="{'--slot-columns': slotColumns}">
                <span v-for="slot in visibleSlots" :key="slot.name" class="slot" :data-slot="slot.name">
                    <span v-if="!filled(slot.name, row.card)" class="slot-empty" aria-hidden="true">—</span>
                    <template v-else-if="!row.card" />
                    <template v-else-if="slot.name === 'context'">
                        <component :is="sessionRoute(contextSession) ? 'button' : 'span'" v-if="row.card.context" :type="sessionRoute(contextSession) ? 'button' : undefined" :data-session-action="sessionRoute(contextSession) ? 'context' : undefined" :class="sessionRoute(contextSession) ? 'part ui-state-layer ui-focus-ring' : ''" @click.stop="sessionRoute(contextSession) && navigatePart(sessionRoute(contextSession)!)" @mouseenter="showContextTip($event)" @mouseleave="hidePartTip" @focus="showContextTip($event)" @blur="hidePartTip" class="metric context" :data-level="row.card.context.context_urgency" :aria-describedby="tipTrigger?.dataset.sessionAction === 'context' ? tipId : undefined" :aria-label="contextLabel(row.card.context)">ctx {{ row.card.context.context_percent !== null ? `${row.card.context.context_percent}%` : contextSize(row.card.context.context_tokens) }}<span v-if="row.card.context.context_urgency !== 'normal'" class="urgency-word">{{ row.card.context.context_label }}</span></component>
                    </template>
                    <component :is="sessionRoute(tokenSession) ? 'button' : 'span'" :type="sessionRoute(tokenSession) ? 'button' : undefined" :data-session-action="sessionRoute(tokenSession) ? 'tokens' : undefined" :class="sessionRoute(tokenSession) ? 'part ui-state-layer ui-focus-ring' : ''" @click.stop="sessionRoute(tokenSession) && navigatePart(sessionRoute(tokenSession)!)" @mouseenter="sessionRoute(tokenSession) && showPartTip($event, 'Open session')" @mouseleave="hidePartTip" @focus="sessionRoute(tokenSession) && showPartTip($event, 'Open session')" @blur="hidePartTip" v-else-if="slot.name === 'tokens'" class="metric" :aria-describedby="tipTrigger?.dataset.sessionAction === 'tokens' ? tipId : undefined" :aria-label="`Fresh tokens ${row.card.fresh_tokens}`">{{ compactNumber(row.card.fresh_tokens!) }} tok</component>
                    <template v-else-if="slot.name === 'resources'">
                        <MetricPopover v-if="shows('cpu')" shift-preview metric="cpu" :history="row.card.history ?? []" :percent="row.card.cpu.percent" :limit-cores="row.card.cpu.limit_cores"
                            class="metric part ui-state-layer ui-focus-ring" role="link" data-resource-action="cpu" :data-load="row.card.cpu.load_level"
                            :aria-label="`CPU ${row.card.cpu.percent === null ? 'unknown' : `${row.card.cpu.percent}%`}: ${cpuLoad}. Open resource history`"
                            @click.stop="navigatePart(resourceRoute)" @keydown.enter.stop.prevent="navigatePart(resourceRoute)"
                            @mouseenter="showResourceTip" @mouseleave="hidePartTip" @focus="showResourceTip" @blur="hidePartTip" @preview="hidePartTip">
                            <span class="metric-figure"><Icon name="cpu" size="small" />{{ row.card.cpu.percent === null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}</span><span class="load-word">{{ cpuLoad }}</span>
                        </MetricPopover>
                        <MetricPopover v-if="shows('memory')" shift-preview metric="memory" :history="row.card.history ?? []" :used-bytes="row.card.memory.used_bytes" :limit-bytes="row.card.memory.limit_bytes"
                            class="metric part ui-state-layer ui-focus-ring" role="link" data-resource-action="memory" :data-load="row.card.memory.load_level"
                            :aria-label="`Memory ${bytes(row.card.memory.used_bytes)}: ${memoryLoad}. Open resource history`"
                            @click.stop="navigatePart(resourceRoute)" @keydown.enter.stop.prevent="navigatePart(resourceRoute)"
                            @mouseenter="showResourceTip" @mouseleave="hidePartTip" @focus="showResourceTip" @blur="hidePartTip" @preview="hidePartTip">
                            <span class="metric-figure"><Icon name="memory" size="small" />{{ bytes(row.card.memory.used_bytes) }}</span><span class="load-word">{{ memoryLoad }}</span>
                        </MetricPopover>
                    </template>
                    <SyncBadge v-else-if="slot.name === 'sync'" :git="row.card.git" :variant="dashboard?.state.cardSettings?.sync ?? 'target'" />
                    <template v-else-if="slot.name === 'attention'">
                        <InboxBadge v-if="shows('inbox') && row.card.inbox_unread" :count="row.card.inbox_unread" />
                        <template v-if="shows('warnings')"><span v-for="warning in row.card.warnings" :key="warning.kind" class="warning" :aria-label="warning.label"><Icon name="warning" size="small" />{{ warning.label }}</span></template>
                        <Dialog v-if="exceptions && exceptionInfo" v-model:open="exceptionsOpen" title="Exceptions" placement="popover" close-label="Close exceptions">
                            <template #trigger><button type="button" class="metric exceptions-trigger part ui-state-layer ui-focus-ring" data-exceptions :aria-label="exceptionInfo.label" :aria-describedby="tipTrigger?.dataset.exceptions !== undefined ? tipId : undefined" @mouseenter="showExceptionsTip" @mouseleave="hidePartTip" @focus="showExceptionsTip" @blur="hidePartTip" @click="hidePartTip"><Icon name="lock-open" size="small" />{{ exceptionInfo.count }}</button></template>
                            <div class="exceptions"><ExceptionLinks :exceptions="exceptions" :name="row.name" card-parts :mounts-action="availableParts.some(item => item.view === 'mounts' && !item.disabled)" :egress-action="availableParts.some(item => item.view === 'egress' && !item.disabled)" @part-action="exceptionPartAction" /></div>
                        </Dialog>
                    </template>
                </span>
            </div></div>
            <span class="pr-cell"><PrBadge v-if="row.card?.pr" :pr="row.card.pr" @navigate="emit('navigate')" /></span>
            </div>
        </div>
        <ContextActionViews v-if="partActions === ownPartActions" :actions="ownPartActions" />
        <Tooltip :open="!!tip" :passive-escape="tip === 'Open resource history'" :trigger="tipTrigger ?? undefined" :id="tipId" @dismiss="hidePartTip">{{ tip }}</Tooltip>
        <AgentTimeline v-if="!compact && shows('agent_timeline')" compact activate-to-inspect :samples="row.card?.history ?? []" />
        <slot />
    </ListRow>
</template>

<style src="./pill.css"></style>
<style src="./load-track.css"></style>
<style scoped>
.density-link { display: flex; align-items: center; gap: var(--md-space-8); min-height: var(--md-target-min); padding: 0 var(--md-space-8); color: var(--md-on-surface); text-decoration: none; }
.density-link:hover { background: var(--md-surface-container-highest); }
.density-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.density-value { font-family: var(--md-font-mono); }
.density-bar { width: var(--md-target-min); flex: none; }
.row[data-timeline] { padding-bottom: var(--md-target-min); }
.reader :deep(.list-row-trailing) { max-width: 100%; }
.runner { flex-basis: 100%; margin: 0; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); overflow-wrap: anywhere; }
.part { cursor: pointer; border: 0; padding: 0; background: transparent; color: inherit; font: inherit; border-radius: var(--md-shape-extra-small); }
.heading, .statuses, .metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.heading, .statuses { gap: var(--md-space-8); flex-wrap: nowrap; min-width: 0; max-width: 100%; }
/* The title row keeps the menu button's height before the menus arrive, so a card never grows. */
.heading { min-height: var(--md-target-min); }
/* Session pills still fold, while any remaining overflow stays reachable. */
.pills { position: relative; display: inline-flex; align-items: center; gap: var(--md-space-4); flex: 0 1 auto; min-width: 0; overflow-x: auto; scrollbar-width: none; }
.pills::-webkit-scrollbar { display: none; }
.pills[data-scroll-right] { mask-image: linear-gradient(to right, var(--md-on-surface) calc(100% - var(--md-space-12)), transparent); }
.pills[data-scroll-left] { mask-image: linear-gradient(to right, transparent, var(--md-on-surface) var(--md-space-12)); }
.pills[data-scroll-left][data-scroll-right] { mask-image: linear-gradient(to right, transparent, var(--md-on-surface) var(--md-space-12), var(--md-on-surface) calc(100% - var(--md-space-12)), transparent); }
.card-actions { display: inline-flex; flex: none; margin-right: calc(var(--md-space-16) - var(--md-space-32)); }
.phase { flex: none; }
/* A folded pill (or an unused chip) stays in the DOM, out of flow, so it can still be measured. */
.pills :deep([data-folded]) { position: absolute; visibility: hidden; pointer-events: none; }
.pill-more { cursor: pointer; }
.pill-link, .pill-more-menu { display: inline-flex; flex: none; border-radius: var(--md-shape-full); color: inherit; text-decoration: none; }
.role { display: inline-flex; flex: none; color: var(--md-on-surface-variant); }
.helm { color: var(--md-primary); }
/* The orchestrator stands out with an accent border and a faint accent tint. Children stay neutral. */
.row.orchestrator { border-color: var(--md-primary); background: color-mix(in srgb, var(--md-primary-container) 35%, var(--md-surface-container-lowest)); }
.row.ineligible > * { opacity: var(--md-disabled-content-opacity); }
.row.selected { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-width)); background: var(--md-primary-container); }
.selection-mark { display: grid; place-items: center; width: var(--md-icon-medium); height: var(--md-icon-medium); border: var(--md-focus-ring-width) solid var(--md-outline); border-radius: var(--md-shape-full); background: var(--md-surface-container-lowest); }
.selection-mark[data-selection-mark="checked"] { color: var(--md-on-primary); background: var(--md-primary); border-color: var(--md-primary); }
.name { min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.name, .metrics { font-family: var(--md-font-mono); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .row[data-context] { border-style: dashed; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .row[data-context] { border-style: dashed; }
}
/* Fixed slots: one column per shown slot in a fixed order and width (--slot-columns),
   wrapping onto further rows of the same equal columns when the card is narrow. */
.metric-figure { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.compact .metrics { margin-top: 0; }
.compact .slots { gap: var(--md-space-4); }
.metrics { margin-top: var(--md-space-8); color: var(--md-on-surface-variant); }
/* The PR column is reserved on every card, so the slots keep the same width (and columns) with or without a PR. */
/* The slots are the size container, so the narrow layouts judge the width left beside the PR column. */
.slots-box { container-type: inline-size; min-width: 0; }
.metrics-line { display: grid; grid-template-columns: minmax(0, 1fr) var(--pr-width, 3.5rem); align-items: center; gap: var(--md-space-12); }
.pr-cell { display: flex; justify-content: flex-end; }
.slots { display: grid; grid-template-columns: var(--slot-columns); gap: var(--md-space-4) var(--md-space-12); align-items: center; font-variant-numeric: tabular-nums; }
/* Narrow: rows of three (context, tokens, resources / sync, attention);
   the middle column holds the shortest slots, the last the widest. */
@container (max-width: 40rem) {
    .slots { grid-template-columns: minmax(0, 5fr) minmax(0, 3fr) minmax(0, 8fr); }
}
@container (max-width: 18rem) {
    .slots { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.slot { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-4); min-width: 0; }
.slot-empty { color: var(--md-outline); }
/* The diff wraps under the counts as a whole on a narrow card, cut off only when longer than the slot. */
.metric.sync { flex-wrap: wrap; min-width: 0; max-width: 100%; }
.git-diff { white-space: nowrap; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.metric[data-load], .context[data-level]:not([data-level="normal"]), .git-ahead, .git-behind, .pr, .loose, .exceptions-trigger { background: var(--md-indicator-surface); }
.metric[data-load="ok"] { color: var(--md-indicator-load-ok); }
.metric[data-load="mid"] { color: var(--md-indicator-load-mid); }
.metric[data-load="hi"] { color: var(--md-indicator-load-hi); }
.context[data-level="warning"] { color: var(--md-indicator-caution); }
.context[data-level="optimize"] { color: var(--md-indicator-load-mid); }
.context[data-level="pressure"] { color: var(--md-indicator-load-hi); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-on-surface-variant); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
a.pr:hover { text-decoration: underline; }
.pr[data-pr-state="open"] { color: var(--md-indicator-positive); }
.pr[data-pr-state="draft"] { color: var(--md-on-surface-variant); }
.pr[data-pr-state="closed"] { color: var(--md-indicator-negative); }
/* E-ink has no greys: a draft PR keeps the indicator ink, like every other state there. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); }
}
/* The exception popover: compact links into the container details, each with its tooltip. */
.exceptions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-4) var(--md-space-12); font-family: var(--md-font-mono); color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.exceptions-trigger { color: var(--md-indicator-network); }
.exception { display: inline-flex; align-items: center; gap: var(--md-space-4); border-radius: var(--md-shape-extra-small); color: inherit; text-decoration: none; }
.loose { color: var(--md-indicator-network); }
.mount-letter { font-weight: var(--md-type-emphasis-weight); }
.mount-letter[data-level="off"] { font-weight: normal; color: var(--md-outline); }
.mount-letter[data-level="short"] { color: var(--md-mount-short); }
.mount-letter[data-level="hour"] { color: var(--md-mount-hour); }
.mount-letter[data-level="hours"] { color: var(--md-mount-hours); }
.mount-letter[data-level="long"] { color: var(--md-mount-long); }
.mount-letter[data-level="unbounded"] { color: var(--md-mount-unbounded); }
/* E-ink has no greys or hues: an off letter is struck through instead of dimmed, and the
   time left is the underline (dotted under 15 min, dashed under 1 h, solid under 4 h,
   none longer, double with no expiry). */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .mount-letter[data-level="off"] { color: inherit; text-decoration: line-through; }
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .mount-letter[data-level="off"] { color: inherit; text-decoration: line-through; }
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
.load-word { display: none; margin-left: var(--md-space-4); }
/* Two context limits can share a similar figure, so the word shows in every theme.
   Without room beside the figure it moves below as a whole; the figure never breaks. */
.metric.context { flex-wrap: wrap; gap: 0 var(--md-space-6); white-space: nowrap; }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: inline-block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: inline-block; }
}
.warning { display: inline-flex; align-items: center; gap: var(--md-space-4); padding: 0 var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.warning { color: var(--md-on-error-container); background: var(--md-error-container); border-color: var(--md-error); }
</style>
