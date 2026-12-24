<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from 'vue'
import {DropdownMenuItem} from 'reka-ui'
import type {FollowShell, FollowSubagent, QuotaRow, ShellOutcome} from '../../protocol'
import CompactQuotaList from './CompactQuotaList.vue'
import Spinner from './Spinner.vue'
import Tooltip from './Tooltip.vue'
import Menu from './Menu.vue'
import MenuRow from './MenuRow.vue'
import {useOverlayScope} from './overlayScope'
import {viewportBounds, viewportListeners} from './viewportPlacement'
import type {CacheState, CardContext} from '../../protocol'
import {compactNumber, contextUrgencyText} from './context'
import {agentStatus, compactAge, exactAge} from './status'
import {quotaLevel, quotaWindow} from '../../quota'
import {useMediaQuery} from '../../composables/usePhoneWidth'
import {useClock} from '../../composables/useClock'

const props = defineProps<{context: CardContext | null; agent?: string | null; cache?: CacheState | null; cacheAge?: number | null; profile?: string | null; model?: string | null; modelLabelKind?: 'transcript' | 'last-confirmed'; changeModel?: boolean; agentState?: string | null; agentAge?: number | null; subagents?: FollowSubagent[]; shells?: FollowShell[]; revealShell?: (callId: string) => Promise<boolean>; subagentRoute?: {prefix: string; agent: string; sessionId: string}; quota?: QuotaRow[]; quotaKey?: string; refreshQuota?: (complete: (error: string | null) => void) => () => void}>()
const emit = defineEmits<{changeModel: [origin: HTMLElement]}>()
const modelLabel = computed(() => props.model ? `${props.modelLabelKind === 'last-confirmed' ? 'Last: ' : ''}${props.model}` : 'Model')
const modelKind = computed(() => props.modelLabelKind === 'last-confirmed' ? 'Last dashboard-confirmed model' : props.modelLabelKind === 'transcript' ? 'Last transcript model' : 'Model')
const modelButtonLabel = computed(() => props.changeModel
    ? (props.model ? `Change model (${modelKind.value.toLowerCase()}: ${props.model})` : 'Change model')
    : props.modelLabelKind ? `${modelKind.value}: ${props.model}` : `Runner ${props.profile ? `${props.profile} · ` : ''}${props.model}`)
function activateRunner(event: MouseEvent) {
    if (!props.changeModel) { inspectRunner(event); return }
    closeRunner()
    hideQuota()
    closeDetails()
    emit('changeModel', event.currentTarget as HTMLElement)
}
const activityOpen = ref(false)
const quotaOpen = ref(false)
const runner = ref<HTMLElement>()
const quotaTrigger = ref<HTMLElement>()
const tooltip = ref<HTMLElement>()
const scope = useOverlayScope(quotaTrigger, quotaOpen)
const quotaId = useId()
const updating = ref(false)
const quotaError = ref<string | null>(null)
const placement = ref<Record<string, string>>({})
let cancelRefresh: (() => void) | undefined
let leaveTimer: ReturnType<typeof setTimeout> | undefined
let generation = 0
let pointerPress = false
let touching = false
let tooltipHovered = false
function resetPress() { pointerPress = false; document.removeEventListener('pointerup', resetPress, true) }
function keepQuota() { clearTimeout(leaveTimer) }
async function positionQuota() {
    if (!quotaOpen.value || !quotaTrigger.value || !tooltip.value) return
    const bounds = viewportBounds()
    const current = generation
    placement.value = {...placement.value,
        maxWidth: `${Math.max(0, bounds.right - bounds.left - 16 * bounds.scale) / bounds.scale}px`,
        maxHeight: `${Math.max(0, bounds.bottom - bounds.top - 16 * bounds.scale) / bounds.scale}px`}
    await nextTick()
    if (!quotaOpen.value || current !== generation || !quotaTrigger.value || !tooltip.value) return
    const edge = 8 * bounds.scale
    const box = quotaTrigger.value.getBoundingClientRect()
    const width = Math.min(tooltip.value.getBoundingClientRect().width, Math.max(0, bounds.right - bounds.left - 2 * edge))
    const height = tooltip.value.getBoundingClientRect().height
    placement.value = {left: `${Math.max(bounds.left + edge, Math.min(box.right - width, bounds.right - width - edge)) / bounds.scale}px`,
        top: `${Math.max(bounds.top + edge, Math.min(box.top - height - 4 * bounds.scale >= bounds.top + edge ? box.top - height - 4 * bounds.scale : box.bottom + 4 * bounds.scale, bounds.bottom - height - edge)) / bounds.scale}px`,
        maxWidth: `${Math.max(0, bounds.right - bounds.left - 2 * edge) / bounds.scale}px`,
        maxHeight: `${Math.max(0, bounds.bottom - bounds.top - 2 * edge) / bounds.scale}px`}
}
function hideQuota() {
    keepQuota()
    resetPress(); tooltipHovered = false
    generation++
    cancelRefresh?.(); cancelRefresh = undefined
    quotaOpen.value = false; updating.value = false
    document.removeEventListener('pointerdown', outsideQuota, true)
    document.removeEventListener('keydown', escapeQuota, true)
    viewportListeners(positionQuota, false)
}
async function showQuota() {
    keepQuota()
    if (quotaOpen.value) return
    quotaOpen.value = true; quotaError.value = null
    const current = ++generation
    updating.value = !!props.refreshQuota
    cancelRefresh = props.refreshQuota?.(error => {
        if (generation !== current || !quotaOpen.value) return
        updating.value = false; quotaError.value = error
        void nextTick(positionQuota)
    })
    document.addEventListener('pointerdown', outsideQuota, true)
    document.addEventListener('keydown', escapeQuota, true)
    viewportListeners(positionQuota, true)
    await nextTick()
    positionQuota()
}
function leaveQuota() { keepQuota(); leaveTimer = setTimeout(() => { if (document.activeElement !== quotaTrigger.value && !tooltip.value?.contains(document.activeElement)) hideQuota() }, 200) }
function outsideQuota(event: Event) { if (!quotaTrigger.value?.contains(event.target as Node) && !tooltip.value?.contains(event.target as Node)) hideQuota() }
function escapeQuota(event: KeyboardEvent) {
    if (event.key !== 'Escape' || !quotaOpen.value) return
    event.preventDefault(); event.stopPropagation()
    if (tooltip.value?.contains(document.activeElement)) quotaTrigger.value?.focus({preventScroll: true})
    hideQuota()
}
function runnerDown(event: PointerEvent) { pointerPress = true; touching = event.pointerType === 'touch'; document.addEventListener('pointerup', resetPress, true) }
function runnerBlur(event: FocusEvent) { if (!tooltipHovered && !tooltip.value?.contains(event.relatedTarget as Node | null)) hideQuota() }
function tooltipEnter() { tooltipHovered = true; keepQuota() }
function tooltipLeave() { tooltipHovered = false; leaveQuota() }
function runnerFocus() { if (!pointerPress) void showQuota() }
function runnerClick() { if (quotaOpen.value && touching) hideQuota(); else void showQuota(); pointerPress = false; touching = false }
watch(() => [props.quotaKey, props.profile, props.model], hideQuota, {flush: 'sync'})
watch(() => props.quota, () => { void nextTick(positionQuota) }, {deep: true})
onBeforeUnmount(hideQuota)
const open = ref(false)
const contextTrigger = ref<HTMLElement>()
const pointerX = ref<number>()
const runnerOpen = ref(false)
const runnerId = useId()
let runnerTapped = false
function closeRunner() { runnerOpen.value = runnerTapped = false }
function inspectRunner(event: MouseEvent) {
    if ('pointerType' in event && event.pointerType === 'touch') {
        runnerTapped = !runnerTapped
        runnerOpen.value = runnerTapped
    } else runnerOpen.value = true
}
function enterContext(event: MouseEvent) { pointerX.value = event.clientX; open.value = canInspect.value }
function focusContext() { pointerX.value = undefined; open.value = canInspect.value }
const tapped = ref(false)
function closeDetails() {
    open.value = false
    tapped.value = false
}
function inspectDetails(event: MouseEvent) {
    if (!canInspect.value) return
    if ('pointerType' in event && event.pointerType === 'touch') {
        // Touch focus can precede the click; only a previous tap counts as open.
        tapped.value = !tapped.value
        open.value = tapped.value
    } else open.value = true
}
const id = useId()
const percent = computed(() => props.context?.context_percent ?? null)
const known = computed(() => props.context !== null)
const used = computed(() => props.context ? compactNumber(props.context.context_tokens) : '')
const capacity = computed(() => props.context?.context_window ? compactNumber(props.context.context_window) : '')
const urgent = computed(() => !!props.context && props.context.context_urgency !== 'normal')
const contextText = computed(() => props.context
    ? `Context ${used.value} / ${percent.value === null ? 'unknown window' : `${capacity.value} · ${percent.value} %`} · ${contextUrgencyText(props.context)}`
    : '')
const idle = computed(() => props.cacheAge == null ? '' : exactAge(props.cacheAge))
const cacheText = computed(() => !props.cache ? '' : props.cache === 'warm' || !idle.value ? `Cache ${props.cache}` : `Cache ${props.cache} · idle ${idle.value}`)
const contextLabel = computed(() => props.cache && props.cache !== 'warm' && idle.value ? `${contextText.value}. Cache ${props.cache}, idle ${idle.value}` : cacheText.value ? `${contextText.value}. ${cacheText.value}` : contextText.value)
const now = useClock()
const currentQuota = computed(() => props.quota?.find(row => 'current' in row && row.current))
const weekly = computed(() => quotaWindow(currentQuota.value, 'seven_day', now.value))
const fiveHour = computed(() => {
    const short = quotaWindow(currentQuota.value, 'five_hour', now.value)
    if (short && (short.used_percentage >= 70 || (weekly.value && short.used_percentage > weekly.value.used_percentage))) return short
})
const strip = ref<HTMLElement>()
const left = ref<HTMLElement>()
const limits = quotaTrigger
const crowded = ref(false)
const modelWidth = ref<HTMLElement>()
let fitObserver: ResizeObserver | undefined
function fitRunner() {
    if (!strip.value || !left.value || !limits.value) return
    const style = getComputedStyle(strip.value)
    const available = strip.value.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
    const gap = parseFloat(style.columnGap) || 0
    const runnerWidth = modelWidth.value?.offsetWidth ?? 0
    const cacheLong = left.value.querySelector<HTMLElement>('.cache-long')
    const cacheShort = left.value.querySelector<HTMLElement>('.cache-short')
    const longCacheDelta = cacheShort?.offsetParent && getComputedStyle(cacheShort).position !== 'absolute' ? (cacheLong?.offsetWidth ?? 0) - cacheShort.offsetWidth : 0
    crowded.value = !!props.model && available < left.value.offsetWidth + longCacheDelta + limits.value.offsetWidth + 2 * gap + runnerWidth
}
onMounted(() => {
    if (typeof ResizeObserver === 'undefined') return
    fitObserver = new ResizeObserver(fitRunner)
    for (const element of [strip.value, left.value, limits.value]) if (element) fitObserver.observe(element)
    fitRunner()
})
onBeforeUnmount(() => fitObserver?.disconnect())
watch(() => [props.model, props.profile], fitRunner, {flush: 'post'})
const activity = computed(() => agentStatus(props.agentState ?? null) ?? (props.subagents?.length || props.shells?.length ? agentStatus('unknown') : null))
const runningCount = computed(() => props.subagents?.filter(agent => agent.status === 'running').length ?? 0)
const runningShells = computed(() => props.shells?.filter(shell => shell.status === 'running').length ?? 0)
// The process-based `shell` state is authoritative for "something runs", even without parsed rows.
const shellRunning = computed(() => runningShells.value > 0 || props.agentState === 'shell')
const activityRows = computed(() => [
    ...(props.subagents ?? []).map(item => ({key: `agent:${item.agent_id}`, title: item.description || item.agent_type || 'Subagent', item, kind: 'agent'} as const)),
    ...(props.shells ?? []).map(item => ({key: `shell:${item.task_id}`, title: item.description || item.command || 'Shell', item, kind: 'shell'} as const)),
])
const completed = computed(() => activityRows.value.filter(row => row.item.status === 'finished'))
const showCompleted = ref(false)
const shellDetails = ref<string>()
const menuRows = computed(() => [
    ...activityRows.value.filter(row => row.item.status === 'running'),
    ...(completed.value.length ? [{key: 'completed', kind: 'completed', title: `Completed (${completed.value.length})`} as const] : []),
    ...(showCompleted.value ? completed.value : []),
])
const menuLabel = computed(() => props.subagents?.length ? props.shells?.length ? 'Agent activity' : 'Subagents' : 'Shells')
watch(() => activityRows.value.length, count => { if (!count) activityOpen.value = false })
let selection = 0
watch(activityOpen, () => {
    ++selection
    showCompleted.value = false
    shellDetails.value = undefined
}, {flush: 'sync'})
function toggleCompleted() {
    showCompleted.value = !showCompleted.value
    ++selection
    if (!showCompleted.value && completed.value.some(row => row.key === shellDetails.value)) shellDetails.value = undefined
}
async function selectShell(key: string, callId: string) {
    const request = ++selection
    if (shellDetails.value === key) { shellDetails.value = undefined; return }
    const shown = !!callId && await props.revealShell?.(callId)
    if (request !== selection || !menuRows.value.some(row => row.key === key)) return
    if (shown) activityOpen.value = false
    else shellDetails.value = key
}
const OUTCOMES: Record<ShellOutcome, string> = {completed: 'completed', failed: 'failed', killed: 'killed', ended: 'stream ended'}
function shellStatus(shell: FollowShell) {
    const status = shell.outcome ? OUTCOMES[shell.outcome] : shell.status
    return shell.exit_code == null ? status : `${status} (exit ${shell.exit_code})`
}
function duration(item: {started_at: string; status: 'running' | 'finished'; ended_at?: string}) {
    const start = Date.parse(item.started_at)
    const end = item.status === 'finished' ? Date.parse(item.ended_at ?? '') : now.value
    return Number.isFinite(start) && Number.isFinite(end) ? exactAge(Math.max(0, Math.floor((end - start) / 1000))) : ''
}
const activityLabel = computed(() => activity.value && `${activity.value.label}${props.agentAge == null ? '' : ` · ${compactAge(props.agentAge)}`}${runningCount.value ? ` · ${runningCount.value} subagent${runningCount.value === 1 ? '' : 's'} running` : ''}${runningShells.value ? ` · ${runningShells.value} shell${runningShells.value === 1 ? '' : 's'} running` : shellRunning.value ? ' · shell running' : ''}`)
const activityText = computed(() => activityLabel.value ? `Agent: ${activityLabel.value}` : '')
const label = computed(() => [known.value ? contextLabel.value : 'Context usage unknown', activityText.value].filter(Boolean).join('. '))
const canInspect = computed(() => known.value || !!activity.value)
const stripScope = useOverlayScope(strip, computed(() => !!activity.value))
const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
const pulse = computed(() => activity.value?.status === 'busy' && !reducedMotion.value
    && stripScope.value['data-theme'] !== 'eink' && stripScope.value['data-profile'] !== 'eink')
const icon = computed(() => props.cache === 'cooling' ? '⧗' : props.cache === 'cold' ? '❆' : '')
</script>
<template>
    <div ref="strip" class="context-strip ui-load-track" :data-crowded="crowded || undefined" :data-level="context?.context_urgency" @keydown.esc="closeDetails">
        <div v-if="percent !== null" class="context-fill ui-load-fill" aria-hidden="true" :style="{width: `${Math.min(100, percent)}%`}" />
        <div ref="left" class="context-facts">
            <Menu v-if="activity && activityRows.length" v-model:open="activityOpen" :label="menuLabel" :items="[]" side="top" viewport-anchor>
                <template #trigger><button type="button" class="activity-led ui-load-figure ui-focus-ring" :data-activity="activity.status" :data-shape="activity.status === 'error' ? 'square' : undefined" :data-pulse="pulse || undefined" :aria-label="activityLabel ?? undefined" :title="activityLabel ?? undefined"><span v-if="runningCount" class="subagent-ring" aria-hidden="true" /><span v-if="shellRunning" class="shell-ring" aria-hidden="true" /><span class="activity-dot" aria-hidden="true" /></button></template>
                <template #leading>
                    <template v-for="row in menuRows" :key="row.key">
                        <DropdownMenuItem v-if="row.kind === 'completed'" as-child @select.prevent="toggleCompleted">
                            <MenuRow action class="activity-row" :icon="showCompleted ? 'collapse' : 'expand'" :aria-expanded="showCompleted">{{ row.title }}</MenuRow>
                        </DropdownMenuItem>
                        <DropdownMenuItem v-else-if="row.kind === 'agent'" as-child :disabled="!subagentRoute">
                            <MenuRow :to="subagentRoute ? {name: 'subagent', params: {...subagentRoute, agentId: row.item.agent_id}} : undefined" icon="child" class="activity-row subagent-row" :title="row.title" :aria-label="`Subagent ${row.title}${duration(row.item) ? `, ${duration(row.item)}` : ''}`">
                                <span class="activity-title">{{ row.title }}</span><span>{{ duration(row.item) }}</span>
                            </MenuRow>
                        </DropdownMenuItem>
                        <template v-else>
                            <DropdownMenuItem as-child @select.prevent="selectShell(row.key, row.item.call_id)">
                                <MenuRow action icon="job" class="activity-row shell-row" :title="row.title" :aria-expanded="shellDetails === row.key" :aria-label="`${row.item.kind} shell: ${row.title}${duration(row.item) ? `, ${duration(row.item)}` : ''}`">
                                    <span class="activity-title">{{ row.title }}</span><span>{{ duration(row.item) }}</span>
                                </MenuRow>
                            </DropdownMenuItem>
                            <div v-if="shellDetails === row.key" class="shell-details" role="status">
                                <code v-if="row.item.command">{{ row.item.command }}</code>
                                <div>{{ row.item.kind }} · {{ shellStatus(row.item) }}<template v-if="duration(row.item)"> · {{ duration(row.item) }}</template></div>
                            </div>
                        </template>
                    </template>
                </template>
            </Menu>
            <span v-else-if="activity" class="activity-led ui-load-figure" role="img" :data-activity="activity.status"
                :data-shape="activity.status === 'error' ? 'square' : undefined" :data-pulse="pulse || undefined"
                :aria-label="activityLabel ?? undefined" :title="activityLabel ?? undefined"><span v-if="shellRunning" class="shell-ring" aria-hidden="true" /></span>
            <div ref="contextTrigger" class="context-bar ui-load-figure ui-focus-ring" :role="percent !== null ? 'progressbar' : 'img'"
                :aria-label="percent !== null ? 'Context usage' : label" :aria-valuemin="percent !== null ? 0 : undefined" :aria-valuemax="percent !== null ? 100 : undefined"
                :aria-valuenow="percent !== null ? Math.min(100, percent) : undefined" :aria-valuetext="percent !== null ? label : undefined"
                :aria-describedby="open ? id : undefined" :tabindex="canInspect ? 0 : undefined" :data-level="context?.context_urgency" :data-cache="cache || undefined"
                @click="inspectDetails" @mouseenter="enterContext" @mouseleave="closeDetails" @focus="focusContext" @blur="closeDetails">
                <span v-if="known" class="context-value" aria-hidden="true"><b>{{ used }}</b> / <b>{{ capacity || '?' }}</b><template v-if="urgent">{{ ' ' }}<span class="context-urgency" :data-level="percent === null ? context?.context_urgency : undefined">{{ context?.context_label }}</span></template></span>
                <template v-else>—</template>
            </div>
            <span v-if="icon" class="cache-icon ui-load-figure" :data-cache="cache" :aria-hidden="known || undefined" :title="cacheText">{{ icon }}<template v-if="cacheAge != null"> <b>{{ Math.max(0, Math.floor(cacheAge / 60)) }}</b><span class="cache-long"> min</span><span class="cache-short">m</span></template></span>
        </div>
        <button ref="quotaTrigger" type="button" class="quota-limits ui-focus-ring" aria-label="Account quota" :aria-describedby="quotaOpen ? quotaId : undefined" :aria-expanded="quotaOpen"
            @mouseenter="!touching && showQuota()" @mouseleave="leaveQuota" @focus="runnerFocus" @blur="runnerBlur" @pointerdown="runnerDown" @pointercancel="resetPress(); touching = false" @click="runnerClick">
            <span class="quota-value ui-load-figure" data-window="seven_day" :data-level="weekly ? quotaLevel(weekly.used_percentage) : undefined">7d <b>{{ weekly?.used_percentage ?? "—" }}</b><template v-if="weekly"> %</template></span>
            <span v-if="fiveHour" class="ui-load-figure quota-separator" aria-hidden="true">·</span>
            <span v-if="fiveHour" class="quota-value ui-load-figure" data-window="five_hour" :data-level="quotaLevel(fiveHour.used_percentage)">5h <b>{{ fiveHour.used_percentage }}</b> %</span>
        </button>
        <button v-if="model || changeModel" ref="runner" type="button" class="runner-label ui-load-figure ui-focus-ring" :data-change-model="changeModel || undefined" :aria-haspopup="changeModel ? 'dialog' : undefined" :aria-label="modelButtonLabel" :aria-describedby="runnerOpen ? runnerId : undefined" @mouseenter="runnerOpen = true" @mouseleave="closeRunner" @focus="runnerOpen = true" @blur="closeRunner" @click="activateRunner" @keydown.esc="closeRunner"><span ref="modelWidth" class="runner-text"><span v-if="profile" class="runner-profile">{{ profile }} · </span>{{ modelLabel }}</span></button>
        <Teleport to="body">
            <div v-if="quotaOpen" :id="quotaId" ref="tooltip" v-bind="scope" class="quota-tooltip ui-overlay-scope" data-quota-tooltip role="tooltip" tabindex="0" :style="placement" @mouseenter="tooltipEnter" @mouseleave="tooltipLeave" @focus="keepQuota" @blur="hideQuota">
                <div class="quota-tooltip-heading">{{ crowded ? `Quota for ${profile ? `${profile} · ` : ''}${model}` : 'Quota' }} <span v-if="updating" class="quota-updating"><Spinner label="Updating quota" /> updating</span></div>
                <CompactQuotaList v-if="quota?.length" :rows="quota" />
                <p v-if="!quota?.length">No reported quota for this session</p>
                <p v-if="quotaError" role="status">{{ quotaError }}</p>
            </div>
        </Teleport>
        <Tooltip :open="open" :trigger="contextTrigger" :id="id" :pointer-x="pointerX" @dismiss="closeDetails"><span>{{ contextText || 'Context usage unknown' }}</span> <span v-if="cacheText">{{ cacheText }}</span> <span v-if="activityText">{{ activityText }}</span></Tooltip>
        <Tooltip :open="runnerOpen" :trigger="runner" :id="runnerId" @dismiss="closeRunner"><span>Runner</span><span v-if="agent || profile">{{ agent ? `Agent ${agent}` : '' }}{{ agent && profile ? ' · ' : '' }}{{ profile ? `profile ${profile}` : '' }}</span><span v-if="model">{{ modelKind }} {{ model }}</span></Tooltip>
    </div>
</template>
<style src="./load-track.css"></style>
<style scoped>
.context-strip { display: flex; align-items: center; gap: var(--md-space-6); padding-inline: var(--md-space-6); margin-block: var(--md-load-chip-inset); }
.context-facts, .quota-limits { display: flex; flex: none; align-items: center; gap: var(--md-space-6); white-space: nowrap; }
.quota-limits { margin-inline-start: auto; padding: 0; border: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.quota-separator { opacity: var(--md-context-opacity); }
.activity-led {
    position: relative;
    border-radius: var(--md-shape-full);
    color: var(--md-agent-idle);
}
span.activity-led, .activity-dot {
    box-sizing: border-box;
    width: var(--md-activity-led-size);
    height: var(--md-activity-led-size);
    border: 1px solid currentColor;
    background: var(--activity-fill, transparent);
}
.activity-dot { border-radius: inherit; }
.activity-row { padding-block: 0; }
@media (pointer: fine) { .activity-row { min-height: var(--md-space-32); } }
.activity-title { flex: 1; min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.shell-details { padding: var(--md-space-4) var(--md-space-16); white-space: normal; overflow-wrap: anywhere; }
.shell-details code { font-family: var(--md-font-mono); white-space: pre-wrap; }
button.activity-led { display: inline-grid; grid-template-rows: var(--md-activity-led-size); padding: 0; border: 0; background: transparent; cursor: pointer; }
button.activity-led::before { content: ''; position: absolute; bottom: 0; left: 0; width: var(--md-target-min); height: var(--md-target-min); }
.activity-dot, .subagent-ring, .shell-ring { grid-area: 1 / 1; }
.subagent-ring { border-radius: inherit; outline: 1px solid var(--md-tertiary); outline-offset: 2px; }
/* Shells: a static dashed ring, outside the subagent ring when both show. */
.shell-ring { border-radius: inherit; outline: 1px dashed var(--md-on-surface-variant); outline-offset: 2px; }
.subagent-ring + .shell-ring { outline-offset: var(--md-space-4); }
span.activity-led .shell-ring { position: absolute; inset: 0; }
.activity-led[data-activity="busy"] { color: var(--md-agent-busy); --activity-fill: currentColor; }
.activity-led[data-activity="waiting"] { color: var(--md-agent-waiting); --activity-fill: currentColor; }
span.activity-led[data-activity="waiting"], button.activity-led[data-activity="waiting"]:not(:focus-visible) .activity-dot { outline: 1px solid currentColor; outline-offset: 1px; }
.activity-led[data-activity="error"] { color: var(--md-agent-error); --activity-fill: currentColor; }
.activity-led[data-shape="square"] { border-radius: var(--md-shape-none); }
span.activity-led[data-pulse], .activity-led[data-pulse] .activity-dot { animation: activity-pulse var(--md-motion-activity-pulse) ease-in-out infinite; }
@keyframes activity-pulse { 50% { opacity: 0.45; } }
@media (prefers-reduced-motion: reduce) { span.activity-led[data-pulse], .activity-led[data-pulse] .activity-dot { animation: none; } }
.runner-label { flex: 0 1 auto; min-width: 0; padding: 0; border: 0; background: transparent; font: inherit; text-align: right; cursor: pointer; text-decoration: underline dotted; touch-action: manipulation; }
.runner-text { display: block; width: max-content; white-space: nowrap; }
.context-strip[data-crowded] .runner-label:not([data-change-model]) { position: absolute; visibility: hidden; }
.context-strip[data-crowded] .runner-label:not([data-change-model]) .runner-text { position: absolute; inset: 0 0 auto auto; visibility: hidden; }
.runner-label[data-change-model] .runner-text { max-inline-size: 100%; overflow: hidden; text-overflow: ellipsis; }
/* Expand the right-side controls without covering each other's visible text. */
.quota-limits, .runner-label { position: relative; }
.quota-limits::before, .runner-label::before { content: ''; position: absolute; inset: auto 0 0 auto; width: max(100%, var(--md-target-min)); height: var(--md-target-min); }
/* Prefer the quota hit area where a short model label's extension crosses it. */
.quota-limits::before { z-index: var(--md-layer-raised); }
.quota-tooltip { position: fixed; z-index: var(--md-layer-popover); box-sizing: border-box; width: 20rem; overflow: auto; padding-block: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); font-family: var(--md-font-body); font-size: var(--md-type-label-small-size); }
.quota-tooltip-heading { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-8); padding-inline: var(--md-space-16); }
.quota-updating { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.quota-tooltip p { margin: var(--md-space-8) var(--md-space-16); }
[data-profile="eink"] .quota-tooltip, [data-theme="eink"] .quota-tooltip { box-shadow: none; }
@media (width < 600px) {
    .runner-profile { display: none; }
    .context-strip[data-crowded] .cache-long { position: absolute; visibility: hidden; white-space: pre; }
    .context-strip[data-crowded] .cache-short { position: static; visibility: visible; }
}
.quota-value[data-level="warn"] { color: var(--md-indicator-load-mid); }
.quota-value[data-level="crit"] { color: var(--md-indicator-load-hi); }
.context-bar { cursor: default; }
/* Without a known window there is no fill, so the word carries the colour. */
.context-urgency[data-level="warning"] { color: var(--md-indicator-caution); }
.context-urgency[data-level="optimize"] { color: var(--md-indicator-load-mid); }
.context-urgency[data-level="pressure"] { color: var(--md-indicator-load-hi); }
.cache-short { position: absolute; visibility: hidden; }
.cache-icon[data-cache="cooling"] { color: var(--md-cache-cooling); }
.cache-icon[data-cache="cold"] { color: var(--md-cache-cold); }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .shell-ring { outline-color: var(--md-indicator-surface); }
    :is(.quota-value, .cache-icon, .context-urgency)[data-level], .cache-icon[data-cache] { color: var(--md-indicator-surface); }
    .quota-separator { opacity: 1; }
    .activity-led[data-activity] { color: var(--md-indicator-surface); animation: none; }
    .activity-led[data-pulse] .activity-dot { animation: none; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .shell-ring { outline-color: var(--md-indicator-surface); }
    :is(.quota-value, .cache-icon, .context-urgency)[data-level], .cache-icon[data-cache] { color: var(--md-indicator-surface); }
    .quota-separator { opacity: 1; }
    .activity-led[data-activity] { color: var(--md-indicator-surface); animation: none; }
    .activity-led[data-pulse] .activity-dot { animation: none; }
}
@media (forced-colors: active) { .quota-value[data-level], .context-urgency[data-level], .cache-icon[data-cache], .activity-led[data-activity] { color: CanvasText; }
    .activity-led { forced-color-adjust: none; }
    .shell-ring { outline-color: CanvasText; } }
</style>
