<script setup lang="ts">
import {computed} from "vue"
import {settings, updateSettings} from "../settings"
import MenuButton from "./ui/MenuButton.vue"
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
    <Menu label="Container filter" :items="items" @select="select">
        <template #trigger>
            <MenuButton icon="filter" :label="`Container filter: ${current.label}`" :severity="current.value === 'all' ? null : 'attention'" />
        </template>
    </Menu>
</template>
