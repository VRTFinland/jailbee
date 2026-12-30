<script setup lang="ts">
import {computed} from "vue"
import CardTarget from "../CardTarget.vue"
import SyncBadge from "../SyncBadge.vue"
import {syncLabel} from "../sync"
import {useCard} from "./cardContext"

/** The container's commits and diff against its sync target. */
const {card} = useCard()
const git = computed(() => card.value?.git ?? {ahead: null, behind: null})
</script>

<template>
    <div role="group" aria-label="Git">
        <CardTarget class="git" :label="syncLabel(git)" :data-sync="git.target ?? undefined" :data-fallback="git.fallback || undefined"><SyncBadge fixed :git="git" /></CardTarget>
    </div>
</template>

<style scoped>
.git { grid-row: 1 / -1; }
</style>
