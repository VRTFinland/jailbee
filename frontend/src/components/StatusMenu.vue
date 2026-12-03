<script setup lang="ts">
// A container's status chip as the way into its lifecycle actions (#208): a
// click opens the Start / Restart / Stop / Destroy leaves of the same server
// menu the card's more button draws. With none (commands disabled, or the
// policy dropped them all) the chip is the plain, inert chip it always was,
// and an `optional` one (a plainly running card's) is not drawn at all.
import {computed} from "vue"
import {useDashboard} from "../dashboard"
import {containerName} from '../containerNames'
import Menu from "./ui/Menu.vue"
import StatusChip from "./ui/StatusChip.vue"
import {lifecycleEntries} from "./ui/menuTree"
import type {Status} from "./ui/status"

const props = defineProps<{name: string; status: Status; iconOnly?: boolean; optional?: boolean}>()
const dashboard = useDashboard()
const entries = computed(() => lifecycleEntries(dashboard?.state.actionMenus[props.name] ?? []))
</script>

<template>
    <span v-if="dashboard && entries.length" class="status-menu" @click.stop @pointerdown.stop>
        <Menu :label="`Lifecycle of ${containerName(dashboard?.state.view, name)}`" :items="entries" @select="dashboard.runMenuItem($event)">
            <template #trigger>
                <StatusChip v-bind="status" action :icon-only="iconOnly" :aria-label="`${status.label ?? status.status}, lifecycle of ${containerName(dashboard?.state.view, name)}`" data-status-menu />
            </template>
        </Menu>
    </span>
    <StatusChip v-else-if="!optional" v-bind="status" :icon-only="iconOnly" />
</template>

<style scoped>
.status-menu { display: inline-flex; min-width: 0; max-width: 100%; }
</style>
