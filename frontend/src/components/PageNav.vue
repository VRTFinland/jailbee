<script setup lang="ts">
import type {Pager} from "../composables/usePager"
import {settings} from "../settings"
import {rootZoom} from "../composables/rootZoom"
import PageGuide from "./PageGuide.vue"

withDefaults(defineProps<{pager: Pager; file?: boolean}>(), {file: false})
</script>

<template>
    <template v-if="settings.displayProfile === 'eink'">
        <button
            type="button"
            class="tap-zone back"
            :style="pager.bounds.value ? {left: `${pager.bounds.value.left / rootZoom()}px`, top: `${pager.bounds.value.top / rootZoom()}px`, bottom: `auto`, height: `${(pager.bounds.value.bottom - pager.bounds.value.top) / rootZoom()}px`} : undefined"
            :aria-label="file ? 'Previous file page' : 'Previous page'"
            tabindex="-1"
            @click="pager.prev()"
        />
        <button
            type="button"
            class="tap-zone forward"
            :style="pager.bounds.value ? {left: `${pager.bounds.value.right / rootZoom() - pager.bounds.value.scrollbarWidth}px`, transform: `translateX(-100%)`, top: `${pager.bounds.value.top / rootZoom()}px`, bottom: `auto`, height: `${(pager.bounds.value.bottom - pager.bounds.value.top) / rootZoom()}px`} : undefined"
            :aria-label="file ? 'Next file page' : 'Next page'"
            tabindex="-1"
            @click="pager.next()"
        />
        <PageGuide :pager="pager" />
    </template>
</template>

<style scoped>
.tap-zone {
    position: fixed;
    top: 0;
    bottom: var(--safe-area-bottom);
    width: min(8vw, var(--md-layout-page-tap-zone));
    z-index: auto;
    padding: 0;
    background: none;
    border: none;
}
.tap-zone.back { left: 0; }
.tap-zone.forward { right: 0; }
</style>
