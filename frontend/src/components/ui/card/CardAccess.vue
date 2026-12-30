<script setup lang="ts">
import CardMounts from "./CardMounts.vue"
import CardNetwork from "./CardNetwork.vue"

/** What the container can reach: its optional mounts, then its network and extra egress. */
</script>

<template>
    <div role="group" aria-label="Access">
        <div class="cell"><CardMounts /></div>
        <div class="cell network"><CardNetwork /></div>
    </div>
</template>

<style scoped>
.cell { display: grid; grid-template-rows: minmax(0, 1fr); min-width: 0; }
.network { grid-template-columns: 1.2fr 1fr; }
/* A popover's or menu's anchor passes the whole cell on to its trigger. */
.cell > :deep(span:has(> [data-card-target])) { display: grid; min-width: 0; }
</style>
