<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, provide, ref, watch} from 'vue'
import {IN_TOOLTIP, useOverlayScope} from './overlayScope'
import {viewportBounds, viewportListeners} from './viewportPlacement'

const props = defineProps<{open: boolean; trigger?: HTMLElement; id: string; pointerX?: number; passiveEscape?: boolean}>()
const emit = defineEmits<{dismiss: []}>()
provide(IN_TOOLTIP, true)
function escape(event: KeyboardEvent) {
    if (event.key !== 'Escape' || !props.open) return
    if (!props.passiveEscape) { event.preventDefault(); event.stopPropagation() }
    emit('dismiss')
}
const tip = ref<HTMLElement>()
const placement = ref<Record<string, string>>({})
const scope = useOverlayScope(computed(() => props.trigger), computed(() => props.open))
let generation = 0
async function position() {
    const current = ++generation
    await nextTick()
    if (!props.open || !props.trigger || !tip.value || current !== generation) return
    const bounds = viewportBounds()
    const edge = 8 * bounds.scale, gap = 4 * bounds.scale
    const maxWidth = `${Math.max(0, bounds.right - bounds.left - 2 * edge) / bounds.scale}px`
    const maxHeight = `${Math.max(0, bounds.bottom - bounds.top - 2 * edge) / bounds.scale}px`
    placement.value = {...placement.value, maxWidth, maxHeight}
    await nextTick()
    if (!props.open || !props.trigger || !tip.value || current !== generation) return
    const box = props.trigger.getBoundingClientRect(), size = tip.value.getBoundingClientRect()
    const x = props.pointerX ?? box.left
    const above = box.top - size.height - gap
    const y = above >= bounds.top + edge ? above : box.bottom + gap
    placement.value = {
        left: `${Math.max(bounds.left + edge, Math.min(x, bounds.right - edge - size.width)) / bounds.scale}px`,
        top: `${Math.max(bounds.top + edge, Math.min(y, bounds.bottom - edge - size.height)) / bounds.scale}px`,
        maxWidth, maxHeight,
    }
}
watch(() => props.open, (open, _, cleanup) => {
    if (!open) return
    document.addEventListener('keydown', escape, true)
    cleanup(() => document.removeEventListener('keydown', escape, true))
}, {immediate: true})
watch(() => [props.open, props.trigger, props.pointerX], () => {
    viewportListeners(position, props.open)
    if (props.open) void position()
    else generation++
}, {flush: 'post'})
// Live readings can resize an open tooltip past the edge it was placed against.
watch(tip, (element, _, cleanup) => {
    if (!element || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(() => { void position() })
    observer.observe(element)
    cleanup(() => observer.disconnect())
}, {flush: "post"})
onBeforeUnmount(() => { generation++; viewportListeners(position, false) })
</script>
<template>
    <Teleport to="body"><div v-if="open" :id="id" ref="tip" v-bind="scope" role="tooltip" class="ui-tooltip ui-overlay-scope" :style="placement"><slot /></div></Teleport>
</template>
<style scoped>
/* These hints contain no controls and can overlap neighboring hit targets. */
.ui-tooltip { pointer-events: none; position: fixed; z-index: var(--md-layer-popover); box-sizing: border-box; max-width: 16rem; overflow: hidden; padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); box-shadow: var(--md-elevation-level-2); font-size: var(--md-type-label-medium-size); }
.ui-tooltip :deep(span) { display: block; }
[data-profile="eink"].ui-tooltip, [data-theme="eink"].ui-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
</style>
