<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, ref, useId, watch} from "vue"
import type {CardGit, ContainerRow, ContainerDetailsView, SyncTargetKind} from "../../protocol"
import {useDashboard} from "../../dashboard"
import {useRoute, useRouter} from "vue-router"
import Button from "./Button.vue"
import DetailsPopover from "./DetailsPopover.vue"
import Dialog from "./Dialog.vue"
import ContainerDetails from "./ContainerDetails.vue"
import ResourceSparkline from "./ResourceSparkline.vue"
import AgentTimeline from "./AgentTimeline.vue"
import {compactNumber, contextLabel, contextPercent} from "./context"
import ContainerActions from "../ContainerActions.vue"
import ListRow from "./ListRow.vue"
import Icon from "./Icon.vue"
import StatusChip from "./StatusChip.vue"
import {agentStatus, cardStatus, listStatuses} from "./status"
import type {IconName} from "./material-symbols/paths"

const HOVER_OPEN_DELAY_MS = 800
const SYNC_ICONS: Record<SyncTargetKind, IconName> = {host: "sync-host", orchestrator: "sync-orchestrator", pr: "sync-pr"}
function gitLabel(git: CardGit): string {
    const ref = git.ref_label ? ` ${git.ref_label}` : ""
    const diff = git.diff ? `, diff ${git.diff}` : ""
    return `Git${ref}: ahead ${git.ahead ?? 'unavailable'}, behind ${git.behind ?? 'unavailable'}${diff}`
}

const props = defineProps<{row: ContainerRow; context?: boolean; details?: ContainerDetailsView; selectionEnabled?: boolean; selecting?: boolean; selected?: boolean}>()
const emit = defineEmits<{select: [gesture: {shiftKey: boolean; ctrlKey: boolean}]}>()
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
const fileRoot = computed(() => dashboard?.state.fileRoots?.find(root => root.name === props.row.name))
function openFiles() {
    if (!fileRoot.value?.path || props.row.state !== "Running") return
    void router.push({name: "container-files", params: {name: props.row.name, path: fileRoot.value.path.split("/").filter(Boolean)}})
}
function shows(name: string): boolean {
    const prefs = dashboard?.state.cardSettings
    if (!prefs) return true
    return prefs.card === null ? !!prefs.fields.find(field => field.name === name)?.card_default : prefs.card.includes(name)
}
const actionOpen = ref(false)
function contextMenu(event: MouseEvent) {
    if (props.selecting || suppressClick || pressTimer && pointerType === 'touch') { event.preventDefault(); return }
    if (dashboard?.state.actionsDisabled !== false || !dashboard.state.actionMenus[props.row.name]?.length) return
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
const chips = computed(() => listStatuses(props.row).filter(chip =>
    (chip.status !== 'failed' || shows('warnings')) && (chip.status !== state.value.status || chip.emphasis)))
const icons: Record<string, IconName> = {waiting: "waiting", busy: "working", idle: "idle", shell: "job", error: "error", running: "running", frozen: "idle", stopped: "stopped", booting: "booting", autostart: "autostart", job: "job", failed: "failure"}
const ages = computed(() => (props.row.card?.sessions ?? []).filter(s => agentStatus(s.state)?.status === state.value.status).map(s => s.activity_age_seconds).filter((age): age is number => age !== null))
const age = computed(() => {
    if (!ages.value.length) return null
    const seconds = Math.max(0, Math.min(...ages.value))
    return seconds < 60 ? `${Math.floor(seconds)}s` : seconds < 3600 ? `${Math.floor(seconds / 60)}m` : seconds < 86400 ? `${Math.floor(seconds / 3600)}h` : `${Math.floor(seconds / 86400)}d`
})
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
    <ListRow :selected="selected" @click.capture="selectClick" @pointerdown.capture="beginPress" @pointermove="hoverMove" @pointerup="cancelPress" @pointercancel="cancelPress" @contextmenu="contextMenu" wrap :to="{name: 'container', params: {name: row.name}}" :link-label="row.cells[0]" :link-description="descriptionId" :context="false"
        class="row" :class="{nested: row.depth > 0}" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-timeline="row.card && shows('agent_timeline') || undefined" :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        @pointerenter="enter" @pointerleave="rowLeave" @pointerdown="pointer" @focusout="focusLeave">
        <template #leading><button ref="ring" type="button" class="ring ui-focus-ring" :data-ring-status="state.status" :aria-label="`Show details for ${row.cells[0]}`" :aria-expanded="open" :aria-pressed="pinned" aria-haspopup="dialog" @focus="focus" @click.stop="pin"><Icon :name="icons[state.status] ?? 'question'" size="small" /></button></template>
        <template #title><span class="heading"><span class="name" :title="row.cells[0]">{{ row.cells[0] }}</span><span :id="descriptionId" class="age"><span class="state-word">{{ state.label }}</span><span v-if="shows('agent') && age" :aria-label="`Latest activity ${age} ago`"> · {{ age }}</span></span></span></template>
        <template #trailing><div class="statuses"><StatusChip v-for="(chip, index) in chips" :key="index" v-bind="chip" /><Button v-if="fileRoot" variant="text" :disabled="row.state !== 'Running' || !fileRoot.path" :title="row.state !== 'Running' ? 'Container stopped' : !fileRoot.path ? 'Repository directory unavailable' : 'Browse container files'" @click.stop="openFiles">Files</Button><ContainerActions :name="row.name" v-model:open="actionOpen" /></div></template>
        <div v-if="row.card" class="metrics">
            <template v-if="shows('agent')"><span v-for="(session, index) in row.card.sessions" :key="index" class="session-dot" role="img" data-session :data-session-status="agentStatus(session.state)?.status" :aria-label="`${session.agent}: ${agentStatus(session.state)?.label ?? session.state}`" :title="`${session.agent}: ${agentStatus(session.state)?.label ?? session.state}`"><Icon :name="icons[agentStatus(session.state)?.status ?? 'unknown'] ?? 'question'" size="small" /></span></template>
            <span v-if="shows('tokens') && row.card.fresh_tokens != null" class="metric" :aria-label="`Fresh tokens ${row.card.fresh_tokens}`">{{ compactNumber(row.card.fresh_tokens) }} tok</span>
            <span v-if="shows('context') && row.card.context" class="metric context" :data-level="row.card.context.context_level" :aria-label="contextLabel(row.card.context)">ctx {{ compactNumber(row.card.context.context_tokens) }}<template v-if="contextPercent(row.card.context) !== null"> · {{ contextPercent(row.card.context) }}%</template><span v-if="row.card.context.context_level !== 'ok'" class="load-word">{{ row.card.context.context_level === 'warn' ? 'Warn' : 'High' }}</span></span>
            <div v-if="shows('cpu') || shows('memory')" class="resource-pair"><div v-if="shows('cpu')" class="metric" :data-load="row.card.cpu.load_level"><ResourceSparkline v-if="row.card.history?.length" compact label="CPU" unit="%" :value="row.card.cpu.percent" :limit="row.card.cpu.limit_cores === null ? null : row.card.cpu.limit_cores * 100" :samples="row.card.history.map(s => ({at: s.at, value: s.cpu_percent}))" /><span :aria-label="`CPU ${row.card.cpu.percent === null ? 'unknown' : `${row.card.cpu.percent}%`}: ${cpuLoad}`"><Icon name="cpu" size="small" /> CPU {{ row.card.cpu.percent === null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}<span class="load-word">{{ cpuLoad }}</span></span></div>
            <div v-if="shows('memory')" class="metric" :data-load="row.card.memory.load_level"><ResourceSparkline v-if="row.card.history?.length" compact label="MEM" unit="MiB" :value="row.card.memory.used_bytes === null ? null : row.card.memory.used_bytes / 1048576" :limit="row.card.memory.limit_bytes === null ? null : row.card.memory.limit_bytes / 1048576" :samples="row.card.history.map(s => ({at: s.at, value: s.memory_bytes === null ? null : s.memory_bytes / 1048576}))" /><span :aria-label="`Memory ${bytes(row.card.memory.used_bytes)}: ${memoryLoad}`"><Icon name="memory" size="small" /> MEM {{ bytes(row.card.memory.used_bytes) }}<span class="load-word">{{ memoryLoad }}</span></span></div></div>
            <span v-if="shows('git')" class="metric" :data-sync="row.card.git.target ?? undefined" :data-fallback="row.card.git.fallback || undefined" :title="row.card.git.ref_label ?? undefined" :aria-label="gitLabel(row.card.git)"><template v-if="row.card.git.target"><Icon :name="SYNC_ICONS[row.card.git.target]" size="small" /><span v-if="row.card.git.fallback" class="sync-fallback">?</span></template><span class="git-ahead">↑{{ row.card.git.ahead ?? '?' }}</span> <span class="git-behind">↓{{ row.card.git.behind ?? '?' }}</span><span v-if="row.card.git.diff" class="git-diff">{{ row.card.git.diff === 'clean' ? '✓' : row.card.git.diff }}</span></span>
            <span v-if="shows('pr') && row.card.pr" class="fact-pill pr" :aria-label="`Pull request ${row.card.pr.number}: ${row.card.pr.state ?? 'state unknown'}`">PR #{{ row.card.pr.number }} {{ row.card.pr.state ?? "unknown" }}</span>
            <span v-if="shows('inbox') && row.card.inbox_unread" class="fact-pill" :aria-label="`${row.card.inbox_unread} unread inbox messages`">Inbox {{ row.card.inbox_unread }}</span>
            <template v-if="shows('warnings')"><span v-for="warning in row.card.warnings" :key="warning.kind" class="warning" :aria-label="warning.label">{{ warning.label }}</span></template>
            <span v-if="shows('network') && row.card.network" class="metric network" :aria-label="`Network: ${row.card.network}`"><Icon :name="row.card.network === 'strict' ? 'lock' : 'globe'" size="small" />{{ row.card.network }}</span>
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
.heading, .statuses, .metrics, .metric { display: inline-flex; align-items: center; gap: var(--md-space-8); }
.heading, .statuses, .metrics { flex-wrap: wrap; min-width: 0; max-width: 100%; }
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
.age { padding: 0 var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-surface-container-high); font-size: var(--md-type-label-medium-size); }
.metrics { margin-top: var(--md-space-8); color: var(--md-on-surface-variant); }
.resource-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--md-space-8); width: 100%; }
.resource-pair .metric { min-width: 0; align-items: center; }
.resource-pair .metric > span { min-width: 0; overflow-wrap: anywhere; }
.metric[data-load], .git-ahead, .git-behind, .pr, .network { background: var(--md-indicator-surface); }
.metric[data-load="ok"] { color: var(--md-indicator-load-ok); }
.metric[data-load="mid"] { color: var(--md-indicator-load-mid); }
.metric[data-load="hi"] { color: var(--md-indicator-load-hi); }
.context[data-level="warn"] { color: var(--md-indicator-load-mid); }
.context[data-level="high"] { color: var(--md-indicator-load-hi); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-indicator-load-mid); }
.pr { color: var(--md-indicator-pr); }
.network { color: var(--md-indicator-network); }
.load-word { display: none; margin-left: var(--md-space-4); }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: inline-block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: inline-block; }
}
.fact-pill, .warning { padding: 0 var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-surface-container-high); }
.fact-pill.pr { background: var(--md-indicator-surface); }
.warning { color: var(--md-on-error-container); background: var(--md-error-container); border-color: var(--md-error); }
.session-dot { display: inline-flex; color: var(--md-on-surface-variant); }
.session-dot[data-session-status="waiting"] { color: var(--md-primary); }
.session-dot[data-session-status="busy"] { color: var(--md-phase-job); }
.session-dot[data-session-status="shell"] { color: var(--md-phase-autostart); }
.session-dot[data-session-status="idle"] { color: var(--md-on-surface-variant); }
.session-dot[data-session-status="error"] { color: var(--md-error); }
</style>
