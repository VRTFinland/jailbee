<script setup lang="ts">
import {computed} from "vue"
import {settings, updateSettings} from "../settings"
import Button from "./ui/Button.vue"
import Icon from "./ui/Icon.vue"
import Menu from "./ui/Menu.vue"

import {CONTAINER_FILTERS as filters} from "../containerFilters"
const current = computed(() => filters.find(filter => filter.value === settings.containerFilter)!)
function select(value: string) {
    const filter = filters.find(filter => filter.value === value)
    if (filter) updateSettings({containerFilter: filter.value})
}
</script>

<template>
    <Menu label="Container filter" :items="[...filters]" @select="select">
        <template #trigger>
            <Button variant="text" :icon="current.icon" :aria-label="`Container filter: ${current.label}`">
                {{ current.label }}<Icon name="expand" size="small" />
            </Button>
        </template>
    </Menu>
</template>
