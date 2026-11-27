<script setup lang="ts">
import Icon from "./Icon.vue"
defineProps<{waiting: number; working: number; error: number}>()
</script>

<template>
    <span class="counts">
        <span v-if="waiting" class="count waiting"><Icon name="waiting" size="small" /> {{ waiting }} waiting</span>
        <span v-if="working" class="count working"><Icon name="working" size="small" /> {{ working }} working</span>
        <span v-if="error" class="count error"><Icon name="error" size="small" /> {{ error }} error</span>
    </span>
</template>

<style scoped>
.counts, .count { display: inline-flex; align-items: center; gap: var(--md-space-4); flex-wrap: wrap; }
.counts { gap: var(--md-space-12); font-size: var(--md-type-label-medium-size); }
.waiting { color: var(--md-primary); }
.working { color: var(--md-phase-job); }
.error { color: var(--md-error); }
</style>
