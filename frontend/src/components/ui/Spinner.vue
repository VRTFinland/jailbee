<script setup lang="ts">
// A small running indicator (#195), the size of a small icon: a ring whose
// primary arc turns once per seven motion durations. Reduced motion and e-ink
// stop it and draw the whole ring dashed instead. Decorative unless `label`
// names it.
defineProps<{label?: string; inheritColor?: boolean}>()
</script>

<template>
    <span class="spinner" :class="{'inherit-color': inheritColor}" :role="label ? 'img' : undefined" :aria-label="label || undefined" :aria-hidden="label ? undefined : true" />
</template>

<style scoped>
.spinner {
    display: inline-block;
    flex: none;
    box-sizing: border-box;
    width: var(--md-icon-small);
    height: var(--md-icon-small);
    border: var(--md-focus-ring-width) solid var(--md-outline-variant);
    border-top-color: var(--md-primary);
    border-radius: var(--md-shape-full);
    vertical-align: middle;
    animation: spinner-spin calc(var(--md-motion-duration) * 7) linear infinite;
}
@keyframes spinner-spin { to { transform: rotate(1turn); } }
@media (prefers-reduced-motion: reduce) {
    .spinner { border-style: dashed; border-color: var(--md-primary); }
}
[data-theme="eink"] .spinner,
[data-profile="eink"] .spinner { border-style: dashed; border-color: var(--md-on-surface); }
.spinner.inherit-color { border-top-color: currentColor; }
[data-theme="eink"] .spinner.inherit-color,
[data-profile="eink"] .spinner.inherit-color { border-color: currentColor; }
</style>
