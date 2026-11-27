<script setup lang="ts">
import Icon from "./Icon.vue"
defineProps<{count: number; name: string}>()
</script>

<template>
    <router-link class="attention ui-focus-ring" :to="{name: 'container', params: {name}}">
        <Icon name="waiting" size="small" /> {{ count }} waiting for you
    </router-link>
</template>

<style scoped>
.attention { display: flex; align-items: center; gap: var(--md-space-8); padding: var(--md-space-16); border: 1px solid var(--md-primary); border-radius: var(--md-shape-medium); background: var(--md-primary-container); color: var(--md-on-primary-container); text-decoration: none; font-weight: var(--md-type-emphasis-weight); }
</style>
