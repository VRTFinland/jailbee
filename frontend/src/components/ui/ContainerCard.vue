<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import type {CardGit, ContainerCardData, ContainerRow, ContainerDetailsView, SyncTargetKind} from "../../protocol"
import {busyContainer, useDashboard} from "../../dashboard"
import {useRoute, useRouter} from "vue-router"
import ContainerPanel from "./ContainerPanel.vue"
import Menu, {type MenuItem} from "./Menu.vue"
import AgentTimeline from "./AgentTimeline.vue"
import {compactNumber, contextLabel, contextPercent} from "./context"
import ContainerActions from "../ContainerActions.vue"
import ListRow from "./ListRow.vue"
import Icon from "./Icon.vue"
import MetricPopover from "./MetricPopover.vue"
import StatusMenu from "../StatusMenu.vue"
import SessionPill from "./SessionPill.vue"
import StatusChip from "./StatusChip.vue"
import BusyPill from "./BusyPill.vue"
import {fitPills, narrowCard, sessionLabel, sessionsTooltip} from "./pillFit"
import {agentStatus, containerStatus, sortSessions} from "./status"
import {compactLeft, hasExceptions, looseLabel, mountLabel} from "./exceptions"
import type {IconName} from "./material-symbols/paths"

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
    {name: "attention", fields: ["inbox", "warnings", "network"], width: "minmax(4rem,1fr)"},
] as const
type SlotName = typeof SLOTS[number]["name"]

type CardSession = ContainerCardData["sessions"][number]

const props = defineProps<{row: ContainerRow; context?: boolean
    /** The repository prefix, which session links need. */
    prefix?: string; details?: ContainerDetailsView; selectionEnabled?: boolean; selecting?: boolean; selected?: boolean
    /** Mark the card as a child whose orchestrator is not listed beside it. */
    childMarker?: boolean; compact?: boolean
    /** Optional orchestration runner metadata, shown as supporting text. */
    runner?: string | null}>()
const emit = defineEmits<{select: [gesture: {shiftKey: boolean; ctrlKey: boolean}]; navigate: []}>()
let pressTimer: ReturnType<typeof setTimeout> | undefined
let pressStart: {x: number; y: number} | undefined
let suppressClick = false
function cancelPress() { clearTimeout(pressTimer); pressTimer = undefined; pressStart = undefined }
function selectClick(event: MouseEvent) {
    if (props.compact && (event.target as HTMLElement).closest('.list-row-link')) emit('navigate')
    if (suppressClick) {
        suppressClick = false
        event.preventDefault(); event.stopImmediatePropagation()
    } else if (props.selectionEnabled && (props.selecting || event.shiftKey || event.ctrlKey || event.metaKey)) {
        event.preventDefault(); event.stopImmediatePropagation()
        emit('select', {shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey})
    } else if ((event.target as HTMLElement).closest?.('[data-metric-trigger]')) {
        // The figure is its own hover/focus target (it paints above the row's link),
        // so a plain click on it opens the details panel like the rest of the row.
        void router.push(panelRoute.value)
    }
}
function statusNavigate() {
    if (props.selectionEnabled && props.selecting) emit('select', {shiftKey: false, ctrlKey: false})
    else void router.push(panelRoute.value)
}
function beginPress(event: PointerEvent) {
    suppressClick = false
    if (!props.selectionEnabled || event.button !== 0) return
    const target = event.target as HTMLElement
    if (target.closest('button, input, a, [data-metric-trigger], [data-status-gesture]') && !target.closest('.list-row-link')) return
    cancelPress()
    pressStart = {x: event.clientX, y: event.clientY}
    pressTimer = setTimeout(() => {
        suppressClick = true
        actionOpen.value = false
        emit('select', {shiftKey: false, ctrlKey: false})
    }, 550)
}
function movePress(event: PointerEvent) {
    if (pressStart && Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y) > 10) cancelPress()
}
watch(() => props.selecting, selecting => { if (selecting) actionOpen.value = false })
onBeforeUnmount(cancelPress)
const descriptionId = useId()
const dashboard = useDashboard()
const busy = computed(() => dashboard ? busyContainer(dashboard.state, props.row.name) : null)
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
        case "attention": return shows("inbox") && !!card.inbox_unread || shows("warnings") && !!card.warnings?.length
        default: return true
    }
}
const actionOpen = ref(false)
function contextMenu(event: MouseEvent) {
    if (props.compact) return
    if (props.selecting || suppressClick || pressTimer && pointerType === 'touch') { event.preventDefault(); return }
    if (!dashboard?.state.actionMenus[props.row.name]?.length) return
    event.preventDefault()
    actionOpen.value = true
}
let pointerType: string | undefined
function pointer(event: PointerEvent) { pointerType = event.pointerType }
/** The side panel (#200) is open while the route names this container. */
function withoutPanel() {
    const {details: _details, section: _section, ...query} = route.query
    return query
}
const panelRoute = computed(() => ({query: {...withoutPanel(), details: props.row.name}, hash: route.hash}))
/** The panel opened at one of its sections (the exception row's links). */
function sectionRoute(section: string) {
    const query = {details: props.row.name, section}
    // A compact card can unmount with its popup; navigate to a persistent card host.
    if (props.compact) return props.prefix
        ? {name: 'repo', params: {prefix: props.prefix}, query}
        : {name: 'front', query}
    return {query: {...withoutPanel(), ...query}, hash: route.hash}
}
const panelSection = computed(() => panelOpen.value && typeof route.query.section === "string" ? route.query.section : undefined)
/** The baseline deviations, only when there is one (#200). */
const exceptions = computed(() => hasExceptions(props.row.card?.exceptions) ? props.row.card!.exceptions! : null)
const attachedMounts = computed(() => exceptions.value?.mounts.some(m => m.attached) ?? false)
const panelOpen = computed({
    get: () => route.query.details === props.row.name,
    set: value => { if (!value) closePanel() },
})
function closePanel() {
    const target = {query: withoutPanel(), hash: route.hash}
    // Opened by a card click: going back closes it without a stale entry.
    if (router.options.history.state.back === router.resolve(target).fullPath) router.back()
    else void router.replace(target)
}
function restoreFocus(event: Event) {
    const anchor = rowEl.value?.$el.querySelector<HTMLElement>(".list-row-link")
    if (!anchor) return
    event.preventDefault()
    anchor.focus({preventScroll: true})
}
function sessionRoute(session: CardSession) {
    return props.prefix && session.session_id ? {name: "session", params: {prefix: props.prefix, agent: session.agent, sessionId: session.session_id}} : null
}
const foldedItems = computed<MenuItem[]>(() => sessions.value.flatMap((session, index) => shownPills.value !== null && index >= shownPills.value
    ? [{value: String(index), label: sessionLabel(session), ...(sessionRoute(session) ? {} : {disabled: true})}] : []))
function openSession(value: string) {
    const target = sessions.value[Number(value)]
    const location = target && sessionRoute(target)
    if (location) void router.push(location)
}
const loadWords = {ok: "normal load", mid: "moderate load", hi: "high load"} as const
const cpuLoad = computed(() => props.row.card?.cpu.percent === null ? "load unavailable" : loadWords[props.row.card?.cpu.load_level ?? "ok"])
const memoryLoad = computed(() => props.row.card?.memory.used_bytes === null ? "load unavailable" : loadWords[props.row.card?.memory.load_level ?? "ok"])
/** The PR link's target, derived from the repository slug the server sends; null without one. */
const prUrl = computed(() => {
    const pr = props.row.card?.pr
    return pr?.slug ? `https://github.com/${pr.slug}/pull/${pr.number}` : null
})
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
const folded = computed(() => shownPills.value === null ? 0 : Math.max(0, sessions.value.length - shownPills.value))
const moreTooltip = computed(() => sessionsTooltip(sessions.value))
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
    <ListRow ref="rowEl" :selected="selected" @click.capture="selectClick" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress" @pointercancel="cancelPress" @contextmenu="contextMenu" one-line :to="compact ? {name: 'container', params: {name: row.name}} : panelRoute" :link-label="row.cells[0]" :link-description="descriptionId" :context="false"
        class="row" :class="{nested: row.depth > 0, orchestrator: row.orchestrator, compact}" :data-tree="row.depth > 0 || row.child_count > 0 || undefined" :data-container="row.name" :data-state="row.state"
        :data-timeline="row.card && shows('agent_timeline') || undefined" :data-context="context || undefined" :data-phase="row.phase ?? undefined" :data-agent="row.agent ? agentStatus(row.agent)!.status : undefined"
        :data-panel-open="panelOpen || undefined" @pointerleave="cancelPress" @pointerdown="pointer">
        <template #title><span class="heading"><span v-if="row.orchestrator" class="role helm" data-role-icon role="img" aria-label="Orchestrator" title="Orchestrator">⎈</span><span v-else-if="childMarker && row.child" class="role" data-role-icon role="img" :aria-label="`Child of ${row.child.orchestrator_short_name}`" :title="`Child of ${row.child.orchestrator_short_name}`"><Icon name="child" size="small" /></span><span class="name" :title="row.name">{{ row.short_name }}</span></span></template>
        <template #trailing><div ref="statusesEl" class="statuses"><span :id="descriptionId" ref="pillsEl" class="pills" :data-scroll-left="scrollEdges.left || undefined" :data-scroll-right="scrollEdges.right || undefined" @scroll="updateScrollEdges"><BusyPill v-if="busy" :label="busy" /><StatusChip v-else-if="compact && phase" v-bind="phase" /><StatusMenu v-else-if="phase" class="phase" :name="row.name" :status="phase" icon-only @navigate="statusNavigate" /><StatusChip v-else-if="compact && running" status="running" label="running" icon-only /><StatusMenu v-else-if="running && !compact" class="phase" :name="row.name" :status="{status: 'running', label: 'running'}" icon-only optional /><template v-for="(session, index) in sessions" :key="session.session_id ?? index"><router-link v-if="sessionRoute(session)" :to="sessionRoute(session)!" class="pill-link ui-focus-ring" @click.stop="emit('navigate')" :data-folded="shownPills !== null && index >= shownPills || undefined" :aria-hidden="shownPills !== null && index >= shownPills || undefined" :tabindex="shownPills !== null && index >= shownPills ? -1 : undefined"><SessionPill :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :cache="session.cache_state" :cache-age="session.cache_age_seconds" /></router-link><SessionPill v-else :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :cache="session.cache_state" :cache-age="session.cache_age_seconds" :data-folded="shownPills !== null && index >= shownPills || undefined" :aria-hidden="shownPills !== null && index >= shownPills || undefined" /></template><Menu v-if="!compact && sessions.length > 1" class="pill-more-menu" :data-folded="!folded || undefined" :label="`More sessions in ${row.cells[0]}`" :items="foldedItems" @select="openSession"><template #trigger><button type="button" class="pill-more ui-pill ui-focus-ring" data-pill-more :data-folded="!folded || undefined" :tabindex="folded ? undefined : -1" :aria-hidden="folded ? undefined : true" :title="moreTooltip" :aria-label="`${folded} more sessions: ${moreTooltip.replaceAll('\n', '; ')}`" @click.stop>+{{ folded || sessions.length - 1 }}</button></template></Menu></span><span class="card-actions" @click.stop><ContainerActions :name="row.name" :include-ancestors="compact" v-model:open="actionOpen" @select="emit('navigate')" /></span></div></template>
        <p v-if="compact && row.child || runner" class="runner"><template v-if="compact && row.child">State: {{ row.child.state }}</template><template v-if="runner">{{ compact && row.child ? ' · ' : '' }}Runner: {{ runner }}</template></p>
        <div v-if="row.card && (visibleSlots.length || row.card.pr)" class="metrics">
            <div class="metrics-line">
            <div class="slots-box"><div class="slots" :style="{'--slot-columns': slotColumns}">
                <span v-for="slot in visibleSlots" :key="slot.name" class="slot" :data-slot="slot.name">
                    <span v-if="!filled(slot.name, row.card)" class="slot-empty" aria-hidden="true">—</span>
                    <template v-else-if="slot.name === 'context'">
                        <span v-if="row.card.context" class="metric context" :data-level="row.card.context.context_level" :aria-label="contextLabel(row.card.context)">ctx {{ contextPercent(row.card.context) !== null ? `${contextPercent(row.card.context)}%` : compactNumber(row.card.context.context_tokens) }}<span v-if="row.card.context.context_level !== 'ok'" class="load-word">{{ row.card.context.context_level === 'warn' ? 'Warn' : 'High' }}</span></span>
                    </template>
                    <span v-else-if="slot.name === 'tokens'" class="metric" :aria-label="`Fresh tokens ${row.card.fresh_tokens}`">{{ compactNumber(row.card.fresh_tokens!) }} tok</span>
                    <template v-else-if="slot.name === 'resources'">
                        <span v-if="shows('cpu')" class="metric" :data-load="row.card.cpu.load_level" :aria-label="`CPU ${row.card.cpu.percent === null ? 'unknown' : `${row.card.cpu.percent}%`}: ${cpuLoad}`"><span v-if="compact" class="compact-figure"><Icon name="cpu" size="small" />{{ row.card.cpu.percent === null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}</span><MetricPopover v-else metric="cpu" :history="row.card.history ?? []" :percent="row.card.cpu.percent" :limit-cores="row.card.cpu.limit_cores"><Icon name="cpu" size="small" />{{ row.card.cpu.percent === null ? '?' : `${Math.round(row.card.cpu.percent)}%` }}</MetricPopover><span class="load-word">{{ cpuLoad }}</span></span>
                        <span v-if="shows('memory')" class="metric" :data-load="row.card.memory.load_level" :aria-label="`Memory ${bytes(row.card.memory.used_bytes)}: ${memoryLoad}`"><span v-if="compact" class="compact-figure"><Icon name="memory" size="small" />{{ bytes(row.card.memory.used_bytes) }}</span><MetricPopover v-else metric="memory" :history="row.card.history ?? []" :used-bytes="row.card.memory.used_bytes" :limit-bytes="row.card.memory.limit_bytes"><Icon name="memory" size="small" />{{ bytes(row.card.memory.used_bytes) }}</MetricPopover><span class="load-word">{{ memoryLoad }}</span></span>
                    </template>
                    <span v-else-if="slot.name === 'sync' && sync" class="metric sync" :data-sync="sync.kind ?? undefined" :data-fallback="sync.fallback || undefined" :title="sync.ref ?? undefined" :aria-label="syncLabel(sync)"><template v-if="sync.kind"><Icon :name="SYNC_ICONS[sync.kind]" size="small" /><span v-if="sync.fallback" class="sync-fallback">?</span></template><span class="git-ahead">↑{{ sync.ahead ?? '?' }}</span> <span class="git-behind">↓{{ sync.behind ?? '?' }}</span><span v-if="sync.diff" class="git-diff">{{ sync.diff === 'clean' ? '✓' : sync.diff }}</span></span>
                    <template v-else-if="slot.name === 'attention'">
                        <span v-if="shows('inbox') && row.card.inbox_unread" class="metric attention-item" :aria-label="`${row.card.inbox_unread} unread inbox messages`"><Icon name="mail" size="small" />{{ row.card.inbox_unread }}</span>
                        <template v-if="shows('warnings')"><span v-for="warning in row.card.warnings" :key="warning.kind" class="warning" :aria-label="warning.label"><Icon name="warning" size="small" />{{ warning.label }}</span></template>
                    </template>
                </span>
            </div></div>
            <span class="pr-cell"><component :is="prUrl ? 'a' : 'span'" v-if="row.card.pr" class="metric pr" @click.stop="prUrl && emit('navigate')" :data-pr-state="row.card.pr.state ?? undefined" :href="prUrl ?? undefined" :target="prUrl ? '_blank' : undefined" :rel="prUrl ? 'noopener noreferrer' : undefined" :title="`Pull request #${row.card.pr.number}: ${row.card.pr.state ?? 'state unknown'}`" :aria-label="`Pull request ${row.card.pr.number}: ${row.card.pr.state ?? 'state unknown'}`"><Icon name="merge" size="small" />#{{ row.card.pr.number }}</component></span>
            </div>
        </div>
        <div v-if="exceptions" class="exceptions" data-exceptions>
            <router-link v-if="exceptions.loose" :to="sectionRoute('exceptions')" class="exception loose ui-focus-ring" @click.stop="emit('navigate')" data-exception="loose" :title="`Network loose, ${looseLabel(exceptions)}`" :aria-label="`Network loose, ${looseLabel(exceptions)}`"><Icon name="globe" size="small" />{{ exceptions.loose_seconds_left === null ? '∞' : compactLeft(exceptions.loose_seconds_left) }}</router-link>
            <router-link v-if="attachedMounts" :to="sectionRoute('mounts')" class="exception mounts ui-focus-ring" @click.stop="emit('navigate')" data-exception="mounts" :aria-label="`Mounts: ${exceptions.mounts.map(mountLabel).join('; ')}`"><Icon name="folder" size="small" /><span v-for="mount in exceptions.mounts" :key="mount.kind" class="mount-letter" :data-level="mount.level" :title="mountLabel(mount)">{{ mount.letter }}</span></router-link>
            <router-link v-if="exceptions.egress.length" :to="sectionRoute('exceptions')" class="exception egress ui-focus-ring" @click.stop="emit('navigate')" data-exception="egress" :title="`Extra egress entries: ${exceptions.egress.join(', ')}`" :aria-label="`${exceptions.egress.length} extra egress entries: ${exceptions.egress.join(', ')}`"><Icon name="shield" size="small" />+{{ exceptions.egress.length }}</router-link>
        </div>
        <AgentTimeline v-if="!compact && row.card && shows('agent_timeline')" compact :samples="row.card.history ?? []" />
        <ContainerPanel v-if="!compact" v-model:open="panelOpen" :name="row.name" :title="row.cells[0]" :details="details" :section="panelSection" @close-auto-focus="restoreFocus" />
        <slot />
    </ListRow>
</template>

<style src="./pill.css"></style>
<style scoped>
.row[data-timeline] { padding-bottom: var(--md-target-min); }
.runner { margin: 0; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); overflow-wrap: anywhere; }
/* The card whose details the side panel shows. */
.row[data-panel-open] { border-color: var(--md-primary); }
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
/* The orchestrator stands out with an accent border and a faint accent tint; the open card (a primary border
   alone) stays distinguishable, and an open orchestrator keeps both. Children stay neutral. */
.row.orchestrator { border-color: var(--md-primary); background: color-mix(in srgb, var(--md-primary-container) 35%, var(--md-surface-container-lowest)); }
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
.compact-figure { display: inline-flex; align-items: center; gap: var(--md-space-4); }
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
.metric[data-load], .git-ahead, .git-behind, .pr, .loose { background: var(--md-indicator-surface); }
.metric[data-load="ok"] { color: var(--md-indicator-load-ok); }
.metric[data-load="mid"] { color: var(--md-indicator-load-mid); }
.metric[data-load="hi"] { color: var(--md-indicator-load-hi); }
.context[data-level="warn"] { color: var(--md-indicator-load-mid); }
.context[data-level="high"] { color: var(--md-indicator-load-hi); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-on-surface-variant); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
a.pr:hover { text-decoration: underline; }
.pr[data-pr-state="open"] { color: var(--md-indicator-load-ok); }
.pr[data-pr-state="draft"] { color: var(--md-on-surface-variant); }
.pr[data-pr-state="closed"] { color: var(--md-indicator-load-hi); }
/* E-ink has no greys: a draft PR keeps the indicator ink, like every other state there. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); }
}
/* The exception row: compact links into the side panel, each with its tooltip. */
.exceptions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-4) var(--md-space-12); margin-top: var(--md-space-8); font-family: var(--md-font-mono); color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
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
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: inline-block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: inline-block; }
}
.warning { display: inline-flex; align-items: center; gap: var(--md-space-4); padding: 0 var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.warning { color: var(--md-on-error-container); background: var(--md-error-container); border-color: var(--md-error); }
</style>
