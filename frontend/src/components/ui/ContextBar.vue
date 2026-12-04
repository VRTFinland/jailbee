<script setup lang="ts">
// The bottom panel's top-edge strip: a 3px context fill and, once the prompt
// cache is cooling or cold, its icon. No text; the detail is a tooltip.
import {computed, nextTick, onBeforeUnmount, ref, useId, watch} from 'vue'
import type {QuotaRow} from '../../protocol'
import CompactQuota from './CompactQuota.vue'
import Spinner from './Spinner.vue'
import {useOverlayScope} from './overlayScope'
import {viewportBounds, viewportListeners} from './viewportPlacement'
import type {CacheState, CardContext} from '../../protocol'
import {compactNumber, contextPercent} from './context'
import {exactAge} from './status'

const props = defineProps<{context: CardContext | null; cache?: CacheState | null; cacheAge?: number | null; profile?: string | null; model?: string | null; quota?: QuotaRow[]; quotaKey?: string; refreshQuota?: (complete: (error: string | null) => void) => () => void}>()
const quotaOpen = ref(false)
const runner = ref<HTMLElement>()
const tooltip = ref<HTMLElement>()
const scope = useOverlayScope(runner, quotaOpen)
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
    if (!quotaOpen.value || !runner.value || !tooltip.value) return
    const bounds = viewportBounds()
    const current = generation
    placement.value = {...placement.value,
        maxWidth: `${Math.max(0, bounds.right - bounds.left - 16 * bounds.scale) / bounds.scale}px`,
        maxHeight: `${Math.max(0, bounds.bottom - bounds.top - 16 * bounds.scale) / bounds.scale}px`}
    await nextTick()
    if (!quotaOpen.value || current !== generation || !runner.value || !tooltip.value) return
    const edge = 8 * bounds.scale
    const box = runner.value.getBoundingClientRect()
    const width = Math.min(tooltip.value.getBoundingClientRect().width, Math.max(0, bounds.right - bounds.left - 2 * edge))
    const height = tooltip.value.getBoundingClientRect().height
    placement.value = {left: `${Math.max(bounds.left + edge, Math.min(box.right - width, bounds.right - width - edge)) / bounds.scale}px`,
        top: `${Math.max(bounds.top + edge, Math.min(box.top - height - 4 * bounds.scale, bounds.bottom - height - edge)) / bounds.scale}px`,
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
function leaveQuota() { keepQuota(); leaveTimer = setTimeout(() => { if (document.activeElement !== runner.value && !tooltip.value?.contains(document.activeElement)) hideQuota() }, 200) }
function outsideQuota(event: Event) { if (!runner.value?.contains(event.target as Node) && !tooltip.value?.contains(event.target as Node)) hideQuota() }
function escapeQuota(event: KeyboardEvent) {
    if (event.key !== 'Escape' || !quotaOpen.value) return
    event.preventDefault(); event.stopPropagation()
    if (tooltip.value?.contains(document.activeElement)) runner.value?.focus({preventScroll: true})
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
const id = useId()
const percent = computed(() => props.context ? contextPercent(props.context) : null)
const contextText = computed(() => props.context?.context_window
    ? `Context ${compactNumber(props.context.context_tokens)} / ${compactNumber(props.context.context_window)} · ${percent.value} % · ${props.context.context_level}`
    : '')
const idle = computed(() => props.cacheAge == null ? '' : exactAge(props.cacheAge))
const cacheText = computed(() => !props.cache ? '' : props.cache === 'warm' || !idle.value ? `Cache ${props.cache}` : `Cache ${props.cache} · idle ${idle.value}`)
const label = computed(() => props.cache && props.cache !== 'warm' && idle.value ? `${contextText.value}. Cache ${props.cache}, idle ${idle.value}` : cacheText.value ? `${contextText.value}. ${cacheText.value}` : contextText.value)
const icon = computed(() => props.cache === 'cooling' ? '⧗' : props.cache === 'cold' ? '❆' : '')
</script>
<template>
    <div class="context-strip" @keydown.esc="open = false">
        <div v-if="context?.context_window && context.context_window > 0" class="context-bar" role="progressbar" aria-label="Context usage" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.min(100, percent ?? 0)" :aria-valuetext="label" tabindex="0" :data-level="context.context_level" :data-cache="cache || undefined" @click="open = !open" @mouseenter="open = true" @mouseleave="open = false" @focus="open = true" @blur="open = false">
            <div class="context-track"><div class="context-fill" :style="{width: `${Math.min(100, percent ?? 0)}%`}" /></div>
            <span v-if="icon" class="cache-icon" aria-hidden="true">{{ icon }}</span>
        </div>
        <div v-else class="context-bar" role="img" aria-label="Context usage unknown"><div class="context-track" /><span>—</span></div>
        <button v-if="model" ref="runner" type="button" class="runner-label ui-focus-ring" :aria-label="`Quota for ${profile ? `${profile} · ` : ''}${model}`" :aria-describedby="quotaOpen ? quotaId : undefined" :aria-expanded="quotaOpen"
            @mouseenter="!touching && showQuota()" @mouseleave="leaveQuota" @focus="runnerFocus" @blur="runnerBlur" @pointerdown="runnerDown" @pointercancel="resetPress(); touching = false" @click="runnerClick"><span v-if="profile" class="runner-profile">{{ profile }} · </span>{{ model }}</button>
        <Teleport to="body">
            <div v-if="quotaOpen" :id="quotaId" ref="tooltip" v-bind="scope" class="quota-tooltip ui-overlay-scope" data-quota-tooltip role="tooltip" tabindex="0" :style="placement" @mouseenter="tooltipEnter" @mouseleave="tooltipLeave" @focus="keepQuota" @blur="hideQuota">
                <div class="quota-tooltip-heading">Quota <span v-if="updating" class="quota-updating"><Spinner label="Updating quota" /> updating</span></div>
                <CompactQuota v-for="row in quota" :key="`${row.agent}:${row.account}:${row.group}`" :row="row" />
                <p v-if="!quota?.length">No reported quota for this session</p>
                <p v-if="quotaError" role="status">{{ quotaError }}</p>
            </div>
        </Teleport>
        <div v-if="open" :id="id" class="context-tooltip" role="tooltip"><span>{{ contextText }}</span> <span v-if="cacheText">{{ cacheText }}</span></div>
    </div>
</template>
<style scoped>
.context-strip { --strip-icon: var(--md-type-label-small-size); position: relative; height: var(--md-space-12); display: flex; align-items: center; }
.runner-label { position: relative; flex: none; align-self: stretch; display: flex; align-items: center; padding: 0 var(--md-space-8) 0 0; border: 0; background: transparent; color: inherit; font: inherit; font-size: var(--md-type-label-small-size); line-height: 1; cursor: pointer; text-decoration: underline dotted; text-underline-offset: var(--md-space-4); touch-action: manipulation; }
/* Extend upwards, never into the composer; arriving context data cannot move the runner. */
.runner-label::before { content: ''; position: absolute; inset: auto 0 0 auto; width: max(100%, var(--md-target-min)); height: var(--md-target-min); }
.quota-tooltip { position: fixed; z-index: var(--md-layer-popover); box-sizing: border-box; width: 20rem; overflow: auto; padding-block: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); font-family: var(--md-font-body); font-size: var(--md-type-label-small-size); }
.quota-tooltip-heading { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-8); padding-inline: var(--md-space-16); }
.quota-updating { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.quota-tooltip p { margin: var(--md-space-8) var(--md-space-16); }
[data-profile="eink"] .quota-tooltip, [data-theme="eink"] .quota-tooltip { box-shadow: none; }
@media (width < 600px) { .runner-profile { display: none; } }
.context-bar { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--md-space-4); height: 100%; padding-inline: var(--md-space-12); cursor: default; }
.context-track { flex: 1; height: calc(var(--md-space-4) * .75); border-radius: var(--md-shape-full); background: color-mix(in srgb, var(--md-on-surface) 12%, transparent); overflow: hidden; }
.context-fill { height: 100%; background: var(--md-primary); pointer-events: none; }
.context-bar[data-level="warn"] .context-fill { background: var(--md-indicator-load-mid); }
.context-bar[data-level="high"] .context-fill { background: var(--md-indicator-load-hi); }
.cache-icon { width: var(--strip-icon); font-size: var(--strip-icon); line-height: 1; text-align: center; }
[data-cache="cooling"] .context-fill { background: var(--md-cache-cooling); }
[data-cache="cooling"] .cache-icon { color: var(--md-cache-cooling); }
[data-cache="cold"] .context-track { background: var(--md-cache-cold); }
[data-cache="cold"] .context-fill { background: var(--md-cache-cold); }
[data-cache="cold"] .cache-icon { color: var(--md-cache-cold); }
/* Cache state stays visible in its icon; the track uses solid ink. */
[data-profile="eink"] .context-track, [data-theme="eink"] .context-track { height: var(--md-space-4); background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); }
[data-profile="eink"] .context-fill, [data-theme="eink"] .context-fill { background: var(--md-indicator-load-ok); }
[data-profile="eink"] [data-cache="cold"] .cache-icon, [data-theme="eink"] [data-cache="cold"] .cache-icon, [data-profile="eink"] [data-cache="cooling"] .cache-icon, [data-theme="eink"] [data-cache="cooling"] .cache-icon { color: var(--md-on-surface); }
.context-tooltip { position: absolute; right: var(--md-space-8); bottom: calc(var(--md-space-12) + var(--md-space-4)); z-index: var(--md-layer-popover); max-width: 16rem; padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); box-shadow: var(--md-elevation-level-2); font-size: var(--md-type-label-medium-size); }
.context-tooltip > span { display: block; }
[data-profile="eink"] .context-tooltip, [data-theme="eink"] .context-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
</style>
