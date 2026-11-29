<script setup lang="ts">
import {ICON_PATHS, type IconName} from "./material-symbols/paths"

withDefaults(defineProps<{
    name: IconName
    size?: "extra-small" | "small" | "medium" | "large"
    label?: string
    /** A colour role for a status symbol; omitted, the icon takes the text colour. */
    tone?: "primary" | "error" | "neutral"
}>(), {size: "medium"})
</script>

<template>
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -960 960 960" class="icon"
        :style="{width: `var(--md-icon-${size})`, height: `var(--md-icon-${size})`}"
        :role="label ? 'img' : undefined" :aria-label="label || undefined"
        :aria-hidden="label ? undefined : true" :data-tone="tone" focusable="false" fill="currentColor">
        <path :d="ICON_PATHS[name]" />
    </svg>
</template>

<style scoped>
.icon {
    display: inline-block;
    flex: none;
    vertical-align: middle;
}
.icon[data-tone="primary"] { color: var(--md-primary); }
.icon[data-tone="error"] { color: var(--md-error); }
.icon[data-tone="neutral"] { color: var(--md-on-surface-variant); }
</style>
