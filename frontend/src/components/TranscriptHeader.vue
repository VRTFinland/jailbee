<script setup lang="ts">
defineProps<{model?: string | null; agent?: boolean; time?: string; datetime?: string; title?: string}>()
</script>

<template>
    <div class="model entry-meta">{{ model || (agent ? 'Agent' : '') }} <time v-if="time" class="entry-time" :datetime="datetime" :title="title">{{ time }}</time></div>
</template>
