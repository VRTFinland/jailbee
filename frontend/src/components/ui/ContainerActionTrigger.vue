<script setup lang="ts">
import Icon from "./Icon.vue"
import Spinner from './Spinner.vue'
defineProps<{label: string; disabled?: boolean; running?: boolean}>()
</script>

<template>
    <button type="button" class="container-trigger ui-state-layer ui-focus-ring" :aria-label="running ? `${label}, working` : label" :title="running ? `${label}, working` : label" :disabled="disabled">
        <Spinner v-if="running" />
        <Icon v-else name="deployed-code" size="small" />
        <span class="chevron"><Icon name="expand" size="small" /></span>
    </button>
</template>

<style src="./state-layer.css"></style>
<style scoped>
.container-trigger { display: inline-flex; align-items: center; justify-content: center; min-width: var(--md-target-min); min-height: var(--md-target-min); padding: 0 var(--md-space-8); border: 0; border-radius: var(--md-shape-full); background: transparent; color: var(--md-on-surface-variant); cursor: pointer; }
.container-trigger:disabled { opacity: var(--md-disabled-content-opacity); cursor: default; }
@media (max-width: 599px) { .chevron { display: none; } }
</style>
