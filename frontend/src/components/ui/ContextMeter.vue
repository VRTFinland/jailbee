<script setup lang="ts">
import type {CardContext} from '../../protocol'
import {contextLabel, contextSize} from './context'
defineProps<{context: CardContext}>()
</script>
<template>
    <div class="context-meter" :data-level="context.context_urgency" role="img" :aria-label="contextLabel(context)">
        <span class="context-label" :data-has-track="!!context.context_window">{{ contextSize(context.context_tokens) }}<template v-if="context.context_window"> / {{ contextSize(context.context_window) }}</template></span>
        <span v-if="context.context_urgency !== 'normal'" class="severity">{{ context.context_label }}</span>
        <div v-if="context.context_window" class="track" aria-hidden="true" :style="{'--progress': `${Math.min(100, context.context_percent ?? 0)}%`}"><div class="fill" :style="{width: `${Math.min(100, context.context_percent ?? 0)}%`}" /><span class="track-label">{{ contextSize(context.context_tokens) }} / {{ contextSize(context.context_window) }}</span><span class="track-label inverted">{{ contextSize(context.context_tokens) }} / {{ contextSize(context.context_window) }}</span></div>
        <p v-if="context.context_reason" class="reason">{{ context.context_reason }}</p>
    </div>
</template>
<style scoped>
.context-meter { color: var(--md-on-surface-variant); font-family: var(--md-font-mono); }
.severity { margin-left: var(--md-space-8); background: var(--md-indicator-surface); }
.context-meter[data-level="warning"] .severity { color: var(--md-indicator-caution); }
.context-meter[data-level="optimize"] .severity { color: var(--md-indicator-load-mid); }
.context-meter[data-level="pressure"] .severity { color: var(--md-indicator-load-hi); }
.reason { margin: var(--md-space-4) 0 0; font-family: var(--md-font-body); }
.track { height: var(--md-space-4); background: var(--md-surface-container-highest); border-radius: var(--md-shape-extra-small); overflow: hidden; }
.fill { height: 100%; background: var(--md-on-surface-variant); border-radius: var(--md-shape-extra-small); }
.context-meter[data-level="warning"] .fill { background: var(--md-indicator-caution); }
.context-meter[data-level="optimize"] .fill { background: var(--md-indicator-load-mid); }
.context-meter[data-level="pressure"] .fill { background: var(--md-indicator-load-hi); }
.track-label { display: none; }
[data-profile="eink"] .context-label[data-has-track="true"], [data-theme="eink"] .context-label[data-has-track="true"] { display: none; }
[data-profile="eink"] .track, [data-theme="eink"] .track { position: relative; height: auto; min-height: 1.4em; background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); }
[data-profile="eink"] .track .fill, [data-theme="eink"] .track .fill { position: absolute; inset: 0 auto 0 0; }
[data-profile="eink"] .track-label, [data-theme="eink"] .track-label { display: block; position: relative; padding-inline: var(--md-space-4); color: var(--md-indicator-load-ok); }
[data-profile="eink"] .inverted, [data-theme="eink"] .inverted { position: absolute; inset: 0; color: var(--md-indicator-surface); clip-path: inset(0 calc(100% - var(--progress)) 0 0); }
[data-profile="eink"] .fill, [data-theme="eink"] .fill { background: var(--md-indicator-load-ok); }
</style>
