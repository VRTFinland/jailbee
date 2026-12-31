<script lang="ts">
import type {IconName} from "./material-symbols/paths"

/** Container phases (Incus state and the dashboard core's row phase), then
 * agent states. Map wire values to these with `status.ts`, never by hand. */
export const STATUS_NAMES = [
    "running", "frozen", "stopped", "booting", "autostart", "job", "failed",
    "waiting", "busy", "idle", "shell", "error",
] as const
export type StatusName = (typeof STATUS_NAMES)[number]

const STATUSES: Record<StatusName, {icon: IconName; eink: IconName; text: string}> = {
    running: {icon: "running", eink: "running", text: "running"},
    frozen: {icon: "idle", eink: "idle", text: "frozen"},
    stopped: {icon: "stopped", eink: "stopped", text: "stopped"},
    booting: {icon: "booting", eink: "booting", text: "booting"},
    autostart: {icon: "autostart", eink: "autostart", text: "autostart"},
    job: {icon: "job", eink: "job", text: "job"},
    failed: {icon: "failure", eink: "failure", text: "failed"},
    waiting: {icon: "waiting", eink: "waiting", text: "waiting for you"},
    busy: {icon: "working", eink: "working", text: "working"},
    idle: {icon: "idle", eink: "history", text: "idle"},
    shell: {icon: "job", eink: "code", text: "shell"},
    error: {icon: "error", eink: "error", text: "error"},
}
</script>

<script setup lang="ts">
// A tonal status chip (#167): an icon and words, never colour alone, so it
// reads the same in e-ink, where every chip is black on white with a hairline.
// A status this chip does not know (`unknown`, or a raw wire value that
// slipped past `status.ts`) is a neutral chip with its words and no icon.
import {computed, onBeforeUnmount, ref} from "vue"
import Icon from "./Icon.vue"

const props = defineProps<{
    status: StatusName | "unknown"
    /** More specific wording, e.g. "API error: overloaded"; the icon and colour stay the status's. */
    label?: string
    /** Highlight a status that explains membership, such as recent activity. */
    emphasis?: boolean
    /** Animate a working session where motion is allowed. */
    pulse?: boolean
    /** Show only the icon, retaining the wording as its accessible name. */
    iconOnly?: boolean
    /** The icon alone in the status's colour, for a cell that names it and takes its presses. */
    bare?: boolean
    /** A state pill: words only (the default slot, or the status words) on a
     * neutral, fully rounded surface, for a row whose icon is drawn beside it. */
    plain?: boolean
    /** A button that opens what the status leads to, e.g. a container's
     * lifecycle menu; the caller names it with `aria-label`. */
    action?: boolean
}>()
const known = computed(() => Object.hasOwn(STATUSES, props.status) ? STATUSES[props.status as StatusName] : null)
const iconOnly = computed(() => (props.iconOnly || props.bare) && !props.plain)
const text = computed(() => props.label ?? known.value?.text ?? props.status)
const open = ref(false)
const position = ref({top: 0, left: 0})
let timer: ReturnType<typeof setTimeout> | undefined
let swallow = false
let swallowTimer: ReturnType<typeof setTimeout> | undefined
function down(event: PointerEvent) {
    if (!iconOnly.value || event.pointerType !== "touch") return
    clearTimeout(timer)
    swallow = false
    const target = event.currentTarget as HTMLElement
    timer = setTimeout(() => {
        const box = target.getBoundingClientRect()
        position.value = {top: box.bottom + 4, left: Math.max(8, Math.min(box.left, window.innerWidth - 180))}
        open.value = true
        swallow = true
    }, 500)
}
function end() {
    clearTimeout(timer)
    clearTimeout(swallowTimer)
    swallowTimer = setTimeout(() => { swallow = false }, 700)
}
function click(event: MouseEvent) {
    if (swallow) { event.preventDefault(); event.stopImmediatePropagation(); swallow = false }
}
onBeforeUnmount(() => { clearTimeout(timer); clearTimeout(swallowTimer) })
</script>

<template>
    <component :is="action ? 'button' : 'span'" :type="action ? 'button' : undefined" class="status-chip" :class="{'ui-focus-ring': action}" :data-action="action || undefined" :data-pulse="pulse || undefined" :data-emphasis="emphasis || undefined" :data-plain="plain || undefined" :data-bare="bare || undefined" :data-status="plain ? undefined : known ? status : 'unknown'"
        :role="iconOnly && !action ? 'img' : undefined" :aria-label="iconOnly ? text : undefined" :title="iconOnly && !bare ? text : undefined"
        @pointerdown="down" @pointerup="end" @pointercancel="end" @click.capture="click" @pointerleave="open = false" @blur="open = false" @keydown.esc="open = false"
        ><template v-if="!plain && (known || iconOnly)"><Icon class="status-icon-normal" :name="known?.icon ?? 'help'" size="small" /><Icon class="status-icon-eink" :name="known?.eink ?? 'help'" size="small" /></template><span v-if="!iconOnly" class="status-chip-text"><slot>{{ text }}</slot></span><Teleport to="body"><span v-if="open" class="status-tooltip" role="tooltip" aria-hidden="true" :style="{top: `${position.top}px`, left: `${position.left}px`}">{{ text }}</span></Teleport></component>
</template>

<style scoped>
.status-icon-eink { display: none; }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .status-icon-normal { display: none; }
    .status-icon-eink { display: inline-block; }
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .status-icon-normal { display: none; }
    .status-icon-eink { display: inline-block; }
}
.status-tooltip { position: fixed; z-index: var(--md-layer-popover); max-width: 10rem; padding: var(--md-space-4) var(--md-space-8); background: var(--md-on-surface); color: var(--md-surface); border-radius: var(--md-shape-small); pointer-events: none; }
.status-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--md-space-4);
    max-width: 100%;
    min-height: var(--md-space-24);
    padding: 0 var(--md-space-8);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-small);
    background: var(--md-surface-container-high);
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-label-medium-size);
    line-height: var(--md-type-label-medium-line-height);
    font-weight: var(--md-type-label-medium-weight);
    white-space: nowrap;
}
.status-chip[data-action="true"] {
    font-family: inherit;
    cursor: pointer;
}
.status-chip[data-pulse="true"][data-status="busy"] :deep(svg) {
    animation: reader-working calc(var(--md-motion-duration) * 14) ease-in-out infinite;
}
@keyframes reader-working {
    50% { opacity: 0.45; }
}
[data-profile="eink"] .status-chip[data-pulse="true"] :deep(svg) { animation: none; }
@media (prefers-reduced-motion: reduce) {
    .status-chip[data-pulse="true"] :deep(svg) { animation: none; }
}
.status-chip[data-emphasis="true"] {
    font-weight: var(--md-type-emphasis-weight);
}
.status-chip-text {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
}
.status-chip[data-status="running"],
.status-chip[data-status="waiting"] {
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
}
.status-chip[data-status="stopped"],
.status-chip[data-status="frozen"] {
    background: var(--md-surface-container-highest);
}
.status-chip[data-status="booting"] {
    background: var(--md-phase-booting-container);
    color: var(--md-on-phase-booting-container);
}
.status-chip[data-status="autostart"] {
    background: var(--md-phase-autostart-container);
    color: var(--md-on-phase-autostart-container);
}
.status-chip[data-status="job"] {
    background: var(--md-phase-job-container);
    color: var(--md-on-phase-job-container);
}
.status-chip[data-status="failed"] {
    background: var(--md-phase-failed-container);
    color: var(--md-on-phase-failed-container);
}
.status-chip[data-status="error"] {
    background: var(--md-error-container);
    color: var(--md-on-error-container);
}
/* Its own cell is the target, with the only hint. */
.status-chip[data-bare="true"] { min-height: 0; padding: 0; border: 0; background: transparent; pointer-events: none; }
.status-chip[data-bare="true"][data-status="running"] { color: var(--md-agent-busy); }
.status-chip[data-bare="true"]:is([data-status="stopped"], [data-status="frozen"]) { color: var(--md-on-surface-variant); }
.status-chip[data-bare="true"][data-status="booting"] { color: var(--md-phase-booting); }
.status-chip[data-bare="true"][data-status="autostart"] { color: var(--md-phase-autostart); }
.status-chip[data-bare="true"][data-status="job"] { color: var(--md-phase-job); }
.status-chip[data-bare="true"][data-status="failed"] { color: var(--md-phase-failed); }
/* Last, so it wins over every status colour: the pill is neutral. */
.status-chip[data-plain="true"] {
    min-height: 0;
    border-radius: var(--md-shape-full);
    background: var(--md-surface-container-high);
    color: var(--md-on-surface-variant);
}
</style>
