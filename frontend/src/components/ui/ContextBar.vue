<script setup lang="ts">
import {computed, ref, useId} from 'vue'
import type {CardContext} from '../../protocol'
import {compactNumber, contextPercent} from './context'
import IconButton from './IconButton.vue'

const props = defineProps<{context: CardContext | null; embedded?: boolean}>()
const open = ref(false)
const id = useId()
const percent = computed(() => props.context ? contextPercent(props.context) : null)
const text = computed(() => props.context?.context_window
    ? `Context ${compactNumber(props.context.context_tokens)} / ${compactNumber(props.context.context_window)} · ${percent.value} % · ${props.context.context_level}`
    : '')
</script>
<template>
    <div v-if="context?.context_window && context.context_window > 0" class="context-control" :class="{embedded}" @keydown.esc="open = false">
        <IconButton icon="memory" label="Context usage details" :aria-describedby="open ? id : undefined" :aria-expanded="open" @click="open = true" @mouseenter="open = true" @mouseleave="open = false" @focus="open = true" @blur="open = false" />
        <div class="context-bar" role="progressbar" aria-label="Context usage" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.min(100, percent ?? 0)" :aria-valuetext="text" :title="text" :data-level="context.context_level" @click="open = true" @mouseenter="open = true" @mouseleave="open = false" @focus="open = true" @blur="open = false">
            <div class="context-fill" :style="{width: `${Math.min(100, percent ?? 0)}%`}" />
        </div>
        <span v-if="open" :id="id" class="context-tooltip" role="tooltip">{{ text }}</span>
    </div>
</template>
<style scoped>
.context-control { position: relative; display: flex; justify-content: flex-end; min-width: var(--md-target-min); min-height: var(--md-target-min); flex: none; }
.context-control.embedded { position: static; }
/* Standalone (title bar hidden): the floating Quick settings trigger owns the right edge. */
.context-control:not(.embedded) { justify-content: flex-start; }
/* The full-size trigger occupies its own header cell; only the drawn bar spans it. */
.context-bar { position: absolute; bottom: 0; left: 0; right: 0; height: calc(var(--md-space-4) * .75); background: var(--md-surface-container-highest); cursor: pointer; }
.embedded .context-bar { top: var(--title-bar-height); bottom: auto; }
.context-fill { height: 100%; background: var(--md-primary); pointer-events: none; }
.context-bar[data-level="warn"] .context-fill { background: var(--md-indicator-load-mid); }
.context-bar[data-level="high"] .context-fill { background: var(--md-indicator-load-hi); }
:global([data-profile="eink"]) .context-fill, :global([data-theme="eink"]) .context-fill { background: var(--md-indicator-load-hi); }
.context-tooltip { position: absolute; top: var(--md-target-min); right: var(--md-space-8); z-index: var(--md-layer-popover); padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); box-shadow: var(--md-elevation-level-2); }
</style>
