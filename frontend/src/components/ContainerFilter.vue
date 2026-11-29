<script setup lang="ts">
import {computed} from "vue"
import {settings, updateSettings} from "../settings"
import IconButton from "./ui/IconButton.vue"
import Menu from "./ui/Menu.vue"

import {CONTAINER_FILTERS as filters} from "../containerFilters"
const current = computed(() => filters.find(filter => filter.value === settings.containerFilter)!)
const CURRENT = "current"
// The first, disabled row names the active choice in text; the trigger is only an icon.
const items = computed(() => [{value: CURRENT, label: `Showing: ${current.value.label}`, disabled: true}, ...filters])
function select(value: string) {
    const filter = filters.find(filter => filter.value === value)
    if (filter) updateSettings({containerFilter: filter.value})
}
</script>

<template>
    <span class="container-filter">
        <Menu label="Container filter" :items="items" @select="select">
            <template #trigger>
                <IconButton icon="filter" :label="`Container filter: ${current.label}`" />
            </template>
        </Menu>
        <span v-if="current.value !== 'all'" class="filter-dot" data-filter-dot aria-hidden="true" />
    </span>
</template>

<style scoped>
.container-filter { position: relative; display: inline-flex; }
.filter-dot {
    position: absolute;
    top: var(--md-space-8);
    right: var(--md-space-8);
    width: var(--md-space-8);
    height: var(--md-space-8);
    border-radius: var(--md-shape-full);
    background: var(--md-primary);
    pointer-events: none;
}
</style>
