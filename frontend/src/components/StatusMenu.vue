<script setup lang="ts">
// A container's status chip as the way into its lifecycle actions (#208): a
// click opens the Start / Restart / Stop / Destroy leaves of the same server
// menu the card's more button draws. With none (commands disabled, or the
// policy dropped them all) the chip is the plain, inert chip it always was.
import {computed} from "vue"
import {useDashboard} from "../dashboard"
import Menu from "./ui/Menu.vue"
import StatusChip from "./ui/StatusChip.vue"
import {lifecycleEntries} from "./ui/menuTree"
import type {Status} from "./ui/status"

const props = defineProps<{name: string; status: Status}>()
const dashboard = useDashboard()
const entries = computed(() => lifecycleEntries(dashboard?.state.actionMenus[props.name] ?? []))
</script>

<template>
    <span v-if="dashboard && entries.length" class="status-menu" @click.stop @pointerdown.stop>
        <Menu :label="`Lifecycle of ${name}`" :items="entries" @select="dashboard.runMenuItem($event)">
            <template #trigger>
                <button type="button" class="status-menu-trigger ui-focus-ring" :aria-label="`${status.label ?? status.status}, lifecycle actions for ${name}`" data-status-menu>
                    <StatusChip v-bind="status" />
                </button>
            </template>
        </Menu>
    </span>
    <StatusChip v-else v-bind="status" />
</template>

<style scoped>
.status-menu { display: inline-flex; min-width: 0; max-width: 100%; }
.status-menu-trigger {
    display: inline-flex;
    min-width: 0;
    max-width: 100%;
    padding: 0;
    border: 0;
    border-radius: var(--md-shape-small);
    background: none;
    color: inherit;
    font: inherit;
    cursor: pointer;
}
</style>
