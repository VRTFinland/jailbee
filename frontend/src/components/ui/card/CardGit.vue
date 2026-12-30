<script setup lang="ts">
import SyncBadge from "../SyncBadge.vue"
import {useCard} from "./cardContext"

/** The container's commits and diff against its sync target. */
const {card} = useCard()
</script>

<template>
    <div role="group" aria-label="Git">
        <SyncBadge fixed :git="card?.git ?? {ahead: null, behind: null}" />
    </div>
</template>

<style scoped>
div > :deep(.fixed-sync) { grid-row: 1 / -1; }
</style>
