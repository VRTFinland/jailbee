<script setup lang="ts">
// A menu's icon button that carries notification state (#195): a dot for the
// most severe unread state and a ring while something runs. Both are
// decorative; the caller puts the state in `label`, the accessible name and
// tooltip. The ring spins only where motion is allowed: e-ink and reduced
// motion stop every animation, and draw it dashed instead.
import IconButton from "./IconButton.vue"
import type {IconName} from "./material-symbols/paths"

withDefaults(defineProps<{
    label: string
    icon?: IconName
    variant?: "text" | "tonal"
    /** The most severe unread state: finished work, something needing you, a failure. */
    severity?: "info" | "attention" | "failed" | null
    running?: boolean
}>(), {icon: "menu", variant: "text", severity: null, running: false})
defineEmits<{click: [event: MouseEvent]}>()
</script>

<template>
    <IconButton :icon="icon" :label="label" :variant="variant" class="menu-button" @click="$emit('click', $event)">
        <span v-if="running" class="menu-button-ring" aria-hidden="true" />
        <span v-if="severity" class="menu-button-dot" :data-severity="severity" aria-hidden="true" />
    </IconButton>
</template>

<style scoped>
.menu-button-ring {
    position: absolute;
    inset: var(--md-space-4);
    border: var(--md-focus-ring-width) solid var(--md-outline-variant);
    border-top-color: var(--md-primary);
    border-radius: var(--md-shape-full);
    pointer-events: none;
    animation: menu-button-spin calc(var(--md-motion-duration) * 7) linear infinite;
}
.menu-button-dot {
    position: absolute;
    top: var(--md-space-8);
    right: var(--md-space-8);
    width: var(--md-badge-dot-size);
    height: var(--md-badge-dot-size);
    border: var(--md-focus-ring-width) solid var(--md-surface-container);
    border-radius: var(--md-shape-full);
    pointer-events: none;
}
.menu-button-dot[data-severity="info"] { background: var(--md-indicator-info); }
.menu-button-dot[data-severity="attention"] { background: var(--md-primary); }
.menu-button-dot[data-severity="failed"] { background: var(--md-error); }
@keyframes menu-button-spin { to { transform: rotate(1turn); } }
@media (prefers-reduced-motion: reduce) {
    .menu-button-ring { border-style: dashed; border-color: var(--md-primary); }
}
/* E-ink: a static dashed ring and a black dot whatever the severity. */
[data-theme="eink"] .menu-button-ring,
[data-profile="eink"] .menu-button-ring { border-style: dashed; border-color: var(--md-on-surface); }
[data-profile="eink"] .menu-button-dot,
[data-theme="eink"] .menu-button-dot { background: var(--md-on-surface); }
</style>
