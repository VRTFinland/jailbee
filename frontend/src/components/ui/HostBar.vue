<script setup lang="ts">
import {nextTick, onBeforeUnmount, onMounted, ref} from 'vue'
import type {HostSegment, HostStatus} from '../../protocol'
import Icon from './Icon.vue'
import type {IconName} from './material-symbols/paths'

const props = defineProps<{host: HostStatus}>()

const ICONS: Record<HostSegment['kind'], IconName> = {mem: 'memory', swap: 'swap-horiz', load: 'speed', pool: 'layers', root: 'hard-drive'}
const NAMES: Record<HostSegment['kind'], string> = {mem: 'Memory', swap: 'Swap', load: 'Load over CPU cores', pool: 'Pool', root: 'Disk'}
// What a warn or crit level means for each kind (memory and disks are classified by their free share).
const SHORTAGE: Record<HostSegment['kind'], string> = {mem: 'free memory', swap: 'free swap', load: '', pool: 'free space', root: 'free space'}

function levelText(seg: HostSegment): string {
    if (seg.level === 'ok') return 'ok'
    if (seg.kind === 'load') return seg.level === 'crit' ? 'very high load' : 'high load'
    return `${seg.level === 'crit' ? 'very low' : 'low'} ${SHORTAGE[seg.kind]}`
}

// The server's compact sizes ("14.0G/16.0G") spelled out with binary units,
// sharing the unit when both sides have it: "14.0 / 16.0 GiB".
const UNITS: Record<string, string> = {B: 'B', K: 'KiB', M: 'MiB', G: 'GiB', T: 'TiB', P: 'PiB'}
function sizes(text: string): string {
    const parts = text.split('/').map(part => /^([\d.]+)([BKMGTP])$/.exec(part.trim()))
    if (parts.length !== 2 || !parts[0] || !parts[1]) return text
    const [[, used, usedUnit], [, total, totalUnit]] = parts as RegExpExecArray[]
    return usedUnit === totalUnit
        ? `${used} / ${total} ${UNITS[totalUnit]}`
        : `${used} ${UNITS[usedUnit]} / ${total} ${UNITS[totalUnit]}`
}

// Metric name, its share, the full figure and the server-classified level,
// e.g. "Memory 88 % · 14.0 / 16.0 GiB · low free memory".
function tip(seg: HostSegment): string {
    const name = (seg.kind === 'pool' || seg.kind === 'root') && seg.label !== NAMES[seg.kind] ? `${NAMES[seg.kind]} ${seg.label}` : NAMES[seg.kind]
    const head = seg.fraction === null ? `${name} ${seg.text}` : `${name} ${Math.round(seg.fraction * 100)} % · ${sizes(seg.text)}`
    return `${head} · ${levelText(seg)}`
}

const bar = ref<HTMLElement | null>(null)
const wrap = ref<HTMLElement | null>(null)
const tooltip = ref<HTMLElement | null>(null)
const openIndex = ref<number | null>(null)
const left = ref(0)
// A press focuses the segment before its click: that focus must not open the
// tooltip the click then toggles. A touch also fires an emulated mouseenter
// just before its click, which must not open what the same tap then closes.
const EMULATED_MOUSE_MS = 1000
let pressing = false
let lastPointer = ''
let lastTouch = 0

async function show(index: number, target: EventTarget | null) {
    openIndex.value = index
    const seg = target as HTMLElement | null
    await nextTick()
    const width = tooltip.value?.offsetWidth ?? 0
    const room = bar.value?.clientWidth ?? 0
    left.value = Math.max(0, Math.min(seg?.offsetLeft ?? 0, room - width))
}
function hide() { openIndex.value = null }
function onPointerdown(event: PointerEvent) {
    pressing = true
    lastPointer = event.pointerType || 'mouse'
    if (lastPointer !== 'mouse') lastTouch = Date.now()
}
function onMouseenter(index: number, event: MouseEvent) {
    if (Date.now() - lastTouch < EMULATED_MOUSE_MS) return
    void show(index, event.currentTarget)
}
function onFocus(index: number, event: FocusEvent) {
    const pressed = pressing
    pressing = false
    if (!pressed) void show(index, event.currentTarget)
}
// A tap toggles; a mouse click keeps what its hover opened.
function onClick(index: number, event: MouseEvent) {
    pressing = false
    if (openIndex.value === index && lastPointer !== 'mouse') hide()
    else void show(index, event.currentTarget)
}
function onBlur(index: number) {
    if (openIndex.value === index) hide()
}
function onMouseleave(index: number) {
    if (openIndex.value === index && document.activeElement !== bar.value?.children[index]) hide()
}
// A tap elsewhere closes a tapped tooltip (touch moves no focus on a plain tap).
function onDocumentPointerdown(event: PointerEvent) {
    if (openIndex.value !== null && !wrap.value?.contains(event.target as Node)) hide()
}
onMounted(() => document.addEventListener('pointerdown', onDocumentPointerdown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onDocumentPointerdown))
</script>
<template>
    <div ref="wrap" class="host-bar-wrap">
        <ul ref="bar" class="host-bar" aria-label="Host status" @keydown.esc="hide">
            <li
                v-for="(seg, index) in props.host.segments" :key="`${seg.kind}:${seg.label}`"
                class="host-segment" :data-kind="seg.kind" :data-level="seg.level" tabindex="0"
                :aria-label="tip(seg)"
                @pointerdown="onPointerdown" @mouseenter="onMouseenter(index, $event)" @mouseleave="onMouseleave(index)"
                @focus="onFocus(index, $event)" @blur="onBlur(index)" @click="onClick(index, $event)"
            >
                <span v-if="seg.fraction !== null" class="host-fill" aria-hidden="true" :style="{width: `${Math.round(seg.fraction * 100)}%`}" />
                <Icon :name="ICONS[seg.kind]" size="extra-small" class="host-icon" />
                <span class="host-full" aria-hidden="true">{{ seg.text }}</span>
                <span class="host-short" aria-hidden="true">{{ seg.short }}</span>
            </li>
        </ul>
        <div v-if="openIndex !== null && props.host.segments[openIndex]" ref="tooltip" class="host-tooltip" role="tooltip" aria-hidden="true" :style="{left: `${left}px`}">{{ tip(props.host.segments[openIndex]) }}</div>
    </div>
</template>
<style scoped>
/* One compact row of chips sharing the full width: a translucent level fill
   behind a centred monospace figure, the kind's icon at the left edge. */
.host-bar-wrap { position: relative; }
.host-bar { display: flex; gap: var(--host-chip-gap); box-sizing: border-box; margin: 0; padding: var(--host-chip-inset) var(--host-chip-gap); height: var(--host-row-height); list-style: none; }
.host-segment { position: relative; display: flex; flex: 1 1 0; align-items: center; justify-content: center; min-width: 0; padding: 0 var(--md-space-4) 0 var(--host-figure-start); overflow: hidden; white-space: nowrap; border-radius: var(--host-chip-radius); background: var(--md-surface-container-highest); color: var(--md-on-surface); font: 500 var(--host-figure-size) / 1 var(--md-font-mono); cursor: default; }
.host-segment[data-kind="load"] { flex-grow: 0.7; }
.host-segment:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-width)); }
.host-fill { position: absolute; inset: 0 auto 0 0; background: color-mix(in srgb, var(--md-indicator-load-ok) var(--host-fill-ok-mix), transparent); }
.host-segment[data-level="warn"] .host-fill { background: color-mix(in srgb, var(--md-indicator-load-mid) var(--host-fill-alert-mix), transparent); }
.host-segment[data-level="crit"] .host-fill { background: color-mix(in srgb, var(--md-indicator-load-hi) var(--host-fill-alert-mix), transparent); }
.host-full, .host-short { position: relative; }
.host-icon.host-icon { position: absolute; left: var(--host-icon-start); top: 0; bottom: 0; width: var(--host-icon-size); height: var(--host-icon-size); margin-block: auto; opacity: 0.85; }
.host-short { display: none; }
.host-tooltip { position: absolute; top: calc(var(--host-row-height) + var(--md-space-4)); z-index: var(--md-layer-popover); padding: var(--host-tooltip-pad-block) var(--md-space-8); border-radius: var(--host-tooltip-radius); background: var(--md-on-surface); color: var(--md-surface); box-shadow: var(--md-elevation-level-2); font-size: var(--md-type-label-medium-size); line-height: 1.35; width: max-content; max-width: 100%; box-sizing: border-box; pointer-events: none; }
/* E-ink: white chips outlined in black, a hatched fill, the figure on a white
   backing, a critical figure underlined; the tooltip a white outlined chip. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .host-segment { background: var(--md-surface); outline: 1px solid var(--md-on-surface); outline-offset: -1px; }
    .host-fill, .host-segment[data-level] .host-fill { background: repeating-linear-gradient(135deg, var(--md-on-surface) 0 1px, transparent 1px 4px); }
    .host-full, .host-short { background: var(--md-surface); padding: 0 var(--host-figure-backing-pad); }
    .host-icon.host-icon { background: var(--md-surface); opacity: 1; }
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .host-segment { background: var(--md-surface); outline: 1px solid var(--md-on-surface); outline-offset: -1px; }
    .host-fill, .host-segment[data-level] .host-fill { background: repeating-linear-gradient(135deg, var(--md-on-surface) 0 1px, transparent 1px 4px); }
    .host-full, .host-short { background: var(--md-surface); padding: 0 var(--host-figure-backing-pad); }
    .host-icon.host-icon { background: var(--md-surface); opacity: 1; }
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
}
/* A phone shows short figures only, the chips a little tighter. */
@media (width < 600px) {
    .host-segment { padding: 0 var(--host-icon-start-compact) 0 var(--host-figure-start-compact); font-size: var(--host-figure-size-compact); }
    .host-icon.host-icon { left: var(--host-icon-start-compact); }
    .host-full { display: none; }
    .host-short { display: inline; }
}
</style>
