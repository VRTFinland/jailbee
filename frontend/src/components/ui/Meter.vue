<script setup lang="ts">
import type {IconName} from "./material-symbols/paths"
import Icon from "./Icon.vue"

/**
 * A 12px meter with its icon and figure inside, as in the host row. The fill
 * is neutral until a warning level. Without a known limit there is no share to
 * draw: the figure stands on an empty track. A level never rests on colour
 * alone: the figure is underlined, dotted for a warning and solid when critical.
 */
defineProps<{
    icon: IconName
    /** A mark in the icon's place, such as a cooling prompt cache. */
    mark?: string
    /** The used share, 0 to 1; null when the reading or its limit is unknown. */
    share: number | null
    level?: "normal" | "warn" | "crit"
}>()
</script>

<template>
    <span class="meter ui-load-track" :data-level="level ?? 'normal'">
        <span v-if="share !== null" class="ui-load-fill" :style="{width: `${Math.min(1, Math.max(0, share)) * 100}%`}" />
        <span class="ui-load-figure"><b v-if="mark" class="mark">{{ mark }}</b><Icon v-else :name="icon" size="extra-small" class="mark" /><span class="value"><slot /></span></span>
    </span>
</template>

<style src="./load-track.css"></style>
<style scoped>
.meter { display: block; width: 100%; min-width: 0; height: var(--md-container-card-meter); overflow: hidden; font-size: var(--md-container-card-meter-figure); line-height: var(--md-container-card-meter); }
.ui-load-figure { display: flex; align-items: center; justify-content: center; gap: var(--md-container-card-inset); height: 100%; white-space: nowrap; }
.mark { flex: none; display: inline-grid; place-items: center; font-weight: inherit; }
/* Centre the digits, not the line: how far a font's line box reaches above and below them varies. */
.value { text-box: trim-both cap alphabetic; }
[data-level="warn"] .value { text-decoration: underline dotted; }
[data-level="crit"] .value { text-decoration: underline; }
</style>
