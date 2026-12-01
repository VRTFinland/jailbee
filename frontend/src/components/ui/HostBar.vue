<script setup lang="ts">
import type {HostStatus} from '../../protocol'

defineProps<{host: HostStatus}>()
</script>
<template>
    <ul class="host-bar" aria-label="Host status">
        <li v-for="seg in host.segments" :key="`${seg.kind}:${seg.label}`" class="host-segment" :data-kind="seg.kind" :data-level="seg.level">
            <span class="host-label">{{ seg.label }}</span>
            <span class="host-full">{{ seg.text }}</span>
            <span class="host-short">{{ seg.short }}</span>
            <span v-if="seg.fraction !== null" class="host-track" aria-hidden="true">
                <span class="host-fill" :style="{width: `${Math.round(seg.fraction * 100)}%`}" />
            </span>
        </li>
    </ul>
</template>
<style scoped>
.host-bar { display: flex; flex-wrap: wrap; gap: var(--md-space-8) var(--md-space-16); margin: 0 0 var(--md-space-16); padding: 0; list-style: none; }
.host-segment { position: relative; display: flex; align-items: baseline; gap: var(--md-space-4); padding-bottom: var(--md-space-8); min-width: 0; font-size: var(--md-type-label-medium-size); line-height: var(--md-type-label-medium-line-height); color: var(--md-on-surface-variant); }
.host-label { font-weight: 600; }
.host-short { display: none; }
.host-track { position: absolute; left: 0; right: 0; bottom: 0; height: calc(var(--md-space-4) * .75); background: var(--md-surface-container-highest); overflow: hidden; }
.host-fill { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.host-segment[data-level="warn"] .host-fill { background: var(--md-indicator-load-mid); }
.host-segment[data-level="crit"] .host-fill { background: var(--md-indicator-load-hi); }
.host-segment[data-level="warn"] .host-full, .host-segment[data-level="warn"] .host-short { color: var(--md-indicator-load-mid); font-weight: 600; }
.host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { color: var(--md-indicator-load-hi); font-weight: 600; }
/* E-ink draws every level black: crit also underlines its figure (ok plain, warn bold). */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
}
/* A phone shows percentages only. */
@media (width < 600px) {
    .host-bar { gap: var(--md-space-8); }
    .host-full { display: none; }
    .host-short { display: inline; }
}
</style>
