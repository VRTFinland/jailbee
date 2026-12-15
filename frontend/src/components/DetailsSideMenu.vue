<script setup lang="ts">
// The title bar's details pane side choice, next to the layout toggle.
import {computed} from "vue"
import {settings, updateSettings} from "../settings"
import {DETAILS_PANE_SIDES, DETAILS_PANE_SIDE_LABELS, type ResolvedPaneSide} from "../detailsPaneSide"
import type {MenuEntry} from "./ui/menuTree"
import IconButton from "./ui/IconButton.vue"
import Menu from "./ui/Menu.vue"

/** The side in effect, for the trigger's glyph (the drawer shows the chosen side's). */
const props = defineProps<{resolved: ResolvedPaneSide}>()
const label = computed(() => `Details pane: ${DETAILS_PANE_SIDE_LABELS[settings.detailsPaneSide]}`)
const icon = computed(() => {
    const side = settings.detailsPaneSide === "auto" ? props.resolved : settings.detailsPaneSide
    return side === "bottom" ? "pane-bottom" : "pane-right"
})
const items = computed((): MenuEntry[] => [{
    kind: "group", heading: "Details pane", selected: settings.detailsPaneSide,
    items: DETAILS_PANE_SIDES.map(side => ({value: side, label: DETAILS_PANE_SIDE_LABELS[side]})),
}])
function select(value: string) {
    const side = DETAILS_PANE_SIDES.find(candidate => candidate === value)
    if (side) updateSettings({detailsPaneSide: side})
}
</script>

<template>
    <Menu label="Details pane" :items="items" @select="select">
        <template #trigger><IconButton :icon="icon" :label="label" /></template>
    </Menu>
</template>
