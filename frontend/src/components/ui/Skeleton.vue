<script setup lang="ts">
withDefaults(defineProps<{variant?: 'row' | 'text'}>(), {variant: 'row'})
</script>

<template>
    <span class="skeleton" :data-variant="variant" aria-hidden="true" />
</template>

<style scoped>
.skeleton {
    display: block;
    width: 100%;
    height: var(--md-target-min);
    border-radius: var(--md-shape-small);
    background: linear-gradient(90deg, var(--md-surface-container), var(--md-surface-container-highest), var(--md-surface-container));
    background-size: 300% 100%;
    animation: skeleton-shimmer calc(var(--md-motion-duration) * 11) ease-in-out infinite;
}
.skeleton[data-variant="text"] { width: 70%; height: var(--md-space-16); }
@keyframes skeleton-shimmer { to { background-position: -150% 0; } }
@media (prefers-reduced-motion: reduce) { .skeleton { animation: none; } }
[data-theme="eink"] .skeleton, [data-profile="eink"] .skeleton {
    animation: none;
    background: transparent;
    border: 1px dashed var(--md-on-surface);
}
</style>
