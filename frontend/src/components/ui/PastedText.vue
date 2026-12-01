<script setup lang="ts">
import Disclosure from "./Disclosure.vue"

defineProps<{html: string}>()
const open = defineModel<boolean>("open", {default: false})
</script>

<template>
    <section class="pasted-text" :data-open="open || undefined">
        <Disclosure v-model:open="open" label="Pasted text" />
        <div class="pasted-body" v-html="html" />
    </section>
</template>

<style scoped>
.pasted-text { min-width: 0; max-width: 100%; margin-block: var(--md-space-8); }
.pasted-body { overflow: hidden; overflow-wrap: anywhere; max-height: calc(4 * var(--md-type-body-medium-line-height)); padding: var(--md-space-8) var(--md-space-16) 0; color: var(--md-on-surface-variant); }
.pasted-body :deep(pre) { margin: 0; white-space: pre-wrap; font: inherit; font-family: var(--md-font-mono); }
.pasted-text[data-open] .pasted-body { max-height: none; }
</style>
