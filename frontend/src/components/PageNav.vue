<script setup lang="ts">
import type {Pager} from "../composables/usePager"
import {settings} from "../settings"
import PageGuide from "./PageGuide.vue"

defineProps<{pager: Pager}>()
</script>

<template>
    <template v-if="settings.displayProfile === 'eink'">
        <button
            type="button"
            class="tap-zone back"
            aria-label="Previous page"
            tabindex="-1"
            @click="pager.prev()"
        />
        <button
            type="button"
            class="tap-zone forward"
            aria-label="Next page"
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
    width: 8vw;
    z-index: auto;
    padding: 0;
    background: none;
    border: none;
}
.tap-zone.back { left: 0; }
.tap-zone.forward { right: 0; }
</style>
