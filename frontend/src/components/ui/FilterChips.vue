<script setup lang="ts" generic="T extends string">
// A row of single-choice filter chips (#195): each a toggle button with
// `aria-pressed`, an optional count after its label. The chosen chip is
// tonal; in e-ink every chip keeps a black hairline and the chosen one is
// bold, since e-ink has no tints.
defineProps<{label: string; options: {value: T; label: string; count?: number}[]}>()
const model = defineModel<T>({required: true})
</script>

<template>
    <div class="filter-chips" role="group" :aria-label="label">
        <button v-for="option in options" :key="option.value" type="button" class="filter-chip ui-state-layer ui-focus-ring"
            :aria-pressed="model === option.value" @click="model = option.value">{{ option.count === undefined ? option.label : `${option.label} ${option.count}` }}</button>
    </div>
</template>

<style src="./state-layer.css"></style>

<style scoped>
.filter-chips {
    display: flex;
    flex-wrap: wrap;
    gap: var(--md-space-8);
}
.filter-chip {
    min-height: var(--md-target-min);
    padding: 0 var(--md-space-12);
    border: 1px solid var(--md-outline-variant);
    border-radius: var(--md-shape-small);
    background: transparent;
    color: var(--md-on-surface-variant);
    font: inherit;
    font-size: var(--md-type-label-large-size);
    cursor: pointer;
}
.filter-chip[aria-pressed="true"] {
    border-color: var(--md-hairline);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
}
[data-theme="eink"] .filter-chip,
[data-profile="eink"] .filter-chip { border-color: var(--md-on-surface); color: var(--md-on-surface); }
[data-theme="eink"] .filter-chip[aria-pressed="true"],
[data-profile="eink"] .filter-chip[aria-pressed="true"] { font-weight: var(--md-type-emphasis-weight); border-width: var(--md-focus-ring-width); }
</style>
