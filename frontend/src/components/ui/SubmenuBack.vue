<script setup lang="ts">
import MenuRow from './MenuRow.vue'

defineProps<{title: string}>()
</script>

<template>
    <MenuRow action data-back icon="back" aria-label="Back" :title="title">
        <span class="ui-submenu-path">{{ title }}</span>
    </MenuRow>
</template>
