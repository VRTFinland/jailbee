<script setup lang="ts">
import type {HostSegment, HostStatus} from '../../protocol'
import Icon from './Icon.vue'
import type {IconName} from './material-symbols/paths'

defineProps<{host: HostStatus}>()

const ICONS: Record<HostSegment['kind'], IconName> = {mem: 'memory', swap: 'swap-horiz', load: 'speed', pool: 'layers', root: 'hard-drive'}
const NAMES: Record<HostSegment['kind'], string> = {mem: 'Memory', swap: 'Swap', load: 'Load over CPU cores', pool: 'Pool', root: 'Disk'}

// Metric name, the full figure and the server-classified level.
function tip(seg: HostSegment): string {
    const name = (seg.kind === 'pool' || seg.kind === 'root') && seg.label !== NAMES[seg.kind] ? `${NAMES[seg.kind]} ${seg.label}` : NAMES[seg.kind]
    return `${name}: ${seg.text} (${seg.level})`
}
</script>
<template>
    <ul class="host-bar" aria-label="Host status">
        <li v-for="seg in host.segments" :key="`${seg.kind}:${seg.label}`" class="host-segment" :data-kind="seg.kind" :data-level="seg.level" :title="tip(seg)" :aria-label="tip(seg)">
            <Icon :name="ICONS[seg.kind]" size="extra-small" />
            <span class="host-full" aria-hidden="true">{{ seg.text }}</span>
            <span class="host-short" aria-hidden="true">{{ seg.short }}</span>
            <span v-if="seg.fraction !== null" class="host-track" aria-hidden="true">
                <span class="host-fill" :style="{width: `${Math.round(seg.fraction * 100)}%`}" />
            </span>
        </li>
    </ul>
</template>
<style scoped>
/* One compact row: the segments share the full width, icon and figure centred. */
.host-bar { display: flex; margin: 0; padding: 0; height: var(--host-row-height); list-style: none; }
.host-segment { position: relative; display: flex; flex: 1 1 0; align-items: center; justify-content: center; gap: var(--md-space-4); min-width: 0; overflow: hidden; white-space: nowrap; font-size: var(--md-type-label-small-size); line-height: 1; color: var(--md-on-surface); }
.host-short { display: none; }
.host-track { position: absolute; left: 0; right: 0; bottom: 0; height: 2px; background: var(--md-surface-container-highest); overflow: hidden; }
.host-fill { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.host-segment[data-level="warn"] .host-fill { background: var(--md-indicator-load-mid); }
.host-segment[data-level="crit"] .host-fill { background: var(--md-indicator-load-hi); }
.host-segment[data-level="warn"] .host-full, .host-segment[data-level="warn"] .host-short { font-weight: 600; }
.host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { font-weight: 700; }
/* E-ink draws every level black: warn is bold, crit bold and underlined, and the fill is patterned. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-fill { background: repeating-linear-gradient(90deg, currentcolor 0 2px, transparent 2px 4px); }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-fill { background: repeating-linear-gradient(90deg, currentcolor 0 2px, transparent 2px 4px); }
}
/* A phone shows short figures only. */
@media (width < 600px) {
    .host-full { display: none; }
    .host-short { display: inline; }
}
</style>
