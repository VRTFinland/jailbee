<script setup lang="ts">
import type {Pager} from "../composables/usePager"
import {rootZoom} from "../composables/rootZoom"

defineProps<{pager: Pager}>()
</script>

<template>
    <div v-for="top in pager.guideTops.value" :key="top" class="page-guide" aria-hidden="true"
        :style="{top: `${top / rootZoom()}px`, ...(pager.bounds.value ? {left: `${pager.bounds.value.left / rootZoom()}px`, right: `auto`, width: `${(pager.bounds.value.right - pager.bounds.value.left) / rootZoom()}px`} : {})}" />
</template>

<style scoped>
.page-guide {
    position: fixed;
    left: 0;
    right: 0;
    height: 1px;
    background: var(--md-outline-variant);
    pointer-events: none;
    z-index: var(--md-layer-raised);
}
</style>
