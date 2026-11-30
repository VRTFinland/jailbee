<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import type {CardGit, ContainerCardData, ContainerRow, ContainerDetailsView, SyncTargetKind} from "../../protocol"
import {useDashboard} from "../../dashboard"
import {useRoute, useRouter} from "vue-router"
import Button from "./Button.vue"
import DetailsPopover from "./DetailsPopover.vue"
import Dialog from "./Dialog.vue"
import ContainerDetails from "./ContainerDetails.vue"
import AgentTimeline from "./AgentTimeline.vue"
import {compactNumber, contextLabel, contextPercent} from "./context"
import ContainerActions from "../ContainerActions.vue"
import ListRow from "./ListRow.vue"
import Icon from "./Icon.vue"
import StatusChip from "./StatusChip.vue"
import SessionPill from "./SessionPill.vue"
import {fitPills, NARROW_CARD_PX, sessionsTooltip} from "./pillFit"
import {agentStatus, cardStatus, containerStatus, sortSessions} from "./status"
import type {IconName} from "./material-symbols/paths"

const HOVER_OPEN_DELAY_MS = 800
const SYNC_ICONS: Record<SyncTargetKind, IconName> = {host: "call-split", orchestrator: "hub", pr: "merge"}

/** What a card's sync slot shows: the sync target's counts, or the host branch's. */
interface SyncView {kind: SyncTargetKind | null; fallback: boolean; ahead: number | null; behind: number | null; diff: string | null; ref: string | null}
function syncView(git: CardGit, variant: "target" | "host"): SyncView {
    if (variant === "host") return {kind: "host", fallback: false, ahead: git.host_ahead ?? null, behind: git.host_behind ?? null, diff: null, ref: git.host_ref_label ?? "vs host branch"}
    return {kind: git.target ?? null, fallback: !!git.fallback, ahead: git.ahead, behind: git.behind, diff: git.diff ?? null, ref: git.ref_label ?? null}
}
function syncLabel(sync: SyncView): string {
    const ref = sync.ref ? ` ${sync.ref}` : ""
    const diff = sync.diff ? `, diff ${sync.diff}` : ""
    return `Git${ref}: ahead ${sync.ahead ?? 'unavailable'}, behind ${sync.behind ?? 'unavailable'}${diff}`
}

/**
 * The card's slots in their fixed order, each with the card fields it shows
 * and its column width. Settings pick fields; a slot shows while any of its
 * fields is selected, and order and widths never change.
 */
const SLOTS = [
    {name: "context", fields: ["context"], width: "6.5rem"},
    {name: "tokens", fields: ["tokens"], width: "4.5rem"},
    {name: "resources", fields: ["cpu", "memory"], width: "10.5rem"},
    {name: "sync", fields: ["git"], width: "7.5rem"},
    {name: "pr", fields: ["pr"], width: "4.5rem"},
    {name: "attention", fields: ["inbox", "warnings", "network"], width: "minmax(4rem,1fr)"},
] as const
type SlotName = typeof SLOTS[number]["name"]

const props = defineProps<{row: ContainerRow; context?: boolean; details?: ContainerDetailsView; selectionEnabled?: boolean; selecting?: boolean; selected?: boolean
    /** Mark the card as a child whose orchestrator is not listed beside it. */
    childMarker?: boolean}>()
const emit = defineEmits<{select: [gesture: {shiftKey: boolean; ctrlKey: boolean}]; more: [trigger: HTMLElement]}>()
let pressTimer: ReturnType<typeof setTimeout> | undefined
let pressStart: {x: number; y: number} | undefined
let suppressClick = false
function cancelPress() { clearTimeout(pressTimer); pressTimer = undefined; pressStart = undefined }
function selectClick(event: MouseEvent) {
    if (suppressClick) {
        suppressClick = false
        event.preventDefault(); event.stopImmediatePropagation()
    } else if (props.selectionEnabled && (props.selecting || event.shiftKey || event.ctrlKey || event.metaKey)) {
        event.preventDefault(); event.stopImmediatePropagation()
        emit('select', {shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey})
    }
}
function beginPress(event: PointerEvent) {
    suppressClick = false
    if (!props.selectionEnabled || event.button !== 0) return
    const target = event.target as HTMLElement
    if (target.closest('button, input, a') && !target.closest('.list-row-link, .ring')) return
    cancelPress()
    clearTimer()
    if (event.pointerType === 'touch') open.value = false
    pressStart = {x: event.clientX, y: event.clientY}
    pressTimer = setTimeout(() => {
        suppressClick = true
        open.value = false
        actionOpen.value = false
        emit('select', {shiftKey: false, ctrlKey: false})
    }, 550)
}
function movePress(event: PointerEvent) {
    if (pressStart && Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y) > 10) cancelPress()
}
watch(() => props.selecting, selecting => { if (selecting) { open.value = false; actionOpen.value = false; clearTimer() } })
onBeforeUnmount(cancelPress)
const descriptionId = useId()
const dashboard = useDashboard()
const router = useRouter()
const route = useRoute()
function shows(name: string): boolean {
    const prefs = dashboard?.state.cardSettings
    if (!prefs) return true
    return prefs.card === null ? !!prefs.fields.find(field => field.name === name)?.card_default : prefs.card.includes(name)
}
const visibleSlots = computed(() => SLOTS.filter(slot => slot.fields.some(shows)))
const slotColumns = computed(() => visibleSlots.value.map(slot => slot.width).join(" "))
const sync = computed(() => props.row.card ? syncView(props.row.card.git, dashboard?.state.cardSettings?.sync ?? "target") : null)
function filled(name: SlotName, card: ContainerCardData): boolean {
    switch (name) {
        case "context": return !!card.context
        case "tokens": return card.fresh_tokens != null
        case "pr": return !!card.pr
        case "attention": return shows("inbox") && !!card.inbox_unread || shows("warnings") && !!card.warnings?.length || shows("network") && card.network === "loose"
        default: return true
    }
}
const actionOpen = ref(false)
function contextMenu(event: MouseEvent) {
    if (props.selecting || suppressClick || pressTimer && pointerType === 'touch') { event.preventDefault(); return }
    if (!dashboard?.state.actionMenus[props.row.name]?.length) return
    event.preventDefault()
    actionOpen.value = true
}
const ring = ref<HTMLElement | null>(null)
const open = ref(false)
const pinned = ref(false)
const sheet = ref(false)
const maximized = computed(() => route.query.details === props.row.name)
let pushedMaximize = false
let wasSheet = false
function maximize() {
    clearTimer()
    pinned.value = true
    wasSheet = sheet.value
    pushedMaximize = true
    void router.push({query: {...route.query, details: props.row.name}, hash: route.hash})
}
function restore() {
    if (pushedMaximize) { pushedMaximize = false; router.back() }
    else {
        const query = {...route.query}
        delete query.details
        void router.replace({query, hash: route.hash})
    }
}
let pointerType: string | undefined
let restoringFocus = false
let openedBy: 'hover' | 'focus' = 'hover'
let inRow = false
let inPopup = false
const popupFields = computed(() => {
    const prefs = dashboard?.state.cardSettings
    return prefs?.popup ?? (prefs?.fields.length ? prefs.fields.filter(field => field.popup_default !== false).map(field => field.name) : null)
})
let popupElement: HTMLElement | null = null
function coarse() { return typeof matchMedia !== 'undefined' && matchMedia('(pointer: coarse)').matches }
function focus(event: FocusEvent) {
    if (!props.selecting && !restoringFocus && !coarse() && pointerType !== 'touch' && !(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node) && !open.value) { openedBy = 'focus'; show() }
}
function pointer(event: PointerEvent) { pointerType = event.pointerType }
function restoreFocus(event?: Event) {
    event?.preventDefault()
    restoringFocus = true
    ring.value?.focus()
    void nextTick(() => { restoringFocus = false; pointerType = undefined })
}
const details = ref<ContainerDetailsView | null>(null)
const error = ref<string | null>(null)
let timer: ReturnType<typeof setTimeout> | undefined
let cancel: (() => void) | undefined
function clearTimer() { if (timer) clearTimeout(timer); timer = undefined }
function request() {
    cancel?.()
    if (props.details) {
        details.value = props.details
        return
    }
    cancel = dashboard?.containerDetails(props.row.name, (value, message) => {
        if (!open.value) return
        details.value = value
        error.value = message ?? null
    })
}
function show() { clearTimer(); sheet.value = false; open.value = true }
let hoverArmed = false
function enter() {
    inRow = true
    hoverArmed = false
    clearTimer()
}
// Hover intent needs real pointer movement: a card laid out under a resting
// pointer (after a navigation, say) only receives boundary events.
function hoverMove(event: PointerEvent) {
    movePress(event)
    if (!inRow || hoverArmed || open.value || props.selecting) return
    if (event.pointerType === 'touch' || (typeof matchMedia !== 'undefined' && !matchMedia('(pointer: fine)').matches)) return
    hoverArmed = true
    timer = setTimeout(() => { openedBy = 'hover'; show() }, HOVER_OPEN_DELAY_MS)
}
function leave() {
    clearTimer()
    if (!pinned.value && openedBy === 'hover') timer = setTimeout(() => {
        if (!inRow && !inPopup) open.value = false
    }, 250)
}
function rowLeave() { cancelPress(); inRow = false; leave() }
function popupEnter(element: HTMLElement) { popupElement = element; inPopup = true; clearTimer() }
function popupLeave() { inPopup = false; leave() }
function focusLeave(event: FocusEvent) {
    const target = event.relatedTarget as Node | null
    if (!pinned.value && openedBy === 'focus' && !ring.value?.closest('li')?.contains(target) && !popupElement?.contains(target)) open.value = false
}
function pin() { clearTimer(); if (pinned.value) { open.value = false; pinned.value = false } else { sheet.value = coarse(); pinned.value = true; open.value = true }; pointerType = undefined }
watch(open, value => {
    clearTimer()
    if (value) { error.value = null; request() }
    else { if (popupElement?.contains(document.activeElement)) restoreFocus(); pinned.value = false; inPopup = false; popupElement = null; cancel?.(); cancel = undefined; details.value = null; error.value = null }
})
watch(maximized, value => {
    if (value) { clearTimer(); sheet.value = false; pinned.value = true; open.value = true }
    else { pushedMaximize = false; if (wasSheet) { sheet.value = true; wasSheet = false } }
}, {immediate: true})
watch(() => dashboard?.state.view, () => { if (open.value) request() })
watch(() => dashboard?.state.connected, () => { if (open.value) request() })
onBeforeUnmount(() => { clearTimer(); cancel?.() })
const loadWords = {ok: "normal load", mid: "moderate load", hi: "high load"} as const
const cpuLoad = computed(() => props.row.card?.cpu.percent === null ? "load unavailable" : loadWords[props.row.card?.cpu.load_level ?? "ok"])
const memoryLoad = computed(() => props.row.card?.memory.used_bytes === null ? "load unavailable" : loadWords[props.row.card?.memory.load_level ?? "ok"])
const state = computed(() => cardStatus(props.row))
/** The container's own phase, only when it is not plainly Running. A failed
 * job's phase follows the warnings field, like its warning. */
const phase = computed(() => {
    if (!props.row.phase && props.row.state === "Running") return null
    const status = containerStatus(props.row)
    return status.status === "failed" && !shows("warnings") ? null : status
})
const sessions = computed(() => shows("agent") ? sortSessions(props.row.card?.sessions ?? []) : [])
/** Pills kept on the title row; the rest fold into the "+N" chip (#200). Null
 * until measured, and while there is no layout, every pill shows. */
const shownPills = ref<number | null>(null)
const rowEl = ref<{$el: HTMLElement} | null>(null)
const pillsEl = ref<HTMLElement | null>(null)
const statusesEl = ref<HTMLElement | null>(null)
const folded = computed(() => shownPills.value === null ? 0 : Math.max(0, sessions.value.length - shownPills.value))
const moreTooltip = computed(() => sessionsTooltip(sessions.value))
function fitSessions() {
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
    shownPills.value = fitPills({widths, gap, chip, budget, narrow: row.offsetWidth < NARROW_CARD_PX})
}
let observer: ResizeObserver | undefined
onMounted(() => {
    fitSessions()
    if (typeof ResizeObserver !== "undefined" && rowEl.value) { observer = new ResizeObserver(fitSessions); observer.observe(rowEl.value.$el) }
})
onBeforeUnmount(() => observer?.disconnect())
watch(sessions, () => nextTick(fitSessions), {flush: "post"})
const icons: Record<string, IconName> = {waiting: "waiting", busy: "working", idle: "idle", shell: "job", error: "error", running: "running", frozen: "idle", stopped: "stopped", booting: "booting", autostart: "autostart", job: "job", failed: "failure"}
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
    <ListRow ref="rowEl" :selected="selected" @click.capture="selectClick" @pointerdown.capture="beginPress" @pointermove="hoverMove" @pointerup="cancelPress" @pointercancel="cancelPress" @contextmenu="contextMenu" one-line :to="{name: 'container', params: {name: row.name}}" :link-label="row.cells[0]" :link-description="descriptionId" :context="false"
        class="row" :class="{nested: row.depth > 0}" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-timeline="row.card && shows('agent_timeline') || undefined" :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @pointerenter="enter" @pointerleave="rowLeave" @pointerdown="pointer" @focusout="focusLeave">
        <template #leading><button ref="ring" type="button" class="ring ui-focus-ring" :data-ring-status="state.status" :aria-label="`Show details for ${row.cells[0]}`" :aria-expanded="open" :aria-pressed="pinned" aria-haspopup="dialog" @focus="focus" @click.stop="pin"><Icon :name="icons[state.status] ?? 'question'" size="small" /></button></template>
        <template #title><span class="heading"><span v-if="row.orchestrator" class="role" data-role-icon role="img" aria-label="Orchestrator" title="Orchestrator"><Icon name="hub" size="small" /></span><span v-else-if="childMarker && row.child" class="role" data-role-icon role="img" :aria-label="`Child of ${row.child.orchestrator_short_name}`" :title="`Child of ${row.child.orchestrator_short_name}`"><Icon name="child" size="small" /></span><span class="name" :title="row.cells[0]">{{ row.cells[0] }}</span></span></template>
        <template #trailing><div ref="statusesEl" class="statuses"><span :id="descriptionId" ref="pillsEl" class="pills"><StatusChip v-if="phase" class="phase" v-bind="phase" /><SessionPill v-for="(session, index) in sessions" :key="session.session_id ?? index" :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :data-folded="shownPills !== null && index >= shownPills || undefined" :aria-hidden="shownPills !== null && index >= shownPills || undefined" /><button v-if="sessions.length > 1" type="button" class="pill-more ui-focus-ring" data-pill-more :data-folded="!folded || undefined" :tabindex="folded ? undefined : -1" :aria-hidden="folded ? undefined : true" :title="moreTooltip" :aria-label="`${folded} more sessions: ${moreTooltip.replaceAll('\n', '; ')}`" @click.stop="emit('more', $event.currentTarget as HTMLElement)">+{{ folded || sessions.length - 1 }}</button></span><ContainerActions :name="row.name" v-model:open="actionOpen" /></div></template>
        <div v-if="row.card && visibleSlots.length" class="metrics">
            <div class="slots" :style="{'--slot-columns': slotColumns}">
                <span v-for="slot in visibleSlots" :key="slot.name" class="slot" :data-slot="slot.name">
                    <span v-if="!filled(slot.name, row.card)" class="slot-empty" aria-hidden="true">—</span>
                    <template v-else-if="slot.name === 'context'">
                        <span v-if="row.card.context" class="metric context" :data-level="row.card.context.context_level" :aria-label="contextLabel(row.card.context)">ctx {{ contextPercent(row.card.context) !== null ? `${contextPercent(row.card.context)}%` : compactNumber(row.card.context.context_tokens) }}<span v-if="row.card.context.context_level !== 'ok'" class="load-word">{{ row.card.context.context_level === 'warn' ? 'Warn' : 'High' }}</span></span>
                    </template>
                    <span v-else-if="slot.name === 'tokens'" class="metric" :aria-label="`Fresh tokens ${row.card.fresh_tokens}`">{{ compactNumber(row.card.fresh_tokens!) }} tok</span>
                    <template v-else-if="slot.name === 'resources'">
                        <span v-if="shows('cpu')" class="metric" :data-load="row.card.cpu.load_level" :aria-label="`CPU ${row.card.cpu.percent === null ? 'unknown' : `${row.card.cpu.percent}%`}: ${cpuLoad}`"><Icon name="cpu" size="small" />{{ row.card.cpu.percent === null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}<span class="load-word">{{ cpuLoad }}</span></span>
                        <span v-if="shows('memory')" class="metric" :data-load="row.card.memory.load_level" :aria-label="`Memory ${bytes(row.card.memory.used_bytes)}: ${memoryLoad}`"><Icon name="memory" size="small" />{{ bytes(row.card.memory.used_bytes) }}<span class="load-word">{{ memoryLoad }}</span></span>
                    </template>
                    <span v-else-if="slot.name === 'sync' && sync" class="metric sync" :data-sync="sync.kind ?? undefined" :data-fallback="sync.fallback || undefined" :title="sync.ref ?? undefined" :aria-label="syncLabel(sync)"><template v-if="sync.kind"><Icon :name="SYNC_ICONS[sync.kind]" size="small" /><span v-if="sync.fallback" class="sync-fallback">?</span></template><span class="git-ahead">↑{{ sync.ahead ?? '?' }}</span> <span class="git-behind">↓{{ sync.behind ?? '?' }}</span><span v-if="sync.diff" class="git-diff">{{ sync.diff === 'clean' ? '✓' : sync.diff }}</span></span>
                    <span v-else-if="slot.name === 'pr' && row.card.pr" class="metric pr" :data-pr-state="row.card.pr.state ?? undefined" :title="`Pull request #${row.card.pr.number}: ${row.card.pr.state ?? 'state unknown'}`" :aria-label="`Pull request ${row.card.pr.number}: ${row.card.pr.state ?? 'state unknown'}`"><Icon name="merge" size="small" />#{{ row.card.pr.number }}</span>
                    <template v-else-if="slot.name === 'attention'">
                        <span v-if="shows('inbox') && row.card.inbox_unread" class="metric attention-item" :aria-label="`${row.card.inbox_unread} unread inbox messages`"><Icon name="mail" size="small" />{{ row.card.inbox_unread }}</span>
                        <template v-if="shows('warnings')"><span v-for="warning in row.card.warnings" :key="warning.kind" class="warning" :aria-label="warning.label"><Icon name="warning" size="small" />{{ warning.label }}</span></template>
                        <span v-if="shows('network') && row.card.network === 'loose'" class="metric network" :aria-label="`Network: ${row.card.network}`"><Icon name="globe" size="small" />{{ row.card.network }}</span>
                    </template>
                </span>
            </div>
        </div>
        <AgentTimeline v-if="row.card && shows('agent_timeline')" compact :samples="row.card.history ?? []" />
        <Dialog v-if="sheet && !maximized" v-model:open="open" :title="row.cells[0]" placement="sheet" close-label="Close container details" @close-auto-focus="restoreFocus">
            <Button variant="text" @click="maximize">Maximize container details</Button>
            <ContainerDetails v-if="details" :details="details" :fields="popupFields" />
            <p v-else role="status">{{ error ?? 'Loading details…' }}</p>
        </Dialog>
        <DetailsPopover v-else v-model:open="open" :anchor="ring" :title="row.cells[0]" :pinned="pinned" :maximized="maximized" @maximize="maximize" @restore="restore" @dismiss="maximized ? restore() : restoreFocus()" @enter="popupEnter" @leave="popupLeave" @ready="popupElement = $event" @focus-enter="openedBy = 'focus'; clearTimer()" @focus-leave="focusLeave">
            <ContainerDetails v-if="details" :details="details" :fields="popupFields" :maximized="maximized" />
            <p v-else role="status">{{ error ?? 'Loading details…' }}</p>
        </DetailsPopover>
        <slot />
    </ListRow>
</template>

<style scoped>
.row[data-timeline] { padding-bottom: var(--md-target-min); }
.heading, .statuses, .metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.heading, .statuses { gap: var(--md-space-8); flex-wrap: nowrap; min-width: 0; max-width: 100%; }
/* Pills shrink and clip before the menu does; the menu never leaves the row. */
.pills { position: relative; display: inline-flex; align-items: center; gap: var(--md-space-4); flex: 0 1 auto; min-width: 0; overflow: hidden; }
.phase { flex: none; }
/* A folded pill (or an unused chip) stays in the DOM, out of flow, so it can still be measured. */
.pills :deep([data-folded]) { position: absolute; visibility: hidden; pointer-events: none; }
.pill-more {
    flex: none; box-sizing: border-box; height: var(--md-pill-height); padding: 0 var(--md-space-8);
    border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full);
    background: var(--md-surface-container-low); color: var(--md-on-surface-variant);
    font-family: var(--md-font-mono); font-size: var(--md-type-label-small-size);
    line-height: var(--md-type-label-small-line-height); white-space: nowrap; cursor: pointer;
}
.role { display: inline-flex; flex: none; color: var(--md-on-surface-variant); }
.name { min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.name, .metrics { font-family: var(--md-font-mono); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .row[data-context] { border-style: dashed; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .row[data-context] { border-style: dashed; }
}
.ring { cursor: pointer; position: relative; background: transparent; padding: 0; display: inline-flex; align-items: center; flex: none; width: var(--md-target-min); height: var(--md-target-min); justify-content: center; border: 0; border-radius: var(--md-shape-full); color: var(--md-on-surface-variant); }
.ring::before { content: ""; position: absolute; width: var(--md-status-ring-size); height: var(--md-status-ring-size); border: 1px solid currentColor; border-radius: var(--md-shape-full); pointer-events: none; }
.ring[data-ring-status="waiting"] { color: var(--md-primary); }
.ring[data-ring-status="busy"] { color: var(--md-phase-job); }
.ring[data-ring-status="error"], .ring[data-ring-status="failed"] { color: var(--md-error); }
/* Fixed slots: one column per shown slot in a fixed order and width (--slot-columns),
   wrapping onto further rows of the same equal columns when the card is narrow. */
.metrics { container-type: inline-size; margin-top: var(--md-space-8); color: var(--md-on-surface-variant); }
.slots { display: grid; grid-template-columns: var(--slot-columns); gap: var(--md-space-4) var(--md-space-12); align-items: center; font-variant-numeric: tabular-nums; }
/* Narrow: two rows of three (agent, tokens, resources / sync, PR, attention);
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
.metric[data-load], .git-ahead, .git-behind, .pr, .network { background: var(--md-indicator-surface); }
.metric[data-load="ok"] { color: var(--md-indicator-load-ok); }
.metric[data-load="mid"] { color: var(--md-indicator-load-mid); }
.metric[data-load="hi"] { color: var(--md-indicator-load-hi); }
.context[data-level="warn"] { color: var(--md-indicator-load-mid); }
.context[data-level="high"] { color: var(--md-indicator-load-hi); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-on-surface-variant); }
.pr { color: var(--md-indicator-pr); }
.network { color: var(--md-indicator-network); }
.load-word { display: none; margin-left: var(--md-space-4); }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: inline-block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: inline-block; }
}
.warning { display: inline-flex; align-items: center; gap: var(--md-space-4); padding: 0 var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.warning { color: var(--md-on-error-container); background: var(--md-error-container); border-color: var(--md-error); }
</style>
