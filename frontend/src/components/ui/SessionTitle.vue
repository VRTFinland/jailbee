<script setup lang="ts">
defineProps<{title: string}>()
</script>

<template>
    <span class="ui-session-title ui-clamp-secondary" :title="title">{{ title }}</span>
</template>

<style src="./clamp-secondary.css"></style>
<style scoped>
.ui-session-title { flex: 1; min-width: 0; white-space: normal; }
</style>
