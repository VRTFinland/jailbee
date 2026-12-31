<script setup lang="ts">
import {provide} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {ActionMenuEntry, FrontPageView, MenuSection, QuickAction, ViewSettings} from '../protocol'

const props = defineProps<{
    view: FrontPageView
    menus: Record<string, ActionMenuEntry[]>
    sections: MenuSection[]
    settings: ViewSettings
    /** Direct card actions per container. */
    cards?: Record<string, QuickAction[]>
}>()
const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
// The view last: a stale one closes the runs of the menus already there.
Object.assign(dashboard.state, {
    connected: true, actionMenus: props.menus, cardActions: props.cards ?? {}, menuSections: props.sections, viewSettings: props.settings, view: props.view,
})
provide(DASHBOARD, dashboard)
</script>

<template><slot /></template>
