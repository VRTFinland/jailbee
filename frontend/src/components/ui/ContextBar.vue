<script setup lang="ts">
import {computed, ref} from 'vue'
import type {CardContext} from '../../protocol'
import {compactNumber, contextPercent} from './context'

const props = defineProps<{context: CardContext | null}>()
const open = ref(false)
const percent = computed(() => props.context ? contextPercent(props.context) : null)
const text = computed(() => props.context?.context_window
    ? `Context ${compactNumber(props.context.context_tokens)} / ${compactNumber(props.context.context_window)} · ${percent.value} % · ${props.context.context_level}`
    : '')
</script>
<template>
    <div v-if="context?.context_window && context.context_window > 0" class="context-bar" role="progressbar" tabindex="0" aria-label="Context usage" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.min(100, percent ?? 0)" :aria-valuetext="text" :title="text" :data-level="context.context_level" @click="open = !open" @mouseenter="open = true" @mouseleave="open = false" @focus="open = true" @blur="open = false">
        <div class="context-fill" :style="{width: `${Math.min(100, percent ?? 0)}%`}" />
        <span v-if="open" class="context-tooltip" role="tooltip">{{ text }}</span>
    </div>
</template>
<style scoped>
.context-bar { position: relative; height: calc(var(--md-space-4) * .75); background: var(--md-surface-container-highest); }
.context-fill { height: 100%; background: var(--md-primary); }
.context-bar[data-level="warn"] .context-fill { background: var(--md-indicator-load-mid); }
.context-bar[data-level="high"] .context-fill { background: var(--md-indicator-load-hi); }
:global([data-profile="eink"]) .context-fill, :global([data-theme="eink"]) .context-fill { background: var(--md-indicator-load-hi); }
.context-tooltip { position: absolute; top: var(--md-space-4); right: var(--md-space-8); z-index: var(--md-layer-popover); padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); box-shadow: var(--md-elevation-level-2); }
</style>
