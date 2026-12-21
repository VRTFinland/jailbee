<script setup lang="ts">
import Icon from "./Icon.vue"

defineOptions({inheritAttrs: false})
defineProps<{label: string; detail?: string | null; error?: boolean}>()
const open = defineModel<boolean>("open", {default: false})
</script>

<template>
    <button v-bind="$attrs" type="button" class="disclosure ui-state-layer ui-focus-ring" :data-error="error || undefined"
        :data-joined="open && !!$slots.body || undefined" :aria-expanded="open" @click="open = !open">
        <Icon :name="open ? 'expand' : 'forward'" size="small" />
        <span v-if="detail" class="disclosure-text"><span class="disclosure-label">{{ label }}</span><span class="disclosure-detail">{{ detail }}</span></span>
        <span v-else class="disclosure-label">{{ label }}</span>
    </button>
    <div v-if="open && $slots.body" class="disclosure-body"><slot name="body" /></div>
</template>

<style src="./state-layer.css"></style>
<style scoped>
.disclosure {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
    width: 100%;
    min-height: var(--md-target-min);
    padding: var(--md-space-8) var(--md-space-16);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-medium);
    background: var(--md-surface-container);
    color: var(--md-on-surface-variant);
    font-family: var(--md-font-mono);
    font-size: var(--md-type-body-medium-size);
    line-height: var(--md-type-body-medium-line-height);
    text-align: left;
    cursor: pointer;
}
.disclosure[data-joined] {
    border-radius: var(--md-shape-medium) var(--md-shape-medium) 0 0;
}
.disclosure-body {
    display: flow-root;
    border: 1px solid var(--md-outline-variant);
    border-top: 0;
    border-radius: 0 0 var(--md-shape-medium) var(--md-shape-medium);
    background: var(--md-surface-container-low);
}
.disclosure[data-error] {
    border-color: var(--md-error);
    color: var(--md-error);
}
.disclosure-text {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-4);
}
.disclosure-label {
    font-family: var(--md-font-body);
}
.disclosure-detail {
    color: var(--md-on-surface-variant);
    font-family: var(--md-font-mono);
    font-size: var(--md-type-body-small-size);
}
.disclosure span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
</style>
