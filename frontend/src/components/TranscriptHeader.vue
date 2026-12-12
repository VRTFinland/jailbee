<script setup lang="ts">
defineProps<{model?: string | null; time?: string; datetime?: string; title?: string}>()
</script>

<template>
    <div class="model entry-meta">{{ model }} <time v-if="time" class="entry-time" :datetime="datetime" :title="title">{{ time }}</time></div>
</template>
